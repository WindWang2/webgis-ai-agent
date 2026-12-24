"""统一预算口径（ADR-0341 WP2，服务级）：usage_scope 词表与守卫、chat
只读聚合（session_source_policies 桥）、chat_sessions/all 口径评估、
每日合成触发键幂等、来源拆分披露、通知联动、run 物化联动。

内存 SQLite（users/projects/workflows/runs/budgets/chat 台账真实表 +
服务层直调）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import ChatTurnRuntime, ChatUsageRecord, SessionSourcePolicyRow, User
from app.models.project import Project, Workflow, WorkflowRun
from app.models.workflow_budget import WorkflowBudgetEvent
from app.models.workflow_notifications import WorkflowNotification
from app.services.workflow_runtime import budgets as B
from app.services.workflow_runtime.budgets import BudgetError

pytestmark = pytest.mark.unit

ORG_A = 801
PROJ = "proj-v6b"
SESSION = "sess-v6b-1"


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="b@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="budget"),
        Workflow(id="wf-1", project_id=PROJ, name="流", version=1,
                 graph_spec={"steps": []}),
    ])
    s.add(SessionSourcePolicyRow(session_id=SESSION, project_id=PROJ))
    s.add(ChatTurnRuntime(session_id=SESSION, turn_id="t1", cost_total=15_000_000,
                          cost_source="provider", status="applied"))
    # 带外行（``oob:`` 命名空间，无 turn 面）—— review F171：挂在 turn t1 上的
    # 逐笔明细是 t1 汇总的组成部分，只计一次（不得再与汇总相加）。
    s.add(ChatUsageRecord(session_id=SESSION, turn_id="oob:title_gen:t1", call_seq=0,
                          kind="assistant", cost_total=1_000_000))
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _materialized_run(db, *, cost=2_000_000, status="completed"):
    run = WorkflowRun(
        id=f"run-{cost}", workflow_id="wf-1", project_id=PROJ,
        status=status,
        started_at=datetime.now(dt_timezone.utc).replace(tzinfo=None),
        completed_at=datetime.now(dt_timezone.utc).replace(tzinfo=None) + timedelta(seconds=5),
        cost_perf_summary={"cost": {
            "cost_scope": "run", "cost_total_micro_usd": cost,
            "cost_source": "provider", "tokens_total": 10,
            "usage_rows": 1, "aggregated_at": "2026-12-13T00:00:00",
        }},
    )
    db.add(run)
    db.commit()
    return run


def test_usage_scope_vocabulary_rejected(db):
    with pytest.raises(BudgetError) as ei:
        B.create_budget(db, project_id=PROJ, scope="project",
                        threshold_micro_usd=1_000_000, usage_scope="tokens",
                        user_id="owner", org_id=ORG_A)
    assert ei.value.code == "BUDGET_USAGE_SCOPE_INVALID"


def test_chat_scope_requires_project_scope(db):
    with pytest.raises(BudgetError) as ei:
        B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id="wf-1",
                        threshold_micro_usd=1_000_000, usage_scope="chat_sessions",
                        user_id="owner", org_id=ORG_A)
    assert ei.value.code == "BUDGET_USAGE_SCOPE_REQUIRES_PROJECT"


def test_project_chat_cost_totals_aggregate(db):
    totals = B.project_chat_cost_totals(db, PROJ)
    # turn 15M + 带外 record 1M = 16M；全 provider → provider。
    assert totals["cost_total_micro_usd"] == 16_000_000
    assert totals["cost_source"] == "provider"
    assert totals["sessions_counted"] == 1


def test_chat_cost_totals_empty_project_zero(db):
    totals = B.project_chat_cost_totals(db, "proj-none")
    assert totals["cost_total_micro_usd"] == 0
    assert totals["sessions_counted"] == 0


def test_evaluate_for_run_chat_scope_budget(db):
    """review P2-5：run 物化触发面只服务 workflow_runs 口径——chat 口径
    预算在 run 物化链上不评估（读路径 evaluate_usage_budgets 专属）。"""
    budget = B.create_budget(db, project_id=PROJ, scope="project",
                             threshold_micro_usd=10_000_000,
                             usage_scope="chat_sessions",
                             user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, cost=0)
    assert B.evaluate_for_run(db, run) == []
    events = B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(events) == 1
    assert events[0].budget_id == budget.id
    assert events[0].usage_scope == "chat_sessions"
    assert events[0].cost_micro_usd == 16_000_000


def test_evaluate_for_run_workflow_runs_scope_only(db):
    """run 物化链：workflow_runs 口径正常触发；chat 口径零触发（P2-5）。"""
    B.create_budget(db, project_id=PROJ, scope="project",
                    threshold_micro_usd=10_000_000,
                    usage_scope="workflow_runs",
                    user_id="owner", org_id=ORG_A)
    chat_budget = B.create_budget(db, project_id=PROJ, scope="project",
                                  threshold_micro_usd=10_000_000,
                                  usage_scope="chat_sessions",
                                  user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, cost=2_000_000)  # chat 16M 不入 runs 基数
    events = B.evaluate_for_run(db, run)
    assert events == []  # 2M < 10M：workflow_runs 不越阈；chat 口径不触发
    assert db.query(WorkflowBudgetEvent).filter_by(
        budget_id=chat_budget.id).count() == 0


def test_evaluate_usage_budgets_daily_idempotent(db):
    B.create_budget(db, project_id=PROJ, scope="project",
                    threshold_micro_usd=10_000_000,
                    usage_scope="chat_sessions",
                    user_id="owner", org_id=ORG_A)
    first = B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    second = B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(first) == 1
    assert second == []
    assert first[0].run_id.startswith("chat:")


def test_evaluate_usage_budgets_all_scope_breakdown(db):
    B.create_budget(db, project_id=PROJ, scope="project",
                    threshold_micro_usd=10_000_000,
                    usage_scope="all", user_id="owner", org_id=ORG_A)
    _materialized_run(db, cost=2_000_000)
    events = B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(events) == 1
    assert events[0].usage_scope == "all"
    breakdown = dict(events[0].usage_breakdown_json or {})
    assert breakdown["workflow_runs"] == 2_000_000
    assert breakdown["chat_sessions"] == 16_000_000


def test_budget_view_carries_usage_scope(db):
    budget = B.create_budget(db, project_id=PROJ, scope="project",
                             threshold_micro_usd=5_000_000,
                             usage_scope="all", user_id="owner", org_id=ORG_A)
    view = B.budget_view(budget)
    assert view["usage_scope"] == "all"


def test_budget_notification_emitted(db):
    B.create_budget(db, project_id=PROJ, scope="project",
                    threshold_micro_usd=10_000_000,
                    usage_scope="chat_sessions",
                    user_id="owner", org_id=ORG_A)
    _materialized_run(db, cost=0)
    B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    notes = list(db.query(WorkflowNotification).filter_by(project_id=PROJ))
    assert len(notes) == 1
    assert notes[0].type == "budget_threshold_exceeded"
    payload = dict(notes[0].payload_json or {})
    assert payload["usage_scope"] == "chat_sessions"


def test_materialization_skips_chat_budget_read_path_covers(db):
    """review P2-5：物化链不触发 chat 口径；读路径评估补事件（每日幂等）。"""
    from app.services.workflow_runtime.run_costs import materialize_run_cost

    budget = B.create_budget(db, project_id=PROJ, scope="project",
                             threshold_micro_usd=10_000_000,
                             usage_scope="chat_sessions",
                             user_id="owner", org_id=ORG_A)
    run = WorkflowRun(id="run-raw", workflow_id="wf-1", project_id=PROJ,
                      status="completed",
                      started_at=datetime.now(dt_timezone.utc).replace(tzinfo=None),
                      completed_at=datetime.now(dt_timezone.utc).replace(tzinfo=None))
    db.add(run)
    db.commit()
    block = materialize_run_cost(db, run)  # 无成本记录 → cost_scope=none
    assert block is not None
    assert db.query(WorkflowBudgetEvent).filter_by(budget_id=budget.id).count() == 0
    events = B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(events) == 1  # chat 基数 16M ≥ 10M → 读路径事件在账
    assert events[0].cost_micro_usd == 16_000_000


def test_evaluate_usage_budgets_requires_read_access(db):
    with pytest.raises(BudgetError) as ei:
        B.evaluate_usage_budgets(db, project_id=PROJ, user_id="outsider",
                                 org_id=999)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"
