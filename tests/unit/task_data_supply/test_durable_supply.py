"""WP06 red tests: durable plan documents, shared-store visibility, cancellation."""
from __future__ import annotations

import asyncio
import copy

import pytest

from app.services.session_data import MemorySessionStore
from app.services.task_data_supply.coverage import (
    CoverageCandidate,
    evaluate_task_coverage,
)
from app.services.task_data_supply.discovery import TaskSupplyStore
from app.services.task_data_supply.requirement import TaskScope, task_requirement
from app.services.task_data_supply.supply_plan import (
    SupplyPlan,
    SupplyPlanner,
    build_supply_plan,
)


def _plan() -> SupplyPlan:
    req = task_requirement(
        TaskScope(
            place="成都",
            bbox=[103.9, 30.5, 104.6, 31.0],
            time_range=["2025-01-01", "2025-12-31"],
        ),
        [
            {
                "role": "subject",
                "consumption_methods": ["numeric_stats"],
                "required_fields": ["name", "grade"],
            },
            {"role": "boundary", "consumption_methods": ["geometry_skeleton"]},
        ],
        provenance=[{"source": "wp06-test"}],
    )
    candidates = [
        CoverageCandidate(
            candidate_id="fixture/schools-2025",
            channel="local",
            serves_roles=("subject",),
            declared_bbox=[103.9, 30.5, 104.6, 31.0],
            temporal_coverage=["2025-01-01", "2025-12-31"],
            version="2025-v1",
            fields=("name", "grade"),
            geometry_kind="point",
            role_class="vector_features",
            cost_hint={"bytes": 1_000},
            footprint_geometry={
                "type": "Polygon",
                "coordinates": [[
                    [103.9, 30.5], [104.6, 30.5], [104.6, 31.0],
                    [103.9, 31.0], [103.9, 30.5],
                ]],
            },
        ),
        CoverageCandidate(
            candidate_id="fixture/boundary-2025",
            channel="local",
            serves_roles=("boundary",),
            declared_bbox=[103.9, 30.5, 104.6, 31.0],
            temporal_coverage=["2025-01-01", "2025-12-31"],
            version="2025-v1",
            geometry_kind="polygon",
            role_class="vector_features",
            cost_hint={"bytes": 1_000},
            footprint_geometry={
                "type": "Polygon",
                "coordinates": [[
                    [103.9, 30.5], [104.6, 30.5], [104.6, 31.0],
                    [103.9, 31.0], [103.9, 30.5],
                ]],
            },
        ),
    ]
    plan = build_supply_plan(
        req,
        evaluate_task_coverage(req, candidates),
        candidates,
        budget_max_bytes=1_000_000,
        choices={
            "subject": "confirm_switch:fixture/schools-2025",
            "boundary": "confirm_switch:fixture/boundary-2025",
        },
    )
    planner = SupplyPlanner()
    planner.record_outcome(
        plan,
        "subject",
        outcome="completed",
        receipt_ref="ref:supply-schools-2025",
        rows_written=820,
        disclosure="fixture materialized",
    )
    plan.step("subject").fetch_evidence = {
        "query_fingerprint": "qfp-wp06",
        "response_bytes": 4096,
        "fetched_bbox": [103.9, 30.5, 104.6, 31.0],
        "content_sha256": "b" * 64,
        "rows_fetched": 820,
        "rows_returned": 820,
        "capability_snapshot": {"source_type": "fixture"},
        "verification": {"ok": True, "method": "session_ref_readback"},
    }
    return plan


def test_plan_persistent_round_trip_preserves_contract_and_receipts():
    plan = _plan()
    payload = plan.to_persistent_dict()

    assert payload["schema"] == "task-supply-plan-v1"
    restored = SupplyPlan.from_persistent_dict(copy.deepcopy(payload))

    assert restored.plan_id == plan.plan_id
    assert restored.requirement.requirement_id == plan.requirement.requirement_id
    assert restored.requirement.task_scope.time_range == [
        "2025-01-01", "2025-12-31",
    ]
    assert restored.budget_max_bytes == 1_000_000
    assert restored.step("subject").step_fp == plan.step("subject").step_fp
    assert restored.step("subject").user_choice == \
        "confirm_switch:fixture/schools-2025"
    assert restored.step("subject").outcome == "completed"
    assert restored.step("subject").receipt_ref == "ref:supply-schools-2025"
    assert restored.step("subject").rows_written == 820
    assert restored.step("subject").fetch_evidence["content_sha256"] == "b" * 64
    assert restored.step("subject").fetch_evidence["verification"]["ok"] is True


@pytest.mark.asyncio
async def test_store_retries_cas_conflicts_then_succeeds(monkeypatch):
    backend = MemorySessionStore()
    store = TaskSupplyStore(session_store=backend)
    plan = _plan()
    await store.save_async("session-wp06-cas", plan)
    original = backend.overwrite
    attempts = 0

    async def conflict_then_success(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts < 5:
            return False
        return await original(*args, **kwargs)

    monkeypatch.setattr(backend, "overwrite", conflict_then_success)
    plan.state = "partial"
    await store.save_async("session-wp06-cas", plan)

    loaded = await store.get_async("session-wp06-cas", plan.plan_id)
    assert attempts == 5
    assert loaded is not None and loaded.state == "partial"


@pytest.mark.asyncio
async def test_store_reports_cas_exhaustion(monkeypatch):
    backend = MemorySessionStore()
    store = TaskSupplyStore(session_store=backend)
    plan = _plan()
    await store.save_async("session-wp06-cas-fail", plan)

    async def always_conflict(*args, **kwargs):
        return False

    monkeypatch.setattr(backend, "overwrite", always_conflict)
    plan.state = "partial"
    with pytest.raises(RuntimeError, match="TASK_SUPPLY_STORE_CONTENDED"):
        await store.save_async("session-wp06-cas-fail", plan)


@pytest.mark.asyncio
async def test_two_store_instances_share_durable_plan_document():
    backend = MemorySessionStore()
    first = TaskSupplyStore(session_store=backend)
    second = TaskSupplyStore(session_store=backend)
    plan = _plan()

    await first.save_async("session-wp06", plan)
    loaded = await second.get_async("session-wp06", plan.plan_id)

    assert loaded is not None
    assert loaded.plan_id == plan.plan_id
    assert loaded.step("subject").receipt_ref == "ref:supply-schools-2025"
    assert await second.list_ids_async("session-wp06") == [plan.plan_id]


@pytest.mark.asyncio
async def test_cancel_is_visible_across_store_instances_and_cannot_resurrect():
    backend = MemorySessionStore()
    first = TaskSupplyStore(session_store=backend)
    second = TaskSupplyStore(session_store=backend)
    plan = _plan()
    await first.save_async("session-wp06-cancel", plan)

    accepted = await first.cancel_async(
        "session-wp06-cancel", plan.plan_id, reason="user cancelled"
    )
    assert accepted is True
    loaded = await second.get_async("session-wp06-cancel", plan.plan_id)
    assert loaded is not None
    assert loaded.state == "cancelled"
    assert loaded.step("subject").outcome == "completed"
    assert loaded.step("boundary").outcome == "cancelled"

    with pytest.raises(ValueError, match="SUPPLY_PLAN_CANCELLED"):
        SupplyPlanner().record_outcome(
            loaded, "boundary", outcome="completed", receipt_ref="ref:late"
        )


@pytest.mark.asyncio
async def test_two_workers_share_single_execution_claim(monkeypatch):
    from app.services.task_data_supply import execution

    backend = MemorySessionStore()
    store = TaskSupplyStore(session_store=backend)
    plan = _plan()
    for step in plan.steps:
        step.outcome = "pending"
        step.receipt_ref = ""
        step.rows_written = None
    await store.save_async("session-wp06-race", plan)
    first = await store.get_async("session-wp06-race", plan.plan_id)
    second = await store.get_async("session-wp06-race", plan.plan_id)
    assert first is not None and second is not None

    calls: list[str] = []

    async def _fake_execute(_session_id, step, *, caller_identity=None):
        calls.append(step.role)
        step.fetch_evidence = {
            "query_fingerprint": f"qfp-{step.role}",
            "response_bytes": 128,
            "fetched_bbox": [103.9, 30.5, 104.6, 31.0],
            "content_sha256": f"sha-{step.role}",
            "rows_fetched": 1,
            "rows_returned": 1,
            "capability_snapshot": {"source_type": "fixture"},
            "verification": {"ok": True, "method": "session_ref_readback"},
        }
        await asyncio.sleep(0.02)
        return "completed", step.candidate_id, 1, "fixture"

    monkeypatch.setattr(execution, "_execute_step", _fake_execute)
    (r1, s1), (r2, s2) = await asyncio.gather(
        execution.execute_plan_steps(
            "session-wp06-race", first, store=store),
        execution.execute_plan_steps(
            "session-wp06-race", second, store=store),
    )

    assert sorted(calls) == ["boundary", "subject"]
    assert len(r1) + len(r2) == 2
    assert len(s1) + len(s2) == 2
    durable = await store.get_async("session-wp06-race", plan.plan_id)
    assert durable is not None and durable.state == "partial"
    assert durable.step("subject").receipt_ref == durable.step("subject").candidate_id
    assert durable.step("subject").fetch_evidence["content_sha256"] == "sha-subject"
    assert all(row["fetch_evidence"]["verification"]["ok"] is True
               for row in r1 + r2)


@pytest.mark.asyncio
async def test_store_enforces_per_session_plan_cap():
    backend = MemorySessionStore()
    store = TaskSupplyStore(session_store=backend)
    plan = _plan()
    for index in range(12):
        candidate = copy.deepcopy(plan)
        candidate.plan_id = f"sup-test-{index:02d}"
        await store.save_async("session-wp06-cap", candidate)

    ids = await store.list_ids_async("session-wp06-cap")
    assert len(ids) == 10
    assert "sup-test-00" not in ids
    assert "sup-test-01" not in ids
    assert ids[-1] == "sup-test-11"
