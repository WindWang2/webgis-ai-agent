"""Read-only evaluation-evidence projections (ADR-0350).

Routes in this module only read the session plan and persisted cartographic
review. They never recompute the goal oracle, never mutate session state, and
fail closed to explicit ``not_evaluated`` rows when evidence is absent.

Scope annotation: both endpoints are ``session:read`` owner-surface reads.
``allow_anonymous_owner=True`` preserves the repository's anonymous owner-token
session model; ownership itself is still enforced by ``require_owned_session``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from app.core.scopes import require_scope
from app.models.db_model import Conversation
from app.schemas.eval_evidence_schema import (
    EvalEvidenceLevel,
    EvalEvidenceProduct,
    EvalEvidenceResponse,
    EvalEvidenceTurn,
    VisualRuleCheckView,
    VisualRuleEvidenceResponse,
)
from app.services.auth_history_bridge import require_owned_session
from app.services.session_data import session_data_manager
from app.services.session_plan import load_session_plan

router = APIRouter(tags=["Eval Evidence / 评估证据"])
logger = logging.getLogger(__name__)

_PASS_VALUES = {"pass", "passed", "passed_with_warnings", "fulfilled", "satisfied"}
_FAIL_VALUES = {"fail", "failed", "partial", "blocked"}


def _value(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _rows(value: Any) -> List[Any]:
    return list(value) if isinstance(value, list) else []


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalise_status(value: Any, *, partial_is_not_evaluated: bool = False) -> str:
    status = str(value or "not_evaluated")
    if status in _PASS_VALUES:
        return "pass"
    if status == "partial" and partial_is_not_evaluated:
        return "not_evaluated"
    if status in _FAIL_VALUES or status.startswith("failed"):
        return "fail"
    return "not_evaluated"


def _bounded_strings(values: Iterable[Any], *, limit: int = 8, length: int = 160) -> List[str]:
    out: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text[:length])
        if len(out) >= limit:
            break
    return out


def _step_evidence_refs(step: Any) -> List[str]:
    refs: List[str] = []
    for entry in _rows(_value(step, "evidence", [])):
        ref = str(_value(entry, "ref", "") or "").strip()
        if ref:
            refs.append(ref)
    return refs


def _execution_projection(steps: List[Any], *, turn_id: str = "") -> Dict[str, Any]:
    relevant = [
        step for step in steps
        if not turn_id or str(_value(step, "turn_id", "") or "") == turn_id
    ]
    if not relevant:
        return {
            "status": "not_evaluated",
            "evaluated": False,
            "reason": "step_evidence_absent",
            "missing": ["turn_steps" if turn_id else "session_plan_steps"],
            "evidence_refs": [],
            "details": {"steps_total": 0, "steps_failed": 0},
        }
    refs = _bounded_strings(
        ref for step in relevant for ref in _step_evidence_refs(step)
    )
    failed = [step for step in relevant if str(_value(step, "status", "")) == "failed"]
    unfinished = [
        step for step in relevant
        if str(_value(step, "status", "")) not in {"succeeded", "failed", "skipped"}
    ]
    details = {
        "steps_total": len(relevant),
        "steps_failed": len(failed),
        "steps_with_evidence": sum(1 for step in relevant if _step_evidence_refs(step)),
    }
    if failed:
        return {
            "status": "fail",
            "evaluated": True,
            "reason": "step_failed",
            "missing": [],
            "evidence_refs": refs,
            "details": details,
        }
    if unfinished:
        return {
            "status": "not_evaluated",
            "evaluated": False,
            "reason": "step_terminal_evidence_missing",
            "missing": ["step_terminal_evidence"],
            "evidence_refs": refs,
            "details": details,
        }
    if not refs:
        return {
            "status": "not_evaluated",
            "evaluated": False,
            "reason": "step_evidence_refs_missing",
            "missing": ["step_evidence_refs"],
            "evidence_refs": [],
            "details": details,
        }
    return {
        "status": "pass",
        "evaluated": True,
        "reason": "step_evidence_present",
        "missing": [],
        "evidence_refs": refs,
        "details": details,
    }


def _turn_projections(steps: List[Any]) -> List[EvalEvidenceTurn]:
    grouped: Dict[str, List[Any]] = {}
    for step in steps:
        turn = str(_value(step, "turn_id", "") or "")
        if turn:
            grouped.setdefault(turn, []).append(step)
    rows: List[EvalEvidenceTurn] = []
    for turn, items in list(grouped.items())[-8:]:
        projection = _execution_projection(items)
        refs = _bounded_strings(
            ref for step in items for ref in _step_evidence_refs(step)
        )
        rows.append(EvalEvidenceTurn(
            turn_id=turn,
            status=projection["status"],
            steps_total=len(items),
            steps_succeeded=sum(1 for step in items if str(_value(step, "status", "")) == "succeeded"),
            steps_failed=sum(1 for step in items if str(_value(step, "status", "")) == "failed"),
            steps_with_evidence=sum(1 for step in items if _step_evidence_refs(step)),
            missing=list(projection["missing"]),
            evidence_refs=refs,
        ))
    return rows


def _level(
    key: str,
    level: int,
    projection: Dict[str, Any],
) -> EvalEvidenceLevel:
    return EvalEvidenceLevel(
        key=key,
        level=level,
        status=projection.get("status", "not_evaluated"),
        evaluated=bool(projection.get("evaluated")),
        reason=str(projection.get("reason") or ""),
        missing=_bounded_strings(projection.get("missing") or [], limit=6),
        evidence_refs=_bounded_strings(projection.get("evidence_refs") or [], limit=8),
        details=dict(projection.get("details") or {}),
    )


def _review_projection(
    cartography: Dict[str, Any],
    *,
    current_generation: bool,
) -> List[EvalEvidenceLevel]:
    if not cartography:
        absent = {
            "status": "not_evaluated", "evaluated": False,
            "reason": "cartographic_review_absent", "missing": ["cartographic_review"],
            "evidence_refs": [], "details": {},
        }
        return [
            _level("map_state_validity", 2, absent),
            _level("cartographic_structural_validity", 3, absent),
            _level("cartographic_quality", 4, absent),
        ]
    if not current_generation:
        stale = {
            "status": "not_evaluated", "evaluated": False,
            "reason": "stale_cartographic_review",
            "missing": ["current_generation_evidence"],
            "evidence_refs": ["map_state:_cartographic_review"],
            "details": {},
        }
        return [
            _level("map_state_validity", 2, stale),
            _level("cartographic_structural_validity", 3, stale),
            _level("cartographic_quality", 4, stale),
        ]
    refs = ["map_state:_cartographic_review"]
    evaluated = bool(cartography.get("evaluated")) and bool(cartography.get("trusted"))
    runtime_status = _normalise_status(cartography.get("runtime_status"))
    desired_review = cartography.get("desired_review") if isinstance(cartography.get("desired_review"), dict) else {}
    if not evaluated:
        runtime_status = "not_evaluated"
        structural_status = "not_evaluated"
        quality_status = "not_evaluated"
    else:
        structural_status = (
            "pass" if desired_review.get("passed") is True
            else "fail" if cartography.get("desired_status") == "fail"
            else "not_evaluated"
        )
        feedback = cartography.get("feedback") if isinstance(cartography.get("feedback"), dict) else {}
        if feedback.get("overall_status") == "fail":
            quality_status = "fail"
        elif cartography.get("passed") is True:
            quality_status = "pass"
        else:
            quality_status = _normalise_status(
                cartography.get("status"), partial_is_not_evaluated=True,
            )
    common = {"evidence_refs": refs, "missing": []}
    return [
        _level("map_state_validity", 2, {
            "status": runtime_status,
            "evaluated": evaluated and runtime_status != "not_evaluated",
            "reason": str(cartography.get("termination_reason") or "runtime_status"),
            **common,
            "details": {"runtime_status": cartography.get("runtime_status")},
        }),
        _level("cartographic_structural_validity", 3, {
            "status": structural_status,
            "evaluated": structural_status in {"pass", "fail"},
            "reason": "desired_review_passed" if structural_status == "pass" else str(cartography.get("desired_status") or "not_evaluated"),
            **common,
            "details": {"desired_status": cartography.get("desired_status")},
        }),
        _level("cartographic_quality", 4, {
            "status": quality_status,
            "evaluated": quality_status in {"pass", "fail"},
            "reason": str(cartography.get("status") or "not_evaluated"),
            **common,
            "details": {
                "status": cartography.get("status"),
                "feedback_overall_status": (
                    cartography.get("feedback", {}).get("overall_status")
                    if isinstance(cartography.get("feedback"), dict) else None
                ),
            },
        }),
    ]


def _goal_projection(
    map_product: Dict[str, Any],
    *,
    current_revision: Any = None,
    l4_anchor_passed: bool = False,
) -> EvalEvidenceLevel:
    source_revision = _int_or_none(map_product.get("checked_revision"))
    report = map_product.get("goal_satisfaction") if isinstance(map_product.get("goal_satisfaction"), dict) else None
    if report is not None:
        from app.lib.harness.goal_verification import project_goal_satisfaction_l5

        projection = project_goal_satisfaction_l5(
            report,
            current_revision=current_revision,
            source_revision=source_revision,
        )
    else:
        # Never trust the derived goal_verification projection as a substitute
        # for the authoritative ADR-0183 report: it is a second-hand snapshot
        # and cannot prove row-level evidence_ids by itself.
        projection = {
            "status": "not_evaluated", "reason": "goal_satisfaction_absent",
            "missing": ["goal_satisfaction"], "facets": [],
        }
    if projection.get("status") == "pass" and not l4_anchor_passed:
        projection = {
            **projection,
            "status": "not_evaluated",
            "reason": "l4_anchor_not_passed",
        }
    return _level("goal_satisfaction", 5, {
        "status": projection.get("status", "not_evaluated"),
        "evaluated": projection.get("status") in {"pass", "fail"},
        "reason": projection.get("reason", ""),
        "missing": projection.get("missing") or [],
        "evidence_refs": ["session_plan:gis_chapter.map_product"],
        "details": {"facets": list(projection.get("facets") or [])[:8]},
    })


def _rule_visual_row(cartography: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rows = cartography.get("visual_evidence") if isinstance(cartography.get("visual_evidence"), list) else []
    for row in reversed(rows):
        if isinstance(row, dict) and row.get("source") == "rule_visual_judge":
            return row
    return None


def _product_ref(cartography: Dict[str, Any]) -> str:
    return str(
        cartography.get("mapspec_fingerprint")
        or cartography.get("reported_fingerprint")
        or ""
    ).strip()


def _trusted_product_ref(cartography: Dict[str, Any]) -> str:
    # ``reported_fingerprint`` is transport evidence and can prove neither the
    # generation nor freshness. Only the harness re-read fingerprint is trusted.
    return str(cartography.get("mapspec_fingerprint") or "").strip()


def _is_current_product(cartography: Dict[str, Any], current_fingerprint: str) -> bool:
    trusted_ref = _trusted_product_ref(cartography)
    return bool(
        trusted_ref
        and current_fingerprint
        and trusted_ref == current_fingerprint
    )


def _product_projection(
    cartography: Dict[str, Any],
    *,
    current_fingerprint: str,
) -> List[EvalEvidenceProduct]:
    if not cartography:
        return []
    if not _is_current_product(cartography, current_fingerprint):
        return [EvalEvidenceProduct(
            product_ref=current_fingerprint or "current",
            status="not_evaluated",
            missing=["current_generation_evidence"],
        )]
    scores = cartography.get("runtime_eval_scores") if isinstance(cartography.get("runtime_eval_scores"), dict) else {}
    row = _rule_visual_row(cartography) or {}
    missing: List[str] = []
    if row.get("status") != "evaluated":
        missing.append("rule_visual_evidence")
    product_ref = _product_ref(cartography) or "current"
    return [EvalEvidenceProduct(
        product_ref=product_ref,
        status=str(cartography.get("status") or "not_evaluated"),
        visual_slice_evaluated=(
            bool(scores.get("visual_slice_evaluated"))
            or row.get("status") == "evaluated"
        ),
        normalization_cap_lifted=bool(scores.get("normalization_cap_lifted")),
        total_score=(
            float(scores["total_score"])
            if isinstance(scores.get("total_score"), (int, float)) and not isinstance(scores.get("total_score"), bool)
            else None
        ),
        total_score_max=(
            float(scores["total_score_max"])
            if isinstance(scores.get("total_score_max"), (int, float)) and not isinstance(scores.get("total_score_max"), bool)
            else None
        ),
        missing=missing,
    )]


async def _current_mapspec_fingerprint(session_id: str) -> str:
    """Read the authoritative current MapSpec fingerprint (never a review oracle)."""
    try:
        from app.lib.cartography.quality_loop import cartographic_fingerprint
        from app.services.mapspec_store import mapspec_store

        mapspec = await mapspec_store.get_mapspec(session_id)
        if not isinstance(mapspec, dict):
            return ""
        return str(cartographic_fingerprint(mapspec) or "")
    except Exception:  # noqa: BLE001 — freshness proof absent = fail closed
        logger.debug("eval-evidence current mapspec fingerprint unavailable", exc_info=True)
        return ""


async def _load_eval_inputs(session_id: str) -> tuple[Any, Dict[str, Any], Dict[str, Any], str]:
    plan = await load_session_plan(session_id)
    map_state = await session_data_manager.get_map_state(session_id)
    if not isinstance(map_state, dict):
        map_state = {}
    review = map_state.get("_cartographic_review")
    current_fingerprint = await _current_mapspec_fingerprint(session_id)
    return (
        plan,
        review if isinstance(review, dict) else {},
        map_state,
        current_fingerprint,
    )


def _map_product(plan: Any) -> Dict[str, Any]:
    chapter = _value(plan, "gis_chapter", None)
    if not isinstance(chapter, dict):
        return {}
    block = chapter.get("map_product")
    return block if isinstance(block, dict) else {}


def build_eval_evidence_response(
    session_id: str,
    plan: Any,
    review: Dict[str, Any],
    *,
    map_state: Optional[Dict[str, Any]] = None,
    current_fingerprint: str = "",
    turn_id: str = "",
) -> EvalEvidenceResponse:
    """Assemble the bounded read model from plan + persisted review facts."""
    cartography = review.get("cartography") if isinstance(review.get("cartography"), dict) else {}
    steps = _rows(_value(plan, "steps", [])) if plan is not None else []
    execution = _execution_projection(steps, turn_id=turn_id)
    levels = [_level("execution_validity", 1, execution)]
    if turn_id:
        # The persisted review/goal report is product-generation scoped. A
        # turn query must not relabel those current-product facts as evidence
        # for an older turn; fail closed until per-turn snapshots exist.
        absent_cartography = {
            "status": "not_evaluated", "evaluated": False,
            "reason": "turn_scoped_cartographic_evidence_absent",
            "missing": ["turn_scoped_cartographic_evidence"],
            "evidence_refs": [], "details": {},
        }
        levels.extend([
            _level("map_state_validity", 2, absent_cartography),
            _level("cartographic_structural_validity", 3, absent_cartography),
            _level("cartographic_quality", 4, absent_cartography),
            _level("goal_satisfaction", 5, {
                "status": "not_evaluated", "evaluated": False,
                "reason": "turn_scoped_goal_evidence_absent",
                "missing": ["turn_scoped_goal_evidence"],
                "evidence_refs": [], "details": {},
            }),
        ])
    else:
        current_generation = _is_current_product(cartography, current_fingerprint)
        current_revision = _int_or_none((map_state or {}).get("_cartographic_mutation_revision"))
        levels.extend(_review_projection(
            cartography,
            current_generation=current_generation,
        ))
        levels.append(_goal_projection(
            _map_product(plan),
            current_revision=current_revision,
            l4_anchor_passed=(
                current_generation and cartography.get("passed") is True
            ),
        ))
    return EvalEvidenceResponse(
        session_id=session_id,
        granularity="turn" if turn_id else "product",
        turn_id=turn_id or None,
        levels=levels,
        turns=_turn_projections(steps),
        products=_product_projection(
            cartography,
            current_fingerprint=current_fingerprint,
        ),
    )


@router.get(
    "/sessions/{session_id}/eval-evidence",
    response_model=EvalEvidenceResponse,
)
async def get_eval_evidence(
    session_id: str,
    turn_id: str = Query(default="", max_length=128),
    _scope: dict = Depends(require_scope("session:read", allow_anonymous_owner=True)),
    _conv: Conversation = Depends(require_owned_session),
) -> EvalEvidenceResponse:
    """Session evaluation evidence ladder plus bounded turn/product summaries."""
    plan, review, map_state, current_fingerprint = await _load_eval_inputs(session_id)
    turn = turn_id.strip()[:128]
    return build_eval_evidence_response(
        session_id,
        plan,
        review,
        map_state=map_state,
        current_fingerprint=current_fingerprint,
        turn_id=turn,
    )


@router.get(
    "/sessions/{session_id}/eval-evidence/visual/{product_ref}",
    response_model=VisualRuleEvidenceResponse,
)
async def get_visual_rule_evidence(
    session_id: str,
    product_ref: str = Path(max_length=128),
    _scope: dict = Depends(require_scope("session:read", allow_anonymous_owner=True)),
    _conv: Conversation = Depends(require_owned_session),
) -> VisualRuleEvidenceResponse:
    """Per-check deterministic visual-rule evidence for the current product."""
    _plan, review, _map_state, current_fingerprint = await _load_eval_inputs(session_id)
    cartography = review.get("cartography") if isinstance(review.get("cartography"), dict) else {}
    canonical_ref = _product_ref(cartography)
    if not canonical_ref or (product_ref != "current" and product_ref != canonical_ref):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "EVAL_PRODUCT_NOT_FOUND",
                "message": "No evaluation evidence exists for the requested product ref.",
            },
        )
    if not _is_current_product(cartography, current_fingerprint):
        response_ref = (
            current_fingerprint
            if product_ref == "current" and current_fingerprint
            else canonical_ref
        )
        return VisualRuleEvidenceResponse(
            session_id=session_id,
            product_ref=response_ref,
            status="not_evaluated",
            reason="stale_visual_rule_evidence",
            missing=["current_generation_evidence"],
            visual_slice_evaluated=False,
            normalization_cap_lifted=False,
        )
    scores = cartography.get("runtime_eval_scores") if isinstance(cartography.get("runtime_eval_scores"), dict) else {}
    row = _rule_visual_row(cartography)
    if row is None:
        return VisualRuleEvidenceResponse(
            session_id=session_id,
            product_ref=canonical_ref,
            status="not_evaluated",
            reason="missing_visual_rule_evidence",
            missing=["rule_visual_evidence"],
            visual_slice_evaluated=False,
            normalization_cap_lifted=bool(scores.get("normalization_cap_lifted")),
        )
    checks = []
    for check in (row.get("rule_checks") or [])[:8]:
        if not isinstance(check, dict):
            continue
        checks.append(VisualRuleCheckView(
            check_id=str(check.get("check_id") or ""),
            status=_normalise_status(check.get("status")),
            metric=dict(check.get("metric") or {}),
            threshold=dict(check.get("threshold") or {}),
            detail=str(check.get("detail") or "")[:160],
            missing=_bounded_strings(check.get("missing") or [], limit=6),
        ))
    status = "evaluated" if row.get("status") == "evaluated" else "not_evaluated"
    return VisualRuleEvidenceResponse(
        session_id=session_id,
        product_ref=canonical_ref,
        source=str(row.get("source") or "rule_visual_judge"),
        status=status,
        reason=str(row.get("reason") or ("visual_rules_determinate" if status == "evaluated" else "missing_visual_rule_evidence")),
        score_20_max=(
            float(row["score_20_max"])
            if isinstance(row.get("score_20_max"), (int, float)) and not isinstance(row.get("score_20_max"), bool)
            else None
        ),
        missing=_bounded_strings(row.get("missing") or [], limit=6),
        visual_slice_evaluated=(
            bool(scores.get("visual_slice_evaluated")) or status == "evaluated"
        ),
        normalization_cap_lifted=bool(scores.get("normalization_cap_lifted")),
        checks=checks,
    )
