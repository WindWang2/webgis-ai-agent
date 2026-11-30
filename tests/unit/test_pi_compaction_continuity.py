"""GOAL-20261129-01 WP3 — 压缩前后证据保持与 token 可见性单测。

口径：
- compaction 事件语义消费（此前宿主只发两条中文 SSE 行、
  result.tokensBefore/estimatedTokensAfter/firstKeptEntryId 全部丢弃）：
  typed 有界事实 + 检查点刷新 + SSE 加性披露；
- 失败/中止压缩**诚实披露**（C23：result 缺席 + errorMessage/aborted），
  绝不把失败压缩说成「压缩完成」；
- token 可见性：estimated（plan_budget 确定性规划）与 actual（vendor
  contextUsage 对账块）分列；provider 窗口未知 → window_unknown。
"""
from __future__ import annotations

import contextlib
import json

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_SCHEMA,
    extract_compaction_facts,
    load_continuation_checkpoint,
    observe_compaction_event,
)
from app.services.chat.pi_event_mapper import map_event_to_sse

SID = "sess-g01-wp3"

_COMPACT_END_OK = {
    "type": "compaction_end",
    "reason": "threshold",
    "result": {
        "summary": "VENDOR-SUMMARY-TEXT",
        "firstKeptEntryId": "e-12",
        "tokensBefore": 90000,
        "estimatedTokensAfter": 24000,
    },
}

_COMPACT_END_FAILED = {
    "type": "compaction_end",
    "reason": "manual",
    "errorMessage": "provider timeout while summarizing",
}


# ── typed 事实抽取（纯函数） ──────────────────────────────────────────────


def test_extract_compaction_facts_success():
    facts = extract_compaction_facts(_COMPACT_END_OK)
    assert facts is not None
    assert facts["ok"] is True
    assert facts["reason"] == "threshold"
    assert facts["tokens_before"] == 90000
    assert facts["estimated_tokens_after"] == 24000
    assert facts["first_kept_entry_id"] == "e-12"
    assert facts["aborted"] is False
    # vendor summary 文本不进事实块（有界事实，不携带内容）。
    assert "VENDOR-SUMMARY-TEXT" not in json.dumps(facts)
    assert "error" not in facts


def test_extract_compaction_facts_failure_is_honest():
    facts = extract_compaction_facts(_COMPACT_END_FAILED)
    assert facts is not None
    assert facts["ok"] is False
    assert facts["tokens_before"] is None
    assert facts["estimated_tokens_after"] is None
    assert facts["error"]
    assert len(facts["error"]) <= 160


def test_extract_compaction_facts_abort_and_will_retry():
    facts = extract_compaction_facts({
        "type": "compaction_end", "reason": "overflow",
        "aborted": True, "willRetry": True,
    })
    assert facts is not None
    assert facts["aborted"] is True
    assert facts["will_retry"] is True
    assert facts["ok"] is False


def test_extract_non_compaction_event_is_none():
    assert extract_compaction_facts({"type": "message_end"}) is None
    assert extract_compaction_facts({}) is None


# ── mapper：SSE 加性 typed 披露（诚实词） ─────────────────────────────────


def test_mapper_compaction_end_success_carries_facts():
    sse = map_event_to_sse(_COMPACT_END_OK, SID)
    assert "[上下文压缩完成]" in sse
    assert '"compaction"' in sse
    assert '"tokens_before": 90000' in sse
    assert "VENDOR-SUMMARY-TEXT" not in sse


def test_mapper_compaction_end_failure_is_not_called_success():
    sse = map_event_to_sse(_COMPACT_END_FAILED, SID)
    assert "[上下文压缩完成]" not in sse, "失败压缩不得宣成完成"
    assert "未完成" in sse
    assert '"ok": false' in sse


def test_mapper_compaction_start_unchanged_plain_line():
    sse = map_event_to_sse({"type": "compaction_start", "reason": "manual"}, SID)
    assert "[压缩上下文...]" in sse
    assert '"compaction"' not in sse


# ── 事件 → 检查点刷新（证据保持） ─────────────────────────────────────────


async def test_compaction_event_updates_checkpoint(monkeypatch):

    import app.services.chat.continuation_checkpoint as cc

    # fake 权威：plan 缺席（summary/mapspec 等 best-effort 留空即可）。
    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    store = cc.__dict__  # noqa: F841 — 占位避免误用
    fake_store = _FakeContinuationStore()
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)

    await observe_compaction_event(SID, "t-c1", _COMPACT_END_OK)
    cp = await load_continuation_checkpoint(SID)
    assert cp is not None and cp.get("_unavailable") is not True
    assert cp["schema"] == CHECKPOINT_SCHEMA
    assert cp["compaction"]["ok"] is True
    assert cp["compaction"]["tokens_before"] == 90000
    assert cp["source"] == "compaction"

    # 失败压缩同样落账（诚实记录，不隐瞒）。
    await observe_compaction_event(SID, "t-c2", _COMPACT_END_FAILED)
    cp2 = await load_continuation_checkpoint(SID)
    assert cp2["compaction"]["ok"] is False
    assert cp2["sequence"] == cp["sequence"] + 1

    # 非 compaction 事件零效应。
    seq_before = cp2["sequence"]
    await observe_compaction_event(SID, "t-c3", {"type": "message_end"})
    cp3 = await load_continuation_checkpoint(SID)
    assert cp3["sequence"] == seq_before


async def test_compaction_facts_survive_settle_refresh(monkeypatch):
    """mid-turn 压缩事实在 settle 刷新后向前携带（不被 source=settle 抹掉）。"""
    import app.services.chat.continuation_checkpoint as cc

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    fake_store = _FakeContinuationStore()
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)

    await observe_compaction_event(SID, "t-c1", _COMPACT_END_OK)
    # settle 刷新（无新压缩事实）—— compaction 记录必须仍在。
    await cc.refresh_after_settle(SID, "t-c2")
    cp = await load_continuation_checkpoint(SID)
    assert cp["compaction"]["ok"] is True
    assert cp["compaction"]["tokens_before"] == 90000
    assert cp["source"] == "settle"
    # 下一次真实压缩替换记录（不叠加）。
    await observe_compaction_event(SID, "t-c4", {
        "type": "compaction_end", "reason": "manual",
        "result": {"tokensBefore": 5000, "estimatedTokensAfter": 1200},
    })
    cp2 = await load_continuation_checkpoint(SID)
    assert cp2["compaction"]["tokens_before"] == 5000


class _FakeContinuationStore:
    """session_data_manager 形状的最小替身（_default_store 注入面）。"""

    def __init__(self):
        self.refs = {}
        self.aliases = {}
        self.writes = 0

    async def resolve_alias(self, sid, alias):
        return self.aliases.get((sid, alias), alias)

    async def store(self, sid, payload, prefix=""):
        self.writes += 1
        ref = f"ref:{prefix}:{self.writes}"
        self.refs[(sid, ref)] = payload
        return ref

    async def set_alias(self, sid, ref, alias):
        self.aliases[(sid, alias)] = ref

    async def get(self, sid, ref):
        return self.refs.get((sid, ref))

    async def overwrite(self, sid, ref, payload, **kw):
        if (sid, ref) not in self.refs:
            return False
        self.refs[(sid, ref)] = payload
        return True


# ── runtime 路由：continuation / token 可见性加性块 ──────────────────────


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    """与 test_session_runtime_view.py 同款 sqlite 会话工厂替身。"""
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'runtime.db'}",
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




async def test_runtime_route_continuation_and_token_visibility(
    db_factory, monkeypatch,
):
    import app.services.chat.continuation_checkpoint as cc

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    fake_store = _FakeContinuationStore()
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)
    await observe_compaction_event(SID, "t-rt", _COMPACT_END_OK)

    class _StubRpc:
        async def request(self, cmd, data=None):
            assert cmd == "get_session_stats"
            return {
                "totalMessages": 2, "toolCalls": 1,
                "contextUsage": {"tokens": 30000, "contextWindow": 128000,
                                 "percent": 23.4},
            }

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = _StubRpc()

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)

    from app.api.routes.session_model_views import get_session_runtime

    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    body = resp.model_dump() if hasattr(resp, "model_dump") else resp
    cont = body["continuation"]
    assert cont["available"] is True
    assert cont["checkpoint_id"].startswith("cc-")
    assert cont["compaction"]["tokens_before"] == 90000
    tv = cont["token_visibility"]
    # estimated：确定性规划（窗口来自 settings/描述符；未知 → 保守 8k 且
    # window_unknown=True，绝不编造厂商规格）。
    if tv["window_unknown"]:
        assert tv["estimated"]["context_window"] == 8192
    else:
        assert tv["estimated"]["context_window"] > 0
    assert tv["estimated"]["reserved_output"] > 0
    # actual：vendor contextUsage 对账块指针（available 时透传白名单键）。
    assert tv["actual"]["contextUsage"]["tokens"] == 30000
    assert tv["actual"]["available"] is True
