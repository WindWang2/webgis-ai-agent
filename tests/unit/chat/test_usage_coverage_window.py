"""ADR-0308/0335 WP4 — 用量覆盖闭合（legacy 主循环入账）与窗口边界归一单测。

1. coverage 投影：``not_included`` 不再含 ``legacy_host_engine_main_loop``
   （可达性证据：Pi runtime 不可用时 lifespan fallback ChatEngine，
   pi_rpc_client spawn 注释 + engine_instance 生命周期；入账执行点
   execution_engine 非流式/流式两处 record_out_of_band_call）；
2. caller=legacy_host_engine_main_loop 的带外行走 host_out_of_band 通道
   真实入账（persist_out_of_band_record —— execution_engine 调用点的
   同一底层写路径）并进会话汇总 out_of_band 块；
3. ``_window_cutoff_utc``（P2-9 清偿）：aware → naive-UTC 确定性归一
   （驱动不再按会话时区折算）、naive 按 UTC 解释；跨 UTC 边界的窗口
   过滤（cutoff 前一行出窗、后一行在窗）经 project_usage_summary 全链路。
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import SessionSourcePolicyRow
from app.services.chat.model_runtime.usage_ledger import (
    _window_cutoff_utc,
    out_of_band_usage_totals,
    persist_out_of_band_record,
    project_usage_summary,
    session_usage_summary,
)


# ── ① 窗口 cutoff 归一（纯函数）──────────────────────────────────────────

def test_window_cutoff_aware_normalized_to_utc_wall():
    """aware 输入 → 转 UTC 剥 tzinfo：任意时区的同一时刻得到同一 cutoff
    （P2-9 漂移清偿 —— 此前 aware 直绑 naive 列，驱动按会话时区折算）。"""
    moment = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
    from_shanghai = moment.astimezone(timezone(timedelta(hours=8)))
    assert from_shanghai.utcoffset() == timedelta(hours=8)
    c_utc = _window_cutoff_utc(moment, 30)
    c_tz = _window_cutoff_utc(from_shanghai, 30)
    expected = datetime(2026, 11, 8, 12, 0, 0)  # noqa: DTZ001 — naive 即被测语义（12-08 − 30d）
    assert c_utc == c_tz == expected
    assert c_utc.tzinfo is None, "cutoff must be naive (column semantics)"


def test_window_cutoff_naive_interpreted_as_utc(monkeypatch):
    """naive 输入按 UTC 解释（不按本地时区猜）：无论进程 TZ 如何，同一
    naive 时刻产生同一 cutoff。"""
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    naive = datetime(2026, 12, 8, 12, 0, 0)  # noqa: DTZ001 — naive 即被测语义
    expected_next = datetime(2026, 12, 7, 12, 0, 0)  # noqa: DTZ001 — 同上
    assert _window_cutoff_utc(naive, 1) == expected_next


# ── ② 跨 UTC 边界的窗口过滤（全链路）───────────────────────────────────────

@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'coverage_window.db'}",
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


@pytest.mark.asyncio
async def test_project_summary_window_boundary_cross_utc(db_factory):
    """跨 UTC 边界：turn 行 cutoff 后 1s 在窗、前 1s 出窗（window_days=1）。
    行时间取真实 now 的 naive-UTC 墙钟 ±1s（与生产 PG 列语义一致 —— 列内
    即 UTC 墙钟）；turn 行是日窗过滤面（usage_ledger 项目汇总），带外行按
    设计走行数窗（全量计数），不经日窗。"""
    from app.models.db_model import ChatTurnRuntime

    now_wall = datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = _window_cutoff_utc(datetime.now(timezone.utc), 1)
    inside = cutoff + timedelta(seconds=1)
    outside = cutoff - timedelta(seconds=1)
    assert inside <= now_wall + timedelta(seconds=2)  # 与真实 now 同窗内自洽
    async with db_factory() as db:
        db.add(SessionSourcePolicyRow(session_id="sess-w", project_id="proj-w"))
        db.add(ChatTurnRuntime(
            session_id="sess-w", turn_id="turn-in",
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=7, tokens_output=3, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=10, cost_total=100,
            cost_source="estimated", status="applied", created_at=inside,
        ))
        db.add(ChatTurnRuntime(
            session_id="sess-w", turn_id="turn-out",
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=500, tokens_output=500, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=1000, cost_total=999,
            cost_source="estimated", status="applied", created_at=outside,
        ))
        await db.commit()
    async with db_factory() as db:
        summary = await project_usage_summary(db, "proj-w", window_days=1)
    assert summary["calls"] == 1, "turn row 1s before cutoff must be out of window"
    assert summary["totals"]["input"] == 7
    assert summary["window_days"] == 1


# ── ③ coverage 词 + legacy 主循环 caller 入账 ─────────────────────────────

@pytest.mark.asyncio
async def test_coverage_projection_drops_legacy_not_included(db_factory):
    """coverage 投影：not_included 只剩 compaction；recorded 显式含
    legacy_host_engine_main_loop 通道词（ADR-0335 WP4 的 Oracle 面）。"""
    async with db_factory() as db:
        summary = await session_usage_summary(db, "sess-cov")
    coverage = summary["coverage"]
    assert coverage["not_included"] == [
        "compaction_model_work (reconcile via session_stats)",
    ]
    assert not any(
        "legacy_host_engine_main_loop" in w for w in coverage["not_included"]
    )
    assert any(
        "legacy_host_engine_main_loop" in w for w in coverage["recorded"]
    ), coverage["recorded"]


@pytest.mark.asyncio
async def test_engine_loop_caller_accounting_visible_in_summary(db_factory):
    """caller=legacy_host_engine_main_loop 的行经 persist_out_of_band_record
    （execution_engine 两个调用点的同一底层写路径）真实入账：out_of_band
    计数/tokens 进会话汇总，coverage 词已在 recorded（① 面配对）。"""
    from app.services.chat.model_runtime.usage_ledger import build_out_of_band_fact

    usage = {"prompt_tokens": 100, "completion_tokens": 40,
             "total_tokens": 145,
             "cost": {"input": 0.0, "output": 0.0, "cacheRead": 0.0,
                      "cacheWrite": 0.0, "total": 0.002}}
    fact, status = build_out_of_band_fact(usage, model="glm-5.3")
    assert status == "usage_recorded" and fact is not None
    async with db_factory() as db:
        await persist_out_of_band_record(
            session_id="sess-loop", caller="legacy_host_engine_main_loop",
            event_id="resp-engine-1", fact=fact, status=status)
    async with db_factory() as db:
        totals = await out_of_band_usage_totals(db, "sess-loop")
        summary = await session_usage_summary(db, "sess-loop")
    assert totals["available"] is True and totals["calls"] == 1
    assert totals["tokens"]["input"] == 100 and totals["tokens"]["output"] == 40
    assert summary["out_of_band"]["calls"] == 1
    assert any(
        "legacy_host_engine_main_loop" in w for w in summary["coverage"]["recorded"]
    )
