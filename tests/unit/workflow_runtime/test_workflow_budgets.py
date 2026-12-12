"""预算与阈值事件（ADR-0338 WP6）：CRUD 守卫、阈值判定、typed 事件
幂等（每 run 至多一次）、opt-in 调度暂停集合、事件账 append-only。

内存 SQLite（workflow_budgets/workflow_budget_events/workflow_runs）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRun
from app.services.workflow_runtime import budgets as BU
from app.services.workflow_runtime import run_costs as RC
from app.services.workflow_runtime.budgets import BudgetError

pytestmark = pytest.mark.unit

THRESHOLD = 10_000  # micro-USD


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin",
             is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf-a", project_id="p1", name="缓冲分析", version=1),
        Workflow(id="wf-b", project_id="p1", name="裁剪分析", version=1),
        WorkflowRun(id="run-1", workflow_id="wf-a", project_id="p1",
                    session_id="s1", status="completed"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _materialize_run_cost(db, run_id="run-1", cost=7000, source="provider"):
    run = db.get(WorkflowRun, run_id)
    summary = dict(run.cost_perf_summary or {})
    summary["cost"] = {
        "cost_scope": "run", "cost_total_micro_usd": cost,
        "cost_source": source, "tokens_total": 1,
    }
    run.cost_perf_summary = summary
    db.commit()
    return run


def test_create_budget_guards(db):
    with pytest.raises(BudgetError):
        BU.create_budget(db, project_id="p1", scope="team",
                         threshold_micro_usd=THRESHOLD, user_id="alice")
    with pytest.raises(BudgetError):
        BU.create_budget(db, project_id="p1", scope="workflow",
                         threshold_micro_usd=0, user_id="alice")
    with pytest.raises(BudgetError):
        BU.create_budget(db, project_id="p1", scope="workflow",
                         threshold_micro_usd=THRESHOLD, workflow_id="wf-zz",
                         user_id="alice")
    row = BU.create_budget(db, project_id="p1", scope="workflow",
                           threshold_micro_usd=THRESHOLD, workflow_id="wf-a",
                           pause_scheduling=True, user_id="alice")
    assert row.scope == "workflow" and row.workflow_id == "wf-a"
    assert row.enabled is True and row.pause_scheduling is True


def test_threshold_event_emitted_once_per_run(db):
    BU.create_budget(db, project_id="p1", scope="workflow",
                     threshold_micro_usd=THRESHOLD, workflow_id="wf-a",
                     user_id="alice")
    run = _materialize_run_cost(db, cost=7000)  # 低于阈值
    assert BU.evaluate_for_run(db, run) == []
    _materialize_run_cost(db, cost=12000)  # 越阈
    events = BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1"))
    assert len(events) == 1
    ev = events[0]
    assert ev.event == "budget_threshold_exceeded"
    assert ev.run_id == "run-1"
    assert ev.cost_micro_usd == 12000 and ev.threshold_micro_usd == THRESHOLD
    assert ev.cost_source == "provider"
    # 幂等：同 run 再评估 → 零新事件。
    assert BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1")) == []


def test_workflow_scope_isolation(db):
    # wf-a 预算不因 wf-b 的成本越阈。
    BU.create_budget(db, project_id="p1", scope="workflow",
                     threshold_micro_usd=THRESHOLD, workflow_id="wf-b",
                     user_id="alice")
    _materialize_run_cost(db, cost=999999)
    assert BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1")) == []
    # project 预算则匹配（run 属 p1）。
    BU.create_budget(db, project_id="p1", scope="project",
                     threshold_micro_usd=THRESHOLD, user_id="alice")
    events = BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1"))
    assert len(events) == 1 and events[0].scope == "project"


def test_pause_scheduling_optin_sets(db):
    BU.create_budget(db, project_id="p1", scope="workflow",
                     threshold_micro_usd=THRESHOLD, workflow_id="wf-a",
                     pause_scheduling=True, user_id="alice")
    # 未越阈：无暂停。
    assert BU.scheduling_paused_workflow_ids(db) == set()
    assert BU.scheduling_paused_project_ids(db) == set()
    _materialize_run_cost(db, cost=20000)
    BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1"))
    assert BU.scheduling_paused_workflow_ids(db) == {"wf-a"}
    # 禁用预算 → 实时解除（事件是历史证据，暂停是实时判定）。
    budget = BU.list_budgets(db, project_id="p1", user_id="alice")[0]
    BU.update_budget(db, budget.id, enabled=False, user_id="alice")
    assert BU.scheduling_paused_workflow_ids(db) == set()


def test_disabled_budget_not_evaluated(db):
    row = BU.create_budget(db, project_id="p1", scope="workflow",
                           threshold_micro_usd=THRESHOLD, workflow_id="wf-a",
                           user_id="alice")
    BU.update_budget(db, row.id, enabled=False, user_id="alice")
    _materialize_run_cost(db, cost=999999)
    assert BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1")) == []


def test_events_listing_and_delete_keeps_ledger(db):
    row = BU.create_budget(db, project_id="p1", scope="project",
                           threshold_micro_usd=THRESHOLD, user_id="alice")
    _materialize_run_cost(db, cost=20000)
    BU.evaluate_for_run(db, db.get(WorkflowRun, "run-1"))
    events = BU.list_events(db, project_id="p1", user_id="alice")
    assert len(events) == 1
    BU.delete_budget(db, row.id, user_id="alice")
    # 预算删了，事件账保留（append-only 证据）。
    assert len(BU.list_events(db, project_id="p1", user_id="alice")) == 1


def test_materialize_triggers_budget_link(db):
    # WP5→WP6 联动：物化路径触发评估（旁路面失败不炸读路径）。
    BU.create_budget(db, project_id="p1", scope="workflow",
                     threshold_micro_usd=THRESHOLD, workflow_id="wf-a",
                     user_id="alice")
    from app.models.db_model import ChatTurnRuntime
    db.add(ChatTurnRuntime(
        session_id="s1", turn_id="t-link", run_id="run-1",
        tokens_input=1, tokens_output=1, tokens_cache_read=0,
        tokens_cache_write=0, tokens_total=2, cost_total=50000,
        cost_source="provider", complete=True, status="applied"))
    db.commit()
    block = RC.materialize_run_cost(db, db.get(WorkflowRun, "run-1"))
    assert block["cost_total_micro_usd"] == 50000
    assert len(BU.list_events(db, project_id="p1", user_id="alice")) == 1


def test_batch_materialization_evaluates_once_per_scope(db):
    """ADR-0338 review P1-1：批量物化单次 commit + 每 (project, workflow)
    一次评估——事件记在作用域批量内首个新物化 run 上，不逐 run 重复
    告警（(budget_id, run_id) 唯一承诺不变）。"""
    from sqlalchemy import select

    from app.models.db_model import ChatTurnRuntime

    BU.create_budget(db, project_id="p1", scope="workflow",
                     threshold_micro_usd=THRESHOLD, workflow_id="wf-a",
                     user_id="alice")
    db.add(WorkflowRun(id="run-2", workflow_id="wf-a", project_id="p1",
                       session_id="s2", status="failed"))
    for i, rid in enumerate(("run-1", "run-2")):
        db.add(ChatTurnRuntime(
            session_id=f"s-batch-{i}", turn_id=f"t-batch-{i}", run_id=rid,
            tokens_input=1, tokens_output=1, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=2, cost_total=9000,
            cost_source="provider", complete=True, status="applied"))
    db.commit()
    runs = db.execute(
        select(WorkflowRun).where(
            WorkflowRun.status.in_(("completed", "failed")))
    ).scalars().all()
    assert RC.materialize_run_costs(db, runs) == 2
    events = BU.list_events(db, project_id="p1", user_id="alice")
    assert len(events) == 1
    assert events[0].run_id == "run-1"  # 首个新物化 run
    assert events[0].cost_micro_usd == 18_000  # 基数 = 已物化合计
    # 幂等：再跑批量零新物化零新事件。
    assert RC.materialize_run_costs(db, runs) == 0
    assert len(BU.list_events(db, project_id="p1", user_id="alice")) == 1
    # 批量去重评估只代表作用域告警一次；未被代表的 run 后续单独评估
    # 仍会合法产生自己的事件（每 run 至多一次承诺不变）。
    assert len(BU.evaluate_for_run(db, db.get(WorkflowRun, "run-2"))) == 1
    assert BU.evaluate_for_run(db, db.get(WorkflowRun, "run-2")) == []
