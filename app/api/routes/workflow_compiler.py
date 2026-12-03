"""会话轨迹 → Workflow 草稿编译路由（ADR-0317）。

- ``POST /api/v1/projects/{project_id}/workflows/from-session``：编译 +
  落库草稿（version=1），返回 {workflow, estimate, warnings}；
- ``PUT /api/v1/projects/{project_id}/workflows/{workflow_id}``：编辑器
  保存——复用既有 ``ProjectService.update_workflow``（图变更自动发布
  新修订，历史修订不可变）。

守卫：写面对齐 run_workflow（``get_current_user``）；会话归属走
``verify_session_owner``（session 在 body 里，编程式调用）；项目写权限
由 ``ProjectService.{save,update}_workflow`` 内部 ``get_project_for_write``
裁决（404）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user, get_owner_token
from app.core.database import get_async_db, get_db
from app.schemas.project_schema import WorkflowResponse
from app.schemas.workflow_compiler_schema import (
    WorkflowCompileResponse,
    WorkflowFromSessionRequest,
    WorkflowUpdateRequest,
)
from app.services.auth_history_bridge import verify_session_owner
from app.services.workflow_engine import WorkflowEngine

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}/workflows",
    tags=["workflow-compiler"],
)


@router.post("/from-session", response_model=WorkflowCompileResponse)
async def compile_workflow_from_session(
    project_id: str,
    req: WorkflowFromSessionRequest,
    db: Session = Depends(get_db),
    async_db: Any = Depends(get_async_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """会话成功工具调用轨迹 → Workflow 草稿 + 估验/校验结果。"""
    from app.services.workflow_compiler.from_session import (
        EmptyTraceError,
        ProjectNotWritableError,
        compile_session_to_workflow,
    )

    user_id, org_id = actor_ids(user)
    await verify_session_owner(
        db=async_db, session_id=req.session_id,
        user_id=user_id, owner_token=owner_token)
    try:
        result = await compile_session_to_workflow(
            session_id=req.session_id, project_id=project_id, db=db,
            user_id=user_id, org_id=org_id,
            turn_ids=req.turn_ids, name=req.name)
    except EmptyTraceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ProjectNotWritableError as exc:
        # 项目不存在/不可写 → 与姊妹路由（POST /projects/{pid}/workflows）
        # 同语义 404，不区分存在性与权限（不泄漏项目存在性）。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return WorkflowCompileResponse(
        workflow=WorkflowResponse.model_validate(result.workflow),
        estimate=result.estimate,
        warnings=result.warnings,
    )


@router.get("/{workflow_id}", response_model=WorkflowResponse)
def get_workflow_detail(
    project_id: str,
    workflow_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """编辑器加载：单 Workflow 全量（含 graph_spec；列表投影不含）。"""
    from sqlalchemy import and_, select

    from app.models.project import Workflow
    from app.services.project_service import ProjectService

    user_id, org_id = actor_ids(user)
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise HTTPException(status_code=404, detail="Project not found")
    workflow = db.execute(
        select(Workflow).where(
            and_(Workflow.id == workflow_id, Workflow.project_id == project_id)
        )
    ).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return workflow


@router.put("/{workflow_id}", response_model=WorkflowResponse)
def update_workflow_draft(
    project_id: str,
    workflow_id: str,
    data: WorkflowUpdateRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """编辑器保存：字段缺省不修改；graph 变更发布新修订（INV-REV2）。"""
    from app.services.project_service import ProjectService

    user_id, org_id = actor_ids(user)
    if data.graph_spec is not None:
        try:
            WorkflowEngine.validate_dag(data.graph_spec.steps)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    workflow = ProjectService.update_workflow(
        db=db, project_id=project_id, workflow_id=workflow_id,
        name=data.name, description=data.description,
        graph_spec=(
            data.graph_spec.model_dump()
            if data.graph_spec is not None else None),
        inputs_schema=data.inputs_schema,
        user_id=user_id, org_id=org_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return workflow
