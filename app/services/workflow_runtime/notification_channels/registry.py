"""渠道适配器注册表（ADR-0361 WP3）。

渠道词表 → 适配器实例的唯一索引；``get_adapter`` 对词表外渠道返回
None（调用方 typed 拒收）。既有 webhook 与新增四渠道全部在此登记。
"""
from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

from app.services.workflow_runtime.notification_channels.base import (
    ChannelAdapter,
)
from app.services.workflow_runtime.notification_channels.dingtalk import (
    DingtalkAdapter,
)
from app.services.workflow_runtime.notification_channels.email_digest import (
    EmailDigestAdapter,
)
from app.services.workflow_runtime.notification_channels.feishu import (
    FeishuAdapter,
)
from app.services.workflow_runtime.notification_channels.webhook import (
    WebhookAdapter,
)
from app.services.workflow_runtime.notification_channels.wecom import (
    WecomAdapter,
)

CHANNEL_ADAPTERS: Dict[str, ChannelAdapter] = {
    adapter.channel: adapter
    for adapter in (
        WebhookAdapter(),
        DingtalkAdapter(),
        FeishuAdapter(),
        WecomAdapter(),
        EmailDigestAdapter(),
    )
}


def get_adapter(channel: str) -> Optional[ChannelAdapter]:
    """渠道 → 适配器（词表外 → None，调用方 CHANNEL_INVALID）。"""
    return CHANNEL_ADAPTERS.get(channel)


def perform_channel_handshake(
    adapter: ChannelAdapter,
    *,
    target_url: str,
    secret_digest: str,
    config: dict,
    http_post: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Tuple[bool, dict]:
    """按适配器握手模式执行握手门（``_run_handshake_gate`` 的渠道化扩展）：

    - ``challenge``：既有 ``perform_handshake``（回显挑战——webhook 零变化）；
    - ``probe``：适配器探针请求经既有出站会话发出，2xx 且平台判定 ok 才过；
    - ``none``：恒过（email——订阅面配置校验即门）。

    探针与事件投递同一 ``http_post_signed`` 通路（SSRF/egress 只消费）。"""
    mode = adapter.handshake_mode
    if mode == "none":
        return True, {"mode": "none"}
    if mode == "probe":
        from app.services.workflow_runtime.notification_delivery import (
            HANDSHAKE_TIMEOUT_S,
            http_post_signed,
            sanitize_error_text,
        )

        post = http_post or http_post_signed
        try:
            url, extra_headers, body = adapter.probe_request(
                target_url=target_url, secret_digest=secret_digest,
                config=config)
        except Exception as exc:  # noqa: BLE001 — 配置缺项即握手失败，不炸创建面
            return False, {"error": sanitize_error_text(str(exc))[:200]}
        try:
            status, text = post(
                url, body=body, secret_digest=secret_digest,
                timeout_s=HANDSHAKE_TIMEOUT_S, extra_headers=extra_headers)
        except Exception as exc:  # noqa: BLE001
            return False, {"error": sanitize_error_text(str(exc))[:200]}
        verdict = adapter.classify(status, text)
        return verdict.ok, {
            "mode": "probe", "status": status,
            "platform": verdict.platform_code or "",
            "reason": verdict.reason_code,
        }
    # challenge：webhook 既有语义原样。
    from app.services.workflow_runtime.notification_delivery import (
        perform_handshake,
    )

    return perform_handshake(target_url, secret_digest, http_post=http_post)


__all__ = ["CHANNEL_ADAPTERS", "get_adapter", "perform_channel_handshake"]
