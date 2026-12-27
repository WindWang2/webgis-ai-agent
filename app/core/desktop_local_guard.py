"""桌面本地模式 Host / Origin 守卫（F292 补充提交，纯 ASGI 零外部依赖）。

桌面 ``DESKTOP_LOCAL_TOKEN`` 开启时挂入 FastAPI：拒绝非回环 ``Host``（DNS
rebinding）与非回环 ``Origin`` 的 HTTP / WebSocket 请求，防止外部网页借本机
浏览器跨站驱动桌面后端。
"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_ALLOWED_ORIGIN_SCHEMES = {"http", "https", "ws", "wss"}


def _host_allowed(host_value: str) -> bool:
    if not host_value:
        return False
    try:
        hostname = urlsplit("//" + host_value).hostname
    except ValueError:
        return False
    return bool(hostname and hostname.lower() in _LOOPBACK_HOSTS)


def _origin_allowed(origin_value: str) -> bool:
    try:
        parts = urlsplit(origin_value)
    except ValueError:
        return False
    if parts.scheme.lower() not in _ALLOWED_ORIGIN_SCHEMES:
        return False
    hostname = (parts.hostname or "").lower()
    return hostname in _LOOPBACK_HOSTS


class DesktopLocalGuardMiddleware:
    """纯 ASGI Host/Origin 白名单中间件（http / websocket）。"""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}
        host = headers.get(b"host", b"").decode("latin-1")
        origin_raw = headers.get(b"origin")
        origin = origin_raw.decode("latin-1") if origin_raw is not None else None

        ok = _host_allowed(host) and (origin is None or _origin_allowed(origin))
        if ok:
            await self.app(scope, receive, send)
            return

        if scope_type == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return

        body = json.dumps({"detail": "Forbidden: desktop local loopback only"}).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({"type": "http.response.body", "body": body})
