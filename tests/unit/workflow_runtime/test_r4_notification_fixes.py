"""R4 审查修复回归——包 C：工作流通知出站（webhook 订阅与投递）。

对应 ``docs/reviews/FULL_PROJECT_REVIEW_2026-12-22.md`` 附录 A 的通知出站
条目：F166（墙钟预算 + 上限 check-then-act）/ F167（目标地址与错误文本回显）
/ F168（受信私网出口继承 + 重定向）/ F177（过滤列表无上限）/ F182（回写未
绑定 attempt）/ F204（重投忽略 rowcount）/ F205（SQLite 删除订阅残留投递行）。

全部用例走注入桩与本地 SQLite（内存 StaticPool 或临时文件库），零外网。
"""
from __future__ import annotations

import gzip
import importlib.util
import inspect
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.sql import Update, update as sql_update

from app.core.auth import get_current_user
from app.core.database import Base, get_db
from app.models.db_model import User
from app.models.project import Project
from app.models.workflow_notification_outbound import (
    DELIVERY_DELIVERING,
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    DELIVERY_RETRYING,
    DELIVERY_SUCCESS,
    REASON_CONNECTION_ERROR,
    REASON_DISABLED,
    REASON_HTTP_ERROR,
    REASON_OK,
    REASON_REDIRECT_BLOCKED,
    REASON_RESPONSE_INVALID,
    REASON_TIMEOUT,
    WorkflowNotificationDelivery,
    WorkflowNotificationSubscription,
)
from app.services.workflow_runtime import notification_delivery as ND

pytestmark = pytest.mark.unit

ORG_A = 1201
PROJ = "proj-r4"
OWNER = "r4-owner"
AGO = datetime(2026, 12, 1, 0, 0, 0, tzinfo=dt_timezone.utc).replace(tzinfo=None)

ENQUEUE_LOG: list[tuple[str, float]] = []


def _noop_enqueue(did: str, countdown: float) -> None:
    ENQUEUE_LOG.append((did, countdown))


def _far_future() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None) + timedelta(days=1)


@pytest.fixture(autouse=True)
def _capture_enqueue(monkeypatch):
    """celery 入队面替换为记录器（测试绝不连真 broker）。"""
    ENQUEUE_LOG.clear()
    monkeypatch.setattr(ND, "_enqueue_celery", _noop_enqueue)
    yield ENQUEUE_LOG
    ENQUEUE_LOG.clear()


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    s.add_all([
        User(id=OWNER, username="r4-owner", email="r4@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id=OWNER, name="r4"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _ok_handshake(url, *, secret_digest):
    return True, {"status": 200, "echo": True}


def _permissive(url):
    return url


def _create(db, **over):
    params = dict(
        project_id=PROJ, user_id=OWNER, org_id=ORG_A, channel="webhook",
        target_url="https://hooks.example.io/wh",
        handshake_performer=_ok_handshake, url_validator=_permissive)
    params.update(over)
    return ND.create_subscription(db, **params)


def _note(db):
    from app.models.workflow_notifications import WorkflowNotification
    import uuid

    row = WorkflowNotification(
        id=f"wfnt_{uuid.uuid4().hex[:20]}", project_id=PROJ,
        type="budget_threshold_exceeded", payload_json={"budget_id": "b1"},
        created_at=AGO)
    db.add(row)
    db.commit()
    return row


def _pending_delivery(db):
    """已验证订阅 × 一条通知 → 扇出落下的 pending 投递行（链 0）。"""
    sub = _create(db)[0]
    note = _note(db)
    ND.fanout_notification(db, note, enqueue=_noop_enqueue)
    row = db.query(WorkflowNotificationDelivery).filter_by(
        subscription_id=sub.id).one()
    return sub, note, row


# ── 文件库（真·多连接）────────────────────────────────────────────────


@contextmanager
def _file_engine():
    """临时文件库 + 默认连接池：每会话独占一条连接——StaticPool 的单连接
    内存库做不到跨连接可见性与写锁串行化（租约可见性钉扎同款夹具）。"""
    fd, path = tempfile.mkstemp(suffix=".db", prefix="wf-r4-")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(path + suffix).unlink(missing_ok=True)


def _seed(engine):
    factory = sessionmaker(bind=engine)
    s = factory()
    s.add(User(id=OWNER, username="r4-owner", email="r4@x.io", org_id=ORG_A,
               role="admin", is_active=True))
    s.add(Project(id=PROJ, org_id=ORG_A, owner_id=OWNER, name="r4"))
    s.commit()
    s.close()
    return factory


def _sub_row(session, sub_id="wfns_r4"):
    row = WorkflowNotificationSubscription(
        id=sub_id, project_id=PROJ, channel="webhook",
        target_url="https://hooks.example.io/wh", secret_digest="ab" * 32,
        enabled=True, handshake_state="verified", created_at=AGO, updated_at=AGO)
    session.add(row)
    return row


def _note_row(session, note_id="wfnt_r4"):
    from app.models.workflow_notifications import WorkflowNotification

    row = WorkflowNotification(
        id=note_id, project_id=PROJ, type="budget_threshold_exceeded",
        payload_json={"budget_id": "b1"}, created_at=AGO)
    session.add(row)
    return row


def _delivery_row(session, sub_id: str, note_id: str, delivery_id: str) -> None:
    session.add(WorkflowNotificationDelivery(
        id=delivery_id, subscription_id=sub_id, notification_id=note_id,
        project_id=PROJ, chain_seq=0, attempt_count=0, self_heal_count=0,
        status=DELIVERY_PENDING, created_at=AGO, updated_at=AGO))


# ── 路由夹具 ───────────────────────────────────────────────────────────

_ROUTES_DIR = Path(__file__).resolve().parents[3] / "app" / "api" / "routes"


def _load_route_module(name: str):
    path = _ROUTES_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"standalone_r4_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"standalone_r4_{name}"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    d = sessionmaker(bind=engine)()
    d.add(User(id="u1", username="owner", email="o@example.com", role="admin",
               is_active=True))
    d.add(Project(id="p1", owner_id="u1", name="P1", status="active"))
    d.commit()
    monkeypatch.setattr(ND, "perform_handshake", _ok_handshake)
    monkeypatch.setattr(ND, "validate_target_url", _permissive)
    module = _load_route_module("notification_subscriptions")
    app = FastAPI()
    app.include_router(module.router, prefix="/api/v1")

    def _user():
        return {"user_id": "u1", "org_id": None}

    def _db():
        yield d

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    client = TestClient(app)
    yield SimpleNamespace(db=d, client=client, module=module)
    d.close()
    engine.dispose()


_SUBS = "/api/v1/projects/p1/notification-subscriptions"


def _post_sub(client, **overrides):
    payload = {"channel": "webhook", "target_url": "https://hooks.example.com/x"}
    payload.update(overrides)
    return client.post(_SUBS, json=payload)


# ── 出站桩（http_post_signed 的会话替身）────────────────────────────────


class _FakeRaw:
    """urllib3 ``HTTPResponse`` 的最小替身：只提供 ``stream`` / ``connection``。"""

    def __init__(self, chunks):
        self._chunks = chunks
        self.connection = None
        self.calls: list[tuple[int, bool]] = []

    def stream(self, amt, decode_content=True):
        self.calls.append((amt, decode_content))
        yield from self._chunks()


class _FakeResponse:
    def __init__(self, chunks, status_code=200, headers=None):
        self.status_code = status_code
        self.headers = headers or {}
        self.raw = _FakeRaw(chunks)
        self.closed = False

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, response):
        self._response = response
        self.post_calls: list[dict] = []
        self.closed = False

    def post(self, url, data=None, headers=None, timeout=None, stream=None,
             allow_redirects=None):
        self.post_calls.append({
            "url": url, "headers": headers, "timeout": timeout,
            "stream": stream, "allow_redirects": allow_redirects})
        return self._response

    def close(self):
        self.closed = True


@contextmanager
def _fake_outbound(monkeypatch, response):
    import app.services.data_fabric.security as sec

    captured: dict = {}

    def _make_safe_session(allow_private=False, rate_limit=None, *,
                           honor_trusted_private=True):
        captured["allow_private"] = allow_private
        captured["honor_trusted_private"] = honor_trusted_private
        session = _FakeSession(response)
        captured["session"] = session
        return session

    monkeypatch.setattr(sec, "make_safe_session", _make_safe_session)
    yield captured


def _body(data: bytes):
    def _chunks():
        for index in range(len(data)):
            yield data[index:index + 1]

    return _chunks


def _trickle(interval: float = 0.005):
    """永不结束的滴流：每 ``interval`` 秒一字节（字节间读超时永不触发）。"""

    def _chunks():
        while True:
            time.sleep(interval)
            yield b"x"

    return _chunks


def _signed_post() -> tuple[int, str]:
    return ND.http_post_signed(
        "https://hooks.example.io/wh", body="{}",
        secret_digest="ab" * 32, timeout_s=5.0)


# ══ F166(a)：墙钟预算 ══════════════════════════════════════════════════


def test_wall_clock_budget_derived_from_timeout_constants_and_below_lease():
    """正文预算 = 连接+读取超时上限的双份余量，且远小于租约；
    连接与响应头仍由 requests 的 connect/read 超时约束（F166 残余边界）。"""
    assert ND.WALL_CLOCK_TIMEOUT_S == 2 * (ND.CONNECT_TIMEOUT_S + ND.READ_TIMEOUT_S)
    assert ND.WALL_CLOCK_TIMEOUT_S < ND.STUCK_DELIVERING_S


def test_http_post_signed_trickling_body_hits_wall_clock(monkeypatch):
    """滴流端点（每几毫秒一字节、永不结束）→ ReadTimeout（调用方既有分类
    映射 ``timeout``），线程不被无限期占住；连接与会话均释放。"""
    monkeypatch.setattr(ND, "WALL_CLOCK_TIMEOUT_S", 0.2)
    response = _FakeResponse(_trickle())
    with _fake_outbound(monkeypatch, response) as captured:
        started = time.monotonic()
        with pytest.raises(requests.exceptions.ReadTimeout) as excinfo:
            _signed_post()
        elapsed = time.monotonic() - started
    assert elapsed < 5.0
    assert "Timeout" in type(excinfo.value).__name__  # 既有异常族分类 → timeout
    assert response.closed is True
    assert captured["session"].closed is True


def test_http_post_signed_slow_but_legitimate_response_within_budget(monkeypatch):
    """预算内的慢响应不受影响：每 2ms 一字节、预算 1s → 正常读完。"""
    monkeypatch.setattr(ND, "WALL_CLOCK_TIMEOUT_S", 1.0)
    payload = b'{"challenge":"slow"}'

    def _chunks():
        for index in range(len(payload)):
            time.sleep(0.002)
            yield payload[index:index + 1]

    with _fake_outbound(monkeypatch, _FakeResponse(_chunks)):
        assert _signed_post() == (200, '{"challenge":"slow"}')


def test_http_post_signed_normal_response_unaffected(monkeypatch):
    """正常响应不受墙钟与步进读取影响：正文原样；不跟随重定向；会话带
    ``honor_trusted_private=False``（F168）。"""
    response = _FakeResponse(_body(b'{"challenge":"abc123"}'))
    with _fake_outbound(monkeypatch, response) as captured:
        status, text_body = _signed_post()
    assert (status, text_body) == (200, '{"challenge":"abc123"}')
    call = captured["session"].post_calls[0]
    assert call["allow_redirects"] is False
    assert call["stream"] is True
    assert call["timeout"] == (ND.CONNECT_TIMEOUT_S, 5.0)
    assert captured["allow_private"] is False
    assert captured["honor_trusted_private"] is False
    # 字节步进、不解码地读：每一步至多一次 recv，墙钟预算才真正可执行
    # （4KiB 块在 Content-Length 正文上会阻塞到凑满为止）。
    assert response.raw.calls
    assert all(amt == 1 and decode is False for amt, decode in response.raw.calls)


def test_http_post_signed_decodes_compressed_body(monkeypatch):
    """Content-Encoding 由 urllib3 解码器按头自选——gzip 握手应答仍可读。"""
    import json

    encoded = gzip.compress(json.dumps({"challenge": "gz-challenge"}).encode())
    response = _FakeResponse(_body(encoded), headers={"Content-Encoding": "gzip"})
    with _fake_outbound(monkeypatch, response):
        status, text_body = _signed_post()
    assert status == 200
    assert json.loads(text_body)["challenge"] == "gz-challenge"


def test_http_post_signed_keeps_status_for_empty_body(monkeypatch):
    """204/空正文：无 body 可读，状态码照常返回（成功判定只看状态码）。"""
    response = _FakeResponse(_body(b""), status_code=204)
    with _fake_outbound(monkeypatch, response):
        assert _signed_post() == (204, "")


def test_http_post_signed_caps_body_at_max_bytes(monkeypatch):
    response = _FakeResponse(_body(b"x" * (ND.MAX_RESPONSE_BYTES * 3)))
    with _fake_outbound(monkeypatch, response):
        status, text_body = _signed_post()
    assert status == 200
    assert len(response.raw.calls) <= ND.MAX_RESPONSE_BYTES + 2
    assert len(text_body) == 512  # 既有截断：返回文本至多 512 字符


def test_deliver_one_trickling_endpoint_maps_to_timeout_reason(db, monkeypatch):
    """经真实 ``http_post_signed``（仅替换出站会话）：滴流端点的投递落
    ``timeout`` 原因码并进入退避重投，错误文本不含目标地址。"""
    monkeypatch.setattr(ND, "WALL_CLOCK_TIMEOUT_S", 0.2)
    _sub, _notification, row = _pending_delivery(db)
    with _fake_outbound(monkeypatch, _FakeResponse(_trickle())):
        outcome = ND.deliver_one(db, row.id)
    db.flush()
    assert outcome["result"] == "retry"
    assert outcome["reason"] == REASON_TIMEOUT
    assert row.status == DELIVERY_RETRYING
    assert row.last_reason_code == REASON_TIMEOUT
    assert "wall-clock" in (row.last_error or "")
    assert "hooks.example.io" not in (row.last_error or "")


def test_handshake_trickling_endpoint_fails_with_timeout_reason(monkeypatch):
    monkeypatch.setattr(ND, "WALL_CLOCK_TIMEOUT_S", 0.2)
    with _fake_outbound(monkeypatch, _FakeResponse(_trickle())):
        ok, info = ND.perform_handshake("https://hooks.example.io/wh", "ab" * 32)
    assert ok is False
    assert info["reason"] == REASON_TIMEOUT


# ══ F166(b)：每项目上限 ═════════════════════════════════════════════════


def test_cap_precheck_still_fails_fast_before_handshake(db):
    """廉价预检保留：已满时握手根本不发生（不给对端无谓的出站请求）。"""
    for index in range(ND.MAX_SUBSCRIPTIONS_PER_PROJECT):
        _create(db, target_url=f"https://hooks.example.io/pre{index}")
    calls: list = []

    def _spy(url, *, secret_digest):
        calls.append(url)
        return True, {"status": 200, "echo": True}

    with pytest.raises(ND.DeliveryError) as excinfo:
        _create(db, handshake_performer=_spy)
    assert excinfo.value.code == "SUBSCRIPTION_LIMIT_EXCEEDED"
    assert calls == []


def test_cap_rechecked_inside_insert_transaction(db):
    """预检读到 19 后、握手在途期间另一并发创建提交了第 20 条——落账事务
    内的复核必须拒收，且不留下第 21 行。"""
    for index in range(ND.MAX_SUBSCRIPTIONS_PER_PROJECT - 1):
        _create(db, target_url=f"https://hooks.example.io/pre{index}")

    def _racing_handshake(url, *, secret_digest):
        db.add(WorkflowNotificationSubscription(
            id="wfns_racer", project_id=PROJ, channel="webhook",
            target_url="https://hooks.example.io/racer",
            secret_digest="cd" * 32, enabled=True,
            handshake_state="verified", created_at=AGO, updated_at=AGO))
        db.commit()
        return True, {"status": 200, "echo": True}

    with pytest.raises(ND.DeliveryError) as excinfo:
        _create(db, handshake_performer=_racing_handshake)
    assert excinfo.value.code == "SUBSCRIPTION_LIMIT_EXCEEDED"
    db.expire_all()
    assert db.query(WorkflowNotificationSubscription).filter_by(
        project_id=PROJ).count() == ND.MAX_SUBSCRIPTIONS_PER_PROJECT
    # 会话可继续使用（拒收前已回滚，锁已释放）
    assert ND.get_subscription(
        db, project_id=PROJ, subscription_id="wfns_racer",
        user_id=OWNER, org_id=ORG_A).target_url.endswith("/racer")


def test_cap_lock_does_not_touch_project_activity(db):
    """串行化用的 SQLite 空写不得刷新 ``projects.updated_at``。"""
    before = db.get(Project, PROJ).updated_at
    _create(db)
    db.expire_all()
    assert db.get(Project, PROJ).updated_at == before


def test_concurrent_creates_cannot_exceed_cap():
    """N 个并发创建（全部越过握手前的廉价预检）→ 恰一条成功，其余
    ``SUBSCRIPTION_LIMIT_EXCEEDED``；落库恰为上限条。"""
    workers = 6
    with _file_engine() as engine:
        factory = _seed(engine)
        seeder = factory()
        for index in range(ND.MAX_SUBSCRIPTIONS_PER_PROJECT - 1):
            seeder.add(WorkflowNotificationSubscription(
                id=f"wfns_pre{index}", project_id=PROJ, channel="webhook",
                target_url=f"https://hooks.example.io/pre{index}",
                secret_digest="ab" * 32, enabled=True,
                handshake_state="verified", created_at=AGO, updated_at=AGO))
        seeder.commit()
        seeder.close()

        barrier = threading.Barrier(workers)
        outcomes: list[str] = []
        lock = threading.Lock()

        def _handshake(url, *, secret_digest):
            barrier.wait(timeout=60)
            return True, {"status": 200, "echo": True}

        def _run(index: int) -> None:
            session = factory()
            try:
                ND.create_subscription(
                    session, project_id=PROJ, user_id=OWNER, org_id=ORG_A,
                    target_url=f"https://hooks.example.io/race{index}",
                    handshake_performer=_handshake, url_validator=_permissive)
                with lock:
                    outcomes.append("created")
            except ND.DeliveryError as exc:
                with lock:
                    outcomes.append(exc.code)
            except Exception as exc:  # noqa: BLE001 — 如实记录任何非 typed 失败
                with lock:
                    outcomes.append(f"{type(exc).__name__}: {exc}")
            finally:
                session.close()

        threads = [threading.Thread(target=_run, args=(i,)) for i in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=180)

        assert outcomes.count("created") == 1, outcomes
        assert outcomes.count("SUBSCRIPTION_LIMIT_EXCEEDED") == workers - 1, outcomes
        checker = factory()
        assert checker.query(WorkflowNotificationSubscription).filter_by(
            project_id=PROJ).count() == ND.MAX_SUBSCRIPTIONS_PER_PROJECT
        checker.close()


# ══ F167：目标地址与错误文本 ════════════════════════════════════════════

SECRET_URL = "https://alice:pw-secret@hooks.example.io/wh?token=tok-secret&region=cn"
REDACTED_URL = "https://hooks.example.io/wh?token=********&region=cn"


def test_views_redact_target_url_everywhere(env):
    """含 userinfo 与 query 令牌的目标地址：创建 / 清单 / 单条 / 健康
    四个视图一律脱敏（userinfo 整体剥离，凭证类参数值打码）。"""
    created = _post_sub(env.client, target_url=SECRET_URL)
    assert created.status_code == 201, created.text
    sub_id = created.json()["subscription"]["id"]
    listing = env.client.get(_SUBS)
    single = env.client.get(f"{_SUBS}/{sub_id}")
    health = env.client.get("/api/v1/projects/p1/notification-deliveries/health")
    assert listing.status_code == single.status_code == health.status_code == 200
    assert created.json()["subscription"]["target_url"] == REDACTED_URL
    assert listing.json()["items"][0]["target_url"] == REDACTED_URL
    assert single.json()["subscription"]["target_url"] == REDACTED_URL
    assert health.json()["items"][0]["target_url"] == REDACTED_URL
    for body in (created, listing, single, health):
        assert "pw-secret" not in body.text
        assert "tok-secret" not in body.text
    # 库中原值不动：投递仍需完整地址
    stored = env.db.get(WorkflowNotificationSubscription, sub_id)
    assert stored.target_url == SECRET_URL


def test_update_response_redacts_target_url(env):
    created = _post_sub(env.client).json()["subscription"]["id"]
    resp = env.client.put(
        f"{_SUBS}/{created}", json={"target_url": "https://bob:hunter2@hooks.example.io/next?key=k-secret"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["subscription"]["target_url"] == "https://hooks.example.io/next?key=********"
    assert "hunter2" not in resp.text
    assert "k-secret" not in resp.text


def test_delivery_health_service_projection_redacts_target_url(db):
    sub = _create(db, target_url=SECRET_URL)[0]
    _note(db)
    [health] = ND.delivery_health(db, project_id=PROJ, user_id=OWNER, org_id=ORG_A)
    assert sub.target_url == SECRET_URL
    assert health["target_url"] == REDACTED_URL


def test_sanitize_error_text_strips_userinfo_and_query():
    dirty = ("Max retries exceeded with url: /wh?token=tok-secret&x=1 "
             "(Caused by connect to https://alice:pw-secret@internal.io:8443/h#frag)")
    cleaned = ND.sanitize_error_text(dirty)
    assert "tok-secret" not in cleaned
    assert "pw-secret" not in cleaned
    assert "alice" not in cleaned
    assert "frag" not in cleaned
    assert "Max retries exceeded with url: /wh " in cleaned
    assert "https://internal.io:8443/h" in cleaned
    assert ND.sanitize_error_text(None) == ""
    assert ND.sanitize_error_text("") == ""
    # 幂等：视图层对已脱敏的存量文本再过一遍不改变结果
    assert ND.sanitize_error_text(cleaned) == cleaned


@pytest.mark.parametrize("failure", ["exception", "error_body"])
def test_stored_last_error_has_no_secret(db, failure):
    _sub, _notification, row = _pending_delivery(db)

    def _raise(url, *, body, secret_digest, timeout_s, extra_headers=None):
        raise requests.ConnectionError(
            "Max retries exceeded with url: /wh?token=tok-secret "
            "(Caused by Failed to resolve 'https://alice:pw-secret@hooks.example.io')")

    def _bad_gateway(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 502, "upstream rejected https://alice:pw-secret@hooks.example.io/wh?token=tok-secret"

    outcome = ND.deliver_one(
        db, row.id, http_post=_raise if failure == "exception" else _bad_gateway)
    db.flush()
    assert outcome["result"] == "retry"
    assert row.last_error
    assert "tok-secret" not in row.last_error
    assert "pw-secret" not in row.last_error
    assert len(row.last_error) <= 300  # 既有 300 字符截断保留


def test_legacy_stored_error_is_sanitized_in_delivery_view(env):
    """修复前已落库的 ``last_error``（可能含密钥）在视图读取时同样脱敏。"""
    env.db.add(WorkflowNotificationSubscription(
        id="wfns_legacy", project_id="p1", channel="webhook",
        target_url="https://hooks.example.io/legacy", secret_digest="ab" * 32,
        enabled=True, handshake_state="verified", created_at=AGO, updated_at=AGO))
    env.db.add(WorkflowNotificationDelivery(
        id="wfnd_legacy", subscription_id="wfns_legacy",
        notification_id="wfnt_legacy", project_id="p1", chain_seq=0,
        attempt_count=1, status=DELIVERY_FAILED,
        last_reason_code=REASON_CONNECTION_ERROR,
        last_error="Max retries exceeded with url: /wh?token=legacy-secret",
        created_at=AGO, updated_at=AGO))
    env.db.commit()
    resp = env.client.get(f"{_SUBS}/wfns_legacy/deliveries")
    assert resp.status_code == 200, resp.text
    assert resp.json()["items"][0]["last_error"] == "Max retries exceeded with url: /wh"
    assert "legacy-secret" not in resp.text


def test_handshake_failure_text_is_sanitized_and_typed():
    def _post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        raise requests.ConnectionError(
            "Max retries exceeded with url: /wh?token=tok-secret "
            "for https://alice:pw-secret@hooks.example.io/wh")

    ok, info = ND.perform_handshake("https://hooks.example.io/wh", "ab" * 32, http_post=_post)
    assert ok is False
    assert info["reason"] == REASON_CONNECTION_ERROR
    assert "tok-secret" not in info["error"]
    assert "pw-secret" not in info["error"]
    assert len(info["error"]) <= 200  # 既有 200 字符截断保留


def test_rejection_detail_never_echoes_url_credentials(monkeypatch):
    from app.core import egress

    def _deny(url, dependency_id=None):
        raise egress.AirGappedEgressError(
            "https://alice:pw-secret@hooks.example.io/wh?token=tok-secret",
            "hooks.example.io", "not_allowlisted")

    monkeypatch.setattr(egress, "assert_egress_allowed", _deny)
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("https://hooks.example.io/wh")
    assert excinfo.value.code == "TARGET_URL_REJECTED"
    assert "pw-secret" not in excinfo.value.detail
    assert excinfo.value.__cause__ is not None  # 原始异常仍在原因链上


# ══ F168：受信私网出口 + 重定向 ═════════════════════════════════════════

PRIVATE_URL = "http://10.0.0.5:8080/hook"


def test_webhook_rejects_trusted_private_target_while_data_fabric_is_allowed(monkeypatch):
    """``NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`` 是数据源出口——配置后
    数据源调用方照旧放行，用户提供的 webhook 目标不受该出口豁免。"""
    from app.services.data_fabric.security import DataFabricSecurity, DataFabricSecurityError

    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "10.0.0.0/8")
    # 数据源调用方（默认）：受信网段照旧放行——既有语义不变
    assert DataFabricSecurity.validate_url(PRIVATE_URL, allow_private=False) == PRIVATE_URL
    # webhook：预检拒绝
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url(PRIVATE_URL)
    assert excinfo.value.code == "TARGET_URL_REJECTED"
    # 显式关闭出口 = 与「未配置出口」同一判定（opt-out 只收紧，不放宽）
    with pytest.raises(DataFabricSecurityError):
        DataFabricSecurity.validate_url(
            PRIVATE_URL, allow_private=False, honor_trusted_private=False)
    # 主机名形态的受信条目同样不再豁免 webhook
    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "nominatim.internal.example")
    from app.services.data_fabric.security import DataFabricSecurity as DFS

    real_resolve = DFS._resolve_all

    def _resolve_private(hostname):
        return ["10.1.2.3"] if hostname == "nominatim.internal.example" else real_resolve(hostname)

    monkeypatch.setattr(DFS, "_resolve_all", staticmethod(_resolve_private))
    trusted = "https://nominatim.internal.example/hook"
    assert DFS.validate_url(trusted, allow_private=False) == trusted
    with pytest.raises(ND.DeliveryError):
        ND.validate_target_url(trusted)


def test_webhook_still_rejected_without_trusted_list(monkeypatch):
    """未配置受信清单（默认部署）：行为与修复前逐字节一致——照旧拒绝。"""
    monkeypatch.delenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", raising=False)
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url(PRIVATE_URL)
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_trusted_private_opt_out_defaults_on_for_every_entry_point():
    from app.services.data_fabric.security import (
        SSRFSafeHTTPAdapter,
        DataFabricSecurity,
        _SafeConnectionMixin,
        _safe_pool_classes,
        make_safe_session,
    )

    for owner in (DataFabricSecurity.validate_url, make_safe_session,
                  SSRFSafeHTTPAdapter.__init__, _safe_pool_classes):
        parameter = inspect.signature(owner).parameters["honor_trusted_private"]
        assert parameter.default is True, owner
    assert _SafeConnectionMixin._honor_trusted_private is True


def test_safe_session_threads_opt_out_to_adapter_and_connections():
    from app.services.data_fabric.security import make_safe_session

    default_session = make_safe_session()
    opted_out = make_safe_session(allow_private=False, honor_trusted_private=False)
    try:
        default_adapter = default_session.get_adapter("https://x.example/")
        opted_adapter = opted_out.get_adapter("https://x.example/")
        assert default_adapter._allow_private is False
        assert default_adapter._honor_trusted_private is True
        assert opted_adapter._allow_private is False
        assert opted_adapter._honor_trusted_private is False
        for pool_class in default_adapter.poolmanager.pool_classes_by_scheme.values():
            assert pool_class.ConnectionCls._honor_trusted_private is True
        for pool_class in opted_adapter.poolmanager.pool_classes_by_scheme.values():
            assert pool_class.ConnectionCls._honor_trusted_private is False
    finally:
        default_session.close()
        opted_out.close()


def test_adapter_send_passes_opt_out_to_per_hop_validation(monkeypatch):
    from app.services.data_fabric import security as sec

    seen: dict = {}

    class _Stop(Exception):
        pass

    def _record(url, allow_private=False, *, honor_trusted_private=True):
        seen.update(url=url, allow_private=allow_private,
                    honor_trusted_private=honor_trusted_private)
        raise _Stop()

    monkeypatch.setattr(sec.DataFabricSecurity, "validate_url", staticmethod(_record))
    prepared = requests.Request("POST", "https://8.8.8.8/hook", data="{}").prepare()
    for honor in (True, False):
        adapter = sec.SSRFSafeHTTPAdapter(allow_private=False, honor_trusted_private=honor)
        with pytest.raises(_Stop):
            adapter.send(prepared)
        assert seen["honor_trusted_private"] is honor
        assert seen["allow_private"] is False
        assert seen["url"] == "https://8.8.8.8/hook"


def test_connection_time_gate_honours_opt_out(monkeypatch):
    """连接期钉扎（``_SafeConnectionMixin``）：受信清单配置后默认连接类
    照旧放行，opt-out 连接类在拨号前即拒绝（不发起连接）。"""
    import socket as socket_module

    import urllib3.util.connection as u3_connection

    from app.services.data_fabric.security import (
        DataFabricSecurityError,
        _safe_pool_classes,
    )

    monkeypatch.setenv("NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS", "10.0.0.0/8")
    monkeypatch.setattr(
        socket_module, "getaddrinfo",
        lambda *a, **k: [(socket_module.AF_INET, socket_module.SOCK_STREAM, 6, "",
                          ("10.0.0.5", 443))])
    dialled: list = []
    monkeypatch.setattr(
        u3_connection, "create_connection",
        lambda *a, **k: dialled.append(a) or "SOCK")

    honoring = _safe_pool_classes()["https"].ConnectionCls("hooks.example.io", 443)
    opted_out = _safe_pool_classes(honor_trusted_private=False)[
        "https"].ConnectionCls("hooks.example.io", 443)
    assert honoring._new_conn() == "SOCK"
    with pytest.raises(DataFabricSecurityError):
        opted_out._new_conn()
    assert len(dialled) == 1


def test_redirect_not_followed_and_typed_reason(db):
    """3xx 不跟随：投递落 ``redirect_blocked``（非笼统 http_error），正文
    （可能含内网响应）不落账。"""
    _sub, _notification, row = _pending_delivery(db)
    outcome = ND.deliver_one(
        db, row.id, http_post=lambda *a, **k: (307, "<html>internal detail</html>"))
    db.flush()
    assert outcome["result"] == "retry"
    assert outcome["reason"] == REASON_REDIRECT_BLOCKED
    assert row.last_reason_code == REASON_REDIRECT_BLOCKED
    assert row.last_http_status == 307
    assert "internal detail" not in (row.last_error or "")
    assert row.last_reason_code != REASON_HTTP_ERROR


def test_redirect_counts_toward_attempt_budget(db):
    """重定向被拒与其他失败同样计入尝试预算（第 5 次后终态 failed）。"""
    _sub, _notification, row = _pending_delivery(db)
    last: dict = {}
    for _attempt in range(ND.MAX_ATTEMPTS):
        last = ND.deliver_one(db, row.id, http_post=lambda *a, **k: (308, ""))
        db.flush()
    assert last["result"] == "failed"
    assert row.status == DELIVERY_FAILED
    assert row.attempt_count == ND.MAX_ATTEMPTS
    assert row.last_reason_code == REASON_REDIRECT_BLOCKED


def test_handshake_reports_redirect_reason():
    """握手应答为重定向 → 未通过，并如实给出 ``redirect_blocked`` 原因
    （而非笼统的 challenge 不匹配）。"""
    ok, info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32,
        http_post=lambda *a, **k: (302, ""))
    assert ok is False
    assert info["status"] == 302
    assert info["reason"] == REASON_REDIRECT_BLOCKED
    assert "302" in info["error"]


def test_handshake_reasons_for_other_failures():
    cases = {
        (500, "boom"): REASON_HTTP_ERROR,
        (200, '{"challenge":"nope"}'): REASON_RESPONSE_INVALID,
    }
    for (status, text_body), expected in cases.items():
        ok, info = ND.perform_handshake(
            "https://hooks.example.io/wh", "ab" * 32,
            http_post=lambda *a, _s=status, _t=text_body, **k: (_s, _t))
        assert ok is False
        assert info["reason"] == expected


def test_handshake_success_reports_no_reason():
    import json

    ok, info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32,
        http_post=lambda *a, body=None, **k: (
            200, json.dumps({"challenge": json.loads(body)["challenge"]})))
    assert ok is True
    assert "reason" not in info


def test_route_surfaces_handshake_redirect_as_typed_reason(env, monkeypatch):
    def _redirected(url, *, secret_digest):
        return False, {"status": 302, "reason": REASON_REDIRECT_BLOCKED,
                       "error": "HTTP 302 redirect not followed"}

    monkeypatch.setattr(ND, "perform_handshake", _redirected)
    resp = _post_sub(env.client)
    assert resp.status_code == 201, resp.text
    sub = resp.json()["subscription"]
    assert sub["enabled"] is False
    assert sub["handshake_state"] == "failed"
    assert sub["handshake_reason"] == REASON_REDIRECT_BLOCKED
    assert "302" in sub["handshake_error"]
    # 握手通过的创建：不虚构原因
    monkeypatch.setattr(ND, "perform_handshake", _ok_handshake)
    ok_resp = _post_sub(env.client)
    assert ok_resp.json()["subscription"]["handshake_reason"] is None
    assert ok_resp.json()["subscription"]["handshake_error"] == ""


def test_route_update_surfaces_handshake_reason(env, monkeypatch):
    sub_id = _post_sub(env.client).json()["subscription"]["id"]

    def _timeout(url, *, secret_digest):
        return False, {"reason": REASON_TIMEOUT, "error": "Read timed out"}

    monkeypatch.setattr(ND, "perform_handshake", _timeout)
    # 轮换密钥强制重握手 → 未过：如实给出原因码，订阅保持禁用
    resp = env.client.put(f"{_SUBS}/{sub_id}", json={"rotate_secret": True})
    assert resp.status_code == 200, resp.text
    sub = resp.json()["subscription"]
    assert sub["handshake_reason"] == REASON_TIMEOUT
    assert sub["handshake_error"] == "Read timed out"
    assert sub["handshake_state"] == "failed"
    assert sub["enabled"] is False


# ══ F177：过滤列表上限与去重 ════════════════════════════════════════════


def test_duplicate_filters_collapse_on_create_and_update(db):
    row, _secret = _create(
        db, event_types=["sla_breached", "sla_recovered", "sla_breached"],
        severities=["critical", "critical", "info"])
    assert row.event_types == ["sla_breached", "sla_recovered"]
    assert row.severities == ["critical", "info"]
    updated, _ = ND.update_subscription(
        db, project_id=PROJ, subscription_id=row.id, user_id=OWNER, org_id=ORG_A,
        event_types=["sla_recovered", "sla_recovered"])
    assert updated.event_types == ["sla_recovered"]
    db.expire_all()
    stored = db.get(WorkflowNotificationSubscription, row.id)
    assert stored.event_types == ["sla_recovered"]
    assert stored.severities == ["critical", "info"]


def test_full_vocabulary_filters_accepted(db):
    row, _ = _create(db, event_types=list(ND.NOTIFICATION_TYPES),
                     severities=list(ND.SEVERITIES))
    assert row.event_types == list(ND.NOTIFICATION_TYPES)
    assert row.severities == list(ND.SEVERITIES)


def test_filter_list_bounds_equal_vocabulary_size():
    assert ND.MAX_EVENT_TYPES == len(ND.NOTIFICATION_TYPES)
    assert ND.MAX_SEVERITIES == len(ND.SEVERITIES)


def test_oversized_filter_lists_rejected_with_typed_error(db):
    with pytest.raises(ND.DeliveryError) as excinfo:
        _create(db, event_types=["sla_breached"] * (ND.MAX_EVENT_TYPES + 1))
    assert excinfo.value.code == "EVENT_TYPES_TOO_LONG"
    with pytest.raises(ND.DeliveryError) as excinfo:
        _create(db, severities=["info"] * (ND.MAX_SEVERITIES + 1))
    assert excinfo.value.code == "SEVERITIES_TOO_LONG"
    row, _ = _create(db)
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.update_subscription(
            db, project_id=PROJ, subscription_id=row.id, user_id=OWNER, org_id=ORG_A,
            severities=["info"] * (ND.MAX_SEVERITIES + 1))
    assert excinfo.value.code == "SEVERITIES_TOO_LONG"
    assert db.query(WorkflowNotificationSubscription).count() == 1


def test_request_models_bound_filter_lists():
    module = _load_route_module("notification_subscriptions")
    full = list(ND.NOTIFICATION_TYPES)
    accepted = module.NotificationSubscriptionCreateRequest(
        channel="webhook", target_url="https://hooks.example.io/x", event_types=full)
    assert accepted.event_types == full
    with pytest.raises(ValidationError):
        module.NotificationSubscriptionCreateRequest(
            channel="webhook", target_url="https://hooks.example.io/x",
            event_types=full + [full[0]])
    with pytest.raises(ValidationError):
        module.NotificationSubscriptionCreateRequest(
            channel="webhook", target_url="https://hooks.example.io/x",
            severities=list(ND.SEVERITIES) + ["info"])
    with pytest.raises(ValidationError):
        module.NotificationSubscriptionUpdateRequest(
            event_types=[full[0]] * (ND.MAX_EVENT_TYPES + 1))


def test_route_rejects_oversized_filter_list_with_422(env):
    resp = _post_sub(env.client, event_types=["sla_breached"] * 50)
    assert resp.status_code == 422
    assert env.db.query(WorkflowNotificationSubscription).count() == 0


def test_route_persists_deduped_filters(env):
    resp = _post_sub(env.client, event_types=["sla_breached", "sla_recovered", "sla_breached"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["subscription"]["event_types"] == ["sla_breached", "sla_recovered"]


# ══ F182：回写绑定认领 attempt ══════════════════════════════════════════════


def test_writeback_rejects_stale_attempt(db):
    _sub, _notification, row = _pending_delivery(db)
    row.status = DELIVERY_DELIVERING
    row.attempt_count = 3
    db.flush()
    assert ND._writeback(db, row.id, 2, status=DELIVERY_SUCCESS) is False
    db.flush()
    db.refresh(row)
    assert (row.status, row.attempt_count) == (DELIVERY_DELIVERING, 3)
    assert ND._writeback(db, row.id, 3, status=DELIVERY_SUCCESS) is True
    db.flush()
    db.refresh(row)
    assert row.status == DELIVERY_SUCCESS


def test_late_result_after_lease_takeover_cannot_overwrite_new_attempt():
    """旧 worker 的发送超出租约：被清扫、由新 worker 重新认领（尝试 #2，
    仍在途）后，旧 worker 迟到的 200 不得覆盖新尝试的在途状态。"""
    with _file_engine() as engine:
        factory = _seed(engine)
        old_worker, sweeper = factory(), factory()
        try:
            sub, note = _sub_row(old_worker), _note_row(old_worker)
            _delivery_row(old_worker, sub.id, note.id, "wfnd_late")
            old_worker.commit()

            def _late_post(*args, **kwargs):
                taken = ND.sweep_stuck_deliveries(
                    sweeper, now=_far_future(), enqueue=_noop_enqueue)
                assert taken == ["wfnd_late"], taken
                # 新 worker 认领重投链（尝试 #2），此刻正在发送
                sweeper.execute(
                    sql_update(WorkflowNotificationDelivery)
                    .where(WorkflowNotificationDelivery.id == "wfnd_late")
                    .values(status=DELIVERY_DELIVERING, attempt_count=2,
                            updated_at=_far_future() - timedelta(days=1)))
                sweeper.commit()
                return 200, "late-ok"

            stale = ND.deliver_one(old_worker, "wfnd_late", http_post=_late_post)
            assert stale["result"] == "success"
            assert stale["result_landed"] is False
            sweeper.expire_all()
            fresh = sweeper.get(WorkflowNotificationDelivery, "wfnd_late")
            assert fresh.status == DELIVERY_DELIVERING
            assert fresh.attempt_count == 2
        finally:
            old_worker.close()
            sweeper.close()


def test_claim_pins_attempt_it_read(monkeypatch):
    """认领 UPDATE 以读到的旧 attempt 为门：读后被他人认领（哪怕经清扫
    回到 retrying、attempt 已变）→ 本次认领 0 行命中 → skipped，绝不发送。"""
    with _file_engine() as engine:
        factory = _seed(engine)
        stalled, rival = factory(), factory()
        try:
            sub, note = _sub_row(stalled), _note_row(stalled)
            _delivery_row(stalled, sub.id, note.id, "wfnd_pin")
            stalled.commit()

            real_execute = stalled.execute
            raced = {"done": False}
            sent: list[str] = []

            def _execute(statement, *args, **kwargs):
                if not raced["done"] and isinstance(statement, Update):
                    raced["done"] = True
                    # SQLite 的 SELECT 已开读事务；先释放读锁，才能让对端提交
                    # 这次认领。attempt 已在上面读出，释放事务不改变竞态语义。
                    stalled.rollback()
                    # 本认领执行前：对端已认领（尝试 #1）、发送崩溃、被清扫回 retrying
                    rival.execute(
                        sql_update(WorkflowNotificationDelivery)
                        .where(WorkflowNotificationDelivery.id == "wfnd_pin")
                        .values(status=DELIVERY_DELIVERING, attempt_count=1,
                                updated_at=AGO))
                    rival.commit()
                    taken = ND.sweep_stuck_deliveries(
                        rival, now=_far_future(), enqueue=_noop_enqueue)
                    assert taken == ["wfnd_pin"], taken
                    rival.commit()
                return real_execute(statement, *args, **kwargs)

            monkeypatch.setattr(stalled, "execute", _execute)
            outcome = ND.deliver_one(
                stalled, "wfnd_pin",
                http_post=lambda *a, **k: sent.append("stalled") or (200, "ok"))
            assert raced["done"] is True
            assert outcome["result"] == "skipped"
            assert sent == []                 # 状态门单独拦不住这一交错，attempt 门拦住
            rival.expire_all()
            fresh = rival.get(WorkflowNotificationDelivery, "wfnd_pin")
            assert fresh.status == DELIVERY_RETRYING   # 等待重投链，未被旧读数认领
            assert fresh.attempt_count == 1
        finally:
            stalled.close()
            rival.close()


def test_claim_attempt_used_by_writeback_is_the_claimed_one(db):
    """回写携带的 attempt = 认领前的值 + 1（连续三次尝试依次 1/2/3）。"""
    _sub, _notification, row = _pending_delivery(db)
    for expected in (1, 2, 3):
        outcome = ND.deliver_one(db, row.id, http_post=lambda *a, **k: (500, "err"))
        db.flush()
        assert outcome["result_landed"] is True
        assert row.attempt_count == expected


# ══ F204：重投 rowcount ════════════════════════════════════


def test_redeliver_claim_race_rolls_back_and_raises_in_flight():
    """读链与取代 UPDATE 之间 worker 认领了当前链行：rowcount=0 → 回滚并
    ``DELIVERY_IN_FLIGHT``，不插新链行、不入队（否则两条并行投递）。"""
    with _file_engine() as engine:
        factory = _seed(engine)
        operator, worker = factory(), factory()
        try:
            sub, note = _sub_row(operator), _note_row(operator)
            _delivery_row(operator, sub.id, note.id, "wfnd_race")
            operator.commit()

            real_execute = operator.execute
            raced = {"done": False}

            def _execute(statement, *args, **kwargs):
                if not raced["done"] and isinstance(statement, Update):
                    raced["done"] = True
                    worker.execute(
                        sql_update(WorkflowNotificationDelivery)
                        .where(WorkflowNotificationDelivery.id == "wfnd_race")
                        .values(status=DELIVERY_DELIVERING, attempt_count=1,
                                updated_at=_far_future() - timedelta(days=1)))
                    worker.commit()
                return real_execute(statement, *args, **kwargs)

            operator.execute = _execute  # type: ignore[method-assign]
            ENQUEUE_LOG.clear()
            with pytest.raises(ND.DeliveryError) as excinfo:
                ND.redeliver_delivery(
                    operator, project_id=PROJ, delivery_id="wfnd_race",
                    user_id=OWNER, org_id=ORG_A)
            assert excinfo.value.code == "DELIVERY_IN_FLIGHT"
            assert raced["done"] is True
            assert ENQUEUE_LOG == []
            worker.expire_all()
            chain = worker.query(WorkflowNotificationDelivery).filter_by(
                subscription_id=sub.id).order_by(
                WorkflowNotificationDelivery.chain_seq).all()
            assert [entry.chain_seq for entry in chain] == [0]
            assert (chain[0].status, chain[0].attempt_count) == (DELIVERY_DELIVERING, 1)
        finally:
            operator.close()
            worker.close()


def test_redeliver_stale_delivering_rowcount_zero_rolls_back(db):
    """超龄 delivering 分支同样受 rowcount 约束：迟到的真实回写先落
    （行已离开 delivering）→ 回滚 + ``DELIVERY_IN_FLIGHT``。"""
    sub, _notification, row = _pending_delivery(db)
    row.status = DELIVERY_DELIVERING
    row.attempt_count = 1
    row.updated_at = AGO
    db.flush()
    real_execute = db.execute
    raced = {"done": False}

    def _execute(statement, *args, **kwargs):
        if not raced["done"] and isinstance(statement, Update):
            raced["done"] = True
            real_execute(
                sql_update(WorkflowNotificationDelivery)
                .where(WorkflowNotificationDelivery.id == row.id)
                .values(status=DELIVERY_FAILED, last_reason_code=REASON_TIMEOUT))
        return real_execute(statement, *args, **kwargs)

    db.execute = _execute  # type: ignore[method-assign]
    ENQUEUE_LOG.clear()
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.redeliver_delivery(
            db, project_id=PROJ, delivery_id=row.id, user_id=OWNER, org_id=ORG_A)
    assert excinfo.value.code == "DELIVERY_IN_FLIGHT"
    assert raced["done"] is True
    assert ENQUEUE_LOG == []
    db.expire_all()
    assert db.query(WorkflowNotificationDelivery).filter_by(
        subscription_id=sub.id).count() == 1


def test_redeliver_rowcount_one_still_appends_chain(db):
    """对照：取代 UPDATE 命中 1 行 → 行为不变（新增链行 + 入队）。"""
    _sub, _notification, row = _pending_delivery(db)
    ENQUEUE_LOG.clear()  # 排除 fanout 的初次入队，只看 redeliver 的新增链行。
    new_row = ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=row.id, user_id=OWNER, org_id=ORG_A)
    assert new_row.chain_seq == 1
    assert new_row.status == DELIVERY_PENDING
    assert len(ENQUEUE_LOG) == 1
    db.expire_all()
    assert db.get(WorkflowNotificationDelivery, row.id).status == "superseded"


# ══ F205：SQLite 删除订阅级联投递行 ════════════════════════════════════════


def test_delete_subscription_removes_delivery_rows_on_sqlite(db):
    """默认 SQLite 连接不强制 FK（#1750-1 契约）：应用层自行清理投递行。"""
    pragma = db.execute(text("PRAGMA foreign_keys")).scalar()
    assert pragma == 0  # 前提成立：ON DELETE CASCADE 在本连接是 no-op
    sub, _notification, _row = _pending_delivery(db)
    assert db.query(WorkflowNotificationDelivery).count() == 1
    ND.delete_subscription(
        db, project_id=PROJ, subscription_id=sub.id, user_id=OWNER, org_id=ORG_A)
    db.expire_all()
    assert db.query(WorkflowNotificationDelivery).count() == 0
    assert db.query(WorkflowNotificationSubscription).count() == 0


def test_delete_subscription_removes_whole_redelivery_chain(db):
    sub, _notification, row = _pending_delivery(db)
    ND.redeliver_delivery(db, project_id=PROJ, delivery_id=row.id,
                          user_id=OWNER, org_id=ORG_A)
    assert db.query(WorkflowNotificationDelivery).count() == 2
    ND.delete_subscription(db, project_id=PROJ, subscription_id=sub.id,
                           user_id=OWNER, org_id=ORG_A)
    db.expire_all()
    assert db.query(WorkflowNotificationDelivery).count() == 0


def test_delete_subscription_leaves_other_subscriptions_rows(db):
    keep, _ = _create(db, target_url="https://hooks.example.io/keep")
    note = _note(db)
    ND.fanout_notification(db, note, enqueue=_noop_enqueue)
    drop, _ = _create(db, target_url="https://hooks.example.io/drop")
    db.add(WorkflowNotificationDelivery(
        id="wfnd_drop", subscription_id=drop.id, notification_id=note.id,
        project_id=PROJ, chain_seq=0, attempt_count=0, status=DELIVERY_PENDING,
        created_at=AGO, updated_at=AGO))
    db.flush()
    assert db.query(WorkflowNotificationDelivery).count() == 2
    ND.delete_subscription(
        db, project_id=PROJ, subscription_id=drop.id, user_id=OWNER, org_id=ORG_A)
    db.expire_all()
    remaining = db.query(WorkflowNotificationDelivery).all()
    assert [entry.subscription_id for entry in remaining] == [keep.id]
    assert db.get(WorkflowNotificationSubscription, keep.id) is not None


# ── 投递状态机的既有语义不被以上修复波及（对照锚点）─────────────────────


def test_disabled_subscription_writeback_still_lands(db):
    _sub, _notification, row = _pending_delivery(db)
    _sub.enabled = False
    db.flush()

    def _must_not_post(*args, **kwargs):
        raise AssertionError("disabled subscription must not be posted")

    outcome = ND.deliver_one(db, row.id, http_post=_must_not_post)
    db.flush()
    assert outcome["result"] == "failed"
    assert outcome["reason"] == REASON_DISABLED
    assert outcome["result_landed"] is True
    assert row.status == DELIVERY_FAILED
    assert row.last_reason_code == REASON_DISABLED
    assert row.attempt_count == 1


def test_success_reason_and_other_reasons_unchanged(db):
    _sub, _notification, row = _pending_delivery(db)
    outcome = ND.deliver_one(db, row.id, http_post=lambda *a, **k: (204, ""))
    db.flush()
    # 成功分支既有信封只带 status；原因码仍落在 last_reason_code=ok。
    assert (outcome["result"], outcome["status"]) == ("success", 204)
    assert row.last_reason_code == REASON_OK


def test_reason_vocabulary_registers_redirect_blocked():
    assert REASON_REDIRECT_BLOCKED == ND.REASON_REDIRECT_BLOCKED == "redirect_blocked"
    assert len(REASON_REDIRECT_BLOCKED) <= 32  # last_reason_code String(32)，无需迁移
    assert REASON_REDIRECT_BLOCKED not in ND.DELIVERY_STATUSES  # 原因码 ≠ 状态词表
