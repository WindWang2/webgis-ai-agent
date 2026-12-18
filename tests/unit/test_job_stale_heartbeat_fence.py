"""Stale sweep must not stamp a job whose heartbeat landed after selection.

The sweeper SELECTs on heartbeat age, then UPDATEs by id. A heartbeat_sync in
between keeps status=running but moves heartbeat_at to now. The UPDATE has to
repeat _stale_predicate's heartbeat clause against the same cutoff, or the live
job is marked stale and a later success is a no-op.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import Base
from app.services.jobs import DurableJobStore, JobKind, JobStatus, coerce_status


def _naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _compile(stmt) -> str:
    return str(stmt.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))


def _where(stmt) -> str:
    sql = _compile(stmt)
    idx = sql.upper().rfind("WHERE")
    assert idx != -1, sql
    return sql[idx + len("WHERE"):].strip()


def test_transition_where_includes_stale_heartbeat_clause_only_when_set():
    cutoff = datetime(2024, 5, 6, 7, 8, 9)  # noqa: DTZ001 — naive 即被测语义（SQL 字面量断言）
    clause_sql = _where(select(1).where(DurableJobStore._stale_heartbeat_clause(cutoff)))
    stale_sql = _where(select(1).where(DurableJobStore._stale_predicate(cutoff)))
    assert clause_sql in stale_sql

    fenced = DurableJobStore._transition_stmt(
        11, JobStatus.stale, require_heartbeat_before=cutoff,
    )
    fenced_where = _where(fenced)
    assert clause_sql in fenced_where
    assert "heartbeat_at" in fenced_where
    assert "started_at" in fenced_where
    assert fenced_where.count("2024-05-06 07:08:09") >= 2

    plain_where = _where(DurableJobStore._transition_stmt(11, JobStatus.stale))
    assert "heartbeat_at" not in plain_where
    assert "started_at" not in plain_where
    assert "2024-05-06" not in plain_where

    # mark_succeeded sets heartbeat_at in the SET list. That must not become a WHERE fence.
    succeeded_where = _where(
        DurableJobStore._transition_stmt(
            11,
            JobStatus.completed,
            extra={"heartbeat_at": None, "completed_at": cutoff, "progress": 100},
        )
    )
    assert "heartbeat_at" not in succeeded_where
    assert "started_at" not in succeeded_where
    assert "2024-05-06" not in succeeded_where


async def test_sweep_stale_passes_the_select_cutoff_through():
    seen: dict = {}

    async def fake_find(db, *, stale_after_s=300, limit=100, cutoff=None):
        seen["find_cutoff"] = cutoff
        status = seen.get("next_status", "running")
        return [SimpleNamespace(id=7, status=status, worker_id="w", started_at=None)]

    async def fake_transition(db, job_id, target, **kwargs):
        seen["transition_cutoff"] = kwargs.get("require_heartbeat_before")
        seen["target"] = target
        return True

    async def fake_confirm(db, job_id, **kwargs):
        seen["confirm_cutoff"] = kwargs.get("require_heartbeat_before")
        return True

    find_orig = DurableJobStore.find_stale
    transition_orig = DurableJobStore.transition
    confirm_orig = DurableJobStore.confirm_cancelled
    DurableJobStore.find_stale = staticmethod(fake_find)
    DurableJobStore.transition = staticmethod(fake_transition)
    DurableJobStore.confirm_cancelled = staticmethod(fake_confirm)
    try:
        assert await DurableJobStore.sweep_stale(None, stale_after_s=120, limit=3) == 1
        assert seen["find_cutoff"] is not None
        assert seen["transition_cutoff"] is seen["find_cutoff"]
        assert seen["target"] is JobStatus.stale
        assert "confirm_cutoff" not in seen

        seen["next_status"] = "cancelling"
        assert await DurableJobStore.sweep_stale(None, stale_after_s=120) == 1
        assert seen["confirm_cutoff"] is seen["find_cutoff"]
    finally:
        DurableJobStore.find_stale = find_orig
        DurableJobStore.transition = transition_orig
        DurableJobStore.confirm_cancelled = confirm_orig


@pytest_asyncio.fixture
async def db(tmp_path):
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'jobs.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session
    finally:
        await eng.dispose()


async def _running_job(db, *, heartbeat_at, started_at=None):
    job = await DurableJobStore.create(
        db,
        task_type="ndvi",
        kind=JobKind.analysis,
        owner_id="user-a",
        session_id="sess-a",
        parameters={"raster_path": "/data/a.tif"},
    )
    await DurableJobStore.mark_queued(db, job.id)
    await DurableJobStore.mark_running(db, job.id)
    await db.commit()
    fresh = await DurableJobStore.get(db, job.id)
    fresh.heartbeat_at = heartbeat_at
    if started_at is not None:
        fresh.started_at = started_at
    await db.commit()
    return fresh


def _refresh_heartbeat_after_select(monkeypatch):
    original = DurableJobStore.find_stale

    async def find_then_refresh(session, **kwargs):
        rows = await original(session, **kwargs)
        now = _naive_utc()
        for row in rows:
            row.heartbeat_at = now
        await session.commit()
        return rows

    monkeypatch.setattr(DurableJobStore, "find_stale", find_then_refresh)


async def test_sweep_stale_still_marks_aged_heartbeat(db):
    job = await _running_job(db, heartbeat_at=_naive_utc() - timedelta(seconds=900))
    assert await DurableJobStore.sweep_stale(db, stale_after_s=300) == 1
    await db.commit()
    after = await DurableJobStore.get(db, job.id)
    assert coerce_status(after.status) is JobStatus.stale


async def test_sweep_stale_skips_heartbeat_refreshed_after_select(db, monkeypatch):
    job = await _running_job(db, heartbeat_at=_naive_utc() - timedelta(seconds=900))
    _refresh_heartbeat_after_select(monkeypatch)

    assert await DurableJobStore.sweep_stale(db, stale_after_s=300) == 0
    await db.commit()
    after = await DurableJobStore.get(db, job.id)
    assert coerce_status(after.status) is JobStatus.running


async def test_sweep_stale_skips_never_heartbeated_job_refreshed_after_select(db, monkeypatch):
    job = await _running_job(
        db,
        heartbeat_at=None,
        started_at=_naive_utc() - timedelta(seconds=900),
    )
    _refresh_heartbeat_after_select(monkeypatch)

    assert await DurableJobStore.sweep_stale(db, stale_after_s=300) == 0
    await db.commit()
    after = await DurableJobStore.get(db, job.id)
    assert coerce_status(after.status) is JobStatus.running


async def test_sweep_stale_does_not_cancel_live_cancelling_job(db, monkeypatch):
    job = await _running_job(db, heartbeat_at=_naive_utc() - timedelta(seconds=900))
    changed, status = await DurableJobStore.request_cancel(db, job.id)
    await db.commit()
    assert changed is True
    assert status is JobStatus.cancelling
    _refresh_heartbeat_after_select(monkeypatch)

    assert await DurableJobStore.sweep_stale(db, stale_after_s=300) == 0
    await db.commit()
    after = await DurableJobStore.get(db, job.id)
    assert coerce_status(after.status) is JobStatus.cancelling
