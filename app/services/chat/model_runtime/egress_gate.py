"""模型运行时 provider 基址 pinning（ADR-0355 WP2）。

与 ADR-0197 的全局 egress allowlist 是两层不同防线：

- 全局 allowlist 回答「这个部署是否允许出公网/出哪些依赖」；
- 本模块回答「这次 LLM provider 请求是否仍然落在运维配置的 provider
  origin 上」。即使在 unrestricted/cloud 模式下，请求路径、绝对 URL
  或重定向也不得把主机改写到配置外。

运维配置的 ``base_url`` 视为受信来源（含私网/回环自托管 provider）。
例外只有云元数据端点：它们永不构成合法 provider 基址，即使误配也
fail-closed（metadata 防线先于私网豁免，与 ``app.core.egress`` 同清单）。
"""
from __future__ import annotations

from typing import Awaitable, Callable, Tuple

import httpx

REASON_INVALID_PROVIDER_BASE_URL = "invalid_provider_base_url"
REASON_PROVIDER_HOST_MISMATCH = "provider_host_mismatch"
REASON_METADATA_BLOCKED = "metadata_blocked"

#: (scheme, host, port)；port 总是显式化（http=80 / https=443），避免
#: ``https://host`` 与 ``https://host:443`` 被误判为两个 origin。
ProviderOrigin = Tuple[str, str, int]


class ProviderEgressPinningError(RuntimeError):
    """provider origin pinning typed 拒绝（无 URL query / credential 泄漏）。

    ``reason`` 是封闭词表；``expected_origin``/``actual_origin`` 只含
    scheme+host+port，不含路径、query 或 userinfo。
    """

    def __init__(
        self,
        reason: str,
        *,
        expected_origin: str = "",
        actual_origin: str = "",
    ) -> None:
        self.reason = reason
        self.expected_origin = expected_origin
        self.actual_origin = actual_origin
        detail = f"reason={reason}"
        if expected_origin:
            detail += f", expected_origin={expected_origin!r}"
        if actual_origin:
            detail += f", actual_origin={actual_origin!r}"
        super().__init__(
            "LLM provider egress denied by configured-provider pinning "
            f"({detail}); 目标 origin 必须逐字来自运维配置的 provider base_url"
        )


def _format_origin(origin: ProviderOrigin) -> str:
    scheme, host, port = origin
    display_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"{scheme}://{display_host}:{port}"


def _metadata_blocked(host: str) -> bool:
    """云元数据端点判定（主机名子域 + IP 折叠复用 egress 单一清单）。"""
    from app.core.egress import (
        _METADATA_HOSTS,
        _canonical_metadata_host,
        is_metadata_hostname,
    )

    normalized = host.strip("[]").lower().rstrip(".")
    return (
        is_metadata_hostname(normalized)
        or _canonical_metadata_host(normalized) in _METADATA_HOSTS
    )


def _parse_origin(raw: object, *, invalid_reason: str) -> ProviderOrigin:
    try:
        url = httpx.URL(str(raw))
    except Exception as exc:  # noqa: BLE001 — 非法输入统一 fail-closed
        raise ProviderEgressPinningError(invalid_reason) from exc
    scheme = (url.scheme or "").lower()
    host = (url.host or "").lower().rstrip(".")
    if scheme not in ("http", "https") or not host:
        raise ProviderEgressPinningError(invalid_reason)
    port = url.port or (443 if scheme == "https" else 80)
    return scheme, host, int(port)


def canonical_provider_origin(configured_base_url: str) -> ProviderOrigin:
    """解析并校验运维配置的 provider base_url，返回规范化 origin。

    非 http(s)、缺 host 或云元数据端点都在 client 创建前 typed 拒绝；
    私网/回环地址不拒绝（它们正是自托管 provider 的合法部署形态）。
    """
    origin = _parse_origin(
        configured_base_url, invalid_reason=REASON_INVALID_PROVIDER_BASE_URL)
    if _metadata_blocked(origin[1]):
        raise ProviderEgressPinningError(
            REASON_METADATA_BLOCKED,
            actual_origin=_format_origin(origin),
        )
    return origin


def assert_provider_origin_match(
    request_url: object,
    expected: ProviderOrigin,
) -> None:
    """请求 URL 必须仍落在配置 provider origin；否则 typed 拒绝。"""
    try:
        actual = _parse_origin(
            request_url, invalid_reason=REASON_PROVIDER_HOST_MISMATCH)
    except ProviderEgressPinningError as exc:
        raise ProviderEgressPinningError(
            REASON_PROVIDER_HOST_MISMATCH,
            expected_origin=_format_origin(expected),
            actual_origin="<invalid>",
        ) from exc
    if actual != expected:
        raise ProviderEgressPinningError(
            REASON_PROVIDER_HOST_MISMATCH,
            expected_origin=_format_origin(expected),
            actual_origin=_format_origin(actual),
        )


def provider_pinning_hook(
    configured_base_url: str,
) -> Callable[[httpx.Request], Awaitable[None]]:
    """构建 httpx async request hook：把 client 钉在配置 provider origin。

    origin 在 hook 创建时解析一次（base_url 非法/metadata → 立即失败，
    不等到首个请求）。hook 不含凭证、不读 body，只在连接/transport 前比较
    scheme+host+port。
    """
    expected = canonical_provider_origin(configured_base_url)

    async def _hook(request: httpx.Request) -> None:
        assert_provider_origin_match(request.url, expected)

    return _hook
