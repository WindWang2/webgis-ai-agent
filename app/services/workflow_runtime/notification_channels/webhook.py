"""webhook 渠道适配器（既有行为的适配层搬运——零变化）。

ADR-0356 的通用签名 Webhook 是第一个渠道：``build_request`` 原样透传
统一发送面给出的载荷与目标（``t=,v1=`` 签名头由 ``http_post_signed`
统一注入）；``classify`` 保留「2xx 即成功」的既有判定——74 例既有
outbound 测试原样通过为行为零变化的证据。
"""
from __future__ import annotations

from typing import Dict, Tuple

from app.services.workflow_runtime.notification_channels.base import (
    ChannelAdapter,
    ChannelVerdict,
    verdict_ok,
    verdict_retry,
    REASON_HTTP_ERROR,
)


class WebhookAdapter(ChannelAdapter):
    """通用签名 Webhook（ADR-0356 语义原样）。"""

    channel = "webhook"
    handshake_mode = "challenge"
    allowed_hosts: Tuple[str, ...] = ()  # 既有出站策略链把关，无平台白名单

    def validate_target(self, url: str) -> str:
        # webhook 无平台白名单——仅形状门（SSRF/egress 由既有链执行）。
        from app.services.workflow_runtime.notification_delivery import (
            validate_url_shape)

        return validate_url_shape(url)

    def build_request(
        self,
        *,
        target_url: str,
        secret_digest: str,
        config: dict,
        body_text: str,
        event_id: str,
        delivery_id: str,
    ) -> Tuple[str, Dict[str, str], str]:
        return target_url, {}, body_text

    def classify(self, status: int, text: str) -> ChannelVerdict:
        if 200 <= status < 300:
            return verdict_ok()
        return verdict_retry(REASON_HTTP_ERROR, platform_code=str(status))
