"""Tests for Pi bridge and GIS tools endpoint."""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest



from app.agent_pi_bridge import (
    PiBridge,
    PiRpcError,
    PiToolRequest,
    dispatch_tool,
    set_tool_registry,
)
import app.agent_pi_bridge as pi_bridge_module  # 读取 monkeypatched 的超时常量
from app.tools.registry import ToolRegistry


# ============================================================================
# PiBridge unit tests
# ============================================================================

class TestPiRpcError:
    def test_raise_and_catch(self):
        with pytest.raises(PiRpcError, match="test error"):
            raise PiRpcError("test error")

    def test_str(self):
        err = PiRpcError("something failed")
        assert "something failed" in str(err)


class TestPiBridgeBasics:
    @pytest.fixture
    def bridge(self):
        return PiBridge(extension_paths=[])

    def test_create_with_defaults(self, bridge):
        assert bridge._rpc._process is None
        assert bridge._rpc._pending_requests == {}
        assert bridge._rpc._event_queue.empty()

    def test_create_with_custom_paths(self):
        bridge = PiBridge(
            pi_rpc_entry=None,
            session_dir=None,
            cwd=None,
            extension_paths=["/ext/one", "/ext/two"],
        )
        assert bridge._rpc._extension_paths == ["/ext/one", "/ext/two"]


class TestPiBridgeSubprocessFlow:
    """Test the bridge start/stop and request/response flow with mocked RPC client."""

    @pytest.mark.asyncio
    async def test_prompt_returns_content_from_events(self):
        """prompt() drains events and returns concatenated text."""
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": "Hi there"}]},
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)

        result = await bridge.prompt("Say hi")
        assert result["content"] == "Hi there"
        assert "sessionId" in result

    @pytest.mark.asyncio
    async def test_prompt_multi_delta_snapshots_not_duplicated(self):
        """audit #816: message_update carries the ACCUMULATED snapshot per
        vendor protocol (agent-loop.ts:326-343) — prompt() must return the
        final text once, not the O(n²) concatenation of every snapshot."""
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                for prefix in ("H", "He", "Hel", "Hell", "Hello"):
                    await rpc.events.put({
                        "type": "message_update",
                        "message": {"role": "assistant",
                                    "content": [{"type": "text", "text": prefix}]},
                        "assistantMessageEvent": {"type": "text_delta",
                                                  "contentIndex": 0,
                                                  "delta": prefix[-1]},
                })
                await rpc.events.put({
                    "type": "agent_end",
                    "messages": [
                        {"role": "user", "content": [{"type": "text", "text": "q"}]},
                        {"role": "assistant",
                         "content": [{"type": "text", "text": "Hello"}]},
                    ],
                })
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)
        result = await bridge.prompt("Say hello")
        assert result["content"] == "Hello"

    @pytest.mark.asyncio
    async def test_prompt_falls_back_to_last_snapshot_without_messages(self):
        """agent_end without a messages list: latest accumulated snapshot wins."""
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant",
                                "content": [{"type": "text", "text": "snapshot answer"}]},
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)
        result = await bridge.prompt("q")
        assert result["content"] == "snapshot answer"

    @pytest.mark.asyncio
    async def test_stream_prompt_emits_incremental_tokens_and_tool_args(self):
        """audit #816: vendor-shape text_delta events stream incrementally and
        toolcall_end carries name + JSON-string arguments (FE contract)."""
        import json as _json
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                for chunk in ("Hel", "lo"):
                    await rpc.events.put({
                        "type": "message_update",
                        "message": {"role": "assistant", "content": []},
                        "assistantMessageEvent": {"type": "text_delta",
                                                  "contentIndex": 0,
                                                  "delta": chunk},
                    })
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {
                        "type": "toolcall_end", "contentIndex": 1,
                        "toolCall": {"type": "toolCall", "id": "tc-1",
                                     "name": "buffer_analysis",
                                     "arguments": {"radius": 100}},
                    },
                })
                await rpc.events.put({
                    "type": "tool_execution_end",
                    "toolCallId": "tc-1", "toolName": "buffer_analysis",
                    "result": {"features": 1}, "isError": False,
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)
        out = []
        async for ev in bridge.stream_prompt("q"):
            out.append(ev)
        joined = "\n".join(out)
        assert '"content": "Hel"' in joined and '"content": "lo"' in joined
        assert 'event: tool_call' in joined
        assert '"name": "buffer_analysis"' in joined
        assert '"arguments": "{\\"radius\\": 100}"' in joined or \
               _json.dumps({"radius": 100}) in joined
        # audit #820: task_complete reflects the observed tool step
        assert '"step_count": 1' in joined

    @pytest.mark.asyncio
    async def test_prompt_pi_error_raises_exception(self):
        """When Pi returns error, prompt() raises PiRpcError instead of returning error dict."""
        rpc = MagicMock()
        rpc.request = AsyncMock(side_effect=PiRpcError("No provider configured"))
        rpc.events = asyncio.Queue()
        bridge = PiBridge(rpc=rpc)

        with pytest.raises(PiRpcError, match="No provider configured"):
            await bridge.prompt("test")

    @pytest.mark.asyncio
    async def test_stream_prompt_yields_sse_sequence(self):
        """stream_prompt yields task_start → token → task_complete → done."""
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "streamed"},
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)

        events = []
        async for ev in bridge.stream_prompt("stream me"):
            events.append(ev)

        # Coalesced batches may carry multiple events per yielded frame (split
        # on the SSE \\n\\n boundary). Flatten to the ordered event-type list.
        event_types: list[str] = []
        for e in events:
            if not e.strip():
                continue
            for line in e.split("\n"):
                if line.startswith("event: "):
                    event_types.append(line[len("event: "):])
        assert "task_start" in event_types
        assert "token" in event_types, f"Expected 'token' in events, got: {event_types}"
        assert "task_complete" in event_types
        assert event_types[-1] == "done"

    @pytest.mark.asyncio
    async def test_stream_prompt_timeout_yields_error_event(self, monkeypatch):
        """When no events arrive within the stall budget, stream_prompt yields error SSE + done.

        B-P1-3: the stall detector is now activity-based with heartbeats, so
        the test pins BOTH the heartbeat interval (per-wait) and the stall
        budget (continuous silence) low to keep it fast.
        """
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.request = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        monkeypatch.setattr("app.agent_pi_bridge.PI_HEARTBEAT_INTERVAL", 0.01)
        monkeypatch.setattr("app.agent_pi_bridge.PI_EVENT_STREAM_TIMEOUT", 0.01)

        events = []
        async for ev in bridge.stream_prompt("slow"):
            events.append(ev)

        # Coalesced batches may carry multiple events per yielded frame.
        event_types: list[str] = []
        for e in events:
            if not e.strip():
                continue
            for line in e.split("\n"):
                if line.startswith("event: "):
                    event_types.append(line[len("event: "):])
        assert event_types[0] == "task_start"
        assert "error" in event_types, f"Expected 'error' event on timeout, got: {event_types}"
        assert event_types[-1] == "done"

        # The stall message must reference the constant (no hardcoded "30s").
        error_event = next(e for e in events if e.startswith("event: error"))
        error_data = json.loads(error_event.split("data: ", 1)[1])
        assert error_data["error"] == (
            f"Pi agent stalled — no events for "
            f"{int(pi_bridge_module.PI_EVENT_STREAM_TIMEOUT)}s. "
            "The agent may be stuck; please retry."
        )
        # INV-7: the stall error carries error_class (pi_stall → provider_error).
        assert error_data["error_class"] == "provider_error"

    @pytest.mark.asyncio
    async def test_stream_prompt_emits_heartbeats_during_silence(self, monkeypatch):
        """B-P1-3: silent phases emit SSE keepalive comments up to the stall budget.

        Heartbeats keep the connection alive through proxies/LBs and signal
        progress to the browser without entering chat history (comment lines
        are ignored by the client parser). A normal event arriving after a
        heartbeat must still be delivered and reset the silence accumulator.
        """
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.request = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        monkeypatch.setattr("app.agent_pi_bridge.PI_HEARTBEAT_INTERVAL", 0.02)
        # Stall budget large enough for several heartbeats before agent_settled.
        monkeypatch.setattr("app.agent_pi_bridge.PI_EVENT_STREAM_TIMEOUT", 10.0)

        async def feed_after_heartbeat():
            await rpc.events.put({
                "type": "message_update",
                "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "ok"},
            })
            await rpc.events.put({"type": "agent_end", "willRetry": False})
            await rpc.events.put({"type": "agent_settled"})

        events = []
        fed = False
        async for ev in bridge.stream_prompt("hi", session_id="s"):
            events.append(ev)
            # Synchronize with the stream, not wall-clock startup work. On a
            # loaded worker prompt preparation can exceed the former 70ms
            # delay, putting every event in the queue before polling begins.
            if ": keepalive" in ev and not fed:
                fed = True
                await feed_after_heartbeat()

        joined = "\n".join(events)
        assert ": keepalive" in joined, (
            f"expected at least one heartbeat comment during silence; got:\n{joined}"
        )
        # The real token event after the silent phase is still delivered.
        assert "event: token" in joined or "event: content" in joined, (
            f"post-heartbeat token event missing; got:\n{joined}"
        )
        assert joined.rstrip().endswith("event: done") or "event: done" in joined

    @pytest.mark.asyncio
    async def test_stream_prompt_rpc_error_yields_task_error(self):
        """When _rpc.request fails, stream_prompt yields task_error + done.

        INV-7: the task_error carries error_class (pi_send_error →
        transport_error), and the error text is a FIXED phrase — the raw
        PiRpcError text must not leak into the SSE payload (app/core/errors.py
        user_message red line; the technical detail goes to the server log).
        """
        rpc = MagicMock()
        rpc.request = AsyncMock(side_effect=PiRpcError("connection refused"))
        rpc.events = asyncio.Queue()
        bridge = PiBridge(rpc=rpc)

        events = []
        async for ev in bridge.stream_prompt("test"):
            events.append(ev)

        event_types = [e.split("\n")[0].replace("event: ", "") for e in events if e.strip()]
        assert "task_error" in event_types, f"Expected 'task_error', got: {event_types}"
        error_ev = next(e for e in events if "task_error" in e)
        error_data = json.loads(error_ev.split("data: ", 1)[1])
        assert error_data["error_class"] == "transport_error"
        # 原始异常文本绝不内插进客户端负载（固定短语红线）
        assert "connection refused" not in error_ev
        assert error_data["error"] == (
            "Pi agent failed to receive the prompt. The agent may "
            "have partially started; please retry."
        )
        assert event_types[-1] == "done"

    @pytest.mark.asyncio
    async def test_stream_prompt_rejected_with_models_config_diagnostic_is_config_error(self):
        """GOAL-20261128-01 WP3 / J1：vendor 明确拒绝 prompt
        (PiVendorReportedError) 且本代 stderr 环里有 models.json typed 配置
        诊断 → 配置无效。此前它被归成可重试的 transport_error，文案还说
        "可能已部分启动；请重试" —— 对确定性配置失败是误导。

        error_class 必须是 config_error（不可重试），文案如实说明"未能启动、
        重试无用"，只带封闭词表 category；原始 vendor 报错文本绝不进 SSE。
        """
        from app.agent_pi_bridge import PiVendorReportedError
        from app.services.chat.error_taxonomy import is_retryable
        from app.services.chat.pi_rpc_client import PiStderrDiagnostics

        ring = PiStderrDiagnostics()
        for raw in (
            "Warning: models.json error: Invalid models.json schema:",
            "  - providers.webgis.models.0.contextWindow: must be number",
        ):
            ring.record(raw)
        rpc = MagicMock()
        rpc.request = AsyncMock(side_effect=PiVendorReportedError(
            "No API key found for the selected model.\n\nUse /login; see "
            "/srv/secret/webgis/vendor/pi/docs/providers.md"
        ))
        rpc.events = asyncio.Queue()
        rpc.stderr_diagnostics = ring
        bridge = PiBridge(rpc=rpc)

        events = [ev async for ev in bridge.stream_prompt("test")]

        error_ev = next(e for e in events if "task_error" in e)
        error_data = json.loads(error_ev.split("data: ", 1)[1])
        assert error_data["error_class"] == "config_error"
        assert is_retryable(error_data["error_class"]) is False
        assert error_data["error"] == (
            "The agent's model configuration is invalid (models.json "
            "schema_invalid), so the request could not start. Retrying will "
            "not help; an administrator must fix the model configuration."
        )
        # 原始 vendor 报错文本与 typebox 细节都不进 SSE 负载
        for leaked in ("No API key", "Use /login", "/srv/secret", "contextWindow"):
            assert leaked not in error_ev, leaked
        event_types = [e.split("\n")[0].replace("event: ", "") for e in events if e.strip()]
        assert event_types[-1] == "done"

    @pytest.mark.asyncio
    async def test_stream_prompt_send_failure_without_config_evidence_stays_transport_error(self):
        """无证据不猜（分类失败的默认是既有 send_error，不是新类）：
        ① 宿主侧 PiRpcError（传输/进程失败）—— 环里即使有配置块也沿用；
        ② vendor 拒绝但环里没有配置块 —— 同样沿用（不做 vendor 报错文本
        匹配：仓内先例以类型/证据分类，不解析文案）。"""
        from app.agent_pi_bridge import PiVendorReportedError
        from app.services.chat.pi_rpc_client import PiStderrDiagnostics

        cases = [
            ("host_side_failure_with_config_block",
             PiRpcError("Pi process stopped"), True),
            ("vendor_rejected_without_config_block",
             PiVendorReportedError("No API key found for the selected model"), False),
        ]
        for name, exc, with_block in cases:
            rpc = MagicMock()
            rpc.request = AsyncMock(side_effect=exc)
            rpc.events = asyncio.Queue()
            ring = PiStderrDiagnostics()
            if with_block:
                ring.record("Warning: models.json error: Invalid models.json schema:")
            rpc.stderr_diagnostics = ring
            bridge = PiBridge(rpc=rpc)

            events = [ev async for ev in bridge.stream_prompt("test")]

            error_ev = next(e for e in events if "task_error" in e)
            error_data = json.loads(error_ev.split("data: ", 1)[1])
            assert error_data["error_class"] == "transport_error", name
            assert error_data["error"] == PiBridge._PROMPT_SEND_ERROR_TEXT, name
            assert "model configuration" not in error_ev, name

    def test_prompt_send_failure_classifier_contract(self):
        """``_prompt_send_failure`` 的封闭契约（非流路径的 ``rt_ev.settle``
        同用它）：只有「vendor 明确拒绝」∧「环里有合法 typed 配置块」才判
        配置无效；其余一律 ``pi_send_error``，且分类器自身绝不抛。"""
        from app.agent_pi_bridge import PiVendorReportedError
        from app.services.chat.pi_rpc_client import PiStderrDiagnostics

        def _bridge(ring):
            rpc = MagicMock()
            rpc.events = asyncio.Queue()
            if ring is not None:
                rpc.stderr_diagnostics = ring
            return PiBridge(rpc=rpc)

        with_block = PiStderrDiagnostics()
        with_block.record("Warning: models.json error: Failed to parse models.json: oops SECRET")
        failure_class, text = _bridge(with_block)._prompt_send_failure(
            PiVendorReportedError("vendor said SECRET"),
        )
        assert failure_class == "pi_models_config_error"
        assert "models.json parse_error" in text
        assert "SECRET" not in text and "oops" not in text  # 自由文本不出面

        assert _bridge(with_block)._prompt_send_failure(
            PiRpcError("Pi process stopped"),   # 宿主侧失败：有配置块也不改判
        ) == ("pi_send_error", PiBridge._PROMPT_SEND_ERROR_TEXT)
        assert _bridge(PiStderrDiagnostics())._prompt_send_failure(
            PiVendorReportedError("y"),          # vendor 拒绝但无配置块
        )[0] == "pi_send_error"
        assert _bridge(None)._prompt_send_failure(
            PiVendorReportedError("y"),          # 未打桩的 MagicMock 环：非 dict 块不采信
        )[0] == "pi_send_error"

        class _BrokenRpc:
            events = asyncio.Queue()

            @property
            def stderr_diagnostics(self):
                raise RuntimeError("ring unavailable")

        assert PiBridge(rpc=_BrokenRpc())._prompt_send_failure(
            PiVendorReportedError("y"),
        ) == ("pi_send_error", PiBridge._PROMPT_SEND_ERROR_TEXT)

    def test_prompt_send_failure_evidence_gate_excludes_non_blocking_categories(self):
        """review R3-P3-1：证据门只认让会话模型无法成立的四个类别。vendor 也有
        **瞬态**的 prompt 拒绝（压缩进行中 / "Agent is already processing" /
        扩展 input handler 抛错 / OAuth 网络不可用）——环里若是
        availability_refresh 或 unknown 块，配置文件可能合法，不得把瞬态
        拒绝判成"重试无用"的 config_error。"""
        from app.agent_pi_bridge import PiVendorReportedError
        from app.services.chat.pi_rpc_client import (
            MODELS_JSON_CATEGORIES,
            MODELS_JSON_PROMPT_BLOCKING_CATEGORIES,
            PiStderrDiagnostics,
        )

        transient = PiVendorReportedError(
            "Agent is already processing. Specify streamingBehavior ('steer' or "
            "'followUp') to queue the message."
        )
        for line, expected in (
            ("Warning: models.json error: Invalid models.json schema:", "pi_models_config_error"),
            ("Warning: models.json error: Failed to parse models.json: oops", "pi_models_config_error"),
            ("Warning: models.json error: Failed to load models.json: EACCES", "pi_models_config_error"),
            ('Warning: models.json error: Provider "webgis": "baseUrl" is required', "pi_models_config_error"),
            ("Warning: models.json error: Availability refresh: network unreachable", "pi_send_error"),
            ("Warning: models.json error: something no anchor covers", "pi_send_error"),
        ):
            ring = PiStderrDiagnostics()
            ring.record(line)
            rpc = MagicMock()
            rpc.events = asyncio.Queue()
            rpc.stderr_diagnostics = ring
            failure_class, text = PiBridge(rpc=rpc)._prompt_send_failure(transient)
            assert failure_class == expected, line
            assert ("Retrying will not help" in text) == (expected == "pi_models_config_error")
        # 词表关系：证据门是封闭 category 词表的真子集
        assert MODELS_JSON_PROMPT_BLOCKING_CATEGORIES < set(MODELS_JSON_CATEGORIES)
        assert MODELS_JSON_PROMPT_BLOCKING_CATEGORIES == {
            "schema_invalid", "parse_error", "load_error", "provider_composition",
        }

    @pytest.mark.asyncio
    async def test_prompt_nonstream_config_error_records_fine_class(self, monkeypatch):
        """非流式分支（HTTP 面仍 502，与改动前一致）：rt_ev 记细类
        ``pi_models_config_error``，prompt() 照旧抛 PiRpcError，失败后仍发
        abort（#790 B-6 对齐不变）。review R3-P3-4。"""
        import app.agent_pi_bridge as bridge_mod
        from app.agent_pi_bridge import PiVendorReportedError
        from app.lib.runtime.evidence import TurnEvidence
        from app.services.chat.pi_rpc_client import PiStderrDiagnostics

        created = []

        class _RecordingTurnEvidence(TurnEvidence):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                created.append(self)

        monkeypatch.setattr(bridge_mod, "TurnEvidence", _RecordingTurnEvidence)

        ring = PiStderrDiagnostics()
        ring.record("Warning: models.json error: Invalid models.json schema:")
        rpc = MagicMock()
        commands = []

        async def request(cmd, data=None):
            commands.append(cmd)
            if cmd == "prompt":
                raise PiVendorReportedError("No API key found for the selected model")
            return {"ok": True}

        rpc.request = AsyncMock(side_effect=request)
        rpc.events = asyncio.Queue()
        rpc.stderr_diagnostics = ring
        bridge = PiBridge(rpc=rpc)

        with pytest.raises(PiRpcError, match="No API key found"):
            await bridge.prompt("hi", session_id="sess-cfg-invalid")

        assert created, "non-stream path must build a TurnEvidence"
        assert created[-1].outcome.failure_class == "pi_models_config_error"
        assert commands.count("prompt") == 1
        # 失败后仍发 abort 的 #790 B-6 对齐由 test_pi_bridge_lock.py::
        # test_prompt_send_failure_sends_abort 锁定（abort 走 issue()，不经 request）。

    @pytest.mark.asyncio
    async def test_stream_prompt_total_budget_error_carries_error_class(self, monkeypatch):
        """INV-7: whole-turn budget exhaustion error carries error_class
        (pi_turn_budget → turn_timeout), even while events keep flowing."""
        monkeypatch.setattr("app.agent_pi_bridge.PI_HEARTBEAT_INTERVAL", 0.01)
        monkeypatch.setattr("app.agent_pi_bridge.PI_EVENT_STREAM_TIMEOUT", 10.0)
        monkeypatch.setattr("app.agent_pi_bridge.PI_TURN_TOTAL_TIMEOUT", 0.05)

        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.request = AsyncMock()  # returns immediately; a feeder drips events

        async def drip():
            while True:
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "x"},
                })
                await asyncio.sleep(0.01)

        feeder = asyncio.ensure_future(drip())
        try:
            bridge = PiBridge(rpc=rpc)
            events = []
            async for ev in bridge.stream_prompt("drip"):
                events.append(ev)
        finally:
            feeder.cancel()

        error_ev = next(e for e in events if e.startswith("event: error"))
        error_data = json.loads(error_ev.split("data: ", 1)[1])
        assert "exceeded the total budget" in error_data["error"]
        assert error_data["error_class"] == "turn_timeout"

    @pytest.mark.asyncio
    async def test_stream_prompt_process_died_error_carries_error_class(self, monkeypatch):
        """INV-7: mid-stream subprocess death error carries error_class
        (pi_process_died → transport_error)."""
        monkeypatch.setattr("app.agent_pi_bridge.PI_HEARTBEAT_INTERVAL", 0.01)

        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        died = asyncio.Event()

        async def die_after_prompt(cmd, data=None):
            if cmd == "prompt":
                await asyncio.sleep(0.01)
                died.set()

        rpc.request = AsyncMock(side_effect=die_after_prompt)
        rpc.process_died_event = died
        bridge = PiBridge(rpc=rpc)

        events = [ev async for ev in bridge.stream_prompt("die")]

        error_ev = next(e for e in events if e.startswith("event: error"))
        error_data = json.loads(error_ev.split("data: ", 1)[1])
        assert "process exited unexpectedly" in error_data["error"]
        assert error_data["error_class"] == "transport_error"

    # ─── Session attribution regression tests (review §3 item 1) ────────────

    @pytest.mark.asyncio
    async def test_stream_prompt_drains_stale_events_from_prior_turn(self):
        """Residual events from a prior turn must not bleed into this turn's SSE.

        Regression for the singleton-bridge attribution bug: one shared queue
        served all sessions, a prior turn's leftover events (after timeout or
        client disconnect) were dequeued by the next turn and stamped with the
        new session_id. stream_prompt must drain stale events at turn start.
        """
        rpc = MagicMock()
        rpc.events = asyncio.Queue(maxsize=1024)
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        # Seed the queue with a stale event from a *prior* turn (e.g. one whose
        # consumer timed out before reaching agent_end).
        stale_event = {
            "type": "message_update",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "STALE FROM PRIOR TURN"}]},
            "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "STALE FROM PRIOR TURN"},
        }
        await rpc.events.put(stale_event)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                # This turn's own events arrive only AFTER the prompt is sent.
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "fresh"},
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)

        events = []
        async for ev in bridge.stream_prompt("next turn", session_id="sess-B"):
            events.append(ev)

        # The stale event's content must NOT appear in this turn's SSE stream.
        joined = "\n".join(events)
        assert "STALE FROM PRIOR TURN" not in joined, (
            "stale event from prior turn leaked into this turn's SSE stream"
        )
        # The fresh event's content must still flow.
        assert "fresh" in joined

    @pytest.mark.asyncio
    async def test_stream_prompt_attributes_events_to_request_session(self):
        """Every emitted SSE carries the request's session_id, not bridge state.

        Locks turn-scoped attribution: the session_id stamped on SSE payloads
        comes from the request argument, not a mutable instance field a prior
        turn could have overwritten.
        """
        rpc = MagicMock()
        rpc.events = asyncio.Queue(maxsize=1024)
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "hello"},
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)

        events = []
        async for ev in bridge.stream_prompt("hi", session_id="sess-attrib-target"):
            events.append(ev)

        # Every SSE payload that carries a session_id must carry THIS turn's id.
        for ev in events:
            if "session_id" in ev:
                assert '"session_id": "sess-attrib-target"' in ev, (
                    f"SSE payload attributed to wrong session: {ev!r}"
                )

    @pytest.mark.asyncio
    async def test_stream_prompt_lock_serializes_concurrent_turns(self):
        """The whole-turn lock serializes turns: turn B cannot send its prompt
        until turn A has fully drained and emitted its final ``done``.

        Without the lock (old behavior: lock only around the send RPC), turn B's
        ``request("prompt")`` would run while turn A is still draining the shared
        queue, so both turns' events interleave in the queue and get attributed
        to whichever session drains them. This test pins the invariant directly:
        while turn A is parked mid-drain (waiting on ``events.get()`` for its
        agent_end), turn B must still be blocked on the lock and must NOT have
        sent its prompt yet.
        """
        rpc = MagicMock()
        rpc.events = asyncio.Queue(maxsize=1024)
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        # Turn A's send returns immediately after emitting one non-terminal
        # event; its drain loop then parks on events.get() waiting for
        # agent_end, which a feeder task supplies only after `a_release`.
        a_drained_first_event = asyncio.Event()
        a_release = asyncio.Event()
        b_prompt_sent = asyncio.Event()

        async def fake_request_a(cmd, data=None):
            if cmd == "prompt":
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "AAA"},
                })

        async def fake_request_b(cmd, data=None):
            if cmd == "prompt":
                b_prompt_sent.set()
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "BBB"},
                })
                await rpc.events.put({"type": "agent_end", "willRetry": False})
                await rpc.events.put({"type": "agent_settled"})

        async def feed_a_agent_end():
            """Wait until turn A has drained its first event, then hold for release."""
            await a_drained_first_event.wait()
            await a_release.wait()
            await rpc.events.put({"type": "agent_end", "willRetry": False})
            await rpc.events.put({"type": "agent_settled"})

        a_events: list[str] = []
        b_events: list[str] = []

        async def run_a():
            rpc.request = AsyncMock(side_effect=fake_request_a)
            async for ev in bridge.stream_prompt("A", session_id="sess-A"):
                if "AAA" in ev:
                    a_drained_first_event.set()
                a_events.append(ev)

        async def run_b():
            rpc.request = AsyncMock(side_effect=fake_request_b)
            async for ev in bridge.stream_prompt("B", session_id="sess-B"):
                b_events.append(ev)

        feeder = asyncio.ensure_future(feed_a_agent_end())
        task_a = asyncio.ensure_future(run_a())
        # Let turn A drain its first event and park in events.get().
        await asyncio.wait_for(a_drained_first_event.wait(), timeout=2.0)
        # Ensure turn A is actually parked waiting for the next event.
        await asyncio.sleep(0.02)

        # Now start turn B. Under the whole-turn lock it must block on
        # self._lock.acquire() (turn A holds it across its drain) and NOT send
        # its prompt yet. Give the scheduler a chance to run B if it could.
        task_b = asyncio.ensure_future(run_b())
        await asyncio.sleep(0.05)
        assert not b_prompt_sent.is_set(), (
            "turn B sent its prompt while turn A was still parked mid-drain — "
            "the whole-turn lock is not serializing turns (B should block on "
            "self._lock until A's drain + done completes)"
        )

        # Release turn A's agent_end; it drains to completion and releases the
        # lock, then turn B can proceed.
        a_release.set()
        await asyncio.wait_for(asyncio.gather(task_a, task_b, feeder), timeout=5.0)

        assert a_events, "turn A produced no SSE events"
        assert b_events, "turn B produced no SSE events"
        assert b_prompt_sent.is_set(), "turn B never sent its prompt after A released"
        # Turn A's events must all be attributed to sess-A, B's to sess-B.
        assert all('"session_id": "sess-A"' in e or "session_id" not in e for e in a_events)
        assert all('"session_id": "sess-B"' in e or "session_id" not in e for e in b_events)


# ============================================================================
# /pi-tools/execute endpoint tests
# ============================================================================

class TestPiToolsEndpoint:
    """Test the /pi-tools/execute endpoint dispatches to real GIS tools."""

    @pytest.mark.asyncio
    async def test_execute_known_tool(self):
        """A tool registered in ToolRegistry can be executed."""
        registry = ToolRegistry()
        registry.register(
            "pi_test_echo",
            "Echo back the input",
            lambda msg: f"echo:{msg}",
            parameters={
                "type": "object",
                "properties": {"msg": {"type": "string"}},
                "required": ["msg"],
            },
        )
        set_tool_registry(registry)

        req = PiToolRequest(toolCallId="tc-1", name="webgis_execute", arguments={"toolName": "pi_test_echo", "arguments": {"msg": "hello"}}, sessionId="sess-pi-tools")
        resp = await dispatch_tool(req)
        assert resp.toolCallId == "tc-1"
        assert not resp.isError
        assert "echo:hello" in resp.content[0]["text"]

    @pytest.mark.asyncio
    async def test_execute_unknown_tool_returns_error(self):
        """Unknown tool returns isError=True with helpful message."""
        registry = ToolRegistry()
        set_tool_registry(registry)

        req = PiToolRequest(toolCallId="tc-2", name="webgis_execute", arguments={"toolName": "does_not_exist", "arguments": {}}, sessionId="sess-pi-tools")
        resp = await dispatch_tool(req)
        assert resp.isError
        assert "not found" in resp.content[0]["text"].lower()

    @pytest.mark.asyncio
    async def test_execute_tool_with_exception_returns_error_content(self):
        """Tool that raises returns error content (registry catches and normalizes)."""
        registry = ToolRegistry()
        registry.register(
            "pi_test_fail",
            "Always fails",
            lambda: (_ for _ in ()).throw(RuntimeError("boom")),
            parameters={"type": "object", "properties": {}},
        )
        set_tool_registry(registry)

        req = PiToolRequest(toolCallId="tc-3", name="webgis_execute", arguments={"toolName": "pi_test_fail", "arguments": {}}, sessionId="sess-pi-tools")
        resp = await dispatch_tool(req)
        # The registry catches exceptions and returns a structured error dict.
        # pi_tools wraps it as content with isError=False so the LLM can read
        # the error details and decide how to recover.
        assert resp.isError is True
        assert resp.details.get("error_type") == "RuntimeError"

    @pytest.mark.asyncio
    async def test_execute_async_tool(self):
        """Async tools are awaited correctly."""
        registry = ToolRegistry()

        async def async_tool(x):
            return f"async:{x}"

        registry.register(
            "pi_test_async",
            "Async test tool",
            async_tool,
            parameters={
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": ["x"],
            },
        )
        set_tool_registry(registry)

        req = PiToolRequest(toolCallId="tc-4", name="webgis_execute", arguments={"toolName": "pi_test_async", "arguments": {"x": "42"}}, sessionId="sess-pi-tools")
        resp = await dispatch_tool(req)
        assert not resp.isError
        assert "async:42" in resp.content[0]["text"]

    @pytest.mark.asyncio
    async def test_session_id_passed_to_dispatch(self):
        """sessionId is forwarded to registry.dispatch."""
        registry = ToolRegistry()
        captured: list[str] = []

        async def session_tool(name: str, session_id: str = None):
            captured.append(session_id)
            return f"sid={session_id}"

        registry.register(
            "pi_test_session",
            "Session-aware tool",
            session_tool,
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "session_id": {"type": "string"},
                },
                "required": ["name"],
            },
        )
        set_tool_registry(registry)

        req = PiToolRequest(
            toolCallId="tc-5",
            name="webgis_execute",
            arguments={"toolName": "pi_test_session", "arguments": {"name": "x"}},
            sessionId="my-session-1",
        )
        resp = await dispatch_tool(req)
        assert not resp.isError
        assert captured == ["my-session-1"]
        assert "sid=my-session-1" in resp.content[0]["text"]


class TestClearSessionRoute:
    """Test clear_session route delegates to the engine and does not require the Pi bridge.

    These behavioral tests replace the old source-text inspection
    (``assert source no longer has a product engine flag``). The original concern was a
    dead/inline Pi conditional branch in clear_session; the route now uses the
    ``_use_pi_bridge()`` helper. We verify the observable behavior instead: with
    ``pi_bridge is None`` (default), clearing a session delegates to the engine
    and never touches the Pi bridge.
    """

    @pytest.mark.asyncio
    async def test_clear_session_delegates_to_engine_when_pi_disabled(self):
        """With pi_bridge=None, clear_session calls engine.clear_session and returns 200.

        This is the real behavior the old source-inspection guarded: the legacy
        (non-Pi) path must work end-to-end and not depend on a Pi branch.
        """
        import app.api.routes.chat as chat_module

        mock_engine = MagicMock()
        mock_engine.clear_session = AsyncMock(return_value=True)
        # pi_bridge 默认就是 None（模块级占位），_use_pi_bridge() 应返回 False
        assert chat_module.pi_bridge is None, "测试前提：pi_bridge 未初始化"
        assert chat_module._use_pi_bridge() is False

        with patch.object(chat_module, "engine", mock_engine):
            resp = await chat_module.clear_session(
                session_id="sess-1",
                _user={"user_id": "anonymous"},
                owner_token=None,
            )

        # 委托给 engine.clear_session，带 user_id / owner_token
        mock_engine.clear_session.assert_awaited_once_with(
            "sess-1", user_id="anonymous", owner_token=None,
        )
        # #1239 后路由返回 response_model=ClearSessionResponse（生产行为），
        # 不再是裸 dict。
        assert resp.status == "ok"

    @pytest.mark.asyncio
    async def test_clear_session_returns_404_when_not_found(self):
        """When engine.clear_session returns False, route raises 404 (not a Pi error)."""
        import app.api.routes.chat as chat_module
        from fastapi import HTTPException

        mock_engine = MagicMock()
        mock_engine.clear_session = AsyncMock(return_value=False)

        with patch.object(chat_module, "engine", mock_engine):
            with pytest.raises(HTTPException) as exc_info:
                await chat_module.clear_session(
                    session_id="missing",
                    _user={"user_id": "u1"},
                    owner_token=None,
                )
        assert exc_info.value.status_code == 404


# ============================================================================
# #855: agent_end is not final — vendor auto-retry / continuation runs must
# not truncate the turn. The vendor emits agent_end{willRetry:true} before an
# auto-retry and may continue even a willRetry=false run (compaction overflow
# recovery, queued follow-ups); agent_settled is the sole final signal.
# ============================================================================

def _retry_event_sequence() -> list[dict]:
    """A faithful vendor turn with one transient 429 → auto-retry → recovery.

    Mirrors vendor/pi agent-session.ts: failed run emits its accumulated
    snapshot, then agent_end{willRetry:true}; _prepareRetry emits
    auto_retry_start (backoff) and the retried run emits a fresh snapshot and
    the final agent_end{willRetry:false} + agent_settled.
    """
    return [
        # Attempt 1: partial text, then a retryable error ends the run.
        {
            "type": "message_update",
            "message": {"role": "assistant",
                        "content": [{"type": "text", "text": "truncated partial"}]},
            "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "truncated partial"},
        },
        {
            "type": "agent_end",
            "willRetry": True,
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "q"}]},
                {"role": "assistant", "stopReason": "error",
                 "content": [{"type": "text", "text": ""}]},
            ],
        },
        {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3,
         "delayMs": 2000, "errorMessage": "429 rate limited"},
        # Attempt 2: the recovered run supersedes the failed one.
        {
            "type": "message_update",
            "message": {"role": "assistant",
                        "content": [{"type": "text", "text": "recovered final answer"}]},
            "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "recovered final answer"},
        },
        {
            "type": "agent_end",
            "willRetry": False,
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "q"}]},
                {"role": "assistant",
                 "content": [{"type": "text", "text": "recovered final answer"}]},
            ],
        },
        {"type": "agent_settled"},
    ]


class TestPiEmptyCompletion:
    """D04：Pi 回合没有任何用户可见正文时不得伪装成成功答复。"""

    @pytest.mark.asyncio
    async def test_stream_prompt_empty_final_answer_is_task_error_not_success(self):
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                await rpc.events.put({
                    "type": "message_update",
                    "message": {"role": "assistant", "content": []},
                    "assistantMessageEvent": {
                        "type": "thinking_delta", "contentIndex": 0,
                        "delta": "still reasoning, never answers",
                    },
                })
                await rpc.events.put({
                    "type": "agent_end",
                    "willRetry": False,
                    "messages": [
                        {"role": "user", "content": [{"type": "text", "text": "q"}]},
                        {"role": "assistant", "content": []},
                    ],
                })
                await rpc.events.put({"type": "agent_settled"})

        rpc.request = AsyncMock(side_effect=fake_request)

        events = []
        async for ev in bridge.stream_prompt("q"):
            events.append(ev)

        event_types = [
            line[len("event: "):]
            for ev in events if ev.strip()
            for line in ev.split("\n")
            if line.startswith("event: ")
        ]
        assert "task_complete" not in event_types, event_types
        assert "task_error" in event_types, event_types
        error_frame = next(e for e in events if e.startswith("event: task_error"))
        assert '"error_class": "empty_result"' in error_frame
        assert "模型返回了空响应" in error_frame
        assert event_types[-1] == "done"


class TestVendorAutoRetryTurns:
    """#855 regression: turns must drain to agent_settled, not the first agent_end."""

    @pytest.mark.asyncio
    async def test_prompt_waits_through_vendor_auto_retry(self):
        """prompt() must return the RETRIED run's answer, not truncate at the
        first agent_end{willRetry:true} (which carries the error run)."""
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                for ev in _retry_event_sequence():
                    await rpc.events.put(ev)

        rpc.request = AsyncMock(side_effect=fake_request)

        result = await asyncio.wait_for(bridge.prompt("q"), timeout=5.0)
        assert result["content"] == "recovered final answer", (
            "turn truncated at the retrying agent_end: the vendor's recovered "
            "answer was lost"
        )

    @pytest.mark.asyncio
    async def test_stream_prompt_retry_notice_before_task_complete(self):
        rpc = MagicMock()
        rpc.events = asyncio.Queue()
        rpc.start = AsyncMock()
        rpc.stop = AsyncMock()
        bridge = PiBridge(rpc=rpc)

        async def fake_request(cmd, data=None):
            if cmd == "prompt":
                for ev in _retry_event_sequence():
                    await rpc.events.put(ev)

        rpc.request = AsyncMock(side_effect=fake_request)

        events = []
        async for ev in bridge.stream_prompt("q"):
            events.append(ev)

        event_types: list[str] = []
        for e in events:
            if not e.strip():
                continue
            for line in e.split("\n"):
                if line.startswith("event: "):
                    event_types.append(line[len("event: "):])

        # Exactly one task_complete, and it is the LAST structured event
        # before done — the retrying agent_end must not close the stream.
        assert event_types.count("task_complete") == 1, event_types
        assert event_types[-1] == "done"
        assert event_types[-2] == "task_complete", event_types
        # D05: retry notices are lifecycle status, never assistant content.
        # They must not enter the streamed answer body that the client
        # concatenates into the visible final message.
        assert "pi_ui" in event_types, event_types
        retry_content_frames = [
            e for e in events
            if e.startswith("event: content") and "自动重试" in e
        ]
        assert retry_content_frames == [], retry_content_frames
        pi_ui_frames = [e for e in events if e.startswith("event: pi_ui")]
        assert any("自动重试" in e and '"kind": "status"' in e for e in pi_ui_frames), pi_ui_frames
        # The recovered run's tokens flowed after the failed attempt's.
        assert "recovered final answer" in "\n".join(events)
        # The failed attempt's partial must not win the task_complete summary.
        task_complete = next(e for e in events if e.startswith("event: task_complete"))
        assert "recovered final answer" in task_complete
        assert "truncated partial" not in task_complete
