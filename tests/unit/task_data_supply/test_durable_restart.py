"""WP06 real-process evidence: two workers, hard crash, stale retry, restart.

The Redis protocol server is ``fakeredis.TcpFakeServer`` because this environment
has no ``redis-server`` binary.  SQLite rows, RedisSessionStore CAS documents,
distributed locks, MaterializationService, and SessionStore refs are real; the
adapter/fetch boundary is the controlled seam.  No Celery broker is involved.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import fakeredis
import pytest
import redis
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.models.db_model import Base, Conversation
from app.services.jobs import DurableJobStore, JobStatus, coerce_status
from app.services.session_data_redis import RedisSessionStore
from app.services.task_data_supply.discovery import TaskSupplyStore
from tests.unit.task_data_supply.test_durable_recovery import _pending_one_step_plan

REPO = Path(__file__).resolve().parents[3]
WORKER_MODULE = "tests.unit.task_data_supply._supply_worker_process"


@pytest.fixture
def process_env(tmp_path):
    server = fakeredis.TcpFakeServer(("127.0.0.1", 0))
    server.daemon_threads = True
    server.block_on_close = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    redis_url = f"redis://127.0.0.1:{server.server_address[1]}/0"
    db_path = tmp_path / "supply-process.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"timeout": 30})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async_sessions = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    backend = RedisSessionStore(redis_url)
    store = TaskSupplyStore(session_store=backend)
    processes: list[subprocess.Popen] = []

    def make_job(plan, *, session_id="supply-process-session"):
        with sessions() as db:
            if db.get(Conversation, session_id) is None:
                now = datetime.now(timezone.utc)
                db.add(Conversation(
                    id=session_id,
                    user_id="supply-process-owner",
                    title="supply process test",
                    created_at=now,
                    updated_at=now,
                ))
                db.commit()
            job = DurableJobStore.create_sync(
                db,
                task_type="task_data_supply",
                kind="task_data_supply",
                display_name="Task data supply process test",
                owner_id="supply-process-owner",
                session_id=session_id,
                parameters={"plan_id": plan.plan_id, "roles": []},
                dispatch_spec={
                    "task": "task_data_supply.execute_plan",
                    "args": [],
                    "kwargs": {"session_id": session_id, "plan_id": plan.plan_id},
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

    def start_worker(job_id, *, name, started=None, gate=None, crash_point=""):
        result = tmp_path / f"{name}.result.json"
        log = tmp_path / f"{name}.log"
        argv = [
            sys.executable, "-m", WORKER_MODULE,
            "--db-path", str(db_path),
            "--redis-url", redis_url,
            "--job-id", str(job_id),
            "--marker", str(tmp_path / "materializations.log"),
            "--result", str(result),
            "--crash-point", crash_point,
        ]
        if started:
            argv.extend(["--started", str(started)])
        if gate:
            argv.extend(["--gate", str(gate)])
        env = {
            **os.environ,
            "PYTHONPATH": str(REPO),
            "USE_REDIS": "true",
            "REDIS_URL": redis_url,
            "DATABASE_URL": f"sqlite:///{db_path}",
            "CELERY_BROKER_URL": "memory://",
            "CELERY_RESULT_BACKEND": "cache+memory://",
            "JWT_SECRET_KEY": "wp6-process-secret",
        }
        with log.open("wb") as handle:
            proc = subprocess.Popen(
                argv, cwd=str(REPO), env=env,
                stdout=handle, stderr=subprocess.STDOUT,
            )
        processes.append(proc)
        return {"proc": proc, "result": result, "log": log}

    yield {
        "tmp_path": tmp_path,
        "redis_url": redis_url,
        "db_path": db_path,
        "sessions": sessions,
        "async_sessions": async_sessions,
        "backend": backend,
        "store": store,
        "make_job": make_job,
        "record": record,
        "start_worker": start_worker,
        "marker": tmp_path / "materializations.log",
    }
    for proc in processes:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()
    engine.dispose()
    asyncio.run(async_engine.dispose())


def _wait_file(path: Path, *, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return path.read_text(encoding="utf-8")
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {path}")


def _wait_worker(worker, *, timeout: float = 60.0):
    code = worker["proc"].wait(timeout=timeout)
    if code != 0:
        raise AssertionError(
            f"worker exited {code}; log tail:\n"
            + worker["log"].read_text(encoding="utf-8", errors="replace")[-8000:]
        )
    return json.loads(worker["result"].read_text(encoding="utf-8"))


def _marker_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


@pytest.mark.asyncio
async def test_two_real_worker_processes_share_one_materialization(process_env):
    session_id = "supply-two-worker-session"
    plan = _pending_one_step_plan()
    await process_env["store"].save_async(session_id, plan)
    job_id = process_env["make_job"](plan, session_id=session_id)
    started = process_env["tmp_path"] / "worker-a.started"
    gate = process_env["tmp_path"] / "worker-a.gate"

    first = process_env["start_worker"](
        job_id, name="worker-a", started=started, gate=gate
    )
    _wait_file(started)
    second = process_env["start_worker"](job_id, name="worker-b")
    duplicate = _wait_worker(second)
    assert duplicate["status"] == "already_finished"

    gate.write_text("release\n", encoding="utf-8")
    completed = _wait_worker(first)
    assert completed["status"] == "completed"
    assert _marker_lines(process_env["marker"]) == ["subject"]
    row = process_env["record"](job_id)
    assert coerce_status(row.status) is JobStatus.completed
    assert row.attempt == 1
    durable = await process_env["store"].get_async(session_id, plan.plan_id)
    assert durable is not None and durable.step("subject").receipt_ref.startswith(
        "ref:data-fabric-"
    )


@pytest.mark.asyncio
async def test_hard_crash_stale_retry_restart_recovers_without_second_fetch(process_env):
    session_id = "supply-restart-session"
    plan = _pending_one_step_plan()
    await process_env["store"].save_async(session_id, plan)
    job_id = process_env["make_job"](plan, session_id=session_id)

    crashed = process_env["start_worker"](
        job_id,
        name="worker-crash",
        crash_point="after_materialization_before_receipt",
    )
    assert crashed["proc"].wait(timeout=60) == 86
    assert not crashed["result"].exists()
    assert _marker_lines(process_env["marker"]) == ["subject"]
    row = process_env["record"](job_id)
    assert coerce_status(row.status) is JobStatus.running
    pending = await process_env["store"].get_async(session_id, plan.plan_id)
    assert pending is not None
    assert pending.step("subject").outcome == "pending"
    assert pending.step("subject").receipt_ref == ""

    with process_env["sessions"]() as db:
        row = DurableJobStore.get_sync(db, job_id)
        row.heartbeat_at = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        )
        db.commit()
    async with process_env["async_sessions"]() as db:
        assert await DurableJobStore.sweep_stale(db, stale_after_s=0) == 1
        ok, reason = await DurableJobStore.start_retry(db, job_id)
        assert ok, reason
        await db.commit()

    # os._exit cannot release the Redis lease.  Delete it to model TTL expiry
    # after the stale sweep; the restarted worker must reacquire a fresh lease.
    redis.Redis.from_url(process_env["redis_url"]).delete(
        f"webgis:sessionlock:task-supply:{session_id}"
    )
    restarted = process_env["start_worker"](job_id, name="worker-restarted")
    completed = _wait_worker(restarted)

    assert completed["status"] == "completed"
    assert _marker_lines(process_env["marker"]) == ["subject"]
    row = process_env["record"](job_id)
    assert row.attempt == 2
    assert coerce_status(row.status) is JobStatus.completed
    durable = await process_env["store"].get_async(session_id, plan.plan_id)
    assert durable is not None
    assert durable.job_attempt == 2
    assert durable.job_status == "completed"
    assert durable.step("subject").receipt_ref.startswith("ref:data-fabric-")
    assert durable.step("subject").fetch_evidence["verification"]["method"] == \
        "session_ref_readback_recovery"
    refs = await process_env["backend"].list_refs(session_id)
    materialized = []
    for ref in refs:
        payload = await process_env["backend"].get(session_id, ref)
        if isinstance(payload, dict) and (
            payload.get("properties", {}).get("task_supply_dedup_key")
            == plan.step("subject").dedup_key
        ):
            materialized.append(ref)
    assert len(materialized) == 1
