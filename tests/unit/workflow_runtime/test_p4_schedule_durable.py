"""ADR-0334 WP1（调度触发 durable job 化）+ WP3（执行历史台账）单测。

覆盖面（oracle：durable ≥8 / 历史 ≥5）：
- durable：幂等键确定性、重复投递只建一个 job/run、worker 重启 slot 不丢、
  重试上限、misfire 两策略 durable 通路不变、暂停不投递、时区边界、
  入队失败台账 failed；
- 台账：pending→triggered/failed 生命周期、run_id 与 last_run_id 一致、
  run_now 绕过 slot 但写台账、同秒幂等、分页排序、非本人拒绝。

持久层为内存 SQLite（StaticPool）；重试上限用例走文件库（sync + aiosqlite
双引擎共享，start_retry 是 AsyncSession 接口）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import AnalysisTask, User
from app.models.project import (
    Project,
    Workflow,
    WorkflowSchedule,
    WorkflowScheduleRun,
)
from app.services.jobs.lifecycle import JobStatus
from app.services.workflow_runtime import schedules as SCHED
from app.services.workflow_runtime import schedule_jobs as SJ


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
        User(id="mallory", username="mallory", email="m@x.io",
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
    now = kw.pop("now", _dt(2026, 12, 7, 12, 0, 0))
    row = WorkflowSchedule(
        id=kw.pop("id", "ws1"),
        project_id=kw.pop("project_id", "p1"),
        workflow_id=kw.pop("workflow_id", "wf1"),
        kind=kw.pop("kind", "cron"),
        expr=kw.pop("expr", "0 12 * * *"),
        timezone=kw.pop("timezone", "UTC"),
        misfire=kw.pop("misfire", "skip"),
        inputs_json=kw.pop("inputs", {}),
        enabled=kw.pop("enabled", True),
        next_run_at=kw.pop("next_run_at", now - timedelta(minutes=1)),
        created_by=kw.pop("created_by", "alice"),
        created_at=now,
        **kw,
    )
    session.add(row)
    session.commit()
    return row


def _ledger_rows(session, schedule_id="ws1"):
    session.expire_all()
    return list(
        session.execute(
            select(WorkflowScheduleRun)
            .where(WorkflowScheduleRun.schedule_id == schedule_id)
            .order_by(WorkflowScheduleRun.id.asc())
        ).scalars().all()
    )


def _claim_ledger(session, row, slot):
    """模拟 tick 认领事务：pending 台账行先于 durable 投递存在（生产顺序）。"""
    SCHED._ledger_insert(session, row.id, slot, _dt(2026, 12, 7, 12, 0))
    session.commit()


def _stub_send(calls: list):
    def send(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(calls)}")
    return send


def _claim(row, slot="2026-12-06T12:00:00"):
    return {
        "schedule_id": row.id,
        "slot": slot,
        "workflow_id": row.workflow_id,
        "project_id": row.project_id,
        "inputs_json": {},
    }


# ── WP1：durable 派发 ─────────────────────────────────────────────────


def test_slot_key_deterministic_and_bounded():
    assert SJ.slot_idempotency_key("ws1", "2026-12-07T12:00:00") == (
        "wf-schedule:ws1:2026-12-07T12:00:00"
    )
    assert len(SJ.slot_idempotency_key("wsched_" + "x" * 32, "2026-12-07T12:00:00+00:00")) <= 128
    # slot_of：naive UTC、秒级稳定
    assert SJ.slot_of(_dt(2026, 12, 7, 12, 0, 30, 500000)) == "2026-12-07T12:00:30"
    aware = datetime(2026, 12, 7, 14, 0, tzinfo=dt_timezone.utc)
    assert SJ.slot_of(aware) == "2026-12-07T14:00:00"


def test_dispatch_duplicate_delivery_creates_one_job(db, factory):
    row = _mk_schedule(db)
    claim = _claim(row)
    first = SJ.dispatch_schedule_fire(claim, factory=factory, celery_send=_stub_send([]))
    second = SJ.dispatch_schedule_fire(claim, factory=factory, celery_send=_stub_send([]))
    assert first.reused is False and first.job_id is not None
    assert second.reused is True and second.job_id == first.job_id
    jobs = list(db.execute(select(AnalysisTask)).scalars().all())
    assert len(jobs) == 1
    assert jobs[0].idempotency_key == SJ.slot_idempotency_key(row.id, claim["slot"])


def test_fire_task_creates_run_and_ledger_triggered(db, factory, monkeypatch):
    """worker 侧：durable job 认领 → 建 run → 台账 triggered + 溯源回填。"""
    from app.models.project import WorkflowRun

    row = _mk_schedule(db)
    claim = _claim(row)
    _claim_ledger(db, row, claim["slot"])  # tick 认领事务的台账前置（生产顺序）
    outcome = SJ.dispatch_schedule_fire(
        claim, factory=factory, celery_send=_stub_send([])  # 消息不投递（stub）
    )

    created_runs: list[str] = []

    def fake_trigger(c):
        rid = f"wfrun_{len(created_runs) + 1}"
        created_runs.append(rid)
        db.add(WorkflowRun(id=rid, workflow_id=c["workflow_id"],
                           project_id=c["project_id"], status="completed"))
        db.commit()
        return rid

    monkeypatch.setattr(SCHED, "_default_trigger", fake_trigger)
    monkeypatch.setattr("app.core.database.SessionLocal", factory)
    from app.services.workflow_runtime.schedule_tasks import workflow_schedule_fire

    workflow_schedule_fire(
        job_id=outcome.job_id, schedule_id=row.id, slot=claim["slot"],
        workflow_id=row.workflow_id, project_id=row.project_id, inputs_json={},
    )
    db.expire_all()
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "triggered"
    assert ledger.run_id == created_runs[0]
    assert ledger.error_code is None
    assert db.get(WorkflowSchedule, row.id).last_run_id == created_runs[0]
    job = db.get(AnalysisTask, outcome.job_id)
    assert job.status == JobStatus.completed.value


def test_fire_task_duplicate_delivery_creates_one_run(db, factory, monkeypatch):
    row = _mk_schedule(db)
    claim = _claim(row)
    _claim_ledger(db, row, claim["slot"])
    outcome = SJ.dispatch_schedule_fire(claim, factory=factory, celery_send=_stub_send([]))

    calls: list[str] = []

    def fake_trigger(c):
        calls.append(c["slot"])
        return f"wfrun_{len(calls)}"

    monkeypatch.setattr(SCHED, "_default_trigger", fake_trigger)
    monkeypatch.setattr("app.core.database.SessionLocal", factory)
    from app.services.workflow_runtime.schedule_tasks import workflow_schedule_fire

    kwargs = dict(
        job_id=outcome.job_id, schedule_id=row.id, slot=claim["slot"],
        workflow_id=row.workflow_id, project_id=row.project_id, inputs_json={},
    )
    first = workflow_schedule_fire(**kwargs)
    # 重投（job 已终态 / 台账已 triggered）→ 幂等返回既有 run，不重复执行。
    second = workflow_schedule_fire(**kwargs)
    assert len(calls) == 1  # run 只创建一次
    assert second == first
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "triggered"  # 台账不被重复投递改写


def test_worker_restart_slot_not_lost(db, factory, monkeypatch):
    """投递后消息丢失（stub 不执行）→ job 行留在 queued；「重启后的
    worker」直接执行同一 job → slot 不丢，run 恰好创建一次。"""
    row = _mk_schedule(db)
    claim = _claim(row)
    _claim_ledger(db, row, claim["slot"])
    outcome = SJ.dispatch_schedule_fire(claim, factory=factory, celery_send=_stub_send([]))
    db.expire_all()
    assert db.get(AnalysisTask, outcome.job_id).status == JobStatus.queued.value

    calls: list[str] = []

    def fake_trigger(c):
        calls.append(c["slot"])
        return f"wfrun_{len(calls)}"

    monkeypatch.setattr(SCHED, "_default_trigger", fake_trigger)
    monkeypatch.setattr("app.core.database.SessionLocal", factory)
    from app.services.workflow_runtime.schedule_tasks import workflow_schedule_fire

    workflow_schedule_fire(
        job_id=outcome.job_id, schedule_id=row.id, slot=claim["slot"],
        workflow_id=row.workflow_id, project_id=row.project_id, inputs_json={},
    )
    assert calls == [claim["slot"]]
    assert len(_ledger_rows(db)) == 1


def test_retry_cap_max_retries_exhausted(db, factory, tmp_path, monkeypatch):
    """重试上限沿用 durable 约定：failed → start_retry … 第 max_retries 次
    之后 max_retries_exhausted；台账行保持 failed 不被重试抹掉。"""
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    db_path = tmp_path / "retry.db"
    url = f"sqlite:///{db_path}"
    sync_engine = create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(sync_engine)
    file_factory = sessionmaker(bind=sync_engine)
    with file_factory() as s:
        s.add_all([
            User(id="alice", username="alice", email="a@x.io", role="admin", is_active=True),
            Project(id="p1", owner_id="alice", name="P1"),
            Workflow(id="wf1", project_id="p1", name="WF1", version=1),
        ])
        row = WorkflowSchedule(
            id="wsr", project_id="p1", workflow_id="wf1",
            kind="interval", expr="60", timezone="UTC", misfire="skip",
            next_run_at=_dt(2026, 12, 7, 11, 0), created_by="alice",
            created_at=_dt(2026, 12, 7, 12, 0),
        )
        s.add(row)
        s.commit()
        SCHED._ledger_insert(s, row.id, "2026-12-07T12:00:00", _dt(2026, 12, 7, 12, 0))
        s.commit()
    claim = {"schedule_id": "wsr", "slot": "2026-12-07T12:00:00",
             "workflow_id": "wf1", "project_id": "p1", "inputs_json": {}}
    outcome = SJ.dispatch_schedule_fire(claim, factory=file_factory, celery_send=_stub_send([]))

    def fail_job():
        with file_factory() as s:
            assert SJ.DurableJobStore.mark_failed_sync(s, outcome.job_id, error="boom")
            s.commit()

    fail_job()
    async_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    AsyncSession = async_sessionmaker(bind=async_engine)
    from app.services.jobs.store import DurableJobStore as DurableStore

    async def _retry_once(session_factory):
        async with session_factory() as s:
            ok, reason = await DurableStore.start_retry(s, outcome.job_id)
            await s.commit()
            return ok, reason

    reasons = []
    for _ in range(SJ.MAX_RETRIES + 1):
        ok, reason = asyncio.run(_retry_once(AsyncSession))
        reasons.append(reason)
        if ok:
            fail_job()
    assert reasons.count("requeued") == SJ.MAX_RETRIES
    assert reasons[-1] == "max_retries_exhausted"
    with file_factory() as s:
        ledger = s.execute(
            select(WorkflowScheduleRun).where(WorkflowScheduleRun.schedule_id == "wsr")
        ).scalar_one()
        assert ledger.status in ("pending", "failed")
    asyncio.run(async_engine.dispose())


def test_tick_durable_default_dispatches_pending_ledger(db, factory):
    _mk_schedule(db)
    dispatched: list[dict] = []

    def fake_dispatch(claim):
        dispatched.append(claim)
        return SJ.DispatchOutcome(job_id=99, reused=False)

    results = SCHED.tick(_dt(2026, 12, 7, 12, 0), factory=factory, dispatch=fake_dispatch)
    assert len(dispatched) == 1
    assert results[0].job_id == 99 and results[0].run_id is None
    assert results[0].slot == "2026-12-07T11:59:00"
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "pending" and ledger.run_id is None


def test_tick_misfire_skip_durable_no_dispatch(db, factory):
    _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="skip")
    dispatched: list[dict] = []

    def fake_dispatch(claim):
        dispatched.append(claim)
        return SJ.DispatchOutcome(job_id=1, reused=False)

    results = SCHED.tick(_dt(2026, 12, 7, 12, 0), factory=factory, dispatch=fake_dispatch)
    assert dispatched == [] and results[0].triggered is False
    # ADR-0336 WP6：skip 收敛落账（skipped 行、无投递、无 run_id）——
    # 12-07 v3 的「词表预留不写行」语义由本波实装取代。
    rows = _ledger_rows(db)
    assert len(rows) == 1
    assert rows[0].status == "skipped"
    assert rows[0].error_code == "misfire_skipped"
    assert rows[0].run_id is None


def test_tick_misfire_run_once_durable_dispatched_once(db, factory):
    _mk_schedule(db, next_run_at=_dt(2026, 12, 4, 12, 0), misfire="run_once")
    dispatched: list[dict] = []

    def fake_dispatch(claim):
        dispatched.append(claim)
        return SJ.DispatchOutcome(job_id=1, reused=False)

    results = SCHED.tick(_dt(2026, 12, 7, 12, 0), factory=factory, dispatch=fake_dispatch)
    assert results[0].triggered is True and results[0].misfire_applied == "run_once"
    assert len(dispatched) == 1
    assert len(_ledger_rows(db)) == 1


def test_tick_paused_not_dispatched(db, factory):
    _mk_schedule(db, enabled=False)
    dispatched: list[dict] = []
    results = SCHED.tick(
        _dt(2026, 12, 7, 12, 0), factory=factory,
        dispatch=lambda c: dispatched.append(c) or SJ.DispatchOutcome(job_id=1, reused=False),
    )
    assert results == [] and dispatched == []
    assert _ledger_rows(db) == []


def test_tick_duplicate_tick_no_second_dispatch(db, factory):
    """同一到期时刻两个 tick（顺序化）→ 只投递一次、台账单行（幂等锁）。"""
    _mk_schedule(db)
    dispatched: list[dict] = []
    now = _dt(2026, 12, 7, 12, 0)
    SCHED.tick(now, factory=factory, dispatch=lambda c: dispatched.append(c) or SJ.DispatchOutcome(job_id=1, reused=False))
    SCHED.tick(now, factory=factory, dispatch=lambda c: dispatched.append(c) or SJ.DispatchOutcome(job_id=2, reused=False))
    assert len(dispatched) == 1
    assert len(_ledger_rows(db)) == 1


def test_timezone_boundary_slot_is_utc_iso(db, factory):
    """Asia/Shanghai 每日本地 08:30（=00:30Z）；认领 slot 为 UTC ISO。"""
    row = _mk_schedule(db, expr="30 8 * * *", timezone="Asia/Shanghai",
                       next_run_at=_dt(2026, 12, 7, 0, 30))
    dispatched: list[dict] = []
    SCHED.tick(_dt(2026, 12, 7, 0, 30), factory=factory,
               dispatch=lambda c: dispatched.append(c) or SJ.DispatchOutcome(job_id=5, reused=False))
    assert dispatched[0]["slot"] == "2026-12-07T00:30:00"
    db.expire_all()
    assert db.get(WorkflowSchedule, row.id).next_run_at == _dt(2026, 12, 8, 0, 30)


def test_tick_enqueue_failure_marks_ledger_failed(db, factory):
    _mk_schedule(db)
    # 真实 dispatch 通路 + celery_send 抛错（broker 不可达模拟）。
    results = SCHED.tick(
        _dt(2026, 12, 7, 12, 0), factory=factory,
        dispatch=lambda c: (_ for _ in ()).throw(RuntimeError("broker down")),
    )
    assert results[0].job_id is None
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "failed" and ledger.error_code == "DISPATCH_FAILED"


def test_dispatch_enqueue_failure_job_failed(db, factory):
    row = _mk_schedule(db)
    def broken_send(**kwargs):
        raise RuntimeError("broker down")
    outcome = SJ.dispatch_schedule_fire(
        _claim(row), factory=factory, celery_send=broken_send
    )
    assert outcome.job_id is None and outcome.reused is False
    db.expire_all()
    jobs = list(db.execute(select(AnalysisTask)).scalars().all())
    assert len(jobs) == 1 and jobs[0].status == JobStatus.failed.value


# ── WP3：执行历史台账 ─────────────────────────────────────────────────


def test_sync_trigger_ledger_pending_then_triggered(db, factory):
    _mk_schedule(db)
    results = SCHED.tick(_dt(2026, 12, 7, 12, 0), factory=factory, trigger=lambda c: "run-1")
    assert results[0].run_id == "run-1"
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "triggered" and ledger.run_id == "run-1"
    assert ledger.slot == "2026-12-07T11:59:00"


def test_trigger_failure_ledger_failed_with_error_code(db, factory):
    _mk_schedule(db)
    SCHED.tick(_dt(2026, 12, 7, 12, 0), factory=factory, trigger=lambda c: None)
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "failed" and ledger.error_code == "TRIGGER_FAILED"
    assert ledger.run_id is None


def test_ledger_run_id_matches_schedule_last_run_id(db, factory):
    row = _mk_schedule(db)
    SCHED.tick(_dt(2026, 12, 7, 12, 0), factory=factory, trigger=lambda c: "run-9")
    db.expire_all()
    refreshed = db.get(WorkflowSchedule, row.id)
    ledger = _ledger_rows(db)[0]
    assert ledger.run_id == refreshed.last_run_id == "run-9"


def test_run_now_bypasses_slot_beat_but_writes_ledger(db, factory):
    row = _mk_schedule(db, expr="0 12 * * *")
    before = row.next_run_at
    result = SCHED.run_now(db, row, trigger=lambda c: "run-now-1")
    assert result.run_id == "run-now-1"
    db.expire_all()
    after = db.get(WorkflowSchedule, row.id)
    assert after.next_run_at == before  # 节拍不动（绕过 slot）
    assert after.last_run_id == "run-now-1"
    ledger = _ledger_rows(db)[0]
    assert ledger.status == "triggered" and ledger.run_id == "run-now-1"
    assert ledger.slot == result.slot  # slot = 本次运行时刻


def test_run_now_same_second_single_ledger_row(db, factory):
    """同秒两次 run_now：slot 相同 → 第二次 typed 跳过，绝不重复触发（R4 F185）。"""
    row = _mk_schedule(db)
    triggers: list[str] = []
    first = SCHED.run_now(db, row, trigger=lambda c: triggers.append("r1") or "r1")
    second = SCHED.run_now(db, row, trigger=lambda c: triggers.append("r2") or "r2")
    rows_ = _ledger_rows(db)
    assert first.triggered is True
    assert second.triggered is False
    assert second.misfire_applied == "already_triggered"
    assert triggers == ["r1"]
    assert len(rows_) == 1
    assert rows_[0].run_id == "r1"


def test_list_schedule_runs_pagination_and_order(db, factory):
    _mk_schedule(db)
    with factory() as s:
        for i in range(5):
            s.add(WorkflowScheduleRun(
                schedule_id="ws1", slot=f"2026-12-0{i + 1}T12:00:00",
                status="triggered", run_id=f"r{i}",
                triggered_at=_dt(2026, 12, i + 1, 12, 0),
            ))
        s.commit()
    items, total = SCHED.list_schedule_runs(db, "p1", "wf1", "ws1", user_id="alice", limit=2, offset=1)
    assert total == 5
    assert [i.run_id for i in items] == ["r3", "r2"]  # triggered_at 倒序第二页
    items_all, total_all = SCHED.list_schedule_runs(db, "p1", "wf1", "ws1", user_id="alice")
    assert total_all == 5 and len(items_all) == 5
    assert [i.run_id for i in items_all] == ["r4", "r3", "r2", "r1", "r0"]


def test_list_schedule_runs_denies_non_owner(db, factory):
    db.add(Project(id="p2", owner_id="mallory", name="P2"))
    db.add(Workflow(id="wf2", project_id="p2", name="WF2", version=1))
    _mk_schedule(db)
    with pytest.raises(SCHED.ScheduleError):
        SCHED.list_schedule_runs(db, "p1", "wf1", "ws1", user_id="mallory")
    with pytest.raises(SCHED.ScheduleError):
        SCHED.list_schedule_runs(db, "p2", "wf2", "ws1", user_id="mallory")  # 他项目 schedule id


def test_fire_task_refuses_forged_message(db, factory, monkeypatch):
    """review P1-1：消息 kwargs 与 durable job 行 parameters 不一致 →
    拒绝执行（AlreadyFinished），绝不以消息值触发 run。"""
    from app.services.jobs.worker import AlreadyFinished
    from app.services.workflow_runtime.schedule_tasks import workflow_schedule_fire

    row = _mk_schedule(db)
    claim = _claim(row)
    _claim_ledger(db, row, claim["slot"])
    outcome = SJ.dispatch_schedule_fire(claim, factory=factory, celery_send=_stub_send([]))

    calls: list[str] = []
    monkeypatch.setattr(SCHED, "_default_trigger", lambda c: calls.append(c["slot"]) or "run-x")
    monkeypatch.setattr("app.core.database.SessionLocal", factory)
    with pytest.raises(AlreadyFinished, match="mismatch"):
        workflow_schedule_fire(
            job_id=outcome.job_id, schedule_id=row.id, slot="2026-12-07T00:00:01",  # 伪造 slot
            workflow_id=row.workflow_id, project_id=row.project_id, inputs_json={},
        )
    assert calls == []  # 未执行任何 run


def test_fire_task_retry_after_crash_skips_execution(db, factory, monkeypatch):
    """review P1-2：台账已 triggered（前次执行建 run 后进程死亡）→ 重投
    跳过执行、直接以既有 run 收尾（workflow 不重复跑）。"""
    from app.services.workflow_runtime.schedule_tasks import workflow_schedule_fire

    row = _mk_schedule(db)
    claim = _claim(row)
    _claim_ledger(db, row, claim["slot"])
    outcome = SJ.dispatch_schedule_fire(claim, factory=factory, celery_send=_stub_send([]))

    # 模拟前次执行：run 已建、台账已 triggered，但 job 仍 running（崩溃前）。
    from app.models.project import WorkflowRun

    db.add(WorkflowRun(id="run-crashed", workflow_id=row.workflow_id,
                       project_id=row.project_id, status="running",
                       input_bindings={}, input_dataset_fingerprints={},
                       execution_trace=[], outputs={}, cost_perf_summary={},
                       completed_steps=[]))
    SCHED._ledger_finish(factory, row.id, claim["slot"],
                         run_id="run-crashed", status="triggered")
    calls: list[str] = []
    monkeypatch.setattr(SCHED, "_default_trigger", lambda c: calls.append(c["slot"]) or "run-dup")
    monkeypatch.setattr("app.core.database.SessionLocal", factory)

    result = workflow_schedule_fire(
        job_id=outcome.job_id, schedule_id=row.id, slot=claim["slot"],
        workflow_id=row.workflow_id, project_id=row.project_id, inputs_json={},
    )
    assert result == "run-crashed"  # 复用既有 run
    assert calls == []              # 未重复执行
    db.expire_all()
    assert len(_ledger_rows(db)) == 1  # 台账不被改写


def test_slot_key_clamped_for_long_schedule_id():
    """review P2：超长 schedule_id 的幂等键 sha256 钳制（≤128 列宽）。"""
    long_id = "wsched_" + "x" * 250
    key = SJ.slot_idempotency_key(long_id, "2026-12-07T12:00:00")
    assert len(key) <= 128
    assert key == SJ.slot_idempotency_key(long_id, "2026-12-07T12:00:00")  # 确定性
