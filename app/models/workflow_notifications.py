"""工作流通知事件总线（ADR-0341 WP5）。

``workflow_notifications`` 一行 = 一条面向**项目**的 typed 通知：
``type`` 词表四态（CHECK 兜底）——``budget_threshold_exceeded`` /
``sla_breached`` / ``sla_recovered`` / ``template_version_available``；
``payload_json`` 引用式载荷（id/阈值/版本等证据指针，不复制大对象）；
``read_at`` 已读标记（NULL = 未读）。``project_id`` 反规范化——来源
对象（预算/SLA/订阅）删除后通知仍可按项目列账（append-only 先例：
``workflow_budget_events``）。

写入面 = 三个产生点（预算评估 / SLA 评估 / 上游模板发布新版本），
全部旁路 try/except 不阻断主路径（读路径物化纪律同 run_costs.py）。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Index, String
from sqlalchemy import CheckConstraint

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


#: 通知类型词表（CHECK 兜底；单一词表面，订阅事件不另设表）。
NOTIFICATION_BUDGET_THRESHOLD = "budget_threshold_exceeded"
NOTIFICATION_SLA_BREACHED = "sla_breached"
NOTIFICATION_SLA_RECOVERED = "sla_recovered"
NOTIFICATION_TEMPLATE_VERSION = "template_version_available"
NOTIFICATION_TYPES = (
    NOTIFICATION_BUDGET_THRESHOLD,
    NOTIFICATION_SLA_BREACHED,
    NOTIFICATION_SLA_RECOVERED,
    NOTIFICATION_TEMPLATE_VERSION,
)


class WorkflowNotification(Base):
    """项目级 typed 通知（分页 / 类型过滤 / 已读标记）。"""

    __tablename__ = "workflow_notifications"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    #: 反规范化项目域（来源对象删除后通知仍列账）。
    project_id = Column(String(255), nullable=False)
    #: 类型词表（NOTIFICATION_TYPES；CHECK 兜底）。
    type = Column(String(64), nullable=False)
    #: 引用式载荷（budget_id/sla_id/run_id/version/reasons 等证据指针）。
    payload_json = Column(JSON, nullable=True)
    read_at = Column(DateTime, nullable=True)
    read_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    __table_args__ = (
        Index("idx_workflow_notification_project", "project_id", "created_at"),
        Index("idx_workflow_notification_type", "project_id", "type"),
        CheckConstraint(
            "type IN ('budget_threshold_exceeded', 'sla_breached', "
            "'sla_recovered', 'template_version_available')",
            name="ck_workflow_notification_type",
        ),
    )


__all__ = [
    "NOTIFICATION_TYPES",
    "NOTIFICATION_BUDGET_THRESHOLD",
    "NOTIFICATION_SLA_BREACHED",
    "NOTIFICATION_SLA_RECOVERED",
    "NOTIFICATION_TEMPLATE_VERSION",
    "WorkflowNotification",
]
