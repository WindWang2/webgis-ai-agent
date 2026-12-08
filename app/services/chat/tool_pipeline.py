"""Tool Execution Pipeline — Deep module for AI tool execution & task tracking (ADR-0024).

Encapsulates tool dispatch, parameter JSON parsing, TaskTracker step lifecycle,
sentinel duplicate-loop protection, and LLM payload slimming.
"""
import json
import time
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Callable

from app.tools.registry import ToolRegistry
from app.services.jobs.cancellation import OperationCancelled, use_token
from app.services.jobs.context import JobOrigin, use_origin
from app.lib.runtime.context import current_runtime_context
from app.services.task_tracker import TaskTracker, TaskStep
from app.services.tool_dispatch_service import (
    ToolDispatchResult,
    ToolDispatchService,
    normalize_tool_name,
)


def _trace_emit(turn_id: str, kind: str, /, **meta) -> None:
    """ADR-0237 Wave 8：trace 事件发射（turn 缺席时静默 —— 观测绝不阻断执行）。"""
    if not turn_id:
        return
    try:
        from app.lib.runtime.trace import get_trace_registry

        get_trace_registry().emit(turn_id, kind, **meta)
    except Exception:  # noqa: BLE001
        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

logger = logging.getLogger(__name__)

try:
    from app.services.subagent_roles import BudgetExceeded
except ImportError:  # noqa: BLE001 — 子代理模块缺席时预算闸不存在
    class BudgetExceeded(Exception):
        pass


@dataclass
class ToolExecutionResult:
    tool_name: str
    tool_call_id: str
    raw_result: Any
    llm_payload: str
    is_error: bool = False
    execution_time_ms: float = 0.0
    outcome: Optional[ToolDispatchResult] = None
    #: ADR-0052：本次工具执行期间创建的 durable job id。执行引擎把它放进
    #: step_result SSE，前端据此把后台 GIS job 挂到该 tool step 下。
    background_job_ids: list[str] = field(default_factory=list)
    #: 工具是否因取消而中止（区别于普通错误 —— 取消绝不触发 retry，规范 §17）
    cancelled: bool = False
    #: ADR-0237 Wave 6：canonical 调用签名（无进展检测/replay/trace 共用词汇）
    call_signature: str = ""
    #: 模式级无进展原因码（exact_repeat_failure / alias_oscillation / ...）
    no_progress_reasons: list[str] = field(default_factory=list)
    #: ADR-0194：工具结果携带的合法 mount_widget 部件（已过 validate_widget_spec；
    #: 空 tuple = 无）。引擎在其 yield tool_result / step_result 的位点随后
    #: yield ui_action SSE 事件并写入 TurnEventBuffer（resume 重放一致）。
    pending_widgets: tuple[dict, ...] = ()


class ToolExecutionPipeline:
    """Deep module for executing tool calls during chat loops."""

    def __init__(
        self,
        registry: ToolRegistry,
        tracker: Optional[TaskTracker] = None,
        dispatch_service: Optional[ToolDispatchService] = None,
        dispatch_fn: Optional[Callable] = None,
    ):
        self.registry = registry
        self.tracker = tracker or TaskTracker()
        self.dispatch_service = dispatch_service or ToolDispatchService(registry=registry)
        self.dispatch_fn = dispatch_fn

    async def execute_tool_call(
        self,
        tc: dict,
        session_id: str,
        task_id: Optional[str] = None,
        executed_tools: Optional[set[tuple[str, str]]] = None,
        pre_created_step: Optional[TaskStep] = None,
        owner_id: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> ToolExecutionResult:
        """
        Execute a single tool call dictionary from LLM assistant message.

        Args:
            tc: Tool call dictionary (e.g. {"id": "call_123", "function": {"name": "foo", "arguments": "{...}"}})
            session_id: Active conversation session ID
            task_id: Active TaskTracker task ID (optional)
            executed_tools: Set of (tool_name, args_str) sentinels for duplicate loop protection
            pre_created_step: Step already opened by the caller (chat_stream emits
                step_start SSE before dispatch). When provided, the pipeline does
                NOT open a second track_step — RUN-02 (deep-audit round 2) fixed
                double step tracking that inflated task.steps 2x and desynced
                step_id between SSE events and the tracker.
            owner_id: 已认证用户 id（ADR-0052：工具派生的 durable job 归属）
            owner_token: 匿名会话归属令牌（同上，匿名路径）

        Returns:
            ToolExecutionResult with raw_result (for frontend/events) and llm_payload (for LLM history)
        """
        start_time = time.monotonic()
        tool_call_id = tc.get("id") or ""
        func_info = tc.get("function")
        if not isinstance(func_info, dict):
            # provider 可下发 "function": null / 非映射；不得裸 AttributeError
            # 穿出本函数（同函数其余错误路径都返回 is_error 结果）。
            func_info = {}
        tool_name = func_info.get("name") or "unknown_tool"
        raw_args = func_info.get("arguments", {})

        # Reject malformed arguments before tracing or dispatch; never execute
        # an empty substitute for a malformed JSON/list payload.
        try:
            args_dict = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else raw_args
            if not isinstance(args_dict, dict):
                raise ValueError("arguments must be a JSON object")
        except (TypeError, ValueError):
            return ToolExecutionResult(
                tool_name=tool_name, tool_call_id=tool_call_id,
                raw_result={"error": "invalid_arguments", "code": "INVALID_TOOL_ARGUMENTS"},
                llm_payload="Tool arguments must be a valid JSON object. No tool was executed.",
                is_error=True,
            )

        # 2. Sentinel check / fallback
        sentinels = executed_tools if executed_tools is not None else set()

        _trace_turn = ""
        try:
            _rt = current_runtime_context()
            if _rt is not None:
                _trace_turn = getattr(_rt, "turn_id", "") or ""
        except Exception:  # noqa: BLE001
            _trace_turn = ""
        _trace_emit(_trace_turn, "tool_call_proposed", tool=tool_name,
                    tool_call_id=tool_call_id)
        # 3. Execute tool dispatch inside TaskTracker step context.
        # RUN-02: when the caller already opened a step (and emitted step_start),
        # use it directly instead of opening a second track_step.
        outcome: ToolDispatchResult
        is_error = False
        cancelled = False

        # ADR-0052: 取消 token 与 job 来源都通过 contextvar 传递。asyncio.to_thread
        # （registry 执行同步工具的路径）会复制 context，所以 token 自动穿到工具
        # 线程里，几十个 GIS 工具签名不用改。origin 让工具内部创建的 durable job
        # 自动带上 session/owner/agent step 关联。
        cancel_token = self.tracker.cancel_token_for(task_id) if task_id else None
        # Runtime observability (W5): inherit run_id/turn_id from the active
        # RuntimeContext so durable jobs spawned by this tool are linkable to the
        # owning turn (retires the always-NULL run_id/turn_id on job rows — the
        # new_run_id/new_turn_id helpers in jobs.context had zero callers).
        _rt = current_runtime_context()
        origin = JobOrigin(
            session_id=session_id or None,
            owner_id=owner_id,
            owner_token=owner_token,
            run_id=(_rt.run_id if _rt else None),
            turn_id=(_rt.turn_id if _rt else None),
            agent_task_id=task_id,
            agent_step_id=(pre_created_step.id if pre_created_step is not None else None),
            tool_call_id=tool_call_id or None,
            tool_name=tool_name,
        )

        async def _dispatch() -> ToolDispatchResult:
            _trace_emit(_trace_turn, "dispatch_started", tool=tool_name,
                        tool_call_id=tool_call_id)
            with use_token(cancel_token), use_origin(origin):
                if self.dispatch_fn is not None:
                    _outcome = await self.dispatch_fn(tc, session_id, sentinels)
                else:
                    _outcome = await self.dispatch_service.dispatch(tc, session_id, sentinels)
            _trace_emit(
                _trace_turn, "dispatch_completed", tool=tool_name,
                tool_call_id=tool_call_id,
                status=_outcome.status,
                duration_ms=round((time.monotonic() - start_time) * 1000, 1),
            )
            # 归一化修复证据（registry 经 ContextVar 暴露）→ trace
            try:
                from app.tools.argument_normalization import normalization_report_var

                _repairs = normalization_report_var.get()
                if _repairs:
                    _trace_emit(
                        _trace_turn, "tool_args_normalized", tool=tool_name,
                        tool_call_id=tool_call_id,
                        repairs=len(_repairs),
                        kinds=",".join(sorted({r.kind for r in _repairs}))[:120],
                    )
            except Exception:  # noqa: BLE001
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            return _outcome

        def _error_outcome(exc: BaseException) -> ToolDispatchResult:
            err_msg = f"工具执行异常 ({type(exc).__name__}): {exc}"
            return ToolDispatchResult(
                status="error",
                llm_payload=err_msg,
                slim_event={"error": err_msg},
                geojson_ref=None,
                raw_result={"error": err_msg},
                error_msg=err_msg,
            )

        def _cancelled_outcome() -> ToolDispatchResult:
            # 取消不是「工具坏了」：给 LLM 一个明确的取消说明，且不产生 traceback
            msg = "工具执行已被用户取消"
            return ToolDispatchResult(
                status="error",
                llm_payload=msg,
                slim_event={"cancelled": True, "message": msg},
                geojson_ref=None,
                raw_result={"cancelled": True, "message": msg},
                error_msg=msg,
            )

        if pre_created_step is not None:
            try:
                outcome = await _dispatch()
            except OperationCancelled:
                # 协作式取消在 GIS 循环的 checkpoint 处抛出 —— 这是预期路径，
                # 不打 error 日志、不当作工具故障
                logger.info(f"[ToolPipeline] {tool_name} cancelled by user")
                cancelled = True
                outcome = _cancelled_outcome()
            except BudgetExceeded:
                # review R1 CRITICAL：子代理预算超限必须上抛到 SubagentDispatcher
                # 的显式失败语义（budget_exceeded:tools）—— 吞成工具错误会让
                # 预算治理静默退化为 no-progress 兜底。
                raise
            except Exception as e:
                logger.error(f"[ToolPipeline] Dispatch error for {tool_name}: {e}", exc_info=True)
                outcome = _error_outcome(e)
            is_error = (outcome.status == "error")
            pre_created_step.result = outcome.raw_result
            if cancelled:
                # F8: 取消 ≠ 失败 —— step 记 cancelled。终态不可变，与引擎侧
                # （chat_stream 持有 pre_created step 的收尾权）谁先谁生效。
                if task_id:
                    try:
                        self.tracker.cancel_step(task_id, pre_created_step.id)
                    except Exception:
                        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            elif is_error:
                pre_created_step.error = str(outcome.raw_result)
            pre_created_step.background_job_ids = list(origin.created_job_ids)
        else:
            async with self.tracker.track_step(task_id, tool_name, args_dict) as step:
                if step is not None:
                    origin.agent_step_id = step.id
                try:
                    outcome = await _dispatch()
                except OperationCancelled:
                    logger.info(f"[ToolPipeline] {tool_name} cancelled by user")
                    cancelled = True
                    outcome = _cancelled_outcome()
                except BudgetExceeded:
                    raise
                except Exception as e:
                    logger.error(f"[ToolPipeline] Dispatch error for {tool_name}: {e}", exc_info=True)
                    outcome = _error_outcome(e)

                is_error = (outcome.status == "error")
                if step is not None:
                    step.result = outcome.raw_result
                    if cancelled:
                        # F8: 取消先记 cancelled；track_step 的 __aexit__ 随后
                        # complete_step 会因终态不可变而空操作。
                        if task_id:
                            try:
                                self.tracker.cancel_step(task_id, step.id)
                            except Exception:
                                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                    elif is_error:
                        step.error = str(outcome.raw_result)
                    step.background_job_ids = list(origin.created_job_ids)

        elapsed_ms = (time.monotonic() - start_time) * 1000
        if outcome.status == "ok" and isinstance(outcome.raw_result, dict):
            # Both the legacy and Pi agents converge into the same existing
            # harness. Dynamic import avoids coupling the generic pipeline at
            # module import time to the optional Pi transport.
            from app.services.cartography_runtime import (
                record_cartographic_dispatch_evidence,
                result_indicates_map_change,
            )

            # ADR-0158 P1：评审触发从「结果含 mapspec_fingerprint」改为
            # 「产生了地图变更」—— fingerprint 路径语义不变；前端 command
            # 渲染路径（模板 symbology/heatmap、图层样式族）经命令族白名单
            # 同样进入评审。
            if result_indicates_map_change(outcome.raw_result):
                try:
                    await record_cartographic_dispatch_evidence(
                        session_id,
                        tool_call_id,
                        normalize_tool_name(tool_name),
                        args_dict,
                        outcome,
                        int(elapsed_ms),
                    )
                except Exception as review_error:  # noqa: BLE001 - GIS result already succeeded
                    logger.warning(
                        "[ToolPipeline] cartographic evaluation unavailable for %s: %s",
                        session_id,
                        review_error,
                    )
        result = ToolExecutionResult(
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            raw_result=outcome.raw_result,
            llm_payload=outcome.llm_payload,
            is_error=is_error,
            execution_time_ms=elapsed_ms,
            outcome=outcome,
            background_job_ids=list(origin.created_job_ids),
            cancelled=cancelled,
        )
        # ADR-0194：摘取工具结果里的 ui_actions.mount_widget 声明式部件
        # （合法项挂 pending_widgets 供引擎下发 ui_action SSE；非法项剥离
        # + WARNING；ui_actions 键同步从 llm_payload 剥离 —— widget 不进
        # LLM 上下文）。摘取失败绝不影响工具本身成败。
        try:
            from app.services.gis_situation.canvas_affordance import (
                extract_pending_widgets,
            )

            pending, llm_stripped = extract_pending_widgets(
                outcome.raw_result, outcome.llm_payload
            )
            result.pending_widgets = pending
            if pending or llm_stripped != outcome.llm_payload:
                result.llm_payload = llm_stripped
        except Exception as e:  # noqa: BLE001 — widget 摘取是增值面
            logger.warning("[ToolPipeline] widget extraction failed for %s: %s",
                           tool_name, e)
        # ADR-0237 Wave 6：canonical 签名 + 模式级原因码（additive 观测，
        # 绝不改变成功/失败判定 —— 连败阈值语义保持既有）。
        try:
            from app.services.chat.no_progress import canonical_call_signature

            result.call_signature = canonical_call_signature(tool_name, args_dict)
        except Exception:  # noqa: BLE001
            result.call_signature = ""
        return result
