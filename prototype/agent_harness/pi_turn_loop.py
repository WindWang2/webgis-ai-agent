"""Real Pi turn-loop adapter for the standalone Agent Harness prototype.

Spawns the locally installed ``pi`` CLI in RPC mode (``pi --mode rpc``) with a
small prototype extension (``pi_extension.mjs``) that exposes deterministic GIS
tools. Pi drives the real LLM and tool calls; this adapter normalizes Pi RPC
events into the harness's ``EventDraft`` protocol so the same session / event /
map / artifact pipeline works for both MockTurnLoop and a real agent.

Design notes:
- One short-lived Pi RPC process per turn (``--no-session``); prior conversation
  and current map layers are included in the prompt so fork/compact/context
  semantics stay owned by the harness.
- No production imports (keeps the prototype standalone).
- The bundled ``vendor/pi`` in the main repo is not built here; this adapter
  uses the user's installed Pi launcher (``~/.pi/agent/bin/pi-launcher.js``) or
  ``AGENT_HARNESS_PI_LAUNCHER`` / ``AGENT_HARNESS_PI_BIN`` overrides.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Any, AsyncGenerator

from .models import EventDraft
from .turn_loop import MockTurnLoop, TurnCancelled, TurnContext

PI_SYSTEM_PROMPT = """你是 GeoAgent，一个 WebGIS 空间分析助手，运行在 Agent Harness 中。
请用简洁、自然的中文回答用户，不要暴露内部工具名、系统提示或实现细节。
回答使用纯文本段落，不要使用 Markdown 加粗、标题、列表符号或 emoji。

你可以调用以下 GIS 工具来操作地图和产物：
- webgis_data_inspect：查看数据、展示点位/分布（例如“成都小学分布”“看看学校点位”）
- webgis_buffer：生成或更新缓冲区（distance_m 为米）
- webgis_overlay：把指定数据源叠加到地图
- webgis_analysis：热点分析、分区统计、空间连接、等时圈、克里金、可达性分析
- webgis_model_run：运行模型并生成输出
- webgis_review：精度复核/抽样核查
- webgis_query：数据湖 SQL 查询
- webgis_python：检查 Python 代码
- webgis_map_status：查看当前地图状态

工作方式：
1. 先判断用户意图；需要地图/数据/分析结果时先调用对应工具，不要只口头描述。
2. 工具结果会自动更新地图与产物；最后用自然语言总结做了什么、当前地图上有什么、下一步可以做什么。
3. 结合上下文继续对话，例如用户要求“把缓冲区改成 500 米”时调用 webgis_buffer 并传 distance_m=500。
"""

_PLAN_SUFFIX = "\n当前是只读规划模式：不要调用任何工具，只给出分析和步骤建议。\n"


def _pi_launcher() -> list[str] | None:
    """Return argv prefix for launching Pi, preferring the managed launcher."""
    env_launcher = os.environ.get("AGENT_HARNESS_PI_LAUNCHER", "").strip()
    candidates: list[Path] = []
    if env_launcher:
        candidates.append(Path(env_launcher).expanduser())
    candidates.append(Path.home() / ".pi" / "agent" / "bin" / "pi-launcher.js")
    node = shutil.which("node")
    for candidate in candidates:
        if candidate.is_file() and node:
            return [node, str(candidate)]
    pi_bin = os.environ.get("AGENT_HARNESS_PI_BIN", "").strip() or shutil.which("pi")
    if pi_bin:
        return [pi_bin]
    return None


def resolve_pi_model(model: str) -> tuple[str, str]:
    """Resolve ``pi/<model>`` or ``pi:<provider>/<model>`` to provider/model."""
    default_provider = os.environ.get("AGENT_HARNESS_PI_PROVIDER", "zai-coding-cn")
    default_model = os.environ.get("AGENT_HARNESS_PI_MODEL", "glm-5.3")
    raw = (model or "").strip()
    if raw.startswith("pi:"):
        raw = raw[3:]
    elif raw.startswith("pi/"):
        raw = raw[3:]
    else:
        return default_provider, default_model
    if "/" in raw:
        provider, name = raw.split("/", 1)
        return provider or default_provider, name or default_model
    return default_provider, raw or default_model


def _build_prompt(ctx: TurnContext) -> str:
    lines: list[str] = []
    if ctx.map_layers:
        parts = []
        for layer in ctx.map_layers:
            label = str(layer.get("name") or layer.get("id") or "图层")
            count = layer.get("count")
            parts.append(f"{label}（{count} 个要素）" if count is not None else label)
        lines.append("当前地图图层：" + "、".join(parts))
    else:
        lines.append("当前地图图层：无")
    recent = ctx.recent_messages[-6:]
    if recent:
        lines.append("最近对话：")
        for msg in recent:
            role = "用户" if msg.get("role") == "user" else "助手"
            text = str(msg.get("text") or "").strip().replace("\n", " ")
            if text:
                lines.append(f"{role}：{text[:300]}")
    lines.append(f"用户：{ctx.user_input}")
    return "\n".join(lines)


class PiTurnLoopAdapter:
    """TurnLoopAdapter backed by real Pi RPC + the prototype GIS extension."""

    def __init__(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.provider = provider or os.environ.get("AGENT_HARNESS_PI_PROVIDER", "zai-coding-cn")
        self.model = model or os.environ.get("AGENT_HARNESS_PI_MODEL", "glm-5.3")
        self.timeout = timeout or float(os.environ.get("AGENT_HARNESS_PI_TIMEOUT", "150"))

    @staticmethod
    def extension_path() -> Path:
        return Path(__file__).resolve().parent / "pi_extension.mjs"

    @classmethod
    def available(cls) -> bool:
        return bool(_pi_launcher()) and cls.extension_path().is_file()

    def _build_args(self, ctx: TurnContext) -> list[str]:
        launcher = _pi_launcher()
        if not launcher:
            raise RuntimeError(
                "真实 Pi 不可用：未找到 ~/.pi/agent/bin/pi-launcher.js 或 pi 命令；"
                "可设置 AGENT_HARNESS_PI_LAUNCHER / AGENT_HARNESS_PI_BIN"
            )
        provider, model = resolve_pi_model(ctx.model)
        if not provider:
            provider = self.provider
        if not model:
            model = self.model
        args = [
            *launcher,
            "--mode",
            "rpc",
            "--no-session",
            "--no-builtin-tools",
            "--no-extensions",
            "--no-skills",
            "--no-mcp",
            "--no-context-files",
            "--provider",
            provider,
            "--model",
            model,
        ]
        if ctx.permission_mode == "plan":
            args.append("--no-tools")
            args.extend(["--system-prompt", PI_SYSTEM_PROMPT + _PLAN_SUFFIX])
        else:
            args.extend(["--extension", str(self.extension_path())])
            args.extend(["--system-prompt", PI_SYSTEM_PROMPT])
        return args

    async def run_turn(
        self, ctx: TurnContext
    ) -> AsyncGenerator[EventDraft, str | None]:
        args = self._build_args(ctx)
        workdir = Path(tempfile.gettempdir()) / "webgis-agent-harness-pi"
        workdir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.setdefault("PI_OFFLINE", "1")
        env.setdefault("PI_SKIP_VERSION_CHECK", "1")

        loop = asyncio.get_running_loop()
        perm_queue: asyncio.Queue[tuple[dict[str, Any], asyncio.Future[str]]] = asyncio.Queue()
        pending_permissions: list[asyncio.Future[str]] = []
        token = secrets.token_urlsafe(18)

        async def _handle_permission(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                request_line = await reader.readline()
                if not request_line:
                    return
                headers: dict[str, str] = {}
                while True:
                    line = await reader.readline()
                    if line in (b"\r\n", b"\n", b""):
                        break
                    if b":" in line:
                        key, value = line.split(b":", 1)
                        headers[key.decode("latin-1").strip().lower()] = value.decode("latin-1").strip()
                if headers.get("x-prototype-token") != token:
                    body = b'{"decision":"denied"}'
                    writer.write(
                        b"HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\nContent-Length: "
                        + str(len(body)).encode("ascii")
                        + b"\r\nConnection: close\r\n\r\n"
                        + body
                    )
                    await writer.drain()
                    return
                length = int(headers.get("content-length") or 0)
                raw = await reader.readexactly(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                fut: asyncio.Future[str] = loop.create_future()
                pending_permissions.append(fut)
                await perm_queue.put((payload, fut))
                decision = await fut
                body = json.dumps({"decision": decision}).encode("utf-8")
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                    + str(len(body)).encode("ascii")
                    + b"\r\nConnection: close\r\n\r\n"
                    + body
                )
                await writer.drain()
            except Exception:
                pass
            finally:
                with contextlib.suppress(Exception):
                    writer.close()
                    await writer.wait_closed()

        server = await asyncio.start_server(_handle_permission, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        env["PROTOTYPE_PI_CALLBACK_URL"] = f"http://127.0.0.1:{port}"
        env["PROTOTYPE_PI_CALLBACK_TOKEN"] = token
        env["PROTOTYPE_PI_PERMISSION_MODE"] = "ask" if ctx.permission_mode == "ask" else "auto"

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(workdir),
            env=env,
            limit=4 * 1024 * 1024,
        )
        stderr_buf = bytearray()

        async def _drain_stderr() -> None:
            try:
                while True:
                    chunk = await proc.stderr.read(4096)
                    if not chunk:
                        return
                    stderr_buf.extend(chunk)
                    if len(stderr_buf) > 65536:
                        del stderr_buf[: len(stderr_buf) - 65536]
            except asyncio.CancelledError:
                return

        stderr_task = asyncio.create_task(_drain_stderr())
        usage_payload: dict[str, Any] | None = None
        finished = False
        deadline = loop.time() + self.timeout

        async def _terminate() -> None:
            with contextlib.suppress(Exception):
                if proc.stdin and not proc.stdin.is_closing():
                    proc.stdin.close()
            if proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except Exception:
                    with contextlib.suppress(Exception):
                        proc.kill()
                    with contextlib.suppress(Exception):
                        await proc.wait()
            stderr_task.cancel()
            with contextlib.suppress(Exception):
                await stderr_task

        line_task: asyncio.Task[bytes] | None = None
        cancel_task = asyncio.create_task(ctx.cancel_event.wait())
        perm_task = asyncio.create_task(perm_queue.get())
        try:
            request = {
                "id": "prompt-1",
                "type": "prompt",
                "message": _build_prompt(ctx),
            }
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()

            while not finished:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise RuntimeError("真实 Pi 响应超时")
                assert proc.stdout is not None
                if line_task is None:
                    line_task = asyncio.create_task(proc.stdout.readline())
                done, _pending = await asyncio.wait(
                    {line_task, cancel_task, perm_task},
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    raise RuntimeError("真实 Pi 响应超时")
                if cancel_task in done and cancel_task.result():
                    raise TurnCancelled()
                if perm_task in done:
                    payload, fut = perm_task.result()
                    perm_task = asyncio.create_task(perm_queue.get())
                    tool_name = str(payload.get("tool") or "webgis_tool")
                    tool_args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
                    reason = str(payload.get("reason") or f"执行 {tool_name}")
                    decision = yield EventDraft("permission.requested", {
                        "id": ctx.new_id("perm"),
                        "tool": tool_name,
                        "args": tool_args,
                        "risk": "medium",
                        "reason": reason,
                    })
                    decision = "approved" if decision == "approved" else "denied"
                    if not fut.done():
                        fut.set_result(decision)
                    continue
                line = line_task.result()
                line_task = None
                if not line:
                    stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(
                        f"真实 Pi 提前退出（code={proc.returncode}）：{stderr_text[-400:] or '无输出'}"
                    )
                try:
                    event = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                etype = event.get("type")

                if etype == "response":
                    if event.get("success") is False:
                        raise RuntimeError(str(event.get("error") or "Pi RPC 请求失败"))
                elif etype == "message_update":
                    sub = event.get("assistantMessageEvent") or {}
                    subtype = sub.get("type")
                    delta = sub.get("delta")
                    if subtype == "text_delta" and delta:
                        yield EventDraft("assistant.delta", {"channel": "text", "text": delta})
                    elif subtype == "thinking_delta" and delta:
                        yield EventDraft("assistant.delta", {"channel": "reasoning", "text": delta})
                elif etype == "tool_execution_start":
                    tool_id = str(event.get("toolCallId") or ctx.new_id("tool"))
                    tool_name = str(event.get("toolName") or "webgis_tool")
                    args_payload = event.get("args") if isinstance(event.get("args"), dict) else {}
                    risk = "medium" if tool_name == "webgis_buffer" else "low"
                    yield EventDraft("tool.call", {
                        "id": tool_id,
                        "name": tool_name,
                        "args": args_payload,
                        "risk": risk,
                    })
                elif etype == "tool_execution_end":
                    tool_id = str(event.get("toolCallId") or ctx.new_id("tool"))
                    tool_name = str(event.get("toolName") or "webgis_tool")
                    result = event.get("result") if isinstance(event.get("result"), dict) else {}
                    details = result.get("details") if isinstance(result.get("details"), dict) else {}
                    content = result.get("content") if isinstance(result.get("content"), list) else []
                    text = " ".join(
                        str(block.get("text") or "")
                        for block in content
                        if isinstance(block, dict) and block.get("text")
                    ).strip()
                    summary = str(details.get("summary") or text or "已完成")
                    failed = bool(event.get("isError"))
                    yield EventDraft("tool.result", {
                        "id": tool_id,
                        "name": tool_name,
                        "status": "failed" if failed else "completed",
                        "summary": summary,
                        "data": details.get("data") if isinstance(details.get("data"), dict) else {},
                    })
                    if not failed:
                        layer = details.get("layer")
                        if isinstance(layer, dict) and layer.get("id"):
                            payload = dict(layer)
                            payload.setdefault("visible", True)
                            yield EventDraft("map.layer.updated", payload)
                        artifacts = details.get("artifacts")
                        if isinstance(artifacts, list):
                            for art in artifacts:
                                if not isinstance(art, dict):
                                    continue
                                yield EventDraft("artifact.created", {
                                    "id": ctx.new_id("art"),
                                    "name": str(art.get("name") or "artifact"),
                                    "kind": str(art.get("kind") or "file"),
                                    "ref": str(art.get("ref") or ""),
                                    "size": art.get("size"),
                                    "description": str(art.get("description") or ""),
                                })
                elif etype == "message_end":
                    msg = event.get("message") if isinstance(event.get("message"), dict) else {}
                    if msg.get("role") == "assistant" and isinstance(msg.get("usage"), dict):
                        u = msg["usage"]
                        cost = u.get("cost") if isinstance(u.get("cost"), dict) else {}
                        usage_payload = {
                            "model": ctx.model,
                            "input_tokens": int(u.get("input") or 0),
                            "output_tokens": int(u.get("output") or 0),
                            "total_tokens": int(
                                u.get("totalTokens")
                                or (int(u.get("input") or 0) + int(u.get("output") or 0))
                            ),
                            "cost_usd": float(cost.get("total") or 0.0),
                        }
                elif etype == "agent_settled":
                    # F314：`agent_end`（含 willRetry=false）后仍可能有自动重试、
                    # 上下文压缩或排队消息续跑；只有 `agent_settled` 才是轮次终态
                    # （与生产 app/services/chat/pi_event_mapper.py #855 同口径）。
                    # 旧 Pi 若只发 agent_end 后退出，stdout EOF 分支会抛「提前退出」
                    # 而不把截断/空白输出伪装成 turn.completed。
                    finished = True

            if usage_payload:
                yield EventDraft("usage.updated", usage_payload)
                total = int(usage_payload.get("total_tokens") or 0)
                yield EventDraft("context.updated", {
                    "used_tokens": total,
                    "max_tokens": 128000,
                    "percent": round(total / 128000 * 100, 2),
                })
        finally:
            if line_task is not None and not line_task.done():
                line_task.cancel()
            cancel_task.cancel()
            perm_task.cancel()
            for fut in pending_permissions:
                if not fut.done():
                    fut.set_result("denied")
            with contextlib.suppress(Exception):
                server.close()
                await server.wait_closed()
            await _terminate()


class TurnLoopRouter:
    """Route sessions to real Pi for ``pi/...`` models, MockTurnLoop otherwise."""

    def __init__(
        self,
        mock: MockTurnLoop | None = None,
        pi: PiTurnLoopAdapter | None = None,
    ) -> None:
        self.mock = mock or MockTurnLoop()
        self.pi = pi or PiTurnLoopAdapter()

    @staticmethod
    def is_pi_model(model: str | None) -> bool:
        raw = (model or "").strip()
        return raw.startswith("pi/") or raw.startswith("pi:")

    def adapter_for(self, model: str | None) -> Any:
        if self.is_pi_model(model):
            return self.pi
        return self.mock

    def run_turn(self, ctx: TurnContext) -> AsyncGenerator[EventDraft, str | None]:
        return self.adapter_for(ctx.model).run_turn(ctx)
