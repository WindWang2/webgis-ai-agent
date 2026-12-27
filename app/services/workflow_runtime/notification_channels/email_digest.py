"""邮件摘要渠道（ADR-0361 WP5）——标准库实现，零新增依赖。

语义（与既有逐事件投递状态机的兼容取舍，ADR-0361 如实登记）：

- **触发**：每条命中订阅的投递行照常走既有 attempt 链（无新增调度器
  ——仓内无 beat，weekly/daily 不是定时任务而是**正文窗口**）；
- **正文窗口**：``cadence=daily`` → UTC 当日零点起；``weekly`` → 近
  7×24h。邮件正文 = 窗口内该订阅命中事件（类型/严重程度/工作流过滤
  同 ``_matches``）的汇总表，触发本封邮件的事件标记为头条；
- **格式**：``email.message.EmailMessage``，multipart/alternative——
  纯文本 + 转义后 HTML（``html.escape``）双份；
- **收件人**：``channel_config.recipients`` 逐个形状校验（订阅时 422，
  发送时再验——防库内脏数据外泄）；
- **SMTP**：``smtplib``（标准库）+ ``SMTP.starttls`` 可选；配置自环境
  变量（``GIS_SMTP_*``），未配置时订阅面返回 ``CHANNEL_NOT_CONFIGURED``、
  发送面返回永久失败 ``channel_not_configured``。

测试纪律：出站用例注入 ``smtp_send``（进程内 SMTP 桩收信断言），
生产默认真 smtplib——绝不访问外网。
"""
from __future__ import annotations

import html as html_mod
import logging
import os
import re
import smtplib
from datetime import datetime, timedelta, timezone as dt_timezone
from email.message import EmailMessage
from typing import Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.workflow_notification_outbound import (
    WorkflowNotificationSubscription,
)
from app.models.workflow_notifications import WorkflowNotification
from app.services.workflow_runtime.notification_channels.base import (
    ChannelVerdict,
    classify_transport_exception,
    verdict_ok,
    verdict_permanent,
)

# notification_delivery 延迟导入（函数内）——避免循环 import
# （notification_delivery 的发送面反向引用本模块）。

logger = logging.getLogger(__name__)

CHANNEL_EMAIL = "email_digest"
# 原因码真值在模型词表（单一事实源，避免漂移）。
from app.models.workflow_notification_outbound import (  # noqa: E402
    REASON_CHANNEL_NOT_CONFIGURED as REASON_NOT_CONFIGURED,
)

#: 收件人形状（订阅面/发送面同一校验——防脏数据出站）。
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
MAX_RECIPIENTS = 10
SMTP_TIMEOUT_S = 10.0

#: 摘要节奏词表（正文窗口定义——非定时任务，ADR-0361 取舍）。
CADENCE_DAILY = "daily"
CADENCE_WEEKLY = "weekly"
CADENCES = (CADENCE_DAILY, CADENCE_WEEKLY)

#: 发送面结果哨兵（SMTP 未配置/被拒）。
SMTP_NOT_CONFIGURED_STATUS = 0


# ── SMTP 配置面（环境变量；conftest baseline 钉空串）──────────────────


def smtp_config() -> Dict[str, object]:
    """读 ``GIS_SMTP_*`` 环境变量（惰性——测试 monkeypatch 友好）。

    配置齐备判定：host 非空 ∧ port>0 ∧ from 非空。"""
    host = (os.environ.get("GIS_SMTP_HOST") or "").strip()
    try:
        port = int((os.environ.get("GIS_SMTP_PORT") or "0").strip() or "0")
    except ValueError:
        port = 0
    sender = (os.environ.get("GIS_SMTP_FROM") or "").strip()
    return {
        "host": host,
        "port": port,
        "from": sender,
        "user": (os.environ.get("GIS_SMTP_USER") or "").strip(),
        "password": os.environ.get("GIS_SMTP_PASSWORD") or "",
        "tls": (os.environ.get("GIS_SMTP_TLS") or "").strip() in ("1", "true"),
        "configured": bool(host) and port > 0 and bool(sender),
    }


def validate_recipients(recipients: object) -> List[str]:
    """收件人逐个校验（订阅面 → CHANNEL_INVALID 族；发送面同形校验）。"""
    from app.services.workflow_runtime.notification_delivery import DeliveryError

    if not isinstance(recipients, list) or not recipients:
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID", "email_digest 渠道需要 channel_config.recipients（非空列表）")
    if len(recipients) > MAX_RECIPIENTS:
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID",
            f"recipients 上限 {MAX_RECIPIENTS} 个")
    out: List[str] = []
    for r in recipients:
        addr = str(r).strip()
        if not _EMAIL_RE.match(addr):
            raise DeliveryError(
                "CHANNEL_CONFIG_INVALID", f"收件人形状非法：{addr[:64]}")
        out.append(addr)
    return out


def validate_email_config(config: Optional[dict]) -> dict:
    """订阅面渠道配置校验（词表 + 必填 + 收件人 + 节奏）。"""
    from app.services.workflow_runtime.notification_delivery import DeliveryError

    config = dict(config or {})
    unknown = sorted(set(config) - {"recipients", "cadence", "subject_prefix"})
    if unknown:
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID", f"channel_config 词表外键：{', '.join(unknown)}")
    recipients = validate_recipients(config.get("recipients"))
    cadence = config.get("cadence")
    if cadence not in CADENCES:
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID",
            "cadence 词表外（合法：daily, weekly）")
    prefix = config.get("subject_prefix")
    if prefix is not None and (not isinstance(prefix, str) or len(prefix) > 80):
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID", "subject_prefix 需为 ≤80 字符字符串")
    if isinstance(prefix, str) and ("\r" in prefix or "\n" in prefix):
        # P2-4 清偿（独立 review）：header 注入面在源头堵死——含换行的
        # 前缀进 Subject 会令每事件投递永久失败（email 库拒 CR/LF）。
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID", "subject_prefix 不得含换行符")
    return {
        "recipients": recipients,
        "cadence": cadence,
        "subject_prefix": str(prefix or ""),
    }


# ── 窗口聚合 ─────────────────────────────────────────────────────────


def window_start(cadence: str, now: datetime) -> datetime:
    """正文窗口起点：daily=UTC 当日零点；weekly=近 7×24h。"""
    if cadence == CADENCE_DAILY:
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    return now - timedelta(days=7)


def _subscription_matches(sub: WorkflowNotificationSubscription, note: WorkflowNotification) -> bool:
    from app.services.workflow_runtime.notification_delivery import (
        severity_for_type)

    types = sub.event_types or []
    if types and note.type not in types:
        return False
    sevs = sub.severities or []
    if sevs and severity_for_type(note.type) not in sevs:
        return False
    if sub.workflow_id:
        payload = note.payload_json or {}
        if payload.get("workflow_id") != sub.workflow_id:
            return False
    return True


def window_events(
    db: Session,
    sub: WorkflowNotificationSubscription,
    *,
    now: datetime,
    limit: int = 20,
) -> List[WorkflowNotification]:
    """窗口内该订阅命中的事件（created_at 正序，截 ``limit`` 条防超长正文）。

    R5 F226(c)：过滤条件先下推 SQL（类型 / 严重程度映射的类型集），
    不再先 ``limit(200)`` 再过滤——繁忙项目里较晚匹配的告警不会漏报；
    仅剩 payload 内的 ``workflow_id`` 需在 Python 判定时，按时间倒序
    分页扫描完整窗口直到凑满 ``limit`` 条。"""
    size = int(limit)
    if size <= 0:
        return []
    start = window_start(
        str((sub.channel_config or {}).get("cadence", CADENCE_DAILY)), now)
    filters = [
        WorkflowNotification.project_id == sub.project_id,
        WorkflowNotification.created_at >= start,
    ]
    types = list(sub.event_types or [])
    sevs = set(sub.severities or [])
    if types or sevs:
        if sevs:
            from app.services.workflow_runtime.notification_delivery import (
                severity_for_type)
            from app.models.workflow_notifications import NOTIFICATION_TYPES

            sev_types = {
                t for t in NOTIFICATION_TYPES if severity_for_type(t) in sevs
            }
            if types:
                types = [t for t in types if t in sev_types]
            else:
                types = sorted(sev_types)
        if not types:
            return []
        filters.append(WorkflowNotification.type.in_(types))

    base_query = db.query(WorkflowNotification).filter(*filters)
    if not sub.workflow_id:
        rows = list(
            base_query.order_by(
                WorkflowNotification.created_at.desc(),
                WorkflowNotification.id.desc(),
            ).limit(size).all()
        )
        rows.reverse()
        return rows

    # workflow_id 在 JSON payload 内：倒序流式扫描完整窗口，直到凑满 limit。
    matched_desc: List[WorkflowNotification] = []
    for row in base_query.order_by(
        WorkflowNotification.created_at.desc(),
        WorkflowNotification.id.desc(),
    ).yield_per(200):
        if _subscription_matches(sub, row):
            matched_desc.append(row)
            if len(matched_desc) >= size:
                break
    matched_desc.reverse()
    return matched_desc


def _fmt_ts(value: Optional[datetime]) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "-"


# ── 正文渲染（纯文本 + 转义 HTML）────────────────────────────────────


def render_digest(
    *,
    sub: WorkflowNotificationSubscription,
    notes: List[WorkflowNotification],
    trigger_note_id: str,
    now: datetime,
) -> Tuple[str, str]:
    """返回 (纯文本正文, 转义后 HTML 正文)。"""
    from app.services.workflow_runtime.notification_delivery import (
        severity_for_type)

    cadence = str((sub.channel_config or {}).get("cadence", CADENCE_DAILY))
    prefix = str((sub.channel_config or {}).get("subject_prefix", "") or "")
    lines: List[str] = [
        f"WebGIS 工作流通知摘要（{cadence}）",
        f"窗口起点: {_fmt_ts(window_start(cadence, now))}  事件数: {len(notes)}",
        "",
    ]
    html_rows: List[str] = []
    for note in notes:
        trigger = note.id == trigger_note_id
        head = ("[触发] " if trigger else "") + f"{note.type} ({severity_for_type(note.type)})"
        lines.append(f"- {head}  {_fmt_ts(note.created_at)}")
        payload = note.payload_json or {}
        for key in sorted(payload.keys())[:4]:
            lines.append(f"    {key}: {str(payload[key])[:120]}")
        payload = note.payload_json or {}
        payload_brief = "; ".join(
            f"{k}={str(payload[k])[:80]}" for k in sorted(payload.keys())[:3])
        cells = "".join(
            f"<td>{html_mod.escape(str(v)[:120])}</td>"
            for v in (head, _fmt_ts(note.created_at), payload_brief))
        html_rows.append(f"<tr>{cells}</tr>")
    lines.append("")
    lines.append("—— WebGIS workflow notification digest")

    html_doc = (
        "<html><body>"
        f"<h3>WebGIS 工作流通知摘要（{html_mod.escape(cadence)}）</h3>"
        f"<p>窗口起点: {html_mod.escape(_fmt_ts(window_start(cadence, now)))} "
        f"事件数: {len(notes)}</p>"
        "<table border='1' cellpadding='4'><tr><th>事件</th><th>时间</th>"
        "<th>载荷</th></tr>"
        + "".join(html_rows) + "</table>"
        "<p>—— WebGIS workflow notification digest</p>"
        "</body></html>"
    )
    subject_prefix = f"{prefix} " if prefix else ""
    # 纯文本正文首行回填主题前缀语义（render 只产正文，主题由 build 组装）。
    if subject_prefix:
        lines[0] = f"{subject_prefix}{lines[0]}"
    return "\n".join(lines), html_doc


def build_digest_message(
    *,
    sub: WorkflowNotificationSubscription,
    notes: List[WorkflowNotification],
    trigger_note_id: str,
    now: datetime,
    sender: str,
    recipients: List[str],
) -> Tuple[str, bytes]:
    """组装 EmailMessage，返回 (Subject, RFC822 字节)。"""
    cadence = str((sub.channel_config or {}).get("cadence", CADENCE_DAILY))
    prefix = str((sub.channel_config or {}).get("subject_prefix", "") or "")
    plain, html_doc = render_digest(
        sub=sub, notes=notes, trigger_note_id=trigger_note_id, now=now)
    subject = f"{prefix}WebGIS 工作流通知摘要（{cadence}）× {len(notes)}"
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(plain)
    msg.add_alternative(html_doc, subtype="html")
    return subject, msg.as_bytes()


# ── 发送面（默认真 smtplib；测试注入 smtp_send）──────────────────────


def default_smtp_send(
    sender: str,
    recipients: List[str],
    message_bytes: bytes,
    *,
    cfg: Optional[dict] = None,
) -> None:
    """生产发送（标准库 smtplib；starttls 可选；login 可选）。"""
    cfg = cfg or smtp_config()
    with smtplib.SMTP(
            str(cfg["host"]), int(cfg["port"]), timeout=SMTP_TIMEOUT_S) as srv:
        if cfg.get("tls"):
            srv.starttls()
        if cfg.get("user"):
            srv.login(str(cfg["user"]), str(cfg["password"]))
        srv.sendmail(sender, recipients, message_bytes)


def deliver_email_digest(
    db: Session,
    sub: WorkflowNotificationSubscription,
    note: WorkflowNotification,
    *,
    smtp_send: Optional[Callable[..., None]] = None,
    now: Optional[datetime] = None,
) -> Tuple[int, str]:
    """邮件摘要单次发送（deliver_one 的 email 分支）：

    返回 (status, text)——status 语义与 HTTP 对齐：200=成功，
    0=SMTP 未配置（永久失败 channel_not_configured）。异常上抛由
    调用方既有分类（timeout/connection）。"""
    cfg = smtp_config()
    if not cfg.get("configured"):
        return SMTP_NOT_CONFIGURED_STATUS, "SMTP not configured (GIS_SMTP_*)"
    config = dict(sub.channel_config or {})
    recipients = validate_recipients(config.get("recipients"))  # 脏数据防线
    now_dt = now or datetime.now(dt_timezone.utc).replace(tzinfo=None)
    notes = window_events(db, sub, now=now_dt)
    if not any(n.id == note.id for n in notes):
        notes.append(note)  # 触发事件兜底入正文（防时钟边界漏列）
    sender = str(cfg["from"])
    _subject, message_bytes = build_digest_message(
        sub=sub, notes=notes, trigger_note_id=note.id, now=now_dt,
        sender=sender, recipients=recipients)
    send = smtp_send or default_smtp_send
    # R5 F226(b)：SMTP 发送纳入统一出站执行器（与 HTTP 同一硬墙钟与
    # 32 槽并发预算），不再以同步 smtplib 绕过。
    from app.services.workflow_runtime.notification_delivery import (
        WALL_CLOCK_TIMEOUT_S,
        _run_http_with_deadline,
    )

    def _send_once() -> Tuple[int, str]:
        send(sender, recipients, message_bytes)
        return 200, f"digest sent to {len(recipients)} recipient(s)"

    budget = min(WALL_CLOCK_TIMEOUT_S, 2 * SMTP_TIMEOUT_S)
    status, text = _run_http_with_deadline(_send_once, budget, lambda: None)
    logger.info(
        "[wf-notif-email] digest sent subscription=%s events=%d recipients=%d",
        sub.id, len(notes), len(recipients))
    return status, text


class EmailDigestAdapter:
    """邮件渠道适配面（不经 HTTP——deliver_one 显式分支；classify 对齐
    ChannelVerdict 语义供状态机复用）。"""

    channel = CHANNEL_EMAIL
    handshake_mode = "none"

    @staticmethod
    def classify(status: int, text: str) -> ChannelVerdict:
        if 200 <= status < 300:
            return verdict_ok()
        if status == SMTP_NOT_CONFIGURED_STATUS:
            return verdict_permanent(
                "smtp_not_configured", reason_code=REASON_NOT_CONFIGURED)
        return classify_transport_exception(Exception(text or "smtp error"))

    @staticmethod
    def config_keys() -> Tuple[str, ...]:
        return ("recipients", "cadence", "subject_prefix")

    @staticmethod
    def validate_config(config: Optional[dict]) -> dict:
        return validate_email_config(config)


__all__ = [
    "CADENCES", "CADENCE_DAILY", "CADENCE_WEEKLY", "EmailDigestAdapter",
    "MAX_RECIPIENTS", "REASON_NOT_CONFIGURED", "SMTP_NOT_CONFIGURED_STATUS",
    "build_digest_message", "default_smtp_send", "deliver_email_digest",
    "render_digest", "smtp_config", "validate_email_config",
    "validate_recipients", "window_events", "window_start",
]
