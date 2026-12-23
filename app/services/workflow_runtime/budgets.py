"""工作流成本预算与阈值事件（ADR-0338 WP6 + ADR-0341 WP2 统一口径）。

预算（``workflow_budgets``）：project / workflow 作用域 ×
``threshold_micro_usd``（>0）× ``pause_scheduling``（opt-in 调度暂停位）
× **``usage_scope``（ADR-0341 WP2 统一预算口径维度）**：
- ``workflow_runs``：仅已物化精确归属（``cost_scope=run``）运行成本
  （v5 基数，默认——旧行语义零漂移）；
- ``chat_sessions``：仅会话聊天合流口径成本（``session_source_policies``
  项目桥 → ``chat_turn_runtime``/``chat_usage_records`` 列聚合，只读
  消费 ADR-0329/0337 台账，**不改 chat 实现**；仅 scope=project 可用
  ——聊天用量无 workflow 归属面）；
- ``all``：两者合计（事件带 ``usage_breakdown_json`` 来源拆分披露）。

评估（``evaluate_for_run``）：run 成本物化后的联动面——
1. 计算**预算基数**（按 usage_scope：运行成本合计 / 会话成本合计 /
   合计+拆分）；
2. 基数 ≥ 阈值 → typed 事件 ``budget_threshold_exceeded`` 入账
   (``(budget_id, run_id)`` 唯一 = 每 run 至多触发一次；chat/all 口径
   无 run 触发面 → 评估走**读路径**（成本/预算面板），合成触发键
   ``chat:YYYY-MM-DD`` = 每预算每日至多一次，诚实披露）；
3. 首次越阈且 ``pause_scheduling=True`` → 返回暂停信号（调度暂停判定
   仅 workflow_runs/all 口径——聊天用量不参与调度暂停，见
   ``scheduling_paused_*`` 的 usage_scope 过滤）；
4. 事件落账同时经通知总线（``notifications.record_notification``）
   写项目通知（SAVEPOINT 旁路面，不阻断）。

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
from typing import Any, Dict, List, Optional, TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import Workflow, WorkflowRun
from app.models.workflow_budget import WorkflowBudget, WorkflowBudgetEvent
from app.services.project_service import ProjectService

#: typed 事件词表（唯一成员；CHECK 兜底）。
BUDGET_EVENT_THRESHOLD_EXCEEDED = "budget_threshold_exceeded"

#: 调度台账暂停披露错误码（skipped 行）。
BUDGET_PAUSE_ERROR_CODE = "budget_paused"

#: 统一预算口径词表（ADR-0341 WP2；默认 workflow_runs = v5 基数）。
USAGE_SCOPES = ("workflow_runs", "chat_sessions", "all")

#: chat/all 口径读路径评估的合成触发键前缀（每日幂等）。
_CHAT_TRIGGER_PREFIX = "chat:"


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
    usage_scope: str = "workflow_runs",
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowBudget:
    """创建预算（写守卫；scope=workflow 校验同项目 + 模板行拒绝）。"""
    if scope not in ("project", "workflow"):
        raise BudgetError("BUDGET_SCOPE_INVALID",
                          "scope 必须是 project 或 workflow")
    if usage_scope not in USAGE_SCOPES:
        raise BudgetError(
            "BUDGET_USAGE_SCOPE_INVALID",
            f"usage_scope 必须是 {', '.join(USAGE_SCOPES)}")
    if usage_scope in ("chat_sessions", "all") and scope != "project":
        raise BudgetError(
            "BUDGET_USAGE_SCOPE_REQUIRES_PROJECT",
            "chat_sessions/all 口径只支持 scope=project（聊天用量无 workflow 归属面）")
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
        usage_scope=usage_scope,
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
    usage_scope: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowBudget:
    """更新预算（阈值/暂停位/停用/口径；写守卫）。"""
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
    if usage_scope is not None:
        if usage_scope not in USAGE_SCOPES:
            raise BudgetError(
                "BUDGET_USAGE_SCOPE_INVALID",
                f"usage_scope 必须是 {', '.join(USAGE_SCOPES)}")
        if usage_scope in ("chat_sessions", "all") and row.scope != "project":
            raise BudgetError(
                "BUDGET_USAGE_SCOPE_REQUIRES_PROJECT",
                "chat_sessions/all 口径只支持 scope=project")
        row.usage_scope = usage_scope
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


# ── 统一预算口径（ADR-0341 WP2）──────────────────────────────────────


class ChatCostTotals(TypedDict):
    """``project_chat_cost_totals`` 的响应形状（键面稳定，消费方零漂移）。"""

    cost_total_micro_usd: int
    cost_source: str
    sessions_counted: int
    usage_rows: int


def project_chat_cost_totals(db: Session, project_id: str) -> ChatCostTotals:
    """会话聊天合流口径成本合计（只读消费 ADR-0329/0337 台账）。

    ``session_source_policies.project_id`` 桥 → 该项目会话的
    ``chat_turn_runtime`` + ``chat_usage_records``（带外）列聚合；
    ``closure_cost`` 四态闭合（全 provider→provider；掺多源→mixed…）。
    **只读 SQL，不改 ``app/services/chat/**`` 实现**；无桥会话不计入
    （与 ``project_usage_summary`` 同一桥口径，不产假数）。

    单一事实源（review F171）——每笔模型调用只计一次：
    ``persist_turn_records`` 把每笔调用**同时**写进 turn 汇总行与逐笔明细
    行（汇总 = Σ明细），两表相加即双计。故：

    - **有逐笔明细的 turn**：只取明细（``Σ chat_usage_records.cost_total``）；
    - **无逐笔明细的 turn**（逐笔明细上线前的存量行）：回退取 turn 汇总；
    - **无 turn 面的明细行**（带外 ``oob:`` 行，及汇总行缺席的孤儿行）：
    照常全量计入。

    ``usage_rows`` = 实际计入成本的台账行数（明细 + 回退的 turn 汇总 +
    无 turn 面明细）；``cost_source`` 仍取 turn 行的闭合标签。
    """
    from sqlalchemy import func

    from app.models.db_model import ChatTurnRuntime, ChatUsageRecord, SessionSourcePolicyRow
    from app.services.workflow_runtime.run_costs import closure_cost

    # review P3-8：join 子查询（不用 in_(ids) 列表——会话数逼近方言变量
    # 上限时读路径不退化）。
    bridge = select(SessionSourcePolicyRow.session_id).where(
        SessionSourcePolicyRow.project_id == str(project_id)
    ).subquery()
    # 挂在 turn 行上的逐笔明细，按 turn 聚合（真实调用的 per-call 行）。
    detail = (
        select(
            ChatUsageRecord.turn_id.label("turn_id"),
            func.count(ChatUsageRecord.id).label("n"),
            func.sum(ChatUsageRecord.cost_total).label("cost"),
        )
        .join(bridge, ChatUsageRecord.session_id == bridge.c.session_id)
        .join(ChatTurnRuntime, ChatTurnRuntime.turn_id == ChatUsageRecord.turn_id)
        .group_by(ChatUsageRecord.turn_id)
        .subquery()
    )
    turn_rows = list(
        db.execute(
            select(
                ChatTurnRuntime.cost_total,
                ChatTurnRuntime.cost_source,
                func.coalesce(detail.c.n, 0),
                detail.c.cost,
            )
            .join(bridge, ChatTurnRuntime.session_id == bridge.c.session_id)
            .outerjoin(detail, detail.c.turn_id == ChatTurnRuntime.turn_id)
        ).all()
    )
    # 无 turn 面的明细行：带外 ``oob:`` 行按设计不写 chat_turn_runtime。
    # 以「无同 turn_id 的 turn 行」判定（与 project_usage_summary 的 ``oob:``
    # 前缀过滤同集），不把 chat 模块的前缀常量引入本模块。
    standalone_rows = list(
        db.execute(
            select(ChatUsageRecord.cost_total)
            .join(bridge, ChatUsageRecord.session_id == bridge.c.session_id)
            .outerjoin(ChatTurnRuntime, ChatTurnRuntime.turn_id == ChatUsageRecord.turn_id)
            .where(ChatTurnRuntime.id.is_(None))
        ).all()
    )
    if not turn_rows:
        if not standalone_rows:
            return {"cost_total_micro_usd": 0, "cost_source": "unknown",
                    "sessions_counted": 0, "usage_rows": 0}
        costs = [int(c) for (c,) in standalone_rows if c is not None]
        return {
            "cost_total_micro_usd": sum(costs) if costs else 0,
            "cost_source": closure_cost({"unknown"}, sum(costs) if costs else None)[1],
            "sessions_counted": 0,  # 仅无 turn 面的行——会话计数诚实为 0
            "usage_rows": len(standalone_rows),
        }

    sessions_counted = int(
        db.execute(
            select(func.count(func.distinct(ChatTurnRuntime.session_id)))
            .join(bridge, ChatTurnRuntime.session_id == bridge.c.session_id)
        ).scalar()
        or 0
    )
    sources = {str(src or "unknown") for (_c, src, _n, _d) in turn_rows}
    costs = [int(c) for (c,) in standalone_rows if c is not None]
    usage_rows = len(standalone_rows)
    for cost_total, _src, detail_count, detail_cost in turn_rows:
        if int(detail_count or 0) > 0:
            # 有逐笔明细：汇总行是同一批调用的聚合，只取明细。
            if detail_cost is not None:
                costs.append(int(detail_cost))
            usage_rows += int(detail_count)
        else:
            # 无明细的存量 turn：回退取汇总行。
            if cost_total is not None:
                costs.append(int(cost_total))
            usage_rows += 1
    cost_sum = sum(costs) if costs else None
    cost, cost_source = closure_cost(sources, cost_sum)
    return {
        "cost_total_micro_usd": int(cost or 0),
        "cost_source": cost_source,
        "sessions_counted": sessions_counted,
        "usage_rows": usage_rows,
    }


def _usage_base(
    db: Session, budget: WorkflowBudget, run: Optional[WorkflowRun],
) -> tuple[int, Optional[Dict[str, Any]]]:
    """按预算口径计算基数（返回 (基数, 来源拆分或 None)）。"""
    usage_scope = getattr(budget, "usage_scope", None) or "workflow_runs"
    if usage_scope == "chat_sessions":
        chat = project_chat_cost_totals(db, budget.project_id)
        return int(chat.get("cost_total_micro_usd") or 0), None
    if usage_scope == "all":
        from app.services.workflow_runtime.run_costs import workflow_cost_totals
        runs = workflow_cost_totals(
            db,
            workflow_id=budget.workflow_id if budget.scope == "workflow" else None,
            project_id=budget.project_id,
        )
        chat = project_chat_cost_totals(db, budget.project_id)
        runs_cost = int(runs.get("cost_total_micro_usd") or 0)
        chat_cost = int(chat.get("cost_total_micro_usd") or 0)
        return runs_cost + chat_cost, {
            "workflow_runs": runs_cost,
            "chat_sessions": chat_cost,
        }
    # 默认 workflow_runs（v5 基数：已物化精确归属运行成本）。
    from app.services.workflow_runtime.run_costs import workflow_cost_totals
    totals = workflow_cost_totals(
        db,
        workflow_id=budget.workflow_id if budget.scope == "workflow" else None,
        project_id=budget.project_id,
    )
    return int(totals.get("cost_total_micro_usd") or 0), None


def evaluate_for_run(db: Session, run: WorkflowRun) -> List[WorkflowBudgetEvent]:
    """run 成本物化后的预算评估（WP6 联动入口；幂等）。

    对每个**启用**的匹配预算：基数按 ``usage_scope`` 口径（run 物化
    联动面直接覆盖全部口径——chat_sessions/all 口径的基数在 run 物化
    时重算，亦由读路径 ``evaluate_usage_budgets`` 补充触发）≥ 阈值且
    尚无该 (budget, run) 事件 → 入账事件 + 项目通知。返回新事件列表。
    """
    new_events: List[WorkflowBudgetEvent] = []
    block = (run.cost_perf_summary or {}).get("cost") \
        if isinstance(run.cost_perf_summary, dict) else None
    if not isinstance(block, dict):
        return new_events  # 未物化 run 不评估（预算基数只认已物化面）
    # review P2-5：run 物化触发面只服务 workflow_runs 口径（chat_sessions/
    # all 口径的评估走读路径 evaluate_usage_budgets——合成触发键每日幂等；
    # 否则每 run 物化都会叠加事件+通知，放大告警面）。
    budgets = list(
        db.execute(
            select(WorkflowBudget).where(
                WorkflowBudget.enabled.is_(True),
                WorkflowBudget.project_id == (run.project_id or ""),
                WorkflowBudget.usage_scope == "workflow_runs",
            )
        ).scalars().all()
    )
    if not budgets:
        return new_events
    for budget in budgets:
        if budget.scope == "workflow":
            if budget.workflow_id != run.workflow_id:
                continue
        cost, breakdown = _usage_base(db, budget, run)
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
            usage_scope=getattr(budget, "usage_scope", None) or "workflow_runs",
            usage_breakdown_json=breakdown,
            created_at=_utcnow(),
        )
        db.add(event)
        new_events.append(event)
    if new_events:
        _emit_budget_notifications(db, new_events)
        db.commit()
    return new_events


def _emit_budget_notifications(
    db: Session, events: List[WorkflowBudgetEvent],
) -> None:
    """预算事件 → 项目通知（SAVEPOINT 旁路面；失败不阻断事件落账）。

    ADR-0359 WP2 载荷纠错：payload 统一补齐 ``workflow_id``（预算行
    所属工作流；project 口径预算 = None）——按工作流过滤的订阅此前
    对无键预算事件恒不匹配（键缺失 → None≠值），补齐即按其工作流
    正确匹配。键集由测试钉住（test_v7_notification_payload_workflow_id）。"""
    from app.models.workflow_notifications import NOTIFICATION_BUDGET_THRESHOLD
    from app.services.workflow_runtime.notifications import record_notification

    budget_workflow_ids: Dict[str, Optional[str]] = {}
    budget_ids = {ev.budget_id for ev in events if ev.budget_id}
    if budget_ids:
        rows = db.execute(
            select(WorkflowBudget.id, WorkflowBudget.workflow_id).where(
                WorkflowBudget.id.in_(budget_ids))
        ).all()
        budget_workflow_ids = {rid: wid for rid, wid in rows}

    for ev in events:
        record_notification(
            db,
            project_id=ev.project_id or "",
            notification_type=NOTIFICATION_BUDGET_THRESHOLD,
            payload={
                "budget_id": ev.budget_id,
                "run_id": ev.run_id,
                "workflow_id": budget_workflow_ids.get(ev.budget_id),
                "cost_micro_usd": ev.cost_micro_usd,
                "threshold_micro_usd": ev.threshold_micro_usd,
                "cost_source": ev.cost_source,
                "scope": ev.scope,
                "usage_scope": ev.usage_scope,
                "usage_breakdown": ev.usage_breakdown_json,
            },
        )


def evaluate_usage_budgets(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[WorkflowBudgetEvent]:
    """chat_sessions / all 口径预算的**读路径评估**（ADR-0341 WP2）。

    聊天用量在 run 物化链之外累积（无引擎触发面），故口径含 chat 的
    预算在成本/预算面板读取时重评估。合成触发键 ``chat:YYYY-MM-DD``
    （(budget_id, run_id) 唯一索引 → 每预算**每日**至多一次事件；诚实
    披露于事件 usage_scope=chat_sessions 的合成键形状）。project 口径
    预算全量评估（workflow 口径走 run 物化链）。返回新事件列表。
    """
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise BudgetError("PROJECT_NOT_WRITABLE", "Project not found")
    budgets = list(
        db.execute(
            select(WorkflowBudget).where(
                WorkflowBudget.enabled.is_(True),
                WorkflowBudget.project_id == project_id,
                WorkflowBudget.scope == "project",
                WorkflowBudget.usage_scope.in_(("chat_sessions", "all")),
            )
        ).scalars().all()
    )
    if not budgets:
        return []
    trigger = _CHAT_TRIGGER_PREFIX + _utcnow().strftime("%Y-%m-%d")
    new_events: List[WorkflowBudgetEvent] = []
    for budget in budgets:
        cost, breakdown = _usage_base(db, budget, None)
        if cost < int(budget.threshold_micro_usd):
            continue
        existing = db.execute(
            select(WorkflowBudgetEvent.id).where(
                WorkflowBudgetEvent.budget_id == budget.id,
                WorkflowBudgetEvent.run_id == trigger)
        ).scalar_one_or_none()
        if existing is not None:
            continue
        event = WorkflowBudgetEvent(
            budget_id=budget.id,
            project_id=budget.project_id,
            event=BUDGET_EVENT_THRESHOLD_EXCEEDED,
            run_id=trigger,
            cost_micro_usd=cost,
            threshold_micro_usd=int(budget.threshold_micro_usd),
            cost_source="mixed",
            scope=budget.scope,
            usage_scope=getattr(budget, "usage_scope", None) or "workflow_runs",
            usage_breakdown_json=breakdown,
            created_at=_utcnow(),
        )
        db.add(event)
        new_events.append(event)
    if new_events:
        _emit_budget_notifications(db, new_events)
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
            # review P1-4：纯 chat 口径不参与调度暂停（聊天用量与调度
            # 无因果面——模块头声明的一致性）。
            WorkflowBudget.usage_scope.in_(("workflow_runs", "all")),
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
            WorkflowBudget.usage_scope.in_(("workflow_runs", "all")),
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
        "usage_scope": getattr(row, "usage_scope", None) or "workflow_runs",
        "pause_scheduling": bool(row.pause_scheduling),
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": str(row.created_at or ""),
        "updated_at": str(row.updated_at or ""),
    }


__all__ = [
    "BUDGET_EVENT_THRESHOLD_EXCEEDED",
    "BUDGET_PAUSE_ERROR_CODE",
    "USAGE_SCOPES",
    "BudgetError",
    "ChatCostTotals",
    "budget_view",
    "create_budget",
    "delete_budget",
    "evaluate_for_run",
    "evaluate_usage_budgets",
    "list_budgets",
    "list_events",
    "project_chat_cost_totals",
    "scheduling_paused_project_ids",
    "scheduling_paused_workflow_ids",
    "update_budget",
]
