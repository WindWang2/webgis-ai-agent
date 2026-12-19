"""OpenAI-compatible Chat Completions HTTP 客户端（M1：从 chat_engine.py 抽离）。

把 `_call_llm` / `_call_llm_stream` 提为模块级自由函数 — 接收显式 config dict，
不依赖 ChatEngine 实例。便于：
- 在 subagent / 测试中以"无侧效"方式独立调起 LLM
- 后续接入更细粒度的重试 / 限流（统一抓 client 入口）
- 把推理流细节（reasoning 兼容、<think> 标签、tool_call delta）局部封装

`LLMConfig` 是一个轻量 dataclass，由 ChatEngine 每次调用前组装一次。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import AsyncGenerator, Callable, Optional

import httpx

logger = logging.getLogger(__name__)


# ─── LRU Cache ──────────────────────────────────────────────


class LRUCache(OrderedDict):
    """Simple LRU Cache to bound memory usage.

    Thread-safe: protects internal ``OrderedDict`` mutations
    (``move_to_end``, ``__delitem__``) with a reentrant lock so
    concurrent async reads cannot corrupt the data structure.
    """

    def __init__(self, capacity: int = 100):
        super().__init__()
        self.capacity = capacity
        import threading
        self._lock = threading.RLock()

    def __getitem__(self, key):
        with self._lock:
            value = super().__getitem__(key)
            self.move_to_end(key)
            return value

    def __setitem__(self, key, value):
        with self._lock:
            super().__setitem__(key, value)
            if len(self) > self.capacity:
                oldest = next(iter(self))
                del self[oldest]

    def get(self, key, default=None):
        with self._lock:
            if key not in self:
                return default
            self.move_to_end(key)
            return super().__getitem__(key)

    def __contains__(self, key):
        with self._lock:
            return super().__contains__(key)

    def __delitem__(self, key):
        with self._lock:
            super().__delitem__(key)

    def pop(self, key, *args):
        with self._lock:
            return super().pop(key, *args)


# ─── XML tool-call 解析（MiniMax 风格） ─────────────────────────


_INVOKE_PAT = re.compile(
    r'minimax:tool_call\s+<invoke\s+name="([^"]+)">(.*?)(?:</invoke>|$)',
    re.DOTALL,
)
_PARAM_PAT = re.compile(r'<parameter\s+name="([^"]+)">(.*?)</parameter>', re.DOTALL)


def parse_minimax_xml_tool_calls(content: str) -> list[dict]:
    """Parse MiniMax XML-format tool calls from content field.

    Handles: minimax:tool_call <invoke name="tool"> <parameter name="p">v</parameter> </invoke>
    """
    tool_calls: list[dict] = []
    for tool_name, body in _INVOKE_PAT.findall(content):
        params: dict = {}
        for p_name, p_value in _PARAM_PAT.findall(body):
            v = p_value.strip()
            try:
                params[p_name] = json.loads(v)
            except (json.JSONDecodeError, ValueError):
                params[p_name] = v
        if tool_name.strip():
            tool_calls.append({
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "function": {"name": tool_name.strip(), "arguments": params},
            })
    return tool_calls



@dataclass
class LLMConfig:
    base_url: str
    model: str
    api_key: str
    # audit4 #1005: X-Prompt-Cache / deepseek-caching 均非 OpenAI / DeepSeek
    # 文档化约定，大概率空转 —— 字段保留（兼容 update_config API），不再发送
    # 任何缓存头；DeepSeek 的上下文缓存是服务端自动行为。
    use_prompt_caching: bool = False
    max_tokens: int = 16384
    # audit4 #997: 采样/超时参数进配置层（此前硬编码 16384 / 120s / 180s）。
    temperature: Optional[float] = None
    timeout_s: float = 120.0


class ProviderStreamTruncated(RuntimeError):
    """流式响应在 [DONE]/finish_reason 之前被截断（§35：必须诚实失败）。"""


def _build_headers(cfg: LLMConfig) -> dict:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg.api_key}",
    }


def _build_payload(cfg: LLMConfig, messages: list[dict], tools: Optional[list], stream: bool) -> dict:
    payload: dict = {
        "model": cfg.model,
        "messages": messages,
        "max_tokens": cfg.max_tokens,
    }
    if cfg.temperature is not None:
        payload["temperature"] = cfg.temperature
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if stream:
        payload["stream"] = True
        # audit4 #985: 请求 provider 在 [DONE] 前回传 usage（OpenAI 兼容约定），
        # 否则流式 token 用量结构性丢失、成本不可观测。
        payload["stream_options"] = {"include_usage": True}
    return payload


# ─── Provider HTTP client lifecycle ──────────────────────────────────────────
#
# Before this block, ``call_llm`` / ``call_llm_stream`` opened a *fresh*
# ``httpx.AsyncClient`` on every call (a new TCP/TLS handshake + connection pool
# each time → zero keep-alive reuse across calls to the same provider).
# ``LLMHttpClientRegistry`` replaces that with one pooled client per provider
# base_url per running event loop, so repeated calls to the same provider reuse
# the keep-alive connection pool instead of re-handshaking every turn.
#
# Design contract (see PR description):
#   * Bounded — one client per distinct base_url; ``httpx.Limits`` bounds the pool.
#   * Loop-aware — a client is bound to the event loop that created it; reusing it
#     on a different loop raises "Future attached to a different loop". We key by
#     (base_url, running loop); on loop change the stale entry is discarded. A
#     client bound to an already-closed loop cannot be ``await``-closed (it raises
#     ``RuntimeError``), so it is dropped for GC instead. This keeps the registry
#     correct under pytest's per-function loop scope and on app restart.
#   * Credentials-safe — NO Authorization or auth header is ever set on the pooled
#     client. Every call passes ``Authorization`` per-request, so two configs that
#     share a base_url but differ in api_key / prompt-caching share one client with
#     zero header bleed (httpcore pools by origin scheme+host+port, never by
#     Authorization). ASSUMPTION: OpenAI-compatible providers do not set cookies;
#     if one ever did, keying would need to include that (see PR "deferred items").
#   * Concurrency-safe — one registry-level ``asyncio.Lock`` (created lazily on
#     first use, inside a running loop) guards the check-then-create path with a
#     double check, so two concurrent first-of-provider calls don't make two
#     clients. (Under single-threaded asyncio the critical section has no await,
#     so the lock is belt-and-suspenders against a future await being added.)
#   * Shutdown-safe — ``aclose_all`` is idempotent and closes every client on the
#     live loop (a real socket close), dropping only foreign/closed-loop entries.
#     Wired into the FastAPI lifespan shutdown alongside the existing aiohttp
#     ``close_shared_client()``.
#
# No retry is performed at this layer for general failures. A mid-stream retry
# would duplicate tokens and a post-send retry could double-execute tool calls;
# the only safe retry boundary is connect/pool-phase only (ConnectError /
# ConnectTimeout / PoolTimeout) and real resilience belongs at the orchestration
# layer after a clean LLM error. THE ONE EXCEPTION (ADR-0104 decision #6g) is a
# provider-declared CONTEXT_TOO_LARGE failure: it happens strictly before any
# token is produced, and the retry input is deterministically re-trimmed (not
# replayed) by a registered hook — exactly one re-trim + one retry, never silent
# (see the "确定性溢出恢复" block below).

# Bounded pool defaults, exposed for tests/ops. Pool sizing must be >= peak
# concurrent in-flight LLM calls + headroom (streams dominate); the per-request
# pool timeout stays short so self-inflicted exhaustion fails fast instead of
# being mislabelled as upstream latency. keepalive_expiry is set above httpx's 5s
# default so the pooled connection survives a short human pause between turns
# (the headline reuse benefit) while still bounded — agentic multi-round bursts
# (sub-second apart) reuse the pool regardless.
_DEFAULT_MAX_CONNECTIONS = 100
_DEFAULT_MAX_KEEPALIVE_CONNECTIONS = 20
_DEFAULT_KEEPALIVE_EXPIRY = 30.0


def _normalize_base_url(base_url: str) -> tuple[str, str]:
    """Return ``(registry_key, url_prefix)`` for a provider base_url.

    The key collapses trailing-slash / host-case variants so the same provider
    reuses one pooled client. ``url_prefix`` is the canonical form (no trailing
    slash) used to build request URLs, fixing a latent double slash when base_url
    ended in ``/`` under the old ``f"{cfg.base_url}/chat/completions"`` build.
    """
    url = httpx.URL(base_url).copy_with(query=None, fragment=None)
    canonical = str(url).rstrip("/")
    return canonical.lower(), canonical


class _PooledEntry:
    """A pooled client bound to the event loop that created it."""

    __slots__ = ("client", "loop")

    def __init__(self, client: httpx.AsyncClient, loop: asyncio.AbstractEventLoop) -> None:
        self.client = client
        self.loop = loop


async def _safe_aclose(client: httpx.AsyncClient) -> None:
    """Close a pooled client, swallowing double-close / loop-gone failures.

    On the live loop this is a real socket close. It is defensive by design: a
    shutdown triggered twice, or a client already closed, must never raise.
    """
    try:
        await client.aclose()
    except Exception as e:  # noqa: BLE001 — best-effort teardown, never fatal
        logger.debug("LLM HTTP client aclose failed (ignored): %s", e)


class LLMHttpClientRegistry:
    """Bounded, loop-aware, concurrency-safe pool of ``httpx.AsyncClient`` per base_url."""

    def __init__(
        self,
        max_connections: int = _DEFAULT_MAX_CONNECTIONS,
        max_keepalive_connections: int = _DEFAULT_MAX_KEEPALIVE_CONNECTIONS,
        keepalive_expiry: float = _DEFAULT_KEEPALIVE_EXPIRY,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._transport = transport
        self._limits = httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
        )
        self._entries: dict[str, _PooledEntry] = {}
        self._lock: asyncio.Lock | None = None
        # Number of clients ever created — a deterministic "work-count" signal for
        # the perf regression tests (before the fix this grew linearly with calls).
        self.created_count = 0

    def _ensure_lock(self) -> asyncio.Lock:
        # Created lazily inside a running loop (``acquire`` is always awaited). On
        # 3.10+ ``asyncio.Lock`` does not bind to a loop at construction, and any
        # contended waiter is resolved/cancelled before its loop closes (asyncio is
        # single-threaded per loop), so a single registry lock is safe across the
        # per-test loop changes that ``function`` loop scope produces.
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    @staticmethod
    def _is_live(entry: _PooledEntry, loop: asyncio.AbstractEventLoop) -> bool:
        return entry.loop is loop and not entry.loop.is_closed()

    @staticmethod
    def _egress_client_kwargs(base_url: str) -> dict:
        """池化 client 的出站 hook：provider pinning 恒启用 + 全局守卫叠加。

        ADR-0355 WP2：**unrestricted/cloud 也必须 pinning**——运维配置的
        provider base_url 是该 client 唯一合法 origin；请求路径、绝对 URL
        或重定向改写到其他 host 都在 transport 前 typed 拒绝。ADR-0197 的
        全局 allowlist hook 在 allowlist 模式下继续叠加（pinning 在前，
        全局守卫在后），两层防线语义互补。hook 与 client 同生命周期，模式
        变更以进程重启生效（Settings 启动期配置语义）。
        """
        from app.core.egress import _httpx_async_request_hook, current_policy
        # 惰性 import：model_runtime 包 __init__ 经 routing 反向依赖本模块，
        # 顶层 import 会构成循环；此处运行时包初始化已完成。
        from app.services.chat.model_runtime.egress_gate import provider_pinning_hook

        hooks = [provider_pinning_hook(base_url)]
        if current_policy().mode == "allowlist":
            hooks.append(_httpx_async_request_hook("llm_chat"))
        return {"event_hooks": {"request": hooks}}

    async def acquire(self, base_url: str) -> httpx.AsyncClient:
        """Return a pooled client for ``base_url``, bound to the running loop."""
        key, _prefix = _normalize_base_url(base_url)
        loop = asyncio.get_running_loop()

        entry = self._entries.get(key)
        if entry is not None and self._is_live(entry, loop):
            return entry.client

        stale: _PooledEntry | None = None
        async with self._ensure_lock():
            # Re-check inside the lock: another coroutine may have created it.
            entry = self._entries.get(key)
            if entry is not None and self._is_live(entry, loop):
                return entry.client
            stale = self._entries.pop(key, None)
            transport_kwargs = (
                {"transport": self._transport} if self._transport is not None else {})
            client = httpx.AsyncClient(
                limits=self._limits,
                **transport_kwargs,
                # Safety net only: both call sites pass an explicit per-request
                # timeout (which overrides this), but a future caller of
                # ``get_llm_http_client`` that forgets one still gets a sane bound
                # instead of httpx's 5s default.
                timeout=120.0,
                # ADR-0355：重定向绝不隐式跟随；跨主机改写由 pinning hook
                # 在显式 follow_redirects=True 时也同样拒绝。
                follow_redirects=False,
                **self._egress_client_kwargs(base_url),
            )
            self._entries[key] = _PooledEntry(client, loop)
            self.created_count += 1

        # Close the replaced entry *outside* the lock so creation isn't serialized.
        # Only a same-live-loop entry can be closed; a foreign/closed-loop client
        # cannot be await-closed (RuntimeError) and is dropped for GC.
        if stale is not None:
            if self._is_live(stale, loop):
                await _safe_aclose(stale.client)
            else:
                logger.debug(
                    "LLM HTTP client for %s was bound to a finished loop; dropped for GC",
                    key,
                )
        # Return the local, NOT ``self._entries[key]``: a concurrent ``aclose_all``
        # can clear ``_entries`` during the ``await _safe_aclose(stale)`` above,
        # which would make a re-read raise ``KeyError``.
        return client

    def active_client_count(self) -> int:
        """Pooled clients currently held (for tests/observability)."""
        return len(self._entries)

    async def aclose_all(self) -> None:
        """Close every pooled client on the live loop. Idempotent; resets the registry."""
        async with self._ensure_lock():
            snapshot = list(self._entries.items())
            self._entries.clear()
        loop = asyncio.get_running_loop()
        for _key, entry in snapshot:
            if self._is_live(entry, loop):
                await _safe_aclose(entry.client)
            else:
                logger.debug(
                    "LLM HTTP client for %s was bound to a finished loop; dropped for GC",
                    _key,
                )

    def _reset_for_tests(self) -> None:
        """Synchronously clear pooled clients WITHOUT closing (tests own their loops).

        Used by the lifecycle test autouse fixture so each test starts hermetic.
        Safe because tests use ``httpx.MockTransport`` (no real sockets → no leak).
        """
        self._entries.clear()
        self._lock = None
        self.created_count = 0


# Process-wide registry. Lazy: clients are created on first ``acquire`` inside a
# running loop, so importing this module never opens connections.
_registry = LLMHttpClientRegistry()


async def get_llm_http_client(base_url: str) -> httpx.AsyncClient:
    """Return the pooled HTTP client for a provider ``base_url`` (loop-bound)."""
    return await _registry.acquire(base_url)


async def close_llm_http_clients() -> None:
    """Close every pooled LLM HTTP client. Called from the FastAPI lifespan shutdown."""
    await _registry.aclose_all()


# ── audit4 #986: 连接相位重试 ────────────────────────────────────────────────
# Only connect/pool-phase failures are retried: the provider has not accepted
# the POST. HTTP failures and any partial response are never replayed.
_RETRY_TRANSPORT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_RETRY_ATTEMPTS = 3
_RETRY_BACKOFF_S = 0.5


async def _connect_backoff(attempt: int) -> None:
    await asyncio.sleep(_RETRY_BACKOFF_S * (2 ** attempt))


# ── ADR-0104 决策 #6(g)：确定性溢出恢复（context_too_large → 一次重裁 + 重试）──
# 上面的池化契约注释仍然成立：本层绝不重试一般性失败；唯一例外是 provider 明确
# 判定的 CONTEXT_TOO_LARGE（400/413/422 + context 提示词）。这类失败发生在任何
# token 产出之前，重试不会重复内容/双执行工具；且"重裁输入"是确定性纯函数
# （context_policy 注册的 hook：收紧历史预算重跑 DROP_OLDEST/折叠），不是盲目重放。
# 阶梯严格有界：恰好 1 次重裁 + 1 次重试，重裁后仍失败则原样上抛 —— 永不静默。
#
# hook 注册在 app/services/chat/context_policy.py（GIS_CONTEXT_POLICY=0 时不注册，
# 行为退回"裸失败"）。

ContextRetrimFn = Callable[[list[dict]], Optional[list[dict]]]
_context_retrim_fn: Optional[ContextRetrimFn] = None


def register_context_retrim_hook(fn: Optional[ContextRetrimFn]) -> None:
    """注册/清除（传 None）确定性重裁函数。fn(messages) -> 收紧后的 messages | None。"""
    global _context_retrim_fn
    _context_retrim_fn = fn


def _is_context_too_large_failure(exc: BaseException) -> bool:
    """provider 明确判定的上下文超限失败（与 FailureKind.CONTEXT_TOO_LARGE 同源词汇）。"""
    # 惰性 import：model_runtime 包 __init__ 反向依赖本模块的 LLMConfig，
    # 顶层 import 会构成循环（provider.py 本身无依赖，仅包初始化有环）。
    from app.services.chat.model_runtime.provider import (
        FailureKind,
        classify_status_failure,
    )
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            status = exc.response.status_code
            body = exc.response.text[:2000]
        except Exception:  # noqa: BLE001 — 响应体不可读时只看状态码
            status, body = exc.response.status_code, ""
        return classify_status_failure(status, body) is FailureKind.CONTEXT_TOO_LARGE
    lowered = str(exc).lower()
    return any(
        hint in lowered
        for hint in ("context length", "maximum context", "context_length_exceeded", "input too long")
    )


def _maybe_retrim(messages: list[dict]) -> Optional[list[dict]]:
    """确定性重裁一次；hook 缺席/失败/无效果 → None（不重试）。"""
    if _context_retrim_fn is None or not messages:
        return None
    try:
        trimmed = _context_retrim_fn(messages)
    except Exception as e:  # noqa: BLE001 — 重裁失败走原失败路径，不吞异常
        logger.warning("[CONTEXT-RETRIM] retrim hook raised (%s); failing honestly", e)
        return None
    if not trimmed or trimmed == messages:
        return None
    return trimmed


async def call_llm(
    cfg: LLMConfig,
    messages: list[dict],
    tools: Optional[list] = None,
) -> dict:
    """同步（非流式）调用 LLM API；返回完整响应 JSON（含 usage）。

    ADR-0104 #6(g)：provider 判定 CONTEXT_TOO_LARGE 时，经确定性重裁 hook 收紧
    输入后重试**恰好一次**；仍失败则原样上抛（诚实失败，绝不静默降级）。
    """
    try:
        return await _call_llm_attempt(cfg, messages, tools)
    except Exception as exc:  # noqa: BLE001 — 分型后决定重裁重试或原样上抛
        if not _is_context_too_large_failure(exc):
            raise
        trimmed = _maybe_retrim(messages)
        if trimmed is None:
            raise
        logger.warning(
            "[CONTEXT-RETRIM] provider rejected context (%s); deterministic re-trim "
            "%d -> %d messages; retrying once (ladder 1/1) for %s",
            type(exc).__name__, len(messages), len(trimmed), cfg.model,
        )
        return await _call_llm_attempt(cfg, trimmed, tools)


async def _call_llm_attempt(
    cfg: LLMConfig,
    messages: list[dict],
    tools: Optional[list] = None,
) -> dict:
    headers = _build_headers(cfg)
    payload = _build_payload(cfg, messages, tools, stream=False)
    _key, prefix = _normalize_base_url(cfg.base_url)
    client = await get_llm_http_client(cfg.base_url)
    last_exc: Optional[BaseException] = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            response = await client.post(
                f"{prefix}/chat/completions",
                headers=headers,
                json=payload,
                timeout=cfg.timeout_s,
            )
            response.raise_for_status()
            data = response.json()
            if any(choice.get("finish_reason") == "length" for choice in data.get("choices", [])):
                raise ProviderStreamTruncated("provider output exceeded its token budget; response is incomplete")
            return data
        except Exception as exc:  # noqa: BLE001 — 分型后重抛
            if attempt + 1 >= _RETRY_ATTEMPTS or not isinstance(exc, _RETRY_TRANSPORT):
                raise
            last_exc = exc
            logger.warning(
                "call_llm connect-phase retry %d/%d for %s: %s",
                attempt + 1, _RETRY_ATTEMPTS, cfg.model, exc,
            )
            await _connect_backoff(attempt)
    raise last_exc  # pragma: no cover — 循环必然 return 或 raise


async def test_llm_connection(
    cfg: LLMConfig,
    timeout: httpx.Timeout = httpx.Timeout(connect=10.0, read=15.0, write=10.0, pool=5.0),
) -> dict:
    """连通性探针：向 provider 发一次最小补全请求并校验 HTTP 状态。

    供 ``POST /api/v1/config/llm/test`` 使用（#390）：设置面板的
    "Connectivity Test" 之前是前端 setTimeout 假成功，从不触达后端。
    这里复用与生产调用相同的 payload/header 构造与连接池，但用短超时
    让失败快速返回，而不是等生产路径的 120s。

    失败（HTTP 非 2xx / 传输层错误）向上抛异常，由调用方转成带错误
    详情的响应，绝不返回"假成功"。
    """
    headers = _build_headers(cfg)
    payload = _build_payload(
        cfg,
        [{"role": "user", "content": "ping"}],
        tools=None,
        stream=False,
    )
    _key, prefix = _normalize_base_url(cfg.base_url)
    client = await get_llm_http_client(cfg.base_url)
    response = await client.post(
        f"{prefix}/chat/completions",
        headers=headers,
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def _partial_tag_suffix_len(text: str, tag: str) -> int:
    """Length of the longest suffix of ``text`` that is a proper prefix of ``tag``."""
    for n in range(min(len(tag) - 1, len(text)), 0, -1):
        if text.endswith(tag[:n]):
            return n
    return 0


async def call_llm_stream(
    cfg: LLMConfig,
    messages: list[dict],
    tools: Optional[list] = None,
) -> AsyncGenerator[tuple[str, dict], None]:
    """流式调用 LLM。Yields (event_type, data)：
    - ('token', {'content': str, 'is_reasoning': bool}) — 增量 token
    - ('done', {'message': dict, 'finish_reason': str|None,
                'usage': dict|None}) — 流结束、整条 assistant 消息与用量

    ADR-0104 #6(g)：CONTEXT_TOO_LARGE 在任何 token 产出之前即失败（首个
    __anext__ 抛出）—— 此时经确定性重裁 hook 收紧输入重试**恰好一次**；
    一旦已有事件产出则绝不重试（会重复内容）。
    """
    gen = _call_llm_stream_attempt(cfg, messages, tools)
    try:
        try:
            first = await gen.__anext__()
        except StopAsyncIteration:
            return
        except Exception as exc:  # noqa: BLE001 — 分型后重裁重试或原样上抛
            if not _is_context_too_large_failure(exc):
                raise
            trimmed = _maybe_retrim(messages)
            if trimmed is None:
                raise
            logger.warning(
                "[CONTEXT-RETRIM] provider rejected context (%s); deterministic re-trim "
                "%d -> %d messages; retrying stream once (ladder 1/1) for %s",
                type(exc).__name__, len(messages), len(trimmed), cfg.model,
            )
            gen = _call_llm_stream_attempt(cfg, trimmed, tools)
            # 第二次尝试的首个事件；再失败则原样上抛（诚实失败）。
            try:
                first = await gen.__anext__()
            except StopAsyncIteration:
                return
        yield first
        async for event in gen:
            yield event
    finally:
        # 首 peek 后放弃/提前关闭时回收底层流连接（幂等安全）。
        try:
            await gen.aclose()
        except Exception:  # noqa: BLE001 — 关闭失败不影响主流程
            pass


async def _call_llm_stream_attempt(
    cfg: LLMConfig,
    messages: list[dict],
    tools: Optional[list] = None,
) -> AsyncGenerator[tuple[str, dict], None]:
    """流式调用（单次尝试；重试阶梯见 call_llm_stream）。Yields (event_type, data)：
    - ('token', {'content': str, 'is_reasoning': bool}) — 增量 token
    - ('done', {'message': dict, 'finish_reason': str|None,
                'usage': dict|None}) — 流结束、整条 assistant 消息与用量

    兼容 DeepSeek-R1 / MiniMax-M2.7 风格的 reasoning_content / <think> 标签：
    - 显式 reasoning_content delta 单独走 is_reasoning=True 通道
    - content 里 <think>...</think> 块自动剥到 reasoning，避免污染历史正文
    """
    headers = _build_headers(cfg)
    payload = _build_payload(cfg, messages, tools, stream=True)

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls_accum: dict[int, dict] = {}
    finish_reason: Optional[str] = None
    usage: Optional[dict] = None
    in_think_block = False
    think_tag_carry = ""

    _key, prefix = _normalize_base_url(cfg.base_url)
    timeout = httpx.Timeout(connect=10.0, read=max(180.0, cfg.timeout_s * 1.5), write=10.0, pool=5.0)
    client = await get_llm_http_client(cfg.base_url)
    # audit4 #986: 连接相位 + 建流非 2xx 的有界重试 —— 此时还未 yield 任何
    # token，重试幂等安全；一旦进入行消费循环，任何失败立即上抛（重试会
    # 重复已产出内容）。
    response = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            response = await client.send(
                client.build_request(
                    "POST", f"{prefix}/chat/completions",
                    headers=headers, json=payload, timeout=timeout,
                ),
                stream=True,
            )
            if response.status_code != 200:
                body = (await response.aread()).decode(errors="replace")
                logger.error(f"LLM Stream Error {response.status_code}: {body[:500]}")
                response.raise_for_status()
            break
        except Exception as exc:  # noqa: BLE001 — 分型后重试/重抛
            if response is not None:
                await response.aclose()
                response = None
            if attempt + 1 >= _RETRY_ATTEMPTS or not isinstance(exc, _RETRY_TRANSPORT):
                raise
            logger.warning(
                "call_llm_stream connect-phase retry %d/%d for %s: %s",
                attempt + 1, _RETRY_ATTEMPTS, cfg.model, exc,
            )
            await _connect_backoff(attempt)
    assert response is not None  # 循环必经 break（成功）或 raise

    saw_done_sentinel = False
    saw_finish_reason = False
    try:
        async for line in response.aiter_lines():
            line = line.strip()
            # Review F10: the SSE spec makes the space after "data:" optional
            # (several OpenAI-compatible gateways emit ``data:{...}``);
            # ``event:`` / ``id:`` / ``retry:`` / ``:comment`` lines are skipped.
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].lstrip()
            if data_str == "[DONE]":
                saw_done_sentinel = True
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                logger.warning(f"Failed to parse SSE chunk: {data_str[:200]}")
                continue

            # audit4 #985: usage chunk（choices 为空的最终帧）在 choices 检查
            # **之前**捕获，否则被 continue 结构性丢弃。
            chunk_usage = chunk.get("usage")
            if isinstance(chunk_usage, dict):
                usage = chunk_usage

            choices = chunk.get("choices", [])
            if not choices:
                continue
            delta = choices[0].get("delta", {})
            if choices[0].get("finish_reason"):
                saw_finish_reason = True
            finish_reason = choices[0].get("finish_reason") or finish_reason

            # reasoning delta（显式字段）
            delta_reasoning = (
                delta.get("reasoning")
                or delta.get("reasoning_content")
                or delta.get("thinking_content")
                or delta.get("thinking")
            )
            if delta_reasoning:
                reasoning_parts.append(delta_reasoning)
                yield ("token", {"content": delta_reasoning, "is_reasoning": True})

            # content delta；可能含 <think> 内联标签
            delta_content = delta.get("content")
            if delta_content:
                # Review F9: a ``<think>`` / ``</think>`` tag may be split across
                # deltas; carry a possible partial-tag tail over to the next
                # delta instead of emitting it (which leaked reasoning).
                remaining = think_tag_carry + delta_content
                think_tag_carry = ""
                while remaining:
                    tag = "</think>" if in_think_block else "<think>"
                    idx = remaining.find(tag)
                    if idx == -1:
                        hold = _partial_tag_suffix_len(remaining, tag)
                        emit = remaining[: len(remaining) - hold]
                        think_tag_carry = remaining[len(remaining) - hold:]
                        if emit:
                            if in_think_block:
                                reasoning_parts.append(emit)
                                yield ("token", {"content": emit, "is_reasoning": True})
                            else:
                                content_parts.append(emit)
                                yield ("token", {"content": emit})
                        remaining = ""
                    elif not in_think_block:
                        pre = remaining[:idx]
                        if pre:
                            content_parts.append(pre)
                            yield ("token", {"content": pre})
                        in_think_block = True
                        remaining = remaining[idx + len(tag):]
                    else:
                        think_chunk = remaining[:idx]
                        if think_chunk:
                            reasoning_parts.append(think_chunk)
                            yield ("token", {"content": think_chunk, "is_reasoning": True})
                        in_think_block = False
                        remaining = remaining[idx + len(tag):].lstrip()

            # tool_call delta
            delta_tool_calls = delta.get("tool_calls")
            if delta_tool_calls:
                for tc_delta in delta_tool_calls:
                    idx = tc_delta.get("index", 0)
                    if idx not in tool_calls_accum:
                        tool_calls_accum[idx] = {
                            "id": "",
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        }
                    tc_entry = tool_calls_accum[idx]
                    if tc_delta.get("id"):
                        tc_entry["id"] = tc_delta["id"]
                    if tc_delta.get("type"):
                        tc_entry["type"] = tc_delta["type"]
                    fn_delta = tc_delta.get("function", {})
                    if fn_delta.get("name"):
                        tc_entry["function"]["name"] += fn_delta["name"]
                    if fn_delta.get("arguments"):
                        tc_entry["function"]["arguments"] += fn_delta["arguments"]
    finally:
        # 手动管理的流式响应：正常/异常/取消路径都把连接归还连接池
        # （等价旧 ``async with client.stream`` 的释放语义）。
        await response.aclose()

    # ADR-0237 Wave 8（§35 诚实 settle）：既无 [DONE] 哨兵又无 finish_reason
    # 帧 → 流被截断（连接中断/网关裁剪）。此时把残缺内容包装成正常 done 是
    # 假成功 —— 模型回合会被当作完整回合持久化。显式抛错交给编排层处理。
    if not (saw_done_sentinel or saw_finish_reason):
        raise ProviderStreamTruncated(
            "provider stream ended without [DONE] sentinel and without finish_reason"
        )

    # Review F9: flush a held partial-tag tail that never completed.
    if think_tag_carry:
        if in_think_block:
            reasoning_parts.append(think_tag_carry)
            yield ("token", {"content": think_tag_carry, "is_reasoning": True})
        else:
            content_parts.append(think_tag_carry)
            yield ("token", {"content": think_tag_carry})
        think_tag_carry = ""

    if finish_reason == "length":
        raise ProviderStreamTruncated("provider output exceeded its token budget; response is incomplete")

    # Assemble final message
    assembled_content = "".join(content_parts)
    assembled_reasoning = "".join(reasoning_parts)
    assembled_message: dict = {"role": "assistant", "content": assembled_content}
    if assembled_reasoning:
        assembled_message["reasoning_content"] = assembled_reasoning

    if tool_calls_accum:
        assembled_tool_calls = []
        for idx in sorted(tool_calls_accum.keys()):
            tc = tool_calls_accum[idx]
            assembled_tool_calls.append({
                "id": tc["id"] or f"call_{uuid.uuid4().hex}",
                "type": tc.get("type", "function"),
                "function": {
                    "name": tc["function"]["name"],
                    "arguments": tc["function"]["arguments"],
                },
            })
        assembled_message["tool_calls"] = assembled_tool_calls

    yield ("done", {"message": assembled_message, "finish_reason": finish_reason, "usage": usage})
