"""WP2 — compaction_end 闭合词表 typed 事实块单测。

覆盖：
1. 字段齐全（tokensBefore / estimatedTokensAfter / firstKeptEntryId）→ 三字段进
   pi_event_mapper typed 事实块、续作检查点 compaction 记录与
   GET /chat/sessions/{id}/runtime 的 continuation 块，vendor summary 不进事实块；
2. 字段缺席或非法类型 → 闭合词表记 ``"unknown"``（不编造）；
3. 失败/中止压缩 → 诚实披露（不宣成完成）且 ``context_shape_changed=False``，
   mid-turn 压缩记录经 settle 刷新向前携带语义不变；
4. ``_drain_stale_events`` 守卫原样丢弃 turn 外残留事件，不触发检查点刷新。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from types import SimpleNamespace

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent_pi_bridge import PiBridge
from app.services.chat.continuation_checkpoint import (
    extract_compaction_facts,
    load_continuation_checkpoint,
    observe_compaction_event,
    refresh_after_settle,
)
from app.services.chat.pi_event_mapper import (
    COMPACTION_END_FAILED_MSG,
    COMPACTION_END_MSG,
    COMPACTION_FACT_FIELDS,
    COMPACTION_REASONS,
    COMPACTION_STATUSES,
    COMPACTION_UNKNOWN,
    build_compaction_fact_block,
    map_event_to_sse,
)

SID = "sess-p6-wp2"


class _MemCheckpointStore:
    def __init__(self) -> None:
        self.refs: dict[tuple[str, str], dict] = {}
        self.aliases: dict[tuple[str, str], str] = {}
        self.writes = 0

    async def resolve_alias(self, sid: str, alias: str) -> str:
        return self.aliases.get((sid, alias), alias)

    async def store(self, sid: str, payload: dict, prefix: str = "") -> str:
        self.writes += 1
        ref = f"ref:{prefix}:{self.writes}"
        self.refs[(sid, ref)] = payload
        return ref

    async def set_alias(self, sid: str, ref: str, alias: str) -> None:
        self.aliases[(sid, alias)] = ref

    async def get(self, sid: str, ref: str):
        return self.refs.get((sid, ref))

    async def overwrite(self, sid: str, ref: str, payload: dict, **kw) -> bool:
        if (sid, ref) not in self.refs:
            return False
        self.refs[(sid, ref)] = payload
        return True


def _parse_sse_payload(sse_text: str) -> dict:
    for line in sse_text.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    raise AssertionError(f"no data line in SSE: {sse_text!r}")


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'wp2_runtime.db'}",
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


async def test_compaction_all_fields_enter_mapper_checkpoint_and_runtime(
    db_factory, monkeypatch,
):
    """① 字段齐全 → 三字段进 typed 事实块 + 检查点 + /runtime；summary 不进块。"""
    import app.agent_pi_bridge as bridge_mod
    import app.services.chat.continuation_checkpoint as cc
    from app.api.routes.session_model_views import get_session_runtime

    fake_store = _MemCheckpointStore()

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)

    event = {
        "type": "compaction_end",
        "reason": "threshold",
        "result": {
            "summary": "VENDOR_SUMMARY_MUST_NEVER_LEAK",
            "tokensBefore": 91234,
            "estimatedTokensAfter": 24680,
            "firstKeptEntryId": "entry-99",
        },
    }

    # 1) mapper 纯函数 + SSE 面
    block = build_compaction_fact_block(event)
    assert block is not None
    assert tuple(block.keys()) == COMPACTION_FACT_FIELDS
    assert block["status"] == "completed" and block["status"] in COMPACTION_STATUSES
    assert block["reason"] == "threshold" and block["reason"] in COMPACTION_REASONS
    assert block["tokens_before"] == 91234
    assert block["estimated_tokens_after"] == 24680
    assert block["first_kept_entry_id"] == "entry-99"
    assert block["context_shape_changed"] is True

    sse = map_event_to_sse(event, SID)
    assert sse is not None
    assert "VENDOR_SUMMARY_MUST_NEVER_LEAK" not in sse
    sse_data = _parse_sse_payload(sse)
    assert sse_data["content"] == COMPACTION_END_MSG
    assert sse_data["compaction"]["typed_facts"] == block

    # 2) 检查点落账 + mid-turn settle 向前携带
    await observe_compaction_event(SID, "t-wp2-1", event)
    await refresh_after_settle(SID, "t-wp2-1")
    cp = await load_continuation_checkpoint(SID)
    assert cp is not None
    assert cp["source"] == "settle"
    assert cp["compaction"]["typed_facts"] == block
    assert "VENDOR_SUMMARY_MUST_NEVER_LEAK" not in json.dumps(cp)

    # 3) GET /chat/sessions/{id}/runtime 的 continuation 块
    class _StubRpc:
        async def request(self, cmd, data=None):
            return {"totalMessages": 2, "toolCalls": 0}

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = _StubRpc()

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)
    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    body = resp.model_dump()
    rt_comp = body["continuation"]["compaction"]
    assert rt_comp["typed_facts"] == block
    assert "VENDOR_SUMMARY_MUST_NEVER_LEAK" not in json.dumps(body)


async def test_compaction_missing_or_invalid_fields_record_unknown(
    db_factory, monkeypatch,
):
    """② 字段缺席/非合法值 → 闭合词表统一记 unknown（不编造），贯穿三面。"""
    import app.agent_pi_bridge as bridge_mod
    import app.services.chat.continuation_checkpoint as cc
    from app.api.routes.session_model_views import get_session_runtime

    fake_store = _MemCheckpointStore()

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)

    # 全部缺席 + 非词表 reason + 布尔/负值/浮点/非字符串非法输入
    partial_event = {
        "type": "compaction_end",
        "reason": "unrecognized_future_reason",
        "result": {
            "summary": "VENDOR_SUMMARY_PARTIAL_DROP",
            "tokensBefore": True,          # bool 不是有效 token 数
            "estimatedTokensAfter": -10,   # 负数非法
            "firstKeptEntryId": "   ",     # 空白串缺席
        },
    }
    block = build_compaction_fact_block(partial_event)
    assert block == {
        "status": "completed",
        "reason": COMPACTION_UNKNOWN,
        "tokens_before": COMPACTION_UNKNOWN,
        "estimated_tokens_after": COMPACTION_UNKNOWN,
        "first_kept_entry_id": COMPACTION_UNKNOWN,
        "context_shape_changed": True,
    }
    assert block["status"] in COMPACTION_STATUSES
    assert block["reason"] in COMPACTION_REASONS

    # 边界畸形值：inf/非整数浮点/非字符串 keptId（含控制符）不得崩或静默强转
    edge_invalid_block = build_compaction_fact_block({
        "type": "compaction_end",
        "reason": "overflow",
        "result": {
            "tokensBefore": float("inf"),
            "estimatedTokensAfter": 12.9,
            "firstKeptEntryId": 123,
        },
    })
    assert edge_invalid_block == {
        "status": "completed",
        "reason": "overflow",
        "tokens_before": COMPACTION_UNKNOWN,
        "estimated_tokens_after": COMPACTION_UNKNOWN,
        "first_kept_entry_id": COMPACTION_UNKNOWN,
        "context_shape_changed": True,
    }
    assert build_compaction_fact_block({
        "type": "compaction_end",
        "reason": "threshold",
        "result": {"tokensBefore": 1, "estimatedTokensAfter": 0, "firstKeptEntryId": True},
    })["first_kept_entry_id"] == COMPACTION_UNKNOWN

    # 部分字段存在（仅 tokensBefore）→ 其余两项记 unknown
    half_event = {
        "type": "compaction_end",
        "reason": "manual",
        "result": {"tokensBefore": 5000},
    }
    half_block = build_compaction_fact_block(half_event)
    assert half_block == {
        "status": "completed",
        "reason": "manual",
        "tokens_before": 5000,
        "estimated_tokens_after": COMPACTION_UNKNOWN,
        "first_kept_entry_id": COMPACTION_UNKNOWN,
        "context_shape_changed": True,
    }

    sse = map_event_to_sse(partial_event, SID)
    assert sse is not None
    assert "VENDOR_SUMMARY_PARTIAL_DROP" not in sse
    assert _parse_sse_payload(sse)["compaction"]["typed_facts"] == block

    await observe_compaction_event(SID, "t-wp2-2", partial_event)
    cp = await load_continuation_checkpoint(SID)
    assert cp is not None
    assert cp["compaction"]["typed_facts"] == block

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = SimpleNamespace(request=lambda *a, **kw: asyncio.sleep(0, result={}))

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)
    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    assert resp.model_dump()["continuation"]["compaction"]["typed_facts"] == block


async def test_compaction_failure_and_abort_honest_no_shape_change(monkeypatch):
    """③ 失败/中止压缩 → 诚实披露、context_shape_changed=False、缺席字段记 unknown。"""
    import app.services.chat.continuation_checkpoint as cc

    fake_store = _MemCheckpointStore()

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)

    failed = {
        "type": "compaction_end",
        "reason": "manual",
        "errorMessage": "provider timeout while summarizing",
    }
    aborted = {
        "type": "compaction_end",
        "reason": "overflow",
        "aborted": True,
        "willRetry": True,
    }

    for ev, expected_status in ((failed, "failed"), (aborted, "aborted")):
        sse = map_event_to_sse(ev, SID)
        assert sse is not None
        sse_data = _parse_sse_payload(sse)
        assert sse_data["content"] == COMPACTION_END_FAILED_MSG
        assert "[上下文压缩完成]" not in sse_data["content"]
        facts = extract_compaction_facts(ev)
        assert facts is not None
        assert facts["ok"] is False
        assert facts["tokens_before"] is None
        assert facts["estimated_tokens_after"] is None
        tf = facts["typed_facts"]
        assert tf["status"] == expected_status
        assert tf["context_shape_changed"] is False
        assert tf["tokens_before"] == COMPACTION_UNKNOWN
        assert tf["estimated_tokens_after"] == COMPACTION_UNKNOWN
        assert tf["first_kept_entry_id"] == COMPACTION_UNKNOWN

    await observe_compaction_event(SID, "t-wp2-f", aborted)
    cp = await load_continuation_checkpoint(SID)
    assert cp is not None
    assert cp["compaction"]["ok"] is False
    assert cp["compaction"]["typed_facts"]["status"] == "aborted"
    assert cp["compaction"]["typed_facts"]["context_shape_changed"] is False


async def test_drain_stale_events_guard_discards_outside_turn_compaction(monkeypatch):
    """④ _drain_stale_events 守卫原样丢弃 turn 外残留 compaction 事件，不刷新检查点。"""
    import app.services.chat.continuation_checkpoint as cc

    observed = []

    async def _spy(*args, **kwargs):
        observed.append(args)

    monkeypatch.setattr(cc, "observe_compaction_event", _spy)

    q: asyncio.Queue = asyncio.Queue(maxsize=16)
    q.put_nowait({"type": "compaction_start", "reason": "manual"})
    q.put_nowait({
        "type": "compaction_end",
        "reason": "manual",
        "result": {"tokensBefore": 12000, "estimatedTokensAfter": 4000},
    })

    bridge = PiBridge.__new__(PiBridge)
    bridge._rpc = SimpleNamespace(events=q)

    dropped = await bridge._drain_stale_events()
    assert dropped == 2
    assert q.empty()
    assert observed == []
