"""Workflow Templates 路由 + 条件修订发布（ADR-0324，additive）。

模板库（服务：``workflow_runtime.templates``，存储为 ``workflows`` 表
哨兵行，零迁移）：
- ``POST /api/v1/projects/{project_id}/workflows/{workflow_id}/templates``
  —— 把某 Workflow 存为模板（参数须已命名化，``ref:`` 步骤原样保留）；
- ``GET  /api/v1/projects/{project_id}/workflow-templates`` —— 列出模板；
- ``POST /api/v1/projects/{project_id}/workflow-templates/{template_id}/instantiate``
  —— 实例化为新草稿（version=1，图逐字节复制 → 指纹一致）。

条件修订发布（编辑器评审债 P3-5，见 DECISIONS D3）：
- ``POST /api/v1/projects/{project_id}/workflows/{workflow_id}/revisions``
  —— body 携带 ``base_revision``；过期 → 409 ``WORKFLOW_REVISION_CONFLICT``。
  既有 PUT（workflow_compiler.py，属他人所有）零改动；check 与 publish
  非同事务（TOCTOU 窗口）——本端点目的是「检测并提示」，硬保证仍由不可变
  修订链兜底。

守卫：写面 ``get_project_for_write``（404）；读面 ``get_project_with_auth``
（404）；命名化违规 → 422（typed code）。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.models.project import Workflow
from app.schemas.project_schema import WorkflowGraphSpec, WorkflowResponse
from app.services.project_service import ProjectService
from app.services.workflow_runtime.templates import (
    TemplateError,
    instantiate_template,
    list_templates,
    save_template,
    scan_ref_bindings,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Workflow Templates"],
)


# ── 请求/响应契约 ────────────────────────────────────────────────────────


class TemplateSaveRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=16000)


class RefBinding(BaseModel):
    step_id: str
    arg: str
    ref: str


class WorkflowTemplateView(BaseModel):
    id: str
    project_id: str
    name: str
    description: Optional[str] = None
    version: int
    step_count: int
    source_workflow_id: Optional[str] = None
    source_version: Optional[int] = None
    ref_bindings: List[RefBinding] = Field(default_factory=list)
    # ADR-0334 WP7：模板参数 schema（inputs_schema 原样投影）——前端实例化
    # 前按它渲染表单校验（必填/类型/枚举）；服务端 instantiate 以同规则
    # 权威复验（TEMPLATE_PARAMS_INVALID）。additive，缺省 {}。
    inputs_schema: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    # ── v5（ADR-0338 WP8）additive 共享投影 ─────────────────────────
    template_visibility: str = "private"
    template_status: str = "draft"
    template_source_id: Optional[str] = None
    template_published_at: Optional[datetime] = None


class TemplatePublishRequest(BaseModel):
    """发布模板：可见域（project/org；private 不进市场 → 422）。"""

    visibility: str = Field(min_length=1, max_length=16)


class TemplateSubscribeRequest(BaseModel):
    """订阅（跨项目复制为订阅项目私有模板行）。"""

    target_project_id: str = Field(min_length=1, max_length=255)
    name: Optional[str] = Field(default=None, max_length=255)


class TemplateMarketListResponse(BaseModel):
    """市场列表（published；project 域 + org 域并集）。"""

    project_id: str
    templates: List[WorkflowTemplateView] = Field(default_factory=list)


class TemplateSaveResponse(BaseModel):
    template: WorkflowTemplateView


class TemplateListResponse(BaseModel):
    templates: List[WorkflowTemplateView]


class TemplateInstantiateRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=16000)
    # ADR-0334 WP7：实例化参数值（按模板 inputs_schema 校验后落到草稿
    # metadata.param_values 作为默认参数；缺省不校验不落值）。
    param_values: Optional[Dict[str, Any]] = None


class TemplateInstantiateResponse(BaseModel):
    workflow: WorkflowResponse


class WorkflowRevisionSaveRequest(BaseModel):
    """条件修订发布（P3-5）：``base_revision`` = 客户端已知的当前版本。"""

    base_revision: int = Field(..., ge=1)
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=16000)
    graph_spec: Optional[Dict[str, Any]] = None
    inputs_schema: Optional[Dict[str, Any]] = None


# ── 投影 ────────────────────────────────────────────────────────────────


def _template_view(row: Workflow) -> WorkflowTemplateView:
    spec = row.graph_spec if isinstance(row.graph_spec, dict) else {}
    metadata = spec.get("metadata") if isinstance(spec.get("metadata"), dict) else {}
    provenance = metadata.get("template") if isinstance(metadata.get("template"), dict) else {}
    return WorkflowTemplateView(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        description=row.description,
        version=row.version,
        step_count=len(spec.get("steps") or []),
        source_workflow_id=provenance.get("source_workflow_id"),
        source_version=provenance.get("source_version"),
        ref_bindings=[
            RefBinding(**item) for item in scan_ref_bindings(spec)
        ],
        inputs_schema=row.inputs_schema if isinstance(row.inputs_schema, dict) else {},
        created_at=row.created_at,
        # v5 additive（ADR-0338）：旧行 / 缺列时诚实缺省。
        template_visibility=str(getattr(row, "template_visibility", None) or "private"),
        template_status=str(getattr(row, "template_status", None) or "draft"),
        template_source_id=getattr(row, "template_source_id", None) or None,
        template_published_at=getattr(row, "template_published_at", None),
    )


def _raise_template_error(exc: TemplateError) -> None:
    if exc.code in ("PROJECT_NOT_WRITABLE", "WORKFLOW_NOT_FOUND", "TEMPLATE_NOT_FOUND"):
        # 与姊妹路由同一纪律：不区分存在性与权限（不泄漏）。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(status_code=422, detail={"code": exc.code, "reason": exc.detail}) from exc


# ── 模板库 ──────────────────────────────────────────────────────────────


@router.post("/workflows/{workflow_id}/templates", response_model=TemplateSaveResponse)
def save_workflow_template(
    project_id: str,
    workflow_id: str,
    req: TemplateSaveRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateSaveResponse:
    """把某 Workflow 当前图存为模板（参数须已命名化；``ref:`` 原样保留）。"""
    user_id, org_id = actor_ids(user)
    try:
        row = save_template(
            db, project_id, workflow_id,
            name=req.name, description=req.description,
            user_id=user_id, org_id=org_id,
        )
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateSaveResponse(template=_template_view(row))


@router.get("/workflow-templates", response_model=TemplateListResponse)
def list_workflow_templates(
    project_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateListResponse:
    """项目内模板列表（created_at 倒序，有界 100）。"""
    user_id, org_id = actor_ids(user)
    try:
        rows = list_templates(db, project_id, user_id=user_id, org_id=org_id)
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateListResponse(templates=[_template_view(row) for row in rows])


@router.post(
    "/workflow-templates/{template_id}/instantiate",
    response_model=TemplateInstantiateResponse,
)
def instantiate_workflow_template(
    project_id: str,
    template_id: str,
    req: TemplateInstantiateRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateInstantiateResponse:
    """模板 → 新草稿（version=1；图逐字节复制 → 步骤指纹一致）。"""
    user_id, org_id = actor_ids(user)
    try:
        draft = instantiate_template(
            db, project_id, template_id,
            name=req.name, description=req.description,
            param_values=req.param_values,
            user_id=user_id, org_id=org_id,
        )
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateInstantiateResponse(workflow=WorkflowResponse.model_validate(draft))


# ── v5（ADR-0338 WP8）：跨项目模板共享（与图集模板同口径）────────────────


@router.get("/workflow-template-market", response_model=TemplateMarketListResponse)
def list_workflow_template_market(
    project_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """模板市场（ADR-0338 WP8）：订阅方项目视角的 published 模板列表。

    project 域（同项目）+ org 域（同 org）并集；updated_at 倒序；
    读权限守卫（404 不泄露存在性）。"""
    from app.services.workflow_runtime.template_sharing import (
        TemplateError,
        workflow_template_market,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = workflow_template_market(
            db, project_id=project_id, user_id=user_id, org_id=org_id)
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateMarketListResponse(
        project_id=project_id, templates=[_template_view(row) for row in rows])


@router.post(
    "/workflow-templates/{template_id}/publish",
    response_model=TemplateSaveResponse,
)
def publish_workflow_template(
    project_id: str,
    template_id: str,
    req: TemplatePublishRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """发布模板（ADR-0338 WP8）：draft→published，可见域 project/org。"""
    from app.services.workflow_runtime.template_sharing import (
        TemplateError,
        publish_workflow_template as publish_template,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = publish_template(
            db, project_id, template_id,
            visibility=req.visibility, user_id=user_id, org_id=org_id)
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateSaveResponse(template=_template_view(row))


@router.post(
    "/workflow-templates/{template_id}/deprecate",
    response_model=TemplateSaveResponse,
)
def deprecate_workflow_template(
    project_id: str,
    template_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """弃用模板（ADR-0338 WP8）：published→deprecated（市场不可见）。"""
    from app.services.workflow_runtime.template_sharing import (
        TemplateError,
        deprecate_workflow_template as deprecate_template,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = deprecate_template(
            db, project_id, template_id, user_id=user_id, org_id=org_id)
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateSaveResponse(template=_template_view(row))


@router.post(
    "/workflow-templates/{template_id}/subscribe",
    response_model=TemplateSaveResponse,
    status_code=201,
)
def subscribe_workflow_template(
    project_id: str,
    template_id: str,
    req: TemplateSubscribeRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """订阅市场模板（ADR-0338 WP8）：复制为订阅项目私有模板行。

    源必须 published 且对订阅方可见；不可见/未发布/已弃用一律 404
    （不泄露存在性）；订阅产物实例化走既有 instantiate 本地通路。"""
    from app.services.workflow_runtime.template_sharing import (
        TemplateError,
        subscribe_workflow_template as subscribe_template,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = subscribe_template(
            db,
            template_id=template_id,
            target_project_id=req.target_project_id,
            name=req.name,
            user_id=user_id,
            org_id=org_id,
        )
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateSaveResponse(template=_template_view(row))


# ── 条件修订发布（评审债 P3-5；DECISIONS D3）────────────────────────────


class RevisionConflictDetail(BaseModel):
    code: str = "WORKFLOW_REVISION_CONFLICT"
    reason: str = "a newer revision exists; reload before saving"
    base_revision: int
    current_version: int


@router.post("/workflows/{workflow_id}/revisions", response_model=WorkflowResponse)
def save_workflow_revision_conditional(
    project_id: str,
    workflow_id: str,
    data: WorkflowRevisionSaveRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """编辑器条件保存：``base_revision`` 过期 → 409（提示「有更新版本」）。

    图变更照常发布新修订（INV-REV2）；字段缺省不修改（与既有 PUT 同语义）。
    """
    from app.services.workflow_engine import WorkflowEngine
    from app.services.workflow_runtime.templates import is_template

    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # P2 锁（review）：行锁收窄 TOCTOU（SQLite no-op；生产 PG 即闭合窗口）。
    workflow = db.execute(
        select(Workflow)
        .where(Workflow.id == workflow_id, Workflow.project_id == project_id)
        .with_for_update()
    ).scalar_one_or_none()
    if workflow is None or is_template(workflow):
        # 模板不是可编辑草稿（与 save_template 的 is_template 守卫对称）。
        raise HTTPException(status_code=404, detail="Workflow not found")
    if workflow.version != data.base_revision:
        raise HTTPException(
            status_code=409,
            detail=RevisionConflictDetail(
                base_revision=data.base_revision,
                current_version=workflow.version,
            ).model_dump(),
        )
    normalized_graph: Optional[Dict[str, Any]] = None
    if data.graph_spec is not None:
        try:
            # 与既有 PUT 同形（review P2-3）：校验与持久化都用 pydantic
            # 规范化形式 —— raw dict 直存会让 fingerprint 与 PUT 形态漂移，
            # 下一次 PUT 未改图也会被判「图变更」发布假修订。
            spec = WorkflowGraphSpec.model_validate(data.graph_spec)
            WorkflowEngine.validate_dag(spec.steps)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        normalized_graph = spec.model_dump()
    updated = ProjectService.update_workflow(
        db=db, project_id=project_id, workflow_id=workflow_id,
        name=data.name, description=data.description,
        graph_spec=normalized_graph, inputs_schema=data.inputs_schema,
        user_id=user_id, org_id=org_id,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return updated
