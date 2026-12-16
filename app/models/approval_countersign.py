"""审批会签与委派（ADR-0346 WP6/WP7）—— 跨域共享三表。

会签 = 「N 个不同评审者批准才可进入 approved / 允许发布」：
- ``approval_countersign_configs``：一目标一配置（``(domain, target_id)``
  唯一；domain ∈ atlas=图集审批行 / workflow=工作流模板），required ≥ 2，
  active/cancelled 状态（撤销后目标回到单审批语义）；
- ``approval_countersign_approvals``：每次会签批准一行（``(config_id,
  reviewer)`` 唯一 —— 同评审者重复批准 DB 级兜底 + 服务层 typed 409）；
  ``delegated_by`` 非空 = 被委派者代批（委派链入账）；
- ``approval_delegations``：委派台账（append 式：撤回 = active→withdrawn
  行态翻转，行不删 —— 委派/撤回全程可审计；不扩 atlas_approval_events
  的闭词表 CHECK，DECISIONS D5）。

指针纪律：``config_id``/``target_id`` 均无 FK（同 atlas_approvals.job_id
无 FK 惯例）；投影列 ``domain``/``target_id``/``project_id`` 供查询侧
免联表。约定：String(36) PK hex；naive UTC DateTime。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Index, Integer, String, Text
from sqlalchemy import CheckConstraint
from sqlalchemy import text

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


#: 会签域词表（atlas=图集审批 / workflow=工作流模板发布门禁）。
COUNTERSIGN_DOMAINS = ("atlas", "workflow")


class ApprovalCountersignConfig(Base):
    """会签配置（一审批目标一行；required ≥ 2 才是会签）。"""

    __tablename__ = "approval_countersign_configs"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    domain = Column(String(16), nullable=False)
    #: atlas = AtlasApproval.id；workflow = Workflow.id（模板）。
    target_id = Column(String(64), nullable=False)
    project_id = Column(String(255), nullable=True)
    required_approvals = Column(Integer, nullable=False)
    #: active | cancelled（cancelled = 会签语义退役，行留账）。
    status = Column(String(16), nullable=False, default="active")
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        # 部分唯一索引：同一目标至多一个 **active** 会签配置（cancelled
        # 行留账不占位——驳回/重提周期可重建，审计只增不减）。
        Index("uq_approval_countersign_target", "domain", "target_id",
              unique=True,
              sqlite_where=text("status = 'active'"),
              postgresql_where=text("status = 'active'")),
        Index("idx_approval_countersign_project", "project_id", "status"),
        CheckConstraint(
            "domain IN ('atlas', 'workflow')",
            name="ck_approval_countersign_domain",
        ),
        CheckConstraint(
            "status IN ('active', 'cancelled')",
            name="ck_approval_countersign_status",
        ),
    )


class ApprovalCountersignApproval(Base):
    """会签批准行（一评审者一行；重复批准被唯一约束 + 服务层 409 拒绝）。"""

    __tablename__ = "approval_countersign_approvals"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    config_id = Column(String(36), nullable=False)
    domain = Column(String(16), nullable=False)
    target_id = Column(String(64), nullable=False)
    project_id = Column(String(255), nullable=True)
    reviewer = Column(String(255), nullable=False)
    #: 非空 = 被委派者代批（委派链入账；指向 ApprovalDelegation.delegator）。
    delegated_by = Column(String(255), nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    __table_args__ = (
        Index("uq_approval_countersign_reviewer", "config_id", "reviewer",
              unique=True),
        Index("idx_approval_countersign_approval_target",
              "domain", "target_id"),
        CheckConstraint(
            "domain IN ('atlas', 'workflow')",
            name="ck_approval_countersign_approval_domain",
        ),
    )


class ApprovalDelegation(Base):
    """评审委派台账（撤回 = 状态翻转，行不删——审计只增不减）。"""

    __tablename__ = "approval_delegations"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    config_id = Column(String(36), nullable=False)
    domain = Column(String(16), nullable=False)
    target_id = Column(String(64), nullable=False)
    project_id = Column(String(255), nullable=True)
    delegator = Column(String(255), nullable=False)
    delegatee = Column(String(255), nullable=False)
    reason = Column(Text, nullable=False)
    #: active | withdrawn（撤回留账；重新委派 = 新行）。
    status = Column(String(16), nullable=False, default="active")
    created_at = Column(DateTime, default=_utcnow)
    withdrawn_at = Column(DateTime, nullable=True)
    withdrawn_by = Column(String(255), nullable=True)

    __table_args__ = (
        Index("idx_approval_delegation_config", "config_id", "status"),
        Index("idx_approval_delegation_delegatee", "delegatee", "status"),
        CheckConstraint(
            "domain IN ('atlas', 'workflow')",
            name="ck_approval_delegation_domain",
        ),
        CheckConstraint(
            "status IN ('active', 'withdrawn')",
            name="ck_approval_delegation_status",
        ),
    )


__all__ = [
    "COUNTERSIGN_DOMAINS",
    "ApprovalCountersignApproval",
    "ApprovalCountersignConfig",
    "ApprovalDelegation",
]
