"""aiohttp 连接期 resolver 的 fake-ip 豁免回归（Open-6 r1 三层根因）。

证据链：fetch_external_json（requests 链）在 fake-ip 代理环境工作正常，
而远程栅格读取（fsspec/aiohttp 链）一致失败 —— 因为 urllib3 侧的
``_SafeConnectionMixin._blocked_here`` 已应用「白名单公开主机 + fake-ip
段」豁免（与 validate_url 同口径），aiohttp 侧 ``SafeResolver`` 却漏掉
该豁免，导致豁免链在连接期断头：校验放行、连接必炸。
修复：按 ssrf_http 模块 docstring 的 kernel 纪律，把豁免谓词原件下沉到
``app.core.ssrf_http``，resolver 与 urllib3 mixin 同一口径。
"""
from __future__ import annotations

import asyncio
import socket

import pytest

from app.core.ssrf_http import DataFabricSecurityError, make_ssrf_safe_resolver


def _run(coro):
    return asyncio.run(coro)


class _FakeBase:
    """绕过真实 DNS：直接注入解析结果（仿 DefaultResolver 返回形）。"""

    def __init__(self, addrs):
        self._addrs = addrs

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [{"hostname": host, "host": ip, "port": port} for ip in self._addrs]


def _resolver_with_ips(monkeypatch, ips, *, fake_ip_exempt: bool = False):
    """返回 async 工厂：在事件循环内构造 SafeResolver（aiohttp DefaultResolver
    构造期即绑定 running loop），并把其父类解析替换为注入结果。

    ``fake_ip_exempt`` 透传给 resolver：豁免是 opt-in（默认 fail-closed），
    共享 client / create_client_session 工厂已默认开启。
    """
    import aiohttp

    fake = _FakeBase(ips)

    async def _fake_super_resolve(self, host, port=0, family=socket.AF_INET):
        return await fake.resolve(host, port, family)

    monkeypatch.setattr(
        aiohttp.resolver.DefaultResolver, "resolve", _fake_super_resolve
    )

    async def _resolve(host, port):
        resolver = make_ssrf_safe_resolver(fake_ip_exempt=fake_ip_exempt)
        return await resolver.resolve(host, port)

    return _resolve


def test_whitelisted_public_host_on_fake_ip_is_allowed(monkeypatch):
    resolve = _resolver_with_ips(monkeypatch, ["198.18.1.190"], fake_ip_exempt=True)
    out = _run(resolve("copernicus-dem-30m.s3.amazonaws.com", 443))
    assert out and out[0]["host"] == "198.18.1.190"


def test_connect_time_exemption_is_opt_in(monkeypatch):
    """resolver 默认不豁免：白名单主机解析到 fake-ip 段仍拦截，须显式
    ``fake_ip_exempt=True`` 才放行（与 urllib3 mixin / validate_url 的豁免
    对齐靠工厂层传参，裸 resolver 保持 fail-closed、不扩大攻击面）。"""
    resolve = _resolver_with_ips(monkeypatch, ["198.18.1.190"])
    with pytest.raises(DataFabricSecurityError):
        _run(resolve("copernicus-dem-30m.s3.amazonaws.com", 443))


def test_whitelisted_host_on_real_private_ip_still_blocked(monkeypatch):
    resolve = _resolver_with_ips(monkeypatch, ["192.168.1.1"])
    with pytest.raises(DataFabricSecurityError):
        _run(resolve("copernicus-dem-30m.s3.amazonaws.com", 443))


def test_non_whitelisted_host_on_fake_ip_still_blocked(monkeypatch):
    resolve = _resolver_with_ips(monkeypatch, ["198.18.1.190"])
    with pytest.raises(DataFabricSecurityError):
        _run(resolve("internal-corp.example", 443))


def test_metadata_ip_always_blocked_even_for_whitelist(monkeypatch):
    resolve = _resolver_with_ips(monkeypatch, ["169.254.169.254"])
    with pytest.raises(DataFabricSecurityError):
        _run(resolve("copernicus-dem-30m.s3.amazonaws.com", 443))


def test_exemption_predicates_live_in_core_kernel():
    """kernel 纪律：豁免谓词原件必须可从 app.core.ssrf_http 直接取用。"""
    from app.core import ssrf_http

    assert hasattr(ssrf_http, "_public_source_fake_ip_allowed")
    assert ssrf_http._public_source_fake_ip_allowed(
        "earth-search.aws.element84.com", "198.18.1.190"
    ) is True


def test_air_quality_open_meteo_fake_ip_exempted():
    """qa-classic-gis（Open-12 r1）：air-quality-api.open-meteo.com 是独立
    子域（PM2.5 批量端点），fake-ip 代理环境下被 SSRF 私网门误伤阻断。
    与 api.open-meteo.com 同族公开免 key 数据服务，应同豁免口径。"""
    from app.core.ssrf_http import _public_source_fake_ip_allowed
    assert _public_source_fake_ip_allowed("air-quality-api.open-meteo.com", "198.18.2.221")


def test_unhcr_api_fake_ip_exempted():
    """qa-classic-gis（Open-14）：UNHCR 全球人口统计 API（免 key 公开
    人道主义数据）同 fake-ip 豁免口径。"""
    from app.core.ssrf_http import _public_source_fake_ip_allowed
    assert _public_source_fake_ip_allowed("api.unhcr.org", "198.18.2.230")


def test_non_whitelisted_host_fake_ip_still_blocked():
    """豁免必须以白名单为前提——任意主机解析到 fake-ip 段不得放行。"""
    from app.core.ssrf_http import _public_source_fake_ip_allowed
    assert not _public_source_fake_ip_allowed("evil-corp.internal.example.com", "198.18.2.221")
