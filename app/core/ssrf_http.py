"""SSRF 连接期钉扎的 kernel 实现（aiohttp 侧）。

ADR-0216 分层边界要求 ``app.core`` 不得依赖 ``app.services``。#2387 在
``app.core.network.create_client_session`` 挂 SafeResolver 时经函数级懒
import 引入了 core→services（data_fabric.security）回潮边，本模块把该边
的实现原件下沉到 kernel（与 ``app.core.egress`` 同纪律：顶层只 import
标准库 + aiohttp 函数级懒加载），``app/services/data_fabric/security.py``
改为再导出以保持既有 import face。

原件清单（自 data_fabric/security.py 平移，实现零改动）：
``DataFabricSecurityError`` / ``BLOCKED_IPS_EXPLICIT`` / ``BLOCKED_NETWORKS``
/ ``_is_blocked_ip`` / ``_is_metadata_ip`` / ``make_ssrf_safe_resolver``
/ ``ssrf_safe_tcp_connector``。
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Any

# IPv4 嵌入展开（ipv4_mapped / 6to4 / NAT64）的单一实现位于 ``app.core.egress``
#（#2392 F-DATA-04/05 口径），与 data_fabric SSRF 门保持同一实现。
from app.core.egress import _embedded_ipv4


# 历史名保留（data_fabric 全仓消费面与 except 语义不变）；kernel 化后由
# data_fabric/security 再导出，本模块是唯一定义点。
class DataFabricSecurityError(ValueError):
    """Security policy violation exception for Data Fabric."""
    pass


# Cloud metadata & link-local endpoints that must never be reachable.
BLOCKED_IPS_EXPLICIT = {
    ipaddress.ip_address("169.254.169.254"),  # AWS / GCP metadata
    ipaddress.ip_address("fd00:ec2::254"),     # AWS IMDSv6 metadata
    # #1694 SEC-11：阿里云/腾讯云 IMDS（与 app/core/egress.py _METADATA_HOSTS
    # 同清单）—— 缺项时内网豁免下这些元数据端点被当普通私网目标放行。
    ipaddress.ip_address("100.100.100.200"),   # 阿里云 IMDS
    ipaddress.ip_address("169.254.0.23"),      # 腾讯云 IMDS
}

# Networks that are private/loopback/link-local and must be blocked.
BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),          # "this network"
    ipaddress.ip_network("10.0.0.0/8"),         # RFC1918
    ipaddress.ip_network("172.16.0.0/12"),      # RFC1918
    ipaddress.ip_network("192.168.0.0/16"),     # RFC1918
    ipaddress.ip_network("127.0.0.0/8"),        # IPv4 loopback
    ipaddress.ip_network("169.254.0.0/16"),     # IPv4 link-local
    ipaddress.ip_network("::1/128"),            # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),           # IPv6 unique-local
    ipaddress.ip_network("fe80::/10"),          # IPv6 link-local
]


def _is_blocked_ip(ip_str: str) -> bool:
    """Return True if the IP is private/loopback/link-local/metadata.

    Uses ipaddress for correct prefix semantics; handles IPv4, IPv6, and
    IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1) transparently. 6to4 and
    well-known NAT64 wrappers are unwrapped before the same checks run.
    """
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        # Not a parseable IP — treat as blocked (defensive; callers resolve first).
        return True
    if ip in BLOCKED_IPS_EXPLICIT:
        return True
    embedded = _embedded_ipv4(ip)
    if embedded is not None and _is_blocked_ip(str(embedded)):
        return True
    return not ip.is_global or ip.is_multicast or any(ip in net for net in BLOCKED_NETWORKS)


def _is_metadata_ip(ip_str: str) -> bool:
    """云元数据地址。allow_private 可以放行普通内网，但不能放行这些地址。

    Unwraps ipv4_mapped / sixtofour / 64:ff9b::/96 the same way
    ``_is_blocked_ip`` does, then compares against ``BLOCKED_IPS_EXPLICIT``.
    """
    try:
        ip = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return False
    if ip in BLOCKED_IPS_EXPLICIT:
        return True
    embedded = _embedded_ipv4(ip)
    if embedded is not None and _is_metadata_ip(str(embedded)):
        return True
    return False


def make_ssrf_safe_resolver(*, allow_private: bool = False) -> Any:
    """aiohttp resolver that rejects blocked/metadata DNS answers at connect time.

    Shared by ``safe_fsspec_http_client`` and ``app.core.network.create_client_session``
    so gov / shared aiohttp paths get the same pin semantics as data_fabric
    (issue #2387 DNS-rebinding → IMDS).
    """
    import aiohttp

    blocked = _is_metadata_ip if allow_private else _is_blocked_ip

    # 惰性 import 使 mypy 把 aiohttp 视为运行时变量而非类型来源
    # （DefaultResolver 不可作基类/类型）——运行时类定义与解析语义不受
    # 影响，按行内精确码放行（WP6 棘轮：app/core 白名单必须干净）。
    class SafeResolver(aiohttp.resolver.DefaultResolver):  # type: ignore[valid-type,misc]
        async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET) -> list[dict[str, Any]]:
            addresses = await super().resolve(host, port, family)
            if not addresses or any(blocked(item["host"]) for item in addresses):
                raise DataFabricSecurityError("SSRF Protection: blocked HTTP DNS result")
            return addresses

    return SafeResolver()


def ssrf_safe_tcp_connector(*, allow_private: bool = False, **connector_kwargs: Any) -> Any:
    """TCPConnector whose resolver pins/validates every DNS answer used to connect."""
    import aiohttp

    return aiohttp.TCPConnector(
        resolver=make_ssrf_safe_resolver(allow_private=allow_private),
        **connector_kwargs,
    )
