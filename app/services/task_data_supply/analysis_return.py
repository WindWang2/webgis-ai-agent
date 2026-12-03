"""WP08 supply-result return, typed gaps, and bounded repair.

This module only projects existing supply plans/refs into the existing workflow
runtime. It does not own a second planner, catalog, analysis engine, or receipt
store: parent receipts are ordinary SessionStore refs and repair reuses
``build_supply_plan`` output supplied by the caller.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

from app.services.artifact_registry import probe_ref
from app.services.session_data_protocol import get_session_store
from app.services.task_data_supply.supply_plan import (
    PLAN_ACTION_ACQUIRE,
    PLAN_ACTION_USE_BOUND,
    SupplyPlan,
    SupplyPlanner,
    _bounded_fetch_evidence,
    reuse_verified_compatible_steps,
)

RETURN_SCHEMA = "task-supply-return-v1"
RETURN_ALIAS_PREFIX = "task-supply-return:"
MAX_REPAIR_ROLES = 4
MAX_REPAIR_DEPTH = 1

GAP_MISSING_REF = "SUPPLY_GAP_MISSING_REF"
GAP_REF_UNAVAILABLE = "SUPPLY_GAP_REF_UNAVAILABLE"
GAP_VERIFICATION_FAILED = "SUPPLY_GAP_VERIFICATION_FAILED"
GAP_FAILED = "SUPPLY_GAP_FAILED"
GAP_PARTIAL = "SUPPLY_GAP_PARTIAL"
GAP_ACCEPTED = "SUPPLY_GAP_ACCEPTED"
GAP_UNQUALIFIED = "SUPPLY_GAP_UNQUALIFIED"


def _numeric_required(plan: SupplyPlan, role: str) -> bool:
    item = plan.requirement.item(role)
    return bool(item and "numeric_stats" in item.consumption_methods)


async def create_parent_receipt(session_id: str, plan: SupplyPlan) -> str:
    """Create one bounded, independently read-back parent receipt per plan."""
    store = get_session_store()
    alias = f"{RETURN_ALIAS_PREFIX}{plan.plan_id}"
    payload = {
        "schema": RETURN_SCHEMA,
        "plan_id": plan.plan_id,
        "requirement_id": plan.requirement.requirement_id,
        "state": plan.state,
        "created_at": time.time(),
        "roles": [step.to_bounded_dict() for step in plan.steps[:16]],
    }
    existing = await store.resolve_alias(session_id, alias)
    if existing != alias:
        current = await store.get(session_id, existing)
        if (isinstance(current, dict)
                and current.get("schema") == RETURN_SCHEMA
                and current.get("plan_id") == plan.plan_id
                and current.get("state") == payload["state"]
                and current.get("roles") == payload["roles"]):
            return existing
        if isinstance(current, dict):
            await store.delete_ref(session_id, existing)
    ref = await store.store(session_id, payload, prefix="task-supply-return")
    stored = await store.get(session_id, ref)
    if (not isinstance(stored, dict)
            or stored.get("schema") != RETURN_SCHEMA
            or stored.get("plan_id") != plan.plan_id
            or len(stored.get("roles") or []) != len(payload["roles"])):
        raise ValueError("SUPPLY_PARENT_RECEIPT_VERIFICATION_FAILED")
    await store.set_alias(session_id, ref, alias)
    return ref


async def build_analysis_return(
    session_id: str,
    plan: SupplyPlan,
    *,
    owner_scope: str = "",
    bind_workflow: bool = False,
) -> Dict[str, Any]:
    """Project real supply refs/evidence into a bounded analysis-input return."""
    parent_receipt_ref = await create_parent_receipt(session_id, plan)
    store = get_session_store()
    roles: List[Dict[str, Any]] = []
    gaps: List[Dict[str, str]] = []

    for step in plan.steps[:16]:
        role_gaps: List[Dict[str, str]] = []
        ref = str(step.receipt_ref or "")
        descriptor = None
        if not ref:
            role_gaps.append({"role": step.role, "code": GAP_MISSING_REF})
        else:
            descriptor = await probe_ref(
                session_id, ref, session_data_manager=store,
            )
            if descriptor is None:
                role_gaps.append({"role": step.role, "code": GAP_REF_UNAVAILABLE})
        verification = step.fetch_evidence.get("verification")
        if isinstance(verification, dict) and verification.get("ok") is False:
            role_gaps.append({"role": step.role, "code": GAP_VERIFICATION_FAILED})
        if step.outcome == "failed":
            role_gaps.append({"role": step.role, "code": GAP_FAILED})
        partial = (
            step.outcome == "partial"
            or bool(step.accepted_gap)
            or step.fetch_evidence.get("pagination_complete") is False
        )
        if partial:
            role_gaps.append({"role": step.role, "code": GAP_PARTIAL})
        if step.accepted_gap:
            role_gaps.append({"role": step.role, "code": GAP_ACCEPTED})
        if _numeric_required(plan, step.role) and not step.numeric_stats_qualified:
            role_gaps.append({"role": step.role, "code": GAP_UNQUALIFIED})

        ready = (
            step.outcome == "completed"
            and bool(ref)
            and descriptor is not None
            and not partial
            and not (isinstance(verification, dict) and verification.get("ok") is False)
            and (not _numeric_required(plan, step.role) or step.numeric_stats_qualified)
        )
        status = "ready" if ready else "partial" if ref and descriptor is not None else "missing"
        roles.append({
            "role": step.role,
            "status": status,
            "outcome": step.outcome,
            "receipt_ref": ref,
            "rows_written": step.rows_written,
            "coverage_verdict": step.coverage_verdict,
            "accepted_gap": bool(step.accepted_gap),
            "numeric_stats_qualified": bool(step.numeric_stats_qualified),
            "fetch_evidence": _bounded_fetch_evidence(step.fetch_evidence),
            "gaps": role_gaps[:8],
        })
        gaps.extend(role_gaps)

    supply_ready = bool(roles) and all(row["status"] == "ready" for row in roles)
    analysis_ready = supply_ready and not any(
        gap["code"] == GAP_UNQUALIFIED for gap in gaps
    )
    partial_ready = (not supply_ready) and any(
        row["status"] in ("ready", "partial") for row in roles
    )
    bindings: List[Dict[str, Any]] = []
    if bind_workflow and owner_scope:
        from app.services.workflow_runtime.service import get_service

        runtime = get_service()
        for row in roles:
            if row["status"] != "ready":
                continue
            bound = await runtime.record_role_result(
                session_id,
                role=row["role"],
                bound_ref=row["receipt_ref"],
                owner_scope=owner_scope,
            )
            if bound:
                bindings.append({"role": row["role"], "result": bound})

    return {
        "schema": RETURN_SCHEMA,
        "plan_id": plan.plan_id,
        "requirement_id": plan.requirement.requirement_id,
        "parent_receipt_ref": parent_receipt_ref,
        "supply_ready": supply_ready,
        "analysis_ready": analysis_ready,
        "partial_ready": partial_ready,
        "roles": roles,
        "typed_gaps": gaps[:32],
        "workflow_bindings": bindings[:16],
    }


async def build_repair_plan(
    previous: SupplyPlan,
    current: SupplyPlan,
    *,
    session_id: str,
    parent_receipt_ref: str = "",
    max_repair_roles: int = MAX_REPAIR_ROLES,
) -> SupplyPlan:
    """Apply one bounded automatic repair generation to an existing plan."""
    if previous.repair_depth >= MAX_REPAIR_DEPTH:
        raise ValueError("SUPPLY_REPAIR_DEPTH_EXCEEDED: automatic repair is limited to one generation")
    cap = max(1, min(int(max_repair_roles), MAX_REPAIR_ROLES))
    previous_by_role = {step.role: step for step in previous.steps}
    repair_roles = [
        step.role for step in current.steps
        if step.action in (PLAN_ACTION_ACQUIRE, PLAN_ACTION_USE_BOUND)
        and (
            step.role not in previous_by_role
            or previous_by_role[step.role].outcome in ("failed", "pending")
            or (
                previous_by_role[step.role].outcome == "partial"
                and not previous_by_role[step.role].accepted_gap
            )
        )
    ]
    if not repair_roles:
        raise ValueError("SUPPLY_REPAIR_NO_GAPS: no repairable supply roles remain")
    if len(repair_roles) > cap:
        raise ValueError(
            f"SUPPLY_REPAIR_SCOPE_TOO_LARGE: {len(repair_roles)} roles exceed cap {cap}"
        )

    current.parent_plan_id = previous.plan_id
    current.parent_receipt_ref = parent_receipt_ref or await create_parent_receipt(
        session_id, previous,
    )
    current.repair_depth = previous.repair_depth + 1
    current.repair_roles = repair_roles[:cap]
    await reuse_verified_compatible_steps(
        previous, current, session_id=session_id,
    )
    store = get_session_store()
    for step in current.steps:
        if step.role in current.repair_roles:
            step.outcome = "pending"
            step.receipt_ref = ""
            step.rows_written = None
            step.fetch_evidence = {}
            continue
        if step.receipt_ref and await probe_ref(
            session_id, step.receipt_ref, session_data_manager=store,
        ) is None:
            step.outcome = "pending"
            step.receipt_ref = ""
            step.rows_written = None
            step.fetch_evidence = {}
    SupplyPlanner()._refresh_state(current)
    return current


__all__ = [
    "RETURN_SCHEMA", "MAX_REPAIR_ROLES", "MAX_REPAIR_DEPTH",
    "GAP_MISSING_REF", "GAP_REF_UNAVAILABLE", "GAP_VERIFICATION_FAILED",
    "GAP_FAILED", "GAP_PARTIAL", "GAP_ACCEPTED", "GAP_UNQUALIFIED",
    "create_parent_receipt", "build_analysis_return", "build_repair_plan",
]
