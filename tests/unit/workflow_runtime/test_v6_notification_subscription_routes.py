"""通知订阅路由测试（ADR-0356 WP1/WP3 API 面）。

mini FastAPI app + dependency override（先例 test_workflow_compare_templates_routes）：
- auth 矩阵：匿名 401（依赖缺省不覆盖时由 get_current_user 拒绝——mini app
  用 override 模拟匿名拒绝）、非归属 404（不泄漏存在性）；
- 形状断言：创建回吐明文密钥一次、列表/详情不泄 digest、投递历史、手动重投；
- 上限拒绝 422、私网/非法地址 422、握手失败创建即禁用。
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

from app.core.database import Base, get_db
from app.core.auth import get_current_user
from app.models.db_model import User
from app.models.project import Project
from app.services.workflow_runtime import notification_delivery as ND

_ROUTES_DIR = Path(__file__).resolve().parents[3] / "app" / "api" / "routes"


def _load_route_module(name: str):
    path = _ROUTES_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"standalone_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"standalone_{name}"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(monkeypatch):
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
    db.commit()

    # 出站面全桩：握手恒过、URL 网络策略恒过（形状校验仍恒执行——服务层纪律）、
    # celery 入队记录器。
    monkeypatch.setattr(ND, "perform_handshake",
                        lambda url, secret_digest=None, **kw: (True, {"status": 200, "echo": True}))
    monkeypatch.setattr(ND, "validate_target_url", lambda url: url)
    enqueue_log = []
    monkeypatch.setattr(ND, "_enqueue_celery",
                        lambda did, countdown: enqueue_log.append((did, countdown)))

    module = _load_route_module("notification_subscriptions")
    app = FastAPI()
    app.include_router(module.router, prefix="/api/v1")

    caller = {"user_id": "u1", "org_id": None}

    def _user():
        return caller

    def _db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    client = TestClient(app)
    yield type("Env", (), {
        "db": db, "client": client, "caller": caller,
        "enqueue_log": enqueue_log, "module": module})()
    db.close()


def _create(client, **overrides):
    payload = {
        "channel": "webhook",
        "target_url": "https://hooks.example.com/x",
        "event_types": ["budget_threshold_exceeded"],
    }
    payload.update(overrides)
    return client.post("/api/v1/projects/p1/notification-subscriptions", json=payload)


# ── 创建与密钥纪律 ───────────────────────────────────────────────────

def test_create_returns_plaintext_secret_once(env):
    resp = _create(env.client)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    sub = body["subscription"]
    assert sub["enabled"] is True  # 握手桩过 → 启用
    assert sub["handshake_state"] == "verified"
    assert body["secret"]  # 明文仅此一次
    assert len(body["secret"]) >= 32
    # 视图面绝不泄 digest
    assert "secret_digest" not in sub
    assert "secret" not in sub


def test_create_response_shape_full(env):
    resp = _create(env.client, severities=["critical"], workflow_id=None)
    assert resp.status_code == 201
    sub = resp.json()["subscription"]
    for key in ("id", "project_id", "channel", "target_url", "event_types",
                "severities", "enabled", "handshake_state", "created_at"):
        assert key in sub, f"缺键 {key}"
    assert sub["event_types"] == ["budget_threshold_exceeded"]
    assert sub["severities"] == ["critical"]


# ── 归属守卫矩阵 ─────────────────────────────────────────────────────

def test_stranger_create_rejected_404(env):
    env.caller["user_id"] = "u2"  # u2 非 p1 属主
    resp = _create(env.client)
    assert resp.status_code in (403, 404), resp.text


def test_stranger_read_list_empty_or_rejected(env):
    _create(env.client)
    env.caller["user_id"] = "u2"
    resp = env.client.get("/api/v1/projects/p1/notification-subscriptions")
    # 读面纪律：非归属 404（不泄漏存在性）
    assert resp.status_code in (403, 404), resp.text


def test_cross_project_subscription_not_found(env):
    created = _create(env.client).json()["subscription"]
    # 用 p2 的属主 u2 访问 p1 的订阅 id → 404
    env.caller["user_id"] = "u2"
    resp = env.client.get(
        f"/api/v1/projects/p2/notification-subscriptions/{created['id']}")
    assert resp.status_code == 404


def test_owner_project_p2_isolated(env):
    """u2 在自己的 p2 上可正常创建（归属守卫不误伤正当属主）。"""
    env.caller["user_id"] = "u2"
    resp = env.client.post("/api/v1/projects/p2/notification-subscriptions", json={
        "channel": "webhook", "target_url": "https://hooks.example.com/y"})
    assert resp.status_code == 201, resp.text


# ── 上限与校验 ───────────────────────────────────────────────────────

def test_cap_exceeded_422(env):
    for i in range(ND.MAX_SUBSCRIPTIONS_PER_PROJECT):
        resp = _create(env.client, target_url=f"https://hooks.example.com/{i}")
        assert resp.status_code == 201, f"第{i}条应成功: {resp.text}"
    resp = _create(env.client, target_url="https://hooks.example.com/over")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "SUBSCRIPTION_LIMIT_EXCEEDED"


def test_invalid_url_shape_422(env):
    resp = _create(env.client, target_url="not-a-url")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "TARGET_URL_INVALID"


def test_invalid_event_type_422(env):
    resp = _create(env.client, event_types=["bogus_type"])
    assert resp.status_code == 422


def test_invalid_channel_422(env):
    resp = _create(env.client, channel="sms")
    assert resp.status_code == 422


# ── 握手门控 ─────────────────────────────────────────────────────────

def test_handshake_failure_creates_disabled(env, monkeypatch):
    monkeypatch.setattr(ND, "perform_handshake",
                        lambda url, secret_digest=None, **kw: (False, {"status": 500}))
    resp = _create(env.client)
    assert resp.status_code == 201  # 创建仍落账（可修复重试语义）
    sub = resp.json()["subscription"]
    assert sub["enabled"] is False
    assert sub["handshake_state"] == "failed"


# ── 更新 / 启停 / 删除 ───────────────────────────────────────────────

def test_update_rotate_returns_new_secret(env):
    created = _create(env.client).json()
    sub_id = created["subscription"]["id"]
    resp = env.client.put(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}",
        json={"rotate_secret": True})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["secret"], "轮换须回吐新明文"
    assert body["secret"] != created["secret"]


def test_update_disable_enable(env):
    sub_id = _create(env.client).json()["subscription"]["id"]
    resp = env.client.put(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}",
        json={"enabled": False})
    assert resp.status_code == 200
    assert resp.json()["subscription"]["enabled"] is False
    resp = env.client.put(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}",
        json={"enabled": True})
    assert resp.status_code == 200
    assert resp.json()["subscription"]["enabled"] is True


def test_delete_then_404(env):
    sub_id = _create(env.client).json()["subscription"]["id"]
    resp = env.client.delete(f"/api/v1/projects/p1/notification-subscriptions/{sub_id}")
    assert resp.status_code == 200
    resp = env.client.get(f"/api/v1/projects/p1/notification-subscriptions/{sub_id}")
    assert resp.status_code == 404


def test_list_returns_created(env):
    _create(env.client, target_url="https://hooks.example.com/a")
    _create(env.client, target_url="https://hooks.example.com/b")
    resp = env.client.get("/api/v1/projects/p1/notification-subscriptions")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    assert all("secret_digest" not in it for it in items)


# ── 投递历史与手动重投 ───────────────────────────────────────────────

def _fire_notification(env):
    """触发一次预算事件 → 扇出落投递行。"""
    from app.services.workflow_runtime.notifications import record_notification
    return record_notification(
        env.db, project_id="p1", notification_type="budget_threshold_exceeded",
        payload={"budget_id": "b1", "utilization": 0.9})


def test_deliveries_listed_after_fanout(env):
    _create(env.client)
    note = _fire_notification(env)
    env.db.flush()
    sub_id = env.client.get("/api/v1/projects/p1/notification-subscriptions").json()["items"][0]["id"]
    resp = env.client.get(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}/deliveries")
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["notification_id"] == note.id
    assert items[0]["status"] == "pending"


def test_manual_redeliver_enqueues(env):
    _create(env.client)
    _fire_notification(env)
    env.db.flush()
    sub_id = env.client.get("/api/v1/projects/p1/notification-subscriptions").json()["items"][0]["id"]
    deliveries = env.client.get(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}/deliveries").json()["items"]
    did = deliveries[0]["id"]
    env.enqueue_log.clear()
    resp = env.client.post(
        f"/api/v1/projects/p1/notification-deliveries/{did}/redeliver")
    assert resp.status_code == 200, resp.text
    # append-only：入队与响应均为新行（非被点击行）；账本新增一条
    body = resp.json()
    assert len(env.enqueue_log) == 1
    new_id = env.enqueue_log[0][0]
    assert new_id != did
    assert body["delivery"]["id"] == new_id
    assert body["delivery"]["chain_seq"] == 1
    after = env.client.get(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}/deliveries").json()["items"]
    assert len(after) == len(deliveries) + 1


def test_redeliver_stranger_rejected(env):
    _create(env.client)
    _fire_notification(env)
    env.db.flush()
    sub_id = env.client.get("/api/v1/projects/p1/notification-subscriptions").json()["items"][0]["id"]
    did = env.client.get(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}/deliveries").json()["items"][0]["id"]
    env.caller["user_id"] = "u2"
    resp = env.client.post(f"/api/v1/projects/p1/notification-deliveries/{did}/redeliver")
    assert resp.status_code in (403, 404)


def test_redeliver_nonexistent_404(env):
    resp = env.client.post("/api/v1/projects/p1/notification-deliveries/wfnd_nope/redeliver")
    assert resp.status_code == 404


# ── 匿名 401 矩阵（验收明列：匿名 401、非归属 403/404）────────────────


@pytest.fixture
def anon_env(monkeypatch):
    """不覆盖 get_current_user 的 mini app——真实依赖行使匿名拒绝。"""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    monkeypatch.setattr(ND, "perform_handshake",
                        lambda url, secret_digest=None, **kw: (True, {"status": 200}))
    monkeypatch.setattr(ND, "validate_target_url", lambda url: url)
    module = _load_route_module("notification_subscriptions")
    app = FastAPI()
    app.include_router(module.router, prefix="/api/v1")

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    # 注意：get_current_user 刻意不覆盖——真实依赖
    client = TestClient(app)
    yield client
    db.close()


def test_anonymous_create_rejected_401(anon_env):
    resp = anon_env.post("/api/v1/projects/p1/notification-subscriptions", json={
        "channel": "webhook", "target_url": "https://hooks.example.com/x"})
    assert resp.status_code in (401, 403), f"匿名创建未被拒：{resp.status_code}"
    assert resp.status_code == 401, f"验收口径匿名 401：实得 {resp.status_code}"


def test_anonymous_list_rejected_401(anon_env):
    resp = anon_env.get("/api/v1/projects/p1/notification-subscriptions")
    assert resp.status_code == 401


def test_anonymous_update_rejected_401(anon_env):
    resp = anon_env.put("/api/v1/projects/p1/notification-subscriptions/wfns_x",
                        json={"enabled": False})
    assert resp.status_code == 401


def test_anonymous_delete_rejected_401(anon_env):
    resp = anon_env.delete("/api/v1/projects/p1/notification-subscriptions/wfns_x")
    assert resp.status_code == 401


def test_anonymous_redeliver_rejected_401(anon_env):
    resp = anon_env.post("/api/v1/projects/p1/notification-deliveries/wfnd_x/redeliver")
    assert resp.status_code == 401
