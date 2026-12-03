"""WP06 crash-window recovery tests for task data supply."""
from __future__ import annotations

import copy
from contextlib import asynccontextmanager

import pytest

from app.services.data_fabric.fingerprint import dataset_fingerprint_service
from app.services.session_data import MemorySessionStore
from app.services.session_data_protocol import (
    get_session_store,
    set_active_session_store,
)
from app.services.task_data_supply.discovery import TaskSupplyStore
from app.services.task_data_supply.execution import _recover_materialized_step
from tests.unit.task_data_supply.test_durable_supply import _plan


class _InjectedCrash(BaseException):
    """Hard-crash stand-in: bypasses ordinary Exception receipt handling."""


@pytest.fixture
def recovery_env(monkeypatch):
    backend = MemorySessionStore()
    previous = get_session_store()
    set_active_session_store(backend)
    store = TaskSupplyStore(session_store=backend)
    yield {"backend": backend, "store": store}
    set_active_session_store(previous)


def _pending_one_step_plan():
    plan = copy.deepcopy(_plan())
    plan.steps = [plan.step("subject")]
    plan.state = "ready"
    for step in plan.steps:
        step.outcome = "pending"
        step.receipt_ref = ""
        step.rows_written = None
        step.fetch_evidence = {}
        step.accepted_gap = False
        step.coverage_verdict = "full"
    return plan


def _features():
    return [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [104.0, 30.7]},
            "properties": {"name": "fixture-school", "grade": "primary"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [104.1, 30.8]},
            "properties": {"name": "fixture-school-2", "grade": "secondary"},
        },
    ]


async def _seed_materialized(
    backend,
    session_id: str,
    step,
    *,
    features=None,
    expected_sha: str | None = None,
    expected_count: int | None = None,
    truncated: bool = False,
    alias: bool = True,
):
    rows = features if features is not None else _features()
    sha = expected_sha or dataset_fingerprint_service.calculate_data_fingerprint(rows)
    count = expected_count if expected_count is not None else len(rows)
    payload = {
        "type": "FeatureCollection",
        "features": rows,
        "properties": {
            "task_supply_dedup_key": step.dedup_key,
            "truncated": truncated,
            "query_evidence": {
                "content_sha256": sha,
                "rows_returned": count,
                "rows_fetched": count,
                "response_bytes": 512,
                "fetched_bbox": [104.0, 30.7, 104.1, 30.8],
            },
        },
    }
    ref = await backend.store(session_id, payload, prefix="data-fabric")
    if alias:
        await backend.set_alias(session_id, ref, f"task-supply:{step.dedup_key}")
    return ref, payload


@pytest.mark.asyncio
async def test_recovery_adopts_only_verified_ref(recovery_env):
    session_id = "supply-recovery-verified"
    plan = _pending_one_step_plan()
    step = plan.step("subject")
    ref, _ = await _seed_materialized(recovery_env["backend"], session_id, step)

    recovered = await _recover_materialized_step(session_id, step)

    assert recovered is not None
    outcome, receipt, rows, disclosure = recovered
    assert outcome == "completed"
    assert receipt == ref
    assert rows == 2
    assert "重新核验" in disclosure
    assert step.fetch_evidence["verification"]["method"] == \
        "session_ref_readback_recovery"
    assert step.fetch_evidence["content_sha256"] == \
        dataset_fingerprint_service.calculate_data_fingerprint(_features())


@pytest.mark.asyncio
async def test_recovery_alias_mismatch_falls_back_to_verified_ref_scan(recovery_env):
    session_id = "supply-recovery-alias-mismatch"
    plan = _pending_one_step_plan()
    step = plan.step("subject")
    ref, _ = await _seed_materialized(
        recovery_env["backend"], session_id, step, alias=False,
    )
    stale_ref = await recovery_env["backend"].store(
        session_id,
        {"type": "FeatureCollection", "features": [],
         "properties": {"task_supply_dedup_key": "different-step"}},
        prefix="data-fabric",
    )
    await recovery_env["backend"].set_alias(
        session_id, stale_ref, f"task-supply:{step.dedup_key}",
    )

    recovered = await _recover_materialized_step(session_id, step)

    assert recovered is not None
    assert recovered[1] == ref
    assert recovered[2] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["checksum", "count"])
async def test_recovery_rejects_mismatched_ref(recovery_env, mismatch):
    session_id = f"supply-recovery-{mismatch}"
    plan = _pending_one_step_plan()
    step = plan.step("subject")
    kwargs = (
        {"expected_sha": "0" * 64}
        if mismatch == "checksum" else {"expected_count": 99}
    )
    await _seed_materialized(recovery_env["backend"], session_id, step, **kwargs)

    assert await _recover_materialized_step(session_id, step) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "crash_point",
    ["after_response_before_commit", "after_materialization_before_receipt"],
)
async def test_crash_after_fetch_recovers_without_duplicate_paid_fetch(
    recovery_env, monkeypatch, crash_point
):
    from app.services.task_data_supply import execution

    session_id = f"supply-crash-{crash_point}"
    plan = _pending_one_step_plan()
    await recovery_env["store"].save_async(session_id, plan)
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        ref, _ = await _seed_materialized(
            recovery_env["backend"], _session_id, step
        )
        return "completed", ref, 2, "fixture materialized"

    def _crash(point, _step):
        if point == crash_point:
            raise _InjectedCrash(point)

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    with pytest.raises(_InjectedCrash):
        await execution.execute_plan_steps(
            session_id,
            plan,
            store=recovery_env["store"],
            fault_injector=_crash,
        )

    pending = await recovery_env["store"].get_async(session_id, plan.plan_id)
    assert pending is not None
    assert pending.step("subject").outcome == "pending"
    assert pending.step("subject").receipt_ref == ""
    assert calls == ["subject"]

    results, skipped = await execution.execute_plan_steps(
        session_id,
        pending,
        store=recovery_env["store"],
    )

    assert skipped == []
    assert results[0]["outcome"] == "completed"
    assert results[0]["rows"] == 2
    assert calls == ["subject"], "recovery must not repeat the paid fetch"
    durable = await recovery_env["store"].get_async(session_id, plan.plan_id)
    assert durable is not None
    assert durable.step("subject").receipt_ref.startswith("ref:data-fabric-")
    assert durable.step("subject").fetch_evidence["verification"]["method"] == \
        "session_ref_readback_recovery"


@pytest.mark.asyncio
async def test_before_request_crash_has_no_receipt_and_retry_executes_once(
    recovery_env, monkeypatch
):
    from app.services.task_data_supply import execution

    session_id = "supply-crash-before-request"
    plan = _pending_one_step_plan()
    await recovery_env["store"].save_async(session_id, plan)
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "fixture"

    def _crash(point, _step):
        if point == "before_request":
            raise _InjectedCrash(point)

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    with pytest.raises(_InjectedCrash):
        await execution.execute_plan_steps(
            session_id,
            plan,
            store=recovery_env["store"],
            fault_injector=_crash,
        )
    assert calls == []
    pending = await recovery_env["store"].get_async(session_id, plan.plan_id)
    assert pending is not None and pending.step("subject").outcome == "pending"

    results, _ = await execution.execute_plan_steps(
        session_id, pending, store=recovery_env["store"]
    )
    assert results[0]["outcome"] == "completed"
    assert calls == ["subject"]


@pytest.mark.asyncio
async def test_cancelled_plan_never_adopts_late_materialization(
    recovery_env, monkeypatch
):
    from app.services.task_data_supply import execution

    session_id = "supply-recovery-cancelled"
    plan = _pending_one_step_plan()
    await recovery_env["store"].save_async(session_id, plan)
    await _seed_materialized(
        recovery_env["backend"], session_id, plan.step("subject")
    )
    assert await recovery_env["store"].cancel_async(
        session_id, plan.plan_id, reason="cancel before recovery"
    )
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "must not run"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    results, _ = await execution.execute_plan_steps(
        session_id, plan, store=recovery_env["store"]
    )

    assert calls == []
    assert results[0]["code"] == "TASK_SUPPLY_PLAN_CANCELLED"
    durable = await recovery_env["store"].get_async(session_id, plan.plan_id)
    assert durable is not None and durable.state == "cancelled"
    assert durable.step("subject").receipt_ref == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lock_error,expected_code",
    [
        ("contention", "TASK_SUPPLY_PLAN_BUSY"),
        ("degraded", "TASK_SUPPLY_EXECUTION_LEASE_UNAVAILABLE"),
        ("lost", "TASK_SUPPLY_EXECUTION_LEASE_UNAVAILABLE"),
    ],
)
async def test_execution_lease_faults_fail_closed(
    recovery_env, monkeypatch, lock_error, expected_code
):
    from app.services import distributed_lock
    from app.services.task_data_supply import execution

    errors = {
        "contention": distributed_lock.LockContentionError("busy"),
        "degraded": distributed_lock.LockDegradedError("degraded"),
        "lost": distributed_lock.LockLostError("lost"),
    }

    @asynccontextmanager
    async def _broken_lock(*_args, **_kwargs):
        raise errors[lock_error]
        yield  # pragma: no cover - makes this an async context manager

    monkeypatch.setattr(distributed_lock, "session_lock", _broken_lock)
    calls = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        return "completed", step.candidate_id, 1, "must not run"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    plan = _pending_one_step_plan()
    await recovery_env["store"].save_async("supply-lease-fault", plan)

    results, skipped = await execution.execute_plan_steps(
        "supply-lease-fault", plan, store=recovery_env["store"]
    )

    assert skipped == []
    assert calls == []
    assert results[0]["code"] == expected_code
