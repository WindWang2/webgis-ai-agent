"""Atlas v5 治理面 API（ADR-0338 / ADR-0341）—— 自 atlas_jobs.py 拆出。

债务棘轮 god_modules（<2000 行）拆分：本文件承载原 ``app/api/routes/
atlas_jobs.py`` L1120 起的 v5 段——模板版本化 / 发布 / 弃用 / 订阅 /
apply、版本对比（plan-diff）、QA 报告产品、审批状态机、QA 报告对比。
对外 URL 路径、operationId（函数名）、tags（"地图制图"）与 docstring
逐字不变（OpenAPI 快照字节一致闸）；路由注册在 ``app/main.py`` 以独立
include 行挂载（templates_router 同款先例），include 顺序保持
atlas_jobs → atlas_jobs_v5（路由匹配次序与拆分前一致）。

公共依赖单一来源：共享助手（``_policy_from_request`` /
``_grid_summary_for_response`` / ``_template_view`` / ``_template_owner``）
与模板投影模型从 ``atlas_jobs`` 导入（跨路由文件 import 私有助手先例：
template_versions.py ← templates._template_visible）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user, get_current_user_optional, get_owner_token
from app.core.database import get_async_db, get_db
from app.services.jobs.store import DurableJobStore, JobNotFound

# 共享面（保持单一来源；详见模块 docstring）。
from app.api.routes import atlas_jobs as atlas_jobs_routes
from app.api.routes.atlas_jobs import (
    AtlasTemplateApplyRequest,
    AtlasTemplateApplyResponse,
    AtlasTemplateListResponse,
    AtlasTemplateMutationResponse,
    AtlasTemplatePublishRequest,
    AtlasTemplateSubscribeRequest,
    _grid_summary_for_response,
    _policy_from_request,
    _template_owner,
    _template_view,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atlas/jobs", tags=["地图制图"])

#: 与 atlas_jobs.templates_router 同前缀注册（main.py 独立 include 行）；
#: 端点语义是 v5 版本化 / 发布 / 弃用 / 订阅 / apply（ADR-0338）。
templates_router = APIRouter(prefix="/atlas/templates", tags=["地图制图"])


# ── v5（ADR-0338 WP1/WP2）：版本化 / 发布 / 弃用 / 订阅 ─────────────────


class AtlasTemplateVersionRequest(BaseModel):
    """新版本：policy 投影（词表同 create）+ 继承性元数据覆盖。"""

    policy: Dict[str, object] = Field(default_factory=dict)
    name: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = Field(default=None, max_length=2000)
    param_schema: Optional[Dict[str, object]] = None
    change_note: str = Field(default="", max_length=2000)


@templates_router.post("/{template_id}/versions", response_model=AtlasTemplateMutationResponse, status_code=201)
def create_atlas_template_version(
    template_id: str,
    body: AtlasTemplateVersionRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateMutationResponse:
    """追加版本（ADR-0338 WP1）：族内 version=max+1 新行，旧版只读保留。

    归属：owner OR 链或项目写权限；非属主 404。族上界 64 版
    （``atlas_template_version_limit`` 422）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        create_template_version,
    )

    user_id, token = _template_owner(user, owner_token)
    _, org_id = actor_ids(user)
    try:
        row = create_template_version(
            db,
            base_template_id=template_id,
            policy=body.policy,
            name=body.name,
            description=body.description,
            param_schema=body.param_schema,
            change_note=body.change_note,
            user_id=user_id,
            owner_token=token,
            org_id=org_id if isinstance(org_id, int) else None,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code == "atlas_template_not_found" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


def _ensure_atlas_template_publish_role(
    db: Session,
    template_id: str,
    *,
    user_id: Optional[str],
    org_id: Optional[int] = None,
    action: str,
) -> None:
    """图集模板发布域动作角色闸（ADR-0341 WP3；仅项目域行）。

    超集 = **v5 归属面不变**（creator ∨ 项目写权限，_owned_row 同源
    语义）；v5 无权者中「有授权行的项目读成员」进入角色判定（缺角色
    → typed 403 ``approval_role_required``）；仍无关者保持 404（不泄露
    存在性）。个人域行（无 project_id）语义零变化。"""
    from app.models.atlas_template import AtlasTemplate
    from app.services.project_service import ProjectService
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        ensure_approval_role,
        granted_roles,
    )

    row = db.execute(
        select(AtlasTemplate).where(AtlasTemplate.id == template_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    project_id = str(getattr(row, "project_id", "") or "")
    if not project_id:
        return
    is_creator = str(getattr(row, "created_by", "") or "") == str(user_id or "")
    if is_creator or ProjectService.get_project_for_write(
            db, project_id, user_id, org_id):
        return
    # v5 不泄露纪律：无任何授权的无关者保持 404（不区分存在性与权限）；
    # 有授权行的项目成员进入角色判定（缺角色 → 403）。
    if not granted_roles(db, project_id, user_id):
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    try:
        ensure_approval_role(db, project_id=project_id, user_id=user_id,
                             action=action, is_owner=False)
    except ApprovalRbacError as exc:
        if exc.code == "approval_role_required":
            raise HTTPException(
                status_code=403,
                detail={"code": exc.code, "message": exc.detail}) from exc
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc
    # review P1-1：授权 publisher 但无 v5 归属（_owned_row = creator ∨ 项目
    # 写权限，服务层非本波所有权）——放行必是服务层 404 死路，此处直接按
    # v5 不泄露面给 404（ADR-0341 披露：图集模板行的授权发布不在本波）。
    raise HTTPException(status_code=404, detail=f"Template {template_id} not found")


def _raise_subscription_error(exc: Exception) -> None:
    """订阅面错误映射（ADR-0341 WP1：NOT_FOUND→404；其余 422；兼容性
    typed 拒绝 = 422 ``template_upgrade_incompatible``）。"""
    from app.services.atlas_batch.template_market import AtlasTemplateError
    from app.services.workflow_runtime.template_subscriptions import SubscriptionError
    from app.services.workflow_runtime.templates import TemplateError

    if isinstance(exc, SubscriptionError):
        status = 404 if exc.code in (
            "PROJECT_NOT_WRITABLE", "SUBSCRIPTION_NOT_FOUND") else 422
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "message": exc.detail}) from exc
    if isinstance(exc, (TemplateError, AtlasTemplateError)):
        if exc.code in ("TEMPLATE_NOT_FOUND", "SUBSCRIPTION_NOT_FOUND",
                        "atlas_template_not_found"):
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": exc.detail}) from exc
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": exc.detail}) from exc
    raise exc


class AtlasSubscriptionUpdateRequest(BaseModel):
    tracking: Optional[str] = Field(default=None, max_length=16)
    auto_upgrade: Optional[bool] = None


class AtlasSubscriptionView(BaseModel):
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


class AtlasSubscriptionListResponse(BaseModel):
    success: bool = True
    project_id: str
    subscriptions: List[AtlasSubscriptionView] = Field(default_factory=list)


class AtlasSubscriptionUpgradeResponse(BaseModel):
    success: bool = True
    domain: str = "atlas"
    status: str
    version: Optional[int] = None
    copy_id: Optional[str] = None


@templates_router.get("/subscriptions", response_model=AtlasSubscriptionListResponse)
def list_atlas_template_subscriptions(
    project_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasSubscriptionListResponse:
    """图集订阅清单（ADR-0341 WP1；含上游版本快照与可用新版判定）。"""
    from app.services.workflow_runtime.template_subscriptions import (
        list_subscriptions,
        subscription_view,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = list_subscriptions(
            db, project_id=project_id, domain="atlas",
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_subscription_error(exc)
    return AtlasSubscriptionListResponse(
        project_id=project_id,
        subscriptions=[AtlasSubscriptionView(**subscription_view(db, r)) for r in rows],
    )


@templates_router.put("/subscriptions/{subscription_id}", response_model=AtlasSubscriptionView)
def update_atlas_template_subscription(
    subscription_id: str,
    body: AtlasSubscriptionUpdateRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasSubscriptionView:
    """图集订阅跟踪开关（ADR-0341 WP1）：tracking latest/pinned +
    opt-in 自动升级草稿。"""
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
    return AtlasSubscriptionView(**subscription_view(db, row))


@templates_router.post("/subscriptions/{subscription_id}/upgrade",
                       response_model=AtlasSubscriptionUpgradeResponse)
def upgrade_atlas_template_subscription(
    subscription_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasSubscriptionUpgradeResponse:
    """图集订阅手动升级（ADR-0341 WP1）：不兼容 typed 422
    ``template_upgrade_incompatible``（字段级原因）。"""
    from app.services.workflow_runtime.template_subscriptions import (
        upgrade_subscription,
    )

    user_id, org_id = actor_ids(user)
    try:
        result = upgrade_subscription(
            db, subscription_id,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        from app.services.workflow_runtime.templates import TemplateError
        if isinstance(exc, TemplateError)                 and exc.code == "TEMPLATE_UPGRADE_INCOMPATIBLE":
            raise HTTPException(
                status_code=422,
                detail={"code": "template_upgrade_incompatible",
                        "message": exc.detail}) from exc
        _raise_subscription_error(exc)
    return AtlasSubscriptionUpgradeResponse(domain="atlas", **result)


@templates_router.post("/{template_id}/publish", response_model=AtlasTemplateMutationResponse)
def publish_atlas_template(
    template_id: str,
    body: AtlasTemplatePublishRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasTemplateMutationResponse:
    """发布模板（ADR-0338 WP2）：draft→published，可见域 project/org。

    private 发布 typed 422（``atlas_template_visibility_invalid``）；
    域缺失 422（``atlas_template_scope_missing``）；deprecated 末态
    不可复活（``atlas_template_status_invalid``）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        publish_template,
    )

    user_id, org_id = actor_ids(user)
    _ensure_atlas_template_publish_role(db, template_id, user_id=user_id,
                                        org_id=org_id if isinstance(org_id, int) else None,
                                        action="publish")
    try:
        row = publish_template(
            db, template_id,
            visibility=body.visibility,
            user_id=user_id,
            org_id=org_id if isinstance(org_id, int) else None,
            project_id=body.project_id,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code == "atlas_template_not_found" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


@templates_router.post("/{template_id}/deprecate", response_model=AtlasTemplateListResponse)
def deprecate_atlas_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasTemplateListResponse:
    """弃用模板（ADR-0338 WP2）：published→deprecated（整族生效）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        deprecate_template,
    )

    user_id, org_id = actor_ids(user)
    _ensure_atlas_template_publish_role(db, template_id, user_id=user_id,
                                        org_id=org_id if isinstance(org_id, int) else None,
                                        action="deprecate")
    try:
        rows = deprecate_template(
            db, template_id,
            user_id=user_id,
            org_id=org_id if isinstance(org_id, int) else None,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code == "atlas_template_not_found" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateListResponse(templates=[_template_view(r) for r in rows])


@templates_router.post("/{template_id}/subscribe", response_model=AtlasTemplateMutationResponse, status_code=201)
def subscribe_atlas_template(
    template_id: str,
    body: AtlasTemplateSubscribeRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasTemplateMutationResponse:
    """订阅市场模板（ADR-0338 WP2/D-8）：复制为订阅项目私有新族 v1。

    源必须 published 且对订阅方可见（project/org 域判定同市场列表）；
    不可见/未发布一律 404（不泄露存在性）；版本未发布 404
    （``atlas_template_version_not_found``）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        subscribe_template,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = subscribe_template(
            db,
            template_id=template_id,
            target_project_id=body.target_project_id,
            version=body.version,
            name=body.name,
            user_id=user_id,
            org_id=org_id if isinstance(org_id, int) else None,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code in (
            "atlas_template_not_found", "atlas_template_version_not_found",
            "atlas_market_project_forbidden") else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


@templates_router.post("/{template_id}/apply", response_model=AtlasTemplateApplyResponse)
async def apply_atlas_template(
    template_id: str,
    body: AtlasTemplateApplyRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateApplyResponse:
    """从模板产出计划草稿（ADR-0336 WP1：纯规划无渲染、不建 job）。

    与提交面同纪律：会话归属校验 → committed spec 存在性 → dry-run
    （typed 400 同词表）；模板归属 404；参数字段级错误 422
    （``atlas_template_params_invalid`` + ``fields``）。
    v5（ADR-0338 WP1）：``template_version`` 指定族内版本（缺省最新；
    版本不存在 404 ``atlas_template_version_not_found``）。
    """
    from app.models.atlas_template import AtlasTemplate
    from app.services.atlas_batch.atlas_templates import (
        AtlasTemplateError,
        owner_predicate,
        resolve_template,
    )

    user = user or {}
    uid = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    if uid is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "模板应用需要已认证用户（数据访问走会话归属通道）"})
    # 归属判定恒以「族内任一可及行」为准（AsyncSession 面复用同一谓词）。
    base = (
        (await db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.id == template_id,
                owner_predicate(uid, owner_token),
            )
        )).scalars().one_or_none()
    )
    if base is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    if body.template_version is None:
        row = base
    else:
        if not isinstance(body.template_version, int) or body.template_version < 1:
            raise HTTPException(
                status_code=422,
                detail={"code": "atlas_template_version_invalid",
                        "message": f"template_version 非法: {body.template_version!r}"})
        lineage_id = base.lineage_id or base.id
        row = (
            (await db.execute(
                select(AtlasTemplate).where(
                    AtlasTemplate.lineage_id == lineage_id,
                    AtlasTemplate.version == body.template_version,
                )
            )).scalars().one_or_none()
        )
        if row is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "atlas_template_version_not_found",
                        "message": f"版本 {body.template_version} 不在族 "
                                   f"{lineage_id} 中"})
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")

    try:
        policy, spec_kwargs = resolve_template(row, body.param_values)
    except AtlasTemplateError as ex:
        status = 422
        detail: Dict[str, object] = {"code": ex.code, "message": ex.detail}
        fields = getattr(ex, "fields", None)
        if isinstance(fields, dict):
            detail["fields"] = fields
        raise HTTPException(status_code=status, detail=detail)

    # 经路由模块属性解析（兼容对 atlas_jobs.verify_session_owner 的
    # monkeypatch；_project_route_helpers 同款纪律）。
    await atlas_jobs_routes.verify_session_owner(
        db, body.session_id, user_id=uid, owner_token=owner_token)

    from app.services.atlas_batch.submit import build_atlas_job_spec
    from app.services.mapspec_store import mapspec_store
    from app.services.publication_export import hydrate_ref_sources

    document = await mapspec_store.get_mapspec(body.session_id)
    if not isinstance(document, dict):
        raise HTTPException(
            status_code=404,
            detail={"code": "atlas_spec_missing",
                    "message": f"会话 {body.session_id} 无已提交的权威 MapSpec"})

    # 模板存「请求形状」policy（camelCase 请求块，与前端提交体同词表）——
    # apply 走与提交面相同的 _policy_from_request 归一化（未知键/伪布尔/
    # 类型不符 typed 400），单一转换路径。
    atlas_policy = _policy_from_request(policy)

    from app.lib.cartography.mapspec_schema import MapSpecSchemaError as _MSPE

    try:
        spec = build_atlas_job_spec(
            session_id=body.session_id,
            atlas_policy=atlas_policy,
            **spec_kwargs,
        )
    except _MSPE as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_policy_invalid"),
                    "message": str(ex)})

    hydrated_document = await hydrate_ref_sources(document, body.session_id)
    from app.services.atlas_batch.submit import dry_run_plan

    try:
        plan_summary = await asyncio.to_thread(dry_run_plan, spec, hydrated_document)
    except _MSPE as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_plan_invalid"),
                    "message": str(ex)})

    return AtlasTemplateApplyResponse(
        template_id=str(row.id),
        policy_resolved=policy,
        plan=plan_summary,
        grid_summary=_grid_summary_for_response(atlas_policy),
    )


# ── 版本对比（ADR-0336 WP2：两版计划的 diff）──────────────────────────


class AtlasPlanDiffResponse(BaseModel):
    """两版计划差异（compare.diff_runs 同风格的 typed 投影）。"""

    success: bool = True
    diff: Dict[str, object] = Field(default_factory=dict)


@router.get("/{job_id}/plan-diff", response_model=AtlasPlanDiffResponse)
async def diff_atlas_job_plans(
    job_id: str,
    peer_job_id: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasPlanDiffResponse:
    """两版图册计划的差异（图幅集合 / 标注覆写 / 页码 / QA 结果）。

    双侧属主校验（非属主 404 不泄露存在性）；任一侧未完成（无 QA
    落账）→ 409 ``ATLAS_JOB_NOT_COMPLETED``；同 job 自比 → 422。
    diff 本体为纯函数投影（app/services/atlas_batch/plan_diff.py）。
    """
    if peer_job_id == job_id:
        raise HTTPException(
            status_code=422,
            detail={"code": "atlas_plan_diff_same_job",
                    "message": "peer_job_id 不能与 job_id 相同（自比无差异语义）"})
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    try:
        record_a = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
        record_b = await DurableJobStore.get_for_owner(
            db, peer_job_id, owner_id=owner_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    for record in (record_a, record_b):
        summary = record.result_summary if isinstance(record.result_summary, dict) else {}
        if not isinstance(summary.get("qa"), dict):
            raise HTTPException(
                status_code=409,
                detail={"code": "ATLAS_JOB_NOT_COMPLETED",
                        "message": f"Job {record.id} 尚无 QA 结果（仅已完成图册可对比）"})

    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    diff = diff_atlas_plans(record_a, record_b)
    return AtlasPlanDiffResponse(diff=diff.model_dump())


# ── QA 报告产品（ADR-0336 WP3：8 门结果 + 预检 → JSON/PDF）────────────


class AtlasQaReportExportRequest(BaseModel):
    """QA 报告导出请求（json=结构化证据；pdf=整饰报告页）。"""

    fmt: str = Field(default="json", pattern="^(json|pdf)$")


class AtlasQaReportExportResponse(BaseModel):
    job_id: str
    fmt: str
    filename: str
    url: str
    qa_passed: Optional[bool] = None
    preflight_ok: Optional[bool] = None
    lineage_recorded: bool = False


@router.post("/{job_id}/qa-report", response_model=AtlasQaReportExportResponse)
async def export_atlas_qa_report(
    job_id: str,
    body: AtlasQaReportExportRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasQaReportExportResponse:
    """导出图册 QA 报告（ADR-0336 WP3：8 门 + 预检逐项 → JSON/PDF）。

    报告体来自执行期落账的 ``result_summary.qa``（8 门证据）+ 现场重跑
    ``run_preflight``（committed spec 仍在时逐项呈现；不在时 ``unavailable``
    诚实降级）。产物落 exports 根 → ``record_export_lineage`` 进
    ``ref:export`` 台账 + ``result_summary.artifacts["qa_report"]`` 回填
    （generated_files atlas 适配器成员行投影）。非属主 404；未完成 409。
    """
    user_id = (user or {}).get("user_id") if (user or {}).get("user_id") not in (None, "anonymous") else None
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "QA 报告导出需要已认证用户（产物走属主通道）"})
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    summary = record.result_summary if isinstance(record.result_summary, dict) else {}
    params = record.parameters if isinstance(record.parameters, dict) else {}
    if not isinstance(summary.get("qa"), dict):
        raise HTTPException(
            status_code=409,
            detail={"code": "ATLAS_JOB_NOT_COMPLETED",
                    "message": "本图册尚无 QA 落账（仅已完成任务可导出 QA 报告）"})
    session_id = str(record.session_id or params.get("session_id") or "")

    # 现场重跑预检（单一事实源；committed spec 缺失 → unavailable 降级）。
    preflight_dump: Optional[Dict[str, object]] = None
    preflight_unavailable = ""
    spec = None
    from app.lib.cartography.atlas_job_spec import AtlasJobSpec
    from app.lib.cartography.publication_ir import AtlasPolicy

    try:
        spec = AtlasJobSpec(
            spec_version=params.get("spec_version") or "atlas_job.v1",
            session_id=str(params.get("session_id") or session_id),
            atlas=AtlasPolicy.model_validate(params.get("atlas") or {}),
            classification_scope=params.get("classification_scope") or "shared",
            target_dpi=int(params.get("target_dpi") or 300),
            title=str(params.get("title") or ""),
            simulated_data=bool(params.get("simulated_data")),
        )
    except Exception as ex:  # noqa: BLE001 — 旧行参数不可重建 → 降级不阻断
        preflight_unavailable = f"spec 参数不可重建：{str(ex)[:120]}"
    if spec is not None:
        from app.services.mapspec_store import mapspec_store
        from app.services.publication_export import hydrate_ref_sources

        document = await mapspec_store.get_mapspec(session_id)
        if isinstance(document, dict):
            hydrated_document = await hydrate_ref_sources(document, session_id)
            from app.services.atlas_batch.preflight import run_preflight

            preflight_report = await asyncio.to_thread(run_preflight, spec, hydrated_document)
            preflight_dump = preflight_report.model_dump()
        else:
            preflight_unavailable = "会话无已提交的权威 MapSpec（committed spec 已不在）"

    from app.services.atlas_batch.qa_report import (
        QaReportExportError,
        build_qa_report,
        export_qa_report,
    )

    report = build_qa_report(
        job_id=int(record.id),
        parameters=params,
        summary=summary,
        preflight=preflight_dump,
        preflight_unavailable_reason=preflight_unavailable,
    )
    try:
        info = await asyncio.to_thread(
            export_qa_report,
            job_id=int(record.id),
            report=report,
            fmt=body.fmt,
            owner_id=user_id,
        )
    except QaReportExportError as ex:
        raise HTTPException(
            status_code=400 if ex.code == "atlas_qa_report_fmt_invalid" else 409,
            detail={"code": ex.code, "message": ex.message})

    # 血缘（ref:export 台账）+ artifacts 回填（generated_files atlas 适配器
    # 成员行投影源）——失败不阻断交付（index-map 端点同款纪律）。
    lineage_recorded = False
    if session_id:
        try:
            from app.services.export_lineage import record_export_lineage

            lineage_info = await record_export_lineage(
                session_id,
                filename=info["filename"],
                ext="." + info["filename"].rsplit(".", 1)[-1],
                user_id=user_id, db=db, owner_token=owner_token,
                title=str(report.get("atlas_title") or "")[:80],
                vector=(body.fmt == "pdf"),
                pages=int(info.get("pages") or 0),
            )
            lineage_recorded = bool(lineage_info and lineage_info.get("artifact_recorded"))
        except Exception as ex:  # noqa: BLE001 — 增值披露，不阻断交付
            logger.warning("[atlas-qa-report] lineage record failed job=%s: %s",
                           job_id, ex)
    try:
        from sqlalchemy import update

        from app.models.db_model import AnalysisTask

        artifacts = summary.get("artifacts") if isinstance(summary.get("artifacts"), dict) else {}
        new_summary = {
            **summary,
            "artifacts": {**artifacts, "qa_report": info["filename"]},
        }
        await db.execute(
            update(AnalysisTask)
            .where(AnalysisTask.id == int(record.id))
            .values(result_summary=new_summary)
        )
        await db.commit()
    except Exception as ex:  # noqa: BLE001 — 回填失败不阻断交付（文件已落盘）
        logger.warning("[atlas-qa-report] artifacts backfill failed job=%s: %s",
                       job_id, ex)

    return AtlasQaReportExportResponse(
        job_id=str(record.id),
        fmt=info["fmt"],
        filename=info["filename"],
        url=info["url"],
        qa_passed=report.get("qa", {}).get("passed"),
        preflight_ok=preflight_dump.get("ok") if preflight_dump else None,
        lineage_recorded=lineage_recorded,
    )


# ── v5（ADR-0338 WP3）：审批状态机（draft→review→approved→published）────


class AtlasApprovalView(BaseModel):
    """审批态投影（含审计时间线）。"""

    job_id: str
    approval_status: str = "draft"
    submitted_by: Optional[str] = None
    submitted_at: str = ""
    reviewed_by: Optional[str] = None
    reviewed_at: str = ""
    published_by: Optional[str] = None
    published_at: str = ""
    rejected_by: Optional[str] = None
    rejected_at: str = ""
    reject_reason: str = ""
    events: List[Dict[str, object]] = Field(default_factory=list)


class AtlasApprovalResponse(BaseModel):
    success: bool = True
    approval: AtlasApprovalView


def _approval_view(row: Any, events: Any) -> AtlasApprovalView:
    return AtlasApprovalView(
        job_id=str(row.job_id),
        approval_status=str(row.approval_status or "draft"),
        submitted_by=row.submitted_by,
        submitted_at=str(row.submitted_at or ""),
        reviewed_by=row.reviewed_by,
        reviewed_at=str(row.reviewed_at or ""),
        published_by=row.published_by,
        published_at=str(row.published_at or ""),
        rejected_by=row.rejected_by,
        rejected_at=str(row.rejected_at or ""),
        reject_reason=str(row.reject_reason or ""),
        events=[
            {
                "action": str(e.action),
                "actor": e.actor,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "detail": str(e.detail or ""),
                "created_at": str(e.created_at or ""),
            }
            for e in events
        ],
    )


async def _approval_target(
    db: AsyncSession,
    sdb: Session,
    job_id: str,
    user: Optional[dict],
    owner_token: Optional[str],
) -> tuple[Any, Any, bool]:
    """job 归属解析（owner ∨ 授权成员；无关者 404 不泄露存在性）。

    双会话（ADR-0338 review D-2）：job 归属走 async 会话（get_for_owner
    同源），审批行读写走 sync 会话（approvals 服务为 sync Session 面）。

    ADR-0341 WP3：非属主经**审批角色授权**可达（job.project_id 上有
    任一授权行）；无授权非属主仍 404（不泄露存在性）。owner 判定 =
    creator_id 命中（get_for_owner 同源语义）。

    返回 (record, approval_row_or_None, is_owner)。"""
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    is_owner = False
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
        # 归属证明成功（creator_id 或 owner_token 任一命中，_ownership_predicate
        # 同源）= v5 owner 语义恒真——review P1-2：creator_id 可为 NULL
        # （FK ondelete=SET NULL）而 token 证明仍有效，不得只认 creator。
        is_owner = True
    except JobNotFound:
        # 非属主但有授权行的项目成员可达（WP3 RBAC 面）。
        if owner_id:
            from app.services.workflow_runtime.approval_rbac import granted_roles

            record = DurableJobStore.get_sync(sdb, job_id)
            if record is not None and getattr(record, "project_id", None):
                if granted_roles(sdb, str(record.project_id), owner_id):
                    is_owner = False
                else:
                    raise HTTPException(
                        status_code=404, detail=f"Job {job_id} not found") from None
            else:
                raise HTTPException(
                    status_code=404, detail=f"Job {job_id} not found") from None
        else:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found") from None
    from app.services.atlas_batch.approvals import get_approval

    approval = get_approval(sdb, int(record.id))
    return record, approval, is_owner


def _ensure_approval_rbac(
    sdb: Session,
    record: Any,
    user: Optional[dict],
    is_owner: bool,
    action: str,
) -> None:
    """审批动作角色闸（ADR-0341 WP3）：owner 恒超集；非 owner 按授权行。

    非法角色动作 typed 403 ``approval_role_required``；job 无项目域时
    非属主已在 _approval_target 被 404 拦截（无授权面可判）。"""
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        ensure_approval_role,
    )

    project_id = str(getattr(record, "project_id", "") or "")
    user_id = (user or {}).get("user_id")         if (user or {}).get("user_id") not in (None, "anonymous") else None
    try:
        ensure_approval_role(sdb, project_id=project_id, user_id=user_id,
                             action=action, is_owner=is_owner)
    except ApprovalRbacError as exc:
        if exc.code == "approval_role_required":
            raise HTTPException(
                status_code=403,
                detail={"code": exc.code, "message": exc.detail}) from exc
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc


class AtlasApprovalActionRequest(BaseModel):
    """审批动作：驳回需 reason；发布可选 detail 备注。"""

    reason: str = Field(default="", max_length=2000)
    detail: str = Field(default="", max_length=2000)


class AtlasApprovalSubmitRequest(BaseModel):
    """提交评审：可选会签门槛（ADR-0346 WP6，≥2 = N 人不同评审者会签）。"""

    detail: str = Field(default="", max_length=2000)
    countersign_required: int = Field(default=0, ge=0, le=20)


class AtlasCountersignProgressResponse(BaseModel):
    """会签进度（批准明细 + 委派台账 + 缺口；ADR-0346 WP6 可查询面）。"""

    success: bool = True
    progress: Dict[str, object] = Field(default_factory=dict)


class AtlasDelegationRequest(BaseModel):
    """委派评审：被委派方需同项目 reviewer 授权（或 owner）；理由必填。"""

    delegatee: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=1, max_length=2000)


class AtlasDelegationResponse(BaseModel):
    """委派台账行（撤回 = status=withdrawn 留账）。"""

    success: bool = True
    delegation: Dict[str, object] = Field(default_factory=dict)


@router.post("/{job_id}/approvals/submit", response_model=AtlasApprovalResponse, status_code=201)
async def submit_atlas_approval(
    job_id: str,
    body: AtlasApprovalSubmitRequest | None = None,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """提交评审（draft→review；actor = 提交者；事件入账）。

    ``countersign_required ≥ 2``（ADR-0346 WP6）= 会签模式：N 个不同
    评审者批准才可进入 approved。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        list_events,
        submit_for_review,
    )

    record, approval, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "submit")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = submit_for_review(
            sdb, job_id=int(record.id), actor=str(actor),
            project_id=getattr(record, "project_id", None),
            session_id=getattr(record, "session_id", None),
            owner_token=getattr(record, "owner_token", None),
            detail=str(getattr(body, "detail", "") or ""),
            countersign_required=int(getattr(body, "countersign_required", 0) or 0),
        )
    except AtlasApprovalError as ex:
        status = 409 if ex.code == "atlas_approval_invalid_transition" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


#: ADR-0346 会签/委派 typed 错误码 → HTTP 状态（409 冲突 / 404 不泄露）。
_COUNTERSIGN_409 = {
    "approval_countersign_duplicate",
    "atlas_approval_countersign_insufficient",
    "approval_delegation_transferred",
    "approval_delegation_active_exists",
    "approval_delegation_already_withdrawn",
}
_COUNTERSIGN_404 = {
    "atlas_approval_not_found",
    "approval_countersign_not_found",
    "approval_delegation_not_found",
}


def _approval_error_status(code: str) -> int:
    """审批错误码 → HTTP 状态（含 ADR-0346 会签/委派码）。"""
    if code in _COUNTERSIGN_404:
        return 404
    if code in _COUNTERSIGN_409 or code == "atlas_approval_invalid_transition":
        return 409
    return 422


@router.post("/{job_id}/approvals/approve", response_model=AtlasApprovalResponse)
async def approve_atlas_job(
    job_id: str,
    body: AtlasApprovalActionRequest | None = None,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """批准（review→approved；评审面 = 认证用户；事件入账）。

    会签模式（ADR-0346 WP6）：批准 = 记账；达到 N 个不同评审者才翻转
    approved（重复批准 typed 409 ``approval_countersign_duplicate``）。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        approve as do_approve,
        list_events,
    )

    record, _, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "approve")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = do_approve(sdb, job_id=int(record.id), actor=str(actor),
                              detail=str(getattr(body, "detail", "") or ""))
    except AtlasApprovalError as ex:
        raise HTTPException(
            status_code=_approval_error_status(ex.code),
            detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.post("/{job_id}/approvals/reject", response_model=AtlasApprovalResponse)
async def reject_atlas_job(
    job_id: str,
    body: AtlasApprovalActionRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """驳回（review→draft；reason 入事件账与审批行）。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        list_events,
        reject as do_reject,
    )

    record, _, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "reject")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = do_reject(sdb, job_id=int(record.id), actor=str(actor),
                             reason=body.reason)
    except AtlasApprovalError as ex:
        raise HTTPException(
            status_code=_approval_error_status(ex.code),
            detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.post("/{job_id}/approvals/publish", response_model=AtlasApprovalResponse)
async def publish_atlas_job(
    job_id: str,
    body: AtlasApprovalActionRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """发布（approved→published；**门禁** = QA 1–8 全过；证据入事件账）。

    门禁失败 422 ``atlas_approval_publish_gate_failed``（列缺席门）；
    非法转移 409。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        list_events,
        publish as do_publish,
    )

    record, _, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "publish")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = do_publish(
            sdb, job_id=int(record.id), actor=str(actor),
            result_summary=record.result_summary, detail=body.detail)
    except AtlasApprovalError as ex:
        raise HTTPException(
            status_code=_approval_error_status(ex.code),
            detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.get("/{job_id}/approvals", response_model=AtlasApprovalResponse)
async def get_atlas_approval(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """审批态时间线（无审批行 = draft 空时间线诚实投影）。

    读面纯投影零写入（ADR-0338 review P2-3）：无审批行直接投影 draft
    空时间线，不惰性建行——建行只发生在首个写动作（submit）。"""
    from app.services.atlas_batch.approvals import list_events

    record, approval, _is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    if approval is None:
        return AtlasApprovalResponse(
            approval=AtlasApprovalView(
                job_id=str(record.id), approval_status="draft", events=[]))
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


# ── v6（ADR-0346 WP6/WP7）：会签进度 / 委派 ────────────────────────────


@router.get("/{job_id}/approvals/countersign", response_model=AtlasCountersignProgressResponse)
async def get_atlas_countersign_progress(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasCountersignProgressResponse:
    """会签进度（ADR-0346 WP6 可查询面）：required / 已批 n / 缺口 /
    批准明细（含 delegated_by 委派链）/ 委派台账。

    无 active 会签配置 = 单审批模式诚实投影（progress.countersign_mode
    = false 面：空 required 0）。"""
    from app.services.workflow_runtime.approvals_countersign import (
        get_active_config,
        progress as countersign_progress,
    )

    record, approval, _is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    target = str(approval.id) if approval is not None else ""
    config = (
        get_active_config(sdb, domain="atlas", target_id=target)
        if target else None)
    if config is None:
        return AtlasCountersignProgressResponse(progress={
            "countersign_mode": False,
            "domain": "atlas",
            "target_id": target,
            "required_approvals": 0,
            "approval_count": 0,
            "outstanding": 0,
            "threshold_reached": False,
            "approvals": [],
            "delegations": [],
        })
    data = countersign_progress(sdb, config=config)
    data["countersign_mode"] = True
    return AtlasCountersignProgressResponse(progress=data)


@router.post("/{job_id}/approvals/delegations", response_model=AtlasDelegationResponse,
             status_code=201)
async def create_atlas_delegation(
    job_id: str,
    body: AtlasDelegationRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasDelegationResponse:
    """委派评审（ADR-0346 WP7）：把本评审周期的批准权转移给同项目
    reviewer 授权成员（或项目 owner）——理由必填、审计入账、可撤回。

    仅会签模式的 review 态可委派；活跃委派期间原评审者自批 typed 409。"""
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        create_delegation,
        get_active_config,
    )

    record, approval, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "approve")
    if approval is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "atlas_approval_not_found",
                    "message": f"job {job_id} 无审批行"})
    config = get_active_config(sdb, domain="atlas", target_id=str(approval.id))
    if config is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "approval_countersign_config_invalid",
                    "message": "非会签模式无委派语义（单审批直接批准即可）"})
    if (approval.approval_status or "draft") != "review":
        raise HTTPException(
            status_code=409,
            detail={"code": "atlas_approval_invalid_transition",
                    "message": "委派仅在 review 态可用"})
    actor = (user or {}).get("user_id") or ""
    try:
        row = create_delegation(
            sdb, config=config, delegator=str(actor),
            delegatee=str(body.delegatee), reason=body.reason)
    except CountersignError as exc:
        raise HTTPException(
            status_code=_approval_error_status(exc.code),
            detail={"code": exc.code, "message": exc.detail})
    from app.services.workflow_runtime.approvals_countersign import (
        delegation_view,
    )

    return AtlasDelegationResponse(delegation=delegation_view(row))


@router.delete("/{job_id}/approvals/delegations/{delegation_id}",
               response_model=AtlasDelegationResponse)
async def withdraw_atlas_delegation(
    job_id: str,
    delegation_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasDelegationResponse:
    """撤回委派（ADR-0346 WP7）：delegator 本人（owner 亦可）；行留账
    active→withdrawn（审计只增不减）；撤回后批准权回到原评审者。"""
    from app.services.workflow_runtime.approvals_countersign import (
        CountersignError,
        delegation_view,
        withdraw_delegation,
    )

    record, _approval, is_owner = await _approval_target(
        db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "approve")
    actor = (user or {}).get("user_id") or ""
    try:
        row = withdraw_delegation(
            sdb, delegation_id=delegation_id, actor=str(actor),
            is_owner=bool(is_owner))
    except CountersignError as exc:
        raise HTTPException(
            status_code=_approval_error_status(exc.code),
            detail={"code": exc.code, "message": exc.detail})
    return AtlasDelegationResponse(delegation=delegation_view(row))


# ── v5（ADR-0338 WP4）：QA 报告对比 ─────────────────────────────────────


class AtlasQaReportDiffResponse(BaseModel):
    """两版 QA 报告差异（门结果 / 预检 / 图幅集合三维）。"""

    success: bool = True
    diff: Dict[str, object] = Field(default_factory=dict)


@router.get("/{job_id}/qa-report-diff", response_model=AtlasQaReportDiffResponse)
async def diff_atlas_qa_reports(
    job_id: str,
    peer_job_id: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasQaReportDiffResponse:
    """两版图集 QA 报告 diff（ADR-0338 WP4，纯函数投影）。

    双侧属主 404；自比 422；任一侧无 QA 落账 409（与 plan-diff 同纪律）。
    """
    if peer_job_id == job_id:
        raise HTTPException(
            status_code=422,
            detail={"code": "atlas_qa_diff_same_job",
                    "message": "peer_job_id 不能与 job_id 相同（自比无差异语义）"})
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    try:
        record_a = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
        record_b = await DurableJobStore.get_for_owner(
            db, peer_job_id, owner_id=owner_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    from app.services.atlas_batch.qa_report import build_qa_report

    def _report(record: Any) -> Dict[str, object]:
        summary = record.result_summary if isinstance(record.result_summary, dict) else {}
        if not isinstance(summary.get("qa"), dict):
            raise HTTPException(
                status_code=409,
                detail={"code": "ATLAS_JOB_NOT_COMPLETED",
                        "message": f"Job {record.id} 尚无 QA 结果（仅已完成图册可对比）"})
        return build_qa_report(
            job_id=int(record.id),
            parameters=record.parameters,
            summary=summary,
            preflight=None,
            preflight_unavailable_reason="qa-report-diff 不重跑预检（用落账门证据）",
        )

    from app.services.atlas_batch.qa_report_diff import qa_report_diff

    diff = qa_report_diff(_report(record_a), _report(record_b))
    return AtlasQaReportDiffResponse(diff=diff.model_dump())
