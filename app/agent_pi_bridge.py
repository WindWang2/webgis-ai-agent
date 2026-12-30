"""Python bridge to Pi (earendil-works/pi) RPC mode.

Spawns Pi as a subprocess and communicates via JSON-RPC over stdin/stdout.
Supports both request/response and streaming event patterns.
Also owns tool dispatch logic for the Pi extension's HTTP callback.

Architecture-review F3: the subprocess lifecycle + async JSON-RPC multiplexing
(the genuinely deep core, ~150 LOC) is extracted into
:class:`app.services.chat.pi_rpc_client.PiRpcClient`. The event->SSE mapping
is extracted into :func:`app.services.chat.pi_event_mapper.map_event_to_sse`.
This module retains: the singleton + feature flag, the ADR-0022 dispatch-result
cache + the two dispatch adapters (the deliberate rendezvous between the Pi
HTTP-callback and SSE adapters), and the thin ``PiBridge`` orchestrator that
glues the RPC client + mapper together.

ADR-0022 constraint: ``_dispatch_result_cache``, ``_session_executed_sets``,
``dispatch_tool``, ``cache_dispatch_result``, ``get_cached_dispatch_result``,
and ``_clear_dispatch_cache`` stay here. The extracted modules have
zero knowledge of the cache.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import hashlib
import logging
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncGenerator, Callable, Optional

from app.utils.sse import sse_event
from app.services.chat.error_taxonomy import error_class_for_turn_failure
from app.services.chat.pi_event_mapper import (
    _extract_text_from_event,
    map_event_to_sse,
    strip_tool_call_markup,
)
from app.services.chat.pi_abi_models import (
    PiRpcError,
    PiToolRequest,
    PiToolResponse,
    PiTurnContextUnavailable,
    PiVendorReportedError,
)
from app.services.chat.pi_dispatch_responses import (
    composition_reject_response as _composition_reject_response,
    nested_repeat_payload as _nested_repeat_payload,
    result_too_large_payload,
    slim_pi_details_payload as _slim_pi_details_payload,
)
from app.services.chat.pi_text_gate import TurnTextGate
from app.services.chat.pi_tracker_steps import (
    record_cancelled_tracker_step as _record_cancelled_tracker_step,
    record_failed_tracker_step as _record_failed_tracker_step,
)
from app.services.chat.pi_turn_ids import (
    inject_turn_id as _inject_turn_id,
    mint_turn_id as _mint_turn_id,
)
from app.services.chat.pi_turn_closing_window import (
    closing_window_tool_block,
    closing_window_tool_response,
    mark_turn_budget_clock,
    pop_turn_budget_clock,
    turn_budget_elapsed,
)
from app.services.chat.pi_turn_tool_ledger import TurnToolLedger
from app.services.chat.pi_native_surface import (
    EXECUTE_PROXY_NAME,
    NATIVE_TOOL_NAME_SET,
    resolve_pi_tool_call,
)
# ADR-0224：turn SurfaceReceipt 对照门禁 + result ABI envelope（god-module
# 棘轮 #1377 收敛：校验/组装语义在各自模块，bridge 只留薄调用点）。
from app.services.chat.pi_bridge_surface_gate import (
    evict_turn_receipts,
    stale_surface_gate,
)
from app.services.chat.pi_result_abi import abi_tool_response
from app.services.chat.pi_bridge_tasks import bridge_pool_size, schedule_abort
from app.services.chat.pi_writer_gate import WriterLease, acquire_writer
from app.services.jobs.cancellation import CancellationToken, OperationCancelled, use_token
# 再导出（有意为之，勿被 F401 清理移除）：pi_post_dispatch 的降级锁兜底
# except 子句经 ``bridge.LockDegradedError/LockLostError`` 引用本模块属性
# ——移除后异常真正发生时 except 求值会 AttributeError，掩盖原始锁错误
# （b5187620 清理引发的真实回归，测试 test_lock_degraded_maps_to_stale_not_500 钉住）。
from app.services.distributed_lock import LockDegradedError, LockLostError  # noqa: F401
from app.services.tool_dispatch_service import ToolDispatchService, normalize_tool_name
from app.lib.harness.tool_call_event import ToolCallEvent
# PI-01（ADR-0286 D1）：turn 相位状态机（观测与防御面，不改控制流权威）。
from app.services.chat.pi_turn_state import TurnPhase, TurnPhaseTracker
from app.lib.runtime import context as rt_ctx
from app.lib.runtime.evidence import (
    Outcome,
    TurnEvidence,
    TURN_EVIDENCE,
    bind_turn_evidence,
    emit_turn_summary,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.tools.registry import ToolRegistry
    from app.services.tool_dispatch_service import ToolDispatchResult
    from app.services.chat.pi_rpc_client import PiRpcClient

# Pi 超时与自启动常量已迁至 app/pi_bridge_timeouts.py（god-module 最小拆分，
# 行为零变化）；此处原名重导出：桥内代码读桥的模块全局，测试
# ``monkeypatch.setattr(bridge_mod, "PI_*", ...)`` 路径不变。
from app.pi_bridge_timeouts import (  # noqa: E402
    PI_AUTOSTART,  # noqa: F401 — 重导出（消费方在桥外读取）
    PI_EVENT_DRAIN_TIMEOUT,
    PI_EVENT_STREAM_TIMEOUT,
    PI_HEARTBEAT_INTERVAL,
    PI_TURN_TOTAL_TIMEOUT,
)

# ── Pi tool dispatch models：定义在 pi_abi_models（叶子模块，供应答整形类辅助模块
# 免桥接引用）；此处重导出，`from app.agent_pi_bridge import PiToolRequest` 不变 ──


# ── Tool registry (injected at startup, shared by bridge + route) ──

_tool_registry: Optional["ToolRegistry"] = None


def set_tool_registry(registry: "ToolRegistry") -> None:
    """Inject the live ToolRegistry so tool dispatch goes to real GIS tools."""
    global _tool_registry
    _tool_registry = registry
    # 评审修复（#1084）：注入即重编译 Runtime Manifest —— 防止 lifespan 注入前
    # 的首次访问把空工具面指纹钉死整个进程。v2 manifest 惰性缓存一次编译，
    # refresh_runtime_manifest(registry) 按新注入的 registry 重编译（显式传
    # registry：指纹反映真实权威面，而非惰性路径新建的默认 registry ——
    # GOAL-20261130-01 权威对齐）。
    try:
        from app.lib.gis.runtime_manifest import refresh_runtime_manifest
        refresh_runtime_manifest(registry)
    except Exception:  # noqa: BLE001 - manifest 是投影，失效失败不阻断注入
        pass
    try:
        from app.services.gis_harness.capability_graph import reset_capability_graph
        reset_capability_graph()
    except Exception:  # noqa: BLE001 — graph is a projection; never block inject
        pass
    if registry is not None:
        logger.info(f"[PiBridge] Tool registry injected ({len(registry.list_tools())} tools)")


def get_tool_registry() -> "ToolRegistry":
    """Return the injected registry, raising if not yet initialized."""
    if _tool_registry is None:
        raise PiRpcError("Tool registry not initialized")
    return _tool_registry


def try_get_tool_registry() -> "Optional[ToolRegistry]":
    """Return the lifespan-injected registry, or None before startup/tests."""
    return _tool_registry


# ── Dispatch result cache (unified-tool-dispatch 票据 02) ──
#
# dispatch_tool（HTTP 回调）调度一次后把 ToolDispatchResult 按已验证 session 与
# toolCallId 缓存；_handle_tool_execution_end（SSE 适配器）随后按同一键读取，发 step_result
# 时携带 geojson_ref。这样两条适配器共享一次 dispatch，避免 Pi 回传的 result 与服务端
# 视图（已 slim、已落 ref）不一致 -- 此前 Pi 路径从不产生 ref，前端图层挂载失效。
#
# 缓存短命（一个 turn 内）：dispatch 时写入，SSE 读取后即清除，杜绝跨任务泄漏。
#
# The Pi extension carries a signed turn capability. The HTTP route verifies it and
# supplies the immutable turn session, preventing a delayed callback or colliding
# toolCallId from crossing sessions. Direct helper callers can omit session only for
# backward-compatible, unique-key lookup; production always supplies it.
# ADR-0022: this cache + the two dispatch adapters stay here - they are the
# deliberate rendezvous between the Pi HTTP-callback and SSE adapters.
_dispatch_result_cache: dict[tuple[str, str], "ToolDispatchResult"] = {}
# Sidecar: SessionPlan SSE blobs keyed like the dispatch cache, concatenated
# onto tool_execution_end. Not part of ToolDispatchResult (ADR-0022 shape).
_session_plan_sse_cache: dict[tuple[str, str], str] = {}

# #554 defect 3: ONE long-lived ToolDispatchService shared by every Pi HTTP
# callback dispatch (mirrors the legacy engine's RUN-01 pattern — a fresh
# service per callback carried a fresh instance-level _completed_keys set, so
# a repeat call within the same turn ALWAYS got the "still in flight" message
# even after the first call had long since completed; post-success dedup
# semantics were permanently dead on the Pi path). The bridge is a singleton
# and turns are strictly serial, so a module-level instance is the correct
# scope. The registry is injected once at startup; tests replace it via
# set_tool_registry, so the cache re-keys when the registry object changes.
_dispatch_service: "Optional[ToolDispatchService]" = None
_dispatch_service_registry: "Optional[ToolRegistry]" = None


def _get_shared_dispatch_service() -> "ToolDispatchService":
    """Return the bridge-wide ToolDispatchService (rebuilt only if the
    injected registry was replaced — e.g. per-test set_tool_registry swaps)."""
    global _dispatch_service, _dispatch_service_registry
    registry = get_tool_registry()
    if _dispatch_service is None or _dispatch_service_registry is not registry:
        _dispatch_service = ToolDispatchService(registry=registry)
        _dispatch_service_registry = registry
    return _dispatch_service


_DISPATCH_CACHE_MAX = 128
_SESSION_PLAN_CACHE_MAX = 128
_SESSION_EXECUTED_SETS_MAX = 128
# #2390 M3: secondary hard cap when soft eviction stops because every
# remaining key is still in an in-flight ``_active_turns`` session. Soft
# protect (#1384 H04) still preferred; hard cap bounds process memory.
_DISPATCH_CACHE_HARD_MAX = 512
_SESSION_PLAN_CACHE_HARD_MAX = 512
_SESSION_EXECUTED_SETS_HARD_MAX = 512
_dispatch_cache_hard_evictions = 0


def dispatch_cache_stats() -> dict[str, int]:
    """Cheap process-local sizes for ops / doctor (#2390 M3)."""
    return {
        "dispatch_cache_size": len(_dispatch_result_cache),
        "session_plan_sse_cache_size": len(_session_plan_sse_cache),
        "session_executed_sets_size": len(_session_executed_sets),
        "dispatch_cache_hard_evictions": int(_dispatch_cache_hard_evictions),
    }


def _cache_session_is_active(sid: object) -> bool:
    """Eviction guard: is this cache-key session running an in-flight turn?

    V5-B production routing: the pool hosts one in-flight turn per session
    concurrently, so every ``_active_turns`` key must be protected from cache
    eviction — the old single-slot view only knew the most recent registrant
    and left the other workers' sessions unprotected.
    """
    if isinstance(sid, str) and sid in _active_turns:
        return True
    ctx = getattr(sys.modules[__name__], "_active_turn_context", None)
    return isinstance(sid, str) and ctx is not None and sid == ctx[0]


def _pop_session_entries(cache: dict, session_id: str) -> None:
    """Pop only entries owned by the requested session, including an explicit empty one."""
    for key in list(cache.keys()):
        if isinstance(key, tuple):
            if key and key[0] == session_id:
                cache.pop(key, None)
        elif key == session_id:
            cache.pop(key, None)


def _evict_cache_protect_active(
    cache: dict,
    max_cap: int,
    is_tuple_key: bool = True,
    *,
    hard_max: int | None = None,
) -> None:
    """Evict oldest inactive entries; prefer not to pop in-flight ``_active_turns`` keys (#1384 H04).

    When every remaining key is still active-protected and size exceeds
    ``hard_max`` (#2390 M3), force-evict oldest entries so a long-lived
    multi-session worker cannot grow without bound.
    """
    global _dispatch_cache_hard_evictions
    if len(cache) <= max_cap:
        return
    for key in list(cache.keys()):
        sid = key[0] if is_tuple_key else key
        if not _cache_session_is_active(sid):
            cache.pop(key, None)
            if len(cache) <= max_cap:
                return
    # H04 (#1384): prefer not to evict keys belonging to in-flight
    # ``_active_turns``. Soft path stops here when still over soft cap.
    if hard_max is None or len(cache) <= hard_max:
        return
    # Hard secondary cap: FIFO force-evict oldest (dict insertion order);
    # loop condition guarantees non-empty cache → next(iter()) can't raise.
    while len(cache) > hard_max:
        oldest = next(iter(cache))
        cache.pop(oldest, None)
        _dispatch_cache_hard_evictions += 1
    logger.warning(
        "[PiBridge] cache hard-cap eviction applied size=%s soft_max=%s"
        " hard_max=%s", len(cache), max_cap, hard_max)


def _evict_dispatch_result_cache() -> None:
    _evict_cache_protect_active(
        _dispatch_result_cache,
        _DISPATCH_CACHE_MAX,
        is_tuple_key=True,
        hard_max=_DISPATCH_CACHE_HARD_MAX,
    )


def _evict_session_plan_sse_cache() -> None:
    _evict_cache_protect_active(
        _session_plan_sse_cache,
        _SESSION_PLAN_CACHE_MAX,
        is_tuple_key=True,
        hard_max=_SESSION_PLAN_CACHE_HARD_MAX,
    )


def _evict_session_executed_set() -> None:
    _evict_cache_protect_active(
        _session_executed_sets,
        _SESSION_EXECUTED_SETS_MAX,
        is_tuple_key=False,
        hard_max=_SESSION_EXECUTED_SETS_HARD_MAX,
    )


def cache_dispatch_result(
    tool_call_id: str,
    result: "ToolDispatchResult",
    session_id: str = "",
) -> None:
    """缓存一次 dispatch 的结果，供 SSE 适配器按 session/toolCallId 读取。"""
    _dispatch_result_cache[(session_id, tool_call_id)] = result
    _evict_dispatch_result_cache()


def cache_session_plan_sse(tool_call_id: str, sse: str, session_id: str = "") -> None:
    if not sse:
        return
    # 追加而非覆盖（review A-1/B-2）：同一 tool call 可能既缓存
    # session_plan progress 又缓存 map_finalization —— 覆盖会把前者静默
    # 丢掉（take 只 pop 一次），旗舰场景（完成 DAG 的那个工具结果）前端
    # 将丢失行进度事件。SSE 事件是行分隔文本，直接拼接即两个事件。
    key = (session_id, tool_call_id)
    _session_plan_sse_cache[key] = _session_plan_sse_cache.get(key, "") + sse
    _evict_session_plan_sse_cache()


def take_session_plan_sse(tool_call_id: str, session_id: str = "") -> str:
    """Pop SessionPlan SSE cached for this tool call (empty if none)."""
    return _session_plan_sse_cache.pop((session_id, tool_call_id), "")


def get_cached_dispatch_result(
    tool_call_id: str,
    session_id: Optional[str] = None,
) -> "Optional[ToolDispatchResult]":
    """读取并弹出缓存的 dispatch 结果（读后即清，单次消费）。"""
    if session_id is not None:
        return _dispatch_result_cache.pop((session_id, tool_call_id), None)
    # Backward-compatible test/helper path. Production always supplies the
    # turn session and therefore never performs this cross-key search.
    matches = [key for key in _dispatch_result_cache if key[1] == tool_call_id]
    if len(matches) != 1:
        return None
    return _dispatch_result_cache.pop(matches[0], None)


def _clear_dispatch_cache(session_id: Optional[str] = None) -> None:
    """清空指定 session 或所有的 dispatch 缓存（新 turn 开始时按 session 清空）。"""
    if session_id is not None:
        _pop_session_entries(_dispatch_result_cache, session_id)
        _pop_session_entries(_session_plan_sse_cache, session_id)
    else:
        _dispatch_result_cache.clear()
        _session_plan_sse_cache.clear()


def _cleanup_turn_state(turn_sid: str) -> None:
    """Turn-end cleanup: dedup sets + dispatch cache for the ending turn's session.

    Dispatch results and SessionPlan SSE written by the HTTP callback for this
    session are dropped if never consumed. Scoped to turn_sid to prevent wiping
    unrelated sessions' state under multi-session concurrency.
    ADR-0224：同 session 的 SurfaceReceipt 随 turn 生命周期一并回收
    （见 pi_bridge_surface_gate.evict_turn_receipts）。
    """
    _session_executed_sets.pop(turn_sid, None)
    _pop_session_entries(_dispatch_result_cache, turn_sid)
    _pop_session_entries(_session_plan_sse_cache, turn_sid)
    evict_turn_receipts(turn_sid)
    # GOAL-20261201-01：组合 tracker 随 turn 回收（进程内派生态，不跨 turn）。
    try:
        from app.services.chat.pi_composition import pop_tracker

        pop_tracker(turn_sid)
    except Exception:  # noqa: BLE001 — 清理绝不阻断
        logger.debug("[PiBridge] composition tracker pop failed", exc_info=True)
    from app.services.chat.pi_no_progress import clear_pi_no_progress_streak
    clear_pi_no_progress_streak(turn_sid)


def _cleanup_turn_state_if_current(turn_sid: str, turn_id: str) -> None:
    """Session-scoped turn cleanup guarded by turn identity (#2328 / F-RT-01).

    The inner ``finally`` already runs ``_cleanup_turn_state`` while this
    turn still holds the lease. The outer backstop runs *after* the lease
    is released and after several awaits, so a same-session successor may
    already own the table entry and may have cached its own dispatch
    results. If ``get_active_turn_entry(session_id)`` is a different
    ``turn_id``, skip — the successor's start already cleared the previous
    turn's session state. Clean up only when this turn still owns the
    table entry, or the table is empty (inner cleanup never ran).
    """
    if not turn_sid:
        return
    entry = get_active_turn_entry(turn_sid)
    if entry is not None and entry.turn_id != turn_id:
        return
    _cleanup_turn_state(turn_sid)


def _resolve_event_tool_name(event: dict) -> str:
    """事件流里的工具名 → 组合资格身份（R1 P2-1）。

    ``webgis_execute`` 是扩展侧代理（不在 ToolRegistry）：事件名只是代理，
    真正的工具在 ``args.toolName``。若按代理名注册，嵌套长尾只读调用会在
    provisional 父下被误判 blocked/mutating（且缓存拒绝让 HTTP 侧无法纠正）。
    解析失败（缺 args）→ 返回空串 = 跳过注册，由 HTTP 回调权威裁决。
    """
    name = str(event.get("toolName") or "")
    if name != "webgis_execute":
        return name
    args = event.get("args")
    if isinstance(args, dict):
        inner = args.get("toolName") or args.get("name")
        if isinstance(inner, str) and inner:
            # 与 HTTP 回调同款归一（legacy 别名，如 get_state → 真实工具名）——
            # 否则事件泵会按未归一别名缓存 blocked 拒绝，HTTP 侧无法纠正
            # （R2 P3-2）。
            return normalize_tool_name(inner)
    return ""


def _record_composition_event(session_id: str, turn_id: str, event: dict) -> None:
    """GOAL-20261201-01（WP03）：事件泵组合注册（双源之一）。

    vendor 内置工具（codemode/tool_search）不回调宿主 HTTP 面 —— 其
    tool_execution_start/end 只出现在事件流。顶层调用由此补注册（真实身份），
    内建工具执行中的嵌套调用回调随后即可正确认父（否则被误判顶层，
    nested mutating 拒绝与聚合预算全部失效）。代理名经 ``args`` 解析为真实
    工具身份（P2-1）。never-raise。
    """
    try:
        etype = str(event.get("type") or "")
        if etype not in ("tool_execution_start", "tool_execution_end"):
            return
        call_id = str(event.get("toolCallId") or "")
        if not call_id or not session_id or not turn_id:
            return
        from app.services.chat.pi_composition import tracker_for

        tracker = tracker_for(session_id, turn_id)
        if etype == "tool_execution_start":
            resolved = _resolve_event_tool_name(event)
            if not resolved:
                # 代理无法静态解析：不注册（HTTP 回调解出真实身份后权威裁决）。
                return
            tracker.register_call(call_id, resolved, get_tool_registry())
        else:
            tracker.complete_call(call_id, ok=not bool(event.get("isError")))
    except Exception:  # noqa: BLE001 — 组合记账绝不阻断事件泵
        logger.debug("[PiBridge] composition event record failed", exc_info=True)


async def dispatch_tool(request: PiToolRequest, *, _strict_turn_scope: bool = False) -> PiToolResponse:
    """Dispatch a GIS tool call via ToolDispatchService, cache the result for the SSE adapter.

    Pi 边界安全检查（工具存在性、tier>=3 拒绝）保留在此处--它们是 Pi 路径特有的
    守卫（candidate #5，本批工作 Out of Scope），不属于统一调度的核心职责。
    实际调度（ref 存储、自愈、广播、去重）全部委托给 ToolDispatchService。

    HTTP 回调适配器：把 service 返回的 llm_payload 翻译成 PiToolResponse.content。
    结果按 (session_id, toolCallId) 缓存，供 SSE 适配器读取并发携带 geojson_ref 的 step_result。

    ``_strict_turn_scope``：HTTP 路由（pi_tools）置 True —— verified turn 无
    本地活跃入口时抛 :class:`PiTurnContextUnavailable`（路由映射 409
    TURN_NOT_LOCAL：多 pod 亲和冲突，绝不自动重放）。直连 in-process
    调用保持 #993 审计语义：迟到回调（verified turn 已非本地活跃 turn）
    不借用后继 turn 身份，回落 legacy 无上下文路径，由下游 tracker/evidence
    守卫丢弃迟到 step 并 warning。
    """
    registry = get_tool_registry()
    tool_name = normalize_tool_name(request.name)
    arguments = dict(request.arguments or {})
    # The HTTP route verifies a signed turn token and writes its immutable sid
    # here. Direct in-process callers/tests may still supply sessionId.
    session_id = request.sessionId or ""
    # V4 Wave 8（ADR-0104）：调度全程绑定 turn RuntimeContext —— 调度面/
    # planner / registry 内的 18 阶段链发射（emit_chain*）据此解析 turn_id；
    # 上下文缺席时发射面静默跳过，绝不伪造链。
    _verified_turn = ""
    try:
        _verified_turn = str(getattr(request, "verifiedTurnId", "") or "")
    except Exception:  # noqa: BLE001
        _verified_turn = ""
    # Only the authenticated adapter's verified (session, turn) pair can
    # recover caller authority. Capture the entry once before any await: a
    # delayed callback must never borrow a successor turn's identity.
    trusted_entry = None
    if _verified_turn:
        _candidate = get_active_turn_entry(session_id)
        if _candidate is not None and _candidate.turn_id == _verified_turn:
            trusted_entry = _candidate
        if trusted_entry is None and _strict_turn_scope:
            raise PiTurnContextUnavailable(
                "Pi callback has no matching local active turn"
            )
        # #993（非 strict 的直连路径）：verified turn 已非本地活跃 turn =
        # 迟到回调。trusted_entry 保持 None（绝不借用后继 turn 身份），
        # 回落 legacy 无上下文路径；tracker/evidence 守卫丢弃迟到记录。
        if trusted_entry is not None:
            try:
                from app.lib.runtime import context as rt_ctx

                _turn_binding = rt_ctx.bind_runtime_context(
                    turn_id=_verified_turn, session_id=session_id,
                )
            except Exception:  # noqa: BLE001 — 绑定失败按无上下文降级
                _turn_binding = None
        else:
            _turn_binding = None
    else:
        _turn_binding = None
    # G29（WP05）：绑定 toolCallId（工具体内 mint_envelope 读取，铸封套用）。
    from app.services.chat.pi_interaction_envelope import bind_tool_call_id

    try:
        with bind_tool_call_id(request.toolCallId):
            return await _dispatch_tool_bound(
                request, registry, tool_name, arguments, session_id,
                trusted_entry=trusted_entry,
            )
    finally:
        if _turn_binding is not None:
            try:
                _turn_binding.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass


async def _dispatch_tool_bound(
    request: "PiToolRequest",
    registry,
    tool_name: str,
    arguments: dict,
    session_id: str,
    *,
    trusted_entry: Optional["_ActiveTurnEntry"] = None,
) -> "PiToolResponse":
    """dispatch_tool 的主体（turn 上下文已绑定后进入）。"""
    # The HTTP route verifies a signed turn token and writes its immutable sid
    # here. Direct in-process callers/tests may still supply sessionId. Never
    # fall back to the bridge's mutable active turn: a delayed callback could
    # otherwise mutate the next session.
    if not session_id:
        raise PiRpcError("Pi tool callback has no verified turn session")

    # #2335 / F-RT-02: detect a late callback *before* any SessionPlan
    # accounting. trusted_entry was snapshotted in dispatch_tool before
    # any await; a verified turn that is no longer the local active turn
    # leaves trusted_entry as None and must not mark the successor plan
    # running. begin_step uses this snapshotted turn id, never a later
    # live active_turn_correlation read.
    _verified_turn = str(getattr(request, "verifiedTurnId", "") or "")
    _late_for_plan = bool(_verified_turn) and (
        trusted_entry is None or trusted_entry.turn_id != _verified_turn
    )
    if trusted_entry is not None:
        _plan_turn_id = trusted_entry.turn_id
    elif _verified_turn:
        _plan_turn_id = _verified_turn
    else:
        # Legacy in-process path (no verifiedTurnId): snapshot once,
        # before the awaits below, so a successor cannot be attributed.
        _snap_turn, _, _ = active_turn_correlation(session_id)
        _plan_turn_id = _snap_turn or ""

    # Unknown bare names reject with discover guidance. ADR-0103: names on the
    # dynamic registered surface (spawn dump == extension registration) dispatch
    # straight through the shared pipeline — same tier/confirm gates. The
    # classification set is the *registered surface* (model-visible, non-tier-3),
    # not the full registry: hidden/tier-3 names stay proxy-only or rejected,
    # matching the extension's registration reality.
    try:
        from app.services.chat.pi_native_surface import registered_surface_names

        _registered = set(registered_surface_names(registry)) | NATIVE_TOOL_NAME_SET
    except Exception:  # noqa: BLE001 — 分类退化为冻结面行为
        _registered = None
    resolved = resolve_pi_tool_call(
        tool_name, arguments, allow_passthrough=False,
        registered_surface=sorted(_registered) if _registered is not None else None,
    )
    if resolved.kind == "reject":
        # ADR-0253 D5：面外裸名 / wrap-reject 计数（invalid tool-name rate）。
        try:
            from app.services.chat.pi_surface_metrics import record_invalid_tool_name

            record_invalid_tool_name(tool_name, reason=resolved.error[:160])
        except Exception:  # noqa: BLE001 — 指标绝不阻断
            pass
        return PiToolResponse(
            toolCallId=request.toolCallId,
            content=[{"type": "text", "text": resolved.error}],
            details={"error": "native_surface_reject", "tool": tool_name},
            isError=True,
        )
    # ADR-0253 D5：proxy 长尾 vs 注册面直调分类计数（proxy fallback rate）。
    # 记录点在存在性/tier/闸检查**之后**（review nit）：进入真实 dispatch
    # 的调用才计入 fallback 分母，避免未派发调用稀释 proxy_fallback_rate。
    _proxied = request.name == EXECUTE_PROXY_NAME and resolved.kind == "execute"
    tool_name = normalize_tool_name(resolved.name)
    arguments = dict(resolved.arguments)

    # ADR-0224：turn SurfaceReceipt 对照（fingerprint echo + 面成员硬校验 +
    # ADR-0288 发现 grant）——语义与故障模型见 pi_bridge_surface_gate.stale_surface_gate。
    stale = stale_surface_gate(request, session_id, tool_name, _proxied, registry)
    if stale is not None:
        return stale

    if session_id and not _late_for_plan:
        try:
            from app.services.session_plan import ensure_session_plan_slot
            await ensure_session_plan_slot(session_id)
        except Exception:
            logger.exception("[PiBridge] SessionPlan slot open failed session=%s", session_id)
    # Validate tool exists
    available = set(registry.list_tools())
    if tool_name not in available:
        return PiToolResponse(
            toolCallId=request.toolCallId,
            content=[{
                "type": "text",
                "text": (
                    f"Tool '{tool_name}' not found. "
                    f"Available tools: {', '.join(sorted(available)[:20])}"
                ),
            }],
            # H01（K7）：稳定机器码（先例：native_surface_reject 的
            # details.error；码值与 registry.dispatch 的 UNKNOWN_TOOL 同源）。
            details={"error": "UNKNOWN_TOOL", "tool": str(tool_name)[:128]},
            isError=True,
        )

    # 审计 SEC-01/SEC-02：拒绝 tier>=3 工具（如 create_new_skill = RCE）。
    # Pi 扩展是半信任的（共享密钥保护），但仍不应能触发写盘 + exec_module。
    tier = registry.metadata(tool_name).get("tier", 1)
    if tier >= 3:
        return PiToolResponse(
            toolCallId=request.toolCallId,
            content=[{
                "type": "text",
                "text": f"Tool '{tool_name}' is tier-{tier} (destructive) and cannot be dispatched via Pi bridge.",
            }],
            # H01（K7）：与 registry tier-3 闸同码（TIER3_CONFIRMATION_REQUIRED）。
            details={
                "error": "TIER3_CONFIRMATION_REQUIRED",
                "tool": str(tool_name)[:128],
                "tier": int(tier),
            },
            isError=True,
        )

    # 宿主收尾窗口：回合耗时过了预算软阈值、且本轮产品已定稿 / 显示已收口
    # 时，后续工具调用不再执行，直接回一条收尾指令（把剩余预算留给终答；
    # 见 pi_turn_closing_window）。先于组合 admission —— 被拒的调用不进父子
    # 记账，也不推进无进展连击。never-raise；没有预算时钟的调用不介入。
    _window_block = await closing_window_tool_block(
        session_id, _plan_turn_id, tool_name,
        elapsed_s=turn_budget_elapsed(_plan_turn_id),
        budget_s=PI_TURN_TOTAL_TIMEOUT,
    )
    if _window_block is not None:
        logger.info(
            "[PiBridge][closing-window] tool call deferred to final answer "
            "session=%s turn=%s tool=%s closed_by=%s remaining_s=%s",
            session_id, _plan_turn_id, tool_name,
            _window_block.get("closed_by"), _window_block.get("remaining_s"),
        )
        return closing_window_tool_response(_window_block, request.toolCallId, tool_name)

    # GOAL-20261201-01（WP03/WP04/WP05）：组合 admission —— 父子关系只来自
    # vendor 嵌套 id（<parent>/<n>）且父已在 tracker 注册；预算/嵌套副作用
    # typed 裁决（超限拒新调用，不打断已运行分支）。仅经 HTTP 回调验证的
    # turn 入 tracker（直连调用无 turn 边界 —— 不冒认、零行为变化）。
    _comp_tracker = None
    _comp_admission = None
    _comp_verified_turn = str(getattr(request, "verifiedTurnId", "") or "")
    if _comp_verified_turn:
        try:
            from app.services.chat.pi_composition import tracker_for

            _comp_tracker = tracker_for(session_id, _comp_verified_turn)
            _comp_admission = _comp_tracker.register_call(
                str(request.toolCallId or ""), tool_name, registry
            )
        except Exception:  # noqa: BLE001 — 组合记账绝不阻断 dispatch
            logger.debug("[PiBridge] composition admission failed", exc_info=True)
            _comp_tracker = None
            _comp_admission = None
        if _comp_admission is not None and not _comp_admission.allowed:
            return _composition_reject_response(request, tool_name, _comp_admission)

    def _comp_complete(
        result: Any = None, *, ok: bool = True,
        cancelled: bool = False, error_code: str = "",
    ) -> None:
        """组合记账完成（幂等；绝对不阻断 dispatch 主路径）。

        定义在 admission 之后/输入闸之前 —— 任何 admission 已放行但提前
        返回的路径（schema 闸拒绝等）都能落终态，节点不会悬挂为 running
        （R1 P3-6）。
        """
        if _comp_tracker is None:
            return
        try:
            _bytes = 0
            slim = getattr(result, "slim_event", None)
            if slim:
                _bytes = len(json.dumps(
                    slim, ensure_ascii=False, default=str).encode("utf-8"))
            _comp_tracker.complete_call(
                str(request.toolCallId or ""), ok=ok,
                output_bytes=_bytes, cancelled=cancelled,
                error_code=error_code,
            )
        except Exception:  # noqa: BLE001
            logger.debug("[PiBridge] composition complete failed", exc_info=True)

    # #1395/#1477 → ADR-0204 D3：capability dispatch bind 已迁入
    # ToolDispatchService.dispatch（唯一调用点，四条 agent 路径同语义）。
    # 本桥不再预检 —— 拒绝经 dispatch 的 typed error 结果原样流达：
    # content = denial_text（llm_payload），details = CAPABILITY_INELIGIBLE
    # details（raw_result），与下方 PiToolResponse 组装同一条链。

    # ADR-0253 D3：pre-dispatch 严格校验闸（dedup / wave 排队 / ref 解析
    # 之前）。机器可读 typed error（schema_validation_rejected），不伪装成
    # 工具业务失败；registry dispatch 内部校验保持原样（本闸是前置快路径，
    # 零误拒优先 —— 漏拒由 registry 兜底）。闸自身异常内部已吞（放行）。
    try:
        from app.services.chat.pi_input_gate import (
            GATE_ERROR_CODE,
            GATE_ERROR_KEY,
            gate_reject_response_text,
            validate_pi_tool_arguments,
        )
        from app.services.chat.pi_surface_metrics import record_validation_reject

        _gate_report = validate_pi_tool_arguments(registry, tool_name, arguments)
        if _gate_report is not None:
            record_validation_reject(tool_name, _gate_report.get("issues", []))
            # v3(Phase E) 契约保持：拒绝对计划可见 —— 校验非法 ≠ 能力未尝试，
            # 命中的能力行仍标 failed（可重试），不能停留 pending。与 dispatch
            # error 分支同款 best-effort 记账（绝不阻断 typed 拒绝返回）。
            # #2335: late callbacks must not stamp the successor SessionPlan.
            if not _late_for_plan:
                try:
                    from app.services.session_plan import apply_tool_result, events_to_sse

                    _gate_raw = {
                        "success": False,
                        "code": GATE_ERROR_CODE,
                        "message": gate_reject_response_text(tool_name, _gate_report)[:300],
                        "schema_issues": _gate_report["issues"],
                    }
                    _gate_events = await apply_tool_result(
                        session_id, tool_name, _gate_raw, success=False
                    )
                    if _gate_events:
                        cache_session_plan_sse(
                            request.toolCallId,
                            events_to_sse(_gate_events, session_id),
                            session_id,
                        )
                except (TimeoutError, asyncio.TimeoutError):
                    # review P2：与 dispatch error 分支同款锁竞争重试一次 ——
                    # 丢 failed 标记 = 行停留 pending，DAG 下游不被阻塞。
                    try:
                        from app.services.session_plan import apply_tool_result, events_to_sse

                        _gate_events = await apply_tool_result(
                            session_id, tool_name, _gate_raw, success=False
                        )
                        if _gate_events:
                            cache_session_plan_sse(
                                request.toolCallId,
                                events_to_sse(_gate_events, session_id),
                                session_id,
                            )
                    except Exception:  # noqa: BLE001
                        logger.debug(
                            "[PiBridge] gate reject plan-mark retry failed session=%s tool=%s",
                            session_id, tool_name, exc_info=True,
                        )
                except Exception:  # noqa: BLE001 — 记账是披露面，typed 拒绝优先
                    logger.debug(
                        "[PiBridge] gate reject plan-mark failed session=%s tool=%s",
                        session_id, tool_name, exc_info=True,
                    )
            _comp_complete(ok=False, error_code=str(GATE_ERROR_CODE)[:32])
            return PiToolResponse(
                toolCallId=request.toolCallId,
                content=[{
                    "type": "text",
                    "text": gate_reject_response_text(tool_name, _gate_report),
                }],
                details={
                    "error": GATE_ERROR_KEY,
                    "code": GATE_ERROR_CODE,
                    "tool": tool_name,
                    "issues": _gate_report["issues"],
                    "normalized_repairs": _gate_report["normalized_repairs"],
                    "retryable": True,
                },
                isError=True,
            )
    except Exception:  # noqa: BLE001 — 闸装配故障绝不阻断 dispatch
        logger.debug("[PiBridge] input gate unavailable tool=%s", tool_name, exc_info=True)

    if session_id:
        # ADR-0180：dispatch 前把将服务的能力步标 running（只对命中计划能力
        # 的工具产生写；崩溃后留下诚实的 in-flight 标记供 K7 恢复判定）。
        # #2335 / F-RT-02: re-check liveness immediately before accounting.
        # A successor may have registered during the awaits above; if this
        # verified turn is no longer the table entry, skip so the successor
        # SessionPlan cannot be marked running. The turn_id passed in is
        # the snapshot (trusted_entry.turn_id / verifiedTurnId), never a
        # fresh active_turn_correlation read.
        if _verified_turn:
            _live_entry = get_active_turn_entry(session_id)
            if (
                _live_entry is None
                or _live_entry.turn_id != _verified_turn
            ):
                _late_for_plan = True
        if not _late_for_plan:
            try:
                from app.services.harness_kernel import get_runtime

                await get_runtime(session_id).begin_step(
                    tool_name=tool_name,
                    tool_call_id=request.toolCallId,
                    turn_id=_plan_turn_id,
                    host="pi",
                )
            except Exception:
                logger.debug(
                    "[PiBridge] kernel begin_step failed session=%s tool=%s",
                    session_id, tool_name, exc_info=True,
                )

    # ADR-0253 D5：proxy 长尾 vs 注册面直调分类计数（proxy fallback rate）——
    # 已通过存在性/tier/闸，进入真实 dispatch 的调用才计数。
    try:
        from app.services.chat.pi_surface_metrics import record_surface_call

        record_surface_call(proxied=_proxied, tool=tool_name)
    except Exception:  # noqa: BLE001 — 指标绝不阻断
        pass

    # 统一调度：委托给 ToolDispatchService（票据 01 引入）。
    # executed_tools 复用一个 session 级 set，让重复调用拦截在 service 内生效。
    # 服务实例按 bridge 复用（#554 缺陷 3）：每回调新建实例会让 _completed_keys
    # 永远为空，同回合内已完成调用的重复调用被误报为"仍在执行中"。
    service = _get_shared_dispatch_service()
    tc = {"id": request.toolCallId, "function": {"name": tool_name, "arguments": arguments}}
    executed = _session_executed_sets.setdefault(session_id, set())
    _evict_session_executed_set()

    # Runtime observability (W3): recover the active turn's correlation.
    # V5-B: resolve by the callback's verified session (pool-safe); the
    # cross-session guard below still drops mismatched attributions.
    turn_id, run_id, active_session = active_turn_correlation(session_id)
    if (
        request.sessionId
        and active_session
        and request.sessionId != active_session
    ):
        turn_id, run_id = None, None
    if trusted_entry is not None:
        turn_id, run_id = trusted_entry.turn_id, trusted_entry.run_id
    caller = trusted_entry.caller if trusted_entry is not None else _PiCallerIdentity()
    rt_ev = TURN_EVIDENCE.get(turn_id)

    with contextlib.ExitStack() as _rt_stack:
        _rt_stack.enter_context(rt_ctx.bind_runtime_context(
            turn_id=turn_id, run_id=run_id, session_id=request.sessionId
        ))
        from app.services.provenance.context import (
            ToolExecutionContext, reset_tool_execution_context, set_tool_execution_context,
        )

        # Bind even the anonymous/legacy case to mask unrelated inherited
        # workflow context; ExitStack restores it on success, error or cancel.
        _identity_token = set_tool_execution_context(ToolExecutionContext(
            user_id=caller.user_id, org_id=caller.org_id,
            project_id=caller.project_id, session_id=session_id, run_id=run_id,
        ))
        _rt_stack.callback(reset_tool_execution_context, _identity_token)
        if rt_ev is not None:
            _rt_stack.enter_context(bind_turn_evidence(rt_ev))
        t0 = time.monotonic()
        # 结果规模超限（会话单产物字节上限）要与服务故障区分开 —— 见下方
        # except 分支；延迟导入与本文件其它 session_data 引用同纪律。
        from app.services.session_data import SessionPayloadBudgetExceeded as _BudgetExceeded

        try:
            # V5-B: resolve the turn's cancellation token by SESSION from the
            # active-turn table (pool-safe).
            _entry = trusted_entry or (get_active_turn_entry(session_id) if session_id else None)
            if _entry is not None:
                dispatch_token = _entry.token
            else:
                dispatch_token = None
            # Pi 兼容（ADR-0052 parity）：legacy tool_pipeline 在 dispatch 外
            # 建 JobOrigin（contextvar），工具内创建的 durable job 由此带上
            # session/turn/step 关联、且 created_job_ids 可回读成
            # background_job_ids。Pi 直调 service.dispatch 此前没有 origin ——
            # job 关联断链 + SSE 永不携带。同款包裹（turn 关联来自在飞 turn
            # 的 correlation，与上面 evidence 同源）。
            from app.services.jobs.context import JobOrigin, use_origin

            _job_origin = JobOrigin(
                session_id=session_id or None,
                owner_id=caller.user_id,
                owner_token=caller.owner_token,
                org_id=caller.org_id,
                project_id=caller.project_id,
                run_id=run_id,
                turn_id=turn_id,
                agent_task_id=None,
                agent_step_id=None,
                tool_call_id=request.toolCallId or None,
                tool_name=tool_name,
            )
            with use_token(dispatch_token), use_origin(_job_origin):
                result = await service.dispatch(tc, session_id, executed)
                # GOAL-20261201-01（WP04）：输出字节记账（瘦身后 payload 口径，
                # tracker 内按预算夹紧；error 结果同样计入 —— 都是真实产生
                # 并回给模型的字节）。``repeated``（同参已完成去重）对模型是
                # 合法结果（拿到既有答案），记 ok；仅 ``error`` 记 failed。
                _comp_complete(result, ok=(result.status in ("ok", "repeated")))
                if _job_origin.created_job_ids:
                    # 结果携带（SSE mapper 读取；ToolDispatchResult 字段为
                    # additive 默认空）。
                    try:
                        result.background_job_ids = list(_job_origin.created_job_ids)
                    except Exception:  # noqa: BLE001 — 披露是增值，不阻断
                        pass
                    if session_id:
                        try:
                            from app.services.harness_kernel import get_runtime

                            await get_runtime(session_id).note_background_continuation(
                                tool_name=tool_name,
                                turn_id=turn_id or "",
                                host="pi",
                            )
                        except Exception:  # noqa: BLE001 — 标记失败不阻断工具结果
                            logger.debug(
                                "[PiBridge] background continuation mark failed session=%s tool=%s",
                                session_id, tool_name, exc_info=True,
                            )
        except OperationCancelled:
            # audit #821: 协作取消 ≠ 工具故障（ADR-0052 / legacy tool_pipeline 同义）
            # —— 记 cancelled 证据并返回结构化取消响应，而不是落入 catch-all
            # 的 is_error=True + HTTP 500。
            # #1069(A-6): isError=True 与 legacy 对齐（tool_pipeline 返回
            # status=error + step_cancelled）—— 模型此前看到「成功」而文本说
            # 取消，可能当作数据已到达继续推理。同时补记 tracker 步骤（此前
            # 取消/异常 dispatch 完全不出现在 /tasks）。
            duration_ms = int((time.monotonic() - t0) * 1000)
            harness = _get_session_harness(session_id)
            if harness is not None:
                harness.record_event(ToolCallEvent(
                    tool_call_id=request.toolCallId,
                    tool_name=tool_name,
                    arguments=arguments,
                    duration_ms=duration_ms,
                    is_error=False,
                    error_msg="",
                    result={"cancelled": True},
                    session_id=session_id,
                ))
            _record_cancelled_tracker_step(request, tool_name, arguments)
            _comp_complete(cancelled=True)
            _cancel_resp = abi_tool_response(
                request.toolCallId, "工具执行已被用户取消",
                {"cancelled": True}, None, is_error=True, cancelled=True,
            )
            try:
                from app.services.chat.pi_composition import (
                    attach_composition_to_response,
                )

                return attach_composition_to_response(
                    _cancel_resp, _comp_tracker, request.toolCallId
                )
            except Exception:  # noqa: BLE001 — 投影绝不阻断取消返回
                return _cancel_resp
        except _BudgetExceeded as exc:
            # 视觉闭环 QA Case 4 实测：982 所学校的双环缓冲一个结果就超过会话
            # 单产物字节上限，此前冒泡成 /pi-tools/execute 500 —— codemode 脚本
            # 随之中止，模型只看到 "HTTP 500: Internal Server Error"，既不知道
            # 是结果太大，也不知道怎么缩小。这是结果规模问题而非服务故障：
            # 回结构化错误 + 可执行的缩小建议（isError=True，与取消分支同一
            # 纪律），脚本里的后续子调用照常进行。
            duration_ms = int((time.monotonic() - t0) * 1000)
            harness = _get_session_harness(session_id)
            if harness is not None:
                harness.record_event(ToolCallEvent(
                    tool_call_id=request.toolCallId,
                    tool_name=tool_name,
                    arguments=arguments,
                    duration_ms=duration_ms,
                    is_error=True,
                    error_msg=str(exc)[:200],
                    result={"code": "RESULT_TOO_LARGE"},
                    session_id=session_id,
                ))
            _comp_complete(ok=False, error_code="RESULT_TOO_LARGE")
            _budget_text, _budget_hint, _budget_details = result_too_large_payload(
                exc.payload_bytes, exc.max_bytes
            )
            _record_failed_tracker_step(request, tool_name, arguments, _budget_text)
            _budget_resp = abi_tool_response(
                # 正文带上缩小建议：脚本的 console / 模型首先读的是 text
                request.toolCallId, _budget_text + _budget_hint,
                _budget_details, None, is_error=True,
            )
            try:
                from app.services.chat.pi_composition import (
                    attach_composition_to_response,
                )

                return attach_composition_to_response(
                    _budget_resp, _comp_tracker, request.toolCallId
                )
            except Exception:  # noqa: BLE001 — 投影绝不阻断错误返回
                return _budget_resp
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            harness = _get_session_harness(session_id)
            if harness is not None:
                harness.record_event(ToolCallEvent(
                    tool_call_id=request.toolCallId,
                    tool_name=tool_name,
                    arguments=arguments,
                    duration_ms=duration_ms,
                    is_error=True,
                    error_msg=str(exc)[:200],
                    result={},
                    session_id=session_id,
                ))
            _comp_complete(ok=False, error_code=type(exc).__name__[:32])
            raise

        if result.status == "ok" and rt_ev is not None:
            for ma in result.map_actions:
                rt_ev.record_map_action_issued(ma["action_id"])

    duration_ms = int((time.monotonic() - t0) * 1000)

    # 记录到 TaskTracker 以支持 /api/tasks/* 观察
    # #993: 迟到回调不得把 step 记到 tasks[-1] —— route 的 is_active_pi_turn
    # 检查发生在 dispatch 之前，工具执行期间本 turn 可能被取消/结算而新 turn
    # 已建 task（tasks[-1] 已归属新 turn）。以回调自带的 verifiedTurnId（签名
    # turn token 解出）对当前活跃 turn：不匹配 → 丢弃迟到 step + warning，
    # 不错记。未经 route 验证的直连调用（verifiedTurnId=None）保持旧行为。
    try:
        from app.services.chat.engine_instance import try_get_chat_engine
        engine = try_get_chat_engine()
        if engine is None:
            raise RuntimeError("ChatEngine not initialized")
        callback_turn = request.verifiedTurnId
        active_turn, _run, _sid = active_turn_correlation(session_id)
        if callback_turn is not None and callback_turn != active_turn:
            logger.warning(
                "[PiBridge] drop late tool step (tool=%s, turn=%s, session=%s): "
                "callback's turn is no longer active; latest task belongs to a newer turn",
                tool_name, callback_turn, session_id,
            )
        else:
            tasks = engine.tracker.list_by_session(session_id)
            if tasks:
                latest_task = tasks[-1]
                # #1069(A-6): TaskStatus 无 "pending"（running/completed/
                # failed/cancelled）—— 旧条件里的 "pending" 是死分支。
                if latest_task.status.value == "running":
                    step = engine.tracker.start_step(latest_task.id, tool_name, arguments)
                    # ADR-0052 parity：durable job 挂到该 tool step（与 legacy
                    # tool_pipeline 的 step.background_job_ids 同义）。
                    try:
                        step.background_job_ids = list(getattr(result, "background_job_ids", []) or [])
                    except Exception:  # noqa: BLE001
                        logger.warning("Pi task background-job attribution failed", exc_info=True)
                    if result.status == "ok":
                        engine.tracker.complete_step(latest_task.id, step.id, result.raw_result)
                    else:
                        engine.tracker.fail_step(latest_task.id, step.id, result.llm_payload[:200])
    except Exception:
        logger.warning("Pi task step accounting unavailable session=%s tool=%s", session_id, tool_name, exc_info=True)

    # 缓存供 SSE 适配器按已验证 turn session 读取。
    cache_dispatch_result(request.toolCallId, result, session_id)

    # #1407 / #2335: late callbacks must not attribute plan evidence /
    # finalize to a successor turn. Re-check verifiedTurnId vs the live
    # active turn (the tool dispatch itself may have crossed a handoff).
    # Latch only: a callback already flagged late at entry stays late.
    _callback_turn = getattr(request, "verifiedTurnId", None)
    _active_turn_for_evidence, _, _ = active_turn_correlation(session_id)
    if (
        _callback_turn is not None
        and _callback_turn != _active_turn_for_evidence
    ):
        _late_for_plan = True
    if _late_for_plan:
        logger.warning(
            "[PiBridge] skip late plan evidence (tool=%s, turn=%s, active=%s)",
            tool_name, _callback_turn, _active_turn_for_evidence,
        )
        # ADR-0208: the kernel ledger keeps the late callback attributed to
        # the ORIGINAL turn (idempotent per tool_call_id) — fire-and-forget,
        # never blocks the callback path.
        try:
            # schedule_abort retains a strong reference (and observes failures)
            # until the task completes — a bare create_task may be GC'd mid-flight.
            schedule_abort(_hk_record_late_callback(
                session_id,
                tool_name=tool_name,
                tool_call_id=str(request.toolCallId or ""),
                callback_turn=str(_callback_turn or ""),
                active_turn=str(_active_turn_for_evidence or ""),
            ))
        except (RuntimeError, TypeError):  # no loop / scheduling refused
            pass

    # 方向 09（ADR-0210）：GIS 后置披露管线收敛为 typed 模块
    # app/services/chat/pi_post_dispatch.py —— 证据→投影→终验→cartography
    # 证据→证据链的顺序即权威序，逐段 never-raise。bridge 保持 rendezvous
    # 职责：把 DisclosureOutcome 翻译成 PiToolResponse / ADR-0022 SSE 缓存。
    from app.services.chat.pi_post_dispatch import (
        DispatchDisclosure,
        apply_post_dispatch_disclosure,
    )

    _disclosure = DispatchDisclosure(
        session_id=session_id,
        tool_call_id=request.toolCallId,
        tool_name=tool_name,
        arguments=arguments,
        status=result.status,
        raw_result=result.raw_result if isinstance(result.raw_result, dict) else {},
        llm_payload=result.llm_payload,
        geojson_ref=(result.geojson_ref or ""),
        map_actions=tuple(result.map_actions or ()),
        turn_id=str(_callback_turn or ""),
        active_turn_id=str(_active_turn_for_evidence or ""),
        late_for_plan=_late_for_plan,
        duration_ms=duration_ms,
    )
    _outcome = await apply_post_dispatch_disclosure(_disclosure)
    if _outcome.plan_sse:
        cache_session_plan_sse(request.toolCallId, _outcome.plan_sse, session_id)
    if _outcome.finalization_payload is not None:
        # pending 不披露（DAG 未终态是 turn 中段常态，[GIS Plan] 行投影
        # 已表达）。repair 改写 desired state 时负载附带 mapspec + revision
        # —— 前端通用 spec 提交通道同步到 live chrome/exporter。
        cache_session_plan_sse(
            request.toolCallId,
            sse_event("map_finalization", _outcome.finalization_payload),
            session_id,
        )
    def _comp_attach(resp: Any) -> Any:
        """GOAL-20261201-01（WP06）：resultAbi.composition 加性投影（never-raise）。"""
        try:
            from app.services.chat.pi_composition import (
                attach_composition_to_response,
            )

            return attach_composition_to_response(
                resp, _comp_tracker, request.toolCallId
            )
        except Exception:  # noqa: BLE001 — 投影绝不阻断返回
            return resp

    if _outcome.stale_generation:
        # The GIS result is still returned, but a completion from an
        # older MapSpec revision cannot enter or evaluate the current
        # process-local harness.
        return _comp_attach(abi_tool_response(
            request.toolCallId, result.llm_payload,
            _slim_pi_details_payload(result), result,
            extra_warnings=["stale mapspec generation: result not applied to live map"],
        ))

    details_payload = _slim_pi_details_payload(result)

    # ADR-0103（§九）：GIS-aware 无进展诊断 —— 每次真实 dispatch 后观测
    # mapspec 指纹与 SessionPlan 进度代数；达到停滞阈值时把 reason codes
    # 以 no_progress_hints 附进 details（模型可读的诚实诊断）。
    # H03 (#1384)：hints 达 ChatEngine 同款连续阈值时 HARD STOP 本轮，
    # 而不是只把诊断塞进 details 让 tool→LLM 自旋烧满 PI_TURN_TOTAL_TIMEOUT。
    # 视觉闭环 QA Case 4 实测：一段 codemode 组合脚本里并行的 5 个只读子调用
    # （给 5 个图层做坐标系体检）被当成 5 次「地图没变」的连续调用 —— 停滞
    # 计数一步跳过阈值、紧接着连击 3 次达标，整轮在脚本中途被硬停，缓冲区
    # 一步没做。嵌套子调用不是独立的模型决策：组合脚本的进展/停滞由它的
    # 顶层调用统一记账，子调用不推进停滞计数、不参与硬停连击。
    _nested_depth = int(getattr(_comp_admission, "depth", 0) or 0)
    _hints: list[str] = []
    try:
        if not _late_for_plan and _nested_depth == 0:
            _hints = await _record_gis_progress(
                session_id, tool_name, arguments,
                outcome=("ok" if result.status == "ok" else "error"),
            )
        if _hints:
            details_payload = dict(details_payload or {})
            details_payload["no_progress_hints"] = _hints
    except Exception:  # noqa: BLE001 — 诊断绝不阻断工具返回
        logger.debug("[PiBridge] gis progress diagnose failed", exc_info=True)

    from app.services.chat.pi_no_progress import (
        pi_no_progress_should_stop,
        pi_no_progress_streak,
    )
    if not _late_for_plan and _nested_depth == 0 and pi_no_progress_should_stop(session_id, _hints):
        details_payload = dict(details_payload or {})
        details_payload["failure_class"] = "no_progress"
        details_payload.setdefault("no_progress_hints", _hints)
        _hard_stop_pi_turn_for_no_progress(session_id)
        streak = pi_no_progress_streak(session_id)
        stop_note = (
            f"连续 {streak} 次工具调用无进展，已终止本轮"
            f"（{', '.join(_hints) or 'no_progress'}）。"
        )
        payload = result.llm_payload or ""
        text = f"{payload}\n[no_progress] {stop_note}" if payload else stop_note
        return _comp_attach(abi_tool_response(
            request.toolCallId, text, details_payload, result, is_error=True,
            extra_warnings=[f"no_progress hard stop: streak={streak}"]))

    payload = result.llm_payload
    if _nested_depth > 0 and result.status == "repeated" and isinstance(payload, str):
        payload = _nested_repeat_payload(payload)

    return _comp_attach(abi_tool_response(
        request.toolCallId, payload, details_payload, result))


# 每个 session 的已执行工具集合，供重复调用拦截（service 接受外部 set）。
_session_executed_sets: dict[str, set[tuple[str, str]]] = {}

# ADR-0103：per-session GIS 无进展诊断器（有界；只存代数与签名，无内容）。
# ARCH-18: the registry lives in ``app.services.chat.no_progress`` so the Pi
# reason-code tracker and the pi_no_progress hard-stop streak share ONE state.

_SIDE_EFFECT_MUTATION = {"state_mutation", "external_side_effect", "destructive", "artifact_creation"}
_SIDE_EFFECT_READ = {"pure", "deterministic_compute", "cacheable_read"}



def _stable_state_epoch(map_epoch: str, workflow_epoch: str) -> int:
    """(map, workflow) 双维指纹 → 稳定 int 状态代（确定性；跨进程可复现）。"""
    import hashlib as _h

    return int(_h.sha256(f"{map_epoch}|{workflow_epoch}".encode("utf-8")).hexdigest()[:8], 16)


async def _record_gis_progress(
    session_id: str,
    tool_name: str,
    arguments: dict,
    *,
    outcome: str,
) -> list[str]:
    """记录一次 dispatch 的进程观测，返回达到阈值的 no-progress reason codes。

    map_epoch = mapspec 指纹（session_data_manager 定向读）；
    workflow_epoch = SessionPlan capability 进度的内容 hash。
    任一读取失败按空串处理（该维度本轮不参与停滞判定 —— 诚实缺省）。
    """
    from app.services.chat.no_progress import get_session_progress_tracker

    # ARCH-18: shared bounded LRU — same tracker the pi_no_progress hard-stop
    # circuit mutates, so reason codes and streak cannot drift apart.
    tracker = get_session_progress_tracker(session_id)

    registry = get_tool_registry()
    try:
        side_effect = registry.descriptor(tool_name).side_effect.value
    except Exception:  # noqa: BLE001
        side_effect = ""
    is_mutation = side_effect in _SIDE_EFFECT_MUTATION
    is_read_only = side_effect in _SIDE_EFFECT_READ

    map_epoch = ""
    try:
        from app.services.session_data import session_data_manager
        fp = await session_data_manager.get_map_spec_fingerprint(session_id)
        map_epoch = str(fp) if fp else ""
    except Exception:  # noqa: BLE001
        map_epoch = ""

    workflow_epoch = ""
    try:
        from app.services.session_plan import load_session_plan
        plan = await load_session_plan(session_id)
        if plan is not None:
            rows = tuple(sorted(
                (r.capability, r.status) for r in (plan.progress or ())
            ))
            import hashlib as _hashlib
            workflow_epoch = _hashlib.sha256(
                repr(rows).encode("utf-8")
            ).hexdigest()[:12] if rows else ""
    except Exception:  # noqa: BLE001
        workflow_epoch = ""

    reasons = tracker.record_call(
        tool_name, arguments, outcome,
        # review R2 MAJOR：state_epoch 用 (map_epoch, workflow_epoch) 的稳定
        # 摘要 —— 形态级 reason codes（exact_repeat_failure / repeated_read /
        # repeated_mutation_no_state_change）据此识别「真实状态已变化」，
        # 消除假阳性（tracker 的设计前提：state_epoch 由调用方传入）。
        state_epoch=_stable_state_epoch(map_epoch, workflow_epoch),
        map_epoch=map_epoch,
        workflow_epoch=workflow_epoch,
        is_read_only=is_read_only,
        is_mutation=is_mutation,
    )
    if reasons:
        logger.warning(
            "[PiBridge] no-progress detected session=%s tool=%s reasons=%s diagnose=%s",
            session_id, tool_name, reasons, tracker.diagnose(),
        )
    return reasons


def _hard_stop_pi_turn_for_no_progress(session_id: str) -> None:
    """Cancel the in-flight turn token and abort Pi (best-effort, non-blocking).

    F03：看门狗属 policy 发起中止 —— abort(source="policy") 使单结算 seam
    把该 turn 记成 ``aborted``（此前会被误结算成 completed）。
    """
    entry = get_active_turn_entry(session_id) if session_id else None
    if entry is None:
        return
    token = getattr(entry, "token", None)
    if token is not None:
        try:
            token.cancel("no_progress")
        except Exception:  # noqa: BLE001 — stop path must not raise
            logger.debug("[PiBridge] no-progress token cancel failed", exc_info=True)
    bridge = getattr(entry, "bridge", None)
    if bridge is None:
        return
    try:
        schedule_abort(bridge.abort(session_id=session_id, source="policy"))
    except Exception:  # noqa: BLE001
        logger.debug("[PiBridge] no-progress abort schedule failed", exc_info=True)


# F24/V5-B: active-turn registry keyed by SESSION (was: one module-global
# token slot). A single process can now host multiple concurrent in-flight
# turns (bridge pool, V5-B) because every lookup (dispatch_tool token binding,
# abort, correlation) resolves by session id instead of "the" global slot.
# The module-level aliases below stay as the single-active-turn view for
# back-compat readers; with pool size 1 exactly one table entry exists and
# behavior is byte-identical to the pre-V5 singleton.
@dataclass(frozen=True)
class _PiCallerIdentity:
    """Server-only turn authority; never serialized to Pi or derived from tools."""

    user_id: Optional[str] = None
    owner_token: Optional[str] = field(default=None, repr=False)
    org_id: Optional[int | str] = None
    project_id: Optional[str] = None


class _ActiveTurnEntry:
    """Per-session in-flight turn identity (V5-B).

    ``token`` is the turn's CancellationToken (checkpoint() cooperative
    cancellation for tools dispatched via the HTTP callback); ``bridge`` is
    the worker whose subprocess owns the turn (abort RPC routing).
    """

    __slots__ = ("session_id", "turn_id", "run_id", "token", "bridge", "context", "caller")

    def __init__(
        self,
        session_id: str,
        turn_id: str,
        token: Optional[CancellationToken],
        bridge: Optional["PiBridge"] = None,
        run_id: Optional[str] = None,
        context: Optional[tuple[str, str]] = None,
        caller: Optional[_PiCallerIdentity] = None,
    ) -> None:
        self.session_id = session_id
        self.turn_id = turn_id
        self.run_id = run_id
        self.token = token
        self.bridge = bridge
        self.context = context  # (session_id, turn_id) capability pair
        self.caller = caller or _PiCallerIdentity()


_active_turns: dict[str, _ActiveTurnEntry] = {}


async def register_active_pi_turn(
    session_id: str,
    turn_id: str,
    token: Optional[CancellationToken] = None,
    bridge: Optional["PiBridge"] = None,
    run_id: Optional[str] = None,
    caller: Optional[_PiCallerIdentity] = None,
) -> None:
    """Register active turn in local process memory and Redis (if available)."""
    entry = _ActiveTurnEntry(
        session_id=session_id,
        turn_id=turn_id,
        token=token,
        bridge=bridge,
        run_id=run_id,
        context=(session_id, turn_id),
        caller=caller,
    )
    # G22-P1：本地登记变更与控制面 RPC 的「校验+写出」共用同一交接门
    # （bridge._control_gate）—— 后继 turn 的登记严格晚于前一 turn 迟到
    # abort 的写出（写出在门内完成），从而 vendor 单 stdin 流上「旧控制
    # RPC 字节 < 新 turn prompt 字节」有序，取消绝不命中后继 turn 的 run。
    # 门等待有界：wedged 写持有的极端场景下登记降级为无门写入（字典写
    # 本身 GIL 原子），并告警披露。
    if bridge is not None:
        gate = getattr(bridge, "_control_gate", None)
        if gate is not None:
            try:
                await asyncio.wait_for(gate.acquire(), timeout=5.0)
            except asyncio.TimeoutError:
                gate = None
                logger.warning(
                    "[PiBridge] control gate busy at turn registration "
                    "(session=%s turn=%s); registering ungated",
                    session_id, turn_id,
                )
            try:
                _active_turns[session_id] = entry
                bridge._current_turn = entry
            finally:
                if gate is not None:
                    gate.release()
        else:
            _active_turns[session_id] = entry
            bridge._current_turn = entry
    else:
        _active_turns[session_id] = entry
    from app.services.chat.pi_turn_context import pi_turn_registry
    await pi_turn_registry.register_turn(session_id, turn_id)


async def unregister_active_pi_turn(session_id: str, turn_id: str) -> bool:
    """Unregister active turn in local memory and Redis (if owned)."""
    entry = _active_turns.get(session_id)
    if entry is not None and entry.turn_id == turn_id:
        # G22-P1：与登记同款交接门（有界；超时降级 —— pop 的身份翻转语义
        # 使迟到 abort 的写前校验必然拒绝，无门 pop 也不破坏隔离）。
        gate = getattr(entry.bridge, "_control_gate", None) if entry.bridge else None
        popped = False
        if gate is not None:
            try:
                await asyncio.wait_for(gate.acquire(), timeout=5.0)
            except asyncio.TimeoutError:
                gate = None
                logger.warning(
                    "[PiBridge] control gate busy at turn unregister "
                    "(session=%s turn=%s); unregistering ungated",
                    session_id, turn_id,
                )
            try:
                if _active_turns.get(session_id) is entry:
                    _active_turns.pop(session_id, None)
                    popped = True
                    if entry.bridge is not None and entry.bridge._current_turn is entry:
                        entry.bridge._current_turn = None
            finally:
                if gate is not None:
                    gate.release()
        if not popped and _active_turns.get(session_id) is entry:
            _active_turns.pop(session_id, None)
            if entry.bridge is not None and entry.bridge._current_turn is entry:
                entry.bridge._current_turn = None
    from app.services.chat.pi_turn_context import pi_turn_registry
    return await pi_turn_registry.unregister_turn(session_id, turn_id)


def get_active_turn_entry(session_id: str) -> Optional[_ActiveTurnEntry]:
    """V5-B: resolve the in-flight turn entry for a session (None if none)."""
    return _active_turns.get(session_id)


async def is_active_pi_turn(session_id: str, turn_id: str) -> bool:
    """Return whether ``(session, turn)`` owns the live Pi prompt (local or cross-pod Redis)."""
    entry = _active_turns.get(session_id)
    if entry is not None and entry.turn_id == turn_id:
        return True
    from app.services.chat.pi_turn_context import pi_turn_registry
    return await pi_turn_registry.is_active(session_id, turn_id)


def active_turn_correlation(
    session_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """返回在飞 turn 的 (turn_id, run_id, session_id)。

    无在飞 turn 或已被清理时返回 (None, None, None)。供 dispatch_tool（独立 HTTP
    回调 task）恢复 turn 级关联使用，并据 session_id 守卫串号回调。

    V5-B: 传 session_id 时按 active-turn 表解析该会话的在飞 turn（bridge pool
    下同进程可有多个在飞 turn）；不传时仅在单一在飞 turn 时返回该 turn 视图，多在飞 turn
    时返回 None 防止并发串号。
    """
    if session_id:
        entry = _active_turns.get(session_id)
        if entry is not None:
            return entry.turn_id, entry.run_id, entry.session_id
        return None, None, None
    if len(_active_turns) == 1:
        entry = next(iter(_active_turns.values()))
        return entry.turn_id, entry.run_id, entry.session_id
    return None, None, None


#: F03（ADR-0259-f03 D3）：turn 级 abort 来源台账（进程内有界）。
#: ``PiBridge.abort`` 在命中目标 turn 时记录 (turn_id → source)；单结算 seam
#: 在 finally 消费并清除。来源词表：``user``（用户任务/会话取消）、
#: ``system``（会话删除等系统清理）、``policy``（看门狗/预算中止）。
_TURN_ABORT_SOURCES: "OrderedDict[str, str]" = OrderedDict()
_TURN_ABORT_SOURCES_MAX = 64

#: abort source → TurnStatus（结算映射的单表；user 停止属 cancelled 语义，
#: system/policy 停止属 aborted 语义 —— models.TurnStatus 词表注释）。
_ABORT_SOURCE_STATUS = {"user": "cancelled", "system": "aborted", "policy": "aborted"}

#: PI-05（review P1-3）：settle seam 内 durable job 撤销的有界预算（与
#: abort RPC 的 5s 同款；DB 慢/挂不得拖长 turn 锁持有）。
PI_DURABLE_REVOKE_TIMEOUT_S = 5.0


def record_turn_abort_source(turn_id: str, source: str) -> None:
    """Record why a turn is being aborted (bounded; latest source wins).

    Only TERMINAL-meaningful sources are recorded (user/system/policy).
    ``cleanup`` aborts — the finally's abort-on-disconnect for an already
    failing/cancelled turn — are mechanical consequences, not an independent
    terminal cause, so they must never override the failure family.
    """
    if not turn_id or source not in _ABORT_SOURCE_STATUS:
        return
    _TURN_ABORT_SOURCES[turn_id] = str(source)[:24]
    while len(_TURN_ABORT_SOURCES) > _TURN_ABORT_SOURCES_MAX:
        _TURN_ABORT_SOURCES.popitem(last=False)


def pop_turn_abort_source(turn_id: str) -> str:
    """Consume-and-clear the abort source recorded for ``turn_id``."""
    return _TURN_ABORT_SOURCES.pop(turn_id, "")


def _hk_turn_status(
    *,
    cancelled: bool,
    timed_out: bool,
    send_failed: bool,
    process_died: bool,
    error: bool = False,
    empty_completion: bool = False,
    abort_source: str = "",
) -> str:
    """Turn settle flags → kernel TurnStatus (ADR-0180/0204, single mapping).

    ADR-0223: the vocabulary authority moved to ``harness_kernel.settle``
    (``cause_from_host_signals`` → ``status_for_cause``); this bridge helper
    composes the two kernel pure functions so the tested seam keeps its
    flag-based signature. Precedence (F03, unchanged): an explicit asyncio
    cancellation wins (client disconnect); a recorded abort source comes next
    — user → ``cancelled``, system/policy → ``aborted`` (deliberate stops are
    not failures); then the failure family (stall/total timeout / prompt send
    error / Pi process death / unclassified exception) → ``failed``;
    everything else → ``completed``.
    """
    from app.services.harness_kernel import (
        cause_from_host_signals,
        status_for_cause,
    )

    return status_for_cause(cause_from_host_signals(
        cancelled=cancelled,
        timed_out=timed_out,
        send_failed=send_failed,
        process_died=process_died,
        error=error,
        empty_completion=empty_completion,
        abort_source=abort_source,
    ))


async def _hk_record_late_callback(
    session_id: str,
    *,
    tool_name: str,
    tool_call_id: str,
    callback_turn: str,
    active_turn: str,
) -> None:
    """ADR-0208: journal a late tool callback on the kernel ledger.

    #1407 skips late plan evidence (no successor-turn attribution); this
    adds the missing observability — an idempotent ``tool_late`` event on
    the ORIGINAL turn. Never raises (the callback path must not be
    disturbed by ledger failures).
    """
    try:
        from app.services.harness_kernel import get_runtime

        await get_runtime(session_id).record_late_callback(
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            callback_turn_id=callback_turn,
            active_turn_id=active_turn,
            host="pi",
        )
    except Exception:  # noqa: BLE001 — 台账绝不阻断回调路径
        logger.debug(
            "[PiBridge] kernel late-callback journal failed session=%s tool=%s",
            session_id, tool_name, exc_info=True,
        )


def __getattr__(name: str) -> Any:
    """Dynamic resolution for legacy module globals to preserve back-compat without concurrency crosstalk."""
    if name == "_active_turn_context":
        if len(_active_turns) == 1:
            return next(iter(_active_turns.values())).context
        return None
    if name == "_active_turn_token":
        if len(_active_turns) == 1:
            return next(iter(_active_turns.values())).token
        return None
    if name == "_active_turn_turn_id":
        if len(_active_turns) == 1:
            return next(iter(_active_turns.values())).turn_id
        return None
    if name == "_active_turn_run_id":
        if len(_active_turns) == 1:
            return next(iter(_active_turns.values())).run_id
        return None
    if name == "_active_turn_session_id":
        if len(_active_turns) == 1:
            return next(iter(_active_turns.values())).session_id
        return None
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")



# ── Cartography session runtime（AH-P1-1 收敛迁移）─────────────────────
# 制图会话评估/harness 注册表/上下文持久化已整体迁至
# app/services/cartography_runtime.py（legacy 与 Pi 共享的 desired-state
# 评估器）。此处保留 re-export：dispatch 流程与存量 importer（含测试）
# 继续经本模块名访问；新代码请直接 import cartography_runtime。
from app.services.cartography_runtime import (  # noqa: F401
    evaluate_cartographic_session,
    record_cartographic_dispatch_evidence,
    get_harness,
    get_harness_telemetry_summary,
    clear_cartographic_session_state,
    restore_cartographic_session_state,
    is_cartographic_session_deleted,
    _build_session_harness,
    _get_session_harness,
    _discard_session_harness,
    _persist_cartographic_harness_context,
    _hydrate_cartographic_harness,
)

# ── PiBridge: thin orchestrator (holds PiRpcClient + delegates mapping) ──────


class _TurnLease:
    """Explicit ownership handle for the singleton bridge's turn lock (#1108).

    Lock invariants (V5 §18 precursor):
      INV-P1 every successful acquire is released exactly once (``released``).
      INV-P2 a turn can never release another turn's acquisition
             (owner-checked in ``PiBridge._release_turn_lease``).
      INV-P3 a cancelled/failed register cannot leak the lock (register runs
             inside the try whose finally releases the lease).
      INV-P4 a cancelled/failed unregister cannot leak the lock (release runs
             BEFORE the post-lock unregister await).
    """

    __slots__ = ("turn_id", "session_id", "acquired_at", "released", "writer", "unregistered")

    def __init__(self, turn_id: str, session_id: Optional[str]) -> None:
        self.turn_id = turn_id
        self.session_id = session_id
        self.acquired_at = time.monotonic()
        self.released = False
        self.writer: Optional[WriterLease] = None
        self.unregistered = False


class PiBridge:
    """Bridge to Pi agent via RPC mode.

    Thin orchestrator: holds a :class:`PiRpcClient` (the deep RPC core),
    owns the prompt/stream_prompt turn lifecycle (including the ADR-0022 cache
    clearing), and delegates event->SSE mapping to the pure
    :func:`map_event_to_sse` function.

    The ADR-0022 dispatch-result cache + the two dispatch adapters
    (``dispatch_tool`` HTTP callback + ``_handle_tool_execution_end`` SSE
    adapter) stay at module level above - they are the deliberate rendezvous
    between the two adapters and cannot move.
    """
    _current_turn: Optional[_ActiveTurnEntry] = None

    # Session id of the turn currently holding the bridge lock (set/cleared by
    # stream_prompt). Class-level default so tests that bypass __init__
    # (PiBridge.__new__) still read None. None = no turn in flight.
    _active_turn_sid: Optional[str] = None
    # #1108: current lock owner lease (class-level default for __new__ tests).
    _lock_lease: Optional["_TurnLease"] = None
    # GIS session last bound to this worker's in-memory Pi AgentSession.
    # Vendor ``prompt`` ignores sessionId; a change must ``new_session`` first.
    _bound_gis_session_id: Optional[str] = None
    # G22-P1: turn 交接门 —— 控制面 RPC（clear_queue/abort）的「身份校验 +
    # stdin 写出」原子段与本 worker turn teardown 的「快照 + 交接」互斥。
    # 同会话后继 turn 不改变 ``_active_turn_sid``（CONC-F1 既有语义），sid
    # 比对挡不住「旧 turn 的迟到取消命中新 turn」（G12 review P2-1 残留）；
    # 本门 + turn 身份（entry 对象同一性）校验补齐该窗口。class-level 默认
    # 供 ``__new__`` 测试路径读 None。
    _control_gate: Optional[asyncio.Lock] = None
    # G22-P1: 本 worker 在飞控制 RPC 的响应 future 集合（写相位已完成）。
    # teardown 在交接前有界等待其响应清空（_drain_control_rpcs：vendor 并发
    # 分发下，abort 响应落定 = vendor 侧处理完成）；done-callback
    # 自动丢弃，集合天然有界（并发 abort 数量级）。
    _inflight_control: Optional[set] = None

    def __init__(
        self,
        pi_rpc_entry: Optional[Path] = None,
        session_dir: Optional[Path] = None,
        cwd: Optional[Path] = None,
        extension_paths: Optional[list[str]] = None,
        rpc: Optional["PiRpcClient"] = None,
    ):
        # Lazy import to avoid a circular import: pi_rpc_client.py imports
        # PiRpcError from this module. The bridge creates the client internally
        # by default; tests can inject one.
        if rpc is not None:
            self._rpc = rpc
        else:
            from app.services.chat.pi_rpc_client import PiRpcClient
            self._rpc = PiRpcClient(
                pi_rpc_entry=pi_rpc_entry,
                session_dir=session_dir,
                cwd=cwd,
                extension_paths=extension_paths or [],
            )
        self._lock = asyncio.Lock()
        self._respawn_lock = asyncio.Lock()
        self._active_turn_sid: Optional[str] = None
        self._current_turn: Optional[_ActiveTurnEntry] = None
        # G22-P1：见类属性注释（turn 交接门 + 在飞控制 RPC 台账）。
        self._control_gate = asyncio.Lock()
        self._inflight_control: set = set()
        # G29（WP03）：原生 extension_ui_request 的交互 sink —— 归属取本
        # worker 的 _current_turn（已验证身份），绝不从请求文字猜测。注入
        # rpc 与 bridge 引用；服务自身无 I/O（登记 + 队列投递）。
        try:
            from app.services.chat.pi_runtime_interaction import (
                get_interaction_service,
            )

            self._rpc.set_ui_request_sink(
                get_interaction_service().make_sink(self._rpc, self)
            )
        except Exception:  # noqa: BLE001 — 测试注入的 mock rpc 可能无该入口
            logger.debug("[PiBridge] ui request sink attach skipped", exc_info=True)
        # WP2（GOAL-20261127-01）：provider 失败观测 sink —— stderr 结构化行
        # → 路由健康表（G2 缺口闭合：Pi 面的 provider 失败第一次进入与
        # ChatEngine 同一权威）。归属模型取已回读验证的会话模型状态。
        try:
            self._rpc.set_provider_observation_sink(self._on_provider_observation)
        except Exception:  # noqa: BLE001 — 测试注入的 mock rpc 可能无该入口
            logger.debug("[PiBridge] provider observation sink attach skipped", exc_info=True)
        # WP2：本 worker 最近一次回读确认的 (provider, model)（sink 归属用；
        # 空串 = 未确认，观测按 spawn 基模型归属）。有界：只存 id 字符串。
        self._last_confirmed_provider = ""
        self._last_confirmed_model = ""
        # #1108: explicit lock ownership. ``_lock_lease`` names the turn that
        # currently owns ``_lock``; release is owner-checked and idempotent so
        # one turn can never release another turn's acquisition (INV-P2) and
        # a double release is structurally impossible (INV-P1).
        self._lock_lease: Optional["_TurnLease"] = None
        self._last_respawn_attempt: float = 0.0
        self._respawn_backoff_s: float = 1.0
        self._consecutive_respawn_failures: int = 0
        # issue #2566：catalog 毒化自愈冷却截止时刻（monotonic；0 = 无冷却）。
        self._catalog_heal_cooldown_until: float = 0.0
        self._bound_gis_session_id = None
        # G37（WP05）：当前 vendor 会话上已应用并经 get_state 回读验证的
        # 模型状态 (bound_session_id, provider, model_id, spawn_epoch)。
        # new_session / respawn / 换会话后置 None —— Pi 会话模型回到
        # settings 默认，必须重应用重回读（M05/M06），绝不跨会话继承。
        self._vendor_model_state: Optional[tuple[str, str, str, int]] = None

    @property
    def rpc(self) -> "PiRpcClient":
        """G29：受控的 RPC 客户端访问（交互回答 / steer 经由，不绕过门禁）。"""
        return self._rpc

    async def _isolate_vendor_session(self, turn_sid: str) -> None:
        """Reset the vendored AgentSession when the GIS session changes.

        ``prompt`` has no session field (v1.5.0 ignores a ``sessionId`` key).
        Same-session follow-ups keep the transcript. A different session must
        not see the previous session's questions or tool results. A failed
        reset does not update the bound id and must not be followed by prompt.
        """
        if not turn_sid:
            return
        previous = self._bound_gis_session_id
        if previous == turn_sid:
            return
        if previous:
            await self._rpc.request("new_session", {})
            await self._drain_stale_events()
        self._bound_gis_session_id = turn_sid
        # G37：new_session 后 vendor 模型回到 settings 默认 —— 已应用状态
        # 作废，下一 turn 必须重应用并回读验证。
        # R1-P2-4：健康回写归属锚同步复位（回落 spawn 基模型）—— 复位前
        # 到达的 provider 观测不得错挂到上一会话确认的模型头上。
        self._last_confirmed_provider = ""
        self._last_confirmed_model = ""
        self._vendor_model_state = None

    async def _apply_session_model_for_turn(
        self,
        turn_sid: str,
        turn_id: str,
        run_id: str,
        bound_message: str,
    ):
        """G37（WP05/WP07/WP10）：turn 期模型应用 + 预算 admission。

        在 ``_isolate_vendor_session`` 之后、``prompt`` 字节发出之前调用。
        成功 → 更新 worker 级已应用跟踪并返回 ``ModelApplicationResult``；
        失败（目录撤销/能力门/预算/set_model/回读不匹配）→ 返回失败结果，
        调用方必须拒绝发出 prompt（不假成功、不静默换模型）。

        基础设施降级（DB 不可达）：无法验证 preference/admission → 以
        ``degraded_inherit`` 状态继续（worker 默认 = 管理员基础模型，绝非
        静默选用别的模型），receipt/账本无法持久（面显示 incomplete）。
        增值面失败绝不阻断既有 mock/测试路径的 turn。
        """
        from app.services.chat.model_runtime.session_model_service import (
            ModelApplicationResult,
            apply_session_model,
        )
        from sqlalchemy.exc import SQLAlchemyError

        rpc_epoch = getattr(self._rpc, "spawn_epoch", 0)
        state = self._vendor_model_state
        force = (
            state is None
            or state[0] != turn_sid
            or state[3] != rpc_epoch
        )
        try:
            from app.core.database import async_db_session

            async with async_db_session() as db:
                result = await apply_session_model(
                    self._rpc, db,
                    session_id=turn_sid, turn_id=turn_id,
                    bound_message=bound_message, force_apply=force,
                )
        except SQLAlchemyError as exc:
            # review-P2 修复：**仅** DB 基础设施故障才降级（preference/
            # admission 读不到 → worker 默认 = 管理员基础模型，绝非静默选
            # 用别的模型；receipt 无法持久 → 面 incomplete）。其余异常一律
            # 上抛走既有诚实失败路径，绝不吞成降级。
            logger.warning(
                "[PiBridge] session model application degraded (db unavailable; "
                "session=%s turn=%s): %s",
                turn_sid, turn_id, exc,
            )
            result = ModelApplicationResult(
                ok=True, status="degraded_inherit",
                reason_detail=(
                    "session preference store unavailable; running on the "
                    "worker default model (administered base model)"
                ),
                mode="inherit",
            )
            return result

        # issue #2566：worker catalog 毒化 → 一次性 respawn 自愈 + 重试应用。
        # 失败/冷却/不可愈全部落回原失败结果（诚实诊断，绝不静默错模运行）。
        if not result.ok and getattr(result, "worker_catalog_missing", False):
            # ADR-0366（组 B）：毒化信号结构化可观测 —— 进程内计数 + 持久化
            # 审计事件（never-raise；只记模型 id，零凭据/零路径）。
            _heal_model = str(getattr(result, "effective_model", "") or "")
            try:
                from app.services.chat.pi_runtime_audit import (
                    record_pi_runtime_audit_event,
                )
                from app.services.chat.pi_surface_metrics import record_catalog_heal

                record_catalog_heal("triggered", model=_heal_model,
                                    detail=f"session={turn_sid[:32]}")
                record_pi_runtime_audit_event(
                    "catalog_heal_worker_missing",
                    session_id=turn_sid, turn_id=turn_id,
                    detail={"model": _heal_model[:96]},
                )
            except Exception:  # noqa: BLE001 — 观测绝不阻断自愈
                logger.debug("[PiBridge] catalog-heal trigger observability failed",
                             exc_info=True)
            if await self._heal_catalog_poisoned_worker():
                try:
                    from app.core.database import async_db_session as _heal_db

                    async with _heal_db() as db:
                        retry = await apply_session_model(
                            self._rpc, db,
                            session_id=turn_sid, turn_id=turn_id,
                            bound_message=bound_message, force_apply=True,
                        )
                    if retry.ok:
                        logger.info(
                            "[PiBridge] catalog-poison heal succeeded; model application retried ok (session=%s)",
                            turn_sid,
                        )
                        result = retry
                        # respawn 后 spawn_epoch 已递增——跟踪态必须锚定新代，
                        # 否则下个 turn 因 epoch 漂移无谓重应用。
                        rpc_epoch = getattr(self._rpc, "spawn_epoch", 0)
                    else:
                        logger.warning(
                            "[PiBridge] catalog-poison heal did not fix application (session=%s): %s",
                            turn_sid, retry.reason_detail[:160],
                        )
                except SQLAlchemyError:
                    logger.warning("[PiBridge] heal retry degraded (db unavailable)", exc_info=True)
                except Exception:  # noqa: BLE001 — 重试异常落回原失败诊断
                    logger.exception("[PiBridge] heal retry apply failed")

        if result.ok:
            self._vendor_model_state = (
                turn_sid,
                result.effective_provider or "",
                result.effective_model or "",
                rpc_epoch,
            )
            # WP2：sink 归属锚（回读确认才更新 —— 未确认绝不冒认）。
            self._last_confirmed_provider = result.effective_provider or ""
            self._last_confirmed_model = result.effective_model or ""
        return result

    #: prompt 发送失败的既有客户端文案（INV-7 / errors.py 红线：固定短语，
    #: 原始 PiRpcError 文本只进日志）。
    _PROMPT_SEND_ERROR_TEXT = (
        "Pi agent failed to receive the prompt. The agent may "
        "have partially started; please retry."
    )

    def _prompt_send_failure(self, exc: BaseException) -> "tuple[str, str]":
        """prompt RPC 抛错后的 ``(failure_class, 客户端文案)``。

        GOAL-20261128-01 WP3：vendor 进程存活并**明确拒绝**了 prompt
        (:class:`PiVendorReportedError`)，且本代 stderr 环里有 models.json
        typed 配置诊断 → 配置无效。它是确定性失败：重发只会复现，所以不得标成
        可重试的 ``transport_error``，也不得说"可能已部分启动；请重试"。文案
        只带封闭词表 ``category``，不出任何自由文本。

        证据门只认 ``MODELS_JSON_PROMPT_BLOCKING_CATEGORIES``（四个让会话
        模型无法成立的类别）：vendor 也有**瞬态**的 prompt 拒绝（压缩进行中 /
        "Agent is already processing" / 扩展 input handler 抛错 / OAuth 网络
        不可用），环里若是 availability_refresh 或 unknown 块，配置文件可能
        合法，不得把瞬态拒绝判成"重试无用"（review R3-P3-1）。

        宿主侧传输/进程失败，或环里没有配置块 → 沿用 ``pi_send_error``
        （分类失败同样如此，绝不猜）。与 ``pi_prompt_handled`` 同款：rt_ev /
        SSE 面带细类，kernel settle 缝合面沿用 ``send_failed`` 派生的粗类。
        """
        if isinstance(exc, PiVendorReportedError):
            try:
                from app.services.chat.pi_rpc_client import (
                    MODELS_JSON_PROMPT_BLOCKING_CATEGORIES,
                )

                block = self._rpc.stderr_diagnostics.typed_projection().get("models_config")
            except Exception:  # noqa: BLE001 — 分类失败按既有 send_error 处理
                block = None
            if (
                isinstance(block, dict)
                and block.get("category") in MODELS_JSON_PROMPT_BLOCKING_CATEGORIES
            ):
                return (
                    "pi_models_config_error",
                    "The agent's model configuration is invalid (models.json "
                    f"{block['category']}), so the request could not start. "
                    "Retrying will not help; an administrator must fix the "
                    "model configuration.",
                )
        return "pi_send_error", self._PROMPT_SEND_ERROR_TEXT

    def _on_provider_observation(self, obs: dict) -> None:
        """WP2：stderr 结构化 provider 观测 → 路由健康表（G2 闭合）。

        stderr 读循环内同步执行：只做分类 + 进程内健康表写入（有界、加锁、
        快速返回），绝不 I/O、绝不抛出（读循环兜底吞异常）。归属模型 =
        最近回读确认的会话模型；未确认（空串）按 spawn 基模型；都缺 →
        跳过（宁缺毋错挂）。多次失败累积由健康表自身语义处理（连续失败
        开冷却；429 记近期限流位）—— 本层不复制计数状态。
        """
        try:
            from app.services.chat.model_runtime.health import get_llm_provider_health
            from app.services.chat.model_runtime.provider import classify_status_failure

            status = int(obs.get("status") or 0)
            if not (400 <= status <= 599):
                return
            model = self._last_confirmed_model or str(getattr(self._rpc, "spawn_model_id", "") or "")
            if not model:
                return
            provider = self._last_confirmed_provider or "webgis"
            failure = classify_status_failure(status)
            get_llm_provider_health().record_failure(provider, model, kind=failure.value)
            retry_after = obs.get("retry_after")
            logger.info(
                "[PiBridge] provider failure observed: provider=%s model=%s "
                "status=%d kind=%s retry_after=%s",
                provider, model, status, failure.value, retry_after,
            )
        except Exception:  # noqa: BLE001 — 健康回写绝不影响读循环/turn
            logger.debug("[PiBridge] provider observation handling failed", exc_info=True)

    def _observe_retry_health(self, *, model: str, failure_kind: str) -> None:
        """WP2：auto_retry 事件 → 健康表（stderr 观测缺席时的结构化兜底）。

        vendor auto-retry 的 errorMessage/finalError 有时不含 HTTP 状态
        （如传输层断流）—— 该通道保证失败不丢健康信号；分类复用
        provider.py 词表（文本启发式在此只做 429/5xx/超时的保守识别）。
        """
        try:
            from app.services.chat.model_runtime.health import get_llm_provider_health

            if not model:
                return
            provider = self._last_confirmed_provider or "webgis"
            get_llm_provider_health().record_failure(provider, model, kind=failure_kind)
        except Exception:  # noqa: BLE001 — 观测绝不影响事件泵
            logger.debug("[PiBridge] retry health observe failed", exc_info=True)

    def _observe_retry_success(self, model: str) -> None:
        """WP2：vendor 重试恢复（auto_retry_end success=true）→ 健康表成功
        回写（与 ChatEngine observe_outcome 成功语义同源：清冷却/失败计数）。"""
        try:
            from app.services.chat.model_runtime.health import get_llm_provider_health

            if not model:
                return
            provider = self._last_confirmed_provider or "webgis"
            get_llm_provider_health().record_success(provider, model)
        except Exception:  # noqa: BLE001 — 观测绝不影响事件泵
            logger.debug("[PiBridge] retry success observe failed", exc_info=True)

    @staticmethod
    def classify_retry_error_text(text: str) -> str:
        """有界文本分类（auto_retry 事件兜底通道专用）。

        词表对齐 provider.FailureKind 值；识别不出 → unknown（健康表按
        既有语义计入退避）。只看关键词，绝不记录原文。
        """
        lowered = (text or "").lower()[:400]
        if "429" in lowered or "rate limit" in lowered or "too many requests" in lowered:
            return "rate_limit"
        if "503" in lowered or "502" in lowered or "service unavailable" in lowered or "bad gateway" in lowered:
            return "provider_unavailable"
        # strict 工具上游拒绝（ADR-0325 P1-3 清偿）：vendor auto_retry 通道
        # 的 errorMessage 文本可达宿主 —— strict/json schema 字样归
        # invalid_tool_schema（健康表免冷却 + 能力不匹配标记），不再落
        # unknown 进冷却退避。词表与 provider._SCHEMA_HINTS 对齐。
        if "strict" in lowered or "json schema" in lowered or "tool schema" in lowered:
            return "invalid_tool_schema"
        if "timed out" in lowered or "timeout" in lowered or "econnreset" in lowered or "socket" in lowered:
            return "timeout"
        return "unknown"

    @staticmethod
    def _bounded_route_codes(codes, *, limit: int = 255) -> str:
        """R1-P3-8：理由码整条取舍 —— 列界内保留前缀整码，超界尾部整条丢弃。"""
        kept: list[str] = []
        total = 0
        for code in codes:
            piece = str(code)[:64]
            add = len(piece) + (1 if kept else 0)
            if total + add > limit:
                break
            kept.append(piece)
            total += add
        return "|".join(kept)

    def _persist_turn_runtime_receipt(
        self,
        result,
        *,
        collector,
        provider_retry_attempts: int = 0,
        last_provider_failure_kind: str = "",
    ) -> None:
        """G37（WP07/WP08）：回执 + usage 落盘（fire-and-forget，绝不阻塞流）。

        幂等（turn_id upsert + (turn_id, call_seq) 冲突跳过）；失败时
        collector.write_failures 置位 → 汇总 complete=False → 面 incomplete。
        WP3：attempt 链元数据（vendor auto-retry 次数 + 路由理由码 + 最后
        provider 失败分类）随行落盘 —— 不建新表，与 usage 明细共聚一行。
        """
        try:
            from app.services.chat.model_runtime.usage_ledger import (
                spawn_persist_task,
            )

            spawn_persist_task(
                collector,
                runtime_epoch=str(getattr(self._rpc, "runtime_epoch", "") or ""),
                catalog_generation=result.catalog_generation,
                config_generation=result.config_generation,
                preference_revision=result.preference_revision,
                mode=result.mode,
                requested_model=result.requested_model,
                thinking_requested=result.thinking_requested,
                effective_provider=result.effective_provider,
                effective_model=result.effective_model,
                thinking_effective=result.thinking_effective,
                status=result.status,
                failure_reason=(result.reason_detail or None) if not result.ok else None,
                finalize=True,
                provider_retry_attempts=max(0, int(provider_retry_attempts or 0)),
                # R1-P3-8：整条取舍再 join（列界内丢弃尾部整码，绝不腰斩）。
                route_reason_codes=self._bounded_route_codes(
                    getattr(result, "strategy_codes", None) or (), limit=255,
                ),
                last_provider_failure_kind=str(last_provider_failure_kind or "")[:32],
            )
        except Exception:  # noqa: BLE001 — 回执落盘是增值面
            collector.write_failures += 1
            logger.debug(
                "[PiBridge] turn runtime receipt persist failed turn=%s",
                collector.turn_id, exc_info=True,
            )

    async def _resolve_turn_images(
        self,
        turn_sid: str,
        attachments: Optional[List[Dict[str, Any]]],
        *,
        allow_regeneration: bool = True,
        turn_id: str = "",
        run_id: str = "",
        bound_message: str = "",
    ) -> Dict[str, Any]:
        """G36（ADR-0291）：turn 时刻解析附件 → 原生 images + 回执。

        调用点在 turn lease 内、prompt 发送前（两条 prompt 路径同款；
        **无附件时也调用** —— V33 预检不依赖本轮是否带图）：

        1. **V33 预检**：本 vendor 会话 transcript 里已送 pixels 的证据是否
           全部仍获准（在场 + 未撤销 + 引用活着）。失效 → 强制 vendor 换代
           （new_session + 台账换代 —— transcript 重建，旧 pixels 不再参与
           请求；GIS 状态权威在宿主，由既有 per-turn 上下文装配重建）；
           换代失败 → 阻断本次图片发送（宁可不送，不重送已撤图片）。
           ``allow_regeneration=False``（steer 侧）：在飞 turn 持 turn 锁消费
           事件流，中途换代/排空会偷走活事件 —— 只阻断图片，换代留给下一
           turn 边界（预检在彼时必然再跑）。
        1b. **#2213**：换代把 vendor 会话模型打回 spawn 默认 —— 复位
           ``_vendor_model_state``、失效 ``_vision_gate`` 运行时缓存，并在
           提供 turn 上下文（两条 prompt 路径）时立即重放
           ``_apply_session_model_for_turn``；重放失败 raise（绝不静默回退
           defaultModel 而 SSE/账本仍声称显式模型）。
        2. **能力门（WP08 / #2212）**：按**活动模型**裁决 —— turn 期已
           ``set_model`` 应用的会话模型优先于 spawn 基模型锚点；运行时
           state 按 (epoch, 模型) 缓存，同 epoch 换模型必然重读。
        3. **解析（WP06）**：会话归属/tombstone/blob sha/预算逐图裁决。

        返回 ``{"images": [...], "receipts": [...], "blocked_reason": str,
        "regenerated": bool}``。
        """
        from app.services.visual_context.profile import VisionGate
        from app.services.visual_context.resolver import (
            get_sent_image_ledger,
            resolve_attachments,
        )

        if not getattr(self, "_vision_gate", None):
            self._vision_gate = VisionGate()
        ledger = get_sent_image_ledger()
        blocked_reason = ""
        regenerated = False
        # ── V33：已送 pixels 复验（每 turn；空台账零成本早退）──
        if turn_sid:
            try:
                revoked = await ledger.find_revoked(turn_sid)
            except Exception:  # noqa: BLE001 — 台账复验失败按阻断图片处理
                logger.warning(
                    "[PiBridge] sent-image ledger check failed session=%s",
                    turn_sid[:24], exc_info=True)
                revoked = None
            if revoked is None:
                # 索引瞬态不可用 ≠ 已撤销：只阻断图片，绝不换代（review P2#10
                # —— 隐私安全但不毁灭对话记忆）。
                blocked_reason = "ledger_check_failed"
            elif revoked:
                if allow_regeneration:
                    # vendor 换代：transcript 清空 → 旧 pixels 不再参与请求。
                    try:
                        await self._rpc.request("new_session", {})
                        await self._drain_stale_events()
                        ledger.bump(turn_sid)
                    except Exception:  # noqa: BLE001 — 换代失败 → 阻断图片
                        logger.warning(
                            "[PiBridge] vendor session regen failed; blocking "
                            "images session=%s", turn_sid[:24], exc_info=True)
                        blocked_reason = "revoked_history_regeneration_failed"
                    else:
                        regenerated = True
                        logger.info(
                            "[PiBridge] vendor session regenerated for revoked "
                            "images session=%s revoked=%d",
                            turn_sid[:24], len(revoked))
                        # #2213：new_session 后 Pi 会话模型回到 spawn 默认 ——
                        # 已应用状态作废（下一 turn 预检据此强制重应用），
                        # vision 运行时缓存同样失效（旧 state 会把过期能力
                        # 放行给新默认模型）。
                        self._vendor_model_state = None
                        # R1-P2-4：健康回写归属锚同步复位（与
                        # _isolate_vendor_session 同语义）。
                        self._last_confirmed_provider = ""
                        self._last_confirmed_model = ""
                        self._vision_gate.invalidate_runtime_cache()
                else:
                    blocked_reason = "revoked_history_pending_regeneration"
        # ── #2213 重放：换代后本 turn 的 prompt 仍须落在会话目标模型上 ──
        if regenerated and turn_id:
            _reapply = await self._apply_session_model_for_turn(
                turn_sid, turn_id, run_id, bound_message)
            if not _reapply.ok:
                raise PiRpcError(
                    _reapply.reason_detail
                    or "session model re-apply after image-revocation "
                       "regeneration failed"
                )
        # ── 能力门 ──
        allowed, gate_reason = True, ""
        if attachments and not blocked_reason:
            from app.services.visual_context.profile import resolve_active_model

            rpc_epoch = getattr(self._rpc, "spawn_epoch", 0)
            # __new__ 测试路径可能没有 __init__ 的实例属性 —— 按缺席处理。
            active_model_id, spawn_anchor_applies = resolve_active_model(
                getattr(self, "_vendor_model_state", None),
                turn_sid, rpc_epoch,
                str(getattr(self._rpc, "spawn_model_id", "") or ""),
            )
            try:
                allowed, gate_reason = await self._vision_gate.check(
                    model_id=active_model_id,
                    spawn_declared_image_input=bool(
                        getattr(self._rpc, "spawn_declared_image_input", False)),
                    rpc=self._rpc,
                    spawn_epoch=rpc_epoch,
                    spawn_anchor_applies=spawn_anchor_applies,
                )
            except Exception:  # noqa: BLE001 — 门失败 = 不送图
                allowed, gate_reason = False, "runtime_state_unavailable"
        # ── 解析 ──
        outcome = await resolve_attachments(
            turn_sid, attachments,
            images_allowed=allowed and not blocked_reason,
            allowed_reason=gate_reason or blocked_reason,
        )
        if outcome.any_sent and turn_sid:
            ledger.record(turn_sid, outcome.receipts)
        return {
            "images": outcome.images,
            "receipts": [r.to_dict() for r in outcome.receipts],
            "blocked_reason": blocked_reason,
            "regenerated": regenerated,
        }

    async def _acquire_turn_lease(self, turn_id: str, session_id: Optional[str], *, owner: Optional[asyncio.Task] = None) -> "_TurnLease":
        """Acquire the turn lock and bind it to an explicit ownership lease.

        The lease is the ONLY sanctioned way to release the lock afterwards
        (see ``_release_turn_lease``); plain ``self._lock.release()`` calls are
        forbidden outside these helpers (#1108).
        """
        await self._lock.acquire()
        lease = _TurnLease(turn_id=turn_id, session_id=session_id)
        try:
            lease.writer = await acquire_writer(session_id or "", timeout_s=PI_TURN_TOTAL_TIMEOUT, owner=owner,
                                                on_lost=lambda: record_turn_abort_source(turn_id, "policy"))
        except BaseException:
            self._lock.release()
            raise
        self._lock_lease = lease
        return lease

    def _release_turn_lease(self, lease: "_TurnLease") -> None:
        """Release the turn lock iff ``lease`` is still the registered owner.

        Idempotent (double release is a no-op) and ownership-checked (a turn
        can never release a later turn's acquisition). Synchronous on purpose:
        it must run to completion inside a finally even when the surrounding
        task is being cancelled.
        """
        if lease is None or lease.released:
            return
        if self._lock_lease is not lease:
            logger.error(
                "[PiBridge] refusing cross-turn lock release: caller lease "
                "turn=%s session=%s but lock is owned by turn=%s — leak elsewhere?",
                lease.turn_id, lease.session_id,
                self._lock_lease.turn_id if self._lock_lease else None,
            )
            return
        lease.released = True
        if lease.writer is not None:
            lease.writer.release()
        self._lock_lease = None
        self._lock.release()


    async def _drain_control_rpcs(self, *, timeout_s: float = 5.0) -> None:
        """G22-P1（review 修复轮 P2）：turn 交接前有界排空在飞控制 RPC 响应。

        vendor rpc 模式对 stdin 行是**并发分发**（prompt 分支 fire-and-forget、
        abort 分支 ``await session.abort()``）——交接门只保证**字节序**；
        abort **响应**落定 = vendor 侧 abort 处理完成。teardown 在 unregister
        （后继 turn 准入的前提）前有界等待这些响应，把「后继 run 在旧 abort
        效果落地前启动」的 vendor 内竞态窗口压到响应超时残余（超时放行 +
        告警，绝不阻断交接；残余记录于 ADR D1）。
        """
        inflight = self._inflight_control
        if not inflight:
            return
        pending = [f for f in list(inflight) if not f.done()]
        if not pending:
            return
        try:
            _done, still = await asyncio.wait(pending, timeout=timeout_s)
            if still:
                for f in still:
                    # 移出追踪集：teardown 常有内外两层 finally 各调一次
                    # drain——滞留 future 若留在集合里会把有界时间翻倍。
                    # 移出后响应仍会解 future（collect 自带超时），只是后续
                    # drain 不再等待它。
                    inflight.discard(f)
                logger.warning(
                    "[PiBridge] %d control RPC response(s) still pending at "
                    "turn teardown (bounded %.1fs elapsed); handing off — "
                    "vendor-side residual race documented in ADR D1",
                    len(still), timeout_s,
                )
        except Exception as exc:  # noqa: BLE001 — 排空绝不阻断交接
            logger.debug("[PiBridge] control drain failed: %s", exc)

    async def _safe_unregister_active_pi_turn(self, session_id: str, turn_id: str, *, lease: Optional[_TurnLease] = None) -> None:
        """Best-effort active-turn unregister, hardened against cancellation.

        #1108 INV-P4: callers invoke this AFTER releasing the turn lease, and
        the underlying Redis eval only catches ``Exception`` (CancelledError
        is a BaseException and would otherwise propagate out of the turn's
        finally). Mirrors the abort-on-disconnect discipline: shield + budget
        + swallow, so a re-delivered cancellation during teardown can never
        skip subsequent cleanup.
        """
        if lease is not None and lease.unregistered:
            return
        try:
            completed = await asyncio.wait_for(
                asyncio.shield(unregister_active_pi_turn(session_id, turn_id)),
                timeout=5.0,
            )
            if lease is not None and completed is not False:
                lease.unregistered = True
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        except Exception as e:  # noqa: BLE001
            logger.warning("[PiBridge] turn unregister failed (turn=%s): %s", turn_id, e)

    async def _safe_kernel_end_turn(self, session_id: str, turn_id: str, status: str) -> None:
        """ADR-0180: kernel turn settle, hardened like the unregister above.

        Shield + budget + swallow (review R5): the finally must never be
        interrupted mid-cleanup by a re-delivered cancellation, and the
        settle must land BEFORE the turn lease is released (review S1) so a
        successor turn's ``begin_turn`` never sees this turn as still
        ``running`` and mis-flags it ``interrupted``.
        """
        try:
            from app.services.harness_kernel import get_runtime

            await asyncio.wait_for(
                asyncio.shield(
                    get_runtime(session_id).end_turn(turn_id, host="pi", status=status)
                ),
                timeout=5.0,
            )
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[PiBridge] kernel end_turn failed (turn=%s session=%s): %s",
                turn_id, session_id, e,
            )

    async def _settle_turn_outcome(
        self,
        *,
        session_id: str,
        turn_id: str,
        tracker_task_id: Optional[str],
        cancelled: bool,
        timed_out: bool,
        send_failed: bool,
        process_died: bool,
        error: bool = False,
        empty_completion: bool = False,
        error_detail: str = "",
        timeout_reason: str = "",
        projections_settled: bool,
        phase: Optional[TurnPhaseTracker] = None,
    ) -> str:
        """Turn settle host adapter (F03 seam → ADR-0223 thin adapter).

        The bridge keeps only host facts: abort-source consumption, the Pi
        failure taxonomy, and the tracker/diagnostic projection. The generic
        GIS settle orchestration (cause normalization → refusal downgrade →
        disclosure effect pipeline → kernel end_turn → parity) lives in
        ``harness_kernel.settle`` behind ONE production entry shared with the
        legacy host. Idempotency is the coordinator's (same-turn receipt
        replay; the in-try projection pre-run is passed through as
        ``projections_pre_settled``). Returns the kernel TurnStatus recorded.

        PI-01（ADR-0286 D1）：``phase`` 相位机在 bridge 边界直接拦截第二次
        结算（exactly-once 门闩；coordinator 幂等仍是兜底权威），并把
        CANCELLING→SETTLING→终相位 的观测轨迹记入 TurnEvidence summary。
        """
        from app.services.harness_kernel import settle as hk_settle

        if phase is not None and not phase.begin_settlement():
            # 第二次结算：直接返回首次记录的 kernel status（no-op）。
            # review P2-1：首次结算仍在途（尚未 record_terminal_status）时
            # last_settlement_status 为空 —— 防御性回落 failed（空串会被
            # 下游 else 分支误判成 SUCCEEDED），绝不冒充成功。
            _recorded = phase.last_settlement_status or "failed"
            logger.warning(
                "[PiBridge] duplicate settle blocked by phase latch turn=%s "
                "(recorded status=%r)", turn_id, _recorded,
            )
            return _recorded

        abort_source = pop_turn_abort_source(turn_id)
        pop_turn_budget_clock(turn_id)
        if phase is not None and (cancelled or abort_source):
            phase.transition(
                TurnPhase.CANCELLING,
                reason=f"cancel|abort:{abort_source or 'client'}",
            )
        if phase is not None:
            phase.transition(TurnPhase.SETTLING, reason="seam")
        cause = hk_settle.cause_from_host_signals(
            cancelled=cancelled,
            timed_out=timed_out,
            send_failed=send_failed,
            process_died=process_died,
            error=error,
            empty_completion=empty_completion,
            abort_source=abort_source,
        )
        status = hk_settle.status_for_cause(cause)
        failure_class = ""
        if timed_out:
            failure_class = "pi_turn_budget" if timeout_reason == "total" else "pi_stall"
        elif process_died:
            failure_class = "pi_process_died"
        elif send_failed:
            failure_class = "pi_send_error"
        elif empty_completion:
            failure_class = "empty_result"
        elif error:
            failure_class = "pi_unclassified_error"
        elif abort_source in ("system", "policy"):
            failure_class = f"pi_abort_{abort_source}"
        refusal: Optional[dict] = None
        if session_id:
            try:
                outcome = await hk_settle.settle_turn(hk_settle.HarnessSettleInput(
                    session_id=session_id,
                    turn_id=turn_id,
                    host="pi",
                    cause=cause,
                    failure_class=failure_class,
                    failure_detail=error_detail[:200],
                    projections_pre_settled=projections_settled,
                ))
                status = outcome.kernel_status or status
                refusal = outcome.refusal
            except Exception:  # noqa: BLE001 — coordinator never raises by
                # contract; if it ever does, authority still must land.
                logger.exception(
                    "[PiBridge] settle coordinator failed session=%s turn=%s "
                    "— falling back to direct kernel end_turn",
                    session_id, turn_id,
                )
                await self._safe_kernel_end_turn(session_id, turn_id, status)
        # GOAL-20261129-01 WP2：settled turn 的续作检查点投影刷新（增值、
        # never-raise——检查点失败绝不影响结算语义；幂等重复结算路径由
        # 相位门闩在上游拦截，此处只在真实结算 seam 到达一次）。
        if session_id:
            try:
                from app.services.chat.continuation_checkpoint import (
                    refresh_after_settle,
                )

                await refresh_after_settle(session_id, turn_id)
            except Exception:  # noqa: BLE001 — 增值投影，绝不阻断结算
                logger.debug(
                    "[PiBridge] continuation checkpoint refresh failed "
                    "session=%s turn=%s", session_id, turn_id, exc_info=True,
                )
        # WP2/WP3（GOAL-20261127-01）：turn 结局 → 路由健康表的**成功**回写
        # （completed = provider 真实完成了本 turn → 清冷却/失败计数，与
        # ChatEngine observe_outcome 成功语义同源）。失败方向不在此记录 ——
        # provider 失败已由 stderr 结构化观测 / auto_retry 兜底通道精确回写，
        # turn 级失败（超时/停顿/取消）混入会把非 provider 故障错挂到模型。
        if status == "completed":
            self._observe_retry_success(
                self._last_confirmed_model
                or str(getattr(self._rpc, "spawn_model_id", "") or "")
            )
        if tracker_task_id:
            try:
                from app.services.chat.engine_instance import try_get_chat_engine

                engine = try_get_chat_engine()
                if engine is None:
                    raise RuntimeError("ChatEngine not initialized")
                if status == "cancelled":
                    engine.tracker.cancel(tracker_task_id)
                elif status in ("failed", "aborted", "interrupted"):
                    engine.tracker.fail_task(
                        tracker_task_id,
                        (
                            "turn aborted (system/policy stop)"
                            if status == "aborted"
                            else (error_detail[:200] or "turn failed or timed out")
                        ),
                    )
                elif status in ("completed", "refused"):
                    engine.tracker.complete_task(tracker_task_id)
                else:
                    # PI-01（ADR-0286）：未知 kernel status fail-closed —— 此前
                    # else 分支把未知词表误结算成 completed（开放结构）。
                    engine.tracker.fail_task(
                        tracker_task_id,
                        f"unknown kernel turn status: {status!r}",
                    )
            except Exception:
                logger.debug(
                    "[agent_pi_bridge] tracker task settle failed session=%s",
                    session_id, exc_info=True,
                )
        if refusal:
            logger.info(
                "[PiBridge] turn settled as refused session=%s turn=%s "
                "reason=%s question=%s",
                session_id, turn_id,
                refusal.get("reason_code", ""), refusal.get("question", "")[:80],
            )
        # PI-05（ADR-0286 D5）：非 clean 终态 → 撤销该 turn 名下排队中的
        # durable job（晚到后台计算不得对着已取消的 turn 继续跑/提交）。
        # never-raise：撤销失败绝不影响 settle 终态；clean/refused 不撤销
        # （后台产物按 SSE background_job_ids 披露继续）。
        if session_id and status in ("cancelled", "aborted", "failed", "interrupted"):
            # review P1-3：撤销有界预算（与 abort RPC 的 5s 同款）—— DB 慢/挂
            # 时不得拖长 turn 锁持有与 SSE 生成器收口；超时放弃本轮撤销（剩余
            # 非终态 job 由 lifecycle 终态不可迁移规则兜底，晚到结果不得提交）。
            try:
                from app.services.chat.pi_durable_cancel import (
                    revoke_turn_durable_jobs,
                )

                await asyncio.wait_for(
                    revoke_turn_durable_jobs(
                        session_id, turn_id,
                        reason=f"turn_settled_{status}",
                    ),
                    timeout=PI_DURABLE_REVOKE_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    "[PiBridge] durable job revoke timed out (5s) session=%s "
                    "turn=%s — releasing turn; late jobs stay gated by "
                    "lifecycle terminal-state rules",
                    session_id, turn_id,
                )
            except Exception:  # noqa: BLE001 — 防御层（模块内已 never-raise）
                logger.debug(
                    "[PiBridge] durable job revoke skipped session=%s turn=%s",
                    session_id, turn_id, exc_info=True,
                )
        if phase is not None:
            phase.record_terminal_status(status)
        return status

    @property
    def _process_died(self) -> bool:
        """Delegate to the RPC client (back-compat for _use_pi_bridge)."""
        return self._rpc.process_died

    def is_alive(self) -> bool:
        """Return True if the underlying RPC client process is alive and healthy."""
        is_alive_fn = getattr(self._rpc, "is_alive", None)
        if is_alive_fn and callable(is_alive_fn):
            return is_alive_fn()
        return not self._rpc.process_died

    async def _heal_catalog_poisoned_worker(self) -> bool:
        """issue #2566（12-29 基建事故）：worker catalog 毒化的一次性自愈。

        触发面 = apply_session_model 结构化信号 ``worker_catalog_missing``
        （目录在册模型被 vendor 以 Model-not-found 拒绝——fresh spawn 写盘
        必含全部目录项，缺失 = 该 worker 携带陈旧/损坏 catalog，且在其
        生命周期内绝无自愈可能）。respawn 重写 models.json 后重试应用。

        与 ``_recycle_worker`` 的分工：回收骨架在 turn 边界运作（无在飞
        turn 前提）；毒化信号只在 turn 中段（模型应用点）可得，此刻本桥
        已持 turn 锁——回收锁内自 defer 永远不可达，故直停直起（持锁者
        即本 turn，无第三方受害面；vendor 会话转录损失与既有 respawn/
        代漂移回收同语义，context assembly 按 turn 重建可承受）。

        冷却纪律：无论成败一次尝试即进 120s 冷却——配置本体损坏时
        （respawn 也写不出正确 catalog）杜绝逐 turn respawn 锤击；冷却
        期满后恢复尝试（管理员修复配置即可自愈）。
        """
        now = time.monotonic()
        if now < self._catalog_heal_cooldown_until:
            logger.warning(
                "[PiBridge] catalog-poison heal on cooldown (%.1fs); refusing to hammer respawn",
                self._catalog_heal_cooldown_until - now,
            )
            # ADR-0366（组 B）：cooldown 跳过分支结构化可观测。
            try:
                from app.services.chat.pi_runtime_audit import (
                    record_pi_runtime_audit_event,
                )
                from app.services.chat.pi_surface_metrics import record_catalog_heal

                record_catalog_heal("cooldown_skipped",
                                    detail=f"cooldown_remaining_s={self._catalog_heal_cooldown_until - now:.1f}")
                record_pi_runtime_audit_event(
                    "catalog_heal_cooldown_skip",
                    detail={"cooldown_remaining_s": round(
                        self._catalog_heal_cooldown_until - now, 1)},
                )
            except Exception:  # noqa: BLE001 — 观测绝不阻断
                logger.debug("[PiBridge] catalog-heal cooldown observability failed",
                             exc_info=True)
            return False
        self._catalog_heal_cooldown_until = now + 120.0
        async with self._respawn_lock:
            try:
                logger.info("[PiBridge] healing catalog-poisoned worker via respawn")
                await self.stop()
                await self.start()
            except Exception:  # noqa: BLE001 — 失败落回诚实诊断（原失败结果）
                logger.exception("[PiBridge] catalog-poison heal respawn failed")
                self._record_catalog_heal_outcome("failed", "respawn exception")
                return False
        # spawn_epoch 随 start 递增 → 模型应用态天然作废；显式置空防读旧值。
        self._vendor_model_state = None
        alive = bool(self.is_alive())
        self._record_catalog_heal_outcome(
            "respawned" if alive else "failed",
            "" if alive else "worker not alive after respawn",
        )
        return alive

    def _record_catalog_heal_outcome(self, outcome: str, detail: str) -> None:
        """respawn 结果分支的结构化观测（never-raise；ADR-0366 组 B）。"""
        try:
            from app.services.chat.pi_runtime_audit import (
                record_pi_runtime_audit_event,
            )
            from app.services.chat.pi_surface_metrics import record_catalog_heal

            record_catalog_heal(outcome, detail=detail[:160])
            record_pi_runtime_audit_event(
                "catalog_heal_respawn" if outcome == "respawned"
                else "catalog_heal_failed",
                detail={"outcome": outcome, "detail": detail[:96]},
            )
        except Exception:  # noqa: BLE001 — 观测绝不阻断
            logger.debug("[PiBridge] catalog-heal outcome observability failed",
                         exc_info=True)

    async def respawn_if_dead(self) -> bool:
        """Attempt lazy respawn of the Pi subprocess with exponential backoff.

        Returns True if the bridge is currently alive or was successfully respawned;
        False if respawn is on cooldown or failed.
        """
        if self.is_alive():
            return True

        async with self._respawn_lock:
            # Double check under lock in case another coroutine just finished respawning
            if self.is_alive():
                return True

            now = time.monotonic()
            if now - self._last_respawn_attempt < self._respawn_backoff_s:
                logger.warning(
                    "[PiBridge] Lazy respawn on cooldown (%.1fs remaining of %.1fs backoff); degrading to ChatEngine",
                    self._respawn_backoff_s - (now - self._last_respawn_attempt),
                    self._respawn_backoff_s,
                )
                return False

            # V5-B-3: a turn still in flight on this dead worker parks its
            # death watcher on ``process_died_event``; ``start()`` CLEARS that
            # event, which would strand the dying turn on the full stall
            # budget instead of failing promptly. Let the turn unwind first —
            # the next availability check performs the respawn.
            if self._active_turn_sid is not None or self._lock.locked():
                logger.warning(
                    "[PiBridge] Deferring respawn: a turn is still unwinding on "
                    "the dead worker (session=%s); it must observe the death "
                    "signal before the event is cleared",
                    self._active_turn_sid,
                )
                return False

            self._last_respawn_attempt = now
            try:
                logger.info("[PiBridge] Attempting lazy respawn of Pi subprocess...")
                await self.start()
                if self.is_alive():
                    logger.info("[PiBridge] Pi subprocess successfully respawned and healthy")
                    self._respawn_backoff_s = 1.0
                    self._consecutive_respawn_failures = 0
                    return True
                else:
                    raise PiRpcError("Pi subprocess was not alive after start()")
            except Exception as e:
                self._consecutive_respawn_failures += 1
                # Exponential backoff: 1s, 2s, 4s, 8s, 16s, max 30s
                self._respawn_backoff_s = min(30.0, 1.0 * (2 ** (self._consecutive_respawn_failures - 1)))
                logger.error(
                    "[PiBridge] Lazy respawn failed (attempt %d, next backoff %.1fs): %s",
                    self._consecutive_respawn_failures,
                    self._respawn_backoff_s,
                    e,
                )
                return False

    # ── Public API ──────────────────────────────────────────────

    def surface_generation_stale(self) -> bool:
        """PI-03（ADR-0286 D4）：registry 代漂移检测。

        spawn dump 的 ``registry_generation``（rpc 客户端在 start() 记录）
        与当前 runtime manifest 指纹不一致 → 已运行子进程的工具面落后于
        registry（动态注册的新工具对模型不可见）。fail-open：无世代事实
        （v2 dump / 探测失败 / kill switch 关闭）一律 False。
        """
        import os

        if os.getenv("PI_SURFACE_HOT_RECYCLE", "1").strip().lower() in ("0", "false", "off", "no"):
            return False
        spawned = getattr(self._rpc, "spawn_surface_generation", None)
        if not spawned:
            return False
        try:
            from app.services.chat.pi_tool_spec import current_registry_generation

            current = current_registry_generation()
        except Exception:  # noqa: BLE001 — 观测面绝不阻断
            return False
        return bool(current) and current != spawned

    async def _recycle_worker(self, *, stale, reason: str) -> bool:
        """turn 边界回收 worker 的共享骨架（PI-03 ADR-0286 D4；ADR-0288
        W08 起供 surface / config 两种代漂移共用）。

        无在飞 turn 时 stop+start（下一次 spawn 重建 dump/models.json，新
        世代对下一 turn 生效）；有在飞 turn 时延迟（本 turn 用旧代跑完，
        绝不杀活 turn）。返回 True 表示执行了回收。
        """
        async with self._respawn_lock:
            if not stale():  # 双检：并发下他人已回收
                return False
            if self._active_turn_sid is not None or self._lock.locked():
                logger.info(
                    "[PiBridge] Deferring %s recycle: a turn is still "
                    "running on the stale-generation worker (session=%s)",
                    reason, self._active_turn_sid,
                )
                return False
            # review P1-2：活 turn 检查与 stop() 之间存在 check-then-act 竞窗
            # —— 并发准入的请求 B 可能恰在此间获得 turn 锁开始 turn，被 stop
            # 误杀成 process_died。回收必须持 turn 锁做（与 turn 准入互斥）；
            # 有界等待：锁被持 = 有在飞 turn = 延迟回收（不阻塞准入路径）。
            try:
                # 普通锁协议（非 turn lease）：回收不注册 writer/台账，只与
                # turn 准入互斥；owner 语义由「谁持锁谁释放」的临界区保证。
                await asyncio.wait_for(self._lock.acquire(), timeout=1.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                logger.info(
                    "[PiBridge] Deferring %s recycle: turn lock busy "
                    "(a turn is starting or running)",
                    reason,
                )
                return False
            try:
                if self._active_turn_sid is not None:
                    return False  # 双检：临界区内再确认（锁内新 turn 不会出现）
                logger.info(
                    "[PiBridge] Recycling Pi worker for %s drift", reason,
                )
                try:
                    await self.stop()
                    await self.start()
                except Exception:  # noqa: BLE001 — 回收失败留给既有 lazy respawn 兜底
                    logger.exception("[PiBridge] %s recycle failed; lazy respawn will retry", reason)
                    return False
            finally:
                self._lock.release()
            try:
                from app.services.chat.pi_surface_metrics import record_surface_recycle

                record_surface_recycle(reason)
            except Exception:  # noqa: BLE001
                logger.debug("[PiBridge] recycle metric record failed", exc_info=True)
            return True

    async def recycle_if_surface_stale(self) -> bool:
        """PI-03（ADR-0286 D4）：registry 代漂移 → turn 边界回收 worker。"""
        if not self.surface_generation_stale():
            return False
        return await self._recycle_worker(
            stale=self.surface_generation_stale,
            reason="registry_generation_drift",
        )

    def config_generation_stale(self) -> bool:
        """ADR-0288（W08，#2061）：LLM 配置代漂移检测。

        本次 spawn 锚定的 ``spawn_config_generation`` 与当前解析点
        （``model_config.config_generation``，Settings ⊕ 运行时覆盖）不一致
        → 已运行 worker 用的还是旧模型/端点/密钥。fail-open：任一侧无代际
        事实（解析失败 / 旧 worker）→ False（不回收）。
        """
        spawned = getattr(self._rpc, "spawn_config_generation", None)
        if not spawned:
            return False
        try:
            from app.services.chat.model_config import config_generation

            current = config_generation()
        except Exception:  # noqa: BLE001 — 观测面绝不阻断
            return False
        return bool(current) and current != spawned

    async def recycle_if_config_stale(self) -> bool:
        """ADR-0288（W08，#2061）：配置代漂移 → turn 边界换代 worker。

        新 turn 用确认过的新配置；当前在飞 turn 不切半套（延迟回收）。
        返回 True 表示执行了换代。
        """
        if not self.config_generation_stale():
            return False
        return await self._recycle_worker(
            stale=self.config_generation_stale,
            reason="config_generation_drift",
        )

    async def start(self) -> None:
        """Start the Pi subprocess (delegates to the RPC client)."""
        await self._rpc.start()

    async def stop(self) -> None:
        """Stop the Pi subprocess (delegates to the RPC client)."""
        await self._rpc.stop()

    async def abort(self, session_id: Optional[str] = None, *, source: str = "user") -> dict:
        """Abort the currently-running Pi prompt (fire-and-forget from callers).

        ``source`` (F03/ADR-0259-f03 D3): who ordered the stop — ``user``
        (task/session cancel), ``system`` (session deletion cleanup) or
        ``policy`` (watchdog/budget). Recorded per turn and consumed by the
        settle seam so the kernel records ``cancelled`` (user) vs ``aborted``
        (system/policy) instead of a false ``completed`` when the vendor
        honors the abort with a clean ``agent_settled``.

        BUG-18 fix re-added: ADR-0031 F3 extraction removed the abort wrapper,
        leaving chat.py:320's `await pi_bridge.abort()` to AttributeError into
        a swallowed `except Exception` — the in-flight prompt kept consuming
        tokens and writing files after session deletion.

        Session scoping (F5): the abort RPC and ``fail_all_pending`` are
        GLOBAL — they hit whatever turn currently owns the singleton
        subprocess. When a turn for a DIFFERENT session is in flight, an
        abort meant for an already-dead session would kill the wrong
        session's turn; skip the RPC + fail_all_pending and log a warning
        instead. When ``session_id`` matches the active turn, is None
        (legacy single-slot semantics — all production callers now pass a
        session id; a bare None under a pool would ignite whichever worker's
        turn registered LAST), or no turn is active, behave as before.

        The RPC client's `request("abort")` matches vendor/pi's rpc-mode.js
        `case "abort"` handler. Failures (no process, RPC error) propagate;
        callers wrap in try/except because abort must never block the cleanup
        path that follows.

        Deliberately does NOT acquire ``self._lock``: ``prompt``/``stream_prompt``
        hold the lock across the whole turn (send + drain) to serialize turns
        on the singleton bridge, and an abort that blocked on the lock would
        deadlock against the in-flight turn it is trying to cancel. The
        ``request("abort")`` RPC + ``fail_all_pending`` below provide
        cancellation without the lock.

        Knock-on note (fail_all_pending scoping): ``fail_all_pending`` fails
        EVERY pending future, which looks over-broad — but on this singleton
        client requests are serialized by the turn lock, so the only futures
        that can be pending at abort time belong to the in-flight turn (the
        abort RPC's own future has already resolved, and the F5 guard above
        skips this call entirely when the in-flight turn is another
        session's). The failed futures are therefore already exactly the
        abort-relevant ones; a per-command pending registry would add
        bookkeeping for no additional safety.
        """
        # V5-B: with a bridge pool, the targeted session's turn may live on a
        # DIFFERENT worker than ``self`` — route the abort there.
        _entry = get_active_turn_entry(session_id) if session_id else None
        if _entry is not None and _entry.bridge is not None and _entry.bridge is not self:
            return await _entry.bridge.abort(session_id, source=source)
        active = self._active_turn_sid
        if session_id is not None and active is not None and session_id != active:
            logger.warning(
                "[PiBridge] abort(session_id=%s) skipped: turn for session %s "
                "is in flight on the bridge; a global abort would "
                "kill the wrong session's turn",
                session_id, active,
            )
            # #2428：显式 skipped 标记（未发送取消 RPC；接缝据此如实报告）。
            return {"skipped": True, "reason_code": "abort_skip_wrong_session"}
        # CONC-F1: snapshot the turn identity + pending futures BEFORE the
        # (potentially slow) abort RPC. The same-session successor case —
        # page close → immediate resend is the most common disconnect pattern —
        # leaves _active_turn_sid UNCHANGED while the token and pending
        # futures belong to the NEW turn; sid equality alone would kill it.
        # V5-B: resolve token from session table or instance turn state.
        if _entry is not None:
            target_entry = _entry
            abort_token = _entry.token
        elif self._current_turn is not None and (
            session_id is None or self._current_turn.session_id == session_id
        ):
            target_entry = self._current_turn
            abort_token = self._current_turn.token
        else:
            target_entry = None
            abort_token = None
        abort_pending_ids = self._rpc.pending_request_ids()

        # G22-P1（清偿 G12 review P2-1 残留）：turn 身份交接门。
        # clear_queue/abort 是 worker 级全局操作（vendor 无 turn-scoped 命
        # 令），而同会话后继 turn 不改 ``_active_turn_sid`` —— 仅比对 sid 的
        # 前置守卫挡不住「旧 turn 的迟到取消命中同会话下一 turn」。本门把
        # 「目标身份校验 + stdin 写出」做成原子段：
        #   * 门内以**目标 entry 对象同一性**复核（session 表或 _current_turn
        #     仍解析到同一 entry；None→None = 无在飞 turn 的 legacy 清场），
        #     翻转（后继 turn 已交接）→ 整体跳过 RPC 写，绝不清错队列/误杀。
        #   * 写出（issue）完成才释放门；teardown 的交接快照
        #     同样取门；teardown 另以 _drain_control_rpcs 有界等待响应，
        #     因此 turn N 的控制 RPC 字节
        #     严格先于 turn N+1 的 prompt 字节到达 vendor（单 stdin 有序）。
        # ADR-0288（W07 / vendor C14）：用户级完全停止 = 先清 steer/follow-up
        # 队列再 abort（上游 Esc 语义）；clear_queue 失败绝不阻断 abort。
        def _resolve_current_entry() -> Optional["_ActiveTurnEntry"]:
            if session_id is not None:
                return get_active_turn_entry(session_id)
            return self._current_turn

        clear_issued = None
        abort_issued = None
        inflight = self._inflight_control
        if inflight is None:  # __new__ 测试路径防御
            inflight = set()
            self._inflight_control = inflight
        if self._control_gate is None:
            self._control_gate = asyncio.Lock()
        # G22 修复轮（review P3）：门获取有界 —— wedged 控制写持门时，
        # 后续 abort **整体跳过**（fail-safe：发不出就绝不发，宁可不取消
        # 也不冒险命中后继 turn），而不是无限挂起。
        try:
            await asyncio.wait_for(self._control_gate.acquire(), timeout=5.0)
        except asyncio.TimeoutError:
            logger.warning(
                "[PiBridge] abort(session_id=%s) skipped: control gate busy "
                ">5s (wedged control write?); fail-safe skip — never risk "
                "hitting a successor turn",
                session_id,
            )
            return {"skipped": True, "reason_code": "abort_skip_gate_timeout"}
        try:
            if _resolve_current_entry() is not target_entry:
                logger.info(
                    "[PiBridge] abort(session_id=%s) skipped: target turn was "
                    "handed off before the control RPCs were written; not "
                    "clearing/aborting a successor turn's run or queue",
                    session_id,
                )
                return {"skipped": True, "reason_code": "abort_skip_turn_handed_over"}
            try:
                clear_issued = await self._rpc.issue("clear_queue", {})
                inflight.add(clear_issued.future)
                clear_issued.future.add_done_callback(inflight.discard)
            except Exception as exc:  # noqa: BLE001 — 清队尽力而为
                logger.debug(
                    "[PiBridge] clear_queue issue failed (session=%s): %s",
                    session_id, exc,
                )
            abort_issued = await self._rpc.issue("abort")
            inflight.add(abort_issued.future)
            abort_issued.future.add_done_callback(inflight.discard)
        finally:
            self._control_gate.release()
        # 写相位已全部完成（门已释放）；以下只收响应 —— 慢响应不得拖住
        # teardown 的交接门（teardown 有界等待这些 future，见
        # 见 _drain_control_rpcs 与 _control_gate 注释）。
        if clear_issued is not None:
            try:
                await self._rpc.collect(clear_issued)
            except Exception as exc:  # noqa: BLE001 — 清队尽力而为
                logger.debug(
                    "[PiBridge] clear_queue response failed (session=%s): %s",
                    session_id, exc,
                )
        result = await self._rpc.collect(abort_issued)
        # P1 (TOCTOU) / R2-5 / G22-P1：写后身份对账。若目标 turn 在响应等待
        # 期间被交接（后继 turn 已注册），RPC 字节已飞出（无法撤回）且严格
        # 先于后继 turn 的 prompt 字节（门序保证）；此处只做**快照作用域**
        # 的本地效果 —— 点燃快照 token（F24；旧 turn 的 token，取消无害且
        # 正确）、记录 abort 来源（F03；按目标 turn id）、失败快照 pending
        # ids（CONC-F1；后继 turn 的新请求不在快照内）—— 均不可能伤及
        # 后继 turn，因此翻转时不再整体早退（旧实现的早退会丢失 F03 诚实
        # 终态记录），仅告警披露。
        if _resolve_current_entry() is not target_entry:
            _current_entry = _resolve_current_entry()
            logger.warning(
                "[PiBridge] abort(session_id=%s): TOCTOU — target turn %s "
                "(session=%s) was handed off while the abort RPC response was "
                "pending; the session table now resolves to turn=%s "
                "(session=%s); applying snapshot-scoped effects only "
                "(token/source/pending-ids)",
                session_id,
                getattr(target_entry, "turn_id", None) or "None",
                getattr(target_entry, "session_id", None) or "None",
                getattr(_current_entry, "turn_id", None) or "None",
                getattr(_current_entry, "session_id", None) or "None",
            )
        if abort_token is not None:
            abort_token.cancel("abort requested")
        # F03: remember WHO ordered this stop so the settle seam records the
        # honest terminal (user → cancelled / system|policy → aborted) even
        # though the vendor will answer the abort with a clean agent_settled.
        # G22-P1：无目标 turn（legacy 清场路径）时不记录 —— 空 turn id 无
        # 结算窗口可归属，只会污染来源台账。
        if target_entry is not None:
            record_turn_abort_source(target_entry.turn_id, source)
        # Cancel pending futures from the SNAPSHOT only (CONC-F1): failing
        # everything would kill a successor turn's freshly registered prompt.
        self._rpc.fail_pending_ids(abort_pending_ids, "abort requested")
        return result or {}

    async def _drain_stale_events(self) -> int:
        """Drop any events left in the shared queue from a prior turn.

        Called at the start of each turn (under ``self._lock``) so that a
        previous turn's residual events — left behind after a consumer timeout
        or client disconnect — cannot be dequeued and attributed to this turn.
        Returns the number of events dropped. Bounded by the queue maxsize so
        a runaway producer can't make this loop unbounded.
        """
        dropped = 0
        last_type = ""
        events = self._rpc.events
        for _ in range(events.maxsize or 1024):
            try:
                event = events.get_nowait()
            except asyncio.QueueEmpty:
                break
            dropped += 1
            last_type = event.get("type", "") if isinstance(event, dict) else ""
        if dropped:
            logger.warning(
                "[PiBridge] drained %d stale event(s) from prior turn before "
                "starting this one (last type=%s); they would otherwise have "
                "been attributed to the new session",
                dropped, last_type,
            )
        return dropped

    async def _drain_remaining_turn_events(self) -> None:
        """Best-effort drain of this turn's leftover events after timeout/disconnect.

        Without this, a timed-out or cancelled stream leaves the turn's
        remaining events (up to ``agent_settled``, the sole turn terminator per
        #855 — ``agent_end`` alone may be followed by an auto-retry or
        continuation run) in the shared queue, where the next turn's drain loop
        would pick them up. Bounded and non-blocking so a stuck producer cannot
        block cleanup.
        """
        events = self._rpc.events
        for _ in range(events.maxsize or 1024):
            try:
                event = events.get_nowait()
            except asyncio.QueueEmpty:
                break
            if isinstance(event, dict) and event.get("type") == "agent_settled":
                break

    async def _abort_on_disconnect(self, turn_sid: str) -> None:
        """Send the abort RPC after a client disconnect (transport goal B-P0-1).

        Without this, a client disconnect (page close / new send / session
        switch) leaves the Pi subprocess generating tokens and — critically —
        executing GIS tools via the ``/pi-tools/execute`` HTTP callback (DB/ref
        writes, possibly destructive ops) against a session the user has
        already left. ``abort()`` is lock-free by design (see its docstring) so
        it is safe to call from the turn's finally while the lock is still
        held. Best-effort: the vendor must honour the abort; a failure here
        must never raise into the generator-cleanup path.
        """
        try:
            # Scope the abort to THIS turn's session: the F5 guard inside
            # abort() then skips the global RPC/fail_all_pending when another
            # session's turn is already active (the shielded caller may resume
            # long after this turn ended and the lock was released).
            # F03：source="cleanup" —— 这是失败/断开 turn 的机械清理，不是
            # 独立终态成因；结算 seam 不消费它（否则会抢占 stall/total 的
            # 失败分类，或把超时 turn 误记成 cancelled）。
            await self.abort(session_id=turn_sid, source="cleanup")
            logger.info("[PiBridge] abort sent on client disconnect (turn=%s)", turn_sid)
        except Exception as e:  # noqa: BLE001 — abort failure must not break cleanup
            logger.warning("[PiBridge] abort-on-disconnect failed (turn=%s): %s", turn_sid, e)

    async def prompt(
        self,
        message: str,
        session_id: Optional[str] = None,
        cartography_context: Optional[str] = None,
        env_block: Optional[str] = None,
        *,
        context_org_id: str = "",
        context_project_id: str = "",
        context_user_id: str = "",
        context_owner_token: Optional[str] = None,
        context_query_text: str = "",
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> dict:
        """Send a prompt to Pi agent (non-streaming).

        Args:
            message: User message
            session_id: Optional session ID
            cartography_context: Optional bounded harness verdict block,
                prepended ahead of the turn marker (see attach_turn_context).
                F04: the typed assembly path derives these blocks from the
                authorities directly; the structured ``context_*`` params
                below are the preferred input (the string is a compat input).
            context_org_id / context_project_id / context_user_id /
                context_query_text: typed provider inputs (tenant scoping +
                memory retrieval keys).

        Returns:
            Response dict with session_id and content

        Raises:
            PiRpcError: If the Pi agent returns an error or the request fails.
        """
        # Turn-scoped session id: attribution uses this local, never the
        # mutable self._session_id field (which a concurrent/preceding turn
        # could overwrite). Pi events carry no session of their own.
        turn_sid = session_id or ""
        # #1678：与 app/services/chat/pi_rpc_client.py 对齐，从 core 取共享密钥
        # （原从 api/routes/pi_tools 反向 import，违反 ADR-0216 §6.5）。
        from app.core.bridge_secret import get_bridge_secret
        from app.services.chat.pi_turn_context import (
            bind_turn_prompt_with_receipt,
            issue_turn_token,
        )
        from app.services.chat import turn_receipt_lifecycle as turn_receipt_lc

        turn_id = _mint_turn_id()
        turn_token = issue_turn_token(get_bridge_secret(), turn_sid, turn_id)
        data: dict[str, Any] = {}
        if turn_sid:
            data["sessionId"] = turn_sid

        # G43（ADR-0295）：非流式 turn 的上下文回执（装配捕获 + 落盘读模型）。
        _ns_turn_receipt = None
        _ns_receipt_read = None
        # Runtime observability: prompt() now mints a real turn_id (previously
        # its cancellation token carried the *session* id as job_id, so the
        # non-stream path had no turn identity). run_id is a first-class turn
        # handle (the prior "run_id == session_id" reuse is retired here).
        # Do NOT remint: the signed turn token above is bound to turn_id.
        run_id = rt_ctx.new_run_id()
        parent_context = rt_ctx.current_runtime_context()
        rt_ev = TurnEvidence(
            request_id=parent_context.request_id if parent_context else None,
            session_id=turn_sid or None,
            turn_id=turn_id,
            run_id=run_id,
        )
        # G36：非流式路径的附件回执（随返回值披露，不进 RPC wire）。
        _attachment_receipts: List[Dict[str, Any]] = []

        # Hold the lock across send + drain so turns are strictly serial on the
        # singleton bridge. Pi processes one prompt at a time, so this matches
        # the real execution model and prevents two turns' events interleaving
        # in the shared queue. Abort bypasses the lock (see abort()).
        # #1108: acquire returns an explicit ownership lease; the outer finally
        # below is the absolute backstop that releases it (idempotent +
        # owner-checked), so no cancellation re-delivery can strand the lock.
        lease = await self._acquire_turn_lease(turn_id, turn_sid, owner=asyncio.current_task())
        try:
            # Clear caches only after the lock so a concurrent stream_prompt
            # cannot wipe another in-flight turn's dispatch results / dedup set.
            _session_executed_sets.pop(turn_sid, None)
            _clear_dispatch_cache(turn_sid)
            with rt_ctx.bind_runtime_context(turn_id=turn_id, run_id=run_id), bind_turn_evidence(rt_ev):
                TURN_EVIDENCE.register(rt_ev)
                # PI-01（ADR-0286）：显式相位机与旗标同点初始化（finally 的
                # seam 引用它——先绑定再进 try，防早退路径 UnboundLocalError）。
                _phase = TurnPhaseTracker(turn_id)
                rt_ev.attach_phase(_phase)
                _phase.transition(TurnPhase.STARTING, reason="flags-init")
                cancelled = False
                timed_out = False
                send_failed = False
                # 方向 09（parity D6）：与 stream_prompt 同款超时分类
                # （"total" = 整回合预算；"stall" = 连续静默）。
                timeout_reason = ""
                # G/parity: initialized with the other flags so the finally's
                # process_died branch is safe even when an exception fires
                # before the drain loop assigns it.
                process_died = False
                # F03（P1 修复）：未分类异常必须结算成 failed —— 此前 flags
                # 全 False 让 _hk_turn_status 把崩溃 turn 记成 completed
                # （与 rt_ev 的 FAILED 自相矛盾，错误伪装成完成）。
                unclassified_error = False
                _error_detail = ""
                # F03（单结算 seam）：clean 收口的投影管线已在 try 内跑过时
                # 置位，seam 不再重复（幂等去重）。
                _projections_settled = False
                # #1108: initialize BEFORE register — a register failure must
                # not leave the finally referencing an unbound local.
                tracker_task_id = None
                # 方向 09（parity D2/D7）：非流式 turn 收口的完成度负载
                # （settle 管线产出，finally 的轨迹录制使用 —— 与流式对齐）。
                _turn_map_product = None
                # ADR-0366（组 B）：非流式路径同款工具期限账本（超时 raise 与
                # 空正文结算携带已执行工具进展）。
                _turn_tool_ledger = TurnToolLedger()
                _turn_tool_ledger.mark_turn_start()
                # G37（WP05/WP08）：非流式同款 —— 模型应用结果 + usage 采集器。
                _ns_model_result = None
                _ns_usage_collector = None
                # WP3/R1-P3-2：非流式 attempt 链与流式同构（事件 drain 泵
                # 同样消费 auto_retry 事件）。
                _ns_provider_retry_attempts = 0
                _ns_turn_last_failure_kind = ""
                _ns_turn_effective_model = ""
                try:
                    from app.services.chat.model_runtime.usage_ledger import (
                        TurnUsageCollector,
                    )

                    _ns_usage_collector = TurnUsageCollector(turn_sid, turn_id, run_id)
                except Exception:  # noqa: BLE001
                    _ns_usage_collector = None
                try:
                    # F5/F24: publish the active turn's identity + cancellation token
                    # while the lock is held — abort() reads the sid for session
                    # scoping, dispatch_tool binds the token via use_token. Same as
                    # stream_prompt; cleared in the finally. P1: prompt() previously
                    # never set these, so abort(session_id=other) saw active=None and
                    # the GLOBAL abort killed this turn, and HTTP-callback tool
                    # dispatches ran unbounded (F24 no-op) on this path.
                    self._active_turn_sid = turn_sid
                    # V5-B: mint the token BEFORE registering so the session-
                    # keyed table carries it (dispatch_tool/abort resolve via
                    # the table, not the singleton slot).
                    _turn_token = CancellationToken(job_id=turn_id)
                    await register_active_pi_turn(
                        turn_sid, turn_id, token=_turn_token, bridge=self, run_id=run_id,
                        caller=_PiCallerIdentity(
                            user_id=context_user_id or None,
                            owner_token=context_owner_token,
                            org_id=context_org_id or None,
                            project_id=context_project_id or None,
                        ),
                    )
                    # ADR-0180（Harness Kernel）：非流式 turn 同样记账（与
                    # stream_prompt 同语义；best-effort 绝不阻断）。
                    if turn_sid:
                        try:
                            from app.services.harness_kernel import get_runtime

                            await get_runtime(turn_sid).begin_turn(
                                turn_id, host="pi", message=message or ""
                            )
                        except Exception:
                            logger.warning(
                                "[PiBridge] kernel begin_turn (non-stream) failed session=%s turn=%s",
                                turn_sid, turn_id, exc_info=True,
                            )

                    try:
                        from app.services.chat.engine_instance import try_get_chat_engine
                        engine = try_get_chat_engine()
                        if engine is None:
                            raise RuntimeError("ChatEngine not initialized")
                        tracker_task = engine.tracker.create(turn_sid, message)
                        tracker_task_id = tracker_task.id
                    except Exception:
                        logger.debug(
                            "[agent_pi_bridge] tracker task create failed session=%s",
                            turn_sid, exc_info=True,
                        )

                    # Drop any residual events from a prior turn before sending, so they
                    # cannot be attributed to this turn.
                    await self._drain_stale_events()
                    # G43（ADR-0295）：非流式同款 receipt 捕获 + 落盘。
                    _ns_prompt_message, _ns_turn_receipt = await bind_turn_prompt_with_receipt(
                        message, turn_token, turn_sid, cartography_context or "",
                        env_block=env_block or "",
                        turn_id=turn_id,
                        org_id=context_org_id or "",
                        project_id=context_project_id or "",
                        user_id=context_user_id or "",
                        query_text=context_query_text or "",
                    )
                    data["message"] = _ns_prompt_message
                    _ns_receipt_read = await turn_receipt_lc.persist_assembly_receipt(
                        _ns_turn_receipt,
                        session_id=turn_sid, turn_id=turn_id, run_id=run_id,
                        org_id=context_org_id or "",
                        project_id=context_project_id or "",
                        user_id=context_user_id or "",
                    )
                    try:
                        await self._isolate_vendor_session(turn_sid)
                        # G37（WP05/WP10）：非流式同款 —— 模型应用 + 预算
                        # admission 在 prompt 字节之前；失败 raise（本路径的
                        # 错误面是异常而非 SSE）。
                        _ns_model_result = await self._apply_session_model_for_turn(
                            turn_sid, turn_id, run_id, str(data.get("message") or ""),
                        )
                        # WP3/R1-P3-2：非流式生效模型（健康回写归属）。
                        if _ns_model_result.ok and _ns_model_result.effective_model:
                            _ns_turn_effective_model = _ns_model_result.effective_model
                        if not _ns_model_result.ok:
                            send_failed = True
                            # G43（C18）：装配后未发出 —— 如实 not_sent
                            #（刷新读模型，返回值披露真实状态）。
                            _ns_receipt_read = (
                                await turn_receipt_lc.mark_not_sent(
                                    turn_id,
                                    reason=(
                                        "model_budget_rejected"
                                        if _ns_model_result.status == "budget_rejected"
                                        else "model_apply_error"
                                    ),
                                    session_id=turn_sid,
                                )
                            ) or _ns_receipt_read
                            rt_ev.settle(
                                Outcome.FAILED,
                                failure_class=(
                                    "session_budget_exceeded"
                                    if _ns_model_result.status == "budget_rejected"
                                    else "model_apply_error"
                                ),
                                detail=(_ns_model_result.reason_detail or "")[:200],
                            )
                            raise PiRpcError(
                                _ns_model_result.reason_detail
                                or "session model runtime refused this turn"
                            )
                        # G36（ADR-0291）：与 stream_prompt 同款图片解析
                        # （lease 内、prompt 字节前；V33 预检**每 turn 执行**
                        # —— 撤销后的纯文本 turn 同样换代；回执随返回值
                        # 披露，不进 RPC wire —— Pi 只收 message/images）。
                        _img_outcome = await self._resolve_turn_images(
                            turn_sid, attachments,
                            turn_id=turn_id, run_id=run_id,
                            bound_message=str(data.get("message") or ""),
                        )
                        if _img_outcome["images"]:
                            data["images"] = _img_outcome["images"]
                        _attachment_receipts.extend(_img_outcome["receipts"])
                        prompt_resp = await self._rpc.request("prompt", data)
                        # G43：RPC 已返回 —— 记录真实 disposition（started/
                        # queued/handled；handled ≠ provider 消费）。
                        _ns_receipt_read = await turn_receipt_lc.mark_submitted(
                            turn_id,
                            disposition=str(
                                (prompt_resp or {}).get("disposition") or "started"
                            )[:16],
                            session_id=turn_sid,
                        ) or _ns_receipt_read
                    except PiRpcError as send_exc:
                        # #790 (B-6 parity with stream_prompt's ``send_failed``): the
                        # prompt RPC itself raised. Pi may already have started the
                        # turn and its tools, so the finally MUST abort — without it
                        # a retry duplicates side effects while this caller already
                        # returned an error.
                        send_failed = True
                        # G43（C21）：RPC 异常 —— 诚实 unknown（刷新读模型）。
                        _ns_receipt_read = (
                            await turn_receipt_lc.mark_unknown(
                                turn_id, session_id=turn_sid)
                        ) or _ns_receipt_read
                        rt_ev.settle(
                            Outcome.FAILED,
                            # GOAL-20261128-01：vendor 明确拒绝且环里有 models.json
                            # typed 配置诊断 → pi_models_config_error；否则沿用。
                            failure_class=self._prompt_send_failure(send_exc)[0],
                            detail=str(send_exc)[:200],
                        )
                        raise
                    # ADR-0282：disposition=handled —— prompt 被扩展 input
                    # handler 消费，无 agent run 启动，agent_settled 永不到达。
                    # 立即诚实结算为失败，不挂满 PI_EVENT_DRAIN/TOTAL 预算。
                    # 观测面拆分（review P3，有意为之）：rt_ev 记
                    # pi_prompt_handled；kernel settle seam 沿用 send_failed
                    # 派生（cause=send_fail —— 共享信号面不改签名）；SSE 面
                    # error_class=internal_error。三面均为 FAILED 真值。
                    if isinstance(prompt_resp, dict) and prompt_resp.get("disposition") == "handled":
                        send_failed = True
                        rt_ev.settle(
                            Outcome.FAILED,
                            failure_class="pi_prompt_handled",
                            detail="prompt consumed by an input handler; no agent run started",
                        )
                        raise PiRpcError(
                            "Pi consumed the prompt via an input handler "
                            "(disposition=handled); no agent run started"
                        )
                    # PI-01（ADR-0286）：prompt 已被 Pi 接收 —— 进入 RUNNING。
                    _phase.transition(TurnPhase.RUNNING, reason="prompt-accepted")

                    # Drain events from the queue (non-streaming mode).
                    # audit #816: message_update carries the ACCUMULATED partial
                    # snapshot — appending per event duplicated content O(n²).
                    # Keep only the latest snapshot; a non-retrying agent_end's
                    # messages[] list is the authoritative final text and overrides
                    # it. #855: agent_end is NOT the turn terminator — the vendor
                    # auto-retries behind willRetry=true and may continue even a
                    # willRetry=false run (compaction overflow recovery / queued
                    # follow-ups). The turn ends on agent_settled only, mirroring
                    # the vendor RpcClient.waitForIdle contract.
                    final_text = ""
                    _drained_complete = False
                    # 宿主收口安全网的「本回合」判据（与 stream_prompt 同款）。
                    _turn_started_utc = datetime.now(timezone.utc)
                    drain_started = time.monotonic()
                    mark_turn_budget_clock(turn_id, drain_started)
                    last_event_at = drain_started
                    # #1069(A-5): 与 stream_prompt 同款 MagicMock 容错 —— 测试桩的
                    # process_died_event 可能不是 asyncio.Event，回退为永不置位。
                    process_died_event = getattr(self._rpc, "process_died_event", None)
                    if not isinstance(process_died_event, asyncio.Event):
                        process_died_event = asyncio.Event()
                    # G29（WP07）：非流式 drain 同款等待用户记账（见 stream_prompt）。
                    _ns_wait_accredited = 0.0
                    _ns_isvc = None
                    _ns_max_wait = 900.0
                    try:
                        from app.services.chat.pi_runtime_interaction import (
                            PI_INTERACTION_MAX_WAIT_S as _ns_max_wait_env,
                            get_interaction_service as _ns_get_isvc,
                        )

                        _ns_isvc = _ns_get_isvc()
                        _ns_max_wait = _ns_max_wait_env
                    except Exception:  # noqa: BLE001 — 记账面失败 = 不豁免
                        _ns_isvc = None
                    while True:
                        # #786: keep draining while events keep arriving. A single
                        # expired wait is NOT a turn failure — declare a stall only
                        # after CONTINUOUS silence reaching the stream path's stall
                        # budget (PI_EVENT_STREAM_TIMEOUT) or the bounded total-turn
                        # deadline, mirroring stream_prompt's silence accumulation.
                        now = time.monotonic()
                        if _ns_isvc is not None:
                            await _ns_isvc.flush_deferred_writes()
                            if _ns_isvc.waiting_for_user(turn_id):
                                _ns_wait_accredited = min(
                                    _ns_wait_accredited + PI_EVENT_DRAIN_TIMEOUT,
                                    _ns_max_wait,
                                )
                                _ns_isvc.expire_due(turn_sid or "")
                                last_event_at = now  # 等待用户不算静默
                        remaining_stall = PI_EVENT_STREAM_TIMEOUT - (now - last_event_at)
                        remaining_total = (
                            PI_TURN_TOTAL_TIMEOUT
                            - (now - drain_started)
                            + _ns_wait_accredited
                        )
                        wait_budget = min(
                            PI_EVENT_DRAIN_TIMEOUT, remaining_stall, remaining_total
                        )
                        if wait_budget <= 0:
                            timed_out = True
                            timeout_reason = "total" if remaining_total <= 0 else "stall"
                            break
                        # #1069(A-5): 与 stream_prompt 同款进程死亡看护 —— 此前
                        # 非流式 prompt 在子进程崩溃后只能挂满 stall 预算才报错。
                        get_task = asyncio.ensure_future(self._rpc.events.get())
                        died_task = asyncio.ensure_future(process_died_event.wait())
                        try:
                            done, _ = await asyncio.wait(
                                {get_task, died_task},
                                timeout=wait_budget,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            if died_task in done:
                                process_died = True
                                break
                            if get_task in done:
                                event = get_task.result()
                                last_event_at = time.monotonic()
                                # 方向 09（parity D5）：非流式 drain 同样标记
                                # 首个真实 Pi 事件（first_event/TTFT-proxy）。
                                rt_ev.mark_first_event()
                                event_type = event.get("type")
                                # G29（WP03）：真实业务事件到达 → 交互续接观察。
                                if _ns_isvc is not None and event_type not in (
                                    "extension_ui_request",
                                    "extension_ui_update",
                                    "extension_ui_fire",
                                ):
                                    _ns_isvc.observe_turn_activity(
                                        turn_id, f"event:{event_type}",
                                    )
                                # G37（WP08）：非流式 drain 同款 usage 采集。
                                if _ns_usage_collector is not None:
                                    try:
                                        _ns_usage_collector.observe(event)
                                    except Exception:  # noqa: BLE001
                                        logger.debug(
                                            "[PiBridge] usage observe failed turn=%s",
                                            turn_id, exc_info=True,
                                        )
                                # GOAL-20261129-01 WP3：compaction 事件 →
                                # 续作检查点刷新（证据保持；never-raise）。
                                if str(event_type or "").startswith("compaction"):
                                    try:
                                        from app.services.chat.continuation_checkpoint import (
                                            observe_compaction_event,
                                        )

                                        await observe_compaction_event(
                                            turn_sid, turn_id, event,
                                        )
                                    except Exception:  # noqa: BLE001
                                        logger.debug(
                                            "[PiBridge] compaction observe failed turn=%s",
                                            turn_id, exc_info=True,
                                        )
                                # ADR-0326（goal P5 WP3；review P1-1）：vendor
                                # UsageEntry（cache_warm/扩展 appendUsage）→
                                # 台账入账 + 检查点 usage 块刷新（唯一挂点，
                                # 双 drain 循环共用；never-raise）。
                                if event_type == "entry_appended":
                                    try:
                                        from app.services.chat.continuation_checkpoint import (
                                            observe_usage_event,
                                        )

                                        await observe_usage_event(
                                            turn_sid, turn_id, event,
                                        )
                                    except Exception:  # noqa: BLE001
                                        logger.debug(
                                            "[PiBridge] usage checkpoint observe failed turn=%s",
                                            turn_id, exc_info=True,
                                        )
                                # WP3/R1-P3-2：非流式 attempt 链计数（去重语义
                                # 与流式一致 —— HTTP 状态类失败由 stderr obs
                                # 通道记，这里只兜底非 HTTP 类）。
                                if event_type == "auto_retry_start":
                                    _ns_provider_retry_attempts += 1
                                    _ar_ns_kind = self.classify_retry_error_text(
                                        str(event.get("errorMessage") or "")
                                    )
                                    _ns_turn_last_failure_kind = _ar_ns_kind
                                    if _ar_ns_kind not in ("rate_limit", "provider_unavailable"):
                                        self._observe_retry_health(
                                            model=(
                                                _ns_turn_effective_model
                                                or self._last_confirmed_model
                                                or str(getattr(self._rpc, "spawn_model_id", "") or "")
                                            ),
                                            failure_kind=_ar_ns_kind,
                                        )
                                elif event_type == "auto_retry_end" and event.get("success"):
                                    self._observe_retry_success(
                                        _ns_turn_effective_model
                                        or self._last_confirmed_model
                                        or str(getattr(self._rpc, "spawn_model_id", "") or "")
                                    )
                                # PI-01（ADR-0286）：tool_execution_start/end 驱动
                                # TOOL_WAIT⇀RUNNING（仅在相应相位起作用）。
                                _phase.observe_tool_event(event_type)
                                # ADR-0366（组 B）：非流式路径同款账本观察。
                                _turn_tool_ledger.observe(event)
                                # GOAL-20261201-01（WP03）：组合双源注册
                                # （vendor 内置工具无 HTTP 回调）。
                                _record_composition_event(turn_sid, turn_id, event)
                                if event_type == "agent_settled":
                                    _drained_complete = True
                                    break
                                if event_type == "agent_end":
                                    # #855: stash the authoritative final text only from
                                    # a non-retrying agent_end; a willRetry=true end
                                    # carries the transient error message, not the turn
                                    # outcome — the retried run supersedes it.
                                    if not event.get("willRetry"):
                                        end_text = _extract_text_from_event(event)
                                        if end_text:
                                            final_text = end_text
                                else:
                                    text = _extract_text_from_event(event)
                                    if text:
                                        final_text = text
                            else:
                                # 超时且两任务都未完成 —— 连续静默/总预算检查
                                _elapsed_ns = time.monotonic() - drain_started - _ns_wait_accredited
                                if (
                                    time.monotonic() - last_event_at >= PI_EVENT_STREAM_TIMEOUT
                                    or _elapsed_ns >= PI_TURN_TOTAL_TIMEOUT
                                ):
                                    timed_out = True
                                    timeout_reason = (
                                        "total"
                                        if _elapsed_ns >= PI_TURN_TOTAL_TIMEOUT
                                        else "stall"
                                    )
                                    break
                        finally:
                            for _t in (get_task, died_task):
                                if not _t.done():
                                    _t.cancel()
                    # Best-effort: drain any leftover events so the next turn starts clean.
                    await self._drain_remaining_turn_events()
                    if process_died:
                        # 子进程死亡：reader 的 finally 已失败所有 pending future；
                        # 无需 abort RPC（进程已不在），外层 finally 会按需 respawn。
                        rt_ev.settle(Outcome.FAILED, failure_class="process_died")
                        raise PiRpcError(
                            "Pi subprocess died mid-turn (non-streaming prompt); "
                            "the turn did not complete."
                        )
                    if timed_out:
                        # #554 defect 2: a drain that timed out without agent_settled
                        # is a PARTIAL turn. Previously the caller received a 200 with
                        # truncated content and NO abort RPC — Pi kept generating
                        # tokens and executing tools (up to the 300s RPC timeout)
                        # while the client believed the turn succeeded. Surface an
                        # error instead; the finally below sends the abort RPC
                        # (mirrors stream_prompt's stall handling). 方向 09
                        # （parity D6）：failure_class 与流式同 taxonomy
                        # （pi_turn_budget / pi_stall），不再用私有 drain_timeout。
                        # ADR-0366（组 B）：异常消息携带已执行工具进展（调用方
                        # JSON 错误面不再是零证据的超时），并落审计事件。
                        _ns_progress = _turn_tool_ledger.snapshot()
                        try:
                            from app.services.chat.pi_runtime_audit import (
                                record_pi_runtime_audit_event,
                            )

                            record_pi_runtime_audit_event(
                                "turn_budget_exhausted"
                                if timeout_reason == "total"
                                else "turn_stall_exhausted",
                                session_id=turn_sid, turn_id=turn_id,
                                detail={
                                    "executed_count": _ns_progress.get("executed_count", 0),
                                    "open_count": len(_ns_progress.get("open", [])),
                                    "elapsed_ms": _ns_progress.get("elapsed_ms", 0),
                                    "reason": timeout_reason,
                                    "path": "non_stream",
                                },
                            )
                        except Exception:  # noqa: BLE001 — 审计绝不阻断
                            logger.debug("[PiBridge] non-stream timeout audit failed",
                                         exc_info=True)
                        rt_ev.settle(
                            Outcome.FAILED,
                            failure_class=(
                                "pi_turn_budget" if timeout_reason == "total" else "pi_stall"
                            ),
                        )
                        raise PiRpcError(
                            f"Pi agent did not emit agent_settled (continuous silence exceeded "
                            f"{PI_EVENT_STREAM_TIMEOUT}s or the turn exceeded "
                            f"{PI_TURN_TOTAL_TIMEOUT}s; event-drain timeout); "
                            "the turn has been aborted. "
                            f"Tools executed this turn: {_ns_progress.get('executed_count', 0)} "
                            f"(open: {len(_ns_progress.get('open', []))}, "
                            f"elapsed_ms: {_ns_progress.get('elapsed_ms', 0)})."
                        )
                    # Record diagnostic success only after the coordinator in
                    # finally: its own timeout can still interrupt settlement.
                    # 方向 09（parity D2/D3/D4）：非流式清洁收口与流式
                    # agent_settled 共用同一 turn 结算披露管线（完成度终验
                    # final gate → WorkflowInstance → RuntimeState(turn_settled)
                    # → 上下文 checkpoint → 证据链 USER_OUTPUT + 持久化）。
                    # 幂等门兜底；逐段 never-raise，绝不阻断响应返回。
                    # F03：本 turn 已被 abort（user/system/policy）时不在此
                    # 预跑 clean 投影（完成度奖励不属于被中止的 turn）——
                    # 单结算 seam 会以 reduced outcome 收口。
                    if turn_sid and not _TURN_ABORT_SOURCES.get(turn_id):
                        try:
                            # 宿主收口安全网与流式路径同一实现（parity）：非流式
                            # 调用方不经 SSE 拿步骤，显示态以 map-state 为准。
                            # （显式交付兜底只挂在流式路径：export_map 命令
                            # 必须经 SSE 才能到达前端，这里签发不会产生导出。）
                            from app.services.chat.pi_turn_closing import (
                                settle_display_closing,
                            )

                            await settle_display_closing(
                                turn_sid, turn_id,
                                turn_started_at=_turn_started_utc,
                            )
                            from app.services.harness_kernel import run_settle_effects

                            _, _turn_map_product = await run_settle_effects(
                                turn_sid, turn_id, "clean", reason="turn_settled",
                            )
                            _projections_settled = True
                        except Exception:  # noqa: BLE001 — 增值披露，绝不阻断返回
                            logger.exception(
                                "[PiBridge] turn settle pipeline failed session=%s",
                                turn_sid,
                            )
                except asyncio.CancelledError:
                    cancelled = True
                    _phase.transition(TurnPhase.CANCELLING, reason="client-cancel")
                    rt_ev.settle(Outcome.CANCELLED)
                    raise
                except Exception as exc:  # noqa: BLE001
                    # F03（P1 修复）：崩溃 turn 结算成 failed，绝不伪装成
                    # completed（rt_ev 同帧记 FAILED，此前两者自相矛盾）。
                    unclassified_error = True
                    _error_detail = str(exc)[:200]
                    rt_ev.settle(Outcome.FAILED, failure_class=type(exc).__name__, detail=str(exc)[:200])
                    raise
                finally:
                    if process_died:
                        # G-parity with stream_prompt: the subprocess is dead
                        # (reader already failed pending futures; an abort RPC
                        # would only raise) — still ignite THIS turn's token so
                        # in-flight HTTP-callback tool dispatches bound via
                        # use_token stop at their next checkpoint instead of
                        # running to completion against a dead turn.
                        if _turn_token is not None:
                            _turn_token.cancel("pi process exited unexpectedly")
                    elif cancelled or timed_out or send_failed:
                        # #554 defect 2: tell Pi to stop generating tokens / executing
                        # tools when the non-streaming turn ends without a clean
                        # agent_settled (drain timeout) or is cancelled mid-drain — a
                        # retry otherwise duplicates side effects. #790: a failed
                        # prompt RPC (send_failed) must abort for the same reason
                        # (B-6, mirroring stream_prompt). Mirrors stream_prompt's
                        # finally guard; abort() is lock-free by design, so it is
                        # safe to call while the lock is still held.
                        try:
                            await asyncio.wait_for(
                                asyncio.shield(self._abort_on_disconnect(turn_sid)),
                                timeout=5.0,
                            )
                        except (asyncio.TimeoutError, asyncio.CancelledError):
                            pass
                        except Exception as e:  # noqa: BLE001
                            logger.warning("[PiBridge] abort-on-failed-turn (turn=%s): %s", turn_sid, e)
                    _cleanup_turn_state(turn_sid)
                    # G37（WP07/WP08）：非流式同款回执/账本收口（幂等）。
                    if _ns_model_result is not None and _ns_usage_collector is not None:
                        self._persist_turn_runtime_receipt(
                            _ns_model_result, collector=_ns_usage_collector,
                            provider_retry_attempts=_ns_provider_retry_attempts,
                            last_provider_failure_kind=_ns_turn_last_failure_kind,
                        )
                    # G29（WP10）：非流式 turn teardown 同款交互失效（见 stream_prompt）。
                    try:
                        from app.services.chat.pi_runtime_interaction import (
                            get_interaction_service as _gis_ns,
                        )

                        _gis_ns().invalidate_turn(turn_sid, turn_id, "turn-teardown")
                    except Exception:  # noqa: BLE001 — 失效面绝不阻断 teardown
                        logger.debug(
                            "[PiBridge] interaction invalidate at non-stream teardown failed",
                            exc_info=True,
                        )
                    # Clear the active-turn markers before releasing the lock.
                    self._active_turn_sid = None
                    # F03（ADR-0259-f03 D1）：单结算 seam —— abort 来源消费、
                    # 拒答降级、outcome-aware 投影（error/cancel/abort 也收口）、
                    # kernel end_turn 与 tracker 结算全部收敛于这一处，与
                    # stream_prompt 共用同一实现。必须在释放 turn lease 之前
                    # （review S1：并发下一 turn 的 begin_turn 不得看到本
                    # turn 仍 running）。shield + 吞异常在 seam 内部保证。
                    _hk_status = ""
                    if turn_sid:
                        _hk_status = await self._settle_turn_outcome(
                            session_id=turn_sid,
                            turn_id=turn_id,
                            tracker_task_id=tracker_task_id,
                            cancelled=cancelled,
                            timed_out=timed_out,
                            send_failed=send_failed,
                            process_died=process_died,
                            error=unclassified_error,
                            error_detail=_error_detail,
                            timeout_reason=timeout_reason,
                            projections_settled=_projections_settled,
                            phase=_phase,
                        )
                    # F03：诊断面与权威终态对齐 —— drain 退出点因 abort 让位
                    # 未结算的，由 seam 记录的 status 补结算（first-wins，
                    # 已结算者为 no-op）。
                    if _hk_status == "cancelled":
                        rt_ev.settle(Outcome.CANCELLED)
                    elif _hk_status in ("failed", "aborted", "interrupted"):
                        if _hk_status == "interrupted":
                            _failure_class = "pi_settle_interrupted"
                        elif unclassified_error:
                            _failure_class = "pi_unclassified_error"
                        elif _hk_status == "aborted":
                            _failure_class = "pi_aborted"
                        else:
                            _failure_class = "pi_turn_error"
                        rt_ev.settle(
                            Outcome.FAILED,
                            failure_class=_failure_class,
                            detail=_error_detail[:200],
                        )
                    else:
                        rt_ev.settle(Outcome.SUCCEEDED)
                    if self._current_turn is not None and self._current_turn.turn_id == turn_id:
                        self._current_turn = None
                    # #1108 INV-P4: release the lease BEFORE the unregister await —
                    # the release is synchronous (uncancellable) and the unregister
                    # is a best-effort shielded call, so a re-delivered
                    # CancelledError during Redis I/O can no longer skip the
                    # release. The outer finally's backstop release is a no-op then.
                    self._release_turn_lease(lease)
                    await self._drain_control_rpcs()
                    await self._safe_unregister_active_pi_turn(turn_sid, turn_id, lease=lease)
                    rt_ev.mark_ended()
                    _turn_summary = emit_turn_summary(rt_ev)
                    # PI-08（ADR-0286 D4）：TTFT 进进程级聚合（有界窗口）。
                    try:
                        from app.services.chat.pi_surface_metrics import record_timing

                        _fe = (_turn_summary or {}).get("timing_ms", {}).get("first_event")
                        if _fe is not None:
                            record_timing("ttft_ms", _fe)
                    except Exception:  # noqa: BLE001 — 聚合绝不阻断收口
                        pass
                    # R10（ADR-0256）：env-gated 轨迹录制（默认关闸 no-op；
                    # never-raises；记录面绝不阻断 settle）——非流式 prompt 路径。
                    try:
                        from app.lib.harness.replay.recorder import (
                            maybe_record_turn,
                        )
                        maybe_record_turn(
                            session_id=turn_sid,
                            turn_id=turn_id,
                            final_text=final_text,
                            map_product=(
                                _turn_map_product
                                if isinstance(_turn_map_product, dict)
                                else None
                            ),
                        )
                    except Exception:  # noqa: BLE001 — 记录面绝不阻断 settle
                        pass
                    TURN_EVIDENCE.remove(turn_id)
                    # G43（ADR-0295）：turn 终态独立入账（completed/failed/
                    # cancelled 与提交状态正交；进程死亡补 unknown —— 单调
                    # 状态机不会改写已确证的 submitted/not_sent）。
                    try:
                        await turn_receipt_lc.mark_turn_outcome(
                            turn_id,
                            outcome=await turn_receipt_lc.outcome_for_rt_ev(
                                rt_ev.outcome.outcome if rt_ev.outcome else Outcome.FAILED
                            ),
                        )
                        if process_died:
                            await turn_receipt_lc.mark_unknown(turn_id)
                    except Exception:  # noqa: BLE001 — 回执面绝不阻断收口
                        pass
        finally:
            # #1108 INV-P1: backstop — whatever happened above (including a
            # cancellation delivered inside the inner finally before its own
            # release), the lease is released here exactly once.
            if self._current_turn is None or self._current_turn.turn_id == turn_id:
                self._active_turn_sid = None
            if self._current_turn is not None and self._current_turn.turn_id == turn_id:
                self._current_turn = None
            self._release_turn_lease(lease)
            await self._drain_control_rpcs()
            await self._safe_unregister_active_pi_turn(turn_sid, turn_id, lease=lease)
            TURN_EVIDENCE.remove(turn_id)
            # #2328 / F-RT-01: after the lease is released, a successor
            # turn in this session may already be the table entry. Do not
            # wipe its dispatch cache / executed set / receipts.
            _cleanup_turn_state_if_current(turn_sid, turn_id)

        # G43（ADR-0295）：随返回值披露有界回执摘要（路由持久化/展示用）。
        return {
            "sessionId": turn_sid,
            "content": final_text,
            "attachment_receipts": _attachment_receipts,
            "turn_receipt": turn_receipt_lc.sse_payload(
                _ns_receipt_read, session_id=turn_sid, turn_id=turn_id,
                fallback=_ns_turn_receipt,
            ),
        }

    async def stream_prompt(
        self,
        message: str,
        session_id: Optional[str] = None,
        cartography_context: Optional[str] = None,
        on_turn_result: Optional[Callable[[dict], Any]] = None,
        env_block: Optional[str] = None,
        *,
        context_org_id: str = "",
        context_project_id: str = "",
        context_user_id: str = "",
        context_owner_token: Optional[str] = None,
        context_query_text: str = "",
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream a prompt to Pi agent, yielding SSE events.

        Args:
            message: User message
            session_id: Optional session ID
            cartography_context: Optional bounded harness verdict block,
                prepended ahead of the turn marker (see attach_turn_context).
            on_turn_result: Optional callback invoked once in the turn's
                finally with {"session_id", "turn_id", "final_text",
                "completed"} (audit #818: lets the route persist the turn
                transcript without re-parsing SSE strings). May be sync or
                async.
            attachments: G36 受权视觉证据 refs（[{evidence_id}]）；lease 内
                解析为原生 images（能力门/预算/台账见 _resolve_turn_images）。

        Yields:
            SSE-formatted event strings
        """
        # Turn-scoped session id: every SSE payload is stamped with this local
        # value, not the mutable self._session_id field. Pi events carry no
        # session of their own, so attribution must come from the request that
        # owns this turn — not bridge instance state a prior turn could have
        # overwritten.
        turn_sid = session_id or ""
        # G36：本 turn 附件回执（SSE 已逐条披露；此处随 on_turn_result 交路由
        # 持久化 status/reason —— 刷新恢复不把 refused 显示成 sent）。
        _turn_attachment_receipts: List[Dict[str, Any]] = []

        def lookup_result(tool_call_id: str, _sid: str = turn_sid) -> Optional[ToolDispatchResult]:
            return get_cached_dispatch_result(tool_call_id, _sid)

        # #1678：与 app/services/chat/pi_rpc_client.py 对齐，从 core 取共享密钥
        # （原从 api/routes/pi_tools 反向 import，违反 ADR-0216 §6.5）。
        from app.core.bridge_secret import get_bridge_secret
        from app.services.chat.pi_turn_context import (
            bind_turn_prompt_with_receipt,
            issue_turn_token,
        )
        from app.services.chat import turn_receipt_lifecycle as turn_receipt_lc

        turn_id = _mint_turn_id()
        turn_token = issue_turn_token(get_bridge_secret(), turn_sid, turn_id)
        data: dict[str, Any] = {}
        if turn_sid:
            data["sessionId"] = turn_sid

        # G43（ADR-0295）：本 turn 的上下文回执（装配捕获 + 落盘读模型；落盘
        # 失败保持 None —— SSE/读模型如实 unknown，绝不伪造）。
        _turn_ctx_receipt = None
        _turn_receipt_read = None

        # V3: 每个 Pi turn 铸一个 turn_id，显式透传给 harness 记录与 SSE 负载
        # （绝不用全局 set_correlation —— 单例 harness 跨 session 累积会互相污染）。
        # Runtime observability: first-class run_id (retires "run_id == session_id").
        # turn_id is already minted above so the signed turn token stays consistent.
        run_id = rt_ctx.new_run_id()
        _parent_ctx = rt_ctx.current_runtime_context()
        rt_ev = TurnEvidence(
            request_id=_parent_ctx.request_id if _parent_ctx else None,
            session_id=turn_sid or None,
            turn_id=turn_id,
            run_id=run_id,
        )

        # Hold the lock across send + drain + cleanup so turns are strictly
        # serial on the singleton bridge (Pi processes one prompt at a time).
        # try/finally ensures a client-disconnect GeneratorExit/CancelledError
        # at the yield still releases the lock, drains residual events, AND
        # (transport goal B-P0-1) sends an abort RPC so Pi stops generating
        # tokens and executing tools against an abandoned session.
        # Abort deliberately bypasses this lock (see abort()).
        with rt_ctx.bind_runtime_context(turn_id=turn_id, run_id=run_id), bind_turn_evidence(rt_ev):
            TURN_EVIDENCE.register(rt_ev)
            # #554 defect 1: the turn lock is held across the ENTIRE previous
            # turn (send + drain + cleanup), so a concurrent second stream
            # blocks here for up to the holder's whole turn (PI_RPC_TIMEOUT=300s
            # worst case). The SSE headers have already flushed by this point
            # (StreamingResponse starts iterating), yet ZERO bytes flowed while
            # waiting — proxies/LBs with shorter idle timeouts dropped user 2's
            # connection before their turn even started. Poll the lock and emit
            # a keepalive SSE comment (ignored by the client parser, bytes on
            # the wire) at the heartbeat cadence until acquired.
            # #1108: acquisition mints an explicit ownership lease; everything
            # after it (register included — INV-P3) sits inside a try whose
            # outer-finally backstop releases the lease, so a cancellation
            # delivered at ANY await below can no longer strand the lock.
            while True:
                try:
                    lease = await asyncio.wait_for(
                        self._acquire_turn_lease(turn_id, turn_sid, owner=asyncio.current_task()),
                        timeout=PI_HEARTBEAT_INTERVAL,
                    )
                    break
                except asyncio.TimeoutError:
                    # MINOR (phase-E A): a client disconnect at this yield
                    # (GeneratorExit) precedes the lease-protected try — the
                    # evidence registered above would never be removed. Park
                    # the registration removal here for that early-exit path.
                    try:
                        yield ": keepalive\n\n"
                    except (GeneratorExit, asyncio.CancelledError):
                        rt_ev.settle(Outcome.CANCELLED)
                        rt_ev.mark_ended()
                        emit_turn_summary(rt_ev)
                        TURN_EVIDENCE.remove(turn_id)
                        raise
                except asyncio.CancelledError:
                    # Same early-exit discipline for a cancellation delivered
                    # AT the wait_for await (disconnect while queued behind
                    # another same-session turn): the evidence registered
                    # above must not outlive the abandoned generator.
                    rt_ev.settle(Outcome.CANCELLED)
                    rt_ev.mark_ended()
                    emit_turn_summary(rt_ev)
                    TURN_EVIDENCE.remove(turn_id)
                    raise
                except LockDegradedError as exc:
                    rt_ev.settle(Outcome.FAILED, failure_class="session_writer_unavailable")
                    rt_ev.mark_ended()
                    emit_turn_summary(rt_ev)
                    TURN_EVIDENCE.remove(turn_id)
                    raise PiRpcError("Session writer admission unavailable; please retry") from exc
            try:
                _session_executed_sets.pop(turn_sid, None)
                _clear_dispatch_cache(turn_sid)
                # PI-01（ADR-0286）：显式相位机与旗标同点初始化（两条路径同构；
                # seam 引用它 —— 先绑定再进 try，防早退路径 UnboundLocalError）。
                _phase = TurnPhaseTracker(turn_id)
                rt_ev.attach_phase(_phase)
                _phase.transition(TurnPhase.STARTING, reason="flags-init")
                cancelled = False
                timed_out = False
                send_failed = False
                # 方向 09（parity D6）：超时分类（"total" | "stall" | ""）。
                # 必须与其他 flags 同点初始化 —— send_failed 早退/注册期取消
                # 的 finally 会经单结算 seam 读取它（此前在 send 之后才初始化，
                # 早退路径 UnboundLocalError）。
                timeout_reason = ""
                # G: set True when the pump observes the Pi subprocess dying mid-stream
                # (see the process_died_event watcher below). Initialized here so the
                # finally can read it even on the early-return send-failure path.
                process_died = False
                # F03：finally 读取的 turn 统计面（轨迹录制）与 flags 同点
                # 初始化 —— send-failed 早退路径此前未绑定（被 except 吞掉，
                # 录制静默丢失），现在所有早退路径都有诚实缺省值。
                _turn_map_product = None
                _turn_final_text = ""
                _turn_tool_steps = 0
                # ADR-0366（组 B）：回合工具期限账本 —— tool_execution_* 开账/
                # 销账记时长；预算耗尽 / stall / 空正文 settle 的 typed 错误载荷
                # 携带 tool_progress 快照，禁止无证据的空响应。
                _turn_tool_ledger = TurnToolLedger()
                _turn_tool_ledger.mark_turn_start()
                # 模型文本通道的放行闸（每回合一只）：调用头开头的文本块、调用前
                # 叙述的溢出不进气泡（见 pi_text_gate）。
                _turn_text_gate = TurnTextGate(clean=strip_tool_call_markup)
                # GOAL-20261201-01（WP06）：turn 级组合摘要（agent_settled 时
                # 从 tracker 取终态快照；早退路径保持 None = 键缺席，零漂移）。
                _turn_composition_summary = None
                # 方向 3（ADR-0222）：turn 收口的澄清 envelope（agent_settled
                # 分支预计算 + 章节 pending 章，循环外发射 SSE）。
                _turn_clarification = None
                # F03（P1 修复）：stream 路径此前没有 generic except —— 任何
                # 异常穿透 try 落进 finally，flags 全 False 被结算成 completed。
                # 显式捕获置位后 re-raise，finally 的单结算 seam 记 failed。
                unclassified_error = False
                # D04：provider/agent 结束回合但没有任何用户可见正文时置位。
                # 与 legacy CORRECTNESS-4 同义：这不是成功答复，而是 empty_result。
                empty_completion = False
                # 本轮是否真的向客户端放行过非 reasoning 正文（只凭最终
                # message snapshot 会误伤测试桩/残缺 snapshot —— 用户实际
                # 已看到 token 时不算空白终态）。
                _turn_user_visible_stream = False
                _error_detail = ""
                # G37（WP05/WP08）：本 turn 的模型应用结果与 usage 采集器 ——
                # 与其他 flags 同点初始化，早退路径的 finally 也有诚实缺省。
                _model_result = None
                _model_status_pending = None
                _usage_collector = None
                # WP2（GOAL-20261127-01）：vendor auto-retry attempt 计数与
                # 本 turn 生效模型（健康回写归属；S3 随账本持久化）。
                _provider_retry_attempts = 0
                _turn_effective_model = ""
                # WP3：本 turn 观察到的最后 provider 失败分类（失败种类随
                # 回执落盘；分类来自 stderr 结构化观测 + auto_retry 兜底）。
                _turn_last_failure_kind = ""
                try:
                    from app.services.chat.model_runtime.usage_ledger import (
                        TurnUsageCollector,
                    )

                    _usage_collector = TurnUsageCollector(turn_sid, turn_id, run_id)
                except Exception:  # noqa: BLE001 — 采集器缺席 = 不入账（不阻断）
                    _usage_collector = None
                # F03（单结算 seam）：clean agent_settled 的投影管线在事件循环
                # 内已跑过时置位，seam 不再重复（幂等去重）。
                _projections_settled = False
                # 宿主收口安全网（turn 落定时确定性地收口显示）待下发的 SSE；
                # 在 agent_settled 的 map_finalization 之前下发。
                _turn_host_closing_sse: str = ""
                _turn_host_closing_yielded: bool = False
                # #1108: initialize BEFORE register — a register failure must
                # not leave the finally referencing an unbound local.
                tracker_task_id = None
                # F5/F24: publish the active turn's identity + cancellation token while
                # the lock is held — abort() reads the sid for session scoping,
                # dispatch_tool binds the token via use_token. Cleared in the finally.
                self._active_turn_sid = turn_sid
                # #1108 INV-P3: register sits INSIDE the lease-protected try —
                # a cancellation/Redis failure during registration is funneled
                # into the finally (abort + release) instead of leaking the lock.
                # V5-B: token minted first, registered WITH the session table.
                _turn_token = CancellationToken(job_id=turn_id)
                await register_active_pi_turn(
                    turn_sid, turn_id, token=_turn_token, bridge=self, run_id=run_id,
                    caller=_PiCallerIdentity(
                        user_id=context_user_id or None,
                        owner_token=context_owner_token,
                        org_id=context_org_id or None,
                        project_id=context_project_id or None,
                    ),
                )
                # ADR-0180（Harness Kernel）：turn 开始 → GIS 会话运行时记账
                # （turn 台账 + 上一 turn 中断检测 + resume 计数）。增值披露，
                # 绝不阻断 turn；锁竞争沿用 SessionPlan 语义由 runtime 内处理。
                if turn_sid:
                    try:
                        from app.services.harness_kernel import get_runtime

                        await get_runtime(turn_sid).begin_turn(
                            turn_id, host="pi", message=message or ""
                        )
                    except Exception:
                        logger.warning(
                            "[PiBridge] kernel begin_turn failed session=%s turn=%s",
                            turn_sid, turn_id, exc_info=True,
                        )

                try:
                    from app.services.chat.engine_instance import try_get_chat_engine
                    engine = try_get_chat_engine()
                    if engine is None:
                        raise RuntimeError("ChatEngine not initialized")
                    tracker_task = engine.tracker.create(turn_sid, message)
                    tracker_task_id = tracker_task.id
                except Exception:
                    logger.debug(
                        "[agent_pi_bridge] tracker task create failed session=%s",
                        turn_sid, exc_info=True,
                    )

                try:
                    # Drop residual events from a prior turn so they can't be dequeued
                    # and attributed to this session.
                    await self._drain_stale_events()
                    # G43（ADR-0295）：伴随 receipt 捕获（窄适配 —— 只把生产
                    # 装配的 receipt 交给本 turn 生命周期，不二次装配）。
                    _prompt_message, _turn_ctx_receipt = await bind_turn_prompt_with_receipt(
                        message, turn_token, turn_sid, cartography_context or "",
                        env_block=env_block or "",
                        turn_id=turn_id,
                        org_id=context_org_id or "",
                        project_id=context_project_id or "",
                        user_id=context_user_id or "",
                        query_text=context_query_text or "",
                    )
                    data["message"] = _prompt_message
                    _turn_receipt_read = await turn_receipt_lc.persist_assembly_receipt(
                        _turn_ctx_receipt,
                        session_id=turn_sid, turn_id=turn_id, run_id=run_id,
                        org_id=context_org_id or "",
                        project_id=context_project_id or "",
                        user_id=context_user_id or "",
                    )

                    # Send prompt command
                    try:
                        await self._isolate_vendor_session(turn_sid)
                        # G37（WP05/WP10）：turn 期模型应用 + 预算 admission。
                        # 必须在 isolate 之后（模型属于当前 vendor 会话）、
                        # prompt 字节之前（预算拒绝时 stub/供应商请求计数
                        # 不得增加，M30）。失败 → prompt 不发出，绝不假成功。
                        _model_result = await self._apply_session_model_for_turn(
                            turn_sid, turn_id, run_id, str(data.get("message") or ""),
                        )
                        # WP2：本 turn 生效模型（auto_retry 健康回写归属）。
                        if _model_result.ok and _model_result.effective_model:
                            _turn_effective_model = _model_result.effective_model
                        if not _model_result.ok:
                            send_failed = True
                            _model_failure_class = (
                                "session_budget_exceeded"
                                if _model_result.status == "budget_rejected"
                                else "model_apply_error"
                            )
                            rt_ev.settle(
                                Outcome.FAILED,
                                failure_class=_model_failure_class,
                                detail=(_model_result.reason_detail or "")[:200],
                            )
                            # G43（C18）：装配后、发出前被拒 —— 回执如实
                            # not_sent，零假发送状态。刷新读模型（review P2：
                            # 后续 on_turn_result 的消息摘要不得停留在
                            # assembled）。
                            _turn_receipt_read = (
                                await turn_receipt_lc.mark_not_sent(
                                    turn_id,
                                    reason=(
                                        "model_budget_rejected"
                                        if _model_result.status == "budget_rejected"
                                        else "model_apply_error"
                                    ),
                                    session_id=turn_sid,
                                )
                            ) or _turn_receipt_read
                            yield sse_event("model_status", _model_result.sse_payload(turn_sid, turn_id))
                            yield sse_event("turn_context_receipt", turn_receipt_lc.sse_payload(
                                _turn_receipt_read, session_id=turn_sid,
                                turn_id=turn_id, fallback=_turn_ctx_receipt,
                                status_override="not_sent",
                            ))
                            yield sse_event("task_error", {
                                "task_id": turn_sid,
                                "session_id": turn_sid,
                                "turn_id": turn_id,
                                "error": (
                                    _model_result.reason_detail
                                    or "session model runtime refused this turn"
                                )[:500],
                                "error_class": error_class_for_turn_failure(
                                    _model_failure_class
                                ),
                            })
                            yield sse_event("done", {"session_id": turn_sid})
                            return
                        # model_status 在 prompt 接受后、task_start 之后发射
                        # （保持既有 SSE 首事件契约：task_start 仍是流的首个
                        # 结构事件；model_status 是加性第二事件）。
                        _model_status_pending = _model_result.sse_payload(turn_sid, turn_id)
                        # G36（ADR-0291）：受权附件 → 原生 images（lease 内，
                        # prompt 字节之前；V33 预检**每 turn 执行** —— 撤销
                        # 后的纯文本 turn 同样触发换代，旧 pixels 不随
                        # transcript 续送；逐附件回执向 SSE 披露）。
                        _img_outcome = await self._resolve_turn_images(
                            turn_sid, attachments,
                            turn_id=turn_id, run_id=run_id,
                            bound_message=str(data.get("message") or ""),
                        )
                        if _img_outcome["images"]:
                            data["images"] = _img_outcome["images"]
                        _turn_attachment_receipts.extend(_img_outcome["receipts"])
                        for _receipt in _img_outcome["receipts"]:
                            try:
                                _ev = sse_event("attachment_receipt", {
                                    "session_id": turn_sid,
                                    "turn_id": turn_id,
                                    "attachment": _receipt,
                                })
                                yield _ev
                            except Exception:  # noqa: BLE001 — 披露面绝不阻断
                                pass
                        prompt_resp = await self._rpc.request("prompt", data)
                        # G43：RPC 已返回 —— 记录真实 disposition（started/
                        # queued/handled；handled ≠ provider 消费，queued ≠
                        # 已运行 —— C19/C20 的诚实面）。
                        _turn_receipt_read = await turn_receipt_lc.mark_submitted(
                            turn_id,
                            disposition=str(
                                (prompt_resp or {}).get("disposition") or "started"
                            )[:16],
                            session_id=turn_sid,
                        ) or _turn_receipt_read
                    except PiRpcError as e:
                        logger.error(f"[PiBridge] stream_prompt send failed: {e}")
                        send_failed = True
                        # G43（C21）：RPC 异常 —— 可能已部分启动，诚实 unknown
                        #（绝不复制上一 turn 的成功回执；刷新读模型 —— review P2）。
                        _turn_receipt_read = (
                            await turn_receipt_lc.mark_unknown(
                                turn_id, session_id=turn_sid)
                        ) or _turn_receipt_read
                        yield sse_event("turn_context_receipt", turn_receipt_lc.sse_payload(
                            _turn_receipt_read, session_id=turn_sid,
                            turn_id=turn_id, fallback=_turn_ctx_receipt,
                            status_override="unknown",
                        ))
                        # INV-7 + errors.py 红线：error 事件携带 error_class；文案
                        # 固定短语，原始 PiRpcError 文本只进日志（不内插进 SSE）。
                        # GOAL-20261128-01：vendor 明确拒绝且环里有 models.json
                        # typed 配置诊断 → config_error（确定性、不可重试）。
                        _send_failure_class, _send_failure_text = self._prompt_send_failure(e)
                        yield sse_event("task_error", {
                            "task_id": turn_sid,
                            "session_id": turn_sid,
                            "turn_id": turn_id,
                            "error": _send_failure_text,
                            "error_class": error_class_for_turn_failure(_send_failure_class),
                        })
                        yield sse_event("done", {"session_id": turn_sid})
                        return
                    # ADR-0282：disposition=handled —— 无 agent run，SSE 终态
                    # exactly-once 在此路径收敛（error+done，不等待不可能到达
                    # 的 agent_settled）。观测面拆分说明见上方非流分支注释。
                    if isinstance(prompt_resp, dict) and prompt_resp.get("disposition") == "handled":
                        logger.error(
                            "[PiBridge] stream_prompt disposition=handled (input "
                            "handler consumed the prompt; no agent run started)"
                        )
                        send_failed = True
                        rt_ev.settle(
                            Outcome.FAILED,
                            failure_class="pi_prompt_handled",
                            detail="prompt consumed by an input handler; no agent run started",
                        )
                        # G43（C19）：handled ≠ provider 已收到/已运行 —— 回执
                        # 提交状态 + disposition 如实分列。
                        yield sse_event("turn_context_receipt", turn_receipt_lc.sse_payload(
                            _turn_receipt_read, session_id=turn_sid,
                            turn_id=turn_id, fallback=_turn_ctx_receipt,
                            status_override="submitted",
                        ))
                        yield sse_event("task_error", {
                            "task_id": turn_sid,
                            "session_id": turn_sid,
                            "turn_id": turn_id,
                            "error": (
                                "The agent consumed this message through an input "
                                "handler and no task was started. Please rephrase "
                                "or retry."
                            ),
                            "error_class": error_class_for_turn_failure("pi_prompt_handled"),
                        })
                        yield sse_event("done", {"session_id": turn_sid})
                        return

                    # PI-01（ADR-0286）：prompt 已被 Pi 接收 —— 进入 RUNNING。
                    _phase.transition(TurnPhase.RUNNING, reason="prompt-accepted")

                    # Stream events from Pi. task_start is a bridge-emitted structural
                    # event (not a Pi event), so first_event is NOT marked here — it is
                    # marked on the first REAL Pi event below, so first_event/TTFT-proxy
                    # measures prompt→first-Pi-event, not lock+drain+RPC-send.
                    yield sse_event("task_start", {
                        "task_id": turn_sid,
                        "session_id": turn_sid,
                        "turn_id": turn_id,
                        "agent_runtime": "pi",
                        # PI-06（ADR-0286 D3）：统一三态披露（本事件仅在真
                        # Pi RPC 承载的 turn 上发射 → 恒为 native；fallback
                        # 由 /health.agent_runtime_mode 与降级日志披露）。
                        "runtime_mode": "native",
                    })

                    # G37（WP07）：turn 期模型应用回执（成功路径 —— task_start
                    # 之后的加性事件；失败路径在 prompt 前已 model_status +
                    # task_error + done 提前收口）。
                    if _model_status_pending is not None:
                        yield sse_event("model_status", _model_status_pending)
                        _model_status_pending = None

                    # G43（ADR-0295）：本轮上下文装配回执（task_start 之后的
                    # 加性事件；保持既有 SSE 首事件契约 —— task_start 仍为首
                    # 个结构事件）。payload 有界：digest/计数/disposition，
                    # 无全文/秘密。
                    try:
                        yield sse_event("turn_context_receipt", turn_receipt_lc.sse_payload(
                            _turn_receipt_read, session_id=turn_sid,
                            turn_id=turn_id, fallback=_turn_ctx_receipt,
                        ))
                    except Exception:  # noqa: BLE001 — 披露面绝不阻断
                        pass

                    # G: watch the subprocess death signal alongside the event queue so
                    # a mid-stream Pi crash ends the turn promptly (error + done +
                    # no abort) instead of parking on heartbeat silence for the whole
                    # PI_EVENT_STREAM_TIMEOUT stall budget (default 120s) and then retrying with
                    # duplicate side effects. Bare MagicMock rpc fakes (used by other
                    # test suites) auto-create a MagicMock for ``process_died_event``,
                    # which is not awaitable — fall back to a never-set event so those
                    # fakes degrade to the old heartbeat-only behavior.
                    process_died_event = getattr(self._rpc, "process_died_event", None)
                    if not isinstance(process_died_event, asyncio.Event):
                        process_died_event = asyncio.Event()

                    silence_seconds = 0.0
                    # #982: whole-turn wall-clock budget. The stall budget below only
                    # covers CONTINUOUS silence — a drip-feed event stream (e.g.
                    # tool_execution_start/end pairs every <PI_EVENT_STREAM_TIMEOUT)
                    # could previously keep a dead-looped turn alive forever. Same
                    # env constant as the non-streaming drain (PI_TURN_TOTAL_TIMEOUT).
                    turn_started = time.monotonic()
                    mark_turn_budget_clock(turn_id, turn_started)
                    # 宿主收口安全网的「本回合」判据：provenance.computed_at（UTC）
                    # 不早于此刻的层是本回合新建的。
                    _turn_started_utc = datetime.now(timezone.utc)
                    # "" | "stall" | "total" — distinguishes the two timeout budgets
                    # in the error payload and the failure classification.
                    timeout_reason = ""
                    # audit #820: turn-scoped counters（_turn_tool_steps /
                    # _turn_final_text / _turn_map_product）已随 flags 块
                    # 前置初始化 —— send-failed 早退路径也有诚实缺省值。
                    # PI-04（ADR-0286 D2）：turn 内 toolCallId 终结事件去重集。
                    # dispatch cache 单次消费后，Pi 重复回传同一
                    # tool_execution_end 会走 cache-miss 降级路径补发第二条
                    # step_result —— 首见放行、重复丢弃并计数。有界：超限后
                    # 停止去重（正常 turn 的工具步数远低于该界）。
                    _seen_tool_end_ids: set = set()
                    _tool_end_dedup_overflow = False
                    # G29（WP07）：等待用户的可信等待记账 —— ctx.ui dialog 挂起时
                    # vendor 不发任何事件，连续静默不得误判 stall；整 turn 预算
                    # 按记账额度展宽（总量仍有 PI_INTERACTION_MAX_WAIT_S 帽，
                    # 由交互服务的 deadline 承担）。
                    _wait_accredited_s = 0.0
                    _interaction_service = None
                    try:
                        from app.services.chat.pi_runtime_interaction import (
                            PI_INTERACTION_MAX_WAIT_S as _MAX_USER_WAIT_S,
                            get_interaction_service as _get_isvc,
                        )

                        _interaction_service = _get_isvc()
                    except Exception:  # noqa: BLE001 — 记账面失败 = 不豁免（保守）
                        _MAX_USER_WAIT_S = 900.0
                    get_task = asyncio.ensure_future(self._rpc.events.get())
                    died_task = asyncio.ensure_future(process_died_event.wait())
                    pending = {get_task, died_task}
                    try:
                        while True:
                            done, pending = await asyncio.wait(
                                pending, timeout=PI_HEARTBEAT_INTERVAL,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            _waiting_user = (
                                _interaction_service is not None
                                and _interaction_service.waiting_for_user(turn_id)
                            )
                            if _interaction_service is not None:
                                # G29：冲刷 sink 排队的单向写出（上限拒收等）。
                                await _interaction_service.flush_deferred_writes()
                            if _waiting_user:
                                # 等待用户（或答案已写出待续接）：可信等待，
                                # 不累计 stall；总预算按心跳粒度记账展宽。
                                _wait_accredited_s = min(
                                    _wait_accredited_s + PI_HEARTBEAT_INTERVAL,
                                    _MAX_USER_WAIT_S,
                                )
                                # 惰性过期处理（原生 timeout 到点标记 timed_out）。
                                _interaction_service.expire_due(turn_sid)
                            # #982: the total-budget check runs EVERY iteration, not
                            # only in the silence branch — a steady drip of events
                            # (each resetting silence_seconds) must not exempt a turn
                            # from the whole-turn deadline.
                            if (
                                time.monotonic() - turn_started - _wait_accredited_s
                                >= PI_TURN_TOTAL_TIMEOUT
                            ):
                                timed_out = True
                                timeout_reason = "total"
                                break
                            if died_task in done:
                                # Pi subprocess died mid-stream: the reader's finally
                                # already failed every pending future; end the turn now
                                # (error + done below), no abort RPC needed.
                                process_died = True
                                break
                            if get_task in done:
                                event = get_task.result()
                                silence_seconds = 0.0
                                rt_ev.mark_first_event()
                                # G29（WP03）：真实业务事件到达 = 当前任务在继续
                                # —— answer_written 的交互按证据标 resolved。
                                if _interaction_service is not None:
                                    _evt_type = str(event.get("type") or "")
                                    if _evt_type not in (
                                        "extension_ui_request",
                                        "extension_ui_update",
                                        "extension_ui_fire",
                                    ):
                                        _interaction_service.observe_turn_activity(
                                            turn_id, f"event:{_evt_type}",
                                        )
                                # G37（WP08）：原生 message_end 终态 usage →
                                # 采集器（assistant 主链 + toolResult nested，
                                # 各记一次；账本落盘在 turn 收口 finally）。
                                if _usage_collector is not None:
                                    try:
                                        _usage_collector.observe(event)
                                    except Exception:  # noqa: BLE001 — 记账绝不打断流
                                        logger.debug(
                                            "[PiBridge] usage observe failed turn=%s",
                                            turn_id, exc_info=True,
                                        )
                                # GOAL-20261129-01 WP3：compaction 事件 →
                                # 续作检查点刷新（证据保持；never-raise）。
                                # R1 P1-2：_evt_type 是交互服务门内条件赋值
                                # （门降级为 None 时未绑定）——此处内联读取。
                                if str(event.get("type") or "").startswith("compaction"):
                                    try:
                                        from app.services.chat.continuation_checkpoint import (
                                            observe_compaction_event,
                                        )

                                        await observe_compaction_event(
                                            turn_sid, turn_id, event,
                                        )
                                    except Exception:  # noqa: BLE001
                                        logger.debug(
                                            "[PiBridge] compaction observe failed turn=%s",
                                            turn_id, exc_info=True,
                                        )
                                # ADR-0326（goal P5 WP3）：vendor UsageEntry
                                # → 台账入账 + 检查点刷新（与流式 drain 同款）。
                                if str(event.get("type") or "") == "entry_appended":
                                    try:
                                        from app.services.chat.continuation_checkpoint import (
                                            observe_usage_event,
                                        )

                                        await observe_usage_event(
                                            turn_sid, turn_id, event,
                                        )
                                    except Exception:  # noqa: BLE001
                                        logger.debug(
                                            "[PiBridge] usage checkpoint observe failed turn=%s",
                                            turn_id, exc_info=True,
                                        )
                                # WP2：vendor auto-retry 事件 → attempt 计数 +
                                # 健康表结构化兜底回写（stderr 观测的补强通道；
                                # 传输层断流等无 HTTP 状态的失败不丢信号）。
                                _ar_type = str(event.get("type") or "")
                                if _ar_type == "auto_retry_start":
                                    _provider_retry_attempts += 1
                                    _ar_kind = self.classify_retry_error_text(
                                        str(event.get("errorMessage") or "")
                                    )
                                    _turn_last_failure_kind = _ar_kind
                                    # R1-P2-1：HTTP 状态类失败（429/5xx）已由
                                    # stderr provider-obs 精确通道按 attempt 记
                                    # 一次；本兜底通道只补「无 HTTP 状态信号」
                                    # 的失败（传输断流/超时），同一次真实失败
                                    # 绝不双计健康惩罚。
                                    if _ar_kind not in ("rate_limit", "provider_unavailable"):
                                        self._observe_retry_health(
                                            model=(
                                                _turn_effective_model
                                                or self._last_confirmed_model
                                                or str(getattr(self._rpc, "spawn_model_id", "") or "")
                                            ),
                                            failure_kind=_ar_kind,
                                        )
                                elif _ar_type == "auto_retry_end" and event.get("success"):
                                    self._observe_retry_success(
                                        _turn_effective_model
                                        or self._last_confirmed_model
                                        or str(getattr(self._rpc, "spawn_model_id", "") or "")
                                    )
                                # PI-01（ADR-0286）：tool_execution_start/end 驱动
                                # TOOL_WAIT⇀RUNNING（仅在相应相位起作用）。
                                _phase.observe_tool_event(str(event.get("type") or ""))
                                # ADR-0366（组 B）：工具期限账本开账/销账
                                #（never-raise；重复 end 已由上游去重面挡住，
                                # 账本侧幂等跳过）。
                                _turn_tool_ledger.observe(event)
                                # GOAL-20261201-01（WP03）：组合双源注册
                                # （vendor 内置工具无 HTTP 回调）。
                                _record_composition_event(turn_sid, turn_id, event)
                                # PI-04（ADR-0286 D2）：重复终结事件去重 —— 同一
                                # toolCallId 的 tool_execution_end 首见放行、重复
                                # 丢弃（不再补发降级 step_result、不重复计数）。
                                _duplicate_tool_end = False
                                if event.get("type") == "tool_execution_end":
                                    _tcid = str(event.get("toolCallId") or "")
                                    if _tcid:
                                        if _tcid in _seen_tool_end_ids:
                                            _duplicate_tool_end = True
                                            rt_ev.add_warning(
                                                "duplicate_tool_execution_end",
                                                f"toolCallId={_tcid} 重复终结事件已丢弃",
                                            )
                                            try:
                                                from app.services.chat.pi_surface_metrics import (
                                                    record_duplicate_tool_end,
                                                )
                                                record_duplicate_tool_end(_tcid)
                                            except Exception:  # noqa: BLE001 — 计数绝不阻断
                                                pass
                                            logger.warning(
                                                "[PiBridge] duplicate tool_execution_end "
                                                "dropped turn=%s toolCallId=%s",
                                                turn_id, _tcid,
                                            )
                                        elif len(_seen_tool_end_ids) < 1024:
                                            _seen_tool_end_ids.add(_tcid)
                                        elif not _tool_end_dedup_overflow:
                                            _tool_end_dedup_overflow = True
                                            rt_ev.add_warning(
                                                "tool_end_dedup_overflow",
                                                "去重集超界（1024），后续终结事件不再去重",
                                            )
                                # audit #820: truthful task_complete counters — count
                                # executed tool steps and accumulate the final text
                                # the vendor streams (message.content snapshots).
                                if event.get("type") == "tool_execution_end" and not _duplicate_tool_end:
                                    _turn_tool_steps += 1
                                if event.get("type") == "message_update":
                                    _snap = _extract_text_from_event(event)
                                    if _snap:
                                        _turn_final_text = _snap
                                # ADR-0081：turn 收尾终验 —— 在 task_complete 映射
                                # 之前运行，兜住不经 SessionPlan 的展示类工具与
                                # finalization repair 之后的新 desired state；结果
                                # 经 turn_stats 进入 task_complete 负载（additive），
                                # 并以独立 map_finalization SSE 事件披露给前端
                                # finalizer（视口校验/修复在前端）。
                                _turn_map_product = None
                                if event.get("type") == "agent_settled":
                                    # GOAL-20261201-01（WP06）：组合终态快照
                                    # —— settle 时 vendor 已保证工具全终态；
                                    # 仍 running 的（abort 竞态）诚实标 cancelled，
                                    # 摘要经 turn_stats 进 task_complete 加性键。
                                    try:
                                        from app.services.chat.pi_composition import (
                                            peek_tracker,
                                        )

                                        _comp_t = peek_tracker(turn_sid)
                                        if _comp_t is not None:
                                            _comp_t.mark_cancelled_pending()
                                            _turn_composition_summary = _comp_t.summary()
                                    except Exception:  # noqa: BLE001 — 披露绝不阻断 turn
                                        logger.debug(
                                            "[PiBridge] composition summary failed",
                                            exc_info=True,
                                        )
                                    # 方向 09（ADR-0210）：turn 收口披露管线与
                                    # 非流式 prompt 清洁收口共用 —— 完成度终验
                                    # （final gate）→ WorkflowInstance →
                                    # RuntimeState(turn_settled) → 上下文
                                    # checkpoint → 证据链 USER_OUTPUT + 持久化。
                                    # 幂等门兜底；逐段 never-raise。
                                    # F03：已 abort 的 turn 不在此预跑 clean
                                    # 投影（完成度奖励不属于被中止的 turn）。
                                    if not _TURN_ABORT_SOURCES.get(turn_id):
                                        # 宿主收口安全网：产品已定稿而模型没有调用
                                        # finalize_display 时，按产品绑定层收口（往轮
                                        # 可见层保留）。先于结算投影 —— 完成度终验读到的
                                        # 是收口后的显示态。never-raise。
                                        from app.services.chat.pi_turn_closing import (
                                            settle_display_closing,
                                        )

                                        _turn_host_closing_sse = (
                                            await settle_display_closing(
                                                turn_sid, turn_id,
                                                turn_started_at=_turn_started_utc,
                                            )
                                            or ""
                                        )
                                        # 显式交付兜底：用户点名导出而本回合未签发
                                        # 导出任务时，按章节契约格式签发（收口之后
                                        # —— 导出的是收口后的画面）。never-raise。
                                        from app.services.chat.pi_turn_closing import (
                                            settle_export_delivery,
                                        )

                                        _turn_host_closing_sse += (
                                            await settle_export_delivery(turn_sid, turn_id)
                                            or ""
                                        )
                                        # 方向 3（ADR-0222）：澄清 envelope 先于
                                        # settle 投影计算 + 章节 pending 章——goal
                                        # evaluator / refusal 谓词读到的是同一份
                                        # "本 turn 提出了澄清"事实。实现拆分至
                                        # pi_turn_clarification（never-raise）。
                                        from app.services.chat.pi_turn_clarification import (
                                            collect_settlement_clarification,
                                        )
                                        _turn_clarification = (
                                            await collect_settlement_clarification(
                                                turn_sid, turn_id,
                                            )
                                        )
                                        # ADR-0223：settle 效果序收口 harness_kernel
                                        # （host-neutral coordinator，Pi/legacy 共用
                                        # 同一实现；settle_turn_projections 契约面
                                        # 保留但此处直调 kernel 主路径）。
                                        from app.services.harness_kernel import (
                                            run_settle_effects,
                                        )
                                        _, _turn_map_product = await run_settle_effects(
                                            turn_sid, turn_id, "clean",
                                            reason="turn_settled",
                                        )
                                        _projections_settled = True
                                if event.get("type") == "agent_settled" and (
                                    not _turn_final_text.strip()
                                    and not _turn_user_visible_stream
                                    and _turn_clarification is None
                                ):
                                    # D04：没有任何用户可见正文（reasoning 不计）却
                                    # task_complete，会让客户端只看到一个空白成功泡。
                                    # 终止事件必须由下面的 empty_result task_error 承担；
                                    # 地图完成态/宿主收口 disclosure 仍照常下发。
                                    empty_completion = True
                                    sse = None
                                else:
                                    sse = "" if _duplicate_tool_end else map_event_to_sse(
                                        event,
                                        turn_sid,
                                        cache_lookup=lookup_result,
                                        turn_stats=lambda: {
                                            "tool_step_count": _turn_tool_steps,
                                            "final_text": _turn_final_text,
                                            "map_product": _turn_map_product,
                                            "composition_summary": _turn_composition_summary,
                                        },
                                        text_gate=_turn_text_gate,
                                    )
                                if sse and "event: token" in sse:
                                    for _line in sse.splitlines():
                                        if not _line.startswith("data: "):
                                            continue
                                        try:
                                            _token_payload = json.loads(_line[len("data: "):])
                                        except (TypeError, ValueError):
                                            continue
                                        if (
                                            _token_payload.get("is_reasoning") is False
                                            and str(_token_payload.get("content") or "").strip()
                                        ):
                                            _turn_user_visible_stream = True
                                            break
                                if event.get("type") == "agent_settled" and (
                                    _turn_text_gate.dropped_narration
                                    or _turn_text_gate.dropped_header
                                ):
                                    logger.info(
                                        "[PiBridge][text-gate] session=%s turn=%s "
                                        "narration_dropped=%d header_dropped=%d released=%d",
                                        turn_sid, turn_id,
                                        _turn_text_gate.dropped_narration,
                                        _turn_text_gate.dropped_header,
                                        _turn_text_gate.released,
                                    )
                                # V3: 给原始 SSE 事件记录补 turn/run correlation（显式透传）。
                                # B-8: record against THIS turn's session harness, not the
                                # module-global "most recently created" harness — otherwise
                                # two interleaved sessions misattribute one session's events
                                # to the other (record_sse_event stamps self.session_id).
                                turn_harness = _get_session_harness(turn_sid)
                                if turn_harness is not None:
                                    turn_harness.record_sse_event({
                                        **event, "run_id": run_id, "turn_id": turn_id,
                                    })
                                if event.get("type") == "tool_execution_end" and not _duplicate_tool_end:
                                    extra_plan = take_session_plan_sse(
                                        str(event.get("toolCallId") or ""), turn_sid,
                                    )
                                    if extra_plan:
                                        sse = (sse or "") + extra_plan
                                if sse:
                                    rt_ev.inc_sse_event()
                                    if event.get("type") == "agent_settled" and _turn_host_closing_sse:
                                        # 宿主签发的收口 / 交付 step_result 必须先于
                                        # task_complete 下发：它们在落定时创建，DUP-1
                                        # 事件号小于 task_complete —— 排在其后会让
                                        # 线上事件号倒序，被前端的断线重连去重当作
                                        # 重放旧事件丢弃（视觉闭环 QA Case 5 r8 实测：
                                        # 宿主签发的导出命令到了前端却没被执行）。
                                        _turn_host_closing_yielded = True
                                        yield _inject_turn_id(_turn_host_closing_sse, turn_id)
                                    # V3: step_result 负载加 additive turn_id 字段（前端 ack 时
                                    # 通过 correlation 回传，闭环才完整）。
                                    yield _inject_turn_id(sse, turn_id)
                                if event.get("type") == "agent_end":
                                    # #855: agent_end is NOT final — willRetry=true
                                    # precedes a vendor auto-retry, and even
                                    # willRetry=false may be followed by a compaction
                                    # or queued-message continuation run. Stash the
                                    # authoritative final text only from a
                                    # non-retrying agent_end (audit #818/#816); the
                                    # stream ends on agent_settled below, matching
                                    # vendor RpcClient.waitForIdle. task_complete is
                                    # emitted by the mapper on agent_settled.
                                    if not event.get("willRetry"):
                                        _end_text = _extract_text_from_event(event)
                                        if _end_text:
                                            _turn_final_text = _end_text
                                elif event.get("type") == "agent_settled":
                                    if _turn_host_closing_sse and not _turn_host_closing_yielded:
                                        # 映射器没有产出 task_complete 时的兜底下发。
                                        yield _inject_turn_id(_turn_host_closing_sse, turn_id)
                                    if _turn_map_product is not None:
                                        yield sse_event(
                                            "map_finalization", _turn_map_product
                                        )
                                    # 方向 3（ADR-0222）：blocking 澄清 envelope 在
                                    # task_complete 之后、终态 done 之前发射（前端
                                    # 在本轮流内拿到可交互卡片；reconnect 由
                                    # TurnResumeRegistry ring 重放）。suppression
                                    # 已在 collect 阶段判定（context 未变不重发）。
                                    if _turn_clarification is not None:
                                        yield _inject_turn_id(
                                            sse_event(
                                                "clarification",
                                                _turn_clarification.model_dump(),
                                            ),
                                            turn_id,
                                        )
                                    if empty_completion:
                                        rt_ev.inc_sse_event()
                                        _empty_progress = _turn_tool_ledger.snapshot()
                                        if _empty_progress.get("executed_count") or _empty_progress.get("open"):
                                            # ADR-0366（组 B / QA-25「空响应/预算暴毙」）：
                                            # 工具链烧掉回合预算后 vendor 空正文 settle
                                            # —— typed 预算耗尽 + 已执行工具进展 +
                                            # 可操作提示，禁止无证据的「空响应」话术。
                                            try:
                                                from app.services.chat.pi_runtime_audit import (
                                                    record_pi_runtime_audit_event,
                                                )

                                                record_pi_runtime_audit_event(
                                                    "turn_empty_settled_with_progress",
                                                    session_id=turn_sid, turn_id=turn_id,
                                                    detail={
                                                        "executed_count": _empty_progress.get("executed_count", 0),
                                                        "open_count": len(_empty_progress.get("open", [])),
                                                        "elapsed_ms": _empty_progress.get("elapsed_ms", 0),
                                                    },
                                                )
                                            except Exception:  # noqa: BLE001 — 审计绝不阻断
                                                logger.debug("[PiBridge] empty-settle audit failed",
                                                             exc_info=True)
                                            yield sse_event("task_error", {
                                                "task_id": turn_sid,
                                                "session_id": turn_sid,
                                                "turn_id": turn_id,
                                                "run_id": run_id,
                                                "error": (
                                                    f"回合预算耗尽：本轮已执行 "
                                                    f"{_empty_progress.get('executed_count', 0)} 个工具调用"
                                                    f"（在途 {len(_empty_progress.get('open', []))} 个）"
                                                    "但模型未产出可见正文。请缩小任务范围或拆分为多轮后重试；"
                                                    "已执行进展见 tool_progress 字段。"
                                                ),
                                                "error_class": error_class_for_turn_failure("pi_turn_budget"),
                                                "tool_progress": _empty_progress,
                                                "budget_s": int(PI_TURN_TOTAL_TIMEOUT),
                                            })
                                        else:
                                            yield sse_event("task_error", {
                                                "task_id": turn_sid,
                                                "session_id": turn_sid,
                                                "turn_id": turn_id,
                                                "run_id": run_id,
                                                "error": "模型返回了空响应，请重试。",
                                                "error_class": error_class_for_turn_failure("empty_result"),
                                            })
                                    break
                                # Re-arm the queue waiter for the next event; the
                                # completed waiter task is dropped from `pending` by
                                # the next asyncio.wait round.
                                get_task = asyncio.ensure_future(self._rpc.events.get())
                                pending.add(get_task)
                            else:
                                # Neither an event nor a death within one heartbeat
                                # interval -> accumulate silence, keepalive.
                                if _waiting_user:
                                    # G29（WP07）：等待用户是可观察宿主状态，不是
                                    # 工具停滞 —— 心跳继续，stall 不累计（等待总量
                                    # 由交互 deadline 与 _wait_accredited_s 帽约束）。
                                    yield ": keepalive\n\n"
                                    continue
                                silence_seconds += PI_HEARTBEAT_INTERVAL
                                if silence_seconds >= PI_EVENT_STREAM_TIMEOUT:
                                    # True stall: no Pi event for the whole stall budget.
                                    timed_out = True
                                    timeout_reason = "stall"
                                    break
                                # Keepalive: an SSE comment line (``: ...``) is ignored by
                                # the client parser and never enters chat history or the
                                # LLM context, but it produces bytes on the wire so proxies
                                # and browsers see activity and don't drop the connection.
                                # ADR-0366（组 B）：有在途工具时 keepalive 携带工具
                                # 运行上下文（进展保活——重 execute_python 链期间
                                # 客户端能看到存活证据，注释行不进气泡/历史）。
                                _ka_open_secs = _turn_tool_ledger.open_tool_seconds()
                                if _ka_open_secs > 0:
                                    _ka_names = "/".join(
                                        _turn_tool_ledger.open_tool_names())[:80]
                                    yield (
                                        f": keepalive (tool={_ka_names} "
                                        f"running={int(_ka_open_secs)}s)\n\n"
                                    )
                                else:
                                    yield ": keepalive\n\n"
                    finally:
                        # G: cancel the parked wait tasks so no queue-get / death-wait
                        # task outlives the turn; await their completion so nothing
                        # lingers past loop teardown. Also covers generator
                        # cancellation (client disconnect) mid-await.
                        for task in pending:
                            task.cancel()
                        if pending:
                            await asyncio.gather(*pending, return_exceptions=True)

                    if timed_out:
                        # INV-7：错误事件携带 error_class（settle seam 同款
                        # failure_class 词表经 error_taxonomy 统一映射）。
                        # ADR-0366（组 B）：预算/停滞终态额外携带已执行工具
                        # 进展（tool_progress）与预算事实，附审计事件。
                        _timeout_progress = _turn_tool_ledger.snapshot()
                        try:
                            from app.services.chat.pi_runtime_audit import (
                                record_pi_runtime_audit_event,
                            )

                            record_pi_runtime_audit_event(
                                "turn_budget_exhausted"
                                if timeout_reason == "total"
                                else "turn_stall_exhausted",
                                session_id=turn_sid, turn_id=turn_id,
                                detail={
                                    "executed_count": _timeout_progress.get("executed_count", 0),
                                    "open_count": len(_timeout_progress.get("open", [])),
                                    "elapsed_ms": _timeout_progress.get("elapsed_ms", 0),
                                    "reason": timeout_reason,
                                },
                            )
                        except Exception:  # noqa: BLE001 — 审计绝不阻断
                            logger.debug("[PiBridge] timeout audit failed", exc_info=True)
                        if timeout_reason == "total":
                            yield sse_event("error", {
                                "session_id": turn_sid, "turn_id": turn_id, "run_id": run_id,
                                "error": (
                                    f"Pi agent turn exceeded the total budget of "
                                    f"{int(PI_TURN_TOTAL_TIMEOUT)}s — events were still "
                                    "flowing but the whole turn ran too long. The turn "
                                    "has been aborted; please retry with a narrower request. "
                                    f"Tools executed this turn: "
                                    f"{_timeout_progress.get('executed_count', 0)} "
                                    f"(open: {len(_timeout_progress.get('open', []))}) — "
                                    "see tool_progress."
                                ),
                                "error_class": error_class_for_turn_failure("pi_turn_budget"),
                                "tool_progress": _timeout_progress,
                                "budget_s": int(PI_TURN_TOTAL_TIMEOUT),
                                "elapsed_s": int(_timeout_progress.get("elapsed_ms", 0) / 1000),
                            })
                        else:
                            yield sse_event("error", {
                                "session_id": turn_sid, "turn_id": turn_id, "run_id": run_id,
                                "error": f"Pi agent stalled — no events for {int(PI_EVENT_STREAM_TIMEOUT)}s. The agent may be stuck; please retry. Tools executed this turn: {_timeout_progress.get('executed_count', 0)} — see tool_progress.",
                                "error_class": error_class_for_turn_failure("pi_stall"),
                                "tool_progress": _timeout_progress,
                                "stall_budget_s": int(PI_EVENT_STREAM_TIMEOUT),
                            })
                    if process_died:
                        yield sse_event("error", {
                            "session_id": turn_sid, "turn_id": turn_id, "run_id": run_id,
                            "error": "Pi agent process exited unexpectedly mid-stream. The agent's tools may have run partially; please retry.",
                            "error_class": error_class_for_turn_failure("pi_process_died"),
                        })

                    yield sse_event("done", {"session_id": turn_sid})
                except Exception as exc:
                    # F03（P1 修复）：stream 路径的未分类异常此前直接穿透到
                    # finally 且 flags 全 False —— 崩溃 turn 被结算成
                    # completed。置位后 re-raise，单结算 seam 记 failed。
                    unclassified_error = True
                    _error_detail = str(exc)[:200]
                    raise
                except (asyncio.CancelledError, GeneratorExit):
                    # Client disconnected (page close / new send / session switch /
                    # network drop). Re-raise after flagging so the finally sends the
                    # abort RPC — otherwise Pi keeps running against an abandoned turn.
                    cancelled = True
                    _phase.transition(TurnPhase.CANCELLING, reason="client-disconnect")
                    raise
                finally:
                    if process_died:
                        # G: the Pi subprocess is dead — the reader's finally already
                        # failed every pending future, so an abort RPC would only
                        # raise 'Pi process not started' (duplicate of the fast-fail).
                        # Still ignite the turn's cancellation token so in-flight
                        # HTTP-callback tool dispatches (bound via use_token) stop at
                        # their next checkpoint() instead of running to completion
                        # against a dead turn.
                        logger.error(
                            "[PiBridge] Pi subprocess exited mid-stream (turn=%s); "
                            "skipping abort RPC (reader already failed pending futures)",
                            turn_sid,
                        )
                        # V5-B: cancel THIS turn's token (session-table
                        # accurate under a pool), not the global slot.
                        if _turn_token is not None:
                            _turn_token.cancel("pi process exited unexpectedly")
                    elif cancelled or timed_out or send_failed:
                        # Tell Pi to stop generating tokens / executing tools. F10:
                        # this now covers the stall-timeout path too — previously a
                        # stalled turn yielded error+done and returned WITHOUT the
                        # abort RPC, so Pi kept executing tools (up to the 300s RPC
                        # timeout) and a user retry duplicated side effects.
                        # B-6: ``send_failed`` (the prompt RPC raised) must also
                        # abort — Pi may already have started executing the prompt
                        # and its tools, so without the abort a retry duplicates the
                        # side effects (same class of bug F10 fixed for the stall).
                        try:
                            await asyncio.wait_for(
                                asyncio.shield(self._abort_on_disconnect(turn_sid)),
                                timeout=5.0,
                            )
                        except (asyncio.TimeoutError, asyncio.CancelledError):
                            pass
                        except Exception as e:  # noqa: BLE001
                            logger.warning("[PiBridge] abort-on-disconnect failed (turn=%s): %s", turn_sid, e)
                    # Drain any leftover events so a timeout/disconnect doesn't poison
                    # the next turn. (On a normal agent_settled the queue is already
                    # empty; this is a no-op there.)
                    await self._drain_remaining_turn_events()
                    # G29（WP10）：turn teardown —— 该 turn 仍 pending/待观察的
                    # 交互一律失效（旧卡片终止，绝不把旧回答注入后继 turn）。
                    try:
                        from app.services.chat.pi_runtime_interaction import (
                            get_interaction_service as _gis,
                        )

                        _invalidated = _gis().invalidate_turn(
                            turn_sid, turn_id, "turn-teardown",
                        )
                        if _invalidated:
                            logger.info(
                                "[PiBridge] invalidated %d pending interaction(s) "
                                "at turn teardown (turn=%s)",
                                _invalidated, turn_id,
                            )
                    except Exception:  # noqa: BLE001 — 失效面绝不阻断 teardown
                        logger.debug(
                            "[PiBridge] interaction invalidate at teardown failed",
                            exc_info=True,
                        )
                    # NB: _drain_remaining_turn_events contains no suspension
                    # points (get_nowait loop only), so a re-delivered
                    # cancellation cannot interrupt it mid-cleanup (#1108).
                    # Turn-end cleanup: drop this turn's dedup sets (incl. the "" bucket
                    # where sessionId-less Pi dispatches land) and orphaned dispatch
                    # results (written by the HTTP callback, never consumed after a
                    # disconnect). Without this they accumulate across sessions.
                    _cleanup_turn_state(turn_sid)
                    # G37（WP07/WP08）：turn 运行回执 + usage 账本收口（幂等
                    # 落盘；所有退出路径 —— clean/超时/取消/断连/应用失败 ——
                    # 都经过此处一次）。落盘失败 → complete=False → 面
                    # incomplete（M32），绝不伪造零值。
                    if _model_result is not None and _usage_collector is not None:
                        self._persist_turn_runtime_receipt(
                            _model_result, collector=_usage_collector,
                            provider_retry_attempts=_provider_retry_attempts,
                            last_provider_failure_kind=_turn_last_failure_kind,
                        )
                    # Clear the active-turn markers AFTER the abort above (abort reads
                    # them to cancel the token) and before releasing the lock.
                    self._active_turn_sid = None
                    if self._current_turn is not None and self._current_turn.turn_id == turn_id:
                        self._current_turn = None
                    # F03（ADR-0259-f03 D1）：单结算 seam —— abort 来源消费、
                    # 拒答降级、outcome-aware 投影（error/cancel/abort 也收口）、
                    # kernel end_turn 与 tracker 结算全部收敛于这一处，与
                    # non-stream prompt 共用同一实现。必须在释放 turn lease
                    # 之前（review S1：并发下一 turn 的 begin_turn 不得看到
                    # 本 turn 仍 running）。shield + 预算 + 吞异常在 seam 内。
                    _hk_status = ""
                    if turn_sid:
                        _hk_status = await self._settle_turn_outcome(
                            session_id=turn_sid,
                            turn_id=turn_id,
                            tracker_task_id=tracker_task_id,
                            cancelled=cancelled,
                            timed_out=timed_out,
                            send_failed=send_failed,
                            process_died=process_died,
                            error=unclassified_error,
                            empty_completion=empty_completion,
                            error_detail=_error_detail,
                            timeout_reason=timeout_reason,
                            projections_settled=_projections_settled,
                            phase=_phase,
                        )
                    # #1108 INV-P4: release the lease BEFORE the unregister
                    # await — the release is synchronous (uncancellable) and
                    # the unregister is shielded best-effort, so a re-delivered
                    # CancelledError during Redis I/O can no longer skip the
                    # release and hang every session on the singleton bridge.
                    self._release_turn_lease(lease)
                    await self._drain_control_rpcs()
                    await self._safe_unregister_active_pi_turn(turn_sid, turn_id, lease=lease)
                    # Runtime observability: settle turn outcome from the SAME
                    # status the seam recorded（F03：诊断面与权威终态不再各有
                    # 各的判断 —— abort/未分类异常此前在此显示 SUCCEEDED）。
                    # review P3-6：aborted 终态的 failure_class 统一为
                    # ``pi_aborted``（seam 的 TurnSettleOutcome 侧保留更细的
                    # ``pi_abort_<source>`` —— 单一定义点在 _ABORT_SOURCE_STATUS）。
                    if _hk_status == "cancelled":
                        rt_ev.settle(Outcome.CANCELLED)
                    elif _hk_status in ("failed", "aborted", "interrupted"):
                        if _hk_status == "interrupted":
                            failure_class = "pi_settle_interrupted"
                        elif timed_out:
                            # #982: distinguish whole-turn budget exhaustion from a
                            # heartbeat stall in the failure classification.
                            failure_class = (
                                "pi_turn_budget" if timeout_reason == "total" else "pi_stall"
                            )
                        elif process_died:
                            failure_class = "pi_process_died"
                        elif send_failed:
                            failure_class = "pi_send_error"
                        elif empty_completion:
                            failure_class = "empty_result"
                        elif unclassified_error:
                            failure_class = "pi_unclassified_error"
                        elif _hk_status == "aborted":
                            failure_class = "pi_aborted"
                        else:
                            failure_class = "pi_turn_error"
                        rt_ev.settle(Outcome.FAILED, failure_class=failure_class)
                    else:
                        rt_ev.settle(Outcome.SUCCEEDED)
                    rt_ev.mark_ended()
                    _turn_summary = emit_turn_summary(rt_ev)
                    # PI-08（ADR-0286 D4）：TTFT 进进程级聚合（有界窗口）。
                    try:
                        from app.services.chat.pi_surface_metrics import record_timing

                        _fe = (_turn_summary or {}).get("timing_ms", {}).get("first_event")
                        if _fe is not None:
                            record_timing("ttft_ms", _fe)
                    except Exception:  # noqa: BLE001 — 聚合绝不阻断收口
                        pass
                    # R10（ADR-0256）：env-gated 轨迹录制（默认关闸 no-op；
                    # never-raises；只读收集本 turn 的 chain/summary/product
                    # 打包为离线重放 artifact）。记录面绝不阻断 settle。
                    try:
                        from app.lib.harness.replay.recorder import (
                            maybe_record_turn,
                        )
                        maybe_record_turn(
                            session_id=turn_sid,
                            turn_id=turn_id,
                            final_text=_turn_final_text,
                            map_product=(
                                _turn_map_product
                                if isinstance(_turn_map_product, dict)
                                else None
                            ),
                        )
                    except Exception:  # noqa: BLE001 — 记录面绝不阻断 settle
                        pass
                    TURN_EVIDENCE.remove(turn_id)
                    # G43（ADR-0295）：turn 终态独立入账（completed/failed/
                    # cancelled 与提交状态正交；进程死亡补 unknown —— 单调
                    # 状态机不会改写已确证的 submitted/not_sent）。
                    try:
                        await turn_receipt_lc.mark_turn_outcome(
                            turn_id,
                            outcome=await turn_receipt_lc.outcome_for_rt_ev(
                                rt_ev.outcome.outcome if rt_ev.outcome else Outcome.FAILED
                            ),
                        )
                        if process_died:
                            await turn_receipt_lc.mark_unknown(turn_id)
                    except Exception:  # noqa: BLE001 — 回执面绝不阻断收口
                        pass
                    # F03：tracker 结算已收敛进单结算 seam（kernel end_turn
                    # 同一实现；cancelled→cancel、failed/aborted/interrupted→fail、其余
                    # →complete），此处不再重复第二份 finally 记账。
                    # audit #818: surface the turn's final transcript state to the
                    # route (persistence parity with the legacy path). Best-effort —
                    # a sink failure must never mask the stream outcome.
                    if on_turn_result is not None:
                        try:
                            _res = {
                                "session_id": turn_sid,
                                "turn_id": turn_id,
                                "final_text": _turn_final_text,
                                "completed": rt_ev.outcome.outcome == Outcome.SUCCEEDED,
                                # G36（ADR-0291）：逐附件送模回执（含拒绝
                                # reason；路由据此持久化真实 status）。
                                "attachment_receipts": list(_turn_attachment_receipts),
                                # G43（ADR-0295）：本轮上下文回执（路由把摘要
                                # 关联到用户消息；turn_outcome 独立入账）。
                                "turn_receipt": turn_receipt_lc.sse_payload(
                                    _turn_receipt_read, session_id=turn_sid,
                                    turn_id=turn_id, fallback=_turn_ctx_receipt,
                                ),
                            }
                            _r = on_turn_result(_res)
                            if asyncio.iscoroutine(_r):
                                await _r
                        except Exception as e:  # noqa: BLE001
                            logger.warning(
                                "[PiBridge] on_turn_result sink failed (turn=%s): %s", turn_id, e
                            )
            finally:
                # #1108 INV-P1: backstop — whatever happened above
                # (including a cancellation delivered inside the inner
                # finally before its own release), the lease is released
                # here exactly once. Owner-checked, so a stale lease from a
                # long-gone turn can never release the CURRENT turn's lock.
                if self._current_turn is None or self._current_turn.turn_id == turn_id:
                    self._active_turn_sid = None
                if self._current_turn is not None and self._current_turn.turn_id == turn_id:
                    self._current_turn = None
                self._release_turn_lease(lease)
                # INV-P3 corollary (review V5-B-3): a cancellation delivered
                # while ``register_active_pi_turn`` awaits its Redis I/O
                # propagates out BEFORE the inner finally ever runs — but the
                # session table entry was already written synchronously, so
                # without this backstop the ghost entry (and its
                # eviction-protection) leaks until process restart. The call
                # is turn-id-checked (no-op for a successor's entry) and
                # idempotent on the normal path where the inner finally
                # already unregistered.
                await self._drain_control_rpcs()
                await self._safe_unregister_active_pi_turn(turn_sid, turn_id, lease=lease)
                TURN_EVIDENCE.remove(turn_id)
                # #2328 / F-RT-01: after the lease is released, a successor
                # turn in this session may already be the table entry. Do not
                # wipe its dispatch cache / executed set / receipts.
                _cleanup_turn_state_if_current(turn_sid, turn_id)



# Global bridge instance
_pi_bridge: Optional[PiBridge] = None


async def get_pi_bridge(
    extension_paths: Optional[list[str]] = None,
    session_id: Optional[str] = None,
) -> PiBridge:
    """Return the bridge that should run a turn (V5-B pool-aware).

    ``PI_BRIDGE_POOL_SIZE`` (default 1) controls how many Pi subprocesses the
    process hosts. With the default of 1 this is the historical singleton —
    byte-identical behavior. With N>1, sessions get STABLE AFFINITY
    (hash(session_id) % N) so a session's turns stay strictly ordered on its
    worker while different sessions can execute in parallel on different
    subprocesses. Omitting ``session_id`` returns worker 0 (management paths:
    health, abort-all, respawn).
    """
    pool = await _ensure_bridge_pool(extension_paths)
    if session_id:
        return pool.bridge_for_session(session_id)
    return pool.bridges[0]


class PiBridgePool:
    """Bounded set of PiBridge workers with session-affinity routing (V5-B).

    Why affinity instead of a shared queue: the vendor Pi subprocess processes
    one prompt at a time and all turn events land on that worker's own queue —
    events are not routable across workers. Affinity preserves per-session
    ordering (A1 → A2 on the same worker) while disjoint sessions genuinely
    parallelize across subprocesses. All cross-worker coordination (active
    turn identity, abort routing, dispatch callbacks) goes through the
    session-keyed ``_active_turns`` table, which is worker-agnostic by design.
    """

    def __init__(self, bridges: list[PiBridge]) -> None:
        self.bridges = bridges

    @property
    def size(self) -> int:
        return len(self.bridges)

    def bridge_for_session(self, session_id: str) -> PiBridge:
        if len(self.bridges) == 1:
            return self.bridges[0]
        # Stable affinity: hashlib (not hash()) so routing is deterministic
        # across process restarts despite PYTHONHASHSEED. MD5 is fine here —
        # it is a routing bucket, not a security primitive.
        idx = int(
            hashlib.md5(session_id.encode("utf-8"), usedforsecurity=False).hexdigest(),
            16,
        ) % len(self.bridges)
        return self.bridges[idx]


_bridge_pool: Optional[PiBridgePool] = None
# Serializes lazy pool creation so two concurrent first-callers cannot each
# spawn a full set of workers (the loser's subprocesses would leak, running
# and unreferenced). Lifespan is the only production caller today; the lock
# makes the seam safe for future per-request lazy acquisition.
_bridge_pool_init_lock = asyncio.Lock()


def get_bridge_pool() -> Optional[PiBridgePool]:
    """Return the existing pool WITHOUT creating one (None if not started).

    Production turn routing resolves through this: a pool only exists after
    the lifespan started it, so test seams that inject a mock
    ``chat.pi_bridge`` never trigger subprocess creation here.
    """
    return _bridge_pool


async def _ensure_bridge_pool(extension_paths: Optional[list[str]] = None) -> PiBridgePool:
    """Create the pool lazily; start only the workers a pool size requires."""
    global _bridge_pool, _pi_bridge
    if _bridge_pool is not None:
        return _bridge_pool
    async with _bridge_pool_init_lock:
        if _bridge_pool is not None:  # double-check under the init lock
            return _bridge_pool
        size = bridge_pool_size()
        bridges: list[PiBridge] = []
        try:
            for _ in range(size):
                bridge = PiBridge(extension_paths=extension_paths or [])
                await bridge.start()
                bridges.append(bridge)
        except Exception:
            for b in bridges:
                try:
                    await b.stop()
                except Exception:  # noqa: BLE001
                    pass
            raise
        _bridge_pool = PiBridgePool(bridges)
        _pi_bridge = bridges[0]  # legacy singleton alias (worker 0)
        return _bridge_pool


async def shutdown_pi_bridge() -> None:
    """Shutdown the global Pi bridge instance (or every pool worker)."""
    global _pi_bridge, _bridge_pool
    if _bridge_pool is not None:
        for bridge in _bridge_pool.bridges:
            try:
                await bridge.stop()
            except Exception:  # noqa: BLE001 — best-effort shutdown
                pass
        _bridge_pool = None
        _pi_bridge = None


# Keep the historical public bridge import stable after extracting the gateway.
from app.services.chat.pi_swarm_bridge import SwarmBridge  # noqa: E402,F401


def get_swarm_bridge(session_id: str) -> SwarmBridge:
    """Build the session-scoped protected Swarm gateway."""
    return SwarmBridge(session_id)
