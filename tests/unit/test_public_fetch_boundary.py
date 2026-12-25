"""fetch_external_json 取数边界（ADR-0357 WP2）——四类边界的钉子。

全部离线：白名单门走纯函数断言；重定向/字节帽用 fake session 脚本驱动
``tracked_provider_get`` 的手动跟随循环与有界读；超时用本地挂起 socket +
替换共享 client（绕开 SSRF 连接期钉扎对 loopback 的预期拒绝）；连接期
钉扎本身单列一条（loopback 在共享 client 上必然 fail-closed）。

纪律：``_PUBLIC_DATA_HOSTS_BUILTIN`` 清单被逐项钉住——白名单的任何扩大
（内置或测试期望）都必须同时改本文件（目标纪律：默认不扩大）。
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from app.core.ssrf_http import _PUBLIC_DATA_HOSTS_BUILTIN, is_public_data_host
from app.tools.public_fetch_tools import MAX_PAYLOAD_BYTES, validate_fetch_url


# ── 1. 白名单外主机被拒 ──────────────────────────────────────────────────


def test_builtin_whitelist_pinned_exactly():
    """内置白名单逐项钉住：扩大默认清单必须同时改本测试（不扩大纪律）。"""
    assert _PUBLIC_DATA_HOSTS_BUILTIN == frozenset({
        "*.amazonaws.com",
        "*.open-meteo.com",
        "adsb.lol",
        "air-quality-api.open-meteo.com",
        "api.adsb.lol",
        "api.airplanes.live",
        "api.census.gov",
        "api.censusreporter.org",
        "api.citybik.es",
        "api.gbif.org",
        "api.open-meteo.com",
        "api.opensky-network.org",
        "api.opentopodata.org",
        "api.rainviewer.com",
        "api.tidesandcurrents.noaa.gov",
        "api.unhcr.org",
        "api.water.usgs.gov",
        "api.waterdata.usgs.gov",
        "api.wheretheiss.at",
        "api.worldbank.org",
        "cdn.jsdelivr.net",
        "data.cityofnewyork.us",
        "data.unesco.org",
        "earth-search.aws.element84.com",
        "earthquake.usgs.gov",
        "ec.europa.eu",
        "en.wikipedia.org",
        "eonet.gsfc.nasa.gov",
        "gisco-services.ec.europa.eu",
        "macrostrat.org",
        "maps.mail.ru",
        "nominatim.openstreetmap.org",
        "opensky-network.org",
        "overpass-api.de",
        "overpass.kumi.systems",
        "overpass.private.coffee",
        "raw.githubusercontent.com",
        "restcountries.com",
        "router.project-osrm.org",
        "s3.amazonaws.com",
        "services.swpc.noaa.gov",
        "submarinecablemap.com",
        "tigerweb.geo.census.gov",
        "tilecache.rainviewer.com",
        "tiles.macrostrat.org",
        "unpkg.com",
        "valhalla1.openstreetmap.de",
        "volcanoes.usgs.gov",
        "waterdata.usgs.gov",
        "waterservices.usgs.gov",
        "www.rainviewer.com",
        "www.submarinecablemap.com",
        "www2.census.gov",
    })


def test_nonwhitelisted_public_host_rejected():
    cleaned, err = validate_fetch_url("https://example.com/api/data")
    assert cleaned is None
    assert err is not None
    assert "白名单" in err
    assert "DATA_FABRIC_PUBLIC_HOSTS" in err


def test_whitelisted_host_accepted():
    cleaned, err = validate_fetch_url("https://api.citybik.es/v2/networks/velib")
    assert err is None
    assert cleaned == "https://api.citybik.es/v2/networks/velib"


def test_wildcard_builtin_entry_matches_subdomain():
    assert is_public_data_host("bucket.s3.amazonaws.com")
    assert not is_public_data_host("s3.amazonaws.com.evil.test")


def test_env_extension_allows_new_host(monkeypatch):
    """env 扩展是运维配置出口：追加后白名单门放行（同一谓词单一事实源）。"""
    assert not is_public_data_host("data.example-op.gov")
    monkeypatch.setenv("DATA_FABRIC_PUBLIC_HOSTS", "data.example-op.gov, *.example-cdn.test")
    assert is_public_data_host("data.example-op.gov")
    assert is_public_data_host("a.example-cdn.test")
    cleaned, err = validate_fetch_url("https://data.example-op.gov/v1/sets")
    assert err is None and cleaned is not None
    # 未追加的主机仍拒绝
    assert validate_fetch_url("https://other.example-op.gov/x")[1] is not None


# ── 2. 重定向到白名单外主机不跟随 ────────────────────────────────────────


class _FakeResp:
    def __init__(self, status, headers=None, body=b'{"ok": true}'):
        self.status = status
        self.headers = headers or {}

        class _Content:
            async def read(self, n=-1):
                return body[:n] if isinstance(n, int) and n > 0 else body

        self.content = _Content()

    async def json(self, content_type="application/json"):
        return json.loads(self.content.read())


class _AsyncCtx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    """脚本化会话：按序回放响应；记录每次请求的 URL 与 allow_redirects。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return _AsyncCtx(self.script.pop(0))


def _install_fake_session(monkeypatch, session):
    from app.core import network as net_mod

    async def _client():
        return session

    monkeypatch.setattr(net_mod, "get_shared_client", _client)


@pytest.mark.asyncio
async def test_redirect_to_nonwhitelisted_host_not_followed(monkeypatch):
    """302 → 白名单外主机：门在跟随前拒绝（typed RedirectBlocked）。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    sess = _FakeSession([
        _FakeResp(302, {"Location": "https://example.com/evil.json"}),
        # 若被错误跟随，这里返回成功载荷——断言它绝不被消费
        _FakeResp(200, body=b'{"evil": true}'),
    ])
    _install_fake_session(monkeypatch, sess)
    gate_err = "白名单拒绝（测试门）"
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=1024, redirect_gate=lambda u: gate_err,
        tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "RedirectBlocked"
    assert result["error"] == gate_err
    # 只打了首跳请求；白名单外目标没有被发起任何请求
    assert len(sess.calls) == 1
    assert sess.calls[0][1]["allow_redirects"] is False


@pytest.mark.asyncio
async def test_redirect_to_private_ip_not_followed(monkeypatch):
    """302 → 私网 literal IP：SSRF 门拒绝（工具门与首跳同口径）。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get
    from app.tools.public_fetch_tools import validate_fetch_url

    sess = _FakeSession([
        _FakeResp(302, {"Location": "https://10.0.0.9/admin"}),
    ])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=1024,
        redirect_gate=lambda u: validate_fetch_url(u)[1],
        tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "RedirectBlocked"
    assert "SSRF" in result["error"] or "白名单" in result["error"]
    assert len(sess.calls) == 1


@pytest.mark.asyncio
async def test_redirect_within_whitelist_followed(monkeypatch):
    """302 → 白名单内 https 主机：门放行并跟随到最终载荷。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get
    from app.tools.public_fetch_tools import validate_fetch_url

    sess = _FakeSession([
        _FakeResp(302, {"Location": "https://raw.githubusercontent.com/d/data.json"}),
        _FakeResp(200, body=b'{"final": true}'),
    ])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=1024,
        redirect_gate=lambda u: validate_fetch_url(u)[1],
        tracker=ProviderHealthTracker(),
    )
    assert result == {"final": True}
    assert [u for u, _ in sess.calls] == [
        "https://api.citybik.es/x",
        "https://raw.githubusercontent.com/d/data.json",
    ]


@pytest.mark.asyncio
async def test_redirect_hop_cap_stops_loop(monkeypatch):
    """跳数上限：白名单内自指 302 循环在帽处 typed 停止（绝不无限跟随）。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get
    from app.tools.public_fetch_tools import validate_fetch_url

    gate = lambda u: validate_fetch_url(u)[1]  # noqa: E731
    loop_loc = {"Location": "https://api.citybik.es/loop"}
    sess = _FakeSession([_FakeResp(302, loop_loc) for _ in range(16)])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=1024, redirect_gate=gate,
        tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "RedirectLoop"
    assert len(sess.calls) == 6  # 1 首跳 + 5 跟随帽


# ── 3. 响应体大小与超时上限 ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_content_length_over_cap_rejected_before_read(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    sess = _FakeSession([
        _FakeResp(200, {"Content-Length": str(MAX_PAYLOAD_BYTES + 1)},
                  body=b'{}'),
    ])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=MAX_PAYLOAD_BYTES,
        tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "PayloadTooLarge"
    assert "超传输上限" in result["error"]


@pytest.mark.asyncio
async def test_body_over_cap_rejected(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    big = b'{"pad": "' + b"a" * (MAX_PAYLOAD_BYTES + 1) + b'"}'
    sess = _FakeSession([_FakeResp(200, body=big)])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=MAX_PAYLOAD_BYTES,
        tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "PayloadTooLarge"


@pytest.mark.asyncio
async def test_body_within_cap_parsed(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    sess = _FakeSession([_FakeResp(200, body=b'{"size": "ok"}')])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get(
        "test", "https://api.citybik.es/x", {},
        timeout=2.0, json_content_type=None,
        max_bytes=MAX_PAYLOAD_BYTES,
        tracker=ProviderHealthTracker(),
    )
    assert result == {"size": "ok"}


@pytest.mark.asyncio
async def test_timeout_is_total_wall_clock_cap(monkeypatch):
    """超时上限：ClientTimeout(total=timeout) 的墙钟语义在本缝真实生效。"""
    import aiohttp
    from app.core import network as net_mod
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    async def _hang(_reader, _writer):
        await asyncio.sleep(30)

    server = await asyncio.start_server(_hang, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    real_sessions = []

    async def _client():
        s = aiohttp.ClientSession()
        real_sessions.append(s)
        return s

    monkeypatch.setattr(net_mod, "get_shared_client", _client)
    try:
        started = time.monotonic()
        result = await tracked_provider_get(
            "test", f"http://127.0.0.1:{port}/slow", {},
            timeout=0.5, json_content_type=None,
            tracker=ProviderHealthTracker(),
        )
        elapsed = time.monotonic() - started
        assert result.get("error_type") == "TimeoutError"
        assert elapsed < 10  # 0.5s 帽生效，绝不等满 30s
    finally:
        for s in real_sessions:
            await s.close()
        # 不等 wait_closed：挂起连接的 handler（30s sleep）会拖住它；
        # server.close() 停止 accept 即可，剩余 socket 由事件循环关闭。
        server.close()


@pytest.mark.asyncio
async def test_tool_maps_boundary_errors_to_typed_codes(monkeypatch, tmp_path):
    """工具面：边界错误 error_type → 诚实 typed code（不塌缩成 upstream_error）。"""
    import app.tools.public_fetch_tools as pft

    async def _fake_cache(provider, url, ttl_s=0, timeout=0.0,
                          json_content_type=None, max_bytes=None,
                          redirect_gate=None):
        assert max_bytes == MAX_PAYLOAD_BYTES
        assert callable(redirect_gate)
        return {"error": "boom", "error_type": "RedirectBlocked",
                "redirect_target": "https://example.com/x"}

    monkeypatch.setattr(pft, "cached_get_json", _fake_cache)
    monkeypatch.setattr(pft, "ensure_workspace", lambda sid: tmp_path)
    reg = pft.ToolRegistry()
    pft.register_public_fetch_tools(reg)
    out = await asyncio.wait_for(
        reg.get("fetch_external_json")(
            url="https://api.citybik.es/v2/networks/velib",
            session_id="s-boundary"),
        timeout=10)
    assert out["success"] is False
    assert out["code"] == "redirect_blocked"
    assert out["redirect_target"] == "https://example.com/x"


# ── 4. 私网与元数据地址被拒 ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://inst.metadata.internal/latest/meta-data",
        "https://foo.local/secret",
        "https://svc.internal/health",
    ],
)
def test_metadata_and_internal_hostnames_rejected(url):
    cleaned, err = validate_fetch_url(url)
    assert cleaned is None
    assert err is not None


@pytest.mark.parametrize(
    "url",
    [
        "https://10.1.2.3/x",
        "https://172.16.0.9/x",
        "https://192.168.1.1/router",
        "https://127.0.0.1/admin",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/x",
        "https://[fd00::1]/x",
    ],
)
def test_private_literal_ips_rejected(url):
    cleaned, err = validate_fetch_url(url)
    assert cleaned is None
    assert err is not None


def test_hostname_resolving_to_private_ip_rejected(monkeypatch):
    """白名单主机被 DNS 污染解析到私网：预检门 fail-closed 拒绝。"""
    import socket

    real = socket.getaddrinfo

    def _poison(host, *a, **kw):
        if host == "api.citybik.es":
            return [(2, 1, 6, "", ("10.9.8.7", 443))]
        return real(host, *a, **kw)

    monkeypatch.setattr(socket, "getaddrinfo", _poison)
    cleaned, err = validate_fetch_url("https://api.citybik.es/v2/networks")
    assert cleaned is None
    assert err is not None
    assert "SSRF" in err


@pytest.mark.asyncio
async def test_connect_time_pin_blocks_loopback(monkeypatch):
    """连接期钉扎：绕过预检直打 loopback → SafeResolver fail-closed 拒绝。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    result = await tracked_provider_get(
        "test", "http://127.0.0.1:9/x", {},
        timeout=2.0, tracker=ProviderHealthTracker(),
        json_content_type=None,
    )
    assert "error" in result


# ── 5. F211：文本取数路径的传输层边界（有界读 / 重定向门）──────────────


@pytest.mark.asyncio
async def test_tracked_get_text_declared_length_over_cap_rejected(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get_text

    sess = _FakeSession([
        _FakeResp(200, {"Content-Length": str(1024 + 1)}, body=b"x"),
    ])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get_text(
        "test", "https://api.citybik.es/x", timeout=2.0,
        max_bytes=1024, tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "PayloadTooLarge"
    assert len(sess.calls) == 1


@pytest.mark.asyncio
async def test_tracked_get_text_body_over_cap_rejected(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get_text

    sess = _FakeSession([_FakeResp(200, body=b"a" * 1025)])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get_text(
        "test", "https://api.citybik.es/x", timeout=2.0,
        max_bytes=1024, tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "PayloadTooLarge"


@pytest.mark.asyncio
async def test_tracked_get_text_within_cap_returns_text(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get_text

    sess = _FakeSession([_FakeResp(200, body=b"a,b\n1,2\n")])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get_text(
        "test", "https://api.citybik.es/x", timeout=2.0,
        max_bytes=1024, tracker=ProviderHealthTracker(),
    )
    assert result == "a,b\n1,2\n"


@pytest.mark.asyncio
async def test_tracked_get_text_redirect_gate_blocks_nonwhitelisted(monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get_text

    sess = _FakeSession([
        _FakeResp(302, {"Location": "https://example.com/evil.csv"}),
        _FakeResp(200, body=b"evil"),
    ])
    _install_fake_session(monkeypatch, sess)
    result = await tracked_provider_get_text(
        "test", "https://api.citybik.es/x", timeout=2.0, max_bytes=1024,
        redirect_gate=lambda u: "blocked",
        tracker=ProviderHealthTracker(),
    )
    assert result.get("error_type") == "RedirectBlocked"
    assert len(sess.calls) == 1
    assert sess.calls[0][1]["allow_redirects"] is False
