"""``totalFromProvider`` 三态 fixture（GOAL-20261209-P5 WP5，ADR-0337）。

vendor v1.8.0 真实事件形状（源码对齐）：
- ``packages/ai/src/types.ts`` L501-513：``Usage.cost = {input, output,
  cacheRead, cacheWrite, total: number; totalFromProvider?: boolean}`` —
  **可选布尔**；true = provider 报价（OpenRouter 计费上报），false/缺席 =
  目录价估算（缺席亦语义 false）。
- ``packages/coding-agent/src/core/usage-totals.ts`` L54：多 entry 合流取
  **AND**（任一非 true → combined false）。

宿主解析链两路径都严判 ``isinstance(..., bool)``：message_end 通道
（``usage_ledger.extract_usage_fact``）与 entry_appended 通道
（``pi_event_mapper.build_usage_fact_block``）。本测试钉三态行为：
携带 true → provider 桶（精确成本）；未携带 / 显式 false → estimated；
**畸形**（字符串 "true" / 数字 1 / null）→ 如实 None → estimated，绝不
崩溃、绝不把非布尔真值当「供应商报价」（不写假值纪律）。
``cost_source`` 词表不变（provider / estimated / mixed / unknown）。
"""
from __future__ import annotations

import pytest

from app.services.chat.pi_event_mapper import build_usage_fact_block
from app.services.chat.model_runtime.usage_ledger import extract_usage_fact
from app.services.chat.pi_usage_ledger import UsageLedger

# ── 事件工厂（entry_appended / message_end 两通道的最小真实形状） ────────────


def _entry_event(flag, total=0.003):
    """entry_appended（扩展 pi.appendUsage → vendor UsageEntry）形状。"""
    cost = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
            "total": total}
    if flag is not _UNSET:
        cost["totalFromProvider"] = flag
    return {
        "type": "entry_appended",
        "entry": {"type": "usage", "kind": "probe", "provider": "webgis",
                  "model": "stub-model", "usage": {
                      "input": 10, "output": 5, "cacheRead": 0,
                      "cacheWrite": 0, "totalTokens": 15, "cost": cost}},
    }


def _message_end_event(flag, total=0.004):
    """message_end（vendor assistant 消息 usage）形状。"""
    cost = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
            "total": total}
    if flag is not _UNSET:
        cost["totalFromProvider"] = flag
    return {
        "type": "message_end",
        "message": {"role": "assistant", "provider": "webgis",
                    "model": "stub-model", "stopReason": "stop",
                    "usage": {"input": 8, "output": 2, "cacheRead": 0,
                              "cacheWrite": 0, "totalTokens": 10,
                              "cost": cost}},
    }


class _Unset:
    """哨兵：键完全缺席（区别于显式 null）。"""


_UNSET = _Unset()


# ── 三态 × 两通道 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("flag,expected", [
    (True, True),           # 携带 true → provider 报价
    (_UNSET, None),         # 未携带 → 目录价估算（缺席语义 false，标志未知）
    (False, False),         # 显式 false → vendor 明示目录价（非供应商报价）
    ("true", None),         # 畸形：字符串
    (1, None),              # 畸形：数字（isinstance(1, bool) is False）
    (None, None),           # 畸形：显式 null
])
def test_entry_appended_channel_three_states(flag, expected):
    """entry_appended 通道：畸形标志不崩、不冒充 provider 报价。"""
    fact = build_usage_fact_block(_entry_event(flag))
    assert fact is not None
    assert fact["cost_from_provider"] is expected
    assert fact["cost_total"] == 0.003
    assert fact["status"] == "usage_recorded"


@pytest.mark.parametrize("flag,expected", [
    (True, True),
    (_UNSET, None),
    (False, False),
    ("true", None),
    (1, None),
    (None, None),
])
def test_message_end_channel_three_states(flag, expected):
    """message_end 通道：同款严判（词表与 vendor types.ts 形状对齐）。"""
    fact = extract_usage_fact(_message_end_event(flag))
    assert fact is not None
    assert fact.cost_from_provider is expected
    assert fact.cost_total_micro_usd == 4000  # 0.004 → 4000 micro-USD


# ── 台账合流：三态入桶 + cost_source 词表不变 ────────────────────────────────


def test_ledger_buckets_carried_vs_absent_vs_malformed():
    """携带 → provider 桶；未携带与畸形 → estimated 桶；词表四值不变。"""
    ledger = UsageLedger()
    carried = build_usage_fact_block(_entry_event(True))
    absent = build_usage_fact_block(_entry_event(_UNSET, total=0.005))
    malformed = build_usage_fact_block(_entry_event("true", total=0.006))
    assert ledger.observe(carried) == "usage_recorded"
    assert ledger.observe(absent) == "usage_recorded"
    assert ledger.observe(malformed) == "usage_recorded"
    snap = ledger.snapshot()
    assert snap["cost_entries"] == {"provider": 1, "estimated": 2, "unknown": 0}
    # 金额精确累计：0.003 + 0.005 + 0.006 = 14000 micro-USD。
    assert snap["cost_total_micro_usd"] == 14000


def test_cost_source_vocabulary_unchanged():
    """``_cost_source_from_labels`` 词表封闭：provider/estimated/mixed/unknown。"""
    from app.services.chat.model_runtime.usage_ledger import (
        _cost_source_from_labels,
    )

    assert _cost_source_from_labels({"provider"}) == "provider"
    assert _cost_source_from_labels({"estimated"}) == "estimated"
    assert _cost_source_from_labels({"provider", "estimated"}) == "mixed"
    assert _cost_source_from_labels(set()) == "unknown"


def test_malformed_flag_never_marks_provider_bucket():
    """畸形标志单独入账：必须落 estimated 桶（供应商报价只认布尔 true）。"""
    ledger = UsageLedger()
    fact = build_usage_fact_block(_entry_event("true"))
    assert ledger.observe(fact) == "usage_recorded"
    snap = ledger.snapshot()
    assert snap["cost_entries"]["provider"] == 0
    assert snap["cost_entries"]["estimated"] == 1
