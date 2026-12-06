"""项目级用量汇总路由（GOAL-20261206-P5 WP5，ADR-0332）。

``GET /api/v1/projects/{project_id}/usage-summary``：按会话/模型/调用方
聚合 token 与成本（宿主 turn + 带外行 + Pi 台账投影合流口径）。守卫沿用
项目归属（``ProjectService.get_project_with_auth`` —— 非本人/非同 org →
404 不泄露存在性）；scope 由 endpoint-scope-matrix 的 ``projects`` 域规则
派生（GET → ``projects:read``）。只读投影：不新建表、不改任何账本写入面。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user_optional
from app.core.database import get_db
from app.schemas.project_usage_schema import ProjectUsageSummaryResponse
from app.services.project_service import ProjectService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["Project Workspace"])


@router.get(
    "/{project_id}/usage-summary",
    response_model=ProjectUsageSummaryResponse,
    summary="项目级用量汇总（按会话/模型/调用方）",
)
async def get_project_usage_summary(
    project_id: str,
    window_days: int = Query(default=30, ge=1, le=3650),
    group_by: str = Query(default="session", pattern="^(session|model|caller)$"),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> ProjectUsageSummaryResponse:
    """项目维度用量聚合（宿主 turn + 带外 + Pi 投影合流口径；只读投影）。"""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
    )
    if not project:
        raise HTTPException(
            status_code=404, detail="Project not found or permission denied",
        )
    from app.core.database import async_db_session
    from app.services.chat.model_runtime.usage_ledger import project_usage_summary

    async with async_db_session() as adb:
        summary = await project_usage_summary(
            adb, project_id, window_days=window_days, group_by=group_by,
        )
    return ProjectUsageSummaryResponse(**summary)
