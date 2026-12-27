"""企业微信群机器人渠道（ADR-0361 WP4）。

规则要点（官方文档对照见 planning DECISIONS.md / docs/adr/0361-*.md）：

- 目标地址：``https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…``——
  官方主机白名单 ``qyapi.weixin.qq.com``；
- 加签：**无**（机器人密钥 ``key`` 即在 URL query——无额外签名头）；
- 消息：``msgtype=markdown``（``markdown.content``，官方子集：标题 #、
  加粗 **、链接 [text](url)、引用 >、颜色字体——正文经转义只呈现纯文本
  行）；``>`` 引用与 ``#`` 标题由渲染底座主动注入时除外；
- 响应：``{"errcode":0,"errmsg":"ok"}`` 为成功；``93000``
  （invalid webhook url，机器人不存在/被删）为永久失败；其余可重试。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Dict, Tuple

from app.services.workflow_runtime.notification_channels.base import (
    ChannelAdapter,
    ChannelVerdict,
    classify_platform_json,
)
from app.services.workflow_runtime.notification_channels.dingtalk import (
    _parse_ts,
)
from app.services.workflow_runtime.notification_channels.markdown import (
    escape_markdown,
    render_event_lines,
)

ALLOWED_HOSTS: Tuple[str, ...] = ("qyapi.weixin.qq.com",)
OK_CODES: Tuple[int, ...] = (0,)
#: 配置类/内容类错误（官方全局错误码表）——permanent；45009 限流判可重试。
PERMANENT_CODES: Tuple[int, ...] = (93000, 93001, 45002)


class WecomAdapter(ChannelAdapter):
    channel = "wecom"
    handshake_mode = "probe"
    allowed_hosts = ALLOWED_HOSTS

    def config_keys(self) -> Tuple[str, ...]:
        return ()  # 无加签——key 即在 URL

    def _markdown_body(
        self, *, event_type: str, severity: str, project_id: str,
        created_at: datetime | None, payload: dict, event_id: str,
        trigger: bool,
    ) -> str:
        lines = render_event_lines(
            event_type=event_type, severity=severity, project_id=project_id,
            created_at=created_at, payload=payload, event_id=event_id,
            trigger=trigger)
        content = "\n".join(f"> {line}" for line in lines)
        return json.dumps(
            {"msgtype": "markdown", "markdown": {"content": content}},
            separators=(",", ":"), ensure_ascii=False)

    def build_request(
        self, *, target_url: str, secret_digest: str, config: dict,
        body_text: str, event_id: str, delivery_id: str,
    ) -> Tuple[str, Dict[str, str], str]:
        try:
            event = json.loads(body_text)
            body = self._markdown_body(
                event_type=str(event.get("event_type", "")),
                severity=str(event.get("severity", "info")),
                project_id=str(event.get("project_id", "")),
                created_at=_parse_ts(event.get("created_at")),
                payload=dict(event.get("payload") or {}),
                event_id=str(event.get("id", "")),
                trigger=True,
            )
        except ValueError:
            body = json.dumps(
                {"msgtype": "markdown",
                 "markdown": {"content": escape_markdown(body_text[:500])}},
                separators=(",", ":"), ensure_ascii=False)
        return target_url, {}, body

    def probe_request(
        self, *, target_url: str, secret_digest: str, config: dict,
    ) -> Tuple[str, Dict[str, str], str]:
        return target_url, {}, self._markdown_body(
            event_type="handshake", severity="info", project_id="-",
            created_at=None, payload={}, event_id="", trigger=False)

    def classify(self, status: int, text: str) -> ChannelVerdict:
        return classify_platform_json(
            status, text, ok_codes=OK_CODES, permanent_codes=PERMANENT_CODES)


__all__ = ["ALLOWED_HOSTS", "WecomAdapter", "PERMANENT_CODES", "OK_CODES"]
