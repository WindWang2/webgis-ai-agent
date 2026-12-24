"""工作流通知出站渠道（ADR-0356 WP1/WP3）。

``workflow_notification_subscriptions`` 一行 = 一条**项目级**订阅规则：
按工作流（可空=项目全部）、事件类型集、严重程度集、投递渠道（webhook）
组合匹配；``secret_digest`` 只存 SHA-256 摘要（明文仅在创建时返回一次
——入站 hook 同款纪律，0115）；``handshake_state`` 三态（pending/
verified/failed）——带挑战握手通过才可生效投递。

``workflow_notification_deliveries`` 一行 = 一次投递（订阅×事件）：
``(subscription_id, notification_id)`` 唯一 = **幂等锚**（同一事件对同一
订阅只投递一次）；状态机 pending→delivering→success/retrying→failed；
指数退避由 celery countdown 链驱动（``next_attempt_at`` 为审计真值）。

纪律（workflow_governance.py 同款）：Boolean 列 ``default=True/False``
字面量 + ``server_default=sa.true()/sa.false()``（迁移 0118 教训——禁整数
字面量）；词表 String+CheckConstraint 兜底。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Index, Integer, String
from sqlalchemy import CheckConstraint, ForeignKey

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


#: 渠道词表（ADR-0361：email_digest 落地 + 钉钉/飞书/企业微信 IM 渠道；
#: 渠道语义见 notification_channels/ 适配层）。
CHANNEL_WEBHOOK = "webhook"
CHANNEL_EMAIL_DIGEST = "email_digest"
CHANNEL_DINGTALK = "dingtalk"
CHANNEL_FEISHU = "feishu"
CHANNEL_WECOM = "wecom"
SUBSCRIPTION_CHANNELS = (
    CHANNEL_WEBHOOK, CHANNEL_EMAIL_DIGEST, CHANNEL_DINGTALK,
    CHANNEL_FEISHU, CHANNEL_WECOM,
)

#: 握手状态词表。
HANDSHAKE_PENDING = "pending"
HANDSHAKE_VERIFIED = "verified"
HANDSHAKE_FAILED = "failed"
HANDSHAKE_STATES = (HANDSHAKE_PENDING, HANDSHAKE_VERIFIED, HANDSHAKE_FAILED)

#: 投递状态词表。
DELIVERY_PENDING = "pending"
DELIVERY_DELIVERING = "delivering"
DELIVERY_SUCCESS = "success"
DELIVERY_RETRYING = "retrying"
DELIVERY_FAILED = "failed"
#: 被手动重投取代的终态（append-only 账本：旧链行不可改写历史，
#: 取代即终态——认领门天然排除，旧链迟到任务 skipped）。
DELIVERY_SUPERSEDED = "superseded"
DELIVERY_STATUSES = (
    DELIVERY_PENDING, DELIVERY_DELIVERING, DELIVERY_SUCCESS,
    DELIVERY_RETRYING, DELIVERY_FAILED, DELIVERY_SUPERSEDED,
)

#: 严重程度词表（静态 per-type 推导，见 notification_delivery.SEVERITY_BY_TYPE
#: —— 通知表本无 severity 列，出站面不改动其语义）。
SEVERITY_INFO = "info"
SEVERITY_WARNING = "warning"
SEVERITY_CRITICAL = "critical"
SEVERITIES = (SEVERITY_INFO, SEVERITY_WARNING, SEVERITY_CRITICAL)

#: 投递原因码词表（last_reason_code）。
REASON_OK = "ok"
REASON_HTTP_ERROR = "http_error"
REASON_TIMEOUT = "timeout"
REASON_CONNECTION_ERROR = "connection_error"
REASON_URL_REJECTED = "url_rejected"
REASON_RESPONSE_INVALID = "response_invalid"
REASON_ROW_MISSING = "row_missing"
REASON_DISABLED = "disabled"
#: webhook 端点以 3xx 应答（R4 F168）：出站 POST 不跟随重定向——307/308
#: 会把带签名的请求原样重放到 Location 目标（可能是内网），且应答正文经
#: ``last_error`` 回显。单独成码，不并入 http_error（排障语义不同）。
REASON_REDIRECT_BLOCKED = "redirect_blocked"
#: 被手动重投新链取代（ledger 清晰性——superseded 不是投递失败）。
REASON_SUPERSEDED = "superseded"
#: 在途租约过期（ADR-0359 WP1：worker 崩溃断链，发送结果不可考——
#: 清扫器判「结果未知」转移 retrying 由既有链再投；不改写既有结果字段）。
REASON_LEASE_EXPIRED = "lease_expired"
#: 渠道判永久失败（ADR-0361：平台返回码判定不可重试——如钉钉 310000、
#: 企业微信 93000；平台原始码落 last_error）。
REASON_CHANNEL_PERMANENT = "channel_permanent"
#: 邮件渠道 SMTP 未配置（ADR-0361 WP5：发送面判永久失败——订阅面
#: typed 错误 CHANNEL_NOT_CONFIGURED）。
REASON_CHANNEL_NOT_CONFIGURED = "channel_not_configured"


class WorkflowNotificationSubscription(Base):
    """项目级通知订阅规则（ADR-0356 WP1）。"""

    __tablename__ = "workflow_notification_subscriptions"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    project_id = Column(String(255), nullable=False)
    #: 可选工作流过滤（NULL=项目全部工作流）。
    workflow_id = Column(String(255), nullable=True)
    #: 事件类型过滤集（JSON 数组；空数组=全部类型）。
    event_types = Column(JSON, nullable=True)
    #: 严重程度过滤集（JSON 数组；空数组=全部级别）。
    severities = Column(JSON, nullable=True)
    #: 渠道词表（ADR-0361：五渠道；语义见 notification_channels 适配层）。
    channel = Column(String(16), nullable=False, default=CHANNEL_WEBHOOK)
    #: 渠道私有配置（可空 JSON）：email_digest 的 recipients/cadence/
    #: subject_prefix；IM 渠道的 sign_key（平台加签密钥——发送侧必须持
    #: 明文，视图一律掩码）。webhook 渠道恒 NULL——既有行零变化。
    channel_config = Column(JSON, nullable=True)
    target_url = Column(String(2048), nullable=False, default="")
    #: 签名密钥 SHA-256 摘要（明文创建时返回一次；摘要即 HMAC 钥——
    #: 入站 hook 同款「digest as key」模型，webhooks.py 镜像）。
    secret_digest = Column(String(64), nullable=False, default="")
    enabled = Column(Boolean, nullable=False, default=True)
    handshake_state = Column(String(16), nullable=False, default=HANDSHAKE_PENDING)
    handshake_attempted_at = Column(DateTime, nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("idx_wfnotifsub_project", "project_id", "enabled"),
        CheckConstraint(
            "channel IN ('webhook', 'email_digest', 'dingtalk', 'feishu', 'wecom')",
            name="ck_wfnotifsub_channel",
        ),
        CheckConstraint(
            "handshake_state IN ('pending', 'verified', 'failed')",
            name="ck_wfnotifsub_handshake_state",
        ),
    )


class WorkflowNotificationDelivery(Base):
    """通知投递记录（ADR-0356 WP3）：幂等锚 + 退避状态机。"""

    __tablename__ = "workflow_notification_deliveries"

    id = Column(String(255), primary_key=True, default=_uuid_hex)
    subscription_id = Column(
        String(255),
        ForeignKey("workflow_notification_subscriptions.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: 引用式事件指针（通知表 append-only，松散引用不置 FK——与
    #: payload_json 引用哲学一致）。
    notification_id = Column(String(255), nullable=False)
    #: 反规范化项目域（订阅删除后投递账仍可按项目列账）。
    project_id = Column(String(255), nullable=False)
    #: 链序（append-only 账本）：fanout 恒 0——(sub,notification,0) 唯一即
    #: 幂等锚；手动重投加行 chain_seq 递增，前行历史原样保留。
    chain_seq = Column(Integer, nullable=False, default=0)
    attempt_count = Column(Integer, nullable=False, default=0)
    #: 入队失败自愈已用预算（ADR-0359 WP3：先扣预算再入队——入队再失败
    #: 也计入，上限见 notification_delivery.SELF_HEAL_MAX_PER_ROW）。
    self_heal_count = Column(Integer, nullable=False, default=0, server_default="0")
    status = Column(String(16), nullable=False, default=DELIVERY_PENDING)
    last_reason_code = Column(String(32), nullable=True)
    last_http_status = Column(Integer, nullable=True)
    last_error = Column(String(500), nullable=True)
    #: 下一次尝试的审计真值（celery countdown 链驱动执行）。
    next_attempt_at = Column(DateTime, nullable=True)
    delivered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index(
            "uq_wfnotifdel_sub_notification",
            "subscription_id", "notification_id", "chain_seq", unique=True,
        ),
        Index("idx_wfnotifdel_status_next", "status", "next_attempt_at"),
        Index("idx_wfnotifdel_project", "project_id", "created_at"),
        CheckConstraint(
            "status IN ('pending', 'delivering', 'success', 'retrying', 'failed', 'superseded')",
            name="ck_wfnotifdel_status",
        ),
    )
