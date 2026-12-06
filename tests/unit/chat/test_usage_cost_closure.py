"""ADR-0329 — 用量与成本闭环单测（goal P5 WP4）。

覆盖（任务书 Oracle：与 test_pi_usage_ledger.py 累计 ≥10 用例）：
1. 宿主侧带外调用入账（decision_assist classify：provider 响应一到达即
   后台入账，caller/source/event_id/duration 齐全，价格表估算成本）；
2. 幂等重放不重复累计（合成 turn_id + (turn_id, call_seq=0) 唯一约束）；
3. 回落/不可用路径：解析失败有账；超时无 usage 诚实不记；usage 对象缺席
   不写假值行；缺字段记 ``usage_unknown``；
4. 两套账本合流：宿主 turn + 宿主带外 + Pi 台账（vendor appendUsage）的
   totals/cost 合一，cost_source 闭合四态各 1 例；价格表缺项 → cost None
   + unknown；
5. runtime ``continuation.usage_summary`` 加性字段（Dict 投影零漂移）；
6. ``usage_recorder_unavailable`` stderr 行的 typed 投影（状态 + 原因码
   封闭词表，自由文本不出进程，宿主接收时刻）。
"""
from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime, ChatUsageRecord
from app.services.chat.model_runtime.usage_ledger import (
    OUT_OF_BAND_SOURCE,
    OUT_OF_BAND_TURN_ID_PREFIX,
    build_out_of_band_fact,
    out_of_band_turn_id,
    out_of_band_usage_totals,
    persist_out_of_band_record,
    reset_price_table_cache,
    session_usage_summary,
)
from app.services.chat.pi_decision_assist_transport import (
    DecisionTransportOutputInvalid,
    HostDecisionTransport,
    bind_out_of_band_scope,
)
from app.services.chat.pi_decision import DecisionTransportUnavailable
from app.services.chat.pi_event_mapper import build_usage_fact_block
from app.services.chat.pi_rpc_client import (
    PiStderrDiagnostics,
    classify_usage_recorder_diagnostic,
)
from app.services.chat.pi_usage_ledger import (
    ledger_for_session,
    observe_usage_event as ledger_observe,
)

SID = "sess-p5-closure"


# ── fixtures ─────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_ledger_state():
    """进程内 Pi 台账/能力缓存按用例隔离（与既有 WP3 套件同口径）。"""
    import app.services.chat.pi_usage_ledger as ledger_mod

    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()
    yield
    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()


@pytest.fixture
def price_table(monkeypatch):
    """注入宿主价格表并清缓存（glm-5.3: in $2/1M, out $8/1M）。"""
    monkeypatch.setenv("SESSION_MODEL_PRICE_TABLE_JSON", json.dumps({
        "glm-5.3": {"input_usd_per_1m": 2.0, "output_usd_per_1m": 8.0},
    }))
    reset_price_table_cache()
    yield
    reset_price_table_cache()


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'closure_usage.db'}",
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
    """等待 fire-and-forget 入账任务完成（测试确定性）。"""
    import app.services.chat.model_runtime.usage_ledger as ul

    pending = [t for t in ul._persist_tasks if not t.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _patch_checkpoint_authorities(monkeypatch):
    import app.services.chat.continuation_checkpoint as cc

    class _MemStore:
        refs: dict = {}
        aliases: dict = {}
        writes = 0

        async def resolve_alias(self, sid, alias):
            return alias

        async def store(self, sid, payload, prefix=""):
            type(self).writes = getattr(type(self), "writes", 0) + 1
            ref = f"ref:{prefix}:{type(self).writes}"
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

    fake = _MemStore()

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    monkeypatch.setattr(cc, "_default_store", lambda: fake)
    return fake


def _patch_runtime_bridge(monkeypatch):
    import app.agent_pi_bridge as bridge_mod

    class _StubRpc:
        async def request(self, cmd, data=None):
            return {"totalMessages": 1, "toolCalls": 0}

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = _StubRpc()

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)


# ── 带外调用桩（OpenAI 兼容响应） ────────────────────────────────────────


class _StubConfig:
    base_url = "http://llm.local/v1"
    model = "glm-5.3"
    api_key = "sk-test"
    use_prompt_caching = False
    max_tokens = 256
    temperature = 0.2
    timeout_s = 10.0


_CLASSIFY_CONTEXT = {
    "state": {"task_type": "simple_view"},
    "questions": {
        "task": {
            "type": "choice",
            "instructions": "选任务",
            "criteria": {"density_map": "密度", "simple_view": "浏览"},
        },
    },
}


def _openai_response(content="yes", usage=None, response_id="chatcmpl-test-1"):
    payload = {
        "id": response_id,
        "object": "chat.completion",
        "model": "glm-5.3",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": json.dumps({
                "answers": {"task": {"choice": "density_map", "confidence": 0.9}},
            }) if content == "ok" else content},
        }],
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


def _full_usage(**overrides):
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
    }
    usage.update(overrides)
    return usage


# ── ① 宿主侧带外调用入账 ─────────────────────────────────────────────────


async def test_classify_out_of_band_usage_persisted(db_factory, price_table):
    """classify 是带外模型调用：响应一到达即入账（caller/source/成本估算）。"""
    async def call_fn(cfg, messages):
        return _openai_response(content="ok", usage=_full_usage())

    transport = HostDecisionTransport(
        call_fn=call_fn, config_fn=lambda: _StubConfig())
    with bind_out_of_band_scope(SID):
        result = await transport.classify("prov/glm-5.3", _CLASSIFY_CONTEXT)
    assert result["stopReason"] == "stop"
    await _drain_persist_tasks()

    async with db_factory() as db:
        rows = (
            await db.execute(
                select(ChatUsageRecord).where(ChatUsageRecord.session_id == SID)
            )
        ).scalars().all()
    assert len(rows) == 1, "classify 用量必须入账恰好一行"
    row = rows[0]
    assert row.turn_id.startswith(
        f"{OUT_OF_BAND_TURN_ID_PREFIX}decision_assist:")
    assert row.call_seq == 0
    assert row.kind == "assistant"
    assert row.model == "glm-5.3"
    payload = row.usage_json
    assert payload["source"] == OUT_OF_BAND_SOURCE
    assert payload["caller"] == "decision_assist"
    assert payload["event_id"] == "chatcmpl-test-1"
    assert payload["status"] == "usage_recorded"
    assert payload["input"] == 100
    assert payload["output"] == 20
    assert payload["duration_ms"] >= 0
    # 价格表估算：(100 input + 0 cache)×$2/1M + 20 out×$8/1M = 360 micro-USD
    assert row.cost_total == 360
    assert row.cost_from_provider is False
    assert payload["cost_source"] == "estimated"
    assert payload["price_table"] == "llm_price.v1"


async def test_out_of_band_persist_idempotent_replay(db_factory):
    """幂等重放：同 (caller, event_id) 只记一次，重复累计为零。"""
    fact, status = build_out_of_band_fact(
        _full_usage(), model="glm-5.3", response_model="glm-5.3")
    assert status == "usage_recorded"
    derived = out_of_band_turn_id("decision_assist", "evt-dup", SID)
    # 确定性推导：同 (session, caller, event_id) 恒等、有界、保留前缀
    assert derived == out_of_band_turn_id("decision_assist", "evt-dup", SID)
    assert derived.startswith(OUT_OF_BAND_TURN_ID_PREFIX) and len(derived) <= 64
    # review P3-a：长 caller 词也必须 ≤ 列宽 64（否则 Postgres DataError）
    long_caller = "x" * 64
    tid_long = out_of_band_turn_id(long_caller, "evt-x", SID)
    assert len(tid_long) <= 64 and tid_long.startswith(OUT_OF_BAND_TURN_ID_PREFIX)
    ok1 = await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-dup",
        fact=fact, status=status)
    ok2 = await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-dup",
        fact=fact, status=status)
    ok3 = await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-dup",
        fact=fact, status=status)
    assert ok1 is True and ok2 is True and ok3 is True

    async with db_factory() as db:
        oob = await out_of_band_usage_totals(db, SID)
        rows = (
            await db.execute(
                select(ChatUsageRecord.id).where(ChatUsageRecord.session_id == SID)
            )
        ).scalars().all()
    assert len(rows) == 1, "重放不得新增行"
    assert oob["available"] is True
    assert oob["calls"] == 1
    assert oob["tokens"]["input"] == 100
    assert oob["tokens"]["total"] == 120
    assert oob["tokens_truncated"] is False
    # 换事件 id = 新调用 → 正常新增
    ok4 = await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-next",
        fact=fact, status=status)
    assert ok4 is True
    async with db_factory() as db:
        oob2 = await out_of_band_usage_totals(db, SID)
    assert oob2["calls"] == 2
    assert oob2["tokens"]["input"] == 200

    # 跨会话隔离：同 (caller, event_id) 在另一会话不是重放（turn_id 唯一
    # 约束是全局的 —— 幂等域必须含 session，否则异常 provider 重用响应 id
    # 时第二会话的账静默丢失）
    ok5 = await persist_out_of_band_record(
        session_id="sess-other", caller="decision_assist",
        event_id="evt-dup", fact=fact, status=status)
    assert ok5 is True
    async with db_factory() as db:
        other = await out_of_band_usage_totals(db, "sess-other")
    assert other["available"] is True
    assert other["calls"] == 1
    assert other["tokens"]["input"] == 100


async def test_classify_parse_failure_still_recorded(db_factory, price_table):
    """回落路径同样入账：provider 输出不合规（typed 拒绝）但 usage 已产生。"""
    async def call_fn(cfg, messages):
        return _openai_response(
            content="我不明白你的意思", usage=_full_usage(),
            response_id="chatcmpl-bad")

    transport = HostDecisionTransport(
        call_fn=call_fn, config_fn=lambda: _StubConfig())
    with bind_out_of_band_scope(SID):
        with pytest.raises(DecisionTransportOutputInvalid):
            await transport.classify("prov/glm-5.3", _CLASSIFY_CONTEXT)
    await _drain_persist_tasks()

    async with db_factory() as db:
        rows = (
            await db.execute(
                select(ChatUsageRecord).where(ChatUsageRecord.session_id == SID)
            )
        ).scalars().all()
    assert len(rows) == 1, "解析失败的调用同样有账"
    assert rows[0].usage_json["event_id"] == "chatcmpl-bad"
    assert rows[0].usage_json["status"] == "usage_recorded"
    assert rows[0].cost_total == 360


async def test_classify_unavailable_no_usage_no_record(db_factory):
    """不可用路径诚实不记：超时/网络失败无 usage → 零行（不写假值）。"""
    async def failing_call_fn(cfg, messages):
        raise TimeoutError("provider unreachable")

    transport = HostDecisionTransport(
        call_fn=failing_call_fn, config_fn=lambda: _StubConfig())
    with bind_out_of_band_scope(SID):
        with pytest.raises(DecisionTransportUnavailable):
            await transport.classify("prov/glm-5.3", _CLASSIFY_CONTEXT)
    await _drain_persist_tasks()

    # usage 对象整体缺席（响应可达但无 usage）→ 同样不写假值行
    async def naked_call_fn(cfg, messages):
        return _openai_response(content="ok", usage=None)

    transport2 = HostDecisionTransport(
        call_fn=naked_call_fn, config_fn=lambda: _StubConfig())
    with bind_out_of_band_scope(SID):
        await transport2.classify("prov/glm-5.3", _CLASSIFY_CONTEXT)
    await _drain_persist_tasks()

    async with db_factory() as db:
        rows = (
            await db.execute(
                select(ChatUsageRecord.id).where(ChatUsageRecord.session_id == SID)
            )
        ).scalars().all()
    assert rows == [], "无 usage 可记时必须保持零行"


async def test_partial_usage_recorded_as_usage_unknown(db_factory):
    """缺字段记 usage_unknown：有 usage 对象但字段缺席 → 照收、不补 0。"""
    fact, status = build_out_of_band_fact(
        {"prompt_tokens": 100}, model="glm-5.3")
    assert status == "usage_unknown"
    ok = await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-partial",
        fact=fact, status=status)
    assert ok is True
    async with db_factory() as db:
        rows = (
            await db.execute(
                select(ChatUsageRecord).where(ChatUsageRecord.session_id == SID)
            )
        ).scalars().all()
    assert len(rows) == 1
    payload = rows[0].usage_json
    assert payload["status"] == "usage_unknown"
    assert payload["input"] == 100
    assert "output" not in payload, "缺席字段不得补 0 冒充事实"
    assert rows[0].cost_total is None   # 无价格事实（无假值）


# ── ② 两套账本合流 ───────────────────────────────────────────────────────


def _pi_event(entry_id="u-merge", cost_total=0.003):
    return {
        "type": "entry_appended",
        "entry": {
            "type": "usage",
            "id": entry_id,
            "timestamp": "2026-12-06T10:00:00.000Z",
            "kind": "cache_warm",
            "provider": "webgis-openai-completions",
            "model": "glm-5.3",
            "usage": {
                "input": 1200, "output": 340, "cacheRead": 800,
                "cacheWrite": 0, "totalTokens": 2340,
                "cost": {"input": 0.001, "output": 0.002, "cacheRead": 0.0,
                         "cacheWrite": 0.0, "total": cost_total},
            },
        },
    }


async def _insert_host_turn(db, *, cost=1000, source="estimated",
                            input_tok=500, output_tok=50):
    db.add(ChatTurnRuntime(
        session_id=SID, turn_id=f"t-host-{source}-{cost}", status="applied",
        mode="inherit", requested_model="glm-5.3",
        tokens_input=input_tok, tokens_output=output_tok,
        tokens_cache_read=0, tokens_cache_write=0,
        tokens_total=input_tok + output_tok,
        cost_total=cost, cost_source=source, complete=True,
    ))
    await db.commit()


async def test_merged_totals_host_oob_pi(db_factory, price_table):
    """合流：宿主 turn + 宿主带外 + Pi 台账 → totals/cost 单一合计。"""
    # 宿主主链 turn（500 in + 50 out，cost 1000 micro estimated）
    async with db_factory() as db:
        await _insert_host_turn(db, cost=1000, source="estimated")
    # 宿主带外（100 in + 20 out，价格表估算 360 micro）
    fact, status = build_out_of_band_fact(_full_usage(), model="glm-5.3")
    await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-merge",
        fact=fact, status=status)
    # Pi 台账（vendor cache_warm 条目：1200/340/800，vendor 目录价 0.003 USD）
    event = _pi_event()
    assert ledger_observe(SID, event) == "usage_recorded"

    async with db_factory() as db:
        summary = await session_usage_summary(db, SID)
    totals = summary["totals"]
    assert totals["input"] == 500 + 100 + 1200
    assert totals["output"] == 50 + 20 + 340
    assert totals["cacheRead"] == 800
    assert totals["total"] == (
        (500 + 50) + (100 + 20) + (1200 + 340 + 800)
    )
    # 成本：host 1000 + oob 360 + pi 3000（vendor 目录价按宿主既有口径记
    # estimated）→ 全 estimated，无 unknown 掺入
    assert summary["cost_total_micro_usd"] == 1000 + 360 + 3000
    assert summary["cost_source"] == "estimated"
    # 披露块分列（typed 契约不变 —— extra 键）
    assert summary["out_of_band"]["calls"] == 1
    assert summary["pi_side"]["usage_events_counted"] == 1
    assert summary["pi_side"]["cost_total_micro_usd"] == 3000
    assert summary["pi_side"]["cost_entries"]["estimated"] == 1
    # 预算块保持只看真实 turn（admission 权威 g37 不变）
    assert summary["budget"].get("used") is None   # 无 cap → 不出现 used


@pytest.mark.parametrize("scenario,expected_source,expected_cost", [
    ("provider", "provider", 500),
    ("estimated", "estimated", 360),
    ("mixed", "mixed", 500 + 360),
    ("unknown", "unknown", None),
])
async def test_cost_source_four_states(
    db_factory, price_table, scenario, expected_source, expected_cost,
):
    """cost_source 闭合四态各 1 例（provider/estimated/mixed/unknown）。"""
    if scenario == "provider":
        # 宿主 turn 全部 provider 报价
        async with db_factory() as db:
            await _insert_host_turn(db, cost=500, source="provider")
    elif scenario == "estimated":
        # 仅带外调用，价格表可估
        fact, status = build_out_of_band_fact(_full_usage(), model="glm-5.3")
        await persist_out_of_band_record(
            session_id=SID, caller="decision_assist", event_id="evt-est",
            fact=fact, status=status)
    elif scenario == "mixed":
        # provider turn + 带外估算
        async with db_factory() as db:
            await _insert_host_turn(db, cost=500, source="provider")
        fact, status = build_out_of_band_fact(_full_usage(), model="glm-5.3")
        await persist_out_of_band_record(
            session_id=SID, caller="decision_assist", event_id="evt-mix",
            fact=fact, status=status)
    else:  # unknown：价格表缺项（模型不在表内）+ 无 provider 报价
        fact, status = build_out_of_band_fact(
            _full_usage(), model="model-not-in-price-table")
        await persist_out_of_band_record(
            session_id=SID, caller="decision_assist", event_id="evt-unk",
            fact=fact, status=status)

    async with db_factory() as db:
        summary = await session_usage_summary(db, SID)
    assert summary["cost_source"] == expected_source
    assert summary["cost_total_micro_usd"] == expected_cost


async def test_cost_source_unknown_without_price_table(db_factory, monkeypatch):
    """价格表整体缺席（env 未设）→ 带外 cost None + source=unknown。"""
    reset_price_table_cache()
    fact, status = build_out_of_band_fact(_full_usage(), model="glm-5.3")
    ok = await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-noprice",
        fact=fact, status=status)
    assert ok is True
    async with db_factory() as db:
        summary = await session_usage_summary(db, SID)
        oob = await out_of_band_usage_totals(db, SID)
    assert summary["cost_source"] == "unknown"
    assert summary["cost_total_micro_usd"] is None
    assert oob["available"] is True
    assert oob["cost_total_micro_usd"] is None
    assert oob["cost_entries"]["unknown"] == 1

    # review P1 锁定：Pi 台账同样全缺价（无成本事实）→ 合计绝不变 0
    no_cost_event = {
        "type": "entry_appended",
        "entry": {
            "type": "usage", "id": "u-nocost",
            "timestamp": "2026-12-06T10:00:00.000Z", "kind": "cache_warm",
            "provider": "p", "model": "glm-5.3",
            "usage": {"input": 10, "output": 5, "cacheRead": 0,
                      "cacheWrite": 0, "totalTokens": 15},
        },
    }
    assert ledger_observe(SID, no_cost_event) == "usage_unknown"
    async with db_factory() as db:
        summary2 = await session_usage_summary(db, SID)
    assert summary2["cost_source"] == "unknown"
    assert summary2["cost_total_micro_usd"] is None   # 不伪造 0
    assert summary2["totals"]["input"] == 100 + 10    # token 合流照常
    assert summary2["pi_side"]["cost_entries"]["unknown"] == 1


async def test_runtime_continuation_usage_summary(
    db_factory, price_table, monkeypatch,
):
    """runtime continuation.usage_summary 加性字段（合流结果的可见面）。"""
    from app.api.routes.session_model_views import get_session_runtime

    _patch_checkpoint_authorities(monkeypatch)
    _patch_runtime_bridge(monkeypatch)
    async with db_factory() as db:
        await _insert_host_turn(db, cost=500, source="provider")
    fact, status = build_out_of_band_fact(_full_usage(), model="glm-5.3")
    await persist_out_of_band_record(
        session_id=SID, caller="decision_assist", event_id="evt-rt",
        fact=fact, status=status)
    ledger_observe(SID, _pi_event(entry_id="u-rt"))

    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    view = resp.model_dump()["continuation"]["usage_summary"]
    assert view["totals"]["input"] == 500 + 100 + 1200
    assert view["cost_source"] == "mixed"   # provider turn + estimated oob/pi
    assert view["cost_total_micro_usd"] == 500 + 360 + 3000
    assert view["out_of_band"]["calls"] == 1
    assert view["pi_side"]["available"] is True


async def test_pi_ledger_cost_accumulation_and_replay():
    """Pi 台账成本累计：vendor 目录价记 estimated；同 entry id 重放不双计。"""
    event = _pi_event(entry_id="u-cost")
    assert ledger_observe(SID, event) == "usage_recorded"
    assert ledger_observe(SID, dict(event)) == "usage_recorded"   # 重放
    snap = ledger_for_session(SID).snapshot()
    assert snap["usage_events_counted"] == 1
    assert snap["cost_total_micro_usd"] == 3000
    assert snap["cost_entries"] == {"provider": 0, "estimated": 1, "unknown": 0}
    # 加性提取标志：未来条目携带 totalFromProvider=true 时如实记 provider
    flagged = _pi_event(entry_id="u-flag")
    flagged["entry"]["usage"]["cost"]["totalFromProvider"] = True
    block = build_usage_fact_block(flagged)
    assert block["cost_from_provider"] is True
    assert ledger_observe(SID, flagged) == "usage_recorded"
    snap2 = ledger_for_session(SID).snapshot()
    assert snap2["cost_entries"]["provider"] == 1
    # cost 缺席 → unknown 桶（不补 0）
    free_event = _pi_event(entry_id="u-free", cost_total=None)
    free_event["entry"]["usage"].pop("cost")
    assert ledger_observe(SID, free_event) == "usage_unknown"
    snap3 = ledger_for_session(SID).snapshot()
    assert snap3["cost_entries"]["unknown"] == 1


# ── ③ usage_recorder_unavailable typed 投影（WP3）────────────────────────


def test_usage_recorder_typed_projection():
    """stderr 诊断行 → 封闭词表事实（状态/原因码/宿主接收时刻）。

    自由文本（错误消息）与原始行不出投影；非锚点行忽略。
    """
    ring = PiStderrDiagnostics()
    assert ring.typed_projection().get("usage_recorder") is None   # 无行不伪造

    ring.record(
        "[webgis-tools][usage-recorder] usage_recorder_unavailable: "
        "pi.appendUsage missing (vendor pi < 1.8.0); out-of-band usage "
        "will not be recorded"
    )
    ring.record("some unrelated provider observation line")
    ring.record(
        "[webgis-tools][usage-recorder] usage_recorder_unavailable: "
        "appendUsage rejected: stale ctx"
    )
    projection = ring.typed_projection()
    block = projection["usage_recorder"]
    assert block["count"] == 2
    assert block["status"] == "usage_recorder_unavailable"
    assert block["reason_code"] == "append_usage_rejected"   # 最后一条为准
    assert block["last_observed_at"] != "unknown"
    # 自由文本不出投影（块内只有封闭词表字段）
    assert set(block) == {"count", "status", "reason_code", "last_observed_at"}
    assert "stale" not in json.dumps(projection)

    # 畸形 usage 拒记行 → usage_unknown + incomplete_usage_refused
    ring2 = PiStderrDiagnostics()
    ring2.record(
        "[webgis-tools][usage-recorder] usage_unknown: incomplete usage "
        "shape refused (usageKey=k3)"
    )
    block2 = ring2.typed_projection()["usage_recorder"]
    assert block2["status"] == "usage_unknown"
    assert block2["reason_code"] == "incomplete_usage_refused"


async def test_usage_recorder_block_reaches_runtime_diagnostics(
    db_factory, monkeypatch,
):
    """端到端：vendor_diagnostics.usage_recorder 经 runtime 路由自动透出。"""
    from app.api.routes.session_model_views import get_session_runtime

    _patch_checkpoint_authorities(monkeypatch)

    ring = PiStderrDiagnostics()
    ring.record(
        "[webgis-tools][usage-recorder] usage_recorder_unavailable: "
        "pi.appendUsage missing (vendor pi < 1.8.0); out-of-band usage "
        "will not be recorded"
    )

    class _StubRpc:
        async def request(self, cmd, data=None):
            return {"totalMessages": 1}

        stderr_diagnostics = ring

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = _StubRpc()

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)

    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    view = resp.model_dump()["vendor_diagnostics"]
    assert view["available"] is True
    block = view["usage_recorder"]
    assert block["status"] == "usage_recorder_unavailable"
    assert block["reason_code"] == "append_usage_missing"
    assert block["count"] == 1
    assert block["last_observed_at"] != "unknown"
    # 原始行自由文本不出进程
    assert "vendor pi" not in json.dumps(view)


def test_usage_recorder_classifier_edges():
    """纯分类边界：bytes 输入、非锚点行、ANSI 行、未知 reason。"""
    assert classify_usage_recorder_diagnostic(b"unrelated") is None
    assert classify_usage_recorder_diagnostic("plain log") is None
    assert classify_usage_recorder_diagnostic(
        "\x1b[31m[webgis-tools][usage-recorder] usage_recorder_unavailable: "
        "pi.appendUsage missing (vendor pi < 1.8.0)\x1b[0m"
    ) == {
        "kind": "usage_recorder_diagnostic",
        "status": "usage_recorder_unavailable",
        "reason_code": "append_usage_missing",
    }
    assert classify_usage_recorder_diagnostic(
        "[webgis-tools][usage-recorder] usage_recorder_unavailable: "
        "some future failure shape"
    )["reason_code"] == "unknown"   # 诚实未知，不猜
    assert classify_usage_recorder_diagnostic(
        "[webgis-tools][usage-recorder] usage_recorded: ok"
    )["status"] == "usage_recorded"
