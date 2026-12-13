"""ADR-0339 WP1 — GET /chat/sessions/{id}/pi-observability 端点单测。

覆盖（任务书 Oracle：≥5 用例）：
1. 字段齐全：六块（provider_health / strict_fallback / provider_switch /
   usage_summary / cache_hit_rate / continuation_checkpoint）+ 既有键零漂移；
2. 会话归属拒绝：require_owned_session 同源守卫，越权 404 不泄漏存在性；
3. 空会话零值：无 turn 行 → totals 零 + cache unknown + checkpoint absent
   （不产假值）；
4. cache 指标计算：seeded 行 → cache_hit_rate 与行级合计一致；
5. strict 回落计数：strict_compat 台账注入 → fallbacks_observed 计数；
6. provider_switch 披露：会话过滤计数与事件投影。

归属测试走真实依赖（TestClient + dependency_overrides），与
test_portable_session.py 同款；其余直接调端点函数（runtime view 同款）。
"""
from __future__ import annotations

import contextlib
import json
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime
from app.services.chat.model_runtime.routing import (
    record_provider_switch,
    reset_provider_switch_stats_for_tests,
)

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
SID = "sess-pi-obs"


@pytest.fixture(autouse=True)
def _reset_switch_stats(monkeypatch, tmp_path):
    # decision_log 全文件级重定向（同 chaos 文件纪律）：披露事件绝不落真实
    # logs/tool_decisions.jsonl。teardown 前等后台写队列排空（异步补写会
    # 打到恢复后的真实路径）。
    import time

    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "obs-decisions.jsonl")
    reset_provider_switch_stats_for_tests()
    yield
    deadline = time.time() + 5
    while time.time() < deadline:
        with dl._bg_lock:
            if dl._bg_inflight == 0:
                break
        time.sleep(0.01)
    reset_provider_switch_stats_for_tests()


@pytest.fixture
def clean_health():
    from app.services.chat.model_runtime.health import get_llm_provider_health

    health = get_llm_provider_health()
    health.reset()
    yield health
    health.reset()


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'pi_obs.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _patched():
        async with fac() as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", _patched)
    yield fac
    await eng.dispose()


def _turn(session: str, *, total: int, cache_read: int):
    return ChatTurnRuntime(
        session_id=session, turn_id=f"turn-{session}-{total}-{cache_read}",
        requested_model="glm-5.3", effective_model="glm-5.3",
        tokens_input=total // 2, tokens_output=total - total // 2,
        tokens_cache_read=cache_read, tokens_cache_write=0,
        tokens_total=total + cache_read, cost_total=None,
        cost_source="unknown", status="applied", created_at=NOW,
    )


async def _call_endpoint(db_factory):
    from app.api.routes.session_model_views import get_session_pi_observability

    async with db_factory() as db:
        resp = await get_session_pi_observability(SID, _conv=None, db=db)
    return json.loads(resp.model_dump_json())


# ── 1. 字段齐全（含加性块） ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pi_observability_fields_complete(db_factory, clean_health):
    clean_health.record_failure("webgis", "glm-5.3", kind="rate_limit")
    async with db_factory() as db:
        db.add(_turn(SID, total=600, cache_read=400))
        await db.commit()

    payload = await _call_endpoint(db_factory)

    assert payload["session_id"] == SID
    for block in (
        "provider_health", "strict_fallback", "provider_switch",
        "usage_summary", "cache_hit_rate", "continuation_checkpoint",
    ):
        assert block in payload, f"missing block: {block}"
    assert payload["provider_health"], "健康表投影不应为空（有失败记录）"
    entry = next(iter(payload["provider_health"].values()))
    assert "cooldown_remaining_s" in entry and "capability_mismatch" in entry
    assert payload["strict_fallback"]["available"] is True
    assert "fallbacks_observed" in payload["strict_fallback"]
    assert payload["provider_switch"]["available"] is True
    assert {"total", "session_count", "session_events"} <= set(payload["provider_switch"])
    assert payload["usage_summary"]["available"] is True
    assert {"totals", "cost_total_micro_usd", "cost_source", "turns_recorded"} <= set(
        payload["usage_summary"]
    )


# ── 2. 会话归属拒绝（真实依赖路径） ───────────────────────────────────────


def _client(monkeypatch, *, owned: bool):
    from app.api.routes import session_model_views as smv
    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db
    from app.services.auth_history_bridge import require_owned_session

    async def _owned():
        return object()  # 依赖语义只提供归属事实，端点不消费行内容

    async def _refused():
        raise HTTPException(status_code=404, detail="Session not found")

    async def _db():
        yield object()

    app = FastAPI()
    app.include_router(smv.router)
    app.dependency_overrides[require_owned_session] = _owned if owned else _refused
    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user_optional] = lambda: {"user_id": "u-1"}
    app.dependency_overrides[get_owner_token] = lambda: None
    return TestClient(app)


def test_pi_observability_owner_refused_404(monkeypatch):
    """越权/缺席 → 404（与 runtime/usage 同方向，不泄漏存在性）。"""
    client = _client(monkeypatch, owned=False)
    resp = client.get(f"/sessions/{SID}/pi-observability")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Session not found"


def test_pi_observability_owner_ok_reaches_handler(monkeypatch):
    client = _client(monkeypatch, owned=True)
    resp = client.get(f"/sessions/{SID}/pi-observability")
    assert resp.status_code == 200
    body = resp.json()
    assert body["session_id"] == SID
    # db 为哑对象 → 用量块诚实降级（不伪造 totals）
    assert body["usage_summary"]["available"] is False


# ── 3. 空会话零值（不写假值） ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pi_observability_empty_session_zero_values(db_factory):
    payload = await _call_endpoint(db_factory)

    usage = payload["usage_summary"]
    assert usage["available"] is True
    assert usage["totals"]["input"] == 0 and usage["totals"]["total"] == 0
    assert usage["turns_recorded"] == 0
    # 分母 0 → unknown（不产 0.0 冒充实测值）
    assert payload["cache_hit_rate"]["state"] == "unknown"
    assert payload["cache_hit_rate"]["rate"] is None
    assert payload["continuation_checkpoint"]["status"] == "absent"
    assert payload["provider_switch"]["session_count"] == 0


# ── 4. cache 指标计算 ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pi_observability_cache_metric_matches_rows(db_factory):
    async with db_factory() as db:
        db.add_all([
            _turn(SID, total=600, cache_read=400),
            _turn(SID, total=300, cache_read=100),
        ])
        await db.commit()

    payload = await _call_endpoint(db_factory)

    view = payload["cache_hit_rate"]
    assert view["state"] == "measured"
    # rows: input=300+150=450, cache_read=500 → 500/950
    assert view["rate"] == pytest.approx(round(500 / 950, 6))
    assert view["cache_read"] == 500
    totals = payload["usage_summary"]["totals"]
    assert totals["cacheRead"] == 500


# ── 5. strict 回落计数 ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pi_observability_strict_fallback_count(db_factory, monkeypatch, tmp_path):
    from app.services.chat.model_runtime import strict_compat

    strict_compat.reset_strict_compat_for_tests()
    try:
        # decision_log 写入重定向到 tmp（不污染真实 JSONL）
        import app.services.chat.decision_log as dl

        monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "decisions.jsonl")
        strict_compat.record_vendor_strict_fallback("t1", "invalid_tool_schema")
        strict_compat.record_vendor_strict_fallback("t2", "invalid_tool_schema")

        payload = await _call_endpoint(db_factory)
    finally:
        strict_compat.reset_strict_compat_for_tests()

    sf = payload["strict_fallback"]
    assert sf["available"] is True
    assert sf["fallbacks_observed"] == 2
    # fallback_signal_stats 既有词表（strict_400_total / fallback_applied /
    # precision）；本端点只透传，不改词表。
    assert sf["signal"].get("strict_400_total") == 2
    assert sf["signal"].get("fallback_applied") == 2


# ── 6. provider_switch 披露 ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pi_observability_provider_switch_session_filtering(
    db_factory, monkeypatch, tmp_path,
):
    # decision_log 写入重定向到 tmp（record_provider_switch 会落账——
    # 不打补丁会污染真实 logs/tool_decisions.jsonl，pi_doctor 扫描面）。
    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "decisions.jsonl")
    record_provider_switch(
        role="execution", from_model="m-a", to_model="m-b",
        direction="fallback", trigger="cooldown",
        reason_codes=("primary_cooldown:30s", "fallback_first_capable"),
        session_id=SID,
    )
    record_provider_switch(
        role="execution", from_model="m-b", to_model="m-a",
        direction="failback", trigger="recovery",
        session_id="", attribute_session=False,  # 进程级恢复：无归属
    )
    record_provider_switch(
        role="planner", from_model="m-a", to_model="m-c",
        direction="fallback", trigger="capability",
        reason_codes=("capability_skip:m-a:tools",),
        session_id="sess-other",
    )

    payload = await _call_endpoint(db_factory)

    ps = payload["provider_switch"]
    assert ps["available"] is True
    assert ps["session_count"] == 1  # 只数本会话（failback 无归属不计）
    assert ps["total"] == 3  # 全局计数如实分列
    session_events = ps["session_events"]
    assert len(session_events) == 1
    assert all(e["session_id"] == SID for e in session_events)
    assert session_events[0]["direction"] == "fallback"
    assert session_events[0]["reason_codes"] == [
        "primary_cooldown:30s", "fallback_first_capable",
    ]
    # ADR-0342 WP1：归属三桶 + 归属率（加性键；failback 设计性不归属
    # 单列 unattributed_by_design，不进分母 → ratio = 2/2 = 1.0）
    assert ps["attributed"] == 2
    assert ps["unattributed"] == 0
    assert ps["unattributed_by_design"] == 1
    assert ps["attributed_ratio"] == 1.0
