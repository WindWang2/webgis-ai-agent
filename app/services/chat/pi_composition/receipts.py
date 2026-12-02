"""组合证据投影（GOAL-20261201-01 WP06）。

加性且有界，不建第二真相：
- ``attach_composition_to_response``：``PiToolResponse.details.resultAbi.composition``
  加性键（超 4KB ABI 预算时先裁 ``children``、再整键裁 ``composition``，
  绝不破坏 envelope 的 status/refs/error 承诺）。顶层叶子调用不产生该键
  （非嵌套路径逐字节兼容；R1 P2-3）；
- task_complete 的 turn 级摘要由 tracker.summary() 经 turn_stats 注入，
  mapper 侧白名单投影（见 pi_event_mapper）；
- journal 重建见 :mod:`journal_projection`（只读投影，不落第二账本）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from app.services.chat.pi_composition.tracker import CompositionTracker

logger = logging.getLogger(__name__)



def attach_composition_to_response(
    response: Any,
    tracker: Optional[CompositionTracker],
    call_id: str,
) -> Any:
    """把 ``resultAbi.composition`` 挂进 PiToolResponse（加性；超 4KB 先裁）。

    envelope 收缩序（与 pi_result_abi._fit_envelope 同纪律：status/refs/error
    恒保留）：composition.children → composition 整键。
    tracker 缺席 / 调用不在树 / envelope 为空（顶层叶子）→ 原样返回（零行为变化）。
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
