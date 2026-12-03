"""WP05 typed plan diff and compatible receipt reuse."""
from __future__ import annotations

import pytest

from app.services.task_data_supply.coverage import (
    CoverageCandidate,
    evaluate_task_coverage,
)
from app.services.task_data_supply.requirement import (
    RoleDemand,
    TaskScope,
    revise_task_requirement,
    task_requirement,
)
from app.services.task_data_supply.supply_plan import (
    SupplyPlanner,
    build_supply_plan,
    diff_supply_plans,
    reuse_compatible_steps,
    reuse_verified_compatible_steps,
)


def _square(x0, y0, x1, y1):
    return {"type": "Polygon", "coordinates": [[
        [x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0],
    ]]}


def _candidate(candidate_id, role, version="v1"):
    return CoverageCandidate(
        candidate_id=candidate_id,
        channel="local",
        serves_roles=(role,),
        version=version,
        role_class="vector_features",
        declared_bbox=[0.0, 0.0, 10.0, 10.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",),
        footprint_geometry=_square(-0.1, -0.1, 10.1, 10.1),
    )


def _req():
    return task_requirement(
        TaskScope(bbox=[0.0, 0.0, 10.0, 10.0]),
        [
            {"role": "subject", "consumption_methods": ["numeric_stats"]},
            {"role": "boundary", "consumption_methods": ["geometry_skeleton"]},
        ],
        provenance=[{"source": "plan-diff-test"}],
    )


def test_plan_diff_reuses_only_unchanged_step_fingerprints():
    req = _req()
    old_candidates = [_candidate("subject-v1", "subject"),
                      _candidate("boundary-v1", "boundary")]
    previous = build_supply_plan(
        req, evaluate_task_coverage(req, old_candidates), old_candidates,
        choices={"subject": "confirm_switch:subject-v1",
                 "boundary": "confirm_switch:boundary-v1"},
    )
    SupplyPlanner().record_outcome(
        previous, "subject", outcome="completed",
        receipt_ref="ref:subject-receipt", rows_written=10,
    )
    previous.step("subject").fetch_evidence = {
        "content_sha256": "a" * 64,
        "verification": {"ok": True, "method": "session_ref_readback"},
    }

    new_candidates = [_candidate("subject-v1", "subject"),
                      _candidate("boundary-v1", "boundary", version="v2")]
    current = build_supply_plan(
        req, evaluate_task_coverage(req, new_candidates), new_candidates,
        choices={"subject": "confirm_switch:subject-v1",
                 "boundary": "confirm_switch:boundary-v1"},
    )

    diff = diff_supply_plans(previous, current)
    assert diff["reusable_roles"] == ["subject"]
    assert diff["invalidated_roles"] == ["boundary"]
    assert diff["requirement_changed"] is False

    current_subject_dedup_key = current.step("subject").dedup_key
    reuse_compatible_steps(previous, current)
    assert current.step("subject").outcome == "completed"
    assert current.step("subject").receipt_ref == "ref:subject-receipt"
    assert current.step("subject").fetch_evidence["content_sha256"] == "a" * 64
    assert current.step("subject").dedup_key == current_subject_dedup_key
    assert current.step("boundary").outcome == "pending"


@pytest.mark.asyncio
async def test_reused_receipt_ref_is_bounded():
    req = _req()
    candidates = [_candidate("subject-v1", "subject")]
    previous = build_supply_plan(
        req, evaluate_task_coverage(req, candidates), candidates,
        choices={"subject": "confirm_switch:subject-v1"},
    )
    previous.step("subject").outcome = "completed"
    previous.step("subject").receipt_ref = "ref:" + "x" * 200
    current = build_supply_plan(
        req, evaluate_task_coverage(req, candidates), candidates,
        choices={"subject": "confirm_switch:subject-v1"},
    )

    reuse_compatible_steps(previous, current)

    assert len(current.step("subject").receipt_ref) == 96
    assert current.step("boundary").receipt_ref == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("live_ref", [False, True])
async def test_verified_reuse_probes_receipt_liveness(live_ref):
    from app.services.session_data import MemorySessionStore
    from app.services.session_data_protocol import get_session_store, set_active_session_store

    backend = MemorySessionStore()
    previous_store = get_session_store()
    set_active_session_store(backend)
    try:
        session_id = "wp05-verified-reuse"
        ref = await backend.store(
            session_id,
            {"type": "FeatureCollection", "features": []},
            prefix="data-fabric",
        ) if live_ref else "ref:data-fabric-expired"
        req = _req()
        candidates = [_candidate("subject-v1", "subject")]
        previous = build_supply_plan(
            req, evaluate_task_coverage(req, candidates), candidates,
            choices={"subject": "confirm_switch:subject-v1"},
        )
        previous.step("subject").outcome = "completed"
        previous.step("subject").receipt_ref = ref
        current = build_supply_plan(
            req, evaluate_task_coverage(req, candidates), candidates,
            choices={"subject": "confirm_switch:subject-v1"},
        )

        await reuse_verified_compatible_steps(
            previous, current, session_id=session_id,
        )

        if live_ref:
            assert current.step("subject").outcome == "completed"
            assert current.step("subject").receipt_ref == ref
        else:
            assert current.step("subject").outcome == "pending"
            assert current.step("subject").receipt_ref == ""
    finally:
        set_active_session_store(previous_store)


def test_requirement_revision_invalidates_receipt_reuse():
    req = _req()
    candidates = [_candidate("subject-v1", "subject"),
                  _candidate("boundary-v1", "boundary")]
    choices = {"subject": "confirm_switch:subject-v1",
               "boundary": "confirm_switch:boundary-v1"}
    previous = build_supply_plan(
        req, evaluate_task_coverage(req, candidates), candidates,
        choices=choices,
    )
    SupplyPlanner().record_outcome(
        previous, "subject", outcome="completed",
        receipt_ref="ref:subject-receipt", rows_written=10,
    )

    revised = revise_task_requirement(
        req,
        items=[
            RoleDemand(role="subject", consumption_methods=("map_display",)),
            req.item("boundary"),
        ],
    )
    current = build_supply_plan(
        revised, evaluate_task_coverage(revised, candidates), candidates,
        choices=choices,
    )

    assert previous.step("subject").step_fp == current.step("subject").step_fp
    diff = diff_supply_plans(previous, current)
    assert diff["requirement_changed"] is True
    assert diff["reusable_roles"] == []

    reuse_compatible_steps(previous, current)
    assert current.step("subject").outcome == "pending"
    assert current.step("subject").receipt_ref == ""
