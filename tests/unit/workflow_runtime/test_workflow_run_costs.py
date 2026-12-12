"""运行成本归集（ADR-0338 WP5）：三级归因（run 精确 / session 摊派 /
none 诚实降级）、cost_source 四态闭合、幂等物化、预算基数口径、
时间序列投影。

内存 SQLite（chat_turn_runtime + workflow_runs 真实表）；
不触执行引擎（归集点 = 读路径，DECISIONS D-3）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import ChatTurnRuntime, User
from app.models.project import Project, Workflow, WorkflowRun
from app.services.workflow_runtime import run_costs as RC

pytestmark = pytest.mark.unit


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
    ])
    s.add(WorkflowRun(id="run-1", workflow_id="wf-a", project_id="p1",
                      session_id="sess-1", status="completed"))
    s.add(WorkflowRun(id="run-2", workflow_id="wf-a", project_id="p1",
                      session_id="sess-2", status="failed"))
    s.add(WorkflowRun(id="run-live", workflow_id="wf-a", project_id="p1",
                      session_id="sess-3", status="running"))
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _turn(db, run_id=None, session_id=None, *, tin=10, tout=5,
          cost=1000, source="provider"):
    db.add(ChatTurnRuntime(
        session_id=session_id or "sess-x", turn_id=f"t-{run_id}-{source}-{cost}-{len(db.dirty)}",
        run_id=run_id, tokens_input=tin, tokens_output=tout,
        tokens_cache_read=0, tokens_cache_write=0,
        tokens_total=tin + tout, cost_total=cost, cost_source=source,
        complete=True, status="applied"))
    db.commit()


def test_run_scope_exact_attribution(db):
    _turn(db, run_id="run-1", session_id="sess-1", tin=100, tout=50, cost=5000)
    _turn(db, run_id="run-1", session_id="sess-1", tin=10, tout=5, cost=100)
    _turn(db, run_id="other-run", session_id="sess-1", cost=999999)  # 不归属 run-1
    block = RC.run_cost_snapshot(db, db.get(WorkflowRun, "run-1"))
    assert block["cost_scope"] == "run"
    assert block["cost_total_micro_usd"] == 5100
    assert block["tokens_input"] == 110 and block["tokens_output"] == 55
    assert block["cost_source"] == "provider"
    assert block["usage_rows"] == 2


def test_session_fallback_attribution_disclosed(db):
    # run-2 无 run_id 归属行 → 会话级摊派（cost_scope=session 如实披露）。
    _turn(db, session_id="sess-2", cost=700, source="estimated")
    block = RC.run_cost_snapshot(db, db.get(WorkflowRun, "run-2"))
    assert block["cost_scope"] == "session"
    assert block["cost_total_micro_usd"] == 700


def test_no_usage_none_honest(db):
    # 无任何记录 → scope=none、cost=None（不造数）。
    block = RC.run_cost_snapshot(db, db.get(WorkflowRun, "run-2"))
    assert block["cost_scope"] == "none"
    assert block["cost_total_micro_usd"] is None
    assert block["cost_source"] == "unknown"


def test_cost_source_closure_vocabulary(db):
    # 全 provider → provider；掺 estimated → mixed；掺 unknown → mixed；
    # 全 unknown → unknown 且金额 None。
    cases = [
        (["provider", "provider"], 300, "provider"),
        (["estimated", "estimated"], 300, "estimated"),
        (["provider", "estimated"], 300, "mixed"),
        (["provider", "unknown"], 300, "mixed"),
        (["unknown", "unknown"], 300, "mixed"),
    ]
    for i, (sources, cost, expect) in enumerate(cases):
        rid = f"run-src-{i}"
        db.add(WorkflowRun(id=rid, workflow_id="wf-a", project_id="p1",
                           status="completed"))
        for j, src in enumerate(sources):
            db.add(ChatTurnRuntime(
                session_id="sess-x", turn_id=f"tc-{i}-{j}", run_id=rid,
                tokens_input=1, tokens_output=1, tokens_cache_read=0,
                tokens_cache_write=0, tokens_total=2, cost_total=cost,
                cost_source=src, complete=True, status="applied"))
        db.commit()
        block = RC.run_cost_snapshot(db, db.get(WorkflowRun, rid))
        assert block["cost_source"] == expect, (sources, block)
        # 金额 = 每 turn cost × turn 数（unknown 闭合 → None 不造数）。
        expect_total = None if expect == "unknown" else cost * len(sources)
        assert block["cost_total_micro_usd"] == expect_total


def test_materialize_idempotent_and_terminal_only(db):
    _turn(db, run_id="run-1", session_id="sess-1", cost=1234)
    block = RC.materialize_run_cost(db, db.get(WorkflowRun, "run-1"))
    assert block is not None and block["cost_total_micro_usd"] == 1234
    stored = RC.run_cost_block(db.get(WorkflowRun, "run-1"))
    assert stored["cost_total_micro_usd"] == 1234
    # 第二次物化：已存在 → None（幂等）。
    assert RC.materialize_run_cost(db, db.get(WorkflowRun, "run-1")) is None
    # running run 不物化。
    assert RC.materialize_run_cost(db, db.get(WorkflowRun, "run-live")) is None
    assert RC.run_cost_block(db.get(WorkflowRun, "run-live")) is None


def test_workflow_cost_totals_budget_basis(db):
    _turn(db, run_id="run-1", session_id="sess-1", cost=2000)
    _turn(db, run_id="run-2", session_id="sess-2", cost=500)
    RC.materialize_run_costs(db, db.execute(
        select(WorkflowRun).where(WorkflowRun.status.in_(("completed", "failed")))
    ).scalars().all())
    totals = RC.workflow_cost_totals(db, workflow_id="wf-a")
    assert totals["cost_total_micro_usd"] == 2500
    assert totals["runs_counted"] == 2
    # 未物化 run 不进基数。
    _turn(db, run_id="run-live", session_id="sess-3", cost=88888)
    totals = RC.workflow_cost_totals(db, workflow_id="wf-a")
    assert totals["cost_total_micro_usd"] == 2500


def test_totals_exclude_session_apportioned_blocks(db):
    """ADR-0338 review P2-2：session 摊派块如实展示但不进预算基数——
    摊派会把同一会话成本按 run 数重复计入（诚实口径：基数只认
    cost_scope=run 的精确归属块）。"""
    _turn(db, session_id="sess-1", cost=7000)  # 会话级行（run_id=None）
    block = RC.materialize_run_cost(db, db.get(WorkflowRun, "run-1"))
    assert block["cost_scope"] == "session"
    assert block["cost_total_micro_usd"] == 7000
    totals = RC.workflow_cost_totals(db, workflow_id="wf-a")
    assert totals == {"cost_total_micro_usd": 0, "runs_counted": 0}


def test_cost_time_series_sorted(db):
    blocks = [
        {"aggregated_at": "2026-12-12T03:00:00", "cost_total_micro_usd": 2,
         "cost_source": "provider", "cost_scope": "run", "tokens_total": 2},
        {"aggregated_at": "2026-12-12T01:00:00", "cost_total_micro_usd": 1,
         "cost_source": "provider", "cost_scope": "run", "tokens_total": 1},
    ]
    series = RC.cost_time_series(blocks)
    assert [p["at"] for p in series] == [
        "2026-12-12T01:00:00", "2026-12-12T03:00:00"]
