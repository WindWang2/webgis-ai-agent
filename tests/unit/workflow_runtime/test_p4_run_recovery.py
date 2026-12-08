"""ADR-0334 WP4（失败节点续跑）+ WP5（对比差异重跑）单测。

oracle：续跑 ≥8 / 差异重跑 ≥5。引擎面走与 test_reproducible_gis_runtime
同款共享 Engine 基建（drop+recreate 项目域表）；路由面用 TestClient +
SessionLocal 重定向 + 引擎方法 stub（服务/编排逻辑的真实路径）。

复用口径（DECISIONS D4）：种子复用 = 引擎既有指纹门——上游完成步骤
不重复执行（registry 调用数即证据）、输入漂移拒绝、产物不可重建拒绝。
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import Engine, Base, SessionLocal
from app.schemas.project_schema import WorkflowStepSpec
from app.services.workflow_engine import WorkflowEngine
from app.services.workflow_runtime.run_recovery import (
    diff_selected_steps,
    extract_peer_step_args,
    find_idempotent_resume_child,
    inspect_resume_target,
)


# ── 基建（与 test_reproducible_gis_runtime 同款纪律）──────────────────

_PROJECT_DOMAIN_TABLES = (
    "map_products", "artifact_lineages", "artifact_revisions", "artifacts",
    "workflow_runs", "workflow_revisions", "workflows",
    "project_datasets", "carto_project_facts", "projects",
)


@pytest.fixture
def db():
    from pathlib import Path

    Path("./data").mkdir(parents=True, exist_ok=True)
    metadata_tables = [
        t for t in Base.metadata.sorted_tables
        if t.name in _PROJECT_DOMAIN_TABLES
    ]
    for tbl in reversed(metadata_tables):
        tbl.drop(bind=Engine, checkfirst=True)
    for tbl in metadata_tables:
        tbl.create(bind=Engine, checkfirst=True)
    for tbl in Base.metadata.sorted_tables:
        if tbl.name not in _PROJECT_DOMAIN_TABLES:
            tbl.create(bind=Engine, checkfirst=True)


class _RecordingRegistry:
    """记录 (tool, args) 的 fake registry；可指定对哪个工具抛错。"""

    def __init__(self, fail_on: str | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.fail_on = fail_on

    def tool_version(self, name):
        return "1.0#test"

    def list_tools(self):
        return ["query_local_poi", "aggregate_admin_regions", "generate_chart"]

    def tool_names(self):
        return ["query_local_poi", "aggregate_admin_regions", "generate_chart"]

    async def dispatch(self, name, args, session_id=None):
        # dispatch 的 args 由引擎解析后传入（dict）；记录原样快照。
        self.calls.append((name, dict(args) if isinstance(args, dict) else {"_raw": str(args)}))
        if self.fail_on and name == self.fail_on:
            raise RuntimeError(f"tool {name} exploded (test)")
        from app.services.session_data import session_data_manager

        ref_id = await session_data_manager.store(session_id or "s", {
            "type": "FeatureCollection", "features": [
                {"type": "Feature", "geometry": {"type": "Point", "coordinates": [i, i]},
                 "properties": {"value": i}} for i in range(3)
            ],
        }, prefix="p4-recovery")
        return {"success": True, "ref_id": ref_id, "feature_count": 3}


def _three_step_spec():
    return [
        WorkflowStepSpec(step_id="s1", tool_name="query_local_poi", capability="poi_query",
                         args_template={"query": "小学"},
                         input_bindings={"query": "binding:query"}),
        WorkflowStepSpec(step_id="s2", tool_name="aggregate_admin_regions",
                         capability="admin_aggregation", dependencies=["s1"],
                         args_template={"group_field": "district"}),
        WorkflowStepSpec(step_id="s3", tool_name="generate_chart", dependencies=["s2"]),
    ]


def _mk_project_and_workflow(project_id, workflow_id, steps, name="wf"):
    from app.models.db_model import Organization, User
    from app.models.project import Project, Workflow

    with SessionLocal() as s:
        s.merge(User(id="u_a92", username="a92", email="a92@example.com",
                     password_hash="x", role="viewer", is_active=True))
        s.merge(Organization(id=1, name="org-a92", slug="org-a92"))
        s.add(Project(id=project_id, name="p", owner_id="u_a92"))
        s.add(Workflow(id=workflow_id, project_id=project_id, name=name, version=1,
                       graph_spec={"steps": [st.model_dump() for st in steps]}))
        s.commit()


def _completed_run(project_id, workflow_id, steps):
    reg = _RecordingRegistry()
    session_id = "p4r-" + uuid.uuid4().hex
    with SessionLocal() as db:
        run = asyncio.run(WorkflowEngine.execute_workflow_run(
            db=db, workflow_id=workflow_id, tool_registry=reg,
            session_id=session_id, expected_project_id=project_id,
        ))
    assert run.status == "completed"
    return run, reg, session_id


def _failed_run(project_id, workflow_id, steps):
    """s1 完成、s2 失败的部分运行（completed_steps=[s1]）。

    返回 (run, reg, session_id)——续跑/重跑必须复用同一 session
    （产物按会话存储解析；路由面由 continuation_session 保证）。"""
    reg = _RecordingRegistry(fail_on="aggregate_admin_regions")
    session_id = "p4r-" + uuid.uuid4().hex
    with SessionLocal() as db:
        run = asyncio.run(WorkflowEngine.execute_workflow_run(
            db=db, workflow_id=workflow_id, tool_registry=reg,
            session_id=session_id, expected_project_id=project_id,
        ))
    assert run.status == "failed"
    assert list(run.completed_steps or []) == ["s1"]
    return run, reg, session_id


# ── WP4：失败节点续跑 ─────────────────────────────────────────────────


def test_resume_run_records_parent_and_reuses_completed(db):
    """失败 run 续跑：新 run 记 parent_run_id；s1 按指纹复用（不重跑）、
    s2/s3 重新执行。"""
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    failed, _reg, prior_session = _failed_run(project_id, workflow_id, _three_step_spec())

    reg2 = _RecordingRegistry()
    with SessionLocal() as db:
        child = asyncio.run(WorkflowEngine.resume_run(
            db=db, prior_run_id=failed.id, tool_registry=reg2,
            session_id=prior_session, expected_project_id=project_id,
        ))
    assert child.status == "completed"
    assert child.id != failed.id
    assert child.parent_run_id == failed.id          # 血缘入账
    assert child.resume_from_node is None            # 无 from_node 的恢复
    # s1 复用：本轮只执行 s2/s3（指纹复用证据 = 调用数）。
    assert [name for name, _ in reg2.calls] == ["aggregate_admin_regions", "generate_chart"]
    assert set(child.completed_steps or []) == {"s1", "s2", "s3"}


def test_rerun_steps_records_parent_and_resume_from_node(db):
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    run1, _reg, prior_session = _completed_run(project_id, workflow_id, _three_step_spec())

    reg2 = _RecordingRegistry()
    with SessionLocal() as db:
        child = asyncio.run(WorkflowEngine.rerun_steps(
            db=db, prior_run_id=run1.id, tool_registry=reg2,
            from_steps={"s2"}, expected_project_id=project_id,
            session_id=prior_session,
        ))
    assert child.parent_run_id == run1.id
    assert child.resume_from_node == "s2"
    assert [name for name, _ in reg2.calls] == ["aggregate_admin_regions", "generate_chart"]


def test_rerun_steps_invalidates_only_descendants(db):
    """from s2 → s1 种子复用（零调用）、s2/s3 重跑；from s1 → 全重跑。"""
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    run1, _reg, prior_session = _completed_run(project_id, workflow_id, _three_step_spec())

    reg2 = _RecordingRegistry()
    with SessionLocal() as db:
        asyncio.run(WorkflowEngine.rerun_steps(
            db=db, prior_run_id=run1.id, tool_registry=reg2,
            from_steps={"s2"}, expected_project_id=project_id,
            session_id=prior_session,
        ))
    assert len(reg2.calls) == 2  # s1 复用（未重执行）

    reg3 = _RecordingRegistry()
    with SessionLocal() as db:
        asyncio.run(WorkflowEngine.rerun_steps(
            db=db, prior_run_id=run1.id, tool_registry=reg3,
            from_steps={"s1"}, expected_project_id=project_id,
            session_id=prior_session,
        ))
    assert [name for name, _ in reg3.calls] == [
        "query_local_poi", "aggregate_admin_regions", "generate_chart"]


def test_rerun_steps_unknown_node_raises(db):
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    run1, _reg, prior_session = _completed_run(project_id, workflow_id, _three_step_spec())
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="not found in workflow graph"):
            asyncio.run(WorkflowEngine.rerun_steps(
                db=db, prior_run_id=run1.id, tool_registry=_RecordingRegistry(),
                from_steps=["nope"], expected_project_id=project_id,
                session_id="p4r-" + uuid.uuid4().hex,
            ))


def test_rerun_steps_cycle_graph_rejected_as_typed_cycle(db):
    """图成环（篡改 graph_snapshot）：CYCLE_DETECTED typed 拒绝（422 词表）。"""
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    run1, _reg, prior_session = _completed_run(project_id, workflow_id, _three_step_spec())
    from app.models.project import WorkflowRun

    with SessionLocal() as db:
        row = db.get(WorkflowRun, run1.id)
        cyclic_graph = {"steps": [
            {"step_id": "a", "tool_name": "query_local_poi", "dependencies": ["b"]},
            {"step_id": "b", "tool_name": "generate_chart", "dependencies": ["a"]},
        ]}
        row.graph_snapshot = cyclic_graph
        db.commit()
    facts = inspect_resume_target(
        cyclic_graph, "a", validate_dag_fn=WorkflowEngine.validate_dag
    )
    assert facts.ok is False and facts.code == "CYCLE_DETECTED"


def test_input_fingerprint_drift_blocks_reuse(db):
    """指纹变化时不复用：输入数据集指纹漂移 → 引擎拒绝（typed 409 词）。"""
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    failed, _reg, prior_session = _failed_run(project_id, workflow_id, _three_step_spec())
    with SessionLocal() as db:
        from app.models.project import WorkflowRun

        row = db.get(WorkflowRun, failed.id)
        row.input_dataset_fingerprints = {"ds1": "stale-fp"}
        db.commit()
        with pytest.raises(ValueError, match="fingerprints changed"):
            asyncio.run(WorkflowEngine.resume_run(
                db=db, prior_run_id=failed.id, tool_registry=_RecordingRegistry(),
                session_id="p4r-" + uuid.uuid4().hex,
                expected_project_id=project_id,
            ))


def test_resume_preconditions_non_failed_run_rejected(db):
    """非 failed run 的引擎级拒绝（completed 不可恢复）。"""
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    run1, _reg, prior_session = _completed_run(project_id, workflow_id, _three_step_spec())
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="only failed/cancelled"):
            asyncio.run(WorkflowEngine.resume_run(
                db=db, prior_run_id=run1.id, tool_registry=_RecordingRegistry(),
                session_id="p4r-" + uuid.uuid4().hex,
                expected_project_id=project_id,
            ))


def test_resume_artifact_loss_rejected_no_silent_rerun(db):
    """种子产物丢失 → 拒绝（不静默全量重跑）——复用口径的诚实边界。"""
    from sqlalchemy import delete as sa_delete

    from app.models.project import Artifact, ArtifactLineage

    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    failed, _reg, prior_session = _failed_run(project_id, workflow_id, _three_step_spec())
    with SessionLocal() as db:
        db.execute(sa_delete(ArtifactLineage).where(ArtifactLineage.workflow_run_id == failed.id))
        db.execute(sa_delete(Artifact).where(Artifact.project_id == project_id))
        db.commit()
        with pytest.raises(ValueError, match="no longer reconstructable"):
            asyncio.run(WorkflowEngine.resume_run(
                db=db, prior_run_id=failed.id, tool_registry=_RecordingRegistry(),
                session_id="p4r-" + uuid.uuid4().hex,
                expected_project_id=project_id,
            ))


# ── WP4：幂等（D8）与服务纯函数 ───────────────────────────────────────


def test_find_idempotent_resume_child_completed_reused_failed_allows_new(db):
    from app.models.project import WorkflowRun

    with SessionLocal() as s:
        s.add(WorkflowRun(
            id="parent-1", workflow_id="wf_x", project_id="p_x", status="failed",
        ))
        s.add(WorkflowRun(
            id="child-1", workflow_id="wf_x", project_id="p_x", status="completed",
            parent_run_id="parent-1", resume_from_node="s2",
        ))
        s.add(WorkflowRun(
            id="child-2", workflow_id="wf_x", project_id="p_x", status="failed",
            parent_run_id="parent-2", resume_from_node="s2",
        ))
        s.commit()
        hit = find_idempotent_resume_child(s, "parent-1", "s2")
        assert hit is not None and hit.id == "child-1"      # completed → 复用
        assert find_idempotent_resume_child(s, "parent-2", "s2") is None  # failed → 新请求
        assert find_idempotent_resume_child(s, "parent-1", "s9") is None  # 不同 from_node


def test_inspect_resume_target_node_not_found():
    graph = {"steps": [{"step_id": "s1", "tool_name": "t", "dependencies": []}]}
    facts = inspect_resume_target(graph, "ghost", validate_dag_fn=WorkflowEngine.validate_dag)
    assert facts.ok is False and facts.code == "NODE_NOT_FOUND"


def test_extract_peer_args_and_diff_selection():
    from app.models.project import WorkflowRun

    run_a = WorkflowRun(
        id="a", workflow_id="wf", project_id="p", status="completed",
        graph_snapshot={"steps": [
            {"step_id": "s1", "tool_name": "t1", "args_template": {"q": 1}, "dependencies": []},
            {"step_id": "s2", "tool_name": "t2", "args_template": {"g": 2}, "dependencies": ["s1"]},
        ]},
        run_manifest={"steps": [
            {"step_id": "s1", "tool_name": "t1", "args": {"q": 1}},
            {"step_id": "s2", "tool_name": "t2", "args": {"g": 2}},
        ]},
    )
    run_b = WorkflowRun(
        id="b", workflow_id="wf", project_id="p", status="completed",
        graph_snapshot={"steps": [
            {"step_id": "s1", "tool_name": "t1", "args_template": {"q": 9}, "dependencies": []},
            {"step_id": "s2", "tool_name": "t2", "args_template": {"g": 2}, "dependencies": ["s1"]},
        ]},
        run_manifest={"steps": [
            {"step_id": "s1", "tool_name": "t1", "args": {"q": 9}},
            {"step_id": "s2", "tool_name": "t2", "args": {"g": 2}},
        ]},
    )
    # s1 参数不同（差异），s2 相同；选中 s1 + 未变化的 s2 → 后者 422 词。
    assert diff_selected_steps(run_a, run_b, ["s1"]) == []
    assert diff_selected_steps(run_a, run_b, ["s2"]) == ["s2"]
    args, missing = extract_peer_step_args(run_b, ["s1"])
    assert args == {"s1": {"q": 9}} and missing == []
    args2, missing2 = extract_peer_step_args(
        WorkflowRun(id="c", workflow_id="wf", project_id="p", status="completed",
                    run_manifest={"steps": []}),
        ["s1"],
    )
    assert args2 == {} and missing2 == ["s1"]


# ── WP4/WP5：路由面（TestClient + SessionLocal 重定向 + 引擎 stub）────


@pytest.fixture
def api(db, monkeypatch):
    from app.models.db_model import Organization, User
    from app.models.project import Project, Workflow

    seed = SessionLocal()
    try:
        seed.merge(User(id="u_route", username="route", email="route@example.com",
                        password_hash="x", role="admin", is_active=True))
        seed.merge(Organization(id=2, name="org-route", slug="org-route"))
        seed.add(Project(id="p_route", name="p", owner_id="u_route"))
        seed.add(Workflow(id="wf_route", project_id="p_route", name="wf", version=1))
        seed.commit()
    finally:
        seed.close()

    from app.main import app
    from app.core.auth import get_current_user
    from app.core.database import get_db

    def override_get_db():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u_route", "org_id": None, "role": "admin"}
    # 引擎通路 stub：路由预检走真实 DB 行，执行体返回既有 run 行（隔离真实执行）。
    async def fake_rerun_steps(db, prior_run_id, tool_registry, **kwargs):
        from app.models.project import WorkflowRun

        row = db.get(WorkflowRun, prior_run_id)
        roots = kwargs.get("from_steps") or []
        child = WorkflowRun(
            id="child_" + uuid.uuid4().hex[:8], workflow_id=row.workflow_id,
            project_id=row.project_id, status="completed",
            parent_run_id=prior_run_id,
            resume_from_node=(",".join(roots))[:128] or None,
            input_bindings={}, input_dataset_fingerprints={},
            execution_trace=[], outputs={}, cost_perf_summary={},
            completed_steps=[], started_at=row.started_at,
        )
        db.add(child)
        db.commit()
        db.refresh(child)
        return child

    monkeypatch.setattr(WorkflowEngine, "rerun_steps", fake_rerun_steps)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_user, None)


def _seed_run(run_id: str, *, status: str = "failed", graph: dict | None = None,
              manifest: dict | None = None, workflow_id: str = "wf_route"):
    from app.models.db_model import Conversation
    from app.models.project import WorkflowRun

    with SessionLocal() as s:
        sid = "sess-route-" + run_id  # continuation 守卫要求持久证据会话（真实 Conversation 行）
        s.add(Conversation(id=sid, user_id="u_route"))
        s.add(WorkflowRun(
            id=run_id, workflow_id=workflow_id, workflow_version=1,
            project_id="p_route", status=status,
            session_id=sid,
            graph_snapshot=graph or {"steps": [
                {"step_id": "s1", "tool_name": "query_local_poi",
                 "args_template": {"query": "小学"},
                 "input_bindings": {"query": "binding:query"},
                 "dependencies": [], "output_names": ["o"], "capability": "poi_query",
                 "description": ""},
                {"step_id": "s2", "tool_name": "aggregate_admin_regions",
                 "args_template": {"group_field": "district"}, "dependencies": ["s1"],
                 "output_names": ["o"], "capability": "admin_aggregation", "description": ""},
            ]},
            run_manifest=manifest,
            completed_steps=["s1"] if status == "failed" else ["s1", "s2"],
        ))
        s.commit()


def test_resume_from_node_route_guard_non_failed(api):
    _seed_run("r_done", status="completed")
    resp = api.post(
        "/api/v1/projects/p_route/runs/r_done/resume",
        json={"from_node": "s2"},
    )
    assert resp.status_code == 409
    assert resp.json()["data"]["code"] == "RUN_NOT_RESUMABLE"


def test_resume_from_node_route_guard_node_not_found(api):
    _seed_run("r_fail", status="failed")
    resp = api.post(
        "/api/v1/projects/p_route/runs/r_fail/resume",
        json={"from_node": "ghost"},
    )
    assert resp.status_code == 422
    assert resp.json()["data"]["code"] == "NODE_NOT_FOUND"


def test_resume_from_node_route_guard_cycle(api):
    _seed_run("r_cyc", status="failed", graph={"steps": [
        {"step_id": "a", "tool_name": "t", "dependencies": ["b"]},
        {"step_id": "b", "tool_name": "t", "dependencies": ["a"]},
    ]})
    resp = api.post(
        "/api/v1/projects/p_route/runs/r_cyc/resume",
        json={"from_node": "a"},
    )
    assert resp.status_code == 422
    assert resp.json()["data"]["code"] == "CYCLE_DETECTED"


def test_resume_from_node_route_happy_path_and_idempotent(api):
    """from_node 续跑：新 run（引擎 stub 记 parent）；二次调用幂等返回同 run。"""
    _seed_run("r_happy", status="failed")
    resp1 = api.post("/api/v1/projects/p_route/runs/r_happy/resume", json={"from_node": "s2"})
    assert resp1.status_code == 200, resp1.text
    body1 = resp1.json()
    assert body1["parent_run_id"] == "r_happy"
    assert body1["resume_from_node"] == "s2"
    resp2 = api.post("/api/v1/projects/p_route/runs/r_happy/resume", json={"from_node": "s2"})
    assert resp2.status_code == 200
    assert resp2.json()["id"] == body1["id"]  # 幂等：不产生第二个子 run


def test_rerun_diff_route_happy_path(api):
    manifest = {"steps": [
        {"step_id": "s1", "tool_name": "query_local_poi", "args": {"query": "中学"}},
        {"step_id": "s2", "tool_name": "aggregate_admin_regions", "args": {"group_field": "district"}},
    ]}
    _seed_run("rd_base", status="completed")  # args = graph args_template（query=小学）
    _seed_run("rd_peer", status="completed", manifest=manifest)
    resp = api.post(
        "/api/v1/projects/p_route/runs/rd_base/rerun-diff",
        json={"peer_run_id": "rd_peer", "step_ids": ["s1"]},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["peer_run_id"] == "rd_peer"
    assert body["parent_run_id"] == "rd_base"
    assert "s1" in body["rerun_steps"]
    assert body["arg_overridden_steps"] == ["s1"]


def test_rerun_diff_route_workflow_mismatch(api):
    _seed_run("rd_m1", status="completed")
    _seed_run("rd_m2", status="completed", workflow_id="wf_other")
    resp = api.post(
        "/api/v1/projects/p_route/runs/rd_m1/rerun-diff",
        json={"peer_run_id": "rd_m2", "step_ids": ["s1"]},
    )
    assert resp.status_code == 422
    assert resp.json()["data"]["code"] == "WORKFLOW_MISMATCH"


def test_rerun_diff_route_step_not_in_diff(api):
    """未变化步骤不在差异集 → 422 STEP_NOT_IN_DIFF（不跑无差异重跑）。"""
    manifest = {"steps": [
        {"step_id": "s1", "tool_name": "query_local_poi", "args": {"query": "小学"}},
        {"step_id": "s2", "tool_name": "aggregate_admin_regions", "args": {"group_field": "district"}},
    ]}
    _seed_run("rd_same1", status="completed")
    _seed_run("rd_same2", status="completed", manifest=manifest)
    resp = api.post(
        "/api/v1/projects/p_route/runs/rd_same1/rerun-diff",
        json={"peer_run_id": "rd_same2", "step_ids": ["s2"]},
    )
    assert resp.status_code == 422
    assert resp.json()["data"]["code"] == "STEP_NOT_IN_DIFF"


def test_rerun_diff_route_peer_params_unavailable(api):
    graph = {"steps": [
        {"step_id": "s1", "tool_name": "query_local_poi",
         "args_template": {"query": "中学"},
         "input_bindings": {"query": "binding:query"},
         "dependencies": [], "output_names": ["o"], "capability": "poi_query",
         "description": ""},
        {"step_id": "s2", "tool_name": "aggregate_admin_regions",
         "args_template": {"group_field": "town"}, "dependencies": ["s1"],
         "output_names": ["o"], "capability": "admin_aggregation", "description": ""},
    ]}
    manifest = {"steps": [
        {"step_id": "s1", "tool_name": "query_local_poi", "args": {"query": "中学"}},
        {"step_id": "s2", "tool_name": "aggregate_admin_regions"},  # 无 args
    ]}
    _seed_run("rd_pa1", status="completed")
    _seed_run("rd_pa2", status="completed", graph=graph, manifest=manifest)
    # s2 确有参数差异（graph args_template town vs district）但 peer manifest
    # 缺 args → 差异真实存在而参数不可得 → PEER_PARAMS_UNAVAILABLE（诚实降级）。
    resp = api.post(
        "/api/v1/projects/p_route/runs/rd_pa1/rerun-diff",
        json={"peer_run_id": "rd_pa2", "step_ids": ["s1", "s2"]},
    )
    assert resp.status_code == 422
    assert resp.json()["data"]["code"] == "PEER_PARAMS_UNAVAILABLE"


def test_rerun_steps_arg_overrides_reach_execution(db):
    """WP5 引擎面：arg_overrides 改写选中步骤 args 并传导到执行与快照。"""
    project_id, workflow_id = f"proj_{uuid.uuid4().hex[:8]}", f"wf_{uuid.uuid4().hex[:8]}"
    _mk_project_and_workflow(project_id, workflow_id, _three_step_spec())
    run1, _reg, prior_session = _completed_run(project_id, workflow_id, _three_step_spec())

    reg2 = _RecordingRegistry()
    with SessionLocal() as db:
        child = asyncio.run(WorkflowEngine.rerun_steps(
            db=db, prior_run_id=run1.id, tool_registry=reg2,
            from_steps={"s1"},
            arg_overrides={"s1": {"query": "中学"}},
            expected_project_id=project_id,
            session_id=prior_session,
        ))
    assert child.status == "completed"
    # arg_overrides → diff: 前缀（与 from_node resume 幂等键空间隔离）。
    assert child.resume_from_node == "diff:s1"
    # s1 以 peer 参数重跑（args 传导到 dispatch；引擎解析后的 args 为 JSON 串）。
    executed_raw = reg2.calls[0][1]
    executed = executed_raw if "query" in executed_raw else json.loads(executed_raw["_raw"])
    assert executed.get("query") == "中学"
    # 子 run 的 graph_snapshot 如实记录改参（INV-SNAP1）。
    steps = {s["step_id"]: s for s in (child.graph_snapshot or {}).get("steps", [])}
    assert steps["s1"]["args_template"]["query"] == "中学"


def test_resume_child_unique_index_blocks_duplicate_non_failed(db):
    """review P1-3：部分唯一索引——同 (parent, from_node) 的第二个非
    failed 子 run 被 DB 拒绝；failed 子 run 不占键位（可再续跑）。"""
    from sqlalchemy.exc import IntegrityError

    from app.models.project import Project, Workflow, WorkflowRun
    from app.models.db_model import User

    with SessionLocal() as s:
        s.merge(User(id="u_a92", username="a92", email="a92@example.com",
                     password_hash="x", role="viewer", is_active=True))
        s.add(Project(id="p_uq", name="p", owner_id="u_a92"))
        s.add(Workflow(id="wf_uq", project_id="p_uq", name="w", version=1))
        s.add(WorkflowRun(id="parent-uq", workflow_id="wf_uq", project_id="p_uq",
                          status="failed"))
        s.commit()
        s.add(WorkflowRun(id="child-1", workflow_id="wf_uq", project_id="p_uq",
                          status="completed", parent_run_id="parent-uq",
                          resume_from_node="s2"))
        s.commit()
        s.add(WorkflowRun(id="child-2", workflow_id="wf_uq", project_id="p_uq",
                          status="running", parent_run_id="parent-uq",
                          resume_from_node="s2"))
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()
        # failed 子 run 不占键位
        s.add(WorkflowRun(id="child-3", workflow_id="wf_uq", project_id="p_uq",
                          status="failed", parent_run_id="parent-uq",
                          resume_from_node="s2"))
        s.commit()
        ids = [r.id for r in s.execute(
            select(WorkflowRun).where(WorkflowRun.parent_run_id == "parent-uq")
        ).scalars().all()]
        assert set(ids) == {"child-1", "child-3"}


def test_rerun_diff_child_keyspace_disjoint_from_resume(db):
    """review P2：rerun-diff 子 run 的 resume_from_node 带 diff: 前缀——
    不会被 from_node resume 的幂等查找误命中。"""
    from app.models.project import WorkflowRun

    with SessionLocal() as s:
        s.add(WorkflowRun(id="parent-d", workflow_id="wf_uq", project_id="p_uq",
                          status="failed"))
        s.add(WorkflowRun(id="diff-child", workflow_id="wf_uq", project_id="p_uq",
                          status="completed", parent_run_id="parent-d",
                          resume_from_node="diff:s2"))
        s.commit()
        # resume(parent-d, from_node="s2") 不应命中 diff 子 run。
        assert find_idempotent_resume_child(s, "parent-d", "s2") is None
        assert find_idempotent_resume_child(s, "parent-d", "diff:s2") is not None
