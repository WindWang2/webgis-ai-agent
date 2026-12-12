"""Workflow Run Compare 路由（ADR-0324，只读 additive）。

``GET /api/v1/projects/{project_id}/workflows/{workflow_id}/runs/compare?run_a=&run_b=``
—— 同一 workflow 两次运行的步骤级差异（服务：``workflow_runtime.compare``）。

守卫（与姊妹路由同一纪律，不泄漏存在性）：
- 强制认证（``get_current_user``）；
- 项目读权限 ``ProjectService.get_project_with_auth`` → 失败 404；
- run 按 ``(project_id, id)`` 查询 → 查不到 404；同项目但属于另一
  workflow → 422 结构化原因（``RUN_WORKFLOW_MISMATCH``）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.models.project import Workflow, WorkflowRun
from app.services.project_service import ProjectService
from app.services.workflow_runtime.compare import RunDiff, diff_runs
from app.services.workflow_runtime.run_costs import run_cost_block

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}/workflows",
    tags=["Workflow Run Compare"],
)


class RunCostProjection(BaseModel):
    """单 run 的成本投影（ADR-0338 WP5；未物化 → None 诚实降级）。"""

    cost_total_micro_usd: Optional[int] = None
    cost_source: Optional[str] = None
    cost_scope: Optional[str] = None
    tokens_total: Optional[int] = None


class RunCompareResponse(BaseModel):
    """两 run 步骤级差异投影（v5 additive：``cost`` 成本差异块）。"""

    diff: RunDiff
    cost_a: Optional[RunCostProjection] = None
    cost_b: Optional[RunCostProjection] = None
    #: cost_b - cost_a（双侧均有整数值时；否则 None）。
    cost_delta_micro_usd: Optional[int] = None


def _cost_projection(row: WorkflowRun) -> RunCostProjection:
    block = run_cost_block(row)
    if block is None:
        return RunCostProjection()
    return RunCostProjection(
        cost_total_micro_usd=(
            int(block["cost_total_micro_usd"])
            if isinstance(block.get("cost_total_micro_usd"), int) else None),
        cost_source=(
            str(block["cost_source"]) if block.get("cost_source") else None),
        cost_scope=(
            str(block["cost_scope"]) if block.get("cost_scope") else None),
        tokens_total=(
            int(block["tokens_total"])
            if isinstance(block.get("tokens_total"), int) else None),
    )


@router.get("/{workflow_id}/runs/compare", response_model=RunCompareResponse)
def compare_workflow_runs(
    project_id: str,
    workflow_id: str,
    run_a: str = Query(..., min_length=1, max_length=255),
    run_b: str = Query(..., min_length=1, max_length=255),
    db: Session = Depends(get_db),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """同一 workflow 两次运行的步骤级差异（新增/删除/重排、状态/耗时/
    产物指纹/参数/绑定逐项 + 摘要）+ v5 运行成本差异（ADR-0338 WP5，
    读路径幂等物化后投影）。"""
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

    rows = list(
        db.execute(
            select(WorkflowRun).where(
                WorkflowRun.project_id == project_id,
                WorkflowRun.id.in_([run_a, run_b]),
            )
        ).scalars().all()
    )
    by_id = {row.id: row for row in rows}
    row_a = by_id.get(run_a)
    row_b = by_id.get(run_b)
    if row_a is None or row_b is None:
        # 跨项目/不存在的 run 一律 404（不泄漏存在性）。
        raise HTTPException(status_code=404, detail="One or both WorkflowRuns not found")
    strays = [
        row.id for row in (row_a, row_b) if row.workflow_id != workflow_id
    ]
    if strays:
        # 同项目可见但属于另一 workflow → 422 结构化原因（任务书语义）。
        raise HTTPException(
            status_code=422,
            detail={
                "code": "RUN_WORKFLOW_MISMATCH",
                "reason": "runs must belong to the compared workflow",
                "runs": sorted(strays),
                "workflow_id": workflow_id,
            },
        )

    diff = diff_runs(row_a, row_b)
    # v5（WP5）：读路径幂等物化 → 成本投影 + 差值（双侧整数值时）。
    from app.services.workflow_runtime.run_costs import materialize_run_costs

    materialize_run_costs(db, (row_a, row_b))
    cost_a = _cost_projection(row_a)
    cost_b = _cost_projection(row_b)
    delta: Optional[int] = None
    if isinstance(cost_a.cost_total_micro_usd, int) \
            and isinstance(cost_b.cost_total_micro_usd, int):
        delta = cost_b.cost_total_micro_usd - cost_a.cost_total_micro_usd
    return RunCompareResponse(
        diff=diff, cost_a=cost_a, cost_b=cost_b,
        cost_delta_micro_usd=delta)
