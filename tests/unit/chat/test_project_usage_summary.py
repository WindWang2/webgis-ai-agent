"""ADR-0332 WP5 — 项目级用量汇总聚合 + g37 预算 admission 合流口径单测。

1. 聚合正确（多会话多调用方）：group_by=session|model|caller 三维与合计
   一致（宿主 turn + 带外行合流）；
2. 空项目零值（sessions_counted=0、totals 全零、cost None、groups=[]）；
3. cost_source 闭合四态（provider / estimated / mixed / unknown 各 1 例）；
4. 无主带外行不编造归属：unattributed_calls 如实单列、不进 totals；
5. admission 合流口径：cumulative = turns + oob + Pi 投影；仅 turn 时与
   旧口径逐键相等（存量消费方零漂移）。
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime, ChatUsageRecord, SessionSourcePolicyRow
from app.services.chat.model_runtime.session_model_service import budget_admission
from app.services.chat.model_runtime.usage_ledger import project_usage_summary

NOW = datetime.now(timezone.utc)


def _turn(session: str, total: int, *, model: str = "glm-5.3",
          cost: int | None = None, csrc: str | None = None,
          created: datetime | None = None) -> ChatTurnRuntime:
    return ChatTurnRuntime(
        session_id=session, turn_id=f"turn-{session}-{total}-{model}",
        requested_model=model, effective_model=model,
        tokens_input=total // 2, tokens_output=total - total // 2,
        tokens_cache_read=0, tokens_cache_write=0, tokens_total=total,
        cost_total=cost, cost_source=csrc, status="applied",
        created_at=created or NOW,
    )


def _oob(session: str, caller: str, event: str, *, total: int,
         model: str = "glm-5.3", cost: int | None = None,
         from_provider: bool | None = None,
         created: datetime | None = None) -> ChatUsageRecord:
    """**真实 persist 写入面形状**（review P0-1 形状锁）：usage_json 只含
    四分项键（persist_out_of_band_record 过滤 None 后的落盘形态）——
    行内**没有** "total" 键；input+output+cacheRead+cacheWrite 即预算
    admission 与聚合的求和口径。"""
    payload = {
        "source": "host_out_of_band", "caller": caller, "event_id": event,
        "status": "usage_recorded", "input": total - 10, "output": 10,
        "cacheRead": 0, "cacheWrite": 0,
    }
    if model:
        payload["model"] = model
    return ChatUsageRecord(
        session_id=session, turn_id=f"oob:{caller}:{event}", call_seq=0,
        kind="assistant", model=model, usage_json=payload,
        cost_total=cost, cost_from_provider=from_provider, created_at=created or NOW,
    )


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'project_usage.db'}",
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


@pytest.fixture(autouse=True)
def _reset_pi_ledger():
    import app.services.chat.pi_usage_ledger as ledger_mod

    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()
    yield
    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()


async def _seed_sessions(db_factory, mappings: dict[str, str]) -> None:
    async with db_factory() as db:
        for sid, pid in mappings.items():
            db.add(SessionSourcePolicyRow(session_id=sid, project_id=pid))
        await db.commit()


@pytest.mark.asyncio
async def test_aggregation_multi_session_multi_caller(db_factory):
    """group_by 三维聚合与合计一致（2 会话 × turn + 2 调用方带外行）。"""
    await _seed_sessions(db_factory, {"sess-a": "proj-1", "sess-b": "proj-1",
                                      "sess-x": "proj-2"})
    async with db_factory() as db:
        db.add_all([
            _turn("sess-a", 1000, model="glm-5.3", cost=2000, csrc="estimated"),
            _turn("sess-b", 500, model="glm-5.3", cost=1000, csrc="estimated"),
            _oob("sess-a", "planner", "e1", total=100, cost=300,
                 from_provider=False),
            _oob("sess-a", "spatial_reasoning", "e2", total=50, cost=100,
                 from_provider=False),
            _oob("sess-x", "planner", "e9", total=70, cost=200,
                 from_provider=False),   # 别的项目：不得计入
        ])
        await db.commit()

    async with db_factory() as db:
        by_session = await project_usage_summary(db, "proj-1", group_by="session")
    assert by_session["sessions_counted"] == 2
    assert by_session["calls"] == 4
    assert by_session["totals"]["total"] == 1000 + 500 + 100 + 50
    assert by_session["cost_total_micro_usd"] == 2000 + 1000 + 300 + 100
    keys = {g["key"]: g for g in by_session["groups"]}
    assert set(keys) == {"sess-a", "sess-b"}
    assert keys["sess-a"]["totals"]["total"] == 1150
    assert keys["sess-a"]["calls"] == 3   # turn + 2 带外
    assert keys["sess-b"]["totals"]["total"] == 500

    async with db_factory() as db:
        by_caller = await project_usage_summary(db, "proj-1", group_by="caller")
    caller_keys = {g["key"] for g in by_caller["groups"]}
    assert caller_keys == {"pi_session_turn", "planner", "spatial_reasoning"}
    planner = next(g for g in by_caller["groups"] if g["key"] == "planner")
    assert planner["totals"]["total"] == 100

    async with db_factory() as db:
        by_model = await project_usage_summary(db, "proj-1", group_by="model")
    model_keys = {g["key"] for g in by_model["groups"]}
    assert model_keys == {"glm-5.3"}
    assert by_model["groups"][0]["totals"]["total"] == 1650


@pytest.mark.asyncio
async def test_empty_project_zero_values(db_factory):
    """空项目 → 零值投影（不产假数：cost None、groups=[]）。"""
    await _seed_sessions(db_factory, {"ghost": "proj-empty"})
    async with db_factory() as db:
        summary = await project_usage_summary(db, "proj-empty", window_days=7)
    assert summary["sessions_counted"] == 1
    assert summary["calls"] == 0
    assert summary["totals"] == {"input": 0, "output": 0, "cacheRead": 0,
                                 "cacheWrite": 0, "total": 0}
    assert summary["cost_total_micro_usd"] is None
    assert summary["groups"] == []
    assert summary["unattributed_calls"] == 0
    async with db_factory() as db:
        absent = await project_usage_summary(db, "proj-never-seen")
    assert absent["sessions_counted"] == 0 and absent["calls"] == 0


@pytest.mark.asyncio
async def test_cost_source_four_states(db_factory):
    """闭合四态各 1 例（provider / estimated / mixed / unknown）。"""
    await _seed_sessions(db_factory, {
        "s-prov": "proj-cs", "s-est": "proj-cs",
        "s-mixed": "proj-cs", "s-unk": "proj-cs",
    })
    async with db_factory() as db:
        db.add_all([
            _turn("s-prov", 100, cost=10, csrc="provider"),
            _turn("s-est", 100, cost=10, csrc="estimated"),
            _turn("s-mixed", 100, cost=10, csrc="mixed"),
            _turn("s-unk", 100, cost=None, csrc=None),
        ])
        await db.commit()
    async with db_factory() as db:
        summary = await project_usage_summary(db, "proj-cs", group_by="session")
    sources = {g["key"]: g["cost_source"] for g in summary["groups"]}
    assert sources == {
        "s-prov": "provider", "s-est": "estimated",
        "s-mixed": "mixed", "s-unk": "unknown",
    }
    # 项目级四态归并：全类并存 → mixed。
    assert summary["cost_source"] == "mixed"


@pytest.mark.asyncio
async def test_unattributed_rows_disclosed_not_attributed(db_factory):
    """无主带外行（session_id=""）不进任何项目聚合，unattributed_calls 单列。"""
    await _seed_sessions(db_factory, {"sess-u": "proj-u"})
    async with db_factory() as db:
        db.add_all([
            _turn("sess-u", 200),
            _oob("sess-u", "whatif_narrative", "e-attr", total=40),
            _oob("", "whatif_narrative", "e-noowner", total=999),
        ])
        await db.commit()
    async with db_factory() as db:
        summary = await project_usage_summary(db, "proj-u", group_by="caller")
    assert summary["totals"]["total"] == 240, "unattributed row must not join totals"
    assert summary["unattributed_calls"] == 1


@pytest.mark.asyncio
async def test_admission_merged_scope(db_factory, monkeypatch):
    """admission 合流：cumulative = turns + oob + Pi 投影；超 cap → 拒绝，
    reason_detail 带合流分量；additive 披露键齐备。"""
    from datetime import datetime as dt

    from app.core.config import settings as app_settings

    monkeypatch.setattr(app_settings, "SESSION_MODEL_TOKEN_CAP_DEFAULT", 2000)
    sid = "sess-adm"
    async with db_factory() as db:
        db.add_all([
            _turn(sid, 600, created=dt(2026, 12, 1, tzinfo=timezone.utc)),
            _oob(sid, "intent_slot_extraction", "e-oob", total=150),
        ])
        await db.commit()
    import app.services.chat.pi_usage_ledger as ledger_mod

    ledger = ledger_mod.ledger_for_session(sid)
    ledger.observe({
        "status": "usage_recorded", "entry_id": "pi-1",
        "input": 100, "output": 50, "cache_read": 0, "cache_write": 0,
        "total_tokens": 150, "cost_total": 0.001,
    })
    async with db_factory() as db:
        out = await budget_admission(db, sid, projected_tokens=1200)
    assert out["cumulative"] == 600 + 150 + 150
    assert out["cumulative_turns"] == 600
    assert out["cumulative_out_of_band"] == 150
    assert out["cumulative_pi_side"] == 150
    assert out["admitted"] is False
    assert "out-of-band 150" in out["reason_detail"]
    assert "pi-side 150" in out["reason_detail"]

    async with db_factory() as db:
        ok = await budget_admission(db, sid, projected_tokens=50)
    assert ok["admitted"] is True and ok["remaining"] == 2000 - 900


@pytest.mark.asyncio
async def test_admission_turns_only_matches_legacy(db_factory, monkeypatch):
    """无带外/Pi 快照 → 与旧口径逐键相等（存量消费方零漂移）。"""
    sid = "sess-legacy"
    async with db_factory() as db:
        db.add(_turn(sid, 400, created=NOW))
        await db.commit()
    async with db_factory() as db:
        out = await budget_admission(db, sid, projected_tokens=100)
    assert out["cumulative"] == 400
    assert out["cumulative_turns"] == 400
    assert out["cumulative_out_of_band"] == 0
    assert out["cumulative_pi_side"] == 0
    assert out["admitted"] is True


@pytest.mark.asyncio
async def test_admission_counts_real_persist_shape(db_factory):
    """review P0-1 形状锁：经**真实 persist_out_of_band_record 路径**落行
    （usage_json 无 "total" 键，四分项过滤 None 后落盘）→ admission 的 oob
    分量必须等于四分项和，而非恒 0。"""
    from app.services.chat.model_runtime.usage_ledger import (
        build_out_of_band_fact,
        persist_out_of_band_record,
    )

    sid = "sess-real-persist"
    usage = {"prompt_tokens": 300, "completion_tokens": 100, "total_tokens": 400}
    fact, status = build_out_of_band_fact(usage, model="glm-5.3")
    assert status == "usage_recorded"
    assert await persist_out_of_band_record(
        session_id=sid, caller="intent_slot_extraction", event_id="evt-real-1",
        fact=fact, status=status,
    ) is True
    async with db_factory() as db:
        row = (
            await db.execute(
                select(ChatUsageRecord).where(
                    ChatUsageRecord.session_id == sid,
                    ChatUsageRecord.turn_id.like("oob:%"),
                )
            )
        ).scalars().one()
        assert "total" not in (row.usage_json or {}), (
            "persist 写入面形状漂移（出现 total 键）——本形状锁失效"
        )
        out = await budget_admission(db, sid, projected_tokens=0)
    assert out["cumulative_out_of_band"] == 400, (
        "admission 必须按四分项求和（真实行无 total 键）"
    )
    assert out["cumulative_out_of_band"] == out["cumulative"]


@pytest.mark.asyncio
async def test_project_summary_merges_pi_cache_components(db_factory):
    """review P1-1 形状锁：Pi 台账 snapshot（cache_read/cache_write 下划线
    键面）→ project_usage_summary 合流不得静默丢 cache 分项。"""
    import app.services.chat.pi_usage_ledger as ledger_mod

    sid = "sess-pi-cache"
    await _seed_sessions(db_factory, {sid: "proj-pi-cache"})
    ledger = ledger_mod.ledger_for_session(sid)
    ledger.observe({
        "status": "usage_recorded", "entry_id": "pi-cache-1",
        "input": 200, "output": 100, "cache_read": 300, "cache_write": 40,
        "total_tokens": 640, "cost_total": 0.002,
    })
    async with db_factory() as db:
        summary = await project_usage_summary(db, "proj-pi-cache")
    totals = summary["totals"]
    assert totals["cacheRead"] == 300, (
        "Pi snapshot 的 cache_read 键面必须被合流（双词表兼容）"
    )
    assert totals["cacheWrite"] == 40
    assert totals["total"] == 200 + 100 + 300 + 40
    assert summary["notes"]["pi_side"]["available_sessions"] == 1
