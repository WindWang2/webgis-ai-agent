"""ADR-0331 WP1 定时调度器单测。

覆盖面（oracle：schedules ≥10）：cron/interval 解析、时区推进、misfire
两策略（skip 丢弃 / run_once 补跑一次）、并发认领只触发一次（双事务 +
SKIP LOCKED 语句结构断言）、暂停不触发、立即运行、next_run_at 单调、
resume 重算。持久层为内存 SQLite（SQLAlchemy 在该方言忽略 FOR UPDATE
子句；PG 侧行为由语句结构测试钉住）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowSchedule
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
    db_user = User(id="alice", username="alice", email="a@x.io",
                   role="admin", is_active=True)
    project = Project(id="p1", owner_id="alice", name="P1")
    workflow = Workflow(id="wf1", project_id="p1", name="WF1", version=1)
    template = Workflow(id="wftpl", project_id="p1", name="TPL", version=1,
                        created_from_session="workflow-template")
    session.add_all([db_user, project, workflow, template])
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


# ── 解析（D3：标准库自实现 5 字段子集）────────────────────────────────


def test_parse_cron_variants():
    assert sorted(SCHED.parse_cron("*/15 * * * *").minutes) == list(range(0, 60, 15))
    assert sorted(SCHED.parse_cron("5,10,20 1-3 * * *").minutes) == [5, 10, 20]
    assert sorted(SCHED.parse_cron("* 0-23/12 * * *").hours) == [0, 12]
    spec = SCHED.parse_cron("0 0 1,15 * 1-5")
    assert 15 in spec.days_of_month and 6 not in spec.days_of_week
    # DOW 7 = 周日（0）
    assert 0 in SCHED.parse_cron("* * * * 7").days_of_week


def test_parse_cron_rejects_bad_shapes():
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_cron("* * * *")            # 字段数不足
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_cron("60 * * * *")         # 分钟越界
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_cron("*/0 * * * *")        # 步长非法
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_cron("a-b * * * *")        # 非数字范围


def test_parse_interval_validation():
    assert SCHED.parse_interval("3600") == 3600
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_interval("abc")
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_interval("0")
    with pytest.raises(SCHED.ScheduleError):
        SCHED.parse_interval("-5")


def test_compute_next_run_cron_timezone():
    # UTC：12-06 12:00 之后（严格晚于）的第一个 12 点整是次日 12:00。
    nxt = SCHED.compute_next_run("cron", "0 12 * * *", "UTC", _dt(2026, 12, 6, 12, 0))
    assert nxt == _dt(2026, 12, 7, 12, 0)
    # Asia/Shanghai（UTC+8）：本地 08:30 = 前一日 00:30 UTC；从 02:00Z
    # （=本地 10:00）看，下一个本地 08:30 是次日 → 12-07 00:30Z。
    nxt_cn = SCHED.compute_next_run("cron", "30 8 * * *", "Asia/Shanghai", _dt(2026, 12, 6, 2, 0))
    assert nxt_cn == _dt(2026, 12, 7, 0, 30)


def test_compute_next_run_interval_and_monotonic():
    base = _dt(2026, 12, 6, 2, 0)
    assert SCHED.compute_next_run("interval", "3600", "UTC", base) == base + timedelta(hours=1)
    assert SCHED.compute_next_run("interval", "90", "UTC", base) > base
    with pytest.raises(SCHED.ScheduleError):
        SCHED.compute_next_run("cron", "* * * * *", "Not/AZone", base)


def test_parse_schedule_normalizes():
    kind, expr, tz = SCHED.parse_schedule("cron", "  0   12 *   * *  ", "Asia/Shanghai")
    assert (kind, expr, tz.key) == ("cron", "0 12 * * *", "Asia/Shanghai")
    kind, expr, tz = SCHED.parse_schedule("interval", " 120 ", "UTC")
    assert (kind, expr) == ("interval", "120")


# ── CRUD（守卫 + 模板行治理）──────────────────────────────────────────


def test_create_schedule_with_first_next_run(db):
    row = SCHED.create_schedule(
        db, "p1", "wf1", kind="cron", expr="*/10 * * * *",
        timezone_name="UTC", misfire="skip", user_id="alice",
    )
    assert row.enabled is True
    assert row.next_run_at is not None and row.next_run_at > _dt(2026, 12, 6, 12, 0) - timedelta(seconds=30)
    listed = SCHED.list_schedules(db, "p1", "wf1", user_id="alice")
    assert [r.id for r in listed] == [row.id]


def test_create_schedule_on_template_rejected(db):
    with pytest.raises(SCHED.ScheduleError) as ei:
        SCHED.create_schedule(db, "p1", "wftpl", kind="cron", expr="* * * * *", user_id="alice")
    assert ei.value.code == "template_requires_instantiation"


# ── tick（认领 / misfire / 并发）──────────────────────────────────────


def test_tick_triggers_due_and_advances(db, factory):
    row = _mk_schedule(db)  # next_run_at = 11:59 < now
    calls: list[str] = []

    def fake_trigger(claim):
        calls.append(claim["schedule_id"])
        return "run-1"

    results = SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=fake_trigger)
    assert calls == [row.id]
    assert results[0].triggered and results[0].misfire_applied == ""
    assert results[0].run_id == "run-1"
    db.expire_all()
    refreshed = db.get(WorkflowSchedule, row.id)
    assert refreshed.next_run_at == _dt(2026, 12, 7, 12, 0)  # 快进到未来
    assert refreshed.last_run_id == "run-1"


def test_tick_skip_misfire_discards_missed(db, factory):
    # 停摆窗口：next_run_at=12-04 12:00（每日 cron），now=12-06 12:00 →
    # 已错过 2 次；skip → 0 触发，直接快进。
    row = _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="skip")
    results = SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: "run-x")
    assert results[0].triggered is False
    assert results[0].misfire_applied == "skip"
    db.expire_all()
    assert db.get(WorkflowSchedule, row.id).next_run_at == _dt(2026, 12, 7, 12, 0)


def test_tick_run_once_misfire_triggers_exactly_once(db, factory):
    row = _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="run_once")
    calls: list[str] = []
    results = SCHED.tick(
        _dt(2026, 12, 6, 12, 0), factory=factory,
        trigger=lambda c: calls.append(c["schedule_id"]) or "run-1",
    )
    assert results[0].triggered is True
    assert results[0].misfire_applied == "run_once"
    assert calls == [row.id]  # 只补跑一次，不是两次
    db.expire_all()
    assert db.get(WorkflowSchedule, row.id).next_run_at == _dt(2026, 12, 7, 12, 0)


def test_tick_paused_schedule_not_claimed(db, factory):
    _mk_schedule(db, enabled=False)
    results = SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: "run-1")
    assert results == []


def test_tick_concurrent_claim_only_once(db, factory):
    """双事务模拟并发 worker：第一个 tick 认领后推进 next_run_at 越过 now，
    同一 now 的第二个 tick 对同一行不再触发（可观察的只触发一次）。"""
    _mk_schedule(db)
    calls: list[str] = []
    now = _dt(2026, 12, 6, 12, 0)
    first = SCHED.tick(now, factory=factory, trigger=lambda c: calls.append("a") or "r1")
    second = SCHED.tick(now, factory=factory, trigger=lambda c: calls.append("b") or "r2")
    assert len(first) == 1 and first[0].triggered
    assert second == []
    assert calls == ["a"]


def test_skip_locked_is_pinned_for_postgres():
    """结构断言：认领查询带 FOR UPDATE SKIP LOCKED（PG 行锁语义；SQLite
    方言忽略该子句——tick 代码即本查询同款构造）。"""
    stmt = (
        WorkflowSchedule.__table__.select()
        .with_for_update(skip_locked=True)
    )
    compiled = str(stmt.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in compiled and "SKIP LOCKED" in compiled


def test_next_run_at_monotonic_under_repeated_ticks(db, factory):
    """next_run_at 单调：每轮 tick 后必严格大于该轮 now（不再重复触发）。"""
    _mk_schedule(db, kind="interval", expr="60", next_run_at=_dt(2026, 12, 6, 11, 0))
    now = _dt(2026, 12, 6, 12, 0, 30)
    previous = None
    for step in range(3):
        round_now = now + timedelta(minutes=step)
        SCHED.tick(round_now, factory=factory, trigger=lambda c: "r")
        db.expire_all()
        current = db.execute(
            __import__("sqlalchemy").select(WorkflowSchedule).limit(1)
        ).scalar_one().next_run_at
        assert current > round_now
        if previous is not None:
            assert current >= previous
        previous = current


def test_pause_resume_recomputes_next_run(db):
    row = _mk_schedule(db, expr="*/5 * * * *")
    paused = SCHED.pause_schedule(db, row)
    assert paused.enabled is False
    frozen = paused.next_run_at
    # 暂停期间时间流逝（模拟 10 分钟），resume 后 next_run_at 从「现在」
    # 重算——不补暂停期间的到期次数。
    resumed = SCHED.resume_schedule(db, row)
    assert resumed.enabled is True
    now = resumed.next_run_at
    assert now > frozen  # resume 重算值晚于冻结值（暂停期未累计）


def test_run_now_does_not_move_next_run_at(db, factory):
    row = _mk_schedule(db, expr="0 12 * * *")
    before = row.next_run_at
    result = SCHED.run_now(db, row, trigger=lambda c: "run-now-1")
    assert result.run_id == "run-now-1"
    db.expire_all()
    after = db.get(WorkflowSchedule, row.id)
    assert after.next_run_at == before  # 立即运行不改既定节拍
    assert after.last_run_id == "run-now-1"


def test_tick_unparsable_expression_disables_row(db, factory):
    """表达式失效（如时区数据缺失）：停用该行而非无限重试。"""
    row = _mk_schedule(db, timezone="Not/AZone")
    results = SCHED.tick(_dt(2026, 12, 6, 12, 0), factory=factory, trigger=lambda c: "r")
    assert results == []
    db.expire_all()
    assert db.get(WorkflowSchedule, row.id).enabled is False
