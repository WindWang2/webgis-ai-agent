"""WP03 contracts: stable candidate identity and evidence-first ordering."""
from __future__ import annotations

import pytest

from app.services.data_catalog.catalog import CatalogEntry
from app.services.task_data_supply.coverage import (
    CoverageCandidate,
    combined_coverage_ratio,
    evaluate_task_coverage,
)
from app.services.task_data_supply.discovery import entry_to_candidate
from app.services.task_data_supply.requirement import TaskScope, task_requirement
from app.services.task_data_supply.supply_plan import build_supply_plan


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
        [{
            "role": "subject",
            "consumption_methods": ["numeric_stats"],
            "required_fields": ["name"],
        }],
        provenance=[{"source": "wp03-test"}],
    )


def test_duplicate_candidate_id_with_different_revision_is_rejected():
    req = _req()
    first = CoverageCandidate(
        candidate_id="dup", channel="local", source="catalog:session",
        version="v1", serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",), footprint_geometry=_square(103.9, 29.9, 105.1, 31.1),
    )
    second = CoverageCandidate(
        candidate_id="dup", channel="data_fabric_catalog", source="source-b",
        version="v2", serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",), footprint_geometry=_square(104.0, 30.0, 104.5, 31.0),
    )
    matrix = evaluate_task_coverage(req, [first, second])

    assert matrix.roles[0].evaluations[0].candidate_key != \
        matrix.roles[0].evaluations[1].candidate_key
    with pytest.raises(ValueError, match="SUPPLY_CANDIDATE_ID_AMBIGUOUS"):
        build_supply_plan(req, matrix, [first, second])


def test_hard_gap_candidate_ranks_after_temporal_and_field_match():
    req = _req()
    hard_gap = CoverageCandidate(
        candidate_id="full-but-wrong", channel="local",
        serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2010-01-01", "2010-12-31"],
        fields=("other",), footprint_geometry=_square(103.9, 29.9, 105.1, 31.1),
    )
    usable_partial = CoverageCandidate(
        candidate_id="partial-but-usable", channel="local",
        serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",), footprint_geometry=_square(104.0, 30.0, 104.5, 31.0),
    )

    matrix = evaluate_task_coverage(req, [hard_gap, usable_partial])
    evaluations = matrix.roles[0].evaluations

    assert [e.candidate_id for e in evaluations] == [
        "partial-but-usable", "full-but-wrong",
    ]
    assert evaluations[0].ranking_factors["hard_gaps"] == []
    assert evaluations[1].ranking_factors["hard_gaps"]


def test_ogc_coverage_without_subset_readiness_is_unknown():
    entry = CatalogEntry(
        entry_id="fabric:dem", scope="fabric", name="dem.tif",
        category="raster", artifact_subtype="coverage",
        source_type="ogc_api_coverages", source_ref="source-a",
        stable_identity="revision-unknown",
    )
    candidate = entry_to_candidate(entry)

    assert candidate.role_class == "unknown"
    assert candidate.revision_known is True


def test_missing_revision_is_explicit_not_latest():
    entry = CatalogEntry(
        entry_id="fabric:parcels", scope="fabric", name="parcels",
        category="vector", source_type="wfs", source_ref="source-a",
    )
    candidate = entry_to_candidate(entry)

    assert candidate.version == ""
    assert candidate.revision_known is False


def test_existing_local_asset_ranks_before_remote_when_no_hard_gap():
    req = _req()
    local = CoverageCandidate(
        candidate_id="ref:local", channel="local",
        serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",),
    )
    remote = CoverageCandidate(
        candidate_id="fabric:remote", channel="data_fabric_catalog",
        serves_roles=("subject",), role_class="vector_features",
        declared_bbox=[104.0, 30.0, 105.0, 31.0],
        temporal_coverage=["2025-01-01", "2025-12-31"],
        fields=("name",), footprint_geometry=_square(103.9, 29.9, 105.1, 31.1),
    )

    matrix = evaluate_task_coverage(req, [remote, local])

    assert [e.candidate_id for e in matrix.roles[0].evaluations] == [
        "ref:local", "fabric:remote",
    ]
    assert matrix.roles[0].evaluations[0].ranking_factors["channel"] == "local"


def test_combined_coverage_uses_union_not_sum_for_overlapping_footprints():
    scope = TaskScope(bbox=[0.0, 0.0, 10.0, 10.0])
    west = CoverageCandidate(
        candidate_id="west", channel="local", serves_roles=("subject",),
        footprint_geometry=_square(0.0, 0.0, 6.0, 10.0),
    )
    east = CoverageCandidate(
        candidate_id="east", channel="local", serves_roles=("subject",),
        footprint_geometry=_square(4.0, 0.0, 9.0, 10.0),
    )

    ratio = combined_coverage_ratio(scope, [west, east])

    assert ratio == pytest.approx(0.9, abs=0.01)

    req = task_requirement(
        scope,
        [{"role": "subject", "consumption_methods": ["map_display"]}],
        provenance=[{"source": "overlap-union-test"}],
    )
    role = evaluate_task_coverage(req, [west, east]).roles[0]
    assert role.combined_coverage_ratio == pytest.approx(0.9, abs=0.01)
    assert "不表示计划会自动合并或已经获取" in role.combined_coverage_note


@pytest.mark.asyncio
async def test_discovery_uses_bounded_query_variants_and_dedups(monkeypatch):
    from app.services.data_catalog.catalog import CatalogResult, SourceStatus
    from app.services.task_data_supply import discovery

    entry = CatalogEntry(
        entry_id="fabric:schools", scope="fabric", name="成都学校",
        category="vector", source_type="wfs", source_ref="source-a",
        stable_identity="schools-v1",
    )
    calls: list[str] = []

    class FakeCatalog:
        async def search(self, *, session_id, filter_, limit, owner):
            calls.append(filter_.keyword)
            return CatalogResult(
                entries=[entry],
                total_matched=1,
                sources_queried=[SourceStatus(source="fabric", count=1)],
            )

    monkeypatch.setattr(discovery, "get_data_catalog", lambda: FakeCatalog())
    candidates, meta = await discovery.discover_task_candidates(
        session_id="session-wp03",
        task_scope=TaskScope(place="成都"),
        roles=("subject",),
        keyword="学校",
        limit=24,
    )

    assert len(candidates) == 1
    assert 1 <= len(calls) <= 3
    assert meta["queries_run"] == len(calls)
    assert meta["query_variants"] == calls
    assert meta["deduplicated_entries"] >= 1
