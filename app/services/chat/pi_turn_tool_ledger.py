"""回合工具期限账本（GOAL-20261230-P 组 B / ADR-0366）。

QA-25 横断模式「空响应/预算暴毙」的事故面：重 execute_python 链把 300s
回合预算烧完后，vendor 空正文 settle，宿主只回 generic「模型返回了空响应」
——用户与诊断面都拿不到「哪些工具跑了、各跑了多久、哪些还没回来」的进展
证据。本模块是回合内的**工具级期限账本**：观察
``tool_execution_start``/``tool_execution_end`` 原生事件，按 toolCallId
开账/销账并记时长；回合终态（预算耗尽 / stall / 空正文 settle）时把
snapshot 挂进 typed 错误载荷，禁止无证据的空响应。

分层口径（B2）：
  - 心跳/进展保活：``PI_HEARTBEAT_INTERVAL`` keepalive 注释行照旧；
    有在途工具时 keepalive 行携带 ``tool=<name> running=<seconds>s`` 上下文；
  - 工具级期限账本：本模块（观察面——宿主只能观测 vendor 侧工具，不能
    单独取消单个工具；整轮取消仍由 abort RPC 收口）；
  - 整轮硬预算：``PI_TURN_TOTAL_TIMEOUT`` 每心跳迭代检查（既有），耗尽时
    错误载荷追加 ``tool_progress`` 块 + 可操作提示。

never-raise：观察面绝不打断事件流；snapshot 纯读且有界。
"""
from __future__ import annotations

import time
from typing import Any

# 账本有界：executed 明细上限（超出只计数不再留明细，防长回合膨胀）。
_MAX_EXECUTED_ENTRIES = 64
_TOOL_NAME_MAX = 48


class TurnToolLedger:
    """单回合工具期限账本（非线程安全——事件循环内串行使用）。"""

    def __init__(self) -> None:
        self._open: dict[str, dict[str, Any]] = {}  # call_id -> {tool, started}
        self._executed: list[dict[str, Any]] = []   # 销账明细（有界）
        self._executed_overflow = 0
        # 构造即回合起点（桥在 turn 旗标区创建账本）；mark_turn_start 幂等。
        self._started_monotonic: float | None = time.monotonic()

    def mark_turn_start(self) -> None:
        if self._started_monotonic is None:
            self._started_monotonic = time.monotonic()

    def observe(self, event: Any) -> None:
        """观察原生事件；开账/销账。任何异常都吞掉（观察面绝不打断流）。"""
        try:
            if not isinstance(event, dict):
                return
            ev_type = str(event.get("type") or "")
            if ev_type == "tool_execution_start":
                call_id = str(event.get("toolCallId") or "")
                if not call_id or call_id in self._open:
                    return
                tool = str(event.get("toolName") or "unknown")[:_TOOL_NAME_MAX]
                self._open[call_id] = {"tool": tool, "started": time.monotonic()}
            elif ev_type == "tool_execution_end":
                call_id = str(event.get("toolCallId") or "")
                entry = self._open.pop(call_id, None)
                if entry is None:
                    return  # 重复 end / 未知 id：去重面已在桥内处理，账本幂等跳过
                duration_ms = int((time.monotonic() - entry["started"]) * 1000)
                if len(self._executed) < _MAX_EXECUTED_ENTRIES:
                    self._executed.append({
                        "tool": entry["tool"],
                        "tool_call_id": call_id,
                        "duration_ms": duration_ms,
                    })
                else:
                    self._executed_overflow += 1
        except Exception:  # noqa: BLE001 — 观察面绝不打断事件流
            return

    def open_tool_seconds(self) -> float:
        """在途工具的最长已运行秒数（无在途工具返回 0.0）。"""
        if not self._open:
            return 0.0
        now = time.monotonic()
        return max((now - e["started"] for e in self._open.values()), default=0.0)

    def open_tool_names(self) -> list[str]:
        """在途工具名（去重，保持插入序，截断到与 executed 同界）。"""
        seen: dict[str, None] = {}
        for e in self._open.values():
            seen.setdefault(e["tool"], None)
        return list(seen)[:_MAX_EXECUTED_ENTRIES]

    def elapsed_seconds(self) -> float:
        """回合已运行秒数（mark_turn_start 未调用时为 0.0）。"""
        if self._started_monotonic is None:
            return 0.0
        return time.monotonic() - self._started_monotonic

    def has_activity(self) -> bool:
        """本回合是否有任何工具活动（在途或已销账）。"""
        return bool(self._open or self._executed)

    def snapshot(self) -> dict[str, Any]:
        """typed 错误载荷的 ``tool_progress`` 块（纯读，快照语义）。"""
        now = time.monotonic()
        open_list = [
            {
                "tool": e["tool"],
                "tool_call_id": call_id,
                "running_ms": int((now - e["started"]) * 1000),
            }
            for call_id, e in list(self._open.items())[:_MAX_EXECUTED_ENTRIES]
        ]
        total_ms = sum(e["duration_ms"] for e in self._executed)
        return {
            "executed_count": len(self._executed) + self._executed_overflow,
            "executed": self._executed,
            "open": open_list,
            "executed_total_ms": total_ms,
            "executed_truncated": self._executed_overflow > 0,
            "elapsed_ms": int(self.elapsed_seconds() * 1000),
        }
