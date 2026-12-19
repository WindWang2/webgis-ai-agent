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


# ── 公开数据源的 fake-ip 代理豁免（QA / 开发环境）──────────────────────────
# 背景：本环境经 fake-ip 透明代理（Clash / V2Ray 的 198.18.0.0/16 保留段）出网时，
# 公开数据源域名会被 DNS 解析到 fake-ip，触发 ``_is_blocked_ip`` 里
# ``not ip.is_global`` 的 SSRF 私网误伤（198.18.0.0/15 是 RFC 2544 benchmarking
# 保留段，Python 的 ipaddress 标为非 global）。这些目标是**声明的公开数据源**
# （免 Key、公开、可信的外部服务），不是内部资源；fake-ip 是代理的正常工作方式。
#
# 豁免范围被刻意收窄到「白名单主机 + fake-ip 段」两个条件同时成立：
#   - 白名单公开域名解析到 198.18.0.0/16 → 放行（fake-ip 代理）；
#   - 白名单域名解析到真正的私网（RFC1918 / loopback / link-local / ULA …）→ 仍拦截
#     （防止白名单被滥用来指向内网）；
#   - 非白名单主机解析到 fake-ip → 仍拦截（不扩大攻击面）。
# 云元数据主机（is_metadata_hostname）不受此豁免影响，永远拦截。
# 部署方可用环境变量 DATA_FABRIC_PUBLIC_HOSTS（逗号分隔，支持 *.suffix 通配）
# 追加自己的公开数据源主机。
_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/16"),  # Clash / V2Ray fake-ip pool（IPv4）
    ipaddress.ip_network("2001:2::/48"),    # fake-ip 代理配套 IPv6 保留段（RFC 5180）
)

#: 公认的公开地理 / 统计 / 气象数据 API（免 Key、公开、全球开发者常用）。
_PUBLIC_DATA_HOSTS_BUILTIN = frozenset({
    "earthquake.usgs.gov",           # USGS 地震目录（GeoJSON）
    "api.gbif.org",                  # GBIF 生物多样性观测
    "api.worldbank.org",             # 世界银行指标
    "api.open-meteo.com",            # Open-Meteo 实时气象
    "api.rainviewer.com",            # RainViewer 雷达瓦片元数据
    "tilecache.rainviewer.com",      # RainViewer 雷达回波瓦片
    "www.rainviewer.com",            # RainViewer 官方 dBZ→颜色表
    "router.project-osrm.org",       # OSRM 真实路网路由
    "nominatim.openstreetmap.org",   # OSM Nominatim 地理编码
    "overpass-api.de",               # OSM Overpass（主）
    "overpass.kumi.systems",         # OSM Overpass（镜像）
    "overpass.private.coffee",       # OSM Overpass（镜像）
    "raw.githubusercontent.com",      # 公开数据 / 矢量边界 CDN
    "unpkg.com",                     # 公开数据集 CDN（Natural Earth 等）
    "cdn.jsdelivr.net",              # 公开数据集 CDN
    "api.citybik.es",                # CityBikes 实时共享单车站点遥测
    "eonet.gsfc.nasa.gov",           # NASA EONET 全球自然灾害事件
    "api.wheretheiss.at",            # ISS 实时遥测/轨道位置
    "en.wikipedia.org",              # Wikipedia GeoSearch/REST 摘要（百科公开知识）
    "api.opentopodata.org",          # OpenTopoData 高程采样（SRTM 等公开 DEM）
    "s3.amazonaws.com",              # AWS Open Data（elevation-tiles-prod Terrarium DEM 等）
    "earth-search.aws.element84.com",  # Element84 Earth Search STAC 目录（Cop-DEM/Sentinel 公开集合）
    "*.amazonaws.com",               # AWS Open Data S3 端点族（公开桶虚拟托管/区域端点；
                                     # 仅 fake-ip 豁免生效，真私网/元数据仍 fail-closed）
})


def _public_data_hosts() -> frozenset:
    """内置公开数据源主机 ∪ ``DATA_FABRIC_PUBLIC_HOSTS`` 环境扩展（含 ``*.suffix``）。"""
    import os

    extra = os.getenv("DATA_FABRIC_PUBLIC_HOSTS", "")
    hosts = set(_PUBLIC_DATA_HOSTS_BUILTIN)
    for token in extra.split(","):
        token = token.strip().lower().strip(".")
        if token:
            hosts.add(token)
    return frozenset(hosts)


def _host_in_public_data(hostname_lower: str) -> bool:
    for host in _public_data_hosts():
        if host.startswith("*."):
            if hostname_lower.endswith(host[1:]):
                return True
        elif hostname_lower == host:
            return True
    return False


def _public_source_fake_ip_allowed(hostname_lower: str, ip_str: str) -> bool:
    """白名单公开数据源 + fake-ip 段 → True（代理正常行为，豁免私网误伤）。"""
    if not _host_in_public_data(hostname_lower):
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in _FAKE_IP_NETWORKS)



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

            def _blocked_here(ip_str: str) -> bool:
                if not blocked(ip_str):
                    return False
                # 公开数据源 fake-ip 豁免（与 validate_url / urllib3 mixin 同口径）：
                # 白名单主机 + fake-ip 段 → 放行；真私网/元数据仍拦截。
                # Open-6 r1：缺了这层，豁免链在连接期断头 —— 校验放行、连接必炸。
                return not _public_source_fake_ip_allowed(host.lower(), ip_str)

            if not addresses or any(_blocked_here(item["host"]) for item in addresses):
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
