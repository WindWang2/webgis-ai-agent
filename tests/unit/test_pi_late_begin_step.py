"""#2335 / F-RT-02: begin_step must not mark a successor SessionPlan running.

Late-callback detection happens before plan accounting. begin_step uses the
snapshotted trusted_entry.turn_id / verifiedTurnId, never a later live
active_turn_correlation read.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.agent_pi_bridge as bridge
from app.services.tool_dispatch_service import ToolDispatchResult
from app.tools.registry import ToolRegistry


def _register_probe(monkeypatch, name: str = "begin_step_probe"):
    registry = ToolRegistry()

    async def probe():
        return {"success": True}

    registry.register(tier=1, name=name, description="begin_step probe", func=probe)
    monkeypatch.setattr(bridge, "get_tool_registry", lambda: registry)
    return registry


def _ok_service(monkeypatch):
    async def dispatch(tc, sid, executed):
        return ToolDispatchResult("ok", "ok", {}, None, {"success": True}, None)

    monkeypatch.setattr(
        bridge, "_get_shared_dispatch_service",
        lambda: SimpleNamespace(dispatch=dispatch),
    )


def _install_runtime(monkeypatch):
    runtime = SimpleNamespace(begin_step=AsyncMock())
    monkeypatch.setattr(
        "app.services.harness_kernel.get_runtime", lambda sid: runtime,
    )
    return runtime


@pytest.mark.asyncio
async def test_late_callback_skips_begin_step(monkeypatch):
    """Verified turn is no longer the table entry at callback entry.
    begin_step and ensure_session_plan_slot must not run against the successor.
    """
    _register_probe(monkeypatch)
    _ok_service(monkeypatch)
    runtime = _install_runtime(monkeypatch)
    slot = AsyncMock()
    monkeypatch.setattr(
        "app.services.session_plan.ensure_session_plan_slot", slot,
    )

    sid = "sess-late-begin"
    monkeypatch.setitem(bridge._active_turns, sid, bridge._ActiveTurnEntry(
        session_id=sid, turn_id="turn-successor", token=None, run_id="run-new",
    ))
    try:
        resp = await bridge.dispatch_tool(bridge.PiToolRequest(
            toolCallId="tc-late-begin",
            name="begin_step_probe",
            sessionId=sid,
            verifiedTurnId="turn-old",
        ))
    finally:
        bridge._active_turns.pop(sid, None)

    assert resp.isError is False
    runtime.begin_step.assert_not_awaited()
    runtime.begin_step.assert_not_called()
    slot.assert_not_awaited()
    slot.assert_not_called()


@pytest.mark.asyncio
async def test_begin_step_uses_snapshotted_turn_id_not_live_correlation(monkeypatch):
    """While this turn is still the table entry, begin_step must receive the
    snapshotted trusted_entry.turn_id, even if a later live
    active_turn_correlation read would return a successor id (the bug).
    """
    _register_probe(monkeypatch)
    _ok_service(monkeypatch)
    runtime = _install_runtime(monkeypatch)
    monkeypatch.setattr(
        "app.services.session_plan.ensure_session_plan_slot", AsyncMock(),
    )

    sid = "sess-snap-begin"
    entry = bridge._ActiveTurnEntry(
        session_id=sid, turn_id="turn-old", token=None, run_id="run-old",
    )
    monkeypatch.setitem(bridge._active_turns, sid, entry)

    real_corr = bridge.active_turn_correlation

    def live_would_return_successor(session_id=None):
        # After the snapshot, a naive live read returns the successor.
        # get_active_turn_entry still reports turn-old (still current).
        if session_id == sid:
            return "turn-successor", "run-new", sid
        return real_corr(session_id)

    monkeypatch.setattr(bridge, "active_turn_correlation", live_would_return_successor)
    try:
        resp = await bridge.dispatch_tool(bridge.PiToolRequest(
            toolCallId="tc-snap-begin",
            name="begin_step_probe",
            sessionId=sid,
            verifiedTurnId="turn-old",
        ))
    finally:
        bridge._active_turns.pop(sid, None)

    assert resp.isError is False
    runtime.begin_step.assert_awaited()
    kwargs = runtime.begin_step.await_args.kwargs
    assert kwargs["turn_id"] == "turn-old"
    assert kwargs["tool_name"] == "begin_step_probe"
    assert kwargs["tool_call_id"] == "tc-snap-begin"
    assert kwargs["host"] == "pi"


@pytest.mark.asyncio
async def test_successor_during_slot_open_skips_begin_step(monkeypatch):
    """If a successor turn registers during ensure_session_plan_slot (the
    await window before accounting), begin_step must be skipped so the
    successor SessionPlan is not marked running.
    """
    _register_probe(monkeypatch)
    _ok_service(monkeypatch)
    runtime = _install_runtime(monkeypatch)

    sid = "sess-handoff-begin"
    monkeypatch.setitem(bridge._active_turns, sid, bridge._ActiveTurnEntry(
        session_id=sid, turn_id="turn-old", token=None, run_id="run-old",
    ))

    async def slot_opens_and_successor_registers(session_id):
        bridge._active_turns[session_id] = bridge._ActiveTurnEntry(
            session_id=session_id, turn_id="turn-successor",
            token=None, run_id="run-new",
        )
        return MagicMock()

    monkeypatch.setattr(
        "app.services.session_plan.ensure_session_plan_slot",
        slot_opens_and_successor_registers,
    )
    try:
        resp = await bridge.dispatch_tool(bridge.PiToolRequest(
            toolCallId="tc-handoff-begin",
            name="begin_step_probe",
            sessionId=sid,
            verifiedTurnId="turn-old",
        ))
    finally:
        bridge._active_turns.pop(sid, None)

    assert resp.isError is False
    runtime.begin_step.assert_not_awaited()
    runtime.begin_step.assert_not_called()
