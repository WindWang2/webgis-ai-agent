"""图集审批状态机（ADR-0338 WP3）—— draft → review → approved → published。

四个动作（全部入审计事件账）：``submit``（提交评审）/ ``approve``（批准）/
``reject``（驳回，review→draft 带 reason）/ ``publish``（发布）。

合法转移表（闭集合，非法转移 typed 409 ``atlas_approval_invalid_transition``）：
- submit:  draft   → review
- approve: review  → approved
- reject:  review  → draft
- publish: approved→ published（**门禁**：QA 第 1–8 门全通过 + job 已完成）

发布门禁（``qa_gates_ok``）：``result_summary.qa`` 的每扇 applicable 门
（value 非 None）必须 True，``passed`` 必须 True——``preflight_passed``
缺席（旧 job / 直接 QA 构造面）按不可用处理：门禁**不通过**（诚实降级，
publish 需要完整证据）。``publish`` 幂等保护：published 为终态，重复
publish typed 409。

归属纪律（与提交面同款 OR 证明链 + 项目协作面）：
- submit：job 属主（``_ownership_predicate`` 同源谓词）；
- approve / reject / publish：**评审面**——认证用户 + 项目读权限
  （``get_project_with_auth``）；actor 全程入事件账（谁批的、谁发的）。

job 行（``analysis_tasks``）只读引用：审批态/事件都在本模块两表——
统一 durable 表零迁移零语义变化（DECISIONS D-6）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.atlas_approval import AtlasApproval, AtlasApprovalEvent

#: 审批状态词表（CHECK 兜底 + 服务层闭集合）。
APPROVAL_STATUSES = ("draft", "review", "approved", "published")
ACTIONS = ("submit", "approve", "reject", "publish")

#: 合法转移表：action → (from_status, to_status)。
_TRANSITIONS: Dict[str, tuple] = {
    "submit": ("draft", "review"),
    "approve": ("review", "approved"),
    "reject": ("review", "draft"),
    "publish": ("approved", "published"),
}

_MAX_REASON = 2000


class AtlasApprovalError(Exception):
    """typed 审批错误（路由映射：NOT_FOUND→404，转移非法→409，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ── 发布门禁（QA 1–8 全过）───────────────────────────────────────────────

#: 8 门观测面 = plan_diff 的落账面 7 门 + page_count_match（报告体现算
#: 门；publish 门禁对落账缺席者由 expected/rendered 复算）。权威清单
#: 直接 import（单一事实源，零漂移）。
from app.services.atlas_batch.plan_diff import QA_GATE_FIELDS as _QA_GATE_FIELDS_PLAN

QA_GATE_FIELDS = tuple(_QA_GATE_FIELDS_PLAN) + ("page_count_match",)


def qa_gates_ok(result_summary: Any) -> tuple[bool, List[str]]:
    """发布门禁判定：QA 1–8 全部 applicable 门 True 且 passed=True。

    ``result_summary`` = job 行 ``result_summary``（dict 或 ORM 对象）。
    返回 ``(ok, failed_fields)``：failed_fields 列出 False/缺席证据的门
    字段（诚实降级——``page_count_match`` 是报告体现算门，落账面缺席时
    由 expected/rendered 复算；两者皆缺席视为证据不全 → 不通过）。
    """
    summary = result_summary if isinstance(result_summary, dict) else {}
    qa = summary.get("qa") if isinstance(summary.get("qa"), dict) else {}
    if not qa:
        return False, ["qa_missing"]
    if qa.get("passed") is not True:
        return False, ["passed"]
    failed: List[str] = []
    expected = qa.get("page_count_expected")
    rendered = qa.get("page_count_rendered")
    for field in QA_GATE_FIELDS:
        if field == "page_count_match":
            value: Any = qa.get(field)
            if value is None and isinstance(expected, int) and isinstance(rendered, int):
                value = (expected == rendered)
        else:
            value = qa.get(field)
        if value is not True:
            failed.append(field)
    return (not failed), failed


# ── 状态机 ──────────────────────────────────────────────────────────────


def get_approval(db: Session, job_id: int) -> Optional[AtlasApproval]:
    """job 的审批行（缺席 = None，调用方按需惰性建）。"""
    return db.execute(
        select(AtlasApproval).where(AtlasApproval.job_id == int(job_id))
    ).scalar_one_or_none()


def list_events(db: Session, approval_id: str) -> List[AtlasApprovalEvent]:
    """审计事件（created_at/id 升序——时间线可重放）。"""
    return list(
        db.execute(
            select(AtlasApprovalEvent)
            .where(AtlasApprovalEvent.approval_id == approval_id)
            .order_by(AtlasApprovalEvent.created_at.asc(),
                      AtlasApprovalEvent.id.asc())
        ).scalars().all()
    )


def transition(
    db: Session,
    approval: AtlasApproval,
    action: str,
    *,
    actor: Optional[str] = None,
    reason: str = "",
    detail: str = "",
) -> AtlasApproval:
    """执行动作（闭集合转移 + 审计事件入账；非法转移 typed 409）。

    转移与事件同事务一次 commit（状态变更与证据不可分离）。
    并发纪律（review P1-2）：转移 = **条件 UPDATE**
    （``WHERE approval_status = :from``，rowcount==0 → typed 409）——
    DB 级闭集合，两个并发 approve 至多一个成功，审计账不可双写。
    """
    if action not in _TRANSITIONS:
        raise AtlasApprovalError(
            "atlas_approval_action_invalid", f"未知动作: {action!r}")
    from_status = approval.approval_status or "draft"
    to_status = _TRANSITIONS[action][1]
    expected_from = _TRANSITIONS[action][0]
    now = _utcnow()
    values: Dict[str, Any] = {
        "approval_status": to_status, "updated_at": now}
    if action == "submit":
        values.update(submitted_by=actor, submitted_at=now)
    elif action == "approve":
        values.update(reviewed_by=actor, reviewed_at=now)
    elif action == "reject":
        values.update(rejected_by=actor, rejected_at=now,
                      reject_reason=str(reason or "")[:_MAX_REASON])
    elif action == "publish":
        values.update(published_by=actor, published_at=now)
    result = db.execute(
        update(AtlasApproval)
        .where(
            AtlasApproval.id == approval.id,
            AtlasApproval.approval_status == expected_from,
        )
        .values(**values)
    )
    if result.rowcount == 0:
        db.rollback()
        raise AtlasApprovalError(
            "atlas_approval_invalid_transition",
            f"{action} 要求状态 {expected_from}，当前非 {expected_from}"
            "（并发转移已被拒绝）")
    db.add(AtlasApprovalEvent(
        approval_id=approval.id,
        job_id=approval.job_id,
        action=action,
        actor=actor,
        from_status=from_status,
        to_status=to_status,
        detail=str(detail or reason or "")[:_MAX_REASON],
        created_at=now,
    ))
    db.commit()
    db.refresh(approval)
    return approval


def ensure_approval(
    db: Session,
    *,
    job_id: int,
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    owner_token: Optional[str] = None,
) -> AtlasApproval:
    """惰性建审批行（一 job 一行；唯一约束兜底并发）。"""
    row = get_approval(db, job_id)
    if row is not None:
        return row
    row = AtlasApproval(
        job_id=int(job_id),
        project_id=project_id,
        session_id=session_id,
        owner_token=owner_token,
        approval_status="draft",
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def submit_for_review(
    db: Session, *, job_id: int, actor: str,
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    detail: str = "",
) -> AtlasApproval:
    """提交评审（draft→review；actor = 提交者）。"""
    approval = ensure_approval(db, job_id=job_id, project_id=project_id,
                               session_id=session_id, owner_token=owner_token)
    return transition(db, approval, "submit", actor=actor, detail=detail)


def approve(db: Session, *, job_id: int, actor: str, detail: str = "") -> AtlasApproval:
    """批准（review→approved）。"""
    approval = get_approval(db, job_id)
    if approval is None:
        raise AtlasApprovalError(
            "atlas_approval_not_found", f"job {job_id} 无审批行")
    return transition(db, approval, "approve", actor=actor, detail=detail)


def reject(db: Session, *, job_id: int, actor: str, reason: str = "") -> AtlasApproval:
    """驳回（review→draft；reason 入事件账与审批行）。"""
    approval = get_approval(db, job_id)
    if approval is None:
        raise AtlasApprovalError(
            "atlas_approval_not_found", f"job {job_id} 无审批行")
    return transition(db, approval, "reject", actor=actor, reason=reason)


def publish(
    db: Session,
    *,
    job_id: int,
    actor: str,
    result_summary: Any,
    detail: str = "",
) -> AtlasApproval:
    """发布（approved→published；**门禁**：QA 1–8 全过，证据入事件账）。"""
    approval = get_approval(db, job_id)
    if approval is None:
        raise AtlasApprovalError(
            "atlas_approval_not_found", f"job {job_id} 无审批行")
    ok, failed = qa_gates_ok(result_summary)
    if not ok:
        # 门禁失败是 422（证据面），不是 409（转移面）——语义分离。
        raise AtlasApprovalError(
            "atlas_approval_publish_gate_failed",
            "QA 门禁未全通过: " + ", ".join(failed[:8]))
    evidence = f"qa_gates=8/8 passed; {detail}" if detail else "qa_gates=8/8 passed"
    return transition(db, approval, "publish", actor=actor, detail=evidence)


__all__ = [
    "ACTIONS",
    "APPROVAL_STATUSES",
    "AtlasApprovalError",
    "QA_GATE_FIELDS",
    "approve",
    "ensure_approval",
    "get_approval",
    "list_events",
    "publish",
    "qa_gates_ok",
    "reject",
    "submit_for_review",
]
