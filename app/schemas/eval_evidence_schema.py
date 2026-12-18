"""Evaluation-evidence API response contracts (ADR-0350).

The payloads are bounded projections of already persisted evaluation facts.
They never ask the API process to re-evaluate cartography or goal satisfaction.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

EvalStatus = Literal["pass", "fail", "not_evaluated"]
VisualEvalStatus = Literal["evaluated", "not_evaluated"]


class EvalEvidenceLevel(BaseModel):
    """One rung of the evaluation-evidence ladder."""

    key: str
    level: int
    status: EvalStatus
    evaluated: bool
    reason: str = ""
    missing: List[str] = Field(default_factory=list)
    evidence_refs: List[str] = Field(default_factory=list)
    details: Dict[str, Any] = Field(default_factory=dict)


class EvalEvidenceTurn(BaseModel):
    """Bounded execution-evidence projection for one plan turn."""

    turn_id: str
    status: EvalStatus
    steps_total: int = 0
    steps_succeeded: int = 0
    steps_failed: int = 0
    steps_with_evidence: int = 0
    missing: List[str] = Field(default_factory=list)
    evidence_refs: List[str] = Field(default_factory=list)


class EvalEvidenceProduct(BaseModel):
    """Current cartographic product evidence summary."""

    product_ref: str
    status: str = "not_evaluated"
    visual_slice_evaluated: bool = False
    normalization_cap_lifted: bool = False
    total_score: Optional[float] = None
    total_score_max: Optional[float] = None
    missing: List[str] = Field(default_factory=list)


class EvalEvidenceResponse(BaseModel):
    """Session evaluation evidence grouped by level, turn, and product."""

    schema_version: Literal["eval_evidence.v1"] = "eval_evidence.v1"
    session_id: str
    granularity: Literal["product", "turn"] = "product"
    turn_id: Optional[str] = None
    levels: List[EvalEvidenceLevel] = Field(default_factory=list)
    turns: List[EvalEvidenceTurn] = Field(default_factory=list)
    products: List[EvalEvidenceProduct] = Field(default_factory=list)


class VisualRuleCheckView(BaseModel):
    """One deterministic visual-rule check result."""

    check_id: str
    status: EvalStatus
    metric: Dict[str, Any] = Field(default_factory=dict)
    threshold: Dict[str, Any] = Field(default_factory=dict)
    detail: str = ""
    missing: List[str] = Field(default_factory=list)


class VisualRuleEvidenceResponse(BaseModel):
    """Rule-based visual evaluation for one product generation."""

    schema_version: Literal["visual_rule_evidence.v1"] = "visual_rule_evidence.v1"
    session_id: str
    product_ref: str
    source: str = "rule_visual_judge"
    status: VisualEvalStatus = "not_evaluated"
    reason: str = "missing_visual_rule_evidence"
    score_20_max: Optional[float] = None
    missing: List[str] = Field(default_factory=list)
    visual_slice_evaluated: bool = False
    normalization_cap_lifted: bool = False
    checks: List[VisualRuleCheckView] = Field(default_factory=list)
