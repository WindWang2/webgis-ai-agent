"""验收 finding → typed remediation candidate（GOAL-20261129-04 WP1）。

职责边界：

- **纯函数规划**：输入 :mod:`app.lib.cartography.acceptance_projection` 的
  报告 dict（``cartography_acceptance.v1``）+ 跨格式支持行 + 锁面，输出
  有界、deterministic 的候选清单（``cartography_remediation.v1``）。
  无 IO、无状态、不执行任何 mutation —— 事务执行在
  ``app/services/cartography_remediation.py``（WP3）。
- **能力绑定**：executable 候选的 ``capability_ref`` 只指向既有真实执行面
  （mutation registry 意图 / healer / runtime repair / 导出+产物实测），
  且在 :data:`KNOWN_CAPABILITIES` 封闭词表内 —— 提不出无效工具。
- **诚实分级**：unknown 当 unknown（needs_observation）；数据口径/资源
  缺口归用户（needs_user_data / requires_user）；固有格式限制给替代格式
  建议（accept_limitation_or_alt_format），**绝不**把 visual 风险包装成
  自动修改命令，也绝不依据过期证据（``stale`` 条目）编译可执行候选。

候选映射表（DECISIONS.md D4）：每类 finding ↔ 既有能力一一对应；新增
finding 类别必须先落映射表再写分支，禁止 open-ended 映射。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Tuple

#: 方案 schema（消费方：REST / Pi 工具 / AcceptancePanel）。
REMEDIATION_SCHEMA_VERSION = "cartography_remediation.v1"

#: 候选动作种类（封闭；与 D4 映射表一一对应）。
KIND_RUNTIME_RESTORE = "runtime_presentation_restore"
KIND_COMPONENT_PLACEMENT = "component_placement"
KIND_COMPONENT_UPSERT = "component_upsert"
KIND_EXPORT_VERIFY = "export_then_verify"
KIND_NEEDS_OBSERVATION = "needs_observation"
KIND_NEEDS_USER_DATA = "needs_user_data"
KIND_ACCEPT_LIMITATION = "accept_limitation_or_alt_format"

#: capability_ref 封闭词表（唯一执行面；apply 服务按此 dispatch，词表外
#: capability 的候选一律拒绝 —— 不给 LLM/前端留发明工具的空间）。
CAP_RUNTIME_REPAIR = "runtime:cartographic_runtime_repair"
CAP_PATCH_COMPONENT = "mutation:patch_component"
CAP_EXPORT_VERIFY = "export:webgis_map_export+acceptance:verify_artifact_bytes"
CAP_REOBSERVE = "observe:cartography_acceptance_inspect"
CAP_NONE = "none"
KNOWN_CAPABILITIES = (
    CAP_RUNTIME_REPAIR, CAP_PATCH_COMPONENT, CAP_EXPORT_VERIFY,
    CAP_REOBSERVE, CAP_NONE,
)

#: 有界预算（与验收投影预算同数量级；超出部分进 summary.omitted）。
MAX_CANDIDATES = 12
MAX_SKIPPED = 12
MAX_TEXT = 200

#: content:layer_visible 的资产/数据可用性 reason（修复前提在会话外，
#: 只能 recheck —— 不自动改）。
_ASSET_AVAILABILITY_REASONS = (
    "tile_load_failed", "glyph_or_sprite_missing",
    "font_load_failed", "network_resource_failed",
)

#: 固有格式限制 → 建议替代格式（消费 format_support 行的真实词表）。
_ALT_FORMAT_BY_LIMIT: Dict[str, str] = {
    "canvas_svg_not_vector": "vector_svg",
    "basemap_omitted_vector_svg": "canvas_png",
    "raster_layer_unavailable_vector_pdf": "canvas_png",
    "hillshade_not_vectorizable": "canvas_png",
}


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return str(value or "")[:limit]


def _candidate_id(finding_id: str) -> str:
    return f"cand:{_text(finding_id, 120)}"


def _scope_key(scope: Any) -> Tuple[Tuple[str, Any], ...]:
    if not isinstance(scope, dict):
        return ()
    return tuple(sorted((str(k), v) for k, v in scope.items()))


def _plan_fingerprint(session_id: str, revision: int, fingerprint: str,
                      candidates: List[Dict[str, Any]]) -> str:
    """计划内容指纹（WP3 幂等 operation_id 与 stale 检测的锚）。"""
    payload = json.dumps(
        [session_id, int(revision or 0), str(fingerprint or ""), candidates],
        ensure_ascii=False, sort_keys=True, default=str)
    return "remed-sha256:" + hashlib.sha256(
        payload.encode("utf-8")).hexdigest()[:32]


def _candidate(
    item: Dict[str, Any], *, kind: str, capability_ref: str,
    executable: bool, requires_user: bool, impact: str, risk: str,
    expected_invariant: str, rationale: str,
    params: Dict[str, Any] | None = None,
    unsupported_reason: str = "",
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "candidate_id": _candidate_id(str(item.get("id") or "")),
        "finding_id": _text(item.get("id"), 120),
        "finding_check": _text(item.get("check"), 64),
        "finding_status": _text(item.get("status"), 16),
        "severity": _text(item.get("severity"), 16) or "info",
        "kind": kind,
        "capability_ref": capability_ref,
        "executable": bool(executable),
        "requires_user": bool(requires_user),
        "evidence": {
            "grade": _text(item.get("evidence_class"), 24),
            "stale": item.get("stale") is True,
        },
        "scope": item.get("scope") if isinstance(item.get("scope"), dict) else {},
        "params": params or {},
        "impact": _text(impact),
        "risk": _text(risk),
        "expected_invariant": _text(expected_invariant),
        "rationale": _text(rationale),
    }
    if unsupported_reason:
        out["unsupported_reason"] = _text(unsupported_reason, 64)
    return out


def _skip_entry(item: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {
        "finding_id": _text(item.get("id"), 120),
        "reason": _text(reason, 48),
        "scope": item.get("scope") if isinstance(item.get("scope"), dict) else {},
    }


def _finding_sort_key(candidate: Dict[str, Any]) -> Tuple[int, int, str]:
    """blocking 优先，其次 degraded/unknown；executable 优先；最后按 id 稳定。"""
    status_rank = {"blocking": 0, "degraded": 1, "unknown": 2}.get(
        str(candidate.get("finding_status")), 3)
    return (
        status_rank,
        0 if candidate.get("executable") else 1,
        str(candidate.get("candidate_id")),
    )


def _candidate_for_item(item: Dict[str, Any]) -> Dict[str, Any] | None:
    """D4 映射表的单条目编译（封闭分支，逐类显式）。"""
    check = str(item.get("check") or "")
    reason = str(item.get("reason_code") or "")
    status = str(item.get("status") or "")
    scope = item.get("scope") if isinstance(item.get("scope"), dict) else {}
    layer_id = _text(scope.get("layer_id"), 64)
    component_id = _text(scope.get("component_id"), 64)
    fmt = _text(scope.get("format"), 32)

    if item.get("stale") is True:
        return _candidate(
            item, kind=KIND_NEEDS_OBSERVATION, capability_ref=CAP_REOBSERVE,
            executable=False, requires_user=False,
            impact="无持久修改；仅重新采集当前代次证据",
            risk="按过期证据执行会把旧缺陷当成现状",
            expected_invariant="不修改 MapSpec",
            rationale="该条目证据已过期（%s）；重新验收后再评估。"
                      % (item.get("stale_reason") or "stale"),
            unsupported_reason="evidence_stale")

    if check == "content_layer_visible":
        if reason in ("visibility_diverged", "runtime_not_converged"):
            return _candidate(
                item, kind=KIND_RUNTIME_RESTORE, capability_ref=CAP_RUNTIME_REPAIR,
                executable=True, requires_user=False,
                params={"layer_id": layer_id},
                impact=f"对层 {layer_id} 触发运行时呈现恢复（可见性/样式重投影）",
                risk="低：仅恢复 desired 状态，不改分类/数据/几何",
                expected_invariant="MapSpec 语义字段不变；live 与 desired 收敛",
                rationale="desired 可见但运行时未收敛 —— 走既有 runtime repair 命令。")
        if reason in _ASSET_AVAILABILITY_REASONS:
            return _candidate(
                item, kind=KIND_NEEDS_OBSERVATION, capability_ref=CAP_REOBSERVE,
                executable=False, requires_user=True,
                impact="无修改；待资源/数据可用后重新验收",
                risk="自动重试会掩盖真实资源缺口",
                expected_invariant="不修改 MapSpec",
                rationale=f"层 {layer_id} 的失败类别（{reason}）需先解决资产/数据可用性。",
                unsupported_reason="asset_or_data_availability")
        return None

    if check == "content_data_present":
        if reason == "empty_layer_data":
            return _candidate(
                item, kind=KIND_NEEDS_USER_DATA, capability_ref=CAP_NONE,
                executable=False, requires_user=True,
                impact="数据口径/范围选择属用户决策，系统不得代改",
                risk="自动改数据选择会静默改变科学口径",
                expected_invariant="源数据与查询范围零修改",
                rationale=f"层 {layer_id} 的源为空：需用户确认数据选择/范围/过滤条件。",
                unsupported_reason="data_selection_user_decision")
        return None

    if check == "layout_component_present":
        if reason == "layout_conflict":
            return _candidate(
                item, kind=KIND_COMPONENT_PLACEMENT,
                capability_ref=CAP_PATCH_COMPONENT,
                executable=True, requires_user=True,
                params={"component_id": component_id},
                impact=f"移动组件 {component_id} 以消除遮挡/出界（版面微变异）",
                risk="版面变化用户可见 —— 需确认；不触组件内容与数据",
                expected_invariant="组件 type/content/options 不变；仅 placement/position",
                rationale="确定性布局 finding（overlap/offscreen）—— 组件级 placement 修复。")
        if reason in ("component_not_mounted", "runtime_entry_missing",
                      "apply_failed", "apply_skipped", "apply_pending"):
            return _candidate(
                item, kind=KIND_NEEDS_OBSERVATION, capability_ref=CAP_REOBSERVE,
                executable=False, requires_user=False,
                impact="无修改；重观察确认挂载面（reconcile 后自然重试挂载）",
                risk="盲目重写组件会与 runtime 挂载过程竞态",
                expected_invariant="不修改 MapSpec",
                rationale=f"组件 {component_id} 挂载证据缺失（{reason}）—— 复验优先。",
                unsupported_reason="runtime_mount_pending_recheck")
        return None

    if check == "layout_required_component_present":
        comp_type = component_id or _text(scope.get("component_id"), 64)
        missing_reason = reason or "export_component_missing"
        return _candidate(
            item, kind=KIND_COMPONENT_UPSERT, capability_ref=CAP_PATCH_COMPONENT,
            executable=True, requires_user=True,
            params={"component_type": comp_type},
            impact=f"新增缺失的 {comp_type} 组件（既有模板默认样式）",
            risk="新增组件改变版面 —— 位置/样式需用户确认",
            expected_invariant="既有组件零修改；数据/分类零修改",
            rationale=f"确定性缺位检查（{missing_reason}）—— 组件 upsert 通道。")

    if check.startswith("format_deliverable_"):
        if reason == "artifact_not_verified":
            return _candidate(
                item, kind=KIND_EXPORT_VERIFY, capability_ref=CAP_EXPORT_VERIFY,
                executable=True, requires_user=False,
                params={"format": fmt},
                impact=f"对 {fmt} 产物执行确定性重导出+字节实测并持久回执",
                risk="低：验证面动作；产物不通过时如实 blocking",
                expected_invariant="MapSpec 零修改；回执绑定冻结 revision",
                rationale="回执在场但产物未实测 —— 补 verify 并落 lineage。")
        if reason == "artifact_verification_failed":
            return _candidate(
                item, kind=KIND_EXPORT_VERIFY, capability_ref=CAP_EXPORT_VERIFY,
                executable=True, requires_user=True,
                params={"format": fmt},
                impact=f"重新导出 {fmt} 并复测（上次产物未通过结构实测）",
                risk="失败可能复现（固有限制/链路缺陷）—— 用户知情后重试",
                expected_invariant="MapSpec 零修改；不伪造 verified",
                rationale="上次产物实测失败 —— 重导出后复测。",
                unsupported_reason="")
        if reason in _ALT_FORMAT_BY_LIMIT:
            return _candidate(
                item, kind=KIND_ACCEPT_LIMITATION, capability_ref=CAP_NONE,
                executable=False, requires_user=True,
                params={"format": fmt,
                        "alt_format": _ALT_FORMAT_BY_LIMIT[reason]},
                impact="无修改；建议改用可承载该内容的替代格式",
                risk="强行导出只会产出 degraded 交付",
                expected_invariant="不修改 MapSpec",
                rationale=f"{fmt} 存在固有限制（{reason}）—— 建议 "
                          f"{_ALT_FORMAT_BY_LIMIT[reason]}。",
                unsupported_reason="inherent_format_limitation")
        if status == "unknown" or reason in (
                "live_render_not_settled", "stale_observation", "no_observation"):
            return _candidate(
                item, kind=KIND_NEEDS_OBSERVATION, capability_ref=CAP_REOBSERVE,
                executable=False, requires_user=False,
                params=({} if fmt == "live" else {"format": fmt}),
                impact="无修改；补充真实渲染/导出证据后再评估",
                risk="以缺证据冒充结论会 falsely verified",
                expected_invariant="不修改 MapSpec",
                rationale=f"{fmt or 'live'} 证据不足（{reason or 'no_evidence'}）。",
                unsupported_reason="insufficient_evidence")
        return None

    return None


#: 计划输入的锁面（user-wins：锁定的 scope 一律不可执行）。
def build_remediation_plan(
    acceptance_body: Dict[str, Any],
    *,
    locked_layer_ids: Tuple[str, ...] = (),
    locked_component_ids: Tuple[str, ...] = (),
) -> Dict[str, Any]:
    """验收报告 + 支持行 + 锁面 → 有界修复计划（纯函数）。

    ``acceptance_body`` 是 ``build_acceptance_report`` 的返回 dict（含
    ``report`` 与可选 ``format_support``）。报告整体 stale 时不编译任何
    可执行候选（只在 summary 里如实给 stale 原因）。
    """
    report = acceptance_body.get("report") if isinstance(acceptance_body, dict) else None
    if not isinstance(report, dict):
        return {
            "schema_version": REMEDIATION_SCHEMA_VERSION,
            "session_id": "", "mapspec_revision": 0, "mapspec_fingerprint": "",
            "report_stale": True, "report_stale_reason": "missing_report",
            "plan_fingerprint": _plan_fingerprint("", 0, "", []),
            "candidates": [], "skipped": [],
            "summary": {"finding_total": 0, "candidate_total": 0,
                        "executable": 0, "requires_user": 0,
                        "skipped": 0, "omitted": 0},
        }

    session_id = _text(report.get("session_id"), 64)
    revision = int(report.get("mapspec_revision") or 0)
    fingerprint = _text(report.get("mapspec_fingerprint"), 96)
    report_stale = report.get("stale") is True
    report_stale_reason = _text(report.get("stale_reason"), 64)

    items = [i for i in (report.get("items") or []) if isinstance(i, dict)]
    locked_layers = {str(x) for x in locked_layer_ids}
    locked_components = {str(x) for x in locked_component_ids}

    candidates: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    seen: set = set()
    finding_total = 0
    actionable = 0

    for item in items:
        finding_total += 1
        status = str(item.get("status") or "")
        if status == "verified" and item.get("stale") is not True:
            continue
        candidate = _candidate_for_item(item)
        if candidate is None:
            continue
        actionable += 1

        # user-wins 锁裁决：锁定的 layer/component scope 不进可执行候选。
        scope = candidate.get("scope") or {}
        sid_layer = str(scope.get("layer_id") or "")
        sid_component = str(scope.get("component_id") or "")
        kind = str(candidate.get("kind"))
        if sid_layer and sid_layer in locked_layers and \
                kind in (KIND_RUNTIME_RESTORE,):
            skipped.append(_skip_entry(item, "user_locked"))
            continue
        if sid_component and sid_component in locked_components and \
                kind in (KIND_COMPONENT_PLACEMENT, KIND_COMPONENT_UPSERT):
            skipped.append(_skip_entry(item, "user_locked"))
            continue

        # 同 (kind, scope) 去重（同类问题只出一个候选；计数进 skipped）。
        dedup_key = (kind, _scope_key(scope))
        if dedup_key in seen:
            skipped.append(_skip_entry(item, "duplicate_candidate"))
            continue
        seen.add(dedup_key)

        if report_stale and candidate.get("executable"):
            # 过期报告里的可执行候选降级为需重观察 —— 绝不基于旧代次执行。
            candidate["executable"] = False
            candidate["unsupported_reason"] = "report_stale"
            candidate["capability_ref"] = CAP_REOBSERVE
        candidates.append(candidate)

    candidates.sort(key=_finding_sort_key)
    omitted = max(0, len(candidates) - MAX_CANDIDATES)
    candidates = candidates[:MAX_CANDIDATES]
    skipped = skipped[:MAX_SKIPPED]

    for candidate in candidates:
        ref = str(candidate.get("capability_ref") or CAP_NONE)
        if ref not in KNOWN_CAPABILITIES:
            # 防御性闭环：映射表若被改坏，这里 fail-closed 而不是外泄无效工具。
            candidate["executable"] = False
            candidate["capability_ref"] = CAP_NONE
            candidate["unsupported_reason"] = "unknown_capability"

    return {
        "schema_version": REMEDIATION_SCHEMA_VERSION,
        "session_id": session_id,
        "mapspec_revision": revision,
        "mapspec_fingerprint": fingerprint,
        "report_stale": report_stale,
        **({"report_stale_reason": report_stale_reason}
           if report_stale_reason else {}),
        "plan_fingerprint": _plan_fingerprint(
            session_id, revision, fingerprint, candidates),
        "candidates": candidates,
        "skipped": skipped,
        "summary": {
            "finding_total": finding_total,
            "candidate_total": len(candidates),
            "executable": sum(1 for c in candidates if c.get("executable")),
            "requires_user": sum(1 for c in candidates if c.get("requires_user")),
            "skipped": len(skipped),
            "omitted": omitted,
        },
    }


__all__ = [
    "REMEDIATION_SCHEMA_VERSION",
    "KNOWN_CAPABILITIES",
    "MAX_CANDIDATES",
    "KIND_RUNTIME_RESTORE",
    "KIND_COMPONENT_PLACEMENT",
    "KIND_COMPONENT_UPSERT",
    "KIND_EXPORT_VERIFY",
    "KIND_NEEDS_OBSERVATION",
    "KIND_NEEDS_USER_DATA",
    "KIND_ACCEPT_LIMITATION",
    "build_remediation_plan",
]
