"""通知渠道扩展测试（ADR-0361 WP8）：适配层 / 三家 IM / 邮件摘要 / 重试链行自愈 / 端点守卫。

出站全部本地桩或注入替换——桩服务仅进程内（SMTP 桩绑 127.0.0.1 随机
端口），不访问外网；签名向量固定可手算（官方算法 + 固定输入 → 固定
输出字面量，回归钉扎）。

切片：A 适配层 7｜B 钉钉 8｜C 飞书 7｜D 企业微信 6｜E 邮件 11｜
F 自愈 8｜G 端点守卫 6 = 53 例。
"""
from __future__ import annotations

import importlib.util
import json
import socketserver
import sys
import threading
from datetime import datetime, timedelta
from email import message_from_bytes
from email.header import decode_header, make_header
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
from app.models.project import Project
from app.models.workflow_notification_outbound import (
    WorkflowNotificationDelivery,
    WorkflowNotificationSubscription,
)
from app.models.workflow_notifications import WorkflowNotification
from app.services.workflow_runtime import notification_delivery as ND
from app.services.workflow_runtime.notification_channels import (
    CHANNEL_ADAPTERS,
    get_adapter,
)
from app.services.workflow_runtime.notification_channels import dingtalk as DT
from app.services.workflow_runtime.notification_channels import email_digest as ED
from app.services.workflow_runtime.notification_channels import feishu as FS
from app.services.workflow_runtime.notification_channels.markdown import (
    escape_markdown,
)

pytestmark = pytest.mark.unit

ORG_A = 1101
PROJ = "proj-chan"

DT_TS = 1700000000000
DT_SECRET = "SECtest1234567890"
DT_VECTOR = "OlY4D3DeSyEApeL6Jt0WKSv4Ba33VsvixmcZAoyTGGM%3D"
FS_TS = 1700000000
FS_SECRET = "FEISHUsecret01"
FS_VECTOR = "e1XpxjQQAg+d82U9UxZ/j6HohcCVtMjycl5Ivh0TCy0="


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
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="chan"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


ENQUEUE_LOG: list = []


@pytest.fixture(autouse=True)
def _capture_enqueue(monkeypatch):
    ENQUEUE_LOG.clear()
    monkeypatch.setattr(
        ND, "_enqueue_celery",
        lambda did, countdown: ENQUEUE_LOG.append((did, countdown)))
    yield
    ENQUEUE_LOG.clear()


@pytest.fixture(autouse=True)
def _smtp_off(monkeypatch):
    """SMTP 环境钉未配置（conftest baseline 同款语义的双保险）——email
    用例自行 monkeypatch 开启（指向进程内桩）。"""
    monkeypatch.setenv("GIS_SMTP_HOST", "")
    monkeypatch.setenv("GIS_SMTP_PORT", "0")
    monkeypatch.setenv("GIS_SMTP_FROM", "")
    monkeypatch.setenv("GIS_SMTP_USER", "")
    monkeypatch.setenv("GIS_SMTP_PASSWORD", "")
    monkeypatch.setenv("GIS_SMTP_TLS", "0")


def _permissive_validator(url):
    return url


def _ok_handshake(url, *, secret_digest):
    return True, {"status": 200, "echo": True}


def _create(db, **over):
    params = dict(
        project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="webhook", target_url="https://hooks.example.io/wh",
        handshake_performer=_ok_handshake, url_validator=_permissive_validator,
    )
    params.update(over)
    return ND.create_subscription(db, **params)


def _note(db, note_id="wfnt_1", note_type="budget_threshold_exceeded",
          payload=None, created_at=None):
    row = WorkflowNotification(
        id=note_id, project_id=PROJ, type=note_type,
        payload_json=payload or {"workflow_id": "w1"},
        created_at=created_at or datetime(2026, 12, 22, 10, 0, 0),
    )
    db.add(row)
    db.commit()
    return row


# ── Slice A：适配层（7）───────────────────────────────────────────────


def test_registry_covers_full_word_list():
    from app.models.workflow_notification_outbound import SUBSCRIPTION_CHANNELS

    assert set(CHANNEL_ADAPTERS.keys()) == set(SUBSCRIPTION_CHANNELS)
    assert get_adapter("sms") is None


def test_webhook_adapter_build_request_passthrough():
    """webhook 经适配层行为零变化：载荷与目标原样透传（签名头由统一
    发送面注入）。"""
    adapter = get_adapter("webhook")
    url, headers, body = adapter.build_request(
        target_url="https://hooks.example.com/x", secret_digest="ab" * 32,
        config={}, body_text='{"type":"workflow_notification"}',
        event_id="e1", delivery_id="d1")
    assert url == "https://hooks.example.com/x"
    assert headers == {}
    assert body == '{"type":"workflow_notification"}'


def test_webhook_adapter_classify_2xx_and_non_2xx():
    adapter = get_adapter("webhook")
    assert adapter.classify(200, "ok").ok is True
    v = adapter.classify(500, "boom")
    assert v.ok is False and v.retryable is True
    assert v.reason_code == "http_error"


def test_classify_platform_json_ok_retry_permanent():
    from app.services.workflow_runtime.notification_channels.base import (
        classify_platform_json)

    ok = classify_platform_json(200, '{"errcode":0}', ok_codes=(0,),
                                permanent_codes=(310000,))
    assert ok.ok and not ok.retryable
    perm = classify_platform_json(200, '{"errcode":310000}', ok_codes=(0,),
                                  permanent_codes=(310000,))
    assert not perm.ok and not perm.retryable
    assert perm.reason_code == "channel_permanent"
    assert perm.platform_code == "310000"
    retry = classify_platform_json(200, '{"errcode":410100}', ok_codes=(0,),
                                   permanent_codes=(310000,))
    assert retry.retryable and not retry.ok


def test_classify_platform_json_invalid_response_retry():
    from app.services.workflow_runtime.notification_channels.base import (
        classify_platform_json)

    v = classify_platform_json(200, "not-json", ok_codes=(0,),
                               permanent_codes=())
    assert v.retryable and v.reason_code == "response_invalid"
    v2 = classify_platform_json(200, '[1,2]', ok_codes=(0,), permanent_codes=())
    assert v2.retryable


def test_markdown_escape_neutralizes_structure_injection():
    escaped = escape_markdown("[click](https://evil.example) #h1 **bold**\r\n@all")
    assert "[click](https://evil.example)" not in escaped
    assert "\\#" in escaped and "\\*\\*" in escaped
    assert "\n" not in escaped  # 换行折叠——行结构注入失效


def test_classify_transport_exception_timeout_vs_connection():
    from app.services.workflow_runtime.notification_channels.base import (
        classify_transport_exception)

    class _Timeout(Exception):
        pass

    class _ConnRefused(Exception):
        pass

    assert classify_transport_exception(_Timeout()).reason_code == "timeout"
    assert classify_transport_exception(
        _ConnRefused()).reason_code == "connection_error"


# ── Slice B：钉钉（8）─────────────────────────────────────────────────


def test_dingtalk_sign_vector_fixed():
    """固定签名向量（官方算法：key=secret, msg=f"{ms}\\n{secret}"，b64+
    urlencode）——回归钉扎。"""
    assert DT.sign_request(DT_TS, DT_SECRET) == DT_VECTOR


def test_dingtalk_build_request_appends_signed_query_and_markdown():
    adapter = get_adapter("dingtalk")
    body = json.dumps({
        "type": "workflow_notification", "id": "e1",
        "event_type": "sla_breached", "severity": "critical",
        "project_id": PROJ, "created_at": "2026-12-22T10:00:00",
        "payload": {"workflow_id": "w1"},
    }, separators=(",", ":"), ensure_ascii=False)
    url, headers, payload = adapter.build_request(
        target_url="https://oapi.dingtalk.com/robot/send?access_token=t1",
        secret_digest="ab" * 32, config={"sign_key": DT_SECRET},
        body_text=body, event_id="e1", delivery_id="d1")
    assert url.startswith(
        "https://oapi.dingtalk.com/robot/send?access_token=t1&timestamp=")
    assert "&sign=" in url
    obj = json.loads(payload)
    assert obj["msgtype"] == "markdown"
    assert obj["markdown"]["title"]
    assert "sla" in obj["markdown"]["text"] and "breached" in obj["markdown"]["text"]
    assert headers == {}


def test_dingtalk_target_whitelist_ok_and_rejected():
    adapter = get_adapter("dingtalk")
    adapter.validate_target("https://oapi.dingtalk.com/robot/send?access_token=x")
    with pytest.raises(ValueError) as ei:
        adapter.validate_target("https://evil.example.com/robot/send")
    assert "白名单" in str(ei.value)


def test_dingtalk_classify_errcode0_ok():
    adapter = get_adapter("dingtalk")
    assert adapter.classify(200, '{"errcode":0,"errmsg":"ok"}').ok is True


def test_dingtalk_classify_310000_permanent():
    adapter = get_adapter("dingtalk")
    v = adapter.classify(
        200, '{"errcode":310000,"errmsg":"keywords not in content"}')
    assert not v.ok and not v.retryable
    assert v.reason_code == "channel_permanent"
    assert v.platform_code == "310000"


def test_dingtalk_classify_410100_retry():
    adapter = get_adapter("dingtalk")
    v = adapter.classify(200, '{"errcode":410100,"errmsg":"发送速度太快"}')
    assert v.retryable and not v.ok


def test_dingtalk_classify_errcode_string_coerced():
    """官方文档成功示例存在 errcode 为字符串的形态——int 强转判定。"""
    adapter = get_adapter("dingtalk")
    assert adapter.classify(200, '{"errcode":"0","errmsg":"ok"}').ok is True


def test_dingtalk_probe_request_text_and_missing_sign_key_raises():
    adapter = get_adapter("dingtalk")
    url, headers, payload = adapter.probe_request(
        target_url="https://oapi.dingtalk.com/robot/send?access_token=t",
        secret_digest="ab" * 32, config={"sign_key": DT_SECRET})
    assert "timestamp=" in url and "sign=" in url
    assert json.loads(payload)["msgtype"] == "text"
    with pytest.raises(ValueError):
        adapter.build_request(
            target_url="https://oapi.dingtalk.com/robot/send",
            secret_digest="ab" * 32, config={}, body_text="{}", event_id="",
            delivery_id="")


# ── Slice C：飞书（7）─────────────────────────────────────────────────


def test_feishu_sign_vector_fixed():
    """固定签名向量（官方算法：key=f"{秒}\\n{secret}"，msg=空串，b64）。

    与钉钉相反——签名串是 HMAC **key**（官方示例原文）。"""
    assert FS.sign_request(FS_TS, FS_SECRET) == FS_VECTOR


def test_feishu_build_request_body_carries_timestamp_and_sign():
    adapter = get_adapter("feishu")
    body = json.dumps({
        "type": "workflow_notification", "id": "e1",
        "event_type": "budget_threshold_exceeded", "severity": "warning",
        "project_id": PROJ, "created_at": "2026-12-22T10:00:00",
        "payload": {},
    }, separators=(",", ":"), ensure_ascii=False)
    url, headers, payload = adapter.build_request(
        target_url="https://open.feishu.cn/open-apis/bot/v2/hook/h1",
        secret_digest="ab" * 32, config={"sign_key": FS_SECRET},
        body_text=body, event_id="e1", delivery_id="d1")
    assert url == "https://open.feishu.cn/open-apis/bot/v2/hook/h1"  # 签名进 body 不进 URL
    obj = json.loads(payload)
    assert obj["msg_type"] == "text"
    assert obj["timestamp"].isdigit()  # 官方：秒级时间戳（字符串）放 body
    assert obj["sign"]
    assert "budget" in obj["content"]["text"] and "exceeded" in obj["content"]["text"]


def test_feishu_target_whitelist():
    adapter = get_adapter("feishu")
    adapter.validate_target("https://open.feishu.cn/open-apis/bot/v2/hook/h")
    with pytest.raises(ValueError):
        adapter.validate_target("https://open.feishu.cn.evil.io/hook/h")


def test_feishu_classify_code0_ok():
    adapter = get_adapter("feishu")
    assert adapter.classify(200, '{"code":0,"msg":"success"}').ok is True
    # 旧协议冗余字段同判
    assert adapter.classify(200, '{"StatusCode":0,"StatusMessage":"success"}').ok is True


def test_feishu_classify_19024_keyword_permanent():
    adapter = get_adapter("feishu")
    v = adapter.classify(200, '{"code":19024,"msg":"Key Words Not Found"}')
    assert not v.ok and not v.retryable
    assert v.reason_code == "channel_permanent"


def test_feishu_classify_19021_sign_retryable():
    """官方对策「重新生成 timestamp+sign 后可重试」——每次尝试重签，
    19021 判可重试（区别于关键词/IP 配置类）。"""
    adapter = get_adapter("feishu")
    v = adapter.classify(200, '{"code":19021,"msg":"sign match fail"}')
    assert v.retryable and not v.ok


def test_feishu_classify_9499_permanent():
    adapter = get_adapter("feishu")
    v = adapter.classify(200, '{"code":9499,"msg":"Bad Request"}')
    assert not v.ok and not v.retryable


# ── Slice D：企业微信（6）─────────────────────────────────────────────


def test_wecom_target_whitelist():
    adapter = get_adapter("wecom")
    adapter.validate_target(
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k")
    with pytest.raises(ValueError):
        adapter.validate_target("https://qyapi.weixin.qq.com.evil.io/send")


def test_wecom_no_signing_needed():
    adapter = get_adapter("wecom")
    assert adapter.config_keys() == ()  # 无加签——key 即在 URL
    body = json.dumps({"id": "e1", "event_type": "sla_recovered",
                       "severity": "info", "project_id": PROJ,
                       "created_at": "2026-12-22T10:00:00", "payload": {}},
                      separators=(",", ":"))
    url, headers, payload = adapter.build_request(
        target_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k",
        secret_digest="", config={}, body_text=body, event_id="e1",
        delivery_id="d1")
    assert url.endswith("key=k")
    obj = json.loads(payload)
    assert obj["msgtype"] == "markdown"
    assert "recovered" in obj["markdown"]["content"]


def test_wecom_classify_errcode0_ok():
    adapter = get_adapter("wecom")
    assert adapter.classify(200, '{"errcode":0,"errmsg":"ok"}').ok is True


def test_wecom_classify_93000_permanent():
    adapter = get_adapter("wecom")
    v = adapter.classify(200, '{"errcode":93000,"errmsg":"invalid webhook url"}')
    assert not v.ok and not v.retryable


def test_wecom_classify_45009_rate_limit_retry():
    adapter = get_adapter("wecom")
    v = adapter.classify(200, '{"errcode":45009,"errmsg":"超过限制"}')
    assert v.retryable and not v.ok


def test_wecom_markdown_content_escaped():
    escaped = escape_markdown("<script>alert(1)</script> ## header")
    adapter = get_adapter("wecom")
    body = json.dumps({"id": "e", "event_type": "x", "severity": "info",
                       "project_id": PROJ, "created_at": None,
                       "payload": {"msg": "## fake header"}},
                      separators=(",", ":"))
    _, _, payload = adapter.build_request(
        target_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k",
        secret_digest="", config={}, body_text=body, event_id="e",
        delivery_id="d")
    assert "## fake" not in json.loads(payload)["markdown"]["content"]
    assert escaped


# ── Slice E：邮件摘要（11）────────────────────────────────────────────


class _StubSMTPHandler(socketserver.StreamRequestHandler):
    """进程内最小 SMTP 桩（220/EHLO/MAIL/RCPT/DATA/QUIT；收信入 server.msgs）。"""

    def handle(self):
        self.wfile.write(b"220 stub ESMTP\r\n")
        envelope = {"from": None, "to": []}
        data_mode = False
        buf = b""
        while True:
            line = self.rfile.readline()
            if not line:
                break
            if data_mode:
                if line.strip() == b".":
                    self.wfile.write(b"250 OK queued\r\n")
                    self.server.msgs.append(
                        (envelope["from"], list(envelope["to"]), buf))
                    data_mode = False
                    buf = b""
                else:
                    if line.startswith(b"."):
                        line = line[1:]
                    buf += line
                continue
            cmd = line.strip().upper()
            if cmd.startswith(b"EHLO") or cmd.startswith(b"HELO"):
                self.wfile.write(b"250-stub\r\n250 OK\r\n")
            elif cmd.startswith(b"MAIL FROM"):
                envelope["from"] = line.split(b":", 1)[1].strip().decode()
                self.wfile.write(b"250 OK\r\n")
            elif cmd.startswith(b"RCPT TO"):
                envelope["to"].append(line.split(b":", 1)[1].strip().decode())
                self.wfile.write(b"250 OK\r\n")
            elif cmd.startswith(b"DATA"):
                self.wfile.write(b"354 go\r\n")
                data_mode = True
            elif cmd.startswith(b"QUIT"):
                self.wfile.write(b"221 bye\r\n")
                break
            else:
                self.wfile.write(b"250 OK\r\n")


class _StubSMTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _StubSMTPHandler)
        self.msgs = []


@pytest.fixture
def smtp_stub(monkeypatch):
    server = _StubSMTPServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = "127.0.0.1", server.server_address[1]
    monkeypatch.setenv("GIS_SMTP_HOST", host)
    monkeypatch.setenv("GIS_SMTP_PORT", str(port))
    monkeypatch.setenv("GIS_SMTP_FROM", "digest@webgis.test")
    yield server
    server.shutdown()
    server.server_close()


def _email_sub(db, recipients=None, cadence="daily", **over):
    if recipients is None:
        recipients = ["a@x.io", "b@x.io"]
    params = dict(
        project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="email_digest", target_url="",
        channel_config={"recipients": recipients, "cadence": cadence},
        handshake_performer=_ok_handshake, url_validator=_permissive_validator,
    )
    params.update(over)
    return ND.create_subscription(db, **params)


def test_email_channel_not_configured_typed(db):
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db, channel="email_digest", target_url="")
    assert ei.value.code == "CHANNEL_NOT_CONFIGURED"


def test_email_subscribe_requires_recipients_and_cadence(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    with pytest.raises(ND.DeliveryError) as ei:
        _email_sub(db, recipients=[])
    assert ei.value.code == "CHANNEL_CONFIG_INVALID"
    with pytest.raises(ND.DeliveryError) as ei2:
        _email_sub(db, cadence="hourly")
    assert ei2.value.code == "CHANNEL_CONFIG_INVALID"
    with pytest.raises(ND.DeliveryError) as ei3:
        _email_sub(db, channel_config={
            "recipients": ["a@x.io"], "cadence": "daily", "boom": 1})
    assert ei3.value.code == "CHANNEL_CONFIG_INVALID"


def test_email_recipient_shape_rejected(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    with pytest.raises(ND.DeliveryError) as ei:
        _email_sub(db, recipients=["not-an-email"])
    assert ei.value.code == "CHANNEL_CONFIG_INVALID"


def test_email_recipient_cap_10(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    with pytest.raises(ND.DeliveryError) as ei:
        _email_sub(db, recipients=[f"r{i}@x.io" for i in range(11)])
    assert ei.value.code == "CHANNEL_CONFIG_INVALID"


def test_email_subscribe_ok_with_smtp_env(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    row, plaintext = _email_sub(db)
    assert row.channel == "email_digest"
    assert row.handshake_state == "verified"  # none 握手——配置面即门
    assert row.enabled is True
    assert row.channel_config["cadence"] == "daily"
    assert row.channel_config["recipients"] == ["a@x.io", "b@x.io"]
    assert plaintext.startswith("whsec_")


def test_email_target_url_must_be_empty(db, monkeypatch):
    from app.services.workflow_runtime.notification_channels.email_digest import (
        validate_email_config)

    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    assert validate_email_config(
        {"recipients": ["a@x.io"], "cadence": "weekly"})["cadence"] == "weekly"
    sub, _ = _email_sub(db, cadence="weekly")
    with pytest.raises(ND.DeliveryError) as ei:
        ND.update_subscription(
            db, project_id=PROJ, subscription_id=sub.id,
            user_id="owner", org_id=ORG_A, target_url="https://hooks.example.com/x")
    assert ei.value.code == "TARGET_URL_INVALID"


def test_email_window_daily_start_midnight():
    now = datetime(2026, 12, 22, 15, 30, 45)
    start = ED.window_start("daily", now)
    assert start == datetime(2026, 12, 22, 0, 0, 0)
    assert ED.window_start("weekly", now) == now - timedelta(days=7)


def test_email_window_aggregates_matching_events_only(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    sub, _ = _email_sub(db, event_types=["budget_threshold_exceeded"])
    _note(db, "n1", "budget_threshold_exceeded",
          created_at=datetime(2026, 12, 22, 9, 0, 0))
    _note(db, "n2", "sla_recovered",
          created_at=datetime(2026, 12, 22, 9, 5, 0))
    _note(db, "n3", "budget_threshold_exceeded",
          created_at=datetime(2026, 12, 21, 23, 0, 0))  # 昨日（窗口外）
    notes = ED.window_events(
        db, sub, now=datetime(2026, 12, 22, 12, 0, 0))
    ids = {n.id for n in notes}
    assert "n1" in ids and "n2" not in ids and "n3" not in ids


def test_email_stub_smtp_receives_headers_and_body(db, smtp_stub):
    """进程内 SMTP 桩收信断言：信封（MAIL FROM/RCPT TO）、Subject、
    纯文本 + 转义 HTML 双正文、窗口汇总行。"""
    sub, _ = _email_sub(db, cadence="weekly")
    _note(db, "n1", "budget_threshold_exceeded",
          payload={"workflow_id": "w1", "note": "<tmp>&项目"},
          created_at=datetime(2026, 12, 22, 9, 0, 0))
    trigger = _note(db, "n2", "sla_breached",
                    payload={"workflow_id": "w1"},
                    created_at=datetime(2026, 12, 22, 10, 0, 0))
    status, text = ED.deliver_email_digest(
        db, sub, trigger, now=datetime(2026, 12, 22, 12, 0, 0))
    assert status == 200 and "2 recipient" in text
    assert len(smtp_stub.msgs) == 1
    sender, rcpts, raw = smtp_stub.msgs[0]
    assert sender.strip("<>") == "digest@webgis.test"  # smtplib 信封带 <>
    assert [r.strip("<>") for r in rcpts] == ["a@x.io", "b@x.io"]
    msg = message_from_bytes(raw)
    subject = str(make_header(decode_header(msg["Subject"])))  # RFC2047 解码
    assert subject
    assert "× 2" in subject  # 窗口内 2 条事件汇总
    assert msg["From"] == "digest@webgis.test"
    assert set(msg["To"].split(", ")) == {"a@x.io", "b@x.io"}
    assert msg.is_multipart()
    parts = {
        p.get_content_type():
            (p.get_payload(decode=True) or b"").decode("utf-8", "replace")
        for p in msg.walk() if not p.is_multipart()
    }
    plain = parts["text/plain"]
    html = parts["text/html"]
    assert "n1 对应事件类型" not in plain
    # 邮件正文为纯文本/HTML 摘要——事件类型原样（不经 markdown 转义）
    assert "budget_threshold_exceeded" in plain and "sla_breached" in plain
    assert "<table" in html and "budget_threshold_exceeded" in html
    assert "<table" not in plain  # 纯文本正文无 HTML 结构（载荷原样进 text/plain）
    assert "&lt;tmp&gt;" in html and "&amp;" in html  # HTML 正文经转义（P2-6）


def test_email_send_not_configured_is_permanent(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    sub, _ = _email_sub(db)
    row, _ = _delivery_row(db, sub, "n1")
    # 订阅与发送之间 SMTP 下线（env 清空）——发送面判永久失败。
    monkeypatch.setenv("GIS_SMTP_HOST", "")
    monkeypatch.setenv("GIS_SMTP_PORT", "0")
    monkeypatch.setenv("GIS_SMTP_FROM", "")
    outcome = ND.deliver_one(db, row.id)
    assert outcome["result"] == "failed"
    assert outcome["reason"] == "channel_not_configured"
    db.refresh(row)
    assert row.status == "failed"
    assert row.last_reason_code == "channel_not_configured"


def _delivery_row(db, sub, note_id, **over):
    note = _note(db, note_id)
    row = WorkflowNotificationDelivery(
        id=f"wfnd_{note_id}", subscription_id=sub.id, notification_id=note.id,
        project_id=PROJ, chain_seq=0, attempt_count=over.pop("attempt_count", 0),
        status=over.pop("status", "pending"),
        last_reason_code=over.pop("last_reason_code", None),
        next_attempt_at=over.pop("next_attempt_at", None),
        self_heal_count=over.pop("self_heal_count", 0),
        created_at=datetime(2026, 12, 22, 8, 0, 0),
        updated_at=datetime(2026, 12, 22, 8, 0, 0),
    )
    db.add(row)
    db.commit()
    return row, note


# ── Slice F：重试链行自愈（8）─────────────────────────────────────────


def _retry_row(db, *, next_at, self_heal=0, status="retrying", attempt=1):
    sub, _ = _create(db)
    note = _note(db)
    row = WorkflowNotificationDelivery(
        id=f"wfnd_retry_{note.id}", subscription_id=sub.id,
        notification_id=note.id, project_id=PROJ, chain_seq=0,
        attempt_count=attempt, status=status,
        last_reason_code="http_error", last_error="boom",
        next_attempt_at=next_at, self_heal_count=self_heal,
        created_at=datetime(2026, 12, 22, 8, 0, 0),
        updated_at=datetime(2026, 12, 22, 8, 0, 0),
    )
    db.add(row)
    db.commit()
    return row


NOW = datetime(2026, 12, 22, 12, 0, 0)


def test_retry_heal_takes_over_expired_retrying_row(db):
    row = _retry_row(db, next_at=NOW - timedelta(hours=2))
    healed = ND.requeue_expired_retry_deliveries(db, now=NOW)
    assert healed == [row.id]
    assert ENQUEUE_LOG and ENQUEUE_LOG[0][0] == row.id
    assert ENQUEUE_LOG[0][1] == 0


def test_retry_heal_deducts_budget_and_respects_cap(db):
    row = _retry_row(db, next_at=NOW - timedelta(hours=2))
    # 连续自愈至预算上限（3）
    for round_no in range(1, 4):
        db.refresh(row)
        db.execute  # noqa: B018 — noop（可读性）
        row.next_attempt_at = NOW - timedelta(hours=2)
        row.status = "retrying"
        row.attempt_count = row.attempt_count + 1
        db.commit()
        healed = ND.requeue_expired_retry_deliveries(db, now=NOW)
        assert healed == [row.id], round_no
    db.refresh(row)
    assert row.self_heal_count == 3
    # 预算耗尽——不再自愈（手动重投兜底不变）
    row.next_attempt_at = NOW - timedelta(hours=2)
    row.status = "retrying"
    db.commit()
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == []


def test_retry_heal_skips_fresh_next_attempt(db):
    """未过期（真实 countdown 链在路上）的行不动。"""
    row = _retry_row(db, next_at=NOW + timedelta(seconds=30))
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == []
    db.refresh(row)
    assert row.self_heal_count == 0


def test_retry_heal_skips_terminal_and_pending_rows(db):
    sub, _ = _create(db)
    note = _note(db)
    for i, status in enumerate(("failed", "success", "superseded", "pending", "delivering")):
        row = WorkflowNotificationDelivery(
            id=f"wfnd_{status}_{note.id}", subscription_id=sub.id,
            notification_id=f"{note.id}_{i}", project_id=PROJ, chain_seq=0,
            attempt_count=1, status=status,
            next_attempt_at=NOW - timedelta(hours=2),
            created_at=datetime(2026, 12, 22, 8, 0, 0),
            updated_at=datetime(2026, 12, 22, 8, 0, 0))
        db.add(row)
        db.commit()
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == []


def test_retry_heal_advances_next_attempt_and_keeps_failure_evidence(db):
    """自愈推进 next_attempt_at（防重复烧预算）；last_reason_code/
    last_error 失败证据原样保留（清扫器同款纪律）。"""
    row = _retry_row(db, next_at=NOW - timedelta(hours=2))
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == [row.id]
    db.refresh(row)
    assert row.next_attempt_at == NOW
    assert row.last_reason_code == "http_error"
    assert row.last_error == "boom"
    # 同窗内不再重复自愈（next_attempt_at 已推进到 now）
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == []


def test_retry_heal_then_deliver_success(db):
    """自愈重入队 → 既有任务体再投 → 行走真实状态机到 success（闭环）。"""
    row = _retry_row(db, next_at=NOW - timedelta(hours=2))
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == [row.id]
    db.refresh(row)
    assert row.status == "retrying"
    outcome = ND.deliver_one(
        db, row.id,
        http_post=lambda *a, **k: (200, '{"errcode":0}',),
        )
    assert outcome["result"] == "success"
    db.refresh(row)
    assert row.status == "success"


def test_retry_heal_pending_first_attempt_predicate_disjoint(db):
    """首发自愈（pending/attempt=0）与重试链自愈（retrying/attempt≥1）
    谓词不相交——一行至多进一个目标集。"""
    sub, _ = _create(db)
    note = _note(db)
    pending_row = WorkflowNotificationDelivery(
        id="wfnd_pending_only", subscription_id=sub.id,
        notification_id=note.id, project_id=PROJ, chain_seq=0,
        attempt_count=0, status="pending",
        next_attempt_at=NOW - timedelta(hours=2),
        created_at=NOW - timedelta(hours=3), updated_at=NOW - timedelta(hours=3))
    db.add(pending_row)
    db.commit()
    assert ND.requeue_expired_retry_deliveries(db, now=NOW) == []
    healed = ND.requeue_unattempted_deliveries(db, now=NOW)
    assert healed == ["wfnd_pending_only"]


def test_sweep_task_includes_healed_retry(db, monkeypatch):
    """清扫任务体接线：返回 dict 携带 healed_retry；fail-open。"""
    row = _retry_row(db, next_at=NOW - timedelta(hours=2))

    class _FakeSession:
        def __enter__(self):
            return db

        def __exit__(self, *a):
            return False

        def commit(self):
            db.commit()

        def rollback(self):
            db.rollback()

    monkeypatch.setattr(
        "app.core.database.SessionLocal", lambda: _FakeSession())
    result = ND.workflow_notification_delivery_sweep.run()
    assert result["healed_retry"] == [row.id]
    assert result["swept"] == []
    assert result["healed"] == []


# ── Slice G：端点与守卫（6）───────────────────────────────────────────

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
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(User(id="u1", username="owner", email="o@example.com",
                org_id=ORG_A, role="admin", is_active=True))
    db.add(User(id="u2", username="stranger", email="s@example.com",
                org_id=999, role="viewer", is_active=True))
    db.add(Project(id="p1", org_id=ORG_A, owner_id="u1", name="P1",
                   status="active"))
    db.add(Project(id="p2", org_id=999, owner_id="u2", name="P2",
                   status="active"))
    db.commit()
    monkeypatch.setattr(ND, "validate_target_url", lambda url: url)
    enqueue_log = []
    monkeypatch.setattr(ND, "_enqueue_celery",
                        lambda did, countdown: enqueue_log.append((did, countdown)))
    # 渠道化握手门全桩：探针经注入 post 恒判 ok
    monkeypatch.setattr(
        ND, "http_post_signed",
        lambda *a, **k: (200, '{"errcode":0}'))

    module = _load_route_module("notification_subscriptions")
    app = FastAPI()
    app.include_router(module.router, prefix="/api/v1")
    caller = {"user_id": "u1", "org_id": ORG_A}

    def _user():
        return caller

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    client = TestClient(app)
    yield type("Env", (), {
        "db": db, "client": client, "caller": caller, "module": module,
        "app": app})()
    db.close()
    engine.dispose()


def test_route_create_dingtalk_roundtrip_masks_sign_key(env):
    resp = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "dingtalk",
              "target_url": "https://oapi.dingtalk.com/robot/send?access_token=t",
              "channel_config": {"sign_key": DT_SECRET}})
    assert resp.status_code == 201, resp.text
    sub = resp.json()["subscription"]
    assert sub["channel"] == "dingtalk"
    masked = sub["channel_config_masked"]
    assert masked["sign_key_masked"].startswith("SEC")
    assert "****" in masked["sign_key_masked"]
    assert DT_SECRET not in json.dumps(sub)  # 明文绝不回显
    assert env.db.query(WorkflowNotificationSubscription).count() == 1


def test_route_im_host_whitelist_rejected_422(env):
    resp = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "feishu",
              "target_url": "https://evil.example.com/hook",
              "channel_config": {"sign_key": FS_SECRET}})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "TARGET_URL_REJECTED"


def test_route_email_digest_not_configured_422(env):
    resp = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "email_digest", "target_url": "",
              "channel_config": {"recipients": ["a@x.io"], "cadence": "daily"}})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "CHANNEL_NOT_CONFIGURED"


def test_route_email_digest_roundtrip_with_smtp_stub(env, smtp_stub):
    resp = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "email_digest", "target_url": "",
              "channel_config": {"recipients": ["a@x.io"],
                                 "cadence": "weekly",
                                 "subject_prefix": "[测试]"}})
    assert resp.status_code == 201, resp.text
    sub = resp.json()["subscription"]
    assert sub["channel_config_masked"]["cadence"] == "weekly"
    assert sub["channel_config_masked"]["recipients"] == ["a@x.io"]
    # 掩码投影绝无 sign_key 键
    assert "sign_key" not in json.dumps(sub)


def test_route_health_has_channel_field(env):
    resp = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "wecom",
              "target_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k"})
    assert resp.status_code == 201, resp.text
    resp = env.client.get("/api/v1/projects/p1/notification-deliveries/health")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["channel"] == "wecom"


# ── Slice H：review 清偿回归（P1-1/P1-2/P2-1..4）─────────────────────


def test_review_p11_update_target_whitelist_enforced(db, monkeypatch):
    """P1-1：IM 渠道 update target_url 必须过平台白名单（创建面不能在
    更新面失守）；webhook 不受限（既有语义）。"""
    sub, _ = _create(db, channel="dingtalk",
                     target_url="https://oapi.dingtalk.com/robot/send?access_token=t",
                     channel_config={"sign_key": DT_SECRET})
    with pytest.raises(ND.DeliveryError) as ei:
        ND.update_subscription(
            db, project_id=PROJ, subscription_id=sub.id,
            user_id="owner", org_id=ORG_A,
            target_url="https://evil.example.com/robot/send")
    assert ei.value.code == "TARGET_URL_REJECTED"
    db.refresh(sub)
    assert sub.target_url.startswith("https://oapi.dingtalk.com")
    # webhook 更新到任意主机仍放行（既有语义零变化）
    wh, _ = _create(db)
    ND.update_subscription(
        db, project_id=PROJ, subscription_id=wh.id,
        user_id="owner", org_id=ORG_A,
        target_url="https://anywhere.example.com/hook",
        handshake_performer=_ok_handshake)


def test_review_p11_consume_side_gate(db):
    """P1-1 消费面兜底：历史行 target_url 指向非白名单主机 → 发送前
    url_rejected 永久失败（创建/更新/重投/自愈全路径同门）。"""
    sub, _ = _create(db, channel="dingtalk",
                     target_url="https://oapi.dingtalk.com/robot/send?access_token=t",
                     channel_config={"sign_key": DT_SECRET})
    # 直接改库模拟历史脏行（绕过服务面校验）
    sub.target_url = "https://evil.example.com/robot/send"
    db.commit()
    row, _ = _delivery_row(db, sub, "n_evil")
    outcome = ND.deliver_one(db, row.id)
    assert outcome["result"] == "failed"
    assert outcome["reason"] == "url_rejected"
    db.refresh(row)
    assert row.status == "failed" and row.last_reason_code == "url_rejected"


def test_review_p12_transport_exception_stays_retryable(db):
    """P1-2：非 Timeout/Connection 命名的传输异常（SSL/代理/分块等）
    保持既有 connection_error 可重试语义——绝不变永久。"""
    sub, _ = _create(db)

    class _SSLError(Exception):
        pass

    row, _ = _delivery_row(db, sub, "n_ssl", status="pending")
    outcome = ND.deliver_one(
        db, row.id, http_post=_raise(_SSLError("certificate verify failed")))
    assert outcome["result"] == "retry"
    assert outcome["reason"] == "connection_error"
    db.refresh(row)
    assert row.status == "retrying" and row.attempt_count == 1


def test_review_p12_build_error_is_permanent(db):
    """构造面异常（适配器配置缺项）→ channel_permanent 终态（与传输面
    区分——P1-2 拆分的另一半）。历史缺配行直接改库模拟（创建面会自动
    填 sign_key）；http_post 注入桩——绝不触网。"""
    sub, _ = _create(db, channel="dingtalk",
                     target_url="https://oapi.dingtalk.com/robot/send?access_token=t",
                     channel_config={"sign_key": DT_SECRET})
    sub.channel_config = {}
    db.commit()
    row, _ = _delivery_row(db, sub, "n_build")
    outcome = ND.deliver_one(db, row.id, http_post=lambda *a, **k: (200, "{}"))
    assert outcome["result"] == "failed"
    assert outcome["reason"] == "channel_permanent"
    db.refresh(row)
    assert row.status == "failed"


def _raise(exc):
    def _post(*a, **k):
        raise exc
    return _post


def test_review_p21_webhook_rejects_unknown_config_keys(db):
    """P2-1：webhook 渠道 channel_config 任意键一律拒（config_keys=空）。"""
    with pytest.raises(ND.DeliveryError) as ei:
        _create(db, channel_config={"boom": 1})
    assert ei.value.code == "CHANNEL_CONFIG_INVALID"


def test_review_p22_wecom_stores_no_plaintext_sign_key(db):
    """P2-2：wecom 无加签——channel_config 不落 sign_key 明文。"""
    sub, plaintext = _create(
        db, channel="wecom",
        target_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k")
    assert sub.channel_config is None
    assert plaintext.startswith("whsec_")


def test_review_p23_rotate_syncs_sign_key(db):
    """P2-3：IM 渠道 rotate_secret 同步 channel_config.sign_key（新明文）。"""
    sub, _old = _create(db, channel="feishu",
                        target_url="https://open.feishu.cn/open-apis/bot/v2/hook/h",
                        channel_config={"sign_key": FS_SECRET})
    row, new_plaintext = ND.update_subscription(
        db, project_id=PROJ, subscription_id=sub.id,
        user_id="owner", org_id=ORG_A, rotate_secret=True)
    assert new_plaintext
    db.refresh(sub)
    assert sub.channel_config["sign_key"] == new_plaintext


def test_review_p24_subject_prefix_rejects_newline(db, monkeypatch):
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    with pytest.raises(ND.DeliveryError) as ei:
        _email_sub(db, channel_config={
            "recipients": ["a@x.io"], "cadence": "daily",
            "subject_prefix": "a\r\nb"})
    assert ei.value.code == "CHANNEL_CONFIG_INVALID"


def test_route_anonymous_rejected_without_override(env, monkeypatch):
    """匿名面：去掉 get_current_user override 后 401（auth-enforcing Depends
    ——新字段/新渠道未新增任何 public mutating 端点）。"""
    env.app.dependency_overrides.pop(get_current_user, None)
    resp = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "webhook", "target_url": "https://hooks.example.com/x"})
    assert resp.status_code == 401


# ── R5 审查修复回归：F217 / F226 / F286 ─────────────────────────────────


def test_f217_feishu_path_token_masked_in_views(env):
    """飞书 webhook 令牌在路径中：创建/清单/单条/健康视图一律掩码。"""
    path_secret = "FS_PATH_SECRET_9f8e7d6c"
    feishu_url = f"https://open.feishu.cn/open-apis/bot/v2/hook/{path_secret}"
    created = env.client.post(
        "/api/v1/projects/p1/notification-subscriptions",
        json={"channel": "feishu", "target_url": feishu_url,
              "channel_config": {"sign_key": FS_SECRET}})
    assert created.status_code == 201, created.text
    sub_id = created.json()["subscription"]["id"]
    listing = env.client.get("/api/v1/projects/p1/notification-subscriptions")
    single = env.client.get(
        f"/api/v1/projects/p1/notification-subscriptions/{sub_id}")
    health = env.client.get("/api/v1/projects/p1/notification-deliveries/health")
    assert listing.status_code == single.status_code == health.status_code == 200
    expected = "https://open.feishu.cn/open-apis/bot/v2/hook/********"
    assert created.json()["subscription"]["target_url"] == expected
    assert listing.json()["items"][0]["target_url"] == expected
    assert single.json()["subscription"]["target_url"] == expected
    assert health.json()["items"][0]["target_url"] == expected
    for body in (created, listing, single, health):
        assert path_secret not in body.text


def test_f217_im_handshake_error_sanitized():
    """IM 探针握手异常文本经统一脱敏（路径令牌与 query 凭证不回显）。"""
    import requests

    from app.services.workflow_runtime.notification_channels import (
        get_adapter,
    )
    from app.services.workflow_runtime.notification_channels.registry import (
        perform_channel_handshake,
    )

    path_secret = "FS_ERR_PATH_SECRET"
    url = (f"https://open.feishu.cn/open-apis/bot/v2/hook/{path_secret}"
           "?access_token=tok-secret")

    def _raise(*args, **kwargs):
        raise requests.ConnectionError(
            f"Max retries exceeded with url: {url}")

    ok, info = perform_channel_handshake(
        get_adapter("feishu"), target_url=url,
        secret_digest="ab" * 32, config={"sign_key": FS_SECRET},
        http_post=_raise)
    assert ok is False
    assert path_secret not in info["error"]
    assert "tok-secret" not in info["error"]
    assert FS_SECRET not in info["error"]
    assert len(info["error"]) <= 200


def test_f286_im_secret_must_match_channel_config_sign_key(db):
    """IM 创建同时传不同 secret 与 sign_key → typed 拒收；只传其一时响应
    secret 与实际加签密钥一致。"""
    with pytest.raises(ND.DeliveryError) as ei:
        _create(
            db, channel="feishu",
            target_url="https://open.feishu.cn/open-apis/bot/v2/hook/h",
            channel_config={"sign_key": FS_SECRET},
            secret="whsec_different_secret")
    assert ei.value.code == "CHANNEL_CONFIG_INVALID"

    sub, plaintext = _create(
        db, channel="feishu",
        target_url="https://open.feishu.cn/open-apis/bot/v2/hook/h2",
        channel_config={"sign_key": FS_SECRET})
    assert plaintext == FS_SECRET
    assert sub.channel_config["sign_key"] == FS_SECRET
    assert sub.secret_digest == ND.secret_digest_of(FS_SECRET)

    sub2, plaintext2 = _create(
        db, channel="dingtalk",
        target_url="https://oapi.dingtalk.com/robot/send?access_token=t2",
        secret="whsec_explicit")
    assert plaintext2 == "whsec_explicit"
    assert sub2.channel_config["sign_key"] == "whsec_explicit"


def test_f226_email_digest_honors_outbound_wallclock_and_releases_slot(
        db, monkeypatch):
    """邮件摘要经统一出站执行器：硬墙钟超时映射 Timeout 且归还槽位。"""
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    monkeypatch.setattr(ND, "WALL_CLOCK_TIMEOUT_S", 0.2)
    sub, _ = _email_sub(db)
    note = _note(db, "n-email-timeout")
    started, gate = threading.Event(), threading.Event()

    def _blocking_send(*args, **kwargs):
        started.set()
        gate.wait(timeout=5.0)

    now = datetime(2026, 12, 22, 12, 0, 0)
    with pytest.raises(Exception) as ei:
        ED.deliver_email_digest(
            db, sub, note, smtp_send=_blocking_send, now=now)
    assert "Timeout" in type(ei.value).__name__
    assert started.is_set()

    gate.set()
    sent = []
    status, _text = ED.deliver_email_digest(
        db, sub, note, smtp_send=lambda *a: sent.append(a), now=now)
    assert status == 200
    assert len(sent) == 1


def test_f226_email_window_finds_matches_beyond_first_200(db, monkeypatch):
    """繁忙项目窗口内 >200 条通知：匹配过滤下推 SQL，较晚匹配不漏报。"""
    monkeypatch.setenv("GIS_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("GIS_SMTP_PORT", "25")
    monkeypatch.setenv("GIS_SMTP_FROM", "f@x.io")
    sub, _ = _email_sub(db, event_types=["budget_threshold_exceeded"])
    base = datetime(2026, 12, 22, 1, 0, 0)
    rows = [
        WorkflowNotification(
            id=f"noise-{i}", project_id=PROJ, type="sla_recovered",
            payload_json={"workflow_id": "w1"},
            created_at=base + timedelta(seconds=i))
        for i in range(230)
    ]
    rows += [
        WorkflowNotification(
            id=f"match-{i}", project_id=PROJ,
            type="budget_threshold_exceeded",
            payload_json={"workflow_id": "w1"},
            created_at=base + timedelta(seconds=300 + i))
        for i in range(10)
    ]
    db.add_all(rows)
    db.commit()
    notes = ED.window_events(
        db, sub, now=datetime(2026, 12, 22, 12, 0, 0), limit=20)
    assert [n.id for n in notes] == [f"match-{i}" for i in range(10)]
