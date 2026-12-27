"""R6 P3 并发/一致性批次（#2535）A 组回归测试。

- F368 ``authenticate_ws_token`` 补齐所属组织状态（R5 F287 只覆盖了 HTTP 链路）。
- F369 WebSocket 握手默认拒绝 URL query 里的 JWT（``WS_QUERY_TOKEN_REJECT``）。
- F370 产物 lineage 接口「不存在 / 存在但不可访问」统一为同一个 404。
- F371 ``restore_snapshot`` 与 clone/delete 同一 ``created_by`` 所有者语义。
- F406 匿名会话总量准入（COUNT + INSERT）在 PostgreSQL 上串行化。
- F407 提案批准带读取时 (revision, digest) 的 CAS。
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from app.core.auth import create_access_token

_NO_ROW = object()


@pytest.fixture(autouse=True)
def _restore_module_seams():
    """模块级补丁无恢复会污染同进程后续测试（同 test_ws_auth.py 的纪律）。"""
    import shutil

    import app.core.database as core_db
    import app.core.rate_limiter as rl_module
    import app.tools._utils as _utils
    from app.core.auth import invalidate_live_user_state
    from tests.test_ws_auth import _TMPDIRS_CREATED
    from tests.unit import test_ws_collab_reauth as _reauth_mod

    seams = [
        (_utils, "async_db_session", getattr(_utils, "async_db_session", None)),
        (core_db, "async_db_session", getattr(core_db, "async_db_session", None)),
        (rl_module, "get_rate_limiter", getattr(rl_module, "get_rate_limiter", None)),
    ]
    before = (set(_TMPDIRS_CREATED), set(_reauth_mod._TMPDIRS))
    yield
    for mod, attr, original in seams:
        setattr(mod, attr, original)
    invalidate_live_user_state()
    for created, marker in ((_TMPDIRS_CREATED, before[0]), (_reauth_mod._TMPDIRS, before[1])):
        for d in list(created):
            if d not in marker:
                shutil.rmtree(d, ignore_errors=True)
                created.remove(d)


# ── F368：WS 认证的组织状态 ────────────────────────────────────────────────


def _ws_db_path() -> str:
    from tests.test_ws_auth import _TMPDIRS_CREATED

    return os.path.join(_TMPDIRS_CREATED[-1], "ws_test.db")


def _assign_org(*, org_row_active=_NO_ROW, user_org_id=7) -> None:
    """给 user-123 挂组织 7；``org_row_active`` 为 _NO_ROW 时不建组织行。"""
    conn = sqlite3.connect(_ws_db_path())
    with conn:
        if org_row_active is not _NO_ROW:
            conn.execute(
                "INSERT OR REPLACE INTO organizations (id, is_active) VALUES (7, ?)",
                (org_row_active,),
            )
        conn.execute("UPDATE users SET org_id = ? WHERE id = 'user-123'", (user_org_id,))
    conn.close()


#: (organizations.is_active, users.org_id, 是否接受)
_ORG_MATRIX = [
    pytest.param(_NO_ROW, None, True, id="orgless-user-unaffected"),
    pytest.param(1, 7, True, id="active-org-accepted"),
    pytest.param(0, 7, False, id="deactivated-org-rejected"),
    pytest.param(_NO_ROW, 7, False, id="org-row-missing-rejected"),
    pytest.param(None, 7, True, id="org-null-is_active-treated-enabled"),
]


@pytest.mark.parametrize("org_active,user_org_id,accepted", _ORG_MATRIX)
async def test_f368_ws_token_auth_applies_organization_state(org_active, user_org_id, accepted):
    from app.core.auth import WsAuthError, authenticate_ws_token

    from tests.test_ws_auth import _make_app_with_session

    _make_app_with_session()
    _assign_org(org_row_active=org_active, user_org_id=user_org_id)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    if accepted:
        assert (await authenticate_ws_token(token))["user_id"] == "user-123"
        return
    with pytest.raises(WsAuthError) as exc_info:
        await authenticate_ws_token(token)
    assert exc_info.value.code == 4001
    assert exc_info.value.reason == "Organization disabled"


@pytest.mark.parametrize("org_active,user_org_id,accepted", _ORG_MATRIX)
async def test_f368_ws_auth_matches_http_live_identity(org_active, user_org_id, accepted):
    """WS 与 HTTP ``_live_identity`` 对同一份 (用户, 组织) 状态给出同一裁决。"""
    from fastapi import HTTPException as _HTTPException

    from app.core.auth import WsAuthError, _live_identity, authenticate_ws_token

    from tests.test_ws_auth import _make_app_with_session

    _make_app_with_session()
    _assign_org(org_row_active=org_active, user_org_id=user_org_id)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    try:
        http_accepted = (await _live_identity("user-123", {"ver": 0})) is not None
    except _HTTPException:
        http_accepted = False
    try:
        ws_accepted = (await authenticate_ws_token(token))["user_id"] == "user-123"
    except WsAuthError:
        ws_accepted = False
    assert ws_accepted is http_accepted is accepted


async def test_f368_ws_and_collab_handshakes_reject_deactivated_organization():
    from tests.test_ws_auth import _make_app_with_session
    from tests.unit.test_ws_collab_reauth import _SESSION_ID, _USER_ID, _make_collab_app

    app = _make_app_with_session()
    _assign_org(org_row_active=0)
    client = TestClient(app)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", token]):
            pass
    assert (exc_info.value.code, exc_info.value.reason) == (4001, "Organization disabled")

    collab_app, collab_db = _make_collab_app()
    conn = sqlite3.connect(collab_db)
    with conn:
        conn.execute("INSERT INTO organizations (id, is_active) VALUES (7, 0)")
        conn.execute("UPDATE users SET org_id = 7 WHERE id = ?", (_USER_ID,))
    conn.close()
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with TestClient(collab_app).websocket_connect(
            f"/api/v1/ws/collab/{_SESSION_ID}",
            subprotocols=["bearer", create_access_token({"sub": _USER_ID, "role": "viewer"})],
        ):
            pass
    assert (exc_info.value.code, exc_info.value.reason) == (4001, "Organization disabled")


async def test_f368_ws_connection_closes_once_organization_is_deactivated(monkeypatch):
    """握手时组织仍活跃；连接中被停用 → 周期复核必须断开（而非保持到天荒地老）。"""
    import app.api.routes.ws as ws_module
    from tests.test_ws_auth import _make_app_with_session

    app = _make_app_with_session()
    _assign_org(org_row_active=1)
    client = TestClient(app)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    monkeypatch.setattr(ws_module, "_REAUTH_INTERVAL_S", 0.0)  # 下一帧即到期
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/sess-valid", subprotocols=["bearer", token]) as ws:
            ws.send_json({"event": "ping"})
            assert ws.receive_json() == {"event": "pong"}, "组织活跃时连接正常"
            _assign_org(org_row_active=0)
            ws.send_json({"event": "ping"})
            ws.receive_json()  # 停用后不得再应答 pong —— 只能读到 close
    assert exc_info.value.code == 4401


async def test_f368_collab_connection_closes_once_organization_is_deactivated(monkeypatch):
    from app.api.routes import ws_collab as collab_module
    from tests.unit.test_ws_collab_reauth import (
        _SESSION_ID, _USER_ID, _make_collab_app, _receive_hello,
    )

    app, db_path = _make_collab_app()
    conn = sqlite3.connect(db_path)
    with conn:
        conn.execute("INSERT INTO organizations (id, is_active) VALUES (7, 1)")
        conn.execute("UPDATE users SET org_id = 7 WHERE id = ?", (_USER_ID,))
    conn.close()
    monkeypatch.setattr(collab_module, "_REAUTH_INTERVAL_S", 0.0)
    client = TestClient(app)
    token = create_access_token({"sub": _USER_ID, "role": "viewer"})
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(
            f"/api/v1/ws/collab/{_SESSION_ID}", subprotocols=["bearer", token]
        ) as ws:
            assert _receive_hello(ws)["data"]["clientId"], "握手时组织仍活跃"
            conn = sqlite3.connect(db_path)
            with conn:
                conn.execute("UPDATE organizations SET is_active = 0 WHERE id = 7")
            conn.close()
            ws.send_json({"event": "ping"})
            while True:
                frame = json.loads(ws.receive_text())
                assert frame.get("event") != "pong", "组织停用后的帧不得再被当作合法 ping 应答"
    assert exc_info.value.code == 4401


# ── F369：WS 握手拒绝 URL query 里的 JWT ──────────────────────────────────


def _f369_token() -> str:
    return create_access_token({"sub": "user-123", "role": "viewer"})


async def test_f369_query_token_rejected_by_default_before_authentication(monkeypatch):
    import app.api.routes.ws as ws_module
    from app.core.config import settings
    from tests.test_ws_auth import _make_app_with_session

    assert settings.WS_QUERY_TOKEN_REJECT is True, "默认必须开启（F288 同款 fail-closed 默认）"
    app = _make_app_with_session()

    async def _must_not_authenticate(_token):
        raise AssertionError("query 形式的 JWT 不得进入认证（也不得区分其真伪）")

    monkeypatch.setattr(ws_module, "authenticate_ws_token", _must_not_authenticate)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with TestClient(app).websocket_connect(f"/api/v1/ws/sess-valid?token={_f369_token()}"):
            pass
    assert exc_info.value.code == 4001
    assert "URL query" in (exc_info.value.reason or "")


async def test_f369_invalid_query_token_is_rejected_with_the_same_close():
    """拒绝与 token 真伪无关 —— 不构成有效性 oracle。"""
    from tests.test_ws_auth import _make_app_with_session

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with TestClient(_make_app_with_session()).websocket_connect(
            "/api/v1/ws/sess-valid?token=not.a.jwt"
        ):
            pass
    assert exc_info.value.code == 4001
    assert "URL query" in (exc_info.value.reason or "")


async def test_f369_query_token_accepted_when_kill_switch_off(monkeypatch):
    """过渡兼容：显式关闭后旧客户端的 query 形式照常认证。"""
    import app.api.routes.ws as ws_module
    from tests.test_ws_auth import _make_app_with_session

    monkeypatch.setattr(ws_module.settings, "WS_QUERY_TOKEN_REJECT", False)
    with TestClient(_make_app_with_session()).websocket_connect(
        f"/api/v1/ws/sess-valid?token={_f369_token()}"
    ) as ws:
        ws.send_json({"event": "ping"})
        assert ws.receive_json() == {"event": "pong"}


async def test_f369_query_token_still_authenticated_when_kill_switch_off_and_invalid(monkeypatch):
    import app.api.routes.ws as ws_module
    from tests.test_ws_auth import _make_app_with_session

    monkeypatch.setattr(ws_module.settings, "WS_QUERY_TOKEN_REJECT", False)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with TestClient(_make_app_with_session()).websocket_connect(
            "/api/v1/ws/sess-valid?token=invalid_jwt"
        ):
            pass
    assert exc_info.value.code == 4001


async def test_f369_subprotocol_token_wins_over_query():
    """子协议与 query 同时出现时以子协议为准 —— query 里的垃圾不触发拒绝。"""
    from tests.test_ws_auth import _make_app_with_session

    with TestClient(_make_app_with_session()).websocket_connect(
        "/api/v1/ws/sess-valid?token=stale.or.garbage",
        subprotocols=["bearer", _f369_token()],
    ) as ws:
        assert ws.accepted_subprotocol == "bearer"
        ws.send_json({"event": "ping"})
        assert ws.receive_json() == {"event": "pong"}


async def test_f369_auth_frame_wins_over_query():
    """首帧认证同样优先于 query。"""
    from app.core.ws_handshake import AUTH_FRAME_PROTOCOL
    from tests.test_ws_auth import _make_app_with_session

    with TestClient(_make_app_with_session()).websocket_connect(
        "/api/v1/ws/sess-valid?token=stale.or.garbage",
        subprotocols=[AUTH_FRAME_PROTOCOL],
    ) as ws:
        assert ws.accepted_subprotocol == AUTH_FRAME_PROTOCOL
        ws.send_json({"type": "auth", "mode": "bearer", "token": _f369_token()})
        ws.send_json({"event": "ping"})
        assert ws.receive_json() == {"event": "pong"}


def test_f369_legacy_query_form_is_not_offered_to_clients():
    """文档与示例配置不得再把 ``?token=`` 当作可用传法。"""
    from app.core.config import settings

    repo_root = Path(__file__).resolve().parents[2]
    docs = (repo_root / "docs" / "api-docs.md").read_text(encoding="utf-8")
    assert "/api/v1/ws/{session_id}?token=" not in docs
    assert "Sec-WebSocket-Protocol" in docs and "WS_QUERY_TOKEN_REJECT" in docs
    assert "WS_QUERY_TOKEN_REJECT=true" in (repo_root / ".env.example").read_text(encoding="utf-8")
    schema = json.loads(
        (repo_root / "docs" / "platform-v4" / "generated" / "config.schema.json").read_text(encoding="utf-8")
    )
    assert schema["properties"]["WS_QUERY_TOKEN_REJECT"]["default"] is True
    assert schema["properties"]["WS_QUERY_TOKEN_REJECT"]["type"] == "boolean"
    assert settings.WS_QUERY_TOKEN_REJECT is True


# ── F370：lineage 404 不泄露 artifact 存在性 ───────────────────────────────


def _lineage_db() -> Session:
    from app.core.database import Base
    from app.models.project import Artifact, Project

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = Session(engine)
    session.add(Project(id="proj-f370", owner_id="alice", name="p"))
    session.flush()
    session.add(Artifact(id="art-f370", project_id="proj-f370", name="a", artifact_type="layer"))
    session.commit()
    return session


def test_f370_lineage_404_is_identical_for_missing_and_inaccessible_artifacts(monkeypatch):
    from app.api.routes.project import get_artifact_lineage
    from app.services.lineage_service import LineageService

    graphs: list[dict] = []

    def _fake_graph(**kwargs):
        graphs.append(kwargs)
        return {"nodes": [], "edges": []}

    monkeypatch.setattr(LineageService, "get_lineage_graph", _fake_graph)
    db = _lineage_db()

    def _status_and_detail(artifact_id: str, user) -> tuple[int, str]:
        try:
            get_artifact_lineage(artifact_id, db, user)
        except HTTPException as exc:
            return exc.status_code, exc.detail
        raise AssertionError("inaccessible artifact must not resolve to a graph")

    missing = _status_and_detail("art-missing", {"user_id": "alice", "org_id": None})
    foreign = _status_and_detail("art-f370", {"user_id": "bob", "org_id": None})
    anonymous = _status_and_detail("art-f370", None)
    assert missing == foreign == anonymous == (404, "Artifact not found")
    assert graphs == [], "未授权调用不得触发图遍历"
    # 属主照常拿到图，且遍历带 project 过滤（DATA-01）。
    assert get_artifact_lineage("art-f370", db, {"user_id": "alice", "org_id": None}) == {"nodes": [], "edges": []}
    assert graphs == [{"db": db, "artifact_id": "art-f370", "project_id": "proj-f370"}]


# ── F371：restore 的 created_by 所有者语义 ─────────────────────────────────


async def _seed_workspace(sid: str) -> str:
    from app.services.artifact_registry import register_artifact
    from app.services.session_data import session_data_manager

    fc = {
        "type": "FeatureCollection",
        "features": [
            {"geometry": {"type": "Point", "coordinates": [116.4, 39.9]}, "properties": {"name": "a"}},
        ],
    }
    ref = await session_data_manager.store(sid, fc, prefix="geojson")
    await register_artifact(sid, artifact_id=ref, producer_tool="query_osm_poi",
                            artifact_type="poi_feature_set")
    await register_artifact(
        sid, artifact_id="ref:geojson-ghost", producer_tool="kde",
        inputs=[ref], artifact_type="density_surface",
    )
    return ref


@pytest.fixture
def snapshot_service():
    from app.services.workspace.snapshot import (
        get_workspace_snapshot_service, reset_workspace_snapshot_service,
    )

    reset_workspace_snapshot_service()
    yield get_workspace_snapshot_service()
    reset_workspace_snapshot_service()


async def test_f371_restore_requires_matching_creator(snapshot_service):
    from app.services.artifact_registry import list_artifacts

    sid = "r6f371-owner"
    await _seed_workspace(sid)
    snap = await snapshot_service.save_snapshot(sid, owner_id="alice")
    assert snap is not None and snap.created_by == "alice"

    # 他人：按不存在处理，且不得重绑账本（对照 clone/delete 的所有者语义）。
    foreign = await snapshot_service.restore_snapshot(
        sid, snap.snapshot_id, mode="register", owner_id="mallory",
    )
    assert foreign["verification"]["exists"] is False
    assert foreign["error"] == "snapshot not found or unreadable"
    assert "registered" not in foreign
    assert all("restored_from" not in r.metadata for r in await list_artifacts(sid))

    # 属主本人：照常恢复。
    own = await snapshot_service.restore_snapshot(
        sid, snap.snapshot_id, mode="register", owner_id="alice",
    )
    assert own["verification"]["exists"] is True
    assert own["registered"] >= 2


async def test_f371_restore_rejects_legacy_ownerless_snapshot_when_identity_given(snapshot_service):
    sid = "r6f371-legacy"
    await _seed_workspace(sid)
    snap = await snapshot_service.save_snapshot(sid)  # 早期快照：created_by 为空
    assert snap is not None and snap.created_by == ""
    result = await snapshot_service.restore_snapshot(
        sid, snap.snapshot_id, mode="verify", owner_id="alice",
    )
    assert result["verification"]["exists"] is False


async def test_f371_restore_without_identity_keeps_prior_behaviour(snapshot_service):
    """未给出身份的调用方（会话域工具路径，由会话归属鉴权）行为不变。"""
    sid = "r6f371-anon"
    await _seed_workspace(sid)
    snap = await snapshot_service.save_snapshot(sid, owner_id="alice")
    result = await snapshot_service.restore_snapshot(sid, snap.snapshot_id, mode="verify")
    assert result["verification"]["exists"] is True


async def test_f371_restore_route_passes_caller_identity(monkeypatch):
    """路由把认证用户作为 owner_id 传入（与 clone/delete 同款）。"""
    from app.api.routes import project as project_routes

    captured: dict = {}

    class _Svc:
        async def restore_snapshot(self, *args, **kwargs):
            captured.update(args=args, kwargs=kwargs)
            return {"mode": kwargs.get("mode"), "verification": {"exists": True}}

    async def _project(*_a, **_k):
        return object()

    async def _session(*_a, **_k):
        return None

    monkeypatch.setattr(project_routes, "_get_project_for_write_offloaded", _project)
    monkeypatch.setattr(project_routes, "_verify_session_access", _session)
    monkeypatch.setattr(
        "app.services.workspace.snapshot.get_workspace_snapshot_service", lambda: _Svc(),
    )
    result = await project_routes.restore_workspace_snapshot(
        "proj-1", "snap-1",
        project_routes.WorkspaceSnapshotRestoreRequest(session_id="sess-1", mode="verify"),
        user={"user_id": "alice", "org_id": None}, owner_token=None,
    )
    assert result["verification"]["exists"] is True
    assert captured["args"] == ("sess-1", "snap-1")
    assert captured["kwargs"] == {"mode": "verify", "project_id": "proj-1", "owner_id": "alice"}


# ── F406：匿名总量准入串行化 ───────────────────────────────────────────────


def _release_lock_on_txn_end(db, gate: threading.Lock) -> None:
    """事务级 advisory lock 的替身：随 COMMIT / ROLLBACK 释放。"""

    def _release(_session) -> None:
        if gate.locked():
            gate.release()

    event.listen(db.sync_session, "after_commit", _release)
    event.listen(db.sync_session, "after_rollback", _release)


class _SimulatedAdvisoryLock:
    """进程内 ``pg_advisory_xact_lock`` 替身：记录每次获取时是否需要等待。"""

    def __init__(self) -> None:
        self.gate = threading.Lock()
        self.waited: list[bool] = []

    def acquire(self, _key) -> None:
        self.waited.append(self.gate.locked())
        if not self.gate.acquire(timeout=15):
            raise RuntimeError("simulated advisory lock timeout")


@pytest_asyncio.fixture
async def pg_dialect_sqlite(tmp_path, monkeypatch):
    """SQLite 引擎 + 同名 ``pg_advisory_xact_lock`` 函数，方言探测指向 PostgreSQL。

    生产是 PostgreSQL（READ COMMITTED）；这里用 SQL 语句顺序 + 进程内锁替身
    验证同一份加锁代码路径。WAL 模式让等待锁的读不阻塞持有者提交。
    """
    from app.core.database import Base
    from app.services import history_service_async as history

    lock = _SimulatedAdvisoryLock()
    statements: list[tuple[str, object]] = []
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'anon406.db'}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _setup(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()
        dbapi_conn.create_function("pg_advisory_xact_lock", 1, lock.acquire)

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, parameters, _context, _executemany):
        statements.append((statement, parameters))

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(history, "_bind_dialect", lambda db: "postgresql", raising=False)
    yield async_sessionmaker(bind=engine, expire_on_commit=False), lock, statements
    if lock.gate.locked():
        lock.gate.release()
    await engine.dispose()


def _positions(statements: list[tuple[str, object]], needle: str) -> list[int]:
    return [i for i, (sql, _params) in enumerate(statements) if needle in sql]


async def test_f406_anonymous_admission_locks_before_insert_and_count(pg_dialect_sqlite):
    from app.services import history_service_async as history
    from app.services.history_service_async import AsyncHistoryService

    factory, lock, statements = pg_dialect_sqlite
    async with factory() as db:
        _release_lock_on_txn_end(db, lock.gate)
        conv, created = await AsyncHistoryService(db).get_or_create_conversation_with_created(
            "anon-1", user_id=None,
        )
        assert created is True and conv.owner_token
    assert conv.id == "anon-1"

    lock_at = _positions(statements, "pg_advisory_xact_lock")
    assert len(lock_at) == 1, statements
    sql, params = statements[lock_at[0]]
    assert "pg_advisory_xact_lock" in sql
    assert int(params[0]) == history._ANON_ADMISSION_LOCK_KEY
    insert_at = _positions(statements, "INSERT INTO conversations")
    count_at = _positions(statements, "SELECT count(")  # 匿名总量 + owner_token 桶各一次
    assert len(insert_at) == 1 and len(count_at) == 2
    assert lock_at[0] < insert_at[0] < min(count_at), statements


async def test_f406_authenticated_admission_never_takes_the_lock(pg_dialect_sqlite):
    from app.services.history_service_async import AsyncHistoryService

    factory, _lock, statements = pg_dialect_sqlite
    async with factory() as db:
        _conv, created = await AsyncHistoryService(db).get_or_create_conversation_with_created(
            "auth-1", user_id="alice",
        )
        assert created is True
    assert _positions(statements, "pg_advisory_xact_lock") == []
    assert len(_positions(statements, "INSERT INTO conversations")) == 1


async def test_f406_sqlite_dialect_adds_no_lock_statement(tmp_path):
    """SQLite 写者本就互斥（INSERT 先取写锁、COUNT 在同一写事务内）——不加锁。"""
    from app.core.database import Base
    from app.services.history_service_async import AsyncHistoryService

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'anon406-sqlite.db'}")
    statements: list[str] = []
    event.listen(engine.sync_engine, "before_cursor_execute",
                 lambda _c, _cur, sql, _p, _ctx, _m: statements.append(sql))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(bind=engine, expire_on_commit=False)() as db:
        conv, created = await AsyncHistoryService(db).get_or_create_conversation_with_created(
            "anon-sqlite", user_id=None,
        )
        assert created is True and conv.id == "anon-sqlite"
    await engine.dispose()
    assert not any("pg_advisory" in sql for sql in statements)
    assert len(_positions([(s, None) for s in statements], "INSERT INTO conversations")) == 1


async def test_f406_concurrent_anonymous_admissions_are_serialized(pg_dialect_sqlite, monkeypatch):
    """B 的准入（COUNT + INSERT）必须排在 A 提交之后，而不是与 A 的未提交行擦肩而过。"""
    from app.services.history_service_async import AsyncHistoryService

    factory, lock, statements = pg_dialect_sqlite
    async with factory() as db_a, factory() as db_b:
        _release_lock_on_txn_end(db_a, lock.gate)
        _release_lock_on_txn_end(db_b, lock.gate)
        svc_a = AsyncHistoryService(db_a)
        in_critical_section = asyncio.Event()
        real_cap = svc_a._enforce_cap

        async def _slow_cap(*args, **kwargs):
            # A 已取锁并 INSERT，正停在 COUNT 检查处 —— 此刻 B 发起首轮请求。
            in_critical_section.set()
            await asyncio.sleep(0.05)
            return await real_cap(*args, **kwargs)

        monkeypatch.setattr(svc_a, "_enforce_cap", _slow_cap)
        task_a = asyncio.create_task(
            svc_a.get_or_create_conversation_with_created("anon-a", user_id=None))
        await asyncio.wait_for(in_critical_section.wait(), 5)
        task_b = asyncio.create_task(
            AsyncHistoryService(db_b).get_or_create_conversation_with_created("anon-b", user_id=None))
        conv_a, made_a = await asyncio.wait_for(task_a, 15)
        conv_b, made_b = await asyncio.wait_for(task_b, 15)
        assert made_a and made_b and {conv_a.id, conv_b.id} == {"anon-a", "anon-b"}

    assert lock.waited == [False, True], "B 必须在 A 持锁期间等待"
    # B 的锁语句发生在 A 的 INSERT 之后（A 提交释放后 B 才继续）。
    lock_positions = _positions(statements, "pg_advisory_xact_lock")
    insert_positions = _positions(statements, "INSERT INTO conversations")
    assert len(lock_positions) == 2 and len(insert_positions) == 2
    assert lock_positions[0] < insert_positions[0] < lock_positions[1] < insert_positions[1]


async def test_f406_lock_is_reacquired_in_each_retry_transaction(pg_dialect_sqlite, monkeypatch):
    """主键冲突重试进入新事务 —— 旧事务的 advisory lock 已随回滚释放，必须重新获取。"""
    from app.services.history_service_async import AsyncHistoryService

    factory, lock, statements = pg_dialect_sqlite
    async with factory() as db:
        _release_lock_on_txn_end(db, lock.gate)
        svc = AsyncHistoryService(db)
        real_cap = svc._enforce_cap
        calls = {"n": 0}

        async def _conflict_once(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise IntegrityError("INSERT INTO conversations", {}, Exception("duplicate key"))
            return await real_cap(*args, **kwargs)

        monkeypatch.setattr(svc, "_enforce_cap", _conflict_once)
        conv, created = await svc.get_or_create_conversation_with_created("anon-retry", user_id=None)
        assert created is True and conv.id == "anon-retry"
    assert calls["n"] == 2
    assert len(_positions(statements, "pg_advisory_xact_lock")) == 2
    assert lock.waited == [False, False], "回滚必须释放锁，重试不得自锁"



# ── F407：提案批准 (revision, digest) CAS ──────────────────────────────────

SCHOOLS = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "id": f"s{i}",
         "geometry": {"type": "Point", "coordinates": [116.30 + 0.01 * i, 39.90]},
         "properties": {"name": f"学校{i}", "capacity": 500 + i, "score": i * 10}}
        for i in range(4)
    ],
}


@pytest.fixture
def fp_app():
    from app.api.routes import feature_proposals as fp_routes
    from app.services.auth_history_bridge import require_owned_session

    a = FastAPI()
    a.include_router(fp_routes.router, prefix="/api/v1")
    a.dependency_overrides[require_owned_session] = lambda: MagicMock()
    return a


@pytest.fixture
async def fp_client(fp_app):
    async with AsyncClient(transport=ASGITransport(app=fp_app), base_url="http://test") as c:
        yield c


@pytest.fixture
def fp_store(tmp_path: Path, monkeypatch):
    from app.api.routes import feature_proposals as fp_routes
    from app.services import project_artifact_promotion as pap
    from app.services.durable_blob_store import reset_filesystem_blob_store
    from app.services.feature_proposals import store as fp_store_mod

    s = fp_store_mod.ProposalStore(base_dir=tmp_path)
    monkeypatch.setattr(fp_routes.fp_service, "proposal_store", s)
    monkeypatch.setattr("app.services.feature_proposals.service.proposal_store", s)
    monkeypatch.setattr(pap, "content_store_root", lambda: tmp_path / "blobs")
    reset_filesystem_blob_store()
    yield s
    reset_filesystem_blob_store()


def _fp_sid() -> str:
    return f"sess-r6f407-{uuid.uuid4().hex[:8]}"


async def _fp_seed(s: str) -> str:
    from app.services.session_data import session_data_manager

    return await session_data_manager.store(s, SCHOOLS, prefix="geojson")


async def _fp_create(client, s: str, ref: str, ops: list[dict]) -> str:
    resp = await client.post(f"/api/v1/chat/sessions/{s}/feature-proposals", json={
        "ref_id": ref, "submit": True, "ops": ops,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()["proposal_id"]


async def test_f407_approve_conflicts_when_proposal_changes_after_review_read(fp_client, fp_store, monkeypatch):
    """并发 PATCH 在 approve 读完之后、批准写入之前落盘 → typed 409，而非写入旧批准载荷。"""
    from app.services.feature_proposals import service as fp_service
    from app.services.session_data import session_data_manager

    s = _fp_sid()
    ref = await _fp_seed(s)
    pid = await _fp_create(fp_client, s, ref, [
        {"op": "set_fields", "wfids": ["s1"], "fields": {"capacity": 1}},
    ])
    before = await fp_store.get_proposal(s, pid)
    assert (before.status, before.revision) == ("submitted", 1)

    real_report = fp_service._current_report
    raced: list[bool] = []

    async def _report_after_concurrent_patch(session_id, p):
        if not raced:
            raced.append(True)
            await fp_service.update_proposal(
                session_id, p.proposal_id, expected_revision=p.revision,
                ops=[{"op": "set_fields", "wfids": ["s1"], "fields": {"capacity": 999}}],
                actor_kind="user", actor_id="owner",
            )
        return await real_report(session_id, p)

    monkeypatch.setattr(fp_service, "_current_report", _report_after_concurrent_patch)
    decisions = f"/api/v1/chat/sessions/{s}/feature-proposals/{pid}/decisions"

    resp = await fp_client.post(decisions, json={"action": "approve"})
    assert raced == [True]
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "proposal_revision_conflict"
    assert resp.json()["detail"] == {"expected": 1, "current": 2}

    # 没有把旧批准载荷写进新内容：提案仍是 submitted，可基于刷新后的内容重新批准。
    current = await fp_store.get_proposal(s, pid)
    assert (current.status, current.revision, current.approval) == ("submitted", 2, None)

    resp = await fp_client.post(decisions, json={"action": "approve"})
    assert resp.status_code == 200, resp.text
    approved = await fp_store.get_proposal(s, pid)
    assert approved.status == "approved"
    assert approved.approval.approved_digest == approved.candidate_digest
    assert approved.approval.approved_revision == approved.revision == 2

    # 合并不再卡在 approval_invalid，新内容真实落盘。
    resp = await fp_client.post(f"/api/v1/chat/sessions/{s}/feature-proposals/{pid}/merge")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "merged"
    payload = await session_data_manager.get(s, ref)
    props = {f.get("id"): f["properties"] for f in payload.get("geojson", payload)["features"]}
    assert props["s1"]["capacity"] == 999


async def test_f407_other_decisions_do_not_require_digest_cas(fp_client, fp_store):
    """request_changes / withdraw 等不绑定内容的决定不受 CAS 影响。"""
    s = _fp_sid()
    ref = await _fp_seed(s)
    pid = await _fp_create(fp_client, s, ref, [
        {"op": "set_fields", "wfids": ["s1"], "fields": {"capacity": 1}},
    ])
    decisions = f"/api/v1/chat/sessions/{s}/feature-proposals/{pid}/decisions"
    resp = await fp_client.post(decisions, json={"action": "request_changes", "note": "n"})
    assert resp.status_code == 200, resp.text
    resp = await fp_client.post(decisions, json={"action": "withdraw"})
    assert resp.status_code == 200, resp.text
    assert (await fp_store.get_proposal(s, pid)).status == "withdrawn"


async def test_f407_store_digest_cas_rejects_changed_content_at_same_revision(fp_client, fp_store):
    """store 层 digest CAS：即便 revision 未变，候选内容不同也拒绝。"""
    from app.services.feature_proposals.store import ProposalRevisionMismatch

    s = _fp_sid()
    ref = await _fp_seed(s)
    pid = await _fp_create(fp_client, s, ref, [
        {"op": "set_fields", "wfids": ["s1"], "fields": {"capacity": 1}},
    ])
    rec = await fp_store.get_proposal(s, pid)

    def _approve(p):
        p.status = "approved"
        return p

    with pytest.raises(ProposalRevisionMismatch) as exc_info:
        await fp_store.mutate_proposal(
            s, pid, _approve, expected_revision=rec.revision, expected_digest="0" * 64,
        )
    assert exc_info.value.code == "proposal_revision_conflict"
    assert exc_info.value.detail["expected_digest"] == "0" * 64
    assert exc_info.value.detail["current_digest"] == rec.candidate_digest
    assert (await fp_store.get_proposal(s, pid)).status == "submitted", "CAS 失败时 fn 不得执行"

    updated = await fp_store.mutate_proposal(
        s, pid, _approve, expected_revision=rec.revision, expected_digest=rec.candidate_digest,
    )
    assert updated.status == "approved"
