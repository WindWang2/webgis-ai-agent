"""ADR-0331 WP2 Webhook 触发单测（oracle：hooks ≥8）。

签名矩阵：正确 202 / 错误 401 / 过期 403 / 重放 409 / 禁用 403 /
token 不存在 404 / 畸形头 401 / 超限 413；管理面：明文一次性、
非本人隔离、delivery 台账回填。触发器以 fake 注入（不执行真实引擎）。
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.auth import get_current_user
from app.core.database import Base, get_db
from app.api.routes import workflow_hooks as ROUTES
from app.api.routes.workflow_hooks import webhook_session_factory
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowWebhookDelivery, WorkflowWebhookHook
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

    # fake 触发器：记录 claim，返回固定 run id（不执行真实引擎）。
    seen: dict[str, object] = {}

    def fake_trigger(claim):
        seen["claim"] = claim
        return "run-webhook-1"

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


# ── 管理面 ─────────────────────────────────────────────────────────────


def test_create_hook_returns_plaintext_once(api):
    client, _, _ = api
    hook_id, token, secret = _mk_hook(api)
    assert token and secret and len(token) >= 16 and len(secret) >= 16
    listed = client.get("/api/v1/projects/p1/workflows/wf1/hooks")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1 and items[0]["id"] == hook_id
    serialized = str(items[0])
    # 明文与摘要都不回流（投影只含 id/algo/enabled 等无敏感字段）。
    assert token not in serialized and secret not in serialized
    assert "token_sha256" not in serialized and "secret_sha256" not in serialized


def test_hook_management_isolated_for_non_owner(api):
    client, _, _ = api
    hook_id, _, _ = _mk_hook(api)
    app = client.app
    # 以 bob（非 p1 owner）访问 → 守卫失败 404（不泄漏存在性）。
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "bob", "org_id": None, "role": "admin"}
    try:
        resp = client.delete(f"/api/v1/projects/p1/workflows/wf1/hooks/{hook_id}")
        assert resp.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": None, "role": "admin"}


# ── 触发面（签名矩阵）────────────────────────────────────────────────


def test_trigger_correct_signature_202(api):
    client, seen, _ = api
    _, token, secret = _mk_hook(api)
    body = b'{"inputs": {"region": "east"}}'
    resp = client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": _sig_header(secret, body),
            "X-Webhook-Delivery-Id": "d-1",
        },
    )
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert data["run_id"] == "run-webhook-1"
    assert data["delivery_id"] == "d-1"
    assert data["status"] == "accepted"
    assert seen["claim"]["inputs"] == {"region": "east"}


def test_trigger_wrong_signature_401(api):
    client, _, _ = api
    _, token, _ = _mk_hook(api)
    body = b"{}"
    resp = client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={
            "X-Webhook-Signature": _sig_header("wrong-secret", body),
            "X-Webhook-Delivery-Id": "d-2",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["data"]["code"] == "INVALID_SIGNATURE"


def test_trigger_expired_timestamp_403(api):
    client, _, _ = api
    _, token, secret = _mk_hook(api)
    body = b"{}"
    stale_ts = int(time.time()) - WH.SIGNATURE_TTL_SECONDS - 60
    resp = client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={
            "X-Webhook-Signature": _sig_header(secret, body, ts=stale_ts),
            "X-Webhook-Delivery-Id": "d-3",
        },
    )
    assert resp.status_code == 403
    assert resp.json()["data"]["code"] == "SIGNATURE_EXPIRED"


def test_trigger_replay_409(api):
    client, _, _ = api
    _, token, secret = _mk_hook(api)
    body = b"{}"
    headers = {
        "X-Webhook-Signature": _sig_header(secret, body),
        "X-Webhook-Delivery-Id": "d-repeat",
    }
    first = client.post(f"/api/v1/hooks/workflows/{token}", content=body, headers=headers)
    assert first.status_code == 202
    second = client.post(f"/api/v1/hooks/workflows/{token}", content=body, headers=headers)
    assert second.status_code == 409
    assert second.json()["data"]["code"] == "DUPLICATE_DELIVERY"


def test_trigger_disabled_403(api):
    client, _, factory = api
    hook_id, token, secret = _mk_hook(api)
    with factory() as db:
        row = db.get(WorkflowWebhookHook, hook_id)
        WH.set_hook_enabled(db, row, False)
    body = b"{}"
    resp = client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={
            "X-Webhook-Signature": _sig_header(secret, body),
            "X-Webhook-Delivery-Id": "d-disabled",
        },
    )
    assert resp.status_code == 403
    assert resp.json()["data"]["code"] == "HOOK_DISABLED"


def test_trigger_unknown_token_404(api):
    client, _, _ = api
    resp = client.post(
        "/api/v1/hooks/workflows/no-such-token",
        content=b"{}",
        headers={"X-Webhook-Signature": "t=1,v1=" + "0" * 64},
    )
    assert resp.status_code == 404
    assert resp.json()["data"]["code"] == "HOOK_NOT_FOUND"


def test_trigger_malformed_signature_401(api):
    client, _, _ = api
    _, token, _ = _mk_hook(api)
    for header in ("", "not-a-signature", "t=1,v1=short", "v1=" + "a" * 64):
        resp = client.post(
            f"/api/v1/hooks/workflows/{token}",
            content=b"{}",
            headers={"X-Webhook-Signature": header, "X-Webhook-Delivery-Id": f"d-m{len(header)}"},
        )
        assert resp.status_code == 401, header


def test_trigger_body_too_large_413(api):
    client, _, _ = api
    _, token, secret = _mk_hook(api)
    body = b"x" * (WH.MAX_BODY_BYTES + 1)
    resp = client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={"X-Webhook-Signature": _sig_header(secret, body)},
    )
    assert resp.status_code == 413


def test_delivery_ledger_records_run(api):
    client, _, factory = api
    _, token, secret = _mk_hook(api)
    body = b"{}"
    resp = client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={
            "X-Webhook-Signature": _sig_header(secret, body),
            "X-Webhook-Delivery-Id": "d-ledger",
        },
    )
    assert resp.status_code == 202
    with factory() as db:
        rows = list(db.execute(select(WorkflowWebhookDelivery)).scalars().all())
    assert len(rows) == 1
    assert rows[0].delivery_id == "d-ledger"
    assert rows[0].run_id == "run-webhook-1"
    assert rows[0].status == "accepted"


def test_session_factory_dependency_shape():
    """review P0-1 契约：真实依赖返回**可调用工厂**（不是会话实例）——
    路由 worker 以 ``with factory() as db`` 使用；返回实例会导致生产
    ``'Session' object is not callable`` 500。"""
    factory = ROUTES.webhook_session_factory()
    assert callable(factory)
    session = factory()
    try:
        from sqlalchemy import text
        session.execute(text("SELECT 1"))
    finally:
        session.close()


def _post(client, token, sig, body, delivery_id):
    """携带**给定的**签名头投递。

    同一用例内的多次请求必须共用同一份已签名材料：签名覆盖时间戳 ``t``
    （``signature_message(ts, body)``），逐次重签一旦跨秒就是两笔合法的不同
    投递（202），不再是重放——重放判定绑定 ``(hook_id, sig_sha256)``。
    所以这里不提供「就地重签」的缺省路径。
    """
    return client.post(
        f"/api/v1/hooks/workflows/{token}",
        content=body,
        headers={
            "X-Webhook-Signature": sig,
            **({"X-Webhook-Delivery-Id": delivery_id} if delivery_id else {}),
        },
    )


def test_replay_with_swapped_delivery_id_still_409(api):
    """review P1-1b：改 header 换 delivery id 重放同一签名 → 仍 409
    （(hook_id, sig_sha256) 唯一约束绑定已签名材料）。"""
    client, _, _ = api
    _, token, secret = _mk_hook(api)
    body = b"{}"
    sig = _sig_header(secret, body)
    first = _post(client, token, sig, body, "d-swap-1")
    assert first.status_code == 202
    second = _post(client, token, sig, body, "d-swap-2")
    assert second.status_code == 409
    assert second.json()["data"]["code"] == "DUPLICATE_DELIVERY"


def test_replay_without_delivery_id_server_derived_409(api):
    """review P1-1a：未带 delivery id 时服务端从已签名材料派生——精确
    重放派生出同一 id → 409（不再每次生成新 uuid 绕过台账）。"""
    client, _, _ = api
    _, token, secret = _mk_hook(api)
    body = b'{"inputs": {}}'
    sig = _sig_header(secret, body)
    first = _post(client, token, sig, body, None)
    assert first.status_code == 202
    assert first.json()["delivery_id"].startswith("auto-")
    second = _post(client, token, sig, body, None)
    assert second.status_code == 409


def test_same_body_re_signed_at_new_timestamp_is_new_delivery_202(api):
    """与上面两例互补的契约边界：签名覆盖时间戳——同一 body 换时间戳重签是
    一笔新的合法投递（202），不构成重放；此后重放第一份签名头才是 409。"""
    client, _, _ = api
    _, token, secret = _mk_hook(api)
    body = b"{}"
    now = int(time.time())
    first_sig = _sig_header(secret, body, ts=now)
    first = _post(client, token, first_sig, body, "d-resign-1")
    assert first.status_code == 202
    re_signed = _post(
        client, token, _sig_header(secret, body, ts=now + 1), body, "d-resign-2")
    assert re_signed.status_code == 202
    replay = _post(client, token, first_sig, body, "d-resign-3")
    assert replay.status_code == 409
