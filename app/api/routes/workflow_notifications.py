"""Workflow Notifications 路由（ADR-0341 WP5，additive）。

``/api/v1/projects/{project_id}/workflow-notifications`` — 项目级
typed 通知清单（分页 + 类型过滤 + 未读过滤）；
``/api/v1/projects/{project_id}/workflow-notifications/{id}/read`` —
单条已读标记（幂等）。

守卫（与姊妹路由同一纪律，不泄漏存在性）：
- 强制认证（``get_current_user``）；
- 读面 ``ProjectService.get_project_with_auth`` → 失败 404；
- typed ``NotificationError``：NOT_FOUND→404，词表外 type→422。

写入口（预算/SLA/订阅三产生点）在服务层（notifications.py 旁路面），
本文件只有已读标记一个 mutating 端点（第一版即 auth-enforcing）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db

router = APIRouter(
    prefix="/projects/{project_id}/workflow-notifications",
    tags=["Workflow Notifications"],
)


class NotificationView(BaseModel):
    """单条通知（payload 引用式证据指针）。"""

    id: str
    project_id: str
    type: str
    payload: Dict[str, Any] = Field(default_factory=dict)
    read_at: str = ""
    read_by: Optional[str] = None
    created_at: str = ""


class NotificationListResponse(BaseModel):
    success: bool = True
    project_id: str
    items: List[NotificationView] = Field(default_factory=list)
    limit: int = 20
    offset: int = 0


class NotificationReadResponse(BaseModel):
    success: bool = True
    notification: NotificationView


def _raise_notification_error(exc: Exception) -> None:
    from app.services.workflow_runtime.notifications import NotificationError

    if isinstance(exc, NotificationError):
        status = 404 if exc.code in (
            "PROJECT_NOT_WRITABLE", "NOTIFICATION_NOT_FOUND") else 422
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "reason": exc.detail})
    raise exc


@router.get("", response_model=NotificationListResponse)
def list_workflow_notifications(
    project_id: str,
    type: Optional[str] = None,
    unread_only: bool = False,
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationListResponse:
    """项目通知清单（分页 clamp + 类型过滤 + 未读过滤；倒序）。"""
    from app.services.workflow_runtime.notifications import (
        list_notifications,
        notification_view,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = list_notifications(
            db, project_id=project_id, notification_type=type,
            unread_only=unread_only, limit=limit, offset=offset,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_notification_error(exc)
    return NotificationListResponse(
        project_id=project_id,
        items=[NotificationView(**notification_view(r)) for r in rows],
        limit=max(1, min(int(limit or 20), 100)),
        offset=max(0, int(offset or 0)),
    )


@router.post("/{notification_id}/read", response_model=NotificationReadResponse)
def mark_workflow_notification_read(
    project_id: str,
    notification_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationReadResponse:
    """已读标记（幂等；跨项目 id 一律 404 不泄露）。"""
    from app.services.workflow_runtime.notifications import (
        mark_notification_read,
        notification_view,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = mark_notification_read(
            db, project_id=project_id, notification_id=notification_id,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_notification_error(exc)
    return NotificationReadResponse(notification=NotificationView(**notification_view(row)))
