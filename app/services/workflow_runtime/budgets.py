"""工作流成本预算与阈值事件（ADR-0338 WP6）。

预算（``workflow_budgets``）：project / workflow 作用域 ×
``threshold_micro_usd``（>0）× ``pause_scheduling``（opt-in 调度暂停位）。

评估（``evaluate_for_run``）：run 成本物化后的联动面——
1. 计算**预算基数** = 已物化运行成本合计（``run_costs.workflow_cost_totals``
   同一函数，作用域按预算行）；
2. 基数 ≥ 阈值 → typed 事件 ``budget_threshold_exceeded`` 入账
   （``(budget_id, run_id)`` 唯一 = 每 run 至多触发一次；重物化/重读
   幂等）；
3. 首次越阈且 ``pause_scheduling=True`` → 返回暂停信号；调度 tick 读
   ``paused_schedule_ids``/``scheduling_paused`` 在认领阶段跳过到期行
   （落账 ``status=skipped, error_code=budget_paused``，诚实披露）。

解除暂停 = 禁用/删除预算行或关掉 ``pause_scheduling`` 位（tick 判定
读**当前**预算态）。**调高阈值不解除**——暂停判据 = 事件在账
（append-only 历史证据同时是暂停事实源），事件不随阈值调整撤销；
要恢复调度请停用/删除预算（诚实口径，ADR-0338 review P2-1 对齐）。

CRUD 面带归属：创建/变更需要项目写权限（``get_project_for_write``）；
scope=workflow 时 workflow 必须在同项目（否则 404 语义 typed 错）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import Workflow, WorkflowRun
from app.models.workflow_budget import WorkflowBudget, WorkflowBudgetEvent
from app.services.project_service import ProjectService

#: typed 事件词表（唯一成员；CHECK 兜底）。
BUDGET_EVENT_THRESHOLD_EXCEEDED = "budget_threshold_exceeded"

#: 调度台账暂停披露错误码（skipped 行）。
BUDGET_PAUSE_ERROR_CODE = "budget_paused"


class BudgetError(Exception):
    """typed 预算错误（路由映射：NOT_FOUND→404，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


# ── CRUD ────────────────────────────────────────────────────────────────


def create_budget(
    db: Session,
    *,
    project_id: str,
    scope: str,
    threshold_micro_usd: int,
    workflow_id: Optional[str] = None,
    pause_scheduling: bool = False,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowBudget:
    """创建预算（写守卫；scope=workflow 校验同项目 + 模板行拒绝）。"""
    if scope not in ("project", "workflow"):
        raise BudgetError("BUDGET_SCOPE_INVALID",
                          "scope 必须是 project 或 workflow")
    if not isinstance(threshold_micro_usd, int) or threshold_micro_usd <= 0:
        raise BudgetError("BUDGET_THRESHOLD_INVALID",
                          "threshold_micro_usd 必须是正整数（micro-USD）")
    if not ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        raise BudgetError("PROJECT_NOT_WRITABLE", "Project not found")
    if scope == "workflow":
        if not workflow_id:
            raise BudgetError("BUDGET_WORKFLOW_REQUIRED",
                              "scope=workflow 需要 workflow_id")
        workflow = db.execute(
            select(Workflow).where(
                Workflow.id == workflow_id, Workflow.project_id == project_id)
        ).scalar_one_or_none()
        if workflow is None:
            raise BudgetError("WORKFLOW_NOT_FOUND", "Workflow not found")
    else:
        workflow_id = None
    row = WorkflowBudget(
        id=f"wbud_{uuid.uuid4().hex[:20]}",
        scope=scope,
        project_id=project_id,
        workflow_id=workflow_id,
        threshold_micro_usd=threshold_micro_usd,
        pause_scheduling=bool(pause_scheduling),
        enabled=True,
        created_by=user_id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_budgets(
    db: Session,
    *,
    project_id: str,
    workflow_id: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[WorkflowBudget]:
    """项目预算列表（读守卫；可选 workflow 过滤）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise BudgetError("PROJECT_NOT_WRITABLE", "Project not found")
    stmt = select(WorkflowBudget).where(
        WorkflowBudget.project_id == project_id)
    if workflow_id is not None:
        stmt = stmt.where(WorkflowBudget.workflow_id == workflow_id)
    return list(
        db.execute(stmt.order_by(WorkflowBudget.created_at.desc()))
        .scalars().all()
    )


def update_budget(
    db: Session,
    budget_id: str,
    *,
    threshold_micro_usd: Optional[int] = None,
    pause_scheduling: Optional[bool] = None,
    enabled: Optional[bool] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowBudget:
    """更新预算（阈值/暂停位/停用；写守卫）。"""
    row = db.get(WorkflowBudget, budget_id)
    if row is None:
        raise BudgetError("BUDGET_NOT_FOUND", "Budget not found")
    if not ProjectService.get_project_for_write(
            db, row.project_id, user_id, org_id):
        raise BudgetError("PROJECT_NOT_WRITABLE", "Project not found")
    if threshold_micro_usd is not None:
        if not isinstance(threshold_micro_usd, int) or threshold_micro_usd <= 0:
            raise BudgetError("BUDGET_THRESHOLD_INVALID",
                              "threshold_micro_usd 必须是正整数（micro-USD）")
        row.threshold_micro_usd = threshold_micro_usd
    if pause_scheduling is not None:
        row.pause_scheduling = bool(pause_scheduling)
    if enabled is not None:
        row.enabled = bool(enabled)
    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return row


def delete_budget(
    db: Session, budget_id: str, *,
    user_id: Optional[str] = None, org_id: Optional[int] = None,
) -> None:
    """删除预算（事件账保留——append-only 证据不随预算删除）。"""
    row = db.get(WorkflowBudget, budget_id)
    if row is None:
        raise BudgetError("BUDGET_NOT_FOUND", "Budget not found")
    if not ProjectService.get_project_for_write(
            db, row.project_id, user_id, org_id):
        raise BudgetError("PROJECT_NOT_WRITABLE", "Project not found")
    db.delete(row)
    db.commit()


def list_events(
    db: Session,
    *,
    project_id: str,
    budget_id: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[WorkflowBudgetEvent]:
    """阈值事件列表（created_at/id 倒序；项目读守卫）。

    按事件的**反规范化 project_id** 过滤（预算删除后事件仍列账——
    append-only 证据不随预算行消失）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise BudgetError("PROJECT_NOT_WRITABLE", "Project not found")
    stmt = select(WorkflowBudgetEvent).where(
        WorkflowBudgetEvent.project_id == project_id)
    if budget_id is not None:
        stmt = stmt.where(WorkflowBudgetEvent.budget_id == budget_id)
    return list(
        db.execute(
            stmt.order_by(WorkflowBudgetEvent.created_at.desc(),
                          WorkflowBudgetEvent.id.desc())
        ).scalars().all()
    )


# ── 评估（物化联动面）────────────────────────────────────────────────────


def evaluate_for_run(db: Session, run: WorkflowRun) -> List[WorkflowBudgetEvent]:
    """run 成本物化后的预算评估（WP6 联动入口；幂等）。

    对每个**启用**的匹配预算（scope=workflow 精确匹配该 workflow；
    scope=project 匹配该项目全量）：基数（已物化且精确归属
    ``cost_scope=run`` 的成本合计——见 ``run_costs.workflow_cost_totals``）
    ≥ 阈值且尚无该 (budget, run) 事件 → 入账事件。返回新事件列表。
    """
    from app.services.workflow_runtime.run_costs import workflow_cost_totals

    new_events: List[WorkflowBudgetEvent] = []
    block = (run.cost_perf_summary or {}).get("cost") \
        if isinstance(run.cost_perf_summary, dict) else None
    if not isinstance(block, dict):
        return new_events  # 未物化 run 不评估（预算基数只认已物化面）
    budgets = list(
        db.execute(
            select(WorkflowBudget).where(
                WorkflowBudget.enabled.is_(True),
                WorkflowBudget.project_id == (run.project_id or ""),
            )
        ).scalars().all()
    )
    if not budgets:
        return new_events
    for budget in budgets:
        if budget.scope == "workflow":
            if budget.workflow_id != run.workflow_id:
                continue
        totals = workflow_cost_totals(
            db,
            workflow_id=budget.workflow_id if budget.scope == "workflow" else None,
            project_id=budget.project_id,
        )
        cost = int(totals.get("cost_total_micro_usd") or 0)
        if cost < int(budget.threshold_micro_usd):
            continue
        existing = db.execute(
            select(WorkflowBudgetEvent.id).where(
                WorkflowBudgetEvent.budget_id == budget.id,
                WorkflowBudgetEvent.run_id == str(run.id))
        ).scalar_one_or_none()
        if existing is not None:
            continue  # 每 run 至多一次（幂等；不重复告警）
        event = WorkflowBudgetEvent(
            budget_id=budget.id,
            # 反规范化项目域：预算删除后事件仍可按项目列账（append-only）。
            project_id=budget.project_id,
            event=BUDGET_EVENT_THRESHOLD_EXCEEDED,
            run_id=str(run.id),
            cost_micro_usd=cost,
            threshold_micro_usd=int(budget.threshold_micro_usd),
            cost_source=str(block.get("cost_source") or "unknown"),
            scope=budget.scope,
            created_at=_utcnow(),
        )
        db.add(event)
        new_events.append(event)
    if new_events:
        db.commit()
    return new_events


# ── 调度暂停判定（tick 读面）─────────────────────────────────────────────


def scheduling_paused_project_ids(db: Session) -> set:
    """当前被暂停调度的 project_id 集合（opt-in 预算 + 启用 + 事件在账）。"""
    rows = db.execute(
        select(WorkflowBudget.project_id)
        .join(WorkflowBudgetEvent,
              WorkflowBudgetEvent.budget_id == WorkflowBudget.id)
        .where(
            WorkflowBudget.enabled.is_(True),
            WorkflowBudget.pause_scheduling.is_(True),
            WorkflowBudget.scope == "project",
        )
        .distinct()
    ).scalars().all()
    return set(rows)


def scheduling_paused_workflow_ids(db: Session) -> set:
    """当前被暂停调度的 workflow_id 集合（scope=workflow 同口径）。"""
    rows = db.execute(
        select(WorkflowBudget.workflow_id)
        .join(WorkflowBudgetEvent,
              WorkflowBudgetEvent.budget_id == WorkflowBudget.id)
        .where(
            WorkflowBudget.enabled.is_(True),
            WorkflowBudget.pause_scheduling.is_(True),
            WorkflowBudget.scope == "workflow",
            WorkflowBudget.workflow_id.isnot(None),
        )
        .distinct()
    ).scalars().all()
    return set(rows)


def budget_view(row: WorkflowBudget) -> Dict[str, Any]:
    """预算响应投影（基数/进度由调用方路由按需并入）。"""
    return {
        "id": row.id,
        "scope": row.scope,
        "project_id": row.project_id,
        "workflow_id": row.workflow_id,
        "threshold_micro_usd": int(row.threshold_micro_usd),
        "pause_scheduling": bool(row.pause_scheduling),
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": str(row.created_at or ""),
        "updated_at": str(row.updated_at or ""),
    }


__all__ = [
    "BUDGET_EVENT_THRESHOLD_EXCEEDED",
    "BUDGET_PAUSE_ERROR_CODE",
    "BudgetError",
    "budget_view",
    "create_budget",
    "delete_budget",
    "evaluate_for_run",
    "list_budgets",
    "list_events",
    "scheduling_paused_project_ids",
    "scheduling_paused_workflow_ids",
    "update_budget",
]
