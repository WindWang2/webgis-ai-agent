"""Deterministic, bounded comparability evidence for map-comparison panes (WP07).

This module is deliberately *not* a GIS engine.  It consumes already-authoritative
pane evidence and already-computed per-pane metric rows.  It never loads a
dataset, reprojects coordinates, resamples a raster, converts units, or fills a
missing measurement with zero.

Public API:
    ``evaluate_comparability(left, right, extent_evidence=...)``
    ``compute_metric_differences(left_rows, right_rows, metric="count"|"sum")``

Both functions are pure and return JSON-compatible dictionaries.  All reason
codes are closed vocabularies so UI, HTTP, and agent projections can share the
same machine-readable contract.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from app.services.map_comparison.contracts import (
    COMPARABILITY_SCHEMA,
    MAX_EVIDENCE_REFS,
    MAX_REASONS,
)

ComparabilityStatus = Literal["comparable", "visual_only", "not_comparable", "unknown"]
MetricKind = Literal["count", "sum"]

METRIC_DIFFERENCES_SCHEMA = "map_comparison.metric_differences.v1"
MAX_METRIC_ROWS = 256
MAX_EVIDENCE_TEXT = 128
MAX_METRIC_TOKEN = 512

SOURCE_KINDS = frozenset({"current", "candidate", "history_anchor", "checkpoint"})

COMPARABILITY_REASON_CODES = frozenset({
    "invalid_evidence",
    "evidence_too_large",
    "reasons_truncated",
    "unknown_source_kind",
    "unknown_family",
    "family_mismatch",
    "unknown_data_refs",
    "invalid_data_refs",
    "unknown_data_revision",
    "data_revision_mismatch",
    "unknown_frame",
    "invalid_frame",
    "time_mismatch",
    "unknown_classification",
    "classification_mismatch",
    "unknown_verification",
    "verification_unavailable",
    "unknown_candidate_staleness",
    "candidate_stale",
    "unknown_review_only",
    "unknown_extent",
    "invalid_extent",
    "unknown_extent_crs",
    "range_mismatch",
    "crs_mismatch",
    "unknown_unit",
    "unit_mismatch",
    "unknown_denominator",
    "denominator_mismatch",
})

METRIC_REASON_CODES = frozenset({
    "evidence_too_large",
    "reasons_truncated",
    "invalid_metric_rows",
    "invalid_metric_key",
    "duplicate_metric_key",
    "invalid_metric_value",
    "invalid_metric_unit",
    "invalid_metric_denominator",
    "invalid_metric_time",
    "invalid_metric_extent",
    "metric_not_authoritative",
    "metric_kind_mismatch",
    "left_metric_missing",
    "right_metric_missing",
    "unit_mismatch",
    "denominator_mismatch",
    "time_mismatch",
    "range_mismatch",
    "no_metric_rows",
})

_NOT_COMPARABLE_REASONS = frozenset({
    "data_revision_mismatch",
    "crs_mismatch",
    "unit_mismatch",
    "denominator_mismatch",
})
_VISUAL_ONLY_REASONS = frozenset({
    "family_mismatch",
    "time_mismatch",
    "classification_mismatch",
    "candidate_stale",
    "range_mismatch",
})
_METRIC_NOT_COMPARABLE_REASONS = frozenset({
    "unit_mismatch",
    "denominator_mismatch",
    "time_mismatch",
    "range_mismatch",
})

_MISSING = object()


def _bounded_reasons(reasons: Iterable[str]) -> list[str]:
    ordered = sorted(set(reasons))
    if len(ordered) <= MAX_REASONS:
        return ordered
    return [*ordered[: MAX_REASONS - 1], "reasons_truncated"]


def _text(value: Any, *, limit: int = MAX_EVIDENCE_TEXT) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return None
    return value


def _revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _finite_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


@dataclass
class _PaneEvidence:
    source_kind: str | None = None
    family: str | None = None
    family_known: bool = False
    frame: dict[str, str] | None = None
    frame_state: Literal["present", "not_applicable", "unknown"] = "unknown"
    data_refs: list[dict[str, Any]] = field(default_factory=list)
    data_refs_state: Literal["ok", "unknown", "invalid"] = "unknown"
    data_refs_complete: bool = False
    data_refs_truncated: bool = False
    classification_digest: str | None = None
    classification_state: Literal["present", "not_applicable", "unknown"] = "unknown"
    review_only: bool | None = None
    candidate_stale: bool | None = None
    verified_status: str | None = None
    unit: str | None = None
    unit_asserted: bool = False
    unit_valid: bool = True
    denominator: str | None = None
    denominator_asserted: bool = False
    denominator_valid: bool = True
    issues: set[str] = field(default_factory=set)

    def projection(self) -> dict[str, Any]:
        return {
            "source_kind": self.source_kind,
            "family": self.family,
            "frame": self.frame,
            "data_refs": self.data_refs,
            "data_refs_complete": self.data_refs_complete,
            "data_refs_truncated": self.data_refs_truncated,
            "classification_digest": self.classification_digest,
            "review_only": self.review_only,
            "candidate_stale": self.candidate_stale,
            "verified_status": self.verified_status,
            "unit": self.unit,
            "denominator": self.denominator,
        }


def _parse_pane(raw: Any) -> _PaneEvidence:
    parsed = _PaneEvidence()
    if not isinstance(raw, Mapping):
        parsed.issues.add("invalid_evidence")
        return parsed

    direct_source = raw.get("source_kind", _MISSING)
    nested_source = raw.get("source", _MISSING)
    if direct_source is _MISSING and isinstance(nested_source, Mapping):
        direct_source = nested_source.get("kind", _MISSING)
    elif direct_source is not _MISSING and isinstance(nested_source, Mapping):
        nested_kind = nested_source.get("kind", _MISSING)
        if nested_kind is not _MISSING and nested_kind != direct_source:
            parsed.issues.add("invalid_evidence")

    parsed.source_kind = _text(direct_source, limit=32)
    if parsed.source_kind not in SOURCE_KINDS:
        parsed.issues.add("unknown_source_kind")

    family = raw.get("family", _MISSING)
    if family is _MISSING:
        parsed.issues.add("unknown_family")
    elif family is None:
        parsed.family_known = True
    else:
        parsed.family = _text(family)
        if parsed.family is None:
            parsed.issues.add("unknown_family")
        else:
            parsed.family_known = True

    frame = raw.get("frame", _MISSING)
    temporal_applied = raw.get("temporal_applied", _MISSING)
    if temporal_applied is not _MISSING and not isinstance(temporal_applied, bool):
        parsed.issues.add("invalid_frame")
    if isinstance(frame, Mapping):
        canonical_frame: dict[str, str] = {}
        for key in ("id", "start", "end"):
            value = _text(frame.get(key))
            if value is None:
                parsed.issues.add("invalid_frame")
                break
            canonical_frame[key] = value
        else:
            for key in ("tz", "representation"):
                value = frame.get(key, _MISSING)
                if value is _MISSING:
                    continue
                text = _text(value)
                if text is None:
                    parsed.issues.add("invalid_frame")
                    break
                canonical_frame[key] = text
            else:
                if temporal_applied is False:
                    parsed.issues.add("invalid_frame")
                else:
                    parsed.frame = canonical_frame
                    parsed.frame_state = "present"
    elif frame is None and temporal_applied is False:
        parsed.frame_state = "not_applicable"
    else:
        parsed.issues.add("unknown_frame")

    refs = raw.get("data_refs", _MISSING)
    refs_truncated = raw.get("data_refs_truncated", _MISSING)
    if refs_truncated is not _MISSING and not isinstance(refs_truncated, bool):
        parsed.issues.add("invalid_evidence")
    if refs_truncated is True:
        parsed.issues.add("evidence_too_large")
    if not isinstance(refs, list):
        parsed.issues.add("unknown_data_refs")
    elif not refs:
        parsed.issues.add("unknown_data_refs")
    else:
        parsed.data_refs_truncated = len(refs) > MAX_EVIDENCE_REFS
        if parsed.data_refs_truncated:
            parsed.issues.add("evidence_too_large")
        canonical_refs: list[dict[str, Any]] = []
        seen_refs: set[str] = set()
        invalid = False
        for row in refs[: MAX_EVIDENCE_REFS + 1]:
            if not isinstance(row, Mapping):
                invalid = True
                continue
            ref_id = _text(row.get("ref_id"), limit=96)
            revision_value = row.get("content_revision", _MISSING)
            revision = _revision(revision_value)
            if ref_id is None or ref_id in seen_refs:
                invalid = True
                continue
            seen_refs.add(ref_id)
            if revision_value is _MISSING or revision_value is None:
                parsed.issues.add("unknown_data_revision")
            elif revision is None:
                invalid = True
                continue
            canonical_refs.append({"ref_id": ref_id, "content_revision": revision})
        canonical_refs.sort(key=lambda row: row["ref_id"])
        parsed.data_refs = canonical_refs[:MAX_EVIDENCE_REFS]
        parsed.data_refs_complete = not invalid and not parsed.data_refs_truncated
        if invalid:
            parsed.issues.add("invalid_data_refs")
        if parsed.issues & {"unknown_data_refs", "invalid_data_refs", "unknown_data_revision", "evidence_too_large"}:
            parsed.data_refs_state = "invalid" if invalid else "unknown"
        else:
            parsed.data_refs_state = "ok"

    digest = raw.get("classification_digest", _MISSING)
    classification_applicable = raw.get("classification_applicable", _MISSING)
    if classification_applicable is not _MISSING and not isinstance(classification_applicable, bool):
        parsed.issues.add("unknown_classification")
    if digest is not _MISSING and digest is not None:
        parsed.classification_digest = _text(digest)
        if parsed.classification_digest is None:
            parsed.issues.add("unknown_classification")
        else:
            parsed.classification_state = "present"
    elif digest is None and classification_applicable is False:
        parsed.classification_state = "not_applicable"
    else:
        parsed.issues.add("unknown_classification")

    review_only = raw.get("review_only", _MISSING)
    if review_only is not _MISSING:
        if isinstance(review_only, bool):
            parsed.review_only = review_only
        else:
            parsed.issues.add("unknown_review_only")

    candidate_stale = raw.get("candidate_stale", _MISSING)
    if candidate_stale is not _MISSING:
        if isinstance(candidate_stale, bool):
            parsed.candidate_stale = candidate_stale
        else:
            parsed.issues.add("unknown_candidate_staleness")
    elif parsed.source_kind == "candidate":
        parsed.issues.add("unknown_candidate_staleness")
    if parsed.candidate_stale is True:
        parsed.issues.add("candidate_stale")

    verified = raw.get("verified_status", _MISSING)
    parsed.verified_status = _text(verified, limit=32)
    if parsed.verified_status == "verified":
        pass
    elif parsed.verified_status == "unavailable":
        parsed.issues.add("verification_unavailable")
    else:
        parsed.issues.add("unknown_verification")

    for key in ("unit", "denominator"):
        value = raw.get(key, _MISSING)
        if value is _MISSING:
            continue
        text = _text(value, limit=64)
        if key == "unit":
            parsed.unit_asserted = True
            parsed.unit = text
            parsed.unit_valid = text is not None
            if text is None:
                parsed.issues.add("unknown_unit")
        else:
            parsed.denominator_asserted = True
            parsed.denominator = text
            parsed.denominator_valid = text is not None
            if text is None:
                parsed.issues.add("unknown_denominator")

    return parsed


def _compare_optional_measurement(
    left: _PaneEvidence,
    right: _PaneEvidence,
    *,
    name: Literal["unit", "denominator"],
) -> set[str]:
    left_asserted = getattr(left, f"{name}_asserted")
    right_asserted = getattr(right, f"{name}_asserted")
    left_valid = getattr(left, f"{name}_valid")
    right_valid = getattr(right, f"{name}_valid")
    left_value = getattr(left, name)
    right_value = getattr(right, name)
    if not left_asserted and not right_asserted:
        return set()
    if not left_asserted or not right_asserted or not left_valid or not right_valid:
        return {f"unknown_{name}"}
    if left_value != right_value:
        return {f"{name}_mismatch"}
    return set()


def _parse_extent(raw: Any) -> tuple[dict[str, Any] | None, set[str]]:
    if raw is None:
        return None, set()
    if not isinstance(raw, Mapping):
        return None, {"invalid_extent"}
    left = raw.get("left")
    right = raw.get("right")
    if not isinstance(left, Mapping) or not isinstance(right, Mapping):
        return None, {"invalid_extent"}

    issues: set[str] = set()
    canonical: dict[str, Any] = {}
    for side, row in (("left", left), ("right", right)):
        bbox = row.get("bbox")
        crs = _text(row.get("crs"), limit=64)
        valid_bbox = (
            isinstance(bbox, list)
            and len(bbox) == 4
            and all(_finite_number(value) for value in bbox)
        )
        if not valid_bbox:
            issues.add("invalid_extent")
        if crs is None:
            issues.add("unknown_extent_crs")
        canonical[side] = {"bbox": list(bbox) if valid_bbox else None, "crs": crs}

    if issues:
        canonical["relationship"] = "unknown"
        return canonical, issues
    if canonical["left"]["crs"] != canonical["right"]["crs"]:
        canonical["relationship"] = "different"
        return canonical, {"crs_mismatch"}
    if canonical["left"]["bbox"] != canonical["right"]["bbox"]:
        canonical["relationship"] = "different"
        return canonical, {"range_mismatch"}
    canonical["relationship"] = "same"
    return canonical, set()


def evaluate_comparability(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    extent_evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare two bounded pane-evidence dictionaries without transforming data.

    ``extent_evidence`` is optional.  When supplied it must contain explicit
    ``left``/``right`` objects with ``bbox`` and ``crs``; differing CRS values are
    rejected rather than reprojected.  Optional ``unit``/``denominator`` facts
    are compared only when asserted by the caller.
    """

    left_evidence = _parse_pane(left)
    right_evidence = _parse_pane(right)
    reasons = left_evidence.issues | right_evidence.issues

    if left_evidence.family_known and right_evidence.family_known:
        if left_evidence.family != right_evidence.family:
            reasons.add("family_mismatch")

    if left_evidence.data_refs_state == "ok" and right_evidence.data_refs_state == "ok":
        left_refs = {row["ref_id"]: row["content_revision"] for row in left_evidence.data_refs}
        right_refs = {row["ref_id"]: row["content_revision"] for row in right_evidence.data_refs}
        if left_refs != right_refs:
            reasons.add("data_revision_mismatch")

    if left_evidence.frame_state == "present" and right_evidence.frame_state == "present":
        if left_evidence.frame != right_evidence.frame:
            reasons.add("time_mismatch")
    elif {left_evidence.frame_state, right_evidence.frame_state} == {"present", "not_applicable"}:
        reasons.add("time_mismatch")

    if left_evidence.classification_state == "present" and right_evidence.classification_state == "present":
        if left_evidence.classification_digest != right_evidence.classification_digest:
            reasons.add("classification_mismatch")
    elif {left_evidence.classification_state, right_evidence.classification_state} == {"present", "not_applicable"}:
        reasons.add("classification_mismatch")

    reasons |= _compare_optional_measurement(left_evidence, right_evidence, name="unit")
    reasons |= _compare_optional_measurement(left_evidence, right_evidence, name="denominator")

    extent, extent_reasons = _parse_extent(extent_evidence)
    reasons |= extent_reasons

    if reasons & _NOT_COMPARABLE_REASONS:
        status: ComparabilityStatus = "not_comparable"
    elif reasons - _VISUAL_ONLY_REASONS:
        status = "unknown"
    elif reasons:
        status = "visual_only"
    else:
        status = "comparable"

    return {
        "schema_version": COMPARABILITY_SCHEMA,
        "status": status,
        "reasons": _bounded_reasons(reasons),
        "numeric_comparable": status == "comparable",
        "visual_comparable": status in {"comparable", "visual_only"},
        "evidence": {
            "left": left_evidence.projection(),
            "right": right_evidence.projection(),
            "extent": extent,
        },
    }


def _json_token(value: Any) -> str | None:
    if isinstance(value, str):
        return value if _text(value, limit=MAX_METRIC_TOKEN) is not None else None
    if not isinstance(value, Mapping):
        return None

    def validate(item: Any, depth: int = 0) -> bool:
        if depth > 8:
            return False
        if item is None or isinstance(item, bool):
            return True
        if isinstance(item, str):
            return len(item) <= MAX_METRIC_TOKEN
        if isinstance(item, int):
            return True
        if isinstance(item, float):
            return math.isfinite(item)
        if isinstance(item, Mapping):
            return len(item) <= 32 and all(
                isinstance(key, str) and len(key) <= MAX_EVIDENCE_TEXT and validate(nested, depth + 1)
                for key, nested in item.items()
            )
        if isinstance(item, (list, tuple)):
            return len(item) <= 16 and all(validate(nested, depth + 1) for nested in item)
        return False

    if not validate(value):
        return None
    try:
        token = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None
    return token if len(token) <= MAX_METRIC_TOKEN else None


@dataclass
class _MetricRow:
    metric_key: str
    value: int | float | None = None
    unit: str | None = None
    denominator: str | None = None
    time: str | None = None
    extent: str | None = None
    issues: set[str] = field(default_factory=set)


def _parse_metric_rows(raw: Any, metric: MetricKind) -> tuple[dict[str, _MetricRow], set[str]]:
    if raw is None:
        return {}, set()
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        return {}, {"invalid_metric_rows"}
    if len(raw) > MAX_METRIC_ROWS:
        return {}, {"evidence_too_large"}

    rows: dict[str, _MetricRow] = {}
    global_issues: set[str] = set()
    for raw_row in raw:
        if not isinstance(raw_row, Mapping):
            global_issues.add("invalid_metric_rows")
            continue
        key = _text(raw_row.get("metric_key"), limit=96)
        if key is None:
            global_issues.add("invalid_metric_key")
            continue
        if key in rows:
            global_issues.add("duplicate_metric_key")
            continue
        row = _MetricRow(metric_key=key)

        value = raw_row.get("value", _MISSING)
        valid_value = False
        if metric == "count":
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                row.value = value
                valid_value = True
        elif _finite_number(value):
            row.value = value
            valid_value = True
        if not valid_value:
            row.issues.add("invalid_metric_value")

        row.unit = _text(raw_row.get("unit"), limit=64)
        if row.unit is None:
            row.issues.add("invalid_metric_unit")
        row.denominator = _text(raw_row.get("denominator"), limit=64)
        if row.denominator is None:
            row.issues.add("invalid_metric_denominator")
        row.time = _json_token(raw_row.get("time", _MISSING))
        if row.time is None:
            row.issues.add("invalid_metric_time")
        row.extent = _json_token(raw_row.get("extent", _MISSING))
        if row.extent is None:
            row.issues.add("invalid_metric_extent")

        if raw_row.get("authoritative") is not True:
            row.issues.add("metric_not_authoritative")
        declared_metric = raw_row.get("metric", _MISSING)
        if declared_metric is not _MISSING and declared_metric != metric:
            row.issues.add("metric_kind_mismatch")
        rows[key] = row

    if global_issues:
        return {}, global_issues
    return rows, set()


def compute_metric_differences(
    left_rows: Sequence[Mapping[str, Any]] | None,
    right_rows: Sequence[Mapping[str, Any]] | None,
    *,
    metric: MetricKind,
) -> dict[str, Any]:
    """Compute ``right - left`` for caller-supplied authoritative metric rows.

    Rows are paired by ``metric_key`` and must explicitly agree on ``unit``,
    ``denominator``, ``time``, and ``extent``.  A missing side/value produces
    ``None`` (never zero).  Incompatible evidence refuses the numeric delta.
    """

    if metric not in {"count", "sum"}:
        raise ValueError("metric must be 'count' or 'sum'")

    left, left_issues = _parse_metric_rows(left_rows, metric)
    right, right_issues = _parse_metric_rows(right_rows, metric)
    global_issues = left_issues | right_issues
    if global_issues:
        return {
            "schema_version": METRIC_DIFFERENCES_SCHEMA,
            "metric": metric,
            "direction": "right_minus_left",
            "status": "unknown",
            "numeric_comparable": False,
            "reasons": _bounded_reasons(global_issues),
            "rows": [],
        }

    keys = sorted(set(left) | set(right))
    if not keys:
        return {
            "schema_version": METRIC_DIFFERENCES_SCHEMA,
            "metric": metric,
            "direction": "right_minus_left",
            "status": "unknown",
            "numeric_comparable": False,
            "reasons": ["no_metric_rows"],
            "rows": [],
        }

    output_rows: list[dict[str, Any]] = []
    all_reasons: set[str] = set()
    for key in keys:
        left_row = left.get(key)
        right_row = right.get(key)
        row_reasons: set[str] = set()
        delta: int | float | None = None

        if left_row is None:
            row_reasons.add("left_metric_missing")
        elif right_row is None:
            row_reasons.add("right_metric_missing")
        else:
            row_reasons |= left_row.issues | right_row.issues
            if not row_reasons:
                if left_row.unit != right_row.unit:
                    row_reasons.add("unit_mismatch")
                if left_row.denominator != right_row.denominator:
                    row_reasons.add("denominator_mismatch")
                if left_row.time != right_row.time:
                    row_reasons.add("time_mismatch")
                if left_row.extent != right_row.extent:
                    row_reasons.add("range_mismatch")
                if not row_reasons:
                    # Both values are known finite numbers here; no coercion or
                    # rounding is performed.
                    if left_row.value is None or right_row.value is None:
                        row_reasons.add("invalid_metric_value")
                    else:
                        delta = right_row.value - left_row.value

        if row_reasons & _METRIC_NOT_COMPARABLE_REASONS:
            row_status: ComparabilityStatus = "not_comparable"
        elif row_reasons:
            row_status = "unknown"
        else:
            row_status = "comparable"

        common = {
            "unit": left_row.unit if left_row and right_row and left_row.unit == right_row.unit else None,
            "denominator": (
                left_row.denominator
                if left_row and right_row and left_row.denominator == right_row.denominator
                else None
            ),
            "time": left_row.time if left_row and right_row and left_row.time == right_row.time else None,
            "extent": left_row.extent if left_row and right_row and left_row.extent == right_row.extent else None,
        }
        output_rows.append({
            "metric_key": key,
            "left": left_row.value if left_row else None,
            "right": right_row.value if right_row else None,
            "delta": delta,
            "status": row_status,
            "reasons": _bounded_reasons(row_reasons),
            **common,
        })
        all_reasons |= row_reasons

    if all_reasons & _METRIC_NOT_COMPARABLE_REASONS:
        status: ComparabilityStatus = "not_comparable"
    elif all_reasons:
        status = "unknown"
    else:
        status = "comparable"

    return {
        "schema_version": METRIC_DIFFERENCES_SCHEMA,
        "metric": metric,
        "direction": "right_minus_left",
        "status": status,
        "numeric_comparable": status == "comparable",
        "reasons": _bounded_reasons(all_reasons),
        "rows": output_rows,
    }


__all__ = [
    "COMPARABILITY_REASON_CODES",
    "METRIC_DIFFERENCES_SCHEMA",
    "METRIC_REASON_CODES",
    "ComparabilityStatus",
    "MetricKind",
    "compute_metric_differences",
    "evaluate_comparability",
]
