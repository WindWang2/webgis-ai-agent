"""回合工具期限账本单元测试（GOAL-20261230-P 组 B / ADR-0366）。

锁四条契约：
  1. 开账/销账与时长记录（tool_execution_start → end 产生 executed 明细）；
  2. snapshot 形状：executed_count / open（running_ms）/ elapsed_ms /
     executed_total_ms，且纯读可重复调用；
  3. 有界性：executed 明细超界只计数（executed_truncated）不无限膨胀；
  4. never-raise：非 dict / 未知字段 / 重复 end / start 后无 end 都不抛。
"""
from __future__ import annotations

import time

from app.services.chat.pi_turn_tool_ledger import TurnToolLedger


def _evt(kind: str, call_id: str, tool: str = "execute_python") -> dict:
    return {"type": f"tool_execution_{kind}", "toolCallId": call_id, "toolName": tool}


def test_open_close_records_duration():
    ledger = TurnToolLedger()
    ledger.mark_turn_start()
    ledger.observe(_evt("start", "c1"))
    time.sleep(0.02)
    ledger.observe(_evt("end", "c1"))
    snap = ledger.snapshot()
    assert snap["executed_count"] == 1
    assert snap["executed"][0]["tool"] == "execute_python"
    assert snap["executed"][0]["tool_call_id"] == "c1"
    assert snap["executed"][0]["duration_ms"] >= 15
    assert snap["open"] == []
    assert ledger.has_activity() is not False  # 有销账记录 → 有活动
    assert ledger.has_activity()


def test_snapshot_reports_open_tools_with_running_ms():
    ledger = TurnToolLedger()
    ledger.observe(_evt("start", "c1", "execute_python"))
    time.sleep(0.02)
    snap = ledger.snapshot()
    assert snap["executed_count"] == 0
    assert len(snap["open"]) == 1
    assert snap["open"][0]["tool"] == "execute_python"
    assert snap["open"][0]["running_ms"] >= 15
    assert ledger.open_tool_names() == ["execute_python"]
    assert ledger.open_tool_seconds() >= 0.02


def test_snapshot_is_pure_read_and_repeatable():
    ledger = TurnToolLedger()
    ledger.observe(_evt("start", "c1"))
    ledger.observe(_evt("end", "c1"))
    a = ledger.snapshot()
    b = ledger.snapshot()
    assert a == b
    a["executed_count"] = 999  # 改快照不影响账本
    assert ledger.snapshot()["executed_count"] == 1


def test_executed_list_bounded_with_overflow_counter():
    ledger = TurnToolLedger()
    for i in range(80):
        call_id = f"c{i}"
        ledger.observe(_evt("start", call_id))
        ledger.observe(_evt("end", call_id))
    snap = ledger.snapshot()
    assert snap["executed_count"] == 80
    assert len(snap["executed"]) == 64
    assert snap["executed_truncated"] is True


def test_never_raises_on_malformed_or_duplicate_events():
    ledger = TurnToolLedger()
    ledger.observe(None)
    ledger.observe("not-a-dict")
    ledger.observe({"type": "tool_execution_start"})  # 无 call_id：忽略
    ledger.observe(_evt("end", "ghost"))  # 未开账的 end：幂等跳过
    ledger.observe(_evt("start", "c1"))
    ledger.observe(_evt("start", "c1"))  # 重复 start：忽略
    ledger.observe(_evt("end", "c1"))
    ledger.observe(_evt("end", "c1"))  # 重复 end：幂等跳过
    snap = ledger.snapshot()
    assert snap["executed_count"] == 1
    assert snap["open"] == []
    assert ledger.elapsed_seconds() >= 0.0  # 构造即起钟（幂等 mark 不回拨）


def test_elapsed_and_activity_semantics():
    ledger = TurnToolLedger()
    assert ledger.elapsed_seconds() >= 0.0  # 构造即起钟
    assert not ledger.has_activity()
    ledger.mark_turn_start()  # 幂等：不回拨已起的钟
    first = ledger.elapsed_seconds()
    time.sleep(0.01)
    assert ledger.elapsed_seconds() >= first
    ledger.observe(_evt("start", "c1"))
    assert ledger.has_activity()
