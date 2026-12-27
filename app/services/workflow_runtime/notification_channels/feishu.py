"""飞书自定义机器人渠道（ADR-0361 WP4）。

规则要点（官方文档原文对照，见 docs/adr/0361-*.md 与 PR body）：

- 目标地址：``https://open.feishu.cn/open-apis/bot/v2/hook/…``——官方
  主机白名单 ``open.feishu.cn``；
- 加签（与钉钉**相反**，官方示例原文）：``timestamp``（**秒**，字符串）
  + ``"\n"`` + ``secret`` 组成的串**当作 HMAC 的 key**，对**空串**做
  HmacSHA256，Base64（不 URL-encode）；``timestamp`` 与 ``sign`` 放
  **请求体顶层**；
- 消息：自定义机器人官方消息类型为 ``text``/``post``/``image``/
  ``share_chat``/``interactive``（纯 markdown 类型不在官方列表）——本渠道
  用 ``text``（转义正文换行保结构），markdown 子集渲染降级为纯文本行；
- 响应：``{"code":0}``（新协议）或 ``{"StatusCode":0}``（旧协议）为成功；
  ``19022``（IP 不允许）/``19024``（关键词校验失败）/``9499``（请求体
  格式错误）为永久失败；``19021``（签名校验失败）官方对策为「重新生成
  timestamp+sign 后可重试」——本实现每次尝试重签，故判可重试；其余可重试。
"""
from __future__ import annotations

import base64
import hashlib
import hmac as hmac_mod
import json
import time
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

ALLOWED_HOSTS: Tuple[str, ...] = ("open.feishu.cn",)
OK_CODES: Tuple[int, ...] = (0,)
#: 配置类错误（官方错误码表）——permanent。19021 签名失败判可重试
#: （每次尝试重签——官方对策即重签重试）。
PERMANENT_CODES: Tuple[int, ...] = (19022, 19024, 9499)


def sign_request(timestamp_s: int, secret: str) -> str:
    """飞书加签算法（官方示例原文的 Python 等价；可手算向量见 tests）：

    ``sign = b64(hmac_sha256(key=f"{ts}\\n{secret}", msg=""))``
    ——签名串是 **HMAC key**（秒级时间戳），消息体为空串。"""
    if not isinstance(secret, str) or not secret:
        raise ValueError("feishu 加签需要非空 secret（channel_config.sign_key）")
    string_to_sign = f"{timestamp_s}\n{secret}"
    hmac_code = hmac_mod.new(
        string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("ascii")


class FeishuAdapter(ChannelAdapter):
    channel = "feishu"
    handshake_mode = "probe"
    allowed_hosts = ALLOWED_HOSTS

    def config_keys(self) -> Tuple[str, ...]:
        return ("sign_key",)

    def _sign_key(self, config: dict) -> str:
        key = config.get("sign_key") or ""
        if not isinstance(key, str) or not key:
            raise ValueError("feishu 渠道需要 channel_config.sign_key（机器人加签密钥）")
        return key

    def _text_body(
        self, *, event_type: str, severity: str, project_id: str,
        created_at: datetime | None, payload: dict, event_id: str,
        trigger: bool,
    ) -> str:
        lines = render_event_lines(
            event_type=event_type, severity=severity, project_id=project_id,
            created_at=created_at, payload=payload, event_id=event_id,
            trigger=trigger)
        text = "\n".join(lines)
        # 飞书 text 类型：content.text 换行有效；转义已由 render 行保证。
        return json.dumps(
            {"msg_type": "text", "content": {"text": text}},
            separators=(",", ":"), ensure_ascii=False)

    def _payload_body(self, target_url: str, sign_key: str, text_obj: str) -> str:
        obj = json.loads(text_obj)
        if sign_key:
            ts = int(time.time())
            obj["timestamp"] = str(ts)  # 官方：秒级时间戳（字符串）放 body
            obj["sign"] = sign_request(ts, sign_key)
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)

    def build_request(
        self, *, target_url: str, secret_digest: str, config: dict,
        body_text: str, event_id: str, delivery_id: str,
    ) -> Tuple[str, Dict[str, str], str]:
        sign_key = self._sign_key(config)
        try:
            event = json.loads(body_text)
            text_obj = self._text_body(
                event_type=str(event.get("event_type", "")),
                severity=str(event.get("severity", "info")),
                project_id=str(event.get("project_id", "")),
                created_at=_parse_ts(event.get("created_at")),
                payload=dict(event.get("payload") or {}),
                event_id=str(event.get("id", "")),
                trigger=True,
            )
        except ValueError:
            text_obj = json.dumps(
                {"msg_type": "text",
                 "content": {"text": escape_markdown(body_text[:500])}},
                separators=(",", ":"), ensure_ascii=False)
        return target_url, {}, self._payload_body(target_url, sign_key, text_obj)

    def probe_request(
        self, *, target_url: str, secret_digest: str, config: dict,
    ) -> Tuple[str, Dict[str, str], str]:
        sign_key = self._sign_key(config)
        text_obj = json.dumps(
            {"msg_type": "text",
             "content": {"text": "webgis workflow notification handshake"}},
            separators=(",", ":"), ensure_ascii=False)
        return target_url, {}, self._payload_body(target_url, sign_key, text_obj)

    def classify(self, status: int, text: str) -> ChannelVerdict:
        return classify_platform_json(
            status, text, ok_codes=OK_CODES, permanent_codes=PERMANENT_CODES)


__all__ = ["ALLOWED_HOSTS", "FeishuAdapter", "PERMANENT_CODES", "OK_CODES",
           "sign_request"]
