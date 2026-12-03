"""WP06 durable-job binding tests (real SQLite job runtime + SessionStore plans)."""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.models.db_model import Base, Conversation
from app.services.jobs import (
    DurableJobStore,
    JobStatus,
    coerce_status,
)
from app.services.session_data import MemorySessionStore
from app.services.session_data_protocol import (
    get_session_store,
    set_active_session_store,
)
from app.services.task_data_supply.discovery import TaskSupplyStore
from tests.unit.task_data_supply.test_durable_supply import _plan


@pytest.fixture
def job_env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'supply-jobs.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'supply-jobs.db'}")
    async_sessions = async_sessionmaker(bind=async_engine, expire_on_commit=False)

    class _Factory:
        def __call__(self):
            return sessions()

    factory = _Factory()
    backend = MemorySessionStore()
    previous_store = get_session_store()
    set_active_session_store(backend)
    store = TaskSupplyStore(session_store=backend)

    def make_job(plan, *, session_id="supply-job-session", owner_id="supply-owner"):
        with sessions() as db:
            if db.get(Conversation, session_id) is None:
                db.add(Conversation(
                    id=session_id,
                    user_id=owner_id,
                    title="supply durable job test",
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                ))
                db.commit()
            job = DurableJobStore.create_sync(
                db,
                task_type="task_data_supply",
                kind="task_data_supply",
                display_name="Task data supply",
                owner_id=owner_id,
                session_id=session_id,
                parameters={"plan_id": plan.plan_id, "roles": []},
                dispatch_spec={
                    "task": "task_data_supply.execute_plan",
                    "args": [],
                    "kwargs": {
                        "session_id": session_id,
                        "plan_id": plan.plan_id,
                        "roles": [],
                    },
                },
            )
            DurableJobStore.transition_sync(
                db, job.id, JobStatus.queued, expected=[JobStatus.pending]
            )
            db.commit()
            return int(job.id)

    def record(job_id):
        with sessions() as db:
            row = DurableJobStore.get_sync(db, job_id)
            db.expunge(row)
            return row

    yield {
        "factory": factory,
        "sessions": sessions,
        "async_sessions": async_sessions,
        "store": store,
        "make_job": make_job,
        "record": record,
    }
    set_active_session_store(previous_store)
    engine.dispose()
    asyncio.run(async_engine.dispose())


def _pending_plan():
    plan = copy.deepcopy(_plan())
    for step in plan.steps:
        step.outcome = "pending"
        step.receipt_ref = ""
        step.rows_written = None
        step.fetch_evidence = {}
    return plan


def _run_worker(job_id, factory, *, fault_injector=None):
    from app.services.task_data_supply.tasks import execute_durable_plan_job

    return execute_durable_plan_job(
        job_id,
        session_factory=factory,
        fault_injector=fault_injector,
    )


@pytest.mark.asyncio
async def test_worker_binds_job_and_reconciles_plan(job_env, monkeypatch):
    from app.services.task_data_supply import execution

    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    result = _run_worker(job_id, job_env["factory"])

    assert result["status"] == "completed"
    assert sorted(calls) == ["boundary", "subject"]
    row = job_env["record"](job_id)
    assert coerce_status(row.status) is JobStatus.completed
    assert row.result_summary["success"] is True
    durable = await job_env["store"].get_async("supply-job-session", plan.plan_id)
    assert durable is not None
    assert durable.job_id == str(job_id)
    assert durable.job_attempt == 1
    assert durable.job_status == "completed"
    assert durable.state == "partial"


@pytest.mark.asyncio
async def test_duplicate_worker_delivery_does_not_reexecute(job_env, monkeypatch):
    from app.services.task_data_supply import execution

    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    _run_worker(job_id, job_env["factory"])
    duplicate = _run_worker(job_id, job_env["factory"])

    assert duplicate["status"] == "already_finished"
    assert sorted(calls) == ["boundary", "subject"]
    assert job_env["record"](job_id).result_summary["success"] is True


@pytest.mark.asyncio
async def test_cancelled_job_cancels_plan_and_never_resurrects(job_env, monkeypatch):
    from app.services.task_data_supply import execution

    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    with job_env["sessions"]() as db:
        DurableJobStore.request_cancel_sync(db, job_id)
        db.commit()
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    result = _run_worker(job_id, job_env["factory"])

    assert result["status"] == "cancelled"
    assert calls == []
    assert coerce_status(job_env["record"](job_id).status) is JobStatus.cancelled
    durable = await job_env["store"].get_async("supply-job-session", plan.plan_id)
    assert durable is not None and durable.state == "cancelled"
    assert all(step.outcome == "cancelled" for step in durable.steps)


@pytest.mark.asyncio
async def test_worker_revalidates_session_authorization_before_resume(job_env, monkeypatch):
    from app.services.task_data_supply import execution

    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    with job_env["sessions"]() as db:
        conv = db.get(Conversation, "supply-job-session")
        conv.user_id = "different-owner"
        db.commit()
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    result = _run_worker(job_id, job_env["factory"])

    assert result["status"] == "failed"
    assert calls == []
    assert coerce_status(job_env["record"](job_id).status) is JobStatus.failed
    durable = await job_env["store"].get_async("supply-job-session", plan.plan_id)
    assert durable is not None and durable.job_status == "failed"
    assert any(
        "TASK_SUPPLY_AUTHORIZATION_REVALIDATION_FAILED" in disclosure
        for step in durable.steps for disclosure in step.disclosures
    )


@pytest.mark.asyncio
async def test_stale_job_retry_starts_new_attempt(job_env, monkeypatch):
    from app.services.task_data_supply import execution

    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    with job_env["sessions"]() as db:
        DurableJobStore.mark_running_sync(db, job_id, worker_id="dead-worker")
        row = DurableJobStore.get_sync(db, job_id)
        row.heartbeat_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        db.commit()
    async with job_env["async_sessions"]() as db:
        assert await DurableJobStore.sweep_stale(db, stale_after_s=0) == 1
        ok, reason = await DurableJobStore.start_retry(db, job_id)
        assert ok, reason
        await db.commit()
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    result = _run_worker(job_id, job_env["factory"])

    assert result["status"] == "completed"
    assert sorted(calls) == ["boundary", "subject"]
    row = job_env["record"](job_id)
    assert row.attempt == 2
    durable = await job_env["store"].get_async("supply-job-session", plan.plan_id)
    assert durable is not None and durable.job_attempt == 2
    assert durable.job_status == "completed"


@pytest.mark.asyncio
async def test_settlement_replay_crash_retries_without_reexecuting(job_env, monkeypatch):
    from app.services.task_data_supply import execution

    class _InjectedCrash(BaseException):
        pass

    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    def _crash(point, _payload):
        if point == "after_settlement_replay":
            raise _InjectedCrash(point)

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    with pytest.raises(_InjectedCrash):
        _run_worker(job_id, job_env["factory"], fault_injector=_crash)

    assert sorted(calls) == ["boundary", "subject"]
    assert coerce_status(job_env["record"](job_id).status) is JobStatus.failed
    settled = await job_env["store"].get_async("supply-job-session", plan.plan_id)
    assert settled is not None and settled.state == "partial"
    assert all(step.outcome in ("completed", "partial") for step in settled.steps)

    async with job_env["async_sessions"]() as db:
        ok, reason = await DurableJobStore.start_retry(db, job_id)
        assert ok, reason
        await db.commit()
    replay = _run_worker(job_id, job_env["factory"])

    assert replay["status"] == "completed"
    assert sorted(calls) == ["boundary", "subject"]
    row = job_env["record"](job_id)
    assert row.attempt == 2
    assert coerce_status(row.status) is JobStatus.completed


@pytest.mark.asyncio
async def test_watchdog_refreshes_heartbeat_during_long_step(job_env, monkeypatch):
    from app.services.jobs import worker as worker_module
    from app.services.task_data_supply import execution

    original_watchdog = worker_module._CancelWatchdog

    class _FastWatchdog(original_watchdog):
        def __init__(self, *args, **kwargs):
            kwargs["poll_interval"] = 0.02
            kwargs["heartbeat_interval"] = 0.02
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(worker_module, "_CancelWatchdog", _FastWatchdog)
    plan = _pending_plan()
    await job_env["store"].save_async("supply-job-session", plan)
    job_id = job_env["make_job"](plan)
    observed = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        before = job_env["record"](job_id).heartbeat_at
        await asyncio.sleep(0.18)
        after = job_env["record"](job_id).heartbeat_at
        observed.append((before, after))
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    result = _run_worker(job_id, job_env["factory"])

    assert result["status"] == "completed"
    assert observed
    assert all(after is not None and after > before for before, after in observed)
