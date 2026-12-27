"""Domain objects for the prototype Agent Harness.

The model is deliberately small but event-sourced: every UI-visible fact is an
``AgentEvent`` appended to a session log. Sessions/turns/permissions are indexed
rows for querying, while the transcript is rebuilt by replaying events.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
import uuid


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


PermissionMode = Literal["ask", "auto", "plan"]
PermissionDecision = Literal["approved", "denied"]


@dataclass(slots=True)
class AgentEvent:
    id: int | None
    session_id: str
    turn_id: str | None
    seq: int
    type: str
    payload: dict[str, Any]
    created_at: str = field(default_factory=now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "seq": self.seq,
            "type": self.type,
            "payload": self.payload,
            "created_at": self.created_at,
        }


@dataclass(slots=True)
class AgentSession:
    id: str
    title: str
    project_id: str | None = None
    parent_session_id: str | None = None
    fork_from_seq: int | None = None
    status: str = "idle"
    model: str = "mock-gis-1"
    permission_mode: PermissionMode = "ask"
    pinned: bool = False
    archived: bool = False
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "project_id": self.project_id,
            "parent_session_id": self.parent_session_id,
            "fork_from_seq": self.fork_from_seq,
            "status": self.status,
            "model": self.model,
            "permission_mode": self.permission_mode,
            "pinned": self.pinned,
            "archived": self.archived,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class AgentTurn:
    id: str
    session_id: str
    status: str
    user_input: str
    created_at: str = field(default_factory=now_iso)
    ended_at: str | None = None
    error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "status": self.status,
            "user_input": self.user_input,
            "created_at": self.created_at,
            "ended_at": self.ended_at,
            "error": self.error,
            "usage": self.usage,
        }


@dataclass(slots=True)
class PermissionRequest:
    id: str
    session_id: str
    turn_id: str
    tool: str
    args: dict[str, Any]
    risk: str = "medium"
    reason: str = ""
    status: str = "pending"
    decision: str | None = None
    created_at: str = field(default_factory=now_iso)
    decided_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "tool": self.tool,
            "args": self.args,
            "risk": self.risk,
            "reason": self.reason,
            "status": self.status,
            "decision": self.decision,
            "created_at": self.created_at,
            "decided_at": self.decided_at,
        }


@dataclass(slots=True)
class EventDraft:
    """An event produced by a TurnLoopAdapter before persistence."""

    type: str
    payload: dict[str, Any] = field(default_factory=dict)
