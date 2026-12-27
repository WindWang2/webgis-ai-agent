"""FastAPI + SSE API for the prototype Agent Harness Workbench."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    PlainTextResponse,
    StreamingResponse,
)
from pydantic import BaseModel, Field

from .harness import AgentHarness
from .pi_turn_loop import PiTurnLoopAdapter, TurnLoopRouter
from .store import SQLiteStore

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAPLIBRE_DIR = Path(
    os.environ.get("AGENT_HARNESS_MAPLIBRE_DIR")
    or (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "node_modules"
        / "maplibre-gl"
        / "dist"
    )
)
_MAPLIBRE_ASSETS = {
    "maplibre-gl.mjs": "application/javascript; charset=utf-8",
    "maplibre-gl-worker.mjs": "application/javascript; charset=utf-8",
    "maplibre-gl.css": "text/css; charset=utf-8",
}


def default_db_path() -> str:
    env = os.environ.get("AGENT_HARNESS_DB", "").strip()
    if env:
        return env
    root = Path.home() / ".webgis-agent-harness"
    root.mkdir(parents=True, exist_ok=True)
    return str(root / "prototype.sqlite3")


class CreateSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    model: str = Field(default="mock-gis-1", max_length=80)
    permission_mode: Literal["ask", "auto", "plan"] = "ask"


class UpdateSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    model: str | None = Field(default=None, max_length=80)
    permission_mode: Literal["ask", "auto", "plan"] | None = None
    pinned: bool | None = None
    archived: bool | None = None


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


class ForkRequest(BaseModel):
    from_seq: int | None = Field(default=None, ge=0)
    title: str | None = Field(default=None, max_length=120)


class PermissionDecisionRequest(BaseModel):
    decision: Literal["approved", "denied"]


def create_app(
    *,
    db_path: str | None = None,
    store: SQLiteStore | None = None,
    harness: AgentHarness | None = None,
    local_token: str | None = None,
) -> FastAPI:
    from fastapi.responses import JSONResponse

    from app.core.desktop_local_guard import DesktopLocalGuardMiddleware

    app = FastAPI(title="GIS Agent Harness Prototype", version="0.1.0")
    if harness is not None:
        app.state.harness = harness
        app.state.store = harness.store
    else:
        own_store = store or SQLiteStore(db_path or default_db_path())
        app.state.store = own_store
        app.state.harness = AgentHarness(own_store)

    # F308：独立原型 loopback 服务也有 DNS rebinding / 跨站盲写面（可切 auto 审批、
    # 批准权限、驱动真实 Pi 烧用户 LLM 配额）。三层本机防线：
    # 1) Host/Origin 白名单（拒绝非 127.0.0.1/localhost Origin 与 rebinding Host）；
    # 2) 每次启动随机本地 Bearer token（注入本机首页 <script> 并包装同源 fetch，
    #    外部网页受 SOP 读不到首页，也无法伪造跨站自定义头）；
    # 3) /api/health 保持无 token 供桌面健康探测，错误响应不回传内部异常原文。
    app.state.local_token = (
        local_token
        or os.environ.get("AGENT_HARNESS_LOCAL_TOKEN")
        or secrets.token_urlsafe(32)
    )
    app.add_middleware(DesktopLocalGuardMiddleware)

    @app.middleware("http")
    async def _local_token_gate(request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path != "/api/health":
            import hmac

            expected = str(app.state.local_token)
            auth = request.headers.get("authorization", "")
            presented = (
                auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            ) or request.headers.get("x-agent-harness-token", "")
            if not presented or not hmac.compare_digest(presented, expected):
                return JSONResponse({"detail": "unauthorized local token"}, status_code=401)
        return await call_next(request)

    def _h() -> AgentHarness:
        return app.state.harness

    def _handle_error(exc: Exception) -> HTTPException:
        if isinstance(exc, KeyError):
            return HTTPException(status_code=404, detail="not found")
        if isinstance(exc, ValueError):
            return HTTPException(status_code=422, detail=str(exc))
        if isinstance(exc, RuntimeError):
            return HTTPException(status_code=409, detail=str(exc))
        return HTTPException(status_code=500, detail="internal server error")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        html = (_STATIC_DIR / "workbench.html").read_text(encoding="utf-8")
        token_js = json.dumps(app.state.local_token)
        snippet = (
            "<script>\n"
            f"window.__AGENT_HARNESS_TOKEN__ = {token_js};\n"
            "(function() {\n"
            "  const origFetch = window.fetch.bind(window);\n"
            "  window.fetch = function(input, init) {\n"
            "    init = Object.assign({}, init || {});\n"
            "    const url = typeof input === 'string' ? input : (input && input.url) || '';\n"
            "    if (url.indexOf('/api/') === 0) {\n"
            "      const h = new Headers(init.headers || (input && input.headers) || undefined);\n"
            "      if (!h.has('Authorization')) h.set('Authorization', 'Bearer ' + window.__AGENT_HARNESS_TOKEN__);\n"
            "      init.headers = h;\n"
            "    }\n"
            "    return origFetch(input, init);\n"
            "  };\n"
            "})();\n"
            "</script>"
        )
        if "<head>" in html:
            html = html.replace("<head>", "<head>" + snippet, 1)
        else:
            html = snippet + html
        return HTMLResponse(html)

    @app.get("/static/{asset_path:path}")
    async def static_asset(asset_path: str) -> FileResponse:
        import mimetypes

        root = _STATIC_DIR.resolve()
        candidate = (root / asset_path).resolve()
        if root not in candidate.parents and candidate != root:
            raise HTTPException(status_code=404, detail="invalid static path")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="static asset not found")
        media_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if candidate.suffix in {".js", ".mjs"}:
            media_type = "application/javascript; charset=utf-8"
        elif candidate.suffix == ".css":
            media_type = "text/css; charset=utf-8"
        return FileResponse(candidate, media_type=media_type)

    @app.get("/vendor/maplibre/{filename}")
    async def maplibre_asset(filename: str) -> FileResponse:
        media_type = _MAPLIBRE_ASSETS.get(filename)
        if media_type is None:
            raise HTTPException(status_code=404, detail="unknown maplibre asset")
        path = _MAPLIBRE_DIR / filename
        if not path.is_file():
            raise HTTPException(
                status_code=404,
                detail="maplibre-gl is not installed in frontend/node_modules",
            )
        return FileResponse(path, media_type=media_type)

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        router = getattr(app.state.harness, "turn_loop", None)
        pi_available = isinstance(router, TurnLoopRouter) and PiTurnLoopAdapter.available()
        return {
            "ok": True,
            "service": "agent-harness-prototype",
            "pi_available": pi_available,
            "default_model": "pi/glm-5.3" if pi_available else "mock-gis-1",
        }

    @app.get("/api/sessions")
    async def list_sessions(
        search: str = Query(default="", max_length=200),
        include_archived: bool = Query(default=False),
    ) -> dict[str, Any]:
        sessions = _h().list_sessions(
            include_archived=include_archived, search=search
        )
        return {"sessions": [s.to_dict() for s in sessions]}

    @app.post("/api/sessions")
    async def create_session(req: CreateSessionRequest) -> dict[str, Any]:
        session = _h().create_session(
            title=req.title,
            model=req.model,
            permission_mode=req.permission_mode,
        )
        return {"session": session.to_dict()}

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> dict[str, Any]:
        try:
            return _h().get_bundle(session_id)
        except Exception as exc:  # noqa: BLE001
            raise _handle_error(exc) from exc

    @app.patch("/api/sessions/{session_id}")
    async def update_session(session_id: str, req: UpdateSessionRequest) -> dict[str, Any]:
        try:
            session = _h().update_session(
                session_id, **req.model_dump(exclude_unset=True)
            )
            return {"session": session.to_dict()}
        except Exception as exc:  # noqa: BLE001
            raise _handle_error(exc) from exc

    @app.post("/api/sessions/{session_id}/messages")
    async def post_message(session_id: str, req: MessageRequest) -> StreamingResponse:
        h = _h()
        if h.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail="session not found")
        if session_id in h.active_turn_id:
            raise HTTPException(status_code=409, detail="session already has an active turn")

        async def event_stream():
            try:
                async for event in h.stream_turn(session_id, req.text):
                    payload = json.dumps(event, ensure_ascii=False, default=str)
                    yield f"data: {payload}\n\n"
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                # F308：SSE 错误事件不回传内部异常原文（可能含路径/SQL/凭据片段）。
                err = json.dumps(
                    {"type": "stream.error", "payload": {"error": "internal stream error"}},
                    ensure_ascii=False,
                )
                yield f"data: {err}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/sessions/{session_id}/cancel")
    async def cancel_turn(session_id: str) -> dict[str, Any]:
        return {"cancelled": _h().cancel_turn(session_id)}

    @app.post("/api/sessions/{session_id}/fork")
    async def fork_session(session_id: str, req: ForkRequest) -> dict[str, Any]:
        try:
            session = _h().fork_session(
                session_id, from_seq=req.from_seq, title=req.title
            )
            return {"session": session.to_dict()}
        except Exception as exc:  # noqa: BLE001
            raise _handle_error(exc) from exc

    @app.post("/api/sessions/{session_id}/compact")
    async def compact_session(session_id: str) -> dict[str, Any]:
        try:
            event = _h().compact_session(session_id)
            return {"event": event}
        except Exception as exc:  # noqa: BLE001
            raise _handle_error(exc) from exc

    @app.get("/api/sessions/{session_id}/export")
    async def export_session(session_id: str) -> PlainTextResponse:
        try:
            markdown = _h().export_markdown(session_id)
            return PlainTextResponse(
                markdown,
                media_type="text/markdown; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="{session_id}.md"'
                },
            )
        except Exception as exc:  # noqa: BLE001
            raise _handle_error(exc) from exc

    @app.post("/api/permissions/{permission_id}")
    async def decide_permission(
        permission_id: str, req: PermissionDecisionRequest
    ) -> dict[str, Any]:
        try:
            permission = _h().resolve_permission(permission_id, req.decision)
            return {"permission": permission.to_dict()}
        except Exception as exc:  # noqa: BLE001
            raise _handle_error(exc) from exc

    return app
