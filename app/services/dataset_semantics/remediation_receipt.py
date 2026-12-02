"""修复 → 同一 readiness 再验证回执（GOAL-20261201-02 WP06 · G2）。

问题（2026-12-01 基线实证）：``execute_repair`` 产出新 ref + repair_evidence，
但生产路径（工具 / REST）**从不复评** —— 用户与 Agent 看不到"修复后是否
真的就绪"，``resolved`` 无从谈起。``repair_transaction`` 的 verify 段实现
完整却零生产调用点。

本模块补齐闭环的**再验证段**（不改执行器、不造第二质量引擎）：

1. before/after 双画像：两侧都走统一 ``build_profile_for_payload``
   （单趟有界扫描：≤50k 行确定性步长采样；值样本 ≤200/字段、字段 ≤256；
   语义+lib 检查聚合，与 DQH v1 同一 gate 四态）；
2. 冲突检测：预览期内容锚（``expected_content_digest``）与执行输入锚
   （``content_digest_before``）不一致 → ``conflict``，绝不把旧预览的
   收据挂到已变化的数据上（WP10 场景 7）；
3. 修复产物语义身份证：best-effort 铸造 descriptor 并落 semantic store
   （失败如实披露 ``descriptor_error``，不影响修复与回执）；
4. 裁决：``resolved`` 仅在再验证 gate=ready 且无残留 addressed 码时成立；
   ``unknown``（证据不足）绝不等于 resolved；blocked → unresolved。

红线：纯读复评 + 加性身份铸造；绝不改写源载荷、绝不自动执行修复操作；
失败/冲突保留原资产与可追溯状态（回执自带 before/after digest）。
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Sequence

logger = logging.getLogger(__name__)

#: 回执版本（fail-closed：消费方按版本解释字段）。
RECEIPT_VERSION = "remediation-receipt.v1"

#: 有界披露帽（与 repair_evidence ≤16 ops/≤16 码同约定）。
_MAX_CODES = 16
_MAX_RESIDUAL_ISSUES = 8

STATUS_RESOLVED = "resolved"
STATUS_PARTIALLY_RESOLVED = "partially_resolved"
STATUS_UNRESOLVED = "unresolved"
STATUS_CONFLICT = "conflict"
STATUS_FAILED = "failed"


@dataclass
class RemediationReceipt:
    """修复再验证回执（有界、版本化、可序列化）。"""

    version: str = RECEIPT_VERSION
    status: str = STATUS_FAILED
    source_ref: str = ""
    repaired_ref: str = ""
    repaired_descriptor_fingerprint: str = ""
    descriptor_minted: bool = False
    descriptor_stored: bool = False
    descriptor_error: str = ""
    operations: List[str] = field(default_factory=list)
    plan_id: str = ""
    addressed_codes: List[str] = field(default_factory=list)
    codes_truncated: bool = False
    resolved_codes: List[str] = field(default_factory=list)
    unresolved_codes: List[str] = field(default_factory=list)
    before_gate: str = ""
    after_gate: str = ""
    before_profile_digest: str = ""
    after_profile_digest: str = ""
    before_issues_total: int = 0
    after_issues_total: int = 0
    residual_issues: List[Dict[str, str]] = field(default_factory=list)
    content_digest_before: str = ""
    content_digest_after: str = ""
    evidence_tier: str = "bounded_sample"
    rules_version: str = "dq-profile.v1"
    conflict_reason: str = ""
    recheck_error: str = ""
    rechecked_at: str = ""

    def to_bounded_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "source_ref": self.source_ref[:80],
            "repaired_ref": self.repaired_ref[:80],
            "repaired_descriptor_fingerprint":
                self.repaired_descriptor_fingerprint[:64],
            "descriptor_minted": bool(self.descriptor_minted),
            "descriptor_stored": bool(self.descriptor_stored),
            "descriptor_error": self.descriptor_error[:200] or None,
            "operations": [str(o)[:32] for o in self.operations[:_MAX_CODES]],
            "plan_id": self.plan_id[:64] or None,
            "addressed_codes": [str(c)[:64] for c in self.addressed_codes[:_MAX_CODES]],
            "codes_truncated": bool(self.codes_truncated),
            "resolved_codes": [str(c)[:64] for c in self.resolved_codes[:_MAX_CODES]],
            "unresolved_codes":
                [str(c)[:64] for c in self.unresolved_codes[:_MAX_CODES]],
            "before_gate": self.before_gate[:16],
            "after_gate": self.after_gate[:16],
            "before_profile_digest": self.before_profile_digest[:64],
            "after_profile_digest": self.after_profile_digest[:64],
            "before_issues_total": int(self.before_issues_total),
            "after_issues_total": int(self.after_issues_total),
            "residual_issues": list(self.residual_issues[:_MAX_RESIDUAL_ISSUES]),
            "content_digest_before": self.content_digest_before[:64],
            "content_digest_after": self.content_digest_after[:64],
            "evidence_tier": self.evidence_tier,
            "rules_version": self.rules_version,
            "conflict_reason": self.conflict_reason[:200] or None,
            "recheck_error": self.recheck_error[:200] or None,
            "rechecked_at": self.rechecked_at,
        }


def _code_of(issue: Any) -> str:
    return str(getattr(getattr(issue, "code", ""), "value",
                       getattr(issue, "code", "")))[:64]


def _issue_codes(profile: Any) -> set:
    return {_code_of(i) for i in (getattr(profile, "issues", None) or [])}


def _residual_issue_dicts(profile: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for issue in (getattr(profile, "issues", None) or [])[:_MAX_RESIDUAL_ISSUES]:
        out.append({
            "code": _code_of(issue),
            "severity": str(getattr(issue, "severity", ""))[:16],
            "field": str(getattr(issue, "field", "") or "")[:64],
        })
    return out


def _converge_status(
    *,
    before_gate: str,
    after_gate: str,
    unresolved_codes: Sequence[str],
    resolved_codes: Sequence[str] = (),
    issues_improved: bool = False,
) -> str:
    """再验证裁决（unknown ≠ resolved；blocked → unresolved）。

    部分解决需要**正向改进证据**：resolved_codes 非空或问题总数下降 ——
    修复后毫无改进时如实 unresolved（R1 修复）。
    """
    if after_gate == "blocked":
        return STATUS_UNRESOLVED
    if after_gate == "unknown":
        return STATUS_UNRESOLVED
    if after_gate == "ready" and not unresolved_codes:
        return STATUS_RESOLVED
    if resolved_codes or issues_improved:
        return STATUS_PARTIALLY_RESOLVED
    return STATUS_UNRESOLVED


async def _mint_repaired_descriptor(
    *, session_id: str, repaired_ref: str, payload: Dict[str, Any], crs: str,
) -> tuple[str, str]:
    """修复产物 descriptor 铸造 + 落库（best-effort）。返回 (fingerprint, error)。"""
    try:
        from app.lib.data.profile import DatasetProfileV3, profile_features
        from app.services.dataset_semantics import (
            derive_descriptor_from_v3,
            get_dataset_semantic_store,
        )

        features = payload.get("features")
        if not isinstance(features, list):
            features = [payload] if payload.get("type") == "Feature" else []

        def _mint() -> Any:
            vp, quality = profile_features(features, crs=crs)
            v3 = DatasetProfileV3(
                target_ref=str(repaired_ref)[:80],
                category="vector",
                crs=crs,
                extent=vp.extent,
                vector=vp,
                profile_quality=quality,
            )
            return derive_descriptor_from_v3(v3, dataset_key=str(repaired_ref))

        descriptor = await asyncio.to_thread(_mint)
        fingerprint = str(getattr(descriptor, "descriptor_fingerprint", "") or "")
        if not fingerprint:
            return "", "descriptor_fingerprint_empty"
        put = await get_dataset_semantic_store().put(
            str(session_id), str(repaired_ref), descriptor)
        if not getattr(put, "ok", False):
            return "", f"store:{getattr(put, 'reason_code', 'unknown')}"
        return fingerprint, ""
    except Exception as exc:  # noqa: BLE001 — 身份铸造失败不影响回执主裁决
        return "", str(exc)[:200]


async def build_remediation_receipt(
    *,
    original_payload: Any,
    repaired_payload: Any,
    source_ref: str = "",
    repaired_ref: str = "",
    operations: Sequence[str] = (),
    issue_codes: Sequence[str] = (),
    plan_id: str = "",
    content_digest_before: str = "",
    content_digest_after: str = "",
    expected_content_digest: str = "",
    session_id: str = "",
    crs: str = "",
) -> RemediationReceipt:
    """修复后同一 readiness 再验证（有界；失败如实降级为 failed 回执）。"""
    all_addressed = [str(c)[:64] for c in (issue_codes or [])]
    receipt = RemediationReceipt(
        source_ref=str(source_ref or ""),
        repaired_ref=str(repaired_ref or ""),
        operations=[str(o)[:32] for o in (operations or [])[:_MAX_CODES]],
        plan_id=str(plan_id or "")[:64],
        addressed_codes=all_addressed[:_MAX_CODES],
        codes_truncated=len(all_addressed) > _MAX_CODES,
        content_digest_before=str(content_digest_before or "")[:64],
        content_digest_after=str(content_digest_after or "")[:64],
        rechecked_at=datetime.now(timezone.utc).isoformat(),
    )
    # 冲突：预览期锚 ≠ 执行输入锚（数据在预览与执行之间被替换/更新）。
    if (expected_content_digest and content_digest_before
            and str(expected_content_digest)[:64] != str(content_digest_before)[:64]):
        receipt.status = STATUS_CONFLICT
        receipt.conflict_reason = (
            "预览期数据锚与执行输入不一致（数据已更新）——"
            "旧预览的修复不得标记为 resolved，请基于最新数据重新预览")
        return receipt

    try:
        from app.services.data_quality.profile import build_profile_for_payload

        before_profile, after_profile = await asyncio.gather(
            asyncio.to_thread(
                build_profile_for_payload, original_payload,
                target_ref=str(source_ref or ""), crs=crs),
            asyncio.to_thread(
                build_profile_for_payload, repaired_payload,
                target_ref=str(repaired_ref or ""), crs=crs),
        )
    except Exception as exc:  # noqa: BLE001 — 复评失败不否定修复产物
        logger.warning("[RemediationReceipt] recheck failed: %s", exc)
        receipt.status = STATUS_FAILED
        receipt.recheck_error = str(exc)[:200]
        return receipt

    after_codes = _issue_codes(after_profile)
    addressed = set(all_addressed)  # 收敛用全集；回执展示才截断
    receipt.before_gate = str(getattr(before_profile, "gate", "") or "")
    receipt.after_gate = str(getattr(after_profile, "gate", "") or "")
    receipt.before_profile_digest = str(
        getattr(before_profile, "profile_digest", "") or "")
    receipt.after_profile_digest = str(
        getattr(after_profile, "profile_digest", "") or "")
    receipt.before_issues_total = len(getattr(before_profile, "issues", []) or [])
    receipt.after_issues_total = len(getattr(after_profile, "issues", []) or [])
    receipt.residual_issues = _residual_issue_dicts(after_profile)
    if addressed:
        receipt.resolved_codes = sorted(addressed - after_codes)
        receipt.unresolved_codes = sorted(addressed & after_codes)
    receipt.status = _converge_status(
        before_gate=receipt.before_gate,
        after_gate=receipt.after_gate,
        unresolved_codes=receipt.unresolved_codes,
        resolved_codes=receipt.resolved_codes,
        issues_improved=(
            receipt.after_issues_total < receipt.before_issues_total),
    )

    # 修复产物语义身份证（best-effort；失败披露不阻断）。
    if session_id and repaired_ref and isinstance(repaired_payload, dict):
        fp, err = await _mint_repaired_descriptor(
            session_id=str(session_id), repaired_ref=str(repaired_ref),
            payload=repaired_payload, crs=crs)
        receipt.repaired_descriptor_fingerprint = fp
        receipt.descriptor_minted = bool(fp)
        receipt.descriptor_stored = bool(fp) and not err
        receipt.descriptor_error = err
    return receipt


__all__ = [
    "RECEIPT_VERSION",
    "RemediationReceipt",
    "build_remediation_receipt",
    "STATUS_RESOLVED",
    "STATUS_PARTIALLY_RESOLVED",
    "STATUS_UNRESOLVED",
    "STATUS_CONFLICT",
    "STATUS_FAILED",
]
