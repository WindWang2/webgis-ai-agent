"""审批会签与委派引擎（ADR-0346 WP6/WP7）—— 跨域共享（atlas/workflow）。

语义（DECISIONS D4/D5）：
- **会签** = ``approval_countersign_configs`` 的 active 行（required ≥ 2）
  是唯一事实源；每次批准一行 ``approval_countersign_approvals``
  (``(config_id, reviewer)`` 唯一——同评审者重复批准 typed 409）；
  达到阈值才翻转目标状态（图集域由 ``approvals.transition`` 落
  approved；工作流域解锁 publish 门禁）。批准进度可查询
  （``progress``）；驳回/重新提交周期以 ``recreate`` 保证干净重开。
- **委派** = reviewer 把自己的会签批准权转移给同项目另一位具备
  reviewer 角色的成员（或项目 owner）：理由必填（审计列留账）、
  撤回 = active→withdrawn 行态翻转（行不删，审计只增不减）、
  **活跃委派期间原评审者不能自批**（批准权已转移，typed 409）；
  被委派者批准计入会签（``delegated_by`` 入账）。

跨域纪律：本模块不感知图集状态机（atlas 侧由
``app.services.atlas_batch.approvals`` 调度）；工作流域 publish 门禁
由模板发布路由直接调 ``publish_gate``。RBAC 复用
``approval_rbac``（reviewer 判定 / owner 超集，语义零变化）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.approval_countersign import (
    COUNTERSIGN_DOMAINS,
    ApprovalCountersignApproval,
    ApprovalCountersignConfig,
    ApprovalDelegation,
)
from app.services.workflow_runtime.approval_rbac import ROLE_REVIEWER, granted_roles

_MAX_REASON = 2000

#: typed 错误码（路由映射：404 不泄露 / 409 冲突 / 422 证据面）。
DUPLICATE = "approval_countersign_duplicate"
TRANSFERRED = "approval_delegation_transferred"
DELEGATION_ACTIVE = "approval_delegation_active_exists"
DELEGATION_SELF = "approval_delegation_self"
DELEGATION_NOT_FOUND = "approval_delegation_not_found"
DELEGATION_WITHDRAWN = "approval_delegation_already_withdrawn"
DELEGATEE_NOT_REVIEWER = "approval_delegatee_not_reviewer"
DELEGATION_REASON_REQUIRED = "approval_delegation_reason_required"
CONFIG_INVALID = "approval_countersign_config_invalid"
NOT_FOUND = "approval_countersign_not_found"
INSUFFICIENT_ATLAS = "atlas_approval_countersign_insufficient"
INSUFFICIENT_WORKFLOW = "workflow_template_countersign_insufficient"


class CountersignError(Exception):
    """typed 会签/委派错误（路由映射：NOT_FOUND→404；冲突→409；其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


# ── 会签配置 ─────────────────────────────────────────────────────────


def get_active_config(
    db: Session, *, domain: str, target_id: str,
) -> Optional[ApprovalCountersignConfig]:
    """目标当前生效的会签配置（无 = None，单审批语义）。"""
    return db.execute(
        select(ApprovalCountersignConfig).where(
            ApprovalCountersignConfig.domain == domain,
            ApprovalCountersignConfig.target_id == str(target_id),
            ApprovalCountersignConfig.status == "active",
        )
    ).scalar_one_or_none()


def ensure_config(
    db: Session,
    *,
    domain: str,
    target_id: str,
    project_id: Optional[str] = None,
    required_approvals: int,
    created_by: Optional[str] = None,
    recreate: bool = False,
) -> ApprovalCountersignConfig:
    """取/建会签配置（required ≥ 2 才是会签）。

    ``recreate=True``（图集重新提交评审周期）= 先取消既有 active 再建
    新配置——新周期零陈旧批准；缺省幂等返回既有 active 配置。"""
    if domain not in COUNTERSIGN_DOMAINS:
        raise CountersignError(
            CONFIG_INVALID, f"domain 必须是 {', '.join(COUNTERSIGN_DOMAINS)}")
    if not isinstance(required_approvals, int) or isinstance(
            required_approvals, bool) or required_approvals < 2:
        raise CountersignError(
            CONFIG_INVALID, "required_approvals 必须 ≥ 2（单人批准用单审批模式）")
    existing = get_active_config(db, domain=domain, target_id=str(target_id))
    if existing is not None and not recreate:
        return existing
    if existing is not None:
        existing.status = "cancelled"
        existing.updated_at = _utcnow()
        db.commit()
    row = ApprovalCountersignConfig(
        id=f"cscfg_{uuid.uuid4().hex[:24]}",
        domain=domain,
        target_id=str(target_id),
        project_id=project_id,
        required_approvals=int(required_approvals),
        status="active",
        created_by=created_by,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # 并发双建竞态：部分唯一索引（active 行）拒绝第二个插入 →
        # 回滚并返回既有 active 配置（幂等语义，不向调用方泄漏 500）。
        db.rollback()
        winner = get_active_config(db, domain=domain, target_id=str(target_id))
        if winner is not None:
            return winner
        raise
    db.refresh(row)
    return row


def cancel_config(db: Session, config: ApprovalCountersignConfig) -> None:
    """撤销会签（驳回进 draft 时调用；幂等——已 cancelled 无操作）。"""
    if config.status != "active":
        return
    config.status = "cancelled"
    config.updated_at = _utcnow()
    db.commit()


# ── 批准记账 ─────────────────────────────────────────────────────────


def _active_outgoing_delegation(
    db: Session, config_id: str, reviewer: str,
) -> Optional[ApprovalDelegation]:
    return db.execute(
        select(ApprovalDelegation).where(
            ApprovalDelegation.config_id == config_id,
            ApprovalDelegation.delegator == str(reviewer),
            ApprovalDelegation.status == "active",
        )
    ).scalar_one_or_none()


def _active_incoming_delegation(
    db: Session, config_id: str, reviewer: str,
) -> Optional[ApprovalDelegation]:
    # 多重委派竞态兜底：取最早一条（正常流程至多一条——create_delegation
    # 对 delegatee 已有活跃委派 typed 409）。
    return db.execute(
        select(ApprovalDelegation).where(
            ApprovalDelegation.config_id == config_id,
            ApprovalDelegation.delegatee == str(reviewer),
            ApprovalDelegation.status == "active",
        ).order_by(ApprovalDelegation.created_at.asc(),
                   ApprovalDelegation.id.asc())
    ).scalars().first()


def record_approval(
    db: Session,
    *,
    config: ApprovalCountersignConfig,
    reviewer: str,
    detail: str = "",
) -> tuple[ApprovalCountersignConfig, str, bool]:
    """记一笔会签批准 → (config, delegated_by, threshold_reached)。

    - 同评审者重复批准 → typed 409 ``approval_countersign_duplicate``；
    - 评审者已把批准权委派出去 → typed 409
      ``approval_delegation_transferred``（先撤回委派再自批）；
    - 评审者是活跃委派的被委派方 → ``delegated_by`` 记委派链（计入会签）；
    - 达到 ``required_approvals`` → ``threshold_reached=True``（调用方
      同事务翻转目标状态）。

    行唯一约束（``(config_id, reviewer)``）是 DB 级兜底：并发双批准
    至多一行落库。"""
    reviewer = str(reviewer)
    dup = db.execute(
        select(ApprovalCountersignApproval).where(
            ApprovalCountersignApproval.config_id == config.id,
            ApprovalCountersignApproval.reviewer == reviewer,
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise CountersignError(
            DUPLICATE, f"{reviewer} 已批准过（会签要求 {config.required_approvals}"
            " 个不同评审者）")
    outgoing = _active_outgoing_delegation(db, config.id, reviewer)
    if outgoing is not None:
        raise CountersignError(
            TRANSFERRED,
            f"批准权已委派给 {outgoing.delegatee}；先撤回委派再自批")
    incoming = _active_incoming_delegation(db, config.id, reviewer)
    delegated_by = incoming.delegator if incoming is not None else None
    db.add(ApprovalCountersignApproval(
        id=f"csapr_{uuid.uuid4().hex[:24]}",
        config_id=config.id,
        domain=config.domain,
        target_id=config.target_id,
        project_id=config.project_id,
        reviewer=reviewer,
        delegated_by=delegated_by,
        detail=str(detail or "")[:_MAX_REASON],
        created_at=_utcnow(),
    ))
    db.commit()
    count = count_approvals(db, config=config)
    return config, (delegated_by or ""), count >= config.required_approvals


def count_approvals(
    db: Session, *, config: ApprovalCountersignConfig,
) -> int:
    """不同评审者批准计数（唯一约束保证 distinct）。"""
    rows = db.execute(
        select(ApprovalCountersignApproval).where(
            ApprovalCountersignApproval.config_id == config.id)
    ).scalars().all()
    return len({str(r.reviewer) for r in rows})


def publish_gate(
    db: Session,
    *,
    domain: str,
    target_id: str,
    error_code: str,
) -> None:
    """发布门禁：active 会签未达阈值 → typed 409（含进度披露）。

    无 active 配置 = 单审批语义，零干预（既有发布路径零变化）。"""
    config = get_active_config(db, domain=domain, target_id=str(target_id))
    if config is None:
        return
    count = count_approvals(db, config=config)
    if count < config.required_approvals:
        raise CountersignError(
            error_code,
            f"会签进度 {count}/{config.required_approvals}，未达门槛不得进入"
            "发布（进度见 GET …/countersign）")


# ── 进度查询 ─────────────────────────────────────────────────────────


def progress(
    db: Session, *, config: ApprovalCountersignConfig,
) -> Dict[str, object]:
    """会签进度（批准明细 + 委派台账 + 缺口；审批面板数据源）。"""
    approvals = list(db.execute(
        select(ApprovalCountersignApproval)
        .where(ApprovalCountersignApproval.config_id == config.id)
        .order_by(ApprovalCountersignApproval.created_at.asc(),
                  ApprovalCountersignApproval.id.asc())
    ).scalars().all())
    delegations = list(db.execute(
        select(ApprovalDelegation)
        .where(ApprovalDelegation.config_id == config.id)
        .order_by(ApprovalDelegation.created_at.asc(),
                  ApprovalDelegation.id.asc())
    ).scalars().all())
    count = len({str(a.reviewer) for a in approvals})
    return {
        "domain": config.domain,
        "target_id": config.target_id,
        "required_approvals": int(config.required_approvals),
        "approval_count": count,
        "outstanding": max(0, int(config.required_approvals) - count),
        "threshold_reached": count >= int(config.required_approvals),
        "approvals": [approval_view(a) for a in approvals],
        "delegations": [delegation_view(d) for d in delegations],
    }


def approval_view(row: ApprovalCountersignApproval) -> Dict[str, object]:
    return {
        "reviewer": row.reviewer,
        "delegated_by": row.delegated_by,
        "detail": str(row.detail or ""),
        "created_at": str(row.created_at or ""),
    }


def delegation_view(row: ApprovalDelegation) -> Dict[str, object]:
    return {
        "id": row.id,
        "delegator": row.delegator,
        "delegatee": row.delegatee,
        "reason": str(row.reason or ""),
        "status": row.status,
        "created_at": str(row.created_at or ""),
        "withdrawn_at": str(row.withdrawn_at or ""),
        "withdrawn_by": row.withdrawn_by,
    }


# ── 委派 ─────────────────────────────────────────────────────────────


def _delegatee_qualified(
    db: Session, project_id: Optional[str], delegatee: str,
) -> bool:
    """被委派方资格：项目 reviewer 授权行 或 项目 owner（RBAC 同源）。"""
    if not project_id:
        return False
    if ROLE_REVIEWER in granted_roles(db, str(project_id), delegatee):
        return True
    from app.models.project import Project

    owner_id = db.execute(
        select(Project.owner_id).where(Project.id == str(project_id))
    ).scalar_one_or_none()
    return owner_id is not None and str(owner_id) == delegatee


def create_delegation(
    db: Session,
    *,
    config: ApprovalCountersignConfig,
    delegator: str,
    delegatee: str,
    reason: str,
) -> ApprovalDelegation:
    """建委派（理由必填 ≤2000；活跃委派唯一；资格同 RBAC reviewer 面）。"""
    delegator = str(delegator)
    delegatee = str(delegatee)
    if not str(reason or "").strip():
        raise CountersignError(
            DELEGATION_REASON_REQUIRED, "委派必须给出理由（审计入账）")
    if delegator == delegatee:
        raise CountersignError(
            DELEGATION_SELF, "不能把评审委派给自己")
    if _active_outgoing_delegation(db, config.id, delegator) is not None:
        raise CountersignError(
            DELEGATION_ACTIVE,
            f"{delegator} 已有活跃委派（先撤回再重新委派）")
    busy_delegatee = db.execute(
        select(ApprovalDelegation).where(
            ApprovalDelegation.config_id == config.id,
            ApprovalDelegation.delegatee == delegatee,
            ApprovalDelegation.status == "active",
        ).limit(1)
    ).scalars().first()
    if busy_delegatee is not None:
        # review P1-2：被委派方至多持有一条活跃委派链（多链叠加令
        # delegated_by 归属失真）→ typed 409。
        raise CountersignError(
            DELEGATION_ACTIVE,
            f"{delegatee} 已持有活跃委派（来自 "
            f"{busy_delegatee.delegator}）；一人至多承接一条转移")
    if not _delegatee_qualified(db, config.project_id, delegatee):
        raise CountersignError(
            DELEGATEE_NOT_REVIEWER,
            f"被委派方 {delegatee} 需是同项目 reviewer 授权成员或项目 owner")
    row = ApprovalDelegation(
        id=f"csdlg_{uuid.uuid4().hex[:24]}",
        config_id=config.id,
        domain=config.domain,
        target_id=config.target_id,
        project_id=config.project_id,
        delegator=delegator,
        delegatee=delegatee,
        reason=str(reason)[:_MAX_REASON],
        status="active",
        created_at=_utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def withdraw_delegation(
    db: Session,
    *,
    delegation_id: str,
    actor: str,
    is_owner: bool = False,
) -> ApprovalDelegation:
    """撤回委派（delegator 本人或项目 owner；active→withdrawn 行留账）。"""
    row = db.execute(
        select(ApprovalDelegation).where(
            ApprovalDelegation.id == str(delegation_id))
    ).scalar_one_or_none()
    if row is None or (str(row.delegator) != str(actor) and not is_owner):
        # 不存在 / 无权撤回同一 404（不泄露台账存在性）。
        raise CountersignError(
            NOT_FOUND, f"委派 {delegation_id} 不存在")
    if row.status != "active":
        raise CountersignError(
            DELEGATION_WITHDRAWN, "委派已撤回（幂等拒绝重复撤回）")
    row.status = "withdrawn"
    row.withdrawn_at = _utcnow()
    row.withdrawn_by = str(actor)
    db.commit()
    db.refresh(row)
    return row


__all__ = [
    "COUNTERSIGN_DOMAINS",
    "CountersignError",
    "cancel_config",
    "count_approvals",
    "create_delegation",
    "delegation_view",
    "ensure_config",
    "get_active_config",
    "progress",
    "publish_gate",
    "record_approval",
    "withdraw_delegation",
]
