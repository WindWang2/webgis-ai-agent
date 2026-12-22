"""投递健康视图（ADR-0359 WP4）：服务聚合 + 路由只读面（mini FastAPI +
dependency override，先例 test_v6_notification_subscription_routes）。"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone as dt_timezone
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

pytestmark = pytest.mark.unit

_ROUTES_DIR = Path(__file__).resolve().parents[3] / "app" / "api" / "routes"

_NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=dt_timezone.utc).replace(tzinfo=None)
_AGO = _NOW - timedelta(hours=1)
_STALE = _NOW - timedelta(seconds=ND.STUCK_DELIVERING_S * 2)


def _load_route_module(name: str):
    path = _ROUTES_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"standalone_health_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"standalone_health_{name}"] = module
    spec.loader.exec_module(module)
    return module


ORG_A = 2301
ORG_B = 2302
PROJ = "proj-health"
PROJ2 = "proj-health2"


def _mk_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="h@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="xh@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="health"),
        Project(id=PROJ2, org_id=ORG_B, owner_id="outsider", name="health2"),
    ])
    s.commit()
    return engine, s


@pytest.fixture
def db():
    engine, s = _mk_db()
    yield s
    s.close()
    engine.dispose()


@pytest.fixture
def env(monkeypatch):
    engine, db = _mk_db()
    monkeypatch.setattr(ND, "perform_handshake",
                        lambda url, secret_digest=None, **kw: (True, {"status": 200, "echo": True}))
    monkeypatch.setattr(ND, "validate_target_url", lambda url: url)
    enqueue_log = []
    monkeypatch.setattr(ND, "_enqueue_celery",
                        lambda did, countdown: enqueue_log.append((did, countdown)))
    module = _load_route_module("notification_subscriptions")
    app = FastAPI()
    app.include_router(module.router, prefix="/api/v1")
    caller = {"user_id": "owner", "org_id": ORG_A}

    def _user():
        return caller

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    client = TestClient(app)
    yield type("Env", (), {
        "db": db, "client": client, "caller": caller,
        "enqueue_log": enqueue_log, "module": module})()
    db.close()
    engine.dispose()


def _note(db):
    from app.models.workflow_notifications import WorkflowNotification
    import uuid as _uuid

    row = WorkflowNotification(
        id=f"wfnt_{_uuid.uuid4().hex[:20]}", project_id=PROJ,
        type="budget_threshold_exceeded", payload_json={"budget_id": "b1"},
        created_at=_AGO)
    db.add(row)
    db.commit()
    return row


def _sub(db, suffix="a"):
    row, _pt = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="webhook", target_url=f"https://hooks.example.io/{suffix}",
        handshake_performer=lambda u, *, secret_digest: (True, {"status": 200, "echo": True}),
        url_validator=lambda u: u)
    return row


def _d(db, sub, note, seq, **over):
    params = dict(
        id=f"wfnd_{seq}", subscription_id=sub.id, notification_id=note.id,
        project_id=PROJ, chain_seq=seq, attempt_count=1, self_heal_count=0,
        status="pending", created_at=_AGO, updated_at=_AGO,
    )
    params.update(over)
    row = ND.WorkflowNotificationDelivery(**params)
    db.add(row)
    db.flush()
    return row


# ── 服务聚合 ─────────────────────────────────────────────────────────

def test_health_success_rate_from_mixed_window(db):
    sub = _sub(db)
    note = _note(db)
    for i, status in enumerate(["success", "success", "failed", "retrying"]):
        _d(db, sub, note, i + 1, status=status,
           last_reason_code="ok" if status == "success" else "http_error")
    health = ND.delivery_health(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, window=20, now=_NOW)
    assert len(health) == 1
    h = health[0]
    assert h["window"] == 4
    assert h["success_count"] == 2
    assert h["success_rate"] == 0.5
    assert h["last_failure_reason"] == "http_error"


def test_health_no_deliveries_success_rate_none(db):
    _sub(db)
    health = ND.delivery_health(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, now=_NOW)
    h = health[0]
    assert h["window"] == 0
    assert h["success_rate"] is None  # 不虚构 100%
    assert h["last_failure_reason"] is None
    assert h["stuck_delivering"] == 0
    assert h["next_retry_at"] is None


def test_health_last_failure_is_most_recent_failed(db):
    sub = _sub(db)
    note = _note(db)
    base = _NOW - timedelta(minutes=30)
    _d(db, sub, note, 1, status="failed", last_reason_code="timeout",
       created_at=base - timedelta(minutes=10), updated_at=base - timedelta(minutes=10))
    _d(db, sub, note, 2, status="success", last_reason_code="ok",
       created_at=base, updated_at=base)
    _d(db, sub, note, 3, status="failed", last_reason_code="connection_error",
       created_at=base + timedelta(minutes=10),
       updated_at=base + timedelta(minutes=10))
    health = ND.delivery_health(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, now=_NOW)
    assert health[0]["last_failure_reason"] == "connection_error"


def test_health_stuck_delivering_counts_stale_only(db):
    sub = _sub(db)
    note = _note(db)
    _d(db, sub, note, 1, status="delivering", updated_at=_STALE)
    _d(db, sub, note, 2, status="delivering", updated_at=_STALE)
    _d(db, sub, note, 3, status="delivering", updated_at=_NOW - timedelta(seconds=5))
    health = ND.delivery_health(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, now=_NOW)
    assert health[0]["stuck_delivering"] == 2  # 新鲜在途不算滞留


def test_health_next_retry_is_earliest_non_null(db):
    sub = _sub(db)
    note = _note(db)
    late = _NOW + timedelta(minutes=32)
    soon = _NOW + timedelta(minutes=2)
    _d(db, sub, note, 1, status="retrying", next_attempt_at=late)
    _d(db, sub, note, 2, status="retrying", next_attempt_at=soon)
    health = ND.delivery_health(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, now=_NOW)
    assert health[0]["next_retry_at"] == soon.isoformat()


def test_health_read_guard_rejects_non_member(db):
    _sub(db)
    from app.services.workflow_runtime.notification_delivery import DeliveryError

    with pytest.raises(DeliveryError) as ei:
        ND.delivery_health(db, project_id=PROJ, user_id="outsider",
                           org_id=ORG_B, now=_NOW)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_health_projection_has_no_secret_digest(db):
    _sub(db)
    health = ND.delivery_health(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, now=_NOW)
    assert all("secret_digest" not in h and "secret" not in str(h) for h in health)


# ── 路由只读面 ───────────────────────────────────────────────────────

def test_route_health_happy_path(env):
    resp = env.client.get(
        f"/api/v1/projects/{PROJ}/notification-deliveries/health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["project_id"] == PROJ
    assert body["window"] == 20
    assert isinstance(body["items"], list)


def test_route_health_cross_project_404(env):
    # env.caller 是 owner(ORG_A)——访问他人项目 → 不泄漏存在性（404）。
    env.caller.update({"user_id": "outsider", "org_id": ORG_B})
    resp = env.client.get(
        f"/api/v1/projects/{PROJ}/notification-deliveries/health")
    assert resp.status_code == 404, resp.text


def test_route_health_anonymous_401(env):
    from fastapi import HTTPException

    def _deny():
        raise HTTPException(status_code=401, detail="unauthenticated")

    # auth 依赖覆盖为拒绝（匿名 401——与依赖缺省拒绝同一语义）。
    env.client.app.dependency_overrides[get_current_user] = _deny
    resp = env.client.get(
        f"/api/v1/projects/{PROJ}/notification-deliveries/health")
    assert resp.status_code == 401, resp.text


def test_route_health_window_clamped(env):
    resp = env.client.get(
        f"/api/v1/projects/{PROJ}/notification-deliveries/health?window=999")
    assert resp.status_code == 200
    assert resp.json()["window"] == 100  # clamp 1..100
