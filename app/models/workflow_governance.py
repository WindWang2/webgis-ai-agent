"""工作流治理三表（ADR-0341）：运行 SLA / 模板订阅跟踪 / 审批角色授权。

- ``workflow_slas``：project / workflow 作用域（与 ``workflow_budgets``
  同款目标维度词表）× 三项声明（``max_duration_ms`` / ``min_success_rate``
  / ``max_queue_minutes``，均可空 = 该项不判）+ 评估状态机位
  （``last_state ∈ (ok, breached, NULL=未评估)`` + ``last_evaluated_run_id``
  幂等位——同一 run 至多评估一次，读路径物化纪律）。
- ``template_subscriptions``：跨项目模板订阅的**跟踪登记**（v5 订阅 =
  副本行溯源列，无独立订阅行——本表补「自动跟踪上游版本」所需维度）：
  ``tracking ∈ (latest, pinned)``（默认 pinned = 手动固定版本不受上游
  发布影响）× ``auto_upgrade``（opt-in 自动升级草稿）×
  ``last_seen_version``（事件判定的版本基线）。
- ``approval_role_grants``：项目审批角色授权（``submitter`` /
  ``reviewer`` / ``publisher`` 多值，逗号分隔单列）；项目 owner 恒超集
  （全动作），授权行是**新增**授权面（不改变既有 owner 语义）。词表
  校验在服务层（逐词拆分）；CHECK 只做方言可移植的形状兜底。

布尔列一律布尔字面量/参数化（迁移 0118 教训：Boolean 列禁整数字面量）。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Float, Index, Integer, String
from sqlalchemy import CheckConstraint

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class WorkflowSla(Base):
    """运行 SLA 声明（project / workflow 作用域 × 三项判据）。"""

    __tablename__ = "workflow_slas"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    #: project | workflow（目标维度，与 workflow_budgets.scope 同词表）。
    scope = Column(String(16), nullable=False)
    project_id = Column(String(255), nullable=False)
    #: scope=workflow 时的目标工作流；scope=project 恒 NULL。
    workflow_id = Column(String(255), nullable=True)
    #: 最大运行时长（毫秒；NULL = 不判）。
    max_duration_ms = Column(BigInteger, nullable=True)
    #: 成功率下限（0 < rate <= 1；NULL = 不判）。
    min_success_rate = Column(Float, nullable=True)
    #: 最大排队时长（分钟；NULL = 不判；仅调度 run 有排队证据面）。
    max_queue_minutes = Column(BigInteger, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    #: 状态机位：ok | breached（NULL = 未评估）。
    last_state = Column(String(16), nullable=True)
    #: 幂等位：最后评估的 run（同一 run 至多评估一次）。
    last_evaluated_run_id = Column(String(255), nullable=True)
    last_evaluated_at = Column(DateTime, nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("idx_workflow_sla_scope", "scope", "project_id", "workflow_id"),
        CheckConstraint(
            "scope IN ('project', 'workflow')", name="ck_workflow_sla_scope"),
        CheckConstraint(
            "last_state IS NULL OR last_state IN ('ok', 'breached')",
            name="ck_workflow_sla_state"),
    )


class TemplateSubscription(Base):
    """模板订阅跟踪登记（domain × tracking；v5 副本行的跟踪维度补全）。"""

    __tablename__ = "template_subscriptions"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    #: workflow | atlas（订阅面域词表）。
    domain = Column(String(16), nullable=False)
    #: 上游（发布方）模板行 id。
    source_template_id = Column(String(255), nullable=False)
    #: 上游版本族（图集 = lineage_id；工作流 = 上游行 id——单行单版语义）。
    source_lineage_id = Column(String(255), nullable=False)
    #: 订阅方项目。
    subscriber_project_id = Column(String(255), nullable=False)
    #: 订阅方项目内的副本行 id（workflows / atlas_templates 行）。
    subscriber_template_id = Column(String(255), nullable=False)
    #: latest = 跟踪上游最新版（发布即通知）；pinned = 固定版本（不通知）。
    tracking = Column(String(16), nullable=False, default="pinned")
    #: opt-in：上游新版可用时自动生成升级草稿（不兼容仍 typed 拒绝）。
    auto_upgrade = Column(Boolean, nullable=False, default=False)
    #: 事件判定基线：订阅时/最近升级后的上游版本号。
    last_seen_version = Column(Integer, nullable=False, default=1)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("uq_template_subscription_copy", "domain", "subscriber_template_id", unique=True),
        Index("idx_template_subscription_source", "domain", "source_lineage_id"),
        Index("idx_template_subscription_project", "subscriber_project_id"),
        CheckConstraint(
            "domain IN ('workflow', 'atlas')", name="ck_template_subscription_domain"),
        CheckConstraint(
            "tracking IN ('latest', 'pinned')", name="ck_template_subscription_tracking"),
    )


class ApprovalRoleGrant(Base):
    """项目审批角色授权（submitter/reviewer/publisher 多值；owner 恒超集）。

    ``roles`` 词表校验在服务层（逗号拆分逐词白名单）；此处只做方言
    可移植的非空兜底。"""

    __tablename__ = "approval_role_grants"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    project_id = Column(String(255), nullable=False)
    user_id = Column(String(255), nullable=False)
    #: 逗号分隔多值 ⊆ {submitter, reviewer, publisher}（服务层逐词校验）。
    roles = Column(String(64), nullable=False)
    granted_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("uq_approval_role_grant", "project_id", "user_id", unique=True),
        CheckConstraint("roles <> ''", name="ck_approval_role_grant_shape"),
    )


__all__ = ["WorkflowSla", "TemplateSubscription", "ApprovalRoleGrant"]
