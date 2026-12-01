"""组合证据投影（GOAL-20261201-01 WP06）。

三面投影，全部**加性**且**有界**，不建第二真相：
- ``composition_detail``：kernel 事件 detail 子对象（≤2KB detail 预算内）——
  组合摘要因此可从既有 turn_journal 重建（resume/diagnostics 消费）；
- ``attach_composition_to_response``：``PiToolResponse.details.resultAbi.composition``
  加性键（超 4KB ABI 预算时先裁 composition，绝不破坏 envelope 承诺）；
- ``composition_summary``：task_complete 的 turn 级摘要（经 turn_stats 注入，
  mapper 纯投影）。

字段语义：depth=0 顶层；nested mutating 拒绝原因见
``tracker.REJECT_MUTATING_NESTED``；所有字符串字段有界截断。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from app.services.chat.pi_composition.tracker import CompositionTracker

logger = logging.getLogger(__name__)

#: journal detail 中 composition 子对象的序列化预算（字节；detail 总预算 2KB）。
_COMPOSITION_DETAIL_MAX_BYTES = 900


def composition_detail(
    tracker: Optional[CompositionTracker],
    *,
    call_id: str = "",
    tool_name: str = "",
    event: str = "",
) -> dict[str, Any]:
    """kernel 事件 detail 的 composition 子对象（additive；失败返回 {}）。

    ``event`` ∈ {"tool_started", "tool_succeeded", "tool_failed",
    "tool_cancelled"}（既有 event kind 的 detail 扩展，不加新 kind）。
    """
    if tracker is None:
        return {}
    try:
        out: dict[str, Any] = {}
        if call_id:
            envelope = tracker.envelope_for(call_id)
            if envelope:
                out["call"] = envelope
        summary = tracker.summary()
        # summary.budget 是常量字段（诊断价值低、体积大）——detail 只留动态面。
        summary.pop("budget", None)
        out["turn_summary"] = summary
        if event:
            out["event"] = str(event)[:32]
        if tool_name:
            out["tool"] = str(tool_name)[:64]
        raw = json.dumps(out, ensure_ascii=False, default=str)
        if len(raw.encode("utf-8")) > _COMPOSITION_DETAIL_MAX_BYTES:
            # 超预算：只留 turn_summary（重建路径的最低需求）。
            out = {"turn_summary": summary, "event": str(event)[:32]}
        return out
    except Exception:  # noqa: BLE001 — detail 是披露面，绝不阻断 dispatch
        logger.debug("[PiComposition] composition_detail failed", exc_info=True)
        return {}


def attach_composition_to_response(
    response: Any,
    tracker: Optional[CompositionTracker],
    call_id: str,
) -> Any:
    """把 ``resultAbi.composition`` 挂进 PiToolResponse（加性；超 4KB 先裁）。

    envelope 收缩序（与 pi_result_abi._fit_envelope 同纪律：status/refs/error
    恒保留）：composition.children → composition.parent → composition 整键。
    tracker 缺席 / 调用不在树 / envelope 为空 → 原样返回（零行为变化）。
    """
    if tracker is None or not call_id:
        return response
    try:
        details = getattr(response, "details", None)
        if not isinstance(details, dict):
            return response
        envelope = details.get("resultAbi")
        if not isinstance(envelope, dict):
            # ABI 关闭（PI_RESULT_ABI=0）→ 不单独挂 composition（保持 master 行为）。
            return response
        composition = tracker.envelope_for(call_id)
        if not composition:
            return response
        envelope["composition"] = composition
        # 预算守卫：超出 4KB 承诺 → 收缩序裁 composition。
        from app.services.chat.pi_result_abi import _ENVELOPE_MAX_BYTES

        while len(json.dumps(envelope, ensure_ascii=False).encode("utf-8")) > _ENVELOPE_MAX_BYTES:
            comp = envelope.get("composition")
            if not isinstance(comp, dict):
                break
            if isinstance(comp.get("children"), dict):
                comp.pop("children", None)
                continue
            envelope.pop("composition", None)
            break
        return response
    except Exception:  # noqa: BLE001 — 披露是增值，绝不阻断工具返回
        logger.debug("[PiComposition] attach_composition failed", exc_info=True)
        return response
