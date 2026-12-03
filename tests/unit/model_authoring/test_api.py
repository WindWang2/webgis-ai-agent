"""模型作者域 REST 契约测试（TestClient smoke）。

端点可达、认证强制（401）、slug 冲突（409）、CAS 冲突（409）、验证
findings 投影。注意：本文件的 fixture 把 `_authorize_project_write`
monkeypatch 成放行 —— 项目写权限（403）路径由
`tests/unit/model_authoring/test_r1_r2_regressions.py`（服务层项目派生）
与真实 route 闸的探针覆盖；此处专注契约形状。发布/实例化链依赖 compile
模块（同域），随本域单测一起回归。持久层用临时 SQLite 工厂注入 service
单例。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.services.model_authoring.service import (
    ModelAuthoringService,
)
from app.services.model_authoring.store import ModelDraftStore


def _fac():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _doc_payload(slug_name: str = "设施统计模型") -> dict:
    return {
        "schema_version": "1",
        "name": slug_name,
        "description": "按行政区统计设施",
        "source": {"kind": "manual", "ref": ""},
        "params": [],
        "nodes": [
            {"node_id": "src", "kind": "data_input", "role": "facility"},
            {"node_id": "agg", "kind": "analysis",
             "capability": "admin_aggregation"},
            {"node_id": "cart", "kind": "cartography"},
            {"node_id": "out", "kind": "output"},
        ],
        "edges": [
            {"from_node": "src", "to_node": "agg"},
            {"from_node": "agg", "to_node": "cart"},
            {"from_node": "cart", "to_node": "out"},
        ],
        "output_node_ids": ["out"],
        "layout": {"src": {"x": 100, "y": 100}},
    }


@pytest.fixture
def client(monkeypatch):
    fac = _fac()
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.store import InstanceStore
    from app.services.workflow_runtime.reuse import ReuseIndex

    SV.reset_service()
    monkeypatch.setattr(
        SV, "_service",
        SV.WorkflowRuntimeService(
            store=InstanceStore(factory=fac),
            registry=PackageRegistry(factory=fac),
            reuse_index=ReuseIndex(factory=fac)))
    from app.core.database import SessionLocal  # noqa: F401

    svc = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac))
    import app.services.model_authoring.service as MS

    monkeypatch.setattr(MS, "_service", svc)
    # 项目写权限：测试用户是 owner（跳过真实 project 归属——routes 用
    # ProjectService；此处 monkeypatch 判定为放行）
    import app.api.routes.model_authoring as MR

    async def _allow(project_id, user):
        return None

    monkeypatch.setattr(MR, "_authorize_project_write", _allow)
    from app.services import org_quota
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _admission(user):
        yield "default"

    async def _enforce(user):
        return "default"

    monkeypatch.setattr(org_quota, "serialized_admission", _admission)
    monkeypatch.setattr(org_quota, "enforce_for_principal", _enforce)
    from app.core.auth import get_current_user
    from app.main import app

    # 声明式写 scope 门禁（F-SEC-01）按角色推导 scope：无 role 会退到
    # viewer（无 gis:write）→ 所有写端点 403。写路径测试用 editor。
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "role": "editor"}
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.pop(get_current_user, None)
    SV.reset_service()


_AUTH = {"Authorization": "Bearer test"}


def test_endpoints_require_auth(client):
    from app.core.auth import get_current_user

    client.app.dependency_overrides.pop(get_current_user, None)
    r = client.get("/api/v1/model-authoring/projects/p1/models")
    assert r.status_code == 401, r.status_code
    r = client.post("/api/v1/model-authoring/projects/p1/models", json={})
    assert r.status_code == 401, r.status_code


def test_crud_and_slug_conflict(client):
    r = client.post(
        "/api/v1/model-authoring/projects/p1/models",
        json={"model_slug": "poi_stats", "document": _doc_payload()},
        headers=_AUTH)
    assert r.status_code == 200, r.text
    draft = r.json()["draft"]
    assert draft["revision_no"] == 1
    assert draft["model_slug"] == "poi_stats"
    # 同 slug 冲突 → 409
    r2 = client.post(
        "/api/v1/model-authoring/projects/p1/models",
        json={"model_slug": "poi_stats", "document": _doc_payload()},
        headers=_AUTH)
    assert r2.status_code == 409, r2.text
    assert r2.json()["data"]["code"] == "DRAFT_EXISTS"
    # 列表与读取
    r3 = client.get("/api/v1/model-authoring/projects/p1/models",
                    headers=_AUTH)
    assert r3.status_code == 200 and len(r3.json()["models"]) == 1
    r4 = client.get("/api/v1/model-authoring/projects/p1/models/poi_stats",
                    headers=_AUTH)
    assert r4.status_code == 200
    # 不存在 → 404
    r5 = client.get("/api/v1/model-authoring/projects/p1/models/ghost",
                    headers=_AUTH)
    assert r5.status_code == 404


def test_update_cas_conflict(client):
    client.post(
        "/api/v1/model-authoring/projects/p1/models",
        json={"model_slug": "m01", "document": _doc_payload()},
        headers=_AUTH)
    r = client.put(
        "/api/v1/model-authoring/projects/p1/models/m01",
        json={"document": _doc_payload(), "expected_revision": 99},
        headers=_AUTH)
    assert r.status_code == 409
    assert r.json()["data"]["code"] == "REVISION_CONFLICT"
    r2 = client.put(
        "/api/v1/model-authoring/projects/p1/models/m01",
        json={"document": _doc_payload("改名"), "expected_revision": 1},
        headers=_AUTH)
    assert r2.status_code == 200
    assert r2.json()["draft"]["revision_no"] == 2


def test_validate_reports_findings(client):
    client.post(
        "/api/v1/model-authoring/projects/p1/models",
        json={"model_slug": "m01", "document": _doc_payload()},
        headers=_AUTH)
    r = client.post(
        "/api/v1/model-authoring/projects/p1/models/m01/validate",
        headers=_AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert isinstance(body["findings"], list)


def test_schema_invalid_rejected(client):
    r = client.post(
        "/api/v1/model-authoring/projects/p1/models",
        json={"model_slug": "bad1", "document": {"schema_version": "1"}},
        headers=_AUTH)
    assert r.status_code == 422
    assert r.json()["data"]["code"] == "MODEL_SCHEMA_INVALID"


def test_capabilities_catalog(client):
    r = client.get("/api/v1/model-authoring/capabilities", headers=_AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert "buffer" in body["transform_ops"]
    assert "facility" in body["data_roles"]
    assert isinstance(body["capabilities"], list)


def test_trace_promotion_preview_and_draft_routes(client, monkeypatch):
    import app.api.routes.geocompute as GC
    import app.services.model_authoring.service as MS

    def _allow_session(*args, **kwargs):
        return None

    monkeypatch.setattr(GC, "_authorize_session_write_sync", _allow_session)
    svc = MS.get_service()
    preview = {
        "eligible": True,
        "document": _doc_payload("轨迹模型"),
        "findings": [],
        "trace_digest": "a" * 64,
        "evidence": {"validation_level": "not_evaluated"},
        "idempotency_key": "tp_x",
        "reusable_scope": "full_task",
        "omitted_call_ids": [],
    }

    async def _preview(**kwargs):
        assert kwargs["session_id"] == "sess-1" and kwargs["turn_id"] == "turn-1"
        return preview

    async def _validate(**kwargs):
        assert kwargs["confirm_reuse"] is True
        assert kwargs["preview_digest"] == f"{'a' * 64}:fp"
        draft = {
            "id": "d1", "project_id": "p1", "model_slug": "trace_model",
            "name": "轨迹模型", "description": "", "document": _doc_payload("轨迹模型"),
            "revision_no": 1, "document_fingerprint": "fp", "source_kind": "successful_trace",
            "source_ref": "a" * 64, "template_id": "",
            "latest_published_package_id": "", "latest_published_version": "",
            "created_by": "alice", "created_at": "", "updated_at": "",
        }
        return {"draft": draft, "preview": preview, "idempotent_reuse": False}

    monkeypatch.setattr(svc, "preview_trace_promotion", _preview)
    monkeypatch.setattr(svc, "create_draft_from_trace", _validate)
    r = client.post(
        "/api/v1/model-authoring/projects/p1/trace-promotions/preview",
        json={"session_id": "sess-1", "turn_id": "turn-1"}, headers=_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["preview"]["eligible"] is True
    r2 = client.post(
        "/api/v1/model-authoring/projects/p1/trace-promotions/drafts",
        json={"session_id": "sess-1", "turn_id": "turn-1",
              "model_slug": "trace_model", "confirm_reuse": True,
              "preview_digest": f"{'a' * 64}:fp"}, headers=_AUTH)
    assert r2.status_code == 200, r2.text
    assert r2.json()["draft"]["source_kind"] == "successful_trace"


def test_draft_execution_validation_and_reusable_query_routes(client, monkeypatch):
    import app.api.routes.geocompute as GC
    import app.services.model_authoring.service as MS

    def _allow_session(*args, **kwargs):
        return None

    monkeypatch.setattr(GC, "_authorize_session_write_sync", _allow_session)
    svc = MS.get_service()

    async def _validate(**kwargs):
        assert kwargs["level"] == "transfer"
        return {"ok": True, "level": "transfer", "validation_receipt": "r" * 64,
                "package_id": "umodel_validation_x", "package_fingerprint": "fp",
                "instance_id": "wi-1", "run": {"status": "succeeded"},
                "bindings": {}, "nodes": []}

    async def _find(**kwargs):
        assert kwargs["required_roles"] == ["subject"]
        return {"matches": [{"model_slug": "m1", "name": "M1"}],
                "rejected": [], "ambiguous": False, "reason": "matched"}

    monkeypatch.setattr(svc, "validate_draft_execution", _validate)
    monkeypatch.setattr(svc, "find_reusable_models", _find)
    r = client.post(
        "/api/v1/model-authoring/projects/p1/models/m1/validate-execution",
        json={"session_id": "sess-1", "level": "transfer"}, headers=_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["ok"] is True
    r2 = client.post(
        "/api/v1/model-authoring/projects/p1/reusable-models",
        json={"query": "school", "required_roles": ["subject"]}, headers=_AUTH)
    assert r2.status_code == 200, r2.text
    assert r2.json()["models"][0]["model_slug"] == "m1"


def test_trace_promotion_project_auth_precedes_service(client, monkeypatch):
    from fastapi import HTTPException
    import app.api.routes.model_authoring as MR
    import app.services.model_authoring.service as MS

    async def _deny(project_id, user):
        raise HTTPException(status_code=403, detail="Project forbidden")

    called = False

    async def _preview(**kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(MR, "_authorize_project_write", _deny)
    monkeypatch.setattr(MS.get_service(), "preview_trace_promotion", _preview)
    response = client.post(
        "/api/v1/model-authoring/projects/p1/trace-promotions/preview",
        json={"session_id": "sess-1", "turn_id": "turn-1"}, headers=_AUTH)
    assert response.status_code == 403
    assert called is False


def test_trace_promotion_session_auth_precedes_service(client, monkeypatch):
    from fastapi import HTTPException
    import app.api.routes.geocompute as GC
    import app.services.model_authoring.service as MS

    async def _allow_project(project_id, user):
        return None

    def _deny_session(*args, **kwargs):
        raise HTTPException(status_code=404, detail="Session not found")

    called = False

    async def _preview(**kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(GC, "_authorize_session_write_sync", _deny_session)
    monkeypatch.setattr(MS.get_service(), "preview_trace_promotion", _preview)
    response = client.post(
        "/api/v1/model-authoring/projects/p1/trace-promotions/preview",
        json={"session_id": "sess-1", "turn_id": "turn-1"}, headers=_AUTH)
    assert response.status_code == 404
    assert called is False


def test_trace_source_is_immutable_through_rest(client, monkeypatch):
    import app.services.model_authoring.service as MS
    from app.services.model_authoring.service import ModelAuthoringError

    async def _validate(**kwargs):
        raise ModelAuthoringError("SOURCE_IMMUTABLE", "trace provenance is immutable")

    monkeypatch.setattr(MS.get_service(), "update_document", _validate)
    response = client.put(
        "/api/v1/model-authoring/projects/p1/models/m1",
        json={"document": _doc_payload(), "expected_revision": 1}, headers=_AUTH)
    assert response.status_code == 409
    assert response.json()["data"]["code"] == "SOURCE_IMMUTABLE"


@pytest.mark.parametrize("code,status", [
    ("REVISION_CONFLICT", 409),
    ("REF_TOO_LONG", 422),
])
def test_validation_domain_errors_keep_typed_http_contract(client, monkeypatch, code, status):
    import app.api.routes.geocompute as GC
    import app.services.model_authoring.service as MS
    from app.services.model_authoring.bindings import BindingError
    from app.services.model_authoring.service import ModelAuthoringError

    def _allow_session(*args, **kwargs):
        return None

    async def _validate(**kwargs):
        if code == "REF_TOO_LONG":
            raise BindingError(code, "typed validation failure")
        raise ModelAuthoringError(code, "typed validation failure")

    monkeypatch.setattr(GC, "_authorize_session_write_sync", _allow_session)
    monkeypatch.setattr(MS.get_service(), "validate_draft_execution", _validate)
    response = client.post(
        "/api/v1/model-authoring/projects/p1/models/m1/validate-execution",
        json={"session_id": "sess-1", "level": "original_replay"}, headers=_AUTH)
    assert response.status_code == status
    assert response.json()["data"]["code"] == code
