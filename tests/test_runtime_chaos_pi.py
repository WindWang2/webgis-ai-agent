"""Runtime-chaos hardening tests for the Pi bridge / RPC client (WP-PI).

Covers five defects, one test class each:

  - F5:  ``PiBridge.abort(session_id=...)`` must not kill a DIFFERENT
    session's in-flight turn on the singleton bridge.
  - F10: the stall-timeout path (``PI_EVENT_STREAM_TIMEOUT``) must send the
    abort RPC, not just yield error+done while Pi keeps executing tools.
  - F19: ``PiRpcClient.request`` must drop its ``_pending_requests`` entry
    when the caller is cancelled (previously only TimeoutError/BrokenPipeError
    popped it).
  - F24: the Pi HTTP-callback ``dispatch_tool`` must run under the active
    turn's ``CancellationToken`` so checkpoint()-cooperative tools stop when
    the turn is aborted.
  - G:   a mid-stream Pi subprocess death must fast-fail the turn via the
    public ``process_died_event`` (error + done, no abort RPC — the reader
    already failed pending futures), not park on heartbeat silence for the
    180s stall budget.

Deterministic: fake RPC clients with asyncio.Queue event streams, Event
barriers, and tiny patched timeout constants (no wall-clock-dependent
assertions).
"""
from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app import agent_pi_bridge as bridge_mod
from app.agent_pi_bridge import PiBridge, PiToolRequest, dispatch_tool
from app.services.chat.pi_rpc_client import PiRpcClient
from app.services.jobs.cancellation import (
    checkpoint,
    current_token,
)
from app.services.tool_dispatch_service import ToolDispatchResult
from tests.fixtures.pi_mocks import make_token_event


# ── shared fakes ─────────────────────────────────────────────────────


def _make_rpc(seed_events: list[dict] | None = None) -> MagicMock:
    """MagicMock PiRpcClient: ``prompt`` seeds events; control-plane writes
    (clear_queue/abort) go through the real G22-P1 ``issue``/``collect``
    write/response phase contract.

    No ``agent_end`` is seeded unless asked, so the turn parks awaiting the
    next event — the mid-turn state every chaos test here needs.
    """
    from app.services.chat.pi_rpc_client import IssuedRequest

    rpc = MagicMock()
    rpc.events = asyncio.Queue()
    rpc.start = AsyncMock()
    rpc.stop = AsyncMock()
    rpc.process_died = False
    rpc.fail_all_pending = MagicMock()
    rpc.fail_pending_ids = MagicMock()
    rpc.pending_request_ids = MagicMock(return_value=set())
    commands: list[str] = []
    rpc.commands = commands

    async def _request(cmd: str, data: dict | None = None):
        commands.append(cmd)
        if cmd == "prompt":
            for ev in seed_events or []:
                await rpc.events.put(ev)
            return {"ok": True}
        if cmd == "abort":
            return {"ok": True}
        return {}

    async def _issue(cmd: str, data: dict | None = None) -> IssuedRequest:
        # 写相位：只登记 future（响应下一事件循环 tick 到达），由 collect 收割。
        commands.append(cmd)
        fut = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(fut.set_result, {"ok": True})
        return IssuedRequest(id=f"stub-{len(commands)}", command=cmd, future=fut)

    async def _collect(issued: IssuedRequest, command: str | None = None):
        return await issued.future

    rpc.request = AsyncMock(side_effect=_request)
    rpc.issue = AsyncMock(side_effect=_issue)
    rpc.collect = AsyncMock(side_effect=_collect)
    return rpc


def _rpc_commands(rpc: MagicMock) -> list[str]:
    """Every RPC command written to the vendor, both request() and the
    G22-P1 issue() control-plane path (clear_queue/abort)."""
    return list(rpc.commands)


@pytest.fixture(autouse=True)
def _clean_bridge_state():
    # 在飞 turn 表是进程级状态：本模块有测试往里栽「后来的 owner」条目
    # （G22-P1 身份契约下，旧 turn 的注销按 turn_id 不匹配必须弹不掉它），
    # 所以每个测试结束后把表还原成进入时的样子，而不是只清缓存。
    active_turns_before = dict(bridge_mod._active_turns)
    bridge_mod._session_executed_sets.clear()
    bridge_mod._dispatch_result_cache.clear()
    yield
    bridge_mod._active_turns.clear()
    bridge_mod._active_turns.update(active_turns_before)
    bridge_mod._session_executed_sets.clear()
    bridge_mod._dispatch_result_cache.clear()


# ── F5: session-scoped abort ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_abort_skips_when_other_session_turn_in_flight(caplog):
    """F5: abort(session_id=B) while session A's turn is in flight must NOT
    send the global abort RPC nor fail pending futures — that would kill A's
    turn (the singleton bridge serializes turns; the in-flight turn owns the
    subprocess). It must log a warning instead.
    """
    rpc = _make_rpc([make_token_event("hi")])
    bridge = PiBridge(rpc=rpc)

    gen = bridge.stream_prompt("hi", session_id="sess-A")
    first = await gen.__anext__()
    assert "task_start" in first  # turn A is in flight, parked on next event

    with caplog.at_level(logging.WARNING, logger="app.agent_pi_bridge"):
        result = await bridge.abort(session_id="sess-B")

    # #2428（10d8ebd6b）：skip 由空 dict 收紧为显式结构化标记（未发送取消
    # RPC；接缝据此如实报告）——断言钉在完整载荷上，比旧 {} 更强。
    assert result == {"skipped": True, "reason_code": "abort_skip_wrong_session"}
    assert "abort" not in _rpc_commands(rpc), (
        f"abort RPC must be skipped when another session's turn is in flight; "
        f"calls={_rpc_commands(rpc)}"
    )
    rpc.fail_all_pending.assert_not_called()
    assert any(
        "sess-B" in rec.message and "sess-A" in rec.message
        for rec in caplog.records
        if rec.levelno == logging.WARNING
    ), "a warning naming both sessions must be logged"

    # Cleanup: disconnecting turn A still aborts (existing B-P0-1 behavior).
    await gen.aclose()
    assert "abort" in _rpc_commands(rpc)


@pytest.mark.asyncio
async def test_abort_proceeds_for_matching_session_and_when_idle():
    """F5 contract: abort(session_id) matching the active turn — or called
    while no turn is active — behaves exactly as the old unscoped abort.
    """
    rpc = _make_rpc([make_token_event("hi")])
    bridge = PiBridge(rpc=rpc)

    # Idle bridge: session_id given, no turn in flight -> abort fires.
    # CONC-F1: pending futures are failed from the pre-RPC SNAPSHOT only
    # (fail_pending_ids), never the unscoped fail_all_pending.
    result = await bridge.abort(session_id="sess-idle")
    assert result == {"ok": True}
    assert "abort" in _rpc_commands(rpc)
    rpc.fail_all_pending.assert_not_called()
    rpc.fail_pending_ids.assert_called_once()

    rpc.request.reset_mock()
    rpc.fail_all_pending.reset_mock()
    rpc.fail_pending_ids.reset_mock()

    # Matching session: abort fires while the turn is parked mid-stream.
    gen = bridge.stream_prompt("hi", session_id="sess-A")
    first = await gen.__anext__()
    assert "task_start" in first
    result = await bridge.abort(session_id="sess-A")
    assert result == {"ok": True}
    assert "abort" in _rpc_commands(rpc)
    rpc.fail_all_pending.assert_not_called()
    rpc.fail_pending_ids.assert_called_once()

    await gen.aclose()


# ── F10: stall timeout must abort ────────────────────────────────────


@pytest.mark.asyncio
async def test_stall_timeout_sends_abort_and_terminates_stream(monkeypatch):
    """F10: when Pi goes silent past PI_EVENT_STREAM_TIMEOUT the stream must
    tell Pi to abort (same bounded shielded abort as the disconnect path) —
    otherwise Pi keeps executing tools up to the 300s RPC timeout and a user
    retry duplicates side effects.
    """
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 0.05)

    rpc = _make_rpc([make_token_event("partial")])
    bridge = PiBridge(rpc=rpc)

    events = [ev async for ev in bridge.stream_prompt("hi", session_id="sess-stall")]

    # The abort RPC was sent even though the client never disconnected.
    assert "abort" in _rpc_commands(rpc), (
        f"stall-timeout must send the abort RPC; calls={_rpc_commands(rpc)}"
    )

    # Terminal sequence: an error event, then done, and NOTHING after done —
    # no late Pi event may be processed once the turn is declared stalled.
    structured = [e for e in events if not e.startswith(":")]
    assert structured[-1].startswith("event: done"), structured
    assert structured[-2].startswith("event: error"), structured
    assert "stalled" in structured[-2]

    # Leftover events were drained so the next turn starts clean.
    assert rpc.events.empty()
    assert bridge._lock.locked() is False


@pytest.mark.asyncio
async def test_stall_abort_also_cancels_turn_token(monkeypatch):
    """F10+F24 integration: the stall-path abort ignites the turn's
    CancellationToken, so a dispatch in flight via the HTTP callback stops at
    its next checkpoint()."""
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 0.05)

    class _StubRegistry:
        def list_tools(self):
            return ["query_map_features"]

        def metadata(self, name):
            return {"tier": 1}

    monkeypatch.setattr(bridge_mod, "get_tool_registry", lambda: _StubRegistry())

    started = asyncio.Event()
    release = asyncio.Event()
    observed_tokens: list = []

    async def _fake_dispatch(self, tc, session_id, executed):
        observed_tokens.append(current_token())
        started.set()
        await release.wait()
        checkpoint()  # cooperative cancellation point
        return ToolDispatchResult(
            status="ok", llm_payload="ok", slim_event={}, geojson_ref=None,
            raw_result={}, error_msg=None,
        )

    monkeypatch.setattr(bridge_mod.ToolDispatchService, "dispatch", _fake_dispatch)

    rpc = _make_rpc([])  # no events at all -> immediate stall
    bridge = PiBridge(rpc=rpc)

    async def _consume():
        return [ev async for ev in bridge.stream_prompt("hi", session_id="sess-stall2")]

    stream = asyncio.create_task(_consume())
    # Wait for the turn to be active, then dispatch a tool via the callback.
    for _ in range(1000):
        if bridge._active_turn_sid == "sess-stall2":
            break
        await asyncio.sleep(0)
    dispatch = asyncio.create_task(dispatch_tool(PiToolRequest(
        name="webgis_execute", toolCallId="tc-stall", arguments={"toolName": "query_map_features", "arguments": {}},
        sessionId="sess-stall2",
    )))
    await asyncio.wait_for(started.wait(), timeout=2.0)

    events = await stream  # stall fires -> abort -> token cancelled
    assert any(e.startswith("event: error") for e in events)

    token = observed_tokens[0]
    assert token is not None, "dispatch must run under the turn's token"
    assert token.cancelled, "stall-path abort must cancel the turn token"

    release.set()
    # audit #821: cooperative cancellation surfaces as a structured cancelled
    # response (isError=False, details.cancelled=True) — not a raised
    # OperationCancelled / HTTP 500.
    resp = await dispatch
    assert resp.isError is True  # #1069(A-6): 与 legacy 对齐——取消是失败语义（details.cancelled 仍标记）
    assert resp.details.get("cancelled") is True


# ── F19: request() cancellation must clear _pending_requests ─────────


@pytest.mark.asyncio
async def test_request_cancellation_clears_pending_request():
    """F19: cancelling a caller of PiRpcClient.request must not leak the
    _pending_requests entry — a later response for that id would resolve a
    dead future and the registry would grow by one entry per cancelled call.
    """
    client = PiRpcClient()
    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    client._process = mock_proc

    task = asyncio.create_task(client.request("prompt", {"message": "hi"}))
    for _ in range(1000):
        if client._pending_requests:
            break
        await asyncio.sleep(0)
    assert client._pending_requests, "request never registered its future"

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert client._pending_requests == {}, (
        f"cancelled request leaked pending entries: {client._pending_requests}"
    )


@pytest.mark.asyncio
async def test_request_normal_response_path_still_pops():
    """F19 guard: the finally-pop must not break normal response delivery —
    _handle_response pops and resolves the future, request returns its data.
    """
    client = PiRpcClient()
    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    client._process = mock_proc

    task = asyncio.create_task(client.request("get_state", {}))
    for _ in range(1000):
        if client._pending_requests:
            break
        await asyncio.sleep(0)
    rid = next(iter(client._pending_requests))
    await client._handle_response(
        {"type": "response", "id": rid, "success": True, "data": {"state": "ok"}}
    )
    assert await task == {"state": "ok"}
    assert client._pending_requests == {}


# ── F24: HTTP-callback dispatch bound to the turn's token ────────────


@pytest.mark.asyncio
async def test_dispatch_tool_binds_active_turn_cancellation_token(monkeypatch):
    """F24: dispatch_tool (Pi HTTP callback) must run under the active turn's
    CancellationToken so abort/disconnect stops checkpoint()-cooperative
    tools instead of letting them run to completion against an abandoned turn.
    """
    class _StubRegistry:
        def list_tools(self):
            return ["query_map_features"]

        def metadata(self, name):
            return {"tier": 1}

    monkeypatch.setattr(bridge_mod, "get_tool_registry", lambda: _StubRegistry())

    started = asyncio.Event()
    release = asyncio.Event()
    observed_tokens: list = []

    async def _fake_dispatch(self, tc, session_id, executed):
        observed_tokens.append(current_token())
        started.set()
        await release.wait()
        checkpoint()  # raises OperationCancelled once the token is ignited
        return ToolDispatchResult(
            status="ok", llm_payload="ok", slim_event={}, geojson_ref=None,
            raw_result={}, error_msg=None,
        )

    monkeypatch.setattr(bridge_mod.ToolDispatchService, "dispatch", _fake_dispatch)

    rpc = _make_rpc([make_token_event("hi")])
    bridge = PiBridge(rpc=rpc)

    gen = bridge.stream_prompt("hi", session_id="sess-cancel")
    first = await gen.__anext__()
    assert "task_start" in first  # turn parked mid-stream

    dispatch = asyncio.create_task(dispatch_tool(PiToolRequest(
        name="webgis_execute", toolCallId="tc-1", arguments={"toolName": "query_map_features", "arguments": {}},
        sessionId="sess-cancel",
    )))
    await asyncio.wait_for(started.wait(), timeout=2.0)

    # Client disconnects -> finally aborts -> turn token ignites.
    await gen.aclose()

    token = observed_tokens[0]
    assert token is not None, (
        "dispatch_tool must bind the active turn's CancellationToken via "
        "use_token so in-flight tools observe abort"
    )
    assert token.cancelled, "abort must ignite the bound token"

    release.set()
    # audit #821: cooperative cancellation surfaces as a structured cancelled
    # response (isError=False, details.cancelled=True) — not a raised
    # OperationCancelled / HTTP 500.
    resp = await dispatch
    assert resp.isError is True  # #1069(A-6): 与 legacy 对齐——取消是失败语义（details.cancelled 仍标记）
    assert resp.details.get("cancelled") is True


@pytest.mark.asyncio
async def test_dispatch_tool_without_active_turn_runs_uncancelled(monkeypatch):
    """F24 guard: with no active turn the token is None and dispatch behaves
    exactly as before (use_token(None) is a no-op)."""
    class _StubRegistry:
        def list_tools(self):
            return ["query_map_features"]

        def metadata(self, name):
            return {"tier": 1}

    monkeypatch.setattr(bridge_mod, "get_tool_registry", lambda: _StubRegistry())
    observed_tokens: list = []

    async def _fake_dispatch(self, tc, session_id, executed):
        observed_tokens.append(current_token())
        return ToolDispatchResult(
            status="ok", llm_payload="ok", slim_event={}, geojson_ref=None,
            raw_result={}, error_msg=None,
        )

    monkeypatch.setattr(bridge_mod.ToolDispatchService, "dispatch", _fake_dispatch)

    resp = await dispatch_tool(PiToolRequest(
        name="webgis_execute", toolCallId="tc-solo", arguments={"toolName": "query_map_features", "arguments": {}},
        sessionId="sess-solo",
    ))
    assert resp.isError is False
    assert observed_tokens == [None]


# ── P1 round-2: prompt() must publish the active-turn markers ─────────


@pytest.mark.asyncio
async def test_prompt_publishes_active_turn_markers(monkeypatch, caplog):
    """P1: prompt() (non-streaming Pi path) must set/clear
    _active_turn_sid/_active_turn_token like stream_prompt — otherwise
    abort(session_id=other) sees active=None and the GLOBAL abort kills this
    turn, and dispatch_tool binds no token (F24 no-op) on this path."""
    class _StubRegistry:
        def list_tools(self):
            return ["query_map_features"]

        def metadata(self, name):
            return {"tier": 1}

    monkeypatch.setattr(bridge_mod, "get_tool_registry", lambda: _StubRegistry())
    monkeypatch.setattr(bridge_mod, "PI_EVENT_DRAIN_TIMEOUT", 3600.0)  # park the drain

    started = asyncio.Event()
    release = asyncio.Event()
    observed_tokens: list = []

    async def _fake_dispatch(self, tc, session_id, executed):
        observed_tokens.append(current_token())
        started.set()
        await release.wait()
        checkpoint()  # raises OperationCancelled once the token is ignited
        return ToolDispatchResult(
            status="ok", llm_payload="ok", slim_event={}, geojson_ref=None,
            raw_result={}, error_msg=None,
        )

    monkeypatch.setattr(bridge_mod.ToolDispatchService, "dispatch", _fake_dispatch)

    rpc = _make_rpc([make_token_event("hi")])  # one event, no agent_end
    bridge = PiBridge(rpc=rpc)

    prompt_task = asyncio.create_task(bridge.prompt("hi", session_id="sess-P"))
    for _ in range(1000):
        if bridge._active_turn_sid == "sess-P":
            break
        await asyncio.sleep(0)
    assert bridge._active_turn_sid == "sess-P", (
        "prompt() did not publish the active sid (P1)"
    )

    # F5: abort for ANOTHER session is skipped (would otherwise be a global kill)
    with caplog.at_level(logging.WARNING, logger="app.agent_pi_bridge"):
        result = await bridge.abort(session_id="sess-OTHER")
    # #2428（10d8ebd6b）：skip 显式结构化标记契约，同 test_abort_skips… 口径。
    assert result == {"skipped": True, "reason_code": "abort_skip_wrong_session"}
    assert any(
        "sess-OTHER" in rec.message and "sess-P" in rec.message
        for rec in caplog.records
        if rec.levelno == logging.WARNING
    ), "abort for another session must be skipped + logged during prompt()"
    rpc.fail_all_pending.assert_not_called()

    rpc.request.reset_mock()
    rpc.fail_all_pending.reset_mock()

    # F5: abort for the ACTIVE session proceeds
    result = await bridge.abort(session_id="sess-P")
    assert result == {"ok": True}
    assert "abort" in _rpc_commands(rpc)
    # CONC-F1: scoped snapshot failure, not the unscoped global form.
    rpc.fail_all_pending.assert_not_called()
    rpc.fail_pending_ids.assert_called_once()

    # F24: dispatch during prompt() is bound to the turn's token
    dispatch = asyncio.create_task(dispatch_tool(PiToolRequest(
        name="webgis_execute", toolCallId="tc-prompt", arguments={"toolName": "query_map_features", "arguments": {}},
        sessionId="sess-P",
    )))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    token = observed_tokens[0]
    assert token is not None, "dispatch during prompt() must bind the turn token"
    assert token.cancelled, "abort must ignite the prompt-turn token"

    release.set()
    # audit #821: cooperative cancellation surfaces as a structured cancelled
    # response (isError=False, details.cancelled=True) — not a raised
    # OperationCancelled / HTTP 500.
    resp = await dispatch
    assert resp.isError is True  # #1069(A-6): 与 legacy 对齐——取消是失败语义（details.cancelled 仍标记）
    assert resp.details.get("cancelled") is True

    # teardown: cancel the parked prompt turn; markers + lock must clear
    prompt_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await prompt_task
    assert bridge._active_turn_sid is None
    assert bridge_mod._active_turn_token is None


# ── P1 round-2: abort() TOCTOU sid re-read ───────────────────────────


@pytest.mark.asyncio
async def test_abort_toctou_sid_flip_logs_warning(caplog):
    """P1: abort() snapshots the target turn entry, then awaits the abort
    RPC — in that gap the matched turn can end and a different session's
    turn take over the bridge. The post-response re-read must log a TOCTOU
    warning naming both sessions and must not raise."""
    rpc = _make_rpc([make_token_event("hi")])
    bridge = PiBridge(rpc=rpc)

    original_issue = rpc.issue

    async def flipping_issue(cmd, data=None):
        if cmd == "abort":
            # Simulate the handoff DURING the abort RPC: by the time the
            # abort response lands, the session table resolves sess-A to a
            # DIFFERENT session's turn entry (G22-P1 entry-identity contract).
            bridge_mod._active_turns["sess-A"] = bridge_mod._ActiveTurnEntry(
                session_id="sess-OTHER", turn_id="turn-OTHER", token=None,
            )
        return await original_issue(cmd, data)

    rpc.issue = AsyncMock(side_effect=flipping_issue)

    gen = bridge.stream_prompt("hi", session_id="sess-A")
    first = await gen.__anext__()
    assert "task_start" in first  # turn A in flight

    with caplog.at_level(logging.WARNING, logger="app.agent_pi_bridge"):
        result = await bridge.abort(session_id="sess-A")

    assert result == {"ok": True}
    assert any(
        "TOCTOU" in rec.message
        and "sess-A" in rec.message
        and "sess-OTHER" in rec.message
        for rec in caplog.records
        if rec.levelno == logging.WARNING
    ), "sid flip during the abort RPC must log a TOCTOU warning (P1)"

    await gen.aclose()


# ── G: mid-stream Pi subprocess death fast-fail ─────────────────────


def _make_death_rpc(seed_events: list[dict] | None = None) -> MagicMock:
    """Like _make_rpc but with a REAL asyncio.Event process_died_event so the
    bridge's death watcher can be driven deterministically (the bare
    MagicMock attribute auto-created on attribute access is not awaitable).
    """
    rpc = _make_rpc(seed_events)
    rpc.process_died_event = asyncio.Event()
    return rpc


class _EofPipe:
    """Immediate-EOF stdout stand-in: read(1)/readline() both return b''."""

    def read(self, n: int = -1):
        return b""

    def readline(self):
        return b""


@pytest.mark.asyncio
async def test_process_death_mid_stream_fast_fails_turn(monkeypatch):
    """G: when the Pi subprocess dies mid-stream, stream_prompt must end the
    turn promptly with a truthful error + done — NOT park on heartbeat silence
    for the whole 180s stall budget (which would then abort + encourage a
    retry that duplicates side effects). It must skip the abort RPC (the
    reader already failed pending futures; abort would only raise 'Pi process
    not started'), cancel the turn token (in-flight HTTP-callback dispatches
    stop at their next checkpoint()), drain the queue and release the lock.

    Deterministic: the stall budget is patched to 3600s so ONLY the death
    signal can end the stream; completion is asserted via an asyncio.Event
    barrier inside a short wait_for (no wall-clock sleeps).
    """
    class _StubRegistry:
        def list_tools(self):
            return ["query_map_features"]

        def metadata(self, name):
            return {"tier": 1}

    monkeypatch.setattr(bridge_mod, "get_tool_registry", lambda: _StubRegistry())
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.01)
    # Only the death signal may end the stream — a stall would take 3600s.
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 3600.0)

    observed_tokens: list = []

    async def _fake_dispatch(self, tc, session_id, executed):
        observed_tokens.append(current_token())
        return ToolDispatchResult(
            status="ok", llm_payload="ok", slim_event={}, geojson_ref=None,
            raw_result={}, error_msg=None,
        )

    monkeypatch.setattr(bridge_mod.ToolDispatchService, "dispatch", _fake_dispatch)

    rpc = _make_death_rpc([make_token_event("partial")])  # one event, no agent_end
    bridge = PiBridge(rpc=rpc)

    parked = asyncio.Event()
    terminal = asyncio.Event()
    collected: list[str] = []

    async def _consume():
        async for ev in bridge.stream_prompt("hi", session_id="sess-death"):
            collected.append(ev)
            if "partial" in ev:
                parked.set()  # turn is mid-stream, parked on the next event
            if ev.startswith("event: done"):
                terminal.set()

    consumer = asyncio.create_task(_consume())
    await asyncio.wait_for(parked.wait(), timeout=2.0)

    # A tool dispatch is in flight via the HTTP callback, bound to the turn's
    # token (F24); it captures the token object for the cancellation assert.
    dispatch = asyncio.create_task(dispatch_tool(PiToolRequest(
        name="webgis_execute", toolCallId="tc-death", arguments={"toolName": "query_map_features", "arguments": {}},
        sessionId="sess-death",  # required by the hardened callback contract
    )))
    await dispatch

    # Mid-turn: the Pi subprocess dies.
    rpc.process_died_event.set()
    await asyncio.wait_for(terminal.wait(), timeout=2.0)
    await consumer

    # Terminal sequence: a truthful error, then done, and NOTHING after done.
    structured = [e for e in collected if not e.startswith(":")]
    assert structured[-1].startswith("event: done"), structured
    assert structured[-2].startswith("event: error"), structured
    assert "exited unexpectedly" in structured[-2]

    # No abort RPC: the reader already failed pending futures; abort would
    # only raise 'Pi process not started' (and duplicate the fast-fail).
    assert "abort" not in _rpc_commands(rpc), (
        f"death must skip the abort RPC; calls={_rpc_commands(rpc)}"
    )
    rpc.fail_all_pending.assert_not_called()

    # The turn token was cancelled so checkpoint()-cooperative tool
    # dispatches (HTTP callback path) stop against the dead turn.
    token = observed_tokens[0]
    assert token is not None, "dispatch must run under the turn's token"
    assert token.cancelled, "mid-stream death must cancel the turn token"

    # Leftover events drained, lock released.
    assert rpc.events.empty(), "queue must be drained after death"
    assert bridge._lock.locked() is False, "turn lock leaked after death"


@pytest.mark.asyncio
async def test_process_died_event_fires_on_reader_eof():
    """G: the public process_died_event must be set by the reader's finally at
    the same moment process_died flips True (stdout EOF -> subprocess gone),
    so a streaming turn can fast-fail on it."""
    client = PiRpcClient()
    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    mock_proc.stdout = _EofPipe()
    mock_proc.stderr = _EofPipe()
    mock_proc.poll.return_value = 1

    client._process = mock_proc
    assert client.process_died_event.is_set() is False

    await client._read_responses()

    assert client.process_died_event.is_set() is True
    assert client.process_died is True
    # The dead process reference is cleared so start() can respawn.
    assert client._process is None


@pytest.mark.asyncio
async def test_start_clears_death_signal(monkeypatch, tmp_path):
    """G guard: a stale death signal from a previous process must not fast-fail
    a healthy respawned turn — start() clears both the flag and the event
    before spawning (mirrors the unit respawn test's Popen mocking)."""
    import app.api.routes.pi_tools  # noqa: F401 — pre-import so the patch hits the cached module

    # 本测试聚焦死亡信号清理：rpc-entry 与 native dump 均由测试自备，
    # 不依赖 vendor/pi dist（CI 不构建）与进程内全局 registry 状态。
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda _p: tmp_path / "native-tools.json",
    )
    client = PiRpcClient(pi_rpc_entry=entry)
    client._process_died = True
    client._process_died_event.set()

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    mock_proc.stdin = MagicMock()

    with patch.object(PiRpcClient, "_read_responses", new_callable=AsyncMock), \
         patch.object(PiRpcClient, "_read_stderr", new_callable=AsyncMock), \
         patch("app.services.chat.pi_rpc_client.subprocess.Popen", return_value=mock_proc), \
         patch("app.api.routes.pi_tools.get_bridge_secret", return_value="test-secret"), \
         patch.object(PiRpcClient, "_wait_for_ready", new_callable=AsyncMock):
        await client.start()

    assert client.process_died is False, "start() must clear the stale death flag"
    assert client.process_died_event.is_set() is False, (
        "start() must clear the stale death event so a respawned turn isn't fast-failed"
    )
    assert client._process is mock_proc


@pytest.mark.asyncio
async def test_stream_prompt_happy_path_unchanged_with_death_aware_rpc():
    """G guard: with a death-aware client (real process_died_event that never
    fires), the happy path is unchanged — task_start -> token -> settled ->
    done, no error, no abort, queue empty, lock released."""
    rpc = _make_death_rpc([
        make_token_event("hello"),
        {"type": "agent_end", "willRetry": False},
        {"type": "agent_settled"},
    ])
    bridge = PiBridge(rpc=rpc)

    events = [ev async for ev in bridge.stream_prompt("hi", session_id="sess-ok")]

    structured = [e for e in events if not e.startswith(":")]
    assert any("task_start" in e for e in structured), structured
    assert any("hello" in e for e in structured), structured
    assert structured[-1].startswith("event: done"), structured
    assert not any(e.startswith("event: error") for e in structured), structured
    assert "abort" not in _rpc_commands(rpc), _rpc_commands(rpc)
    assert bridge._lock.locked() is False
    assert rpc.events.empty()


# ── ADR-0282: prompt disposition=handled 防挂 ──────────────────────────


@pytest.mark.asyncio
async def test_stream_prompt_handled_disposition_fails_fast():
    """Pi ≥0.99：prompt 响应 disposition=handled 表示输入被扩展 input
    handler 消费、无 agent run 启动 —— agent_settled 永不到达。流必须立即
    以 task_error(pi_prompt_handled) + done 收敛，而不是挂满 stall/total
    预算后误报超时。"""
    rpc = MagicMock()
    rpc.events = asyncio.Queue()
    rpc.start = AsyncMock()
    rpc.stop = AsyncMock()
    rpc.process_died = False
    rpc.process_died_event = asyncio.Event()

    async def _request(cmd, data=None):
        if cmd == "prompt":
            return {"disposition": "handled"}
        return {"ok": True}

    rpc.request = AsyncMock(side_effect=_request)
    bridge = PiBridge(rpc=rpc)

    events = [ev async for ev in bridge.stream_prompt("hi", session_id="sess-handled")]
    joined = "".join(events)
    assert "task_error" in joined
    assert '"error_class":"internal_error"' in joined.replace(" ", "")
    assert joined.count("done") == 1  # terminal exactly-once
    assert "task_complete" not in joined  # 不得伪装成功
    # finally 的防御性 abort（与 send_failed 同路径）允许存在：无 agent run
    # 时 abort 幂等无害 —— 不对其做硬断言。


@pytest.mark.asyncio
async def test_stream_prompt_started_disposition_keeps_normal_path():
    """disposition=started（正常路径）行为不变：仍进入事件排水循环。

    旧 mock 形态（无 disposition 键，如 {"ok": True}）的原路径保持由本套
    既有 16 项用例隐式覆盖（它们的 _make_rpc 即该形态）。"""
    rpc = MagicMock()
    rpc.events = asyncio.Queue()
    rpc.start = AsyncMock()
    rpc.stop = AsyncMock()
    rpc.process_died = False
    rpc.process_died_event = asyncio.Event()

    async def _request(cmd, data=None):
        if cmd == "prompt":
            for ev in [make_token_event("hi")]:
                await rpc.events.put(ev)
            return {"disposition": "started"}
        if cmd == "abort":
            return {"ok": True}
        return {}

    rpc.request = AsyncMock(side_effect=_request)
    bridge = PiBridge(rpc=rpc)
    gen = bridge.stream_prompt("hi", session_id="sess-started")
    first = await gen.__anext__()
    assert "task_start" in first  # entered the normal streaming path
    await gen.aclose()
