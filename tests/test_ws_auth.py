"""WebSocket authentication tests — SEC-03: WS now requires auth + session ownership.

审计 SEC-03：WS 端点之前允许匿名连接（无 token），且不校验 session 所有权。
现在：必须有合法 access token，且 session_id 属于该用户。WS 感知通道在前端
是死代码（useWebSocket 从未挂载），所以收紧认证不破坏活跃功能。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.routes.ws import router as ws_router
from app.core.auth import create_access_token

import app.tools._utils as _utils
import app.core.database as core_db
import app.api.routes.ws as ws_module

# ── ADR-0245 Wave 17：顺序依赖修复 ────────────────────────────────────────
# _make_app_with_session 会永久改写 _utils.async_db_session 与
# ws_module.get_rate_limiter（模块级补丁无恢复），并泄漏 mkdtemp 目录 ——
# 同进程内后续测试文件被这些残留污染。autouse fixture 每测试后恢复快照
# 并清理本测试创建的临时目录。
_TMPDIRS_CREATED = []


@pytest.fixture(autouse=True)
def _restore_patched_module_state():
    _snapshots = [
        (ws_module, "get_rate_limiter", getattr(ws_module, "get_rate_limiter", None)),
        (_utils, "async_db_session", getattr(_utils, "async_db_session", None)),
        # ADR-0216：async_db_session 实现归位 core.database；auth 的 WS 守卫
        # 从权威位置取，patch 必须同时覆盖（_utils 是 re-export 面Compat）。
        (core_db, "async_db_session", getattr(core_db, "async_db_session", None)),
    ]
    _before = set(_TMPDIRS_CREATED)
    yield
    for mod, attr, original in _snapshots:
        setattr(mod, attr, original)
    import shutil as _shutil
    for d in list(_TMPDIRS_CREATED):
        if d not in _before:
            _shutil.rmtree(d, ignore_errors=True)
            _TMPDIRS_CREATED.remove(d)


def _make_app_with_session(session_id: str = "sess-valid", user_id: str = "user-123",
                           user_token_version: int = 0, additional_user_id: str | None = None):
    """Create a FastAPI app + temp DB with a user and owned session.

    Uses sync sqlite3 for setup (avoids event loop conflicts with TestClient).
    """
    import sqlite3
    import tempfile
    import os
    from contextlib import asynccontextmanager
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    import app.tools._utils as _utils
    import app.api.routes.ws as ws_module

    tmpdir = tempfile.mkdtemp()
    _TMPDIRS_CREATED.append(tmpdir)
    db_path = os.path.join(tmpdir, "ws_test.db")

    # Create schema + seed data via sync sqlite3 (no event loop needed)
    conn = sqlite3.connect(db_path)
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, org_id INTEGER, username TEXT, email TEXT,
        password_hash TEXT, full_name TEXT, avatar_url TEXT, role TEXT,
        is_active INTEGER, email_verified INTEGER, last_login TEXT,
        login_count INTEGER, token_version INTEGER DEFAULT 0,
        created_at TEXT, updated_at TEXT
    )""")
    # F368：WS 认证与 HTTP 共用带组织状态的实时身份查询（LEFT JOIN organizations）。
    conn.execute("""CREATE TABLE IF NOT EXISTS organizations (
        id INTEGER PRIMARY KEY, is_active INTEGER
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY, user_id TEXT, title TEXT, owner_token TEXT,
        created_at TEXT, updated_at TEXT
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT, content TEXT,
        reasoning_content TEXT, tool_calls TEXT, tool_call_id TEXT,
        tool_result TEXT, created_at TEXT
    )""")
    conn.execute("INSERT INTO users (id, username, email, role, is_active, token_version) VALUES (?, ?, ?, ?, 1, ?)",
                 (user_id, "testuser", "test@example.com", "viewer", user_token_version))
    if additional_user_id:
        conn.execute("INSERT INTO users (id, username, email, role, is_active, token_version) VALUES (?, ?, ?, ?, 1, 0)", (additional_user_id, "other", "other@example.com", "viewer"))
    conn.execute("INSERT INTO conversations (id, user_id, title) VALUES (?, ?, ?)",
                 (session_id, user_id, "Test"))
    conn.commit()
    conn.close()

    # Set up async session factory for the WS route
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    test_session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)

    @asynccontextmanager
    async def _test_db_session():
        async with test_session_factory() as s:
            yield s

    # Patch the source module that ws.py does `from ... import async_db_session` from
    # （ADR-0216：权威实现在 core.database，auth 守卫从那里取 —— 双写保证
    # _utils re-export 面与权威面同换）。
    _utils.async_db_session = _test_db_session
    core_db.async_db_session = _test_db_session

    # Patch rate limiter to always allow (tests run fast, same IP)
    class _NoOpLimiter:
        async def is_allowed(self, *a, **kw):
            return True
    async def _stub():
        return _NoOpLimiter()
    ws_module.get_rate_limiter = _stub

    app = FastAPI()
    app.include_router(ws_router, prefix="/api/v1")
    return app


def test_ws_connect_without_token_is_rejected():
    """SEC-03: No token = 拒绝（不再允许匿名连接）。"""
    app = _make_app_with_session()
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid"):
            pass
    assert exc_info.value.code == 4001


def test_ws_connect_with_empty_token_is_rejected():
    """SEC-03: Empty token = 拒绝。"""
    app = _make_app_with_session()
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer"]):
            pass
    assert exc_info.value.code == 4001


def test_ws_connect_with_invalid_token_is_rejected():
    """Invalid token = 拒绝 (code 4001)。"""
    app = _make_app_with_session()
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", "invalid_jwt"]):
            pass
    assert exc_info.value.code == 4001


def test_ws_connect_with_valid_token_and_owned_session_is_accepted():
    """SEC-03: Valid token + owned session = 连接成功, ping/pong works."""
    app = _make_app_with_session()
    client = TestClient(app)
    valid_token = create_access_token({"sub": "user-123", "role": "viewer"})
    with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", valid_token]) as websocket:
        websocket.send_json({"event": "ping"})
        resp = websocket.receive_json()
        assert resp == {"event": "pong"}


def test_ws_connect_with_valid_token_but_unowned_session_rejected():
    """SEC-03: Valid token but session belongs to another user = 拒绝 (code 4003)."""
    app = _make_app_with_session(additional_user_id="user-456")
    client = TestClient(app)
    other_token = create_access_token({"sub": "user-456", "role": "viewer"})
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", other_token]):
            pass
    assert exc_info.value.code == 4003


def test_ws_connect_with_nonexistent_session_rejected():
    """SEC-03: Session doesn't exist = 拒绝 (code 4003)."""
    app = _make_app_with_session()
    client = TestClient(app)
    valid_token = create_access_token({"sub": "user-123", "role": "viewer"})
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/nonexistent", subprotocols=["bearer", valid_token]):
            pass
    assert exc_info.value.code == 4003


def test_ws_connect_via_subprotocol_token_accepted():
    """#757: token 走 Sec-WebSocket-Protocol（不落 URL/访问日志）也能通过认证。"""
    app = _make_app_with_session()
    client = TestClient(app)
    valid_token = create_access_token({"sub": "user-123", "role": "viewer"})
    with client.websocket_connect(
        "/api/v1/ws/sess-valid", subprotocols=["bearer", valid_token]
    ) as websocket:
        assert websocket.accepted_subprotocol == "bearer"
        websocket.send_json({"event": "ping"})
        resp = websocket.receive_json()
        assert resp == {"event": "pong"}


def test_ws_connect_with_revoked_token_version_rejected():
    """#758: logout（token_version bump）后旧 access token 不得继续开 WS。"""
    # user-123 已 bump 到 ver=1（如 logout-everywhere）；token 仍是旧 ver=0
    app = _make_app_with_session(user_token_version=1)
    stale_token = create_access_token({"sub": "user-123", "role": "viewer"}, token_version=0)
    client = TestClient(app)
    # 拒绝发生在 accept 之前 —— TestClient 在握手处即抛 WebSocketDisconnect(4001)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", stale_token]):
            pass
    assert exc_info.value.code == 4001


def test_ws_connect_with_current_token_version_accepted():
    """#758 对照：ver 与 DB 一致的 token 正常连接。"""
    app = _make_app_with_session(user_token_version=2)
    fresh_token = create_access_token({"sub": "user-123", "role": "viewer"}, token_version=2)
    client = TestClient(app)
    with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", fresh_token]) as websocket:
        websocket.send_json({"event": "ping"})
        assert websocket.receive_json() == {"event": "pong"}


def _mint_legacy_token(sub: str = "user-123") -> str:
    """JWT without type/ver claims (pre-sunset shape)."""
    from datetime import datetime, timedelta, timezone

    import jwt

    from app.core.auth import ALGORITHM, SECRET_KEY

    return jwt.encode(
        {
            "sub": sub,
            "role": "viewer",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            "iat": datetime.now(timezone.utc),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )


def test_ws_connect_rejects_legacy_token_when_kill_switch_on(monkeypatch):
    """#1412: JWT_REJECT_LEGACY_TOKENS must close WS on legacy tokens."""
    from app.core import config as cfg

    monkeypatch.setattr(cfg.settings, "JWT_REJECT_LEGACY_TOKENS", True)
    app = _make_app_with_session()
    client = TestClient(app)
    legacy = _mint_legacy_token()
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", legacy]):
            pass
    assert exc_info.value.code == 4001


def test_ws_connect_accepts_legacy_token_when_kill_switch_off(monkeypatch):
    """#1412 对照：kill-switch 关闭时 legacy token 仍可连（遥测路径）。"""
    from app.core import config as cfg

    monkeypatch.setattr(cfg.settings, "JWT_REJECT_LEGACY_TOKENS", False)
    app = _make_app_with_session()
    client = TestClient(app)
    legacy = _mint_legacy_token()
    with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", legacy]) as websocket:
        websocket.send_json({"event": "ping"})
        assert websocket.receive_json() == {"event": "pong"}


def test_ws_connect_rejects_inactive_user(monkeypatch):
    """#1412: inactive users must not open WS even with a valid JWT."""
    import sqlite3

    app = _make_app_with_session()
    # Flip is_active on the seeded user via the same temp DB the fixture built.
    # Locate db path from the patched async engine URL is awkward; re-seed via
    # a direct deactivate using authenticate_ws_token's DB seam by rewriting
    # the row through sqlite on the tmpdir the helper created last.
    # Simpler: patch authenticate path's User lookup by deactivating via
    # raw SQL against the last created tmpdir.
    tmpdir = _TMPDIRS_CREATED[-1]
    import os
    db_path = os.path.join(tmpdir, "ws_test.db")
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", ("user-123",))
    conn.commit()
    conn.close()

    client = TestClient(app)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", token]):
            pass
    assert exc_info.value.code == 4001


def test_ws_connect_treats_null_is_active_as_enabled():
    """is_active IS NULL 与 HTTP 实时身份链路一致（None 视为启用）。"""
    import os
    import sqlite3

    app = _make_app_with_session()
    db_path = os.path.join(_TMPDIRS_CREATED[-1], "ws_test.db")
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE users SET is_active = NULL WHERE id = ?", ("user-123",))
    conn.commit()
    conn.close()

    client = TestClient(app)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", token]) as websocket:
        websocket.send_json({"event": "ping"})
        assert websocket.receive_json() == {"event": "pong"}



# ── security F-15：帧预算 / 大帧丢弃 / 周期撤销复核 ─────────────────────


def test_ws_message_budget_exceeded_closes_4408():
    app = _make_app_with_session()
    client = TestClient(app)
    valid_token = create_access_token({"sub": "user-123", "role": "viewer"})
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", valid_token]) as ws:
            for _ in range(200):
                ws.send_text('{"event":"noop"}')
            ws.receive_json()
    assert exc_info.value.code == 4408


def test_ws_oversized_and_nonfinite_frames_dropped():
    app = _make_app_with_session()
    client = TestClient(app)
    valid_token = create_access_token({"sub": "user-123", "role": "viewer"})
    with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", valid_token]) as ws:
        ws.send_text('{"event":"ping","pad":"' + "x" * (20 * 1024) + '"}')
        ws.send_text('{"event":"ping","v":NaN}')
        ws.send_json({"event": "ping"})
        assert ws.receive_json() == {"event": "pong"}


def test_ws_revoked_token_closed_on_reauth(monkeypatch):
    import app.api.routes.ws as ws_module
    from app.core.auth import WsAuthError

    app = _make_app_with_session()
    client = TestClient(app)
    valid_token = create_access_token({"sub": "user-123", "role": "viewer"})
    monkeypatch.setattr(ws_module, "_REAUTH_INTERVAL_S", 0.0)
    real = ws_module.authenticate_ws_token
    calls = {"n": 0}

    async def _auth(tok):
        calls["n"] += 1
        if calls["n"] > 1:  # 握手后撤销
            raise WsAuthError(4001, "Token revoked")
        return await real(tok)

    monkeypatch.setattr(ws_module, "authenticate_ws_token", _auth)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", valid_token]) as ws:
            ws.send_json({"event": "ping"})
            ws.receive_json()
    assert exc_info.value.code == 4401


def test_viewport_nonfinite_dropped(monkeypatch):
    import asyncio

    from app.services import ws_service

    seen = []

    async def _set(sid, key, value):
        seen.append(value)

    monkeypatch.setattr(ws_service.session_data_manager, "set_map_state", _set)
    asyncio.run(ws_service.handle_viewport_change("s", {"center": ["nan", 1], "zoom": 3}))
    asyncio.run(ws_service.handle_viewport_change("s", {"center": [1e309, 1], "zoom": 3}))
    assert seen == []


def test_token_only_subprotocol_does_not_select_unoffered_bearer():
    app = _make_app_with_session()
    client = TestClient(app)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=[token]) as websocket:
        assert websocket.accepted_subprotocol is None
        websocket.send_json({"event": "ping"})
        assert websocket.receive_json() == {"event": "pong"}
