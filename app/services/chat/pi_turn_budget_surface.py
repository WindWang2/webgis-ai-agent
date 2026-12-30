"""回合终态 typed 载荷与观测构造（GOAL-20261230-P 组 B / ADR-0366）。

从 ``PiBridge.stream_prompt``/``prompt`` 抽出的**纯构造层**：预算耗尽 /
stall / 空正文 settle 的 typed 错误载荷、审计事件发射、keepalive 进展行。
桥内只留薄调用（god_modules 棘轮纪律：桥不因观测面膨胀）。

口径与 ``pi_turn_tool_ledger`` / ``pi_runtime_audit`` 同源；错误文案与
error_class 词表是宿主-前端契约，改动须同步旅程 j101 与
``tests/unit/test_pi_bridge_budget_progress.py``。
"""
from __future__ import annotations

from typing import Any

from app.services.chat.error_taxonomy import error_class_for_turn_failure
from app.services.chat.pi_turn_tool_ledger import TurnToolLedger


def _audit_budget_terminal(kind: str, *, session_id: str, turn_id: str,
                           progress: dict, reason: str = "",
                           path: str = "") -> None:
    """预算/停滞终态审计（never-raise；kind 封闭词表在审计模块内校验）。"""
    try:
        from app.services.chat.pi_runtime_audit import (
            record_pi_runtime_audit_event,
        )

        detail: dict[str, Any] = {
            "executed_count": progress.get("executed_count", 0),
            "open_count": len(progress.get("open", [])),
            "elapsed_ms": progress.get("elapsed_ms", 0),
        }
        if reason:
            detail["reason"] = reason
        if path:
            detail["path"] = path
        record_pi_runtime_audit_event(
            kind, session_id=session_id, turn_id=turn_id, detail=detail)
    except Exception:  # noqa: BLE001 — 审计绝不阻断
        return


def audit_turn_terminal(kind: str, *, session_id: str, turn_id: str,
                        ledger: TurnToolLedger, reason: str = "",
                        path: str = "") -> None:
    """预算/停滞终态审计（流式与非流式共用薄入口）。"""
    _audit_budget_terminal(
        kind, session_id=session_id, turn_id=turn_id,
        progress=ledger.snapshot(), reason=reason, path=path)


def timeout_error_payload(
    *, reason: str, session_id: str, turn_id: str, run_id: str,
    ledger: TurnToolLedger, total_timeout_s: float, stall_timeout_s: float,
    audit_path: str = "",
) -> dict[str, Any]:
    """整轮预算耗尽 / stall 的 error 事件载荷（typed + 工具进展 + 审计）。"""
    progress = ledger.snapshot()
    audit_turn_terminal(
        "turn_budget_exhausted" if reason == "total" else "turn_stall_exhausted",
        session_id=session_id, turn_id=turn_id, ledger=ledger,
        reason=reason, path=audit_path,
    )
    executed = progress.get("executed_count", 0)
    open_count = len(progress.get("open", []))
    if reason == "total":
        return {
            "session_id": session_id, "turn_id": turn_id, "run_id": run_id,
            "error": (
                f"Pi agent turn exceeded the total budget of "
                f"{int(total_timeout_s)}s — events were still "
                "flowing but the whole turn ran too long. The turn "
                "has been aborted; please retry with a narrower request. "
                f"Tools executed this turn: {executed} "
                f"(open: {open_count}) — see tool_progress."
            ),
            "error_class": error_class_for_turn_failure("pi_turn_budget"),
            "tool_progress": progress,
            "budget_s": int(total_timeout_s),
            "elapsed_s": int(progress.get("elapsed_ms", 0) / 1000),
        }
    return {
        "session_id": session_id, "turn_id": turn_id, "run_id": run_id,
        "error": (
            f"Pi agent stalled — no events for {int(stall_timeout_s)}s. "
            "The agent may be stuck; please retry. "
            f"Tools executed this turn: {executed} — see tool_progress."
        ),
        # 单一事实源：pi_stall → provider_error（error_taxonomy 映射）。
        "error_class": error_class_for_turn_failure("pi_stall"),
        "tool_progress": progress,
        "stall_budget_s": int(stall_timeout_s),
    }


def empty_settle_error_payload(
    *, session_id: str, turn_id: str, run_id: str,
    ledger: TurnToolLedger, total_timeout_s: float,
) -> dict[str, Any]:
    """agent_settled 空正文结算的 task_error 载荷（按 elapsed/budget 三档）。

    零工具活动 → generic empty_result（真空响应与预算烧尽不同罪同罚是
    误报）；elapsed 已达预算（工具烧尽预算后 vendor 未产出正文）→ typed
    预算耗尽 + tool_progress + 可操作提示；elapsed 未达预算 → 中性表述
    （有工具活动但缺正文不必然是预算耗尽，按事实分档不夸大口径）。
    有活动两档都落审计（kind 按档位取封闭词表）。
    """
    progress = ledger.snapshot()
    executed = progress.get("executed_count", 0)
    open_count = len(progress.get("open", []))
    elapsed_s = int(progress.get("elapsed_ms", 0) / 1000)
    budget_exhausted = elapsed_s >= int(total_timeout_s)
    if not (executed or open_count):
        return {
            "task_id": session_id, "session_id": session_id,
            "turn_id": turn_id, "run_id": run_id,
            "error": "模型返回了空响应，请重试。",
            "error_class": error_class_for_turn_failure("empty_result"),
        }
    if budget_exhausted:
        _audit_budget_terminal(
            "turn_budget_exhausted", session_id=session_id,
            turn_id=turn_id, progress=progress, path="empty_settle")
        return {
            "task_id": session_id,
            "session_id": session_id,
            "turn_id": turn_id,
            "run_id": run_id,
            "error": (
                f"回合预算耗尽：本轮已执行 {executed} 个工具调用"
                f"（在途 {open_count} 个，用时 {elapsed_s}s/预算 "
                f"{int(total_timeout_s)}s）但模型未产出可见正文。"
                "请缩小任务范围或拆分为多轮后重试；"
                "已执行进展见 tool_progress 字段。"
            ),
            "error_class": error_class_for_turn_failure("pi_turn_budget"),
            "tool_progress": progress,
            "budget_s": int(total_timeout_s),
            "elapsed_s": elapsed_s,
        }
    _audit_budget_terminal(
        "turn_empty_settled_with_progress", session_id=session_id,
        turn_id=turn_id, progress=progress, path="empty_settle")
    return {
        "task_id": session_id,
        "session_id": session_id,
        "turn_id": turn_id,
        "run_id": run_id,
        "error": (
            f"模型未产出可见正文：本轮已执行 {executed} 个工具调用"
            f"（在途 {open_count} 个，用时 {elapsed_s}s/预算 "
            f"{int(total_timeout_s)}s）。请重试或缩小任务范围；"
            "已执行进展见 tool_progress 字段。"
        ),
        "error_class": error_class_for_turn_failure("empty_result"),
        "tool_progress": progress,
        "budget_s": int(total_timeout_s),
        "elapsed_s": elapsed_s,
    }


def keepalive_line(ledger: TurnToolLedger) -> str:
    """SSE keepalive 注释行：有在途工具时携带运行上下文（进展保活）。

    注释行不进气泡/历史；工具名与秒数帮助客户端在重 execute_python 链
    期间看到存活证据。
    """
    open_secs = ledger.open_tool_seconds()
    if open_secs > 0:
        names = "/".join(ledger.open_tool_names())[:80]
        return f": keepalive (tool={names} running={int(open_secs)}s)\n\n"
    return ": keepalive\n\n"
