"""渠道适配层基座（ADR-0361 WP3）。

每个渠道适配器只实现两个动作：**构造请求**（``build_request`` /
``probe_request``）与**判定响应**（``classify``）——适配器不做网络 IO，
出站统一经 ``notification_delivery.http_post_signed``（``make_safe_session
(allow_private=False)``, SSRF/egress 策略只消费不修改）。注册表
（``registry.CHANNEL_ADAPTERS``）按渠道词表索引；既有 webhook 渠道经适配层
调用后行为零变化（74 例 outbound 测试原样通过为证）。

判定三元组 ``ChannelVerdict``：``ok`` → success；``retryable`` → 既有指数
退避重试链（原因码沿用 http_error/timeout/connection_error 词表）；
``ok=False ∧ retryable=False`` → **永久失败**（不重试，原因
``channel_permanent`` + 平台原始码落 ``last_error``）。
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from app.models.workflow_notification_outbound import (
    REASON_CHANNEL_PERMANENT,
    REASON_CONNECTION_ERROR,
    REASON_HTTP_ERROR,
    REASON_OK,
    REASON_RESPONSE_INVALID,
    REASON_TIMEOUT,
)


class ChannelVerdict:
    """响应判定结果（immutable 三元组 + 平台原始码）。"""

    __slots__ = ("ok", "retryable", "reason_code", "platform_code")

    def __init__(
        self,
        *,
        ok: bool,
        retryable: bool,
        reason_code: str,
        platform_code: str = "",
    ) -> None:
        self.ok = bool(ok)
        self.retryable = bool(retryable)
        self.reason_code = reason_code
        self.platform_code = platform_code or ""

    def __repr__(self) -> str:  # pragma: no cover — 诊断用
        return (
            f"ChannelVerdict(ok={self.ok}, retryable={self.retryable}, "
            f"reason={self.reason_code!r}, platform={self.platform_code!r})")


def verdict_ok() -> ChannelVerdict:
    return ChannelVerdict(ok=True, retryable=False, reason_code=REASON_OK)


def verdict_retry(reason_code: str = REASON_HTTP_ERROR,
                  platform_code: str = "") -> ChannelVerdict:
    return ChannelVerdict(
        ok=False, retryable=True, reason_code=reason_code,
        platform_code=platform_code)


def verdict_permanent(platform_code: str,
                      reason_code: str = REASON_CHANNEL_PERMANENT) -> ChannelVerdict:
    return ChannelVerdict(
        ok=False, retryable=False, reason_code=reason_code,
        platform_code=platform_code)


#: 握手模式词表：challenge=回显挑战（webhook 既有）；probe=探针连通性
#: （IM 平台不回显挑战）；none=无握手（email——配置面校验即门）。
HANDSHAKE_CHALLENGE = "challenge"
HANDSHAKE_PROBE = "probe"
HANDSHAKE_NONE = "none"


class ChannelAdapter:
    """渠道适配器基类（子类声明词表 + 实现两动作）。

    网络注入契约：``deliver``/握手只调用传入的 ``post``（生产 =
    ``http_post_signed``，测试注入桩）——适配器自身零 IO。"""

    channel = ""
    handshake_mode = HANDSHAKE_CHALLENGE
    #: 官方主机白名单（精确 host 匹配，叠加既有 SSRF/egress 校验）。
    allowed_hosts: Tuple[str, ...] = ()

    # ── 目标地址校验 ─────────────────────────────────────────────────
    def validate_target(self, url: str) -> str:
        """白名单门 + 形状门。SSRF/egress 由调用方既有链执行（双门串联）。"""
        from app.services.workflow_runtime.notification_delivery import (
            validate_url_shape)

        validate_url_shape(url)
        host = url.split("://", 1)[-1].split("/", 1)[0].lower()
        if host not in {h.lower() for h in self.allowed_hosts}:
            raise ValueError(
                f"target host {host!r} 不在 {self.channel} 官方主机白名单"
                f"（允许：{', '.join(self.allowed_hosts)}）")
        return url

    # ── 渠道配置校验 ─────────────────────────────────────────────────
    def validate_config(self, config: Optional[dict]) -> dict:
        """渠道私有配置词表校验（默认：无配置键，非空 dict 即拒绝）。"""
        config = dict(config or {})
        unknown = sorted(set(config) - set(self.config_keys()))
        if unknown:
            raise ValueError(f"channel_config 词表外键：{', '.join(unknown)}")
        return config

    def config_keys(self) -> Tuple[str, ...]:
        return ()

    # ── 构造请求 ─────────────────────────────────────────────────────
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
        """事件投递请求：(url, extra_headers, body)。

        ``secret_digest``/``event_id``/``delivery_id`` 由统一发送面提供
        （webhook 签名头与 X-WebGIS-* 追踪头保留既有语义）。"""
        raise NotImplementedError

    def probe_request(
        self,
        *,
        target_url: str,
        secret_digest: str,
        config: dict,
    ) -> Tuple[str, Dict[str, str], str]:
        """握手探针请求（handshake_mode=probe 渠道；challenge 渠道不实现）。"""
        raise NotImplementedError

    # ── 判定响应 ─────────────────────────────────────────────────────
    def classify(self, status: int, text: str) -> ChannelVerdict:
        """HTTP 响应 → 判定三元组。子类必须实现。"""
        raise NotImplementedError


def classify_platform_json(
    status: int,
    text: str,
    *,
    ok_codes: Tuple[int, ...],
    permanent_codes: Tuple[int, ...],
) -> ChannelVerdict:
    """「HTTP 200 + 平台 JSON 返回码」家族的通用判定（钉钉/企业微信/飞书）：

    - 非 2xx → 可重试 http_error（既有 webhook 行为一致——平台偶发网关错）；
    - 2xx 且 JSON 可解析且 code==ok → ok；
    - 2xx 且 code ∈ permanent → 永久失败（channel_permanent + 原始码）；
    - 其余（含响应不可解析）→ 可重试（response_invalid / http_error）。"""
    if not (200 <= status < 300):
        return verdict_retry(REASON_HTTP_ERROR, platform_code=str(status))
    try:
        import json as _json

        payload = _json.loads(text) if text else {}
    except ValueError:
        return verdict_retry(REASON_RESPONSE_INVALID)
    if not isinstance(payload, dict):
        return verdict_retry(REASON_RESPONSE_INVALID)
    code = payload.get("errcode", payload.get("code", payload.get("StatusCode")))
    if code is None:
        return verdict_retry(REASON_RESPONSE_INVALID)
    try:
        code_i = int(code)
    except (TypeError, ValueError):
        return verdict_retry(REASON_RESPONSE_INVALID)
    if code_i in ok_codes:
        return verdict_ok()
    if code_i in permanent_codes:
        return verdict_permanent(platform_code=str(code_i))
    return verdict_retry(REASON_HTTP_ERROR, platform_code=str(code_i))


def classify_transport_exception(exc: Exception) -> ChannelVerdict:
    """传输异常 → 原因码（timeout/connection 词表沿用既有分类）。"""
    name = type(exc).__name__
    if "Timeout" in name:
        return verdict_retry(REASON_TIMEOUT)
    return verdict_retry(REASON_CONNECTION_ERROR)
