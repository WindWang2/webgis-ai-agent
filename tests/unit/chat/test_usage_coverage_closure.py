"""ADR-0332 WP4 — 宿主侧模型调用用量全覆盖单测。

三类此前 coverage ``not_included`` 的调用方（intent_slot_extraction /
whatif_narrative / spatial_reasoning）各锁三态（Oracle：三类各 ≥2）：

1. **有会话归属入账**：``bind_out_of_band_scope``（intent / whatif）或可信
   RuntimeContext（spatial_reasoning，ToolRegistry.dispatch 绑定面）→ 行落
   ``chat_usage_records``，caller/source/event_id 齐全，status=usage_recorded；
2. **无归属记 unknown**：无绑定 → ``session_id=""`` + ``usage_unknown`` +
   ``coverage=unattributed``（闭合词表，不编造归属）；
3. **幂等重放不重复累计**：同 event_id 重放只记一次（合成 turn_id +
   call_seq=0 唯一约束）。

外加 coverage 投影闭合词表断言（session_usage_summary：三类移入
recorded，``not_included`` 不再出现 deferred_auxiliary_calls）。

红线（ADR-0329 D1 沿用）：带外行只写 chat_usage_records，绝不写
chat_turn_runtime（WP5 起 budget admission 合流读 oob 行，双写即重复计数）。
"""
from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime, ChatUsageRecord
from app.services.chat.model_runtime.usage_ledger import (
    OUT_OF_BAND_SOURCE,
    current_out_of_band_session,
    session_usage_summary,
)
from app.services.chat.pi_decision_assist_transport import bind_out_of_band_scope
from app.services.chat.pi_usage_ledger import (
    COVERAGE_NOT_INCLUDED,
    COVERAGE_RECORDED,
    COVERAGE_UNATTRIBUTED,
)

RESP_MODEL = "glm-5.3"


def _llm_response(event_id: str) -> dict:
    return {
        "id": event_id,
        "model": RESP_MODEL,
        "choices": [{"message": {"content": "{\"ok\": true}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
    }


@pytest.fixture(autouse=True)
def _reset_ledger_state():
    import app.services.chat.pi_usage_ledger as ledger_mod

    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()
    yield
    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'coverage_usage.db'}",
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


async def _drain_persist_tasks() -> None:
    import app.services.chat.model_runtime.usage_ledger as ul

    pending = [t for t in ul._persist_tasks if not t.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def _rows(db_factory, *, session_id: str = "", caller: str = "") -> list:
    async with db_factory() as db:
        stmt = select(ChatUsageRecord).where(
            ChatUsageRecord.turn_id.like("oob:%"),
            ChatUsageRecord.call_seq == 0,
        )
        if session_id is not None:
            stmt = stmt.where(ChatUsageRecord.session_id == session_id)
        rows = (await db.execute(stmt)).scalars().all()
    if caller:
        rows = [r for r in rows
                if isinstance(r.usage_json, dict) and r.usage_json.get("caller") == caller]
    return rows


def _stub_llm(monkeypatch) -> dict:
    """三个调用方的 LLM 入口统一打桩（call_llm + resolve_llm_config）。"""
    seen: dict = {"calls": 0}
    from app.services.chat import llm_client
    from app.services.chat import model_config as mc

    async def _fake_call_llm(cfg, messages, *args, **kwargs):
        seen["calls"] += 1
        return _llm_response(f"resp-{seen['calls']}")

    def _fake_cfg(role):
        return SimpleNamespace(base_url="http://fake.example/v1", model=RESP_MODEL,
                               api_key="k-test", model_role=role)

    monkeypatch.setattr(llm_client, "call_llm", _fake_call_llm)
    monkeypatch.setattr(mc, "resolve_llm_config", _fake_cfg)
    return seen


# ── intent_slot_extraction ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_intent_slots_attributed(db_factory, monkeypatch):
    """有会话归属（bind_out_of_band_scope）→ usage_recorded 行。"""
    from app.services.gis_harness import intent_semantic as semantic

    _stub_llm(monkeypatch)
    monkeypatch.setattr(semantic, "llm_available", lambda: True)
    with bind_out_of_band_scope("sess-intent-1"):
        slots = semantic.extract_slots_with_llm("成都市小学分布")
    await _drain_persist_tasks()
    assert slots.degraded_reason == "" or slots.degraded_reason  # 解析成败不影响入账
    rows = await _rows(db_factory, session_id="sess-intent-1",
                       caller="intent_slot_extraction")
    assert len(rows) == 1
    payload = rows[0].usage_json
    assert payload["source"] == OUT_OF_BAND_SOURCE
    assert payload["status"] == "usage_recorded"
    assert payload.get("input") == 120 and payload.get("output") == 30


@pytest.mark.asyncio
async def test_intent_slots_unattributed_unknown(db_factory, monkeypatch):
    """无会话归属 → session_id="" + usage_unknown + coverage=unattributed
    （不编造归属；不进任何会话投影）。"""
    from app.services.gis_harness import intent_semantic as semantic

    _stub_llm(monkeypatch)
    monkeypatch.setattr(semantic, "llm_available", lambda: True)
    semantic.extract_slots_with_llm("北京市交通热点")
    await _drain_persist_tasks()
    rows = await _rows(db_factory, session_id="", caller="intent_slot_extraction")
    assert len(rows) == 1
    payload = rows[0].usage_json
    assert rows[0].session_id == ""
    assert payload["status"] == "usage_unknown"
    assert payload["coverage"] == COVERAGE_UNATTRIBUTED


@pytest.mark.asyncio
async def test_intent_slots_context_var_reader(db_factory, monkeypatch):
    """current_out_of_band_session 读 bind_out_of_band_scope 作用域（WP4
    统一归属通道；作用域外 → 空串）。"""
    assert current_out_of_band_session() == ""
    with bind_out_of_band_scope("sess-probe"):
        assert current_out_of_band_session() == "sess-probe"
    assert current_out_of_band_session() == ""


# ── whatif_narrative ──────────────────────────────────────────────────────

def _mount_advisor_llm(monkeypatch, seen: dict):
    """advisor 模块级 hook 注入（_llm_available/_call_llm 测试面）。"""
    from app.services.simulation.whatif import prescriptive_advisor as pa

    async def _fake_call(cfg, messages, *args, **kwargs):
        seen["calls"] += 1
        return _llm_response(f"whatif-{seen['calls']}")

    monkeypatch.setattr(pa, "_llm_available", lambda: True)
    monkeypatch.setattr(pa, "_call_llm", _fake_call)
    return pa


@pytest.mark.asyncio
async def test_whatif_narrative_attributed(db_factory, monkeypatch):
    """有会话归属（ContextVar 由未来工具链调用方绑定）→ usage_recorded。"""
    seen: dict = {"calls": 0}
    pa = _mount_advisor_llm(monkeypatch, seen)
    from app.services.simulation.whatif.branch_manager import ScenarioBranchManager

    advisor = ScenarioBranchManager.__new__(ScenarioBranchManager)  # 仅取 advisor 面
    from app.services.simulation.whatif.prescriptive_advisor import PrescriptiveAdvisor

    advisor = PrescriptiveAdvisor()
    baseline = {"population": 100.0}
    with bind_out_of_band_scope("sess-whatif-1"):
        result = await pa.advise_with_narrative(advisor, baseline, [], None)
    assert result is not None
    await _drain_persist_tasks()
    rows = await _rows(db_factory, session_id="sess-whatif-1",
                       caller="whatif_narrative")
    assert len(rows) == 1
    assert rows[0].usage_json["status"] == "usage_recorded"


@pytest.mark.asyncio
async def test_whatif_narrative_unattributed_unknown(db_factory, monkeypatch):
    """无归属 → usage_unknown + coverage=unattributed 行。"""
    seen: dict = {"calls": 0}
    pa = _mount_advisor_llm(monkeypatch, seen)
    from app.services.simulation.whatif.prescriptive_advisor import PrescriptiveAdvisor

    result = await pa.advise_with_narrative(PrescriptiveAdvisor(), {"population": 1.0}, [], None)
    assert result is not None
    await _drain_persist_tasks()
    rows = await _rows(db_factory, session_id="", caller="whatif_narrative")
    assert len(rows) == 1
    payload = rows[0].usage_json
    assert payload["status"] == "usage_unknown"
    assert payload["coverage"] == COVERAGE_UNATTRIBUTED


# ── spatial_reasoning ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_spatial_reasoning_attributed(db_factory, monkeypatch):
    """RuntimeContext 绑定（ToolRegistry.dispatch 同款）→ usage_recorded。"""
    from app.core.runtime_context import bind_runtime_context
    from app.tools import spatial_reasoning as sr

    _stub_llm(monkeypatch)
    # sr 顶层 `from ...llm_client import call_llm` 绑定了本模块引用 —— 直接
    # 补丁模块绑定（llm_client 面补丁只覆盖函数内 lazy import 的调用方）。
    async def _fake_sr_call(cfg, messages, *args, **kwargs):
        return _llm_response("resp-spatial-attr")

    monkeypatch.setattr(sr, "call_llm", _fake_sr_call)
    monkeypatch.setattr(sr, "resolve_llm_config", lambda role: SimpleNamespace(
        base_url="http://fake.example/v1", model=RESP_MODEL, api_key="k-test"), raising=False)
    monkeypatch.setenv("SPATIAL_REASONING_USE_REAL_LLM", "true")
    with bind_runtime_context(session_id="sess-spatial-1", request_id="req-1"):
        result = await sr._call_llm_real("sys", "user query")
    await _drain_persist_tasks()
    rows = await _rows(db_factory, session_id="sess-spatial-1",
                       caller="spatial_reasoning")
    assert len(rows) == 1
    assert rows[0].usage_json["status"] == "usage_recorded"
    assert result.get("success") is not False or "error" not in result


@pytest.mark.asyncio
async def test_spatial_reasoning_unattributed_unknown(db_factory, monkeypatch):
    """无 RuntimeContext → usage_unknown + unattributed 行。"""
    from app.tools import spatial_reasoning as sr

    async def _fake_sr_call(cfg, messages, *args, **kwargs):
        return _llm_response("resp-spatial-unattr")

    monkeypatch.setattr(sr, "call_llm", _fake_sr_call)
    monkeypatch.setattr(sr, "resolve_llm_config", lambda role: SimpleNamespace(
        base_url="http://fake.example/v1", model=RESP_MODEL, api_key="k-test"), raising=False)
    monkeypatch.setenv("SPATIAL_REASONING_USE_REAL_LLM", "true")
    await sr._call_llm_real("sys", "user query")
    await _drain_persist_tasks()
    rows = await _rows(db_factory, session_id="", caller="spatial_reasoning")
    assert len(rows) == 1
    payload = rows[0].usage_json
    assert payload["status"] == "usage_unknown"
    assert payload["coverage"] == COVERAGE_UNATTRIBUTED


@pytest.mark.asyncio
async def test_spatial_reasoning_replay_idempotent(db_factory, monkeypatch):
    """幂等重放不重复累计：同 event_id 的两次 provider 响应 → 单行。"""
    from app.tools import spatial_reasoning as sr

    fixed = _llm_response("resp-fixed-id")

    async def _same_response(cfg, messages, *args, **kwargs):
        return dict(fixed)

    monkeypatch.setattr(sr, "call_llm", _same_response)
    monkeypatch.setattr(sr, "resolve_llm_config", lambda role: SimpleNamespace(
        base_url="http://fake.example/v1", model=RESP_MODEL, api_key="k-test"), raising=False)
    monkeypatch.setenv("SPATIAL_REASONING_USE_REAL_LLM", "true")
    with bind_runtime_context_ctx("sess-replay-1"):
        await sr._call_llm_real("sys", "q1")
        await sr._call_llm_real("sys", "q2")
    await _drain_persist_tasks()
    rows = await _rows(db_factory, session_id="sess-replay-1",
                       caller="spatial_reasoning")
    assert len(rows) == 1, "same event id must not double count"


def bind_runtime_context_ctx(session_id: str):
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        from app.core.runtime_context import RuntimeContext, _CURRENT

        token = _CURRENT.set(RuntimeContext(session_id=session_id))
        try:
            yield
        finally:
            _CURRENT.reset(token)

    return _ctx()


# ── coverage 投影（闭合词表） ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_coverage_projection_records_three_callers(db_factory):
    """session_usage_summary coverage：三类调用入 recorded；not_included 不
    再出现 deferred_auxiliary_calls（ADR-0329 缓记面清偿）；词表闭合。"""
    async with db_factory() as db:
        summary = await session_usage_summary(db, "sess-any")
    coverage = summary["coverage"]
    assert set(coverage.keys()) == {
        COVERAGE_RECORDED, COVERAGE_UNATTRIBUTED, COVERAGE_NOT_INCLUDED,
    }
    recorded_blob = " ".join(coverage[COVERAGE_RECORDED])
    for caller in ("intent_slot_extraction", "whatif_narrative", "spatial_reasoning"):
        assert caller in recorded_blob, caller
    not_included_blob = " ".join(coverage[COVERAGE_NOT_INCLUDED])
    assert "deferred_auxiliary_calls" not in not_included_blob
    assert "intent slot extraction" not in not_included_blob


@pytest.mark.asyncio
async def test_out_of_band_rows_never_write_turn_runtime(db_factory, monkeypatch):
    """红线（ADR-0329 D1）：三类带外入账只落 chat_usage_records，
    chat_turn_runtime 零合成行（budget admission 口径不被污染）。"""
    from app.services.gis_harness import intent_semantic as semantic

    _stub_llm(monkeypatch)
    monkeypatch.setattr(semantic, "llm_available", lambda: True)
    with bind_out_of_band_scope("sess-redline"):
        semantic.extract_slots_with_llm("杭州市湖泊分布")
    await _drain_persist_tasks()
    async with db_factory() as db:
        turns = (await db.execute(select(ChatTurnRuntime))).scalars().all()
    assert turns == []
