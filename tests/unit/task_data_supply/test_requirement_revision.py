"""WP02 contracts: semantic revisions and method-preserving projections."""
from __future__ import annotations

import pytest

from app.services.task_data_supply.requirement import (
    TaskScope,
    requirement_from_workflow_v4,
    revise_task_requirement,
    task_requirement,
)
from app.services.task_data_supply.supply_plan import build_supply_plan


def _requirement():
    return task_requirement(
        TaskScope(place="成都", bbox=[103.9, 30.5, 104.6, 31.0]),
        [{
            "role": "subject",
            "consumption_methods": ["numeric_stats"],
            "required_fields": ["name"],
        }],
        provenance=[{"source": "wp02-test"}],
    )


def test_mutated_requirement_is_stale_and_planning_fails_closed():
    req = _requirement()
    req.items[0].required_fields = ("name", "grade")

    assert req.is_stale() is True
    with pytest.raises(ValueError, match="SUPPLY_REQUIREMENT_STALE"):
        build_supply_plan(req, __import__(
            "app.services.task_data_supply.coverage", fromlist=[""]
        ).CoverageMatrix(), [])


def test_revise_requirement_preserves_unchanged_parts_and_links_parent():
    original = _requirement()
    revised = revise_task_requirement(
        original,
        task_scope=TaskScope(
            place="成都", bbox=[104.0, 30.6, 104.3, 30.9]),
    )

    assert revised.requirement_id != original.requirement_id
    assert revised.revision == original.revision + 1
    assert revised.parent_requirement_id == original.requirement_id
    assert revised.items[0].required_fields == original.items[0].required_fields
    assert original.task_scope.bbox == [103.9, 30.5, 104.6, 31.0]


def test_revise_without_semantic_change_keeps_identity_for_receipt_reuse():
    original = _requirement()
    revised = revise_task_requirement(original)

    assert revised.requirement_id == original.requirement_id
    assert revised.revision == original.revision + 1
    assert revised.parent_requirement_id == original.requirement_id


def test_workflow_projection_preserves_declared_consumption_methods():
    req = requirement_from_workflow_v4(
        [{
            "role": "boundary",
            "status": "external",
            "consumption_methods": ["geometry_skeleton"],
            "required_fields": ["adcode"],
        }],
        TaskScope(place="成都"),
    )

    assert req.items[0].consumption_methods == ("geometry_skeleton",)
    assert req.items[0].required_fields == ("adcode",)


def test_persistent_round_trip_preserves_revision_lineage():
    original = _requirement()
    revised = revise_task_requirement(
        original, task_scope=TaskScope(place="成都", time_range=[
            "2025-01-01", "2025-12-31"]))
    restored = type(revised).from_persistent_dict(
        revised.to_persistent_dict())

    assert restored.requirement_id == revised.requirement_id
    assert restored.revision == revised.revision
    assert restored.parent_requirement_id == original.requirement_id
