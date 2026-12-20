"""Pi AgentSessionEvent -> SSE event string pure mapper (architecture-review F3).

Pure functions mapping Pi events to SSE-formatted strings. Has zero state
and zero knowledge of the ADR-0022 dispatch result cache (the cache lookup
is injected as a callable by ``PiBridge.stream_prompt``).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Optional

from app.utils.sse import sse_event
from app.utils.security import sanitize_error_msg, redact_paths
from app.services.chat.error_taxonomy import error_class_for_tool_failure
from app.services.chat.pi_text_gate import TurnTextGate, user_facing_text

logger = logging.getLogger(__name__)

# SSE content strings for compaction events.
COMPACTION_START_MSG = "[压缩上下文...]\n"
COMPACTION_END_MSG = "[上下文压缩完成]\n"

# SSE content strings for vendor auto-retry events (#855).
AUTO_RETRY_START_FMT = "[模型瞬时错误，{delay:.0f}s 后自动重试（第 {attempt}/{max_attempts} 次）：{error}]\n"
AUTO_RETRY_END_OK_FMT = "[自动重试成功（第 {attempt} 次），继续生成]\n"
AUTO_RETRY_END_FAIL_FMT = "[自动重试失败（第 {attempt} 次）：{error}]\n"


def _sanitize_for_client(text: str) -> str:
    """Sanitize an error string for safe emission to clients/SSE."""
    try:
        text = sanitize_error_msg(text)
    except Exception:  # noqa: BLE001 — 消毒失败必须 fail-closed，不得回传原文
        logger.warning("[pi_event_mapper] sanitize_error_msg failed", exc_info=True)
        text = "[error detail unavailable]"
    text = redact_paths(text)
    if len(text) > 500:
        text = text[:500] + "...(truncated)"
    return text


def _extract_error_text(result: Any) -> str:
    """Extract error text from a tool result, sanitized for SSE output.

    多文本块结果按序拼接。组合脚本（codemode）失败时首个文本块只是
    「Script failed … Output:」表头，真正的 ``Script error:`` 在后续块里 ——
    只取首块会让前端步骤报错与轨迹只剩表头，用户与排查都看不到原因
    （视觉闭环 QA：Case 3/4/5 的 Agent 空转都带着这种「无原因」的脚本失败）。
    """
    if isinstance(result, dict):
        content = result.get("content", [])
        if isinstance(content, list) and content:
            texts: list[str] = []
            for block in content:
                if isinstance(block, dict):
                    text = block.get("text")
                    if isinstance(text, str) and text.strip():
                        texts.append(text)
                else:
                    texts.append(str(block))
            raw = "\n".join(texts) if texts else str(result)
        else:
            raw = result.get("message", str(result))
    else:
        raw = str(result)
    return _sanitize_for_client(raw)


# ── v1.6.x 诊断事件（ADR-0301 D5 / C18、C20）────────────────────────────────
#
# `extension_error`（v1.6.1 RPC 事件，json.md:193）与未知事件**不是** turn 终态、
# 不进 SSE（用户面噪音为零），但必须可观测：有界计数 + 脱敏摘录，供 doctor /
# 运维诊断消费。这里是有界记录的唯一权威；不假设任何事件的 success 语义。

#: 未知事件统计上限（防异常 vendor 刷爆内存）。
_DIAG_MAX_RECENT = 32


class _BoundedEventStats:
    """进程级有界事件统计：计数按类型聚合，摘录环形保留。"""

    #: 不同 kind 键数上界（R1-P3-9：防异常 vendor 用无限新类型撑爆 dict；
    #: 词表封闭时远达不到）。
    MAX_KINDS = 64

    def __init__(self, max_recent: int = _DIAG_MAX_RECENT) -> None:
        import threading

        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self._recent: list[dict[str, str]] = []
        self._max_recent = max_recent

    def record(self, kind: str, detail: dict[str, str]) -> None:
        with self._lock:
            if kind not in self._counts and len(self._counts) >= self.MAX_KINDS:
                kind = "_overflow"
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._recent.append(detail)
            del self._recent[:-self._max_recent]

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "counts": dict(self._counts),
                "recent": list(self._recent),
            }

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()
            self._recent.clear()


_diag_stats = _BoundedEventStats()


def vendor_event_diagnostics() -> dict:
    """extension_error / 未知事件的进程级有界快照（doctor 与运维消费）。"""
    return _diag_stats.snapshot()


def reset_vendor_event_diagnostics() -> None:
    """测试隔离用；生产路径不调用。"""
    _diag_stats.reset()


def _handle_unknown_event(
    event: dict,
    session_id: str,
    cache_lookup: Optional[Callable[[str], Optional[Any]]] = None,
    turn_stats: Optional[Callable[[], dict]] = None,
) -> Optional[str]:
    """vendor 新增事件词表的有界记录（v1.6.x 演进前瞻）：不假设 success、
    不进 SSE。已知但本仓有意不映射的高频事件（queue_update /
    bash_execution_update 等，见 ``KNOWN_UNMAPPED_EVENTS``）只静默跳过；
    真正未知的类型才 WARN + 计数（防刷屏）。"""
    event_type = str(event.get("type", "") or "unknown")[:64]
    if event_type in KNOWN_UNMAPPED_EVENTS:
        return None
    logger.warning("pi event of unmapped type received: %s", event_type)
    _diag_stats.record("unmapped_event", {"type": event_type})
    return None


#: vendor 文档化的词表里、本仓**有意不映射**为 SSE 的事件（高频/宿主侧
#: 自行处理）。集合依据 v1.6.1 docs/json.md 事件总表；vendor 新增的
#: 未文档化事件不会命中集合 → 走 WARN 计数路径。
#: agent_start/turn_*/message_start/message_end 是每 turn 必达的文档化
#: 事件（宿主从 agent_end/agent_settled/message_update 取权威值，这五个
#: 的冗余投影不进 SSE）——漏列会让每个 turn 刷 9 条 WARN 并冲空诊断
#: 摘录环（R1-P1-1 实测）。
KNOWN_UNMAPPED_EVENTS = frozenset({
    "agent_start",
    "turn_start",
    "turn_end",
    "message_start",
    "message_end",
    "tool_execution_update",
    "queue_update",
    "bash_execution_update",
    # entry_appended 已升级为用量观测面（ADR-0326）：usage 条目进 ledger，
    # 其余（消息类高频条目）在 handler 内静默跳过。
    "session_info_changed",
    "thinking_level_changed",
    "summarization_retry_scheduled",
    "summarization_retry_attempt_start",
    "summarization_retry_finished",
})


def _text_from_content_blocks(content: Any) -> str:
    """Join text out of an AssistantMessage ``content`` value (string or block list)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for seg in content:
            if isinstance(seg, dict) and "text" in seg:
                parts.append(str(seg.get("text", "")))
        return "".join(parts)
    return ""


#: 泄漏进文本通道的工具调用标记。模型偶尔把调用语法的收尾标签当文字吐出来
#: （视觉闭环 QA Case 3 r16 T2 / T3：整段终答只有 "\n</parameter>\n</function>
#: \n</tool_call_<id>"，没有一句给用户看的话）。这类标记不是答复内容：只含
#: 标记与空白的增量不进流式投影；夹在文字里的标记在权威文本里剔除。按整
#: 标签匹配 —— 被切分到两个增量里的标签不在本过滤范围。
#: 标签可带属性（``<parameter=limit>``）：r20 两个回合各有一个文本增量
#: ``"<parameter=limit>\n1"``，是模型在调用 list_uploaded_data(limit=1) 之前
#: 把调用语法吐进了文本通道，随后被拼在终答前面（"1 已完成…"）。
#: 推理块的闭合标签（``</think_<id>``，r22 Case 2）同属此列：泄漏进文本通道的
#: 那段自言自语以它收尾，正文从它之后开始（流式闸与权威文本都按它切）。
_TOOL_MARKUP_TAG_RE = re.compile(
    r"</?(?:parameter|function|argparse|tool_call(?:_[0-9A-Za-z_-]+)?"
    r"|think(?:_[0-9A-Za-z]+)?)(?:=[^<>\s]*)?>"
)
#: 「开标签 + 标量参数值」是一个整体：值只认数字 / 布尔 / null 字面量 ——
#: 标签后面是正文（非字面量）时只剔标签，不动文字。
_TOOL_MARKUP_PARAM_VALUE_RE = re.compile(
    r"<(?:parameter|function|argparse)(?:=[^<>\s]*)?>\s*"
    r"(?:-?\d+(?:\.\d+)?|true|false|null)\s*"
)
_PURE_TOOL_MARKUP_RE = re.compile(
    r"^(?:\s|(?:" + _TOOL_MARKUP_PARAM_VALUE_RE.pattern + r")|"
    r"(?:" + _TOOL_MARKUP_TAG_RE.pattern + r"))+$"
)


def strip_tool_call_markup(text: str) -> str:
    """剔除混进助手文本的工具调用标记；其余文字原样保留。"""
    if not text or "<" not in text:
        return text or ""
    text = _TOOL_MARKUP_PARAM_VALUE_RE.sub("", text)
    return _TOOL_MARKUP_TAG_RE.sub("", text)


def is_pure_tool_markup(delta: str) -> bool:
    """增量里除空白外只有工具调用标记 → True（流式投影整段丢弃）。"""
    if not delta or not _TOOL_MARKUP_TAG_RE.search(delta):
        return False
    return _PURE_TOOL_MARKUP_RE.match(delta) is not None


def _authoritative_text(content: Any) -> str:
    """助手文本的权威值：只留给用户看的那部分；只剩空白视作「没有文字」。

    调用方以真值判断「本轮有没有答复」，``"\n\n"`` 不能算一句答复。
    """
    clean = user_facing_text(
        _text_from_content_blocks(content), clean=strip_tool_call_markup,
    )
    return clean if clean.strip() else ""


def _extract_text_from_event(event: dict) -> str:
    """Extract the AUTHORITATIVE latest assistant text for a turn (audit #816).

    Vendor protocol (vendor/pi/packages/agent/src/agent-loop.ts:326-343,
    agent/src/types.ts): ``message_update.message`` is the ACCUMULATED partial
    snapshot (appending it per event duplicated content O(n²)); ``agent_end``
    carries the final ``messages`` list. Both entry points feed
    ``PiBridge.prompt``'s drain, which keeps only the latest value instead of
    concatenating snapshots.
    """
    event_type = event.get("type", "")

    if event_type == "message_update":
        msg = event.get("message", {})
        if isinstance(msg, dict):
            return _authoritative_text(msg.get("content", ""))
        return ""

    if event_type == "agent_end":
        messages = event.get("messages")
        if isinstance(messages, list):
            # Final answer = last assistant message carrying text.
            for m in reversed(messages):
                if isinstance(m, dict) and m.get("role") == "assistant":
                    text = _authoritative_text(m.get("content", ""))
                    if text:
                        return text
            return ""
        # Legacy/no-messages shape: fall back to a single message member.
        msg = event.get("message", {})
        if isinstance(msg, dict):
            return _authoritative_text(msg.get("content", ""))

    return ""


def _base_step_payload(event: dict, session_id: str, extra: dict) -> dict:
    """Build base SSE payload with common fields shared across step events.

    ADR-0288（W06）：嵌套调用事件（vendor C13）携带 ``parentToolCallId`` ——
    投影为加性 ``parent_tool_call_id`` 字段；顶层调用无该字段（旧消费者零
    漂移），前端据它把子步骤挂到父工具行下。

    GOAL-20261201-01（WP03）：嵌套 id 形如 ``<parent>/<n>``（vendor
    nested-tool-calls.ts:187-192），深度 = id 中 ``/`` 段数 + 1 —— 纯派生，
    加性 ``depth`` 字段（顶层缺席；旧消费者零漂移）。
    """
    base = {
        "task_id": session_id,
        "step_id": event.get("toolCallId", ""),
        "session_id": session_id,
    }
    parent = event.get("parentToolCallId")
    if parent:
        base["parent_tool_call_id"] = str(parent)
        # depth 由 vendor id 约定派生：<parent>/<n> = 1 层，<parent>/<n>/<m> = 2 层
        # —— 即 id 中 '/' 的个数（顶层 id 无 '/'，且此分支要求父字段，恒 ≥1）。
        base["depth"] = str(event.get("toolCallId") or "").count("/")
    base.update(extra)
    return base


def _handle_message_update(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """Map a ``message_update`` per the vendor AssistantMessageEvent protocol.

    audit #816: the vendor's incremental events carry text in ``delta``
    (types.ts:471-475) — ``content`` exists only on ``*_end`` events, and
    toolcall events carry ``toolCall`` (types.ts:478), never name/arguments
    at the top level. The previous shape never matched a real event.
    """
    assistant_event = event.get("assistantMessageEvent", {})
    event_kind = assistant_event.get("type", "")

    if event_kind in ("text_delta", "thinking_delta"):
        delta = assistant_event.get("delta", "")
        # 推理通道原样透传（调试/审计需要看模型到底写了什么）；文本通道里
        # 整段都是工具调用标记的增量不投影（见 _TOOL_MARKUP_TAG_RE）。
        if event_kind == "text_delta" and is_pure_tool_markup(delta):
            logger.debug(
                "[PiEventMapper] dropped leaked tool-call markup delta session=%s: %r",
                session_id, delta,
            )
            return None
        if delta:
            return sse_event("token", {
                "content": delta,
                "is_reasoning": event_kind == "thinking_delta",
                "session_id": session_id,
            })
        return None

    if event_kind in ("text_end", "thinking_end"):
        # The deltas already streamed this block; re-emitting the terminal
        # ``content`` would duplicate every token.
        return None

    if event_kind in ("toolcall_start", "toolcall_delta"):
        # Arguments are incomplete until toolcall_end — no SSE yet.
        return None

    if event_kind == "toolcall_end":
        tool_call = assistant_event.get("toolCall", {})
        if isinstance(tool_call, dict) and tool_call.get("name"):
            args = tool_call.get("arguments")
            if isinstance(args, dict):
                try:
                    args = json.dumps(args, ensure_ascii=False)
                except Exception:  # noqa: BLE001
                    args = "{}"
            elif not isinstance(args, str):
                args = ""
            return sse_event("tool_call", {
                "name": tool_call.get("name", ""),
                "arguments": args,
                "session_id": session_id,
            })
        return None

    return None


def _handle_tool_execution_start(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    step_idx = event.get("stepIndex") or event.get("step_index") or 0
    return sse_event("step_start", _base_step_payload(event, session_id, {
        "step_index": step_idx,
        "tool": event.get("toolName", ""),
    }))


def _append_widget_events(events: list[str], raw_result: object, session_id: str) -> None:
    """ADR-0194：从工具结果摘取 mount_widget 部件并追加 ui_action SSE。

    与 step_result 拼接为单个返回 chunk（路由批处理/恢复缓冲本就以
    合并 chunk 为形态，前端按 SSE 帧切分）。摘取失败静默降级。
    """
    try:
        from app.services.gis_situation.canvas_affordance import (
            extract_pending_widgets,
            sse_mount_widget,
        )

        widgets, _stripped = extract_pending_widgets(raw_result, "")
        for widget in widgets:
            events.append(sse_mount_widget(widget, session_id=session_id))
    except Exception:  # noqa: BLE001 — widget 下发是增值面，绝不影响 step_result
        return


def _handle_tool_execution_end(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """SSE 适配器：读缓存的 dispatch 结果发 step_result / step_error.

    ``cache_lookup`` closes over the verified turn session and accepts the
    event's tool_call_id. ``session_id`` also stamps the SSE payload.
    """
    tool_name = event.get("toolName", "")
    tool_call_id = event.get("toolCallId", "")
    cached = cache_lookup(tool_call_id) if cache_lookup else None

    if cached is not None:
        if getattr(cached, "status", None) == "error":
            # H03 错误分类 parity：与 legacy step_error 同一分类函数，同一
            # failure_class/recovery_action/additive error_class 字段 ——
            # Pi 与 legacy 的工具失败语义经此收敛为同一事件契约。
            extra: dict = {
                "tool": tool_name,
                "error": getattr(cached, "error_msg", "") or "",
            }
            try:
                from app.services.chat.turn_recovery import classify_failure

                fc, ra = classify_failure(cached)
            except Exception:  # noqa: BLE001 — 分类失败不阻断 step_error
                fc, ra = None, None
            if fc:
                extra["failure_class"] = fc
                extra["error_class"] = error_class_for_tool_failure(fc)
                if ra:
                    extra["recovery_action"] = ra
            else:
                extra["error_class"] = error_class_for_tool_failure(None)
            return sse_event("step_error", _base_step_payload(event, session_id, extra))
        # ok / repeated：用服务端 slim_event + geojson_ref
        payload = _base_step_payload(event, session_id, {
            "tool": tool_name,
            "result": getattr(cached, "slim_event", {}),
        })
        ref = getattr(cached, "geojson_ref", None)
        if ref:
            payload["geojson_ref"] = ref
            # V3 Performance: descriptor was pre-computed by dispatch() and
            # carried on ToolDispatchResult.ref_descriptor — no async call needed.
            descriptor = getattr(cached, "ref_descriptor", None)
            if descriptor:
                payload["ref_descriptor"] = descriptor
        # ADR-0052 parity（Pi 兼容）：本步骤派生的 durable job —— 与 legacy
        # step_result 同款携带，前端把后台 GIS job 挂到该 tool step 下。
        bg_jobs = getattr(cached, "background_job_ids", None)
        if bg_jobs:
            payload["background_job_ids"] = list(bg_jobs)
        events = [sse_event("step_result", payload)]
        _append_widget_events(events, getattr(cached, "raw_result", None), session_id)
        return "".join(events)

    # 缓存未命中（Pi 重复回传 / dispatch 未走 service 路径）：退化到旧行为
    result = event.get("result", {})
    is_error = event.get("isError", False)
    logger.warning(
        f"[PiEventMapper] dispatch cache miss for toolCallId={tool_call_id} "
        f"(session={session_id}); falling back to Pi-echoed result without geojson_ref"
    )
    if is_error:
        error_msg = _extract_error_text(result)
        # 缓存未命中 → 无 dispatch 分类真值；诚实给 tool_error（语境已是
        # 工具执行失败），细分类不猜。
        return sse_event("step_error", _base_step_payload(event, session_id, {
            "tool": tool_name,
            "error": error_msg,
            "error_class": error_class_for_tool_failure(None),
        }))
    # qa-classic-gis Open-15 r3：降级路径不得豁免 widget 提取义务——pi 桥
    # dispatch 缓存相干性缺口下（cache miss 常态化），回声结果里的
    # ui_actions.mount_widget 是部件到达前端的唯一通道。提取先于 slim
    # （slim 只读改写，但语义上部件属于用户不属于 LLM 载荷）。
    events: list[str] = []
    try:
        from app.services.tool_dispatch_service import slim_event_result
        slim = slim_event_result(result)
    except Exception:
        slim = result
    events.append(sse_event("step_result", _base_step_payload(event, session_id, {
        "tool": tool_name,
        "result": slim,
    })))
    _append_widget_events(events, result, session_id)
    # vendor pi 回声形状 result={content, details}——ui_actions 嵌在 details
    # （宿主 PiToolResponse.details 原样回传）。顶层提取空手时深入一层。
    if isinstance(result, dict) and isinstance(result.get("details"), dict):
        _append_widget_events(events, result["details"], session_id)
    return "".join(events)


def _handle_agent_end(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """``agent_end`` is NOT a turn-final event (#855).

    Vendor protocol (vendor/pi/packages/coding-agent/src/core/agent-session.ts,
    v0.81.1): ``agent_end{willRetry}`` fires after EVERY agent run — with
    ``willRetry=true`` before an auto-retry, and even ``willRetry=false`` may be
    followed by a compaction or queued-message continuation run. Only
    ``agent_settled`` (emitted in ``_runAgentPrompt``'s finally) unconditionally
    ends the turn — the same signal the vendor's own ``RpcClient.waitForIdle``
    waits on. The final text is already streamed as ``token`` deltas and the
    authoritative ``messages[]`` snapshot is stashed bridge-side; the
    ``task_complete`` SSE is emitted by ``_handle_agent_settled``.
    """
    return None


def _handle_agent_settled(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """task_complete with truthful counters (audit #820, #855).

    ``turn_stats`` (injected by PiBridge) reports the turn's observed tool-step
    count and final text so the payload matches the legacy engine's
    len(task.steps)/content[:100] semantics instead of hardcoded zeros.
    """
    stats = turn_stats() if callable(turn_stats) else {}
    summary_src = stats.get("final_text", "")
    payload = {
        "step_count": int(stats.get("tool_step_count", 0) or 0),
        "summary": str(summary_src)[:100],
    }
    # ADR-0081：task_complete 有界披露地图成品完成态（DAG 完成 ≠ 地图
    # 完成；前端据此区分“turn 结束且地图已验证”与“turn 结束但未验证”）。
    map_product = stats.get("map_product")
    if (
        isinstance(map_product, dict)
        and map_product.get("status")
        and not map_product.get("reused_prior_completion")
    ):
        payload["map_product"] = {
            "status": str(map_product.get("status")),
            "summary": str(map_product.get("summary") or "")[:120],
        }
    # ADR-0183：goal satisfaction 投影（additive；verdict/signal/缺失码
    # 摘要 —— 「地图 READY ≠ 任务完成」的任务语义面。旧 map_product 无
    # 该键 / 投影失败 → 键省略，零漂移）。
    if isinstance(map_product, dict):
        try:
            from app.services.gis_harness.goal_satisfaction import (
                bounded_payload,
            )

            gs_payload = bounded_payload(map_product.get("goal_satisfaction"))
            if gs_payload is not None:
                payload["goal_satisfaction"] = gs_payload
        except Exception:  # noqa: BLE001 — 投影失败只少一键
            pass
    # GOAL-20261201-01（WP06）：组合执行摘要（加性；tracker 终态快照经
    # turn_stats 注入）。只有**真实嵌套活动**（子调用或嵌套拒绝）才发射 ——
    # 纯顶层工具调用不是组合（tracker 也从事件泵记录顶层，仅用于父子对账）。
    comp_summary = stats.get("composition_summary")
    if (
        isinstance(comp_summary, dict)
        and (
            int(comp_summary.get("nested_calls") or 0) > 0
            or int(comp_summary.get("nested_rejected") or 0) > 0
        )
    ):
        payload["composition_summary"] = _bounded_composition_summary(comp_summary)
    return sse_event("task_complete", _base_step_payload(event, session_id, payload))


_COMPOSITION_SUMMARY_KEYS = (
    "parents", "parents_cancelled", "nested_calls", "nested_ok",
    "nested_failed", "nested_cancelled", "nested_rejected",
    "unknown_completions", "output_bytes", "wall_ms",
)


def _bounded_composition_summary(summary: dict) -> dict:
    """有界投影：整数计数 + 封闭 bool/reason（不透传 budget/内部对象）。"""
    out: dict = {}
    for key in _COMPOSITION_SUMMARY_KEYS:
        try:
            value = summary.get(key)
            if value is not None:
                out[key] = max(0, min(int(value), 2_147_483_647))
        except (TypeError, ValueError):
            continue
    out["incomplete"] = bool(summary.get("incomplete"))
    reason = summary.get("incomplete_reason")
    if reason:
        out["incomplete_reason"] = str(reason)[:64]
    return out


def _handle_auto_retry_start(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """Surface the vendor's auto-retry backoff as a transient content note (#855).

    Vendor payload: ``{attempt, maxAttempts, delayMs, errorMessage}``
    (agent-session.ts `_prepareRetry`). Emitted between
    ``agent_end{willRetry:true}`` and the retried run.
    """
    error = _sanitize_for_client(str(event.get("errorMessage", "") or "unknown error"))
    # ADR-0301 D5 / WP5：provider 失败/重试进有界诊断（typed 计数 + 脱敏
    # 摘录）——SSE 面之外，运维/治理可观测，不记录请求全文。
    try:
        _diag_stats.record("auto_retry_start", {
            "attempt": str(int(event.get("attempt", 0) or 0)),
            "max_attempts": str(int(event.get("maxAttempts", 0) or 0)),
            "error": error[:160],
        })
    except Exception:  # noqa: BLE001 — 诊断绝不影响 SSE 主路径
        pass
    content = AUTO_RETRY_START_FMT.format(
        delay=float(event.get("delayMs", 0) or 0) / 1000.0,
        attempt=int(event.get("attempt", 0) or 0),
        max_attempts=int(event.get("maxAttempts", 0) or 0),
        error=error,
    )
    # D05：重试退避是 run lifecycle，不是 assistant 正文。走 pi_ui 的
    # fire-and-forget status 投影（有界、非持久化），绝不进 content ——
    # content 会被 TokenBatcher 拼进本轮可见答复，伪装成模型写出的正文。
    return sse_event("pi_ui", {
        "kind": "status",
        "key": "provider_retry",
        "text": content.strip(),
        "session_id": session_id,
    })


def _handle_auto_retry_end(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """Surface the vendor's auto-retry outcome (#855).

    Success (``success=true``) fires when a retried assistant response lands;
    failure carries ``finalError`` after retries are exhausted (or a retry was
    cancelled). The turn itself still ends on ``agent_settled``.
    """
    attempt = int(event.get("attempt", 0) or 0)
    success = bool(event.get("success"))
    # ADR-0301 D5 / WP5：重试结果进有界诊断（finalError 脱敏截断）。
    try:
        end_detail = {"attempt": str(attempt), "success": "1" if success else "0"}
        if not success:
            end_detail["final_error"] = _sanitize_for_client(
                str(event.get("finalError", "") or "unknown error"))[:160]
        _diag_stats.record("auto_retry_end", end_detail)
    except Exception:  # noqa: BLE001 — 诊断绝不影响 SSE 主路径
        pass
    if success:
        content = AUTO_RETRY_END_OK_FMT.format(attempt=attempt)
    else:
        error = _sanitize_for_client(str(event.get("finalError", "") or "unknown error"))
        content = AUTO_RETRY_END_FAIL_FMT.format(attempt=attempt, error=error)
    # D05：重试结果同样只是 lifecycle 状态；即使最终失败，也由 task/error
    # 终态事件承担用户可见失败，不能把控制通告拼进 assistant body。
    return sse_event("pi_ui", {
        "kind": "status",
        "key": "provider_retry",
        "text": content.strip(),
        "session_id": session_id,
    })


def _handle_compaction_start(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    return sse_event("content", {
        "content": COMPACTION_START_MSG,
        "session_id": session_id,
    })


#: 失败/中止压缩的诚实词（C23：result 缺席 + errorMessage/aborted ——
#: 失败压缩绝不能宣成「完成」）。
COMPACTION_END_FAILED_MSG = "[上下文压缩未完成（将重试或已中止）]\n"

#: WP2：compaction_end typed 事实块封闭词表（缺席/非法值统一记 unknown，
#: 绝不编造；vendor summary 文本按 ADR-0288 W09 永不入块）。
COMPACTION_UNKNOWN = "unknown"
COMPACTION_STATUSES = frozenset({"completed", "aborted", "failed", "unknown"})
COMPACTION_REASONS = frozenset({"threshold", "manual", "overflow", "unknown"})
COMPACTION_FACT_FIELDS = (
    "status",
    "reason",
    "tokens_before",
    "estimated_tokens_after",
    "first_kept_entry_id",
    "context_shape_changed",
)


def _parse_non_negative_int_fact(value: Any) -> Optional[int]:
    """解析非负整数 token 事实；布尔/浮点/无穷大/负值/非法类型返回 None。"""
    if isinstance(value, (bool, float)) or value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def build_compaction_fact_block(event: Any) -> Optional[dict[str, Any]]:
    """``compaction_end`` → 闭合词表 typed 事实块（纯函数，WP2）。

    - ``result.tokensBefore`` / ``result.estimatedTokensAfter`` /
      ``result.firstKeptEntryId`` 缺席或非合法值时统一记 ``"unknown"``；
    - 失败/中止压缩 ``context_shape_changed=False``（不改上下文形状）；
    - ``result.summary`` 文本不进事实块（ADR-0288 W09）。
    """
    if not isinstance(event, dict) or event.get("type") != "compaction_end":
        return None
    result = event.get("result")
    aborted = bool(event.get("aborted"))
    has_result = isinstance(result, dict)
    if aborted:
        status = "aborted"
    elif has_result:
        status = "completed"
    else:
        status = "failed"

    raw_reason = str(event.get("reason") or "").strip().lower()
    reason = raw_reason if raw_reason in COMPACTION_REASONS else COMPACTION_UNKNOWN

    tokens_before: Any = COMPACTION_UNKNOWN
    tokens_after: Any = COMPACTION_UNKNOWN
    first_kept: Any = COMPACTION_UNKNOWN
    if has_result and not aborted:
        tb = _parse_non_negative_int_fact(result.get("tokensBefore"))
        ta = _parse_non_negative_int_fact(result.get("estimatedTokensAfter"))
        raw_kept = result.get("firstKeptEntryId")
        kept = (
            "".join(ch for ch in raw_kept if ord(ch) >= 32 and ord(ch) != 127).strip()[:64]
            if isinstance(raw_kept, str)
            else ""
        )
        tokens_before = tb if tb is not None else COMPACTION_UNKNOWN
        tokens_after = ta if ta is not None else COMPACTION_UNKNOWN
        first_kept = kept if kept else COMPACTION_UNKNOWN

    return {
        "status": status,
        "reason": reason,
        "tokens_before": tokens_before,
        "estimated_tokens_after": tokens_after,
        "first_kept_entry_id": first_kept,
        "context_shape_changed": status == "completed",
    }


def _handle_compaction_end(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    # GOAL-20261129-01 WP3 / P6 WP2：typed 有界事实加性披露（tokens/kept 锚点/
    # 失败原因/闭合词表 typed_facts）；vendor summary 文本不进 SSE（有界事实，
    # 不携带内容）。纯函数 —— 事实只来自事件本体。
    from app.services.chat.continuation_checkpoint import extract_compaction_facts

    facts = extract_compaction_facts(event)
    if facts is None:
        # 防御兜底（正常路由只进 compaction_end dict）：按 C23「result 缺席
        # ≠ 完成」的收紧语义，兜底也不得宣成完成（R1 P3-2）。
        return sse_event("content", {
            "content": COMPACTION_END_FAILED_MSG,
            "compaction": {
                "ok": False,
                "reason": "unparsed_event",
                "typed_facts": {
                    "status": "failed",
                    "reason": COMPACTION_UNKNOWN,
                    "tokens_before": COMPACTION_UNKNOWN,
                    "estimated_tokens_after": COMPACTION_UNKNOWN,
                    "first_kept_entry_id": COMPACTION_UNKNOWN,
                    "context_shape_changed": False,
                },
            },
            "session_id": session_id,
        })
    content = COMPACTION_END_MSG if facts.get("ok") else COMPACTION_END_FAILED_MSG
    return sse_event("content", {
        "content": content,
        "compaction": facts,
        "session_id": session_id,
    })


# ── 用量记账事实块（ADR-0326，goal P5 WP3）────────────────────────────────

#: 用量事实块字段上界（有界投影；vendor UsageEntry 字段：kind/provider/
#: model/usage/note/id/parentId/timestamp —— 无耗时字段，不编造）。
_USAGE_KIND_CAP = 32
_USAGE_WORD_CAP = 64
_USAGE_NOTE_CAP = 120
_USAGE_STATUS_RECORDED = "usage_recorded"
_USAGE_STATUS_UNKNOWN = "usage_unknown"
_USAGE_TOKEN_FIELDS = (
    # vendor Usage 字段 → 事实块键（snake_case，与宿主账本一致）
    ("input", "input"),
    ("output", "output"),
    ("cacheRead", "cache_read"),
    ("cacheWrite", "cache_write"),
    ("totalTokens", "total_tokens"),
)


def _bounded_usage_word(value: Any, cap: int) -> str:
    """诊断/账本面的有界词（去控制字符，防伪造多行）。"""
    if not isinstance(value, str):
        return ""
    clean = "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    return clean.strip()[:cap]


def build_usage_fact_block(event: Any) -> Optional[dict[str, Any]]:
    """``entry_appended``（entry.type=="usage"）→ 闭合词表 typed 事实块（纯函数）。

    - 字段齐全（5 个 token 字段 + cost.total 均为合法非负值）→
      ``status="usage_recorded"``；任一缺席/非法 → ``"usage_unknown"``
      且缺席字段记 ``"unknown"``（绝不补 0 冒充事实，ADR-0319 口径）；
    - 非 usage 条目（消息/compaction 等 entry_appended）→ None（不属本词表）；
    - vendor summary/note 自由文本不进事实块主字段（note 有界投影，
      与 extension_error 的有界 message 同口径）。
    """
    if not isinstance(event, dict) or event.get("type") != "entry_appended":
        return None
    entry = event.get("entry")
    if not isinstance(entry, dict) or entry.get("type") != "usage":
        return None

    usage = entry.get("usage")
    has_usage_obj = isinstance(usage, dict)
    usage = usage if has_usage_obj else {}

    facts: dict[str, Any] = {}
    complete = has_usage_obj
    for vendor_key, fact_key in _USAGE_TOKEN_FIELDS:
        parsed = _parse_non_negative_int_fact(usage.get(vendor_key))
        facts[fact_key] = parsed if parsed is not None else "unknown"
        if parsed is None:
            complete = False

    cost_total: Any = "unknown"
    cost = usage.get("cost")
    if isinstance(cost, dict):
        raw_total = cost.get("total")
        if (
            isinstance(raw_total, (int, float))
            and not isinstance(raw_total, bool)
            and raw_total >= 0
            and raw_total == raw_total  # NaN 拒收
            and raw_total != float("inf")
        ):
            cost_total = float(raw_total)
        else:
            complete = False
    else:
        complete = False
    facts["cost_total"] = cost_total
    # ADR-0329（goal P5 WP2）：加性提取 provider 报价标志（vendor UsageEntry
    # 现状不携带 —— 台账按 vendor 目录价口径记 estimated；未来条目携带时
    # 合流面如实升级为 provider）。缺席记 None，不影响 completeness 判定。
    facts["cost_from_provider"] = (
        cost.get("totalFromProvider")
        if isinstance(cost, dict) and isinstance(cost.get("totalFromProvider"), bool)
        else None
    )

    facts["status"] = _USAGE_STATUS_RECORDED if complete else _USAGE_STATUS_UNKNOWN
    facts["kind"] = _bounded_usage_word(entry.get("kind"), _USAGE_KIND_CAP) or "unknown"
    facts["provider"] = _bounded_usage_word(entry.get("provider"), _USAGE_WORD_CAP) or "unknown"
    facts["model"] = _bounded_usage_word(entry.get("model"), _USAGE_WORD_CAP) or "unknown"
    facts["note"] = _bounded_usage_word(entry.get("note"), _USAGE_NOTE_CAP)
    facts["entry_id"] = _bounded_usage_word(entry.get("id"), _USAGE_WORD_CAP)
    facts["recorded_at"] = _bounded_usage_word(entry.get("timestamp"), _USAGE_WORD_CAP) or "unknown"
    return facts


def _handle_entry_appended(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """vendor UsageEntry 追加事件（cache_warm 自 v1.7.0、扩展 appendUsage 自
    v1.8.0 起）——观测面：不入 SSE（用量是运营事实，不是会话内容），有界
    结构化落盘 + 诊断计数。台账入账与检查点刷新**不在本层**（review P1-1：
    非流式 drain 不经 map_event_to_sse —— 两者统一收口在
    ``continuation_checkpoint.observe_usage_event``，由 bridge 双循环挂点
    调用）；原始事件本体由 bridge drain 无差别写入 turn evidence ring。
    """
    facts = build_usage_fact_block(event)
    if facts is None:
        # 消息类 entry_appended（每 turn 必达的高频事件）——静默跳过。
        return None
    logger.info(
        "[PiEventMapper] usage entry appended: status=%s kind=%s model=%s "
        "input=%s output=%s total=%s",
        facts.get("status"), facts.get("kind"), facts.get("model"),
        facts.get("input"), facts.get("output"), facts.get("total_tokens"),
    )
    _diag_stats.record("usage_entry", {
        "status": str(facts.get("status"))[:32],
        "kind": str(facts.get("kind"))[:32],
    })
    return None


# extension_error 观测面字段上界（宿主完整性信号 —— 有界记录，不转发 SSE）。
_EXTENSION_ERROR_PATH_CAP = 120
_EXTENSION_ERROR_MSG_CAP = 300


def _handle_extension_error(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """extension runner 的宿主完整性信号（#11264，v1.6.0 起 RPC 模式事件化）。

    Vendor 形状（rpc-mode.ts onError）：``{type: "extension_error",
    extensionPath, event, error}`` —— ``error`` 是 message 字符串，vendor 在
    RPC 重发时已丢弃 ``stack``，本层同样只收 message、不收堆栈。

    **丢弃 ≠ 吞掉**：返回 None（这是宿主/扩展完整性信号，不是会话内容，
    绝不污染 SSE 流），但必须经 logger.warning 结构化落盘，让模型回退、
    扩展 hook 崩溃等在观测面可见。原始事件本体由 bridge drain 循环
    （agent_pi_bridge.py ``record_sse_event``）无差别写入 turn evidence ring，
    断面恢复/审计可重放 —— 本层不重复造缝。
    """
    ext_path = str(event.get("extensionPath") or "unknown").replace("\\", "/")
    ext_name = ext_path.rsplit("/", 1)[-1][:_EXTENSION_ERROR_PATH_CAP] or "unknown"
    inner = event.get("event")
    if isinstance(inner, dict):
        event_kind = str(inner.get("type", "") or "")[:80]
    elif inner:
        event_kind = str(inner)[:80]
    else:
        event_kind = "<unknown>"
    raw_error = event.get("error")
    if isinstance(raw_error, dict):
        raw_error = raw_error.get("message", raw_error)
    # redact_paths：错误消息里不得出现宿主文件系统路径（无路径穿越）。
    error_msg = _sanitize_for_client(str(raw_error if raw_error not in (None, "") else "unknown"))
    error_msg = error_msg[:_EXTENSION_ERROR_MSG_CAP]
    logger.warning(
        "[PiEventMapper] extension_error (dropped from SSE, visible in logs/turn evidence): "
        "extension=%s event=%s error=%s",
        ext_name,
        event_kind,
        error_msg,
    )
    _diag_stats.record("extension_error", {
        "extension": ext_name, "event": event_kind[:64], "error": error_msg[:200],
    })
    return None


def _handle_extension_ui_request(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """G29：原生 dialog 请求 → ``pi_interaction`` 卡片投影。

    纯翻译：卡片负载由交互服务在 sink 侧富化进 ``_webgis_interaction``
    （宿主交互 id / turn 归属 / 选项表 / deadline），本层不加状态。事件
    经 rpc.events 队列进入本循环 → 自动落入 TurnResumeRegistry ring，
    断线重连可重放（WP10）。
    """
    payload = event.get("_webgis_interaction")
    if not isinstance(payload, dict):
        return None
    return sse_event("pi_interaction", payload)


def _handle_extension_ui_update(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """G29：卡片状态更新（answered/cancelled/timed_out/invalidated/resolved）。"""
    payload = event.get("_webgis_interaction")
    if not isinstance(payload, dict):
        return None
    return sse_event("pi_interaction_update", payload)


def _handle_extension_ui_fire(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """G29：fire-and-forget 只读投影（notify/status/widget/title/editor 建议）。"""
    payload = event.get("_webgis_fire")
    if not isinstance(payload, dict):
        return None
    return sse_event("pi_ui", payload)


def _handle_pi_turn_message(event: dict, session_id: str, cache_lookup: Optional[Callable], *, turn_stats: Optional[Callable[[], dict]] = None) -> Optional[str]:
    """G29：运行中追加指令的接纳回执（steer/follow_up disposition）。"""
    payload = event.get("_webgis_steer")
    if not isinstance(payload, dict):
        return None
    return sse_event("pi_turn_message", payload)


_EVENT_HANDLERS: dict[str, Callable[..., Optional[str]]] = {
    "message_update": _handle_message_update,
    "tool_execution_start": _handle_tool_execution_start,
    "tool_execution_end": _handle_tool_execution_end,
    "agent_end": _handle_agent_end,
    "agent_settled": _handle_agent_settled,
    "auto_retry_start": _handle_auto_retry_start,
    "auto_retry_end": _handle_auto_retry_end,
    "compaction_start": _handle_compaction_start,
    "compaction_end": _handle_compaction_end,
    # ADR-0326：vendor UsageEntry 追加（cache_warm 自 v1.7.0、扩展
    # appendUsage 自 v1.8.0）→ 用量台账（观测面，不入 SSE）。
    "entry_appended": _handle_entry_appended,
    # #11264（v1.6.0）：extension runner 完整性信号 —— 只观测不转发 SSE。
    "extension_error": _handle_extension_error,
    # G29：原生 UI 子协议合成事件（sink 侧富化，本层纯翻译）。
    "extension_ui_request": _handle_extension_ui_request,
    "extension_ui_update": _handle_extension_ui_update,
    "extension_ui_fire": _handle_extension_ui_fire,
    "pi_steer_disposition": _handle_pi_turn_message,
}


def _text_gate_dispatch(
    event: dict, session_id: str, text_gate: TurnTextGate,
) -> tuple:
    """流式文本过闸（见 pi_text_gate）。返回 ``(事件已被闸消费, 先下发的 SSE)``。

    只有文本块的事件被闸消费：放行 / 暂缓 / 丢弃都在这里决定。其余事件只在
    段的去向明确时结算——随后是工具调用 → 未放行的丢弃；否则补发终答的
    溢出，再照常映射本事件。
    """
    event_type = event.get("type", "")
    if event_type == "message_update":
        assistant_event = event.get("assistantMessageEvent") or {}
        kind = str(assistant_event.get("type") or "")
        if kind == "text_start":
            text_gate.on_block_start()
            return True, None
        if kind == "text_delta":
            delta = assistant_event.get("delta", "")
            release = text_gate.on_text_delta(delta, markup=is_pure_tool_markup(delta))
            if not release:
                return True, None
            return True, sse_event("token", {
                "content": release,
                "is_reasoning": False,
                "session_id": session_id,
            })
        if kind.startswith("toolcall"):
            text_gate.resolve(followed_by_tool_call=True)
        return False, None
    if event_type == "tool_execution_start":
        text_gate.resolve(followed_by_tool_call=True)
        return False, None
    release = text_gate.resolve(followed_by_tool_call=False)
    return False, (
        sse_event("token", {
            "content": release, "is_reasoning": False, "session_id": session_id,
        })
        if release else None
    )


def map_event_to_sse(
    event: dict,
    session_id: str = "",
    cache_lookup: Optional[Callable[[str], Optional[Any]]] = None,
    turn_stats: Optional[Callable[[], dict]] = None,
    text_gate: Optional[TurnTextGate] = None,
) -> Optional[str]:
    """Map a Pi AgentSessionEvent to an SSE-formatted string.

    Args:
        event: Pi event dictionary
        session_id: Session ID — used to stamp the SSE payload's session_id field.
                    Caller must pass the turn-scoped id (not a stale bridge field),
                    since Pi events carry no session of their own.
        cache_lookup: Optional callable (tool_call_id,) -> ToolDispatchResult
                      injected by PiBridge (ADR-0022 rendezvous), with the
                      verified turn session captured by the caller.
        turn_stats: Optional zero-arg callable returning the turn's observed
                    counters ({"tool_step_count": int, "final_text": str}),
                    consumed by the agent_settled handler (audit #820, #855).
        text_gate: Optional per-turn ``TurnTextGate`` (PiBridge's stream pump
                    owns it). 给出时模型的文本通道先过闸再进气泡；不给则
                    只丢弃整段都是工具调用标记的增量（旧行为）。

    Returns:
        SSE-formatted string or None if unhandled
    """
    pre: Optional[str] = None
    if text_gate is not None:
        consumed, pre = _text_gate_dispatch(event, session_id, text_gate)
        if consumed:
            return pre
    event_type = event.get("type", "")
    handler = _EVENT_HANDLERS.get(event_type)
    if handler is None:
        sse = _handle_unknown_event(event, session_id)
    else:
        sse = handler(event, session_id, cache_lookup, turn_stats=turn_stats)
    if pre:
        return pre + (sse or "")
    return sse
