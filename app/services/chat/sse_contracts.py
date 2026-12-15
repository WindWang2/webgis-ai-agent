"""Chat 域 SSE 事件契约：词表、typed emitter、序列不变量（H03）。

本模块是 legacy chat_stream 事件载荷的**单一事实源**：

- ``CHAT_EVENT_TYPES`` —— 后端真实发出的 chat 域 SSE 事件词表（文档化枚举，
  测试守卫其与实际发射一致：正向 emitter 方法 ⊆ 词表，反向实际发射 ⊆ 词表，
  见 tests/unit/test_sse_contracts.py 的 TestVocabulary）；
- ``TERMINAL_CHAT_EVENTS`` —— 终态事件词表，从 :mod:`app.utils.sse`
  再导出（不复制，单一来源）；
- :class:`TurnEventEmitter` —— 绑定会话/turn 身份的 typed 事件出口。
  chat_stream 的全部事件经此构造；每个方法是该事件载荷形状的定义点。

事件序列不变量（由 tests/unit/test_sse_contracts.py 与
tests/unit/test_sse_envelope_property.py 钉死）：

INV-1  ``id:`` 行在 :func:`app.utils.sse.sse_event_id_scope` 内按发射序
       严格单调 +1；scope 外无 id 行（keepalive 注释帧不占 id）。
INV-2  一个 turn 恰好一个终态事件（``done``/``task_complete``/
       ``task_error``/``task_cancelled``），且为最后一帧。
INV-3  ``plan_finalized``（若存在）先于终态事件。
INV-4  ``task_start`` 先于一切业务事件（``session`` 事件先于
       ``task_start``）。
INV-5  终态事件不经批处理延迟（SSEBatcher terminal 旁路）；结构事件前
       缓冲 token 先 flush。
INV-6  同会话 ``mutation_revision`` 单调不回退（权威在
       ``map_state._cartographic_mutation_revision``，事件仅携带）。
INV-7  错误事件（``task_error``/``step_error``/``error``）携带
       ``error_class``（见 :mod:`app.services.chat.error_taxonomy`）。

wire 兼容纪律：emitter 方法产出的载荷与既有逐字段兼容；新增字段只有
``turn_id``（发射侧关联键，前端忽略未知字段）。Pi 路径经
``pi_event_mapper`` 产出同名事件（session/task_id 语义差异见该模块）。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from app.utils.sse import (
    TERMINAL_EVENTS,
    sse_event,
)

# Chat 域事件词表。ghost 名（前端历史兼容名 message/thinking/...）不在
# 后端词表内 —— 这里只登记后端真实发射的事件。
# #1684（API-01 ④）：词表原自述「单一事实源」却漏 8 名真实发射的事件
# （map_finalization / explorer_progress / heartbeat / spatial_event 直调
# 字面量即可扫到、4 个 session_plan_* 走登记表投影）。反向守卫
# （test_vocabulary_covers_every_emitted_event）钉死「实际发射 ⊆ 词表」，
# 此后新增事件漏登记即红，而不是静默出一个前端不认的 wire 事件。
CHAT_EVENT_TYPES: frozenset[str] = frozenset({
    "session",        # 匿名会话绑定（owner_token 下发，route 层）
    "task_start",
    "token",
    "content",
    "keep_alive",
    "tool_call",
    "step_start",
    "step_result",
    "step_error",
    "step_cancelled",
    "tool_result",
    "plan_ready",
    "plan_step_done",
    "plan_finalized",
    "task_complete",
    "task_cancelled",
    "task_error",
    "error",          # route 层 catch-all 合成
    "done",
    "resume_gap",     # resume replay 截断标记（event_resume）
    "ui_action",      # mount_widget 挂件（canvas_affordance）
    "clarification",  # ClarificationEnvelope（requirement_ir blocking 歧义，方向 3）
    # ── #1684 补登记：以下 8 名此前在词表外但真实在 SSE wire 上 ──
    "map_finalization",   # Pi 路径地图完成度终验披露（agent_pi_bridge.py）
    "explorer_progress",  # post-turn explorer 桥接进度流（explorer/orchestrator.py）
    "heartbeat",          # explorer 流保活（explorer/orchestrator.py）
    "spatial_event",      # 空间事件 SSE 端点（api/routes/spatial_events.py）
    "session_plan_updated",     # SessionPlan 面板唯一实时通道（session_plan.SSE_EVENT_NAMES）
    "session_plan_progress",    # 同上
    "session_plan_superseded",  # 同上
    "session_plan_step",        # 同上（ADR-0180 kernel step 投影）
    "workflow_graph",           # 执行图有界投影，复用 session_plan 通道（ADR-0184 E8）
    # ── G29：Pi 原生运行中交互（非终态；经 pi_event_mapper 纯翻译投递）──
    "pi_interaction",         # 原生 dialog 请求卡片（extension_ui_request 投影）
    "pi_interaction_update",  # 卡片状态更新（answered/cancelled/timed_out/invalidated/resolved）
    "pi_ui",                  # fire-and-forget 只读投影（notify/status/widget/title/editor 建议）
    "pi_turn_message",        # 运行中追加指令的真实 disposition（steer/follow_up 接纳回执）
    # ── Pi runtime 观测面补登记（#1684 同款纪律：真实在 wire 上但词表外）──
    "attachment_receipt",    # 附件落盘回执（agent_pi_bridge.py:4294，逐帧有界载荷）
    "model_status",          # 模型运行状态投影（agent_pi_bridge.py:4256/4398；
                             #  session_model_service.sse_payload 有界投影）
    "turn_context_receipt",  # turn 资料回执（turn_receipt_lifecycle.py:154 additive 事件）
})

# 终态词表：单一来源是 app.utils.sse（SSEBatcher 的 immediate-flush 判定
# 与 resume 的 ended 判定共用它），此处再导出供 chat 域消费/测试。
TERMINAL_CHAT_EVENTS: frozenset[str] = frozenset(TERMINAL_EVENTS)


# 「显式携带 null」与「键不存在」的区分哨兵：geojson_ref 在主成功分支
# 恒在场（可为 None，前端/重放消费端依赖键的稳定性），而 repeated 分支
# 历史上没有该键。默认 _OMIT = 不携带；显式传 None = 携带 null。
_OMIT = object()


class TurnEventEmitter:
    """一次 legacy turn 的 typed SSE 事件出口。

    绑定 ``session_id``（必填，逐事件盖章）与可选 ``turn_id``/``task_id``
    （additive 关联字段）。所有方法经 :func:`app.utils.sse.sse_event`
    序列化 —— 本类不碰 wire 格式，只定义载荷形状。

    用法：``TurnEventEmitter(session_id=..., turn_id=...)`` 每 turn 构造
    一次；``emitter.token("hello")`` 返回即序列化的 SSE 帧。
    """

    __slots__ = ("session_id", "turn_id")

    def __init__(
        self,
        session_id: str,
        turn_id: Optional[str] = None,
    ) -> None:
        if not session_id:
            raise ValueError("TurnEventEmitter requires a session_id")
        self.session_id = session_id
        self.turn_id = turn_id

    def _payload(self, task_id: Optional[str] = None, **fields: Any) -> dict:
        """载荷组装（S3 review P2-1：键序契约化）。

        旧 wire 的主模式是业务字段在前、``session_id`` 收尾 —— 本方法保持
        该顺序：task_id → 业务字段 → turn_id（additive 关联键）→ session_id。
        **JSON 对象键序不是契约**（消费端一律 JSON.parse 后按名取用）；本
        顺序仅为最小化与旧 wire 的文本 diff。不变量按「字段集合等价 +
        additive 字段」表述，发射顺序（帧序）才是硬契约。
        """
        data: dict = {}
        if task_id is not None:
            data["task_id"] = task_id
        data.update(fields)
        if self.turn_id:
            data["turn_id"] = self.turn_id
        data["session_id"] = self.session_id
        return data

    # ── 生命周期 ────────────────────────────────────────────────────

    def task_start(self, task_id: str, owner_token: Optional[str] = None,
                   agent_runtime: str = "chatengine") -> str:
        payload = self._payload(task_id=task_id, agent_runtime=agent_runtime)
        if owner_token:
            payload["owner_token"] = owner_token
        return sse_event("task_start", payload)

    def task_complete(self, task_id: str, step_count: int, summary: str) -> str:
        return sse_event("task_complete", self._payload(
            task_id=task_id, step_count=step_count, summary=summary,
        ))

    def task_error(self, task_id: str, error: str, error_class: Optional[str] = None) -> str:
        # INV-7：错误事件必须携带 error_class（缺省诚实落 internal_error）。
        payload = self._payload(
            task_id=task_id, error=error,
            error_class=error_class or "internal_error",
        )
        return sse_event("task_error", payload)

    def task_cancelled(self, task_id: str) -> str:
        return sse_event("task_cancelled", self._payload(task_id=task_id))

    def done(self) -> str:
        return sse_event("done", self._payload())

    def keep_alive(self, message: str = "ping") -> str:
        return sse_event("keep_alive", {"message": message})

    # ── 内容流 ──────────────────────────────────────────────────────

    def token(self, content: str, is_reasoning: bool = False) -> str:
        return sse_event("token", self._payload(
            content=content, is_reasoning=is_reasoning,
        ))

    def content(self, text: str, streaming_done: Optional[bool] = None) -> str:
        payload = self._payload(content=text)
        if streaming_done is not None:
            payload["streaming_done"] = streaming_done
        return sse_event("content", payload)

    # ── 工具步 ──────────────────────────────────────────────────────

    def step_start(self, task_id: str, step_id: str, step_index: int, tool: str) -> str:
        return sse_event("step_start", self._payload(
            task_id=task_id, step_id=step_id, step_index=step_index, tool=tool,
        ))

    def tool_call(self, name: str, arguments: Any) -> str:
        return sse_event("tool_call", self._payload(name=name, arguments=arguments))

    def step_result(
        self,
        task_id: str,
        step_id: str,
        tool: str,
        result: Any,
        *,
        geojson_ref: Any = _OMIT,
        ref_descriptor: Optional[dict] = None,
        background_job_ids: Optional[Iterable[str]] = None,
    ) -> str:
        payload = self._payload(task_id=task_id, step_id=step_id, tool=tool, result=result)
        if geojson_ref is not _OMIT:
            # 显式传参即携带（含 None）—— 与旧 wire 的键稳定性一致
            payload["geojson_ref"] = geojson_ref
        if ref_descriptor:
            payload["ref_descriptor"] = ref_descriptor
        if background_job_ids:
            payload["background_job_ids"] = list(background_job_ids)
        return sse_event("step_result", payload)

    def step_error(
        self,
        task_id: str,
        step_id: str,
        tool: str,
        error: Any,
        *,
        failure_class: Optional[str] = None,
        recovery_action: Optional[str] = None,
        error_class: Optional[str] = None,
        recovery: Optional[dict] = None,
    ) -> str:
        payload = self._payload(
            task_id=task_id, step_id=step_id, tool=tool, error=error,
            # INV-7：错误事件必须携带 error_class（step 语境缺省 tool_error）。
            error_class=error_class or "tool_error",
        )
        if failure_class:
            payload["failure_class"] = failure_class
        if recovery_action:
            payload["recovery_action"] = recovery_action
        if recovery:
            # GOAL 05：统一恢复裁决随事件（bounded diagnostic+decision，
            # 来自 TDS 单 seam —— 与 Pi 路径同源）。
            payload["recovery"] = recovery
        return sse_event("step_error", payload)

    def step_cancelled(self, task_id: str, step_id: str, tool: str) -> str:
        return sse_event("step_cancelled", self._payload(
            task_id=task_id, step_id=step_id, tool=tool,
        ))

    def tool_result(self, name: str, result: Any) -> str:
        return sse_event("tool_result", self._payload(name=name, result=result))

    # ── 计划 ────────────────────────────────────────────────────────

    def plan_ready(self, task_id: str, intent: str, domains: list,
                   steps: list[dict]) -> str:
        return sse_event("plan_ready", self._payload(
            task_id=task_id, intent=intent, domains=domains, steps=steps,
        ))

    def plan_step_done(self, task_id: str, step_n: int) -> str:
        return sse_event("plan_step_done", self._payload(task_id=task_id, step_n=step_n))

    def plan_finalized(self, task_id: str, skipped: list[int]) -> str:
        return sse_event("plan_finalized", self._payload(task_id=task_id, skipped=skipped))
