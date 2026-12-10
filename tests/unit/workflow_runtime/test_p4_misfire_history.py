"""misfire-skip 执行历史台账（ADR-0336 WP6）。

12-07 v3 残余的实装：tick 的 skip 收敛从「词表预留、不写行」变为
``status=skipped`` + ``error_code=misfire_skipped`` + 无 run_id 的诚实
台账行——停摆期间丢掉的到期时刻在执行历史里可见。覆盖：skip 落账 /
slot 幂等（重复收敛不重复落行）/ run_once 不落 skipped /
keeping_up 落 pending / 历史查询面（list_schedule_runs）可见。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowSchedule, WorkflowScheduleRun
from app.services.workflow_runtime import schedules as SCHED


def _dt(*args: int) -> datetime:
    """naive UTC 测试时刻（DTZ001 合规：显式 UTC 构造后剥 tz）。"""
    return datetime(*args, tzinfo=dt_timezone.utc).replace(tzinfo=None)


@pytest.fixture
def factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture
def db(factory):
    session = factory()
    session.add_all([
        User(id="alice", username="alice", email="a@x.io",
             role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf1", project_id="p1", name="WF1", version=1),
    ])
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _mk_schedule(session, **kw) -> WorkflowSchedule:
    now = kw.pop("now", _dt(2026, 12, 6, 12, 0, 0))
    row = WorkflowSchedule(
        id=kw.pop("id", "ws1"),
        project_id="p1",
        workflow_id=kw.pop("workflow_id", "wf1"),
        kind=kw.pop("kind", "cron"),
        expr=kw.pop("expr", "0 12 * * *"),
        timezone=kw.pop("timezone", "UTC"),
        misfire=kw.pop("misfire", "skip"),
        inputs_json=kw.pop("inputs", {}),
        enabled=kw.pop("enabled", True),
        next_run_at=kw.pop("next_run_at", now - timedelta(minutes=1)),
        created_by="alice",
        created_at=now,
        **kw,
    )
    session.add(row)
    session.commit()
    return row


def _ledger_rows(db, schedule_id: str) -> list[WorkflowScheduleRun]:
    return list(db.execute(
        select(WorkflowScheduleRun)
        .where(WorkflowScheduleRun.schedule_id == schedule_id)
        .order_by(WorkflowScheduleRun.id)
    ).scalars().all())


def test_skip_misfire_writes_ledger_row(db, factory):
    """skip 收敛 → skipped 行（slot=被认领到期时刻、无 run_id、错误码）。"""
    row = _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="skip")
    results = SCHED.tick(
        _dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: "run-x")
    assert results[0].triggered is False
    assert results[0].misfire_applied == "skip"
    db.expire_all()
    rows = _ledger_rows(db, row.id)
    assert len(rows) == 1
    entry = rows[0]
    assert entry.status == "skipped"
    assert entry.error_code == "misfire_skipped"
    assert entry.run_id is None
    assert entry.slot == "2026-12-04T12:00:00"  # 被认领的（丢失的）到期时刻


def test_skip_ledger_slot_idempotent_across_repeat_convergence(db, factory):
    """同一 (schedule, slot) 的重复收敛只可能存在一行（唯一约束 + 插入前查）。

    两行调度停摆在同一到期时刻（不同 schedule 各自落一行）；再把同一
    调度 rewound 到同一时刻再 tick 一次 → 不新增行（幂等跳过）。
    """
    row = _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="skip")
    SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: None)
    db.expire_all()
    assert len(_ledger_rows(db, row.id)) == 1
    # rewind 到同一到期时刻再收敛：slot 相同 → 插入前查命中 → 不新增
    fresh = db.get(WorkflowSchedule, row.id)
    fresh.next_run_at = _dt(2026, 12, 4, 12, 0)
    db.commit()
    SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: None)
    db.expire_all()
    assert len(_ledger_rows(db, row.id)) == 1


def test_run_once_misfire_writes_pending_not_skipped(db, factory):
    """run_once 补跑走 pending → triggered 通路，不落 skipped 行。"""
    row = _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="run_once")
    SCHED.tick(
        _dt(2026, 12, 6, 12, 0), factory=factory,
        trigger=lambda c: "run-1")
    db.expire_all()
    rows = _ledger_rows(db, row.id)
    assert [r.status for r in rows] == ["triggered"]
    assert rows[0].run_id == "run-1"
    assert all(r.error_code is None for r in rows)


def test_keeping_up_writes_pending_not_skipped(db, factory):
    """正常触发（无 misfire 收敛）→ pending 行；后续收尾 triggered。"""
    row = _mk_schedule(db)  # next_run_at = now - 1min（调度器跟得上）
    SCHED.tick(
        _dt(2026, 12, 6, 12, 0), factory=factory,
        trigger=lambda c: "run-1")
    db.expire_all()
    rows = _ledger_rows(db, row.id)
    assert [r.status for r in rows] == ["triggered"]
    # slot = 被认领的到期时刻（row.next_run_at），不是 cron 表达式匹配值
    assert rows[0].slot == "2026-12-06T11:59:00"


def test_history_listing_surfaces_skipped(db, factory):
    """历史查询面（list_schedule_runs）可见 skipped 行（run_id 为空）。"""
    row = _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="skip")
    SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: None)
    # 再来一次正常到期触发（跟得上）→ 历史里 skipped + triggered 并存
    db.expire_all()
    fresh = db.get(WorkflowSchedule, row.id)
    fresh.next_run_at = _dt(2026, 12, 6, 11, 59)
    db.commit()
    SCHED.tick(
        _dt(2026, 12, 6, 12, 0), factory=factory,
        trigger=lambda c: "run-2")
    items, total = SCHED.list_schedule_runs(
        db, "p1", "wf1", row.id, user_id="alice")
    assert total == 2
    by_status = {i.status for i in items}
    assert by_status == {"skipped", "triggered"}
    skipped = [i for i in items if i.status == "skipped"][0]
    assert skipped.run_id is None
    assert skipped.error_code == "misfire_skipped"
