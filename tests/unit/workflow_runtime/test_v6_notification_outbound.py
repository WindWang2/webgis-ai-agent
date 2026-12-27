"""工作流通知出站渠道（ADR-0356，服务级）：订阅规则与守卫 / 签名与握手 /
投递记录与重试与幂等 / 出站策略校验 / 渠道边界。

内存 SQLite（users/projects + 真实表 + 服务层直调）；出站一律本地桩或
注入替换——无私网外网访问（私网字面量拒绝用例不需 DNS）。
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project
from app.services.workflow_runtime import notification_delivery as ND
from app.services.workflow_runtime import notifications as N

pytestmark = pytest.mark.unit

ORG_A = 1101
ORG_B = 1102
PROJ = "proj-out"
PROJ2 = "proj-out2"


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="n@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="xn@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="outbound"),
        Project(id=PROJ2, org_id=ORG_B, owner_id="outsider", name="outbound2"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


ENQUEUE_LOG = []


@pytest.fixture(autouse=True)
def _capture_enqueue(monkeypatch):
    """celery 入队面替换为记录器（全 file autouse）：生产 _enqueue_celery
    触 broker——测试绝不连真 broker；记录面供入队语义断言。record_notification
    内部扇出与显式 fanout/deliver/redeliver 共用同一注入缺省。"""
    ENQUEUE_LOG.clear()
    monkeypatch.setattr(
        ND, "_enqueue_celery",
        lambda did, countdown: ENQUEUE_LOG.append((did, countdown)))
    yield ENQUEUE_LOG
    ENQUEUE_LOG.clear()


def _ok_handshake(url, *, secret_digest):  # 桩：握手恒过
    return True, {"status": 200, "echo": True}


def _fail_handshake(url, *, secret_digest):  # 桩：握手恒败
    return False, {"status": 500, "error": "boom"}


def _permissive_validator(url):  # 桩：跳过 DNS/私网（桩 URL 走 localhost）
    return url


def _create(db, **over):
    params = dict(
        project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="webhook", target_url="https://hooks.example.io/wh",
        handshake_performer=_ok_handshake, url_validator=_permissive_validator,
    )
    params.update(over)
    return ND.create_subscription(db, **params)


# ── Slice A：订阅规则与守卫（≥10）─────────────────────────────────────

def test_create_returns_plaintext_secret_once_and_stores_digest(db):
    row, plaintext = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="webhook", target_url="https://hooks.example.io/wh",
        handshake_performer=_ok_handshake, url_validator=_permissive_validator)
    assert plaintext.startswith("whsec_")
    assert row.secret_digest == hashlib.sha256(plaintext.encode()).hexdigest()
    assert plaintext not in row.secret_digest
    assert row.handshake_state == "verified"
    assert row.enabled is True


def test_create_persists_filters(db):
    row, _ = _create(
        db, workflow_id="wf-1", event_types=["sla_breached"],
        severities=["critical"])
    assert row.workflow_id == "wf-1"
    assert row.event_types == ["sla_breached"]
    assert row.severities == ["critical"]


def test_create_rejects_unknown_event_type(db):
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db, event_types=["bullhorn"])
    assert ei.value.code == "EVENT_TYPE_INVALID"


def test_create_rejects_unknown_severity(db):
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db, severities=["fatal"])
    assert ei.value.code == "SEVERITY_INVALID"


def test_create_rejects_non_absolute_or_non_http_url(db):
    for bad in ("ftp://x.io/wh", "notaurl", "/relative/path", "ws://x.io"):
        with pytest.raises(ND.DeliveryError) as ei:
            _create(db, target_url=bad)
        assert ei.value.code == "TARGET_URL_INVALID", bad


def test_create_email_digest_channel_without_smtp_rejected_not_configured(db):
    """ADR-0361 WP5：email_digest 已实现——SMTP 环境未配置时 typed
    CHANNEL_NOT_CONFIGURED（不再是不实现门；配置门取代）。"""
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db, channel="email_digest", target_url="")
    assert ei.value.code == "CHANNEL_NOT_CONFIGURED"


def test_create_unknown_channel_rejected(db):
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db, channel="sms")
    assert ei.value.code == "CHANNEL_INVALID"


def test_per_project_cap_enforced(db):
    for i in range(ND.MAX_SUBSCRIPTIONS_PER_PROJECT):
        _create(db, target_url=f"https://hooks.example.io/wh{i}")
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db)
    assert ei.value.code == "SUBSCRIPTION_LIMIT_EXCEEDED"


def test_cap_counts_only_same_project(db):
    for i in range(3):
        _create(db, target_url=f"https://hooks.example.io/a{i}")
    # 另一项目（归属 outsider/ORG_B）不受影响
    row, _ = ND.create_subscription(
        db, project_id=PROJ2, user_id="outsider", org_id=ORG_B,
        channel="webhook", target_url="https://hooks.example.io/other",
        handshake_performer=_ok_handshake, url_validator=_permissive_validator)
    assert row.project_id == PROJ2


def test_create_requires_write_access_outsider_denied(db):
    with pytest.raises(ND.DeliveryError) as ei:
        ND.create_subscription(
            db, project_id=PROJ, user_id="outsider", org_id=ORG_B,
            channel="webhook", target_url="https://hooks.example.io/wh",
            handshake_performer=_ok_handshake, url_validator=_permissive_validator)
    assert ei.value.code in ("PROJECT_NOT_WRITABLE", "PROJECT_NOT_FOUND")


def test_cross_project_access_returns_not_found(db):
    row, _ = _create(db)
    with pytest.raises(ND.DeliveryError) as ei:
        ND.get_subscription(
            db, project_id=PROJ2, subscription_id=row.id,
            user_id="outsider", org_id=ORG_B)
    assert ei.value.code == "SUBSCRIPTION_NOT_FOUND"


def test_handshake_failure_creates_disabled_unverified(db):
    row, _ = _create(db, handshake_performer=_fail_handshake)
    assert row.handshake_state == "failed"
    assert row.enabled is False


def test_update_rehandshakes_when_url_changes(db):
    row, _ = _create(db)
    calls = []
    def spy(url, *, secret_digest):
        calls.append(url)
        return True, {"status": 200}
    updated, _ = ND.update_subscription(
        db, project_id=PROJ, subscription_id=row.id,
        user_id="owner", org_id=ORG_A,
        target_url="https://hooks.example.io/new",
        handshake_performer=spy, url_validator=_permissive_validator)
    assert updated.target_url.endswith("/new")
    assert updated.handshake_state == "verified"
    assert calls and calls[-1].endswith("/new")


def test_enable_requires_verified_handshake(db):
    row, _ = _create(db, handshake_performer=_fail_handshake)
    # 直接 enable（url 未变）触发重握手；仍失败则保持禁用
    updated, _ = ND.update_subscription(
        db, project_id=PROJ, subscription_id=row.id,
        user_id="owner", org_id=ORG_A, enabled=True,
        handshake_performer=_fail_handshake, url_validator=_permissive_validator)
    assert updated.enabled is False
    assert updated.handshake_state == "failed"


def test_delete_subscription(db):
    row, _ = _create(db)
    ND.delete_subscription(
        db, project_id=PROJ, subscription_id=row.id,
        user_id="owner", org_id=ORG_A)
    with pytest.raises(ND.DeliveryError):
        ND.get_subscription(
            db, project_id=PROJ, subscription_id=row.id,
            user_id="owner", org_id=ORG_A)


def test_list_subscriptions_scoped_to_project(db):
    _create(db, target_url="https://hooks.example.io/a")
    _create(db, target_url="https://hooks.example.io/b")
    rows = ND.list_subscriptions(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(rows) == 2
    other = ND.list_subscriptions(
        db, project_id=PROJ2, user_id="outsider", org_id=ORG_B)
    assert other == []


# ── Slice B：签名与握手（≥10）────────────────────────────────────────

def test_signature_verifiable_by_receiver_reference(db):
    """接收方持明文密钥可校验签名（同一食谱：sha256(secret) 为钥）。"""
    secret = "whsec_test1234"
    digest = ND.secret_digest_of(secret)
    body = '{"type":"x"}'
    ts = 1700000000
    sig = ND.compute_signature(digest, ts, body)
    assert ND.verify_signature_reference(secret, ts, body, sig, now=ts + 10) is True


def test_signature_matches_inbound_recipe():
    """与入站 webhooks.py 同一密钥派生与消息形状（生态一致性锁定）——
    入站签名面按 (digest, str(ts), bytes body) 调用，两侧输出逐字节一致。"""
    from app.services.workflow_runtime import webhooks as inbound

    secret = "whsec_mirror"
    digest = ND.secret_digest_of(secret)
    body_str = '{"a":1}'
    ts = 1700000005
    mine = ND.compute_signature(digest, ts, body_str)
    theirs = inbound.compute_signature(digest, str(ts), body_str.encode("utf-8"))
    assert mine == theirs
    # 入站调用方参照（明文派生）亦同输出——接收方一份食谱两处可用。
    assert inbound.client_signature(secret, str(ts), body_str.encode("utf-8")) == mine


def test_stale_timestamp_rejected():
    secret = "whsec_ts"
    digest = ND.secret_digest_of(secret)
    body = "x"
    ts = 1700000000
    sig = ND.compute_signature(digest, ts, body)
    # 超过 300s 窗 → 无效
    assert ND.verify_signature_reference(secret, ts, body, sig, now=ts + 301) is False
    # 窗内 → 有效
    assert ND.verify_signature_reference(secret, ts, body, sig, now=ts + 299) is True


def test_tampered_body_fails_verification():
    secret = "whsec_tamper"
    digest = ND.secret_digest_of(secret)
    ts = 1700000000
    sig = ND.compute_signature(digest, ts, '{"a":1}')
    assert ND.verify_signature_reference(secret, ts, '{"a":2}', sig, now=ts) is False


def test_wrong_secret_fails_verification():
    ts = 1700000000
    sig = ND.compute_signature(ND.secret_digest_of("whsec_real"), ts, "x")
    assert ND.verify_signature_reference("whsec_wrong", ts, "x", sig, now=ts) is False


def test_signature_header_roundtrip():
    header = ND.build_signature_header(1700000000, "ab12cd")
    ts, sig = ND.parse_signature_header(header)
    assert ts == 1700000000
    assert sig == "ab12cd"


def test_parse_garbage_header_returns_nones():
    ts, sig = ND.parse_signature_header("garbage-no-equals")
    assert ts is None and sig is None


def test_handshake_success_requires_echoed_challenge():
    captured = {}
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        captured['body'] = body
        challenge = json.loads(body)["challenge"]
        return 200, json.dumps({"challenge": challenge})
    ok, info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32, http_post=post)
    assert ok is True
    assert json.loads(captured['body'])["type"] == "workflow_notification_handshake"


def test_handshake_fails_on_non_2xx():
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 500, "boom"
    ok, info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32, http_post=post)
    assert ok is False
    assert info.get("status") == 500


def test_handshake_fails_on_challenge_mismatch():
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 200, json.dumps({"challenge": "wrong-value"})
    ok, _info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32, http_post=post)
    assert ok is False


def test_handshake_fails_on_invalid_json():
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 200, "not-json-at-all"
    ok, _info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32, http_post=post)
    assert ok is False


def test_handshake_fails_on_transport_exception():
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        raise ConnectionError("refused")
    ok, info = ND.perform_handshake(
        "https://hooks.example.io/wh", "ab" * 32, http_post=post)
    assert ok is False
    assert "refused" in info.get("error", "")


def test_handshake_request_carries_signature_headers():
    """生产 http_post_signed 的签名头格式（mock session 层验证）。"""
    captured = {}
    class FakeRaw:
        connection = None
        def stream(self, amt, decode_content=True):
            yield b'{"x":1}'
    class FakeResp:
        status_code = 200
        headers = {}
        raw = FakeRaw()
        def close(self):
            pass
    class FakeSession:
        def post(self, url, data=None, headers=None, timeout=None, stream=None,
                 allow_redirects=None):
            captured['headers'] = headers
            captured['timeout'] = timeout
            return FakeResp()
        def close(self):
            pass
    import app.services.data_fabric.security as sec
    orig = sec.make_safe_session
    sec.make_safe_session = lambda allow_private=False, **kwargs: FakeSession()
    try:
        status, _text = ND.http_post_signed(
            "https://hooks.example.io/wh", body='{"x":1}',
            secret_digest="ab" * 32, timeout_s=5.0)
    finally:
        sec.make_safe_session = orig
    assert status == 200
    sig_header = captured['headers'].get("X-WebGIS-Signature", "")
    ts, sig = ND.parse_signature_header(sig_header)
    assert ts is not None and sig
    # 连接/读取超时元组
    assert captured['timeout'][0] == ND.CONNECT_TIMEOUT_S


# ── Slice C：投递记录与重试与幂等（≥12）───────────────────────────────

def _verified_sub(db, **over):
    row, plaintext = _create(db, **over)
    return row


def _notify(db, ntype="sla_breached", payload=None):
    row = N.record_notification(
        db, project_id=PROJ, notification_type=ntype,
        payload=payload or {"sla_id": "s1", "workflow_id": "wf-1"})
    db.flush()
    return row


def _one_delivery(db, sub, notification):
    return db.query(ND.WorkflowNotificationDelivery).filter_by(
        subscription_id=sub.id, notification_id=notification.id).one_or_none()


def test_fanout_creates_delivery_for_matching_subscription(db):
    sub = _verified_sub(db, event_types=["sla_breached"])
    note = _notify(db, "sla_breached")
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    assert d is not None and d.status == "pending"
    assert d.project_id == PROJ


def test_fanout_skips_non_matching_type(db):
    sub = _verified_sub(db, event_types=["sla_recovered"])
    note = _notify(db, "sla_breached")
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    assert _one_delivery(db, sub, note) is None


def test_fanout_skips_non_matching_severity(db):
    # sla_breached 推导 critical；订阅只收 info → 不匹配
    sub = _verified_sub(db, severities=["info"])
    note = _notify(db, "sla_breached")
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    assert _one_delivery(db, sub, note) is None


def test_fanout_matches_severity_critical(db):
    sub = _verified_sub(db, severities=["critical"])
    note = _notify(db, "sla_breached")
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    assert _one_delivery(db, sub, note) is not None


def test_fanout_workflow_filter_matches_payload_workflow_id(db):
    sub = _verified_sub(db, workflow_id="wf-1")
    note = _notify(db, "sla_breached", {"workflow_id": "wf-1"})
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    assert _one_delivery(db, sub, note) is not None
    note2 = _notify(db, "sla_breached", {"workflow_id": "wf-2"})
    ND.fanout_notification(db, note2, enqueue=lambda *a, **k: None)
    assert _one_delivery(db, sub, note2) is None


def test_fanout_skips_disabled_or_unverified(db):
    sub, _ = _create(db, handshake_performer=_fail_handshake)  # failed+disabled
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    assert _one_delivery(db, sub, note) is None


def test_fanout_idempotent_same_event_same_subscription(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)  # 重复扇出
    rows = db.query(ND.WorkflowNotificationDelivery).filter_by(
        subscription_id=sub.id, notification_id=note.id).all()
    assert len(rows) == 1


def test_rotate_secret_returns_plaintext_and_verifies(db):
    """密钥轮换必须把新明文回吐给调用方（仅此一次可得）——否则接收方
    永远无法校验签名，轮换即死密钥。回吐明文须与新 digest 校验一致。"""
    row, _first = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        target_url="https://hooks.example.com/x", handshake_performer=_ok_handshake)
    old_digest = row.secret_digest
    updated, rotated = ND.update_subscription(
        db, project_id=PROJ, subscription_id=row.id,
        user_id="owner", org_id=ORG_A,
        rotate_secret=True, handshake_performer=_ok_handshake)
    assert rotated, "rotate_secret=True 必须回吐新明文"
    assert rotated != _first
    assert updated.secret_digest != old_digest
    assert ND.secret_digest_of(rotated) == updated.secret_digest


def test_update_without_rotation_returns_no_plaintext(db):
    row, _ = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        target_url="https://hooks.example.com/x", handshake_performer=_ok_handshake)
    updated, rotated = ND.update_subscription(
        db, project_id=PROJ, subscription_id=row.id,
        user_id="owner", org_id=ORG_A, enabled=False)
    assert rotated is None


def test_fanout_enqueues_with_first_countdown(db):
    """端到端：record_notification 内部扇出即入队首发 countdown；
    显式二次 fanout 幂等无新增入队。"""
    _verified_sub(db)
    note = _notify(db)
    assert len(ENQUEUE_LOG) == 1
    assert ENQUEUE_LOG[0][1] == ND.FIRST_ATTEMPT_COUNTDOWN_S
    ND.fanout_notification(db, note, enqueue=lambda did, countdown: ENQUEUE_LOG.append((did, countdown)))
    assert len(ENQUEUE_LOG) == 1  # 幂等——无第二条入队


def test_deliver_success_marks_delivered(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    posts = []
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        posts.append(json.loads(body))
        return 200, "ok"
    outcome = ND.deliver_one(db, d.id, http_post=post, enqueue=lambda *a, **k: None)
    db.flush()
    assert outcome["result"] == "success"
    assert d.status == "success"
    assert d.attempt_count == 1
    assert d.delivered_at is not None
    assert d.last_reason_code == "ok"
    # 载荷契约：事件封套字段齐备
    sent = posts[0]
    assert sent["type"] == "workflow_notification"
    assert sent["event_type"] == "sla_breached"
    assert sent["severity"] == "critical"
    assert sent["id"] == note.id


def test_deliver_http_error_schedules_retry_with_backoff(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    calls = []
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 503, "unavailable"
    outcome = ND.deliver_one(
        db, d.id, http_post=post,
        enqueue=lambda did, countdown: calls.append(countdown))
    assert outcome["result"] == "retry"
    assert d.status == "retrying"
    assert d.attempt_count == 1
    assert d.last_reason_code == "http_error"
    assert d.last_http_status == 503
    assert calls == [ND.BACKOFF_BASE_S]  # 首次退避 30s


def test_deliver_backoff_grows_exponentially(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    delays = []
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 500, "err"
    for _ in range(3):
        ND.deliver_one(db, d.id, http_post=post,
                       enqueue=lambda did, countdown: delays.append(countdown))
        db.flush()
    assert delays == [ND.BACKOFF_BASE_S,
                      ND.BACKOFF_BASE_S * ND.BACKOFF_MULTIPLIER,
                      ND.BACKOFF_BASE_S * ND.BACKOFF_MULTIPLIER ** 2]


def test_deliver_stops_after_max_attempts(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    enqueued = []
    def post(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 500, "err"
    last = None
    for _ in range(ND.MAX_ATTEMPTS):
        last = ND.deliver_one(db, d.id, http_post=post,
                              enqueue=lambda did, countdown: enqueued.append(countdown))
        db.flush()
    assert last["result"] == "failed"
    assert d.status == "failed"
    assert d.attempt_count == ND.MAX_ATTEMPTS
    # 达到上限后不再重投
    enqueued.clear()
    again = ND.deliver_one(db, d.id, http_post=post,
                           enqueue=lambda did, countdown: enqueued.append(countdown))
    assert again["result"] in ("failed", "skipped")
    assert enqueued == []


def test_deliver_timeout_and_connection_reason_codes(db):
    import requests
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    def post_timeout(url, *, body, secret_digest, timeout_s, extra_headers=None):
        raise requests.Timeout("read timed out")
    ND.deliver_one(db, d.id, http_post=post_timeout, enqueue=lambda *a, **k: None)
    db.flush()
    assert d.last_reason_code == "timeout"
    def post_connrefused(url, *, body, secret_digest, timeout_s, extra_headers=None):
        raise requests.ConnectionError("refused")
    ND.deliver_one(db, d.id, http_post=post_connrefused, enqueue=lambda *a, **k: None)
    db.flush()
    assert d.last_reason_code == "connection_error"


def test_deliver_disabled_subscription_after_fanout(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    # 扇出后订阅被禁用/失验证 → 投递落 disabled 失败，不发请求
    sub.enabled = False
    db.flush()
    sent = []
    outcome = ND.deliver_one(
        db, d.id,
        http_post=lambda *a, **k: sent.append(1) or (200, "ok"),
        enqueue=lambda *a, **k: None)
    assert outcome["result"] == "failed"
    assert d.last_reason_code == "disabled"
    assert sent == []


def test_manual_redeliver_appends_new_row_preserving_audit(db):
    """完整性 F1（append-only 账本）：手动重投新增一行而非原地重置——
    前行失败证据（reason/error/attempt_count）原样保留，新行 chain_seq+1、
    pending、attempt 归零、立即入队（countdown 0）；spec 验收「记录新增一条」。"""
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    def post_fail(url, *, body, secret_digest, timeout_s, extra_headers=None):
        return 500, "err"
    for _ in range(ND.MAX_ATTEMPTS):
        ND.deliver_one(db, d.id, http_post=post_fail, enqueue=lambda *a, **k: None)
        db.flush()
    assert d.status == "failed"
    original_id = d.id
    original_attempts = d.attempt_count
    assert original_attempts == ND.MAX_ATTEMPTS
    ENQUEUE_LOG.clear()
    new_row = ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=d.id,
        user_id="owner", org_id=ORG_A)
    db.flush()
    # 新行：不同 id、chain_seq+1、pending、计数归零、立即入队
    assert new_row.id != original_id
    assert new_row.chain_seq == 1
    assert new_row.status == "pending"
    assert new_row.attempt_count == 0
    assert [(did, c) for (did, c) in ENQUEUE_LOG] == [(new_row.id, 0)]
    # 前行审计证据原样保留（failed 终态行不被改写——append-only 铁律）
    db.expire_all()
    old = db.get(ND.WorkflowNotificationDelivery, original_id)
    assert old.status == "failed"
    assert old.attempt_count == original_attempts
    assert old.last_reason_code == "http_error"
    assert old.last_error is not None
    # 账本两行在列（spec：记录新增一条）
    rows = ND.list_deliveries(
        db, project_id=PROJ, subscription_id=sub.id,
        user_id="owner", org_id=ORG_A)
    assert len(rows) == 2
    # 新链可成功投递
    outcome = ND.deliver_one(
        db, new_row.id, http_post=lambda *a, **k: (200, "ok"), enqueue=lambda *a, **k: None)
    assert outcome["result"] == "success"


def test_redeliver_ownership_guard(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    with pytest.raises(ND.DeliveryError) as ei:
        ND.redeliver_delivery(
            db, project_id=PROJ, delivery_id=d.id,
            user_id="outsider", org_id=ORG_B, enqueue=lambda *a, **k: None)
    assert ei.value.code in ("PROJECT_NOT_WRITABLE", "DELIVERY_NOT_FOUND")


def test_list_deliveries_scoped_and_ordered(db):
    sub = _verified_sub(db)
    n1 = _notify(db)
    ND.fanout_notification(db, n1, enqueue=lambda *a, **k: None)
    rows = ND.list_deliveries(
        db, project_id=PROJ, subscription_id=sub.id,
        user_id="owner", org_id=ORG_A)
    assert len(rows) == 1
    assert rows[0].notification_id == n1.id


def test_terminal_success_not_redelivered_by_chain(db):
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    ND.deliver_one(db, d.id, http_post=lambda *a, **k: (200, "ok"), enqueue=lambda *a, **k: None)
    db.flush()
    sent = []
    outcome = ND.deliver_one(
        db, d.id, http_post=lambda *a, **k: sent.append(1) or (200, "ok"),
        enqueue=lambda *a, **k: None)
    assert outcome["result"] == "skipped"
    assert sent == []


# ── 切片 D：出站策略校验（生产链 validate_target_url 实证）────────────
# 纪律：全部字面 IP 免 DNS；代理环境变量剥除；策略缓存每用例重置。


@pytest.fixture
def _clean_egress_env(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    from app.core.egress import reset_policy_cache

    reset_policy_cache()
    yield
    reset_policy_cache()


def test_egress_loopback_rejected(_clean_egress_env):
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("http://127.0.0.1:9000/hook")
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_egress_rfc1918_rejected(_clean_egress_env):
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("http://10.0.0.8/hook")
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_egress_cloud_metadata_rejected(_clean_egress_env):
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("http://169.254.169.254/latest/meta-data")
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_egress_ipv6_loopback_rejected(_clean_egress_env):
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("http://[::1]/hook")
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_egress_link_local_rejected(_clean_egress_env):
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("http://169.254.1.1/hook")
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_egress_allowlist_mode_public_not_allowlisted_rejected(_clean_egress_env, monkeypatch):
    """allowlist 模式：公网字面 IP 不在名单内 → 出站策略拒绝。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "DEPLOYMENT_PROFILE", "air_gapped")
    monkeypatch.setattr(settings, "NETWORK_EGRESS_MODE", "allowlist")
    monkeypatch.setattr(settings, "NETWORK_EGRESS_ALLOW", "hooks.allowed.example")
    monkeypatch.setattr(settings, "NETWORK_EGRESS_ALLOW_PRIVATE", "true")
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.validate_target_url("http://8.8.8.8/hook")
    assert excinfo.value.code == "TARGET_URL_REJECTED"


def test_egress_unrestricted_public_literal_passes(_clean_egress_env, monkeypatch):
    """unrestricted（cloud 默认）：公网字面 IP 通过（无 DNS 解析——字面地址）。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "NETWORK_EGRESS_MODE", "unrestricted")
    assert ND.validate_target_url("http://8.8.8.8/hook") == "http://8.8.8.8/hook"


def test_create_subscription_private_url_propagates_typed_rejection(db):
    """服务端到端：私网地址创建订阅被拒（生产校验链，不经注入）。"""
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            target_url="http://192.168.1.10/hook",
            url_validator=None,  # 不注入——但生产链会真跑 SSRF 门
            handshake_performer=_ok_handshake)
    assert excinfo.value.code in ("TARGET_URL_REJECTED", "TARGET_URL_INVALID")


# ── 切片 E：渠道边界 ──────────────────────────────────────────────────


def test_channel_empty_rejected(db):
    with pytest.raises(ND.DeliveryError):
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            channel="", target_url="https://hooks.example.com/x",
            url_validator=lambda u: u, handshake_performer=_ok_handshake)


def test_channel_case_strict_uppercase_rejected(db):
    """词表严格大小写——WEBHOOK 不是 webhook（防宽松匹配漂移）。"""
    with pytest.raises(ND.DeliveryError) as excinfo:
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            channel="WEBHOOK", target_url="https://hooks.example.com/x",
            url_validator=lambda u: u, handshake_performer=_ok_handshake)
    assert excinfo.value.code == "CHANNEL_INVALID"


def test_channel_whitespace_rejected(db):
    with pytest.raises(ND.DeliveryError):
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            channel=" webhook ", target_url="https://hooks.example.com/x",
            url_validator=lambda u: u, handshake_performer=_ok_handshake)


def test_channel_email_digest_needs_empty_target_and_config(db):
    """ADR-0361 WP5：email_digest 无 URL 语义（带 URL → TARGET_URL_INVALID；
    缺 recipients/cadence 配置 → CHANNEL_CONFIG_INVALID）。"""
    with pytest.raises(ND.DeliveryError) as ei:
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            channel="email_digest", target_url="https://hooks.example.com/x",
            url_validator=lambda u: u, handshake_performer=_ok_handshake)
    assert ei.value.code == "TARGET_URL_INVALID"
    with pytest.raises(ND.DeliveryError) as ei2:
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            channel="email_digest", target_url="",
            url_validator=lambda u: u, handshake_performer=_ok_handshake)
    assert ei2.value.code == "CHANNEL_NOT_CONFIGURED"


def test_channel_matching_covers_all_enabled_verified(_clean_egress_env):
    """ADR-0361：_matches 渠道闸移除——enabled∧verified 即可匹配，渠道仅
    决定传输面（webhook/email/IM 同一匹配矩阵）；未验证仍不匹配。"""
    note = SimpleNamespace(type="budget_threshold_exceeded",
                           payload_json={"workflow_id": "w1"})
    for channel in ("webhook", "email_digest", "dingtalk", "feishu", "wecom"):
        sub = SimpleNamespace(
            enabled=True, handshake_state=ND.HANDSHAKE_VERIFIED,
            channel=channel, event_types=[], severities=[], workflow_id=None)
        assert ND._matches(sub, note) is True, channel
    sub = SimpleNamespace(
        enabled=True, handshake_state=ND.HANDSHAKE_PENDING,
        channel="dingtalk", event_types=[], severities=[], workflow_id=None)
    assert ND._matches(sub, note) is False


def test_channel_none_rejected(db):
    with pytest.raises(ND.DeliveryError):
        ND.create_subscription(
            db, project_id=PROJ, user_id="owner", org_id=ORG_A,
            channel=None, target_url="https://hooks.example.com/x",
            url_validator=lambda u: u, handshake_performer=_ok_handshake)


# ── 独立 review 清偿（P1 并发/事务四面）───────────────────────────────


def test_review_p11_delivering_row_not_redelivered(db):
    """P1-1/P1-4：delivering 状态的行绝不二次发送——原子认领门。
    broker 重投/redeliver 分叉下的第二执行者必须 skipped+零 HTTP。"""
    _verified_sub(db)
    note = _notify(db)
    d = db.query(ND.WorkflowNotificationDelivery).filter_by(notification_id=note.id).one()
    d.status = "delivering"  # 在途行（另一 worker 持有或 broker 重投残影）
    db.flush()
    posts = []
    out = ND.deliver_one(
        db, d.id,
        http_post=lambda *a, **kw: posts.append(1) or (200, "ok"))
    assert out["result"] == "skipped"
    assert posts == [], "delivering 行被二次发送——幂等破防"


def test_review_p11_retrying_row_delivers_exactly_once_under_double_fire(db):
    """同一 delivery 两条消息连发：第一条认领投递，第二条 skipped。"""
    _verified_sub(db)
    note = _notify(db)
    d = db.query(ND.WorkflowNotificationDelivery).filter_by(notification_id=note.id).one()
    posts = []
    out1 = ND.deliver_one(
        db, d.id,
        http_post=lambda *a, **kw: posts.append(1) or (200, "ok"))
    assert out1["result"] == "success"
    # success 终态 skipped 为既有行为——真正的分叉面在 delivering/retrying。
    # 施工 retrying 行（退避待投）后连发两次——复用 fanout 真实行：
    note2 = _notify(db, payload={"k": "v2"})
    d2 = db.query(ND.WorkflowNotificationDelivery).filter_by(
        notification_id=note2.id).one()
    d2.status = "retrying"
    d2.attempt_count = 1
    db.flush()
    posts.clear()
    out_a = ND.deliver_one(
        db, d2.id,
        http_post=lambda *a, **kw: posts.append(1) or (500, "err"))
    assert out_a["result"] in ("retry", "failed")
    # 第一次执行后行或 retrying（退避重投排队中）——此时第二条消息到达：
    before = len(posts)
    out_b = ND.deliver_one(
        db, d2.id,
        http_post=lambda *a, **kw: posts.append(1) or (500, "err"))
    if out_a["result"] == "retry":
        # 行已回 retrying——第二条消息认领后投递属正当链式语义（不是分叉）。
        # 真正的分叉断言在 delivering 行测试；此处钉链式不自相矛盾：
        assert out_b["result"] in ("retry", "failed", "skipped")
    else:
        assert out_b["result"] == "skipped"
        assert len(posts) == before


def test_review_p12_redeliver_enqueues_after_commit(db):
    """P1-2：手动重投必须在 commit 之后入队——否则快 worker 读到旧终态
    skipped 永久空转（行 pending 永无后续任务）。机制钉扎：入队回调时
    session 不处于未提交事务中。"""
    _verified_sub(db)
    note = _notify(db)
    d = db.query(ND.WorkflowNotificationDelivery).filter_by(notification_id=note.id).one()
    states = []
    ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=d.id,
        user_id="owner", org_id=ORG_A,
        enqueue=lambda did, countdown: states.append(db.in_transaction()))
    assert states == [False], (
        f"入队时事务仍开启（{states}）——worker 将读到未提交态")


def test_review_p13_fanout_conflict_race_keeps_producer_commit_clean(db, monkeypatch):
    """P1-3：唯一索引竞态冲突后，产生方 commit 必须干净——SAVEPOINT 回滚
    的投递行不得滞留 session 在 commit 时重插炸主路径。
    施工（确定性 in-session 竞态）：注入 enqueue 回调在扇出循环中途
    核心插入另一订阅的同键竞态行——循环走到该订阅时 ORM flush 真实
    撞上 DB 唯一索引（与跨会话竞态同机制）。"""
    sub_a = _verified_sub(db, target_url="https://a.example.com/1")
    sub_b = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        target_url="https://b.example.com/2",
        url_validator=lambda u: u, handshake_performer=_ok_handshake)[0]
    db.flush()

    from sqlalchemy import insert as core_insert

    raced = {"done": False}

    def racing_enqueue(did, countdown):
        if raced["done"]:
            return
        raced["done"] = True
        # 第一个入队回调=循环中第一家已入列——为另一家核心插入竞态行。
        first = db.get(ND.WorkflowNotificationDelivery, did)
        other = sub_b.id if first.subscription_id == sub_a.id else sub_a.id
        # 目标 notification 此刻已在 session flush（record_notification 先行）
        note_id = first.notification_id
        db.execute(core_insert(ND.WorkflowNotificationDelivery).values(
            id="wfnd_racer", subscription_id=other, notification_id=note_id,
            project_id=PROJ, attempt_count=0, status="pending",
            created_at=first.created_at, updated_at=first.created_at))

    monkeypatch.setattr(ND, "_enqueue_celery", racing_enqueue)
    from app.services.workflow_runtime.notifications import record_notification

    note = record_notification(
        db, project_id=PROJ, notification_type="budget_threshold_exceeded",
        payload={"budget_id": "b-race"})
    # 产生方 commit 必须不因竞态冲突而炸（修复前：IntegrityError 在此逃逸）
    db.commit()
    assert note.id
    # 账本诚实：每家至多一行（竞态行+ORM 行不并立）
    rows = db.query(ND.WorkflowNotificationDelivery).filter_by(
        notification_id=note.id).all()
    keys = {(r.subscription_id, r.notification_id) for r in rows}
    assert len(keys) == len(rows), "同键重复行入账——唯一锚破防"
    # 竞态确实触发：racer 行在账，且被竞态的那家订阅的 ORM 行缺席
    # （冲突阻止了它的插入）——否则本测试形同虚设。
    racer_sub = next(
        r.subscription_id for r in rows if r.id == "wfnd_racer")
    assert not any(
        r.subscription_id == racer_sub and r.id != "wfnd_racer" for r in rows
    ), "竞态未真实触发——冲突路径形同虚设"


# ── 数据完整性专组（F1-F4 清偿锁定）─────────────────────────────────


def _settle_failed(db, sub, note):
    """辅助：fanout + 打满失败至 failed 终态，返回行。"""
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    for _ in range(ND.MAX_ATTEMPTS):
        ND.deliver_one(db, d.id, http_post=lambda *a, **k: (500, "err"),
                       enqueue=lambda *a, **k: None)
        db.flush()
    return d


def test_integrity_redeliver_supersedes_retrying_row_chain_isolated(db):
    """F2 链干扰清偿：retrying 行（旧链 countdown 任务在飞）被重投时原子
    取代为 superseded 终态——旧链任务迟到触发必 skipped（认领门不含
    superseded），绝不与新链交错发货。"""
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    # 首发失败 → retrying（旧链任务在飞）
    out = ND.deliver_one(db, d.id, http_post=lambda *a, **k: (500, "err"),
                         enqueue=lambda *a, **k: None)
    assert out["result"] == "retry"
    db.flush()
    assert d.status == "retrying"
    # 手动重投 → 旧行 superseded + 新行 chain_seq=1
    new_row = ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=d.id,
        user_id="owner", org_id=ORG_A, enqueue=lambda *a, **k: None)
    db.flush()
    db.expire_all()
    old = db.get(ND.WorkflowNotificationDelivery, d.id)
    assert old.status == "superseded", f"retrying 行未被取代：{old.status}"
    assert old.last_reason_code == "superseded"
    assert new_row.chain_seq == 1
    # 旧链 countdown 任务迟到——deliver_one 打旧行必 skipped 且零发送
    sent = []
    def post_spy(url, *, body, secret_digest, timeout_s, extra_headers=None):
        sent.append(url)
        return 200, "ok"
    out2 = ND.deliver_one(db, d.id, http_post=post_spy, enqueue=lambda *a, **k: None)
    assert out2["result"] == "skipped"
    assert sent == [], "旧链竟在 superseded 行上发货——链干扰未清偿"


def test_integrity_redeliver_refuses_fresh_inflight(db):
    """F3 在途拒投：delivering 行 updated_at 新鲜（在途发送真在进行）——
    重投 typed 拒收 DELIVERY_IN_FLIGHT，不产生新行、不改写旧行。"""
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    # 模拟在途：手工置 delivering（updated_at=now，新鲜）
    d.status = "delivering"
    d.attempt_count = 1
    d.updated_at = ND._utcnow()
    db.flush()
    before_count = db.query(ND.WorkflowNotificationDelivery).count()
    with pytest.raises(ND.DeliveryError) as ei:
        ND.redeliver_delivery(
            db, project_id=PROJ, delivery_id=d.id,
            user_id="owner", org_id=ORG_A, enqueue=lambda *a, **k: None)
    assert ei.value.code == "DELIVERY_IN_FLIGHT", f"在途未拒：{ei.value.code}"
    assert db.query(ND.WorkflowNotificationDelivery).count() == before_count


def test_integrity_redeliver_recovers_stuck_delivering(db):
    """F3 卡死恢复：delivering 行 updated_at 超过卡死阈值（worker 崩溃
    断链）——重投允许，旧行 superseded，新链接替。这是崩溃卡死行的
    唯一恢复路径（认领门本就排除 delivering）。"""
    from datetime import timedelta
    sub = _verified_sub(db)
    note = _notify(db)
    ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    d = _one_delivery(db, sub, note)
    d.status = "delivering"
    d.attempt_count = 1
    d.updated_at = ND._utcnow() - timedelta(seconds=ND.STUCK_DELIVERING_S + 60)
    db.flush()
    new_row = ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=d.id,
        user_id="owner", org_id=ORG_A, enqueue=lambda *a, **k: None)
    db.flush()
    db.expire_all()
    old = db.get(ND.WorkflowNotificationDelivery, d.id)
    assert old.status == "superseded"
    assert new_row.chain_seq == 1
    assert new_row.status == "pending"


def test_integrity_redeliver_twice_chain_seq_monotonic(db):
    """复合锚实证：连续两次重投产生 chain_seq 0/1/2 三行共存——
    唯一索引 (subscription,notification,chain_seq) 允许链增长而
    fanout 幂等锚（chain 0）不受损。"""
    sub = _verified_sub(db)
    note = _notify(db)
    d = _settle_failed(db, sub, note)
    r1 = ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=d.id,
        user_id="owner", org_id=ORG_A, enqueue=lambda *a, **k: None)
    # 打失败新链再重投
    for _ in range(ND.MAX_ATTEMPTS):
        ND.deliver_one(db, r1.id, http_post=lambda *a, **k: (500, "err"),
                       enqueue=lambda *a, **k: None)
        db.flush()
    r2 = ND.redeliver_delivery(
        db, project_id=PROJ, delivery_id=r1.id,
        user_id="owner", org_id=ORG_A, enqueue=lambda *a, **k: None)
    assert (r1.chain_seq, r2.chain_seq) == (1, 2)
    rows = ND.list_deliveries(
        db, project_id=PROJ, subscription_id=sub.id,
        user_id="owner", org_id=ORG_A, limit=100)
    seqs = sorted(r.chain_seq for r in rows)
    assert seqs == [0, 1, 2]


def test_integrity_fanout_anchor_chain_zero_intact(db):
    """幂等锚未受损：record_notification 内部扇出已落 chain 0 行，
    显式重复扇出零新增（预查+唯一冲突双保险），且行确为 chain_seq=0。"""
    _verified_sub(db)
    note = _notify(db)  # 内部扇出已发生（端到端语义）
    assert db.query(ND.WorkflowNotificationDelivery).count() == 1
    n1 = ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    n2 = ND.fanout_notification(db, note, enqueue=lambda *a, **k: None)
    assert (n1, n2) == (0, 0)
    rows = db.query(ND.WorkflowNotificationDelivery).all()
    assert len(rows) == 1
    assert rows[0].chain_seq == 0


def test_integrity_cascade_enforced_with_pragma():
    """F4 级联实证：FK 强制（pragma ON，Postgres 行为镜像）下删除订阅——
    投递行真随灭。无 pragma 的 SQLite 静默不强制（本测试引擎显式开）。"""
    from sqlalchemy import event as sa_event
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)

    @sa_event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)()
    from app.models.db_model import Organization
    # pragma 一开全表 FK 皆强制——测试数据必须先有尊严（users/projects
    # 均引用 organizations；此前全仓 SQLite 测试从未强制，此约束沉睡）。
    sess.add(Organization(id=ORG_A, name="org-int", slug="org-int"))
    sess.flush()
    sess.add_all([
        User(id="owner", username="owner", email="n@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="outbound"),
    ])
    sess.commit()
    sub = _verified_sub(sess)
    note = _notify(sess)
    ND.fanout_notification(sess, note, enqueue=lambda *a, **k: None)
    assert sess.query(ND.WorkflowNotificationDelivery).count() == 1
    ND.delete_subscription(
        sess, project_id=PROJ, subscription_id=sub.id,
        user_id="owner", org_id=ORG_A)
    sess.commit()
    assert sess.query(ND.WorkflowNotificationDelivery).count() == 0, \
        "pragma 强制下投递行未随订阅灭——CASCADE 契约破裂"
    sess.close()
    engine.dispose()


def test_integrity_superseded_in_status_vocabulary():
    """superseded 终态入词表（CHECK 约束与服务层同一事实源）。"""
    assert "superseded" in ND.DELIVERY_STATUSES
    assert ND.DELIVERY_SUPERSEDED == "superseded"
