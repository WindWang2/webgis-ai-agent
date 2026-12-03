"""WP05 contracts: honest gap choices, switch consent, partial receipts, budget."""
from __future__ import annotations

import pytest

from app.services.task_data_supply.coverage import (
    CoverageCandidate,
    evaluate_task_coverage,
)
from app.services.task_data_supply.requirement import TaskScope, task_requirement
from app.services.task_data_supply.supply_plan import build_supply_plan
from tests.unit.task_data_supply.helpers import seed_feature_ref


def _square(x0, y0, x1, y1):
    return {"type": "Polygon", "coordinates": [[
        [x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0],
    ]]}


def _req():
    return task_requirement(
        TaskScope(
            bbox=[104.0, 30.0, 105.0, 31.0],
            time_range=["2025-01-01", "2025-12-31"],
        ),
        [{"role": "subject", "consumption_methods": ["numeric_stats"]}],
        provenance=[{"source": "wp05-test"}],
    )


def _candidate(**kw):
    base = dict(
        candidate_id="src/a", channel="local",
        serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",), version="v1",
        footprint_geometry=_square(103.9, 29.9, 105.1, 31.1),
    )
    base.update(kw)
    return CoverageCandidate(**base)


@pytest.mark.asyncio
async def test_keep_gap_never_materializes_and_returns_partial(monkeypatch):
    from app.services.task_data_supply import execution

    req = _req()
    cand = _candidate()
    plan = build_supply_plan(
        req, evaluate_task_coverage(req, [cand]), [cand],
        choices={"subject": "keep_gap"},
    )
    assert plan.step("subject").action == "keep_gap"

    async def _must_not_execute(*args, **kwargs):
        raise AssertionError("keep_gap must not acquire data")

    monkeypatch.setattr(execution, "_execute_step", _must_not_execute)
    results, _ = await execution.execute_plan_steps("session-wp05", plan)

    assert results[0]["outcome"] == "partial"
    assert results[0]["receipt_ref"] == ""
    assert plan.state == "partial"


def test_switch_to_hard_gap_requires_second_explicit_confirmation():
    req = _req()
    good = _candidate(candidate_id="good")
    bad = _candidate(
        candidate_id="bad", version="v2",
        temporal_coverage=["2010-01-01", "2010-12-31"],
    )
    matrix = evaluate_task_coverage(req, [good, bad])

    selected = build_supply_plan(
        req, matrix, [good, bad], choices={"subject": "switch:bad"})
    assert selected.state == "requires_confirmation"
    assert "confirm_switch:bad" in {
        alt["kind"] for alt in selected.step("subject").alternatives
    }

    confirmed = build_supply_plan(
        req, matrix, [good, bad], choices={"subject": "confirm_switch:bad"})
    assert confirmed.state == "ready"
    assert confirmed.step("subject").candidate_id == "bad"
    assert confirmed.step("subject").accepted_gap is True


@pytest.mark.asyncio
async def test_known_partial_coverage_stays_partial_after_local_acquire():
    from app.services.task_data_supply.execution import execute_plan_steps

    ref_id = await seed_feature_ref("session-wp05-partial")
    req = _req()
    cand = _candidate(
        candidate_id=ref_id,
        footprint_geometry=_square(104.0, 30.0, 104.5, 31.0),
    )
    matrix = evaluate_task_coverage(req, [cand])
    plan = build_supply_plan(
        req, matrix, [cand], choices={"subject": f"confirm_switch:{ref_id}"})

    results, _ = await execute_plan_steps("session-wp05-partial", plan)

    assert results[0]["outcome"] == "partial"
    assert plan.step("subject").coverage_ratio == pytest.approx(0.5, abs=0.01)
    assert plan.step("subject").accepted_gap is True


def test_unknown_cost_is_not_treated_as_zero_with_budget_cap():
    req = _req()
    cand = _candidate(cost_hint=None)
    plan = build_supply_plan(
        req, evaluate_task_coverage(req, [cand]), [cand],
        budget_max_bytes=1_000_000,
    )

    assert plan.budget_status == "unknown"
    assert plan.state == "requires_confirmation"
