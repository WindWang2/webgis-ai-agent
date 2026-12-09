"""Workflow Portable 路由（ADR-0336 WP8）—— 工作流包导入 / 导出。

``GET  /api/v1/projects/{project_id}/workflows/export``  → workflow_bundle.v1
``POST /api/v1/projects/{project_id}/workflows/import``  → 导入回执

守卫与姊妹 workflow 路由同纪律：强制认证；读面
``ProjectService.get_project_with_auth`` / 写面 ``get_project_for_write``
失败 404；typed ``PortableError``：PROJECT_NOT_WRITABLE/WORKFLOW_NOT_FOUND
→ 404，其余（包形状/版本/冲突策略）→ 422。**响应含一次性明文 webhook
凭证**（创建语义同款；调用方须走安全通道分发）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.services.workflow_runtime.portable import (
    BUNDLE_SPEC_VERSION,
    PortableError,
    export_bundle,
    import_bundle,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}/workflows",
    tags=["Workflow Portable"],
)


def _http_portable_error(exc: PortableError) -> HTTPException:
    if exc.code in ("PROJECT_NOT_WRITABLE", "WORKFLOW_NOT_FOUND"):
        status = 404
    else:
        status = 422
    return HTTPException(status_code=status, detail={"code": exc.code, "reason": exc.detail})


class BundleWorkflowEntry(BaseModel):
    key: str
    name: str
    description: str = ""
    graph_spec: Optional[Dict[str, Any]] = None
    inputs_schema: Optional[Dict[str, Any]] = None
    is_template: bool = False
    graph_fingerprint: Optional[str] = None


class BundleScheduleEntry(BaseModel):
    workflow_key: str
    kind: str
    expr: str
    timezone: str = "UTC"
    misfire: str = "skip"
    inputs: Dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class BundleWebhookEntry(BaseModel):
    workflow_key: str
    algo: str = "hmac-sha256"
    enabled: bool = True


class WorkflowBundle(BaseModel):
    """``workflow_bundle.v1`` wire 形状（导出响应体 = 导入请求体同构）。

    红线：webhook 段只含元数据（algo/enabled）——token/secret 摘要即凭证，
    永不出现在包内。
    """

    spec_version: str = BUNDLE_SPEC_VERSION
    exported_at: str = ""
    source_project_id: str = ""
    workflows: List[BundleWorkflowEntry]
    schedules: List[BundleScheduleEntry] = Field(default_factory=list)
    webhooks: List[BundleWebhookEntry] = Field(default_factory=list)


class WorkflowExportResponse(BaseModel):
    success: bool = True
    bundle: WorkflowBundle


class ImportEntry(BaseModel):
    key: str
    id: str
    name: str
    action: str  # created / renamed / overwritten / skipped
    existing_id: Optional[str] = None


class HookCredential(BaseModel):
    """一次性明文凭证（与钩子创建响应同语义；分发明文走安全通道）。"""

    key: str
    token: str
    secret: str


class WorkflowImportRequest(BaseModel):
    bundle: WorkflowBundle
    conflict_policy: str = Field(default="skip", pattern="^(skip|rename|overwrite)$")


class WorkflowImportResponse(BaseModel):
    success: bool = True
    conflict_policy: str
    imported: List[ImportEntry] = Field(default_factory=list)
    schedules: Dict[str, Any] = Field(default_factory=dict)
    webhooks: Dict[str, Any] = Field(default_factory=dict)
    fingerprints: List[Dict[str, Any]] = Field(default_factory=list)


@router.get("/export", response_model=WorkflowExportResponse)
def export_workflows_bundle(
    project_id: str,
    ids: Optional[str] = None,
    include_templates: bool = True,
    include_schedules: bool = True,
    include_webhooks: bool = True,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> WorkflowExportResponse:
    """导出工作流包（读守卫；``ids``=逗号分隔 workflow_id 选择子集）。"""
    user_id, org_id = actor_ids(user)
    if ids is not None and not [i.strip() for i in ids.split(",") if i.strip()]:
        # review P2-7：显式 ids 参数但解析后为空（如 `?ids=,,`）→ typed
        # 422，不静默回落「全量导出」（意外超大响应）。
        raise HTTPException(
            status_code=422,
            detail={"code": "BUNDLE_INVALID",
                    "reason": "ids 选择子解析后为空（省略 ids 参数 = 全量导出）"})
    id_list = [i.strip() for i in ids.split(",") if i.strip()] if ids else None
    try:
        bundle = export_bundle(
            db, project_id,
            workflow_ids=id_list,
            include_templates=include_templates,
            include_schedules=include_schedules,
            include_webhooks=include_webhooks,
            user_id=user_id, org_id=org_id,
        )
    except PortableError as exc:
        raise _http_portable_error(exc) from exc
    return WorkflowExportResponse(
        bundle=WorkflowBundle.model_validate(bundle),
    )


@router.post("/import", response_model=WorkflowImportResponse, status_code=201)
def import_workflows_bundle(
    project_id: str,
    req: WorkflowImportRequest,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> WorkflowImportResponse:
    """导入工作流包（写守卫；三冲突策略；一次性明文凭证在响应中）。"""
    user_id, org_id = actor_ids(user)
    try:
        result = import_bundle(
            db, project_id, req.bundle.model_dump(),
            conflict_policy=req.conflict_policy,
            user_id=user_id, org_id=org_id,
        )
    except PortableError as exc:
        raise _http_portable_error(exc) from exc
    return WorkflowImportResponse(
        conflict_policy=result["conflict_policy"],
        imported=[ImportEntry(**e) for e in result["imported"]],
        schedules=result["schedules"],
        webhooks=result["webhooks"],
        fingerprints=result["fingerprints"],
    )
