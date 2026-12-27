"""SQLite persistence for the prototype Agent Harness.

Uses only the Python standard library. The production harness will reuse the
same interfaces with the project's existing database/session infrastructure.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .models import (
    AgentEvent,
    AgentSession,
    AgentTurn,
    PermissionRequest,
    now_iso,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    project_id TEXT,
    parent_session_id TEXT,
    fork_from_seq INTEGER,
    status TEXT NOT NULL DEFAULT 'idle',
    model TEXT NOT NULL,
    permission_mode TEXT NOT NULL DEFAULT 'ask',
    pinned INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    status TEXT NOT NULL,
    user_input TEXT NOT NULL,
    created_at TEXT NOT NULL,
    ended_at TEXT,
    error TEXT,
    usage_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, created_at);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn_id TEXT,
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(session_id, seq),
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_events_session_seq ON events(session_id, seq);

CREATE TABLE IF NOT EXISTS permissions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    risk TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    decision TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_permissions_session ON permissions(session_id, created_at);
"""


class SQLiteStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── sessions ──────────────────────────────────────────────────────
    def create_session(self, session: AgentSession) -> AgentSession:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO sessions
                   (id, title, project_id, parent_session_id, fork_from_seq,
                    status, model, permission_mode, pinned, archived,
                    created_at, updated_at, metadata_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.id,
                    session.title,
                    session.project_id,
                    session.parent_session_id,
                    session.fork_from_seq,
                    session.status,
                    session.model,
                    session.permission_mode,
                    int(session.pinned),
                    int(session.archived),
                    session.created_at,
                    session.updated_at,
                    json.dumps(session.metadata, ensure_ascii=False),
                ),
            )
        return session

    def _row_to_session(self, row: sqlite3.Row) -> AgentSession:
        return AgentSession(
            id=row["id"],
            title=row["title"],
            project_id=row["project_id"],
            parent_session_id=row["parent_session_id"],
            fork_from_seq=row["fork_from_seq"],
            status=row["status"],
            model=row["model"],
            permission_mode=row["permission_mode"],
            pinned=bool(row["pinned"]),
            archived=bool(row["archived"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def get_session(self, session_id: str) -> AgentSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return self._row_to_session(row) if row else None

    def list_sessions(
        self,
        *,
        include_archived: bool = False,
        search: str = "",
        limit: int = 100,
    ) -> list[AgentSession]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_archived:
            clauses.append("archived = 0")
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append(
                """(title LIKE ? OR id LIKE ? OR id IN (
                    SELECT session_id FROM events WHERE payload_json LIKE ?
                ))"""
            )
            params.extend([like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT * FROM sessions {where}
                    ORDER BY pinned DESC, updated_at DESC LIMIT ?""",
                params,
            ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def update_session(self, session_id: str, **fields: Any) -> AgentSession | None:
        allowed = {
            "title",
            "project_id",
            "status",
            "model",
            "permission_mode",
            "pinned",
            "archived",
            "metadata",
        }
        updates: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "pinned" or key == "archived":
                value = int(bool(value))
            elif key == "metadata":
                key = "metadata_json"
                value = json.dumps(value or {}, ensure_ascii=False)
            updates.append(f"{key} = ?")
            params.append(value)
        updates.append("updated_at = ?")
        params.append(now_iso())
        params.append(session_id)
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE sessions SET {', '.join(updates)} WHERE id = ?", params
            )
        return self.get_session(session_id)

    # ── events ────────────────────────────────────────────────────────
    def append_event(
        self,
        session_id: str,
        turn_id: str | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> AgentEvent:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            seq = int(row["max_seq"]) + 1
            created_at = now_iso()
            cur = self._conn.execute(
                """INSERT INTO events
                   (session_id, turn_id, seq, type, payload_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    turn_id,
                    seq,
                    event_type,
                    json.dumps(payload, ensure_ascii=False, default=str),
                    created_at,
                ),
            )
            self._conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (created_at, session_id),
            )
            event_id = int(cur.lastrowid)
        return AgentEvent(
            id=event_id,
            session_id=session_id,
            turn_id=turn_id,
            seq=seq,
            type=event_type,
            payload=payload,
            created_at=created_at,
        )

    def _row_to_event(self, row: sqlite3.Row) -> AgentEvent:
        return AgentEvent(
            id=int(row["id"]),
            session_id=row["session_id"],
            turn_id=row["turn_id"],
            seq=int(row["seq"]),
            type=row["type"],
            payload=json.loads(row["payload_json"] or "{}"),
            created_at=row["created_at"],
        )

    def list_events(
        self, session_id: str, *, after_seq: int = 0, limit: int | None = None
    ) -> list[AgentEvent]:
        sql = (
            "SELECT * FROM events WHERE session_id = ? AND seq > ? "
            "ORDER BY seq ASC"
        )
        params: list[Any] = [session_id, after_seq]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_event(r) for r in rows]

    def copy_events(
        self, source_session_id: str, target_session_id: str, up_to_seq: int
    ) -> list[AgentEvent]:
        copied: list[AgentEvent] = []
        with self._lock, self._conn:
            rows = self._conn.execute(
                """SELECT * FROM events WHERE session_id = ? AND seq <= ?
                   ORDER BY seq ASC""",
                (source_session_id, up_to_seq),
            ).fetchall()
            for row in rows:
                self._conn.execute(
                    """INSERT INTO events
                       (session_id, turn_id, seq, type, payload_json, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        target_session_id,
                        row["turn_id"],
                        row["seq"],
                        row["type"],
                        row["payload_json"],
                        row["created_at"],
                    ),
                )
                copied.append(self._row_to_event(row))
        return copied

    # ── turns ─────────────────────────────────────────────────────────
    def create_turn(self, turn: AgentTurn) -> AgentTurn:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO turns
                   (id, session_id, status, user_input, created_at, ended_at, error, usage_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    turn.id,
                    turn.session_id,
                    turn.status,
                    turn.user_input,
                    turn.created_at,
                    turn.ended_at,
                    turn.error,
                    json.dumps(turn.usage, ensure_ascii=False),
                ),
            )
        return turn

    def update_turn(self, turn_id: str, **fields: Any) -> AgentTurn | None:
        allowed = {"status", "ended_at", "error", "usage"}
        updates: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "usage":
                key = "usage_json"
                value = json.dumps(value or {}, ensure_ascii=False)
            updates.append(f"{key} = ?")
            params.append(value)
        if not updates:
            return None
        params.append(turn_id)
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE turns SET {', '.join(updates)} WHERE id = ?", params
            )
            row = self._conn.execute(
                "SELECT * FROM turns WHERE id = ?", (turn_id,)
            ).fetchone()
        return self._row_to_turn(row) if row else None

    def _row_to_turn(self, row: sqlite3.Row) -> AgentTurn:
        return AgentTurn(
            id=row["id"],
            session_id=row["session_id"],
            status=row["status"],
            user_input=row["user_input"],
            created_at=row["created_at"],
            ended_at=row["ended_at"],
            error=row["error"],
            usage=json.loads(row["usage_json"] or "{}"),
        )

    def get_turn(self, turn_id: str) -> AgentTurn | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM turns WHERE id = ?", (turn_id,)
            ).fetchone()
        return self._row_to_turn(row) if row else None

    # ── permissions ───────────────────────────────────────────────────
    def create_permission(self, permission: PermissionRequest) -> PermissionRequest:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO permissions
                   (id, session_id, turn_id, tool, args_json, risk, reason,
                    status, decision, created_at, decided_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    permission.id,
                    permission.session_id,
                    permission.turn_id,
                    permission.tool,
                    json.dumps(permission.args, ensure_ascii=False, default=str),
                    permission.risk,
                    permission.reason,
                    permission.status,
                    permission.decision,
                    permission.created_at,
                    permission.decided_at,
                ),
            )
        return permission

    def _row_to_permission(self, row: sqlite3.Row) -> PermissionRequest:
        return PermissionRequest(
            id=row["id"],
            session_id=row["session_id"],
            turn_id=row["turn_id"],
            tool=row["tool"],
            args=json.loads(row["args_json"] or "{}"),
            risk=row["risk"],
            reason=row["reason"],
            status=row["status"],
            decision=row["decision"],
            created_at=row["created_at"],
            decided_at=row["decided_at"],
        )

    def get_permission(self, permission_id: str) -> PermissionRequest | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM permissions WHERE id = ?", (permission_id,)
            ).fetchone()
        return self._row_to_permission(row) if row else None

    def decide_permission(
        self, permission_id: str, decision: str
    ) -> PermissionRequest | None:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM permissions WHERE id = ?", (permission_id,)
            ).fetchone()
            if not row or row["status"] != "pending":
                return self._row_to_permission(row) if row else None
            decided_at = now_iso()
            self._conn.execute(
                """UPDATE permissions SET status = ?, decision = ?, decided_at = ?
                   WHERE id = ? AND status = 'pending'""",
                (decision, decision, decided_at, permission_id),
            )
            row = self._conn.execute(
                "SELECT * FROM permissions WHERE id = ?", (permission_id,)
            ).fetchone()
        return self._row_to_permission(row) if row else None

    def list_permissions(self, session_id: str) -> list[PermissionRequest]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM permissions WHERE session_id = ? ORDER BY created_at",
                (session_id,),
            ).fetchall()
        return [self._row_to_permission(r) for r in rows]

    # ── helpers ───────────────────────────────────────────────────────
    def count_events(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM events WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row["n"])

    def iter_all_sessions(self) -> Iterable[AgentSession]:
        return iter(self.list_sessions(include_archived=True, limit=10_000))
