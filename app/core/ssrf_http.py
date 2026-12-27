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
import logging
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


# ── 公开数据源的 fake-ip 代理豁免（QA / 开发环境）──────────────────────────
# 背景：经 fake-ip 透明代理（Clash / V2Ray 的 198.18.0.0/16 保留段）出网时，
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
#
# 原件自 data_fabric/security.py 平移（WP4 出站收口，2026-12-19）：预检门
# ``validate_url`` 与 requests 侧连接期 mixin 同口径，但 aiohttp 侧
# SafeResolver 此前没有豁免——``get_shared_client`` 挂钉扎后公开 API 工具
# 在 fake-ip 代理部署下会全量误伤。单一实现收敛到 kernel，services 层再导出。
_FAKE_IP_NETWORKS = (
    # RFC 2544 benchmarking 保留段 198.18.0.0/15 全段（= 198.18.0.0/16 +
    # 198.19.0.0/16）。R6 收口（2026-12-19）：旧值只覆盖前一半 /16，部署实况
    # （docs/data-v3/audit/00-audit-index.md、app/core/config.py 构造期豁免、
    # tests/test_config_routes.py 夹具）与本机 VPN fake-IP DNS 的口径是 /15，
    # 198.19.x 的差集会让白名单公开源在真实代理下 fail-closed。
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),      # fake-ip 代理配套 IPv6 保留段（RFC 5180）
    # mihomo（Clash.Meta）fake-ip-range6：上游 config/config.go 无默认值，
    # 文档示例与 tun inet6 默认均为 fdfe:dcba:9876::1/64（2026-12-19 上游
    # 实测核对）。该段属 mihomo 专用保留（ULA fd00::/8 内），其余 ULA
    # （如 fd00::/8 其他子段）不在豁免之列。
    ipaddress.ip_network("fdfe:dcba:9876::/64"),
)

#: 公认的公开地理 / 统计 / 气象数据 API（免 Key、公开、全球开发者常用）。
_PUBLIC_DATA_HOSTS_BUILTIN = frozenset({
    "earthquake.usgs.gov",           # USGS 地震目录（GeoJSON）
    "api.gbif.org",                  # GBIF 生物多样性观测
    "api.worldbank.org",             # 世界银行指标
    "api.open-meteo.com",            # Open-Meteo 实时气象
    "air-quality-api.open-meteo.com",  # Open-Meteo 空气质量（PM2.5/AQI 批量，独立子域）
    "api.unhcr.org",                 # UNHCR 全球难民/庇护人口统计（免 Key 公开人道主义数据）
    "valhalla1.openstreetmap.de",      # Valhalla 公开路由实例（真实路网等时圈/矩阵）
    "data.cityofnewyork.us",         # NYC Open Data Socrata（311 投诉等市政公开数据）
    "restcountries.com",             # REST Countries 国家指标（人口/面积/centroid 公开数据）
    "*.open-meteo.com",              # Open-Meteo 全子域族（marine/archive/ensemble/climate/flood 等）
    "api.waterdata.usgs.gov",        # USGS 新一代 OGC API（latest-continuous/continuous 水文）
    "waterdata.usgs.gov",            # USGS OGC API 裸域
    "waterservices.usgs.gov",        # USGS legacy Water Services IV
    "volcanoes.usgs.gov",            # USGS 监测火山 API
    "api.adsb.lol",                  # adsb.lol 实时 ADS-B 航班（OpenSky 免 Key 替代）
    "adsb.lol",                      # adsb.lol 裸域
    "api.airplanes.live",            # airplanes.live ADS-B 镜像
    "opensky-network.org",           # OpenSky 官方（spec 原始源，网络层另受地区可达性约束）
    "api.opensky-network.org",       # OpenSky API 子域
    "api.census.gov",                # US Census 数据 API
    "tigerweb.geo.census.gov",       # Census TIGERweb 边界服务
    "www2.census.gov",               # Census 批量文件分发
    "api.censusreporter.org",        # Census Reporter 免 Key ACS 镜像
    "www.submarinecablemap.com",     # TeleGeography 海底光缆公开数据
    "submarinecablemap.com",         # 裸域
    "data.unesco.org",               # UNESCO WHC Opendatasoft API
    "api.water.usgs.gov",            # USGS NLDI 水文网络链接（流域/上下游溯源，Case-21）
    "services.swpc.noaa.gov",        # NOAA SWPC 空间天气（极光格网/Kp 指数，Case-23）
    "api.tidesandcurrents.noaa.gov",  # NOAA CO-OPS 验潮（实测水位/天文潮预报，Case-24）
    "ec.europa.eu",                  # Eurostat 统计 REST API（Case-25）
    "gisco-services.ec.europa.eu",   # GISCO NUTS 边界分发（Case-25）
    "macrostrat.org",                # Macrostrat 地质 API（Case-22）
    "tiles.macrostrat.org",          # Macrostrat 地质矢量/栅格瓦片（Case-22）
    "api.rainviewer.com",            # RainViewer 雷达瓦片元数据
    "tilecache.rainviewer.com",      # RainViewer 雷达回波瓦片
    "www.rainviewer.com",            # RainViewer 官方 dBZ→颜色表
    "router.project-osrm.org",       # OSRM 真实路网路由
    "nominatim.openstreetmap.org",   # OSM Nominatim 地理编码
    "overpass-api.de",               # OSM Overpass（主）
    "overpass.kumi.systems",         # OSM Overpass（镜像）
    "overpass.private.coffee",       # OSM Overpass（镜像）
    "maps.mail.ru",                  # OSM Overpass（全球镜像，mail.ru 托管——
                                     # qa-rep5 实证 de 主端 IP 级 406 封禁时
                                     # 唯一存活的全球全量实例）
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


def public_data_hosts() -> frozenset:
    """内置公开数据源主机 ∪ ``DATA_FABRIC_PUBLIC_HOSTS`` 环境扩展（只读投影）。

    P3 收口（ADR-0357）：``fetch_external_json`` 的取数白名单门以此为唯一
    事实源——默认不扩大（扩面属运维配置：env 追加）；清单内容被
    ``tests/unit/test_public_fetch_boundary.py`` 逐项钉住，任何扩大多数
    都必须同时改测试。
    """
    return _public_data_hosts()


def is_public_data_host(hostname: str) -> bool:
    """主机名（精确或 ``*.suffix`` 通配）是否在公开取数白名单内。"""
    return _host_in_public_data((hostname or "").lower().strip("."))


def _public_source_fake_ip_allowed(hostname_lower: str, ip_str: str) -> bool:
    """白名单公开数据源主机 + fake-ip 段 → True（代理正常行为，豁免私网误伤）。"""
    if not _host_in_public_data(hostname_lower):
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in _FAKE_IP_NETWORKS)


# ── 受信私网目标的配置出口（R5 收口，2026-12-19）──────────────────────────
# 背景：共享 client / create_client_session / requests mixin 全部连接期钉扎
# 后，自托管私网端点（NOMINATIM_URL / OVERPASS_API_URL 指向 RFC1918 等）从
# 「可用」变为连接期拒绝。fail-closed 方向保持不放宽 —— 本出口给部署方一条
# **显式**、**逐目标**、**带审计**的信任通道：
#
#   NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS=nominatim.internal.example,10.0.0.0/8
#
#   - 逗号分隔；每项为主机名（精确匹配，不展开子域）或 CIDR 网段；
#   - 默认为空 → 语义与现状逐字节一致（全部私网/回环/链路本地拒绝）；
#   - 只有主机名或 IP 落在白名单内的目标才放行连接，每次放行写审计日志
#     （稳定码 ``trusted-private-egress``，WARNING 大声留痕不阻断）；
#   - 云元数据地址（IMDS）绝对否决：任何白名单条目都放不过
#     ``_is_metadata_ip`` —— 与 fake-ip 豁免同款底线；
#   - 与 NETWORK_EGRESS_ALLOW_PRIVATE 的分工：后者是 allowlist 模式的
#     URL/host 级闸（egress policy），本出口是 SSRF 连接期地址级闸的例外
#     （连接期钉扎在 unrestricted 模式同样生效，host 闸管不到它）。
#
# 与 fake-ip 豁免的正交关系：fake-ip 豁免面向「白名单公开数据源 + fake-ip
# 保留段」（代理假地址），本出口面向「部署方声明的真实私网目标」；两者
# 互不放宽对方的条件。
TRUSTED_PRIVATE_LOG_CODE = "trusted-private-egress"

_audit_logger = logging.getLogger(__name__)


def _trusted_private_targets() -> tuple[frozenset[str], tuple[Any, ...]]:
    """解析受信私网目标配置（主机名集合 + CIDR 网段元组）。

    每次 DNS 应答重读 env（与 ``_public_data_hosts`` 同款；缓存是既有
    P2 跟进项，不为本出口单开）。不可解析的 token 归入主机名集合（永不
    命中合法 IP 匹配，静默失效 fail-closed）。
    """
    import os

    raw = os.getenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "")
    hostnames: set[str] = set()
    networks: list[Any] = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            networks.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            hostnames.add(token.lower().strip("."))
    return frozenset(hostnames), tuple(networks)


def _trusted_private_match(hostname_lower: str, ip_str: str) -> str | None:
    """命中受信白名单 → 返回命中的配置项（写审计用）；否则 None。

    元数据地址在此绝对否决：即使部署方把 169.254.0.0/16 列进白名单，
    IMDS 也放不过。不可解析的 IP 一律不匹配。
    """
    bare_ip = ip_str.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(bare_ip)
    except ValueError:
        return None
    if _is_metadata_ip(bare_ip):  # 与 addr 同串（去 zone），独立 review P2-7 卫生统一
        return None
    hostnames, networks = _trusted_private_targets()
    if hostname_lower in hostnames:
        return f"host:{hostname_lower}"
    for net in networks:
        if addr in net:
            return f"net:{net}"
    return None


def _audit_trusted_private_allow(hostname: str, ip_str: str, entry: str, gate: str) -> None:
    """白名单命中的每次放行写一条审计（大声留痕不阻断，app/main.py audit 同款纪律）。"""
    _audit_logger.warning(
        "[%s] trusted private target allowed: host=%s ip=%s entry=%s gate=%s",
        TRUSTED_PRIVATE_LOG_CODE,
        hostname,
        ip_str,
        entry,
        gate,
    )


def make_ssrf_safe_resolver(*, allow_private: bool = False, fake_ip_exempt: bool = False) -> Any:
    """aiohttp resolver that rejects blocked/metadata DNS answers at connect time.

    Shared by ``safe_fsspec_http_client`` and ``app.core.network.create_client_session``
    so gov / shared aiohttp paths get the same pin semantics as data_fabric
    (issue #2387 DNS-rebinding → IMDS).

    ``fake_ip_exempt=True`` 启用公开数据源 fake-ip 代理豁免（与
    ``validate_url`` / requests 侧 mixin 同口径）：白名单公开主机解析到
    fake-ip 段时放行，真私网与非白名单主机仍拦截。预检门豁免的连接期对应物。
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
                if fake_ip_exempt and _public_source_fake_ip_allowed(host.lower(), ip_str):
                    return False
                # 受信私网目标（R5 配置出口）：命中白名单 → 放行 + 审计。
                # 元数据否决在 _trusted_private_match 内部，allow_private
                # 模式下 blocked 只拦元数据、match 恒 None，语义不变。
                entry = _trusted_private_match(host.lower(), ip_str)
                if entry is not None:
                    _audit_trusted_private_allow(host.lower(), ip_str, entry, "aiohttp_resolver")
                    return False
                return True

            if not addresses or any(_blocked_here(item["host"]) for item in addresses):
                raise DataFabricSecurityError("SSRF Protection: blocked HTTP DNS result")
            return addresses

    return SafeResolver()


def ssrf_safe_tcp_connector(
    *, allow_private: bool = False, fake_ip_exempt: bool = False, **connector_kwargs: Any
) -> Any:
    """TCPConnector whose resolver pins/validates every DNS answer used to connect."""
    import aiohttp

    return aiohttp.TCPConnector(
        resolver=make_ssrf_safe_resolver(allow_private=allow_private, fake_ip_exempt=fake_ip_exempt),
        **connector_kwargs,
    )
