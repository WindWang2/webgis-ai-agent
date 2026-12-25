"""Workflow Runtime V5 —— API 契约测试（Wave 11）。

TestClient smoke：端点可达、认证强制（401）、owner 隔离（404）、
输入界（422）。持久层用临时 SQLite 工厂注入 service 单例。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.services.workflow_runtime import service as SV
from app.services.workflow_runtime.reuse import ReuseIndex
from app.services.workflow_runtime.store import InstanceStore


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    fac = sessionmaker(bind=engine)
    SV.reset_service()
    monkeypatch.setattr(
        SV, "_service",
        SV.WorkflowRuntimeService(
            store=InstanceStore(factory=fac),
            registry=SV.PackageRegistry(factory=fac),
            reuse_index=ReuseIndex(factory=fac)))

    from app.core.auth import get_current_user
    from app.main import app

    # 功能用例的主体必须是已授权 writer；viewer/scope 失败面由
    # tests/unit/test_write_scope_enforcement.py 独立锁定。
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "alice", "role": "editor"}
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.pop(get_current_user, None)
    SV.reset_service()


_AUTH = {"Authorization": "Bearer test"}


def test_all_endpoints_require_auth(client, monkeypatch):
    """无认证 → 401（安全红线）。"""
    from app.core.auth import get_current_user

    # 移除 fixture 的认证 override，恢复真实依赖
    client.app.dependency_overrides.pop(get_current_user, None)
    r = client.get("/api/v1/workflow-runtime/packages")
    assert r.status_code == 401, r.status_code
    r2 = client.post("/api/v1/workflow-runtime/instances", json={})
    assert r2.status_code in (401, 422)


def test_register_publish_resolve_flow(client):
    """注册 → 发布 → 版本清单（编译真实走 V4 编译器）。"""
    r = client.post("/api/v1/workflow-runtime/packages/register", json={
        "query": "对工厂污染源周边做缓冲区分析并评估影响范围",
    }, headers=_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] and body["package"]["status"] == "draft"
    pkg = body["package"]
    r2 = client.post(
        f"/api/v1/workflow-runtime/packages/{pkg['package_id']}/publish",
        json={"version": pkg["version"]}, headers=_AUTH)
    assert r2.status_code == 200 and r2.json()["package"]["status"] == "published"
    r3 = client.get(
        f"/api/v1/workflow-runtime/packages/{pkg['package_id']}/versions",
        headers=_AUTH)
    assert r3.status_code == 200 and len(r3.json()["versions"]) == 1


def test_register_rejects_unmapped_query(client):
    r = client.post("/api/v1/workflow-runtime/packages/register", json={
        "query": "",
    }, headers=_AUTH)
    assert r.status_code == 422  # pydantic 输入界


def test_instance_not_found_is_404(client):
    r = client.get("/api/v1/workflow-runtime/instances/wi-nonexistent",
                   headers=_AUTH)
    assert r.status_code == 404


def test_changes_input_bound(client):
    """changes 超界 → 422（≤16 硬界）。"""
    r = client.post("/api/v1/workflow-runtime/instances/wi-x/changes", json={
        "changes": [{"dimension": "data", "target_kind": "data_role",
                     "target": "x"}] * 17,
    }, headers=_AUTH)
    assert r.status_code == 422


def test_cross_owner_register_same_package_id_succeeds(client):
    """B-1 回归：同 (package_id, version) 不同 owner 各自注册成功
    （全局唯一曾使第二条消息永久 409 = attach 自失效 + 跨租户投毒）。"""
    from app.core.auth import get_current_user

    r1 = client.post("/api/v1/workflow-runtime/packages/register", json={
        "query": "对工厂污染源周边做缓冲区分析并评估影响范围",
    }, headers=_AUTH)
    assert r1.status_code == 200
    client.app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "bob", "role": "editor"}
    r2 = client.post("/api/v1/workflow-runtime/packages/register", json={
        "query": "对工厂污染源周边做缓冲区分析并评估影响范围",
    }, headers=_AUTH)
    assert r2.status_code == 200, r2.text
    # bob 解析到自己的包（而非 404/409）
    pkg = r2.json()["package"]
    r3 = client.get(
        f"/api/v1/workflow-runtime/packages/{pkg['package_id']}/versions",
        headers=_AUTH)
    assert r3.status_code == 200


def test_owner_isolation_between_users(client, monkeypatch):
    """alice 的包对 bob 不可见（owner 隔离，404 不泄漏存在性）。"""
    from app.core.auth import get_current_user

    r = client.post("/api/v1/workflow-runtime/packages/register", json={
        "query": "对工厂污染源周边做缓冲区分析并评估影响范围",
    }, headers=_AUTH)
    pkg = r.json()["package"]
    # 切换为 bob
    client.app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "bob", "role": "editor"}
    r2 = client.get(
        f"/api/v1/workflow-runtime/packages/{pkg['package_id']}/versions",
        headers=_AUTH)
    assert r2.status_code == 404
    r3 = client.get("/api/v1/workflow-runtime/instances", headers=_AUTH)
    assert r3.json()["instances"] == []


def _foreign_session_db(monkeypatch):
    """security F-02：SessionLocal → SQLite with a conversation owned by bob."""
    from app.models.db_model import Conversation, User

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    fac = sessionmaker(bind=eng)
    with fac() as db:
        db.add(User(id="bob", username="bob", email="bob@x.io",
                    password_hash="x"))
        db.add(Conversation(id="sess-bob", user_id="bob"))
        db.commit()
    monkeypatch.setattr("app.core.database.SessionLocal", fac)


def test_create_instance_rejects_foreign_session(client, monkeypatch):
    _foreign_session_db(monkeypatch)
    r = client.post("/api/v1/workflow-runtime/instances", json={
        "package_id": "whatever", "session_id": "sess-bob",
    }, headers=_AUTH)
    assert r.status_code == 404, r.text
    assert "Session not found" in r.text


def test_clone_instance_rejects_foreign_session(client, monkeypatch):
    _foreign_session_db(monkeypatch)
    r = client.post("/api/v1/workflow-runtime/instances/inst-x/clone", json={
        "session_id": "sess-bob",
    }, headers=_AUTH)
    assert r.status_code == 404, r.text
    assert "Session not found" in r.text


@pytest.mark.parametrize("route,payload", [
    ("packages/register", {"query": "污染源缓冲区分析", "project_id": "victim-project"}),
    ("instances", {"package_id": "victim-package", "session_id": "", "project_id": "victim-project"}),
])
def test_project_write_authority_checked_before_workflow_side_effects(client, monkeypatch, route, payload):
    from contextlib import nullcontext
    from app.core import database
    from app.services.project_service import ProjectService

    calls = []
    monkeypatch.setattr(database, "SessionLocal", lambda: nullcontext(None))
    def deny(db, project_id, *, user_id, org_id):
        calls.append((project_id, user_id))
        return None
    monkeypatch.setattr(ProjectService, "get_project_for_write", deny)
    response = client.post(f"/api/v1/workflow-runtime/{route}", json=payload, headers=_AUTH)
    assert response.status_code == 404, response.text
    assert calls == [("victim-project", "alice")]


def test_f248_publish_checks_project_scope_and_write(client, monkeypatch):
    """R5 F248：发布必须带匹配的 project_id 且通过项目写权限校验。"""
    from fastapi import HTTPException
    from app.api.routes import workflow_runtime as WR

    async def _auth(project_id, user):
        if project_id not in ("", "p1"):
            raise HTTPException(status_code=404, detail="not found")

    monkeypatch.setattr(WR, "_authorize_project_write", _auth)
    reg = client.post("/api/v1/workflow-runtime/packages/register", json={
        "query": "对工厂污染源周边做缓冲区分析并评估影响范围",
        "project_id": "p1",
    }, headers=_AUTH)
    assert reg.status_code == 200, reg.text
    pkg = reg.json()["package"]
    url = f"/api/v1/workflow-runtime/packages/{pkg['package_id']}/publish"
    # 缺 project_id（空串）不会命中 p1 的包行
    assert client.post(url, json={"version": pkg["version"]},
                       headers=_AUTH).status_code == 404
    # 只有读权限的项目 p2：写权限检查拒绝
    assert client.post(url, json={"version": pkg["version"], "project_id": "p2"},
                       headers=_AUTH).status_code == 404
    ok = client.post(url, json={"version": pkg["version"], "project_id": "p1"},
                     headers=_AUTH)
    assert ok.status_code == 200, ok.text
    assert ok.json()["package"]["status"] == "published"


def test_f286_anonymous_instance_owner_scope_roundtrip(client, monkeypatch):
    """R5 F286：匿名按 session_id 创建实例后，后续读/列表使用同一派生域。"""
    from contextlib import asynccontextmanager
    from fastapi import FastAPI
    from app.api.routes import workflow_runtime as WR
    from app.core.auth import get_current_user
    from app.core.database import Base as _Base
    from app.models.db_model import Conversation
    from app.services import org_quota

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    _Base.metadata.create_all(engine)
    fac = sessionmaker(bind=engine)
    with fac() as db:
        db.add(Conversation(id="sess-anon", user_id=None, owner_token="tok-anon"))
        db.commit()
    monkeypatch.setattr("app.core.database.SessionLocal", fac)

    @asynccontextmanager
    async def _admission(user):
        yield "1"

    async def _enforce(user, **kwargs):
        return "1"

    monkeypatch.setattr(org_quota, "serialized_admission", _admission)
    monkeypatch.setattr(org_quota, "enforce_for_principal", _enforce)
    anon = {"user_id": "anonymous", "role": "anonymous"}
    mini = FastAPI()
    mini.include_router(WR.router, prefix="/api/v1")
    mini.dependency_overrides[get_current_user] = lambda: anon
    try:
        from app.services.workflow_runtime import service as SV
        from app.services.workflow_runtime.service import owner_scope_for

        session_owner = owner_scope_for(anon, "sess-anon")
        compiled = SV._service.compile_and_register(
            "对工厂污染源周边做缓冲区分析并评估影响范围",
            owner_scope=session_owner, project_id="", org_id="1")
        pkg = compiled["package"]
        with TestClient(mini) as mini_client:
            created = mini_client.post(
                "/api/v1/workflow-runtime/instances",
                json={"package_id": pkg["package_id"], "version": pkg["version"],
                      "session_id": "sess-anon"},
                headers={**_AUTH, "X-Session-Token": "tok-anon"})
            assert created.status_code == 200, created.text
            instance_id = created.json()["instance"]["instance_id"]
            # 同一会话凭证 → 可读（修复前 owner 为 "anonymous" 恒 404）
            detail = mini_client.get(
                f"/api/v1/workflow-runtime/instances/{instance_id}",
                headers={**_AUTH, "X-Session-Token": "tok-anon"})
            assert detail.status_code == 200, detail.text
            # 无会话凭证 → 不泄露存在性
            denied = mini_client.get(
                f"/api/v1/workflow-runtime/instances/{instance_id}",
                headers=_AUTH)
            assert denied.status_code == 404
            listed = mini_client.get(
                "/api/v1/workflow-runtime/instances",
                params={"session_id": "sess-anon"},
                headers={**_AUTH, "X-Session-Token": "tok-anon"})
            assert listed.status_code == 200, listed.text
            assert any(r["instance_id"] == instance_id
                       for r in listed.json()["instances"])
    finally:
        engine.dispose()
