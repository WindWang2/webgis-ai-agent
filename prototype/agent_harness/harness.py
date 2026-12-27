"""Event-sourced Agent Harness for the ZCode-style prototype."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator

from .models import (
    AgentSession,
    AgentTurn,
    PermissionRequest,
    new_id,
)
from .reducer import export_markdown, project_session
from .store import SQLiteStore
from .turn_loop import (
    PermissionGateBypass,
    TurnCancelled,
    TurnContext,
    TurnLoopAdapter,
    permission_covers,
    tool_requires_permission,
)
from .pi_turn_loop import TurnLoopRouter


@dataclass
class _ActiveTurn:
    turn_id: str
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)


class AgentHarness:
    def __init__(
        self,
        store: SQLiteStore,
        turn_loop: TurnLoopAdapter | None = None,
    ) -> None:
        self.store = store
        self.turn_loop: TurnLoopAdapter = turn_loop or TurnLoopRouter()
        self._active_turns: dict[str, _ActiveTurn] = {}
        self._permission_waiters: dict[str, asyncio.Future[str]] = {}

    # ── sessions ──────────────────────────────────────────────────────
    def create_session(
        self,
        *,
        title: str | None = None,
        model: str = "mock-gis-1",
        permission_mode: str = "ask",
        project_id: str | None = "prototype",
        metadata: dict[str, Any] | None = None,
    ) -> AgentSession:
        session = AgentSession(
            id=new_id("sess"),
            title=(title or "新会话").strip()[:120] or "新会话",
            project_id=project_id,
            model=model,
            permission_mode=permission_mode if permission_mode in {"ask", "auto", "plan"} else "ask",
            metadata=metadata or {},
        )
        self.store.create_session(session)
        self.store.append_event(session.id, None, "session.created", session.to_dict())
        return session

    def get_session(self, session_id: str) -> AgentSession | None:
        return self.store.get_session(session_id)

    def list_sessions(
        self, *, include_archived: bool = False, search: str = ""
    ) -> list[AgentSession]:
        return self.store.list_sessions(
            include_archived=include_archived, search=search
        )

    def update_session(self, session_id: str, **fields: Any) -> AgentSession:
        existing = self.store.get_session(session_id)
        if existing is None:
            raise KeyError(f"session not found: {session_id}")
        cleaned = {k: v for k, v in fields.items() if v is not None}
        if "permission_mode" in cleaned and cleaned["permission_mode"] not in {
            "ask",
            "auto",
            "plan",
        }:
            raise ValueError("permission_mode must be ask/auto/plan")
        updated = self.store.update_session(session_id, **cleaned)
        if updated is None:
            raise KeyError(f"session not found: {session_id}")
        self.store.append_event(
            session_id,
            None,
            "session.updated",
            {"fields": sorted(cleaned.keys()), **cleaned},
        )
        return updated

    def get_bundle(self, session_id: str) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise KeyError(f"session not found: {session_id}")
        events = self.store.list_events(session_id)
        projection = project_session(events)
        return {
            "session": session.to_dict(),
            "events": [e.to_dict() for e in events],
            "projection": projection,
            "permissions": [p.to_dict() for p in self.store.list_permissions(session_id)],
        }

    def search_sessions(self, query: str, *, include_archived: bool = False) -> list[AgentSession]:
        return self.list_sessions(include_archived=include_archived, search=query)

    # ── fork / compact / export ───────────────────────────────────────
    def fork_session(
        self,
        session_id: str,
        *,
        from_seq: int | None = None,
        title: str | None = None,
    ) -> AgentSession:
        source = self.store.get_session(session_id)
        if source is None:
            raise KeyError(f"session not found: {session_id}")
        events = self.store.list_events(session_id)
        max_seq = events[-1].seq if events else 0
        seq = max_seq if from_seq is None else int(from_seq)
        if seq < 0 or seq > max_seq:
            raise ValueError(f"from_seq must be between 0 and {max_seq}")
        forked = AgentSession(
            id=new_id("sess"),
            title=(title or f"{source.title} (fork)")[:120],
            project_id=source.project_id,
            parent_session_id=source.id,
            fork_from_seq=seq,
            model=source.model,
            permission_mode=source.permission_mode,
            metadata={**source.metadata, "forked_from": source.id},
        )
        self.store.create_session(forked)
        self.store.copy_events(source.id, forked.id, seq)
        self.store.append_event(
            forked.id,
            None,
            "session.forked",
            {
                "from_session_id": source.id,
                "from_seq": seq,
                "source_title": source.title,
            },
        )
        return forked

    def compact_session(self, session_id: str) -> dict[str, Any]:
        session = self.store.get_session(session_id)
        if session is None:
            raise KeyError(f"session not found: {session_id}")
        events = self.store.list_events(session_id)
        projection = project_session(events)
        messages = projection.get("messages", [])
        tools = projection.get("tools", [])
        artifacts = projection.get("artifacts", [])
        plan_steps = projection.get("plan", {}).get("steps", [])
        done = sum(1 for s in plan_steps if s.get("status") == "done")
        summary = (
            f"已压缩 {len(messages)} 条消息、{len(tools)} 次工具调用、"
            f"{len(artifacts)} 个产物；计划完成 {done}/{len(plan_steps)}。"
        )
        event = self.store.append_event(
            session_id,
            None,
            "session.compacted",
            {
                "summary": summary,
                "event_count": len(events),
                "until_seq": events[-1].seq if events else 0,
            },
        )
        self.store.append_event(
            session_id,
            None,
            "context.updated",
            {
                "used_tokens": 512,
                "max_tokens": 128000,
                "percent": 0.4,
                "compacted": True,
            },
        )
        return event.to_dict()

    def export_markdown(self, session_id: str) -> str:
        session = self.store.get_session(session_id)
        if session is None:
            raise KeyError(f"session not found: {session_id}")
        events = self.store.list_events(session_id)
        return export_markdown(session, events, project_session(events))

    # ── permissions ───────────────────────────────────────────────────
    def _notify_permission(self, permission_id: str, decision: str) -> None:
        fut = self._permission_waiters.get(permission_id)
        if fut is None or fut.done():
            return
        loop = fut.get_loop()

        def _set() -> None:
            if not fut.done():
                fut.set_result(decision)

        try:
            if loop.is_running():
                loop.call_soon_threadsafe(_set)
            else:
                _set()
        except RuntimeError:
            pass

    def resolve_permission(self, permission_id: str, decision: str) -> PermissionRequest:
        if decision not in {"approved", "denied"}:
            raise ValueError("decision must be approved or denied")
        current = self.store.get_permission(permission_id)
        if current is None:
            raise KeyError(f"permission not found: {permission_id}")
        if current.status != "pending":
            return current
        updated = self.store.decide_permission(permission_id, decision)
        if updated is None:
            raise KeyError(f"permission not found: {permission_id}")
        self._notify_permission(permission_id, decision)
        return updated

    async def _wait_permission(
        self, permission_id: str, cancel_event: asyncio.Event
    ) -> str:
        current = self.store.get_permission(permission_id)
        if current is not None and current.status != "pending":
            return current.decision or "denied"
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._permission_waiters[permission_id] = fut
        try:
            # Re-check after registering to close the resolve-before-wait race.
            current = self.store.get_permission(permission_id)
            if current is not None and current.status != "pending":
                return current.decision or "denied"
            cancel_task = loop.create_task(cancel_event.wait())
            try:
                done, _pending = await asyncio.wait(
                    {fut, cancel_task}, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                cancel_task.cancel()
            if fut in done:
                return fut.result()
            raise TurnCancelled()
        finally:
            if self._permission_waiters.get(permission_id) is fut:
                self._permission_waiters.pop(permission_id, None)

    # ── turn streaming ────────────────────────────────────────────────
    async def stream_turn(
        self, session_id: str, user_input: str
    ) -> AsyncGenerator[dict[str, Any], None]:
        """F322：带外层清理兜底的公开流式入口。

        ``_stream_turn_impl`` 的首个事件 yield 位于其内部 try 之外；若调用方消费到
        首个 ``turn.started`` / ``user.message`` 事件后立即 ``aclose()``（HTTP 客户端
        收到首个 SSE chunk 即断开），GeneratorExit 落不到内部 finally。外层包装
        保证无论关闭发生在哪个 yield 点，本次生成注册的 active turn 都被移除，
        且未落终态的 DB turn 行落为 ``cancelled``（不会误删其它并发 turn 登记）。
        """
        before_active = self._active_turns.get(session_id)
        gen = self._stream_turn_impl(session_id, user_input)
        try:
            async for event in gen:
                yield event
        finally:
            try:
                await gen.aclose()
            except Exception:  # noqa: BLE001 — 清理阶段不掩盖原异常
                pass
            leaked = self._active_turns.get(session_id)
            if leaked is not None and leaked is not before_active:
                # 内部 try 的 finally 正常执行时会先移除登记；走到这里说明关闭发生在
                # 内部首个 try 之外（前两个 yield 之一），由外层补做清理与落账。
                self._active_turns.pop(session_id, None)
                try:
                    cancel_ev = self.store.append_event(
                        session_id, leaked.turn_id, "turn.cancelled",
                        {"turn_id": leaked.turn_id, "reason": "client_closed"},
                    )
                    self.store.update_turn(
                        leaked.turn_id, status="cancelled", ended_at=cancel_ev.created_at
                    )
                except Exception:  # noqa: BLE001
                    pass

    async def _stream_turn_impl(
        self, session_id: str, user_input: str
    ) -> AsyncGenerator[dict[str, Any], None]:
        session = self.store.get_session(session_id)
        if session is None:
            raise KeyError(f"session not found: {session_id}")
        if session_id in self._active_turns:
            raise RuntimeError("session already has an active turn")
        text = user_input.strip()
        if not text:
            raise ValueError("message is required")
        # First message auto-titles a fresh session (ZCode-style session list).
        if session.title in {"新会话", "New session"}:
            prior = self.store.list_events(session_id)
            if not any(e.type == "user.message" for e in prior):
                updated = self.store.update_session(session_id, title=text[:40])
                if updated is not None:
                    session = updated
                    self.store.append_event(
                        session_id,
                        None,
                        "session.updated",
                        {"title": session.title},
                    )

        turn_id = new_id("turn")
        turn = AgentTurn(
            id=turn_id,
            session_id=session_id,
            status="running",
            user_input=text,
        )
        self.store.create_turn(turn)
        active = _ActiveTurn(turn_id=turn_id)
        self._active_turns[session_id] = active

        started = self.store.append_event(
            session_id,
            turn_id,
            "turn.started",
            {
                "turn_id": turn_id,
                "model": session.model,
                "permission_mode": session.permission_mode,
            },
        )
        yield started.to_dict()
        user_ev = self.store.append_event(
            session_id, turn_id, "user.message", {"text": text}
        )
        yield user_ev.to_dict()

        prior_events = [
            e for e in self.store.list_events(session_id) if e.turn_id != turn_id
        ]
        prior_projection = project_session(prior_events)
        ctx = TurnContext(
            session=session,
            turn_id=turn_id,
            user_input=text,
            cancel_event=active.cancel_event,
            model=session.model,
            permission_mode=session.permission_mode,
            map_layers=prior_projection.get("map_layers", []),
            recent_messages=prior_projection.get("messages", [])[-8:],
        )
        agen = self.turn_loop.run_turn(ctx)
        send_value: str | None = None
        usage: dict[str, Any] = {}
        # F380：集中权限闸——有副作用的 tool.call 必须对应本轮一次已批准的
        # permission.requested；map.layer.updated / artifact.created 只能跟在获批的
        # 副作用调用之后。此前闸只挂在 permission.requested 分支，适配器漏发该事件
        # 就能绕过审批；现在 ask/plan 模式下漏发即 fail-closed（整轮 failed、不落任何
        # 副作用事件），auto 模式按定义免审批。
        approved_calls: dict[str, int] = {}
        side_effects_armed = False
        gate_enforced = session.permission_mode != "auto"
        try:
            while True:
                try:
                    draft = await agen.asend(send_value)
                except StopAsyncIteration:
                    break
                send_value = None
                if draft.type == "permission.requested":
                    payload = dict(draft.payload)
                    permission_id = str(payload.get("id") or new_id("perm"))
                    payload["id"] = permission_id
                    payload["turn_id"] = turn_id
                    permission = PermissionRequest(
                        id=permission_id,
                        session_id=session_id,
                        turn_id=turn_id,
                        tool=str(payload.get("tool") or ""),
                        args=payload.get("args") if isinstance(payload.get("args"), dict) else {},
                        risk=str(payload.get("risk") or "medium"),
                        reason=str(payload.get("reason") or ""),
                    )
                    self.store.create_permission(permission)
                    req_ev = self.store.append_event(
                        session_id, turn_id, "permission.requested", payload
                    )
                    yield req_ev.to_dict()
                    if session.permission_mode == "auto":
                        decision = "approved"
                        self.store.decide_permission(permission_id, decision)
                    elif session.permission_mode == "plan":
                        decision = "denied"
                        self.store.decide_permission(permission_id, decision)
                    else:
                        decision = await self._wait_permission(
                            permission_id, active.cancel_event
                        )
                    decided_ev = self.store.append_event(
                        session_id,
                        turn_id,
                        "permission.decided",
                        {
                            "id": permission_id,
                            "decision": decision,
                            "tool": permission.tool,
                        },
                    )
                    yield decided_ev.to_dict()
                    send_value = decision
                    if decision == "approved":
                        for covered in permission_covers(permission.tool):
                            approved_calls[covered] = approved_calls.get(covered, 0) + 1
                    continue

                if draft.type == "tool.call":
                    tool_name = str(draft.payload.get("name") or "")
                    if gate_enforced and tool_requires_permission(tool_name):
                        if approved_calls.get(tool_name, 0) <= 0:
                            raise PermissionGateBypass(
                                f"工具 {tool_name!r} 未经审批即请求执行（缺少已批准的 permission.requested）"
                            )
                        approved_calls[tool_name] -= 1
                        side_effects_armed = True
                elif draft.type in {"map.layer.updated", "artifact.created"}:
                    if gate_enforced and not side_effects_armed:
                        raise PermissionGateBypass(
                            f"{draft.type} 只能跟在已批准的副作用工具调用之后"
                        )

                if draft.type == "subagent.started":
                    payload = dict(draft.payload)
                    child_id = str(payload.get("child_session_id") or new_id("sess"))
                    payload["child_session_id"] = child_id
                    if self.store.get_session(child_id) is None:
                        child = AgentSession(
                            id=child_id,
                            title=f"Subagent · {payload.get('role', 'subagent')}",
                            project_id=session.project_id,
                            parent_session_id=session_id,
                            model=session.model,
                            permission_mode="plan",
                            metadata={
                                "kind": "subagent",
                                "role": payload.get("role"),
                                "task": payload.get("task"),
                            },
                        )
                        self.store.create_session(child)
                        self.store.append_event(
                            child_id, None, "session.created", child.to_dict()
                        )
                        self.store.append_event(
                            child_id,
                            None,
                            "user.message",
                            {"text": str(payload.get("task") or "")},
                        )
                    ev = self.store.append_event(
                        session_id, turn_id, draft.type, payload
                    )
                    yield ev.to_dict()
                    continue

                if draft.type == "usage.updated":
                    usage = dict(draft.payload)
                ev = self.store.append_event(
                    session_id, turn_id, draft.type, draft.payload
                )
                yield ev.to_dict()

            done_ev = self.store.append_event(
                session_id,
                turn_id,
                "turn.completed",
                {"turn_id": turn_id, "usage": usage},
            )
            self.store.update_turn(
                turn_id,
                status="completed",
                ended_at=done_ev.created_at,
                usage=usage,
            )
            yield done_ev.to_dict()
        except TurnCancelled:
            cancel_ev = self.store.append_event(
                session_id,
                turn_id,
                "turn.cancelled",
                {"turn_id": turn_id},
            )
            self.store.update_turn(
                turn_id, status="cancelled", ended_at=cancel_ev.created_at
            )
            yield cancel_ev.to_dict()
        except asyncio.CancelledError:
            # Client disconnected / stream closed: keep the persisted turn
            # honest and let the generator unwind.
            self.store.append_event(
                session_id, turn_id, "turn.cancelled", {"turn_id": turn_id, "reason": "client_closed"}
            )
            self.store.update_turn(turn_id, status="cancelled", ended_at=None)
            raise
        except Exception as exc:  # noqa: BLE001 - surface adapter failures as turn.failed
            fail_ev = self.store.append_event(
                session_id,
                turn_id,
                "turn.failed",
                {"turn_id": turn_id, "error": str(exc)[:500]},
            )
            self.store.update_turn(
                turn_id,
                status="failed",
                ended_at=fail_ev.created_at,
                error=str(exc)[:500],
            )
            yield fail_ev.to_dict()
        finally:
            try:
                await agen.aclose()
            except Exception:  # noqa: BLE001
                pass
            current = self._active_turns.get(session_id)
            if current is active:
                self._active_turns.pop(session_id, None)
            # If the stream was closed before a terminal event, CancelledError
            # above already persisted turn.cancelled; nothing else to do here.

    def cancel_turn(self, session_id: str) -> bool:
        active = self._active_turns.get(session_id)
        if active is None:
            return False
        active.cancel_event.set()
        return True

    @property
    def active_turn_id(self) -> dict[str, str]:
        return {sid: active.turn_id for sid, active in self._active_turns.items()}
