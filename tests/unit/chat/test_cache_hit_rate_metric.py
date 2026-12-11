"""ADR-0339 WP3 — prompt cache 命中率指标（goal P5）。

覆盖（任务书 Oracle：≥3 用例）：
1. 纯函数公式：``cache_hit_rate = cache_read / (input + cache_read)``，
   双键面兼容（宿主 ``cacheRead`` / Pi 台账 ``cache_read``）；
2. 分母为 0 → ``rate=None`` + ``state="unknown"``（不写假值——goal 边界）；
3. ``session_usage_summary`` 加性视图（三账本合流 totals 口径，typed 只增
   不改，extra="allow" 契约零漂移）；
4. ``project_usage_summary`` 加性视图（顶层 + 每组同口径）。
"""
from __future__ import annotations

import contextlib
import sys
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime, SessionSourcePolicyRow
from app.services.chat.model_runtime.usage_ledger import (
    cache_hit_rate_view,
    project_usage_summary,
    session_usage_summary,
)

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)


# ── 1/2. 纯函数 ──────────────────────────────────────────────────────────


def test_cache_hit_rate_formula_and_dual_vocabulary():
    """公式 + 双键面：宿主 cacheRead 与 Pi 台账 cache_read 同值同结果。"""
    host = cache_hit_rate_view({"input": 600, "cacheRead": 400})
    assert host["state"] == "measured"
    assert host["rate"] == pytest.approx(400 / 1000)
    assert host == cache_hit_rate_view({"input": 600, "cache_read": 400})
    # 缺 cache 键 → 0 命中（分母 = input，诚实 0.0 而非 unknown）
    miss = cache_hit_rate_view({"input": 500})
    assert miss["state"] == "measured"
    assert miss["rate"] == 0.0
    # extra/负值防御：负分项不产生 >1 或负的比率（clip 语义 = 按字面值算，
    # 双方皆 0 才 unknown；负值在写入面早被拦，此处只锁纯函数行为）
    assert cache_hit_rate_view({"input": 0, "cacheRead": 0})["state"] == "unknown"


def test_cache_hit_rate_zero_denominator_is_unknown_not_zero():
    """分母 0（无任何输入事实）→ unknown + rate=None（不写假值红线）。"""
    view = cache_hit_rate_view({})
    assert view["rate"] is None
    assert view["state"] == "unknown"
    assert view["cache_read"] == 0
    assert view["input"] == 0
    empty_turn = cache_hit_rate_view({"input": 0, "cacheRead": 0})
    assert empty_turn["rate"] is None and empty_turn["state"] == "unknown"


# ── fixtures ─────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'cache_rate.db'}",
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


def _turn(session: str, *, total: int, cache_read: int, model: str = "glm-5.3"):
    return ChatTurnRuntime(
        session_id=session, turn_id=f"turn-{session}-{total}-{cache_read}",
        requested_model=model, effective_model=model,
        tokens_input=total // 2, tokens_output=total - total // 2,
        tokens_cache_read=cache_read, tokens_cache_write=0,
        tokens_total=total + cache_read, cost_total=None,
        cost_source="unknown", status="applied", created_at=NOW,
    )


# ── 3. 会话级加性视图 ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_session_usage_summary_carries_cache_hit_rate(db_factory):
    """session_usage_summary.cache_hit_rate 与合流 totals 同口径可复算。"""
    sid = "sess-cache-rate"
    async with db_factory() as db:
        db.add_all([
            _turn(sid, total=600, cache_read=400),
            _turn(sid, total=300, cache_read=100),
        ])
        await db.commit()

    async with db_factory() as db:
        summary = await session_usage_summary(db, sid)

    totals = summary["totals"]
    expected = totals["cacheRead"] / (totals["input"] + totals["cacheRead"])
    view = summary["cache_hit_rate"]
    assert view["state"] == "measured"
    assert view["rate"] == pytest.approx(round(expected, 6))
    assert view["cache_read"] == totals["cacheRead"]
    # 加性字段：既有键不漂移（session_id/totals/budget/coverage 仍在场）
    assert summary["session_id"] == sid
    assert {"totals", "budget", "coverage", "out_of_band", "pi_side"} <= set(summary)


@pytest.mark.asyncio
async def test_session_summary_cache_rate_unknown_without_turns(db_factory):
    """空会话（无 turn 行）→ unknown，不产 0 冒充实测值。"""
    async with db_factory() as db:
        summary = await session_usage_summary(db, "sess-empty-rate")
    assert summary["cache_hit_rate"]["state"] == "unknown"
    assert summary["cache_hit_rate"]["rate"] is None


# ── 4. 项目级加性视图 ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_project_usage_summary_carries_cache_hit_rate(db_factory):
    """project_usage_summary 顶层与 groups 各带 cache_hit_rate 视图。"""
    async with db_factory() as db:
        db.add(SessionSourcePolicyRow(session_id="sess-pr1", project_id="proj-rate"))
        db.add_all([
            _turn("sess-pr1", total=800, cache_read=200),
            _turn("sess-pr1", total=400, cache_read=600),
        ])
        await db.commit()

    async with db_factory() as db:
        proj = await project_usage_summary(db, "proj-rate", window_days=30)

    top = proj["cache_hit_rate"]
    assert top["state"] == "measured"
    # rows: input=400+200=600, cache_read=200+600=800 → 800/1400
    assert top["rate"] == pytest.approx(800 / 1400)
    assert proj["groups"], "groups 应非空"
    for group in proj["groups"]:
        gv = group["cache_hit_rate"]
        assert gv["state"] in ("measured", "unknown")
        if gv["state"] == "measured":
            assert gv["rate"] == pytest.approx(
                round(gv["cache_read"] / (gv["input"] + gv["cache_read"]), 6)
            )
    # 组级与组 totals 一致（同口径复算）
    g0 = proj["groups"][0]
    assert g0["cache_hit_rate"]["cache_read"] == g0["totals"]["cacheRead"]


def test_cache_hit_rate_view_exported_and_typed():
    """导出面 + TypedDict 形状锁（typing.get_type_hints 可解，前向引用不炸）。"""
    import typing

    from app.services.chat.model_runtime import usage_ledger as ul

    assert "cache_hit_rate_view" in ul.__all__
    hints = typing.get_type_hints(ul.CacheHitRateView)
    assert set(hints) == {"rate", "state", "cache_read", "input"}
    assert sys.modules["app.services.chat.model_runtime.usage_ledger"] is ul
