"""Cartography remediation 服务面（GOAL-20261129-04 WP3）。

把 #2295 只读验收报告的 finding 编译成**可预览、可安全应用、可撤销**的
修复事务（“发现一个真实问题 → 可解释修复”的闭环）：

- **plan**：验收报告 + 锁面 → :func:`app.lib.cartography.remediation_planning.
  build_remediation_plan`（纯函数）→ 提案持久化（``map_state
  ["_remediation_plans"]`` ≤4 FIFO，读改写经存储层原子更新）；
- **preview**：组件类候选的确定性 patch 派生（注册表 allowed_positions
  词表内选空闲槽位）+ before/after 作用域投影。零持久修改；
- **apply**：显式 approved 门（requires_user 候选）+ 提案新鲜度门
  （base_revision ≠ current → 409 plan_stale）+ 逐候选 CAS
  （``expected_revision`` + 幂等 ``mutation_id = remed:{plan}:{cand}``）
  + apply 时锁重查（user-wins，拒绝不回滚）+ 顺序执行、首败即停并如实
  报部分状态。全部提交 origin="agent" —— 复用既有 agent undo 撤销点
  （指纹变化即记录），**不**用 user origin 绕用户锁；
- **reject**：用户否决入账（``_remediation_decisions`` ≤16），下一轮
  plan 对同一 finding_id 如实标注 ``previously_rejected``。

不重建任何权威：mutation 经既有 registry/lifecycle；运行时恢复经既有
``run_runtime_repair``（预算/锁/CAS 内部自理）；验收 diff 经既有
``diff_acceptance_reports``。导出类候选的执行在 WP4 接线
（``SUPPORTED_APPLY_KINDS`` 封闭词表，词表外 typed 拒绝）。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

#: 提案/决策存储键（map_state；与 visual-repair 提案存储**分键** —— FIFO
#: 与决策语义不同，不混桶）。
PLAN_STORE_KEY = "_remediation_plans"
DECISIONS_STORE_KEY = "_remediation_decisions"
MAX_PLANS = 4
MAX_DECISIONS = 16

#: 本服务可执行执行的候选 kind 封闭词表（WP4 接线 export_then_verify）。
SUPPORTED_APPLY_KINDS = (
    "component_placement",
    "component_upsert",
    "runtime_presentation_restore",
    "export_then_verify",
)

#: 投影格式条目词 → webgis_map_export 导出格式（浏览器链词不在服务端
#: 导出面 —— typed 拒绝，不冒充）。
_EXPORT_FMT_BY_WORD = {
    "canvas_png": "png",
    "vector_svg": "svg",
    "vector_pdf": "pdf",
}

_DECISION_APPROVED = "approved"
_DECISION_REJECTED = "rejected"


class RemediationServiceError(Exception):
    """typed 服务错误（code / message / status_code；REST 与 Pi 共用）。"""

    def __init__(self, code: str, message: str, *, status_code: int = 422,
                 details: Optional[Dict[str, object]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


@asynccontextmanager
async def _decision_lock(session_id: str):
    """plan/apply/reject 决策锁：锁不可用 → 503（对齐 visual_repairs 语义）。"""
    from app.services.distributed_lock import (
        LockContentionError,
        LockDegradedError,
        LockLostError,
        session_lock,
    )

    try:
        async with session_lock("remediation-decision:" + session_id):
            yield
    except (LockContentionError, LockDegradedError, LockLostError):
        raise RemediationServiceError(
            "SESSION_LOCK_UNAVAILABLE",
            "session lock temporarily unavailable; state unchanged",
            status_code=503,
        ) from None


# ═════════════════════════════════════════════════════════════════════
# 存储（提案 ≤4 FIFO + 决策 ≤16；读改写经存储层原子更新）
# ═════════════════════════════════════════════════════════════════════


async def _save_plan(session_id: str, plan: Dict[str, object]) -> bool:
    from app.services.session_data import session_data_manager
    from app.services.session_state_atomic import atomic_update_state

    def _update(snapshot):
        raw = snapshot.get(PLAN_STORE_KEY)
        entries = [p for p in raw if isinstance(p, dict)] \
            if isinstance(raw, list) else []
        pid = str(plan.get("plan_id") or "")
        entries = [p for p in entries
                   if str(p.get("plan_id") or "") != pid]
        entries.append(plan)
        while len(entries) > MAX_PLANS:
            entries.pop(0)
        return {PLAN_STORE_KEY: entries}

    try:
        committed = await atomic_update_state(
            session_data_manager, session_id, [PLAN_STORE_KEY], _update)
        return committed is not None
    except Exception:  # noqa: BLE001 — 存储失败 = plan 失败（typed 上抛面）
        logger.warning("[Remediation] save plan failed", exc_info=True)
        return False


async def _load_plan(session_id: str, plan_id: str) -> Optional[Dict[str, object]]:
    from app.services.session_data import session_data_manager

    try:
        raw = await session_data_manager.get_map_state(session_id)
        plans = (raw or {}).get(PLAN_STORE_KEY)
        if not isinstance(plans, list):
            return None
        for p in plans:
            if isinstance(p, dict) and str(
                    p.get("plan_id") or "") == str(plan_id or ""):
                return p
        return None
    except Exception:  # noqa: BLE001 — 诚实缺席
        return None


async def _record_decision(session_id: str, entry: Dict[str, object]) -> bool:
    from app.services.session_data import session_data_manager
    from app.services.session_state_atomic import atomic_update_state

    def _update(snapshot):
        raw = snapshot.get(DECISIONS_STORE_KEY)
        entries = [d for d in raw if isinstance(d, dict)] \
            if isinstance(raw, list) else []
        pid = str(entry.get("plan_id") or "")
        entries = [d for d in entries if str(d.get("plan_id") or "") != pid]
        entries.append(entry)
        while len(entries) > MAX_DECISIONS:
            entries.pop(0)
        return {DECISIONS_STORE_KEY: entries}

    try:
        committed = await atomic_update_state(
            session_data_manager, session_id, [DECISIONS_STORE_KEY], _update)
        return committed is not None
    except Exception:  # noqa: BLE001 — 决策入账失败不阻断（可见性面）
        logger.warning("[Remediation] record decision failed", exc_info=True)
        return False


async def _load_decisions(session_id: str) -> List[Dict[str, object]]:
    from app.services.session_data import session_data_manager

    try:
        raw = await session_data_manager.get_map_state(session_id)
        entries = (raw or {}).get(DECISIONS_STORE_KEY)
        return [d for d in entries if isinstance(d, dict)] \
            if isinstance(entries, list) else []
    except Exception:  # noqa: BLE001
        return []


def _plan_id(plan_fingerprint: str, base_revision: int) -> str:
    digest = hashlib.sha256(
        str(plan_fingerprint).encode("utf-8")).hexdigest()[:12]
    return f"remed-{digest}-{int(base_revision or 0)}"


# ═════════════════════════════════════════════════════════════════════
# 组件 patch 派生（确定性；词表 = component_registry 权威）
# ═════════════════════════════════════════════════════════════════════


def _spec_components_of(mapspec: Dict[str, object]) -> List[Dict[str, object]]:
    layout = mapspec.get("layout") if isinstance(mapspec, dict) else None
    comps = layout.get("components") if isinstance(layout, dict) else None
    return [c for c in (comps or []) if isinstance(c, dict)]


def _derive_free_position(
    mapspec: Dict[str, object], component_type: str, current_id: str,
) -> Tuple[Optional[str], Optional[str]]:
    """注册表 allowed_positions 词表内选第一个空闲槽位。

    返回 ``(position, refusal)`` 二元组：无可在词表内确定性解决的布局
    → ``(None, reason)``（apply 面如实拒绝，不发明词表外槽位）。
    """
    from app.lib.cartography.component_registry import get_component_registry

    descriptor = get_component_registry().get_by_type(component_type)
    if descriptor is None:
        return None, "unknown_component_type"
    allowed = [p for p in (descriptor.allowed_positions or []) if p != "none"]
    occupied: Dict[str, str] = {}
    for comp in _spec_components_of(mapspec):
        if comp.get("enabled") is False:
            continue
        cid = str(comp.get("id") or "")
        pos = str(comp.get("position") or "")
        if cid != current_id and pos:
            occupied.setdefault(pos, cid)
    current_pos = ""
    for comp in _spec_components_of(mapspec):
        if str(comp.get("id") or "") == current_id:
            current_pos = str(comp.get("position") or "")
            break
    if current_pos and current_pos not in occupied:
        return None, "no_conflict_at_current_position"
    for pos in allowed:
        if pos != current_pos and pos not in occupied:
            return pos, None
    return None, "no_free_position"


def _component_entry(mapspec: Dict[str, object], component_id: str
                     ) -> Optional[Dict[str, object]]:
    for comp in _spec_components_of(mapspec):
        if str(comp.get("id") or "") == component_id:
            return comp
    return None


def _preview_entries(
    plan: Dict[str, object], candidates: List[Dict[str, object]], mapspec: Dict[str, object],
) -> Dict[str, object]:
    """组件类候选的 before/after 作用域投影（纯；零持久修改）。"""
    previews: List[Dict[str, object]] = []
    refusals: List[Dict[str, object]] = []
    for cand in candidates:
        kind = str(cand.get("kind") or "")
        params = cand.get("params") or {}
        cid = str(params.get("component_id") or "")
        if kind == "component_placement":
            entry = _component_entry(mapspec, cid)
            if entry is None:
                refusals.append({"candidate_id": cand.get("candidate_id"),
                                 "reason": "component_not_found"})
                continue
            position, refusal = _derive_free_position(
                mapspec, str(entry.get("type") or ""), cid)
            if refusal:
                refusals.append({"candidate_id": cand.get("candidate_id"),
                                 "reason": refusal})
                continue
            previews.append({
                "candidate_id": cand.get("candidate_id"),
                "kind": kind,
                "component_id": cid,
                "before": {"position": entry.get("position") or ""},
                "after": {"position": position},
            })
        elif kind == "component_upsert":
            comp_type = str(params.get("component_type") or "")
            from app.lib.cartography.component_registry import (
                get_component_registry,
            )

            descriptor = get_component_registry().get_by_type(comp_type)
            if descriptor is None:
                refusals.append({"candidate_id": cand.get("candidate_id"),
                                 "reason": "unknown_component_type"})
                continue
            position, refusal = _derive_free_position(
                mapspec, comp_type, cid)
            if refusal in ("no_free_position",):
                refusals.append({"candidate_id": cand.get("candidate_id"),
                                 "reason": refusal})
                continue
            previews.append({
                "candidate_id": cand.get("candidate_id"),
                "kind": kind,
                "component_id": cid,
                "before": None,
                "after": {
                    "created": True,
                    "component_type": comp_type,
                    "position": position or descriptor.default_position,
                    "variant": descriptor.default_variant or "",
                },
            })
        elif kind == "runtime_presentation_restore":
            previews.append({
                "candidate_id": cand.get("candidate_id"),
                "kind": kind,
                "before": None,
                "after": {
                    "action": "runtime_repair",
                    "note": "reapplies desired presentation at runtime; "
                            "MapSpec unchanged unless repair commits",
                },
            })
    return {"previews": previews, "refusals": refusals}


# ═════════════════════════════════════════════════════════════════════
# 服务面：plan / preview / apply / reject
# ═════════════════════════════════════════════════════════════════════


async def plan_remediation(
    session_id: str,
    *,
    finding_ids: Sequence[str] = (),
) -> Dict[str, object]:
    """验收报告 → 有界修复计划（提案持久化；零 mutation）。"""
    from app.contracts.workbench_locks import (
        locked_component_ids_of,
        locked_layer_ids_of,
    )
    from app.lib.cartography.remediation_planning import build_remediation_plan
    from app.services.cartography_acceptance import (
        AcceptanceServiceError,
        build_acceptance_report,
    )
    from app.services.mapspec_store import mapspec_store

    try:
        body = await build_acceptance_report(session_id)
    except AcceptanceServiceError:
        raise
    doc = await mapspec_store.get_mapspec(session_id)
    if not isinstance(doc, dict) or not doc:
        raise RemediationServiceError(
            "SOURCE_UNAVAILABLE", "session has no authoritative MapSpec",
            status_code=404)

    plan = build_remediation_plan(
        body,
        locked_layer_ids=tuple(locked_layer_ids_of(doc)),
        locked_component_ids=tuple(locked_component_ids_of(doc)),
    )
    wanted = {str(x) for x in finding_ids}
    if wanted:
        all_candidates = [c for c in plan["candidates"]
                          if isinstance(c, dict)]
        kept = [c for c in all_candidates
                if str(c.get("finding_id")) in wanted]
        dropped = [c for c in all_candidates
                   if str(c.get("finding_id")) not in wanted]
        plan["candidates"] = kept
        plan["summary"]["candidate_total"] = len(kept)
        plan["summary"]["executable"] = sum(
            1 for c in kept if c.get("executable"))
        if dropped:
            plan["skipped"] = (list(plan["skipped"]) + [
                {"finding_id": str(c.get("finding_id")),
                 "reason": "not_selected"}
                for c in dropped])[:12]

    # 决策账本回看：用户拒绝过的 finding_id 如实标注（不隐藏、不自动豁免
    # —— 用户可能改变主意；Agent/ UI 据此先问再动）。
    decisions = await _load_decisions(session_id)
    rejected_ids: Dict[str, str] = {}
    for d in decisions:
        if str(d.get("decision")) != _DECISION_REJECTED:
            continue
        for fid in (d.get("finding_ids") or []):
            rejected_ids[str(fid)] = str(d.get("plan_id") or "")
    for cand in plan["candidates"]:
        prior = rejected_ids.get(str(cand.get("finding_id")))
        if prior:
            cand["previously_rejected"] = True
            cand["rejected_by_plan_id"] = prior[:48]

    base_revision = int(plan.get("mapspec_revision") or 0)
    plan_id = _plan_id(str(plan.get("plan_fingerprint")), base_revision)
    plan_record = {
        "plan_id": plan_id,
        "stored_at": time.time(),
        "base_revision": base_revision,
        "session_id": session_id,
        **plan,
    }
    stored = await _save_plan(session_id, plan_record)
    if not stored:
        raise RemediationServiceError(
            "PLAN_STORE_UNAVAILABLE",
            "plan store temporarily unavailable; nothing changed",
            status_code=503)
    return plan_record


async def preview_remediation(
    session_id: str,
    plan_id: str,
    *,
    candidate_ids: Sequence[str] = (),
) -> Dict[str, object]:
    """只读 before/after 预览（不改持久 MapSpec）。"""
    from app.services.mapspec_store import mapspec_store

    plan = await _load_plan(session_id, plan_id)
    if plan is None:
        raise RemediationServiceError(
            "PLAN_NOT_FOUND", "remediation plan not found (≤4 FIFO); "
            "re-plan", status_code=404)
    doc = await mapspec_store.get_mapspec(session_id)
    if not isinstance(doc, dict):
        raise RemediationServiceError(
            "SOURCE_UNAVAILABLE", "session has no authoritative MapSpec",
            status_code=404)
    wanted = {str(x) for x in candidate_ids}
    candidates = [
        c for c in (plan.get("candidates") or [])
        if isinstance(c, dict) and c.get("executable")
        and (not wanted or str(c.get("candidate_id")) in wanted)
    ]
    projection = _preview_entries(plan, candidates, doc)
    return {
        "session_id": session_id,
        "plan_id": plan_id,
        "base_revision": int(plan.get("base_revision") or 0),
        **projection,
    }


async def apply_remediation(
    session_id: str,
    plan_id: str,
    *,
    approved: bool = False,
    candidate_ids: Sequence[str] = (),
    expected_revision: Optional[int] = None,
    owner_id: Optional[str] = None,
    owner_token: Optional[str] = None,
) -> Dict[str, object]:
    """修复事务执行（顺序 CAS；首败即停并如实报部分状态）。

    ``owner_id`` / ``owner_token``：调用方属主身份（REST 从
    require_owned_session 的 Conversation 注入；Pi 路径取 current_origin）
    —— 导出类候选的 lineage 跨租户守卫需要真实身份，缺席时导出面
    fail-closed（不写 lineage，回执如实披露）。
    """
    """修复事务执行（顺序 CAS；首败即停并如实报部分状态）。"""
    from app.contracts.workbench_locks import (
        locked_component_ids_of,
        locked_layer_ids_of,
    )
    from app.services.mapspec_store import mapspec_store
    from app.services.raster_authoring.service import current_revision

    async with _decision_lock(session_id):
        plan = await _load_plan(session_id, plan_id)
        if plan is None:
            raise RemediationServiceError(
                "PLAN_NOT_FOUND", "remediation plan not found (≤4 FIFO); "
                "re-plan", status_code=404)
        if plan.get("rejected") is True:
            raise RemediationServiceError(
                "PLAN_REJECTED",
                "plan was rejected by the user; re-plan to propose again",
                status_code=409)
        if plan.get("applied") is True:
            raise RemediationServiceError(
                "PLAN_ALREADY_APPLIED",
                "plan already applied; inspect acceptance and diff instead",
                status_code=409)

        current = int(await current_revision(session_id) or 0)
        base = int(plan.get("base_revision") or 0)
        if current != base:
            raise RemediationServiceError(
                "PLAN_STALE",
                "plan is based on an older revision; re-plan",
                status_code=409,
                details={"base_revision": base, "current_revision": current})
        if expected_revision is not None and int(expected_revision) != current:
            raise RemediationServiceError(
                "REVISION_CONFLICT",
                "expected_revision drifted; nothing committed",
                status_code=409,
                details={"expected_revision": int(expected_revision),
                         "current_revision": current})

        wanted = {str(x) for x in candidate_ids}
        candidates = []
        for cand in (plan.get("candidates") or []):
            if not isinstance(cand, dict) or cand.get("executable") is not True:
                continue
            if wanted and str(cand.get("candidate_id")) not in wanted:
                continue
            candidates.append(cand)
        if wanted:
            known = {str(c.get("candidate_id"))
                     for c in (plan.get("candidates") or [])
                     if isinstance(c, dict)}
            missing = wanted - known
            if missing:
                raise RemediationServiceError(
                    "INVALID_CANDIDATE",
                    "unknown candidate ids in selection",
                    status_code=422,
                    details={"unknown": sorted(missing)[:8]})
        if not candidates:
            raise RemediationServiceError(
                "NOTHING_TO_APPLY",
                "no executable candidates selected",
                status_code=422)
        if any(c.get("requires_user") for c in candidates) and approved is not True:
            raise RemediationServiceError(
                "APPROVAL_REQUIRED",
                "selected candidates require explicit approved=true",
                status_code=403)
        # R1-P2：被用户否决过的 finding 重新进入计划后，apply 必须**结构性**
        # 要求显式批准 —— 拒绝不是建议性标注（auto-safe 候选也不例外）。
        decisions = await _load_decisions(session_id)
        rejected_findings = {
            str(fid)
            for d in decisions
            if str(d.get("decision")) == _DECISION_REJECTED
            for fid in (d.get("finding_ids") or [])
        }
        if rejected_findings and approved is not True and any(
                str(c.get("finding_id")) in rejected_findings
                for c in candidates):
            raise RemediationServiceError(
                "REJECTED_FINDING_APPROVAL_REQUIRED",
                "a selected finding was previously rejected by the user; "
                "re-apply requires explicit approved=true",
                status_code=403,
                details={"rejected_finding_ids": sorted(rejected_findings)[:8]})

        doc = await mapspec_store.get_mapspec(session_id)
        if not isinstance(doc, dict):
            raise RemediationServiceError(
                "SOURCE_UNAVAILABLE",
                "session has no authoritative MapSpec", status_code=404)

        # apply 时锁重查（user-wins）：plan 之后新出现的用户锁 → 该候选
        # 拒绝（不中止其余候选，如实披露）。
        locked_layers = set(locked_layer_ids_of(doc))
        locked_components = set(locked_component_ids_of(doc))

        applied: List[Dict[str, object]] = []
        refused: List[Dict[str, object]] = []
        partial = False
        stop_reason = ""
        rev = current
        for cand in candidates:
            kind = str(cand.get("kind") or "")
            params = cand.get("params") or {}
            scope = cand.get("scope") or {}
            sid_component = str(scope.get("component_id") or "")
            sid_layer = str(scope.get("layer_id") or "")
            cand_id = str(cand.get("candidate_id") or "")[:80]

            if kind in ("component_placement", "component_upsert") \
                    and sid_component and sid_component in locked_components:
                refused.append({"candidate_id": cand_id, "kind": kind,
                                "reason": "user_locked"})
                continue
            if kind == "runtime_presentation_restore" and sid_layer \
                    and sid_layer in locked_layers:
                refused.append({"candidate_id": cand_id, "kind": kind,
                                "reason": "user_locked"})
                continue

            if kind not in SUPPORTED_APPLY_KINDS:
                refused.append({"candidate_id": cand_id, "kind": kind,
                                "reason": "kind_not_supported_yet"})
                continue

            if kind == "export_then_verify":
                fmt_word = str(params.get("format") or "")[:24]
                export_fmt = _EXPORT_FMT_BY_WORD.get(fmt_word)
                if export_fmt is None:
                    refused.append({"candidate_id": cand_id, "kind": kind,
                                    "reason": "unsupported_export_format_word"})
                    continue
                receipt = await _apply_export_verify(
                    session_id, export_fmt, base,
                    owner_id=owner_id, owner_token=owner_token)
                if receipt.get("ok"):
                    applied.append({
                        "candidate_id": cand_id, "kind": kind,
                        **receipt.get("detail", {}),
                    })
                else:
                    partial = True
                    stop_reason = str(receipt.get("reason")
                                      or "export_failed")[:48]
                    refused.append({"candidate_id": cand_id, "kind": kind,
                                    "reason": stop_reason})
                    break
                continue

            try:
                if kind == "component_placement":
                    entry = _component_entry(doc, sid_component)
                    if entry is None:
                        refused.append({"candidate_id": cand_id,
                                        "kind": kind,
                                        "reason": "component_not_found"})
                        continue
                    position, refusal = _derive_free_position(
                        doc, str(entry.get("type") or ""), sid_component)
                    if refusal:
                        refused.append({"candidate_id": cand_id,
                                        "kind": kind, "reason": refusal})
                        continue
                    from app.services.mapspec.intents import (
                        PatchComponentIntent,
                    )

                    intent = PatchComponentIntent(
                        component_id=sid_component, position=position)
                    result = await _apply_intent(
                        session_id, intent, rev,
                        f"remed:{plan_id}:{cand_id}")
                elif kind == "component_upsert":
                    from app.lib.cartography.component_registry import (
                        get_component_registry,
                    )
                    from app.services.mapspec.intents import (
                        PatchComponentIntent,
                    )

                    comp_type = str(params.get("component_type") or "")
                    descriptor = get_component_registry().get_by_type(comp_type)
                    if descriptor is None:
                        refused.append({"candidate_id": cand_id,
                                        "kind": kind,
                                        "reason": "unknown_component_type"})
                        continue
                    position, refusal = _derive_free_position(
                        doc, comp_type, sid_component)
                    if refusal in ("no_free_position",):
                        refused.append({"candidate_id": cand_id,
                                        "kind": kind, "reason": refusal})
                        continue
                    new_id = sid_component or f"remed-{comp_type}"
                    intent = PatchComponentIntent(
                        component_id=new_id, component_type=comp_type,
                        position=position or descriptor.default_position,
                        variant=descriptor.default_variant or None,
                        enabled=True, upsert=True)
                    result = await _apply_intent(
                        session_id, intent, rev,
                        f"remed:{plan_id}:{cand_id}")
                else:  # runtime_presentation_restore
                    receipt = await _apply_runtime_restore(session_id, rev)
                    if receipt.get("ok"):
                        applied.append({
                            "candidate_id": cand_id, "kind": kind,
                            **receipt.get("detail", {}),
                        })
                    elif receipt.get("reason") == "budget_exhausted":
                        refused.append({"candidate_id": cand_id,
                                        "kind": kind,
                                        "reason": "repair_budget_exhausted"})
                        stop_reason = "repair_budget_exhausted"
                        break
                    else:
                        refused.append({"candidate_id": cand_id,
                                        "kind": kind,
                                        "reason": receipt.get("reason")
                                        or "runtime_repair_noop"})
                    continue

                if result.get("superseded"):
                    partial = True
                    stop_reason = "revision_conflict"
                    refused.append({"candidate_id": cand_id, "kind": kind,
                                    "reason": "revision_conflict"})
                    break
                if result.get("error"):
                    partial = True
                    stop_reason = str(result.get("error_code") or "apply_failed")[:48]
                    refused.append({"candidate_id": cand_id, "kind": kind,
                                    "reason": stop_reason})
                    break
                applied.append({
                    "candidate_id": cand_id, "kind": kind,
                    "mutation_revision": int(result.get("mutation_revision") or 0),
                    **({"duplicate": True} if result.get("duplicate") else {}),
                })
                doc = result["mapspec"]
                rev = int(result.get("mutation_revision") or rev)
            except Exception as exc:  # noqa: BLE001 — 单笔失败如实入账
                partial = True
                stop_reason = "apply_failed"
                refused.append({"candidate_id": cand_id, "kind": kind,
                                "reason": "apply_failed",
                                "detail": str(exc)[:120]})
                break

        if applied and not plan.get("applied"):
            plan["applied"] = True
            plan["status"] = "applied"
            plan["applied_at"] = time.time()
            plan["applied_receipt"] = {
                "applied": applied[:8], "refused": refused[:8],
                "partial": partial, "stop_reason": stop_reason[:48],
                "mutation_revision": rev,
            }
            await _save_plan(session_id, plan)
            await _record_decision(session_id, {
                "plan_id": plan_id,
                "decision": _DECISION_APPROVED,
                "origin": "user" if approved else "auto_safe",
                "revision": rev,
                "finding_ids": [c.get("finding_id") for c in candidates][:12],
                "at": time.time(),
            })
            _schedule_reverify(session_id)

        return {
            "session_id": session_id,
            "plan_id": plan_id,
            "applied": applied,
            "refused": refused,
            "partial": partial,
            **({"stop_reason": stop_reason} if stop_reason else {}),
            "mutation_revision": rev,
            "reverify": "visual_repair" if applied else "",
        }


async def _apply_export_verify(
    session_id: str, export_fmt: str, expected_revision: int,
    *, owner_id: Optional[str] = None, owner_token: Optional[str] = None,
) -> Dict[str, object]:
    """导出类候选：webgis_map_export（dispatcher 唯一入口）→ 真实产物
    字节实测 → lineage 持久关联（WP4 闭环）。

    产物字节读自本服务刚落盘的导出文件（exports_root，session 所有）；
    checksum 与 manifest 回执交叉核对（不一致如实披露，判定以实测行为准）。
    """
    from app.agent_pi_bridge import _get_shared_dispatch_service
    from app.services.cartography_acceptance import MAX_ARTIFACT_BYTES \
        as _VERIFY_MAX_BYTES
    from app.services.jobs.context import JobOrigin, current_origin, use_origin

    import os

    tc = {
        "id": f"remed-export-{session_id[:8]}-{export_fmt}"[:64],
        "function": {
            "name": "webgis_map_export",
            "arguments": {
                "format": export_fmt,
                "expected_revision": int(expected_revision),
                "partial_policy": "blocking",
            },
        },
    }
    origin = current_origin()
    if origin is None:
        origin = JobOrigin(
            session_id=session_id or None, owner_id=owner_id or None,
            owner_token=owner_token or None,
            run_id="cartography_remediation",
            tool_name="cartography_remediation")
    service = _get_shared_dispatch_service()
    executed: set = set()
    with use_origin(origin):
        result = await service.dispatch(tc, session_id, executed)
    raw = getattr(result, "raw_result", None)
    if not isinstance(raw, dict):
        llm = getattr(result, "llm_payload", None)
        raw = llm if isinstance(llm, dict) else {}
    if not raw.get("success"):
        status = str(raw.get("code") or raw.get("status")
                     or "EXPORT_FAILED")[:48]
        return {"ok": False, "reason": status}

    filename = str(raw.get("filename") or "")[:128]
    if not filename:
        return {"ok": False, "reason": "export_receipt_missing_filename"}

    from app.services import export_paths

    def _read() -> bytes:
        # R1-P3：路径包容断言（防御性；filename 当前来自服务端导出回执）。
        root = os.path.realpath(str(export_paths.exports_root()))
        path = os.path.realpath(os.path.join(root, filename))
        if path != root and not path.startswith(root + os.sep):
            raise ValueError("export filename escapes exports root")
        with open(path, "rb") as handle:
            return handle.read(_VERIFY_MAX_BYTES + 1)

    data = await asyncio.to_thread(_read)
    if not data or len(data) > _VERIFY_MAX_BYTES:
        return {"ok": False, "reason": "artifact_unreadable_or_oversized"}

    from app.services.cartography_acceptance import verify_and_persist_artifact

    # R1-P1：显式贯穿导出 CAS 冻结的 revision（一次性盖章，杜绝导出→盖章
    # 窗口内的并发 mutation 把旧字节记到新代名下）。
    verification = await verify_and_persist_artifact(
        session_id, format_=export_fmt, data=data, filename=filename,
        persist=True, revision=int(expected_revision),
        fingerprint="")
    manifest_checksum = str(raw.get("checksum") or "")[:80]
    detail: Dict[str, object] = {
        "format": export_fmt,
        "artifact_ok": verification.get("ok") is True,
        "artifact_checksum": str(verification.get("checksum") or "")[:80],
        "persisted": verification.get("persisted") is True,
        "targets": list(verification.get("targets") or ()),
        "exported_revision": raw.get("mapspec_revision"),
        # 有界实测行（≤8：check/ok/severity —— 诊断与披露双用途）。
        "artifact_rows": [
            {"check": str(r.get("check"))[:40], "ok": r.get("ok") is True,
             "severity": str(r.get("severity"))[:8]}
            for r in (verification.get("rows") or [])[:8]
            if isinstance(r, dict)
        ],
    }
    if manifest_checksum and verification.get("checksum") \
            and manifest_checksum != str(verification.get("checksum"))[:80]:
        detail["checksum_mismatch_with_manifest"] = True
    return {"ok": verification.get("ok") is True,
            "reason": "" if verification.get("ok") else "artifact_verification_failed",
            "detail": detail}


async def _apply_intent(
    session_id: str, intent: Any, expected_revision: int, mutation_id: str,
) -> Dict[str, object]:
    """单笔组件 mutation（既有 lifecycle 事务：锁/CAS/checkpoint/undo）。"""
    from app.services.mapspec.shared_engine import get_shared_lifecycle_engine

    result = await get_shared_lifecycle_engine().apply_mutation(
        session_id, intent, origin="agent",
        expected_revision=int(expected_revision),
        mutation_id=mutation_id)
    return {
        "superseded": bool(getattr(result, "superseded", False)),
        "error": bool(getattr(result, "is_error", False)),
        "error_code": str(getattr(result, "error_code", "") or ""),
        "duplicate": bool(getattr(result, "duplicate", False)),
        "mutation_revision": int(getattr(result, "mutation_revision", 0) or 0),
        "mapspec": getattr(result, "mapspec", None),
    }


async def _apply_runtime_restore(session_id: str, revision: int
                                 ) -> Dict[str, object]:
    """既有 run_runtime_repair 复用（预算/锁/CAS 内部自理）。"""
    from app.services.gis_harness.map_completion import (
        current_mapspec_for_disclosure,
    )
    from app.services.gis_harness.render_observation import (
        load_render_observation,
    )
    from app.services.gis_harness.runtime_repair import run_runtime_repair
    from app.services.session_data import session_data_manager

    map_state = await session_data_manager.get_map_state(session_id)
    mapspec, cur = await current_mapspec_for_disclosure(session_id)
    observation = await load_render_observation(session_id, map_state)
    chapter: Dict[str, object] = {}
    try:
        from app.services.session_plan import load_session_plan

        plan_obj = await load_session_plan(session_id)
        chapter = getattr(plan_obj, "gis_chapter", None) or {}
    except Exception:  # noqa: BLE001 — chapter 缺席按空处理
        chapter = {}
    outcome = await run_runtime_repair(
        session_id, chapter=chapter if isinstance(chapter, dict) else {},
        mapspec=mapspec or {},
        observation=observation if isinstance(observation, dict) else None,
        current_revision=int(cur or revision or 0), map_state=map_state)
    applied = list(getattr(outcome, "applied", None) or [])
    if getattr(outcome, "exhausted", False):
        return {"ok": False, "reason": "budget_exhausted"}
    if not applied:
        return {"ok": False,
                "reason": str(getattr(outcome, "token_denial_reason", "")
                              or "no_safe_runtime_divergence")[:64]}
    return {"ok": True,
            "detail": {"runtime_applied": [str(x)[:48] for x in applied[:4]]}}


def _schedule_reverify(session_id: str) -> None:
    """复验触发（与 visual-repair 同 seam：maybe_finalize_map_product）。"""
    async def _run() -> None:
        try:
            from app.services.gis_harness.completion.pipeline import (
                maybe_finalize_map_product,
            )

            await maybe_finalize_map_product(session_id, reason="visual_repair")
        except Exception:  # noqa: BLE001 — 复验是增值面
            logger.warning("[Remediation] reverify failed session=%s",
                           session_id, exc_info=True)
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_run())
    except RuntimeError:
        logger.debug("[Remediation] no running loop; reverify skipped")


async def reject_remediation(
    session_id: str,
    plan_id: str,
    *,
    reason: str = "",
) -> Dict[str, object]:
    """用户否决提案（决策入账；下一轮 plan 对同 finding 标注）。"""
    async with _decision_lock(session_id):
        plan = await _load_plan(session_id, plan_id)
        if plan is None:
            raise RemediationServiceError(
                "PLAN_NOT_FOUND", "remediation plan not found (≤4 FIFO)",
                status_code=404)
        if plan.get("applied") is True:
            raise RemediationServiceError(
                "PLAN_ALREADY_APPLIED",
                "an applied plan cannot be rejected", status_code=409)
        plan["rejected"] = True
        plan["reject_reason"] = str(reason or "")[:200]
        await _save_plan(session_id, plan)
        finding_ids = [str(c.get("finding_id"))
                       for c in (plan.get("candidates") or [])
                       if isinstance(c, dict) and c.get("finding_id")]
        await _record_decision(session_id, {
            "plan_id": plan_id,
            "decision": _DECISION_REJECTED,
            "origin": "user",
            "revision": int(plan.get("base_revision") or 0),
            "finding_ids": finding_ids[:12],
            "reason": str(reason or "")[:200],
            "at": time.time(),
        })
        return {"session_id": session_id, "plan_id": plan_id,
                "rejected": True}


__all__ = [
    "RemediationServiceError",
    "PLAN_STORE_KEY",
    "DECISIONS_STORE_KEY",
    "SUPPORTED_APPLY_KINDS",
    "plan_remediation",
    "preview_remediation",
    "apply_remediation",
    "reject_remediation",
]
