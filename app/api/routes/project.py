"""
Project Workspace, Persistent Workflow, Spatial Data Quality & Lineage API Endpoints
"""
import asyncio
from app.core.async_runner import run_sync
import logging
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, cast
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db, SessionLocal
from app.core.auth import actor_ids, get_current_user, get_current_user_optional, get_owner_token
from app.models.project import Project, Workflow, WorkflowRun
from app.services.map_product_service import MapProductService
from app.services.project_service import ProjectService
from app.services.workflow_engine import WorkflowEngine
from app.services.lineage_service import LineageService
from app.services.spatial_quality_service import SpatialQualityEngine
from app.agent_pi_bridge import get_tool_registry
from app.schemas.project_schema import (
    ProjectCreate, ProjectUpdate, ProjectResponse,
    ProjectSummary, ProjectDatasetSummary, WorkflowSummary,
    WorkflowRunSummary, ArtifactSummary,
    DatasetAttach, ProjectDatasetResponse,
    WorkflowCreate, WorkflowResponse,
    WorkflowRunRequest, WorkflowRunResponse, QualityAuditRequest,
    RunComparisonResponse,
    WorkflowRevisionResponse, WorkflowRevisionSummary,
    RunReplayRequest, RunResumeRequest,
    WorkflowRerunRequest, MapProductVersionCreate, MapProductVersionResponse,
    MapProductVersionSummary, PromoteArtifactsResponse,
    ArtifactPinRequest, ArtifactPinResponse, ArtifactCloneResponse,
    DataGcExecuteRequest,
    WorkspaceSnapshotSummary, WorkspaceSnapshotListResponse,
    WorkspaceSnapshotSaveResponse, WorkspaceSnapshotDeleteResponse,
    DatasetDetachResponse, MapProductDiffResponse, MapProductOpenResponse,
    MapProductRestoreRequest, MapProductRestoreResponse, MapProductForkRequest,
    MapProductMergeRequest, MapProductRerunResponse, QualityAuditResponse,
    RepairResponse, ArtifactLineageResponse, DataUsageResponse,
    DataGcPlanResponse, DataGcExecuteResponse, CartoMemoryListResponse,
    CartoFactActionResponse, WorkspaceSnapshotInspectResponse,
    WorkspaceSnapshotRestoreRequest, WorkspaceSnapshotRestoreResponse,
    WorkspaceSnapshotCloneRequest, WorkspaceSnapshotCloneResponse,
    WorkspaceSnapshotSaveRequest, WorkspaceDescribeResponse,
)
from app.schemas.pagination import Page, clamp_pagination

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["Project Workspace"])


async def _run_workflow_engine(engine_method, **kwargs) -> WorkflowRun:
    """把 WorkflowEngine 协程整体 offload 到 worker 线程执行（#386）。

    引擎每步都做同步 SQLAlchemy I/O（db.execute / flush / commit），直接 await
    在 async 路由上会阻塞整个事件循环 —— 卡住所有并发 SSE 流。WorkflowEngine
    方法是 async def（内部 await 工具 dispatch），因此在 worker 线程里用
    run_sync 在 worker 线程持久 loop 上执行。

    并发安全：sync Session 非线程安全，绝不跨线程共享 —— 在 worker 线程内
    新建 Session、同一线程内使用并关闭。
    """
    from app.services.workflow_session_scope import (
        create_workflow_session, continuation_session, require_legacy_rerun_owner,
    )
    continuing = engine_method in (WorkflowEngine.resume_run, WorkflowEngine.rerun_from_step)
    legacy_rerun = False
    if continuing:
        def _preflight() -> Optional[str]:
            nonlocal legacy_rerun
            with SessionLocal() as db:
                prior = db.get(WorkflowRun, kwargs.get("prior_run_id"))
                if prior is not None and not prior.session_id:
                    require_legacy_rerun_owner(db, prior, project_id=kwargs.get("expected_project_id"), user_id=kwargs.get("user_id"))
                if engine_method is WorkflowEngine.resume_run and prior is not None and prior.status not in ("failed", "cancelled"):
                    raise ValueError(f"cannot resume run {prior.id} with status '{prior.status}'")
                if (prior is not None and not prior.session_id and engine_method is WorkflowEngine.resume_run
                        and kwargs.get("allow_rerun") is True):
                    legacy_rerun = True
                    return None
                return continuation_session(db, prior, user_id=kwargs.get("user_id"))

        kwargs["session_id"] = await asyncio.to_thread(_preflight)
    if not continuing or legacy_rerun:
        kwargs["session_id"] = await create_workflow_session(kwargs.get("user_id"))

    def _worker() -> WorkflowRun:
        with SessionLocal() as thread_db:
            if legacy_rerun:
                prior = thread_db.get(WorkflowRun, kwargs.get("prior_run_id"))
                require_legacy_rerun_owner(thread_db, prior, project_id=kwargs.get("expected_project_id"), user_id=kwargs.get("user_id"))
                if prior is None:
                    raise HTTPException(status_code=404, detail="Run not found")
                if prior.status not in ("failed", "cancelled") or prior.session_id:
                    raise ValueError("prior run changed while preparing a full rerun")
                # Explicit full rerun uses a fresh owner session. No completed
                # outputs, graph seed, artifacts or result references are reused.
                return run_sync(WorkflowEngine.execute_workflow_run(
                    thread_db, workflow_id=prior.workflow_id, tool_registry=kwargs["tool_registry"],
                    input_bindings=prior.input_bindings, user_id=kwargs.get("user_id"),
                    org_id=kwargs.get("org_id"), expected_project_id=kwargs.get("expected_project_id"),
                    session_id=kwargs["session_id"],
                ))
            if continuing:
                prior = thread_db.get(WorkflowRun, kwargs.get("prior_run_id"))
                kwargs["session_id"] = continuation_session(thread_db, prior, user_id=kwargs.get("user_id"))
            return run_sync(engine_method(thread_db, **kwargs))

    return await asyncio.to_thread(_worker)


async def _get_project_with_auth_offloaded(
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[Project]:
    """#565: offload the pre-engine ownership lookup (sync SQLAlchemy) into a
    worker thread with its own SessionLocal().

    The engine body itself is already offloaded via ``_run_workflow_engine``
    (#386), but its ``get_project_with_auth`` precondition ran on the event
    loop first — a sync pool acquire there can stall the loop up to
    pool_timeout=30s during DB contention (the same failure mode #386/#421/
    #425 eliminated for the engine body). Only the returned row's truthiness
    is consumed by callers, so the worker-closed session leaves no lazy-load
    hazard.
    """
    def _worker() -> Optional[Project]:
        with SessionLocal() as thread_db:
            return ProjectService.get_project_with_auth(
                db=thread_db, project_id=project_id,
                user_id=user_id, org_id=org_id,
            )

    return await asyncio.to_thread(_worker)


async def _get_project_for_write_offloaded(
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[Project]:
    """写路径的属主/editor 校验，同样卸到工作线程（与读校验同因：#565）。"""
    def _worker() -> Optional[Project]:
        with SessionLocal() as thread_db:
            return ProjectService.get_project_for_write(
                db=thread_db, project_id=project_id,
                user_id=user_id, org_id=org_id,
            )

    return await asyncio.to_thread(_worker)


def _engine_conflict(exc: ValueError) -> HTTPException:
    """引擎/服务层 ValueError → 409 前置条件冲突（#1741）。

    404 不再从异常消息文本推断（原 ``404 if "not found" in str(e) else 409``
    —— 文案一改、或他处消息含该子串即错分类）：引用实体（run / workflow /
    map-product version）的存在性由调用方在调用引擎前显式查询判定
    （``_require_run_in_project`` / 各 map-product 路由的 get_version 预查），
    因此到达这里的 ValueError 一律是"实体存在但状态不允许"的冲突 ——
    状态机拒绝、输入漂移、图校验失败、合并维度冲突。
    """
    return HTTPException(status_code=409, detail=str(exc))


async def _require_run_in_project(run_id: str, project_id: str) -> None:
    """引用 run（及其 workflow）的存在性前置校验 —— 数据驱动 404（#1741）。

    与引擎 ``WorkflowEngine._load_and_authorize_run`` + replay/resume/rerun
    的 workflow 查询是同一组不变量，只是提前到路由边界显式判定：run 缺失、
    跨项目 run、workflow 缺失各自 404，其余引擎 ValueError 经
    ``_engine_conflict`` 映射 409。跨项目 run 报 404（不泄露存在性），与
    ``_promote_run_artifacts_sync`` 的 "Run not found in project" 同义。
    引擎内部仍会重新授权（INV-AUTH1），此处不替代任何安全判定。
    """
    def _worker() -> Optional[str]:
        # 会话变量名用 thread_db（非 db）：#565 AST 守卫把 async def 子树内
        # 任何 `db.<orm>` 判为事件循环上的同步 ORM 调用 —— worker 线程内的
        # 局部会话按 _get_project_with_auth_offloaded 的同款命名书写。
        with SessionLocal() as thread_db:
            run = thread_db.execute(
                select(WorkflowRun).where(WorkflowRun.id == run_id)
            ).scalar_one_or_none()
            if run is None:
                return f"WorkflowRun {run_id} not found"
            # Fail-closed（同引擎）：NULL project_id 的 legacy 行不得通配。
            if run.project_id != project_id:
                return f"Run {run_id} not found in project {project_id}"
            workflow = thread_db.execute(
                select(Workflow).where(Workflow.id == run.workflow_id)
            ).scalar_one_or_none()
            if workflow is None:
                return f"Workflow {run.workflow_id} not found"
            return None

    missing = await asyncio.to_thread(_worker)
    if missing:
        raise HTTPException(status_code=404, detail=missing)


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    data: ProjectCreate,
    db: Session = Depends(get_db),
    # 写路径须认证 (data_fabric.py '状态变更须认证' 原则): 匿名不可建
    # ownerless 项目（否则全体可写）。projects:write 由
    # apply_declared_write_scopes 按矩阵挂上（F-SEC-01），viewer 会被 403。
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.create_project(
        db=db,
        name=data.name,
        description=data.description,
        metadata_json=data.metadata_json,
        owner_id=user_id,
        org_id=org_id,
    )
    return project


@router.get("", response_model=Page[ProjectSummary])
def list_projects(
    limit: Optional[int] = Query(None, ge=1, le=200, description="Page size (default 50, max 200)"),
    offset: int = Query(0, ge=0, description="Row offset"),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Paginated list of projects, slim summary payload.

    Backward-compatible: the response wraps items in a Page envelope with
    total/limit/offset/has_more. Clients that only read ``items`` continue
    to work — the page is the only shape returned.
    """
    user_id, org_id = actor_ids(user)
    limit, offset = clamp_pagination(limit, offset)
    rows, total = ProjectService.list_projects(
        db=db, user_id=user_id, org_id=org_id,
        limit=limit, offset=offset,
    )
    items = [ProjectSummary.model_validate(r) for r in rows]
    return Page(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + limit) < total,
    )


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or permission denied")
    return project


@router.put("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    data: ProjectUpdate,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.update_project(db=db, project_id=project_id, data=data, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or permission denied")
    return project


@router.post("/{project_id}/datasets", response_model=ProjectDatasetResponse)
def attach_dataset(
    project_id: str,
    data: DatasetAttach,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    dataset = ProjectService.attach_dataset(db=db, project_id=project_id, attach_data=data, user_id=user_id, org_id=org_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Project not found or permission denied")
    return dataset


@router.delete(
    "/{project_id}/datasets/{dataset_id}",
    response_model=DatasetDetachResponse,
)
def detach_dataset(
    project_id: str,
    dataset_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    success = ProjectService.detach_dataset(db=db, project_id=project_id, dataset_id=dataset_id, user_id=user_id, org_id=org_id)
    if not success:
        raise HTTPException(status_code=404, detail="Dataset or Project not found")
    return DatasetDetachResponse(status="success", message=f"Dataset {dataset_id} detached")


@router.get("/{project_id}/datasets", response_model=Page[ProjectDatasetSummary])
def list_datasets(
    project_id: str,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    limit, offset = clamp_pagination(limit, offset)
    rows, total = ProjectService.list_project_datasets(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
        limit=limit, offset=offset,
    )
    items = [ProjectDatasetSummary.model_validate(r) for r in rows]
    return Page(items=items, total=total, limit=limit, offset=offset,
                has_more=(offset + limit) < total)


@router.get("/{project_id}/artifacts", response_model=Page[ArtifactSummary])
def list_artifacts(
    project_id: str,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    limit, offset = clamp_pagination(limit, offset)
    rows, total = ProjectService.list_project_artifacts(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
        limit=limit, offset=offset,
    )
    items = [ArtifactSummary.model_validate(r) for r in rows]
    return Page(items=items, total=total, limit=limit, offset=offset,
                has_more=(offset + limit) < total)


@router.post("/{project_id}/workflows", response_model=WorkflowResponse)
def save_workflow(
    project_id: str,
    data: WorkflowCreate,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    try:
        WorkflowEngine.validate_dag(data.graph_spec.steps)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    workflow = ProjectService.save_workflow(db=db, project_id=project_id, workflow_data=data, user_id=user_id, org_id=org_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Project not found")
    return workflow


@router.get("/{project_id}/workflows", response_model=Page[WorkflowSummary])
def list_workflows(
    project_id: str,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    limit, offset = clamp_pagination(limit, offset)
    rows, total = ProjectService.list_project_workflows(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
        limit=limit, offset=offset,
    )
    items = [
        WorkflowSummary(
            id=r.id,
            project_id=r.project_id,
            name=r.name,
            description=r.description,
            version=r.version,
            step_count=len((r.graph_spec or {}).get("steps", [])) if r.graph_spec else 0,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
        for r in rows
    ]
    return Page(items=items, total=total, limit=limit, offset=offset,
                has_more=(offset + limit) < total)


@router.post("/{project_id}/workflows/{workflow_id}/run", response_model=WorkflowRunResponse)
async def run_workflow(
    project_id: str,
    workflow_id: str,
    req: WorkflowRunRequest,
    # SEC-F1: workflow execution dispatches registered tools synchronously —
    # not an anonymous surface (resource exhaustion + tool-echo).
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Use the shared, fully-initialized registry rather than a fresh empty one
    # (a fresh ToolRegistry() registers no tools, so dispatch would always 404).
    tool_registry = get_tool_registry()
    from app.services.workflow_revision_queries import workflow_belongs_to_project
    if not await asyncio.to_thread(workflow_belongs_to_project, project_id, workflow_id):
        raise HTTPException(status_code=404, detail="Workflow not found")

    # ADR-0331 治理：模板行（created_from_session 哨兵）不得经 POST run
    # 直接执行——必须先经 instantiate 获得实例化草稿（评审残余统一收口）。
    # to_thread + 独立会话（#565：async 子树内不做同步 ORM）。
    def _template_row_worker() -> bool:
        from sqlalchemy import select as _select
        from app.core.database import SessionLocal
        from app.models.project import Workflow as _Workflow
        from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL

        with SessionLocal() as thread_db:
            row = thread_db.execute(
                _select(_Workflow).where(
                    _Workflow.id == workflow_id,
                    _Workflow.project_id == project_id,
                )
            ).scalar_one_or_none()
            return row is not None and (row.created_from_session or "") == WORKFLOW_TEMPLATE_SENTINEL

    if await asyncio.to_thread(_template_row_worker):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "template_requires_instantiation",
                "message": "template rows cannot run directly; instantiate a draft first",
                "instantiate_endpoint": (
                    f"/api/v1/projects/{project_id}"
                    f"/workflow-templates/{workflow_id}/instantiate"
                ),
            },
        )

    try:
        run = await _run_workflow_engine(
            WorkflowEngine.execute_workflow_run,
            workflow_id=workflow_id,
            tool_registry=tool_registry,
            input_bindings=req.input_bindings,
            start_from_step=req.start_from_step,
            user_id=user_id,
            org_id=org_id,
            expected_project_id=project_id,
        )
        return run
    except ValueError as e:
        raise _engine_conflict(e) from e
    except Exception as e:
        logger.exception("Workflow execution failed: %s", e)
        raise HTTPException(status_code=500, detail="Workflow execution failed")


@router.get("/{project_id}/runs", response_model=Page[WorkflowRunSummary])
def list_runs(
    project_id: str,
    workflow_id: Optional[str] = None,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    # ADR-0331 对比 peer 扩展：q 搜索（run id 前缀 / workflow 名）+ 状态过滤。
    q: Optional[str] = Query(None, max_length=100),
    status: Optional[str] = Query(
        None, pattern="^(pending|running|completed|failed|cancelled)$"
    ),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    limit, offset = clamp_pagination(limit, offset)
    rows, total = ProjectService.list_workflow_runs(
        db=db, project_id=project_id, workflow_id=workflow_id,
        user_id=user_id, org_id=org_id,
        limit=limit, offset=offset, q=q, status=status,
    )
    items = [WorkflowRunSummary.model_validate(r) for r in rows]
    return Page(items=items, total=total, limit=limit, offset=offset,
                has_more=(offset + limit) < total)


@router.post("/{project_id}/runs/compare", response_model=RunComparisonResponse)
def compare_runs(
    project_id: str,
    run_a_id: str,
    run_b_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # Targeted 2-row lookup instead of full scan + Python next() (DATA-12).
    from sqlalchemy import select as _sel
    from app.models.project import WorkflowRun as _WR
    stmt = _sel(_WR).where(
        _WR.project_id == project_id,
        _WR.id.in_([run_a_id, run_b_id]),
    )
    runs = list(db.execute(stmt).scalars().all())
    by_id = {r.id: r for r in runs}
    run_a = by_id.get(run_a_id)
    run_b = by_id.get(run_b_id)
    if not run_a or not run_b:
        raise HTTPException(status_code=404, detail="One or both WorkflowRuns not found")

    res = WorkflowEngine.compare_runs(db=db, run_a=run_a, run_b=run_b)
    return res


@router.get(
    "/{project_id}/workflows/{workflow_id}/revisions",
    response_model=Page[WorkflowRevisionSummary],
)
def list_workflow_revisions(
    project_id: str,
    workflow_id: str,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """List immutable workflow revisions (tenant-scoped)."""
    user_id, org_id = actor_ids(user)
    limit, offset = clamp_pagination(limit, offset)
    revisions = ProjectService.page_workflow_revisions(
        db=db, project_id=project_id, workflow_id=workflow_id, user_id=user_id, org_id=org_id,
        limit=limit, offset=offset,
    )
    if revisions is None:
        raise HTTPException(status_code=404, detail="Project not found")
    page, total = revisions
    items = [WorkflowRevisionSummary.model_validate(r) for r in page]
    return Page(items=items, total=total, limit=limit, offset=offset,
                has_more=(offset + limit) < total)


@router.get(
    "/{project_id}/workflows/{workflow_id}/revisions/{revision_id}",
    response_model=WorkflowRevisionResponse,
)
def get_workflow_revision(
    project_id: str,
    workflow_id: str,
    revision_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    revision = ProjectService.get_workflow_revision(
        db=db, project_id=project_id, workflow_id=workflow_id, revision_id=revision_id,
        user_id=user_id, org_id=org_id,
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Revision not found")
    return revision


@router.get("/{project_id}/runs/{run_id}", response_model=WorkflowRunResponse)
def get_run_detail(
    project_id: str,
    run_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Run detail incl. the reproducibility manifest + fingerprint."""
    user_id, org_id = actor_ids(user)
    run = ProjectService.get_workflow_run(
        db=db, project_id=project_id, run_id=run_id, user_id=user_id, org_id=org_id
    )
    if not run:
        raise HTTPException(status_code=404, detail="Run not found or permission denied")
    return run


@router.post("/{project_id}/runs/{run_id}/replay", response_model=WorkflowRunResponse)
async def replay_run(
    project_id: str,
    run_id: str,
    req: RunReplayRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Re-execute a prior run. ``exact`` (default) reuses the frozen graph +
    inputs; ``latest`` runs the current revision with the prior inputs.

    Re-authorizes project ownership (INV-AUTH1): replay cannot bypass access.
    """
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # #1741：run/workflow 存在性前置校验（数据驱动 404），取代原先按异常
    # 消息子串猜 404/409 的分类。
    await _require_run_in_project(run_id, project_id)
    tool_registry = get_tool_registry()
    try:
        return await _run_workflow_engine(
            WorkflowEngine.replay_run,
            prior_run_id=run_id,
            tool_registry=tool_registry,
            mode=req.mode,
            user_id=user_id,
            org_id=org_id,
            expected_project_id=project_id,
        )
    except ValueError as e:
        raise _engine_conflict(e)


@router.post("/{project_id}/runs/{run_id}/resume", response_model=WorkflowRunResponse)
async def resume_run(
    project_id: str,
    run_id: str,
    req: RunResumeRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Continue a failed/partial prior run from where it stopped.

    Re-authorizes project ownership (INV-AUTH1). Rejects (409) when resume
    preconditions fail unless ``allow_rerun=True``.
    """
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # #1741：run/workflow 存在性前置校验（数据驱动 404）。
    await _require_run_in_project(run_id, project_id)
    tool_registry = get_tool_registry()
    try:
        return await _run_workflow_engine(
            WorkflowEngine.resume_run,
            prior_run_id=run_id,
            tool_registry=tool_registry,
            user_id=user_id,
            org_id=org_id,
            expected_project_id=project_id,
            allow_rerun=req.allow_rerun,
        )
    except ValueError as e:
        raise _engine_conflict(e)


@router.post("/{project_id}/runs/{run_id}/rerun", response_model=WorkflowRunResponse)
async def rerun_from_step(
    project_id: str,
    run_id: str,
    req: WorkflowRerunRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Incremental re-run (ADR-0092 A5): re-execute ``from_step`` + descendants.

    Upstream completed steps keep their results (fingerprint-checked); the
    invalidated tail re-resolves capability → algorithm → tool through the
    registries. Omitting ``from_step`` performs a full re-run with fresh
    resolution.
    """
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # #1741：run/workflow 存在性前置校验（数据驱动 404）。两个分支
    # （from_step 增量 / 无锚点完整重放）引用同一个 prior run。
    await _require_run_in_project(run_id, project_id)
    tool_registry = get_tool_registry()
    try:
        if req.from_step:
            return await _run_workflow_engine(
                WorkflowEngine.rerun_from_step,
                prior_run_id=run_id,
                tool_registry=tool_registry,
                from_step=req.from_step,
                input_bindings=req.input_bindings,
                user_id=user_id,
                org_id=org_id,
                expected_project_id=project_id,
            )
        if not req.from_step and req.input_bindings:
            # Fail loudly instead of silently ignoring bindings (replay_run
            # executes with the prior run's frozen inputs — dropping the
            # caller's overrides here would be a silent no-op).
            raise HTTPException(
                status_code=422,
                detail="input_bindings requires from_step; for a full rerun with new bindings use the workflow run endpoint",
            )
        prior = await _run_workflow_engine(
            WorkflowEngine.replay_run,
            prior_run_id=run_id,
            tool_registry=tool_registry,
            mode="latest",
            user_id=user_id,
            org_id=org_id,
            expected_project_id=project_id,
        )
        return prior
    except ValueError as e:
        raise _engine_conflict(e)


def _promote_run_artifacts_sync(
    project_id: str,
    run_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
) -> Dict[str, Any]:
    """Worker-thread body for the promote-artifacts endpoint.

    Module-level (NOT nested in the async route): the #565 AST guard forbids
    any ``db.*`` call inside an async def body, including nested sync helpers.
    """
    with SessionLocal() as db:
        project = ProjectService.get_project_for_write(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
        if not project:
            return {"__http_error__": (404, "Project not found")}
        run = db.execute(
            select(WorkflowRun).where(WorkflowRun.id == run_id)
        ).scalar_one_or_none()
        # Fail-closed (same invariant as _load_and_authorize_run): a NULL
        # project_id on a legacy row must NOT match every project.
        if run is None or run.project_id != project_id:
            return {"__http_error__": (404, "Run not found in project")}
        from app.services.project_artifact_promotion import promote_run_artifacts

        report = run_sync(
            promote_run_artifacts(db, run, session_id=None, project_id=project_id)
        )
        return {"report": report}


@router.post("/{project_id}/runs/{run_id}/promote-artifacts", response_model=PromoteArtifactsResponse)
async def promote_run_artifacts_endpoint(
    project_id: str,
    run_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Confirm/refresh the durable promotion state of a run's artifacts.

    NOTE (ADR-0092 A3): content materialization normally happens automatically
    when the run completes inside a live session (the engine path carries the
    session context). This REST path has NO session context, so artifacts not
    yet materialized are reported as ``no_session_context`` — the session
    payload may still be alive, only this caller cannot probe it. Sync DB/file
    IO is offloaded to a worker thread (same convention as _run_workflow_engine).
    """
    user_id, org_id = actor_ids(user)
    result = await asyncio.to_thread(
        _promote_run_artifacts_sync, project_id, run_id, user_id, org_id
    )
    if "__http_error__" in result:
        code, detail = result["__http_error__"]
        raise HTTPException(status_code=code, detail=detail)
    report: List[Dict[str, Any]] = result["report"]
    materialized = sum(1 for r in report if r.get("status") == "promoted")
    return PromoteArtifactsResponse(
        status="ok",
        run_id=run_id,
        materialized=materialized,
        artifacts=report,
        note=(
            "no_session_context = 此调用无会话上下文，无法探测会话载荷；"
            "内容物化发生在 run 完成时的会话内自动提升路径"
        ),
    )


async def _verify_session_access(
    session_id: str,
    user: Dict[str, Any],
    owner_token: Optional[str],
) -> None:
    """Session ownership guard; reuse the main pool or the sync bridge engine."""
    from app.core.async_runner import current_loop_async_session
    from app.services.auth_history_bridge import verify_session_owner

    user_id = user.get("user_id") if isinstance(user, dict) else None
    async with current_loop_async_session() as adb:
        await verify_session_owner(
            adb, session_id, user_id=user_id, owner_token=owner_token
        )


@router.get("/{project_id}/map-products", response_model=Page[MapProductVersionSummary])
def list_map_products(
    project_id: str,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Map Product version ledger (ADR-0092 A6) — newest first, slim rows
    (compute_plan/diff/inputs live on the version detail endpoint)."""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    limit, offset = clamp_pagination(limit, offset)
    rows, total = MapProductService.list_versions_paginated(
        db, project_id, limit=limit, offset=offset
    )
    return Page(
        items=rows,
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + limit < total,
    )


@router.get("/{project_id}/map-products/{version_no}", response_model=MapProductVersionResponse)
def get_map_product_version(
    project_id: str,
    version_no: int,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    row = MapProductService.get_version(db, project_id, version_no)
    if row is None:
        raise HTTPException(status_code=404, detail="Map product version not found")
    return row


@router.get(
    "/{project_id}/map-products/{from_version_no}/diff/{to_version_no}",
    response_model=MapProductDiffResponse,
)
def diff_map_product_versions(
    project_id: str,
    from_version_no: int,
    to_version_no: int,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Pairwise five-dimension diff between ANY two stored product versions
    (version-workspace UI): the 5 booleans + ``analysis_recomputation_expected``
    plus bounded drill-down details (dataset fingerprints before/after,
    changed algorithm/parameter steps, mapspec fingerprints, artifact
    membership changes). Style-only change ⇒ recomputation False."""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        return MapProductService.diff_versions_pairwise(
            db, project_id, from_version_no, to_version_no
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{project_id}/map-products", response_model=MapProductVersionResponse, status_code=201)
def record_map_product_version(
    project_id: str,
    req: MapProductVersionCreate,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Record one Map Product version (diff vs previous computed when omitted)."""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # #1741：绑定的 run 存在性显式校验（数据驱动 404）——服务层 record_version
    # 对「本项目内找不到该 run」的 ValueError 不再靠消息子串决定状态码。
    if req.workflow_run_id:
        bound_run = db.execute(
            select(WorkflowRun).where(
                WorkflowRun.id == req.workflow_run_id,
                WorkflowRun.project_id == project_id,
            )
        ).scalar_one_or_none()
        if bound_run is None:
            raise HTTPException(
                status_code=404,
                detail=f"WorkflowRun {req.workflow_run_id} not found in project {project_id}",
            )
    try:
        # ADR-0236：携带会话时服务端抓取 MapSpec 快照（restore/open 的
        # 授权依据）与操作者；指纹/差分仍然是服务端计算，客户端不可伪造。
        # SEC-08：会话所有权校验先行 —— 跨租户 session_id 一律 404
        # （review C1：无守卫的 session_id 是跨租户读写原语）。
        snapshot = None
        if req.session_id:
            run_sync(_verify_session_access(req.session_id, user, owner_token))
            try:
                from app.services.mapspec_store import mapspec_store

                snapshot = run_sync(mapspec_store.get_mapspec(req.session_id))
            except Exception:  # noqa: BLE001 — 快照 best-effort
                snapshot = None
        return MapProductService.record_version(
            db,
            project_id,
            workflow_run_id=req.workflow_run_id,
            mapspec_fingerprint=req.mapspec_fingerprint,
            mapspec_revision=req.mapspec_revision,
            recipe_id=req.recipe_id,
            artifact_ids=req.artifact_ids,
            input_dataset_fingerprints=req.input_dataset_fingerprints,
            mapspec_snapshot=snapshot,
            label=req.label,
            actor=str(user.get("user_id") or "user") if isinstance(user, dict) else "user",
            lineage_kind="linear",
        )
    except ValueError as e:
        # #1741：run 404 已在上方显式判定；余下 ValueError 是账本前置冲突。
        raise _engine_conflict(e)


@router.get("/{project_id}/map-products/{version_no}/open", response_model=MapProductOpenResponse)
def open_map_product_version(
    project_id: str,
    version_no: int,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Read-only inspection of a historical version (ADR-0236 open).

    Never touches current session state. Reports what the version carries
    (snapshot, provenance) and which restore modes are honestly available —
    capability gaps degrade inside ``restore_modes``, open itself always
    succeeds for an existing version.
    """
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        return MapProductService.open_version(db, project_id, version_no)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post(
    "/{project_id}/map-products/{version_no}/restore",
    response_model=MapProductRestoreResponse,
)
async def restore_map_product_version(
    project_id: str,
    version_no: int,
    req: MapProductRestoreRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Restore a version into a live session (ADR-0236).

    ``style_only`` applies the version snapshot's presentation state through
    the MapSpec lifecycle engine (lock + validation + transaction); the
    five-dimension diff of the recorded restore row is the machine-readable
    proof that no analysis recomputation happened. ``full`` requires a bound
    workflow run and delegates to the rerun path (fresh artifacts, honest
    input-drift disclosure) — never a silent in-place resurrection.
    """
    user_id, org_id = actor_ids(user)
    # 写校验和版本读取都在工作线程里用新的 Session。请求级 Session 不跨线程。
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if req.mode == "style_only":
        # SEC-08：会话所有权校验（review C1）—— restore 是对活会话的
        # MapSpec 突变，绝不允许指向他人会话。
        await _verify_session_access(req.session_id, user, owner_token)
        try:
            return await MapProductService.restore_style_to_session(
                None, project_id, version_no,
                session_id=req.session_id,
                actor=str(user.get("user_id") or "user"),
            )
        except ValueError as e:
            raise _engine_conflict(e)

    def _load_full_version():
        with SessionLocal() as owned:
            loaded = MapProductService.get_version(owned, project_id, version_no)
            if loaded is None:
                return None
            return SimpleNamespace(
                workflow_run_id=loaded.workflow_run_id,
            )

    row = await asyncio.to_thread(_load_full_version)
    if row is None:
        raise HTTPException(status_code=404, detail="Map product version not found")
    if not row.workflow_run_id:
        raise HTTPException(
            status_code=409,
            detail=(
                "full restore unavailable: no workflow run bound to this "
                "version (record versions from runs, or use style_only)"
            ),
        )
    tool_registry = get_tool_registry()
    try:
        run = await _run_workflow_engine(
            WorkflowEngine.replay_run,
            prior_run_id=row.workflow_run_id,
            tool_registry=tool_registry,
            mode="exact",
            user_id=user_id,
            org_id=org_id,
            expected_project_id=project_id,
        )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.exception("Full restore rerun failed")
        raise HTTPException(status_code=409, detail="Full restore rerun failed") from e
    # review M-A2：引擎已对完成的 run 幂等自动记录 —— 这里只在其缺席时
    # 补一条谱系行（同 run+指纹去重），绝不双记。
    # #1215：record/maybe_auto_record_version 同步 DB 写经 to_thread。
    if str(run.status) != "completed":
        raise HTTPException(status_code=409, detail="Workflow replay did not complete; no restored version recorded")

    def _record_full():
        with SessionLocal() as owned:
            fresh = owned.get(WorkflowRun, run.id)
            created = None
            if fresh is not None:
                created = MapProductService.maybe_auto_record_version(
                    owned, fresh, label=f"restore-full from V{version_no}")
            if created is not None:
                created.lineage_kind = "restore"
                created.parent_version_no = version_no
                owned.commit()
                owned.refresh(created)
            else:
                created = MapProductService.record_version(
                    owned, project_id,
                    workflow_run_id=cast("str", run.id),
                    label=f"restore-full from V{version_no}",
                    actor=str(user.get("user_id") or "user"),
                    parent_version_no=version_no,
                    lineage_kind="restore",
                )
            return created.version_no

    restored_version_no = await asyncio.to_thread(_record_full)
    return {"restored_version_no": restored_version_no, "source_version_no": version_no,
            "mode": "full", "run_id": run.id}


@router.post("/{project_id}/map-products/{version_no}/fork", response_model=MapProductVersionResponse, status_code=201)
def fork_map_product_version(
    project_id: str,
    version_no: int,
    req: Optional[MapProductForkRequest] = None,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Fork a new version lineage from a historical version (ADR-0236).

    The fork row copies the source provenance (inputs/plan/outputs/snapshot)
    and records the lineage edge; it is evidence of a branch point, not a
    Git-style mutable pointer.
    """
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        return MapProductService.fork_version(
            db, project_id, version_no,
            label=(req.label if req else None),
            actor=str(user.get("user_id") or "user"),
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{project_id}/map-products/merge", response_model=MapProductVersionResponse, status_code=201)
def merge_map_product_versions(
    project_id: str,
    req: MapProductMergeRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Constrained dimension merge (ADR-0236): combine a style-only change
    with an analysis-only change. Both sides moving the same dimension is a
    structural conflict and is refused honestly — no silent pick-a-winner."""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # #1741：两侧版本存在性显式校验（数据驱动 404，缺失侧带版本号）——
    # 服务层 diff/merge 的 "map product version not found" 不再靠消息子串
    # 决定状态码；余下 ValueError 是结构性维度冲突（409）。
    for _side_no in (req.from_version_no, req.to_version_no):
        if MapProductService.get_version(db, project_id, _side_no) is None:
            raise HTTPException(
                status_code=404, detail=f"map product version not found: {_side_no}")
    try:
        return MapProductService.merge_dimensions(
            db, project_id, req.from_version_no, req.to_version_no,
            label=req.label,
            actor=str(user.get("user_id") or "user"),
        )
    except ValueError as e:
        raise _engine_conflict(e)


@router.post("/{project_id}/map-products/{version_no}/rerun", response_model=MapProductRerunResponse)
async def rerun_map_product_version(
    project_id: str,
    version_no: int,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Rerun the analysis a version represents (ADR-0236): bind version →
    run → first changed step (five-dimension diff drill-down) → incremental
    rerun. Style-only versions are refused — the machine contract says no
    recomputation is needed (use restore style_only instead)."""
    user_id, org_id = actor_ids(user)
    # #1215 / P2：async handler 的同步 DB 调用经 to_thread；worker 线程内自建
    # SessionLocal（sync Session 绝不跨线程共享，见本文件 63-64 行）。
    def _load_project():
        with SessionLocal() as owned:
            return ProjectService.get_project_for_write(
                db=owned, project_id=project_id,
                user_id=user_id, org_id=org_id)

    project = await asyncio.to_thread(_load_project)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    def _load_row():
        with SessionLocal() as owned:
            loaded = MapProductService.get_version(owned, project_id, version_no)
            if loaded is None:
                return None
            # 只投影标量：owned 会话关闭后不再消费 ORM 实例属性。
            return SimpleNamespace(
                workflow_run_id=loaded.workflow_run_id,
                version_no=loaded.version_no,
            )

    row = await asyncio.to_thread(_load_row)
    if row is None:
        raise HTTPException(status_code=404, detail="Map product version not found")
    if not row.workflow_run_id:
        raise HTTPException(status_code=409, detail="version has no bound workflow run")
    if row.version_no > 1:
        def _diff_pairwise():
            with SessionLocal() as owned:
                return MapProductService.diff_versions_pairwise(
                    owned, project_id, row.version_no - 1, row.version_no)

        diff = await asyncio.to_thread(_diff_pairwise)
        if not diff.get("analysis_recomputation_expected"):
            raise HTTPException(
                status_code=409,
                detail=(
                    "style-only version: the five-dimension diff proves no "
                    "analysis recomputation is expected (use restore "
                    "style_only for presentation state)"
                ),
            )
        details = diff.get("details") or {}
        changed_steps = [
            st["step_id"] for st in (
                (details.get("algorithm_steps") or [])
                + (details.get("parameter_steps") or [])
            ) if st.get("step_id")
        ]
        from_step = changed_steps[0] if changed_steps else None
    else:
        from_step = None
    tool_registry = get_tool_registry()
    try:
        if from_step:
            run = await _run_workflow_engine(
                WorkflowEngine.rerun_from_step,
                prior_run_id=row.workflow_run_id,
                tool_registry=tool_registry,
                from_step=from_step,
                user_id=user_id,
                org_id=org_id,
                expected_project_id=project_id,
            )
        else:
            # review M-A3：无 changed-step 锚点（V1 / 空 diff 明细）→ 完整
            # 重放（与既有 run-rerun 路由同语义），不再抛 from_step None。
            run = await _run_workflow_engine(
                WorkflowEngine.replay_run,
                prior_run_id=row.workflow_run_id,
                tool_registry=tool_registry,
                mode="latest",
                user_id=user_id,
                org_id=org_id,
                expected_project_id=project_id,
            )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.exception("Map product rerun failed")
        raise HTTPException(status_code=409, detail="Workflow rerun failed") from e
    # review M-C3 / P2：run 是引擎线程内已关闭 Session 的 detached 实例 ——
    # 状态与记账都在 owned 会话内按 run.id 重取（同 restore 的 _record_full）。
    def _run_completed() -> bool:
        with SessionLocal() as owned:
            fresh = owned.get(WorkflowRun, run.id)
            return fresh is not None and str(fresh.status) == "completed"

    if not await asyncio.to_thread(_run_completed):
        raise HTTPException(status_code=409, detail="Workflow replay did not complete; no new version recorded")

    def _record_rerun():
        with SessionLocal() as owned:
            fresh = owned.get(WorkflowRun, run.id)
            if fresh is None:
                return None
            created = MapProductService.maybe_auto_record_version(
                owned, fresh, label=f"rerun of V{version_no}")
            if created is None:
                created = MapProductService.record_version(
                    owned, project_id, workflow_run_id=cast("str", run.id),
                    label=f"rerun of V{version_no}",
                    actor=str(user.get("user_id") or "user"),
                    parent_version_no=version_no, lineage_kind="rerun")
            return SimpleNamespace(version_no=created.version_no)

    new_row = await asyncio.to_thread(_record_rerun)
    if new_row is None:
        raise HTTPException(status_code=409, detail="Workflow replay did not complete; no new version recorded")
    return {"run_id": run.id, "recorded_version_no": new_row.version_no,
            "from_step": from_step, "source_version_no": version_no}


@router.post("/{project_id}/quality-audit", response_model=QualityAuditResponse)
def audit_spatial_quality(
    project_id: str,
    payload: QualityAuditRequest,
    crs: str = "EPSG:4326",
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    report = SpatialQualityEngine.audit_dataset(geojson_data=payload.geojson, dataset_id=project_id, crs=crs)
    return report.to_dict()


@router.post("/{project_id}/repair", response_model=RepairResponse)
def repair_spatial_dataset(
    project_id: str,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    # review round-1 SEC CRITICAL-1: the caller-supplied session_id flows into
    # execute_repair → session_data_manager.store — an unauthenticated write
    # into ANY session. Write path ⇒ authenticated (same rule as the other
    # session-writing routes in this file); anonymous callers get 401.
    user: Dict[str, Any] = Depends(get_current_user),
    # SEC-08 匿名会话所有权同款凭据：X-Session-Token 请求头（owner_token）。
    owner_token: Optional[str] = Depends(get_owner_token),
):
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(db=db, project_id=project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    geojson_data = payload.get("geojson")
    operations = payload.get("operations") or ["make_valid", "remove_empty"]
    if not geojson_data:
        raise HTTPException(status_code=400, detail="Missing 'geojson' in payload")

    # Wave-4 (audit 08 §6.2.2): the repaired FC is registered as a NEW session
    # ref (never an overwrite of the source payload) and bounded digest-only
    # repair evidence is built for the project lineage edge. Tool-context is
    # unavailable in this route → session registration only happens when the
    # caller explicitly supplies session_id/source_ref (register_artifact with
    # honest inputs; absent session → skipped honestly, not fabricated).
    from app.services.data_quality.repair_execution import (
        execute_repair,
        persist_repair_lineage,
    )

    session_id = str(payload.get("session_id") or "")[:80] or None
    source_ref = str(payload.get("source_ref") or "")[:80] or None
    dataset_id = str(payload.get("dataset_id") or "")[:80] or None
    raw_issue_codes = [str(c)[:64] for c in (payload.get("issue_codes") or [])]
    issue_codes = raw_issue_codes[:16]
    issue_codes_truncated = len(raw_issue_codes) > 16

    # review round-1 SEC CRITICAL-1: 会话所有权守卫（SEC-08 同款，本文件
    # record_map_product_version / run 等会话写路径同一纪律）—— 外来
    # session_id 一律 404（不泄露存在性）；缺失/无权都到不了 execute_repair。
    # 本路由是 sync（threadpool，无运行中事件循环）→ run_sync 与上方
    # 既有用法一致。
    if session_id:
        run_sync(_verify_session_access(session_id, user, owner_token))

    execution = run_sync(
        execute_repair(
            geojson=geojson_data,
            operations=operations,
            session_id=session_id,
            source_ref=source_ref,
            issue_codes=issue_codes,
        )
    )

    # WP06 闭环：同一 readiness 再验证（bounded before/after 画像 +
    # preview 锚冲突检测 + 修复产物语义身份证）。复评失败如实披露，
    # 绝不否定已成功的修复产物。
    readiness_recheck: Dict[str, Any]
    try:
        from app.services.dataset_semantics.remediation_receipt import (
            build_remediation_receipt,
        )

        receipt = run_sync(
            build_remediation_receipt(
                original_payload=geojson_data,
                repaired_payload=execution["repaired_geojson"],
                source_ref=source_ref or "",
                repaired_ref=execution["repaired_ref"] or "",
                operations=operations,
                issue_codes=issue_codes,
                plan_id=execution["repair_evidence"].get("plan_id", ""),
                content_digest_before=execution["content_digest_before"],
                content_digest_after=execution["content_digest_after"],
                expected_content_digest=str(
                    payload.get("expected_content_digest") or ""),
                session_id=session_id or "",
                crs=execution["output_crs"] or "",
            )
        )
        readiness_recheck = receipt.to_bounded_dict()
    except Exception as exc:  # noqa: BLE001 — 复评失败不否定修复
        logger.warning("[repair route] readiness recheck failed: %s", exc)
        readiness_recheck = {
            "version": "remediation-receipt.v1",
            "status": "failed",
            "recheck_error": str(exc)[:200],
        }

    # Project-side evidence: repaired output becomes a project artifact whose
    # root lineage edge carries repair_evidence (record_lineage). The route is
    # sync (threadpool) so the DB writes stay off the event loop. Failures are
    # disclosed honestly and never fail the repair itself.
    lineage_status = "skipped"
    lineage_artifact_id = None
    lineage_error = None
    try:
        src_ds_id = src_ds_fp = None
        if dataset_id:
            from app.models.project import ProjectDataset
            from sqlalchemy import select as _select

            row = db.execute(
                _select(ProjectDataset).where(
                    ProjectDataset.id == dataset_id,
                    ProjectDataset.project_id == project.id,
                )
            ).scalar_one_or_none()
            if row is not None:
                src_ds_id = row.id
                src_ds_fp = row.version_fingerprint
            else:
                lineage_status = "dataset_not_found"
        if not dataset_id or src_ds_id is not None:
            lineage_artifact_id = persist_repair_lineage(
                db,
                project.id,
                repair_evidence=execution["repair_evidence"],
                content_fingerprint=execution["content_digest_after"],
                crs=execution["output_crs"],
                storage_ref=execution["repaired_ref"]
                or execution["content_digest_after"],
                source_dataset_id=src_ds_id,
                source_dataset_fingerprint=src_ds_fp,
                readiness_recheck=readiness_recheck,
            )
            lineage_status = "recorded"
    except Exception as exc:  # noqa: BLE001 — 证据落地失败如实披露
        db.rollback()
        logger.warning("[repair route] lineage persistence failed: %s", exc)
        lineage_status = "error"
        lineage_error = "lineage persistence failed"

    # Fetch-on-Demand: trim the repaired geometry out of the inline response.
    from app.tools._utils import trim_features
    return {
        "project_id": project_id,
        "operations_applied": execution["operations_applied"],
        "ops_evidence": execution["ops_evidence"],
        "repair_logs": execution["logs"],
        "logs_count": execution["logs_count"],
        "feature_count": execution["feature_count"],
        "feature_count_before": execution["feature_count_before"],
        "repaired_ref": execution["repaired_ref"],
        "ref_registration_error": execution["ref_registration_error"],
        "repair_evidence": execution["repair_evidence"],
        # lineage 证据的有界投影会丢尾部 issue code —— 显式披露截断，
        # 客户端不能把「只有 16 条」误读成「只有 16 条问题」。
        "issue_codes_truncated": issue_codes_truncated,
        # WP06：修复后再验证回执（resolved 仅在复评通过时成立）。
        "readiness_recheck": readiness_recheck,
        "lineage_status": lineage_status,
        "lineage_artifact_id": lineage_artifact_id,
        "lineage_error": lineage_error,
        "repaired_geojson_preview": trim_features(
            execution["repaired_geojson"], max_features=50
        ),
    }


@router.get("/artifacts/{artifact_id}/lineage", response_model=ArtifactLineageResponse)
def get_artifact_lineage(
    artifact_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    user_id, org_id = actor_ids(user)
    from app.models.project import Artifact
    from sqlalchemy import select
    artifact = db.execute(select(Artifact).where(Artifact.id == artifact_id)).scalar_one_or_none()
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")

    project = ProjectService.get_project_with_auth(db=db, project_id=artifact.project_id, user_id=user_id, org_id=org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Artifact or project not found")

    # DATA-01: pass project.id so the traversal filters cross-tenant neighbors.
    graph = LineageService.get_lineage_graph(db=db, artifact_id=artifact_id, project_id=project.id)
    return graph


# ── Artifact pin / clone（Wave 1 durable artifact store）──────────────────
# pin：置 head 修订的 pinned_at —— 被任何修订引用的 blob 本就绝不参与
# promotion-store GC（引用计数保护）；pin 是用户对"这个内容不许动"的显式
# 表态，独立于引用计数成立。clone：Clone-as-pointer —— 新 Artifact 行指向
# 同一 content_location，内容寻址下零字节复制（绝不经 BlobStore 拷贝）。
# 两者都经 get_project_with_auth 做 tenant/owner 鉴权（与 lineage 路由同款：
# 先按 id 取行拿 project_id，再做项目级 IDOR 校验，失败一律 404 不泄露存在性）。


def _load_artifact_or_404(db: Session, artifact_id: str):
    from app.models.project import Artifact

    artifact = db.execute(
        select(Artifact).where(Artifact.id == artifact_id)
    ).scalar_one_or_none()
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return artifact


@router.post("/artifacts/{artifact_id}/pin", response_model=ArtifactPinResponse)
def pin_artifact_endpoint(
    artifact_id: str,
    data: Optional[ArtifactPinRequest] = None,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Pin the artifact's head revision (exempt from promotion-store GC)."""
    user_id, org_id = actor_ids(user)
    artifact = _load_artifact_or_404(db, artifact_id)
    from app.services.artifact_revisions import pin_artifact

    result = pin_artifact(
        db,
        project_id=artifact.project_id,
        artifact_id=artifact_id,
        pinned=bool(data.pinned) if data is not None else True,
        user_id=user_id,
        org_id=org_id,
    )
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Artifact, project permission, or promotable revision not found",
        )
    return {"status": "ok", **result}


@router.delete("/artifacts/{artifact_id}/pin", response_model=ArtifactPinResponse)
def unpin_artifact_endpoint(
    artifact_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Unpin (clears pinned_at on the head revision)."""
    user_id, org_id = actor_ids(user)
    artifact = _load_artifact_or_404(db, artifact_id)
    from app.services.artifact_revisions import pin_artifact

    result = pin_artifact(
        db,
        project_id=artifact.project_id,
        artifact_id=artifact_id,
        pinned=False,
        user_id=user_id,
        org_id=org_id,
    )
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Artifact, project permission, or promotable revision not found",
        )
    return {"status": "ok", **result}


@router.post("/artifacts/{artifact_id}/clone", response_model=ArtifactCloneResponse)
def clone_artifact_endpoint(
    artifact_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Clone-as-pointer: a NEW artifact row referencing the SAME content
    location (no bytes copied — content-addressed BlobStore dedup makes the
    clone free) plus a revision row reusing the same content_sha256."""
    user_id, org_id = actor_ids(user)
    artifact = _load_artifact_or_404(db, artifact_id)
    from app.services.artifact_revisions import clone_artifact

    clone = clone_artifact(
        db,
        project_id=artifact.project_id,
        artifact_id=artifact_id,
        user_id=user_id,
        org_id=org_id,
    )
    if clone is None:
        raise HTTPException(
            status_code=404,
            detail="Artifact, project permission, or durable content to clone not found",
        )
    clone_meta = clone.metadata_json if isinstance(clone.metadata_json, dict) else {}
    return ArtifactCloneResponse(
        status="ok",
        artifact_id=clone.id,
        source_artifact_id=artifact_id,
        name=clone.name,
        content_location=clone_meta.get("content_location"),
        content_sha256=clone_meta.get("content_payload_sha256"),
    )


# ── Data usage / GC dry-run surface（Wave 12 quota·retention·GC）──────────
# 运维面：真实使用量 + 限额 + 保留候选的只读披露（data-usage），以及
# plan → execute 双端点（dry-run parity 纪律：execute 必须显式 confirm=true，
# 且对计划逐项以新鲜状态 + 同一保护谓词复检 —— 绝不盲执行计划）。
# 鉴权与 pin/clone 同款：get_project_with_auth，失败一律 404 不泄露存在性。
# 结果有界（≤64 items + counts）；服务逻辑全部委托 data_lifecycle.quota。


def _bounded_items(items: List[Any], bound: int = 64) -> List[Any]:
    return list(items)[:bound]


@router.get("/{project_id}/data-usage", response_model=DataUsageResponse)
def get_project_data_usage(
    project_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Per-project durable data usage + limits + upcoming retention candidates."""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    from app.services.artifact_revisions import project_quota_usage
    from app.services.data_lifecycle.quota import (
        ProjectQuotaPolicy,
        RetentionPolicy,
        check_quota,
        plan_retention_cleanup,
    )

    usage = project_quota_usage(db, project_id)
    policy = ProjectQuotaPolicy.from_env()
    retention_policy = RetentionPolicy.from_env()
    decision = check_quota(db, project_id, 0, policy=policy)
    retention_plan = plan_retention_cleanup(
        db, project_id, policy=retention_policy
    )
    return {
        "project_id": project_id,
        "usage": {
            "bytes": int(usage.get("bytes", 0)),
            "artifact_count": int(usage.get("artifact_count", 0)),
            "revision_bytes": int(usage.get("revision_bytes", 0)),
        },
        "limits": {
            "max_bytes": policy.max_bytes,
            "max_artifact_count": policy.max_artifact_count,
            "max_revision_bytes_per_artifact": policy.max_revision_bytes_per_artifact,
        },
        "quota": {
            "allowed": decision.allowed,
            "reason": decision.reason,
        },
        "retention": {
            "policy": retention_policy.model_dump(),
            "upcoming_candidates": int(retention_plan.get(
                "candidate_revision_count", 0)),
            "upcoming_candidate_blobs": int(retention_plan.get(
                "candidate_blob_count", 0)),
        },
    }


@router.post("/{project_id}/data-gc/plan", response_model=DataGcPlanResponse)
def plan_project_data_gc(
    project_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """Dry-run GC plan（只读）：**项目域**保留候选 + 项目过滤后的可删 blob
    投影（仅 sha 前缀 + 字节）。

    review round-1 SEC CRITICAL-2：per-project 端点绝不运行/披露 GLOBAL
    promotion-store GC —— 全局清扫只属于周期 sweep
    （artifact_lifecycle.sweep_aged_artifacts）。这里的「可删 blob」是本项目
    保留候选中已通过单一保护谓词（``_promotion_blob_protection``，含宽限期）
    的物理 blob，即本轮保留清扫实际可释放的 promotion-store 字节。

    review round-2 SEC MAJOR-F3（脱敏投影落在路由层，与计划内部结构解耦）：
    - ``candidate_revisions`` 只披露 {artifact_id, revision_no, age_days,
      byte_size} —— 绝不携带 revision_id / content_sha256 / content_location；
    - ``candidate_blobs`` 只披露 {sha_prefix(12), byte_size} —— 绝不携带
      完整 sha / location；
    - 快照保护面截断（``protection_scan_truncated``）时本轮跳过 blob 删除，
      计划如实带出该标志。
    key/location 字符串一律不出网（sha 前缀 + 字节足够运维决策）。
    """
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    from app.services.data_lifecycle.quota import plan_retention_cleanup, retention_plan_fingerprint

    retention_plan = plan_retention_cleanup(db, project_id)
    scoped_deletable = [
        {
            "sha_prefix": str(b.get("key") or "")[:16],
            "bytes": int(b.get("bytes") or 0),
        }
        for b in (retention_plan.get("candidate_blobs") or [])
    ]
    candidate_revisions = [
        {
            "artifact_id": str(c.get("artifact_id") or ""),
            "revision_no": int(c.get("revision_no") or 0),
            "age_days": int(c.get("age_days") or 0),
            "byte_size": int(c.get("byte_size") or 0),
        }
        for c in (retention_plan.get("candidate_revisions") or [])
    ]
    candidate_blobs = [
        {
            "sha_prefix": str(b.get("key") or "")[:12],
            "byte_size": int(b.get("bytes") or 0),
        }
        for b in (retention_plan.get("candidate_blobs") or [])
    ]
    return {
        "project_id": project_id,
        "scoped_to_project": True,
        "plan_fingerprint": retention_plan_fingerprint(retention_plan),
        "retention": {
            "policy": retention_plan.get("policy"),
            "disabled": bool(retention_plan.get("disabled")),
            "candidate_revision_count": int(retention_plan.get(
                "candidate_revision_count", 0)),
            "candidate_blob_count": int(retention_plan.get(
                "candidate_blob_count", 0)),
            "candidate_blob_bytes": int(retention_plan.get(
                "candidate_blob_bytes", 0)),
            "protected_counts": retention_plan.get("protected_counts") or {},
            "protection_scan_truncated": bool(retention_plan.get(
                "protection_scan_truncated")),
            "candidate_revisions": _bounded_items(candidate_revisions),
            "candidate_blobs": _bounded_items(candidate_blobs),
        },
        "promotion_store_gc": {
            "scoped_to_project": True,
            "grace_hours": (retention_plan.get("policy") or {}).get(
                "grace_hours"),
            "deletable_count": len(scoped_deletable),
            "deletable_bytes": sum(
                int(b["bytes"]) for b in scoped_deletable),
            "deletable": _bounded_items(scoped_deletable),
        },
    }


@router.post("/{project_id}/data-gc/execute", response_model=DataGcExecuteResponse)
def execute_project_data_gc(
    project_id: str,
    data: DataGcExecuteRequest,
    db: Session = Depends(get_db),
    # review round-1 SEC CRITICAL-2(a)：破坏性路径必须认证（匿名不可触发
    # 任何删除）。
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Execute a GC round：必须显式 confirm=true（缺省 400）。

    执行的是**当前新鲜状态**的 plan → execute（复检在同一谓词下进行，
    绝不盲执行调用方缓存的计划）；范围 = **本项目**保留清理 + 孤儿修订行
    清理（quota.py 的项目过滤 plan/execute pair）。GLOBAL promotion-store
    GC 不在这里跑（review round-1 SEC CRITICAL-2：项目路由触发全局清扫
    会放大爆炸半径并删除其他项目的无主 blob）—— 它只属于周期 sweep
    （``artifact_lifecycle.sweep_aged_artifacts``）。结果有界（≤64 items +
    counts）。
    """
    if not data or not data.confirm:
        raise HTTPException(
            status_code=400,
            detail="confirm=true is required to execute data GC (dry-run first)",
        )
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    from app.services.data_lifecycle.quota import (
        execute_retention_cleanup,
        plan_retention_cleanup,
        retention_plan_fingerprint,
    )

    db.refresh(project, with_for_update=True)
    retention_plan = plan_retention_cleanup(db, project_id)
    if data.expected_plan_fingerprint != retention_plan_fingerprint(retention_plan):
        raise HTTPException(
            status_code=409,
            detail={"code": "GC_PLAN_STALE", "message": "清理计划已变化，请重新预览并确认。"},
        )
    retention = execute_retention_cleanup(retention_plan, db=db)
    # Orphan revisions have no trustworthy project lineage; the global
    # sweep owns their cleanup and must never be triggered by a project user.
    orphans = {"deleted_count": 0, "deleted_revision_ids": []}
    skipped = _bounded_items(
        [
            {"key": str(s.get("key") or s.get("revision_id") or ""),
             "reason": str(s.get("reason") or "")[:96]}
            for s in (retention.get("skipped_protected") or [])
        ]
    )
    return {
        "project_id": project_id,
        "retention": {
            "deleted_revisions": _bounded_items(
                retention.get("deleted_revisions") or []),
            "deleted_revision_count": len(retention.get("deleted_revisions") or []),
            "deleted_blobs": _bounded_items(retention.get("deleted_blobs") or []),
            "deleted_blob_count": len(retention.get("deleted_blobs") or []),
            "bytes_freed": int(retention.get("bytes_freed") or 0),
            "skipped_protected_count": len(
                retention.get("skipped_protected") or []),
            "skipped_protected": _bounded_items(
                retention.get("skipped_protected") or []),
        },
        "orphan_revisions": {
            "deleted_count": int(orphans.get("deleted_count") or 0),
            "deleted_revision_ids": _bounded_items(
                orphans.get("deleted_revision_ids") or []),
            # 项目路由不做孤儿修订清理（全局 sweep 负责，见上方注释）——
            # 显式披露「未实现」而不是让 0 既像「无孤儿」又像「没跑」。
            "implemented": False,
            "scope": "global_sweep",
        },
        "skipped_protected": skipped,
    }


# ── 项目制图记忆管理（ADR-0069 / spec 开放问题 2）─────────────────────────
# 记忆是先验不是证据；这里只提供人工治理入口：查看、撤销（retire）、
# 显式（重）激活（conflicted/stale 的裁决）。不存在任何"凭记忆改评审"
# 的写入口——那在 ADR-0069 决策 2 下被禁止。


def _carto_fact_row(fact) -> Dict[str, Any]:
    return {
        "id": fact.id,
        "kind": fact.kind,
        "subject": fact.subject,
        "payload": fact.payload if isinstance(fact.payload, dict) else {},
        "fingerprint": fact.fingerprint,
        "validity_tier": fact.validity_tier,
        "status": fact.status,
        "created_at": fact.created_at.isoformat() if fact.created_at else None,
        "last_verified_at": (
            fact.last_verified_at.isoformat() if fact.last_verified_at else None
        ),
    }


@router.get("/{project_id}/carto-memory", response_model=CartoMemoryListResponse)
def list_carto_memory(
    project_id: str,
    db: Session = Depends(get_db),
    user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
):
    """项目的全部制图事实（含 stale/conflicted/retired，管理视图）。"""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_with_auth(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or permission denied")
    from app.services.cartography.project_memory import list_project_facts

    facts = list_project_facts(db, project_id)
    return {
        "project_id": project_id,
        "counts": {
            status_name: sum(1 for f in facts if f.status == status_name)
            for status_name in ("active", "stale", "conflicted", "retired")
        },
        "facts": [_carto_fact_row(f) for f in facts],
    }


@router.delete("/{project_id}/carto-memory/{fact_id}", response_model=CartoFactActionResponse)
def retire_carto_fact(
    project_id: str,
    fact_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """撤销一条事实（软删 retired）——用户改主意 / 方案弃用。"""
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or permission denied")
    from app.services.cartography.project_memory import retire_fact

    fact = retire_fact(db, project_id, fact_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="Fact not found in this project")
    db.commit()
    return {"status": "retired", "fact": _carto_fact_row(fact)}


@router.post("/{project_id}/carto-memory/{fact_id}/activate", response_model=CartoFactActionResponse)
def activate_carto_fact(
    project_id: str,
    fact_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """显式（重）激活一条事实——conflicted/stale 的人工裁决入口。

    ADR-0069 决策 3：共享方案的升级/确认只能经显式动作，这里就是那个
    动作。激活清除分歧与环境事件标记并刷新验证时间。
    """
    user_id, org_id = actor_ids(user)
    project = ProjectService.get_project_for_write(
        db=db, project_id=project_id, user_id=user_id, org_id=org_id,
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or permission denied")
    from app.services.cartography.project_memory import activate_fact

    fact = activate_fact(db, project_id, fact_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="Fact not found in this project")
    db.commit()
    return {"status": "active", "fact": _carto_fact_row(fact)}


# ── Workspace V4 — durable workspace snapshots (Wave 2, audit 02 §6) ──────
# 快照是 manifest + 持久指针；载荷字节只在 Wave-1 BlobStore 一份。全部
# 路由强制认证（写路径 401 / 越权一律 404 不泄露存在性）+ 项目鉴权
# （get_project_with_auth）+ 会话所有权（SEC-08 同款 _verify_session_access
# —— session_id 是跨租户读写原语，照 map-product lifecycle 先例守卫）。


@router.post("/{project_id}/workspace/snapshots", response_model=WorkspaceSnapshotSaveResponse)
async def save_workspace_snapshot(
    project_id: str,
    req: WorkspaceSnapshotSaveRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Save a durable workspace snapshot for a live session.

    ``materialize="claimed"|"all"`` additionally writes live payloads through
    the durable BlobStore and stamps them ``persistence_tier="workspace"``
    (GC interlock). Session ownership is verified first (404 without
    existence leak); the snapshot lives under the project root and survives
    session purge/TTL sweeps.
    """
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    await _verify_session_access(req.session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    snapshot = await get_workspace_snapshot_service().save_snapshot(
        req.session_id,
        label=req.label,
        project_id=project_id,
        materialize=req.materialize,
        owner_id=user_id or "",
    )
    if snapshot is None:
        raise HTTPException(status_code=500, detail="Workspace snapshot persistence failed")
    return WorkspaceSnapshotSaveResponse(
        project_id=project_id,
        home="project" if snapshot.project_id else "session",
        snapshot_id=snapshot.snapshot_id,
        label=snapshot.label,
        durable_pointers=len(snapshot.durable_pointers),
        materialize_skipped=snapshot.materialize_skipped,
        snapshot=snapshot.model_dump(mode="json"),
    )


@router.get("/{project_id}/workspace/snapshots", response_model=WorkspaceSnapshotListResponse)
async def list_workspace_snapshots(
    project_id: str,
    session_id: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Bounded snapshot list (≤50) for the project (plus the optional
    session's legacy session-scoped snapshots, honestly labeled ``home``)."""
    user_id, org_id = actor_ids(user)
    project = await _get_project_with_auth_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if session_id:
        # 会话域快照携带 ref 归属信息 —— 跨租户 session_id 一律 404。
        await _verify_session_access(session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    items = await get_workspace_snapshot_service().list_snapshots(
        session_id or "", project_id=project_id
    )
    return WorkspaceSnapshotListResponse(
        project_id=project_id,
        count=len(items),
        items=[WorkspaceSnapshotSummary(**item) for item in items],
    )


@router.get(
    "/{project_id}/workspace/snapshots/{snapshot_id}",
    response_model=WorkspaceSnapshotInspectResponse,
)
async def inspect_workspace_snapshot(
    project_id: str,
    snapshot_id: str,
    session_id: str = Query(..., max_length=128),
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Inspect = the verify report (liveness + pointer digest integrity).

    Probes run against the caller's own session — the session gate doubles
    as the ref-id leak guard (audit §4.3)."""
    user_id, org_id = actor_ids(user)
    project = await _get_project_with_auth_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    await _verify_session_access(session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    report = await get_workspace_snapshot_service().verify_snapshot(
        session_id, snapshot_id, project_id=project_id
    )
    if not report.exists:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return report.to_dict()


@router.post(
    "/{project_id}/workspace/snapshots/{snapshot_id}/restore",
    response_model=WorkspaceSnapshotRestoreResponse,
)
async def restore_workspace_snapshot(
    project_id: str,
    snapshot_id: str,
    req: WorkspaceSnapshotRestoreRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Restore a snapshot into a live session.

    ``verify`` reports only; ``register`` rebinds the artifact ledger AND
    re-materializes payloads for contracts with durable pointers
    (digest-verified read before write; failures degrade honestly to
    ``expired`` + ``degraded`` — dead refs are never marked valid)."""
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    await _verify_session_access(req.session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    result = await get_workspace_snapshot_service().restore_snapshot(
        req.session_id, snapshot_id, mode=req.mode, project_id=project_id
    )
    error = str(result.get("error") or "")
    if error:
        # 不按文案猜状态码：快照存在性来自 verification 报告；其余错误
        # 也不得以 200 返回（此前文案不匹配时错误体会带成功码出网）。
        verification = result.get("verification")
        exists = bool(verification.get("exists")) if isinstance(verification, dict) else False
        raise HTTPException(status_code=404 if not exists else 409, detail=error)
    return result


@router.post(
    "/{project_id}/workspace/snapshots/{snapshot_id}/clone",
    response_model=WorkspaceSnapshotCloneResponse,
)
async def clone_workspace_snapshot(
    project_id: str,
    snapshot_id: str,
    req: WorkspaceSnapshotCloneRequest,
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Clone a snapshot (manifest copy; cross-session ref semantics are
    disclosed by verify, never fabricated). BOTH sessions must belong to
    the caller — the source gate is 404 without existence leak."""
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    await _verify_session_access(req.source_session_id, user, owner_token)
    await _verify_session_access(req.target_session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    clone = await get_workspace_snapshot_service().clone_snapshot(
        req.source_session_id,
        snapshot_id,
        req.target_session_id,
        project_id=project_id,
        owner_id=user_id or "",
    )
    if clone is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return clone


@router.delete("/{project_id}/workspace/snapshots/{snapshot_id}", response_model=WorkspaceSnapshotDeleteResponse)
async def delete_workspace_snapshot(
    project_id: str,
    snapshot_id: str,
    session_id: str = Query(..., max_length=128),
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Delete exactly one snapshot file (bounded unlink; never a directory
    sweep). Snapshots created by another user within the project are
    refused at the service layer."""
    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    await _verify_session_access(session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    deleted = await get_workspace_snapshot_service().delete_snapshot(
        session_id, snapshot_id, project_id=project_id, owner_id=user_id or ""
    )
    if deleted is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return WorkspaceSnapshotDeleteResponse(
        snapshot_id=deleted["snapshot_id"], home=deleted["home"]
    )


@router.get("/{project_id}/workspace", response_model=WorkspaceDescribeResponse)
async def describe_workspace(
    project_id: str,
    session_id: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """Workspace inventory (§十五): snapshot count, artifact summary by
    lifecycle state, layer refs, durable coverage %."""
    user_id, org_id = actor_ids(user)
    project = await _get_project_with_auth_offloaded(project_id, user_id, org_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if session_id:
        await _verify_session_access(session_id, user, owner_token)
    from app.services.workspace.snapshot import get_workspace_snapshot_service

    return await get_workspace_snapshot_service().describe_workspace(
        session_id or "", project_id=project_id
    )
