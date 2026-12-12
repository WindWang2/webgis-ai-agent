"""工作流运行成本归集（ADR-0338 WP5）—— 用量台账 → 运行记录。

口径（ADR-0329/0337 合流原则的 run 维度投影）：
- **归集面三级归因**（诚实优先级，`cost_scope` 如实披露）：
  1. ``run``：``chat_turn_runtime.run_id == run.id`` 的精确归属行
     （同一条台账账本，run 维度切片）；
  2. ``session``：run 带 ``session_id`` 时，该会话的合并汇总
     （ADR-0329 merged totals 同源列聚合）——**会话级摊派**，非 run
     独占，披露为 session；
  3. ``none``：两者皆无任何记录 → cost=None（不造数）。
- **金额**：micro-USD 整数（ADR-0329 口径）；
- **cost_source 四态闭合**（ADR-0329）：全 provider → ``provider``；
  全 estimated → ``estimated``；掺 unknown/多源 → ``mixed``；空/全
  unknown → ``unknown`` 且金额 None。

物化（`materialize_run_costs`）：终态 run（completed/failed）首次读取
路径（指标/对比/成本端点）把成本块写入 ``run.cost_perf_summary["cost"]``
（幂等：已有块跳过；pending/running 不物化；批量面单次 commit）。
**不改执行引擎**——归集点 = 读路径（DECISIONS D-3），执行语义零变化。

预算联动（WP6）：物化后调用 ``budgets.evaluate_for_run``（阈值事件 +
opt-in 暂停判定），由本模块在物化事务后触发（批量面按作用域去重，
失败 rollback + 告警不阻断读路径）。**预算基数只计 run 精确归属块**
（``cost_scope == "run"``）——session 摊派块会把同一会话成本按 run 数
重复计入基数（ADR-0338 review P2-2）。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db_model import ChatTurnRuntime
from app.models.project import WorkflowRun

logger = logging.getLogger(__name__)

#: 成本块键（run.cost_perf_summary["cost"]）。
COST_BLOCK_KEY = "cost"

#: 终态词表（物化只发生在终态 run）。
_TERMINAL_STATUSES = ("completed", "failed")


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


def closure_cost(sources: set, cost_sum: Optional[int]) -> tuple[Optional[int], str]:
    """ADR-0329 cost_source 四态闭合（贡献来源标签集 → (cost, source)）。"""
    if not sources:
        return None, "unknown"
    if sources == {"provider"}:
        return cost_sum, "provider"
    if sources == {"estimated"}:
        return cost_sum, "estimated"
    if sources <= {"provider", "estimated"}:
        return cost_sum, "mixed"
    return (None, "unknown") if cost_sum is None else (cost_sum, "mixed")


def _aggregate_rows(rows: List[Any]) -> Dict[str, Any]:
    """行集 → token/成本块（tokens 求和；成本按四态闭合）。"""
    tokens_input = sum(int(r.tokens_input or 0) for r in rows)
    tokens_output = sum(int(r.tokens_output or 0) for r in rows)
    tokens_cache_read = sum(int(r.tokens_cache_read or 0) for r in rows)
    tokens_cache_write = sum(int(r.tokens_cache_write or 0) for r in rows)
    tokens_total = sum(int(r.tokens_total or 0) for r in rows)
    sources = {str(r.cost_source or "unknown") for r in rows}
    known_costs = [int(r.cost_total) for r in rows if r.cost_total is not None]
    cost_sum = sum(known_costs) if known_costs else None
    cost, cost_source = closure_cost(sources, cost_sum)
    return {
        "tokens_input": tokens_input,
        "tokens_output": tokens_output,
        "tokens_cache_read": tokens_cache_read,
        "tokens_cache_write": tokens_cache_write,
        "tokens_total": tokens_total,
        "cost_total_micro_usd": cost,
        "cost_source": cost_source,
        "usage_rows": len(rows),
    }


def run_cost_snapshot(db: Session, run: WorkflowRun) -> Dict[str, Any]:
    """run 的成本快照（纯读；三级归因 + 披露块）。

    返回块形状（``cost_perf_summary["cost"]``）：
    ``{cost_scope, cost_total_micro_usd, cost_source, tokens_*,
    usage_rows, aggregated_at}``；``cost_scope ∈ (run, session, none)``。
    """
    # 1) run 精确归属。
    rows = list(
        db.execute(
            select(ChatTurnRuntime).where(
                ChatTurnRuntime.run_id == str(run.id))
        ).scalars().all()
    )
    if rows:
        block = _aggregate_rows(rows)
        block["cost_scope"] = "run"
    elif run.session_id:
        # 2) 会话级摊派（同源列聚合；ADR-0329 merged totals 的会话维度）。
        rows = list(
            db.execute(
                select(ChatTurnRuntime).where(
                    ChatTurnRuntime.session_id == str(run.session_id))
            ).scalars().all()
        )
        if rows:
            block = _aggregate_rows(rows)
            block["cost_scope"] = "session"
        else:
            block = {
                "cost_scope": "none", "cost_total_micro_usd": None,
                "cost_source": "unknown", "tokens_input": 0, "tokens_output": 0,
                "tokens_cache_read": 0, "tokens_cache_write": 0,
                "tokens_total": 0, "usage_rows": 0,
            }
    else:
        block = {
            "cost_scope": "none", "cost_total_micro_usd": None,
            "cost_source": "unknown", "tokens_input": 0, "tokens_output": 0,
            "tokens_cache_read": 0, "tokens_cache_write": 0,
            "tokens_total": 0, "usage_rows": 0,
        }
    block["aggregated_at"] = _utcnow().isoformat(timespec="seconds")
    return block


def _evaluate_budget_safely(db: Session, run: WorkflowRun) -> None:
    """预算旁路评估（失败回滚 + 告警，不阻断读路径——ADR-0338 review P2-4：
    失败时 session 可能残留未提交态，必须显式 rollback 复位再返回）。"""
    try:
        from app.services.workflow_runtime.budgets import evaluate_for_run

        evaluate_for_run(db, run)
    except Exception:  # pragma: no cover - 预算旁路面不炸读路径
        db.rollback()
        logger.warning(
            "[workflow-costs] budget evaluation failed run=%s", run.id,
            exc_info=True)


def materialize_run_cost(db: Session, run: WorkflowRun) -> Optional[Dict[str, Any]]:
    """单 run 物化（幂等）：终态 + 无成本块 → 计算并写入。

    返回写入的块；已存在/非终态返回 None（不重复归集，不造数）。
    物化后联动预算评估（WP6；失败仅告警不阻断读路径——预算是旁路面）。
    """
    if (run.status or "") not in _TERMINAL_STATUSES:
        return None
    summary = run.cost_perf_summary if isinstance(run.cost_perf_summary, dict) else {}
    if isinstance(summary.get(COST_BLOCK_KEY), dict):
        return None
    block = run_cost_snapshot(db, run)
    summary[COST_BLOCK_KEY] = block
    run.cost_perf_summary = summary
    db.commit()
    _evaluate_budget_safely(db, run)
    return block


def materialize_run_costs(db: Session, runs: Iterable[WorkflowRun]) -> int:
    """批量物化（读路径入口；返回新物化个数）。

    ADR-0338 review P1-1：一次 commit 落盘全部新块（读路径批量面不逐
    run 提交）；预算评估按 (project_id, workflow_id) 去重——同一作用域
    的预算基数是全量已物化合计，批量内逐 run 重复评估只会产生同值
    告警，事件记在该作用域批量内首个新物化 run 上（(budget_id, run_id)
    唯一承诺不变）。"""
    pending: List[WorkflowRun] = []
    for run in runs:
        if (run.status or "") not in _TERMINAL_STATUSES:
            continue
        summary = run.cost_perf_summary if isinstance(run.cost_perf_summary, dict) else {}
        if isinstance(summary.get(COST_BLOCK_KEY), dict):
            continue  # 已物化（幂等跳过）
        block = run_cost_snapshot(db, run)
        summary[COST_BLOCK_KEY] = block
        run.cost_perf_summary = summary
        pending.append(run)
    if not pending:
        return 0
    db.commit()
    seen_scopes: set = set()
    for run in pending:
        scope_key = (run.project_id or "", run.workflow_id or "")
        if scope_key in seen_scopes:
            continue
        seen_scopes.add(scope_key)
        _evaluate_budget_safely(db, run)
    return len(pending)


def run_cost_block(run: WorkflowRun) -> Optional[Dict[str, Any]]:
    """读 run 已物化的成本块（未物化 → None）。"""
    summary = run.cost_perf_summary if isinstance(run.cost_perf_summary, dict) else {}
    block = summary.get(COST_BLOCK_KEY)
    return block if isinstance(block, dict) else None


def workflow_cost_totals(
    db: Session,
    *,
    workflow_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> Dict[str, Any]:
    """预算基数口径（WP6）：已物化且**精确归属**（cost_scope=run）的运行
    成本合计（诚实面——未物化 run、非 run 消耗与 session 摊派块不在基数
    内：摊派块把同一会话成本按 run 数重复计入，ADR-0338 review P2-2）。

    ADR-0338 review P1-1：只查 ``cost_perf_summary`` 单列（预算评估热
    路径不拖全行）。"""
    stmt = select(WorkflowRun.cost_perf_summary).where(
        WorkflowRun.status.in_(_TERMINAL_STATUSES))
    if workflow_id is not None:
        stmt = stmt.where(WorkflowRun.workflow_id == workflow_id)
    if project_id is not None:
        stmt = stmt.where(WorkflowRun.project_id == project_id)
    total = 0
    runs = 0
    for (summary,) in db.execute(stmt).all():
        block = summary.get(COST_BLOCK_KEY) \
            if isinstance(summary, dict) else None
        if not isinstance(block, dict) or block.get("cost_scope") != "run":
            continue
        cost = block.get("cost_total_micro_usd")
        if isinstance(cost, int):
            total += cost
        runs += 1
    return {"cost_total_micro_usd": total, "runs_counted": runs}


def cost_time_series(
    blocks: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """成本时间序列点（按 aggregated_at 升序；调用方分桶投影用）。"""
    points = [
        {
            "at": str(b.get("aggregated_at") or ""),
            "cost_total_micro_usd": b.get("cost_total_micro_usd"),
            "cost_source": b.get("cost_source"),
            "cost_scope": b.get("cost_scope"),
            "tokens_total": b.get("tokens_total"),
        }
        for b in blocks
        if isinstance(b, dict)
    ]
    points.sort(key=lambda p: p["at"])
    return points


__all__ = [
    "COST_BLOCK_KEY",
    "closure_cost",
    "cost_time_series",
    "materialize_run_cost",
    "materialize_run_costs",
    "run_cost_block",
    "run_cost_snapshot",
    "workflow_cost_totals",
]
