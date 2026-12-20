"""公开数据源健康与缓存统计测试（ADR-0352 WP5/WP6）。

伪时钟（``monkeypatch.setattr("...time.time", lambda: fake_now)``，仓内既有
先例 ``test_provider_health_tracked_get.py``）+ 伪响应（``cached_get_json`` 的
``tracked_provider_get`` 打桩）覆盖：

- 缓存：命中/未命中计数、磁盘回填命中、TTL 过期、命中率（无请求 → None=未知）、
  条目数、最旧条目年龄、clear 全量复位；
- 健康：连续失败 → 熔断退避、冷静期后退出退避、record_success 打最近成功时间
  并退出退避、snapshot 披露 ``last_success_ts``（tracker 与 fabric bridge 双面）；
- 端点：auth-enforcing（无 Bearer → 401）、零事实 provider 行（时间戳 None），
  只读观测面零副作用。
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.lib import public_api_cache
from app.services import provider_health


# ── 缓存统计（伪时钟 + 伪响应）────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clean_cache():
    public_api_cache.clear_memory_cache()
    yield
    public_api_cache.clear_memory_cache()


@pytest.fixture
def fake_fetch(monkeypatch):
    """``tracked_provider_get`` 打桩：记录调用次数，恒返回成功 JSON。"""
    calls = {"n": 0}

    async def _fake(provider, url, params=None, *, method="GET", data=None,
                    timeout=30.0, json_content_type="application/json"):
        calls["n"] += 1
        return {"ok": True, "provider": provider}

    monkeypatch.setattr(public_api_cache, "tracked_provider_get", _fake)
    return calls


def test_cache_miss_then_hit_counts(monkeypatch, fake_fetch):
    now = 1_000.0
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now)
    asyncio.run(public_api_cache.cached_get_json("osrm", "https://x.example/1"))
    assert fake_fetch["n"] == 1
    asyncio.run(public_api_cache.cached_get_json("osrm", "https://x.example/1"))
    assert fake_fetch["n"] == 1, "TTL 内同 URL 必须命中缓存（不再回源）"
    stats = public_api_cache.cache_stats()
    assert stats["hits"] == 1 and stats["misses"] == 1
    assert stats["hit_rate"] == pytest.approx(0.5)
    assert stats["entries"] == 1
    assert stats["oldest_entry_age_s"] == pytest.approx(0.0)


def test_cache_expiry_with_fake_clock(monkeypatch, fake_fetch):
    now = 2_000.0
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now)
    asyncio.run(public_api_cache.cached_get_json("nominatim", "https://x.example/2"))
    # TTL（默认 3600s）内推进 10s → 命中（条目年龄 = 10s）
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now + 10)
    asyncio.run(public_api_cache.cached_get_json("nominatim", "https://x.example/2"))
    assert fake_fetch["n"] == 1
    assert public_api_cache.cache_stats()["oldest_entry_age_s"] == pytest.approx(10.0)
    # 推进超过 TTL → 过期回源（miss），条目以新时刻回填
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now + 3601)
    asyncio.run(public_api_cache.cached_get_json("nominatim", "https://x.example/2"))
    assert fake_fetch["n"] == 2
    stats = public_api_cache.cache_stats()
    assert stats["hits"] == 1 and stats["misses"] == 2
    assert stats["oldest_entry_age_s"] == pytest.approx(0.0)


def test_hit_rate_none_when_no_requests():
    stats = public_api_cache.cache_stats()
    assert stats["hit_rate"] is None, "无请求时命中率必须未知（None），绝不 0 冒充"
    assert stats["entries"] == 0 and stats["oldest_entry_age_s"] is None


def test_clear_resets_cache_and_stats(monkeypatch, fake_fetch):
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: 3_000.0)
    asyncio.run(public_api_cache.cached_get_json("gbif", "https://x.example/3"))
    assert public_api_cache.cache_stats()["entries"] == 1
    public_api_cache.clear_memory_cache()
    stats = public_api_cache.cache_stats()
    assert stats == {"hits": 0, "misses": 0, "hit_rate": None, "entries": 0,
                     "oldest_entry_age_s": None}


def test_error_response_not_cached_not_counted_as_hit(monkeypatch):
    """失败应答（{"error":...}）不写缓存也不算命中 —— 再次调用必须回源。"""
    calls = {"n": 0}

    async def _fail(provider, url, params=None, *, method="GET", data=None,
                    timeout=30.0, json_content_type="application/json"):
        calls["n"] += 1
        return {"error": "boom"}

    monkeypatch.setattr(public_api_cache, "tracked_provider_get", _fail)
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: 4_000.0)
    r1 = asyncio.run(public_api_cache.cached_get_json("amap", "https://x.example/4"))
    r2 = asyncio.run(public_api_cache.cached_get_json("amap", "https://x.example/4"))
    assert calls["n"] == 2 and "error" in r1 and "error" in r2
    stats = public_api_cache.cache_stats()
    assert stats["misses"] == 2 and stats["hits"] == 0 and stats["entries"] == 0


# ── 健康记账（伪时钟）──────────────────────────────────────────────────────


def test_tracker_snapshot_has_last_success_ts(monkeypatch):
    tracker = provider_health.ProviderHealthTracker()
    now = 10_000.0
    monkeypatch.setattr("app.services.provider_health.time.time", lambda: now)
    asyncio.run(tracker.record_success("amap"))
    snap = asyncio.run(tracker.snapshot())
    assert snap["amap"]["last_success_ts"] == pytest.approx(now)
    assert snap["amap"]["consecutive_errors"] == 0
    assert snap["amap"]["circuit_open"] is False


def test_tracker_consecutive_errors_open_circuit_then_recover(monkeypatch):
    tracker = provider_health.ProviderHealthTracker(error_threshold=3, recovery_seconds=300)
    now = 20_000.0
    monkeypatch.setattr("app.services.provider_health.time.time", lambda: now)
    for _ in range(3):
        asyncio.run(tracker.record_error("overpass"))
    snap = asyncio.run(tracker.snapshot())
    assert snap["overpass"]["consecutive_errors"] == 3
    assert snap["overpass"]["circuit_open"] is True, "连续失败达到阈值必须进入退避"
    assert snap["overpass"]["last_failure_ts"] == pytest.approx(now)

    # 冷静期内：不允许调用（仍退避）
    monkeypatch.setattr("app.services.provider_health.time.time", lambda: now + 100)
    assert asyncio.run(tracker.can_call("overpass")) is False

    # 冷静期后：退出退避（circuit_gates 悄悄复位）
    monkeypatch.setattr("app.services.provider_health.time.time", lambda: now + 301)
    assert asyncio.run(tracker.can_call("overpass")) is True
    snap2 = asyncio.run(tracker.snapshot())
    assert snap2["overpass"]["circuit_open"] is False


def test_tracker_success_exits_backoff_and_stamps(monkeypatch):
    tracker = provider_health.ProviderHealthTracker(error_threshold=1, recovery_seconds=300)
    base = 30_000.0
    monkeypatch.setattr("app.services.provider_health.time.time", lambda: base)
    asyncio.run(tracker.record_error("baidu"))
    assert (asyncio.run(tracker.snapshot()))["baidu"]["circuit_open"] is True
    later = base + 50
    monkeypatch.setattr("app.services.provider_health.time.time", lambda: later)
    asyncio.run(tracker.record_success("baidu"))
    snap = asyncio.run(tracker.snapshot())
    assert snap["baidu"]["circuit_open"] is False, "恢复成功必须退出退避"
    assert snap["baidu"]["last_success_ts"] == pytest.approx(later)
    assert snap["baidu"]["consecutive_errors"] == 0


def test_fabric_bridge_records_last_success_ts():
    bridge = provider_health.FabricHealthBridge()
    bridge.record_error("fabric:src-1")
    states = bridge.states()
    assert states["fabric:src-1"]["consecutive_errors"] == 1
    assert states["fabric:src-1"]["last_success_ts"] == 0.0
    bridge.record_success("fabric:src-1")
    states2 = bridge.states()
    assert states2["fabric:src-1"]["last_success_ts"] > 0
    assert states2["fabric:src-1"]["consecutive_errors"] == 0


# ── 只读端点 ───────────────────────────────────────────────────────────────


def _make_client() -> AsyncClient:
    from app.api.routes import public_source_status

    app = FastAPI()
    app.include_router(public_source_status.router, prefix="/api/v1")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


@pytest.mark.asyncio
async def test_endpoint_requires_auth():
    """auth-enforcing：无 Bearer → 401（不落匿名投影）。"""
    async with _make_client() as client:
        resp = await client.get("/api/v1/public-source-status")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_endpoint_projects_providers_and_cache(monkeypatch):
    from app.core.auth import get_current_user
    from app.api.routes import public_source_status as route

    async def _fake_snapshot():
        return {
            "amap": {"consecutive_errors": 2, "last_failure_ts": 111.0,
                     "last_success_ts": 90.0, "circuit_open": True,
                     "calls_last_minute": 3},
            "fabric:src-9": {"consecutive_errors": 1},
        }

    monkeypatch.setattr(provider_health.health_tracker, "snapshot", _fake_snapshot)
    app = FastAPI()
    app.include_router(route.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u1"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        resp = await client.get("/api/v1/public-source-status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    providers = {p["provider"]: p for p in body["providers"]}
    assert set(route.PROVIDER_NAMES) <= set(providers), "五个地图 provider 全量在列"
    amap = providers["amap"]
    assert amap["consecutive_errors"] == 2
    assert amap["backoff"] is True
    assert amap["last_success_ts"] == pytest.approx(90.0)
    assert amap["last_failure_ts"] == pytest.approx(111.0)
    zero = providers["tianditu"]  # 无任何记录的 provider → 零事实行
    assert zero["consecutive_errors"] == 0
    assert zero["last_success_ts"] is None and zero["last_failure_ts"] is None
    assert zero["backoff"] is False
    cache = body["cache"]
    assert set(cache) == {"hits", "misses", "hit_rate", "entries", "oldest_entry_age_s"}
    assert cache["hit_rate"] is None  # 测试进程内无缓存请求 → 未知
