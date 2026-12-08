"""ADR-0334 WP2 Webhook 密钥轮换单测（oracle：轮换 ≥5）。

新 secret 可用、宽限期内旧签名接受、宽限期后拒绝、轮换记录入账
（deliveries status=rotated）、非本人拒绝、重复轮换旧宽限立即失效。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.auth import get_current_user
from app.core.database import Base, get_db
from app.api.routes.workflow_hooks import webhook_session_factory
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowWebhookDelivery
from app.services.workflow_runtime import webhooks as WH


@pytest.fixture
def factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _yield_session(factory):
    db = factory()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def api(factory, monkeypatch):
    seed = factory()
    seed.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin", is_active=True),
        User(id="bob", username="bob", email="b@x.io", role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf1", project_id="p1", name="WF1", version=1),
    ])
    seed.commit()
    seed.close()

    from app.main import app

    def override_get_db():
        yield from _yield_session(factory)

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[webhook_session_factory] = lambda: factory
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": None, "role": "admin"}

    seen: dict[str, object] = {}

    def fake_trigger(claim):
        seen["claim"] = claim
        return "run-webhook-r1"

    monkeypatch.setattr(WH, "_default_trigger", fake_trigger)

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, seen, factory

    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(webhook_session_factory, None)
    app.dependency_overrides.pop(get_current_user, None)


def _sig_header(secret: str, body: bytes, ts: int | None = None) -> str:
    ts = int(ts if ts is not None else time.time())
    sig = WH.client_signature(secret, str(ts), body)
    return f"t={ts},v1={sig}"


def _mk_hook(api) -> tuple[str, str, str]:
    client, _, _ = api
    resp = client.post("/api/v1/projects/p1/workflows/wf1/hooks")
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return data["hook"]["id"], data["token"], data["secret"]


def _trigger(client, token: str, secret: str, body: bytes = b'{"inputs":{}}'):
    return client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={"X-Webhook-Signature": _sig_header(secret, body), "Content-Type": "application/json"},
    )


def test_rotate_returns_new_secret_usable(api):
    client, seen, _ = api
    hook_id, token, old_secret = _mk_hook(api)
    resp = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    new_secret = data["secret"]
    assert new_secret != old_secret and len(new_secret) >= 16
    assert "grace_until" in data
    # 新 secret 立即可用（旧 secret 失效——宽限只对签名材料，不放宽验签主路径）。
    assert _trigger(client, token, new_secret).status_code == 202
    seen.clear()


def test_grace_period_old_signature_accepted(api):
    client, seen, _ = api
    hook_id, token, old_secret = _mk_hook(api)
    resp = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate")
    new_secret = resp.json()["secret"]
    # 宽限期内旧签名仍接受（轮换刚发生，grace_until 在未来）。
    resp_old = _trigger(client, token, old_secret)
    assert resp_old.status_code == 202, resp_old.text
    assert seen["claim"]["workflow_id"] == "wf1"
    seen.clear()
    # 新签名同窗内也接受。
    assert _trigger(client, token, new_secret).status_code == 202
    seen.clear()


def test_grace_expired_old_signature_rejected(api):
    client, seen, factory = api
    hook_id, token, old_secret = _mk_hook(api)
    resp = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate")
    new_secret = resp.json()["secret"]
    # 直接把 grace_until 拨到过去（宽限结束）。
    with factory() as db:
        from app.models.project import WorkflowWebhookHook

        row = db.get(WorkflowWebhookHook, hook_id)
        row.grace_until = datetime.now(dt_timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
        db.commit()
    resp_old = _trigger(client, token, old_secret)
    assert resp_old.status_code == 401
    assert resp_old.json()["data"]["code"] == "INVALID_SIGNATURE"
    # 新 secret 不受宽限影响。
    assert _trigger(client, token, new_secret).status_code == 202
    seen.clear()


def test_rotation_recorded_in_deliveries(api):
    client, _, factory = api
    hook_id, _, _ = _mk_hook(api)
    resp = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate")
    assert resp.status_code == 200
    with factory() as db:
        rows = list(db.execute(
            select(WorkflowWebhookDelivery).where(WorkflowWebhookDelivery.hook_id == hook_id)
        ).scalars().all())
        assert any(r.status == "rotated" for r in rows)
        rotated = [r for r in rows if r.status == "rotated"][0]
        assert rotated.run_id is None
        assert "grace until" in (rotated.detail or "")


def test_rotate_denies_non_owner(api):
    client, _, _ = api
    hook_id, _, _ = _mk_hook(api)
    app = client.app
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "bob", "org_id": None, "role": "admin"}
    try:
        resp = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate")
        assert resp.status_code == 404  # 不泄漏存在性
    finally:
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": None, "role": "admin"}
    # 缺失 hook id 同样 404。
    resp = client.post("/api/v1/projects/p1/workflows/wf1/hooks/whook_missing/rotate")
    assert resp.status_code == 404


def test_re_rotation_invalidates_previous_grace(api):
    """重复轮换：grace 字段被当前摘要覆盖，第一轮宽限立即失效。"""
    client, _, factory = api
    hook_id, token, secret1 = _mk_hook(api)
    secret2 = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate").json()["secret"]
    secret3 = client.post(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}/rotate").json()["secret"]
    with factory() as db:
        from app.models.project import WorkflowWebhookHook

        row = db.get(WorkflowWebhookHook, hook_id)
        assert row.secret_sha256 == WH.sha256_hex(secret3)
        assert row.grace_secret_sha256 == WH.sha256_hex(secret2)
    # 第一轮 secret 已不再被宽限接受。
    assert _trigger(client, token, secret1).status_code == 401
    assert _trigger(client, token, secret2).status_code == 202  # 当前宽限
    assert _trigger(client, token, secret3).status_code == 202  # 当前 secret
