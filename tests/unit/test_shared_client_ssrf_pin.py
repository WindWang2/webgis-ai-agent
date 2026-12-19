"""共享出站 client 的连接期 SSRF 钉扎（WP4 出站收口，2026-12-19）回归。

背景：``get_shared_client``（tracked_provider_get / cached_get_json 的统一
client）此前挂裸 ``TCPConnector``——12 月五个公开 API 工具（OSRM / 天气 /
GBIF / World Bank / Nominatim）在 unrestricted 模式下预检不经过
``validate_url``，连接期也没有私网拒绝，DNS 重绑定到 IMDS 的窗口完全敞开。
本目标把 SafeResolver（fake-ip 豁免同口径）挂到共享 client 与
``create_client_session``。

测试不依赖网络：伪 DNS 通过 monkeypatch ``DefaultResolver.resolve`` 给出
任意答案，断言 connector resolver 的连接期判定。
"""
from __future__ import annotations

import socket

import aiohttp
import pytest

from app.core import network as network_mod
from app.core.ssrf_http import (
    _FAKE_IP_NETWORKS,
    _public_source_fake_ip_allowed,
)
from app.services.data_fabric.security import DataFabricSecurityError


def _fake_dns(monkeypatch, ip: str):
    """伪 DNS：任何主机名都解析到 ``ip``（aiohttp DNS answer 的 ``host`` 字段）。"""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {"hostname": host, "host": ip, "port": port, "family": family, "proto": 0, "flags": 0}
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve)


# ── get_shared_client：连接期钉扎 ────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "blocked_ip",
    [
        "169.254.169.254",  # AWS/GCP IMDS
        "100.100.100.200",  # Aliyun IMDS
        "127.0.0.1",  # loopback
        "10.0.0.1",  # RFC1918
        "192.168.1.1",  # RFC1918
        "::1",  # IPv6 loopback
    ],
)
async def test_shared_client_blocks_private_dns_answers(monkeypatch, blocked_ip):
    _fake_dns(monkeypatch, blocked_ip)
    session = await network_mod.get_shared_client()
    try:
        resolver = session.connector._resolver
        assert isinstance(resolver, aiohttp.resolver.DefaultResolver)
        with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
            await resolver.resolve("public.example", 443)
    finally:
        await network_mod.close_shared_client()


@pytest.mark.asyncio
async def test_shared_client_allows_global_dns_answers(monkeypatch):
    _fake_dns(monkeypatch, "8.8.8.8")
    session = await network_mod.get_shared_client()
    try:
        addrs = await session.connector._resolver.resolve("dns.google", 443)
        assert addrs[0]["host"] == "8.8.8.8"
    finally:
        await network_mod.close_shared_client()


# ── fake-ip 豁免在连接期的同口径语义 ─────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("fake_ip", ["198.18.1.202", "2001:2::151"])
async def test_shared_client_fake_ip_exempt_for_public_data_host(monkeypatch, fake_ip):
    """白名单公开数据源主机解析到 fake-ip 段 → 连接期放行（fake-ip 代理部署）。"""
    assert _public_source_fake_ip_allowed("api.open-meteo.com", fake_ip) is True
    _fake_dns(monkeypatch, fake_ip)
    session = await network_mod.get_shared_client()
    try:
        addrs = await session.connector._resolver.resolve("api.open-meteo.com", 443)
        assert addrs[0]["host"] == fake_ip
    finally:
        await network_mod.close_shared_client()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "host,ip",
    [
        ("internal-service.example", "198.18.1.202"),  # 非白名单 + fake-ip → 仍拦
        ("api.open-meteo.com", "192.168.1.1"),  # 白名单 + 真私网 → 仍拦
        ("api.open-meteo.com", "169.254.169.254"),  # 元数据永远拦
        ("api.open-meteo.com", "127.0.0.1"),  # 回环永远拦
    ],
)
async def test_shared_client_fake_ip_exemption_is_precise(monkeypatch, host, ip):
    _fake_dns(monkeypatch, ip)
    session = await network_mod.get_shared_client()
    try:
        with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
            await session.connector._resolver.resolve(host, 443)
    finally:
        await network_mod.close_shared_client()


def test_fake_ip_networks_are_not_global_ranges():
    """豁免段必须是 fake-ip 保留段本身——防止把豁免扩成『任意非 global 放行』。

    R6 收口（2026-12-19）：198.18.0.0/15（RFC 2544 全段，含 198.19.0.0/16，
    部署口径）+ 2001:2::/48（RFC 5180）+ fdfe:dcba:9876::/64（mihomo
    fake-ip-range6 文档示例 / tun inet6 默认，上游实测）。其余私网段
    （RFC1918 / 回环 / 链路本地 / 一般 ULA fd00::/8）永不入列。
    """
    assert {str(n) for n in _FAKE_IP_NETWORKS} == {
        "198.18.0.0/15",
        "2001:2::/48",
        "fdfe:dcba:9876::/64",
    }


# ── create_client_session：既有钉扎语义不回退 + 豁免面一致 ───────────────────


@pytest.mark.asyncio
async def test_create_client_session_still_blocks_private(monkeypatch):
    _fake_dns(monkeypatch, "10.9.8.7")
    session = await network_mod.create_client_session()
    try:
        with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
            await session.connector._resolver.resolve("intranet.example", 80)
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_create_client_session_fake_ip_exempt_same_polarity(monkeypatch):
    _fake_dns(monkeypatch, "198.18.1.202")
    session = await network_mod.create_client_session()
    try:
        addrs = await session.connector._resolver.resolve("api.gbif.org", 443)
        assert addrs[0]["host"] == "198.18.1.202"
    finally:
        await session.close()
