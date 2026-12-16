"""工作流成本预算与阈值事件（ADR-0338 WP6）。

``workflow_budgets`` 一行 = 一个 project（scope=project）或单个
workflow（scope=workflow）的成本预算：``threshold_micro_usd``（micro-USD
整数，沿 ADR-0329 金额口径）+ ``pause_scheduling``（opt-in：超阈值后
调度 tick 跳过该作用域的到期调度并如实落账）。

``workflow_budget_events`` 是 typed 事件账本（词表单一：
``budget_threshold_exceeded``），载荷含 run_id / cost / threshold /
cost_source——判定证据不可变。``(budget_id, run_id)`` 唯一 = 同一
budget 对同一 run 至多触发一次事件（重导入/重物化幂等）。

预算基数（诚实口径）：**已物化运行成本合计**（``cost_perf_summary``
成本块的求和，见 run_costs.py）——不含未物化 run 与非 run 消耗（纯
会话聊天用量不在工作流预算基数内，ADR-0338 披露）。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Index, Integer, JSON, String
from sqlalchemy import CheckConstraint

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class WorkflowBudget(Base):
    """成本预算（project / workflow 作用域）。"""

    __tablename__ = "workflow_budgets"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    #: project | workflow。
    scope = Column(String(16), nullable=False)
    project_id = Column(String(255), nullable=False)
    #: scope=workflow 时的目标工作流；scope=project 恒 NULL。
    workflow_id = Column(String(255), nullable=True)
    #: 阈值（micro-USD 整数；> 0）。
    threshold_micro_usd = Column(BigInteger, nullable=False)
    #: 统一预算口径维度（ADR-0341 WP2）：workflow_runs = 仅已物化精确
    #: 归属运行成本（v5 基数）；chat_sessions = 仅会话聊天合流口径；
    #: all = 两者合计（来源拆分披露）。默认 workflow_runs = v5 语义不变。
    usage_scope = Column(String(16), nullable=False, default="workflow_runs")
    #: opt-in：超阈值后暂停该作用域调度（tick 侧读取）。
    pause_scheduling = Column(Boolean, nullable=False, default=False)
    enabled = Column(Boolean, nullable=False, default=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("idx_workflow_budget_scope", "scope", "project_id", "workflow_id"),
        CheckConstraint(
            "scope IN ('project', 'workflow')", name="ck_workflow_budget_scope"),
        CheckConstraint(
            "threshold_micro_usd > 0", name="ck_workflow_budget_threshold_pos"),
    )


class WorkflowBudgetEvent(Base):
    """阈值事件账本（typed；append-only；(budget_id, run_id) 幂等）。"""

    __tablename__ = "workflow_budget_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    budget_id = Column(String(255), nullable=False)
    #: 反规范化项目域（预算删除后事件仍可按项目列账）。
    project_id = Column(String(255), nullable=True)
    #: 固定词表（CHECK 兜底）：budget_threshold_exceeded。
    event = Column(String(64), nullable=False, default="budget_threshold_exceeded")
    #: 触发归集的 run（可空：project 汇总面触发时为 NULL）。
    run_id = Column(String(255), nullable=True)
    cost_micro_usd = Column(BigInteger, nullable=True)
    threshold_micro_usd = Column(BigInteger, nullable=True)
    #: 触发时的 cost_source 投影（ADR-0329 四态）。
    cost_source = Column(String(16), nullable=True)
    scope = Column(String(16), nullable=True)
    #: 触发时的预算口径维度（ADR-0341 WP2；workflow_runs/chat_sessions/all）。
    usage_scope = Column(String(16), nullable=True)
    #: 口径来源拆分（scope=all 时：{"workflow_runs": n, "chat_sessions": m}）。
    usage_breakdown_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    __table_args__ = (
        Index("uq_workflow_budget_event_run", "budget_id", "run_id", unique=True),
        Index("idx_workflow_budget_event_budget", "budget_id", "created_at"),
        Index("idx_workflow_budget_event_project", "project_id", "created_at"),
        CheckConstraint(
            "event = 'budget_threshold_exceeded'",
            name="ck_workflow_budget_event_kind"),
    )


__all__ = ["WorkflowBudget", "WorkflowBudgetEvent"]
