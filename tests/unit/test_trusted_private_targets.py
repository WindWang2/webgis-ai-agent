"""受信私网目标配置出口（NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS，R5 收口）回归。

上一波信任边界收口把全部出站栈（共享 client / create_client_session /
requests mixin）统一连接期钉扎后，自托管私网端点从「可用」变为连接期拒绝
（登记为接受风险 R5）。本出口给部署方一条显式、逐目标、带审计的信任通道：

  - 默认空配置 → 语义与现状逐字节一致（全部私网拒绝，fail-closed 不放宽）；
  - 白名单命中（主机名精确匹配或 CIDR 网段）→ 放行 + 每次写审计日志
    （稳定码 trusted-private-egress，WARNING 级）；
  - 云元数据地址（IMDS）绝对否决：任何白名单条目都放不过；
  - 三道闸同口径：validate_url 预检 / aiohttp SafeResolver 连接期 /
    requests mixin 连接期。
"""
from __future__ import annotations

import logging
import socket

import aiohttp
import pytest

from app.core.ssrf_http import (
    TRUSTED_PRIVATE_LOG_CODE,
    _trusted_private_match,
    _trusted_private_targets,
    make_ssrf_safe_resolver,
)
from app.services.data_fabric.security import (
    DataFabricSecurity,
    DataFabricSecurityError,
    _safe_pool_classes,
)
from app.services.data_fabric import security as sec


@pytest.fixture()
def audit_records(caplog):
    """收集 trusted-private-egress 审计记录（稳定码 + 结构化字段）。"""
    with caplog.at_level(logging.WARNING, logger="app.core.ssrf_http"):
        yield caplog


def _assert_audited(caplog, *, host: str, ip: str, entry: str, gate: str) -> None:
    msgs = [r.getMessage() for r in caplog.records if TRUSTED_PRIVATE_LOG_CODE in r.getMessage()]
    assert msgs, "白名单放行必须写审计日志"
    target = next(m for m in msgs if f"host={host}" in m and f"ip={ip}" in m)
    assert f"entry={entry}" in target
    assert f"gate={gate}" in target


# ── 配置解析 ────────────────────────────────────────────────────────────────


def test_default_config_is_empty(monkeypatch):
    monkeypatch.delenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", raising=False)
    hostnames, networks = _trusted_private_targets()
    assert hostnames == frozenset()
    assert networks == ()


def test_config_parses_hostnames_cidr_and_garbage(monkeypatch):
    monkeypatch.setenv(
        "NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS",
        "nominatim.lan, 10.0.0.0/8 ,fd00::/8,not a cidr!",
    )
    hostnames, networks = _trusted_private_targets()
    assert hostnames == frozenset({"nominatim.lan", "not a cidr!"})
    assert {str(n) for n in networks} == {"10.0.0.0/8", "fd00::/8"}


# ── 验收三测试：默认拒绝 / 白名单命中放行+审计 / 白名单外仍拒绝 ────────────


def test_empty_whitelist_rejects_private_everywhere(monkeypatch, caplog):
    """默认（白名单为空）行为与收口前完全一致：三道闸全拒绝，零审计。"""
    monkeypatch.delenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", raising=False)
    monkeypatch.setattr(
        DataFabricSecurity, "_resolve_all", staticmethod(lambda host: ["10.1.2.3"])
    )
    with pytest.raises(DataFabricSecurityError, match="blocked private IP"):
        DataFabricSecurity.validate_url("https://selfhosted.example/api")

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {"hostname": host, "host": "10.1.2.3", "port": port, "family": family, "proto": 0, "flags": 0}
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve)
    with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
        import asyncio as _asyncio

        async def _resolve_in_loop():
            resolver = make_ssrf_safe_resolver()  # DefaultResolver 需在 loop 内构造
            return await resolver.resolve("selfhosted.example", 443)

        _asyncio.run(_resolve_in_loop())

    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", args[1] if len(args) > 1 else 443))],
    )
    connection = _safe_pool_classes()["https"].ConnectionCls("selfhosted.example", port=443)
    with pytest.raises(DataFabricSecurityError, match="blocked DNS"):
        connection._new_conn()
    assert [r for r in caplog.records if TRUSTED_PRIVATE_LOG_CODE in r.getMessage()] == []


def test_whitelist_hit_allows_and_audits(monkeypatch, audit_records):
    """白名单命中 → validate_url 放行 + 审计记录（CIDR 与主机名两种形态）。"""
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "10.0.0.0/8,nominatim.lan")
    monkeypatch.setattr(
        DataFabricSecurity, "_resolve_all",
        staticmethod(lambda host: ["10.1.2.3"] if host == "selfhosted.example" else ["192.168.1.5"]),
    )
    assert DataFabricSecurity.validate_url("https://selfhosted.example/api") == "https://selfhosted.example/api"
    assert DataFabricSecurity.validate_url("https://nominatim.lan/search") == "https://nominatim.lan/search"
    _assert_audited(audit_records, host="selfhosted.example", ip="10.1.2.3", entry="net:10.0.0.0/8", gate="validate_url_resolve")
    _assert_audited(audit_records, host="nominatim.lan", ip="192.168.1.5", entry="host:nominatim.lan", gate="validate_url_resolve")


def test_whitelist_miss_still_rejects_private(monkeypatch, audit_records):
    """白名单外的私网地址仍被拒绝（逐目标出口，不是网段级放宽）。"""
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "nominatim.lan")
    monkeypatch.setattr(
        DataFabricSecurity, "_resolve_all", staticmethod(lambda host: ["172.16.5.5"])
    )
    with pytest.raises(DataFabricSecurityError, match="blocked private IP"):
        DataFabricSecurity.validate_url("https://other-internal.example/api")
    assert _trusted_private_match("other-internal.example", "172.16.5.5") is None
    assert [r for r in audit_records.records if TRUSTED_PRIVATE_LOG_CODE in r.getMessage()] == []


# ── 元数据绝对否决 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "entry,ip",
    [
        ("169.254.0.0/16", "169.254.169.254"),  # 白名单网段覆盖 IMDS → 仍拦
        ("rebind.example", "169.254.169.254"),  # 主机名条目 + 解析到 IMDS → 仍拦
        ("100.100.100.200/32", "100.100.100.200"),  # 阿里云 IMDS 字面量 → 仍拦
        ("rebind.example", "fd00:ec2::254"),  # IMDSv6 → 仍拦
    ],
)
def test_metadata_addresses_are_absolutely_vetoed(monkeypatch, entry, ip):
    """云元数据地址绝对否决：即使把覆盖它的条目列进白名单也放不过。"""
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", entry)
    assert _trusted_private_match("rebind.example", ip) is None
    monkeypatch.setattr(DataFabricSecurity, "_resolve_all", staticmethod(lambda host: [ip]))
    with pytest.raises(DataFabricSecurityError, match="blocked private IP"):
        DataFabricSecurity.validate_url("https://rebind.example/fetch")
    # literal-IP 形态同样否决（IP 门直查，不走解析）
    with pytest.raises(DataFabricSecurityError, match="private IP"):
        DataFabricSecurity.validate_url(f"https://{ip}/fetch")


# ── 连接期两道闸同口径 ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_aiohttp_resolver_connect_time_allows_trusted_and_audits(monkeypatch, caplog):
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "192.168.0.0/16")

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {"hostname": host, "host": "192.168.1.5", "port": port, "family": family, "proto": 0, "flags": 0}
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve)
    with caplog.at_level(logging.WARNING, logger="app.core.ssrf_http"):
        addrs = await make_ssrf_safe_resolver().resolve("nominatim.lan", 443)
    assert addrs[0]["host"] == "192.168.1.5"
    _assert_audited(caplog, host="nominatim.lan", ip="192.168.1.5", entry="net:192.168.0.0/16", gate="aiohttp_resolver")


@pytest.mark.asyncio
async def test_aiohttp_resolver_still_blocks_untrusted_private(monkeypatch):
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "10.0.0.0/8")

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {"hostname": host, "host": "192.168.1.5", "port": port, "family": family, "proto": 0, "flags": 0}
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve)
    with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
        await make_ssrf_safe_resolver().resolve("untrusted.lan", 443)


def test_requests_mixin_connect_time_allows_trusted_and_audits(monkeypatch, caplog):
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "nominatim.lan,10.0.0.0/8")
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", args[1] if len(args) > 1 else 443))],
    )
    import urllib3.connection

    seen: list[tuple] = []
    sock = object()

    def connect(address, *args, **kwargs):
        seen.append(address)
        return sock

    monkeypatch.setattr(urllib3.connection.connection, "create_connection", connect)
    connection = _safe_pool_classes()["https"].ConnectionCls("selfhosted.example", port=443)
    with caplog.at_level(logging.WARNING, logger="app.core.ssrf_http"):
        assert connection._new_conn() is sock
    assert seen == [("10.1.2.3", 443)]  # 连接用数值地址，主机名保持
    assert connection._dns_host == "selfhosted.example"
    _assert_audited(caplog, host="selfhosted.example", ip="10.1.2.3", entry="net:10.0.0.0/8", gate="requests_mixin")


# ── literal IP 形态 ────────────────────────────────────────────────────────


def test_literal_private_ip_allowed_within_whitelist_and_audited(monkeypatch, audit_records):
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "192.168.1.0/24")
    url = "https://192.168.1.10:8443/health"
    assert DataFabricSecurity.validate_url(url) == url
    _assert_audited(audit_records, host="192.168.1.10", ip="192.168.1.10", entry="net:192.168.1.0/24", gate="validate_url_literal")


def test_literal_private_ip_outside_whitelist_still_blocked(monkeypatch):
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "192.168.1.0/24")
    with pytest.raises(DataFabricSecurityError, match="private IP"):
        DataFabricSecurity.validate_url("https://192.168.2.10/health")


# ── fake-ip 豁免与受信出口的正交性 ──────────────────────────────────────────


def test_trusted_outlet_is_orthogonal_to_fake_ip_exemption(monkeypatch):
    """受信出口面向部署声明的真实私网目标；fake-ip 豁免面向白名单公开源 +
    代理保留段。未配受信白名单时 fake-ip 段仍只按原豁免口径判定。"""
    monkeypatch.delenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", raising=False)
    # 内置公开源 + fake-ip 段 → 原豁免不变
    assert sec._public_source_fake_ip_allowed("api.worldbank.org", "198.19.1.1") is True
    # 非公开源 + fake-ip 段 → 原拦截不变（不因受信出口存在而放宽）
    assert _trusted_private_match("internal.example", "198.19.1.1") is None
