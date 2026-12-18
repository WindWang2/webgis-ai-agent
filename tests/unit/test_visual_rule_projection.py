"""WP3 projection and normalization tests for rule-based visual evidence."""

import json

import pytest

from app.lib.cartography.verdict_summary import render_verdict_for_llm
from app.lib.harness.cartography_feedback import build_unified_feedback
from app.lib.harness.evidence import CartographicReviewEvidence
from app.services.runtime_validator import compute_eval_scores


def _evidence_with_visual(summary):
    evidence = CartographicReviewEvidence(session_id="s-rule", desired_status="pass")
    evidence.visual_evidence.append(summary)
    return evidence


def _rule_summary(*, status="evaluated", error_count=0, reason=""):
    return {
        "source": "rule_visual_judge",
        "status": status,
        "reason": reason,
        "error_count": error_count,
        "warning_count": 0,
        "critiques": [
            {
                "dimension": "deterministic_visual_rule",
                "severity": "error",
                "suggestion": "Data product lacks an enabled legend.",
                "rule_check": "legend_presence",
            }
        ] * error_count,
        "rule_checks": [],
    }


def test_rule_visual_evidence_passes_visual_axis():
    evidence = _evidence_with_visual(_rule_summary())
    feedback = build_unified_feedback(evidence, None)
    assert feedback.visual.status == "pass"
    assert feedback.visual.score == 1.0
    assert feedback.visual.evaluated is True
    assert feedback.visual.source == "rule_visual_judge"
    assert feedback.visual.reason == "rule_visual_judge_concurred"


def test_rule_visual_errors_fail_visual_axis_with_rule_reason():
    evidence = _evidence_with_visual(_rule_summary(error_count=1))
    feedback = build_unified_feedback(evidence, None)
    assert feedback.visual.status == "fail"
    assert feedback.visual.score is not None and feedback.visual.score < 1.0
    assert feedback.visual.source == "rule_visual_judge"
    assert feedback.visual.reason == "rule_visual_error_critique"
    assert feedback.visual.findings[0]["rule_check"] == "legend_presence"


def test_model_visual_evidence_remains_primary_when_both_evaluated():
    evidence = CartographicReviewEvidence(session_id="s-both", desired_status="pass")
    evidence.visual_evidence.extend([
        _rule_summary(error_count=1),
        {
            "source": "visual_judge",
            "status": "evaluated",
            "error_count": 0,
            "warning_count": 0,
            "critiques": [],
        },
    ])
    feedback = build_unified_feedback(evidence, None)
    assert feedback.visual.status == "pass"
    assert feedback.visual.source == "visual_judge"
    assert feedback.visual.reason == "visual_judge_concurred"


def test_absent_visual_evidence_remains_fail_closed_not_evaluated():
    evidence = CartographicReviewEvidence(session_id="s-empty", desired_status="pass")
    feedback = build_unified_feedback(evidence, None)
    assert feedback.visual.status == "not_evaluated"
    assert feedback.visual.evaluated is False
    assert feedback.visual.reason == "no_visual_judgement"
    assert feedback.visual.score is None


def test_not_evaluated_rule_evidence_does_not_pass_visual_axis():
    evidence = _evidence_with_visual(_rule_summary(
        status="not_evaluated", reason="missing_visual_rule_evidence",
    ))
    feedback = build_unified_feedback(evidence, None)
    assert feedback.visual.status == "not_evaluated"
    assert feedback.visual.evaluated is False
    assert feedback.visual.source == "rule_visual_judge"
    assert feedback.visual.reason == "missing_visual_rule_evidence"


def test_verdict_projection_discloses_rule_visual_source():
    review = {
        "session_id": "s-rule",
        "cartography": {
            "status": "failed_repairable",
            "termination_reason": "desired_quality_failed",
            "mapspec_fingerprint": "fp",
            "checks": [],
            "visual_evidence": [_rule_summary(error_count=1)],
        },
        "gate": {},
        "overall_passed": False,
    }
    body = json.loads(render_verdict_for_llm(review).splitlines()[1])
    assert body["visual"]["source"] == "rule_visual_judge"
    assert body["visual"]["error_count"] == 1


def _score_mapspec(*, components=True):
    spec = {
        "sources": {"s1": {"type": "geojson"}},
        "layers": [
            {"id": "base", "type": "background", "role": "reference"},
            {"id": "l1", "type": "circle"},
        ],
    }
    if components:
        spec["layout"] = {"components": [
            {"id": "legend", "type": "legend", "enabled": True},
            {"id": "scale", "type": "scale_bar", "enabled": True},
            {"id": "north", "type": "north_arrow", "enabled": True},
        ]}
    return spec


def _score_report(**overrides):
    report = {
        "mapLoaded": True,
        "mapIdle": True,
        "pageErrors": [],
        "consoleErrors": [],
        "failedRequests": [],
        "fatalError": None,
        "_evidenceComplete": True,
        "canvas": {
            "luminanceStdDev": 12.0,
            "dominantRatio": 0.5,
            "transparentRatio": 0.1,
            "blank": False,
        },
        "controls": {"overflow": [], "collisions": []},
        "labels": [{"id": "city", "bbox": [0.1, 0.1, 0.2, 0.15]}],
    }
    report.update(overrides)
    return report


def test_normalization_cap_lifts_only_after_rule_slice_evaluated():
    scores = compute_eval_scores(_score_report(), _score_mapspec())
    assert scores["visual_slice_evaluated"] is True
    assert scores["normalization_cap_lifted"] is True
    assert scores["cartographic_quality_status"] == "rule_visual_judge"
    assert scores["cartographic_quality_evidence_class"] == "deterministic"
    assert scores["cartographic_quality_score"] == 20.0
    assert scores["total_score"] == 100.0
    assert scores["total_score_max"] == 100.0


def test_normalization_cap_reports_failed_rule_score_honestly():
    spec = _score_mapspec()
    spec["layout"]["components"] = [
        {"id": "scale", "type": "scale_bar", "enabled": True},
        {"id": "north", "type": "north_arrow", "enabled": True},
    ]
    scores = compute_eval_scores(_score_report(), spec)
    assert scores["visual_slice_evaluated"] is True
    assert scores["normalization_cap_lifted"] is True
    assert scores["cartographic_quality_score"] == 16.0
    assert scores["total_score"] == 96.0
    assert scores["visual_rule_evaluation"]["failed_checks"] == ["legend_presence"]


def test_missing_visual_rule_evidence_keeps_80_percent_cap():
    scores = compute_eval_scores({}, _score_mapspec())
    assert scores["visual_slice_evaluated"] is False
    assert scores["normalization_cap_lifted"] is False
    assert scores["cartographic_quality_status"] == "not_evaluated"
    assert scores["cartographic_quality_score"] == 0.0
    assert scores["total_score"] == scores["total_score_80_max"]
    assert scores["total_score_max"] == 80.0
    assert "labels_or_controls" in scores["visual_rule_evaluation"]["missing"]


def test_heuristic_canvas_metrics_do_not_lift_cap_without_rule_evidence():
    report = {
        "canvas": {"luminanceStdDev": 25.0, "dominantRatio": 0.5, "transparentRatio": 0.1},
    }
    scores = compute_eval_scores(report, {"sources": {"s": {}}, "layers": [{"id": "l"}]})
    assert scores["visual_slice_evaluated"] is False
    assert scores["normalization_cap_lifted"] is False
    assert scores["total_score_max"] == 80.0


@pytest.mark.asyncio
async def test_harness_evaluate_attaches_rule_visual_evidence_and_projects_axis():
    from app.lib.cartography.quality_loop import cartographic_fingerprint
    from app.lib.harness.pi_agent_harness import PiAgentHarness

    mapspec = _score_mapspec()
    mapspec["sources"] = {
        "s1": {
            "type": "geojson",
            "inlineData": {"type": "FeatureCollection", "features": []},
            "profile": {
                "featureCount": 1,
                "geometryTypes": ["Point"],
                "bbox": [100.0, 20.0, 101.0, 21.0],
                "crs": "EPSG:4326",
                "crs_status": "explicit",
                "fields": {},
            },
        }
    }
    mapspec["layers"][1]["source"] = "s1"
    fingerprint = cartographic_fingerprint(mapspec)

    async def reader(sid):
        return {
            "session_id": sid,
            "mapspec": mapspec,
            "map_state": {
                "_cartographic_observation": {
                    "source": "frontend_runtime",
                    "session_id": sid,
                    "sequence": 2,
                    "mapspec_fingerprint": fingerprint,
                    "style_loaded": True,
                    "reconcile_error": None,
                    "layers": [{"id": "l1", "visible": True, "style_converged": True}],
                }
            },
        }

    harness = PiAgentHarness(session_id="s-rule-eval", cartography_state_reader=reader)
    harness.record_tool_call("mut", "webgis_layer_upsert", {"layer": {"id": "l1"}})
    harness.record_tool_result("mut", "webgis_layer_upsert", {
        "status": "ok",
        "mapspec_fingerprint": fingerprint,
        "runtime_observation_seq": 1,
        "is_compiled": True,
    })
    harness.record_tool_call("rv", "webgis_runtime_validate", {})
    harness.record_tool_result("rv", "webgis_runtime_validate", {
        "status": "ok",
        "mapspec_fingerprint": fingerprint,
        "report": _score_report(),
    })

    result = await harness.evaluate_with_evidence()
    visual_rows = result["cartography"]["visual_evidence"]
    rule_row = next(row for row in visual_rows if row.get("source") == "rule_visual_judge")
    assert rule_row["status"] == "evaluated"
    assert {c["check_id"] for c in rule_row["rule_checks"]} == {
        "legend_presence",
        "scale_north_presence",
        "labels_within_frame",
        "text_contrast",
        "layer_reference_coverage",
    }
    assert result["cartography"]["feedback"]["axes"]["visual"]["source"] == "rule_visual_judge"
    assert result["cartography"]["feedback"]["axes"]["visual"]["status"] == "pass"


async def _eval_score_harness(session_id, *, report=None, eval_scores=None):
    from app.lib.cartography.quality_loop import cartographic_fingerprint
    from app.lib.harness.pi_agent_harness import PiAgentHarness

    mapspec = _score_mapspec()
    mapspec["sources"] = {
        "s1": {
            "type": "geojson",
            "inlineData": {"type": "FeatureCollection", "features": []},
            "profile": {
                "featureCount": 1,
                "geometryTypes": ["Point"],
                "bbox": [100.0, 20.0, 101.0, 21.0],
                "crs": "EPSG:4326",
                "crs_status": "explicit",
                "fields": {},
            },
        }
    }
    mapspec["layers"][1]["source"] = "s1"
    fingerprint = cartographic_fingerprint(mapspec)

    async def reader(sid):
        return {
            "session_id": sid,
            "mapspec": mapspec,
            "map_state": {
                "_cartographic_observation": {
                    "source": "frontend_runtime",
                    "session_id": sid,
                    "sequence": 2,
                    "mapspec_fingerprint": fingerprint,
                    "style_loaded": True,
                    "reconcile_error": None,
                    "layers": [{"id": "l1", "visible": True, "style_converged": True}],
                }
            },
        }

    harness = PiAgentHarness(session_id=session_id, cartography_state_reader=reader)
    harness.record_tool_call("mut", "webgis_layer_upsert", {"layer": {"id": "l1"}})
    harness.record_tool_result("mut", "webgis_layer_upsert", {
        "status": "ok", "mapspec_fingerprint": fingerprint,
        "runtime_observation_seq": 1, "is_compiled": True,
    })
    if report is not None or eval_scores is not None:
        harness.record_tool_call("rv", "webgis_runtime_validate", {})
        harness.record_tool_result("rv", "webgis_runtime_validate", {
            "status": "ok", "mapspec_fingerprint": fingerprint,
            "eval_scores": eval_scores or {},
            "report": report or {},
        })
    return harness


@pytest.mark.asyncio
async def test_cartography_evidence_persists_runtime_eval_score_cap_status():
    report = _score_report(
        legend={"present": True},
        visualOrder=[{"layerId": "l1"}],
        labels=[{"text": "学校", "x": 1, "y": 1, "width": 20, "height": 10,
                 "color": "#111111", "backgroundColor": "#ffffff"}],
    )
    harness = await _eval_score_harness(
        "s-rule-eval-scores",
        report=report,
        eval_scores={
            "total_score": 92.0,
            "total_score_max": 100.0,
            "visual_slice_evaluated": True,
            "normalization_cap_lifted": True,
        },
    )
    result = await harness.evaluate_with_evidence()
    scores = result["cartography"]["runtime_eval_scores"]
    assert scores["normalization_cap_lifted"] is True
    assert scores["total_score_max"] == 100.0


@pytest.mark.asyncio
async def test_cartography_runtime_eval_scores_absent_without_current_report():
    harness = await _eval_score_harness("s-rule-eval-scores-missing")
    result = await harness.evaluate_with_evidence()
    assert result["cartography"]["runtime_eval_scores"] == {}


@pytest.mark.asyncio
async def test_runtime_validate_scan_skips_stale_latest_report_for_matching_generation():
    eval_scores = {
        "total_score": 92.0,
        "total_score_max": 100.0,
        "visual_slice_evaluated": True,
        "normalization_cap_lifted": True,
    }
    harness = await _eval_score_harness(
        "s-rule-eval-scan-stale",
        report=_score_report(),
        eval_scores=eval_scores,
    )
    harness.record_tool_call("rv-stale", "webgis_runtime_validate", {})
    harness.record_tool_result("rv-stale", "webgis_runtime_validate", {
        "status": "ok",
        "mapspec_fingerprint": "fp-other-generation",
        "eval_scores": {"total_score": 1.0},
        "report": {},
    })
    result = await harness.evaluate_with_evidence()
    assert result["cartography"]["runtime_eval_scores"]["total_score"] == 92.0
    assert result["cartography"]["runtime_eval_scores"]["normalization_cap_lifted"] is True
