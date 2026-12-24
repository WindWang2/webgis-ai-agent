"""公开数据源的 fake-ip 代理豁免（security.py）回归。

背景：fake-ip 透明代理（Clash / V2Ray）把公开数据源域名解析到保留段
（IPv4 198.18.0.0/16、IPv6 2001:2::/48），触发 SSRF ``not ip.is_global``
的私网误伤。修复仅对「白名单公开数据源主机 + fake-ip 段」豁免，真私网与
非白名单主机仍严格拦截。
"""
from __future__ import annotations

import pytest

from app.core.ssrf_http import DataFabricSecurityError
from app.services.data_fabric import security as sec


@pytest.mark.parametrize(
    "host,ip,want",
    [
        ("earthquake.usgs.gov", "198.18.1.202", True),   # 白名单 + fake-ip v4
        ("earthquake.usgs.gov", "2001:2::151", True),    # 白名单 + fake-ip v6
        ("api.gbif.org", "198.18.1.203", True),
        ("api.worldbank.org", "2001:2::153", True),
        ("earthquake.usgs.gov", "192.168.1.1", False),   # 白名单 + 真私网 → 仍拦
        ("earthquake.usgs.gov", "127.0.0.1", False),     # 白名单 + 回环 → 仍拦
        ("earthquake.usgs.gov", "169.254.169.254", False),  # 白名单 + 元数据段 → 仍拦
        ("evil-internal.example", "198.18.1.202", False),   # 非白名单 + fake-ip → 仍拦
        ("overpass-api.de", "10.0.0.5", False),             # 白名单 + RFC1918 → 仍拦
    ],
)
def test_fake_ip_exemption_is_precise(host, ip, want):
    assert sec._public_source_fake_ip_allowed(host, ip) is want


@pytest.mark.parametrize(
    "ip,want",
    [
        # R6 收口（2026-12-19）：198.18.0.0/15 全段 + mihomo fake-ip-range6
        # fdfe:dcba:9876::/64 的边界用例。
        ("198.18.0.0", True),    # /15 下边界
        ("198.18.255.255", True),  # 旧 /16 上边界（回归）
        ("198.19.0.0", True),    # R6 补段下边界
        ("198.19.255.255", True),  # /15 上边界
        ("198.20.0.1", False),   # /15 之外（公网单播段）→ 不豁免
        ("198.17.255.255", False),  # /15 之下（公网单播段）→ 不豁免
        ("fdfe:dcba:9876::1", True),   # mihomo pool6 下边界
        ("fdfe:dcba:9876:0:ffff:ffff:ffff:ffff", True),  # mihomo pool6 上边界
        ("fdfe:dcba:9877::1", False),  # /64 之外的相邻 ULA → 不豁免
        ("2001:2::1", True),           # RFC 5180 段（回归）
        ("fd00::1", False),            # 一般 ULA（非代理池）→ 不豁免
        ("fe80::1", False),            # 链路本地 → 不豁免
    ],
)
def test_fake_ip_segment_boundaries_r6(ip, want):
    """网段边界：只补代理专用保留段，其他私网地址照旧拒绝。"""
    assert sec._public_source_fake_ip_allowed("api.worldbank.org", ip) is want


def test_validate_url_allows_public_source_fake_ip(monkeypatch):
    """白名单公开域名解析到 fake-ip（v4 + v6）→ validate_url 放行。"""
    monkeypatch.setattr(
        sec.DataFabricSecurity, "_resolve_all",
        staticmethod(lambda host: ["198.18.1.202", "2001:2::151"]),
    )
    url = "https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson"
    assert sec.DataFabricSecurity.validate_url(url) == url


def test_validate_url_still_blocks_non_public_fake_ip(monkeypatch):
    """非白名单主机解析到 fake-ip → 仍拦截。"""
    monkeypatch.setattr(
        sec.DataFabricSecurity, "_resolve_all",
        staticmethod(lambda host: ["198.18.1.202"]),
    )
    with pytest.raises(DataFabricSecurityError):
        sec.DataFabricSecurity.validate_url("https://internal-service.example/data")


def test_validate_url_still_blocks_public_host_on_real_private_ip(monkeypatch):
    """白名单域名被指向真私网（非 fake-ip）→ 仍拦截（防白名单滥用）。"""
    monkeypatch.setattr(
        sec.DataFabricSecurity, "_resolve_all",
        staticmethod(lambda host: ["192.168.1.1"]),
    )
    with pytest.raises(DataFabricSecurityError):
        sec.DataFabricSecurity.validate_url("https://earthquake.usgs.gov/query")


def test_env_extends_public_hosts(monkeypatch):
    """DATA_FABRIC_PUBLIC_HOSTS 可追加部署方自己的公开数据源主机。"""
    monkeypatch.setenv("DATA_FABRIC_PUBLIC_HOSTS", "data.example.org,*.opendata.example")
    assert sec._public_source_fake_ip_allowed("data.example.org", "198.18.1.202") is True
    assert sec._public_source_fake_ip_allowed("x.opendata.example", "2001:2::151") is True
    # 非 fake-ip 段即使在扩展白名单里也仍拦
    assert sec._public_source_fake_ip_allowed("data.example.org", "192.168.1.1") is False


def test_env_extension_dual_condition_both_sides_pinned(monkeypatch):
    """R4 钉死：环境扩展只加主机，放行必须「白名单主机 ∧ fake-ip 段」同时成立。

    只满足其一时不放行（四个方向逐一钉住）；扩展也不改变豁免网段本身。
    """
    # ① 只有白名单主机（内置），IP 不在 fake-ip 段 → 不放行
    assert sec._public_source_fake_ip_allowed("api.worldbank.org", "192.168.1.1") is False
    assert sec._public_source_fake_ip_allowed("api.worldbank.org", "127.0.0.1") is False
    # ② 只有白名单主机（环境扩展），IP 不在 fake-ip 段 → 不放行
    monkeypatch.setenv("DATA_FABRIC_PUBLIC_HOSTS", "selfhost.example")
    assert sec._public_source_fake_ip_allowed("selfhost.example", "10.0.0.9") is False
    assert sec._public_source_fake_ip_allowed("selfhost.example", "fd00::1") is False
    # ③ 只有 fake-ip 段（新网段也是），主机不在白名单 → 不放行
    assert sec._public_source_fake_ip_allowed("random.example", "198.19.1.1") is False
    assert sec._public_source_fake_ip_allowed("random.example", "fdfe:dcba:9876::1") is False
    # ④ 环境扩展主机 + fake-ip 段（两条件同时成立）→ 放行
    assert sec._public_source_fake_ip_allowed("selfhost.example", "198.19.1.1") is True
    assert sec._public_source_fake_ip_allowed("selfhost.example", "2001:2::9") is True
    # ⑤ 扩展只作用于主机集合：豁免网段本身不随 env 变化
    assert {str(n) for n in sec._FAKE_IP_NETWORKS} == {
        "198.18.0.0/15",
        "2001:2::/48",
        "fdfe:dcba:9876::/64",
    }
    # ⑥ 元数据主机名不受任何豁免（含扩展）：validate_url 主机名门先行
    monkeypatch.setenv("DATA_FABRIC_PUBLIC_HOSTS", "metadata.google.internal")
    with pytest.raises(DataFabricSecurityError):
        sec.DataFabricSecurity.validate_url("https://metadata.google.internal/x")

def test_qa_v2_public_sources_whitelisted():
    """qa-cases-v2 20 场景数据源回归：case02_r2 实证 api.waterdata.usgs.gov
    解析到 fake-ip 198.18.2.255 被误杀（SSRF 防线 vs 透明代理环境冲突），
    同批 adsb.lol/airplanes.live/allorigins 全灭——通用取数缝在 fake-ip
    环境整体失效。白名单补全后全部豁免；真私网/IMDS/环回不受影响。"""
    for host in [
        "api.waterdata.usgs.gov",
        "waterdata.usgs.gov",
        "waterservices.usgs.gov",
        "volcanoes.usgs.gov",
        "api.adsb.lol",
        "api.airplanes.live",
        "api.opensky-network.org",
        "api.census.gov",
        "tigerweb.geo.census.gov",
        "api.censusreporter.org",
        "www.submarinecablemap.com",
        "data.unesco.org",
    ]:
        assert sec._public_source_fake_ip_allowed(host, "198.18.2.255") is True, host
    # open-meteo 通配覆盖 marine/archive 等子域（case03/05/09 数据源）
    assert sec._public_source_fake_ip_allowed("marine-api.open-meteo.com", "198.18.2.156") is True
    assert sec._public_source_fake_ip_allowed("archive-api.open-meteo.com", "198.18.2.156") is True
    # 通配不误伤非 open-meteo 域
    assert sec._public_source_fake_ip_allowed("evil-open-meteo.com.attacker.example", "198.18.2.156") is False


def test_qa_rep5_public_sources_whitelisted():
    """qa-rep5 五场景数据源回归：case21_r1/r2 实证 api.water.usgs.gov 未登
    白名单致 NLDI 全链两轮死亡（后端进程早于白名单提交启动的部署序坑）。
    补登后逐主机正向钉住。"""
    for host in [
        "api.water.usgs.gov",
        "macrostrat.org",
        "tiles.macrostrat.org",
        "services.swpc.noaa.gov",
        "api.tidesandcurrents.noaa.gov",
        "ec.europa.eu",
        "gisco-services.ec.europa.eu",
    ]:
        assert sec._public_source_fake_ip_allowed(host, "198.18.2.255") is True, host
