"""Independent synthetic oracle for map-comparison comparability (WP07).

The expected values below are hand-calculated from small literal rows.  These
tests deliberately do not call any GIS aggregation, reprojection, or dataset
loader: the module under test only compares caller-supplied evidence.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.map_comparison.comparability import (
    COMPARABILITY_REASON_CODES,
    METRIC_REASON_CODES,
    compute_metric_differences,
    evaluate_comparability,
)


def pane(**overrides):
    value = {
        "source_kind": "current",
        "family": "parcels",
        "frame": {
            "id": "2024",
            "start": "2024-01-01T00:00:00Z",
            "end": "2024-12-31T23:59:59Z",
            "tz": "UTC",
            "representation": "interval",
        },
        "data_refs": [{"ref_id": "parcels-ref", "content_revision": 7}],
        "classification_digest": "classification-v1",
        "review_only": False,
        "candidate_stale": False,
        "verified_status": "verified",
    }
    value.update(overrides)
    return value


def extents(*, bbox=(0, 0, 10, 10), crs="EPSG:4326"):
    return {
        "left": {"bbox": list(bbox), "crs": crs},
        "right": {"bbox": list(bbox), "crs": crs},
    }


def metric_row(
    key="population",
    *,
    value,
    metric="sum",
    unit="people",
    denominator="resident_population",
    time="2024-01-01T00:00:00Z/2024-12-31T23:59:59Z",
    extent=None,
    authoritative=True,
):
    return {
        "metric_key": key,
        "metric": metric,
        "value": value,
        "unit": unit,
        "denominator": denominator,
        "time": time,
        "extent": extent if extent is not None else {"bbox": [0, 0, 10, 10], "crs": "EPSG:4326"},
        "authoritative": authoritative,
    }


def only_metric_row(result):
    assert len(result["rows"]) == 1
    return result["rows"][0]


def test_identical_authoritative_evidence_is_comparable():
    result = evaluate_comparability(pane(), pane())
    assert result["schema_version"] == "map_comparison.comparability.v1"
    assert result["status"] == "comparable"
    assert result["numeric_comparable"] is True
    assert result["visual_comparable"] is True
    assert result["reasons"] == []


def test_optional_extent_is_not_required_for_core_evidence_match():
    result = evaluate_comparability(pane(), pane(), extent_evidence=None)
    assert result["status"] == "comparable"
    assert result["evidence"]["extent"] is None


def test_identical_extent_evidence_is_comparable():
    result = evaluate_comparability(pane(), pane(), extent_evidence=extents())
    assert result["status"] == "comparable"
    assert result["evidence"]["extent"]["relationship"] == "same"


def test_result_is_deterministic_and_has_no_ranking():
    left = pane(data_refs=[{"ref_id": "b", "content_revision": 2}, {"ref_id": "a", "content_revision": 1}])
    right = pane(data_refs=[{"ref_id": "a", "content_revision": 1}, {"ref_id": "b", "content_revision": 2}])
    first = evaluate_comparability(left, right, extent_evidence=extents())
    second = evaluate_comparability(left, right, extent_evidence=extents())
    assert first == second
    assert "ranking" not in first


def test_different_content_revision_is_not_comparable():
    result = evaluate_comparability(pane(), pane(data_refs=[{"ref_id": "parcels-ref", "content_revision": 8}]))
    assert result["status"] == "not_comparable"
    assert "data_revision_mismatch" in result["reasons"]


def test_different_ref_identity_is_not_comparable():
    result = evaluate_comparability(pane(), pane(data_refs=[{"ref_id": "other-ref", "content_revision": 7}]))
    assert result["status"] == "not_comparable"
    assert "data_revision_mismatch" in result["reasons"]


def test_missing_revision_is_unknown_never_assumed_equal():
    result = evaluate_comparability(pane(), pane(data_refs=[{"ref_id": "parcels-ref"}]))
    assert result["status"] == "unknown"
    assert "unknown_data_revision" in result["reasons"]
    assert result["numeric_comparable"] is False


def test_empty_data_refs_are_unknown():
    result = evaluate_comparability(pane(data_refs=[]), pane(data_refs=[]))
    assert result["status"] == "unknown"
    assert "unknown_data_refs" in result["reasons"]


def test_too_many_refs_are_bounded_and_unknown():
    refs = [{"ref_id": f"ref-{index}", "content_revision": 1} for index in range(9)]
    result = evaluate_comparability(pane(data_refs=refs), pane(data_refs=refs))
    assert result["status"] == "unknown"
    assert "evidence_too_large" in result["reasons"]
    assert len(result["evidence"]["left"]["data_refs"]) <= 8


def test_explicit_ref_truncation_is_unknown_even_when_rows_fit_budget():
    evidence = pane()
    evidence["data_refs_truncated"] = True
    result = evaluate_comparability(evidence, pane(), extent_evidence=extents())
    assert result["status"] == "unknown"
    assert "evidence_too_large" in result["reasons"]


def test_duplicate_ref_rows_are_rejected_as_ambiguous():
    refs = [{"ref_id": "parcels-ref", "content_revision": 7}] * 2
    result = evaluate_comparability(pane(data_refs=refs), pane(data_refs=refs))
    assert result["status"] == "unknown"
    assert "invalid_data_refs" in result["reasons"]


def test_different_frame_id_is_visual_only():
    right = pane()
    right["frame"]["id"] = "2025"
    result = evaluate_comparability(pane(), right)
    assert result["status"] == "visual_only"
    assert "time_mismatch" in result["reasons"]


def test_different_frame_interval_is_visual_only():
    right = pane()
    right["frame"]["start"] = "2024-02-01T00:00:00Z"
    result = evaluate_comparability(pane(), right)
    assert result["status"] == "visual_only"
    assert "time_mismatch" in result["reasons"]


def test_different_timezone_is_not_normalized():
    right = pane()
    right["frame"]["tz"] = "Asia/Shanghai"
    result = evaluate_comparability(pane(), right)
    assert result["status"] == "visual_only"
    assert "time_mismatch" in result["reasons"]


def test_missing_frame_evidence_is_unknown():
    result = evaluate_comparability(pane(frame=None), pane(frame=None))
    assert result["status"] == "unknown"
    assert "unknown_frame" in result["reasons"]


def test_explicit_non_temporal_panes_can_be_comparable():
    left = pane(frame=None, temporal_applied=False)
    right = pane(frame=None, temporal_applied=False)
    assert evaluate_comparability(left, right)["status"] == "comparable"


def test_temporal_and_non_temporal_panes_are_visual_only():
    result = evaluate_comparability(pane(), pane(frame=None, temporal_applied=False))
    assert result["status"] == "visual_only"
    assert "time_mismatch" in result["reasons"]


def test_different_classification_is_visual_only():
    result = evaluate_comparability(pane(), pane(classification_digest="classification-v2"))
    assert result["status"] == "visual_only"
    assert "classification_mismatch" in result["reasons"]


def test_missing_classification_is_unknown():
    result = evaluate_comparability(pane(classification_digest=None), pane(classification_digest=None))
    assert result["status"] == "unknown"
    assert "unknown_classification" in result["reasons"]


def test_explicit_absent_classification_can_be_comparable():
    left = pane(classification_digest=None, classification_applicable=False)
    right = pane(classification_digest=None, classification_applicable=False)
    assert evaluate_comparability(left, right)["status"] == "comparable"


def test_same_color_does_not_make_different_data_comparable():
    result = evaluate_comparability(
        pane(classification_digest="same-color"),
        pane(
            classification_digest="same-color",
            data_refs=[{"ref_id": "parcels-ref", "content_revision": 99}],
        ),
    )
    assert result["status"] == "not_comparable"
    assert "data_revision_mismatch" in result["reasons"]


def test_different_family_is_visual_only():
    result = evaluate_comparability(pane(family="parcels"), pane(family="roads"))
    assert result["status"] == "visual_only"
    assert "family_mismatch" in result["reasons"]


def test_unknown_source_kind_is_unknown():
    result = evaluate_comparability(pane(source_kind="success"), pane(source_kind="success"))
    assert result["status"] == "unknown"
    assert "unknown_source_kind" in result["reasons"]


def test_nested_frontend_source_kind_is_accepted():
    left = pane()
    left.pop("source_kind")
    left["source"] = {"kind": "current"}
    right = deepcopy(left)
    assert evaluate_comparability(left, right)["status"] == "comparable"


def test_stale_candidate_is_visual_only():
    left = pane(source_kind="candidate", review_only=True, candidate_stale=True)
    right = pane(source_kind="candidate", review_only=True, candidate_stale=True)
    result = evaluate_comparability(left, right)
    assert result["status"] == "visual_only"
    assert "candidate_stale" in result["reasons"]


def test_candidate_with_unknown_staleness_is_unknown():
    left = pane(source_kind="candidate", review_only=True)
    left.pop("candidate_stale")
    right = deepcopy(left)
    result = evaluate_comparability(left, right)
    assert result["status"] == "unknown"
    assert "unknown_candidate_staleness" in result["reasons"]


def test_forged_success_verification_cannot_be_comparable():
    result = evaluate_comparability(pane(verified_status="success"), pane(verified_status="success"))
    assert result["status"] == "unknown"
    assert "unknown_verification" in result["reasons"]
    assert result["numeric_comparable"] is False


def test_unverified_status_cannot_be_comparable():
    result = evaluate_comparability(pane(verified_status="unverified"), pane(verified_status="unverified"))
    assert result["status"] == "unknown"
    assert "unknown_verification" in result["reasons"]


def test_unavailable_verification_is_unknown():
    result = evaluate_comparability(pane(verified_status="unavailable"), pane(verified_status="unavailable"))
    assert result["status"] == "unknown"
    assert "verification_unavailable" in result["reasons"]


def test_review_only_does_not_change_numeric_comparability():
    result = evaluate_comparability(pane(review_only=True), pane(review_only=True))
    assert result["status"] == "comparable"
    assert result["evidence"]["left"]["review_only"] is True


def test_different_range_is_visual_only_without_resampling():
    evidence = extents()
    evidence["right"]["bbox"] = [0, 0, 20, 20]
    result = evaluate_comparability(pane(), pane(), extent_evidence=evidence)
    assert result["status"] == "visual_only"
    assert "range_mismatch" in result["reasons"]


def test_different_crs_is_not_comparable_and_never_reprojected():
    evidence = extents()
    evidence["right"]["crs"] = "EPSG:3857"
    result = evaluate_comparability(pane(), pane(), extent_evidence=evidence)
    assert result["status"] == "not_comparable"
    assert "crs_mismatch" in result["reasons"]


def test_missing_extent_crs_is_unknown():
    evidence = extents()
    evidence["right"].pop("crs")
    result = evaluate_comparability(pane(), pane(), extent_evidence=evidence)
    assert result["status"] == "unknown"
    assert "unknown_extent_crs" in result["reasons"]


def test_malformed_extent_is_unknown():
    evidence = extents(bbox=(0, 0, 10))
    result = evaluate_comparability(pane(), pane(), extent_evidence=evidence)
    assert result["status"] == "unknown"
    assert "invalid_extent" in result["reasons"]


def test_different_units_are_not_comparable():
    result = evaluate_comparability(pane(unit="people"), pane(unit="households"))
    assert result["status"] == "not_comparable"
    assert "unit_mismatch" in result["reasons"]


def test_different_denominators_are_not_comparable():
    result = evaluate_comparability(
        pane(denominator="resident_population"),
        pane(denominator="land_area"),
    )
    assert result["status"] == "not_comparable"
    assert "denominator_mismatch" in result["reasons"]


def test_one_sided_measurement_evidence_is_unknown():
    result = evaluate_comparability(pane(unit="people"), pane())
    assert result["status"] == "unknown"
    assert "unknown_unit" in result["reasons"]


def test_reason_codes_are_closed_and_bounded():
    result = evaluate_comparability(
        pane(
            source_kind="success",
            family="roads",
            frame=None,
            data_refs=[],
            classification_digest=None,
            verified_status="success",
            unit="people",
            denominator="one",
        ),
        pane(
            source_kind="checkpoint",
            family="water",
            frame=None,
            data_refs=[],
            classification_digest="other",
            verified_status="unverified",
            unit="households",
            denominator="two",
        ),
        extent_evidence={"left": {"bbox": [0, 0, 1, 1], "crs": "EPSG:4326"}, "right": {"bbox": [0, 0, 2, 2], "crs": "EPSG:3857"}},
    )
    assert set(result["reasons"]) <= COMPARABILITY_REASON_CODES
    assert len(result["reasons"]) <= 8


def test_count_difference_is_right_minus_left_hand_calculated():
    result = compute_metric_differences(
        [metric_row("parcels", value=12, metric="count", unit="features", denominator="all_features")],
        [metric_row("parcels", value=17, metric="count", unit="features", denominator="all_features")],
        metric="count",
    )
    row = only_metric_row(result)
    assert result["direction"] == "right_minus_left"
    assert (row["left"], row["right"], row["delta"]) == (12, 17, 5)
    assert row["status"] == "comparable"


def test_sum_difference_is_right_minus_left_hand_calculated():
    result = compute_metric_differences(
        [metric_row(value=100.5)],
        [metric_row(value=73.25)],
        metric="sum",
    )
    row = only_metric_row(result)
    assert (row["left"], row["right"], row["delta"]) == (100.5, 73.25, -27.25)


def test_identical_metric_rows_have_zero_delta_not_none():
    result = compute_metric_differences([metric_row(value=42)], [metric_row(value=42)], metric="sum")
    row = only_metric_row(result)
    assert row["delta"] == 0
    assert row["status"] == "comparable"


def test_missing_right_metric_is_none_never_zero():
    result = compute_metric_differences([metric_row(value=8)], None, metric="sum")
    row = only_metric_row(result)
    assert row["left"] == 8
    assert row["right"] is None
    assert row["delta"] is None
    assert row["status"] == "unknown"
    assert "right_metric_missing" in row["reasons"]


def test_missing_left_metric_is_none_never_zero():
    result = compute_metric_differences(None, [metric_row(value=8)], metric="sum")
    row = only_metric_row(result)
    assert row["left"] is None
    assert row["right"] == 8
    assert row["delta"] is None
    assert "left_metric_missing" in row["reasons"]


def test_missing_row_among_multiple_metrics_stays_none():
    result = compute_metric_differences(
        [metric_row("a", value=2), metric_row("b", value=4)],
        [metric_row("a", value=5)],
        metric="sum",
    )
    rows = {row["metric_key"]: row for row in result["rows"]}
    assert rows["a"]["delta"] == 3
    assert rows["b"]["delta"] is None
    assert rows["b"]["status"] == "unknown"


def test_metric_unit_mismatch_is_rejected():
    result = compute_metric_differences(
        [metric_row(value=10, unit="people")],
        [metric_row(value=12, unit="households")],
        metric="sum",
    )
    row = only_metric_row(result)
    assert row["status"] == "not_comparable"
    assert row["delta"] is None
    assert "unit_mismatch" in row["reasons"]


def test_metric_denominator_mismatch_is_rejected():
    result = compute_metric_differences(
        [metric_row(value=10, denominator="resident_population")],
        [metric_row(value=12, denominator="land_area")],
        metric="sum",
    )
    row = only_metric_row(result)
    assert row["status"] == "not_comparable"
    assert row["delta"] is None
    assert "denominator_mismatch" in row["reasons"]


def test_metric_time_mismatch_is_rejected():
    result = compute_metric_differences(
        [metric_row(value=10, time="2024")],
        [metric_row(value=12, time="2025")],
        metric="sum",
    )
    row = only_metric_row(result)
    assert row["status"] == "not_comparable"
    assert row["delta"] is None
    assert "time_mismatch" in row["reasons"]


def test_metric_extent_mismatch_is_rejected():
    result = compute_metric_differences(
        [metric_row(value=10, extent={"bbox": [0, 0, 10, 10], "crs": "EPSG:4326"})],
        [metric_row(value=12, extent={"bbox": [0, 0, 20, 20], "crs": "EPSG:4326"})],
        metric="sum",
    )
    row = only_metric_row(result)
    assert row["status"] == "not_comparable"
    assert row["delta"] is None
    assert "range_mismatch" in row["reasons"]


def test_non_authoritative_metric_row_is_unknown():
    result = compute_metric_differences(
        [metric_row(value=10, authoritative=False)],
        [metric_row(value=12, authoritative=False)],
        metric="sum",
    )
    row = only_metric_row(result)
    assert row["status"] == "unknown"
    assert row["delta"] is None
    assert "metric_not_authoritative" in row["reasons"]


def test_boolean_count_is_rejected_not_treated_as_one():
    result = compute_metric_differences(
        [metric_row(value=True, metric="count", unit="features", denominator="all_features")],
        [metric_row(value=2, metric="count", unit="features", denominator="all_features")],
        metric="count",
    )
    row = only_metric_row(result)
    assert row["status"] == "unknown"
    assert row["delta"] is None
    assert "invalid_metric_value" in row["reasons"]


def test_non_finite_sum_is_rejected():
    result = compute_metric_differences([metric_row(value=float("nan"))], [metric_row(value=2)], metric="sum")
    row = only_metric_row(result)
    assert row["status"] == "unknown"
    assert row["delta"] is None
    assert "invalid_metric_value" in row["reasons"]


def test_duplicate_metric_key_is_rejected():
    result = compute_metric_differences(
        [metric_row("a", value=1), metric_row("a", value=2)],
        [metric_row("a", value=3)],
        metric="sum",
    )
    assert result["status"] == "unknown"
    assert result["rows"] == []
    assert "duplicate_metric_key" in result["reasons"]


def test_metric_rows_are_sorted_deterministically():
    result = compute_metric_differences(
        [metric_row("z", value=1), metric_row("a", value=2)],
        [metric_row("a", value=5), metric_row("z", value=4)],
        metric="sum",
    )
    assert [row["metric_key"] for row in result["rows"]] == ["a", "z"]
    assert [row["delta"] for row in result["rows"]] == [3, 3]


def test_empty_metric_inputs_are_unknown_not_zero():
    result = compute_metric_differences([], [], metric="sum")
    assert result["status"] == "unknown"
    assert result["rows"] == []
    assert "no_metric_rows" in result["reasons"]


def test_metric_kind_mismatch_is_rejected():
    result = compute_metric_differences([metric_row(value=1, metric="count")], [metric_row(value=2, metric="count")], metric="sum")
    row = only_metric_row(result)
    assert row["status"] == "unknown"
    assert row["delta"] is None
    assert "metric_kind_mismatch" in row["reasons"]


def test_metric_reason_codes_are_closed():
    result = compute_metric_differences([metric_row(value=1)], [metric_row(value=2, unit="other")], metric="sum")
    assert set(result["reasons"]) <= METRIC_REASON_CODES
    assert set(result["rows"][0]["reasons"]) <= METRIC_REASON_CODES


def test_metric_limit_is_bounded():
    left = [metric_row(f"m-{index:03d}", value=index) for index in range(257)]
    right = [metric_row(f"m-{index:03d}", value=index + 1) for index in range(257)]
    result = compute_metric_differences(left, right, metric="sum")
    assert result["status"] == "unknown"
    assert result["rows"] == []
    assert "evidence_too_large" in result["reasons"]


@pytest.mark.parametrize("bad_value", ["12", None, float("inf")])
def test_invalid_metric_values_never_become_zero(bad_value):
    result = compute_metric_differences([metric_row(value=bad_value)], [metric_row(value=2)], metric="sum")
    row = only_metric_row(result)
    assert row["delta"] is None
    assert "invalid_metric_value" in row["reasons"]


def test_large_integer_sum_does_not_overflow_float_finite_check():
    left_value = 10**400
    result = compute_metric_differences(
        [metric_row(value=left_value)],
        [metric_row(value=left_value + 2)],
        metric="sum",
    )
    assert only_metric_row(result)["delta"] == 2


def test_all_metric_evidence_mismatches_are_disclosed():
    result = compute_metric_differences(
        [metric_row(value=10, unit="people", denominator="residents", time="2024")],
        [metric_row(value=12, unit="households", denominator="land", time="2025")],
        metric="sum",
    )
    row = only_metric_row(result)
    assert row["status"] == "not_comparable"
    assert row["delta"] is None
    assert {"unit_mismatch", "denominator_mismatch", "time_mismatch"} <= set(row["reasons"])


def test_large_integer_extent_does_not_overflow_finite_check():
    evidence = extents(bbox=(0, 0, 10**400, 10**400))
    assert evaluate_comparability(pane(), pane(), extent_evidence=evidence)["status"] == "comparable"
