"""L5 goal-satisfaction projection for the harness evidence ladder.

This is not a second oracle. The authoritative five-state report is produced
once by ``evaluate_goal_satisfaction`` and persisted on ``map_product``; this
pure projection only normalizes that report into the harness's three-state
L5 vocabulary while preserving per-requirement facets and missing items.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

_MAX_FACETS = 8
_MAX_MISSING = 6


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _requirement_id(row: Dict[str, Any]) -> str:
    return _text(row.get("requirement_id") or row.get("id"), 64)


def _facets(requirements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in requirements[:_MAX_FACETS]:
        missing = [
            _text(item, 96)
            for item in (row.get("missing") or [])[:_MAX_MISSING]
            if item
        ]
        evidence_ids = row.get("evidence_ids")
        out.append({
            "requirement_id": _requirement_id(row),
            "kind": _text(row.get("kind"), 24),
            "verdict": _text(row.get("verdict") or "not_evaluated", 24),
            "missing": missing,
            "evidence_count": len(evidence_ids) if isinstance(evidence_ids, list) else 0,
        })
    return out


def _missing_items(goal: Dict[str, Any], requirements: List[Dict[str, Any]]) -> List[str]:
    seen = set()
    out: List[str] = []
    # Prefer the evaluator's global, requirement-prefixed missing summary;
    # per-row codes are the fallback for older/hand-built report shapes.
    raw_items = list(goal.get("missing_summary") or [])
    if not raw_items:
        for row in requirements:
            raw_items.extend(row.get("missing") or [])
    for item in raw_items:
        text = _text(item, 96)
        if text and text not in seen:
            seen.add(text)
            out.append(text)
        if len(out) >= _MAX_MISSING:
            break
    return out


def project_goal_satisfaction_l5(
    goal_report: Any,
    *,
    current_revision: Any = None,
    source_revision: Any = None,
) -> Dict[str, Any]:
    """Project the authoritative goal report onto three-state harness L5.

    Fail-closed rules: malformed/stale/unproven reports and satisfied reports
    without requirement evidence never pass. ``partial``, ``blocked`` and
    ``failed`` are honest L5 failures because the user goal is not satisfied.
    """
    goal = _dict(goal_report)
    verdict = _text(goal.get("verdict"), 24)
    base = {
        "verdict": verdict,
        "signal": _text(goal.get("signal"), 32),
        "evidence_source": "goal_satisfaction_report",
    }
    if not verdict:
        return {
            "status": "not_evaluated",
            "reason": "missing_goal_satisfaction_report",
            "missing": ["goal_satisfaction_report"],
            **base,
        }

    current_rev = _int_or_none(current_revision)
    source_rev = _int_or_none(source_revision)
    # A persisted report is a cross-generation trust boundary: revision proof
    # is mandatory, not merely checked when one side happens to be present.
    if source_rev is None or current_rev is None:
        return {
            "status": "not_evaluated",
            "reason": "unproven_goal_report_revision",
            "missing": ["goal_report_revision"],
            **base,
        }
    if source_rev != current_rev:
        return {
            "status": "not_evaluated",
            "reason": "stale_goal_satisfaction_report",
            "missing": ["current_goal_satisfaction"],
            **base,
        }

    requirements = _rows(goal.get("requirements"))
    facets = _facets(requirements)
    missing = _missing_items(goal, requirements)
    common = {**base, "facets": facets, "missing": missing}

    if verdict == "satisfied":
        fulfilled = [
            row for row in requirements
            if _text(row.get("verdict"), 24) == "fulfilled"
        ]
        # Do not second-guess the oracle's threshold semantics: ADR-0183 may
        # legitimately mark a contract satisfied below 100% fulfilment. The
        # projection only refuses evidence-less fulfilled rows at the trust boundary.
        evidence_complete = bool(fulfilled) and all(
            isinstance(row.get("evidence_ids"), list) and bool(row.get("evidence_ids"))
            for row in fulfilled
        )
        if not evidence_complete:
            return {
                "status": "not_evaluated",
                "reason": "goal_evidence_missing",
                **common,
                "missing": ["requirement_evidence"],
            }
        return {"status": "pass", "reason": "goal_satisfied", **common}

    if verdict in ("partial", "blocked", "failed"):
        return {
            "status": "fail",
            "reason": f"goal_{verdict}",
            **common,
        }

    if not missing:
        missing = ["goal_evidence"]
    return {
        "status": "not_evaluated",
        "reason": "insufficient_goal_evidence",
        **common,
        "missing": missing,
    }


__all__ = ["project_goal_satisfaction_l5"]
