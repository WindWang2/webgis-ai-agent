"""工作流通知事件总线服务（ADR-0341 WP5）。

``workflow_notifications`` 的读写面：三个产生点（预算评估 / SLA 评估 /
上游模板发布新版本）经 ``record_notification`` 落账；读取 = 项目级分页
清单（类型过滤）+ 单条已读标记。

纪律：
- **旁路面**：``record_notification`` 永不 raise（SAVEPOINT 隔离——失败
  只回滚通知行，告警后返回 None）——通知是审计增强面，绝不阻断
  预算/SLA/发布主路径（``_evaluate_budget_safely`` 同款纪律）；
- **append-only + 反规范化 project_id**：来源对象删除后通知仍列账；
- **词表单一**：4 态（CHECK 兜底），订阅事件不另设表。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.workflow_notifications import (
    NOTIFICATION_TYPES,
    WorkflowNotification,
)

logger = logging.getLogger(__name__)

#: 分页上界（防失控查询；clamp 先例 project.py 列表面）。
_MAX_PAGE_SIZE = 100


class NotificationError(Exception):
    """typed 通知错误（路由映射：NOT_FOUND→404，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


def record_notification(
    db: Session,
    *,
    project_id: str,
    notification_type: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Optional[WorkflowNotification]:
    """落一条通知（旁路面：SAVEPOINT 隔离，失败只回滚通知行本身）。

    与调用方主路径业务行同事务落盘（调用方 commit）；SAVEPOINT
    （``begin_nested``）保证通知行失败不连带回滚主路径已 add 的行
    （预算事件 / SLA 状态位等）。永不 raise。"""
    try:
        if notification_type not in NOTIFICATION_TYPES:
            raise NotificationError(
                "NOTIFICATION_TYPE_INVALID",
                f"type 必须是 {', '.join(NOTIFICATION_TYPES)}")
        row = WorkflowNotification(
            id=f"wfnt_{uuid.uuid4().hex[:20]}",
            project_id=str(project_id or ""),
            type=notification_type,
            payload_json=dict(payload or {}),
            created_at=_utcnow(),
        )
        with db.begin_nested():
            db.add(row)
            db.flush()
        # ADR-0356：出站扇出（订阅匹配→投递行同事务落账→countdown 首发）。
        # 同旁路纪律——扇出失败绝不炸通知主路径（双保险 try）。
        try:
            from app.services.workflow_runtime.notification_delivery import (
                fanout_notification,
            )

            fanout_notification(db, row)
        except Exception:  # noqa: BLE001
            logger.warning(
                "[workflow-notifications] fanout failed id=%s", row.id,
                exc_info=True)
        return row
    except Exception:  # noqa: BLE001 — 通知旁路面不炸主路径
        logger.warning(
            "[workflow-notifications] record failed project=%s type=%s",
            project_id, notification_type, exc_info=True)
        return None


def list_notifications(
    db: Session,
    *,
    project_id: str,
    notification_type: Optional[str] = None,
    unread_only: bool = False,
    limit: int = 20,
    offset: int = 0,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[WorkflowNotification]:
    """项目通知清单（created_at/id 倒序；读守卫在路由层按项目权限）。"""
    from app.services.project_service import ProjectService

    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise NotificationError("PROJECT_NOT_WRITABLE", "Project not found")
    size = max(1, min(int(limit or 20), _MAX_PAGE_SIZE))
    stmt = select(WorkflowNotification).where(
        WorkflowNotification.project_id == project_id)
    if notification_type:
        if notification_type not in NOTIFICATION_TYPES:
            raise NotificationError(
                "NOTIFICATION_TYPE_INVALID",
                f"type 必须是 {', '.join(NOTIFICATION_TYPES)}")
        stmt = stmt.where(WorkflowNotification.type == notification_type)
    if unread_only:
        stmt = stmt.where(WorkflowNotification.read_at.is_(None))
    return list(
        db.execute(
            stmt.order_by(WorkflowNotification.created_at.desc(),
                          WorkflowNotification.id.desc())
            .offset(max(0, int(offset or 0)))
            .limit(size)
        ).scalars().all()
    )


def mark_notification_read(
    db: Session,
    *,
    project_id: str,
    notification_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowNotification:
    """已读标记（幂等：已读重标记返回原行，不产生新事件）。"""
    from app.services.project_service import ProjectService

    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise NotificationError("PROJECT_NOT_WRITABLE", "Project not found")
    row = db.execute(
        select(WorkflowNotification).where(
            WorkflowNotification.id == notification_id,
            # 反规范化域守卫：跨项目 id 一律 NOT_FOUND（不泄露存在性）。
            WorkflowNotification.project_id == project_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotificationError("NOTIFICATION_NOT_FOUND", "Notification not found")
    if row.read_at is None:
        row.read_at = _utcnow()
        row.read_by = user_id
        db.commit()
        db.refresh(row)
    return row


def notification_view(row: WorkflowNotification) -> Dict[str, Any]:
    """通知响应投影（payload 引用式；时间 ISO 字符串）。"""
    return {
        "id": row.id,
        "project_id": row.project_id,
        "type": row.type,
        "payload": dict(row.payload_json or {}),
        "read_at": str(row.read_at or ""),
        "read_by": row.read_by,
        "created_at": str(row.created_at or ""),
    }


__all__ = [
    "NotificationError",
    "notification_view",
    "list_notifications",
    "mark_notification_read",
    "record_notification",
]
