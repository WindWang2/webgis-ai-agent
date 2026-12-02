"""从既有 turn_journal 重建组合摘要（GOAL-20261201-01 WP06/WP07）。

tracker 是进程内派生态（turn 结束即回收）—— 崩溃恢复 / 跨进程诊断需要
**不依赖新字段**的重建路径：turn_journal 的 tool_started/tool_succeeded/
tool_failed/tool_late 事件以 ``causal_id = tool_call_id`` 记账，而嵌套
toolCallId 形如 ``<parent>/<n>``（vendor 约定），父子关系因此**纯派生可重建**。

本模块不落盘、不建第二账本：输入是 ``TurnEventLedger.list_events`` 的行
dict（或等价 shape），输出与 ``CompositionTracker.summary()`` 同键的封闭
有界摘要（budget/output_bytes 等进程内事实缺席 → 诚实缺省 0）。
"""
from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

from app.services.chat.pi_composition.tracker import parse_parent_id

logger = logging.getLogger(__name__)

_START = "tool_started"
_SUCCEEDED = "tool_succeeded"
_FAILED = "tool_failed"


def _call_id_of(event: Mapping[str, Any]) -> str:
    """causal_id 优先（kernel 全量记账）；回退 detail.tool_call_id。"""
    causal = str(event.get("causal_id") or "")
    if causal:
        return causal
    detail = event.get("detail")
    if isinstance(detail, Mapping):
        return str(detail.get("tool_call_id") or "")
    return ""


def composition_summary_from_events(
    events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """journal 事件序 → 与 tracker.summary() 同键的有界摘要。

    - 父子：``parse_parent_id`` + 父 id 必须已在该事件序中出现（未知父 →
      顶层，绝不伪造）；
    - 状态：started=running；succeeded=ok；failed=failed；无 start 的终态
      计入 ``unknown_completions``（abort 批尾 / 迟到回执）；
    - ``settled``：事件序含 ``turn_ended`` → turn 已终局。kernel 只对命中
      capability / 失败 / 带 ref 的步骤记 start/终态 —— 顶层 vendor 内置工具
      （codemode）没有 journal 行，其 provisional 占位永远无法闭合；
      settled turn 按契约全部工具已终态，故 ``incomplete=False``
      （R1 P2-2：不得把 journal 缺口谎报成未完成）。未 settled 时才按
      running 计 incomplete。
    """
    nodes: dict[str, dict[str, Any]] = {}   # call_id -> {depth:int, status:str}
    # 两趟扫描：先建树（start 事件，父序无关 —— 父未到先置 provisional
    # 深度，父后到再补链），再套终态。读取方即使给出非因果序（latest_first
    # 尾读的原始形态）也能重建，投影对事件顺序鲁棒。
    for event in events:
        if str(event.get("kind") or "") != _START:
            continue
        call_id = _call_id_of(event)
        if not call_id or call_id in nodes:
            continue
        parent = parse_parent_id(call_id)
        depth = nodes[parent]["depth"] + 1 if parent is not None and parent in nodes else (
            parent.count("/") + 1 if parent is not None else 0
        )
        nodes[call_id] = {"depth": int(depth), "status": "running"}
        # 父未建（乱序）：为父补占位，保证子深度可读（占位随父 start 到齐
        # 时已被占用 —— 父的 start 若后到会走 call_id in nodes 跳过，深度
        # 由自身 id 段数决定，与子推导一致）。
        if parent is not None and parent not in nodes:
            nodes.setdefault(parent, {
                "depth": parent.count("/"), "status": "running",
            })
    unknown = 0
    for event in events:
        kind = str(event.get("kind") or "")
        if kind not in (_SUCCEEDED, _FAILED, "tool_late"):
            continue
        call_id = _call_id_of(event)
        if not call_id:
            continue
        node = nodes.get(call_id)
        if node is None:
            unknown += 1
            continue
        if kind == _SUCCEEDED:
            node["status"] = "ok"
        elif kind == _FAILED:
            node["status"] = "failed"
        # tool_late 是观测事件：保留既有终态，不改写。

    settled = any(str(e.get("kind") or "") == "turn_ended" for e in events)
    depths = {k: int(v["depth"]) for k, v in nodes.items()}
    nested = [k for k, d in depths.items() if d >= 1]
    parents = [k for k, d in depths.items() if d == 0]
    running = 0 if settled else sum(
        1 for v in nodes.values() if v["status"] == "running")
    summary: dict[str, Any] = {
        "parents": len(parents),
        "parents_cancelled": 0,
        "nested_calls": len(nested),
        "nested_ok": sum(1 for k in nested if nodes[k]["status"] == "ok"),
        "nested_failed": sum(1 for k in nested if nodes[k]["status"] == "failed"),
        "nested_cancelled": 0,
        "nested_rejected": 0,
        "unknown_completions": min(unknown, 9999),
        "output_bytes": 0,
        "wall_ms": 0,
        "incomplete": bool(running),
        "settled": bool(settled),
        "source": "journal",
    }
    if running:
        summary["incomplete_reason"] = "UNCLOSED_STEPS"
    return summary
