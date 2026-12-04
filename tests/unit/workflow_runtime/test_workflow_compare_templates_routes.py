"""Workflow Compare / Templates 路由测试（ADR-0324）。

mini FastAPI app + dependency override（先例 test_v6_inspector_api）：
覆盖 200 形状、422 RUN_WORKFLOW_MISMATCH / PARAMS_NOT_NAMED、404 缺 run /
非本人项目拒绝、409 WORKFLOW_REVISION_CONFLICT。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.auth import get_current_user
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRun
from app.schemas.project_schema import WorkflowCreate, WorkflowGraphSpec
from app.services.project_service import ProjectService

_ROUTES_DIR = Path(__file__).resolve().parents[3] / "app" / "api" / "routes"


def _load_route_module(name: str):
    """独立加载路由模块（绕过 app.api.routes.__init__ 全量路由链）。"""
    path = _ROUTES_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"standalone_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"standalone_{name}"] = module
    spec.loader.exec_module(module)
    return module


_GRAPH = {"steps": [
    {"step_id": "s1", "tool_name": "t_load", "args_template": {"path": "/a.gpkg"},
     "input_bindings": {}, "dependencies": []},
]}
_NAMED_INPUTS = {"type": "object",
                 "properties": {"path": {"type": "string", "step_id": "s1", "arg": "path"}}}


def _trace(step_status="success", seconds=1.0):
    return [{"step_id": "s1", "status": step_status, "duration_seconds": seconds}]


def _manifest(fp="af-1", seconds=1.0):
    return {
        "graph_fingerprint": "gf-1",
        "steps": [{"step_id": "s1", "tool_name": "t_load", "status": "success",
                   "args": {"path": "/a.gpkg"}}],
        "artifacts": [{"producing_step": "s1", "content_fingerprint": fp}],
    }


@pytest.fixture
def env():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(User(id="u1", username="owner", email="o@example.com", role="admin",
                is_active=True))
    db.add(User(id="u2", username="stranger", email="s@example.com", role="viewer",
                is_active=True))
    db.add(Project(id="p1", owner_id="u1", name="P1", status="active"))
    db.add(Project(id="p2", owner_id="u2", name="P2", status="active"))
    db.add(Workflow(id="wf1", project_id="p1", name="W1", version=1,
                    graph_spec=_GRAPH, inputs_schema=_NAMED_INPUTS))
    db.add(Workflow(id="wf2", project_id="p1", name="W2", version=1,
                    graph_spec=_GRAPH, inputs_schema=_NAMED_INPUTS))
    db.add(WorkflowRun(id="run-1", workflow_id="wf1", workflow_version=1,
                       project_id="p1", status="completed",
                       graph_snapshot=_GRAPH, execution_trace=_trace(seconds=1.0),
                       run_manifest=_manifest(fp="af-1"), input_bindings={"x": "1"}))
    db.add(WorkflowRun(id="run-2", workflow_id="wf1", workflow_version=1,
                       project_id="p1", status="failed",
                       graph_snapshot=_GRAPH, execution_trace=_trace("failed", 2.5),
                       run_manifest=_manifest(fp="af-2"), input_bindings={"x": "2"},
                       error_message="boom"))
    db.add(WorkflowRun(id="run-x", workflow_id="wf2", workflow_version=1,
                       project_id="p1", status="completed",
                       graph_snapshot=_GRAPH, execution_trace=_trace(),
                       run_manifest=_manifest(), input_bindings={}))
    db.commit()

    compare = _load_route_module("workflow_compare")
    templates = _load_route_module("workflow_templates")
    mini = FastAPI()
    mini.include_router(compare.router, prefix="/api/v1")
    mini.include_router(templates.router, prefix="/api/v1")
    mini.dependency_overrides[get_db] = lambda: db

    def client_for(user_id: str) -> TestClient:
        mini.dependency_overrides[get_current_user] = lambda: {"user_id": user_id}
        return TestClient(mini, raise_server_exceptions=False)

    yield {"client_for": client_for, "db": db}
    db.close()


# ── Run Compare ──────────────────────────────────────────────────────────


def test_compare_returns_step_diff(env):
    c = env["client_for"]("u1")
    res = c.get("/api/v1/projects/p1/workflows/wf1/runs/compare",
                params={"run_a": "run-1", "run_b": "run-2"})
    assert res.status_code == 200
    diff = res.json()["diff"]
    assert diff["run_a_id"] == "run-1" and diff["run_b_id"] == "run-2"
    assert diff["same_workflow"] is True
    assert diff["steps_added"] == [] and diff["steps_removed"] == []
    changes = {ch["step_id"]: ch for ch in diff["step_changes"]}
    assert changes["s1"]["status_a"] == "success"
    assert changes["s1"]["status_b"] == "failed"
    assert changes["s1"]["duration_delta_ms"] == 1500  # 整数毫秒
    assert changes["s1"]["fingerprint_a"] == "af-1"
    assert changes["s1"]["fingerprint_b"] == "af-2"
    assert diff["inputs_changed"] == ["x"]
    assert diff["summary"]["identical"] is False


def test_compare_cross_workflow_runs_rejected_422(env):
    c = env["client_for"]("u1")
    res = c.get("/api/v1/projects/p1/workflows/wf1/runs/compare",
                params={"run_a": "run-1", "run_b": "run-x"})
    assert res.status_code == 422
    detail = res.json()["detail"]
    assert detail["code"] == "RUN_WORKFLOW_MISMATCH"
    assert "run-x" in detail["runs"]


def test_compare_missing_run_404(env):
    c = env["client_for"]("u1")
    res = c.get("/api/v1/projects/p1/workflows/wf1/runs/compare",
                params={"run_a": "run-1", "run_b": "run-ghost"})
    assert res.status_code == 404


def test_compare_other_users_project_rejected(env):
    # u2 访问 u1 的项目 → 既有守卫 404（不泄漏存在性）。
    c = env["client_for"]("u2")
    res = c.get("/api/v1/projects/p1/workflows/wf1/runs/compare",
                params={"run_a": "run-1", "run_b": "run-2"})
    assert res.status_code == 404
    # u1 的 run 在 u2 的项目下同样不可见 → 404。
    c2 = env["client_for"]("u1")
    res2 = c2.get("/api/v1/projects/p2/workflows/wf1/runs/compare",
                  params={"run_a": "run-1", "run_b": "run-2"})
    assert res2.status_code == 404


# ── Templates ────────────────────────────────────────────────────────────


def _mk_workflow(db, name="源工作流"):
    """经真实 save_workflow 路径建源工作流（生产语义：规范化 + revision）。"""
    wf = ProjectService.save_workflow(
        db, "p1",
        WorkflowCreate(
            name=name,
            graph_spec=WorkflowGraphSpec.model_validate(_GRAPH),
            inputs_schema=_NAMED_INPUTS,
        ),
        user_id="u1",
    )
    assert wf is not None
    return wf.id


def test_save_template_route(env):
    db = env["db"]
    wf_id = _mk_workflow(db)
    c = env["client_for"]("u1")
    res = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/templates",
                 json={"name": "模板A", "description": "d"})
    assert res.status_code == 200
    view = res.json()["template"]
    assert view["name"] == "模板A"
    assert view["step_count"] == 1
    assert view["source_workflow_id"] == wf_id
    assert view["version"] >= 1


def test_save_template_unnamed_params_422(env):
    db = env["db"]
    db.add(Workflow(id="wf-n", project_id="p1", name="未命名", version=1,
                    graph_spec=_GRAPH, inputs_schema={"type": "object"}))
    db.commit()
    c = env["client_for"]("u1")
    res = c.post("/api/v1/projects/p1/workflows/wf-n/templates",
                 json={"name": "模板B"})
    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "PARAMS_NOT_NAMED"


def test_templates_list_and_instantiate_route(env):
    db = env["db"]
    wf_id = _mk_workflow(db)
    c = env["client_for"]("u1")
    saved = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/templates",
                   json={"name": "模板C"}).json()["template"]
    listing = c.get("/api/v1/projects/p1/workflow-templates")
    assert listing.status_code == 200
    assert [t["id"] for t in listing.json()["templates"]] == [saved["id"]]

    inst = c.post(f"/api/v1/projects/p1/workflow-templates/{saved['id']}/instantiate",
                  json={"name": "实例草稿"})
    assert inst.status_code == 200
    workflow = inst.json()["workflow"]
    assert workflow["version"] == 1
    assert workflow["name"] == "实例草稿"
    # 图逐字节复制自模板行（模板行已按 WorkflowStepSpec 规范化）。
    template_row = db.get(Workflow, saved["id"])
    assert workflow["graph_spec"]["steps"] == template_row.graph_spec["steps"]
    assert workflow["created_from_session"] is None


def test_template_routes_other_project_rejected(env):
    wf_id = _mk_workflow(env["db"])
    c = env["client_for"]("u2")
    assert c.post(f"/api/v1/projects/p1/workflows/{wf_id}/templates",
                  json={"name": "X"}).status_code == 404
    assert c.get("/api/v1/projects/p1/workflow-templates").status_code == 404


# ── 条件修订发布（P3-5：base_revision → 409）─────────────────────────────


def test_conditional_revision_save_and_conflict(env):
    db = env["db"]
    wf_id = _mk_workflow(db)
    c = env["client_for"]("u1")
    # base_revision 匹配 + 图变更 → 保存并发新修订（version 2）。
    changed_graph = {"steps": [
        {"step_id": "s1", "tool_name": "t_load", "args_template": {"path": "/changed.gpkg"},
         "input_bindings": {}, "dependencies": []},
    ]}
    ok = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/revisions",
                json={"base_revision": 1, "name": "改名", "graph_spec": changed_graph})
    assert ok.status_code == 200
    assert ok.json()["version"] == 2
    # 规范化持久化（review P2-3）：保存后的图与 pydantic 规范化形式一致。
    row = db.get(Workflow, wf_id)
    expected = WorkflowGraphSpec.model_validate(changed_graph).model_dump()
    assert row.graph_spec == expected
    # 过期 base_revision → 409 结构化冲突。
    stale = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/revisions",
                   json={"base_revision": 1, "name": "迟到者"})
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["code"] == "WORKFLOW_REVISION_CONFLICT"
    assert detail["current_version"] == 2
    # 未知 workflow → 404。
    missing = c.post("/api/v1/projects/p1/workflows/wf-ghost/revisions",
                     json={"base_revision": 1})
    assert missing.status_code == 404


def test_conditional_revision_rejects_template_row(env):
    """review P2-1：模板行不是可编辑草稿（revisions 打在模板 → 404）。"""
    db = env["db"]
    wf_id = _mk_workflow(db)
    c = env["client_for"]("u1")
    saved = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/templates",
                   json={"name": "模板X"}).json()["template"]
    res = c.post(f"/api/v1/projects/p1/workflows/{saved['id']}/revisions",
                 json={"base_revision": 1, "name": "改模板"})
    assert res.status_code == 404


def test_conditional_revision_cycle_graph_400(env):
    """review P2-5：环图 → validate_dag 拒绝 → 400（不发修订）。"""
    db = env["db"]
    wf_id = _mk_workflow(db)
    c = env["client_for"]("u1")
    cyclic = {"steps": [
        {"step_id": "a", "tool_name": "t", "args_template": {},
         "input_bindings": {}, "dependencies": ["b"]},
        {"step_id": "b", "tool_name": "t", "args_template": {},
         "input_bindings": {}, "dependencies": ["a"]},
    ]}
    res = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/revisions",
                 json={"base_revision": 1, "graph_spec": cyclic})
    assert res.status_code == 400
    assert db.get(Workflow, wf_id).version == 1  # 未发修订


def test_save_template_from_template_404(env):
    """模板不能作为模板源（is_template 守卫，与 revisions 对称）。"""
    db = env["db"]
    wf_id = _mk_workflow(db)
    c = env["client_for"]("u1")
    saved = c.post(f"/api/v1/projects/p1/workflows/{wf_id}/templates",
                   json={"name": "模板Y"}).json()["template"]
    res = c.post(f"/api/v1/projects/p1/workflows/{saved['id']}/templates",
                 json={"name": "套娃模板"})
    assert res.status_code == 404
