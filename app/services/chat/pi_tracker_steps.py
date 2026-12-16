"""被拦截 / 失败的工具调用也要在 /tasks 留下 tracker 步骤（从 agent_pi_bridge 拆出）。

两个记录器共用同一道迟到回调守卫（#993）：回调所属回合不是该会话的活动
回合时不记。模块顶层不 import ``agent_pi_bridge``（防环）；活动回合的判定
在调用点从桥接模块取（保持对 ``agent_pi_bridge.active_turn_correlation``
打桩的既有语义）。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _running_task_step(request: Any, tool_name: str, arguments: dict) -> tuple[Any, Any, Any] | None:
    """该回调所属回合的 running 任务上新建一步；不满足条件时返回 None。"""
    from app.services.chat.engine_instance import try_get_chat_engine

    engine = try_get_chat_engine()
    if engine is None:
        return None
    from app import agent_pi_bridge as _bridge

    callback_turn = getattr(request, "verifiedTurnId", None)
    active_turn, _run, _sid = _bridge.active_turn_correlation(request.sessionId or "")
    if callback_turn is not None and callback_turn != active_turn:
        return None
    tasks = engine.tracker.list_by_session(request.sessionId or "")
    if not tasks:
        return None
    latest_task = tasks[-1]
    if latest_task.status.value != "running":
        return None
    step = engine.tracker.start_step(latest_task.id, tool_name, arguments)
    return engine, latest_task, step


def record_cancelled_tracker_step(request: Any, tool_name: str, arguments: dict) -> None:
    """#1069(A-6)：取消的 dispatch 也记 tracker 步骤（cancelled）。

    此前取消/异常路径在 tracker 记录块之前 early-return/re-raise —— /tasks
    对该工具完全无显示。与主记录块同款迟到回调守卫（#993）。
    """
    try:
        started = _running_task_step(request, tool_name, arguments)
        if started is not None:
            engine, latest_task, step = started
            engine.tracker.cancel_step(latest_task.id, step.id)
    except Exception:  # noqa: BLE001
        logger.debug("[PiBridge] cancelled tracker step record failed", exc_info=True)


def record_failed_tracker_step(
    request: Any, tool_name: str, arguments: dict, error: str
) -> None:
    """结构化失败返回（如结果过大）也记 tracker 步骤（failed）。

    与 record_cancelled_tracker_step 同款迟到回调守卫（#993）：否则 /tasks
    对该工具完全无显示。
    """
    try:
        started = _running_task_step(request, tool_name, arguments)
        if started is not None:
            engine, latest_task, step = started
            engine.tracker.fail_step(latest_task.id, step.id, error[:200])
    except Exception:  # noqa: BLE001
        logger.debug("[PiBridge] failed tracker step record failed", exc_info=True)
