"""Deterministic rule-based visual evaluation for rendered cartographic products.

This module is the **rule visual judge** seam (ADR-0350). It is deliberately
not a model review: every result carries ``source="rule_visual_judge"`` and is
derived only from structured product facts already produced by the render
pipeline. It performs no external calls, no pixel-level aesthetic judgement,
and no mutation.

Input shape (all optional at the trust boundary; missing input means an honest
``not_evaluated`` result, never a pass)::

    {
      "mapspec": {...},              # desired MapSpec / composed product spec
      "runtime_report": {...},       # headless runtime report.json projection
      "labels": [...],               # optional explicit label boxes
      "text_samples": [...],         # optional explicit foreground/background samples
      "reference_layer_ids": [...],  # optional explicit reference declaration
      "mapspec_fingerprint": "...",  # bounded correlation metadata
    }

Checks and thresholds:

1. ``legend_presence`` — at least one enabled legend component must accompany
   a product with non-reference data layers. Component evidence absent ⇒
   ``not_evaluated``.
2. ``scale_north_presence`` — both ``scale_bar`` and ``north_arrow`` components
   must be present and enabled. Component evidence absent ⇒ ``not_evaluated``.
3. ``labels_within_frame`` — explicit normalized label boxes
   ``[xmin, ymin, xmax, ymax]`` must lie inside ``[0, 1] × [0, 1]``. When no
   explicit labels exist, runtime control overflow is the conservative proxy;
   overflow count must be zero. Neither evidence family ⇒ ``not_evaluated``.
4. ``text_contrast`` — explicit samples use the WCAG contrast ratio and must
   reach **4.5:1**. Without samples, the runtime canvas luminance standard
   deviation is only a coarse proxy and must reach **8.0**; the metric kind is
   disclosed in the result. No text/canvas evidence ⇒ ``not_evaluated``.
5. ``layer_reference_coverage`` — in bottom-to-top layer order, every data
   layer must draw above every reference/base layer (``max(reference_index) <
   min(data_index)``). Missing layer evidence ⇒ ``not_evaluated``. A product
   with no reference layers is vacuously in order once layer evidence exists.

The slice is evaluated only when all five checks are determinate. Its score is
``20 * passed_checks / 5`` and is intended for the deferred 20-point visual
slice; partial evidence remains ``not_evaluated`` and contributes zero.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

RULE_VISUAL_SOURCE = "rule_visual_judge"
MODEL_VISUAL_SOURCE = "visual_judge"
VISUAL_REVIEW_SOURCES = (MODEL_VISUAL_SOURCE, RULE_VISUAL_SOURCE)
RULE_VISUAL_MODE = "record_only"
TEXT_CONTRAST_WCAG_THRESHOLD = 4.5
CANVAS_LUMINANCE_STDDEV_THRESHOLD = 8.0
VISUAL_SLICE_SCORE_MAX = 20.0

CHECK_LEGEND_PRESENCE = "legend_presence"
CHECK_SCALE_NORTH_PRESENCE = "scale_north_presence"
CHECK_LABELS_WITHIN_FRAME = "labels_within_frame"
CHECK_TEXT_CONTRAST = "text_contrast"
CHECK_LAYER_REFERENCE_COVERAGE = "layer_reference_coverage"

_RULE_CHECK_IDS = (
    CHECK_LEGEND_PRESENCE,
    CHECK_SCALE_NORTH_PRESENCE,
    CHECK_LABELS_WITHIN_FRAME,
    CHECK_TEXT_CONTRAST,
    CHECK_LAYER_REFERENCE_COVERAGE,
)

_PASS = "pass"
_FAIL = "fail"
_NOT_EVALUATED = "not_evaluated"


def _dict(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _rows(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in value if isinstance(row, Mapping)]


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


@dataclass(frozen=True)
class VisualRuleCheck:
    """One deterministic visual-rule result in the honest three-state vocabulary."""

    check_id: str
    status: str
    metric: Dict[str, Any] = field(default_factory=dict)
    threshold: Dict[str, Any] = field(default_factory=dict)
    detail: str = ""
    missing: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "check_id": self.check_id,
            "status": self.status,
            "metric": dict(self.metric),
            "threshold": dict(self.threshold),
            "detail": self.detail[:160],
            "missing": list(self.missing)[:6],
        }


@dataclass(frozen=True)
class RuleVisualEvaluation:
    """Bounded deterministic visual evaluation for one rendered product."""

    status: str
    reason: str
    checks: Tuple[VisualRuleCheck, ...]
    score_20_max: float
    missing: Tuple[str, ...] = ()
    source: str = RULE_VISUAL_SOURCE
    fingerprint: str = ""

    @property
    def evaluated(self) -> bool:
        return self.status == "evaluated"

    @property
    def failed_checks(self) -> Tuple[VisualRuleCheck, ...]:
        return tuple(c for c in self.checks if c.status == _FAIL)

    def to_summary(self) -> Dict[str, Any]:
        """Project to the visual-evidence summary shape without masquerading as a model."""
        failed = self.failed_checks if self.evaluated else ()
        critiques = [
            {
                "dimension": "deterministic_visual_rule",
                "severity": "error",
                "suggestion": check.detail or f"{check.check_id} failed",
                "evidence_class": "deterministic",
                "confidence": 1.0,
                "evidence": check.detail,
                "rule_check": check.check_id,
            }
            for check in failed
        ]
        return {
            "evidence_class": "deterministic",
            "source": self.source,
            "status": self.status,
            "reason": self.reason if not self.evaluated else "",
            "mode": RULE_VISUAL_MODE,
            "critiques": critiques[:12],
            "error_count": len(failed),
            "warning_count": 0,
            "fingerprint": self.fingerprint[:80],
            "screenshot_digest": "",
            "duration_ms": 0,
            "model": "",
            "rule_checks": [check.to_dict() for check in self.checks],
            "score_20_max": self.score_20_max,
            "missing": list(self.missing)[:8],
        }


def select_visual_review_summary(visual_evidence: Any) -> Optional[Dict[str, Any]]:
    """Select the deterministic review summary consumed by projections.

    Evaluated model judgement keeps priority when present (zero-drift for the
    ADR-0158 path); evaluated rule evidence is the deterministic fallback.
    If neither evaluated, the latest bounded not_evaluated row supplies the
    honest reason. Rows from unknown sources are ignored.
    """
    rows = [
        item for item in (visual_evidence or [])
        if isinstance(item, dict) and item.get("source") in VISUAL_REVIEW_SOURCES
    ]
    if not rows:
        return None
    for source in VISUAL_REVIEW_SOURCES:
        evaluated = [
            item for item in rows
            if item.get("source") == source and item.get("status") == "evaluated"
        ]
        if evaluated:
            return evaluated[-1]
    return rows[-1]


def _component_rows(mapspec: Optional[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], bool]:
    """Extract component evidence; the bool distinguishes absent evidence from an empty product."""
    if not isinstance(mapspec, Mapping):
        return [], False
    rows: List[Dict[str, Any]] = []
    evidence_present = False
    for key in ("components",):
        if key in mapspec:
            evidence_present = True
            rows.extend(_rows(mapspec.get(key)))
    layout = mapspec.get("layout")
    if isinstance(layout, Mapping) and "components" in layout:
        evidence_present = True
        rows.extend(_rows(layout.get("components")))
    for layer in _rows(mapspec.get("layers")):
        if "components" in layer:
            evidence_present = True
            rows.extend(_rows(layer.get("components")))
        component = layer.get("component")
        if isinstance(component, str) and component.strip():
            evidence_present = True
            rows.append({"type": component, "enabled": layer.get("enabled", True)})
    return rows, evidence_present


def _component_type(row: Mapping[str, Any]) -> str:
    return str(row.get("type") or row.get("kind") or row.get("id") or "").strip()


def _component_enabled(row: Mapping[str, Any]) -> bool:
    return row.get("enabled", True) is not False


def _component_present(rows: Sequence[Mapping[str, Any]], *types: str) -> bool:
    wanted = set(types)
    for row in rows:
        ctype = _component_type(row)
        if ctype in wanted and _component_enabled(row):
            return True
        # Legend implementations use subtype names such as categorical_legend.
        if "legend" in wanted and ctype.endswith("legend") and _component_enabled(row):
            return True
    return False


def _layer_rows(mapspec: Optional[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], bool, int]:
    if not isinstance(mapspec, Mapping) or "layers" not in mapspec:
        return [], False, 0
    layers = mapspec.get("layers")
    if not isinstance(layers, Sequence) or isinstance(layers, (str, bytes, bytearray)):
        return [], True, 1
    rows = [dict(row) for row in layers if isinstance(row, Mapping)]
    return rows, True, len(layers) - len(rows)


def _is_reference_layer(
    layer: Mapping[str, Any],
    explicit_reference_ids: Sequence[str],
) -> bool:
    layer_id = str(layer.get("id") or "")
    if layer_id in explicit_reference_ids:
        return True
    role = str(layer.get("role") or layer.get("layer_role") or "").strip().lower()
    metadata = layer.get("metadata")
    if isinstance(metadata, Mapping):
        role = role or str(metadata.get("role") or "").strip().lower()
    if role in {"reference", "basemap", "base", "background"}:
        return True
    layer_type = str(layer.get("type") or "").strip().lower()
    if layer_type == "background":
        return True
    lowered = layer_id.lower()
    return lowered.startswith(("reference", "basemap", "base"))


def _check_legend_presence(mapspec: Optional[Mapping[str, Any]]) -> VisualRuleCheck:
    if not isinstance(mapspec, Mapping):
        return VisualRuleCheck(
            CHECK_LEGEND_PRESENCE, _NOT_EVALUATED,
            detail="MapSpec evidence is absent.",
            missing=("mapspec",),
        )
    layers, layers_present, malformed_layers = _layer_rows(mapspec)
    components, components_present = _component_rows(mapspec)
    if malformed_layers:
        return VisualRuleCheck(
            CHECK_LEGEND_PRESENCE, _NOT_EVALUATED,
            metric={"malformed_layer_count": malformed_layers},
            detail="Layer evidence rows are malformed.",
            missing=("valid_layers",),
        )
    if not layers_present or not components_present:
        missing = tuple(
            name for name, present in (("layers", layers_present), ("components", components_present)) if not present
        )
        return VisualRuleCheck(
            CHECK_LEGEND_PRESENCE, _NOT_EVALUATED,
            detail="Layer or component evidence is absent.",
            missing=missing,
        )
    explicit_refs = _explicit_reference_ids(mapspec)
    data_layers = [row for row in layers if not _is_reference_layer(row, explicit_refs)]
    legend_count = sum(
        1 for row in components
        if _component_type(row).endswith("legend") and _component_enabled(row)
    )
    if not data_layers:
        return VisualRuleCheck(
            CHECK_LEGEND_PRESENCE, _NOT_EVALUATED,
            metric={"legend_count": legend_count, "data_layer_count": 0},
            detail="No data layer evidence is available for legend applicability.",
            missing=("data_layers",),
        )
    status = _PASS if legend_count >= 1 else _FAIL
    return VisualRuleCheck(
        CHECK_LEGEND_PRESENCE,
        status,
        metric={"legend_count": legend_count, "data_layer_count": len(data_layers)},
        threshold={"min_legend_count": 1},
        detail="Enabled legend accompanies the data product." if status == _PASS else "Data product lacks an enabled legend.",
    )


def _check_scale_north(mapspec: Optional[Mapping[str, Any]]) -> VisualRuleCheck:
    if not isinstance(mapspec, Mapping):
        return VisualRuleCheck(
            CHECK_SCALE_NORTH_PRESENCE, _NOT_EVALUATED,
            detail="MapSpec evidence is absent.",
            missing=("mapspec",),
        )
    components, present = _component_rows(mapspec)
    if not present:
        return VisualRuleCheck(
            CHECK_SCALE_NORTH_PRESENCE, _NOT_EVALUATED,
            detail="Component evidence is absent.",
            missing=("components",),
        )
    scale = _component_present(components, "scale_bar")
    north = _component_present(components, "north_arrow")
    status = _PASS if scale and north else _FAIL
    missing_parts = []
    if not scale:
        missing_parts.append("scale_bar")
    if not north:
        missing_parts.append("north_arrow")
    return VisualRuleCheck(
        CHECK_SCALE_NORTH_PRESENCE,
        status,
        metric={"scale_bar_present": scale, "north_arrow_present": north},
        threshold={"required_components": ["scale_bar", "north_arrow"]},
        detail=(
            "Scale bar and north arrow are present."
            if status == _PASS else
            "Missing enabled marginalia: " + ",".join(missing_parts)
        ),
    )


def _normalised_bbox(value: Any) -> Optional[Tuple[float, float, float, float]]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)) and len(value) == 4:
        nums = [_number(v) for v in value]
        if all(v is not None for v in nums):
            return tuple(float(v) for v in nums)  # type: ignore[return-value]
    if isinstance(value, Mapping):
        nums = [_number(value.get(key)) for key in ("xmin", "ymin", "xmax", "ymax")]
        if all(v is not None for v in nums):
            return tuple(float(v) for v in nums)  # type: ignore[return-value]
    return None


def _check_labels(product: Mapping[str, Any], report: Optional[Mapping[str, Any]]) -> VisualRuleCheck:
    report = report if isinstance(report, Mapping) else {}
    labels_present = False
    raw_labels: Any = None
    if "labels" in product:
        labels_present = True
        raw_labels = product.get("labels")
    elif "labels" in report:
        labels_present = True
        raw_labels = report.get("labels")

    if labels_present:
        if not isinstance(raw_labels, Sequence) or isinstance(raw_labels, (str, bytes, bytearray)):
            return VisualRuleCheck(
                CHECK_LABELS_WITHIN_FRAME, _NOT_EVALUATED,
                detail="Label evidence is present but malformed.",
                missing=("valid_label_bboxes",),
            )
        labels = _rows(raw_labels)
        malformed_rows = len(raw_labels) - len(labels)
        if raw_labels and not labels:
            return VisualRuleCheck(
                CHECK_LABELS_WITHIN_FRAME, _NOT_EVALUATED,
                detail="Label evidence rows are malformed.",
                missing=("valid_label_bboxes",),
            )
        if not labels:
            return VisualRuleCheck(
                CHECK_LABELS_WITHIN_FRAME, _PASS,
                metric={
                    "label_count": 0,
                    "out_of_frame_count": 0,
                    "invalid_bbox_count": 0,
                    "overflow_control_count": 0,
                    "metric_kind": "normalized_label_bbox",
                },
                threshold={"frame": [0.0, 0.0, 1.0, 1.0], "max_out_of_frame_count": 0},
                detail="No labels are present; no label crosses the frame.",
            )
        invalid = malformed_rows
        outside = 0
        for row in labels:
            bbox = _normalised_bbox(row.get("bbox") or row.get("frame"))
            if bbox is None:
                invalid += 1
                continue
            xmin, ymin, xmax, ymax = bbox
            if xmin < 0.0 or ymin < 0.0 or xmax > 1.0 or ymax > 1.0 or xmax <= xmin or ymax <= ymin:
                outside += 1
        if invalid and not outside:
            return VisualRuleCheck(
                CHECK_LABELS_WITHIN_FRAME, _NOT_EVALUATED,
                metric={"label_count": len(raw_labels), "invalid_bbox_count": invalid},
                detail="Label bbox evidence is malformed.",
                missing=("valid_label_bboxes",),
            )
        status = _PASS if outside == 0 else _FAIL
        return VisualRuleCheck(
            CHECK_LABELS_WITHIN_FRAME,
            status,
            metric={
                "label_count": len(raw_labels),
                "out_of_frame_count": outside,
                "invalid_bbox_count": invalid,
                "overflow_control_count": 0,
                "metric_kind": "normalized_label_bbox",
            },
            threshold={"frame": [0.0, 0.0, 1.0, 1.0], "max_out_of_frame_count": 0},
            detail="All labels are inside the frame." if status == _PASS else "One or more labels cross the frame.",
        )
    controls = report.get("controls")
    if isinstance(controls, Mapping) and "overflow" in controls:
        overflow = controls.get("overflow")
        if not isinstance(overflow, Sequence) or isinstance(overflow, (str, bytes, bytearray)):
            return VisualRuleCheck(
                CHECK_LABELS_WITHIN_FRAME, _NOT_EVALUATED,
                detail="Runtime control overflow evidence is malformed.",
                missing=("valid_control_overflow",),
            )
        overflow_count = len(overflow)
        status = _PASS if overflow_count == 0 else _FAIL
        return VisualRuleCheck(
            CHECK_LABELS_WITHIN_FRAME,
            status,
            metric={
                "label_count": 0,
                "out_of_frame_count": 0,
                "overflow_control_count": overflow_count,
                "metric_kind": "control_overflow_proxy",
            },
            threshold={"max_overflow_control_count": 0},
            detail="No control/label overflow observed." if status == _PASS else "Control/label overflow observed in the rendered frame.",
        )
    return VisualRuleCheck(
        CHECK_LABELS_WITHIN_FRAME, _NOT_EVALUATED,
        detail="Neither explicit labels nor runtime control evidence is available.",
        missing=("labels_or_controls",),
    )


def _srgb_channel(value: float) -> float:
    channel = max(0.0, min(1.0, value / 255.0))
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _relative_luminance(rgb: Sequence[Any]) -> Optional[float]:
    if len(rgb) != 3:
        return None
    nums = [_number(v) for v in rgb]
    if any(v is None for v in nums):
        return None
    r, g, b = (_srgb_channel(float(v)) for v in nums if v is not None)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(foreground: Sequence[Any], background: Sequence[Any]) -> Optional[float]:
    lf = _relative_luminance(foreground)
    lb = _relative_luminance(background)
    if lf is None or lb is None:
        return None
    lighter = max(lf, lb)
    darker = min(lf, lb)
    return (lighter + 0.05) / (darker + 0.05)


def _check_text_contrast(product: Mapping[str, Any], report: Optional[Mapping[str, Any]]) -> VisualRuleCheck:
    report = report if isinstance(report, Mapping) else {}
    samples = product.get("text_samples")
    if samples is None:
        samples = report.get("text_samples")
    sample_rows = _rows(samples)
    sample_input_count = (
        len(samples)
        if isinstance(samples, Sequence)
        and not isinstance(samples, (str, bytes, bytearray))
        else (1 if samples is not None else 0)
    )
    if sample_input_count:
        malformed_rows = sample_input_count - len(sample_rows)
        ratios: List[float] = []
        invalid = malformed_rows
        for row in sample_rows:
            ratio = _contrast_ratio(row.get("foreground") or [], row.get("background") or [])
            if ratio is None:
                invalid += 1
            else:
                ratios.append(ratio)
        if not ratios:
            return VisualRuleCheck(
                CHECK_TEXT_CONTRAST, _NOT_EVALUATED,
                metric={"sample_count": sample_input_count, "invalid_sample_count": invalid},
                detail="Text contrast samples are malformed.",
                missing=("valid_text_samples",),
            )
        minimum = round(min(ratios), 3)
        if invalid:
            return VisualRuleCheck(
                CHECK_TEXT_CONTRAST, _NOT_EVALUATED,
                metric={
                    "sample_count": sample_input_count,
                    "invalid_sample_count": invalid,
                    "min_contrast_ratio": minimum,
                },
                detail="Some text contrast samples are malformed.",
                missing=("valid_text_samples",),
            )
        status = _PASS if minimum >= TEXT_CONTRAST_WCAG_THRESHOLD else _FAIL
        return VisualRuleCheck(
            CHECK_TEXT_CONTRAST,
            status,
            metric={
                "sample_count": sample_input_count,
                "invalid_sample_count": invalid,
                "min_contrast_ratio": minimum,
                "metric_kind": "wcag_contrast_ratio",
            },
            threshold={"min_contrast_ratio": TEXT_CONTRAST_WCAG_THRESHOLD},
            detail="Minimum text contrast reaches 4.5:1." if status == _PASS else "Minimum text contrast is below 4.5:1.",
        )
    canvas = report.get("canvas")
    if isinstance(canvas, Mapping) and "luminanceStdDev" in canvas:
        stddev = _number(canvas.get("luminanceStdDev"))
        if stddev is None:
            return VisualRuleCheck(
                CHECK_TEXT_CONTRAST, _NOT_EVALUATED,
                metric={"metric_kind": "canvas_luminance_stddev_proxy"},
                detail="Canvas luminance evidence is malformed.",
                missing=("valid_canvas_luminance",),
            )
        status = _PASS if stddev >= CANVAS_LUMINANCE_STDDEV_THRESHOLD else _FAIL
        return VisualRuleCheck(
            CHECK_TEXT_CONTRAST,
            status,
            metric={
                "luminance_stddev": round(stddev, 3),
                "metric_kind": "canvas_luminance_stddev_proxy",
            },
            threshold={"min_luminance_stddev": CANVAS_LUMINANCE_STDDEV_THRESHOLD},
            detail=(
                "Canvas luminance proxy reaches the deterministic contrast threshold."
                if status == _PASS else
                "Canvas luminance proxy is below the deterministic contrast threshold."
            ),
        )
    return VisualRuleCheck(
        CHECK_TEXT_CONTRAST, _NOT_EVALUATED,
        detail="Neither explicit text samples nor canvas luminance evidence is available.",
        missing=("text_samples_or_canvas",),
    )


def _explicit_reference_ids(mapspec: Mapping[str, Any]) -> List[str]:
    value = (
        mapspec.get("reference_layer_ids")
        or mapspec.get("referenceLayers")
        or mapspec.get("reference_layers")
        or []
    )
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [str(v) for v in value if str(v).strip()][:16]


def _check_layer_reference_coverage(
    product: Mapping[str, Any],
    mapspec: Optional[Mapping[str, Any]],
) -> VisualRuleCheck:
    if not isinstance(mapspec, Mapping):
        return VisualRuleCheck(
            CHECK_LAYER_REFERENCE_COVERAGE, _NOT_EVALUATED,
            detail="MapSpec evidence is absent.",
            missing=("mapspec",),
        )
    layers, present, malformed_layers = _layer_rows(mapspec)
    if malformed_layers:
        return VisualRuleCheck(
            CHECK_LAYER_REFERENCE_COVERAGE, _NOT_EVALUATED,
            metric={"malformed_layer_count": malformed_layers},
            detail="Layer order evidence rows are malformed.",
            missing=("valid_layers",),
        )
    if not present or not layers:
        return VisualRuleCheck(
            CHECK_LAYER_REFERENCE_COVERAGE, _NOT_EVALUATED,
            detail="Layer order evidence is absent.",
            missing=("layers",),
        )
    explicit = product.get("reference_layer_ids")
    explicit_ids = [str(v) for v in explicit if str(v).strip()] if isinstance(explicit, Sequence) and not isinstance(explicit, (str, bytes, bytearray)) else _explicit_reference_ids(mapspec)
    indexed = list(enumerate(layers))
    reference = [(idx, row) for idx, row in indexed if _is_reference_layer(row, explicit_ids)]
    data = [(idx, row) for idx, row in indexed if not _is_reference_layer(row, explicit_ids)]
    if not data:
        return VisualRuleCheck(
            CHECK_LAYER_REFERENCE_COVERAGE, _NOT_EVALUATED,
            metric={"reference_layer_count": len(reference), "data_layer_count": 0},
            detail="No data layer evidence is available for coverage ordering.",
            missing=("data_layers",),
        )
    if not reference:
        return VisualRuleCheck(
            CHECK_LAYER_REFERENCE_COVERAGE,
            _PASS,
            metric={"reference_layer_count": 0, "data_layer_count": len(data), "covering_reference_count": 0},
            threshold={"reference_order": "below_data_layers"},
            detail="No reference layer is declared; data-layer ordering cannot be covered by one.",
        )
    min_data_index = min(idx for idx, _ in data)
    covering = [row for idx, row in reference if idx > min_data_index]
    status = _PASS if not covering else _FAIL
    return VisualRuleCheck(
        CHECK_LAYER_REFERENCE_COVERAGE,
        status,
        metric={
            "reference_layer_count": len(reference),
            "data_layer_count": len(data),
            "covering_reference_count": len(covering),
            "max_reference_index": max(idx for idx, _ in reference),
            "min_data_index": min_data_index,
        },
        threshold={"reference_order": "below_data_layers"},
        detail=(
            "Reference/base layers draw below data layers."
            if status == _PASS else
            "A reference/base layer draws above data layers."
        ),
    )


def evaluate_visual_rules(product: Mapping[str, Any]) -> RuleVisualEvaluation:
    """Evaluate the five deterministic visual rules for one rendered product.

    Missing or malformed input never raises and never becomes a pass. The
    whole slice is evaluated only when every check has a determinate result.
    """
    product = product if isinstance(product, Mapping) else {}
    mapspec_value = product.get("mapspec")
    mapspec = mapspec_value if isinstance(mapspec_value, Mapping) else None
    report_value = product.get("runtime_report")
    report = report_value if isinstance(report_value, Mapping) else None
    checks = (
        _check_legend_presence(mapspec),
        _check_scale_north(mapspec),
        _check_labels(product, report),
        _check_text_contrast(product, report),
        _check_layer_reference_coverage(product, mapspec),
    )
    missing: List[str] = []
    for check in checks:
        for item in check.missing:
            if item not in missing:
                missing.append(item)
    evaluated = all(check.status in (_PASS, _FAIL) for check in checks)
    passed = sum(1 for check in checks if check.status == _PASS)
    score = round(VISUAL_SLICE_SCORE_MAX * passed / len(_RULE_CHECK_IDS), 2) if evaluated else 0.0
    return RuleVisualEvaluation(
        status="evaluated" if evaluated else _NOT_EVALUATED,
        reason="" if evaluated else "missing_visual_rule_evidence",
        checks=checks,
        score_20_max=score,
        missing=tuple(missing[:8]),
        fingerprint=str(product.get("mapspec_fingerprint") or "")[:80],
    )


def attach_rule_visual_evaluation(cartography: Any, product: Mapping[str, Any]) -> RuleVisualEvaluation:
    """Append bounded rule evidence and check rows to a cartography evidence object."""
    evaluation = evaluate_visual_rules(product)
    cartography.visual_evidence.append(evaluation.to_summary())
    for check in evaluation.checks:
        cartography.checks.append({
            "rule": "RULE_VISUAL_" + check.check_id.upper(),
            "status": check.status,
            "evidence_class": "deterministic",
            "severity": "error" if check.status == _FAIL else "info",
            "repairability": "not_repairable",
            "evidence": {
                "metric": dict(check.metric),
                "threshold": dict(check.threshold),
                "missing": list(check.missing),
                "source": RULE_VISUAL_SOURCE,
            },
            "message": check.detail or f"Rule visual check {check.check_id}: {check.status}",
        })
    return evaluation


__all__ = [
    "CANVAS_LUMINANCE_STDDEV_THRESHOLD",
    "CHECK_LABELS_WITHIN_FRAME",
    "CHECK_LAYER_REFERENCE_COVERAGE",
    "CHECK_LEGEND_PRESENCE",
    "CHECK_SCALE_NORTH_PRESENCE",
    "CHECK_TEXT_CONTRAST",
    "RULE_VISUAL_SOURCE",
    "RuleVisualEvaluation",
    "MODEL_VISUAL_SOURCE",
    "VISUAL_REVIEW_SOURCES",
    "select_visual_review_summary",
    "TEXT_CONTRAST_WCAG_THRESHOLD",
    "VISUAL_SLICE_SCORE_MAX",
    "VisualRuleCheck",
    "attach_rule_visual_evaluation",
    "evaluate_visual_rules",
]
