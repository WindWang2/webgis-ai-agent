"""钉钉自定义机器人渠道（ADR-0361 WP4）。

规则要点（官方文档对照见 planning DECISIONS.md / docs/adr/0361-*.md）：

- 目标地址：``https://oapi.dingtalk.com/robot/send?access_token=…``——
  官方主机白名单 ``oapi.dingtalk.com``；
- 加签：``timestamp``（毫秒）+ ``"\n"`` + ``secret`` 为签名串，
  HmacSHA256（key=secret），Base64 后 URL-encode，以
  ``&timestamp=…&sign=…`` 追加到目标 URL（secret 由订阅方在钉钉机器人
  「加签」安全设置取得——发送侧必须持明文，存 ``channel_config.sign_key``）；
- 消息：``msgtype=markdown``（``markdown.title`` + ``markdown.text``）；
  正文经 ``markdown.escape_markdown`` 转义；
- 响应：HTTP 200 + ``{"errcode":0,"errmsg":"ok"}`` 为成功；配置类错误
  （``310000`` 关键词/加签/IP 白名单、``400013`` 群解散、``400101/400102/
  400105/400106`` 机器人停用/不存在/消息类型不支持、``430101~430104``
  内容违规）为永久失败；``410100``（限流）/``-1``（系统繁忙）等其余非 0
  errcode 可重试（官方对策「请稍后重试」）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac as hmac_mod
import json
import time
import urllib.parse
from datetime import datetime, timezone as dt_timezone
from typing import Dict, Tuple

from app.services.workflow_runtime.notification_channels.base import (
    ChannelAdapter,
    ChannelVerdict,
    classify_platform_json,
    classify_transport_exception,
)
from app.services.workflow_runtime.notification_channels.markdown import (
    escape_markdown,
    render_event_lines,
)

ALLOWED_HOSTS: Tuple[str, ...] = ("oapi.dingtalk.com",)
OK_CODES: Tuple[int, ...] = (0,)
#: 配置类错误（官方错误码表）——permanent；410100 限流 / -1 系统繁忙
#: 等判可重试（每次尝试重算 timestamp+sign）。
PERMANENT_CODES: Tuple[int, ...] = (
    310000,  # keywords/sign/ip whitelist 等安全设置类
    400013, 400101, 400102, 400105, 400106,  # 群解散/机器人停用/不存在/类型不支持
    430101, 430102, 430103, 430104,  # 内容违规
)


def sign_request(timestamp_ms: int, secret: str) -> str:
    """钉钉加签算法（可手算向量见 tests）：

    ``sign = urlbase64(hmac_sha256(key=secret, msg=f"{ts}\\n{secret}"))``"""
    if not isinstance(secret, str) or not secret:
        raise ValueError("dingtalk 加签需要非空 secret（channel_config.sign_key）")
    string_to_sign = f"{timestamp_ms}\n{secret}"
    hmac_code = hmac_mod.new(
        secret.encode("utf-8"), string_to_sign.encode("utf-8"),
        hashlib.sha256).digest()
    return urllib.parse.quote_plus(base64.b64encode(hmac_code))


class DingtalkAdapter(ChannelAdapter):
    channel = "dingtalk"
    handshake_mode = "probe"
    allowed_hosts = ALLOWED_HOSTS

    def config_keys(self) -> Tuple[str, ...]:
        return ("sign_key",)

    def _sign_key(self, config: dict, secret_digest: str) -> str:
        key = config.get("sign_key") or ""
        if not isinstance(key, str) or not key:
            raise ValueError("dingtalk 渠道需要 channel_config.sign_key（机器人加签密钥）")
        return key

    def _signed_url(self, target_url: str, sign_key: str) -> str:
        ts = int(time.time() * 1000)
        sign = sign_request(ts, sign_key)
        sep = "&" if "?" in target_url else "?"
        return f"{target_url}{sep}timestamp={ts}&sign={sign}"

    def _markdown_text(
        self, *, event_type: str, severity: str, project_id: str,
        created_at: datetime | None, payload: dict, event_id: str,
    ) -> str:
        lines = render_event_lines(
            event_type=event_type, severity=severity, project_id=project_id,
            created_at=created_at, payload=payload, event_id=event_id,
            trigger=True)
        title = escape_markdown(f"WebGIS 工作流通知 · {event_type}")
        return json.dumps(
            {"msgtype": "markdown",
             "markdown": {"title": title, "text": "\n\n".join(lines)}},
            separators=(",", ":"), ensure_ascii=False)

    def build_request(
        self, *, target_url: str, secret_digest: str, config: dict,
        body_text: str, event_id: str, delivery_id: str,
    ) -> Tuple[str, Dict[str, str], str]:
        """``body_text`` 为统一事件载荷 JSON（build_event_payload 产物）——
        此处解析后按钉钉 markdown 渲染（解析失败原样 text 透传保底）。"""
        sign_key = self._sign_key(config, secret_digest)
        try:
            event = json.loads(body_text)
            markdown_text = self._markdown_text(
                event_type=str(event.get("event_type", "")),
                severity=str(event.get("severity", "info")),
                project_id=str(event.get("project_id", "")),
                created_at=_parse_ts(event.get("created_at")),
                payload=dict(event.get("payload") or {}),
                event_id=str(event.get("id", "")),
            )
        except ValueError:
            markdown_text = escape_markdown(body_text[:500])
        return self._signed_url(target_url, sign_key), {}, markdown_text

    def probe_request(
        self, *, target_url: str, secret_digest: str, config: dict,
    ) -> Tuple[str, Dict[str, str], str]:
        sign_key = self._sign_key(config, secret_digest)
        body = json.dumps(
            {"msgtype": "text", "text": {"content": "webgis workflow notification handshake"}},
            separators=(",", ":"), ensure_ascii=False)
        return self._signed_url(target_url, sign_key), {}, body

    def classify(self, status: int, text: str) -> "ChannelVerdict":
        return classify_platform_json(
            status, text, ok_codes=OK_CODES, permanent_codes=PERMANENT_CODES)


def _parse_ts(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=dt_timezone.utc)
    except ValueError:
        return None


__all__ = [
    "ALLOWED_HOSTS", "DingtalkAdapter", "PERMANENT_CODES", "OK_CODES",
    "sign_request", "classify_transport_exception",
]
