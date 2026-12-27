"""Batch runs API —— 有界参数批次生产（GOAL-20261130-05；owner-scoped）。

- ``POST /api/v1/batch-runs/plan``：只读计划（**零写**）：发布包解析 +
  逐 child 参数裁决 + 输入 ref 可读性 + 需求态 + 预算/指纹。
- ``POST /api/v1/batch-runs/submit``：计划 → durable job（幂等；重复提交
  复用同一 job 行）。请求携带预览的 ``plan_fingerprint`` / ``package_version``
  时与重算计划比对，不一致 409（``PLAN_FINGERPRINT_MISMATCH`` /
  ``PACKAGE_VERSION_CHANGED``）要求重新预览确认（F358）。取消/重试复用既有
  ``/tasks/jobs`` 端点（不重复造）。
- ``GET  /api/v1/batch-runs/{job_id}``：JobView + 有界 child 状态投影 +
  汇总预览（属主判定与 /tasks/jobs 同款；非属主 404 不泄露存在性）。
- ``GET  /api/v1/batch-runs/{job_id}/children``：child 实例分页（权威 =
  workflow_instances 批次指针列；attempt 链按创建序）。
- ``POST /api/v1/batch-runs/{job_id}/children/{child_key}/retry``：选择性
  重试单 child（父批次终态才可用；新 attempt，不改既有 receipt）。

安全：与 atlas_jobs/jobs 同纪律 —— 归属不成立一律 404；typed 400 走
``detail={"code","message"}``。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user_optional, get_owner_token
from app.core.database import get_async_db
from app.schemas.batch_production_schema import BatchRunRequest
from app.services.auth_history_bridge import verify_session_owner
from app.services.jobs.store import DurableJobStore, JobNotFound
from app.services.jobs.views import job_from_record

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/batch-runs", tags=["批量生产"])


class BatchPlanResponse(BaseModel):
    """只读计划（零写）：fingerprint 是提交幂等的事实源。"""

    fingerprint: str
    package: Dict[str, Any]
    counts: Dict[str, Any]
    budget: Dict[str, Any]
    data_demand: list = Field(default_factory=list)
    children_preview: list = Field(default_factory=list)
    warnings: list = Field(default_factory=list)
    summary_plan: Dict[str, Any] = Field(default_factory=dict)
    zero_write: bool = True


class BatchSubmitResponse(BaseModel):
    success: bool = True
    job_id: str
    status: str
    idempotent_reuse: bool = False
    plan_fingerprint: str = ""
    children_total: int = 0
    message: str = ""
    poll_url: str = ""
    cancel_url: str = ""


class BatchRunDetailResponse(BaseModel):
    job: Dict[str, Any]
    child_status: list = Field(default_factory=list)
    children_total: int = 0
    counts: Dict[str, Any] = Field(default_factory=dict)
    batch_meta: Dict[str, Any] = Field(default_factory=dict)
    summary: Optional[Dict[str, Any]] = None
    summary_ref: Optional[str] = None
    poll_url: str = ""
    cancel_url: str = ""


class BatchChildrenPageResponse(BaseModel):
    job_id: str
    total_returned: int = Field(description="本页行数")
    total: int = Field(0, description="批次 child 实例行总数（含 attempt 链）")
    page: int
    limit: int
    children: list = Field(default_factory=list)


class BatchChildRetryResponse(BaseModel):
    success: bool = True
    job_id: str
    child_key: str
    status: str
    message: str = ""
    poll_url: str = ""


def _owner_id(user: Optional[dict]) -> Optional[str]:
    user = user or {}
    uid = user.get("user_id")
    return uid if uid not in (None, "anonymous") else None


@router.post("/plan", response_model=BatchPlanResponse)
async def plan_batch_run(
    body: BatchRunRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> BatchPlanResponse:
    """只读计划（零写）。需源会话归属（refs 是会话私有数据）。"""
    user_id = _owner_id(user)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "batch_owner_required",
                    "message": "批次计划需要已认证用户"})
    await verify_session_owner(
        db, body.source_session_id, user_id=user_id, owner_token=owner_token)
    from app.services.batch_production.planner import (
        BatchPlanError,
        BatchPlanner,
    )

    planner = BatchPlanner(
        authoring=_authoring_service(),
        runtime=_runtime_service())
    try:
        plan = await planner.build_plan(
            body, owner_scope=_owner_scope(user_id),
            org_id=_org_id(user))
    except BatchPlanError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": exc.code, "message": exc.detail})
    return BatchPlanResponse(
        fingerprint=plan["fingerprint"],
        package=plan["package"],
        counts=plan["counts"],
        budget=plan["budget"],
        data_demand=plan["data_demand"],
        children_preview=plan["children_preview"],
        warnings=plan["warnings"],
        summary_plan=plan["summary_plan"],
    )


@router.post("/submit", response_model=BatchSubmitResponse)
async def submit_batch_run_route(
    body: BatchRunRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> BatchSubmitResponse:
    """计划 + 提交（幂等）。计划 typed 拒绝 400；提交回 durable job。"""
    user_id = _owner_id(user)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "batch_owner_required",
                    "message": "批次提交需要已认证用户（产物/配额走属主通道）"})
    await verify_session_owner(
        db, body.source_session_id, user_id=user_id, owner_token=owner_token)

    from app.services.batch_production.planner import (
        PLAN_BINDING_CODES,
        BatchPlanError,
        BatchPlanner,
        verify_plan_binding,
    )

    planner = BatchPlanner(
        authoring=_authoring_service(),
        runtime=_runtime_service())
    owner_scope = _owner_scope(user_id)
    try:
        plan = await planner.build_plan(
            body, owner_scope=owner_scope, org_id=_org_id(user))
        # F358：预览确认绑定 —— 用户确认的是预览那一份计划；这里重算的计划若与
        # 请求携带的 plan_fingerprint / package_version 不一致（预览到提交之间
        # 模型包发新版、同名输入被替换），409 要求重新预览，绝不确认 A 执行 B。
        verify_plan_binding(body, plan)
    except BatchPlanError as exc:
        raise HTTPException(
            status_code=409 if exc.code in PLAN_BINDING_CODES else 400,
            detail={"code": exc.code, "message": exc.detail})

    from app.services.batch_production.submit import submit_batch_run
    from app.services.jobs.context import JobOrigin, use_origin

    origin = JobOrigin(
        session_id=body.source_session_id,
        owner_id=user_id,
        owner_token=owner_token,
        project_id=body.project_id,
    )
    request_dict = body.model_dump(mode="json")

    # submit 是 async（manifest 走 session 存储）；直接 await（请求循环内
    # session_data_manager 同一 loop 语义），JobOrigin 经 contextvar 注入。
    with use_origin(origin):
        result = await submit_batch_run(
            request_dict=request_dict, plan=plan,
            owner_id=user_id, owner_token=owner_token,
            session_id=body.source_session_id,
            org_id=_org_id(user), project_id=body.project_id,
            owner_scope=owner_scope)
    job_id = str(result.get("job_id") or "")
    return BatchSubmitResponse(
        job_id=job_id,
        status=str(result.get("status") or "submitted"),
        idempotent_reuse=bool(result.get("idempotent_reuse")),
        plan_fingerprint=str(plan.get("fingerprint") or ""),
        children_total=int(plan.get("counts", {}).get("children", 0)),
        message=str(result.get("message") or ""),
        poll_url=f"/api/v1/batch-runs/{job_id}",
        cancel_url=f"/api/v1/tasks/jobs/{job_id}",
    )


@router.get("/{job_id}", response_model=BatchRunDetailResponse)
async def get_batch_run(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> BatchRunDetailResponse:
    """批次详情：JobView + 有界 child 投影 + 汇总预览（非属主 404）。"""
    user_id = _owner_id(user)
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(
            status_code=404, detail=f"Job {job_id} not found")
    view = job_from_record(record)
    summary = record.result_summary \
        if isinstance(record.result_summary, dict) else {}
    children = summary.get("children") \
        if isinstance(summary.get("children"), list) else []

    from app.services.batch_production.executor import summarize_receipts

    return BatchRunDetailResponse(
        job=view.model_dump(),
        child_status=_bounded_child_status(children),
        children_total=summarize_receipts(children)["children_total"],
        counts=dict(summary.get("counts") or {}),
        batch_meta=dict(summary.get("batch") or {}),
        summary=(summary.get("batch") or {}).get("summary")
        if isinstance((summary.get("batch") or {}).get("summary"), dict)
        else None,
        summary_ref=str((summary.get("batch") or {}).get("summary_ref")
                        or "") or None,
        poll_url=f"/api/v1/batch-runs/{job_id}",
        cancel_url=f"/api/v1/tasks/jobs/{job_id}",
    )


@router.get("/{job_id}/children", response_model=BatchChildrenPageResponse)
async def list_batch_run_children(
    job_id: str,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    child_key: str = Query("", max_length=96),
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> BatchChildrenPageResponse:
    """child 实例分页（权威 = workflow_instances 批次指针列）。"""
    user_id = _owner_id(user)
    try:
        # 归属门（非属主 404）；记录本身不经此路由使用
        await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(
            status_code=404, detail=f"Job {job_id} not found")

    store = _children_store()
    rows = await asyncio_to_thread(
        store.list_batch_instances, str(job_id),
        owner_scope=_owner_scope(user_id), child_key=child_key,
        limit=512)
    start = (page - 1) * limit
    page_rows = rows[start:start + limit]
    return BatchChildrenPageResponse(
        job_id=str(job_id),
        total_returned=len(page_rows),
        total=len(rows),
        page=page,
        limit=limit,
        children=[_child_row(r) for r in page_rows],
    )


@router.post("/{job_id}/children/{child_key}/retry",
             response_model=BatchChildRetryResponse)
async def retry_batch_child(
    job_id: str, child_key: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> BatchChildRetryResponse:
    """选择性重试单 child（父批次终态才可用；新 attempt + 新 receipt）。"""
    user_id = _owner_id(user)
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(
            status_code=404, detail=f"Job {job_id} not found")
    from app.services.jobs.lifecycle import (
        ACTIVE_STATUSES,
        JobStatus,
    )

    if JobStatus(record.status) in ACTIVE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={"code": "batch_still_active",
                    "message": "父批次仍在执行；等待终态或取消后再重试 child"})
    from app.services.batch_production.child_retry import retry_single_child

    result = await asyncio_to_thread(
        retry_single_child, int(job_id), child_key)
    if not result.get("ok"):
        code = str(result.get("code") or "child_retry_failed")
        raise HTTPException(
            status_code=409 if code == "CHILD_ALREADY_SUCCEEDED" else 400,
            detail={"code": code,
                    "message": str(result.get("detail") or "")})
    return BatchChildRetryResponse(
        job_id=str(job_id),
        child_key=child_key,
        status=str(result.get("status") or ""),
        message=str(result.get("message") or ""),
        poll_url=f"/api/v1/batch-runs/{job_id}",
    )


# ── 内部 ────────────────────────────────────────────────────────────


def _children_store():
    """child 实例查询面（生产 = 进程默认工厂；测试可注入同库工厂）。"""
    from app.services.workflow_runtime.store import InstanceStore

    return InstanceStore()


def _authoring_service():
    from app.services.model_authoring.service import get_service

    return get_service()


def _runtime_service():
    from app.services.workflow_runtime.service import get_service

    return get_service()


def _owner_scope(user_id: Optional[str]) -> str:
    from app.services.geocompute.executor import owner_scope_for

    return owner_scope_for({"user_id": user_id} if user_id else {}, "")


def _org_id(user: Optional[dict]) -> Optional[str]:
    user = user or {}
    org = user.get("org_id") or user.get("organization_id")
    return str(org) if org else None


async def asyncio_to_thread(func, *args, **kwargs):
    import asyncio

    return await asyncio.to_thread(func, *args, **kwargs)


def _bounded_child_status(children: list) -> list:
    """receipts → 有界 child_status 投影（≤50 行；单行错误；无载荷）。"""
    rows: list = []
    for r in children[:50]:
        if not isinstance(r, dict):
            continue
        rows.append({
            "child_key": str(r.get("child_key") or "")[:96],
            "attempt": int(r.get("attempt") or 0),
            "status": str(r.get("status") or "unknown"),
            "error_code": str(r.get("error_code") or "")[:64],
            "labels": dict(r.get("labels") or {}),
            "instance_id": str(r.get("instance_id") or "")[:64],
            "child_session": str(r.get("child_session") or "")[:96],
            "reuse_nodes": int(r.get("reuse_nodes") or 0),
            "output_refs": {
                str(k)[:64]: str(v)[:96]
                for k, v in list((r.get("output_refs") or {}).items())[:4]
            },
            "duration_ms": int(r.get("duration_ms") or 0),
        })
    return rows


def _child_row(record: Dict[str, Any]) -> Dict[str, Any]:
    """实例记录 → 有界 child 行（无大载荷；refs 有界截断）。"""
    return {
        "instance_id": str(record.get("instance_id") or "")[:64],
        "batch_child_key": str(record.get("batch_child_key") or "")[:96],
        "status": str(record.get("status") or ""),
        "error_code": str(record.get("error_code") or "")[:64],
        "session_id": str(record.get("session_id") or "")[:96],
        "package_id": str(record.get("package_id") or "")[:64],
        "package_version": str(record.get("package_version") or "")[:16],
        "created_at": str(record.get("created_at") or ""),
        "terminal_at": str(record.get("terminal_at") or ""),
    }


__all__ = ["router"]
