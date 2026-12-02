"""统一 Dataset Readiness 投影（GOAL-20261201-02 WP05/WP07 · G1/G4）。

一个会话内多数据集的**同一份**就绪裁决投影 —— 普通用户 UI（REST）与
Agent 工具（``inspect_dataset_readiness``）消费同一函数、同一词表，
避免"Agent 看到 blocked、用户看到通过"的口径分裂。

组合既有权威，不造第二 gate / 第二词表：

- 语义证据：``collect_session_evidence``（store 记录面，零扫描）；
- 角色绑定：``session_role_binding``（ambiguous/stale/not_authorized…）；
- 多数据预检：``preflight_multi_dataset`` —— 本投影**显式传入**
  ``analysis_kind`` 与 ``task_scope``（修复 2026-12-01 基线发现的生产
  休眠：唯一既有调用点从不传这两个参数，导致密度/范围判据不可达）；
- 质量画像（可选 tier-2）：``build_profile_for_payload`` 单趟有界扫描
  （≤50k 行确定性步长采样；值样本 ≤200/字段、字段 ≤256），逐 ref
  gate 四态。

证据分级诚实标注（``evidence_tiers``）：descriptor/preflight = metadata；
quality = bounded_sample（仅 opt-in）或 not_run。证据不足 → unknown，
绝不冒充 pass。

``verdict`` 是投影便捷聚合（ready/gaps/unknown/blocked），由既有状态
确定性收敛；需要权威细粒度裁决的消费方读 ``preflight``/``refs``/``roles``
字段本身，不把 verdict 当新资格词表。
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

PROJECTION_VERSION = "dataset-readiness.v1"

#: 投影有界帽（与 role_binding/dispatch gate 同界）。
MAX_PROJECTION_REFS = 16
MAX_PROJECTION_ROLES = 8
MAX_REASON_CODES = 16
#: tier-2 抽样成本帽：最多对多少个 ref 跑质量画像（每次单趟 ≤50k 行）。
MAX_SAMPLING_REFS = 4

VERDICT_READY = "ready"
VERDICT_GAPS = "gaps"
VERDICT_UNKNOWN = "unknown"
VERDICT_BLOCKED = "blocked"


@dataclass
class ReadinessRef:
    """单 ref 的就绪事实（有界；unknown 显式）。"""

    ref: str
    alias: str = ""
    read_status: str = "missing"      # ok/missing/corrupt/unsupported/not_in_session
    reason_code: str = ""
    descriptor_fingerprint: str = ""
    crs: str = ""
    geometry_types: List[str] = field(default_factory=list)
    bbox: List[float] = field(default_factory=list)
    feature_count: int = 0
    field_count: int = 0
    has_time_field: bool = False
    coverage: Dict[str, str] = field(default_factory=dict)
    license: str = ""
    quality_gate: str = ""            # opt-in tier-2；"" = not_run
    quality_issues_total: int = 0
    quality_profile_digest: str = ""

    def to_bounded_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "ref": self.ref[:80],
            "alias": self.alias[:80] or None,
            "read_status": self.read_status,
            "reason_code": self.reason_code[:64] or None,
            "descriptor_fingerprint": self.descriptor_fingerprint[:64],
            "crs": self.crs[:64] or None,
            "geometry_types": [str(g)[:24] for g in self.geometry_types[:4]],
            "bbox": [round(float(b), 6) for b in self.bbox[:4]],
            "feature_count": int(self.feature_count),
            "field_count": int(self.field_count),
            "has_time_field": bool(self.has_time_field),
            "coverage": dict(list(self.coverage.items())[:2]),
            "license": self.license[:80] or None,
        }
        if self.quality_gate:
            out["quality"] = {
                "gate": self.quality_gate[:16],
                "issues_total": int(self.quality_issues_total),
                "profile_digest": self.quality_profile_digest[:64],
                "evidence_tier": "bounded_sample",
            }
        return out


@dataclass
class ReadinessProjection:
    """会话级统一就绪投影（版本化、有界、可序列化）。"""

    version: str = PROJECTION_VERSION
    session_id: str = ""
    verdict: str = VERDICT_UNKNOWN
    refs: List[ReadinessRef] = field(default_factory=list)
    preflight: Optional[Dict[str, Any]] = None
    roles: Optional[List[Dict[str, Any]]] = None
    reason_codes: List[str] = field(default_factory=list)
    evidence_tiers: Dict[str, str] = field(default_factory=dict)
    truncated_refs: int = 0
    sampling_skipped_refs: int = 0
    error: str = ""

    def to_bounded_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "session_id": self.session_id[:64],
            "verdict": self.verdict,
            "refs": [r.to_bounded_dict() for r in self.refs[:MAX_PROJECTION_REFS]],
            "preflight": self.preflight,
            "roles": list((self.roles or [])[:MAX_PROJECTION_ROLES]) or None,
            "reason_codes": [str(c)[:64] for c in self.reason_codes[:MAX_REASON_CODES]],
            "evidence_tiers": dict(list(self.evidence_tiers.items())[:4]),
            "truncated_refs": int(self.truncated_refs),
            "sampling_skipped_refs": int(self.sampling_skipped_refs),
            "error": self.error[:200] or None,
        }


def _ref_facts(record: Any) -> ReadinessRef:
    """RefSemanticRecord → 有界事实投影（缺省 = unknown，不虚构）。"""
    d = getattr(record, "descriptor", None)
    facts = ReadinessRef(
        ref=str(getattr(record, "ref_id", "") or ""),
        alias=str(getattr(record, "alias", "") or ""),
        read_status=str(getattr(record, "read_status", "missing") or "missing"),
        reason_code=str(getattr(record, "reason_code", "") or ""),
        descriptor_fingerprint=str(getattr(record, "fingerprint", "") or ""),
    )
    if d is not None:
        facts.crs = str(getattr(d, "crs", "") or "")
        facts.geometry_types = [
            str(g)[:24] for g in (getattr(d, "geometry_types", None) or [])[:4]]
        bbox = getattr(d, "bbox", None)
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                facts.bbox = [float(b) for b in bbox]
            except (TypeError, ValueError):
                facts.bbox = []
        facts.feature_count = int(getattr(d, "feature_count", 0) or 0)
        facts.field_count = len(getattr(d, "fields", None) or [])
        t = getattr(d, "temporal", None)
        facts.has_time_field = bool(getattr(t, "has_time_field", False))
        start = str(getattr(t, "coverage_start", "") or "")
        end = str(getattr(t, "coverage_end", "") or "")
        if start or end:
            facts.coverage = {"start": start[:24], "end": end[:24]}
        facts.license = str(getattr(d, "license", "") or "")
    return facts


#: 角色绑定状态分级（被要求角色）：可信 / 结构性缺口 / 证据不可信。
_ROLE_TRUSTED = frozenset({"bound", "bound_by_ref"})
_ROLE_GAP_STATUSES = frozenset(
    {"not_found", "ambiguous", "not_authorized"})
_ROLE_UNKNOWN_STATUSES = frozenset(
    {"stale", "partial", "EVIDENCE_UNAVAILABLE"})


def _converge_verdict(
    *,
    refs: Sequence[ReadinessRef],
    preflight_verdict: str,
    role_statuses: Sequence[str] = (),
    sampling_skipped: int = 0,
    sampling_requested: bool = False,
    truncated_refs: int = 0,
) -> str:
    """投影便捷聚合（确定性；权威细粒度仍读 preflight/refs/roles）。

    R1 修复（P1）：required 角色绑定状态参与收敛 —— ``verdict=ready``
    不得与 stale/partial/ambiguous 并存（dispatch gate 对 stale 是 BLOCK，
    投影面必须同向）。缺口 > 证据不足 > ready。
    """
    if any(r.read_status in ("corrupt", "unsupported") for r in refs):
        return VERDICT_BLOCKED
    if any(r.quality_gate == "blocked" for r in refs):
        return VERDICT_BLOCKED
    statuses = {str(s) for s in role_statuses if s}
    if preflight_verdict == "gaps" or (statuses & _ROLE_GAP_STATUSES):
        return VERDICT_GAPS
    if preflight_verdict == "unknown":
        return VERDICT_UNKNOWN
    if any(r.read_status != "ok" for r in refs):
        return VERDICT_UNKNOWN
    if statuses & _ROLE_UNKNOWN_STATUSES:
        return VERDICT_UNKNOWN
    if role_statuses and not statuses <= _ROLE_TRUSTED:
        # 未知角色状态（未来词表扩展）同样不宣称 ready。
        return VERDICT_UNKNOWN
    if any(r.quality_gate in ("degraded", "unknown") for r in refs):
        return VERDICT_GAPS if any(
            r.quality_gate == "degraded" for r in refs) else VERDICT_UNKNOWN
    if sampling_requested and sampling_skipped > 0:
        # 请求了抽样但部分 ref 未抽样 —— 证据不完整不得 ready。
        return VERDICT_UNKNOWN
    if truncated_refs > 0:
        return VERDICT_UNKNOWN
    return VERDICT_READY


async def _sample_quality(
    *, session_id: str, refs: Sequence[ReadinessRef],
) -> int:
    """tier-2：逐 ref 有界质量画像（≤MAX_SAMPLING_REFS；返回跳过数）。"""
    from app.services.data_quality.profile import build_profile_for_payload
    from app.services.session_data import session_data_manager

    eligible = [r for r in refs if r.read_status == "ok"]
    skipped = max(0, len(eligible) - MAX_SAMPLING_REFS)
    for facts in eligible[:MAX_SAMPLING_REFS]:
        try:
            payload = await session_data_manager.get(session_id, facts.ref)
            if payload is None:
                facts.quality_gate = "unknown"
                continue
            profile = await asyncio.to_thread(
                build_profile_for_payload, payload,
                target_ref=facts.ref, crs=facts.crs)
            facts.quality_gate = str(getattr(profile, "gate", "") or "unknown")
            facts.quality_issues_total = len(
                getattr(profile, "issues", []) or [])
            facts.quality_profile_digest = str(
                getattr(profile, "profile_digest", "") or "")
        except Exception as exc:  # noqa: BLE001 — 抽样失败诚实 unknown
            logger.warning(
                "[ReadinessProjection] quality sampling failed ref=%s: %s",
                facts.ref, exc)
            facts.quality_gate = "unknown"
    return skipped


async def project_dataset_readiness(
    session_id: str,
    *,
    refs: Sequence[str] = (),
    expected_roles: Sequence[Any] = (),
    analysis_kind: str = "",
    task_scope: Optional[Dict[str, Any]] = None,
    include_sampling: bool = False,
    max_refs: int = MAX_PROJECTION_REFS,
) -> ReadinessProjection:
    """会话 × refs × 角色需求 → 统一就绪投影（同一函数供 UI 与 Agent）。

    ``refs`` 空 → 会话内全部语义记录（≤max_refs）。``expected_roles`` 给出
    时走角色绑定并把角色级证据喂给 preflight（role_coverage 判据可达）；
    ``analysis_kind``/``task_scope`` 显式下传 —— 密度分母与任务范围判据
    在投影面上真实生效。
    """
    from app.services.dataset_semantics.qualification_bridge import (
        session_role_binding,
    )
    from app.services.dataset_semantics.role_binding import (
        collect_session_evidence,
        role_qualification_evidence,
    )

    projection = ReadinessProjection(
        session_id=str(session_id or "")[:64],
        evidence_tiers={
            "descriptor": "metadata",
            "preflight": "metadata",
            "quality": "bounded_sample" if include_sampling else "not_run",
        },
    )
    if not session_id:
        projection.verdict = VERDICT_UNKNOWN
        projection.error = "session_id required"
        return projection

    try:
        records = await collect_session_evidence(
            session_id, max_refs=max_refs,
            preferred_refs=[str(r)[:80] for r in refs])
    except Exception as exc:  # noqa: BLE001 — 证据面不可用 = unknown（不冒充）
        logger.warning(
            "[ReadinessProjection] evidence unavailable sid=%s: %s",
            session_id, exc)
        projection.verdict = VERDICT_UNKNOWN
        projection.error = "EVIDENCE_UNAVAILABLE"
        return projection

    by_ref = {str(getattr(r, "ref_id", "") or ""): r for r in records}

    all_requested = [str(r)[:80] for r in refs]
    requested_refs = all_requested[:max_refs]
    if requested_refs:
        # R1 修复（P2）：显式 refs 模式下 requested 全部优先进入证据集
        # （preferred_refs 排序 + max_refs ≥ refs 上限）—— 对该请求的
        # 证据是完整的，会话中未请求的其它 ref 不计截断。
        # R2 修复（P3）：内部直调传入 >max_refs 时如实披露截断。
        projection.truncated_refs = max(0, len(all_requested) - len(requested_refs))
    else:
        projection.truncated_refs = int(
            getattr(records, "truncated_refs", 0) or 0)
    # 显式 refs 请求：只投影被请求的 ref（不把会话内其它数据混进回答）；
    # 缺省（refs 空）= 会话内全部语义记录。
    selected = ([by_ref[r] for r in requested_refs if r in by_ref]
                if requested_refs else list(records))

    # 请求了但不在会话作用域内的 ref：诚实 not_in_session（跨会话 fail-closed）。
    for requested in requested_refs:
        if requested not in by_ref:
            projection.refs.append(ReadinessRef(
                ref=requested, read_status="not_in_session",
                reason_code="REF_OUT_OF_SCOPE"))

    for rec in selected:
        projection.refs.append(_ref_facts(rec))
    if not projection.refs:
        projection.verdict = VERDICT_UNKNOWN
        projection.reason_codes = ["NO_SESSION_DATASETS"]
        return projection

    # 角色绑定（可选）→ 角色级证据喂 preflight。
    datasets: Dict[str, Any] = {
        r.ref: by_ref[r.ref].descriptor
        for r in projection.refs
        if r.ref in by_ref and by_ref[r.ref].descriptor is not None
    }
    role_statuses: List[str] = []
    if expected_roles:
        try:
            from app.services.gis_harness.workflow_schema import (
                DataRoleRequirement,
            )

            # 角色需求可以是角色名字符串，或 dict（role + geometry_kinds 等
            # 判据字段 —— 仅内部/REST 高阶调用；工具面仍字符串）。
            reqs = []
            for role in list(expected_roles)[:MAX_PROJECTION_ROLES]:
                if isinstance(role, dict):
                    allowed_fields = set(DataRoleRequirement.model_fields)
                    reqs.append(DataRoleRequirement(**{
                        k: v for k, v in role.items()
                        if k in allowed_fields
                    }))
                else:
                    reqs.append(DataRoleRequirement(role=str(role)[:32]))
            # R1 修复（P2）：显式 refs 模式下角色绑定同样限定在被请求的
            # refs 内 —— 不允许"问 A 却用 B 的证据"。
            binding = await session_role_binding(
                session_id, reqs,
                allowed_refs=requested_refs or None)
            bindings = list(getattr(binding, "bindings", None) or [])
            projection.roles = [
                b.to_bounded_dict() for b in bindings[:MAX_PROJECTION_ROLES]
            ]
            role_statuses = [
                str(getattr(b, "status", "") or "") for b in bindings]
            role_evidence = role_qualification_evidence(binding)
            if role_evidence:
                datasets = role_evidence
            for b in bindings:
                code = str(getattr(b, "reason_code", "") or "")
                if code and code not in projection.reason_codes:
                    projection.reason_codes.append(code)
        except Exception as exc:  # noqa: BLE001 — 绑定失败按无证据披露
            logger.warning(
                "[ReadinessProjection] role binding failed: %s", exc)
            projection.reason_codes.append("ROLE_BINDING_UNAVAILABLE")
            role_statuses = ["EVIDENCE_UNAVAILABLE"]

    # 多数据预检 —— analysis_kind/task_scope 显式下传（修复休眠判据）。
    try:
        from app.services.dataset_semantics.preflight import (
            preflight_multi_dataset,
        )

        report = preflight_multi_dataset(
            datasets,
            expected_roles=tuple(
                str(r.get("role", ""))[:32] if isinstance(r, dict)
                else str(r)[:32]
                for r in expected_roles),
            analysis_kind=str(analysis_kind or ""),
            task_scope=task_scope,
        )
        projection.preflight = report.to_bounded_dict()
        for gap in report.gaps:
            code = str(getattr(gap, "code", "") or "")
            if code and code not in projection.reason_codes:
                projection.reason_codes.append(code)
    except Exception as exc:  # noqa: BLE001 — 预检失败 = unknown（不冒充 pass）
        logger.warning("[ReadinessProjection] preflight failed: %s", exc)
        projection.preflight = {"verdict": "unknown", "gaps": [],
                                "error": "PREFLIGHT_UNAVAILABLE"}
        projection.reason_codes.append("PREFLIGHT_UNAVAILABLE")

    # tier-2（可选）：有界质量画像。
    if include_sampling:
        projection.sampling_skipped_refs = await _sample_quality(
            session_id=session_id, refs=projection.refs)

    preflight_verdict = str(
        (projection.preflight or {}).get("verdict", "unknown"))
    projection.verdict = _converge_verdict(
        refs=projection.refs,
        preflight_verdict=preflight_verdict,
        role_statuses=role_statuses,
        sampling_requested=bool(include_sampling),
        sampling_skipped=projection.sampling_skipped_refs,
        truncated_refs=projection.truncated_refs,
    )
    if projection.truncated_refs and projection.verdict != VERDICT_READY:
        # 未投影的 ref 可能藏缺口 —— 披露原因码（verdict 已由收敛降级）。
        if "REFS_TRUNCATED" not in projection.reason_codes:
            projection.reason_codes.append("REFS_TRUNCATED")
    projection.reason_codes = projection.reason_codes[:MAX_REASON_CODES]
    return projection


__all__ = [
    "PROJECTION_VERSION",
    "MAX_PROJECTION_REFS",
    "MAX_SAMPLING_REFS",
    "ReadinessRef",
    "ReadinessProjection",
    "project_dataset_readiness",
    "VERDICT_READY",
    "VERDICT_GAPS",
    "VERDICT_UNKNOWN",
    "VERDICT_BLOCKED",
]
