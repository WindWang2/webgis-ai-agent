"""通知订阅路由（ADR-0356，additive）。

``/api/v1/projects/{project_id}/notification-subscriptions`` — 项目级
订阅规则 CRUD + 启停 + 密钥轮换（明文仅此一次回吐）；
``…/{subscription_id}/deliveries`` — 投递历史（倒序最近若干条）；
``/api/v1/projects/{project_id}/notification-deliveries/{id}/redeliver`` —
手动重投（写面守卫）。

守卫（与姊妹路由同一纪律，不泄漏存在性）：
- 强制认证（``get_current_user``）；
- 读面/写面守卫在服务层（``_read_guard``/``_write_guard`` 转发
  ``ProjectService`` 权威解析）→ 非归属一律 404；
- typed ``DeliveryError``：NOT_FOUND 族→404，其余（词表/上限/URL/形状）→422。

安全纪律：视图投影绝不泄 ``secret_digest``；明文密钥仅在创建/轮换的
响应体出现一次（接收方据此配置签名校验）。``target_url`` 一律脱敏后
出视图（R4 F167：userinfo 与凭证类 query 值对项目读权限成员不可见——
库中原值不动，投递仍用完整地址）；``last_error`` 读取时再脱敏一次
（覆盖修复前已落库的存量行）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.models.workflow_notification_outbound import (
    CHANNEL_DINGTALK,
    CHANNEL_EMAIL_DIGEST,
    CHANNEL_FEISHU,
    WorkflowNotificationDelivery,
    WorkflowNotificationSubscription,
)
from app.services.workflow_runtime import notification_delivery as ND

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Notification Subscriptions"],
)


# ── 视图投影（绝不泄 digest）─────────────────────────────────────────

class NotificationSubscriptionView(BaseModel):
    id: str
    project_id: str
    workflow_id: Optional[str] = None
    channel: str
    #: 渠道配置**掩码投影**（ADR-0361 WP7：sign_key 等密钥只回显掩码，
    #: 任何接口不回显明文；email 收件人非密钥，原样回显供编辑）。
    channel_config_masked: Optional[Dict[str, object]] = None
    #: 脱敏后的目标地址（userinfo 剥离、凭证类 query 值打码）。
    target_url: str
    event_types: List[str] = Field(default_factory=list)
    severities: List[str] = Field(default_factory=list)
    enabled: bool
    handshake_state: str
    handshake_attempted_at: str = ""
    created_at: str = ""
    updated_at: str = ""
    #: 本次请求若执行了握手且未通过：typed 原因码与已脱敏的说明
    #: （R4 F168：端点以重定向应答握手 → ``redirect_blocked``，不再是
    #: 含糊的 failed）。仅创建 / 更新响应携带；清单与单条读取恒为空。
    handshake_reason: Optional[str] = None
    handshake_error: str = ""


class NotificationSubscriptionCreateResponse(BaseModel):
    success: bool = True
    subscription: NotificationSubscriptionView
    secret: str  # 明文仅此一次——此后永不可得（digest 落库）


class NotificationSubscriptionMutationResponse(BaseModel):
    success: bool = True
    subscription: NotificationSubscriptionView
    secret: Optional[str] = None  # 仅 rotate_secret 时回吐


class NotificationSubscriptionListResponse(BaseModel):
    success: bool = True
    project_id: str
    items: List[NotificationSubscriptionView] = Field(default_factory=list)


class NotificationSubscriptionDeleteResponse(BaseModel):
    success: bool = True
    deleted_id: str


class NotificationDeliveryView(BaseModel):
    id: str
    subscription_id: str
    notification_id: str
    chain_seq: int = 0
    status: str
    attempt_count: int = 0
    last_reason_code: Optional[str] = None
    last_http_status: Optional[int] = None
    last_error: Optional[str] = None
    delivered_at: str = ""
    next_attempt_at: str = ""
    created_at: str = ""


class NotificationDeliveryListResponse(BaseModel):
    success: bool = True
    items: List[NotificationDeliveryView] = Field(default_factory=list)


class NotificationRedeliverResponse(BaseModel):
    success: bool = True
    delivery: NotificationDeliveryView


class DeliveryHealthView(BaseModel):
    """单订阅投递健康（WP4，ADR-0359 只读投影；无 digest）。"""
    subscription_id: str
    target_url: str
    channel: str = ""
    enabled: bool
    handshake_state: str
    window: int = 0
    success_count: int = 0
    success_rate: Optional[float] = None
    last_failure_reason: Optional[str] = None
    stuck_delivering: int = 0
    next_retry_at: Optional[str] = None


class DeliveryHealthListResponse(BaseModel):
    success: bool = True
    project_id: str
    window: int = 20
    items: List[DeliveryHealthView] = Field(default_factory=list)


class NotificationSubscriptionCreateRequest(BaseModel):
    channel: str = "webhook"
    #: 渠道私有配置（email：recipients/cadence/subject_prefix；
    #: IM：sign_key）。掩码纪律见视图投影。
    channel_config: Optional[Dict[str, object]] = None
    #: 平台加签密钥（IM 渠道可选——机器人「加签」密钥；webhook 渠道
    #: 自签密钥；不传则生成）。明文仅此一次回吐。
    secret: Optional[str] = None
    target_url: str = ""
    workflow_id: Optional[str] = None
    # 过滤列表长度上限（R4 F177）= 词表大小：合法的不同取值不会更多，超过
    # 即重复或词表外项。此前无上限——重复项可让约 87MB 的请求体通过全局限额
    # 并落库，每次 fanout 全量加载。服务层对不经路由的调用方同值复核。
    event_types: List[str] = Field(
        default_factory=list, max_length=ND.MAX_EVENT_TYPES)
    severities: List[str] = Field(
        default_factory=list, max_length=ND.MAX_SEVERITIES)


class NotificationSubscriptionUpdateRequest(BaseModel):
    target_url: Optional[str] = None
    workflow_id: Optional[str] = None
    event_types: Optional[List[str]] = Field(
        default=None, max_length=ND.MAX_EVENT_TYPES)
    severities: Optional[List[str]] = Field(
        default=None, max_length=ND.MAX_SEVERITIES)
    channel_config: Optional[Dict[str, object]] = None
    enabled: Optional[bool] = None
    rotate_secret: bool = False


def _fmt_ts(value: datetime | None) -> str:
    if value is None:
        return ""
    try:
        return value.isoformat()
    except AttributeError:
        return str(value)


def _mask_channel_config(
    channel: str, config: Optional[dict],
) -> Optional[Dict[str, object]]:
    """渠道配置掩码投影（ADR-0361 WP7）：密钥/口令只回显掩码——IM 的
    sign_key 首尾示形、中段 ****；email 收件人非密钥原样回显。"""
    if not config:
        return None
    if channel == CHANNEL_EMAIL_DIGEST:
        return {
            "recipients": list(config.get("recipients") or []),
            "cadence": config.get("cadence"),
            "subject_prefix": config.get("subject_prefix") or "",
        }
    if channel in (CHANNEL_DINGTALK, CHANNEL_FEISHU):
        key = str(config.get("sign_key") or "")
        masked = f"{key[:3]}****{key[-4:]}" if len(key) > 8 else "****"
        return {"sign_key_masked": masked}
    return None


def _subscription_view(
    row: WorkflowNotificationSubscription,
    handshake: Optional[ND.HandshakeInfo] = None,
) -> NotificationSubscriptionView:
    """投影纪律：digest/created_by 不出视图；target_url 脱敏；channel_config 密钥只掩码。

    ``handshake`` 为本次请求执行的握手结果（创建 / 更新响应才传）。"""
    return NotificationSubscriptionView(
        id=row.id,
        project_id=row.project_id,
        workflow_id=row.workflow_id,
        channel=row.channel,
        channel_config_masked=_mask_channel_config(row.channel, row.channel_config),
        target_url=ND.redact_target_url(row.target_url, row.channel),
        event_types=list(row.event_types or []),
        severities=list(row.severities or []),
        enabled=bool(row.enabled),
        handshake_state=row.handshake_state or "",
        handshake_attempted_at=_fmt_ts(row.handshake_attempted_at),
        created_at=_fmt_ts(row.created_at),
        updated_at=_fmt_ts(row.updated_at),
        handshake_reason=(handshake or {}).get("reason"),
        handshake_error=(handshake or {}).get("error", ""),
    )


def _delivery_view(row: WorkflowNotificationDelivery) -> NotificationDeliveryView:
    return NotificationDeliveryView(
        id=row.id,
        subscription_id=row.subscription_id,
        notification_id=row.notification_id,
        chain_seq=int(getattr(row, "chain_seq", 0) or 0),
        status=row.status,
        attempt_count=int(row.attempt_count or 0),
        last_reason_code=row.last_reason_code,
        last_http_status=row.last_http_status,
        # 写入侧已脱敏；读取再过一遍覆盖修复前落库的存量行（幂等）。
        last_error=ND.sanitize_error_text(row.last_error) or None,
        delivered_at=_fmt_ts(row.delivered_at),
        next_attempt_at=_fmt_ts(row.next_attempt_at),
        created_at=_fmt_ts(row.created_at),
    )


def _raise_delivery_error(exc: Exception) -> None:
    if isinstance(exc, ND.DeliveryError):
        status = 404 if exc.code in (
            "PROJECT_NOT_WRITABLE", "SUBSCRIPTION_NOT_FOUND",
            "DELIVERY_NOT_FOUND") else 422
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "reason": exc.detail})
    raise exc


def _ids(user: Dict[str, object]) -> tuple[Optional[str], Optional[int]]:
    user_id, org_id = actor_ids(user)
    return user_id, org_id if isinstance(org_id, int) else None


@router.post(
    "/notification-subscriptions",
    response_model=NotificationSubscriptionCreateResponse, status_code=201)
def create_notification_subscription(
    project_id: str,
    req: NotificationSubscriptionCreateRequest,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationSubscriptionCreateResponse:
    """创建订阅（上限+词表+URL 出站校验+握手门控；明文密钥回吐一次）。

    握手未通过时 ``handshake_reason`` 给 typed 原因码（如端点以重定向
    应答 → ``redirect_blocked``），订阅落账但保持禁用。"""
    user_id, org_id = _ids(user)
    handshake: Dict[str, ND.HandshakeInfo] = {}
    try:
        row, plaintext = ND.create_subscription(
            db, project_id=project_id, user_id=user_id, org_id=org_id,
            channel=req.channel, target_url=req.target_url,
            workflow_id=req.workflow_id, event_types=req.event_types,
            severities=req.severities, channel_config=req.channel_config,
            secret=req.secret, handshake_result=handshake)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationSubscriptionCreateResponse(
        subscription=_subscription_view(row, handshake.get("handshake")),
        secret=plaintext)


@router.get("/notification-subscriptions", response_model=NotificationSubscriptionListResponse)
def list_notification_subscriptions(
    project_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationSubscriptionListResponse:
    """项目订阅清单（created_at 正序）。"""
    user_id, org_id = _ids(user)
    try:
        rows = ND.list_subscriptions(
            db, project_id=project_id, user_id=user_id, org_id=org_id)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationSubscriptionListResponse(
        project_id=project_id,
        items=[_subscription_view(r) for r in rows])


@router.get(
    "/notification-subscriptions/{subscription_id}",
    response_model=NotificationSubscriptionMutationResponse)
def get_notification_subscription(
    project_id: str,
    subscription_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationSubscriptionMutationResponse:
    """单条读取（跨项目一律 404 不泄露存在性）。"""
    user_id, org_id = _ids(user)
    try:
        row = ND.get_subscription(
            db, project_id=project_id, subscription_id=subscription_id,
            user_id=user_id, org_id=org_id)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationSubscriptionMutationResponse(
        subscription=_subscription_view(row))


@router.put(
    "/notification-subscriptions/{subscription_id}",
    response_model=NotificationSubscriptionMutationResponse)
def update_notification_subscription(
    project_id: str,
    subscription_id: str,
    req: NotificationSubscriptionUpdateRequest,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationSubscriptionMutationResponse:
    """部分更新（url/密钥变更→强制重握手；握手未过不启用）。

    与创建同口径：本次握手未通过时以 ``handshake_reason`` 披露 typed 原因。"""
    user_id, org_id = _ids(user)
    handshake: Dict[str, ND.HandshakeInfo] = {}
    try:
        row, rotated = ND.update_subscription(
            db, project_id=project_id, subscription_id=subscription_id,
            user_id=user_id, org_id=org_id,
            target_url=req.target_url, workflow_id=req.workflow_id,
            event_types=req.event_types, severities=req.severities,
            channel_config=req.channel_config,
            enabled=req.enabled, rotate_secret=req.rotate_secret,
            handshake_result=handshake)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationSubscriptionMutationResponse(
        subscription=_subscription_view(row, handshake.get("handshake")),
        secret=rotated)


@router.delete(
    "/notification-subscriptions/{subscription_id}",
    response_model=NotificationSubscriptionDeleteResponse)
def delete_notification_subscription(
    project_id: str,
    subscription_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationSubscriptionDeleteResponse:
    """删除订阅（投递行随灭——配置面同生命周期）。"""
    user_id, org_id = _ids(user)
    try:
        ND.delete_subscription(
            db, project_id=project_id, subscription_id=subscription_id,
            user_id=user_id, org_id=org_id)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationSubscriptionDeleteResponse(deleted_id=subscription_id)


@router.get(
    "/notification-subscriptions/{subscription_id}/deliveries",
    response_model=NotificationDeliveryListResponse)
def list_subscription_deliveries(
    project_id: str,
    subscription_id: str,
    limit: int = 20,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationDeliveryListResponse:
    """投递历史（倒序最近若干条；归属校验经订阅）。"""
    user_id, org_id = _ids(user)
    try:
        rows = ND.list_deliveries(
            db, project_id=project_id, subscription_id=subscription_id,
            user_id=user_id, org_id=org_id, limit=limit)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationDeliveryListResponse(
        items=[_delivery_view(r) for r in rows])


@router.post(
    "/notification-deliveries/{delivery_id}/redeliver",
    response_model=NotificationRedeliverResponse)
def redeliver_notification_delivery(
    project_id: str,
    delivery_id: str,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> NotificationRedeliverResponse:
    """手动重投（写面守卫，append-only）：新链行落账（chain_seq+1）、commit 后入队、前行历史保留。"""
    user_id, org_id = _ids(user)
    try:
        row = ND.redeliver_delivery(
            db, project_id=project_id, delivery_id=delivery_id,
            user_id=user_id, org_id=org_id)
    except Exception as exc:
        _raise_delivery_error(exc)
    return NotificationRedeliverResponse(delivery=_delivery_view(row))


@router.get(
    "/notification-deliveries/health",
    response_model=DeliveryHealthListResponse)
def notification_delivery_health(
    project_id: str,
    window: int = 20,
    db: Session = Depends(get_db),
    user: Dict[str, object] = Depends(get_current_user),
) -> DeliveryHealthListResponse:
    """投递健康（WP4 只读面）：每订阅成功率（最近窗口）/ 最近失败原因码
    / 滞留投递中行 / 下次重试时间。项目归属 read guard，非归属一律 404。"""
    user_id, org_id = _ids(user)
    try:
        items = ND.delivery_health(
            db, project_id=project_id, user_id=user_id,
            org_id=org_id, window=window)
    except Exception as exc:
        _raise_delivery_error(exc)
    return DeliveryHealthListResponse(
        project_id=project_id,
        window=max(1, min(int(window or 20), 100)),
        items=[DeliveryHealthView(**h) for h in items])
