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

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db

if TYPE_CHECKING:
    from app.services.workflow_runtime.approvals_countersign import CountersignError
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


def _ensure_template_publish_role(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
    action: str,
) -> None:
    """发布域动作的角色闸（ADR-0341 WP3）：owner 恒超集；非 owner 需要
    publisher 授权（typed 403 ``approval_role_required``）。

    超集 = **v5 写权限面不变**（``get_project_for_write``：owner ∨ 同
    org editor/admin）；v5 只读成员中「有授权行」者进入角色判定（缺
    角色 → typed 403）；仍无关者 404（不泄漏，与姊妹路由同纪律）。"""
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        ensure_approval_role,
        granted_roles,
    )

    project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        return
    # v5 只读成员：有授权行 → 角色判定；无授权 → 404（不泄漏）。
    if not granted_roles(db, project_id, user_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        ensure_approval_role(db, project_id=project_id, user_id=user_id,
                             action=action, is_owner=False)
    except ApprovalRbacError as exc:
        if exc.code == "approval_role_required":
            raise HTTPException(
                status_code=403,
                detail={"code": exc.code, "reason": exc.detail}) from exc
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "reason": exc.detail}) from exc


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
    _ensure_template_publish_role(db, project_id=project_id, user_id=user_id,
                                  org_id=org_id if isinstance(org_id, int) else None,
                                  action="publish")
    # 会签发布门禁（ADR-0346 WP6）：active 会签未达阈值 → typed 409
    # ``workflow_template_countersign_insufficient``；无配置零干预。
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        publish_gate,
    )

    try:
        publish_gate(db, domain="workflow", target_id=str(template_id),
                     error_code="workflow_template_countersign_insufficient")
    except CountersignError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": exc.detail}) from exc
    try:
        row = publish_template(
            db, project_id, template_id,
            visibility=req.visibility, user_id=user_id, org_id=org_id)
    except TemplateError as exc:
        _raise_template_error(exc)
    return TemplateSaveResponse(template=_template_view(row))


# ── v6（ADR-0346 WP6/WP7）：工作流模板发布会签 ─────────────────────────


class TemplateCountersignConfigRequest(BaseModel):
    """配置模板发布会签：N（≥2）个不同评审者批准后方可发布。

    ``recreate``（review P2-2，缺省 False）：显式开启才撤销旧 active 配置
    重建新周期（清零在途批准）；缺省幂等——已存在 active 配置原样返回，
    不吞掉既有批准。"""

    required_approvals: int = Field(ge=2, le=20)
    recreate: bool = False


class TemplateCountersignActionRequest(BaseModel):
    """会签批准备注（可选）。"""

    detail: str = Field(default="", max_length=2000)


class TemplateDelegationRequest(BaseModel):
    """委派评审：被委派方需同项目 reviewer 授权（或 owner）；理由必填。"""

    delegatee: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=1, max_length=2000)


class TemplateCountersignConfigResponse(BaseModel):
    success: bool = True
    config: Dict[str, object] = Field(default_factory=dict)


class TemplateCountersignProgressResponse(BaseModel):
    success: bool = True
    progress: Dict[str, object] = Field(default_factory=dict)


class TemplateDelegationResponse(BaseModel):
    success: bool = True
    delegation: Dict[str, object] = Field(default_factory=dict)


def _countersign_error(exc: "CountersignError") -> HTTPException:
    """typed 会签错误 → HTTP（404 不泄露 / 409 冲突 / 422 证据面）。"""
    from app.services.workflow_runtime.approvals_countersign import (
        NOT_FOUND,
        TRANSFERRED,
        DUPLICATE,
        DELEGATION_ACTIVE,
        DELEGATION_NOT_FOUND,
        DELEGATION_WITHDRAWN,
        INSUFFICIENT_WORKFLOW,
    )

    if exc.code in (NOT_FOUND, DELEGATION_NOT_FOUND):
        status = 404
    elif exc.code in (TRANSFERRED, DUPLICATE, DELEGATION_ACTIVE,
                      DELEGATION_WITHDRAWN, INSUFFICIENT_WORKFLOW):
        status = 409
    else:
        status = 422
    return HTTPException(
        status_code=status, detail={"code": exc.code, "message": exc.detail})


def _workflow_target_access(
    db: Session, project_id: str, user: Dict[str, Any],
    action: str,
) -> tuple[Optional[str], bool]:
    """模板域会签目标可达性（与 _ensure_template_publish_role 同纪律）。

    返回 (user_id, is_privileged)；无关者 404（不泄漏）。is_privileged =
    写权限面（owner ∨ 同 org editor/admin）——RBAC owner 超集同源。"""
    user_id, org_id = actor_ids(user)
    if ProjectService.get_project_with_auth(
            db, project_id, user_id,
            org_id if isinstance(org_id, int) else None) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    privileged = ProjectService.get_project_for_write(
        db, project_id, user_id, org_id if isinstance(org_id, int) else None)
    if not privileged:
        from app.services.workflow_runtime.approval_rbac import (
            ApprovalRbacError,
            ensure_approval_role,
        )

        try:
            ensure_approval_role(db, project_id=project_id, user_id=user_id,
                                 action=action, is_owner=False)
        except ApprovalRbacError as exc:
            if exc.code == "approval_role_required":
                # 无角色授权的项目成员 = 与 publish 面同款 404（不泄漏）。
                raise HTTPException(
                    status_code=404, detail="Project not found") from exc
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": exc.detail}) from exc
    return user_id, privileged


@router.post(
    "/workflow-templates/{template_id}/countersign-config",
    response_model=TemplateCountersignConfigResponse,
    status_code=201,
)
def configure_workflow_template_countersign(
    project_id: str,
    template_id: str,
    req: TemplateCountersignConfigRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateCountersignConfigResponse:
    """配置模板发布会签（ADR-0346 WP6「提交会签评审」）：
    N 个不同评审者批准后方可发布；publish 角色可配置（约束自身发布权）。"""
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        ensure_config,
    )

    user_id, _privileged = _workflow_target_access(
        db, project_id, user, action="publish")
    try:
        config = ensure_config(
            db, domain="workflow", target_id=str(template_id),
            project_id=project_id, required_approvals=req.required_approvals,
            created_by=user_id or "", recreate=bool(req.recreate))
    except CountersignError as exc:
        raise _countersign_error(exc) from exc
    return TemplateCountersignConfigResponse(config={
        "id": config.id, "domain": config.domain,
        "target_id": config.target_id,
        "required_approvals": int(config.required_approvals),
        "status": config.status,
    })


@router.post(
    "/workflow-templates/{template_id}/countersign",
    response_model=TemplateCountersignProgressResponse,
)
def countersign_workflow_template(
    project_id: str,
    template_id: str,
    req: TemplateCountersignActionRequest | None = None,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateCountersignProgressResponse:
    """会签批准（ADR-0346 WP6）：一评审者一行（重复 typed 409）；
    委派链（delegated_by）入账；返回最新进度。"""
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        get_active_config,
        progress as countersign_progress,
        record_approval,
    )

    user_id, _privileged = _workflow_target_access(
        db, project_id, user, action="approve")
    config = get_active_config(db, domain="workflow", target_id=str(template_id))
    if config is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "approval_countersign_not_found",
                    "message": "该模板无 active 会签配置（先配置 countersign-config）"})
    try:
        record_approval(db, config=config, reviewer=user_id or "",
                        detail=str(getattr(req, "detail", "") or ""))
    except CountersignError as exc:
        raise _countersign_error(exc) from exc
    return TemplateCountersignProgressResponse(
        progress=countersign_progress(db, config=config))


@router.get(
    "/workflow-templates/{template_id}/countersign",
    response_model=TemplateCountersignProgressResponse,
)
def get_workflow_template_countersign(
    project_id: str,
    template_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateCountersignProgressResponse:
    """会签进度（ADR-0346 WP6 可查询面）：批准明细 + 委派台账 + 缺口。"""
    from app.services.workflow_runtime.approvals_countersign import (
        get_active_config,
        progress as countersign_progress,
    )

    user_id, _privileged = _workflow_target_access(
        db, project_id, user, action="approve")
    config = get_active_config(db, domain="workflow", target_id=str(template_id))
    if config is None:
        return TemplateCountersignProgressResponse(progress={
            "countersign_mode": False, "domain": "workflow",
            "target_id": str(template_id), "required_approvals": 0,
            "approval_count": 0, "outstanding": 0,
            "threshold_reached": False, "approvals": [], "delegations": [],
        })
    data = countersign_progress(db, config=config)
    data["countersign_mode"] = True
    return TemplateCountersignProgressResponse(progress=data)


@router.post(
    "/workflow-templates/{template_id}/countersign/delegations",
    response_model=TemplateDelegationResponse,
    status_code=201,
)
def delegate_workflow_template_countersign(
    project_id: str,
    template_id: str,
    req: TemplateDelegationRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateDelegationResponse:
    """委派模板会签（ADR-0346 WP7）：批准权转移（理由必填、审计入账、
    可撤回）；被委派方批准计入会签。"""
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        create_delegation,
        delegation_view,
        get_active_config,
    )

    user_id, _privileged = _workflow_target_access(
        db, project_id, user, action="approve")
    config = get_active_config(db, domain="workflow", target_id=str(template_id))
    if config is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "approval_countersign_not_found",
                    "message": "该模板无 active 会签配置（先配置 countersign-config）"})
    try:
        row = create_delegation(db, config=config, delegator=user_id or "",
                                delegatee=str(req.delegatee), reason=req.reason)
    except CountersignError as exc:
        raise _countersign_error(exc) from exc
    return TemplateDelegationResponse(delegation=delegation_view(row))


@router.delete(
    "/workflow-templates/{template_id}/countersign/delegations/{delegation_id}",
    response_model=TemplateDelegationResponse,
)
def withdraw_workflow_template_delegation(
    project_id: str,
    template_id: str,
    delegation_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> TemplateDelegationResponse:
    """撤回模板会签委派（ADR-0346 WP7）：active→withdrawn 行留账；
    撤回后批准权回到原评审者。"""
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        delegation_view,
        withdraw_delegation,
    )

    user_id, privileged = _workflow_target_access(
        db, project_id, user, action="approve")
    try:
        row = withdraw_delegation(db, delegation_id=delegation_id,
                                  actor=user_id or "", is_owner=bool(privileged))
    except CountersignError as exc:
        raise _countersign_error(exc) from exc
    return TemplateDelegationResponse(delegation=delegation_view(row))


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
    _ensure_template_publish_role(db, project_id=project_id, user_id=user_id,
                                  org_id=org_id if isinstance(org_id, int) else None,
                                  action="deprecate")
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


# ── v6（ADR-0341）：订阅跟踪 + 审批角色授权 ─────────────────────────────


class SubscriptionUpdateRequest(BaseModel):
    """跟踪开关（tracking / auto_upgrade；auto_upgrade=on 隐含 latest）。"""

    tracking: Optional[str] = Field(default=None, max_length=16)
    auto_upgrade: Optional[bool] = None


class SubscriptionView(BaseModel):
    id: str
    domain: str
    source_template_id: str
    source_lineage_id: str
    subscriber_project_id: str
    subscriber_template_id: str
    tracking: str
    auto_upgrade: bool
    last_seen_version: int
    upstream_version: Optional[int] = None
    version_available: bool = False
    created_by: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class SubscriptionListResponse(BaseModel):
    success: bool = True
    project_id: str
    subscriptions: List[SubscriptionView] = Field(default_factory=list)


class SubscriptionUpgradeResponse(BaseModel):
    success: bool = True
    domain: str = "workflow"
    status: str
    version: Optional[int] = None
    copy_id: Optional[str] = None


class ApprovalRoleGrantView(BaseModel):
    id: Optional[str] = None
    project_id: str
    user_id: str
    roles: List[str] = Field(default_factory=list)
    granted_by: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class ApprovalRoleListResponse(BaseModel):
    success: bool = True
    project_id: str
    grants: List[ApprovalRoleGrantView] = Field(default_factory=list)


class ApprovalRoleSetRequest(BaseModel):
    """授予/覆写/收回（roles=[] = 收回；词表 submitter/reviewer/publisher）。"""

    user_id: str = Field(min_length=1, max_length=255)
    roles: List[str] = Field(default_factory=list, max_length=8)


class ApprovalRoleSetResponse(BaseModel):
    success: bool = True
    project_id: str
    grant: ApprovalRoleGrantView


def _raise_subscription_error(exc: Exception) -> None:
    from app.services.workflow_runtime.template_subscriptions import SubscriptionError

    if isinstance(exc, SubscriptionError):
        status = 404 if exc.code in (
            "PROJECT_NOT_WRITABLE", "SUBSCRIPTION_NOT_FOUND") else 422
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "reason": exc.detail}) from exc
    if isinstance(exc, TemplateError):
        if exc.code in ("PROJECT_NOT_WRITABLE", "TEMPLATE_NOT_FOUND",
                        "SUBSCRIPTION_NOT_FOUND"):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "reason": exc.detail}) from exc
    raise exc


@router.get("/template-subscriptions", response_model=SubscriptionListResponse)
def list_template_subscriptions(
    project_id: str,
    domain: Optional[str] = None,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """订阅清单（ADR-0341 WP1；含上游版本快照与可用新版判定）。"""
    from app.services.workflow_runtime.template_subscriptions import (
        list_subscriptions,
        subscription_view,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = list_subscriptions(
            db, project_id=project_id, domain=domain,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_subscription_error(exc)
    return SubscriptionListResponse(
        project_id=project_id,
        subscriptions=[SubscriptionView(**subscription_view(db, r)) for r in rows],
    )


@router.put("/template-subscriptions/{subscription_id}", response_model=SubscriptionView)
def update_template_subscription(
    project_id: str,
    subscription_id: str,
    body: SubscriptionUpdateRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """跟踪开关（ADR-0341 WP1）：tracking latest/pinned + opt-in 自动升级。"""
    from app.services.workflow_runtime.template_subscriptions import (
        subscription_view,
        update_subscription,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = update_subscription(
            db, subscription_id, tracking=body.tracking,
            auto_upgrade=body.auto_upgrade,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_subscription_error(exc)
    return SubscriptionView(**subscription_view(db, row))


@router.post("/template-subscriptions/{subscription_id}/upgrade",
             response_model=SubscriptionUpgradeResponse)
def upgrade_template_subscription(
    project_id: str,
    subscription_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """手动升级（ADR-0341 WP1）：不兼容 typed 422
    ``template_upgrade_incompatible``（字段级原因）。"""
    from app.services.workflow_runtime.template_subscriptions import (
        TemplateError as SubscriptionTemplateError,
        upgrade_subscription,
    )

    user_id, org_id = actor_ids(user)
    try:
        result = upgrade_subscription(
            db, subscription_id,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        # 兼容性 typed 拒绝先于订阅错误映射（422 细节原因）。
        if isinstance(exc, SubscriptionTemplateError) \
                and exc.code == "TEMPLATE_UPGRADE_INCOMPATIBLE":
            raise HTTPException(
                status_code=422,
                detail={"code": "template_upgrade_incompatible",
                        "reason": exc.detail}) from exc
        _raise_subscription_error(exc)
    return SubscriptionUpgradeResponse(domain="workflow", **result)


@router.get("/approval-roles", response_model=ApprovalRoleListResponse)
def list_approval_roles(
    project_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """审批角色授权清单（ADR-0341 WP3；项目读权限即可见——角色是审批
    面板的可见性依据）。"""
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        grant_view,
        list_grants,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = list_grants(
            db, project_id=project_id,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except ApprovalRbacError as exc:
        raise HTTPException(
            status_code=404, detail={"code": exc.code, "reason": exc.detail}) from exc
    return ApprovalRoleListResponse(
        project_id=project_id,
        grants=[ApprovalRoleGrantView(**grant_view(r)) for r in rows],
    )


@router.put("/approval-roles", response_model=ApprovalRoleSetResponse)
def set_approval_roles(
    project_id: str,
    body: ApprovalRoleSetRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Any:
    """授予/覆写/收回审批角色（ADR-0341 WP3；写守卫 = 项目写权限）。"""
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        grant_view,
        set_grant,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = set_grant(
            db, project_id=project_id, target_user_id=body.user_id,
            roles=body.roles, granted_by=user_id,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except ApprovalRbacError as exc:
        status = 404 if exc.code == "PROJECT_NOT_WRITABLE" else 422
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "reason": exc.detail}) from exc
    if row is None:  # 收回（幂等）
        return ApprovalRoleSetResponse(
            project_id=project_id,
            grant=ApprovalRoleGrantView(
                project_id=project_id, user_id=body.user_id, roles=[]))
    return ApprovalRoleSetResponse(
        project_id=project_id, grant=ApprovalRoleGrantView(**grant_view(row)))
