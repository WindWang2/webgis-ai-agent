"""Workflow Schedules + Run Metrics 路由（ADR-0331，additive）。

``/api/v1/projects/{project_id}/workflows/{workflow_id}/schedules`` —
定时调度 CRUD + pause/resume/run-now 动作（WP1）；
``/api/v1/projects/{project_id}/workflows/{workflow_id}/metrics`` —
运行指标窗口聚合（WP4，服务：``workflow_runtime.metrics``）。

守卫（与姊妹路由同一纪律，不泄漏存在性）：
- 强制认证（``get_current_user``）；
- 读面 ``ProjectService.get_project_with_auth`` / 写面
  ``get_project_for_write`` → 失败 404；
- workflow / schedule 按 (project_id, …) 查询 → 查不到 404；
- typed ``ScheduleError``：NOT_FOUND→404，其余（表达/时区/词表）→ 422。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.models.project import WorkflowSchedule
from app.schemas.workflow_schedule_schema import (
    ScheduleActionResponse,
    ScheduleCreateRequest,
    ScheduleListResponse,
    ScheduleMutationResponse,
    ScheduleRunListResponse,
    ScheduleUpdateRequest,
    ScheduleView,
    WorkflowRunMetricsResponse,
)
from app.services.workflow_runtime import schedules as SCHED
from app.services.workflow_runtime import metrics as WF_METRICS

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}/workflows",
    tags=["Workflow Schedules"],
)


def _http_schedule_error(exc: SCHED.ScheduleError) -> HTTPException:
    if exc.code == "template_requires_instantiation":
        status = 409  # 治理口径与 POST run 守卫一致
    elif exc.code in ("PROJECT_NOT_WRITABLE", "WORKFLOW_NOT_FOUND"):
        status = 404
    else:
        status = 422
    return HTTPException(status_code=status, detail={"code": exc.code, "reason": exc.detail})


def _require_schedule(
    db: Session,
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    user: dict[str, object],
    *,
    for_write: bool,
) -> WorkflowSchedule:
    user_id, org_id = actor_ids(user)
    row = SCHED.get_schedule(
        db, project_id, workflow_id, schedule_id,
        user_id=user_id, org_id=org_id, for_write=for_write,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return row


@router.post("/{workflow_id}/schedules", response_model=ScheduleMutationResponse, status_code=201)
def create_schedule(
    project_id: str,
    workflow_id: str,
    req: ScheduleCreateRequest,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleMutationResponse:
    """创建定时调度（cron/interval + 时区 + misfire；首算 next_run_at）。"""
    user_id, org_id = actor_ids(user)
    try:
        row = SCHED.create_schedule(
            db, project_id, workflow_id,
            kind=req.kind, expr=req.expr, timezone_name=req.timezone,
            misfire=req.misfire, inputs=req.inputs,
            user_id=user_id, org_id=org_id,
        )
    except SCHED.ScheduleError as exc:
        raise _http_schedule_error(exc) from exc
    return ScheduleMutationResponse(schedule=ScheduleView.model_validate(row))


@router.get("/{workflow_id}/schedules", response_model=ScheduleListResponse)
def list_schedules(
    project_id: str,
    workflow_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleListResponse:
    """工作流的调度列表（created_at 倒序）。"""
    user_id, org_id = actor_ids(user)
    try:
        rows = SCHED.list_schedules(db, project_id, workflow_id, user_id=user_id, org_id=org_id)
    except SCHED.ScheduleError as exc:
        raise _http_schedule_error(exc) from exc
    return ScheduleListResponse(
        items=[ScheduleView.model_validate(r) for r in rows], total=len(rows)
    )


@router.put("/{workflow_id}/schedules/{schedule_id}", response_model=ScheduleMutationResponse)
def update_schedule(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    req: ScheduleUpdateRequest,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleMutationResponse:
    """编辑调度（expr/kind/tz 变更 → next_run_at 按新语义重算）。"""
    row = _require_schedule(
        db, project_id, workflow_id, schedule_id, user, for_write=True
    )
    try:
        row = SCHED.update_schedule(
            db, row,
            kind=req.kind, expr=req.expr, timezone_name=req.timezone,
            misfire=req.misfire, inputs=req.inputs,
        )
    except SCHED.ScheduleError as exc:
        raise _http_schedule_error(exc) from exc
    return ScheduleMutationResponse(schedule=ScheduleView.model_validate(row))


@router.delete("/{workflow_id}/schedules/{schedule_id}", response_model=ScheduleActionResponse)
def delete_schedule(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleActionResponse:
    row = _require_schedule(
        db, project_id, workflow_id, schedule_id, user, for_write=True
    )
    SCHED.delete_schedule(db, row)
    return ScheduleActionResponse(ok=True, id=schedule_id)


@router.post("/{workflow_id}/schedules/{schedule_id}/pause", response_model=ScheduleMutationResponse)
def pause_schedule(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleMutationResponse:
    """暂停：enabled=False，tick 不再认领（next_run_at 冻结）。"""
    row = _require_schedule(
        db, project_id, workflow_id, schedule_id, user, for_write=True
    )
    row = SCHED.pause_schedule(db, row)
    return ScheduleMutationResponse(schedule=ScheduleView.model_validate(row))


@router.post("/{workflow_id}/schedules/{schedule_id}/resume", response_model=ScheduleMutationResponse)
def resume_schedule(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleMutationResponse:
    """恢复：enabled=True 且 next_run_at 从现在重算（暂停期不补跑）。"""
    row = _require_schedule(
        db, project_id, workflow_id, schedule_id, user, for_write=True
    )
    row = SCHED.resume_schedule(db, row)
    return ScheduleMutationResponse(schedule=ScheduleView.model_validate(row))


@router.post("/{workflow_id}/schedules/{schedule_id}/run-now", response_model=ScheduleMutationResponse)
def run_schedule_now(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleMutationResponse:
    """立即运行一次（next_run_at 不动；同步执行与 POST run 同款语义）。"""
    row = _require_schedule(
        db, project_id, workflow_id, schedule_id, user, for_write=True
    )
    result = SCHED.run_now(db, row)
    view = ScheduleView.model_validate(row)
    return ScheduleMutationResponse(
        schedule=view, run_id=result.run_id,
        run_error=None if result.run_id else "run trigger failed (see server logs)",
    )


@router.get("/{workflow_id}/schedules/{schedule_id}/runs", response_model=ScheduleRunListResponse)
def list_schedule_runs(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> ScheduleRunListResponse:
    """调度执行历史台账（ADR-0334 WP3；triggered_at 倒序分页）。"""
    user_id, org_id = actor_ids(user)
    try:
        items, total = SCHED.list_schedule_runs(
            db, project_id, workflow_id, schedule_id,
            user_id=user_id, org_id=org_id, limit=limit, offset=offset,
        )
    except SCHED.ScheduleError as exc:
        raise _http_schedule_error(exc) from exc
    from app.schemas.workflow_schedule_schema import ScheduleRunView

    return ScheduleRunListResponse(
        items=[ScheduleRunView.model_validate(r) for r in items],
        total=total, limit=min(max(limit, 1), 100), offset=max(offset, 0),
    )


class SchedulePreviewItem(BaseModel):
    """单次预演时刻：slot = naive UTC ISO；local = 调度时区本地 ISO（含偏移）。"""

    slot: str
    local: str


class SchedulePreviewResponse(BaseModel):
    """调度日历预览（ADR-0336 WP7）：下次 N 次运行 + 结构化人话字段。

    ``describe`` 由前端按 locale 组装文案（后端不出句子）；cron 五字段
    为排序值集合 + ``*_all`` 全域布尔，interval 为 ``seconds``。
    """

    schedule_id: str
    kind: str
    expr: str
    timezone: str
    count: int
    items: list[SchedulePreviewItem] = Field(default_factory=list)
    describe: dict[str, object] = Field(default_factory=dict)


@router.get("/{workflow_id}/schedules/{schedule_id}/preview", response_model=SchedulePreviewResponse)
def preview_schedule(
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    n: int = 5,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> SchedulePreviewResponse:
    """调度日历预览（ADR-0336 WP7；纯读面，不推进 next_run_at）。

    ``n`` 钳 1..20（``PREVIEW_MAX_N``）；时区感知（逐点
    ``compute_next_run``，与 tick 同一计算面）；表达式/时区非法 422
    （typed ScheduleError 词表）。
    """
    row = _require_schedule(db, project_id, workflow_id, schedule_id, user, for_write=False)
    try:
        preview = SCHED.preview_next(row, n)
    except SCHED.ScheduleError as exc:
        raise _http_schedule_error(exc) from exc
    return SchedulePreviewResponse(
        schedule_id=row.id,
        kind=preview["kind"],
        expr=preview["expr"],
        timezone=preview["timezone"],
        count=preview["count"],
        items=[SchedulePreviewItem(**i) for i in preview["items"]],
        describe=preview["describe"],
    )


@router.get("/{workflow_id}/metrics", response_model=WorkflowRunMetricsResponse)
def get_workflow_run_metrics(
    project_id: str,
    workflow_id: str,
    window_days: int = 30,
    bucket: str | None = None,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> WorkflowRunMetricsResponse:
    """运行指标窗口聚合（run_count/成功率/p50/p95/复用命中率/失败原因）。

    ADR-0334 WP6：``bucket=hour|day`` 时附 ``series[]`` 时间桶序列；
    缺省（None）不请求序列（旧客户端零变化）。
    """
    from app.models.project import Workflow
    from app.services.project_service import ProjectService

    user_id, org_id = actor_ids(user)
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise HTTPException(status_code=404, detail="Project not found")
    workflow = db.execute(
        select(Workflow).where(
            Workflow.id == workflow_id, Workflow.project_id == project_id
        )
    ).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    window = min(max(window_days, 1), 365)
    if not bucket:
        return WF_METRICS.workflow_run_metrics(db, workflow_id=workflow_id, window_days=window)
    try:
        return WF_METRICS.workflow_run_metrics_series(
            db, workflow_id=workflow_id, window_days=window, bucket=bucket
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_BUCKET", "reason": str(exc)},
        ) from exc
