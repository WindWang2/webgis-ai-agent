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
