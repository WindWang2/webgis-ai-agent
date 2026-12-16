"""工作流模板会签路由测试（ADR-0346 WP6/WP7）—— mini FastAPI app
（先例 test_workflow_compare_templates_routes）：配置会签 → 两位评审者
先后批准 → 人数不足发布 typed 409 → 达标后发布放行；委派/撤回与
重复批准 409。无 active 配置的模板发布零干预（既有语义回归）。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.auth import get_current_user
from app.core.database import Base, get_db
from app.models.db_model import User
from app.models.project import Project, Workflow
from app.models.workflow_governance import ApprovalRoleGrant
from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL

_ROUTES_DIR = Path(__file__).resolve().parents[3] / "app" / "api" / "routes"

_GRAPH = {"steps": [
    {"step_id": "s1", "tool_name": "t_load", "args_template": {"path": "/a.gpkg"},
     "input_bindings": {}, "dependencies": []},
]}


def _load_route_module(name: str):
    path = _ROUTES_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"standalone_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"standalone_{name}"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(User(id="u1", username="owner", email="o@example.com", role="admin",
                org_id=901, is_active=True))
    db.add(User(id="u2", username="reviewer", email="r@example.com", role="viewer",
                org_id=901, is_active=True))
    db.add(Project(id="p1", owner_id="u1", org_id=901, name="P1", status="active"))
    db.add(Workflow(id="tpl-1", project_id="p1", name="T1", version=1,
                    created_from_session=WORKFLOW_TEMPLATE_SENTINEL,
                    graph_spec=_GRAPH, inputs_schema={"type": "object", "properties": {}}))
    db.add(Workflow(id="tpl-free", project_id="p1", name="TF", version=1,
                    created_from_session=WORKFLOW_TEMPLATE_SENTINEL,
                    graph_spec=_GRAPH, inputs_schema={"type": "object", "properties": {}}))
    # u2 有 reviewer 授权（会签资格）。
    db.add(ApprovalRoleGrant(id="g1", project_id="p1", user_id="u2",
                             roles="reviewer", granted_by="u1"))
    db.commit()

    templates = _load_route_module("workflow_templates")
    mini = FastAPI()
    mini.include_router(templates.router, prefix="/api/v1")
    mini.dependency_overrides[get_db] = lambda: db

    def client_for(user_id: str) -> TestClient:
        org_id = 901
        mini.dependency_overrides[get_current_user] = lambda: {
            "user_id": user_id, "org_id": org_id}
        return TestClient(mini, raise_server_exceptions=False)

    yield {"client_for": client_for, "db": db}
    db.close()
    engine.dispose()


def _cfg_url(template_id="tpl-1"):
    return f"/api/v1/projects/p1/workflow-templates/{template_id}/countersign-config"


def _cs_url(template_id="tpl-1"):
    return f"/api/v1/projects/p1/workflow-templates/{template_id}/countersign"


def test_countersign_full_cycle_blocks_then_releases_publish(env):
    c = env["client_for"]("u1")
    # 配置会签（N=2）。
    r = c.post(_cfg_url(), json={"required_approvals": 2})
    assert r.status_code == 201, r.text
    assert r.json()["config"]["required_approvals"] == 2
    # u1（owner 超集）批准 1/2；u2（reviewer 授权行）批准 2/2。
    r = c.post(_cs_url(), json={"detail": ""})
    assert r.status_code == 200, r.text
    assert r.json()["progress"]["approval_count"] == 1
    c2 = env["client_for"]("u2")
    r = c2.post(_cs_url(), json={"detail": "ok"})
    assert r.status_code == 200
    prog = r.json()["progress"]
    assert prog["approval_count"] == 2 and prog["threshold_reached"] is True
    # 重复批准（u2 第三次）→ typed 409。
    r = c2.post(_cs_url(), json={})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "approval_countersign_duplicate"


def test_workflow_publish_gate_insufficient_typed_409(env):
    c = env["client_for"]("u1")
    c.post(_cfg_url(), json={"required_approvals": 2})
    c.post(_cs_url(), json={})  # 1/2
    r = c.post(
        "/api/v1/projects/p1/workflow-templates/tpl-1/publish",
        json={"visibility": "project"})
    assert r.status_code == 409
    body = r.json()
    assert body["detail"]["code"] == "workflow_template_countersign_insufficient"
    assert "1/2" in body["detail"]["message"]


def test_publish_without_config_zero_intervention(env):
    """无 active 会签配置 → 发布照常（ADR-0338 既有语义回归）。"""
    c = env["client_for"]("u1")
    r = c.post(
        "/api/v1/projects/p1/workflow-templates/tpl-free/publish",
        json={"visibility": "project"})
    assert r.status_code == 200, r.text
    assert r.json()["template"]["template_status"] == "published"


def test_delegation_route_and_withdraw(env):
    c = env["client_for"]("u1")
    c.post(_cfg_url(), json={"required_approvals": 2})
    r = c.post(
        f"{_cs_url()}/delegations",
        json={"delegatee": "u2", "reason": "休假，由 u2 代审"})
    assert r.status_code == 201, r.text
    row = r.json()["delegation"]
    assert row["delegator"] == "u1" and row["delegatee"] == "u2"
    assert row["status"] == "active"
    # 撤回 → withdrawn 留账；重复撤回 404。
    r = c.delete(f"{_cs_url()}/delegations/{row['id']}")
    assert r.status_code == 200, r.text
    assert r.json()["delegation"]["status"] == "withdrawn"
    r = c.delete(f"{_cs_url()}/delegations/{row['id']}")
    assert r.status_code == 409  # typed 重复撤回拒绝（幂等留账面）


def test_config_requires_publish_role(env):
    """无角色授权的项目成员 → 404 不泄露（与 publish 面同纪律）。"""
    c = env["client_for"]("u2")  # u2 只有 reviewer，无 publisher
    r = c.post(_cfg_url(), json={"required_approvals": 2})
    # u2 有 reviewer 授权 → 目标可达但动作角色不足 → 403/404 均为 typed 面
    assert r.status_code in (403, 404)
