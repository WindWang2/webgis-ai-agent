"""Regression tests for DATA-10 (deep-audit round 3):

execute_workflow_run previously held ONE DB session/transaction across the
entire multi-step tool loop — the pooled connection stayed checked out for the
whole run (pool exhaustion under concurrency) and a mid-loop failure committed
ALL prior steps' artifacts as an indistinguishable partial batch. Now each
step commits its artifact + lineage before the next tool dispatch, and a
failure rolls back only the current step.
"""
import json
import uuid

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.db_model import Organization, User
from app.models.project import Project, Workflow, Artifact
from app.services.workflow_engine import WorkflowEngine


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", echo=False)

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


def _seed_workflow(db, name="wf", steps_data=None):
    org = Organization(id=1, name="org", slug="org")
    db.add(org)
    db.commit()
    db.add(User(id="tx-owner", username="tx-owner", email="tx-owner@example.test", org_id=1, role="editor", is_active=True))
    db.commit()
    proj = Project(id="proj_1", name="p", org_id=1, owner_id="tx-owner", status="active")
    db.add(proj)
    db.commit()
    wf = Workflow(
        id=f"wf_{uuid.uuid4().hex[:8]}",
        project_id=proj.id,
        name=name,
        version=1,
        graph_spec={"steps": steps_data or []},
    )
    db.add(wf)
    db.commit()
    return wf


class _FakeRegistry:
    """Minimal ToolRegistry stand-in whose dispatch returns dicts or raises."""

    def __init__(self, results=None, fail_on=None):
        self.results = results or {}
        self.fail_on = fail_on
        self.calls = []
        self.args_calls = []

    async def dispatch(self, tool_name, tool_args, session_id=None):
        self.calls.append(tool_name)
        parsed_args = tool_args
        if isinstance(tool_args, str):
            try:
                parsed_args = json.loads(tool_args)
            except ValueError:
                parsed_args = {}
        self.args_calls.append((tool_name, dict(parsed_args or {})))
        if self.fail_on == tool_name:
            raise RuntimeError(f"tool {tool_name} exploded")
        return self.results.get(tool_name, {"success": True, "ref_id": f"ref:{tool_name}"})

    def tool_version(self, name):
        return "1.0#cv1"


def test_workflow_commits_each_step_and_produces_artifacts(db_session):
    """After a successful 2-step run, both artifacts + lineage must be durable
    (committed per-step) and the run completed."""
    db = db_session
    wf = _seed_workflow(db, steps_data=[
        {"step_id": "s1", "tool_name": "buffer_analysis", "args_template": {"dist": 100}, "input_bindings": {}, "dependencies": []},
        {"step_id": "s2", "tool_name": "clip", "args_template": {}, "input_bindings": {"source": "step_s1.result"}, "dependencies": ["s1"]},
    ])
    registry = _FakeRegistry(results={
        "buffer_analysis": {"success": True, "ref_id": "ref:b1"},
        "clip": {"success": True, "ref_id": "ref:c1"},
    })

    import asyncio

    run = asyncio.run(WorkflowEngine.execute_workflow_run(
        db=db, workflow_id=wf.id, tool_registry=registry, expected_project_id="proj_1", user_id="tx-owner", org_id=1, session_id="tx-session",
    ))
    assert run.status == "completed"
    assert len(registry.calls) == 2

    artifacts = db.execute(select(Artifact)).scalars().all()
    assert len(artifacts) == 2, "both step artifacts must be persisted"


def test_compiled_output_binding_reaches_downstream_tool_unwrapped(db_session):
    """F212：``step_s1.output`` 绑定把上游工具结果本体传给下游，而非 {"result": ...}。"""
    import asyncio

    db = db_session
    wf = _seed_workflow(db, steps_data=[
        {
            "step_id": "step_1", "tool_name": "buffer_analysis",
            "args_template": {"dist": 100}, "input_bindings": {},
            "dependencies": [], "output_names": ["output"],
        },
        {
            "step_id": "step_2", "tool_name": "clip",
            "args_template": {}, "input_bindings": {"target_layer": "step_1.output"},
            "dependencies": ["step_1"], "output_names": ["output"],
        },
    ])
    upstream_result = {
        "success": True, "ref_id": "ref:b1",
        "geojson": {"type": "FeatureCollection", "features": []},
    }
    registry = _FakeRegistry(results={
        "buffer_analysis": upstream_result,
        "clip": {"success": True, "ref_id": "ref:c1"},
    })

    run = asyncio.run(WorkflowEngine.execute_workflow_run(
        db=db, workflow_id=wf.id, tool_registry=registry,
        expected_project_id="proj_1", user_id="tx-owner", org_id=1,
        session_id="tx-session",
    ))
    assert run.status == "completed"
    clip_calls = [args for name, args in registry.args_calls if name == "clip"]
    assert len(clip_calls) == 1
    target_layer = clip_calls[0]["target_layer"]
    # 上游工具结果本体（经 ToolDispatchService 归一化/补充元数据），不是 {"result": ...} 包装。
    assert isinstance(target_layer, dict)
    assert "result" not in target_layer
    assert target_layer.get("success") is True
    assert target_layer.get("ref_id") == "ref:b1"


def test_failed_step_rolls_back_only_current_step(db_session):
    """When step 2 fails, step 1's artifact must remain durable (per-step
    commit) while step 2's partial artifact must NOT be persisted; run=failed."""
    db = db_session
    wf = _seed_workflow(db, steps_data=[
        {"step_id": "s1", "tool_name": "buffer_analysis", "args_template": {}, "input_bindings": {}, "dependencies": []},
        {"step_id": "s2", "tool_name": "explode", "args_template": {}, "input_bindings": {}, "dependencies": ["s1"]},
    ])
    registry = _FakeRegistry(results={"buffer_analysis": {"success": True, "ref_id": "ref:b1"}}, fail_on="explode")

    import asyncio

    run = asyncio.run(WorkflowEngine.execute_workflow_run(
        db=db, workflow_id=wf.id, tool_registry=registry, expected_project_id="proj_1", user_id="tx-owner", org_id=1, session_id="tx-session",
    ))
    assert run.status == "failed"
    assert "exploded" in (run.error_message or "")

    # Step 1's artifact was committed before the failure; step 2 never added one.
    artifacts = db.execute(select(Artifact)).scalars().all()
    assert len(artifacts) == 1, (
        f"DATA-10 regression: expected only step-1 artifact, got {len(artifacts)}"
    )
    assert artifacts[0].name.endswith("s1_output")


def test_failed_status_is_durable_when_manifest_build_raises(db_session, monkeypatch):
    """review #1744-4：except 分支置 failed 之后，若 manifest 构建/指纹
    计算/提交抛错，异常会穿出 _execute —— failed 状态必须**已经落库**。
    旧结构只在内存里置 failed：DB 行永久停在 status="running"（假 running），
    而 workflow_runs 没有任何 stale/恢复清扫面。"""
    import asyncio

    from app.models.project import WorkflowRun
    from app.services.workflow_engine import WorkflowEngine

    db = db_session
    wf = _seed_workflow(db, steps_data=[
        {"step_id": "s1", "tool_name": "explode", "args_template": {}, "input_bindings": {}, "dependencies": []},
    ])
    registry = _FakeRegistry(fail_on="explode")

    async def _boom(*args, **kwargs):
        raise RuntimeError("manifest build exploded")

    monkeypatch.setattr(WorkflowEngine, "_attach_outcome_context", _boom)

    with pytest.raises(RuntimeError, match="manifest build exploded"):
        asyncio.run(WorkflowEngine.execute_workflow_run(
            db=db, workflow_id=wf.id, tool_registry=registry, expected_project_id="proj_1", user_id="tx-owner", org_id=1, session_id="tx-session",
        ))

    # 新查询绕过会话身份映射：读到的必须是已提交的 DB 行状态。
    db.rollback()
    rows = db.execute(select(WorkflowRun)).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "failed", (
        "run row must be durably 'failed' even when the post-failure manifest "
        f"build raises; got {rows[0].status!r}"
    )
    assert "exploded" in (rows[0].error_message or "")


def test_cancelled_workflow_is_persisted_before_cancellation_propagates(db_session, monkeypatch):
    import asyncio
    from app.models.project import WorkflowRun
    import app.services.workflow_engine as module

    wf = _seed_workflow(db_session, steps_data=[
        {"step_id": "s1", "tool_name": "buffer_analysis", "args_template": {}, "input_bindings": {}, "dependencies": []},
    ])
    async def cancel_dispatch(*args, **kwargs):
        raise asyncio.CancelledError("client disconnected")
    monkeypatch.setattr(module, "_dispatch_step_via_service", cancel_dispatch)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(WorkflowEngine.execute_workflow_run(db=db_session, workflow_id=wf.id, tool_registry=_FakeRegistry(), expected_project_id="proj_1", user_id="tx-owner", org_id=1, session_id="tx-session"))
    db_session.expire_all()
    run = db_session.execute(select(WorkflowRun)).scalar_one()
    assert run.status == "cancelled"


def test_cancellation_before_step_loop_marks_cancelled_and_resets_context(db_session, monkeypatch):
    """P2: the mapspec-fingerprint await ran BEFORE the try/finally. A
    CancelledError there (the helper only catches Exception) escaped untrapped:
    the committed row stayed status="running" forever and the
    ToolExecutionContext leaked (INV-AUTH1)."""
    import asyncio

    from app.models.project import WorkflowRun
    from app.services.provenance.context import get_tool_execution_context

    wf = _seed_workflow(db_session, steps_data=[
        {"step_id": "s1", "tool_name": "buffer_analysis", "args_template": {}, "input_bindings": {}, "dependencies": []},
    ])

    async def _cancel_fingerprint(*args, **kwargs):
        assert get_tool_execution_context() is not None  # set before the await
        raise asyncio.CancelledError("client disconnected")

    monkeypatch.setattr(WorkflowEngine, "_session_mapspec_fingerprint", _cancel_fingerprint)

    async def _run_and_probe_context():
        try:
            await WorkflowEngine.execute_workflow_run(
                db=db_session, workflow_id=wf.id, tool_registry=_FakeRegistry(),
                expected_project_id="proj_1", user_id="tx-owner", org_id=1,
                session_id="tx-session",
            )
        except asyncio.CancelledError:
            return get_tool_execution_context()
        raise AssertionError("expected CancelledError to propagate")

    leaked_ctx = asyncio.run(_run_and_probe_context())
    assert leaked_ctx is None, (
        "INV-AUTH1 regression: ToolExecutionContext leaked after a cancellation "
        "that hit before the execution loop"
    )

    db_session.expire_all()
    run = db_session.execute(select(WorkflowRun)).scalar_one()
    assert run.status == "cancelled", (
        "run row must not stay 'running' when cancellation lands before the loop; "
        f"got {run.status!r}"
    )
