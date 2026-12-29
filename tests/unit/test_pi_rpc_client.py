"""Unit tests for app.services.chat.pi_rpc_client.PiRpcClient.

Tests subprocess initialization, request-response matching, and event queueing.
"""
import asyncio
import contextlib
import gc
import json
import subprocess
import weakref
from pathlib import Path

import pytest
from unittest.mock import MagicMock, patch, AsyncMock
import unittest.mock

from app.services.chat.pi_rpc_client import (
    PiRpcClient,
    PiRpcError,
    PiStderrDiagnostics,
    PiVendorReportedError,
)


class DummyPipe:
    """Minimal file-like object for tests: supports both readline() and
    read(1). The production PiRpcClient._readline_bounded uses read(1)
    so it can cap line length; older tests that only stubbed readline
    would AttributeError on the new path.

    Returns bytes throughout — real subprocess.Popen.stdout yields bytes,
    and the production reader treats them as such."""

    def __init__(self, lines):
        # Keep both views over the same source so readline() and read(1)
        # see consistent state. Each entry is a str (no trailing newline);
        # we encode and add the newline on demand.
        self._lines = list(lines)
        self._pending = b""

    def _next_line_bytes(self) -> bytes:
        if not self._lines:
            return b""
        return self._lines.pop(0).encode() + b"\n"

    def readline(self):
        if self._pending:
            line = self._pending
            self._pending = b""
            return line
        return self._next_line_bytes()

    def read(self, n: int = -1):
        if n == -1:
            return self.readline()
        if not self._pending:
            self._pending = self._next_line_bytes()
            if not self._pending:
                return b""
        ch, self._pending = self._pending[:1], self._pending[1:]
        return ch


@pytest.mark.asyncio
async def test_start_popen_uses_binary_pipes(monkeypatch, tmp_path):
    """start() must spawn Popen with text=False — text pipes TypeError the reader."""
    from app.services.chat import pi_rpc_client as mod

    captured = {}

    def fake_popen(*args, **kwargs):
        captured["args"] = args[0] if args else kwargs.get("args")
        captured["kwargs"] = kwargs
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = DummyPipe([])
        proc.stderr = DummyPipe([])
        proc.poll.return_value = None
        return proc

    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    # 本测试聚焦管道/spawn 参数：native dump 走 strict 路径（无 registry 即
    # raise），与二进制管道无关，patch 掉以隔离。
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda _p: tmp_path / "native-tools.json",
    )
    # CI 不构建 vendor/pi dist：rpc-entry 前置条件由测试自备。
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    client = mod.PiRpcClient(pi_rpc_entry=entry)
    monkeypatch.setattr(client, "_wait_for_ready", AsyncMock(return_value=None))
    try:
        await client.start()
    finally:
        if client._reader_task:
            client._reader_task.cancel()
        if client._stderr_task:
            client._stderr_task.cancel()

    assert captured["kwargs"].get("text") is False
    assert captured["kwargs"].get("universal_newlines") in (None, False)
    spawn = list(captured["args"] or [])
    assert "--no-builtin-tools" in spawn
    assert "--mode" in spawn and "rpc" in spawn


@pytest.mark.asyncio
async def test_start_dumps_native_tools_from_live_registry(monkeypatch, tmp_path):
    """Spawn writes live-registry native schemas for the extension to register."""
    from app.agent_pi_bridge import set_tool_registry
    from app.services.chat import pi_rpc_client as mod
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    init_tools(registry)
    set_tool_registry(registry)

    captured = {}

    def fake_popen(*args, **kwargs):
        captured["env"] = kwargs.get("env") or {}
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = DummyPipe([])
        proc.stderr = DummyPipe([])
        proc.poll.return_value = None
        return proc

    monkeypatch.setattr(mod, "PI_AGENT_DIR", tmp_path)
    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    # CI 不构建 vendor/pi dist：rpc-entry 前置条件由测试自备。
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    client = mod.PiRpcClient(pi_rpc_entry=entry)
    monkeypatch.setattr(client, "_wait_for_ready", AsyncMock(return_value=None))
    try:
        await client.start()
    finally:
        if client._reader_task:
            client._reader_task.cancel()
        if client._stderr_task:
            client._stderr_task.cancel()

    path = captured["env"].get("WEBGIS_NATIVE_TOOLS_PATH")
    assert path
    text = Path(path).read_text(encoding="utf-8")
    assert "webgis_map_intent" in text
    assert "query_local_poi" in text
    assert "webgis_cartography_status" in text


def test_readline_bounded_accepts_text_pipe():
    """Defensive: a text-mode pipe must not TypeError the reader."""
    client = PiRpcClient()

    class TextPipe:
        def __init__(self):
            self._data = "ok\n"

        def read(self, n=1):
            if not self._data:
                return ""
            ch, self._data = self._data[0], self._data[1:]
            return ch

    mock_proc = MagicMock()
    mock_proc.stdout = TextPipe()
    client._process = mock_proc
    line = client._readline_bounded()
    assert line == b"ok\n"


@pytest.mark.asyncio
async def test_pi_rpc_client_request_response_matching():
    client = PiRpcClient()

    # Create mock Popen process with pre-seeded responses
    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    mock_proc.stdout = DummyPipe([
        json.dumps({"type": "response", "id": "1", "success": True, "data": {"status": "ok"}}),
    ])
    mock_proc.stderr = DummyPipe([])
    mock_proc.poll.return_value = None

    client._process = mock_proc
    future = asyncio.get_running_loop().create_future()
    client._pending_requests["1"] = future
    client._reader_task = asyncio.create_task(client._read_responses())

    try:
        # Wait for reader to process the line
        result = await asyncio.wait_for(future, timeout=2.0)
        assert result == {"status": "ok"}
    finally:
        if client._reader_task:
            client._reader_task.cancel()


@pytest.mark.asyncio
async def test_pi_rpc_client_events_queueing():
    client = PiRpcClient()

    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    mock_proc.stdout = DummyPipe([
        json.dumps({"type": "message_update", "content": "hello"}),
    ])
    mock_proc.stderr = DummyPipe([])
    mock_proc.poll.return_value = None

    client._process = mock_proc
    client._reader_task = asyncio.create_task(client._read_responses())

    try:
        event = await asyncio.wait_for(client.events.get(), timeout=2.0)
        assert event == {"type": "message_update", "content": "hello"}
    finally:
        if client._reader_task:
            client._reader_task.cancel()


@pytest.mark.asyncio
async def test_pi_rpc_client_process_died_flag():
    client = PiRpcClient()

    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    mock_proc.stdout = DummyPipe([])  # Immediate EOF
    mock_proc.stderr = DummyPipe([])
    mock_proc.poll.return_value = 1

    client._process = mock_proc
    await client._read_responses()

    assert client.process_died is True
    # The dead process reference must be cleared so start() can respawn
    # (its guard is `if self._process is not None: return`). Previously
    # _process_died was set but _process kept pointing at the dead Popen,
    # permanently blocking respawn.
    assert client._process is None


@pytest.mark.asyncio
async def test_process_not_cleared_when_still_alive_on_cancellation():
    """On the stop()-cancellation path, the process may still be alive
    (mid-terminate). The reader's finally must NOT clear _process in that
    case - stop()'s own finally handles the final clearing. The poll() guard
    prevents a premature clear.
    """
    client = PiRpcClient()

    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    mock_proc.stdout = DummyPipe(["x"])  # not empty, but we cancel before reading
    mock_proc.stderr = DummyPipe([])
    mock_proc.poll.return_value = None  # still alive

    client._process = mock_proc
    # Simulate the reader being cancelled (as stop() does).
    client._reader_task = asyncio.create_task(client._read_responses())
    await asyncio.sleep(0)  # let it start
    client._reader_task.cancel()
    try:
        await client._reader_task
    except asyncio.CancelledError:
        pass

    # _process should still be the mock (not cleared) because poll() is None.
    # stop()'s finally would handle clearing it.
    assert client._process is mock_proc


@pytest.mark.asyncio
async def test_start_can_respawn_after_natural_death(monkeypatch, tmp_path):
    """After the process dies naturally (EOF + poll=dead), start() must not
    early-return on the `if self._process is not None: return` guard.

    Previously _process was never cleared, so start() silently no-opped and
    the bridge could never respawn without a full app restart.

    We verify the guard passes by pre-importing pi_tools (so start()'s inline
    import doesn't re-trigger numpy's subprocess chain) and mocking Popen.
    """
    # Pre-import so start()'s `from app.api.routes.pi_tools import ...` hits
    # the cached module rather than triggering a fresh import chain.
    import app.api.routes.pi_tools  # noqa: F401

    # 本测试聚焦 respawn 守卫：rpc-entry 与 native dump 均由测试自备，
    # 不依赖 vendor/pi dist（CI 不构建）与进程内全局 registry 状态。
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda _p: tmp_path / "native-tools.json",
    )
    client = PiRpcClient(pi_rpc_entry=entry)

    # Simulate a process that already died: _process cleared by the reader's
    # finally (as tested above), _process_died set.
    client._process = None
    client._process_died = True

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    mock_proc.stdin = MagicMock()

    with patch.object(PiRpcClient, "_read_responses", new_callable=AsyncMock), \
         patch.object(PiRpcClient, "_read_stderr", new_callable=AsyncMock), \
         patch("app.services.chat.pi_rpc_client.subprocess.Popen", return_value=mock_proc), \
         patch("app.api.routes.pi_tools.get_bridge_secret", return_value="test-secret"), \
         patch.object(PiRpcClient, "_wait_for_ready", new_callable=AsyncMock):
        await client.start()

    # start() did NOT early-return - it assigned the spawned process.
    assert client._process is mock_proc, "start() should have spawned a new process, not early-returned"


@pytest.mark.asyncio
async def test_vendor_rejection_raises_vendor_reported_subclass(monkeypatch, tmp_path):
    """GOAL-20261128-01：vendor 以 success:false 明确拒绝 → PiVendorReportedError
    （PiRpcError 子类：既有 except PiRpcError 处理照旧生效）。"""
    client = PiRpcClient(pi_rpc_entry=tmp_path / "rpc-entry.js")
    future: asyncio.Future = asyncio.get_running_loop().create_future()
    client._pending_requests["7"] = future

    await client._handle_response({
        "id": "7", "type": "response", "command": "prompt",
        "success": False, "error": "No API key found for the selected model",
    })

    exc = future.exception()
    assert isinstance(exc, PiVendorReportedError)
    assert isinstance(exc, PiRpcError)
    assert str(exc) == "No API key found for the selected model"
    assert client._pending_requests == {}
    # 成功响应不受影响
    ok: asyncio.Future = asyncio.get_running_loop().create_future()
    client._pending_requests["8"] = ok
    await client._handle_response({"id": "8", "type": "response", "success": True, "data": {"x": 1}})
    assert ok.result() == {"x": 1}


@pytest.mark.asyncio
async def test_start_resets_stderr_diagnostics_per_generation(monkeypatch, tmp_path):
    """GOAL-20261128-01：stderr 诊断环按代归属 —— respawn 即新环。否则上一代
    的 models.json 配置块会残留，把新一代的传输失败误判成配置错误。"""
    import app.api.routes.pi_tools  # noqa: F401 — 同上：预热 import 链

    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda _p: tmp_path / "native-tools.json",
    )
    client = PiRpcClient(pi_rpc_entry=entry)
    previous_ring = client.stderr_diagnostics
    previous_ring.record("Warning: models.json error: Invalid models.json schema:")
    assert "models_config" in previous_ring.typed_projection()

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    mock_proc.stdin = MagicMock()

    with patch.object(PiRpcClient, "_read_responses", new_callable=AsyncMock), \
         patch.object(PiRpcClient, "_read_stderr", new_callable=AsyncMock), \
         patch("app.services.chat.pi_rpc_client.subprocess.Popen", return_value=mock_proc), \
         patch("app.api.routes.pi_tools.get_bridge_secret", return_value="test-secret"), \
         patch.object(PiRpcClient, "_wait_for_ready", new_callable=AsyncMock):
        await client.start()

    assert client.stderr_diagnostics is not previous_ring
    assert client.stderr_diagnostics.typed_projection() == {
        "window_lines": 0, "vendor_diagnostic_lines": 0,
    }


@pytest.mark.asyncio
async def test_stderr_reader_records_into_its_own_generation_ring(tmp_path):
    """review R3-P3-2：读循环绑定**本代**环对象。lazy respawn 不先 stop() 旧读
    循环 —— 旧进程 EOF 前的迟到行必须落进旧环，不得进新环成为伪证据。"""
    client = PiRpcClient(pi_rpc_entry=tmp_path / "rpc-entry.js")
    old_ring = client.stderr_diagnostics
    # 模拟 respawn 换环后，旧读循环才读到旧进程的迟到行
    client._stderr_diagnostics = PiStderrDiagnostics()
    late = MagicMock()
    late.stderr = DummyPipe([
        "Warning: models.json error: Invalid models.json schema:",
        "listening on rpc",
    ])

    await client._read_stderr(late, ring=old_ring)

    assert "models_config" in old_ring.typed_projection()
    assert client.stderr_diagnostics.typed_projection() == {
        "window_lines": 0, "vendor_diagnostic_lines": 0,
    }
    # 未显式传环的旧调用形态：落进当前环
    fresh = MagicMock()
    fresh.stderr = DummyPipe(["Error: model fallback engaged (a -> b)"])
    await client._read_stderr(fresh)
    assert client.stderr_diagnostics.typed_projection()["vendor_diagnostic_lines"] == 1


async def test_pi_rpc_client_fail_all_pending_resolves_futures():
    """REVIEW-P1-3 / AGENT-05 regression: fail_all_pending must resolve any
    still-pending request future with PiRpcError. Without this, an in-flight
    prompt that gets aborted sits waiting for a response that will never come
    and the stream consumer hangs the full 30s timeout.
    """
    client = PiRpcClient()

    f1 = asyncio.get_running_loop().create_future()
    f2 = asyncio.get_running_loop().create_future()
    client._pending_requests["1"] = f1
    client._pending_requests["2"] = f2

    client.fail_all_pending("abort requested")

    assert f1.done() and f1.exception() is not None
    assert f2.done() and f2.exception() is not None
    assert "abort requested" in str(f1.exception())
    assert client._pending_requests == {}


async def test_pi_bridge_abort_calls_rpc_and_fails_pending():
    """REVIEW-P1-3 regression: chat.py:320 calls `pi_bridge.abort()` during
    session deletion. ADR-0031 removed the method, leaving the call to
    AttributeError into a swallowed `except Exception` — the in-flight Pi
    prompt kept consuming tokens and writing files after deletion.

    Verify the bridge now (a) calls request("abort") on the RPC client and
    (b) fails any in-flight prompt future, so stream consumers don't sit
    waiting for a response that will never come.
    """
    from unittest.mock import AsyncMock

    from app.agent_pi_bridge import PiBridge
    from app.services.chat.pi_rpc_client import PiRpcError

    bridge = PiBridge.__new__(PiBridge)  # skip __init__ — we mock _rpc directly
    rpc = AsyncMock()
    rpc.request = AsyncMock(return_value={"ok": True})
    # fail_all_pending is sync; AsyncMock returns a coroutine when called
    # unless we use a plain MagicMock for it.
    from unittest.mock import MagicMock

    rpc.fail_all_pending = MagicMock()
    rpc.collect = AsyncMock(return_value={"ok": True})
    bridge._rpc = rpc

    # Seed a pending future as if a `prompt` call was awaiting a response.
    # CONC-F1: abort fails the pre-RPC SNAPSHOT of pending ids (scoped form),
    # never the unscoped fail_all_pending.
    pending = asyncio.get_running_loop().create_future()
    rpc.pending_request_ids = MagicMock(return_value={"req-1"})
    rpc.fail_pending_ids = MagicMock(
        side_effect=lambda ids, reason: pending.set_exception(PiRpcError(reason))
    )
    rpc.fail_all_pending = MagicMock()

    result = await bridge.abort()

    # ADR-0288（W07 / vendor C14）：用户级完全停止 = clear_queue → abort
    # （上游 Esc 语义 —— 不清队列时排队消息在 abort 后自行重启）。
    # G22-P1：控制面改走 issue（写相位）/collect（响应相位）拆分。
    assert rpc.issue.await_args_list == [
        unittest.mock.call("clear_queue", {}),
        unittest.mock.call("abort"),
    ]
    assert rpc.collect.await_count == 2
    assert result == {"ok": True}, (
        "collect 的返回值即 abort 结果——显式配置 return_value 后必须断言"
        "（review 修复轮 P3：恢复被迁移削弱的断言）")
    rpc.request.assert_not_called()
    rpc.fail_all_pending.assert_not_called()
    rpc.fail_pending_ids.assert_called_once_with({"req-1"}, "abort requested")
    assert pending.done()
    assert isinstance(pending.exception(), PiRpcError)
    assert "abort requested" in str(pending.exception())

# ── REVIEW-P2: Pi subprocess trust boundary ────────────────────────


class _OversizedPipe:
    """A pipe that yields one line with no newline, longer than the budget,
    followed by EOF. Records how many bytes were actually read so the test
    can assert the reader stopped at the budget rather than buffering the
    whole payload.

    Serves the payload byte-by-byte via read(1) so a bounded reader can
    stop partway through; an unbounded readline() would consume the whole
    thing in one call."""

    def __init__(self, payload: bytes):
        self._payload = payload
        self._pos = 0
        self.bytes_read = 0

    def readline(self):
        # Bounded reader uses read(1), not readline; this is here for
        # completeness only.
        chunk = self._payload[self._pos:]
        self._pos = len(self._payload)
        self.bytes_read += len(chunk)
        return chunk

    def read(self, n: int = -1):
        if n == -1:
            return self.readline()
        chunk = self._payload[self._pos:self._pos + n]
        self._pos += len(chunk)
        self.bytes_read += len(chunk)
        return chunk


@pytest.mark.asyncio
async def test_readline_bounded_drops_oversized_line(monkeypatch):
    """A stdout line exceeding MAX_STDOUT_LINE_BYTES must be dropped, not
    buffered indefinitely. The reader returns None for the oversized line,
    logs a warning, and continues — it does not OOM the worker thread.

    The contract pinned here is *bytes consumed*: the reader must stop
    reading at the budget, not slurp the whole oversized payload. A bare
    readline() has no length limit and would buffer the full 200 bytes;
    the bounded reader stops at 64.
    """
    from app.services.chat import pi_rpc_client as mod

    monkeypatch.setattr(mod, "MAX_STDOUT_LINE_BYTES", 64)

    client = mod.PiRpcClient()
    oversized = b"x" * 200  # well over the 64-byte budget, no newline
    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    pipe = _OversizedPipe(oversized)
    mock_proc.stdout = pipe
    mock_proc.stderr = DummyPipe([])
    mock_proc.poll.return_value = 1

    client._process = mock_proc
    with patch("app.services.chat.pi_rpc_client.logger") as mock_logger:
        await client._read_responses()
        dropped_warnings = [
            str(c) for c in mock_logger.warning.call_args_list
            if "Dropped stdout line" in str(c)
        ]

    # Each budget-sized chunk is logged as dropped. A plain readline() would
    # have logged zero "Dropped" warnings — it would have buffered the whole
    # 200-byte line in one call.
    assert len(dropped_warnings) >= 1, (
        "bounded reader should log 'Dropped stdout line' when the line exceeds "
        "the budget; an unbounded readline would not"
    )
    # No event queued (all chunks were non-JSON), no crash.
    assert client._event_queue.empty()
    assert client.process_died is True


@pytest.mark.asyncio
async def test_event_queue_drops_on_overflow():
    """When the SSE consumer is not keeping up, the bounded queue must drop
    new events and log rather than block the reader (which would
    backpressure Pi's stdout pipe and can hang the subprocess)."""
    from app.services.chat import pi_rpc_client as mod

    client = mod.PiRpcClient()
    # Fill the queue to capacity.
    capacity = client._event_queue.maxsize
    assert capacity > 0, "queue must be bounded for this test to be meaningful"
    for i in range(capacity):
        await client._event_queue.put({"type": "filler", "i": i})

    # Now the queue is full. A put_nowait must raise QueueFull, and the
    # reader's overflow path catches that and logs instead of blocking.
    with pytest.raises(asyncio.QueueFull):
        client._event_queue.put_nowait({"type": "overflow"})

    # And the production reader code path exercises exactly this catch:
    # simulate the reader's put branch.
    obj = {"type": "tool_execution_end"}
    try:
        client._event_queue.put_nowait(obj)
        put_ok = True
    except asyncio.QueueFull:
        put_ok = False
    assert put_ok is False, "queue should be full"


@pytest.mark.asyncio
async def test_start_fails_fast_when_native_dump_fails(monkeypatch, tmp_path):
    """Native schema dump is spawn-mandatory: a failure must abort start()
    (the API lifespan catches it and falls back to ChatEngine), not leave Pi
    running with webgis_execute only."""
    from app.services.chat import pi_rpc_client as mod

    def _boom(_path):
        raise RuntimeError("registry not injected")

    monkeypatch.setattr(mod, "PI_AGENT_DIR", tmp_path)
    # Own the rpc-entry precondition: vendor/pi dist may be unbuilt in CI, and
    # start() would raise FileNotFoundError before reaching the patched dump.
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file", _boom
    )
    monkeypatch.setattr(
        mod.subprocess,
        "Popen",
        MagicMock(side_effect=AssertionError("spawn must not happen after dump failure")),
    )
    client = mod.PiRpcClient(pi_rpc_entry=entry, session_dir=tmp_path / "sess")
    monkeypatch.setattr(client, "_wait_for_ready", AsyncMock(return_value=None))
    with pytest.raises(RuntimeError, match="registry not injected"):
        await client.start()


@pytest.mark.asyncio
async def test_get_pi_bridge_resets_singleton_on_start_failure(monkeypatch):
    """A failed start() must not leave a half-initialized bridge singleton —
    the next get_pi_bridge() retries instead of returning a dead bridge."""
    import app.agent_pi_bridge as bridge_mod

    calls = {"n": 0}

    async def _failing_start(self):
        calls["n"] += 1
        raise RuntimeError("start failed")

    monkeypatch.setattr(bridge_mod.PiBridge, "start", _failing_start)
    monkeypatch.setattr(bridge_mod, "_pi_bridge", None)
    with pytest.raises(RuntimeError, match="start failed"):
        await bridge_mod.get_pi_bridge()
    assert bridge_mod._pi_bridge is None
    # Retry reaches start() again — no dead singleton short-circuit.
    with pytest.raises(RuntimeError, match="start failed"):
        await bridge_mod.get_pi_bridge()
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_spawn_env_is_allowlisted_review_f16(monkeypatch, tmp_path):
    """Review F16: Pi subprocess must not inherit backend secrets."""
    from app.services.chat import pi_rpc_client as mod

    captured = {}

    def fake_popen(*args, **kwargs):
        captured["env"] = kwargs.get("env") or {}
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = DummyPipe([])
        proc.stderr = DummyPipe([])
        proc.poll.return_value = None
        return proc

    for k, v in {
        "DATABASE_URL": "postgresql://u:p@db/x",
        "JWT_SECRET_KEY": "jwt-secret",
        "AWS_SECRET_ACCESS_KEY": "aws",
        "REDIS_URL": "redis://:pw@r",
        "PI_MODEL": "m1",
        "NODE_OPTIONS": "--max-old-space-size=512",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(mod, "PI_AGENT_DIR", tmp_path)
    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda p: p, raising=False,
    )
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    client = mod.PiRpcClient(pi_rpc_entry=entry)
    client._spawn_process()
    env = captured["env"]
    for secret in ("DATABASE_URL", "JWT_SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "REDIS_URL"):
        assert secret not in env, secret
    assert env.get("PI_MODEL") == "m1"
    assert env.get("NODE_OPTIONS")
    assert env.get("PATH")
    assert env.get("WEBGIS_BRIDGE_SECRET")
    assert env.get("WEBGIS_API_BASE")
    assert env.get("WEBGIS_NATIVE_TOOLS_PATH")


# ── ADR-0288（W07）：有序停机窗口 ────────────────────────────────────

class _EscalatingFakeProc:
    """Fake Popen recording the stop escalation sequence. stdin closes first;
    wait() blocks until the given escalation stage actually stops the process."""

    def __init__(self, *, survive_eof: bool, survive_term: bool):
        self.events: list[str] = []
        self._alive = True
        self._survive_eof = survive_eof
        self._survive_term = survive_term
        self.stdin = MagicMock()
        self.stdin.closed = False

    def _maybe_stdin_closed(self):
        if self.stdin is not None and not getattr(self.stdin, "closed", True):
            self.events.append("stdin_close")
            self.stdin.closed = True

    def wait(self, timeout=None):
        self._maybe_stdin_closed()
        if self._alive:
            # EOF window: vendor orderly shutdown finishes unless it must not
            self.events.append(f"wait_eof:{timeout}")
            if self._survive_eof:
                raise subprocess.TimeoutExpired(cmd="node", timeout=timeout)
            self._alive = False
            return 0
        return 0

    def terminate(self):
        self.events.append("terminate")
        if not self._survive_term:
            self._alive = False

    def kill(self):
        self.events.append("kill")
        self._alive = False

    def poll(self):
        return None if self._alive else 0


@pytest.mark.parametrize(
    "survive_eof,survive_term,expect_tail",
    [
        (False, False, ["wait_eof"]),                       # orderly EOF exit
        (True, False, ["terminate", "wait_term"]),          # SIGTERM suffices
        (True, True, ["terminate", "kill"]),                # forced SIGKILL
    ],
)
async def test_stop_escalation_windows(monkeypatch, survive_eof, survive_term, expect_tail):
    """ADR-0288 / vendor C14：stdin EOF → 有界窗 → 单次 SIGTERM → 有界窗 →
    SIGKILL。绝不在 EOF 窗内发信号（会截断 vendor 有序清理）；每个窗口
    分开可观测。"""
    import subprocess as _sp

    import app.services.chat.pi_rpc_client as pi_rpc_mod

    monkeypatch.setattr(pi_rpc_mod, "PI_GRACEFUL_STOP_TIMEOUT", 0.05)
    monkeypatch.setattr(pi_rpc_mod, "PI_TERM_STOP_TIMEOUT", 0.05)
    client = PiRpcClient.__new__(PiRpcClient)  # skip __init__/atexit
    fake = _EscalatingFakeProc(survive_eof=survive_eof, survive_term=survive_term)

    # The second wait() call carries the TERM window; route it via a wrapper.
    original_wait = fake.wait
    call_state = {"n": 0}

    def _wait(timeout=None):
        call_state["n"] += 1
        if call_state["n"] == 2:
            fake.events.append(f"wait_term:{timeout}")
            if survive_term:
                raise _sp.TimeoutExpired(cmd="node", timeout=timeout)
            fake._alive = False
            return 0
        return original_wait(timeout=timeout)

    fake.wait = _wait
    client._process = fake
    client._reader_task = None
    client._stderr_task = None
    await client.stop()
    assert fake.events[0] == "stdin_close", "EOF must be the FIRST stop action"
    joined = ",".join(fake.events)
    for event in expect_tail:
        assert event in joined, f"{event} missing in {fake.events}"
    # 绝不双发信号：terminate/kill 各至多一次
    assert fake.events.count("terminate") <= 1
    assert fake.events.count("kill") <= 1
    assert client._process is None


# ─── P2：stop() 收尾时在飞 RPC 必须被收口 ───────────────────────────


class _StopFakeProc:
    """stop() 用的轻量进程 double：stdin EOF 后 wait() 立即返回（有序停机）。"""

    def __init__(self):
        self.stdin = MagicMock()
        self.stdin.closed = False
        self.stdout = DummyPipe([])
        self.stderr = DummyPipe([])
        self._alive = True

    def wait(self, timeout=None):
        self._alive = False
        return 0

    def terminate(self):
        self._alive = False

    def kill(self):
        self._alive = False

    def poll(self):
        return None if self._alive else 0


@pytest.mark.asyncio
async def test_stop_fails_inflight_rpc_when_reader_is_parked():
    """P2 regression：stop() 收尾时 reader 仍阻塞在 executor 的 readline 里
    （``proc.wait`` 的完成回调先于 reader 的 EOF 回调被调度）—— reader 被
    cancel 后 finally 命中代际守卫（``self._process is not proc``）而 return，
    跳过 ``_fail_all_pending`` / ``_process_died``。stop() 自身必须收口在飞
    RPC，否则它们只能等 ``collect()`` 的 ``asyncio.wait_for(future,
    timeout=PI_RPC_TIMEOUT)``（默认 300s）超时才收口。"""
    import threading

    from app.services.chat.pi_rpc_client import PiRpcError

    client = PiRpcClient()
    proc = _StopFakeProc()
    release = threading.Event()

    def _parked_readline(_proc=None):
        release.wait(timeout=10)
        return b""

    client._process = proc
    client._readline_bounded = _parked_readline
    reader = asyncio.create_task(client._read_responses(proc))
    client._reader_task = reader
    await asyncio.sleep(0)  # reader 进入 run_in_executor 挂起

    fut = asyncio.get_running_loop().create_future()
    client._pending_requests["req-inflight"] = fut

    try:
        await client.stop()
        assert fut.done(), "stop() left the in-flight RPC pending (P2)"
        assert isinstance(fut.exception(), PiRpcError)
    finally:
        release.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(reader, timeout=5)


# ─── P2：stdout 非 UTF-8 字节不得崩溃读循环 ────────────────────────


class _RawBytesPipe:
    """stdout 桩：按字节原样吐出（可含非 UTF-8 字节），走 read(1) 有界路径。"""

    def __init__(self, chunks):
        self._buf = b"".join(chunks)

    def read(self, n=-1):
        if n == -1:
            line, self._buf = self._buf, b""
            return line
        ch, self._buf = self._buf[:1], self._buf[1:]
        return ch

    def readline(self, *args):
        if b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            return line + b"\n"
        line, self._buf = self._buf, b""
        return line


@pytest.mark.asyncio
async def test_read_responses_survives_non_utf8_line():
    """P2 regression：``json.loads`` 对 bytes 先 ``detect_encoding`` 再
    decode —— 单个非 UTF-8 字节抛 ``UnicodeDecodeError``（``JSONDecodeError``
    捕不到）。漏捕会崩溃读循环 → ``_fail_all_pending`` + ``_process_died``，
    整桥不可用直至重启；读循环必须跳过坏行继续。"""
    client = PiRpcClient()

    mock_proc = MagicMock()
    mock_proc.stdin = MagicMock()
    mock_proc.stdout = _RawBytesPipe([
        b'{"type":"agent_end","seq":1}\n',
        b'{"type":"agent_end","seq":2,"bad":"\xff\xfe"}\n',  # 非 UTF-8 字节
        b'{"type":"agent_end","seq":3}\n',
    ])
    mock_proc.stderr = DummyPipe([])
    mock_proc.poll.return_value = None

    client._process = mock_proc
    await client._read_responses()

    seen = []
    while not client._event_queue.empty():
        seen.append(client._event_queue.get_nowait().get("type"))
    assert seen == ["agent_end", "agent_end"], (
        f"reader crashed on the non-UTF-8 line instead of resyncing: {seen}"
    )


def test_env_int_invalid_and_non_positive_fall_back(monkeypatch):
    """PI_MAX_* 非整数/<=0 不得 import 崩溃或产生无界/零长度语义。"""
    from app.services.chat.pi_rpc_client import _env_int

    monkeypatch.setenv("PI_TEST_MAX_LINE", "garbage")
    assert _env_int("PI_TEST_MAX_LINE", 16) == 16
    monkeypatch.setenv("PI_TEST_MAX_LINE", "")
    assert _env_int("PI_TEST_MAX_LINE", 16) == 16
    monkeypatch.setenv("PI_TEST_MAX_LINE", "0")
    assert _env_int("PI_TEST_MAX_LINE", 16) == 16


def test_atexit_hook_does_not_keep_client_alive():
    """atexit 不得强引用 client（否则构造过的实例永不 GC）。"""
    client = PiRpcClient()
    ref = weakref.ref(client)
    del client
    gc.collect()
    assert ref() is None


@pytest.mark.asyncio
async def test_issue_maps_closed_stdin_value_error_to_pi_rpc_error():
    client = PiRpcClient()
    proc = MagicMock()
    proc.stdin.write.side_effect = ValueError("I/O operation on closed file")
    client._process = proc
    with pytest.raises(PiRpcError):
        await client.issue("abort")
    assert client._pending_requests == {}
    client._process = None


@pytest.mark.asyncio
async def test_send_ui_response_maps_closed_stdin_value_error():
    client = PiRpcClient()
    proc = MagicMock()
    proc.stdin.write.side_effect = ValueError("I/O operation on closed file")
    client._process = proc
    with pytest.raises(PiRpcError):
        await client.send_ui_response({"type": "extension_ui_response", "id": "u"})
    client._process = None


@pytest.mark.asyncio
async def test_spawn_models_json_always_contains_configured_default(monkeypatch, tmp_path):
    """回归守卫（12-29 基建事故）：spawn 写出的 models.json 必须包含
    resolve_llm_config 解析出的默认模型，且 settings.json defaultModel 一致。

    事故形态：pi worker 目录不含 webgis/step-5 → set_model inherit 路径报
    Model not found → readback 与目标不符 → 运行时拒绝 prompt，会话零工具死亡。
    catalog 投影（SESSION_MODEL_CATALOG_EXTRA）无论如何都不得丢基础模型。
    """
    import json as _json

    from app.services.chat import pi_rpc_client as mod
    from app.services.chat.model_config import resolve_llm_config

    def fake_popen(*args, **kwargs):
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = DummyPipe([])
        proc.stderr = DummyPipe([])
        proc.poll.return_value = None
        return proc

    monkeypatch.setattr(mod, "PI_AGENT_DIR", tmp_path)
    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda _p: tmp_path / "native-tools.json",
    )
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    client = mod.PiRpcClient(pi_rpc_entry=entry)
    monkeypatch.setattr(client, "_wait_for_ready", AsyncMock(return_value=None))
    try:
        await client.start()
    finally:
        if client._reader_task:
            client._reader_task.cancel()
        if client._stderr_task:
            client._stderr_task.cancel()

    configured = str(resolve_llm_config().model or "")
    assert configured, "test precondition: a default model must resolve"

    models_text = (tmp_path / "models.json").read_text(encoding="utf-8")
    models_doc = _json.loads(models_text)
    entries = models_doc["providers"]["webgis"]["models"]
    ids = [m["id"] for m in entries]
    assert configured in ids, (
        f"configured default model {configured!r} missing from generated "
        f"models.json catalog {ids!r} — pi would refuse set_model with "
        "Model not found and every turn dies before first tool use"
    )

    settings_doc = _json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert settings_doc["defaultModel"] == configured
    assert settings_doc["defaultProvider"] == "webgis"


@pytest.mark.asyncio
async def test_spawn_overwrites_stale_models_json(monkeypatch, tmp_path):
    """回归守卫：spawn 必须覆写上一世代遗留的 models.json——即使其中只含
    其他模型。worker 池跨会话长存，毒化文件若不覆写则污染一切后续会话。"""
    import json as _json

    from app.services.chat import pi_rpc_client as mod
    from app.services.chat.model_config import resolve_llm_config

    stale = {
        "providers": {
            "webgis": {
                "baseUrl": "https://stale.example.com/v1",
                "api": "openai-completions",
                "apiKey": "$OPENAI_API_KEY",
                "models": [{"id": "step-3.7-flash", "name": "step-3.7-flash"}],
            }
        }
    }
    (tmp_path / "models.json").write_text(_json.dumps(stale), encoding="utf-8")
    (tmp_path / "settings.json").write_text(
        _json.dumps({"defaultProvider": "webgis", "defaultModel": "step-3.7-flash"}),
        encoding="utf-8",
    )

    def fake_popen(*args, **kwargs):
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = DummyPipe([])
        proc.stderr = DummyPipe([])
        proc.poll.return_value = None
        return proc

    monkeypatch.setattr(mod, "PI_AGENT_DIR", tmp_path)
    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        "app.services.chat.pi_native_surface.dump_surface_file",
        lambda _p: tmp_path / "native-tools.json",
    )
    entry = tmp_path / "rpc-entry.js"
    entry.write_text("// stub", encoding="utf-8")
    client = mod.PiRpcClient(pi_rpc_entry=entry)
    monkeypatch.setattr(client, "_wait_for_ready", AsyncMock(return_value=None))
    try:
        await client.start()
    finally:
        if client._reader_task:
            client._reader_task.cancel()
        if client._stderr_task:
            client._stderr_task.cancel()

    configured = str(resolve_llm_config().model or "")
    doc = _json.loads((tmp_path / "models.json").read_text(encoding="utf-8"))
    ids = [m["id"] for m in doc["providers"]["webgis"]["models"]]
    assert configured in ids, f"stale models.json not overwritten: {ids!r}"
    settings_doc = _json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert settings_doc["defaultModel"] == configured
