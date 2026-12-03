"""续作检查点中的组合事实（GOAL-20261201-01 WP06/WP07）。

`_journal_facts` 从既有 turn_journal 事件重建组合摘要（journal_projection），
只对真实嵌套活动（子调用/嵌套拒绝）加性携带 `composition` 键 —— 下一 turn
的续作上下文可据此知道上次组合做过什么、哪些子步骤失败可补做。无嵌套活动
→ 键缺席（旧 checkpoint 消费者零漂移）。
"""
from __future__ import annotations

import pytest

from app.services.chat.continuation_checkpoint import _journal_facts


def _events(turn_id: str = "turn-1"):
    return [
        {"kind": "turn_started", "turn_id": turn_id, "causal_id": ""},
        {"kind": "tool_started", "turn_id": turn_id, "causal_id": "call_cm"},
        {"kind": "tool_started", "turn_id": turn_id, "causal_id": "call_cm/1"},
        {"kind": "tool_succeeded", "turn_id": turn_id, "causal_id": "call_cm/1"},
        {"kind": "tool_started", "turn_id": turn_id, "causal_id": "call_cm/2"},
        {"kind": "tool_failed", "turn_id": turn_id, "causal_id": "call_cm/2",
         "detail": {"tool": "read_tool"}},
        {"kind": "tool_succeeded", "turn_id": turn_id, "causal_id": "call_cm"},
        {"kind": "turn_ended", "turn_id": turn_id, "causal_id": ""},
    ]


async def _fake_list_events(self, session_id, *, turn_id="", kinds=None,
                            after_id=0, limit=64, latest_first=False):
    # 真实 ledger 契约：无论 latest_first，返回**因果序**（id 升序）。
    rows = _events()
    if turn_id:
        rows = [e for e in rows if e.get("turn_id") == turn_id]
    return list(rows)


@pytest.mark.asyncio
async def test_journal_facts_carry_composition_for_nested_turn(monkeypatch):
    from app.services.turn_journal.ledger import TurnEventLedger

    monkeypatch.setattr(TurnEventLedger, "list_events", _fake_list_events)
    facts = await _journal_facts("sess-comp", turn_id="turn-1")
    comp = facts.get("composition")
    assert comp is not None
    assert comp["parents"] == 1
    assert comp["nested_calls"] == 2
    assert comp["nested_ok"] == 1
    assert comp["nested_failed"] == 1
    assert comp["source"] == "journal"


@pytest.mark.asyncio
async def test_journal_facts_omit_composition_without_nested_activity(monkeypatch):
    from app.services.turn_journal.ledger import TurnEventLedger

    flat = [
        {"kind": "tool_started", "turn_id": "turn-1", "causal_id": "call_top"},
        {"kind": "tool_succeeded", "turn_id": "turn-1", "causal_id": "call_top"},
    ]

    async def _flat_list(self, session_id, *, turn_id="", kinds=None,
                         after_id=0, limit=64, latest_first=False):
        return list(flat)

    monkeypatch.setattr(TurnEventLedger, "list_events", _flat_list)
    facts = await _journal_facts("sess-flat", turn_id="turn-1")
    assert "composition" not in facts
