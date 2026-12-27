"""
Enterprise Geospatial Data Fabric Security Module:
1. SSRF Policy Validator (Blocks private IPs, loopback, cloud metadata endpoints,
   IPv6 loopback/ULA/link-local, and IPv4-mapped IPv6 across all resolved addresses)
2. Credential Seam & Secret Sanitization (Prevents secret leakage to LLM prompts, logs, and frontend payloads)
3. XXE Protection for XML Payloads (defusedxml for WFS/WMS Capabilities parsers)
4. Multi-Tenant Isolation Protection
"""
import ipaddress
import logging
import re
import socket
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from urllib.parse import unquote_plus, urlparse
from typing import Dict, Any, Optional

import requests.adapters
import httpx

# #2392 F-DATA-04/05：元数据主机名判定与 IPv4 嵌入展开的单一实现位于
# ``app.core.egress``（顶层仅标准库，无 import 环）；egress allowlist 门与
# data_fabric SSRF 门据此保持同一口径。``_embedded_ipv4`` 再导出被
# test_data_plane_medium_2392 钉为模块属性同一性（is egress 同一对象）。
from app.core.egress import _embedded_ipv4, is_metadata_hostname  # noqa: F401 -- _embedded_ipv4 为 #2392 再导出 face

# ADR-0216：SSRF 策略原件（错误类型 / 屏蔽清单 / IP 判定 / aiohttp 解析器
# 与连接器工厂）的 kernel 唯一定义点在 ``app.core.ssrf_http``——#2387 曾经
# 本模块向 ``app.core.network`` 反向供货，构成 core→services 回潮边。此处
# 再导出仅为保持既有 import face（services→core 方向合法）。
from app.core.ssrf_http import (
    BLOCKED_IPS_EXPLICIT,  # noqa: F401 -- re-export（kernel 唯一定义点见 ssrf_http）
    BLOCKED_NETWORKS,  # noqa: F401 -- re-export
    DataFabricSecurityError,
    _FAKE_IP_NETWORKS,  # noqa: F401 -- re-export（fake-ip 豁免原件已平移 kernel）
    _PUBLIC_DATA_HOSTS_BUILTIN,  # noqa: F401 -- re-export
    TRUSTED_PRIVATE_LOG_CODE,  # noqa: F401 -- re-export（受信私网目标出口，R5 收口）
    _audit_trusted_private_allow,
    _host_in_public_data,  # noqa: F401 -- re-export
    _is_blocked_ip,
    _is_metadata_ip,
    _public_data_hosts,  # noqa: F401 -- re-export
    _public_source_fake_ip_allowed,  # noqa: F401 -- re-export
    _trusted_private_match,
    make_ssrf_safe_resolver,  # noqa: F401 -- re-export
    ssrf_safe_tcp_connector,
)

try:
    # defusedxml hardens ElementTree against XXE / external entity / entity
    # expansion attacks. It is a declared project dependency (pyproject.toml).
    # defuse_stdlib() also patches the stdlib parsers globally so any fallback
    # path is equally hardened.
    from defusedxml import ElementTree as ET
    from defusedxml import defuse_stdlib
    defuse_stdlib(stdlib=True)
except Exception:  # pragma: no cover - fallback only if defusedxml is unavailable
    from xml.etree import ElementTree as ET  # type: ignore[no-redef]

logger = logging.getLogger(__name__)

# Private IP ranges and blocked hostnames
BLOCKED_HOSTNAMES = {
    "localhost",
    "loopback",
    "metadata.google.internal",
    "kubernetes.default.svc",
    "metadata",
}

# Cloud metadata & link-local endpoints must never be reachable: the block
# list lives in the kernel (app/core/ssrf_http.py, #1694 SEC-11) and is
# re-exported above.

# ── 公开数据源的 fake-ip 代理豁免 ── 原件已平移至 kernel（app/core/ssrf_http.py）
# （WP4 出站收口，2026-12-19：aiohttp 侧 SafeResolver 需要与预检门/requests 侧
# mixin 同口径的豁免；core→services 边界要求单一实现位于 kernel。）再导出仅为
# 保持既有 import face（services→core 方向合法）。


# System directories a geospatial local-file adapter must never read from, even
# when an internal caller supplies such a path (defense in depth — the public
# REST API already blocks bare/file: paths at validate_url, but adapters can be
# constructed programmatically with arbitrary local paths).
SENSITIVE_SYSTEM_DIRS = (
    "/etc", "/proc", "/sys", "/dev", "/run", "/boot",
    "/root", "/var/log", "/usr/lib", "/usr/sbin", "/sbin", "/bin",
)


def _assert_not_metadata(hostname: str) -> None:
    # #2392 F-DATA-05：主机名层与 egress._METADATA_HOSTS 同一集合（含
    # metadata.goog / metadata.tencentyun.com）。先于 DNS 判定，因此
    # allow_private=True 且预检解析为空（NXDOMAIN）时仍 fail-closed。
    if is_metadata_hostname(hostname):
        raise DataFabricSecurityError(
            f"SSRF Protection: metadata host '{hostname}' is blocked"
        )
    literal = DataFabricSecurity._try_parse_ip(hostname)
    candidates = [literal] if literal else DataFabricSecurity._resolve_all(hostname)
    for ip_str in candidates:
        if ip_str and _is_metadata_ip(ip_str):
            raise DataFabricSecurityError(
                f"SSRF Protection: metadata address '{ip_str}' is blocked"
            )


def _trusted_private_entry(
    hostname_lower: str, ip_str: str, *, honor_trusted_private: bool
) -> Optional[str]:
    """受信私网出口的命中项；未命中或 ``honor_trusted_private=False`` → None。

    ``NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`` 是给**数据源**（自托管
    Nominatim / PostGIS 等）的部署方出口。用户提供的 webhook 目标
    （workflow 通知出站）不得继承它：预检门 ``validate_url``、逐跳门
    ``SSRFSafeHTTPAdapter.send`` 与连接期钉扎 ``_SafeConnectionMixin``
    三处都经本函数取命中项，调用方传 ``False`` 即整条链路不再豁免。
    默认 ``True`` = 既有调用方语义逐字节不变。"""
    if not honor_trusted_private:
        return None
    return _trusted_private_match(hostname_lower, ip_str)


class DataFabricSecurity:
    # #2233：query 串常驻凭证（token/key/signature…）。错误 details 与
    # egress 展示只脱敏**值**：键名与 URL 结构保留，非敏感参数（如
    # sslmode）原样；名称含凭证词根的参数一律打码 —— 宁枉勿纵（误遮蔽
    # 良性值无害，泄漏即事故）。
    _QUERY_SECRET_NAME_RE = re.compile(
        r"(?i)(^|[&;])"
        r"([^=&#;]*(?:token|key|secret|passw|signature|sig|credential|auth)[^=&#;]*)"
        r"=([^&#;]*)"
    )
    # F217：百分号编码参数名（access_%74oken=…）绕过旧正则；键名解码后再判定。
    _QUERY_SECRET_KEY_RE = re.compile(
        r"(?i)(?:token|key|secret|passw|signature|sig|credential|auth)"
    )
    _QUERY_PAIR_SEPARATOR_RE = re.compile(r"([&;])")

    @classmethod
    def _redact_query_values(cls, url: str) -> str:
        match = re.search(r"\?([^#]*)", url)
        if not match:
            return url
        query = match.group(1)

        redacted_parts = []
        for index, part in enumerate(cls._QUERY_PAIR_SEPARATOR_RE.split(query)):
            if index % 2 == 1 or "=" not in part:
                redacted_parts.append(part)
                continue
            key, _sep, _value = part.partition("=")
            # 反复解码直到稳定（覆盖双重百分号编码）；只解码键名，原键保留。
            decoded_key = key
            for _ in range(3):
                next_key = unquote_plus(decoded_key)
                if next_key == decoded_key:
                    break
                decoded_key = next_key
            if cls._QUERY_SECRET_KEY_RE.search(decoded_key):
                redacted_parts.append(f"{key}=********")
            else:
                redacted_parts.append(part)
        return url[: match.start(1)] + "".join(redacted_parts) + url[match.end(1):]

    @staticmethod
    def validate_url(
        url: str, allow_private: bool = False, *, honor_trusted_private: bool = True
    ) -> str:
        """
        SSRF Defense: Validates remote data source URLs.
        Blocks loopback, RFC1918 private subnets, IPv6 loopback/ULA/link-local,
        IPv4-mapped IPv6, and cloud metadata IPs across ALL resolved addresses.

        Accepted schemes: http, https, s3, minio, gs, and postgresql/postgres
        (the latter two allow host/port-only DB connections to reuse this gate).

        A hostname that fails to resolve is treated as blocked (previously the
        check 'proceeded', which allowed unreachable-but-dangerous hostnames).
        Note: this validates at request time. For full DNS-rebinding defense the
        HTTP client should pin the resolved IP at connect; this covers the
        pre-flight gate used by the adapter probe path.

        ``honor_trusted_private=False`` opts this call out of the
        ``NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`` exception (see
        ``_trusted_private_entry``); the default keeps it in force.
        """
        if not url or not isinstance(url, str):
            raise DataFabricSecurityError("Invalid URL provided")

        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        # postgresql/postgres: host/port DB profiles (#1107) construct a synthetic
        # URL so the same private/loopback/metadata IP gates apply.
        if scheme not in ("http", "https", "s3", "minio", "gs", "postgresql", "postgres"):
            raise DataFabricSecurityError(f"Unsupported or unsafe scheme '{scheme}'")

        hostname = parsed.hostname
        if not hostname:
            raise DataFabricSecurityError("URL missing valid hostname")

        hostname_lower = hostname.lower().strip("[]")
        if allow_private:
            _assert_not_metadata(hostname)

        # ADR-0202：部署层出网策略先行（probe 面拒绝 = 数据面原生 typed
        # SecurityBlockedError，reliability 层按 permanent 不重试）。
        # unrestricted（cloud 默认）零行为变化；send 面的逐跳兜底由
        # SSRFSafeHTTPAdapter 的 AirGappedEgressError 承担。
        if scheme in ("http", "https", "postgresql", "postgres", "s3", "minio", "gs"):
            from app.core.egress import current_policy

            policy = current_policy()
            decision = policy.decide(url, dependency_id="data_fabric")
            if not decision.allowed:
                from app.services.data_fabric.errors import SecurityBlockedError

                raise SecurityBlockedError(
                    f"outbound request to '{decision.host}' denied by network "
                    f"egress policy (reason={decision.reason})",
                    details={
                        "policy": "egress_allowlist",
                        "reason": decision.reason,
                        "host": decision.host,
                    },
                )


        if scheme in ("s3", "minio", "gs"):
            # Object-store schemes may be bare bucket names ("s3://my-bucket")
            # or endpoint URLs. If there is a resolvable host, still apply the
            # SSRF gate so a bucket name cannot smuggle through a private endpoint.
            if hostname_lower in BLOCKED_HOSTNAMES:
                raise DataFabricSecurityError(f"SSRF Protection: hostname '{hostname}' is blocked")
            # F-5 修复（ADR-0094 §10）：s3/minio endpoint 携带端口或非 bucket 形态
            # 主机（MinIO/Wasabi 自建 endpoint）时，与 http 相同的
            # literal-IP/解析 IP 门控必须生效——此前 `s3://169.254.169.254/bucket`
            # 直接放行。
            # audit ISSUE-002（#1346）：此前只对 host_looks_like_endpoint
            # （带点/带端口）做解析门控——无点内网主机名
            # `s3://minio-server/bucket` 可整体绕过私网门控。现对一切
            # 非常量 IP 的主机名做解析检查：真 bucket 名不会解析（NXDOMAIN）
            # → warn+allow 语义不变；解析到私网 IP 的主机名一律拒绝。
            literal_ip = DataFabricSecurity._try_parse_ip(hostname)
            if literal_ip is not None and not allow_private:
                if _is_blocked_ip(literal_ip) and _trusted_private_entry(
                    hostname_lower,
                    literal_ip,
                    honor_trusted_private=honor_trusted_private,
                ) is None:
                    raise DataFabricSecurityError(
                        f"SSRF Protection: Access to private IP '{hostname}' is blocked"
                    )
                if _is_blocked_ip(literal_ip):
                    _audit_trusted_private_allow(
                        hostname_lower,
                        literal_ip,
                        _trusted_private_entry(
                            hostname_lower,
                            literal_ip,
                            honor_trusted_private=honor_trusted_private,
                        ) or "",
                        "validate_url_literal",
                    )
            elif not allow_private:
                resolved = DataFabricSecurity._resolve_all(hostname)
                if not resolved:
                    logger.warning(
                        f"Unable to resolve hostname '{hostname}' for SSRF check; "
                        f"private-IP gate will still apply if it later resolves."
                    )
                for ip_str in resolved:
                    if _is_blocked_ip(ip_str) and _trusted_private_entry(
                        hostname_lower,
                        ip_str,
                        honor_trusted_private=honor_trusted_private,
                    ) is None:
                        raise DataFabricSecurityError(
                            f"SSRF Protection: hostname '{hostname}' resolves to blocked IP '{ip_str}'"
                        )
                    if _is_blocked_ip(ip_str):
                        _audit_trusted_private_allow(
                            hostname_lower,
                            ip_str,
                            _trusted_private_entry(
                                hostname_lower,
                                ip_str,
                                honor_trusted_private=honor_trusted_private,
                            ) or "",
                            "validate_url_resolve",
                        )
            return url

        if not allow_private:
            if (
                hostname_lower in BLOCKED_HOSTNAMES
                or hostname_lower.endswith(".local")
                or hostname_lower.endswith(".internal")
            ):
                raise DataFabricSecurityError(f"SSRF Protection: Access to hostname '{hostname}' is blocked")

            # If the host is a literal IP, check it directly; otherwise resolve
            # every A/AAAA record and block if ANY resolves to a private range.
            # gethostbyname is IPv4-only and silently ignored IPv6 loopback (::1)
            # and IPv4-mapped addresses — getaddrinfo covers all families.
            literal = DataFabricSecurity._try_parse_ip(hostname)
            if literal is not None:
                if _is_blocked_ip(literal) and _trusted_private_entry(
                    hostname_lower,
                    literal,
                    honor_trusted_private=honor_trusted_private,
                ) is None:
                    raise DataFabricSecurityError(
                        f"SSRF Protection: Access to private IP '{hostname}' is blocked"
                    )
                if _is_blocked_ip(literal):
                    _audit_trusted_private_allow(
                        hostname_lower,
                        literal,
                        _trusted_private_entry(
                            hostname_lower,
                            literal,
                            honor_trusted_private=honor_trusted_private,
                        ) or "",
                        "validate_url_literal",
                    )
            else:
                resolved = DataFabricSecurity._resolve_all(hostname)
                if not resolved:
                    raise DataFabricSecurityError(
                        f"SSRF Protection: unable to resolve hostname '{hostname}'"
                    )
                for ip_str in resolved:
                    if _is_blocked_ip(ip_str):
                        # 公开数据源的 fake-ip 代理豁免（见 _PUBLIC_DATA_HOSTS 块注释）：
                        # 白名单主机 + fake-ip 段 → 放行；真私网仍拦截。
                        if _public_source_fake_ip_allowed(hostname_lower, ip_str):
                            continue
                        # 受信私网目标（R5 配置出口）：命中白名单 → 放行 + 审计。
                        entry = _trusted_private_entry(
                            hostname_lower,
                            ip_str,
                            honor_trusted_private=honor_trusted_private,
                        )
                        if entry is not None:
                            _audit_trusted_private_allow(
                                hostname_lower, ip_str, entry, "validate_url_resolve"
                            )
                            continue
                        raise DataFabricSecurityError(
                            f"SSRF Protection: hostname '{hostname}' resolves to "
                            f"blocked private IP '{ip_str}'"
                        )

        return url

    @staticmethod
    def validated_hostaddrs(host: str, allow_private: bool = False, fake_ip_exempt: bool = False) -> list[str]:
        """Return the IPs from one lookup that passed the same gate as ``validate_url``.

        PostGIS must pass these as libpq ``hostaddr`` and keep the original
        hostname in ``host``. A second lookup would reopen the DNS-rebinding
        window this pre-flight check cannot close by itself.

        ``fake_ip_exempt=True``（R1 收口，2026-12-19）：公开数据源 fake-ip 代理
        豁免与 ``validate_url`` 同口径 —— 白名单主机解析到 fake-ip 段放行
        （钉扎目标即 fake-ip 地址本身，透明代理按假地址拦截转发）。
        """
        if not host or not isinstance(host, str):
            raise DataFabricSecurityError("SSRF Protection: missing database host")
        bare = host.strip()
        if bare.startswith("[") and bare.endswith("]"):
            bare = bare[1:-1]
        if not bare:
            raise DataFabricSecurityError("SSRF Protection: missing database host")
        hostname_lower = bare.lower()
        # allow_private may admit RFC1918, but never metadata hostnames or IPs
        # (including 6to4 / NAT64 wrappers). Call this even for literal IPs so
        # PostGIS hostaddr cannot pin a cloud IMDS address.
        if allow_private:
            _assert_not_metadata(bare)
        elif (
            hostname_lower in BLOCKED_HOSTNAMES
            or hostname_lower.endswith(".local")
            or hostname_lower.endswith(".internal")
        ):
            raise DataFabricSecurityError(
                f"SSRF Protection: Access to hostname '{bare}' is blocked"
            )
        literal = DataFabricSecurity._try_parse_ip(bare)
        if literal is not None:
            if not allow_private and _is_blocked_ip(literal):
                raise DataFabricSecurityError(
                    f"SSRF Protection: Access to private IP '{bare}' is blocked"
                )
            return [literal]
        resolved = DataFabricSecurity._resolve_all(bare)
        if not resolved:
            raise DataFabricSecurityError(
                f"SSRF Protection: unable to resolve hostname '{bare}'"
            )
        deduped: list[str] = []
        for ip_str in resolved:
            if ip_str not in deduped:
                deduped.append(ip_str)
        if not allow_private:
            for ip_str in deduped:
                if _is_blocked_ip(ip_str) and not (
                    fake_ip_exempt and _public_source_fake_ip_allowed(bare.lower(), ip_str)
                ):
                    raise DataFabricSecurityError(
                        f"SSRF Protection: hostname '{bare}' resolves to "
                        f"blocked private IP '{ip_str}'"
                    )
        else:
            # Re-check the addresses this function will actually return so a
            # second DNS lookup cannot reopen a metadata-rebinding window.
            for ip_str in deduped:
                if _is_metadata_ip(ip_str):
                    raise DataFabricSecurityError(
                        f"SSRF Protection: metadata address '{ip_str}' is blocked"
                    )
        return deduped

    @staticmethod
    def _try_parse_ip(host: str) -> Optional[str]:
        try:
            ipaddress.ip_address(host)
            return host
        except ValueError:
            return None

    @staticmethod
    def _resolve_all(hostname: str) -> list:
        """Resolve all A/AAAA records for a hostname; return [] on failure."""
        try:
            infos = socket.getaddrinfo(hostname, None)
        except socket.gaierror:
            return []
        ips = []
        for family, _type, _proto, _canon, sockaddr in infos:
            ip_str = sockaddr[0]
            # Strip IPv6 scope id if present (e.g. fe80::1%eth0).
            if "%" in ip_str:
                ip_str = ip_str.split("%", 1)[0]
            ips.append(ip_str)
        return ips

    @staticmethod
    def redact_url(url: Optional[str]) -> Optional[str]:
        """Strip authority userinfo from an absolute ``scheme://`` URL.

        ``postgres://user:pass@host/db`` connection strings and HTTP URLs with
        embedded tokens were returned verbatim in source egress responses
        (list/get/create). The userinfo never needs to reach the client.
        Preserve everything else, including IPv6 brackets and malformed legacy
        host/port values: egress redaction must not validate or normalize URLs.
        Non-URLs and URLs without authority userinfo are returned unchanged.
        #2233：query 中凭证类参数的**值**一并打码（键名/结构保留）。
        """
        if not url or not isinstance(url, str):
            return url
        # Read the raw authority instead of hostname/port properties: urlparse
        # can reject invalid brackets, .port can raise, and .hostname drops IPv6
        # brackets. Recognize urlparse's ignored C0 prefix and tabs/CR/LF
        # without normalizing the original text or skipping its credentials.
        match = re.match(
            r"^([\x00-\x20]*[a-zA-Z][a-zA-Z0-9+.\t\r\n-]*:"
            r"[\t\r\n]*/[\t\r\n]*/)([^/?#]*)",
            url,
        )
        if not match or "@" not in match.group(2):
            return DataFabricSecurity._redact_query_values(url)
        hostport = match.group(2).rsplit("@", 1)[1]
        return DataFabricSecurity._redact_query_values(
            match.group(1) + hostport + url[match.end():])

    @staticmethod
    def redact_urls_in_text(text: Optional[str]) -> Optional[str]:
        """F297：脱敏散文消息中内嵌的 URL（redact_url 只处理整串为 URL 的情况）。"""
        if not text or not isinstance(text, str):
            return text
        return re.sub(
            r"[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s'\"<>]+",
            lambda m: DataFabricSecurity.redact_url(m.group(0)) or m.group(0),
            text,
        )

    # F219：查询结果 metadata 可携带嵌套 URL；出口递归脱敏（URL 凭证/敏感键）。
    _METADATA_SENSITIVE_KEY_RE = re.compile(
        r"(?i)(token|secret|passw|signature|credential|authorization|"
        r"api[_-]?key|access[_-]?key|private[_-]?key|session[_-]?token|cookie|"
        r"(?:^|[_-])auth(?:$|[_-])|(?:^|[_-])pwd(?:$|[_-]))"
    )

    @classmethod
    def sanitize_metadata(cls, value: Any) -> Any:
        """Recursively redact credentials embedded in metadata (F219).

        Builds a copy: strings pass through ``redact_url`` (userinfo + sensitive
        query values); dicts/lists recurse; credential-shaped dict keys are
        masked regardless of value type. Non-URL strings are unchanged.
        """
        def _walk(item: Any) -> Any:
            if isinstance(item, dict):
                out: Dict[str, Any] = {}
                for key, val in item.items():
                    if isinstance(key, str) and cls._METADATA_SENSITIVE_KEY_RE.search(key):
                        out[key] = "********"
                    else:
                        out[key] = _walk(val)
                return out
            if isinstance(item, list):
                return [_walk(v) for v in item]
            if isinstance(item, tuple):
                return [_walk(v) for v in item]
            if isinstance(item, str):
                return DataFabricSecurity.redact_url(item)
            return item

        return _walk(value)

    @staticmethod
    def sanitize_profile_dict(profile_dict: Dict[str, Any]) -> Dict[str, Any]:
        """Redacts credentials before returning a profile to LLM or frontend.

        Recurses into nested dicts (``options``, ``credentials``, …) so that a
        password supplied via ``options={"password": ...}`` — the path used by
        ``create_data_source`` (its signature has no top-level password field) —
        is redacted too. The previous shallow redaction left ``options.password``
        in plaintext on every egress response. Recurse through lists too and
        strip URL userinfo from string values, including the ``url``,
        ``endpoint`` and ``endpoint_url`` aliases emitted by ConnectionProfile.
        Build a copy: stored credentials must remain usable by the adapters.
        """
        # 审计 F-2（ADR-0094 §10）：补齐常见凭证键（Authorization/x-api-key/
        # apikey/passwd/pwd/private_key/client_secret）；headers 子树整体视为
        # 敏感（认证头无法穷举键名）。
        sensitive_keys = {
            "password", "secret", "secret_key", "token", "api_key", "access_key",
            "credential", "authorization", "auth", "x-api-key", "apikey",
            # Wave 15 审计近形键补齐：连字符形 "api-key"（原集只有 x-api-key /
            # 下划线形 api_key/apikey，裸 {"api-key": …} 会原样外泄）。
            "api-key",
            "passwd", "pwd", "private_key", "client_secret", "session_token",
            "cookie",
        }
        header_subtrees = {"headers", "http_headers"}

        def _redact(value: Any) -> Any:
            if isinstance(value, dict):
                out: Dict[str, Any] = {}
                for k, v in value.items():
                    key_l = str(k).lower()
                    # headers 子树整体敏感：Cookie/Set-Cookie/自定义认证头无法穷举键名。
                    if key_l in header_subtrees or any(s in key_l for s in sensitive_keys):
                        out[k] = "********"
                    else:
                        out[k] = _redact(v)
                return out
            if isinstance(value, list):
                return [_redact(v) for v in value]
            if isinstance(value, str):
                return DataFabricSecurity.redact_url(value)
            return value

        return _redact(profile_dict)

    @staticmethod
    def parse_safe_xml(xml_content: bytes) -> "ET.Element":
        """
        XXE Defense: Safe XML parser for WFS / WMS GetCapabilities payloads.

        Uses defusedxml, which disables external entity resolution, DTD retrieval,
        and entity expansion by default. The previous stdlib ElementTree path
        expanded internal entities and relied on a bypassable DOCTYPE/ENTITY
        regex strip.
        """
        try:
            # `ET` is bound to defusedxml.ElementTree at import time (with a
            # stdlib fallback that is itself defused via defuse_stdlib below), so
            # this is NOT the vulnerable stdlib fromstring bandit's B314 flags.
            return ET.fromstring(xml_content)  # nosec B314
        except Exception as e:
            logger.error(f"Failed to parse XML safely: {e}")
            raise DataFabricSecurityError(f"Malformed or unsafe XML payload: {e}")


# ── HTTP client SSRF hardening ──────────────────────────────────────
#
# validate_url() is a *pre-flight* gate: it runs once on the URL the user
# registered. The original adapters then handed the URL to a plain
# ``requests.Session`` with the default ``allow_redirects=True``. ``requests``
# follows redirects internally and never re-validated the ``Location`` target,
# so a registered public host that answered ``302 → http://169.254.169.254/``
# was followed straight into the cloud metadata service (redirect-SSRF P0).
#
# Mitigation: ``SSRFSafeHTTPAdapter`` re-runs ``validate_url`` inside ``send()``
# on *every* request. Because ``requests`` re-invokes the mounted adapter for
# each redirect hop, every redirect target is re-validated against the same
# SSRF policy (private IPs, loopback, metadata, ULA/link-local, IPv4-mapped
# IPv6). Each direct urllib3 connection resolves, validates and pins its own
# numeric address while preserving the original hostname for TLS verification.
# No process-global resolver mutation is needed. Native GDAL /vsicurl is a
# separate transport and remains governed by deployment network isolation.


class _SafeConnectionMixin:
    """Pin only this connection to a vetted address; preserve the TLS hostname."""

    #: 是否认 ``NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`` 出口（见
    #: ``_trusted_private_entry``）；由 ``_safe_pool_classes`` 按连接类注入。
    _honor_trusted_private: bool = True

    def _new_conn(self) -> socket.socket:
        original_host = self._dns_host
        try:
            infos = socket.getaddrinfo(original_host, self.port, 0, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise DataFabricSecurityError(f"Unable to resolve hostname '{original_host}'") from exc
        blocked = getattr(self, "_ip_blocked", _is_blocked_ip)

        def _blocked_here(ip_str: str) -> bool:
            if not blocked(ip_str):
                return False
            # 公开数据源的 fake-ip 代理豁免（与 validate_url 同口径）：
            # 白名单主机 + fake-ip 段 → 放行；真私网仍拦截。
            if _public_source_fake_ip_allowed(original_host.lower(), ip_str):
                return False
            # 受信私网目标（R5 配置出口，与 aiohttp 侧 SafeResolver 同口径）：
            # 命中 NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS → 放行 + 审计。
            entry = _trusted_private_entry(
                original_host.lower(),
                ip_str,
                honor_trusted_private=self._honor_trusted_private,
            )
            if entry is not None:
                _audit_trusted_private_allow(original_host.lower(), ip_str, entry, "requests_mixin")
                return False
            return True

        if not infos or any(_blocked_here(info[4][0].split("%", 1)[0]) for info in infos):
            raise DataFabricSecurityError(f"SSRF Protection: blocked DNS result for '{original_host}'")
        last_error = None
        for info in infos:
            self._dns_host = info[4][0]
            try:
                # urllib3 connects to the numeric address using the original
                # destination port. HTTPS.connect sees the restored hostname
                # for SNI/certificate verification after this method returns.
                return super()._new_conn()
            except OSError as exc:
                last_error = exc
            finally:
                self._dns_host = original_host
        raise last_error


async def safe_fsspec_http_client(*, allow_private: bool = False, **kwargs: Any) -> Any:
    """fsspec HTTP sessions validate the actual DNS answers used to connect.

    Callers disable redirects separately so a new target never bypasses the
    initial URL/egress gate. A connector owns its resolver for this session.
    fake-ip 豁免与预检门 / requests 侧 mixin 同口径（独立 review P1-1，
    2026-12-19）：否则 fake-ip 代理部署下白名单公开源「预检过、连接挂」。
    """
    import aiohttp

    kwargs["connector"] = ssrf_safe_tcp_connector(
        allow_private=allow_private, fake_ip_exempt=True
    )
    return aiohttp.ClientSession(**kwargs)


def _safe_pool_classes(
    ip_blocked: Callable[[str], bool] = _is_blocked_ip,
    honor_trusted_private: bool = True,
) -> dict[str, type]:
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    class SafeHTTPConnection(_SafeConnectionMixin, HTTPConnection):
        _ip_blocked = staticmethod(ip_blocked)
        _honor_trusted_private = honor_trusted_private

    class SafeHTTPSConnection(_SafeConnectionMixin, HTTPSConnection):
        _ip_blocked = staticmethod(ip_blocked)
        _honor_trusted_private = honor_trusted_private

    class SafeHTTPPool(HTTPConnectionPool):
        ConnectionCls = SafeHTTPConnection

    class SafeHTTPSPool(HTTPSConnectionPool):
        ConnectionCls = SafeHTTPSConnection

    return {"http": SafeHTTPPool, "https": SafeHTTPSPool}


class SSRFSafeHTTPAdapter(requests.adapters.HTTPAdapter):
    """``requests`` HTTPAdapter that enforces SSRF policy on every send.

    Mount on both ``http://`` and ``https://`` (see ``make_safe_session``) so
    initial requests AND every redirect hop are validated.
    """

    def __init__(
        self,
        *args: Any,
        allow_private: bool = False,
        honor_trusted_private: bool = True,
        **kwargs: Any,
    ) -> None:
        self._allow_private = allow_private
        self._honor_trusted_private = honor_trusted_private
        super().__init__(*args, **kwargs)

    def _ip_predicate(self) -> Callable[[str], bool]:
        return _is_metadata_ip if self._allow_private else _is_blocked_ip

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = _safe_pool_classes(
            self._ip_predicate(), honor_trusted_private=self._honor_trusted_private
        )

    def proxy_manager_for(self, proxy: str, **proxy_kwargs: Any) -> Any:
        manager = super().proxy_manager_for(proxy, **proxy_kwargs)
        manager.pool_classes_by_scheme = _safe_pool_classes(
            self._ip_predicate(), honor_trusted_private=self._honor_trusted_private
        )
        return manager

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        url = getattr(request, "url", None)
        if url:
            from requests.utils import select_proxy

            if not self._allow_private and select_proxy(str(url), kwargs.get("proxies") or {}):
                raise DataFabricSecurityError(
                    "SSRF guarded data connections require direct transport; "
                    "proxy-side DNS cannot be validated by the application"
                )
            # ADR-0202：egress 守卫先于 SSRF 校验——离线/内网部署下出网
            # 是策略拒绝（typed AirGappedEgressError），必须先于"可达性"
            # 检查给出正确失败语义。requests 对每跳 redirect 重挂 adapter，
            # redirect 目标同样过守卫。unrestricted（cloud 默认）走快速
            # 路径：仅一次缓存策略查询 + 模式比较，无 URL 解析开销。
            from app.core.egress import assert_egress_allowed, current_policy

            if current_policy().mode == "allowlist":
                assert_egress_allowed(str(url), dependency_id="data_fabric")
            DataFabricSecurity.validate_url(
                url,
                allow_private=self._allow_private,
                honor_trusted_private=self._honor_trusted_private,
            )

        return super().send(request, **kwargs)


class SSRFSafeSyncTransport(httpx.HTTPTransport):
    """``httpx`` 同步传输层的连接期钉扎（残余 R1 收口，2026-12-19）。

    ``_SafeConnectionMixin`` 的 httpx 对应物。httpx/httpcore 1.x 没有 aiohttp
    式 resolver 注入点（DNS 在 httpcore 连接内部 ``socket.getaddrinfo``），
    本传输层在每次请求发出前用 ``validated_hostaddrs``（同一道 SSRF 门，
    ``fake_ip_exempt`` 同口径）解析并校验**一次**，把请求 target 改写为已
    校验的数值 IP —— httpcore 连接期不再自行解析，预检后重绑定窗口关闭：

    - TLS 身份经 httpcore ``sni_hostname`` 扩展保留原主机名（SNI + 证书
      校验都看主机名，httpcore 1.0 sync/connection.py 原生支持）；
    - Host 头在 ``httpx.Request`` 构造期生成，改写 url 不会再生 —— 原主机名
      天然保留；``Response.url`` 委托 ``request.url``，finally 恢复后
      调用方看到的仍是原始 URL；
    - 多地址逐个尝试：连接失败降级下一个已校验地址（与 requests 侧 mixin
      同语义）；全部失败抛最后一个 ``httpx.ConnectError/ConnectTimeout``。
    """

    def __init__(self, *, allow_private: bool = False, fake_ip_exempt: bool = True, **kwargs: Any) -> None:
        self._allow_private = allow_private
        self._fake_ip_exempt = fake_ip_exempt
        super().__init__(**kwargs)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        original_url = request.url
        original_host = original_url.host
        if not original_host:
            return super().handle_request(request)
        vetted = DataFabricSecurity.validated_hostaddrs(
            original_host,
            allow_private=self._allow_private,
            fake_ip_exempt=self._fake_ip_exempt,
        )
        if DataFabricSecurity._try_parse_ip(original_host) is not None:
            # 字面量 IP：URL 已是数值地址（无 DNS 可重绑），门在上面已过。
            return super().handle_request(request)
        last_error: Exception | None = None
        for ip in vetted:
            # TLS 身份保留原主机名；sni_hostname 每次尝试重设（幂等）。
            request.extensions = {**request.extensions, "sni_hostname": original_host}
            request.url = original_url.copy_with(host=ip)
            try:
                return super().handle_request(request)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                last_error = exc
            finally:
                request.url = original_url
        if last_error is None:  # pragma: no cover -- vetted 非空（validated_hostaddrs 保证）
            raise RuntimeError("unreachable: no connect attempt recorded")
        raise last_error


def safe_httpx_get(
    url: str,
    *,
    params: Optional[Mapping[str, Any]] = None,
    timeout: Any = 15.0,
    headers: Optional[Mapping[str, str]] = None,
    allow_private: bool = False,
    **kwargs: Any,
) -> Any:
    """validate_url 预检 + 解析后固定地址的同步 httpx GET（残余 R1 收口）。

    语义与异步栈同口径：``validate_url``（egress / 主机名 / 私网预检）→
    ``validated_hostaddrs`` 唯一权威解析（含 fake-ip 豁免）→ 连接期以已
    校验地址建连（``SSRFSafeSyncTransport``）。两次解析都在同一道门内，
    第二次（连接期）不可能绕过校验 —— 伪 DNS 两次给出不同答案时，
    连接目标始终是已校验清单，私网答案直接拒绝。

    与 aiohttp 栈同款：不出环境代理（直连）—— 代理侧 DNS 无法由应用校验
    （``SSRFSafeHTTPAdapter`` 对 proxy 的拒绝同语义）。
    """
    DataFabricSecurity.validate_url(url, allow_private=allow_private)
    transport = SSRFSafeSyncTransport(allow_private=allow_private, fake_ip_exempt=True)
    kwargs.setdefault("follow_redirects", False)  # 独立 review P2-3：redirect 每跳
    # 重进 transport（SSRF 门逐跳生效），但 egress policy 只查首跳 URL——
    # 与 requests 侧 no-redirect stream 同款，默认禁用；调用方显式传入才开启。
    with httpx.Client(transport=transport) as client:
        return client.get(url, params=params, timeout=timeout, headers=headers, **kwargs)


def make_safe_session(allow_private: bool = False,
                      rate_limit: Optional[tuple[str, int]] = None, *,
                      honor_trusted_private: bool = True) -> requests.Session:
    """Return a ``requests.Session`` whose every request (incl. redirects) is
    SSRF-validated. Adapters MUST use this instead of a bare ``requests.Session``.

    ``honor_trusted_private=False``（keyword-only，默认 True = 既有行为）：
    本会话不认 ``NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`` 出口——预检、
    逐跳与连接期钉扎三处同口径。给**用户提供的**目标地址（workflow 通知
    webhook）用；数据源自托管端点保持默认。

    G3D-V2-A A5（#1771 D11 清偿）：``rate_limit=(key, rpm)`` 给**每一次出站
    HTTP 往返**（含重定向的每一跳 —— requests 的 resolve_redirects 逐跳经
    ``session.send``，不经 ``session.request``，评审 P2 修正）挂滑动窗限流，
    超限抛 ``SourceRateLimitedError``（typed，绝不静默抓取）。键建议带
    source_id（如 ``"outbound:<source_id>"``），配额来自
    SourceDefinition.QuotaDecl 或 operator 配置 —— 摄入方（adapter 构造处）
    负责传入；未传 = 不限流（既有行为），接线进度见
    planning/g3dv2-a-geo-data-supply/RISKS.md。
    """
    session = requests.Session()
    adapter = SSRFSafeHTTPAdapter(
        allow_private=allow_private, honor_trusted_private=honor_trusted_private)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    if rate_limit is not None:
        from app.services.data_fabric.errors import SourceRateLimitedError
        from app.services.data_fabric.tile_rate_limiter import check_rate

        key, rpm = rate_limit
        _orig_send = session.send

        def _rate_limited_send(request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
            allowed, retry_after = check_rate(f"outbound:{key}", int(rpm))
            if not allowed:
                raise SourceRateLimitedError(
                    f"outbound rate limit ({rpm}/min) exceeded for source "
                    f"'{key}'; retry after {retry_after}s"
                )
            return _orig_send(request, **kwargs)

        session.send = _rate_limited_send
    return session


# 解压后字节上限下限（防止配置归零）。stream 读取逐块累计，超限即断流——
# 压缩炸弹在解析之前就被拒（审计 F-3 / ADR-0094 §10）。
_MIN_HTTP_BODY_CAP = 16 * 1024 * 1024


def bounded_get(session: requests.Session, url: str, *, params: Optional[Mapping[str, Any]] = None,
                timeout: Any = 15, max_bytes: Optional[int] = None,
                headers: Optional[Mapping[str, str]] = None,
                deadline_s: Optional[float] = None) -> bytes:
    """流式 + 有界 GET：Content-Length 预检 + 解压后逐块字节上限 + 总墙钟。

    返回 ``bytes``；超限抛 ``SourceBadResponseError``，总墙钟超时抛
    ``SourceTimeoutError``（均为 typed）。所有 HTTP adapter 的 GET 都应经此
    （禁止裸 ``resp.content``）。``deadline_s`` 缺省取全局
    ``total_query_timeout()``（慢滴源不得长期占用 worker）。
    """
    from app.services.data_fabric.errors import SourceBadResponseError, SourceTimeoutError
    from app.services.data_fabric.limits import max_response_bytes, total_query_timeout

    cap = max_bytes or max(max_response_bytes(), _MIN_HTTP_BODY_CAP)
    overall_deadline_s = (
        float(total_query_timeout()) if deadline_s is None
        else max(float(deadline_s), 0.0)
    )
    deadline_at = time.monotonic() + overall_deadline_s
    resp = session.get(
        url, params=params, timeout=timeout, stream=True,
        headers=headers, allow_redirects=True,
    )
    try:
        resp.raise_for_status()
    except Exception:
        # 4xx/5xx：stream=True 的响应体未读，必须先 close 把连接还回池，
        # 否则同 host 反复失败后新请求会卡在池上（Content-Length 分支同理）。
        resp.close()
        raise
    content_length = resp.headers.get("Content-Length")
    if content_length and content_length.isdigit() and int(content_length) > cap:
        resp.close()
        raise SourceBadResponseError(
            f"response Content-Length {content_length} exceeds cap {cap}",
            details={"content_length": int(content_length), "cap": cap},
        )
    chunks = []
    total = 0
    try:
        # F302：复用 read1 + 总墙钟迭代器（iter_content 攒满大块才返回，防不住慢滴）。
        # 保留 deadline_at 预检兼容 deadline_s=0 的立即超时语义。
        if time.monotonic() > deadline_at and overall_deadline_s <= 0:
            raise SourceTimeoutError(
                f"response exceeded overall deadline ({overall_deadline_s:.1f}s)",
                details={"deadline_s": overall_deadline_s, "bytes_so_far": 0},
            )
        for chunk in iter_bounded_response_chunks(
            resp, deadline_s=overall_deadline_s, chunk_size=256 * 1024
        ):
            total += len(chunk)
            if total > cap:
                raise SourceBadResponseError(
                    f"decompressed response exceeded cap {cap}",
                    details={"cap": cap, "bytes_so_far": total},
                )
            chunks.append(chunk)
    finally:
        resp.close()
    return b"".join(chunks)


def _tighten_raw_socket_timeout(raw: Any, remaining_s: float, cap_s: Optional[float]) -> None:
    """尽力把底层 socket 读超时收紧到剩余总预算内（best-effort，不抛异常）。"""
    budget = max(min(remaining_s, cap_s if cap_s is not None else remaining_s), 0.05)
    for candidate in (
        lambda: raw._fp.fp.raw._sock,
        lambda: raw._fp.fp._sock,
        lambda: raw._sock,
    ):
        try:
            sock = candidate()
            if sock is not None and hasattr(sock, "settimeout"):
                sock.settimeout(budget)
                return
        except Exception:  # noqa: BLE001 — 测试桩或已关闭 socket 时静默跳过
            continue


def iter_bounded_response_chunks(
    resp: Any,
    *,
    deadline_s: float,
    chunk_size: int = 64 * 1024,
    sock_timeout_cap: Optional[float] = None,
) -> Iterator[bytes]:
    """带**总墙钟**的响应体分块迭代器（F302 慢滴防护）。

    - 真实 ``urllib3`` 响应（类上定义 ``read1``）走 ``resp.raw.read1``：
      ``iter_content(chunk_size=N)`` 会阻塞攒满 N 字节才返回，慢滴源（每
      29s 滴 1 字节）可让调用方数小时拿不到一块、永不触发循环内检查；
      ``read1`` 每次底层到达即返回，逐次检查 ``time.monotonic()``，并把
      底层 socket 读超时收紧到剩余预算内。
    - 测试桩 / 自定义响应（无 ``raw.read1``）回退 ``resp.iter_content``，
      每块仍检查总墙钟，兼容既有 fake session。
    - 超墙钟抛 typed ``SourceTimeoutError``；调用方负责在 ``finally`` 中
      ``resp.close()`` 关闭底层 socket 硬中断阻塞读。
    """
    from app.services.data_fabric.errors import SourceTimeoutError

    budget_s = max(float(deadline_s), 0.0)
    deadline_at = time.monotonic() + budget_s

    def _check() -> None:
        now = time.monotonic()
        if now >= deadline_at:
            raise SourceTimeoutError(
                f"response exceeded overall deadline ({budget_s:.1f}s)",
                details={"deadline_s": budget_s, "elapsed_s": round(now - (deadline_at - budget_s), 3)},
            )

    def _timeout_from(exc: BaseException) -> SourceTimeoutError:
        return SourceTimeoutError(
            f"stream read timed out within overall deadline ({budget_s:.1f}s): {type(exc).__name__}",
            details={"deadline_s": budget_s},
        )

    raw = getattr(resp, "raw", None)
    if raw is not None and hasattr(type(raw), "read1"):
        while True:
            _check()
            remaining = deadline_at - time.monotonic()
            _tighten_raw_socket_timeout(raw, remaining, sock_timeout_cap)
            try:
                chunk = raw.read1(chunk_size, decode_content=True)
            except Exception as exc:  # noqa: BLE001 — 区分超时与连接错误
                if time.monotonic() >= deadline_at or isinstance(
                    exc, (TimeoutError, socket.timeout, requests.exceptions.Timeout)
                ) or type(exc).__name__ in ("ReadTimeoutError", "ConnectTimeoutError"):
                    raise _timeout_from(exc) from exc
                raise
            if not chunk:
                break
            _check()
            yield chunk
        return

    try:
        it = resp.iter_content(chunk_size=chunk_size)
        for chunk in it:
            _check()
            if chunk:
                yield chunk
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, SourceTimeoutError):
            raise
        if time.monotonic() >= deadline_at or isinstance(exc, requests.exceptions.Timeout):
            raise _timeout_from(exc) from exc
        raise


def safe_json_get(session: requests.Session, url: str, *, params: Optional[Mapping[str, Any]] = None,
                  timeout: Any = 15, max_bytes: Optional[int] = None,
                  headers: Optional[Mapping[str, str]] = None,
                  deadline_s: Optional[float] = None) -> Any:
    """bounded_get + JSON 解析（depth/size 由字节上限间接约束）。"""
    import json as _json

    body = bounded_get(session, url, params=params, timeout=timeout,
                       max_bytes=max_bytes, headers=headers,
                       deadline_s=deadline_s)
    return _json.loads(body.decode("utf-8", errors="strict"))


def _configured_sqlite_db_path() -> Optional[str]:
    """Resolved path of the configured sqlite ``DATABASE_URL`` file, if any.

    SEC-01 residual: with the default dev/self-host config the platform
    database is ``sqlite:///./data/webgis.db`` and the default
    ``DATA_FABRIC_LOCAL_FILE_ROOTS`` (``./data``) *contains* it — passing the
    roots to the adapters is not enough to stop credential/session exfiltration.
    Postgres deployments resolve to ``None`` (no local file to protect).
    """
    try:
        from app.core.config import settings

        url = str(getattr(settings, "DATABASE_URL", "") or "")
    except Exception:  # noqa: BLE001 — the guard must not fail open on config errors
        return None
    if "sqlite" not in url or ":///" not in url:
        return None
    raw = url.split(":///", 1)[1]
    # Inspect the raw URI (including query) first so in-memory URLs such as
    # ``sqlite:///:memory:`` or ``...?mode=memory`` stay inert.
    if not raw or raw.startswith(":memory:") or "mode=memory" in raw:
        return None
    # Strip URI query and fragment before resolving. SQLAlchemy URLs often
    # carry ``?check_same_thread=False``; leaving that on the path made
    # Path.resolve() miss the real database file and disabled the guard.
    raw = raw.split("#", 1)[0].split("?", 1)[0]
    if not raw:
        return None
    try:
        from pathlib import Path

        return str(Path(raw).expanduser().resolve())
    except OSError:
        return None


def _is_under(child: str, parent: str) -> bool:
    """Path containment that is separator- and case-correct on Windows too.

    The previous ``startswith(parent + "/")`` check failed on Windows: resolved
    paths use ``\\``, so in-root paths were rejected and POSIX sensitive-dir
    prefixes never matched at all.
    """
    if not parent:
        return False
    from pathlib import Path

    try:
        Path(child).relative_to(Path(parent))
        return True
    except ValueError:
        return False


def resolve_safe_local_path(path: str, allowed_roots: Optional[Iterable[str]] = None,
                            max_bytes: Optional[int] = None) -> Path:
    """Validate a local file path for adapter reads (Section 44).

    Defenses (defense-in-depth — the public REST API already blocks bare/file:
    paths at ``validate_url``):
    - rejects empty / non-string paths;
    - canonicalizes via realpath (collapses ``..`` and resolves symlinks);
    - blocks reads under sensitive system dirs (``/etc``, ``/proc``, ``~/.ssh``…);
    - when ``allowed_roots`` is provided, the real path must be under one of
      them (blocks symlink escape beyond the intended directory);
    - optional file-size cap.

    Raises ``DataFabricSecurityError`` on violation; returns the resolved
    ``pathlib.Path`` otherwise.
    """
    from pathlib import Path

    if not path or not isinstance(path, str):
        raise DataFabricSecurityError("empty or invalid local file path")
    if not allowed_roots:
        raise DataFabricSecurityError("local file access requires nonempty allowed roots")
    raw = Path(path)
    real = raw.resolve() if raw.is_absolute() else (Path.cwd() / raw).resolve()
    real_str = str(real)

    # Always block sensitive system locations + the user's SSH dir.
    home_ssh = str(Path.home() / ".ssh")
    blocked = list(SENSITIVE_SYSTEM_DIRS) + [home_ssh]
    for sens in blocked:
        if _is_under(real_str, sens):
            raise DataFabricSecurityError(
                f"local file path '{path}' is in a blocked system directory"
            )

    # SEC-01 residual: never serve the configured sqlite platform DB (or its
    # WAL/SHM/journal sidecars, which carry the same rows) through an adapter,
    # even when it sits inside an allowed root such as the default ``./data``.
    db_path = _configured_sqlite_db_path()
    if db_path:
        db_norm = db_path.casefold()
        real_norm = real_str.casefold()
        if (
            _is_under(real_str, db_path)
            or real_norm.startswith(db_norm + "-")
            or real_norm.startswith(db_norm + ".")
        ):
            raise DataFabricSecurityError(
                f"local file path '{path}' is the platform database (blocked)"
            )

    if allowed_roots:
        roots = []
        for r in allowed_roots:
            rp = Path(r).expanduser()
            roots.append(str(rp.resolve()))
        if not any(_is_under(real_str, rr) for rr in roots if rr):
            raise DataFabricSecurityError(
                f"local file path '{path}' escapes the allowed roots"
            )

    if max_bytes is not None and real.exists() and real.is_file():
        size = real.stat().st_size
        if size > max_bytes:
            raise DataFabricSecurityError(
                f"local file '{path}' size {size} exceeds limit {max_bytes}"
            )
    return real


def _local_file_roots_from_settings() -> list[str]:
    """Resolve the configured local-file roots list from settings (helper for adapters)."""
    from app.core.config import settings

    raw = getattr(settings, "DATA_FABRIC_LOCAL_FILE_ROOTS", "") or ""
    return [r.strip() for r in raw.split(",") if r.strip()]


def _local_file_max_bytes_from_settings() -> int:
    from app.core.config import settings

    return int(getattr(settings, "DATA_FABRIC_LOCAL_FILE_MAX_BYTES", 1024 * 1024 * 1024))


def ensure_same_origin_url(candidate: str, base_url: str) -> str:
    """校验 candidate 与 base 同 scheme+host+port（R3-M2/M3 cursor 防护）。

    cursor/next-link 可能被调用方伪造为任意 URL——若直接以其发起携带
    profile 凭证头的请求，会造成凭证外带 / SSRF 代理滥用。不同源抛
    ``SourceBadResponseError``。
    """
    from urllib.parse import urlparse as _urlparse

    from app.services.data_fabric.errors import SourceBadResponseError

    c = _urlparse(str(candidate))
    b = _urlparse(str(base_url))
    c_origin = (c.scheme.lower(), (c.hostname or "").lower(), c.port)
    b_origin = (b.scheme.lower(), (b.hostname or "").lower(), b.port or (443 if b.scheme == "https" else 80))
    if c_origin[0] != b_origin[0] or c_origin[1] != b_origin[1]:
        raise SourceBadResponseError(
            "next-link cursor points to a different origin than the registered source",
            details={"origin": f"{c_origin[0]}://{c_origin[1]}"},
        )
    c_port = c.port or (443 if c.scheme == "https" else 80)
    if c_port != b_origin[2]:
        raise SourceBadResponseError(
            "next-link cursor port differs from the registered source"
        )
    # 同源还不够：cursor 可伪造 POST 到源主机任意路径。注册 endpoint 有路径时，
    # next-link 必须落在该路径前缀下（根路径无法再收紧）。
    base_path = b.path or "/"
    if base_path not in ("", "/"):
        prefix = base_path.rstrip("/")
        cand_path = c.path or "/"
        if cand_path != prefix and not cand_path.startswith(prefix + "/"):
            raise SourceBadResponseError(
                "next-link cursor path is outside the registered endpoint path",
                details={"origin": f"{c_origin[0]}://{c_origin[1]}"},
            )
    return str(candidate)
