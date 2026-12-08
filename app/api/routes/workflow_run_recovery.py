"""WorkflowRun 续跑/差异重跑路由（ADR-0334 WP4/WP5，additive）。

``POST /api/v1/projects/{project_id}/runs/{run_id}/rerun-diff`` —
从 RunCompare 差异生成重跑计划：选中步骤以 peer run 的参数重跑
（受影响集 = 选中步 ∪ 后代；上游按引擎指纹门种子复用），产生新 run
并记 ``parent_run_id``。

from_node 续跑复用既有 ``POST …/runs/{run_id}/resume``（body 增可选
``from_node``；见 project.py resume 分支与本模块的 offloaded 校验助手）。

#565 纪律：async 路由子树内不做同步 ORM——预检/编排全部 offload 到
worker 线程；引擎执行经 ``_run_workflow_engine``（continuation session
语义，产物重建依赖 prior run 的会话存储）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, List, Mapping

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.schemas.project_schema import RunResumeRequest, WorkflowRunResponse
from app.services.workflow_runtime.run_recovery import RunRecoveryError

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}/runs",
    tags=["Workflow Run Recovery"],
)
# resume 是从 project.py 拆出的既有端点：独立无标签 router，main 以原
# Project Workspace 双标签挂载，保持 OpenAPI 标签逐字节不变。
resume_router = APIRouter(prefix="/projects/{project_id}/runs")


class RunRerunDiffRequest(BaseModel):
    """POST …/runs/{run_id}/rerun-diff 请求体。"""

    peer_run_id: str = Field(min_length=1, max_length=255)
    step_ids: List[str] = Field(min_length=1, max_length=64)


class RunRerunDiffResponse(BaseModel):
    """重跑产物 + 计划披露（受影响集 / 参数覆盖 / 种子复用）。"""

    run: WorkflowRunResponse
    peer_run_id: str
    rerun_steps: List[str]
    arg_overridden_steps: List[str]
    parent_run_id: str


def _http_from_recovery_error(exc: RunRecoveryError) -> HTTPException:
    return HTTPException(
        status_code=exc.status,
        detail={"code": exc.code, "reason": exc.detail},
    )


async def validate_resume_from_node_offloaded(
    project_id: str,
    run_id: str,
    from_node: str,
) -> Mapping[str, Any]:
    """resume 端点 from_node 分支的 offloaded 前置校验（typed 422/409）。

    返回 ``{"proceed": True}`` 或 ``{"child_response": WorkflowRunResponse}``
    （幂等命中：同 (parent_run_id, resume_from_node) 的非 failed 子 run
    已存在——completed 复用返回、在途不双跑）。worker 线程内完成：
    run 存在且属该项目（404 不泄漏）、状态 failed（否则 409
    RUN_NOT_RESUMABLE）、from_node 存在且全图无环（否则 422
    NODE_NOT_FOUND / CYCLE_DETECTED）。#565 AST 守卫要求 worker 线程内
    局部会话（thread_db 命名）。
    """
    from sqlalchemy import select as _select

    from app.core.database import SessionLocal
    from app.models.project import WorkflowRun
    from app.services.workflow_engine import WorkflowEngine
    from app.services.workflow_runtime.run_recovery import (
        find_idempotent_resume_child,
        inspect_resume_target,
    )

    def _worker() -> Mapping[str, Any]:
        with SessionLocal() as thread_db:
            run = thread_db.execute(
                _select(WorkflowRun).where(WorkflowRun.id == run_id)
            ).scalar_one_or_none()
            if run is None or run.project_id != project_id:
                raise HTTPException(status_code=404, detail="Run not found in project")
            if run.status != "failed":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "RUN_NOT_RESUMABLE",
                        "reason": (
                            f"from_node resume requires a failed run; run {run_id} "
                            f"is '{run.status}'"
                        ),
                    },
                )
            child = find_idempotent_resume_child(thread_db, run_id, from_node)
            if child is not None:
                from app.schemas.project_schema import WorkflowRunResponse

                return {
                    "proceed": False,
                    "child_response": WorkflowRunResponse.model_validate(child),
                }
            facts = inspect_resume_target(
                run.graph_snapshot, from_node,
                validate_dag_fn=WorkflowEngine.validate_dag,
            )
            if not facts.ok:
                raise HTTPException(
                    status_code=422,
                    detail={"code": facts.code, "reason": facts.detail},
                )
            return {"proceed": True}

    return await asyncio.to_thread(_worker)


@resume_router.post("/{run_id}/resume", response_model=WorkflowRunResponse)
async def resume_run(
    project_id: str,
    run_id: str,
    req: RunResumeRequest,
    user: Mapping[str, Any] = Depends(get_current_user),
) -> WorkflowRunResponse:
    """Continue a failed/partial prior run from where it stopped.

    Re-authorizes project ownership (INV-AUTH1). Rejects (409) when resume
    preconditions fail unless ``allow_rerun=True``.

    ADR-0334 WP4：``from_node`` 有值时从指定失败节点续跑——该节点+后代
    失效重跑、上游已完成步骤按指纹门种子复用、新 run 记 parent_run_id。
    仅 failed run（409 RUN_NOT_RESUMABLE）；节点不存在/成环 → typed 422
    （NODE_NOT_FOUND / CYCLE_DETECTED）。
    """
    from app.api.routes import project as project_mod
    from app.api.routes._project_route_helpers import (
        _engine_conflict,
        _get_project_for_write_offloaded,
        _require_run_in_project,
        _run_workflow_engine,
    )
    from app.services.workflow_engine import WorkflowEngine

    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    # #1741：run/workflow 存在性前置校验（数据驱动 404）。
    await _require_run_in_project(run_id, project_id)
    # 保留原 project.py 端点的测试/运行接缝： monkeypatch 针对
    # project_mod.get_tool_registry（与移动前逐字节同语义）。
    tool_registry = project_mod.get_tool_registry()
    if req.from_node:
        # ADR-0334 WP4：from_node 续跑——先 offloaded 校验（状态/节点/环/
        # 幂等），再走 rerun_steps 引擎通路（与 rerun 端点同一失效-复用语义）。
        verdict = await validate_resume_from_node_offloaded(project_id, run_id, req.from_node)
        if not verdict.get("proceed"):
            # 幂等命中：同 (parent_run_id, from_node) 的非 failed 子 run 已存在。
            return verdict["child_response"]
        try:
            return await _run_workflow_engine(
                WorkflowEngine.rerun_steps,
                prior_run_id=run_id,
                tool_registry=tool_registry,
                from_steps=[req.from_node],
                user_id=user_id,
                org_id=org_id,
                expected_project_id=project_id,
            )
        except ValueError as e:
            raise _engine_conflict(e)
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


def _rerun_diff_preflight(
    project_id: str,
    run_id: str,
    peer_run_id: str,
    step_ids: List[str],
) -> Mapping[str, Any]:
    """worker 线程内完成全部读面预检与重跑计划计算（#565：sync ORM）。"""
    from sqlalchemy import select as _select

    from app.core.database import SessionLocal
    from app.models.project import WorkflowRun
    from app.services.workflow_engine import WorkflowEngine
    from app.services.workflow_runtime.run_recovery import (
        diff_selected_steps,
        extract_peer_step_args,
    )

    with SessionLocal() as thread_db:
        run = thread_db.execute(
            _select(WorkflowRun).where(WorkflowRun.id == run_id)
        ).scalar_one_or_none()
        if run is None or run.project_id != project_id:
            raise RunRecoveryError("RUN_NOT_FOUND", f"run {run_id} not in project")
        peer = thread_db.execute(
            _select(WorkflowRun).where(WorkflowRun.id == peer_run_id)
        ).scalar_one_or_none()
        if peer is None or peer.project_id != project_id:
            raise RunRecoveryError("RUN_NOT_FOUND", f"peer run {peer_run_id} not in project")
        if (run.workflow_id or "") != (peer.workflow_id or ""):
            raise RunRecoveryError(
                "WORKFLOW_MISMATCH",
                "rerun-diff requires both runs of the same workflow; "
                f"{run_id} is {run.workflow_id}, {peer_run_id} is {peer.workflow_id}",
            )
        step_ids = list(dict.fromkeys(step_ids))  # 去重保序
        unknown_in_diff = diff_selected_steps(run, peer, step_ids)
        if unknown_in_diff:
            raise RunRecoveryError(
                "STEP_NOT_IN_DIFF",
                f"steps not present in the run diff: {unknown_in_diff}",
            )
        peer_args, unavailable = extract_peer_step_args(peer, step_ids)
        if unavailable:
            raise RunRecoveryError(
                "PEER_PARAMS_UNAVAILABLE",
                f"peer run has no manifest args for steps: {unavailable}",
            )
        # 重跑根 = 选中步骤中无祖先也在选中集内的（各分支最早失效点）。
        steps = list((run.graph_snapshot or {}).get("steps", []))
        step_map = {s.get("step_id"): s for s in steps if isinstance(s, dict)}
        selected = set(step_ids)
        roots = [
            sid for sid in step_ids
            if not (set(step_map.get(sid, {}).get("dependencies") or []) & selected)
        ]
        # 存在性兜底（差异集来自图 ∪ trace ∪ manifest，极端情况可能不在图里）。
        roots = [sid for sid in roots if sid in step_map]
        if not roots:
            raise RunRecoveryError(
                "STEP_NOT_IN_DIFF", "selected steps are not in the run graph snapshot"
            )
        # DAG 无环校验（与 resume 同门；typed 422）。
        facts_guard = None
        try:
            from app.schemas.project_schema import WorkflowStepSpec

            WorkflowEngine.validate_dag(
                [WorkflowStepSpec(**s) for s in steps]
            )
        except ValueError as exc:
            facts_guard = RunRecoveryError("CYCLE_DETECTED", str(exc))
        if facts_guard is not None:
            raise facts_guard
        return {
            "workflow_id": run.workflow_id,
            "roots": roots,
            "peer_args": peer_args,
            "rerun_steps": sorted(selected),
            "overridden": sorted(peer_args),
            "parent_run_id": run.id,
        }


@router.post("/{run_id}/rerun-diff", response_model=RunRerunDiffResponse, status_code=201)
async def rerun_diff(
    project_id: str,
    run_id: str,
    req: RunRerunDiffRequest,
    db: Session = Depends(get_db),
    user: Mapping[str, Any] = Depends(get_current_user),
) -> RunRerunDiffResponse:
    """从 RunCompare 差异生成重跑计划并执行（ADR-0334 WP5）。

    只允许同 workflow 的两个 run（否则 422 WORKFLOW_MISMATCH）；选中
    步骤以 peer run 的 manifest 参数重跑（422 PEER_PARAMS_UNAVAILABLE
    当参数缺失）；上游完成步骤按指纹门复用；产物 = 新 run（parent_run_id
    指向原 run）。
    """
    from app.api.routes._project_route_helpers import (
        _get_project_for_write_offloaded,
        _run_workflow_engine,
    )
    from app.agent_pi_bridge import get_tool_registry
    from app.services.workflow_engine import WorkflowEngine

    user_id, org_id = actor_ids(user)
    project = await _get_project_for_write_offloaded(
        project_id=project_id, user_id=user_id, org_id=org_id
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    try:
        plan = await asyncio.to_thread(
            _rerun_diff_preflight, project_id, run_id, req.peer_run_id, req.step_ids
        )
    except RunRecoveryError as exc:
        raise _http_from_recovery_error(exc) from exc

    try:
        run = await _run_workflow_engine(
            WorkflowEngine.rerun_steps,
            prior_run_id=run_id,
            tool_registry=get_tool_registry(),
            from_steps=plan["roots"],
            arg_overrides=plan["peer_args"],
            user_id=user_id,
            org_id=org_id,
            expected_project_id=project_id,
        )
        return RunRerunDiffResponse(
            run=run,
            peer_run_id=req.peer_run_id,
            rerun_steps=plan["rerun_steps"],
            arg_overridden_steps=plan["overridden"],
            parent_run_id=plan["parent_run_id"],
        )
    except ValueError as exc:
        # 引擎前置条件冲突（输入漂移/产物不可重建等）→ 409（既有语义）。
        raise HTTPException(status_code=409, detail=str(exc)) from exc
