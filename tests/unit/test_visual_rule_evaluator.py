"""Rule-based visual evaluator tests (ADR-0350 WP2).

Each visual rule is pinned in all three honest states: pass / fail /
not_evaluated. The evaluator is deterministic and never depends on an external
model.
"""

from app.lib.harness.visual_evaluator.rules import (
    RULE_VISUAL_SOURCE,
    attach_rule_visual_evaluation,
    evaluate_visual_rules,
)


def _mapspec(*, components=None, layers=None):
    return {
        "sources": {"s1": {"type": "geojson"}},
        "layers": layers if layers is not None else [
            {"id": "base", "type": "background", "role": "reference"},
            {"id": "cities", "type": "circle"},
        ],
        "layout": {"components": components if components is not None else [
            {"id": "legend", "type": "legend", "enabled": True},
            {"id": "scale", "type": "scale_bar", "enabled": True},
            {"id": "north", "type": "north_arrow", "enabled": True},
        ]},
    }


def _report(*, canvas=None, controls=None, labels=None):
    return {
        "mapLoaded": True,
        "mapIdle": True,
        "canvas": canvas if canvas is not None else {
            "luminanceStdDev": 12.0,
            "dominantRatio": 0.5,
            "transparentRatio": 0.1,
            "blank": False,
        },
        "controls": controls if controls is not None else {
            "overflow": [],
            "collisions": [],
        },
        "labels": labels if labels is not None else [
            {"id": "city", "bbox": [0.1, 0.1, 0.2, 0.15]},
        ],
    }


def _product(**overrides):
    product = {
        "mapspec": _mapspec(),
        "runtime_report": _report(),
        "mapspec_fingerprint": "fp-test",
    }
    product.update(overrides)
    return product


def _check(evaluation, check_id):
    return next(c for c in evaluation.checks if c.check_id == check_id)


def test_legend_presence_passes_when_enabled_legend_is_present():
    evaluation = evaluate_visual_rules(_product())
    check = _check(evaluation, "legend_presence")
    assert check.status == "pass"
    assert check.metric["legend_count"] == 1


def test_legend_presence_fails_when_data_layers_have_no_enabled_legend():
    evaluation = evaluate_visual_rules(_product(mapspec=_mapspec(components=[])))
    check = _check(evaluation, "legend_presence")
    assert check.status == "fail"
    assert check.metric["legend_count"] == 0


def test_legend_presence_is_not_evaluated_without_mapspec():
    evaluation = evaluate_visual_rules(_product(mapspec=None))
    check = _check(evaluation, "legend_presence")
    assert check.status == "not_evaluated"
    assert "mapspec" in check.missing


def test_scale_north_presence_passes_when_both_enabled():
    evaluation = evaluate_visual_rules(_product())
    check = _check(evaluation, "scale_north_presence")
    assert check.status == "pass"
    assert check.metric["scale_bar_present"] is True
    assert check.metric["north_arrow_present"] is True


def test_scale_north_presence_fails_when_one_is_missing_or_disabled():
    components = [
        {"id": "scale", "type": "scale_bar", "enabled": True},
        {"id": "north", "type": "north_arrow", "enabled": False},
    ]
    evaluation = evaluate_visual_rules(_product(mapspec=_mapspec(components=components)))
    check = _check(evaluation, "scale_north_presence")
    assert check.status == "fail"
    assert check.metric["scale_bar_present"] is True
    assert check.metric["north_arrow_present"] is False


def test_scale_north_presence_is_not_evaluated_without_component_evidence():
    mapspec = _mapspec()
    mapspec.pop("layout")
    evaluation = evaluate_visual_rules(_product(mapspec=mapspec))
    check = _check(evaluation, "scale_north_presence")
    assert check.status == "not_evaluated"
    assert "components" in check.missing


def test_labels_within_frame_passes_when_all_label_boxes_are_inside():
    evaluation = evaluate_visual_rules(_product())
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "pass"
    assert check.metric["out_of_frame_count"] == 0


def test_labels_within_frame_fails_when_a_label_crosses_the_frame():
    report = _report(labels=[{"id": "edge", "bbox": [0.9, 0.2, 1.1, 0.3]}])
    evaluation = evaluate_visual_rules(_product(runtime_report=report))
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "fail"
    assert check.metric["out_of_frame_count"] == 1


def test_labels_within_frame_falls_back_to_control_overflow_and_fails():
    report = _report(labels=None)
    report.pop("labels")
    report["controls"] = {"overflow": ["scale outside viewport"], "collisions": []}
    evaluation = evaluate_visual_rules(_product(runtime_report=report))
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "fail"
    assert check.metric["overflow_control_count"] == 1


def test_labels_within_frame_is_not_evaluated_without_label_or_control_evidence():
    evaluation = evaluate_visual_rules(_product(runtime_report={}))
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "not_evaluated"
    assert "labels_or_controls" in check.missing


def test_labels_within_frame_mixed_malformed_rows_never_pass():
    report = _report(labels=[
        {"id": "valid", "bbox": [0.1, 0.1, 0.2, 0.15]},
        "malformed-row",
    ])
    evaluation = evaluate_visual_rules(_product(runtime_report=report))
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "not_evaluated"
    assert check.metric["invalid_bbox_count"] == 1


def test_labels_within_frame_collision_only_evidence_is_not_overflow_proof():
    report = _report(labels=None)
    report.pop("labels")
    report["controls"] = {"collisions": []}
    evaluation = evaluate_visual_rules(_product(runtime_report=report))
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "not_evaluated"
    assert "labels_or_controls" in check.missing


def test_text_contrast_passes_explicit_wcag_samples_at_threshold():
    samples = [{
        "id": "title",
        "foreground": [0, 0, 0],
        "background": [255, 255, 255],
    }]
    evaluation = evaluate_visual_rules(_product(text_samples=samples))
    check = _check(evaluation, "text_contrast")
    assert check.status == "pass"
    assert check.metric["min_contrast_ratio"] >= 4.5
    assert check.metric["metric_kind"] == "wcag_contrast_ratio"


def test_text_contrast_fails_explicit_low_contrast_samples():
    samples = [{
        "id": "label",
        "foreground": [120, 120, 120],
        "background": [128, 128, 128],
    }]
    evaluation = evaluate_visual_rules(_product(text_samples=samples))
    check = _check(evaluation, "text_contrast")
    assert check.status == "fail"
    assert check.metric["min_contrast_ratio"] < 4.5


def test_text_contrast_mixed_malformed_samples_never_pass():
    samples = [
        {"id": "title", "foreground": [0, 0, 0], "background": [255, 255, 255]},
        "malformed-row",
    ]
    evaluation = evaluate_visual_rules(_product(text_samples=samples))
    check = _check(evaluation, "text_contrast")
    assert check.status == "not_evaluated"
    assert check.metric["invalid_sample_count"] == 1


def test_text_contrast_all_malformed_samples_never_fall_back_to_proxy_pass():
    evaluation = evaluate_visual_rules(_product(text_samples=["malformed-row"]))
    check = _check(evaluation, "text_contrast")
    assert check.status == "not_evaluated"
    assert check.metric["sample_count"] == 1
    assert check.metric["invalid_sample_count"] == 1
    assert "metric_kind" not in check.metric


def test_text_contrast_non_sequence_sample_evidence_is_malformed_not_proxy_pass():
    samples = {"id": "title", "foreground": [0, 0, 0], "background": [255, 255, 255]}
    evaluation = evaluate_visual_rules(_product(text_samples=samples))
    check = _check(evaluation, "text_contrast")
    assert check.status == "not_evaluated"
    assert check.metric["sample_count"] == 1
    assert check.metric["invalid_sample_count"] == 1


def test_text_contrast_passes_canvas_proxy_when_luminance_is_differentiated():
    evaluation = evaluate_visual_rules(_product())
    check = _check(evaluation, "text_contrast")
    assert check.status == "pass"
    assert check.metric["metric_kind"] == "canvas_luminance_stddev_proxy"
    assert check.metric["luminance_stddev"] >= 8.0


def test_text_contrast_fails_canvas_proxy_below_threshold():
    report = _report(canvas={"luminanceStdDev": 3.0, "blank": False})
    evaluation = evaluate_visual_rules(_product(runtime_report=report))
    check = _check(evaluation, "text_contrast")
    assert check.status == "fail"
    assert check.metric["luminance_stddev"] == 3.0


def test_text_contrast_is_not_evaluated_without_text_or_canvas_evidence():
    evaluation = evaluate_visual_rules(_product(runtime_report={}))
    check = _check(evaluation, "text_contrast")
    assert check.status == "not_evaluated"
    assert "text_samples_or_canvas" in check.missing


def test_layer_reference_coverage_passes_when_data_layers_draw_above_reference():
    evaluation = evaluate_visual_rules(_product())
    check = _check(evaluation, "layer_reference_coverage")
    assert check.status == "pass"
    assert check.metric["reference_layer_count"] == 1
    assert check.metric["data_layer_count"] == 1


def test_layer_reference_coverage_fails_when_reference_draws_above_data():
    layers = [
        {"id": "cities", "type": "circle"},
        {"id": "base", "type": "background", "role": "reference"},
    ]
    evaluation = evaluate_visual_rules(_product(mapspec=_mapspec(layers=layers)))
    check = _check(evaluation, "layer_reference_coverage")
    assert check.status == "fail"
    assert check.metric["covering_reference_count"] == 1


def test_layer_reference_coverage_is_not_evaluated_without_layer_evidence():
    evaluation = evaluate_visual_rules(_product(mapspec={"sources": {}}))
    check = _check(evaluation, "layer_reference_coverage")
    assert check.status == "not_evaluated"
    assert "layers" in check.missing


def test_layer_reference_coverage_malformed_layer_rows_are_not_evaluated():
    layers = [
        {"id": "base", "type": "background", "role": "reference"},
        "malformed-layer-row",
        {"id": "cities", "type": "circle"},
    ]
    evaluation = evaluate_visual_rules(_product(mapspec=_mapspec(layers=layers)))
    check = _check(evaluation, "layer_reference_coverage")
    assert check.status == "not_evaluated"
    assert check.metric["malformed_layer_count"] == 1
    assert "valid_layers" in check.missing
    assert evaluation.status == "not_evaluated"


def test_evaluated_product_returns_rule_source_score_and_failed_critiques():
    components = [
        {"id": "scale", "type": "scale_bar", "enabled": True},
        {"id": "north", "type": "north_arrow", "enabled": True},
    ]
    evaluation = evaluate_visual_rules(_product(mapspec=_mapspec(components=components)))
    assert evaluation.status == "evaluated"
    assert evaluation.source == RULE_VISUAL_SOURCE
    assert evaluation.score_20_max == 16.0
    summary = evaluation.to_summary()
    assert summary["source"] == RULE_VISUAL_SOURCE
    assert summary["evidence_class"] == "deterministic"
    assert summary["error_count"] == 1
    assert summary["critiques"][0]["rule_check"] == "legend_presence"


def test_missing_evidence_keeps_whole_slice_not_evaluated_and_honest():
    evaluation = evaluate_visual_rules({"mapspec": None, "runtime_report": {}})
    assert evaluation.status == "not_evaluated"
    assert evaluation.reason == "missing_visual_rule_evidence"
    assert "mapspec" in evaluation.missing
    summary = evaluation.to_summary()
    assert summary["status"] == "not_evaluated"
    assert summary["critiques"] == []
    assert summary["error_count"] == 0
    assert all(c["status"] in {"pass", "fail", "not_evaluated"} for c in summary["rule_checks"])


def test_attach_rule_visual_evaluation_appends_summary_and_check_rows():
    class _Cartography:
        def __init__(self):
            self.visual_evidence = []
            self.checks = []

    cartography = _Cartography()
    attach_rule_visual_evaluation(cartography, _product())
    assert cartography.visual_evidence[-1]["source"] == RULE_VISUAL_SOURCE
    rules = {row["rule"] for row in cartography.checks}
    assert "RULE_VISUAL_LEGEND_PRESENCE" in rules
    assert "RULE_VISUAL_TEXT_CONTRAST" in rules
    assert all(row["evidence_class"] == "deterministic" for row in cartography.checks)


def test_labels_within_frame_passes_vacuously_for_explicit_empty_label_list():
    product = _product(labels=[])
    evaluation = evaluate_visual_rules(product)
    check = _check(evaluation, "labels_within_frame")
    assert check.status == "pass"
    assert check.metric["label_count"] == 0
    assert check.metric["metric_kind"] == "normalized_label_bbox"
