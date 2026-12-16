"""图集审批状态机（ADR-0338 WP3）—— draft → review → approved → published。

四个动作（全部入审计事件账）：``submit``（提交评审）/ ``approve``（批准）/
``reject``（驳回，review→draft 带 reason）/ ``publish``（发布）。

合法转移表（闭集合，非法转移 typed 409 ``atlas_approval_invalid_transition``）：
- submit:  draft   → review
- approve: review  → approved
- reject:  review  → draft
- publish: approved→ published（**门禁**：QA 第 1–8 门全通过 + job 已完成
  + 会签门槛达标（ADR-0346 WP6，人数不足 typed 409））

**会签模式（ADR-0346 WP6/WP7）**：``submit(countersign_required=N≥2)``
建 active 会签配置（``approval_countersign_*`` 表，引擎在
``workflow_runtime.approvals_countersign``）；review 态下的 approve =
记账（每评审者一行，重复批准 typed 409，活跃委派转移批准权），
**达到 N 个不同评审者**才翻转 approved；驳回撤销会签配置（重提周期
零陈旧批准）。单审批路径（countersign_required ≤1 / 无配置）行为
与 ADR-0338 完全一致（存量零变化）。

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
    countersign_required: int = 0,
) -> AtlasApproval:
    """提交评审（draft→review；actor = 提交者）。

    ``countersign_required >= 2``（ADR-0346 WP6）= 会签模式：建 active
    会签配置（recreate——重提周期零陈旧批准）并把审批行投影为
    countersign 形态；``<=1`` 保持单审批语义（存量行为零变化）。"""
    approval = ensure_approval(db, job_id=job_id, project_id=project_id,
                               session_id=session_id, owner_token=owner_token)
    # 转移先行（review P1-1）：非法转移 typed 409 时不得留下会签脏状态
    # （否则一次被拒绝的 submit 已静默重建配置/清零在途批准）。
    result = transition(db, approval, "submit", actor=actor, detail=detail)
    if countersign_required is not None and countersign_required >= 2:
        from app.services.workflow_runtime.approvals_countersign import (
            ensure_config,
        )

        ensure_config(
            db, domain="atlas", target_id=str(approval.id),
            project_id=project_id, required_approvals=int(countersign_required),
            created_by=actor, recreate=True)
        db.execute(
            update(AtlasApproval)
            .where(AtlasApproval.id == approval.id)
            .values(approval_mode="countersign",
                    required_approvals=int(countersign_required),
                    updated_at=_utcnow())
        )
        db.commit()
        db.refresh(result)
    return result


def approve(db: Session, *, job_id: int, actor: str, detail: str = "") -> AtlasApproval:
    """批准（review→approved；单审批语义）。

    会签模式下（ADR-0346 WP6）：批准 = 记账（每评审者一行，重复批准
    typed 409）；达到 ``required_approvals`` 才在本调用内翻转 approved
    （阈值前的批准不翻转状态、不写 approve 事件——审计事实在会签
    批准行，状态翻转移保持条件 UPDATE 语义）。"""
    approval = get_approval(db, job_id)
    if approval is None:
        raise AtlasApprovalError(
            "atlas_approval_not_found", f"job {job_id} 无审批行")
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        get_active_config,
        record_approval,
    )

    config = get_active_config(db, domain="atlas", target_id=str(approval.id))
    if config is not None and (approval.approval_status or "draft") == "review":
        try:
            _config, _delegated_by, reached = record_approval(
                db, config=config, reviewer=actor, detail=detail)
        except CountersignError as exc:
            # 引擎 typed 错误（重复批准 / 批准权已委派）映射为审批域
            # 同码 typed 错误（路由状态面共用 _approval_error_status）。
            raise AtlasApprovalError(exc.code, exc.detail)
        if reached:
            return transition(db, approval, "approve", actor=actor,
                              detail=detail or "countersign threshold reached")
        db.refresh(approval)
        return approval
    return transition(db, approval, "approve", actor=actor, detail=detail)


def reject(db: Session, *, job_id: int, actor: str, reason: str = "") -> AtlasApproval:
    """驳回（review→draft；reason 入事件账与审批行）。

    驳回同时撤销 active 会签配置（重提周期零陈旧批准；配置行留账
    cancelled，DECISIONS D5 审计只增不减）。"""
    approval = get_approval(db, job_id)
    if approval is None:
        raise AtlasApprovalError(
            "atlas_approval_not_found", f"job {job_id} 无审批行")
    from app.services.workflow_runtime.approvals_countersign import (
        cancel_config,
        get_active_config,
    )

    result = transition(db, approval, "reject", actor=actor, reason=reason)
    config = get_active_config(db, domain="atlas", target_id=str(approval.id))
    if config is not None:
        cancel_config(db, config)
    return result


def publish(
    db: Session,
    *,
    job_id: int,
    actor: str,
    result_summary: Any,
    detail: str = "",
) -> AtlasApproval:
    """发布（approved→published；**门禁**：QA 1–8 全过 + 会签门槛达
    标，证据入事件账）。"""
    approval = get_approval(db, job_id)
    if approval is None:
        raise AtlasApprovalError(
            "atlas_approval_not_found", f"job {job_id} 无审批行")
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        publish_gate,
    )

    # 会签门槛（ADR-0346 WP6）：active 配置未达阈值 → typed 409
    # （人数不足即发布被拒绝；进度在 detail 披露）。
    try:
        publish_gate(db, domain="atlas", target_id=str(approval.id),
                     error_code="atlas_approval_countersign_insufficient")
    except CountersignError as exc:
        raise AtlasApprovalError(exc.code, exc.detail)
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
