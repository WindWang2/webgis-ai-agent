"""图集审批（ADR-0338 WP3）—— 图集 job 的发布审批状态机与审计事件。

状态机：``draft → review → approved → published``，四个动作
submit（提交评审）/ approve（批准）/ reject（驳回，review→draft）/
publish（发布）。非法转移在服务层 typed 409 拒绝；DB 层 CHECK 词表兜底。

``atlas_approvals`` 一 job 一行（``job_id`` 唯一；job 行 = 统一 durable
表 ``analysis_tasks`` 的图集行，此处只存 job_id 指针——与 durable_job_id
同款无 FK 指针惯例，job 删除不连带销毁审批证据）。
``atlas_approval_events`` 是 append-only 审计事件（from/to status +
actor），发布门禁（QA 1–8 全过）的判定证据在事件 detail 里留痕。

归属：审批行冗余 ``project_id``/``session_id``/``owner_token``（job 行
归属三元组的投影），查询侧用于归属谓词（与模板/提交面同纪律）。
约定：领域表 String(36) PK；naive UTC DateTime。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String, Text
from sqlalchemy import CheckConstraint

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AtlasApproval(Base):
    """图集 job 审批态（一 job 一行）。"""

    __tablename__ = "atlas_approvals"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    job_id = Column(BigInteger, nullable=False)
    project_id = Column(String(255), nullable=True)
    session_id = Column(String(255), nullable=True)
    owner_token = Column(String(64), nullable=True)
    #: draft | review | approved | published（终态）。
    approval_status = Column(String(16), nullable=False, default="draft")
    #: single（缺省/NULL = 存量单审批语义）| countersign（ADR-0346 WP6：
    #: N 个不同评审者批准才可 approved；计数行在 approval_countersign_* 表）。
    approval_mode = Column(String(16), nullable=True)
    #: 会签门槛数（approval_mode='countersign' 时 ≥ 2；其余 NULL）。
    required_approvals = Column(Integer, nullable=True)
    submitted_by = Column(String(255), nullable=True)
    submitted_at = Column(DateTime, nullable=True)
    reviewed_by = Column(String(255), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    published_by = Column(String(255), nullable=True)
    published_at = Column(DateTime, nullable=True)
    rejected_by = Column(String(255), nullable=True)
    rejected_at = Column(DateTime, nullable=True)
    reject_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("uq_atlas_approval_job", "job_id", unique=True),
        Index("idx_atlas_approval_project", "project_id", "approval_status"),
        CheckConstraint(
            "approval_status IN ('draft', 'review', 'approved', 'published')",
            name="ck_atlas_approval_status",
        ),
    )


class AtlasApprovalEvent(Base):
    """审批审计事件（append-only；submit/approve/reject/publish）。"""

    __tablename__ = "atlas_approval_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    approval_id = Column(String(36), nullable=False)
    job_id = Column(BigInteger, nullable=True)
    #: submit | approve | reject | publish。
    action = Column(String(16), nullable=False)
    actor = Column(String(255), nullable=True)
    from_status = Column(String(16), nullable=True)
    to_status = Column(String(16), nullable=True)
    #: 动作明细（驳回原因 / 发布门禁证据摘要等）。
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    __table_args__ = (
        Index("idx_atlas_approval_event_approval", "approval_id", "created_at"),
        CheckConstraint(
            "action IN ('submit', 'approve', 'reject', 'publish')",
            name="ck_atlas_approval_event_action",
        ),
    )


__all__ = ["AtlasApproval", "AtlasApprovalEvent"]
