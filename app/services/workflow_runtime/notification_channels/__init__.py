"""工作流通知渠道适配层（ADR-0361）。

每渠道两个动作（构造请求、判定响应）+ 注册表；出站统一走既有
``make_safe_session`` 会话；webhook 行为零变化。见 ``PLAN.md`` 生命周期
规格与 ``docs/adr/0361-*.md``。
"""
from app.services.workflow_runtime.notification_channels.base import (
    ChannelAdapter,
    ChannelVerdict,
    classify_platform_json,
    classify_transport_exception,
    verdict_ok,
    verdict_permanent,
    verdict_retry,
)
from app.services.workflow_runtime.notification_channels.registry import (
    CHANNEL_ADAPTERS,
    get_adapter,
    perform_channel_handshake,
)

__all__ = [
    "CHANNEL_ADAPTERS",
    "ChannelAdapter",
    "ChannelVerdict",
    "classify_platform_json",
    "classify_transport_exception",
    "get_adapter",
    "perform_channel_handshake",
    "verdict_ok",
    "verdict_permanent",
    "verdict_retry",
]
