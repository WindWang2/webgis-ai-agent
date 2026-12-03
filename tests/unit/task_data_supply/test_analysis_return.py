"""WP08 typed supply gaps, bounded repair, and analysis return contracts."""
from __future__ import annotations

import copy

import pytest

from app.services.task_data_supply.analysis_return import (
    GAP_ACCEPTED,
    GAP_FAILED,
    GAP_MISSING_REF,
    GAP_PARTIAL,
    GAP_REF_UNAVAILABLE,
    GAP_UNQUALIFIED,
    build_analysis_return,
    build_repair_plan,
    create_parent_receipt,
)
from app.services.task_data_supply.requirement import TaskScope, task_requirement
from app.services.task_data_supply.supply_plan import SupplyPlan, SupplyStep
from app.services.session_data import MemorySessionStore
from app.services.session_data_protocol import get_session_store, set_active_session_store


def _requirement(*roles: str):
    return task_requirement(
        TaskScope(place="fixture", bbox=[100.0, 20.0, 101.0, 21.0]),
        [
            {
                "role": role,
                "consumption_methods": ["numeric_stats"],
                "required": True,
            }
            for role in roles
        ],
        provenance=[{"source": "wp08-test"}],
    )


def _step(
    role: str,
    *,
    outcome: str = "completed",
    ref: str = "",
    qualified: bool = True,
    accepted_gap: bool = False,
    pagination_complete: bool | None = True,
) -> SupplyStep:
    return SupplyStep(
        role=role,
        action="acquire",
        candidate_id=f"candidate-{role}",
        outcome=outcome,
        receipt_ref=ref,
        rows_written=2 if ref else None,
        numeric_stats_qualified=qualified,
        accepted_gap=accepted_gap,
        coverage_verdict="partial" if outcome == "partial" else "full",
        step_fp=f"stepfp-{role}",
        dedup_key=f"sup-parent:{role}",
        fetch_evidence={
            "content_sha256": f"sha-{role}",
            "rows_returned": 2 if ref else 0,
            "pagination_complete": pagination_complete,
            "verification": {"ok": True, "method": "session_ref_readback"},
        },
    )


def _plan(steps: list[SupplyStep], *, plan_id: str = "sup-parent") -> SupplyPlan:
    roles = tuple(step.role for step in steps)
    return SupplyPlan(
        requirement=_requirement(*roles),
        steps=steps,
        plan_id=plan_id,
        state="completed" if all(s.outcome == "completed" for s in steps) else "partial",
    )


@pytest.fixture
def return_store(monkeypatch):
    backend = MemorySessionStore()
    previous = get_session_store()
    set_active_session_store(backend)
    yield backend
    set_active_session_store(previous)


async def _seed_ref(backend: MemorySessionStore, session_id: str, role: str) -> str:
    return await backend.store(
        session_id,
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": f"{role}-1",
                    "geometry": {"type": "Point", "coordinates": [100.5, 20.5]},
                    "properties": {"role": role},
                }
            ],
        },
        prefix="data-fabric",
    )


@pytest.mark.asyncio
async def test_analysis_return_ready_roles_create_verified_parent_receipt(return_store):
    session_id = "wp08-return-ready"
    subject_ref = await _seed_ref(return_store, session_id, "subject")
    boundary_ref = await _seed_ref(return_store, session_id, "boundary")
    plan = _plan([
        _step("subject", ref=subject_ref),
        _step("boundary", ref=boundary_ref),
    ])

    result = await build_analysis_return(session_id, plan)

    assert result["supply_ready"] is True
    assert result["analysis_ready"] is True
    assert result["partial_ready"] is False
    assert result["typed_gaps"] == []
    assert [row["status"] for row in result["roles"]] == ["ready", "ready"]
    assert result["parent_receipt_ref"].startswith("ref:task-supply-return-")
    receipt = await return_store.get(session_id, result["parent_receipt_ref"])
    assert receipt["schema"] == "task-supply-return-v1"
    assert receipt["plan_id"] == plan.plan_id
    assert [row["receipt_ref"] for row in receipt["roles"]] == [subject_ref, boundary_ref]


@pytest.mark.asyncio
async def test_analysis_return_partial_preserves_ref_and_typed_gap(return_store):
    session_id = "wp08-return-partial"
    ref = await _seed_ref(return_store, session_id, "subject")
    plan = _plan([
        _step(
            "subject",
            outcome="partial",
            ref=ref,
            accepted_gap=True,
            pagination_complete=False,
        ),
    ])

    result = await build_analysis_return(session_id, plan)

    assert result["supply_ready"] is False
    assert result["analysis_ready"] is False
    assert result["partial_ready"] is True
    assert result["roles"][0]["status"] == "partial"
    assert result["roles"][0]["receipt_ref"] == ref
    assert {GAP_PARTIAL, GAP_ACCEPTED} <= {
        gap["code"] for gap in result["typed_gaps"]
    }


@pytest.mark.asyncio
async def test_analysis_return_missing_and_unqualified_refs_fail_closed(return_store):
    session_id = "wp08-return-gaps"
    live_ref = await _seed_ref(return_store, session_id, "subject")
    plan = _plan([
        _step("subject", ref=live_ref, qualified=False),
        _step("boundary", outcome="failed", ref="ref:data-fabric-missing"),
        _step("measure", outcome="pending"),
    ])

    result = await build_analysis_return(session_id, plan)

    codes = {gap["code"] for gap in result["typed_gaps"]}
    assert GAP_UNQUALIFIED in codes
    assert GAP_FAILED in codes
    assert GAP_REF_UNAVAILABLE in codes
    assert GAP_MISSING_REF in codes
    assert result["supply_ready"] is False
    assert result["analysis_ready"] is False
    assert result["partial_ready"] is True


@pytest.mark.asyncio
async def test_parent_receipt_is_bounded_and_idempotent_per_plan(return_store):
    plan = _plan([_step("subject", outcome="pending")])
    first = await create_parent_receipt("wp08-parent", plan)
    second = await create_parent_receipt("wp08-parent", plan)
    assert first == second
    refs = await return_store.list_refs("wp08-parent")
    assert list(refs) == [first]


@pytest.mark.asyncio
async def test_bounded_repair_links_parent_and_preserves_completed_ref(return_store):
    session_id = "wp08-repair"
    subject_ref = await _seed_ref(return_store, session_id, "subject")
    measure_ref = await _seed_ref(return_store, session_id, "measure")
    previous = _plan([
        _step("subject", ref=subject_ref),
        _step("boundary", outcome="failed"),
        _step("measure", outcome="partial", ref=measure_ref, pagination_complete=False),
    ])
    current = _plan([
        copy.deepcopy(previous.steps[0]),
        copy.deepcopy(previous.steps[1]),
        copy.deepcopy(previous.steps[2]),
    ], plan_id="sup-repair")

    repaired = await build_repair_plan(
        previous, current, session_id=session_id, max_repair_roles=4,
    )

    assert repaired.plan_id == "sup-repair"
    assert repaired.parent_plan_id == previous.plan_id
    assert repaired.parent_receipt_ref.startswith("ref:task-supply-return-")
    assert repaired.repair_depth == 1
    assert repaired.repair_roles == ["boundary", "measure"]
    assert repaired.state == "ready"
    assert repaired.step("subject").outcome == "completed"
    assert repaired.step("subject").receipt_ref == subject_ref
    assert repaired.step("boundary").outcome == "pending"
    assert repaired.step("measure").outcome == "pending"
    assert repaired.step("measure").receipt_ref == ""


@pytest.mark.asyncio
async def test_repair_depth_and_role_cap_are_enforced(return_store):
    previous = _plan([
        _step("subject", outcome="failed"),
        _step("boundary", outcome="failed"),
    ])
    previous.repair_depth = 1
    current = _plan(copy.deepcopy(previous.steps), plan_id="sup-too-deep")
    with pytest.raises(ValueError, match="SUPPLY_REPAIR_DEPTH_EXCEEDED"):
        await build_repair_plan(previous, current, session_id="wp08-depth")

    previous.repair_depth = 0
    roles = ("subject", "boundary", "measure", "denominator", "network")
    previous = _plan([_step(role, outcome="failed") for role in roles])
    current = _plan(copy.deepcopy(previous.steps), plan_id="sup-too-wide")
    with pytest.raises(ValueError, match="SUPPLY_REPAIR_SCOPE_TOO_LARGE"):
        await build_repair_plan(
            previous, current, session_id="wp08-cap", max_repair_roles=4,
        )


@pytest.mark.asyncio
async def test_analysis_return_binds_only_ready_workflow_roles(return_store, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    session_id = "wp08-workflow"
    ref = await _seed_ref(return_store, session_id, "subject")
    plan = _plan([
        _step("subject", ref=ref),
        _step("boundary", outcome="partial", ref=ref, pagination_complete=False),
    ])
    record_role_result = AsyncMock(return_value={"bound": [{"node": "data:subject", "ok": True}]})
    monkeypatch.setattr(
        "app.services.workflow_runtime.service.get_service",
        lambda: SimpleNamespace(record_role_result=record_role_result),
    )

    result = await build_analysis_return(
        session_id, plan, owner_scope="owner", bind_workflow=True,
    )

    record_role_result.assert_awaited_once_with(
        session_id, role="subject", bound_ref=ref, owner_scope="owner",
    )
    assert result["workflow_bindings"] == [
        {"role": "subject", "result": {"bound": [{"node": "data:subject", "ok": True}]}}
    ]


@pytest.mark.asyncio
async def test_workflow_role_result_reuses_existing_node_completion_path():
    from unittest.mock import AsyncMock, MagicMock

    from app.services.workflow_runtime.service import WorkflowRuntimeService

    store = MagicMock()
    store.list_session_instances.return_value = [{"instance_id": "wf-1"}]
    service = WorkflowRuntimeService(store=store, registry=MagicMock())
    service._instance_dag = AsyncMock(return_value={
        "nodes": [
            {"node_id": "data:subject", "kind": "data_input", "role": "subject"},
            {"node_id": "data:boundary", "kind": "data_input", "role": "boundary"},
        ],
    })
    service._chat_complete_node = AsyncMock(return_value={"node": "data:subject", "ok": True})

    result = await service.record_role_result(
        "wp08-workflow-service",
        role="subject",
        bound_ref="ref:data-fabric-subject",
        owner_scope="owner",
    )

    service._chat_complete_node.assert_awaited_once_with(
        "wf-1", "data:subject", "ref:data-fabric-subject",
        {"nodes": [
            {"node_id": "data:subject", "kind": "data_input", "role": "subject"},
            {"node_id": "data:boundary", "kind": "data_input", "role": "boundary"},
        ]},
    )
    assert result == {"bound": [{"node": "data:subject", "ok": True}]}
