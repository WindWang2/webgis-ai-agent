"""ChatExecutionEngine - 核心 Agent 对话与流式响应执行引擎。

深入封装会话状态 LRU 缓存、按 session_id 并发锁、LLM Token 流式推送、
工具循环重试、上下文组装及 SSE 事件格式化。
"""
import asyncio
import contextlib
import json
import logging
import os
import re
import time
import uuid
from typing import AsyncGenerator, Optional, Any, Self, TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.tool_catalog import ToolCatalog

from app.core.config import settings
from app.lib.cancellation import OperationCancelled
from app.tools.registry import ToolRegistry
from app.services.task_tracker import TaskStatus, TaskTracker
from app.services.session_data import session_data_manager
from app.services.distributed_lock import NoOpSessionLock, session_lock
from app.services.harness_kernel.legacy_adapter import (
    bind_engine_lock as legacy_bind_engine_lock,
    unbind_engine_lock as legacy_unbind_engine_lock,
)
from app.services.chat.turn_guards import (  # Review F2/F11/F12 回合守卫
    _fenced_xml_tool_results, _parent_holds_session_lock, _set_llm_provider_hint,
    _turn_budget_exhausted_cancel, _wave_wait_timeout, _xml_tool_calls_allowed,
)

from app.services.ws_service import broadcast_ws_event
from app.tools._utils import async_db_session
from app.services.history_service_async import AsyncHistoryService
from app.utils.sse import SSEBatcher, sse_event

# H03：chat 域事件 typed 出口（载荷形状单一事实源）
from app.services.chat.sse_contracts import TurnEventEmitter
from app.services.chat.stream_turn_context import (  # noqa: F401 — 棘轮拆分回导（见该模块尾注）
    StreamTurnContext,
    _AcquiredLock,
    _stream_with_token_keepalive,
)
from app.services.chat import turn_registration as _turn_reg

from app.services.chat.llm_client import (
    LLMConfig,
    ProviderStreamTruncated,
    LRUCache,
    call_llm,
    call_llm_stream,
    parse_minimax_xml_tool_calls as _parse_minimax_xml_tool_calls,
)
# E-8（#899）：HonestTurnFailure 族与失败分类拆分至 turn_recovery
#（纯函数职责；此处 re-export 保持既有 import/方法调用兼容）。
from app.services.chat.turn_recovery import (  # noqa: F401
    HonestTurnFailure,
    EmptyCompletionError,
    MaxRoundsExhaustedError,
    NoProgressError,
    TurnTimeoutError,
    classify_failure as _classify_failure_impl,
    recovery_from_outcome as _recovery_from_outcome,
)

# H03：跨 Pi/legacy 统一错误词表（error_class additive 单一映射表）
from app.services.chat.error_taxonomy import (
    error_class_for_tool_failure, error_class_for_turn_failure,
)

from app.services.chat.prompt import (
    SYSTEM_PROMPT,
    construct_self_healing_message as _construct_self_healing_message,
)
from app.services.chat.no_progress import (
    next_no_progress_streak,
    no_progress_should_stop,
    no_progress_threshold as _no_progress_threshold,
)
from app.services.chat.context_builder import (
    build_map_state_summary as _build_map_state_summary,
    format_layer_lines as _format_layer_lines,
    build_last_analysis_context as _build_last_analysis_context,
)
from app.services.tool_dispatch_service import (
    ToolDispatchResult,
    ToolDispatchService,
    is_suspicious_result as _is_suspicious_result_fn,
)
from app.services.chat.tool_pipeline import ToolExecutionPipeline, ToolExecutionResult
from app.lib.runtime import context as rt_ctx
from app.lib.runtime.evidence import (
    Outcome,
    TurnEvidence,
    TURN_EVIDENCE,
    bind_turn_evidence,
    current_turn_evidence,
    emit_turn_summary,
)
from app.utils.best_effort import best_effort

logger = logging.getLogger(__name__)

# ── #409: legacy engine token-stream heartbeat ───────────────────────────────
# The provider read timeout (llm_client.call_llm_stream) is 180s — far longer
# than the ~60s idle timeout of the SSE proxies in front of the API. A
# silently stalled provider therefore used to hang the turn with no output
# until the proxy killed the connection, discarding the partial answer.
# `_stream_with_token_keepalive`（本体驻 stream_turn_context，S3/Wave G
# 债务棘轮拆分）wraps the provider iteration so a keep_alive event is
# emitted after `_LLM_TOKEN_KEEPALIVE_S` of silence WITHOUT cancelling the
# provider stream: ``asyncio.wait_for`` on ``__anext__`` would cancel the
# httpx read and destroy the stream, so the provider generator runs in its
# own pump task and only the queue wait is timed.
_LLM_TOKEN_KEEPALIVE_S = 15.0

# ── #435: planner-phase heartbeat ─────────────────────────────────────────────
# The planning turn makes a NON-streaming LLM call (llm_client flat 120s
# timeout). Between the task_start event and the first token/tool event the
# stream used to be fully silent — idle-timeout proxies (~30-60s) reset such
# connections and the resume path reconnect-looped until the planner
# returned. #409 covered the token stream (15s pump) and the parallel tool
# wave (5s pump); this budget covers the planner await. 10s keeps several
# heartbeats under any plausible proxy idle timeout while staying far below
# the 120s planner ceiling.
_PLANNER_KEEPALIVE_S = 10.0


# （E-8/#899 拆分回迁）回合取消结算/计划 ref 判定/空补全谓词是引擎
# 内部原语，保留在引擎模块：
def _settle_cancel() -> None:
    """Mark the live turn's outcome CANCELLED on a cooperative cancel.

    The legacy round loops return a normal "任务已取消" dict on cancel (not an
    exception), so without this the outer turn would settle SUCCEEDED — the
    exact "error counted as success" failure this PR prevents. No-op when no
    turn evidence is bound (e.g. subagent / plan-only paths).
    """
    _ev = current_turn_evidence()
    if _ev is not None:
        _ev.settle(Outcome.CANCELLED)

from app.services.chat.plan_ref_classification import _has_non_plan_refs


#: F9/F28: 非流式工具波被抢占式取消时，未完成任务的结果槽用哨兵占位 ——
#: 结果对齐循环据此跳过（不写成工具失败），孤儿 tool_call 由
#: _repair_orphaned_tool_calls 以「已取消」补齐。
_CANCELLED_TOOL = object()

#: audit4 #980（流式）/ #1717（非流式 parity）：工具结果载荷钳制上限。
#: 未截断的 llm_payload 直接进 messages（_sessions LRU 会话历史）时，
#: 轮内重组会把全量载荷重发给 provider（token 浪费 + 内存放大），且与
#: DB 的截断版不一致。内存副本与 DB 同钳本常量。
_TOOL_PAYLOAD_MAX_CHARS = 100000


def _clamp_tool_payload(payload: str) -> str:
    """把工具结果载荷钳制到 _TOOL_PAYLOAD_MAX_CHARS（流式/非流式共用）。

    与流式路径 audit4 #980 的 ``db_save_content`` 同义：超限取前 100K，
    不加后缀 —— DB 侧 ``_save_msg_async`` 的 "...[truncated]" 兜底标记
    保留给以超限载荷直接调用它的调用方。
    """
    if len(payload) > _TOOL_PAYLOAD_MAX_CHARS:
        return payload[:_TOOL_PAYLOAD_MAX_CHARS]
    return payload


def _is_empty_completion(content: object, tc_list: object) -> bool:
    """CORRECTNESS-4 空补全谓词（H-6/#861 提为共用函数）。

    非流式路径原本带 ``.strip()`` 而流式路径漏抄——纯空白补全（"  \\n"）
    曾被流式路径当成功收尾。两路径共用本谓词，杜绝再次漂移。
    """
    return not (content or "").strip() and not tc_list




class SessionClearingError(RuntimeError):
    """Raised when a new turn is started for a session that is mid-``clear_session``.

    P1: clear_session deletes the conversation rows and cancels the in-flight
    turn; a turn that starts in that window would race the delete — either
    writing into a deleted conversation (resurrecting rows) or being cancelled
    mid-start. Callers should surface this as a clean refusal, not retry into
    the race.
    """


#: F15: fire-and-forget 背景任务的进程内注册表 —— main.py lifespan shutdown
#: 通过 drain_background_tasks() 等待它们收尾，避免任务跨事件循环泄漏。
_background_tasks: set = set()


def _track_background_task(task: asyncio.Task) -> None:
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def drain_background_tasks(timeout: float = 5.0) -> None:
    """等待 fire-and-forget 背景任务收尾（lifespan shutdown 调用）。

    P1 round-2（原实现两个缺陷）：
      (a) 超时只是记日志返回 —— 慢 _generate_title 会在 lifespan 关闭共享
          client / dispose 引擎之后继续写死资源。现在超时后 cancel 剩余任务
          并短暂 gather（best-effort，try/except TimeoutError）。
      (b) 模块级注册表跨事件循环粘连 —— 绑定已关闭/其它 loop 的任务永不完成，
          之后每次 drain 都把它算进去吃满整个 timeout。现在只收集绑定当前
          running loop 的任务，陈旧条目（get_loop() 不是当前 loop）直接从
          注册表丢弃并记日志。
    cancellation-safe：等待期间调用方自己被取消时 CancelledError 正常传播。
    """
    loop = asyncio.get_running_loop()
    stale: list = []
    current: list = []
    for t in list(_background_tasks):
        if t.done():
            continue
        try:
            bound_loop = t.get_loop()
        except RuntimeError:
            bound_loop = None
        if bound_loop is not loop:
            stale.append(t)
        else:
            current.append(t)
    if stale:
        for t in stale:
            _background_tasks.discard(t)
        logger.warning(
            "drain_background_tasks: dropped %d stale background task(s) bound "
            "to a closed/different event loop; they can never complete here",
            len(stale),
        )
    if not current:
        return
    _done, pending = await asyncio.wait(current, timeout=timeout)
    if pending:
        logger.warning(
            "drain_background_tasks: %d background tasks still pending after "
            "%.1fs — cancelling them (best-effort)",
            len(pending), timeout,
        )
        for t in pending:
            t.cancel()
        try:
            await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True), timeout=timeout
            )
        except asyncio.TimeoutError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)


def _lock_in_use(lock: asyncio.Lock) -> bool:
    """锁被持有或有等待者时为 True —— 这样的锁不可逐出/丢弃（F1）。

    只看 ``locked()`` 有一个 check-then-pop 竞态：release() 唤醒等待者用的是
    call_soon，等待者还没重新拿到锁的窗口里 locked() 已经是 False。
    """
    if lock.locked():
        return True
    waiters = getattr(lock, "_waiters", None)
    return bool(waiters)


class ChatExecutionEngine:
    """Agent 对话与流式响应执行引擎"""

    # E-8（#899）：失败分类拆分至 turn_recovery.classify_failure；
    # 静态方法别名保持 self._classify_failure 调用点不变。
    _classify_failure = staticmethod(_classify_failure_impl)


    #: #407: P1「clearing」标记提升为注册表级（class 级共享）—— per-instance
    #: 时父引擎的 clear_session 只抑制本实例的 _save_msg_async，与 in-flight
    #: 子代理引擎（独立实例、共享父 session_id）竞争时子引擎仍会写库，产生
    #: 行复活窗口。共享集合保证任一引擎实例发起 clear 后，所有实例对该会话
    #: 的 DB 写都被抑制（_save_msg_async / _reject_if_clearing 读取同一集合）。
    _clearing_sessions: set[str] = set()

    def __init__(
        self,
        tool_registry: ToolRegistry,
        tool_catalog: Optional["ToolCatalog"] = None,
        *,
        is_subagent_engine: bool = False,
        model_role: str = "",
    ):
        self.registry = tool_registry
        self.catalog = tool_catalog
        # P2-7（Pi#1/#2）：子代理引擎轮次绝不推进父会话的计划。SubagentDispatcher
        # 构造子引擎时传 is_subagent_engine=True；_maybe_plan / mark_step_done /
        # _flush_plan 据此跳过一切计划推进，避免子代理的工具调用把父会话的
        # 活跃计划打勾/改写。
        self.is_subagent_engine = is_subagent_engine
        # ADR-0103：模型路由角色（SubagentDispatcher 按子代理角色的 model_role
        # 注入；缺省 "" → _routing_role() 回落 execution）。
        self.model_role = model_role
        self.base_url = settings.LLM_BASE_URL.rstrip("/")
        self.model = settings.LLM_MODEL
        self.api_key = settings.LLM_API_KEY
        self.use_prompt_caching = settings.LLM_PROMPT_CACHING_ENABLED
        # H-1（#856）：轮数上限支持 env 覆盖（原硬编码 60）。
        self.max_rounds = max(1, int(os.getenv("CHAT_MAX_ROUNDS", "60")))
        # H-2（#857）：回合总墙钟预算。双引擎预算语义（#982/#993 修正注释漂移）：
        # - legacy 本引擎 = TURN_TOTAL_TIMEOUT_S（默认 900s，env 覆盖）；
        # - Pi 非流式 drain 与流式 stream_prompt 共用 PI_TURN_TOTAL_TIMEOUT
        #   （默认 300s；流式自 #982 起同样受整轮总预算约束，此前仅有静默熔断）。
        # 坏回合（每轮"有进展"但工具/LLM 缓慢）此前可持会话锁以小时计。
        self._turn_total_timeout_s = float(os.getenv("TURN_TOTAL_TIMEOUT_S", "900"))
        self.tracker = TaskTracker()

        from app.services.chat.context_assembler import ChatContextAssembler
        self.context_assembler = ChatContextAssembler()

        # RUN-01 (deep-audit round 2): ONE long-lived ToolDispatchService shared
        # by every tool call in a turn. The previous code built a fresh service
        # (and thus a fresh asyncio.Lock) per _dispatch_tool call, so the
        # duplicate-tool dedup check-and-add was NOT atomic across the parallel
        # wave — two identical tool calls could both pass the `in` check and
        # both run. A single shared instance makes the lock effective.
        def _broadcast(sid: str, event_type: str, data: dict) -> None:
            self._fire_and_forget(broadcast_ws_event, sid, event_type, data)

        self.dispatch_service = ToolDispatchService(
            registry=self.registry, fire_broadcast=_broadcast
        )
        self.tool_pipeline = ToolExecutionPipeline(
            self.registry,
            self.tracker,
            # Late-bind the dispatch entry point: the pipeline task outlives
            # __init__, and freezing self._dispatch_tool as a bound method here
            # would silently bypass later overrides (test seams, subclass
            # overrides) — the pipeline would dispatch through the stale
            # original method. _pipeline_dispatch resolves _dispatch_tool at
            # call time; the shared ToolDispatchService (RUN-01) is preserved
            # because _dispatch_tool always routes to self.dispatch_service.
            dispatch_fn=self._pipeline_dispatch,
            dispatch_service=self.dispatch_service,
        )

        import os as _os
        _SESSION_CACHE_SIZE = int(_os.getenv("SESSION_CACHE_SIZE", "200"))
        self._sessions: LRUCache = LRUCache(capacity=_SESSION_CACHE_SIZE)
        # C-F12: the LRU above bounds the session COUNT; this bounds how many
        # messages one resident session may hold. Every append is persisted via
        # _save_msg_async, so the DB is the source of truth — the cache only
        # needs the recent tail (see _trim_session_tail).
        self._session_message_cap = max(1, int(_os.getenv("SESSION_MESSAGE_CAP", "200")))
        self._session_locks: dict[str, asyncio.Lock] = {}
        # CONC-F2: last-touch (monotonic) per session lock — acquire-attempt AND
        # release paths both stamp it. Eviction additionally requires a grace
        # period: asyncio's handoff window (release() pops the waiter via
        # call_soon; locked() is already False, _waiters already empty) made
        # instantaneous "idle" checks evict a lock a waiter was about to
        # re-acquire — two concurrent turns on one session.
        self._session_lock_last_used: dict[str, float] = {}
        self._MAX_LOCKS = 200
        self._session_owner_tokens: LRUCache = LRUCache(capacity=_SESSION_CACHE_SIZE)

        # P1: per-session 'clearing' marker + active-turn task registry.
        # clear_session sets the marker BEFORE deleting rows so the in-flight
        # turn's cleanup (repair + saves) cannot resurrect history; new turns
        # for a marked session are refused cleanly. The task registry lets
        # clear_session quiesce the cancelled turn (bounded) before clearing
        # the marker.
        # NOTE: the marker set itself is CLASS-level (registry-wide) since #407
        # — see the class attribute above; nothing per-instance is assigned
        # here.
        self._active_turn_tasks: dict[str, asyncio.Task] = {}
        # Public *_S names take precedence; retain the old names for existing deployments.
        self._clear_quiesce_timeout = float(_os.getenv(
            "CLEAR_QUIESCE_TIMEOUT_S", _os.getenv("CLEAR_QUIESCE_TIMEOUT", "5.0")))
        # P1: bounded cancel-and-await budget for the cancel/finally cleanup
        # paths — a straggler tool that cannot be interrupted (worker thread
        # parked in long GIS compute) must not hold the session lock for the
        # worker's full duration; the bounded wait returns promptly and the
        # straggler's result is discarded.
        self._cancel_wait_timeout = float(_os.getenv(
            "CANCEL_WAIT_TIMEOUT_S", _os.getenv("CANCEL_WAIT_TIMEOUT", "5.0")))

        # #685: no-progress 熔断阈值（连续 N 轮工具结果全为 repeated/error 即熔断）。
        # ARCH-18: resolution lives in ``no_progress.no_progress_threshold`` —
        # single owner shared with the Pi hard-stop and GisProgressTracker.
        # 同一块阈值被非流式与流式两路径复用（parity）。
        self._no_progress_threshold = _no_progress_threshold()

    def _select_tools(
        self,
        session_id: Optional[str],
        messages: list[dict],
        turn_start_user_message: Optional[str] = None,
        turn_id: Optional[str] = None,
    ) -> Optional[list[dict]]:
        """选出本轮要推给 LLM 的工具 schema 列表。

        #684：关键词源固定为本 turn 原始用户消息（turn_start_user_message），
        合成的"[工具执行结果]"载体消息绝不参与域检测；转向 ToolCatalog 时
        传入 turn_id 实现按用户轮衰减（同一用户轮内多次 LLM 轮不重复衰减）。
        """
        if self.catalog is not None:
            if turn_start_user_message is not None:
                user_text = turn_start_user_message
            else:
                # 回退：取最后一条非合成的 user 消息（排除"[工具执行结果]"载体）
                user_text = ""
                for m in reversed(messages):
                    if m.get("role") == "user":
                        content = m.get("content")
                        if isinstance(content, str):
                            if content.startswith("[工具执行结果]"):
                                continue
                            user_text = content
                        elif isinstance(content, list):
                            user_text = " ".join(
                                seg.get("text", "") for seg in content if isinstance(seg, dict)
                            )
                            if user_text.startswith("[工具执行结果]"):
                                continue
                        break
            from app.services.chat import planner
            plan = planner.get_plan(session_id) if session_id else None
            declared = set(plan.domains) if plan and plan.domains else None
            # Runtime V4（§28）：阶段感知工具面 —— plan（内存真相）纯派生的
            # preferred/allowed 偏好，经 catalog 并入（零 IO、零持久化、
            # 不是第二 planner）。None/异常 → 既有行为不变。
            # #1549：面编译失败不阻断工具选择；经 best_effort 可见降级。
            surface = None
            with best_effort(
                "tool-surface-compile",
                "chat-engine-tool-surface-compile-best-effort",
            ):
                from app.services.gis_harness.tool_surface import compile_tool_surface

                surface = compile_tool_surface(
                    plan=plan,
                    registry_meta=None,
                )
                logger.debug("[ToolSurface] %s", surface.projection_line())
            # catalog 替身（subagent _FrozenCatalog 等）可能不接受 surface
            # kwarg —— 签名探测降级，行为回到既有 select_schemas。
            if self._catalog_accepts_surface():
                schemas = self.catalog.select_schemas(
                    user_text, session_id=session_id, declared_domains=declared,
                    turn_id=turn_id, surface=surface,
                )
            else:
                schemas = self.catalog.select_schemas(
                    user_text, session_id=session_id, declared_domains=declared,
                    turn_id=turn_id,
                )
            # ADR-0237 Wave 3: V2 投影后处理 —— 生命周期过滤 + 检索补强 +
            # 原因/指纹留痕。仅对真实 ToolCatalog 生效（subagent 冻结目录的
            # 白名单是权威边界，检索绝不越权补工具）。失败 → 既有行为不变。
            schemas = self._augment_tool_surface(
                schemas, user_text, declared, turn_id, surface
            )
            return schemas or None
        all_schemas = self.registry.get_schemas()
        return all_schemas or None

    def _augment_tool_surface(
        self,
        schemas: Optional[list],
        user_text: str,
        declared_domains: Optional[set],
        turn_id: Optional[str],
        surface: object,
    ) -> Optional[list]:
        """经 ToolSurfaceProjector 后处理 catalog 选择结果（异常安全）。"""
        from app.services.tool_catalog import ToolCatalog as _RealCatalog

        if not isinstance(self.catalog, _RealCatalog) or not schemas:
            return schemas
        try:
            from app.services.tool_surface_v2 import SurfaceRequest, ToolSurfaceProjector

            if getattr(self, "_surface_projector", None) is None:
                self._surface_projector = ToolSurfaceProjector(
                    self.registry, self.catalog
                )
            proj = self._surface_projector.augment(
                schemas,
                SurfaceRequest(
                    user_message=user_text or "",
                    declared_domains=declared_domains,
                    turn_id=turn_id,
                    surface=surface,
                ),
            )
            if proj.retrieval_added:
                logger.debug(
                    "[ToolSurfaceV2] %s retrieval_added=%s",
                    proj.summary_line(), proj.retrieval_added,
                )
            else:
                logger.debug("[ToolSurfaceV2] %s", proj.summary_line())
            self.last_surface_projection = proj
            # ADR-0237 Wave 8：工具面选定事件 → trace（turn 缺席时静默）
            # #1549：turn id 读取 / trace 发射失败绝不阻断工具面选择；经
            # best_effort 可见降级（trace 事件缺席不再是无痕 pass）。
            _turn = ""
            with best_effort(
                "runtime-context-turn-id",
                "chat-engine-runtime-turn-id-best-effort",
            ):
                _rt = rt_ctx.current_runtime_context()
                _turn = getattr(_rt, "turn_id", "") or "" if _rt else ""
            if _turn:
                with best_effort(
                    "tool-surface-trace-emit",
                    "chat-engine-tool-surface-trace-best-effort",
                    ctx={"turn": _turn},
                ):
                    from app.lib.runtime.trace import (
                        EVENT_TOOL_SURFACE_SELECTED,
                        get_trace_registry,
                    )

                    get_trace_registry().emit(
                        _turn, EVENT_TOOL_SURFACE_SELECTED,
                        tools=len(proj.schemas), bytes=proj.bytes_used,
                        fingerprint=proj.fingerprint,
                        retrieval_added=len(proj.retrieval_added),
                    )
            return proj.schemas
        except Exception:  # noqa: BLE001 — 投影失败绝不阻断工具选择
            logger.debug("[ToolSurfaceV2] augment failed; falling back", exc_info=True)
            return schemas

    def _catalog_accepts_surface(self) -> bool:
        """catalog.select_schemas 是否接受 surface 参数（进程内缓存探测）。"""
        cached = getattr(self, "_catalog_surface_kw", None)
        if cached is not None:
            return cached
        import inspect

        try:
            params = inspect.signature(self.catalog.select_schemas).parameters
            accepts = "surface" in params
        except (TypeError, ValueError):  # noqa: BLE001 — 签名不可得 → 保守降级
            accepts = False
        self._catalog_surface_kw = accepts
        return accepts

    def _build_system_prompt(self) -> str:
        """动态构建带 Skill 列表的 System Prompt"""
        from app.services.chat.context.formatters import _untrusted
        from app.tools.skills import list_md_skills
        skills = list_md_skills()
        if skills:
            # audit ISSUE-015（#1347）：skill name/description 来自 .md 文件，
            # 是跨会话持久的提示词注入通道——与其他注入字段同标准：
            # _untrusted HTML 转义（防闭合标签/伪造 system 指令）后再拼接。
            lines = [
                f"- **{_untrusted(s['name'])}**: {_untrusted(s['description'])}"
                for s in skills
            ]
            skill_text = "\n".join(lines)
        else:
            skill_text = "（暂无预置技能）"
        # str.replace 单遍替换，避免 .format 对值内 {} 的任何再解释
        # （audit ISSUE-020 的健壮性硬化）。
        return SYSTEM_PROMPT.replace("{skill_list}", skill_text)

    def update_config(self, base_url: str = None, model: str = None, api_key: str = None, use_prompt_caching: bool = None) -> None:
        """动态更新 LLM 配置"""
        if base_url:
            self.base_url = base_url.rstrip("/")
        if model:
            self.model = model
        if api_key:
            self.api_key = api_key
        if use_prompt_caching is not None:
            self.use_prompt_caching = use_prompt_caching
        # audit4 #997: 同步写单一解析点的运行时覆盖 —— 标题/规划/空间推演
        # 等不读引擎实例字段的调用点此后同样生效（此前只改引擎=同进程两套配置）。
        from app.services.chat import model_config
        model_config.set_runtime_override(
            base_url=base_url or None, model=model or None, api_key=api_key or None,
        )
        logger.info(f"ChatExecutionEngine config updated: model={self.model}, base_url={self.base_url}")

    def get_config(self) -> dict:
        """获取当前配置"""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "api_key": "***" + self.api_key[-4:] if self.api_key else "",
            "use_prompt_caching": self.use_prompt_caching
        }

    def _fire_and_forget(self, func, *args, **kwargs):
        """异步执行背景任务"""
        import inspect
        if inspect.iscoroutinefunction(func):
            task = asyncio.create_task(func(*args, **kwargs))
            _track_background_task(task)  # F15
            task.add_done_callback(lambda t: (
                logger.error(f"Background async task failed: {t.exception()}")
                if not t.cancelled() and t.exception() else None
            ))
        else:
            import functools
            loop = asyncio.get_running_loop()
            target_func = functools.partial(func, *args, **kwargs) if kwargs else func
            future = loop.run_in_executor(None, target_func, *(() if kwargs else args))
            future.add_done_callback(lambda f: (
                logger.error(f"Background sync task failed: {f.exception()}")
                if not f.cancelled() and f.exception() else None
            ))
            _track_background_task(asyncio.wrap_future(future))  # F15

    def _db_msg_to_llm(self, msg: object) -> dict:
        """将 DB 消息转换成 LLM 格式 dict"""
        d = {"role": msg.role, "content": msg.content or ""}
        if msg.reasoning_content:
            d["reasoning_content"] = msg.reasoning_content
        if msg.tool_calls:
            try:
                d["tool_calls"] = msg.tool_calls if isinstance(msg.tool_calls, list) else json.loads(msg.tool_calls)
            except (json.JSONDecodeError, TypeError):
                logger.warning(f"Failed to parse tool_calls for message {msg.id}")
        if msg.tool_call_id:
            d["tool_call_id"] = msg.tool_call_id
        return d

    async def _load_session_from_db(
        self,
        session_id: str,
        user_id: Optional[str] = None,
    ) -> Optional[list[dict]]:
        """从 DB 加载历史对话。失败返回 None（F23：调用方不得缓存失败 stub）。"""
        try:
            history_svc = AsyncHistoryService()
            ctx = await history_svc.load_context(
                session_id=session_id,
                user_id=user_id,
                system_prompt=self._build_system_prompt(),
                internal_ok=True,  # #747: engine runs post-route-auth
            )
            if ctx.owner_token and session_id not in self._session_owner_tokens:
                self._session_owner_tokens[session_id] = ctx.owner_token
            return ctx.llm_messages
        except Exception as e:
            logger.warning(f"History: failed to load conversation {session_id}: {e}")
            return None

    def get_session_owner_token(self, session_id: str) -> Optional[str]:
        """Return the session credential for each turn; eviction/clear releases it."""
        return self._session_owner_tokens.get(session_id)

    async def _get_map_state_summary(self, session_id: str) -> str:
        return await _build_map_state_summary(session_id)

    @staticmethod
    def _format_layer_lines(inventory: dict, active_layers: list[dict]) -> list[str]:
        return _format_layer_lines(inventory, active_layers)

    async def _compose_request_messages(
        self,
        session_id: str,
        messages: list[dict],
        project_id: Optional[str] = None,
        user_id: Optional[str] = None,
        tools: Optional[list] = None,
    ) -> list[dict]:
        tools_payload = None
        if tools:
            try:
                # P3 #3：把序列化后的工具 schema JSON 交给 assembler 做 CJK-aware
                # token 估算（_estimate_tokens，与历史压缩同权重）——只传一次字符串，
                # 不重复序列化。
                tools_payload = json.dumps(tools, ensure_ascii=False)
            except (TypeError, ValueError):
                tools_payload = None
        org_id = None
        if user_id and user_id.lower() not in {"anonymous", "anon"}:
            from app.core.tenancy import effective_org_in_thread

            live_org = await asyncio.to_thread(
                effective_org_in_thread, {"user_id": user_id}
            )
            if live_org:
                org_id = int(live_org)
        res = await self.context_assembler.assemble(
            session_id,
            messages,
            project_id=project_id,
            user_id=user_id,
            org_id=org_id,
            tools_payload=tools_payload,
            # #436：子代理不继承父会话的活跃计划块（输出侧 #407 已隔离，这里
            # 切掉输入侧）。getattr 兜底：__new__ 构造的测试引擎无该属性。
            include_plan_block=not getattr(self, "is_subagent_engine", False),
        )
        return res.to_messages()

    def _build_last_analysis_context(self, messages: list[dict]) -> str:
        return _build_last_analysis_context(messages)

    _LOCK_EVICTION_GRACE_S = 30.0

    def _evict_idle_locks(self) -> None:
        """逐出空闲 session 锁（F1 + CONC-F2 宽限期）。

        被持有或有等待者的锁绝不可逐出（F1）；瞬时"空闲"也不够 —— release()
        到等待者重新拿锁之间有一个 locked()==False 且 _waiters 为空的交接
        窗口，必须再要求"距上次触碰 > 宽限期"（CONC-F2）。"""
        import time as _time

        if not hasattr(self, "_session_lock_last_used"):
            self._session_lock_last_used = {}
        if len(self._session_locks) > self._MAX_LOCKS:
            evict_count = self._MAX_LOCKS // 4
            now = _time.monotonic()
            for sid in list(self._session_locks.keys())[:evict_count]:
                lock_to_evict = self._session_locks[sid]
                last_used = self._session_lock_last_used.get(sid)
                if (
                    not _lock_in_use(lock_to_evict)
                    and last_used is not None
                    and (now - last_used) > self._LOCK_EVICTION_GRACE_S
                ):
                    self._session_locks.pop(sid, None)
                    self._session_lock_last_used.pop(sid, None)

    def _history_gens(self) -> dict:
        gens = getattr(self, "_session_hist_gen", None)
        if not isinstance(gens, dict):
            gens = {}
            self._session_hist_gen = gens
        return gens

    async def _history_generation(self, session_id: str, *, bump: bool = False) -> Optional[int]:
        """Shared counter so another replica's writes invalidate this cache."""
        client = getattr(self, "_hist_redis", None)
        if client is None:
            now = time.monotonic()
            checked = getattr(self, "_hist_redis_checked", None)
            if checked is not None and now - checked < 60.0:
                return None
            self._hist_redis_checked = now
            try:
                import os

                from app.core.config import settings as _settings

                redis_url = os.getenv("REDIS_URL") or getattr(_settings, "REDIS_URL", None)
                use_redis = os.getenv("USE_REDIS", "").lower() in ("true", "1", "yes") or bool(
                    getattr(_settings, "USE_REDIS", False)
                )
                if not redis_url or not use_redis:
                    self._hist_redis = False
                    return None
                import redis.asyncio as aioredis

                client = aioredis.from_url(
                    redis_url, decode_responses=True,
                    socket_timeout=0.5, socket_connect_timeout=0.5,
                )
                self._hist_redis = client
            except Exception:  # noqa: BLE001
                self._hist_redis = False
                return None
        if client is False:
            return None
        key = f"webgis:chat:hist_gen:{session_id}"
        try:
            if bump:
                val = int(await client.incr(key))
                await client.expire(key, 86400)
                return val
            raw = await client.get(key)
            return 0 if raw is None else int(raw)
        except Exception:  # noqa: BLE001
            return None

    async def _get_or_create_session(
        self,
        session_id: str,
        user_id: Optional[str] = None,
    ) -> list[dict]:
        if session_id in self._sessions:
            gen = await self._history_generation(session_id)
            known = self._history_gens().get(session_id)
            if gen is None or known is None or gen == known:
                if gen is not None:
                    self._history_gens().setdefault(session_id, gen)
                return self._sessions[session_id]
            self._sessions.pop(session_id, None)

        self._evict_idle_locks()
        lock = self._session_locks.setdefault(session_id, asyncio.Lock())
        import time as _time

        self._session_lock_last_used[session_id] = _time.monotonic()
        async with lock:
            if session_id in self._sessions:
                return self._sessions[session_id]
            if getattr(self, "is_subagent_engine", False):
                # #436：子代理上下文输入侧隔离。子引擎复用父 session_id（refs /
                # map_state 工作区互通，by design），但父会话的持久化历史绝不
                # 载入子代理消息列表 —— 否则预算截断后的父 transcript（~6000
                # tokens）每轮重编码，且父 tool_result 中的不可信网页内容扩大
                # 子代理的注入面。输出侧（子代理回写父库）已由 #407 抑制；这里
                # 切掉读取侧。子代理上下文 = system prompt + 自己的任务（+ 自己
                # 的轮次，缓存在子引擎自己的 _sessions LRU 里）。
                fresh = [{"role": "system", "content": self._build_system_prompt()}]
                self._sessions[session_id] = fresh
                return fresh
            loaded = await self._load_session_from_db(session_id, user_id=user_id)
            if loaded is None:
                # F23: DB 抖动时本轮降级为仅 system prompt 的临时历史，
                # 但不写进缓存 —— 否则 DB 恢复后该会话仍永远顶着空历史。
                return [{"role": "system", "content": self._build_system_prompt()}]
            self._sessions[session_id] = loaded
            gen = await self._history_generation(session_id)
            if gen is not None:
                self._history_gens()[session_id] = gen
            return loaded

    def _apply_skill(self, messages: list[dict], skill_name: Optional[str]) -> None:
        """注入或刷新 Skill 指令"""
        if not skill_name:
            return
        from app.tools.skills import get_md_skill
        skill = get_md_skill(skill_name)
        if not skill:
            return
        marker = f"[Skill指令: {skill_name}]"
        messages[:] = [
            m for m in messages
            if not (m.get("role") == "system" and isinstance(m.get("content"), str) and m["content"].startswith(marker))
        ]
        messages.append({"role": "system", "content": f"{marker}\n\n{skill['body']}"})

    def _trim_session_tail(self, messages: list[dict]) -> None:
        """C-F12: bound the in-memory per-session message tail.

        ``_sessions`` caches the conversation as a mutable list that grows by
        2-N messages every turn and was never trimmed — a long-lived streaming
        session accumulates hundreds of turns in memory (tens of MB) while the
        LLM only ever reads the recent tail (``truncate_history_by_budget``,
        ~6000-token budget). Every append is also persisted via
        ``_save_msg_async``, so the DB is the source of truth; the cache only
        needs the recent tail.

        Keeps ``messages[0]`` (the system prompt — the context assembler reads
        it unconditionally) plus the newest turns that fit within
        ``_session_message_cap``. Turns are grouped the same way
        ``truncate_history_by_budget`` groups them (a turn = one user message
        plus its following assistant/tool messages), so a user/assistant/tool
        chain is never split — the LLM API rejects an orphaned assistant
        ``tool_calls`` or a ``tool`` message without its ``tool_call``. An
        oversized newest turn is kept whole (the bound degrades to one turn).
        """
        cap = self._session_message_cap
        if len(messages) <= cap:
            return
        tail = messages[1:]
        turns: list[list[dict]] = []
        current: list[dict] = []
        for msg in tail:
            if msg.get("role") == "user" and current:
                turns.append(current)
                current = [msg]
            else:
                current.append(msg)
        if current:
            turns.append(current)
        slots = cap - 1
        kept: list[dict] = []
        for turn in reversed(turns):
            if kept and len(kept) + len(turn) > slots:
                break
            kept = turn + kept
        messages[:] = [messages[0], *kept]

    async def _repair_orphaned_tool_calls(self, session_id: str, messages: list[dict]) -> None:
        """F9: 补齐孤儿 assistant tool_calls 的取消占位 tool 消息。

        cancel / disconnect 会打断「assistant(tool_calls) → N 条 tool 响应」的
        配对（见 _trim_session_tail 的 turn 分组说明）：LLM API 拒绝带孤儿
        tool_calls 的历史，下一轮调用直接报错，会话永久损坏。每条缺失的
        tool_call_id 补一条「已取消」tool 消息 —— 内存与 DB 同步补齐。
        幂等：已配对的 tool_call 不会重复补。
        """
        answered = {
            m.get("tool_call_id") for m in messages if m.get("role") == "tool"
        }
        # Collect orphan ids grouped by the assistant message that owns them —
        # order matters for both the memory splice and the DB saves.
        seen: set[str] = set()
        groups: list[tuple[int, list[str]]] = []  # (assistant_index, [orphan_ids])
        for idx, m in enumerate(messages):
            if m.get("role") != "assistant":
                continue
            ids: list[str] = []
            for tc in m.get("tool_calls") or []:
                tc_id = tc.get("id") if isinstance(tc, dict) else None
                if tc_id and tc_id not in answered and tc_id not in seen:
                    seen.add(tc_id)
                    ids.append(tc_id)
            if ids:
                groups.append((idx, ids))
        # Splice in reverse so earlier indices remain valid after inserts.
        for idx, ids in reversed(groups):
            insert_at = idx + 1
            for offset, tc_id in enumerate(ids):
                payload = "工具执行已被用户取消"
                messages.insert(insert_at + offset, {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": payload,
                })
                await self._save_msg_async(session_id, "tool", "", None, payload, tc_id)

    async def _persist_tool_messages(
        self,
        session_id: str,
        pending_tools: list[dict],
        completion_results: dict[str, dict],
        standard_calls: list,
        messages: list[dict],
        tool_result_msgs: list[str],
    ) -> None:
        """把已完成工具的结果按原始 tc 顺序对齐 LLM 上下文 + 落库。

        Phase 3（正常出口）与抢占式取消路径共用：取消路径在 Phase 3 之前
        return，已完成的工具（F9: 已完成 ≠ 已取消）必须在 abort 前同样落库，
        否则它们的 tool_call_id 会被 _repair_orphaned_tool_calls 误标成
        「工具执行已被用户取消」—— 而工具可能已创建图层、已 spawn durable job，
        首达终态使真实成功不可恢复。

        audit #847: 每条结果落库成功后打 ``persisted`` 标记 —— persist 中途被
        取消/断连打断时，断连 handler 的补落库只处理未保存的余量，已写条目
        不再重复（否则同 tool_call_id 双响应会被 provider 拒绝整个上下文）。
        """
        for p in pending_tools:
            res = completion_results.get(p["step"].id)
            if res is None:
                continue  # 极端取消场景：该工具未完成，跳过
            if res.get("persisted"):
                continue  # audit #847: 幂等 —— 已成功落库的条目不重写
            tc = res["tc"]
            msg_result_str = res["msg_result_str"]
            tool_name = res["tool_name"]
            if standard_calls:
                db_save_content = _clamp_tool_payload(msg_result_str)
                await self._save_msg_async(session_id, "tool", "", None, db_save_content, tc["id"])
                # DB 写完成后再动内存列表 —— 中断窗口内重入不会重复 append
                # audit4 #980: 内存副本与 DB 同钳 100K —— 此前未截断的
                # msg_result_str 直接进 messages，轮内重组时全量重发。
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": db_save_content,
                })
            else:
                tool_result_msgs.append(f"{tool_name}: {msg_result_str}")
            res["persisted"] = True

    async def _save_msg_async(self, session_id: str, role: str, content: str, tool_calls=None, tool_result=None, tool_call_id=None, reasoning_content=None):
        """异步保存消息到数据库"""
        if getattr(self, "is_subagent_engine", False):
            # #407: 子代理是隔离的微会话 —— 它复用父 session_id（refs /
            # map_state 父子原生互通，见 subagent.py 设计注释），但它的内部
            # transcript（任务 prompt、每条 assistant 消息、tool_call/tool
            # 响应）只属于子引擎自己的内存 LRU。一旦写进父会话 DB，重载 /
            # LRU 逐出后父上下文会重新载入完整子代理轨迹，污染主对话且白耗
            # token。父侧只通过 spawn_subagent 工具的 tool-result 消息拿到
            # 最终摘要，因此子引擎的一切持久化在此抑制。
            logger.debug(
                "save_message suppressed for session %s: subagent engine "
                "transcripts are never persisted to the parent conversation",
                session_id,
            )
            return
        if session_id in self._clearing_sessions:
            # P1: clear_session 刚删了该会话的 conversation 行 —— 现在写入会
            # 复活历史（SQLite: FK off → 孤儿 Message 行；Postgres: FK →
            # IntegrityError 被下方吞掉）。clear 期间抑制 DB 写；在途 turn 的
            # 内存 repair（_repair_orphaned_tool_calls 的 append）不受影响。
            logger.debug(
                "save_message suppressed for %s: session is being cleared", session_id
            )
            return
        # #1549：marker check must never block saves；失败经 best_effort 可见
        # 降级（跨副本清理探测缺席不再是无痕 pass）。
        with best_effort(
            "session-clearing-marker-check",
            "chat-engine-clearing-marker-best-effort",
            ctx={"session": session_id},
        ):
            if await asyncio.wait_for(
                session_data_manager.is_session_clearing(session_id),
                timeout=2.0,
            ):
                # #750: cross-replica — the session is being cleared on
                # ANOTHER pod (cap eviction / delete raced this turn under
                # non-sticky routing); suppress instead of swallowing the FK
                # IntegrityError below. Uses this module's patched seam.
                logger.debug(
                    "save_message suppressed for %s: session is being cleared on another replica",
                    session_id,
                )
                return
        try:
            if tool_result is not None and isinstance(tool_result, str) and len(tool_result) > _TOOL_PAYLOAD_MAX_CHARS:
                tool_result = _clamp_tool_payload(tool_result) + "...[truncated]"
            async with async_db_session() as db:
                await AsyncHistoryService(db).save_message(session_id, role, content, tool_calls, tool_result, tool_call_id, reasoning_content)
            gen = await self._history_generation(session_id, bump=True)
            if gen is not None:
                self._history_gens()[session_id] = gen
        except Exception as e:
            logger.error(f"Failed to save message asynchronously: {e}")

    async def _generate_title(self, session_id: str, first_user_message: str):
        """异步生成对话标题"""
        title = None
        try:
            # Route through the pooled LLM client (call_llm) instead of opening a
            # one-off httpx.AsyncClient, so title generation reuses the same
            # keep-alive connection pool as every other LLM call to this provider.
            # audit4 #1005: 标题走 TITLE 角色（廉价模型可配 + max_tokens=512，
            # 旧值 64 会让推理模型的 reasoning 耗尽预算、content 为空，回退
            # 取到的 reasoning 前缀直接成了用户可见标题）；只取 content，
            # 不再把思考碎片当标题。
            from app.services.chat.model_routing_bridge import (
                LatencyTimer,
                observe_outcome,
                resolve_routed_config,
            )

            messages = [
                {"role": "system", "content": "根据用户的首条消息，生成一个简短的对话主题标题。要求：1) 不超过12个字 2) 突出空间分析的核心对象（地名、分析类型等）3) 不要使用引号、书名号或多余的标点。只输出标题文本，不要任何额外内容。"},
                {"role": "user", "content": first_user_message[:500]},
            ]
            cfg, decision = resolve_routed_config("title", messages=messages)
            timer = LatencyTimer()
            try:
                resp = await call_llm(cfg, messages)
            except Exception as exc:
                observe_outcome(decision, latency_s=timer.elapsed(), exc=exc)
                raise
            observe_outcome(decision, latency_s=timer.elapsed())
            _ev = current_turn_evidence()
            if _ev is not None:
                _ev.add_llm_usage(resp.get("usage"))
            # ADR-0329（goal P5 WP1）：标题生成是宿主带外模型调用 —— 此前
            # usage 只进 TurnEvidence 日志；现同步入账（会话归属 = 标题所属
            # 会话；evidence 面保持不变）。
            from app.services.chat.model_runtime.usage_ledger import (
                record_out_of_band_call,
            )

            record_out_of_band_call(
                session_id=session_id,
                caller="title_generator",
                response=resp,
                model=cfg.model,
                requested_model=cfg.model,
                duration_ms=int(timer.elapsed() * 1000),
            )
            choice = resp["choices"][0]
            msg = choice["message"]
            title = msg.get("content")
            if title:
                title = title.strip()

            if title:
                title = title.strip('"\'“”‘’《》「」')
                if len(title) > 50:
                    title = first_user_message[:20].rstrip() + "..."
            if not title:
                title = first_user_message[:20].rstrip() + "..."
            async with async_db_session() as db:
                await AsyncHistoryService(db).update_title(session_id, title)
        except Exception as e:
            logger.warning(f"History: title generation failed for {session_id}: {e}")
            if title is None:
                title = (first_user_message or "")[:20].rstrip() + "..."
                try:
                    async with async_db_session() as db:
                        await AsyncHistoryService(db).update_title(session_id, title)
                except Exception as e2:
                    logger.warning(f"History: title fallback failed for {session_id}: {e2}")

    def _llm_config(self) -> LLMConfig:
        # audit4 #997: 单一解析点 —— 运行时覆盖（update_config 写入）对引擎、
        # 规划、标题、空间推演一致生效，不再出现同进程两套配置。
        # ADR-0103：经路由桥 —— router 在既有主模型之上加能力/健康护栏；
        # 异常回退 legacy resolve_llm_config（零行为破坏）。
        from app.services.chat.model_routing_bridge import resolve_routed_config

        cfg, _decision = resolve_routed_config(self._routing_role(), require_tools=True)
        return cfg

    def _planner_llm_config(self) -> LLMConfig:
        from app.services.chat.model_routing_bridge import resolve_routed_config

        cfg, _decision = resolve_routed_config("planner", require_json=True)
        return cfg

    async def _maybe_plan(self, session_id: str, message: str, messages: list[dict]):
        from app.services.chat.plan_orchestrator import plan_orchestrator
        from app.services.planning.followup import classify_followup
        from app.services.planning import FollowUpKind
        from app.services.tool_catalog import DOMAIN_KEYWORDS
        # P2-7（Pi#1/#2）：子代理引擎的轮次不参与父会话的规划（独立微会话，
        # 计划推进只属于主代理）。getattr 兜底：测试用 __new__ 构造的引擎没有
        # 该属性时按 False（主代理）处理。
        if getattr(self, "is_subagent_engine", False):
            return None
        env = await self._get_map_state_summary(session_id)
        try:
            # R5/R10：进程重启续接——把 store 里的 canonical 计划恢复到本进程 LRU。
            await plan_orchestrator.restore_plan(session_id)
        except Exception as e:
            logger.warning(f"[chat_execution_engine] plan restore 失败: {e}")
        try:
            plan = plan_orchestrator.get_plan(session_id)
            has_plan = plan is not None
            active_domains = list(plan.domains) if plan else []
            # #1549：refs 列举失败 → 空（has_data_refs 判否）；经 best_effort
            # 可见降级，避免规划分类拿到虚构的「无数据」事实。
            refs = {}
            with best_effort(
                "session-refs-list",
                "chat-engine-session-refs-best-effort",
                ctx={"session": session_id},
            ):
                refs = await session_data_manager.list_refs(session_id)
            # P2-6（recovery P2 / Pi#3）：session_has_refs 必须排除计划自身的
            # ref（ref:plan-* 与 plan-current / plan-id:* 别名）——否则"仅存了
            # 一个计划、没有任何数据"的会话会被 ref_reuse 误判。
            has_data_refs = _has_non_plan_refs(refs)
            # design-v3 §followup：确定性分类喂给 should_plan。
            kind = classify_followup(
                message,
                has_active_plan=has_plan,
                active_domains=active_domains,
                session_has_refs=has_data_refs,
                domain_keywords=DOMAIN_KEYWORDS,
            )
            if kind == FollowUpKind.new_goal and self.catalog is not None:
                # design-v3 §5：明确换目标 → 旧领域 sticky 停止污染本轮工具选择。
                self.catalog.reset_sticky(session_id)
            plan = await plan_orchestrator.orchestrate_plan(
                self._planner_llm_config(), session_id, message, messages, env,
                followup_kind=kind,
            )
            # ADR-0180（K4 adapter）：legacy 计划单向投影进 SessionPlan 契约
            # （CanonicalPlan 仍是 legacy 源真；投影失败绝不影响 legacy 路径）。
            try:
                from app.services.harness_kernel import legacy_adapter

                plan_events = await legacy_adapter.project_orchestrator_plan(session_id, plan)
                # ARCH-14: the legacy host previously DISCARDED these events —
                # the frontend panel only saw them at next hydration. Stash them
                # for the streaming path to forward as SSE (Pi parity).
                self._stash_plan_projection_events(session_id, plan_events)
            except Exception:
                logger.debug(
                    "[chat_execution_engine] SessionPlan projection failed session=%s",
                    session_id, exc_info=True,
                )
            return plan
        except Exception as e:
            logger.warning(f"[chat_execution_engine] 规划阶段异常，降级无计划: {e}")
            return None

    _PLAN_PROJECTION_STASH_MAX = 64

    def _stash_plan_projection_events(self, session_id: str, events: object) -> None:
        """ARCH-14: hold K4 SessionPlan projection events for chat_stream.

        ``_maybe_plan`` also runs on the non-streaming path (which has no SSE
        channel), so the stash is bounded and only the streaming path pops it.
        """
        if not session_id or not events:
            return
        stash = getattr(self, "_plan_projection_events", None)
        if stash is None:
            stash = self._plan_projection_events = {}
        stash[session_id] = list(events)
        while len(stash) > self._PLAN_PROJECTION_STASH_MAX:
            stash.pop(next(iter(stash)), None)

    def _pop_plan_projection_events(self, session_id: str) -> list:
        stash = getattr(self, "_plan_projection_events", None)
        if not stash:
            return []
        return stash.pop(session_id, [])

    def _log_tool_decision(
        self,
        session_id: str,
        round_index: int,
        message: str,
        tool_name: str,
        tool_args: dict,
        outcome: ToolDispatchResult,
        subset_size: int,
        step_n: int | None = None,
        failure_class: Optional[str] = None,
        recovery_action: Optional[str] = None,
    ) -> None:
        from app.services.chat import planner
        from app.services.chat.decision_log import ToolDecisionRecord, log_tool_decision
        from app.services.planning.store import plan_store

        if outcome.status == "error":
            quality = "error"
        elif _is_suspicious_result_fn(outcome.raw_result):
            quality = "empty"
        else:
            quality = "ok"
        plan = planner.get_plan(session_id)
        active = self.catalog.active_domains(session_id) if self.catalog else set()
        # Observability (design-v3 §6)：有活跃计划时附带 plan_id / plan_revision /
        # step_id（只做 plan_store 进程缓存查，绝不读 session store）。
        plan_id: Optional[str] = None
        plan_revision: Optional[int] = None
        step_id: Optional[str] = None
        if plan is not None:
            canon = plan_store.peek(session_id)
            if canon is not None:
                plan_id = canon.plan_id
                plan_revision = canon.revision
                if step_n is not None:
                    for cs in canon.steps:
                        if cs.n == step_n:
                            step_id = cs.id
                            break
        try:
            log_tool_decision(ToolDecisionRecord(
                session_id=session_id,
                round=round_index,
                user_message=message,
                active_domains=sorted(active),
                from_plan=plan is not None,
                subset_size=subset_size,
                total_tools=len(self.registry.get_schemas()),
                tool_chosen=tool_name,
                tool_args=tool_args if isinstance(tool_args, dict) else {},
                result_quality=quality,
                plan_step_matched=step_n,
                plan_id=plan_id,
                plan_revision=plan_revision,
                step_id=step_id,
                failure_class=failure_class,
                recovery_action=recovery_action,
            ), background=True)
        except Exception as e:
            logger.warning(f"[chat_execution_engine] 决策日志记录失败: {e}")

    async def _call_llm(self, messages: list[dict], tools: Optional[list] = None) -> dict:
        # ADR-0103：live 模型路由 —— router 只在既有 resolve_llm_config 主模型
        # 之上加能力/健康护栏与 reason codes；异常回退 legacy（decision=None）。
        from app.services.chat.model_routing_bridge import (
            LatencyTimer,
            observe_outcome,
            resolve_routed_config,
        )

        cfg, decision = resolve_routed_config(
            self._routing_role(),
            messages=messages,
            require_tools=bool(tools),
        )
        _set_llm_provider_hint(cfg)
        timer = LatencyTimer()
        try:
            # GOAL-20261205-P4 WP1（ADR-0328）：strict 上送经统一包装入口 ——
            # 开关/能力表启用时给 strict_clean 工具注入 function.strict=true，
            # 上游 400 判 invalid_tool_schema 时对该工具单次去 strict 回落
            # （decision_log 结构化留账）；关闭时与 call_llm 行为逐键一致。
            from app.services.chat.model_runtime.strict_compat import (
                call_llm_with_strict_fallback,
            )

            resp = await call_llm_with_strict_fallback(
                call_llm, cfg, messages, tools)
        except Exception as exc:
            observe_outcome(decision, latency_s=timer.elapsed(), exc=exc)
            raise
        observe_outcome(decision, latency_s=timer.elapsed())
        return resp

    def _call_llm_stream(self, messages: list[dict], tools: Optional[list] = None):
        from app.services.chat.model_routing_bridge import (
            LatencyTimer,
            observe_outcome,
            resolve_routed_config,
        )

        cfg, decision = resolve_routed_config(
            self._routing_role(),
            messages=messages,
            require_tools=bool(tools),
        )
        _set_llm_provider_hint(cfg)
        inner = call_llm_stream(cfg, messages, tools)

        async def _observed_stream():
            timer = LatencyTimer()
            failure = None
            completed = False
            try:
                async for chunk in inner:
                    yield chunk
                completed = True
            except Exception as exc:
                failure = exc
                raise
            finally:
                # 流中断/截断异常按失败分类入健康表；正常耗尽按成功。
                if completed or failure is not None:
                    observe_outcome(decision, latency_s=timer.elapsed(), exc=failure)
                await inner.aclose()

        return _observed_stream()

    def _routing_role(self) -> str:
        """本引擎实例的路由角色（子代理引擎由 SubagentDispatcher 注入）。"""
        return getattr(self, "model_role", None) or "execution"

    async def _persist_map_state(self, session_id: str, map_state: dict) -> None:
        """F4: persist the turn-start map_state snapshot.

        The viewport key has two writers (this snapshot + the client's
        throttled POST). The client stamps the snapshot with its monotonic
        ``viewport_seq``; we pass it through so an older in-flight POST that
        lands after this write is rejected as stale instead of clobbering the
        newer snapshot. Other keys are unsequenced (always apply).

        audit #823: ``layers`` is NOT accepted from the chat request — the
        client echo is not Desired MapSpec (#643) and writing it wholesale
        created an unsequenced second writer against the server-authored
        layers key (session_data layer sync + MapSpec rollback). The summary
        builder's inventory-first strategy makes the server-side layers the
        correct fallback source; bounded perception keys still flow.
        """
        viewport_seq = map_state.get("viewport_seq")
        for k, v in map_state.items():
            if k not in {"viewport", "selected_feature", "selected_features", "selection", "visible_layers", "basemap", "base_layer", "user_location", "is3D", "time"}:
                continue
            await session_data_manager.set_map_state(
                session_id, k, v, seq=viewport_seq if k == "viewport" else None
            )

    async def chat(
        self,
        message: str,
        session_id: Optional[str] = None,
        map_state: Optional[dict] = None,
        skill_name: Optional[str] = None,
        user_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        """非流式对话"""
        if not session_id:
            session_id = str(uuid.uuid4())

        # P1: 快速路径拒绝 clearing 中的 session 的新 turn（避免
        # _get_or_create_session 的 DB 副作用）；权威检查在持锁后再次执行。
        self._reject_if_clearing(session_id)

        # P1（deep-review）：turn 任务注册先于任何 await —— 冷缓存
        # _get_or_create_session 的 DB 加载 / 锁等待期间 clear_session 才能
        # 发现并 quiesce 本 turn。此前注册发生在该 await 之后：clear 在空窗
        # 内删行后不再等待，在飞消息可复活已删除的会话。
        _prior_turn_task = self._active_turn_tasks.get(session_id)
        _turn_task = _turn_reg.register_active_turn_task(self._active_turn_tasks, session_id)
        _entered_turn = False
        try:
            # RUN-03 (deep-audit round 2): serialize the whole turn per session.
            # The previous non-streaming chat() ran its tool loop with NO session
            # lock, so two concurrent requests on the same session_id interleaved
            # messages.append / executed_tools writes and duplicated tool
            # execution. chat_stream only locked around map_state setup. Both paths
            # now hold the session lock for the duration of the turn.
            #
            # RUN-13: the snapshot load runs UNDER the distributed turn lock.
            # ``_get_or_create_session``'s in-process ``self._session_locks`` entry
            # is a DIFFERENT lock object from ``session_lock()`` — nesting is safe.
            # Loading before the turn lock snapshotted history before a concurrent
            # turn (possibly on another replica) committed, then used/overwrote
            # that stale tail. (The old "same lock, cannot acquire twice" note was
            # wrong — it guarded the window that caused the lost update.)
            lock = session_lock(session_id)
            if getattr(self, "is_subagent_engine", False) and _parent_holds_session_lock(session_id):
                # Review F2: a sub-agent engine runs INSIDE the parent's legacy turn,
                # which already holds the (non-reentrant) session lock and has bound
                # it via legacy_bind_engine_lock. Re-acquiring would self-deadlock
                # until acquire_timeout_s and fail as LockContentionError. Run under
                # the parent's held lock instead.
                lock = contextlib.nullcontext()
            # ADR-0223 D4：锁外 host-neutral settle 需要的 turn 事实（早失败路径
            # 保持空值，settle_after_lock 自守卫跳过）。效果函数内部自取同一把
            # 非重入会话锁 —— 必须等锁释放后才能结算（外层 CM 先于 lock 退出）。
            # 子代理 turn（P2-7）不进 kernel 台账：_hk_lock_token 恒 None →
            # _hk_settle_turn 恒 False，锁外 settle 自守卫跳过 —— 子代理微会话
            # 的收口属于父 turn 自己的 settle，且父持锁期间绝不抢锁。
            turn_id = ""
            rt_ev: Optional[TurnEvidence] = None
            _hk_settle_turn = False

            @contextlib.asynccontextmanager
            async def _post_lock_settle() -> AsyncGenerator[None, None]:
                try:
                    yield
                finally:
                    if _hk_settle_turn and turn_id and rt_ev is not None:
                        # #1549：清理路径绝不抛错（与 chat_stream 侧 finally
                        # 同纪律；settle_after_lock 自身 never-raise，此处兜
                        # import 失败等意外面）—— 经 best_effort 可见降级。
                        with best_effort(
                            "post-lock-settle",
                            "chat-engine-post-lock-settle-best-effort",
                            ctx={"session": session_id},
                        ):
                            from app.services.harness_kernel import legacy_adapter

                            await legacy_adapter.settle_after_lock(
                                session_id, turn_id, rt_ev=rt_ev
                            )

            async with _post_lock_settle(), lock:
                self._reject_if_clearing(session_id)
                if map_state:
                    await self._persist_map_state(session_id, map_state)
                    from app.services.viewport_naming import schedule_populate_from_map_state
                    schedule_populate_from_map_state(map_state)
                # P1（deep-review）：拿到锁后夺回注册 —— 并发第二请求的早注册
                # 不得掩盖正在运行的 turn（quiesce 必须等得到在跑者）。
                _turn_reg.register_active_turn_task(self._active_turn_tasks, session_id)
                _entered_turn = True
                messages = await self._get_or_create_session(session_id, user_id=user_id)
                # Runtime observability: bind turn identity + evidence for the whole
                # legacy turn (retires "run_id == session_id"). tool_metrics / job
                # rows inherit turn_id/run_id via W4/W5; the round loop records
                # context/LLM timing into the evidence accumulator.
                turn_id = rt_ctx.new_turn_id()
                run_id = rt_ctx.new_run_id()
                _pctx = rt_ctx.current_runtime_context()
                rt_ev = TurnEvidence(
                    request_id=_pctx.request_id if _pctx else None,
                    session_id=session_id, turn_id=turn_id, run_id=run_id,
                )
                with rt_ctx.bind_runtime_context(turn_id=turn_id, run_id=run_id), bind_turn_evidence(rt_ev):
                    TURN_EVIDENCE.register(rt_ev)
                    # ADR-0180：把已持有的会话锁绑给 kernel adapter（锁非重入，
                    # 嵌套挂点经环境解析透传，不再自取锁）。
                    # ADR-0180（Harness Kernel）：legacy turn 进 kernel 台账
                    # （host parity 与同一 SessionPlan 契约）。子代理微会话不参与
                    # 父会话计划语义（P2-7 同源）—— 否则子代理 turn 会把父 turn
                    # 误标 interrupted。best-effort，绝不阻断。
                    _hk_lock_token = (
                        None
                        if getattr(self, "is_subagent_engine", False)
                        else legacy_bind_engine_lock(session_id, lock)
                    )
                    # F09 录制面（ADR-0262 D5）：final text 载体先声明 —— 异常
                    # 路径留空串，录制仍发生（失败 trace 是回归基座的样本）。
                    _final_text = ""
                    if _hk_lock_token is not None:
                        # #1549：begin_turn 投影失败经 best_effort 可见降级
                        # （best-effort，绝不阻断）。
                        with best_effort(
                            "harness-begin-turn",
                            "chat-engine-harness-begin-turn-best-effort",
                            ctx={"session": session_id},
                        ):
                            from app.services.harness_kernel import legacy_adapter

                            await legacy_adapter.begin_turn(session_id, turn_id, message=message)
                    try:
                        result = await self._chat_locked(
                            message, session_id, messages, skill_name, user_id, project_id,
                        )
                        # #685: _chat_locked 内部已通过异常区分 FAILED（empty / max_rounds / no_progress）
                        # success 的语义由 outcome 决定；这里仅在未被 settle 时兜底成功
                        if rt_ev.outcome.outcome is None:
                            rt_ev.settle(Outcome.SUCCEEDED)
                        # F09 录制面：final text 就近取值（有界；失败路径留空串，
                        # 录制仍发生 —— 失败 trace 正是回归基座需要的样本）。
                        _final_text = (
                            str(result.get("response") or result.get("message") or "")
                            if isinstance(result, dict) else ""
                        )
                        # 若 _chat_locked 抛错则进入 except 分支，不会到这里
                        return result
                    except asyncio.CancelledError:
                        rt_ev.settle(Outcome.CANCELLED)
                        raise
                    except Exception as exc:  # noqa: BLE001
                        # #685: 把 fail_task 的语义分类透传给 evidence
                        # empty / max_rounds / no_progress 均由 _chat_locked 已 fail_task，
                        # 这里用异常文本做 failure_class 分类；未分类的仍用异常名兜底
                        _msg = str(exc)
                        if isinstance(exc, HonestTurnFailure):
                            rt_ev.settle(Outcome.FAILED, failure_class=exc.failure_class, detail=_msg[:200])
                        else:
                            rt_ev.settle(Outcome.FAILED, failure_class=type(exc).__name__, detail=_msg[:200])
                        raise
                    finally:
                        # design-v3：把本进程 canonical 计划（含打勾进度）持久化到 store。
                        await self._flush_plan(session_id)
                        # ADR-0180：legacy turn 结算进 kernel 台账（shield+预算
                        # +吞异常，R5）。
                        if _hk_lock_token is not None:
                            # ADR-0223 D4：本 turn 参与 kernel 台账 → 锁外还要补
                            # host-neutral settle 效果（外层 CM 在锁释放后执行）。
                            # 锁内 safe_end_turn 保留：预终态化（S1：后继
                            # begin_turn 不得看到 running）+ 锁经绑定 token 直通
                            # （不自取锁，无死锁面）；settle_after_lock 收到的
                            # pre_terminated=True 正以此为前提。
                            _hk_settle_turn = True
                            # #1549：safe_end_turn 投影失败经 best_effort 可见降级。
                            try:
                                with best_effort(
                                    "harness-safe-end-turn",
                                    "chat-engine-harness-safe-end-turn-best-effort",
                                    ctx={"session": session_id},
                                ):
                                    from app.services.harness_kernel import legacy_adapter

                                    await legacy_adapter.safe_end_turn(
                                        session_id, turn_id,
                                        status=legacy_adapter.status_from_outcome(rt_ev),
                                    )
                            finally:
                                legacy_unbind_engine_lock(_hk_lock_token)
                        # P1: the turn's cleanup drained — deregister the turn task so
                        # clear_session's quiesce doesn't wait on a finished turn.
                        _turn_reg.deregister_active_turn_task(self._active_turn_tasks, session_id, _turn_task)
                        # C-F12: bound the in-memory tail once the turn's appends are
                        # complete (every exit path — return, exception, cancel).
                        self._trim_session_tail(messages)
                        rt_ev.mark_ended()
                        emit_turn_summary(rt_ev)
                        # F09（ADR-0262 D5）：legacy 非流式 settle 的 env-gated
                        # 轨迹录制 —— 与 Pi bridge 同一录制缝（maybe_record_turn
                        # 默认关闸 no-op、never-raises）。map_product 缺席由
                        # 录制器 degraded 诚实标注。
                        # #1549：记录面绝不阻断 settle；失败经 best_effort 可见降级。
                        with best_effort(
                            "turn-replay-record",
                            "chat-engine-replay-record-best-effort",
                            ctx={"session": session_id},
                        ):
                            from app.lib.harness.replay.recorder import (
                                maybe_record_turn,
                            )
                            maybe_record_turn(
                                session_id=session_id,
                                turn_id=turn_id,
                                final_text=_final_text[:2000],
                            )
                        TURN_EVIDENCE.remove(turn_id)
        finally:
            # P1（deep-review）：早注册的兜底注销 —— 覆盖 map_state 持久化失败、
            # 锁争用（LockContentionError）/ 取消、持锁后进入 turn 主体前抛错等
            # 未触达上方 turn finally 的退出路径；注册已被后继 turn 覆盖时保留。
            # 死于锁等待（未进入 turn 主体）时还原先前注册（red-team P1）——
            # 在跑 turn 不得因 waiter 死亡而被注销。
            _turn_reg.abandon_active_turn_registration(
                self._active_turn_tasks, session_id, _turn_task, _prior_turn_task,
                entered=_entered_turn)

    async def _flush_plan(self, session_id: str) -> None:
        """把活跃 canonical 计划持久化（advance_step 的 done 标志写回 store）。

        既作回合末 flush（chat / chat_stream 的 finally），也作 P3 #4 的
        mid-turn tick flush（mark_step_done 打勾后立即调用）——二者幂等（同一
        载荷原地 overwrite）。best-effort：任何失败只记 warning，绝不破坏回合。
        """
        # P2-7：子代理引擎不 flush 父会话的计划（独立微会话，计划属于主代理）。
        if getattr(self, "is_subagent_engine", False):
            return
        try:
            from app.services.chat import planner as _planner
            if _planner.get_plan(session_id) is None:
                return
            from app.services.chat.plan_orchestrator import plan_orchestrator
            await plan_orchestrator.flush(session_id)
            # ADR-0180（K4 adapter）：flush 后把 canonical 步骤真值镜像进
            # SessionPlan（advance_step 的打勾落投影；best-effort）。
            try:
                from app.services.harness_kernel import legacy_adapter
                from app.services.planning.store import plan_store

                canon = await plan_store.load_current(session_id)
                await legacy_adapter.project_canonical_flush(session_id, canon)
            except Exception:
                logger.debug(
                    "[chat_execution_engine] SessionPlan flush projection failed session=%s",
                    session_id, exc_info=True,
                )
        except Exception as e:
            logger.warning(f"[chat_execution_engine] plan flush 失败: {e}")

    async def _chat_locked(
        self,
        message: str,
        session_id: str,
        messages: list[dict],
        skill_name: Optional[str] = None,
        user_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        """Non-streaming chat turn body, executed under the session lock."""

        self._apply_skill(messages, skill_name)
        messages.append({"role": "user", "content": message})
        await self._save_msg_async(session_id, "user", message)

        # H-5（#860）非流式 parity：tracker 先于规划创建——取消在规划等待期
        # （最长 120s planner 调用）也有可点燃的对象，而不是等规划结束后才生效。
        task = self.tracker.create(session_id, message)
        try:
            await self._maybe_plan(session_id, message, messages)
        except Exception as e:
            # P2：规划是 best-effort，map_state/Redis 抖动不得令整回合失败，
            # 也不得把 tracker 任务留在 running（本方法内无兜底 finally）。
            logger.warning(f"[chat_execution_engine] 规划阶段异常，降级无计划: {e}")
        executed_tools: set[tuple[str, str]] = set()
        owner_token = self.get_session_owner_token(session_id)
        # #684：捕获本用户轮原始消息与 turn_id，用于按用户轮衰减与固定关键词源。
        # _chat_locked 外层（turn 绑定处）通常已注入 turn_id；兜底自铸仅服务
        # 于无环境上下文的调用方——本方法一次调用即一个用户轮。
        turn_start_user_message: str = message
        _rt = rt_ctx.current_runtime_context()
        turn_id_for_catalog: str | None = (
            _rt.turn_id if _rt and _rt.turn_id else rt_ctx.new_turn_id()
        )
        # #685: no-progress 熔断计数（非流式路径）；与流式路径同义
        _no_progress_streak = 0

        # H-2（#857）：非流式回合总墙钟预算（与流式路径同义）。
        _turn_deadline = time.monotonic() + self._turn_total_timeout_s
        try:
            for _round_index in range(self.max_rounds):
                # H-2：总预算耗尽的诚实失败（fail_task + TurnTimeoutError，
                # 外层 chat() 按 failure_class="turn_timeout" settle FAILED）。
                if time.monotonic() > _turn_deadline:
                    self.tracker.fail_task(task.id, "turn total timeout")
                    raise TurnTimeoutError(
                        f"turn exceeded total budget of {self._turn_total_timeout_s}s"
                    )
                if self.tracker.is_cancelled(task.id):
                    _settle_cancel()  # cooperative cancel ≠ success
                    return {"session_id": session_id, "content": "任务已取消", **({"owner_token": owner_token} if owner_token else {})}

                # tools 先选（含 tools payload 软计入估算），再组装上下文
                # #684：关键词源固定为本 turn 原始用户消息，turn_id 按用户轮衰减
                tools = self._select_tools(
                    session_id, messages,
                    turn_start_user_message=turn_start_user_message,
                    turn_id=turn_id_for_catalog,
                )
                _t_ctx = time.perf_counter()
                messages_with_context = await self._compose_request_messages(
                    session_id, messages, project_id=project_id, user_id=user_id, tools=tools,
                )
                _ev = current_turn_evidence()
                if _ev is not None:
                    _ev.add_context_ms((time.perf_counter() - _t_ctx) * 1000.0)

                _t_llm = time.perf_counter()
                response = await self._call_llm(messages_with_context, tools)
                if _ev is not None:
                    _ev.add_llm_round(total_ms=(time.perf_counter() - _t_llm) * 1000.0)
                    # audit4 #985: 非流式响应里的 usage 同样记账
                    _ev.add_llm_usage(response.get("usage"))
                # ADR-0335 WP4：legacy 引擎主循环模型调用此前只进 TurnEvidence
                # log（coverage=not_included 的最后一项）。路径可达（Pi runtime
                # 不可用时的 fallback 引擎），且不走 ChatTurnRuntime（turn 行
                # 仅 Pi bridge 侧生产写入）→ 无双计面；经 host_out_of_band
                # 通道按 caller=legacy_host_engine_main_loop 入账（never-raise，
                # evidence 面不变）。
                from app.services.chat.model_runtime.usage_ledger import (
                    record_out_of_band_call as _record_engine_loop_usage,
                )

                _record_engine_loop_usage(
                    session_id=session_id,
                    caller="legacy_host_engine_main_loop",
                    response=response,
                    model=str(response.get("model") or ""),
                    requested_model=str(response.get("model") or ""),
                )
                choice = (response.get("choices") or [{}])[0]
                if choice.get("finish_reason") == "length":
                    raise ProviderStreamTruncated("provider output exceeded its token budget; response is incomplete")
                assistant_msg = choice.get("message", {})

                raw_content = assistant_msg.get("content") or ""
                reasoning = assistant_msg.get("reasoning") or assistant_msg.get("reasoning_content") or ""

                standard_calls = assistant_msg.get("tool_calls") or []
                xml_calls: list[dict] = []
                if not standard_calls:
                    if "minimax:tool_call" in raw_content and _xml_tool_calls_allowed():
                        xml_calls = _parse_minimax_xml_tool_calls(raw_content)

                tc_list = standard_calls or xml_calls

                if tc_list:
                    content_text = raw_content
                    if xml_calls:
                        content_text = re.sub(r'\s*minimax:tool_call[\s\S]*', '', content_text).strip()

                    entry: dict = {"role": "assistant", "content": content_text}
                    if reasoning:
                        entry["reasoning_content"] = reasoning
                    if standard_calls:
                        entry["tool_calls"] = standard_calls
                    messages.append(entry)
                    # #376: 持久化行只带 standard_calls（XML 路径为空 → None）。
                    # MiniMax XML 路径的工具响应从不落库（只作为内存中的合成
                    # user 消息存在），若把解析出的 xml_calls 一并持久化，进程
                    # 重启 / LRU 逐出后重放历史会得到没有配对 tool 响应的
                    # assistant.tool_calls —— OpenAI 兼容 provider 拒绝后续
                    # turn 的首次 LLM 调用，会话永久损坏。降级为普通文本
                    # assistant 行，重放序列合法。
                    await self._save_msg_async(session_id, "assistant", content_text, standard_calls or None, reasoning_content=reasoning)

                    tool_result_msgs: list[str] = []
                    # F28: 与流式路径（chat_stream 并行 wave）同款抢占式取消 ——
                    # cancel token 点燃立即 cancel 在飞工具，而不是等它自然跑完。
                    # 循环每轮重挂 cancel_watch：任一工具完成或取消点燃都会从
                    # asyncio.wait 返回，取消在整波完成前始终被检查（旧实现单次
                    # FIRST_COMPLETED wait 后直接 gather 整波 —— 多工具轮次里
                    # 取消要等所有工具自然跑完才生效，抢占是死的）。
                    tool_tasks = [
                        asyncio.create_task(
                            self.tool_pipeline.execute_tool_call(
                                tc, session_id, task.id, executed_tools,
                                owner_id=user_id, owner_token=owner_token,
                            )
                        )
                        for tc in tc_list
                    ]
                    cancel_watch: Optional[asyncio.Task] = None
                    if task.cancel_token is not None:
                        cancel_watch = asyncio.create_task(task.cancel_token.wait())
                    exec_results: list = [_CANCELLED_TOOL] * len(tool_tasks)
                    cancelled = False
                    _wave_exc: Optional[BaseException] = None
                    _deadline_cancelled = False
                    try:
                        remaining: set = set(tool_tasks)
                        while remaining:
                            wait_set = set(remaining)
                            if cancel_watch is not None:
                                wait_set.add(cancel_watch)
                            # Review F12: the wave wait is bounded by the turn
                            # total budget (previously only checked between rounds).
                            done, _pending = await asyncio.wait(
                                wait_set, return_when=asyncio.FIRST_COMPLETED,
                                timeout=max(0.0, _turn_deadline - time.monotonic()),
                            )
                            if not done:
                                logger.warning(
                                    "[chat_execution_engine] turn budget exhausted mid-wave; "
                                    "cancelling %d in-flight tool(s) session=%s",
                                    len(remaining), session_id,
                                )
                                _deadline_cancelled = True
                                await self._cancel_and_await(remaining)
                                remaining = set()
                                break
                            if cancel_watch is not None and cancel_watch in done:
                                # F28: 抢占式取消 —— 同一批里已完成的工具先收走
                                # 结果（F9: 已完成 ≠ 已取消），未完成的立即 cancel。
                                cancelled = True
                                for t in done & remaining:
                                    idx = tool_tasks.index(t)
                                    try:
                                        exec_results[idx] = t.result()
                                    except Exception as e:  # noqa: BLE001
                                        exec_results[idx] = e
                                # P1: 有界等待 —— 顽固 straggler 不能拖住会话锁
                                await self._cancel_and_await(remaining)
                                remaining = set()
                                break
                            done_tools = done & remaining
                            remaining -= done_tools
                            for t in done_tools:
                                idx = tool_tasks.index(t)
                                try:
                                    exec_results[idx] = t.result()
                                except Exception as e:  # noqa: BLE001
                                    exec_results[idx] = e
                    except BaseException as _wave_e:  # noqa: BLE001 - re-raised below
                        _wave_exc = _wave_e
                        raise
                    finally:
                        # 外部取消（chat 协程被 cancel）时回收在飞工具与 watch。
                        # P1: 有界等待 —— 顽固 straggler 不能拖住会话锁。
                        await self._cancel_and_await(
                            [t for t in tool_tasks if not t.done()]
                        )
                        if cancel_watch is not None and not cancel_watch.done():
                            cancel_watch.cancel()
                            await self._cancel_and_await([cancel_watch])
                        if _wave_exc is not None and not isinstance(_wave_exc, StopAsyncIteration):
                            # audit #817 (non-stream F9 parity): during exception
                            # unwinding the zip-persist loop below is unreachable —
                            # harvest done-but-unprocessed tool results here and
                            # persist them so the outer repair only marks the truly
                            # interrupted tool_calls as「已取消」. Tools may have
                            # created layers / spawned durable jobs; their completed
                            # outcomes must survive the disconnect.
                            for _idx, _t in enumerate(tool_tasks):
                                if exec_results[_idx] is _CANCELLED_TOOL and _t.done() and not _t.cancelled():
                                    try:
                                        exec_results[_idx] = _t.result()
                                    except Exception as e:  # noqa: BLE001
                                        exec_results[_idx] = e
                            for _tc, _res in zip(tc_list, exec_results):
                                if _res is _CANCELLED_TOOL:
                                    continue
                                if isinstance(_res, Exception):
                                    _payload = f"Tool execution failed: {_res}"
                                else:
                                    _payload = _res.llm_payload
                                # #1717: 内存副本与 DB 同钳 100K —— 非流式
                                # unwind 路径此前把未截断 llm_payload 直接
                                # 驻进 messages（_sessions LRU），与流式
                                # audit4 #980 修复不对称。
                                _payload = _clamp_tool_payload(_payload)
                                if not standard_calls:
                                    continue  # XML path never persists tool rows (#376)
                                try:
                                    messages.append({
                                        "role": "tool",
                                        "tool_call_id": _tc.get("id", ""),
                                        "content": _payload,
                                    })
                                    await asyncio.wait_for(
                                        asyncio.shield(self._save_msg_async(
                                            session_id, "tool", "", None, _payload, _tc.get("id", ""),
                                        )),
                                        timeout=self._cancel_wait_timeout,
                                    )
                                except (asyncio.TimeoutError, asyncio.CancelledError):
                                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                                except Exception:  # noqa: BLE001
                                    logger.exception(
                                        "persist completed tool on unwind failed (session=%s)", session_id
                                    )

                    for tc, exec_res in zip(tc_list, exec_results):
                        if exec_res is _CANCELLED_TOOL:
                            continue  # 被抢占/未完成 —— 由 repair 以「已取消」补齐
                        # H-4（#859）非流式 parity：决策日志所需上下文（与流式路径对齐）
                        _dec_step_n: Optional[int] = None
                        _dec_fc: Optional[str] = None
                        _dec_ra: Optional[str] = None
                        # #1549：决策日志参数解码失败按空 dict（记录降级）；
                        # 经 best_effort 可见降级，不静默丢决策证据字段。
                        _dec_args = {}
                        with best_effort(
                            "decision-args-decode",
                            "chat-engine-decision-args-best-effort",
                        ):
                            _args_raw = (tc.get("function", {}) or {}).get("arguments") or "{}"
                            _dec_args = json.loads(_args_raw) if isinstance(_args_raw, str) else (_args_raw or {})
                        if isinstance(exec_res, Exception):
                            if cancelled:
                                continue  # 取消路径：已完成但失败的工具不写失败消息
                            logger.error("Tool execution parallel exception for %s: %s", tc, exec_res)
                            llm_payload = f"Tool execution failed: {exec_res}"
                        else:
                            llm_payload = exec_res.llm_payload
                            # R6-nonstreaming / R2：非流式路径同样只在“非可疑成功”
                            # 时推进计划（失败/空结果绝不打勾）。
                            if (
                                not getattr(self, "is_subagent_engine", False)  # P2-7：子代理不打勾父计划
                                and exec_res.outcome is not None
                                and exec_res.outcome.status == "ok"
                                and not _is_suspicious_result_fn(exec_res.outcome.raw_result)
                                # #716: display results whose cartographic
                                # authoring failed must not tick the plan —
                                # the map half is unfinished.
                                and not (
                                    isinstance(exec_res.outcome.raw_result, dict)
                                    and exec_res.outcome.raw_result.get("cartographic_authoring_failed")
                                )
                            ):
                                from app.services.chat import planner as _planner
                                step_n_matched = _planner.mark_step_done(
                                    session_id, exec_res.tool_name, self.registry
                                )
                                if step_n_matched is not None:
                                    # P3 #4：打勾后立即 best-effort 落盘（回合末
                                    # flush 仍保留，幂等）。崩溃/断连不丢 tick。
                                    await self._flush_plan(session_id)
                                _dec_step_n = step_n_matched
                            elif exec_res.outcome is not None and exec_res.outcome.status == "error":
                                _dec_fc, _dec_ra = self._classify_failure(exec_res.outcome)
                        # H-4（#859）：非流式工具决策日志（此前只有流式路径记录，
                        # logs/tool_decisions.jsonl 对非流式流量存在系统性盲区）。
                        _dec_outcome = getattr(exec_res, "outcome", None)
                        _dec_tool = getattr(exec_res, "tool_name", None) or (
                            (tc.get("function", {}) or {}).get("name") or "tool"
                        )
                        if _dec_outcome is not None:
                            self._log_tool_decision(
                                session_id, _round_index, message, _dec_tool, _dec_args,
                                _dec_outcome, len(tools or []),
                                step_n=_dec_step_n,
                                failure_class=_dec_fc,
                                recovery_action=_dec_ra,
                            )

                        if standard_calls:
                            # audit4 #980 非流式 parity（#1717）：内存副本与
                            # DB 同钳 100K —— 此前未截断的 llm_payload 直接进
                            # messages（_sessions LRU 会话历史），轮内重组时
                            # 全量重发，与 DB 截断版不一致。
                            db_save_content = _clamp_tool_payload(llm_payload)
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tc.get("id", ""),
                                "content": db_save_content,
                            })
                            await self._save_msg_async(session_id, "tool", "", None, db_save_content, tc.get("id", ""))
                        else:
                            tool_name = tc.get("function", {}).get("name", "tool") if isinstance(exec_res, Exception) else exec_res.tool_name
                            tool_result_msgs.append(f"{tool_name}: {llm_payload}")


                    if xml_calls and tool_result_msgs:
                        messages.append({
                            "role": "user",
                            "content": _fenced_xml_tool_results(tool_result_msgs),
                        })

                    if _deadline_cancelled:
                        # Review F12: deadline-cancelled tools leave orphan
                        # tool_calls; the next round check raises TurnTimeoutError.
                        await self._repair_orphaned_tool_calls(session_id, messages)
                    if cancelled:
                        # F9: 已完成工具的消息已在上方落库；这里只补真正孤儿的
                        # tool_call（幂等），随后以取消收尾本轮。
                        await self._repair_orphaned_tool_calls(session_id, messages)
                        _settle_cancel()  # cooperative cancel ≠ success
                        return {"session_id": session_id, "content": "任务已取消", **({"owner_token": owner_token} if owner_token else {})}
                    # #685: no-progress 熔断（非流式路径）
                    # 轮内是否至少有一个成功的新进展（status=="ok" 且非可疑结果）。
                    # 失败/重复/异常抛出的工具不算进展；若整轮无进展则 streak++
                    # 否则重置。达到阈值即 fail_task + FAILED/no_progress 诚实
                    # settle，并返回失败响应（由外层 chat() 透传为 FAILED Outcome）。
                    _has_progress = False
                    for _exec in exec_results:
                        if _exec is _CANCELLED_TOOL or isinstance(_exec, Exception):
                            continue
                        _st = getattr(getattr(_exec, "outcome", None), "status", None)
                        if _st == "ok" and not _is_suspicious_result_fn(getattr(_exec.outcome, "raw_result", None)):
                            _has_progress = True
                            break
                    _no_progress_streak = next_no_progress_streak(
                        _no_progress_streak, has_progress=_has_progress
                    )
                    if no_progress_should_stop(
                        _no_progress_streak, self._no_progress_threshold
                    ):
                        # 不再保存空内容；诚实失败（TurnEvidence 的 dedup
                        # 计数已在工具执行时记录，外层 settle 时随 evidence 可见）

                        self.tracker.fail_task(task.id, "no progress: repeated/failed tool results")
                        # 让外层 chat() 感知失败（通过异常），外层会在 except 中
                        # settle FAILED，这里先在 _chat_locked 内抛错
                        _dedup_n = 0
                        _ev_np = current_turn_evidence()
                        if _ev_np is not None:
                            _dedup_n = int(getattr(_ev_np, "deduped_tool_calls", 0) or 0)
                        raise NoProgressError(
                            f"no progress after {_no_progress_streak} rounds "
                            f"({_dedup_n} deduped repeated tool calls)"
                        )
                    continue
                else:
                    content = raw_content
                    # CORRECTNESS-4 移植到非流式路径：空补全（无 content 也无 tool_calls）
                    # 是 provider 异常，不是答案 —— 绝不保存空 assistant 消息也不 complete_task。
                    # 与流式路径同义：fail_task + 异常上抛，外层 chat() 将
                    # settle Outcome.FAILED（failure_class=empty_result）。
                    if _is_empty_completion(content, tc_list):
                        self.tracker.fail_task(task.id, "empty completion from provider")
                        raise EmptyCompletionError("empty completion from provider")

                    entry = {"role": "assistant", "content": content}
                    if reasoning:
                        entry["reasoning_content"] = reasoning
                    messages.append(entry)
                    await self._save_msg_async(session_id, "assistant", content, reasoning_content=reasoning)
                    self.tracker.complete_task(task.id)
                    # H-4（#859）非流式 parity：成功回合触发标题生成（此前仅
                    # 流式/Pi 路径生成，非流式会话标题永留「新对话」）。
                    self._fire_and_forget(self._generate_title, session_id, message)
                    return {"session_id": session_id, "content": content, "reasoning": reasoning, **({"owner_token": owner_token} if owner_token else {})}

            self.tracker.fail_task(task.id, "达到最大工具调用轮数")
            raise MaxRoundsExhaustedError("达到最大工具调用轮数")
        except (asyncio.CancelledError, GeneratorExit):
            # F8: 取消必须呈现为 cancelled 终态，而不是 failed。
            self.tracker.cancel(task.id)
            # F9: 补齐孤儿 tool_call，避免会话历史永久损坏。
            # P1: shield + 有界 wait_for —— 二次取消不能截断 repair 的中途写；
            # GC 驱动的 GeneratorExit 也不会因 except 内的 suspend 报
            # 'async generator ignored GeneratorExit'。aclose() 路径行为不变。
            try:
                await asyncio.wait_for(
                    asyncio.shield(
                        self._repair_orphaned_tool_calls(session_id, messages)
                    ),
                    timeout=self._cancel_wait_timeout,
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            raise
        except Exception:
            self.tracker.fail_task(task.id, "non-streaming chat exception")
            raise

    def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        import time as _time

        self._evict_idle_locks()
        # Lazy init: some tests construct the engine via __new__ and call
        # this directly; production __init__ always sets both dicts.
        if not hasattr(self, "_session_lock_last_used"):
            self._session_lock_last_used = {}
        self._session_lock_last_used[session_id] = _time.monotonic()
        return self._session_locks.setdefault(session_id, asyncio.Lock())

    def _reject_if_clearing(self, session_id: str) -> None:
        """Raise SessionClearingError if the session is mid-clear_session.

        P1: blocks NEW turn start for a clearing session — return a clean
        error, not a race into the delete.
        """
        if session_id in self._clearing_sessions:
            raise SessionClearingError(
                f"session {session_id} is being cleared; start a new turn after it completes"
            )

    async def _cancel_and_await(self, tasks: object, timeout: Optional[float] = None) -> None:
        """Cancel a batch of tool tasks and await them briefly (bounded).

        P1: a straggler tool that cannot be interrupted (worker thread parked
        in long GIS compute) would make ``await asyncio.gather(*tasks,
        return_exceptions=True)`` hold the session lock for the worker's full
        duration on cancel/disconnect. Cancel everything first, then await up
        to ``timeout`` seconds so the turn's cancel/finally path returns
        promptly and the session lock is released — stragglers finish whenever
        their workers return and their results are discarded. Task-level
        CancelledError is collected by asyncio.wait; a re-cancel of THIS task
        propagates as before.
        """
        if not tasks:
            return
        if timeout is None:
            timeout = self._cancel_wait_timeout
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.wait(tasks, timeout=timeout)

    async def chat_stream(
        self,
        message: str,
        session_id: Optional[str] = None,
        map_state: Optional[dict] = None,
        skill_name: Optional[str] = None,
        user_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """流式对话，yield SSE 格式事件含任务跟踪。

        H03 阶段化：本方法只是编排壳（admission → 锁等待 → 持锁 turn），
        阶段划分与阶段间状态契约见 :class:`StreamTurnContext` 与
        ``_stream_*`` 方法族。事件载荷形状由
        :class:`app.services.chat.sse_contracts.TurnEventEmitter` 统一定义；
        序列不变量（id 单调/终态唯一/plan_finalized 先于终态等）见
        sse_contracts 模块 docstring。行为红线：事件发射顺序、锁语义
        （RUN-03 全 turn 持锁）、取消语义（H-5/ADR-0052/F9/F28）与拆分前
        逐字节一致。
        """
        if not session_id:
            session_id = str(uuid.uuid4())

        # P1: 快速路径拒绝 clearing 中的 session 的新 turn（避免
        # _get_or_create_session 的 DB 副作用）；权威检查在持锁后再次执行。
        self._reject_if_clearing(session_id)

        # P1（deep-review）：turn 任务注册先于任何 await（锁等待 / 冷缓存
        # _get_or_create_session 的 DB 加载）—— clear_session 在该空窗内才能
        # 发现并 quiesce 本 turn；_stream_turn_locked 拿锁后会夺回注册。
        _prior_turn_task = self._active_turn_tasks.get(session_id)
        _turn_task = _turn_reg.register_active_turn_task(self._active_turn_tasks, session_id)

        # RUN-03: the session lock now covers the ENTIRE turn (not just
        # map_state setup), serializing concurrent requests on the same
        # session_id — messages.append / executed_tools writes were previously
        # racing between two turns. Holding an asyncio.Lock across yield is
        # safe: the lock is released via async-with __aexit__ when the
        # generator is closed (aclose) or when the turn ends.
        # deep-review（并发/运行时）+ Review F2：子代理微会话仅在父 turn 已
        # 持有同一 session 的非重入锁时跳过会话锁（语义同 chat() 的 F2 门控）
        # —— 否则子引擎再取必自阻塞；父未持锁（独立运行）时仍诚实取锁。
        lock = (
            NoOpSessionLock()
            if getattr(self, "is_subagent_engine", False)
            and _parent_holds_session_lock(session_id)
            else session_lock(session_id)
        )
        # #554 defect 1 (legacy sibling): the per-session lock is held for the
        # ENTIRE turn (RUN-03 above), so a same-session concurrent second
        # request blocks here with zero bytes on the wire — the SSE headers
        # already flushed, and idle-timeout proxies reset the silent
        # connection. Poll the lock and emit the engine's established
        # keep_alive event at the planner keepalive cadence until acquired;
        # the pre-acquired adapter below keeps the ``async with`` semantics.
        acquired_lock: Optional[_AcquiredLock] = None
        # ADR-0223 D4：锁外 host-neutral settle 的 turn 事实（早失败/未参与
        # kernel 台账的 turn 保持 None 跳过）。
        ctx: Optional["StreamTurnContext"] = None
        # #1646：acquire 任务跨轮询复用、绝不被 keepalive 轮询取消。旧形态
        # ``wait_for(lock.acquire(), 10s)`` 超时取消的是「正在 acquire 的
        # 任务」：前一个 turn 放锁与 10s 超时同刻时，锁已被授予给该（随即
        # 被取消的）任务而无人释放 —— in-process 模式下同 session 后续每个
        # turn 都排在这把永不释放的锁后（30s 预算耗尽 → LockContentionError
        # 误报 → 再排队，直至进程重启）；Redis 模式下已 nx 写入的 key 随
        # 属主取消失去 renewer，TTL 内同 session 楔死。shield 让超时只取消
        # 「等待」而不取消「获取」；生成器退出时的诚实回收见下方 finally。
        _acquire_task: Optional[asyncio.Task] = None
        try:
            while True:
                if _acquire_task is None or (
                    _acquire_task.done()
                    and not _acquire_task.cancelled()
                    and _acquire_task.exception() is not None
                ):
                    # 首次获取；或上一次 acquire 已永久失败（如 30s 争用预算
                    # 耗尽抛 LockContentionError）—— 换一个新 acquire 重试，
                    # 保持旧形态「每轮一次获取尝试」的节奏（死任务不复用：
                    # wait_for 对同一失败任务立即重抛，keepalive 会退化成紧旋）。
                    _acquire_task = asyncio.ensure_future(lock.acquire())
                try:
                    await asyncio.wait_for(
                        asyncio.shield(_acquire_task), timeout=_PLANNER_KEEPALIVE_S
                    )
                    break
                except asyncio.TimeoutError:
                    yield sse_event("keep_alive", {"message": "ping"})

            # #1218（audit3 A-7）：单一适配器实例 —— 此前连续构造三个
            # _AcquiredLock（两次死赋值），二次释放仅靠 locked() 防护兜底。
            acquired_lock = _AcquiredLock(lock)
            async with acquired_lock:
                ctx = StreamTurnContext(
                    engine=self,
                    session_id=session_id,
                    message=message,
                    user_id=user_id,
                    project_id=project_id,
                    skill_name=skill_name,
                    map_state=map_state,
                    engine_lock=lock,
                )
                _phase_gen = self._stream_turn_locked(ctx)
                try:
                    async for event in _phase_gen:
                        yield event
                except BaseException:
                    await _phase_gen.aclose()
                    raise
        finally:
            if _acquire_task is not None and acquired_lock is None:
                # #1646 生成器退出的诚实回收（await 允许、yield 不允许）：
                # 未进入 turn 主体而 acquire 已授予（生成器在轮询 yield 处被
                # 关闭）→ 立即释放；仍在途 → 挂完成回调，授予即刻释放。绝不
                # cancel：取消一个「恰好此刻被授予」的 acquire 正是本 issue
                # 的根因（锁留给死任务）—— shield 的语义本就是获取任务比
                # 等待者长寿，回收靠回调而非取消。回调同时取回任务异常，
                # 避免 GC 期 "exception was never retrieved" 告警。
                def _release_if_granted(task: "asyncio.Task") -> None:
                    if not task.cancelled() and task.exception() is None:
                        lock.release()

                if _acquire_task.done():
                    _release_if_granted(_acquire_task)
                else:
                    _acquire_task.add_done_callback(_release_if_granted)
            if acquired_lock is not None:
                acquired_lock.release()
            # ADR-0223 D4：host-neutral settle 效果在引擎会话锁释放之后执行
            # （效果函数内部自取同一把非重入锁；锁内 _stream_settle_finally
            # 的 safe_end_turn 已预终态化，S1）。never-raise、有界预算，绝不
            # 在生成器清理路径上二次抛错。
            if ctx is not None and getattr(ctx, "hk_lock_token", None) is not None:
                # #1549：清理路径绝不抛错；settle 失败经 best_effort 可见降级。
                with best_effort(
                    "post-lock-settle",
                    "chat-engine-post-lock-settle-best-effort",
                    ctx={"session": ctx.session_id},
                ):
                    from app.services.harness_kernel import legacy_adapter

                    await legacy_adapter.settle_after_lock(
                        ctx.session_id, ctx.turn_id, rt_ev=ctx.rt_ev
                    )
            # P1（deep-review）：早注册的兜底注销 —— 覆盖锁等待期断连/取消、
            # 以及未进入 turn 主体的异常路径；正常路径已由
            # _stream_settle_finally 注销，此处幂等。死于锁等待（未拿到锁）
            # 时还原先前注册（red-team P1）—— 在跑 turn 不得因 waiter 死亡
            # 而被注销。
            _turn_reg.abandon_active_turn_registration(
                self._active_turn_tasks, session_id, _turn_task, _prior_turn_task,
                entered=acquired_lock is not None)

    async def _stream_turn_locked(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        """持锁后的完整 turn：context setup → turn 身份 → planner → 工具循环 →
        收尾。try/except/finally 的唯一所有者（断连/失败/结算语义集中于此）。"""
        self._reject_if_clearing(ctx.session_id)
        # P1（deep-review）：注册先于 _get_or_create_session 的 DB 加载挂起点
        # —— 并拿锁后夺回注册（早注册在 chat_stream 入口，可能被并发请求
        # 覆盖）。原实现注册在该 await 之后，clear 在空窗内删行后不再
        # quiesce，在飞消息可复活已删除的会话。
        _turn_reg.register_active_turn_task(self._active_turn_tasks, ctx.session_id)
        ctx.messages = await self._get_or_create_session(ctx.session_id, user_id=ctx.user_id)
        if ctx.map_state:
            await self._persist_map_state(ctx.session_id, ctx.map_state)
            from app.services.viewport_naming import schedule_populate_from_map_state
            schedule_populate_from_map_state(ctx.map_state)

        self._apply_skill(ctx.messages, ctx.skill_name)
        ctx.messages.append({"role": "user", "content": ctx.message})
        await self._save_msg_async(ctx.session_id, "user", ctx.message)

        self._stream_bind_turn_identity(ctx)
        # ADR-0180：先初始化（review R8）—— register 抛出时 finally
        # 的 `if ctx.hk_lock_token` 不得 AttributeError 掩盖原始异常。
        ctx.hk_lock_token = None
        try:
            # register inside the try so a raise here still reaches the
            # finally that exits the CMs (no ContextVar leak window).
            TURN_EVIDENCE.register(ctx.rt_ev)
            # ADR-0180：绑定已持锁（同 chat()；锁非重入）。子代理
            # 微会话不参与父会话计划语义（P2-7 同源）。
            ctx.hk_lock_token = (
                None
                if getattr(self, "is_subagent_engine", False)
                else legacy_bind_engine_lock(ctx.session_id, ctx.lock)
            )
            if ctx.hk_lock_token is not None:
                # #1549：begin_turn 投影失败经 best_effort 可见降级
                # （best-effort，绝不阻断）。
                with best_effort(
                    "harness-begin-turn",
                    "chat-engine-harness-begin-turn-best-effort",
                    ctx={"session": ctx.session_id},
                ):
                    from app.services.harness_kernel import legacy_adapter

                    await legacy_adapter.begin_turn(
                        ctx.session_id, ctx.turn_id, message=ctx.message
                    )
            owner_token = self.get_session_owner_token(ctx.session_id)
            ctx.owner_token = owner_token
            ctx.emitter = TurnEventEmitter(
                session_id=ctx.session_id, turn_id=ctx.turn_id
            )
            yield ctx.emitter.task_start(ctx.task.id, owner_token=owner_token)

            # #435: 规划阶段心跳泵 + ARCH-14 投影转发 + plan_ready。
            _phase_gen = self._stream_planner_phase(ctx)
            try:
                async for event in _phase_gen:
                    yield event
            except BaseException:
                await _phase_gen.aclose()
                raise
            if ctx.turn_finished:
                return

            # #684：捕获本用户轮原始消息与 turn_id，用于按用户轮衰减与固定关键词源
            ctx.turn_start_user_message = ctx.message
            _rt2 = rt_ctx.current_runtime_context()
            ctx.turn_id_for_catalog = (
                _rt2.turn_id if _rt2 and _rt2.turn_id else ctx.turn_id
            )
            # H-2（#857）：流式回合总墙钟预算（legacy=900s；Pi 侧为
            # PI_TURN_TOTAL_TIMEOUT=300s，#910 收紧——两预算刻意独立，见 AH-P2-1）。
            ctx.turn_deadline = time.monotonic() + self._turn_total_timeout_s

            _phase_gen = self._stream_rounds(ctx)
            try:
                async for event in _phase_gen:
                    yield event
            except BaseException:
                await _phase_gen.aclose()
                raise
        except (asyncio.CancelledError, GeneratorExit):
            await self._stream_on_disconnect(ctx)
            raise
        except Exception:
            self._stream_on_failure(ctx)
            raise
        finally:
            await self._stream_settle_finally(ctx)

    def _stream_bind_turn_identity(self, ctx: "StreamTurnContext") -> None:
        """Runtime observability: bind turn identity + evidence for the legacy
        stream turn (manual CM enter/exit — reset happens in the settle
        finally, which is correct for ContextVar token reset under any exit
        path)."""
        ctx.task = self.tracker.create(ctx.session_id, ctx.message)
        ctx.turn_id = rt_ctx.new_turn_id()
        ctx.run_id = rt_ctx.new_run_id()
        _pctx = rt_ctx.current_runtime_context()
        ctx.rt_ev = TurnEvidence(
            request_id=_pctx.request_id if _pctx else None,
            session_id=ctx.session_id, turn_id=ctx.turn_id, run_id=ctx.run_id,
        )
        ctx.rt_cm = rt_ctx.bind_runtime_context(turn_id=ctx.turn_id, run_id=ctx.run_id)
        ctx.tev_cm = bind_turn_evidence(ctx.rt_ev)
        ctx.rt_cm.__enter__()
        ctx.tev_cm.__enter__()

    async def _stream_planner_phase(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        """规划阶段：后台 _maybe_plan + keepalive 泵（#435）+ H-5 取消监听 +
        ARCH-14 SessionPlan 投影转发 + plan_ready。取消时发
        task_cancelled/done 并置 ``ctx.turn_finished``。"""
        task = ctx.task
        session_id = ctx.session_id
        plan_wait = asyncio.create_task(
            self._maybe_plan(session_id, ctx.message, ctx.messages)
        )
        # H-5（#860）：规划等待期也监听 cancel token——此前取消要等
        # planner LLM 返回（非流式 call_llm 平顶 120s）才在下一轮生效。
        _plan_cancel_watch: Optional[asyncio.Task] = None
        if task.cancel_token is not None:
            _plan_cancel_watch = asyncio.create_task(task.cancel_token.wait())
        try:
            while not plan_wait.done():
                _plan_wait_set = {plan_wait}
                if _plan_cancel_watch is not None:
                    _plan_wait_set.add(_plan_cancel_watch)
                # FIRST_COMPLETED：cancel_watch 率先完成（取消到达）时
                # 立即返回，不等 plan_wait 自然结束（默认 ALL_COMPLETED
                # 会等满 planner 时长）。
                await asyncio.wait(
                    _plan_wait_set,
                    timeout=_PLANNER_KEEPALIVE_S,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if _plan_cancel_watch is not None and _plan_cancel_watch.done():
                    plan_wait.cancel()
                    try:
                        await plan_wait
                    except BaseException:  # noqa: BLE001 — 取消路径
                        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                    _settle_cancel()  # cooperative cancel ≠ success
                    yield ctx.emitter.task_cancelled(task.id)
                    yield ctx.emitter.done()
                    ctx.turn_finished = True
                    return
                if not plan_wait.done():
                    yield ctx.emitter.keep_alive()
                    logger.debug("SSE Heartbeat sent for planner phase")
            ctx.plan = plan_wait.result()
        finally:
            if not plan_wait.done():
                plan_wait.cancel()
                try:
                    await plan_wait
                except BaseException:  # noqa: BLE001 — consumer already exiting
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            if _plan_cancel_watch is not None and not _plan_cancel_watch.done():
                _plan_cancel_watch.cancel()
                try:
                    await _plan_cancel_watch
                except BaseException:  # noqa: BLE001
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        # ARCH-14: forward the K4 adapter's SessionPlan projection
        # events into the legacy SSE stream (Pi parity). Previously
        # the adapter's return value was discarded, so the panel
        # only saw new step rows on the next hydration.
        _plan_projection_events = self._pop_plan_projection_events(session_id)
        if _plan_projection_events:
            try:
                from app.services.session_plan import events_to_sse

                _plan_sse = events_to_sse(_plan_projection_events, session_id)
                if _plan_sse:
                    yield _plan_sse
            except Exception as e:  # noqa: BLE001 — projection is additive
                logger.warning(
                    "[chat_execution_engine] SessionPlan SSE forward failed session=%s: %s",
                    session_id, e,
                )
        ctx.plan_existed_this_turn = ctx.plan is not None
        if not ctx.plan_existed_this_turn:
            from app.services.chat import planner as _planner_ctx
            ctx.plan_existed_this_turn = _planner_ctx.get_plan(session_id) is not None
        try:
            if ctx.plan is not None:
                yield ctx.emitter.plan_ready(
                    task.id,
                    ctx.plan.intent,
                    ctx.plan.domains,
                    [
                        # P3-2/P2-6：done 取投影的真实打勾状态（恢复出的
                        # 计划带已完成步骤），不再硬编码 False。
                        {"n": s.n, "goal": s.goal,
                         "tool_family": s.tool_family if s.tool_family is not None else "core",
                         "done": s.done}
                        for s in ctx.plan.steps
                    ],
                )
        except Exception as e:
            logger.warning(f"[chat_execution_engine] plan_ready 发送失败: {e}")

    async def _stream_rounds(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        """LLM/工具主循环（#685 no-progress 熔断、H-2 总预算在上游检查）。"""
        for round_index in range(self.max_rounds):
            # H-2：总预算耗尽的诚实收尾（failure_class=turn_timeout）。
            if time.monotonic() > ctx.turn_deadline:
                _phase_gen = self._stream_finish_turn_timeout(ctx)
                try:
                    async for event in _phase_gen:
                        yield event
                except BaseException:
                    await _phase_gen.aclose()
                    raise
                return
            _phase_gen = self._stream_single_round(ctx, round_index)
            try:
                async for event in _phase_gen:
                    yield event
            except BaseException:
                await _phase_gen.aclose()
                raise
            if ctx.turn_finished:
                return
        _phase_gen = self._stream_finish_max_rounds(ctx)
        try:
            async for event in _phase_gen:
                yield event
        except BaseException:
            await _phase_gen.aclose()
            raise

    async def _stream_single_round(
        self, ctx: "StreamTurnContext", round_index: int
    ) -> AsyncGenerator[str, None]:
        """一轮：选工具 → 组装上下文 → 取消检查 → token 流 → 工具波/终答。"""
        session_id = ctx.session_id
        message = ctx.message
        task = ctx.task
        # tools 先选（含 tools payload 软计入估算），再组装上下文
        # #684：关键词源固定为本 turn 原始用户消息，turn_id 按用户轮衰减
        tools = self._select_tools(
            session_id, ctx.messages,
            turn_start_user_message=ctx.turn_start_user_message,
            turn_id=ctx.turn_id_for_catalog,
        )
        _t_ctx = time.perf_counter()
        messages_with_context = await self._compose_request_messages(
            session_id, ctx.messages, project_id=ctx.project_id, user_id=ctx.user_id, tools=tools,
        )
        _ev = current_turn_evidence()
        if _ev is not None:
            _ev.add_context_ms((time.perf_counter() - _t_ctx) * 1000.0)

        if self.tracker.is_cancelled(task.id):
            pf = ctx.plan_finalized_event()
            if pf:
                yield pf
            _settle_cancel()  # cooperative cancel ≠ success
            yield ctx.emitter.task_cancelled(task.id)
            ctx.turn_finished = True
            return

        assistant_msg: dict = {}
        # Phase 8: token 事件批处理。LLM 流式输出每个 token 产生一条 SSE
        # （= 一次 HTTP write）；SSEBatcher 按 32 条 / 80ms 窗口合并为更少
        # 更大的 write，降低网络与前端解析开销。只合并 token 热路径——
        # 结构事件（step_start/step_result/...）保持逐条 yield，前端事件
        # 语义不变。done 到来时 flush 尾部，保证流式内容完整到达。
        token_batcher = SSEBatcher(max_events=32, max_delay_s=0.08)
        _t_llm = time.perf_counter()
        _ttft_ms: Optional[float] = None
        # #409: heartbeat + lossless error path for the token stream.
        #   - _stream_with_token_keepalive yields a keep_alive event after
        #     _LLM_TOKEN_KEEPALIVE_S of provider silence, so SSE proxies with
        #     a ~60s idle timeout don't kill a stalled-but-alive turn;
        #   - an exception mid-stream flushes the batched tokens BEFORE
        #     propagating, so the route's error event follows the partial
        #     content instead of replacing it (the tokens were already
        #     produced by the provider; dropping them silently lost
        #     client-visible content).
        try:
            async for event_type, event_data in _stream_with_token_keepalive(
                self._call_llm_stream(messages_with_context, tools),
                timeout_s=_LLM_TOKEN_KEEPALIVE_S,
                cancel_token=task.cancel_token,
            ):
                if event_type == "token":
                    if _ttft_ms is None:
                        _ttft_ms = (time.perf_counter() - _t_llm) * 1000.0
                        if _ev is not None:
                            _ev.mark_first_event()
                    token_batcher.push(ctx.emitter.token(
                        event_data["content"],
                        event_data.get("is_reasoning", False),
                    ))
                    async for chunk in token_batcher.drain():
                        yield chunk
                elif event_type == "done":
                    if event_data.get("finish_reason") == "length":
                        raise ProviderStreamTruncated("provider output exceeded its token budget; response is incomplete")
                    # 收尾：冲刷尾部 token，保证流式内容完整到达前端
                    for chunk in token_batcher.flush():
                        yield chunk
                    assistant_msg = event_data["message"]
                    # audit4 #985: 流式 usage 帧（stream_options
                    # include_usage）经 done 事件透传，落 evidence 记账
                    if _ev is not None:
                        _ev.add_llm_usage(event_data.get("usage"))
                    # ADR-0335 WP4：流式轮同样入账（done 帧无 wire model/id
                    # —— 二次路由解析被否（避免第二决策），token 分项照记、
                    # 目录价如实 unknown；非流式轮带 model 可估价）。
                    from app.services.chat.model_runtime.usage_ledger import (
                        record_out_of_band_call as _record_engine_loop_usage,
                    )

                    _record_engine_loop_usage(
                        session_id=session_id,
                        caller="legacy_host_engine_main_loop",
                        response={"usage": event_data.get("usage")},
                    )
                elif event_type == "keep_alive":
                    # #409: provider silent for _LLM_TOKEN_KEEPALIVE_S
                    # — heartbeat the wire so idle proxies don't kill
                    # the stream (same event the tool-wave wait uses).
                    yield sse_event("keep_alive", event_data)
            # Cleanup awaits in the helper can race with a final DELETE.
            if task.cancel_token is not None:
                task.cancel_token.raise_if_cancelled()
        except OperationCancelled:
            for chunk in token_batcher.flush():
                yield chunk
            for event in ctx.cancelled_events(_settle_cancel, include_done=True):
                yield event
            return
        except Exception:
            # #409: mid-stream failure — flush the batched tokens
            # BEFORE the exception reaches the route (which yields
            # its error event after our stream), so the client sees
            # the partial answer, not just the error. A client
            # disconnect (CancelledError — BaseException) skips
            # this: the connection is gone, so the buffered tokens
            # are dropped with the generator frame.
            for chunk in token_batcher.flush():
                yield chunk
            raise

        if _ev is not None:
            _ev.add_llm_round(
                total_ms=(time.perf_counter() - _t_llm) * 1000.0,
                ttft_ms=_ttft_ms,
            )

        standard_calls = assistant_msg.get("tool_calls") or []
        xml_calls: list[dict] = []

        raw_content = assistant_msg.get("content") or ""
        reasoning = assistant_msg.get("reasoning") or assistant_msg.get("reasoning_content") or ""

        if not standard_calls:
            if "minimax:tool_call" in raw_content and _xml_tool_calls_allowed():
                xml_calls = _parse_minimax_xml_tool_calls(raw_content)

        tc_list = standard_calls or xml_calls

        if tc_list:
            content_text = raw_content
            if xml_calls:
                content_text = re.sub(r'\s*minimax:tool_call[\s\S]*', '', content_text).strip()

            if content_text:
                yield ctx.emitter.content("\n")

            entry: dict = {"role": "assistant", "content": content_text}
            if reasoning:
                entry["reasoning_content"] = reasoning
            if standard_calls:
                entry["tool_calls"] = standard_calls
            ctx.messages.append(entry)
            # #376: 同非流式路径 —— XML 工具响应不落库，assistant 行
            # 只带 standard_calls（XML 路径为 None），避免重放历史
            # 出现孤儿 assistant.tool_calls 损坏会话。
            await self._save_msg_async(session_id, "assistant", content_text, standard_calls or None, reasoning_content=reasoning)

            ctx.standard_calls = standard_calls
            ctx.wave_flushed = False
            _phase_gen = self._stream_tool_wave(
                ctx, round_index, tools, tc_list, standard_calls, owner_token=ctx.owner_token,
            )
            try:
                async for event in _phase_gen:
                    yield event
            except BaseException:
                await _phase_gen.aclose()
                raise
            if ctx.turn_finished:
                return

            if xml_calls and ctx.tool_result_msgs:
                ctx.messages.append({
                    "role": "user",
                    "content": _fenced_xml_tool_results(ctx.tool_result_msgs),
                })

            # #685: 流式 no-progress 熔断（与非流式同形）
            # 以 pending_tools 轮内是否至少有一个“非可疑成功”判进展。
            # 注意：repeated 的 step 在上面的分发里已被 complete_step
            # （RUN-02 修复把所有终态都落盘），所以不能仅用
            # completed 判定；需要看 dedup/重复语义。最可靠的是看
            # completion_results 里的 slim_event 是否带 "note": "Loop blocked"
            #（即 dispatch 返回 repeated）；带 note 的不算进展。
            _stream_has_progress = False
            for _p in ctx.pending_tools:
                _sid = _p["step"].id
                _cr = ctx.completion_results.get(_sid)
                if not _cr:
                    continue
                # 若该 step 的 slim_event 携带 dedup note，说明是 repeated
                _task_info = self.tracker.get(task.id)
                if _task_info is None:
                    continue
                _st = next((s for s in _task_info.steps if s.id == _sid), None)
                if _st is None:
                    continue
                # failed 一律不算进展；completed 但 result 含 note=Loop blocked 也不算
                if _st.status.value == "failed":
                    continue
                if _st.status.value == "completed":
                    _raw = _st.result
                    if isinstance(_raw, dict) and _raw.get("note") == "Loop blocked":
                        continue
                    # 可疑结果（空/失败形态）也不算进展——与非流式
                    # 同一谓词（is_suspicious_result 含空要素形态）
                    if isinstance(_raw, dict) and _raw.get("success") is False:
                        continue
                    if _is_suspicious_result_fn(_raw):
                        continue
                    _stream_has_progress = True
                    break
            ctx.no_progress_streak = next_no_progress_streak(
                ctx.no_progress_streak,
                has_progress=_stream_has_progress,
            )
            if no_progress_should_stop(
                ctx.no_progress_streak,
                self._no_progress_threshold,
            ):
                _phase_gen = self._stream_finish_no_progress(ctx)
                try:
                    async for event in _phase_gen:
                        yield event
                except BaseException:
                    await _phase_gen.aclose()
                    raise
                return
        else:
            content = raw_content

            # CORRECTNESS-4: an empty completion (no content, no
            # tool calls) is a provider anomaly, not an answer —
            # the old path saved an empty assistant message and
            # reported success. Fail the turn truthfully so the
            # client retries instead of showing an empty bubble.
            # H-6（#861）：谓词统一走 _is_empty_completion（含
            # strip，纯空白补全不再被当成功收尾）。
            if _is_empty_completion(content, tc_list):
                _phase_gen = self._stream_finish_empty_completion(ctx)
                try:
                    async for event in _phase_gen:
                        yield event
                except BaseException:
                    await _phase_gen.aclose()
                    raise
                return

            entry = {"role": "assistant", "content": content}
            if reasoning:
                entry["reasoning_content"] = reasoning
            ctx.messages.append(entry)
            await self._save_msg_async(session_id, "assistant", content, reasoning_content=reasoning)

            yield ctx.emitter.content("", streaming_done=True)

            pf = ctx.plan_finalized_event()
            if pf:
                yield pf
            self.tracker.complete_task(task.id)
            ctx.rt_ev.settle(Outcome.SUCCEEDED)
            yield ctx.emitter.task_complete(
                task.id, len(task.steps), content[:100],
            )
            yield ctx.emitter.done()
            self._fire_and_forget(self._generate_title, session_id, message)
            ctx.turn_finished = True

    async def _stream_tool_wave(
        self,
        ctx: "StreamTurnContext",
        round_index: int,
        tools: Optional[list],
        tc_list: list[dict],
        standard_calls: list[dict],
        *,
        owner_token: Optional[str],
    ) -> AsyncGenerator[str, None]:
        """一轮内的并行工具分发（Phase 1 发起 / Phase 2 完成序消费 /
        Phase 3 原序落库）+ ADR-0052 抢占式取消 + F9/F28 断连落库语义。"""
        session_id = ctx.session_id
        task = ctx.task
        message = ctx.message

        # ── 并行工具分发 (Phase 8) ─────────────────────────────────────
        # 原实现按 tc 顺序逐条 await execute_tool_call：LLM 一次返回 N 个
        # 独立工具调用时串行执行（总耗时 = N 个工具耗时之和）。现在：
        #   Phase 1: 顺序发出每个工具的 step_start/tool_call（保持前端
        #            认知顺序），同时为每个工具创建 asyncio.Task 并发执行；
        #   Phase 2: asyncio.wait 按完成顺序消费结果，完成即流式推送
        #            step_result/step_error/plan_step_done/tool_result；
        #   Phase 3: 全部完成后按原始 tc 顺序对齐 LLM 上下文 messages
        #            + 落库（LLM 按 tool_call_id 对齐，顺序必须与请求一致）。
        # 取消语义：任一完成事件后检查 is_cancelled（不再启动新任务并
        # cancel 未完成任务）；生成器被外部取消时 finally 清理全部任务。
        # ───────────────────────────────────────────────────────────────
        executed_tools = ctx.executed_tools
        pending_tools: list[dict] = []  # 保持原始 tc 顺序
        ctx.pending_tools = pending_tools
        ctx.tool_result_msgs = []
        for tc in tc_list:
            tool_name = tc["function"]["name"]
            tool_args_raw = tc["function"]["arguments"]

            try:
                tool_args_dict = json.loads(tool_args_raw) if isinstance(tool_args_raw, str) else tool_args_raw
            except (json.JSONDecodeError, TypeError) as e:
                _arg_preview = tool_args_raw[:200] if isinstance(tool_args_raw, (str, bytes)) else tool_args_raw
                logger.warning(f"工具参数解析失败 tool={tool_name} raw={repr(_arg_preview)}: {e}")
                tool_args_dict = {}

            step = self.tracker.start_step(task.id, tool_name, tool_args_dict)
            yield ctx.emitter.step_start(
                task.id, step.id, len(task.steps), tool_name,
            )
            yield ctx.emitter.tool_call(tool_name, tool_args_raw)

            pipeline_task = asyncio.create_task(
                # RUN-02: chat_stream already opened the step (start_step
                # above) and owns its terminal transition via
                # complete_step/fail_step — pass it in so the pipeline
                # does NOT open a second track_step (which previously
                # doubled task.steps and desynced step_id in SSE).
                self.tool_pipeline.execute_tool_call(
                    tc, session_id, task.id, executed_tools,
                    pre_created_step=step,
                    owner_id=ctx.user_id,
                    owner_token=owner_token,
                )
            )
            pending_tools.append({
                "tc": tc,
                "step": step,
                "tool_name": tool_name,
                "tool_args_dict": tool_args_dict,
                "task": pipeline_task,
            })

        all_tasks = {p["task"] for p in pending_tools}
        task_to_pending = {p["task"]: p for p in pending_tools}
        completion_results: dict[str, dict] = {}  # step.id -> {tc, msg_result_str}
        ctx.completion_results = completion_results
        # audit #817: False while this wave's completed tools are
        # not yet persisted — the disconnect path reads it to
        # decide whether a F9-parity persist is still needed.
        ctx.wave_flushed = False

        # ADR-0052 抢占式取消：以前只在「某个工具跑完之后」才检查
        # is_cancelled，所以用户点 Cancel 要等当前工具自然结束
        # （长 GIS 计算 30–60s）。现在把 token.wait() 一起放进
        # asyncio.wait —— 取消到达即刻 cancel 全部在飞任务，
        # CPU/worker 立即释放，而不是只把 UI 状态改成已取消。
        cancel_watch: Optional[asyncio.Task] = None
        if task.cancel_token is not None:
            cancel_watch = asyncio.create_task(task.cancel_token.wait())

        _deadline_cancelled = False
        try:
            remaining: set[asyncio.Task] = set(all_tasks)
            while remaining:
                # Review F12: enforce the turn total budget INSIDE the tool
                # wave — cancel in-flight tools once it is exhausted (they
                # surface as step_cancelled; the next round check then closes
                # the turn honestly as turn_timeout).
                _turn_deadline = getattr(ctx, "turn_deadline", 0.0) or 0.0
                if not _deadline_cancelled and _turn_budget_exhausted_cancel(
                    remaining, _turn_deadline, session_id
                ):
                    _deadline_cancelled = True
                wait_set = set(remaining)
                if cancel_watch is not None:
                    wait_set.add(cancel_watch)
                _wait_timeout = _wave_wait_timeout(_turn_deadline, _deadline_cancelled)
                done, _pending = await asyncio.wait(
                    wait_set, timeout=_wait_timeout, return_when=asyncio.FIRST_COMPLETED
                )

                done_tools = done & remaining
                remaining -= done_tools
                cancel_fired = cancel_watch is not None and cancel_watch in done
                if not done_tools and not cancel_fired:
                    yield ctx.emitter.keep_alive()
                    logger.debug("SSE Heartbeat sent for parallel tool wave")
                    continue
                for t in done_tools:
                    p = task_to_pending[t]
                    step = p["step"]
                    tool_name = p["tool_name"]
                    tool_args_dict = p["tool_args_dict"]

                    try:
                        exec_res = t.result()
                    except asyncio.CancelledError:
                        # F7/F8: 被抢占取消的 step 记 cancelled，不留 running
                        # #1549：记账失败经 best_effort 可见降级（step 台账
                        # 缺席不再是无痕 pass）。
                        with best_effort(
                            "tracker-cancel-step",
                            "chat-engine-tracker-cancel-step-best-effort",
                        ):
                            self.tracker.cancel_step(task.id, step.id)
                        yield ctx.emitter.step_cancelled(task.id, step.id, tool_name)
                        continue
                    except Exception as e:  # noqa: BLE001 防御（execute_tool_call 内部已兜底）
                        logger.error(f"[chat_execution_engine] tool task raised for {tool_name}: {e}")
                        self.tracker.fail_step(task.id, step.id, str(e))
                        fc, ra = self._classify_failure(
                            outcome=None, exception=e
                        )
                        yield ctx.emitter.step_error(
                            task.id, step.id, tool_name, str(e),
                            failure_class=fc,
                            recovery_action=ra,
                            error_class=error_class_for_tool_failure(fc),
                        )
                        continue

                    outcome = exec_res.outcome

                    # R2 (design-v3 §2)：只有“非可疑成功”才推进计划步骤；
                    # 失败 / 重复 / 校验错误 / 空结果绝不打勾。
                    from app.services.chat import planner as _planner
                    step_n_matched = None
                    failure_class: Optional[str] = None
                    recovery_action: Optional[str] = None
                    if (
                        outcome.status == "ok"
                        and not _is_suspicious_result_fn(outcome.raw_result)
                        and not (
                            isinstance(outcome.raw_result, dict)
                            and outcome.raw_result.get("cartographic_authoring_failed")  # #716
                        )
                        and not getattr(self, "is_subagent_engine", False)  # P2-7
                    ):
                        step_n_matched = _planner.mark_step_done(
                            session_id, tool_name, self.registry
                        )
                        if step_n_matched is not None:
                            # P3 #4：打勾后立即 best-effort 落盘
                            # （回合末 flush 仍保留，幂等）。
                            await self._flush_plan(session_id)
                    elif outcome.status == "error":
                        failure_class, recovery_action = self._classify_failure(outcome)
                    self._log_tool_decision(
                        session_id, round_index, message, tool_name,
                        tool_args_dict, outcome, len(tools or []),
                        step_n=step_n_matched,
                        failure_class=failure_class,
                        recovery_action=recovery_action,
                    )
                    try:
                        if step_n_matched is not None:
                            yield ctx.emitter.plan_step_done(task.id, step_n_matched)
                    except Exception as e:
                        logger.warning(f"[chat_execution_engine] plan_step_done 发送失败: {e}")

                    msg_result_str = outcome.llm_payload

                    if getattr(exec_res, "cancelled", False):
                        # F8: 取消不是工具故障 —— step 记 cancelled
                        # 并发 step_cancelled，区别于 step_error。
                        # #1549：记账失败经 best_effort 可见降级。
                        with best_effort(
                            "tracker-cancel-step",
                            "chat-engine-tracker-cancel-step-best-effort",
                        ):
                            self.tracker.cancel_step(task.id, step.id)
                        yield ctx.emitter.step_cancelled(task.id, step.id, tool_name)
                        yield ctx.emitter.tool_result(tool_name, msg_result_str)
                    elif outcome.status == "repeated":
                        # Reviewer BLOCKING fix (RUN-02): chat_stream
                        # owns the step lifecycle now (pre_created_step
                        # skips the pipeline's track_step, whose
                        # __aexit__ used to complete the step). The
                        # "repeated" branch previously left the step
                        # in "running" forever. Terminal transition
                        # is required here too.
                        self.tracker.complete_step(task.id, step.id, outcome.raw_result)
                        yield ctx.emitter.step_result(
                            task.id, step.id, tool_name, outcome.slim_event,
                        )
                    elif outcome.status == "error":
                        self.tracker.fail_step(task.id, step.id, outcome.error_msg or "")
                        yield ctx.emitter.step_error(
                            task.id, step.id, tool_name, outcome.error_msg,
                            failure_class=failure_class,
                            recovery_action=recovery_action,
                            error_class=error_class_for_tool_failure(failure_class),
                            recovery=_recovery_from_outcome(outcome),
                        )
                        yield ctx.emitter.tool_result(tool_name, msg_result_str)
                    else:
                        self.tracker.complete_step(task.id, step.id, outcome.raw_result)
                        # V3 Performance: descriptor was computed by dispatch() and
                        # is carried on outcome.ref_descriptor — zero extra async calls.
                        bg_jobs = getattr(exec_res, "background_job_ids", None)
                        yield ctx.emitter.step_result(
                            task.id, step.id, tool_name, outcome.slim_event,
                            # 主成功分支与旧 wire 一致：geojson_ref 恒在场
                            # （可为 null，sentinel 显式携带）；descriptor/
                            # bg_jobs 仍按真值条件携带。
                            geojson_ref=outcome.geojson_ref,
                            ref_descriptor=outcome.ref_descriptor,
                            background_job_ids=list(bg_jobs) if bg_jobs else None,
                        )
                        yield ctx.emitter.tool_result(tool_name, outcome.slim_event)
                        # ADR-0194：工具结果携带的 mount_widget 声明式部件 →
                        # ui_action SSE，紧跟 tool_result（buffer 经外层 _recorded
                        # 记录，resume 重放一致）。
                        for _widget in getattr(exec_res, "pending_widgets", ()):
                            try:
                                from app.services.gis_situation.canvas_affordance import sse_mount_widget

                                yield sse_mount_widget(_widget, session_id=session_id)
                            except Exception as widget_err:
                                logger.warning(f"[chat_execution_engine] ui_action emit failed: {widget_err}")

                    completion_results[step.id] = {
                        "tc": p["tc"],
                        "msg_result_str": msg_result_str,
                        "tool_name": tool_name,
                    }

                # 取消（cancel_watch 点燃或 tracker is_cancelled）：
                # 先收割同一批里已完成的工具（F9: 已完成 ≠ 已取消），
                # 再抢占式 cancel 真正未完成的在飞任务（F28）。
                if cancel_fired or self.tracker.is_cancelled(task.id):
                    # F9: 已完成工具的消息先正常落库 —— 否则 repair
                    # 会把它们的 tool_call_id 写成「已取消」占位，而
                    # 工具可能已创建图层 / 已 spawn durable job，首达
                    # 终态使真实成功不可恢复。
                    await self._persist_tool_messages(
                        session_id, pending_tools, completion_results,
                        standard_calls, ctx.messages, ctx.tool_result_msgs,
                    )
                    ctx.wave_flushed = True
                    # P1: 有界等待 —— 顽固 straggler 不能拖住会话锁
                    await self._cancel_and_await(remaining)
                    remaining = set()
                    # F7/F8: 只有真正未完成的 step 记 cancelled
                    for evt in ctx.aborted_step_events():
                        yield evt
                    # F9: 补齐孤儿 tool_call（已完成工具不在其列）
                    await self._repair_orphaned_tool_calls(session_id, ctx.messages)
                    for event in ctx.cancelled_events(_settle_cancel):
                        yield event
                    return
        finally:
            # 生成器被外部取消（GeneratorExit/CancelledError）时清理未完成任务。
            # P1: 有界等待 —— 顽固 straggler 不能拖住会话锁。
            await self._cancel_and_await(all_tasks)
            # ADR-0052: cancel_watch 是纯等待任务，正常路径永不完成，
            # 必须显式回收，否则每个工具 wave 泄漏一个 pending task。
            if cancel_watch is not None and not cancel_watch.done():
                cancel_watch.cancel()
                await self._cancel_and_await([cancel_watch])

        # Phase 3: 按原始 tc 顺序对齐 LLM 上下文 + 落库
        await self._persist_tool_messages(
            session_id, pending_tools, completion_results,
            standard_calls, ctx.messages, ctx.tool_result_msgs,
        )
        ctx.wave_flushed = True
        if _deadline_cancelled:
            # Review F12: deadline-cancelled tools leave orphan tool_calls.
            await self._repair_orphaned_tool_calls(session_id, ctx.messages)

    async def _stream_finish_turn_timeout(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        """H-2：总预算耗尽的诚实收尾。"""
        pf = ctx.plan_finalized_event()
        if pf:
            yield pf
        self.tracker.fail_task(ctx.task.id, "turn total timeout")
        ctx.rt_ev.settle(Outcome.FAILED, failure_class="turn_timeout")
        yield ctx.emitter.task_error(
            ctx.task.id,
            f"回合超过 {int(self._turn_total_timeout_s)} 秒总预算，已自动终止",
            error_class=error_class_for_turn_failure("turn_timeout"),
        )
        yield ctx.emitter.content(
            f"本回合已运行超过 {int(self._turn_total_timeout_s)} 秒的总时长预算，为释放会话已自动终止。请缩小任务范围或分步执行。"
        )
        yield ctx.emitter.done()
        ctx.turn_finished = True

    async def _stream_finish_no_progress(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        self.tracker.fail_task(ctx.task.id, "no progress: repeated/failed tool results")
        ctx.rt_ev.settle(Outcome.FAILED, failure_class="no_progress")
        pf = ctx.plan_finalized_event()
        if pf:
            yield pf
        yield ctx.emitter.task_error(
            ctx.task.id,
            f"连续 {ctx.no_progress_streak} 轮无进展，自动终止（重复/失败工具调用）",
            error_class=error_class_for_turn_failure("no_progress"),
        )
        yield ctx.emitter.done()
        ctx.turn_finished = True

    async def _stream_finish_empty_completion(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        self.tracker.fail_task(ctx.task.id, "empty completion from provider")
        ctx.rt_ev.settle(Outcome.FAILED, failure_class="empty_result")
        yield ctx.emitter.task_error(
            ctx.task.id,
            "模型返回了空响应，请重试。",
            error_class=error_class_for_turn_failure("empty_result"),
        )
        yield ctx.emitter.done()
        ctx.turn_finished = True

    async def _stream_finish_max_rounds(self, ctx: "StreamTurnContext") -> AsyncGenerator[str, None]:
        self.tracker.fail_task(ctx.task.id, "达到最大工具调用轮数")
        ctx.rt_ev.settle(Outcome.FAILED, failure_class="max_rounds")
        pf = ctx.plan_finalized_event()
        if pf:
            yield pf
        yield ctx.emitter.task_error(
            ctx.task.id,
            "达到最大轮数",
            error_class=error_class_for_turn_failure("max_rounds"),
        )
        yield ctx.emitter.content("达到最大工具调用轮数")
        yield ctx.emitter.done()
        ctx.turn_finished = True

    async def _stream_on_disconnect(self, ctx: "StreamTurnContext") -> None:
        """B-P2-17 / F7/F8 / F9 / audit #817：客户端断连/生成器被关闭路径。

        顺序敏感（g11 顺序 oracle 钉死）：tracker 收尾 → 波内已完成工具
        F9-parity 落库（shield + 有界）→ 孤儿 tool_call repair → settle
        CANCELLED。二次取消不能截断 repair 的中途写。
        """
        task = ctx.task
        task_info = self.tracker.get(task.id)
        if task_info is not None and task_info.status == TaskStatus.running:
            self.tracker.cancel(task.id)
        else:
            self.tracker.terminalize_running_steps(task.id)
        # audit #817: F9 parity for the disconnect path — if a tool wave
        # was interrupted mid-flight, persist its COMPLETED tools as
        # completed before the orphan repair backfills them as
        # 「已取消」(they may have created layers / durable jobs).
        # Mirrors the cancel_watch branch; ctx.wave_flushed guards against
        # double-persisting a wave already flushed by Phase 3.
        if not ctx.wave_flushed and ctx.pending_tools:
            try:
                await asyncio.wait_for(
                    asyncio.shield(self._persist_tool_messages(
                        ctx.session_id,
                        ctx.pending_tools,
                        ctx.completion_results,
                        ctx.standard_calls,
                        ctx.messages,
                        ctx.tool_result_msgs,
                    )),
                    timeout=self._cancel_wait_timeout,
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            except Exception:  # noqa: BLE001 - never mask the disconnect
                logger.exception(
                    "persist completed tools on disconnect failed (session=%s)", ctx.session_id
                )
        # F9: 补齐孤儿 tool_call —— 否则下一轮 LLM 调用被拒，
        # 会话永久损坏。_save_msg_async 内部已吞异常。
        # P1: shield + 有界 wait_for —— 二次取消不能截断 repair 的
        # 中途写；GC 驱动的 GeneratorExit 也不会因 except 内的 suspend
        # 报 'async generator ignored GeneratorExit'。aclose() 行为不变。
        try:
            await asyncio.wait_for(
                asyncio.shield(
                    self._repair_orphaned_tool_calls(ctx.session_id, ctx.messages)
                ),
                timeout=self._cancel_wait_timeout,
            )
        except (asyncio.TimeoutError, asyncio.CancelledError):
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        ctx.rt_ev.settle(Outcome.CANCELLED)

    def _stream_on_failure(self, ctx: "StreamTurnContext") -> None:
        """B-P2-17: 流中异常同样终止任务（与 _chat_locked 一致）。"""
        task_info = self.tracker.get(ctx.task.id)
        if task_info is not None and task_info.status == TaskStatus.running:
            self.tracker.fail_task(ctx.task.id, "chat_stream exception")
        ctx.rt_ev.settle(Outcome.FAILED, failure_class="chat_stream_exception")

    async def _stream_settle_finally(self, ctx: "StreamTurnContext") -> None:
        """turn 收尾（任何退出路径）：plan flush → harness 结算 → 任务注销 →
        尾部修剪 → evidence 摘要/录制 → CM 退出。"""
        # design-v3：把本进程 canonical 计划（含打勾进度）持久化到 store。
        await self._flush_plan(ctx.session_id)
        # ADR-0180：stream turn 结算进 kernel 台账（shield+预算
        # +吞异常，R5）。
        if ctx.hk_lock_token is not None:
            # #1549：safe_end_turn 投影失败经 best_effort 可见降级。
            try:
                with best_effort(
                    "harness-safe-end-turn",
                    "chat-engine-harness-safe-end-turn-best-effort",
                    ctx={"session": ctx.session_id},
                ):
                    from app.services.harness_kernel import legacy_adapter

                    await legacy_adapter.safe_end_turn(
                        ctx.session_id, ctx.turn_id,
                        status=legacy_adapter.status_from_outcome(ctx.rt_ev),
                    )
            finally:
                legacy_unbind_engine_lock(ctx.hk_lock_token)
        # P1: the turn's cleanup drained — deregister the turn task so
        # clear_session's quiesce doesn't wait on a finished turn. 仅当注册项
        # 仍是本 turn 时移除（后继 turn 的早注册不得误删）。
        _turn_reg.deregister_active_turn_task(self._active_turn_tasks, ctx.session_id, asyncio.current_task())
        # C-F12: bound the in-memory tail once the turn's appends
        # are complete (every exit path — done, cancelled, max rounds,
        # disconnect/exception via generator close).
        self._trim_session_tail(ctx.messages)
        # Runtime observability: exit the bound CMs (reset ContextVars),
        # emit the diagnostic summary, and unregister the evidence. If no
        # terminal point settled an outcome, it stays None (honest).
        ctx.rt_ev.mark_ended()
        emit_turn_summary(ctx.rt_ev)
        # F09（ADR-0262 D5）：legacy 流式 settle 的 env-gated 轨迹
        # 录制 —— 与 Pi bridge / 非流式同一录制缝。final text 取
        # 内存尾部的末条 assistant 消息（缺席留空串诚实降级）。
        # #1549：记录面绝不阻断 settle；失败经 best_effort 可见降级。
        with best_effort(
            "turn-replay-record",
            "chat-engine-replay-record-best-effort",
            ctx={"session": ctx.session_id},
        ):
            from app.lib.harness.replay.recorder import (
                maybe_record_turn,
            )
            _stream_final_text = ""
            if ctx.messages and isinstance(ctx.messages[-1], dict) \
                    and ctx.messages[-1].get("role") == "assistant":
                _stream_final_text = str(
                    ctx.messages[-1].get("content") or "")[:2000]
            maybe_record_turn(
                session_id=ctx.session_id,
                turn_id=ctx.turn_id,
                final_text=_stream_final_text,
            )
        TURN_EVIDENCE.remove(ctx.turn_id)
        ctx.tev_cm.__exit__(None, None, None)
        ctx.rt_cm.__exit__(None, None, None)

    async def _dispatch_tool(
        self,
        tc: dict,
        session_id: str,
        executed_tools: set[tuple[str, str]],
    ) -> ToolDispatchResult:
        # RUN-01: reuse the engine's single ToolDispatchService so the dedup
        # lock is shared across the parallel tool wave.
        return await self.dispatch_service.dispatch(tc, session_id, executed_tools)

    async def _pipeline_dispatch(
        self,
        tc: dict,
        session_id: str,
        executed_tools: set[tuple[str, str]],
    ) -> ToolDispatchResult:
        """Pipeline dispatch entry point — resolves _dispatch_tool at call time.

        Passed to ToolExecutionPipeline as dispatch_fn so the pipeline task
        dispatches through the engine's CURRENT _dispatch_tool instead of the
        method frozen at __init__ time: overrides (test seams, subclass
        overrides) take effect at dispatch time, while the RUN-01 shared
        ToolDispatchService guarantee holds because _dispatch_tool always
        routes to self.dispatch_service.
        """
        return await self._dispatch_tool(tc, session_id, executed_tools)

    async def cancel_inflight_turn(self, session_id: str) -> None:
        """#522: cancel + bounded-quiesce the in-flight turn of a session whose
        lifecycle is being torn down. Shared by ``clear_session`` and the
        history-service cap eviction path so both use the same protocol.

        Caller is responsible for setting/clearing the ``_clearing_sessions``
        marker around this call (write suppression must be active while the
        cancelled turn's cleanup drains).
        """
        # F1: 先取消该 session 的在途 turn —— 否则持有会话锁的 turn 会在
        # 会话删除后继续往 messages/DB 追加（消息复活、重复工具执行）。
        for task_info in self.tracker.list_by_session(session_id):
            if task_info.status == TaskStatus.running:
                self.tracker.cancel(task_info.id)
        # P1: 有界 quiesce —— 在清标记之前等被取消 turn 的清理排空
        # （cancel 点燃 token → wave 抢占在飞工具 → repair → turn 结束）。
        # 不等待的话，turn 的 repair/save 可能与标记清除竞态、复活行。
        turn_task = self._active_turn_tasks.get(session_id)
        if (
            turn_task is not None
            and not turn_task.done()
            and turn_task is not asyncio.current_task()
        ):
            try:
                await asyncio.wait(
                    {turn_task}, timeout=self._clear_quiesce_timeout
                )
            except (asyncio.TimeoutError, asyncio.CancelledError):
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    async def clear_session(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> bool:
        """删除会话"""
        # P1: 在删行之前把该 session 标记为 clearing —— 在途 turn 的清理
        # （repair + _save_msg_async）在标记下运行，DB 写被抑制，不可能复活
        # 已删除的 conversation；新的 turn 被干净地拒绝。标记在 finally 中、
        # 有界 quiesce 之后清除。
        self._clearing_sessions.add(session_id)
        deleted = False
        try:
            # #750: publish cross-replica — in-flight turns on OTHER pods read
            # this marker and suppress their message writes for this session.
            # Uses THIS module's session_data_manager global (the established
            # patch seam) and a bounded wait — the marker is best-effort and
            # must never delay or derail the delete.
            try:
                await asyncio.wait_for(
                    session_data_manager.set_session_clearing(session_id),
                    timeout=2.0,
                )
            except Exception as e:  # noqa: BLE001 - marker is best-effort
                logger.warning(f"clear_session: clearing marker publish failed: {e}")
            deleted = False
            try:
                async with async_db_session() as db:
                    deleted = await AsyncHistoryService(db).delete_session(
                        session_id, user_id=user_id, owner_token=owner_token
                    )
            except Exception as e:
                logger.warning(f"History: failed to delete session {session_id}: {e}")
                return False
            if deleted:
                # F1: 先取消该 session 的在途 turn —— 否则持有会话锁的 turn 会在
                # 会话删除后继续往 messages/DB 追加（消息复活、重复工具执行）。
                # P1: 有界 quiesce —— 在清标记之前等被取消 turn 的清理排空
                # （cancel 点燃 token → wave 抢占在飞工具 → repair → turn 结束）。
                # 不等待的话，turn 的 repair/save 可能与标记清除竞态、复活行。
                await self.cancel_inflight_turn(session_id)
                self._sessions.pop(session_id, None)
                # F1: 锁被在途 turn 持有（或有等待者）时不能丢弃 —— 丢弃后下一个
                # 并发请求拿到的是新锁，会与旧锁并行，破坏按会话串行化。
                # CONC-F2: drop the registry entry when the lock is idle
                # (memory contract — clear_session must not leak entries). A
                # lock still HELD by an in-flight turn is left in place:
                # evicting under a live holder would let a fresh caller build a
                # second lock and run concurrently. The sub-millisecond
                # release→waiter handoff window remains an accepted edge here
                # (pre-audit behavior); the eviction path keeps the full grace
                # rule.
                lock = self._session_locks.get(session_id)
                if lock is not None and not _lock_in_use(lock):
                    self._session_locks.pop(session_id, None)
                    self._session_lock_last_used.pop(session_id, None)
                self._session_owner_tokens.pop(session_id, None)
                # F21: 每一项进程内清理都可能独立失败（Redis 抖动 / 可选模块缺失），
                # 隔离失败，保证其余清理总能执行；路由语义不变（仍按 DB 删除结果返回）。
                # #2217: bump 共享 hist_gen —— 其它副本按代际比对失效本地会话
                # 缓存；不清的话，持有该会话缓存的副本看到代际未变，会继续
                # 服务这个已删除的会话。本地记录新代际（与 _save_msg_async
                # 写路径同款语义）；Redis 不可用时至少清掉本地代际记录。
                try:
                    _gen = await self._history_generation(session_id, bump=True)
                    if _gen is not None:
                        self._history_gens()[session_id] = _gen
                    else:
                        self._history_gens().pop(session_id, None)
                except Exception as e:
                    logger.warning(f"clear_session: history generation bump failed for {session_id}: {e}")
                    self._history_gens().pop(session_id, None)
                try:
                    await session_data_manager.clear_session(session_id)
                except Exception as e:
                    logger.warning(f"clear_session: session_data cleanup failed for {session_id}: {e}")
                try:
                    from app.services.chat import planner
                    planner.clear_plan(session_id)
                except Exception as e:
                    logger.warning(f"clear_session: plan cleanup failed for {session_id}: {e}")
                try:
                    from app.services.planning.store import plan_store
                    await plan_store.clear(session_id)
                except Exception as e:
                    logger.warning(f"clear_session: plan_store cleanup failed for {session_id}: {e}")
                try:
                    from app.services.chat.context.layer_schema import clear_layer_schema_cache
                    clear_layer_schema_cache(session_id)
                except ImportError:
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                except Exception as e:
                    logger.warning(f"clear_session: layer schema cleanup failed for {session_id}: {e}")
                if self.catalog is not None:
                    try:
                        self.catalog.reset_session(session_id)
                    except Exception as e:
                        logger.warning(f"clear_session: catalog reset failed for {session_id}: {e}")
            return deleted
        finally:
            if not deleted:
                try:
                    await session_data_manager.unset_session_clearing(session_id)
                except Exception as exc:
                    logger.warning("clear_session: clearing marker rollback failed: %s", exc)
                self._clearing_sessions.discard(session_id)
            else:
                # P2：delete 成功后跨副本 marker 仍在（TTL 30s）；本地 marker 也
                # 必须保留到被取消 turn 真正排空 —— quiesce 超时后 straggler 的
                # 清理写入仍可能复活已删会话行。turn 结束（清理完成）再清 mark。
                # NOTE: engines built via ``__new__`` (partial stubs in tests)
                # have no instance registry; treat that as "no straggler".
                straggler = getattr(self, "_active_turn_tasks", {}).get(session_id)
                if straggler is not None and not straggler.done():
                    straggler.add_done_callback(
                        lambda _t, _sid=session_id: self._clearing_sessions.discard(_sid)
                    )
                else:
                    self._clearing_sessions.discard(session_id)

    def _detect_suspicious_result(self, result: Any) -> bool:
        return _is_suspicious_result_fn(result)

