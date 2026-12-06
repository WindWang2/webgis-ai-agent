"""Pi 扩展用量记账台账（ADR-0326，goal P5 WP3）。

通道事实（上游 v1.8.0 ``49e0b0065`` / #12654，Phase 0 只读审计）：
- 扩展经 ``pi.appendUsage(record)`` 记录「会话自身消息不携带的模型用量」
  （vendor cache-warmer 的带外调用 kind=``cache_warm`` 自 v1.7.0 即经
  ``SessionManager.appendUsage`` 入账；webgis 扩展带外调用经
  ``usage_recorder.mjs`` 走同一词表）—— vendor 写 UsageEntry 并发射
  **entry_appended** 事件；
- 该事件被 rpc-mode 全量转发到 RPC stdout（json-event.ts 对非
  message_update 原样透传）→ 是宿主唯一 per-record 通道；
  ``get_session_stats`` 只有聚合值（tokens/cost 总额），承担对账锚点；
- vendor appendUsage **无校验、无幂等**（session-manager.ts 每调用追加一条
  目）—— 形状校验在扩展侧 usage_recorder.mjs，幂等去重在本层（entry id）。

诚实性边界（ADR-0319 事实块口径）：
- 主对话 provider 用量 vendor 已按 assistant message 记账 —— 绝不从
  message_end/turn_end 镜像（双计）；本台账只收 ``type:"usage"`` 条目；
- UsageEntry 不携带耗时字段 —— 不编造，只记 vendor 时间戳（recorded_at）；
- 字段缺席/非法 → ``"unknown"``（扩展侧拒记时宿主看不到事件，不伪造
  usage_recorder_unavailable 事件）；失败不写假值。

状态词表（闭合）：
- ``usage_recorded``：事件字段齐全（5 token 字段 + cost.total 均为合法非负）；
- ``usage_unknown``：字段缺席/非法（缺席字段记 unknown，事实照收）；
- ``usage_recorder_unavailable``：扩展侧能力探测失败/appendUsage 被拒
  （经 usage_recorder.mjs 诊断行进入 stderr 诊断面；ledger 快照中仅在
  runtime 投影据能力快照判定时出现）。

进程内状态（有界）：per-session LRU（≤64 会话）；幂等键环形（≤512）；
重放（evidence ring 重读/断线重连）按 entry id 去重，绝不重复累计。
"""
from __future__ import annotations

import logging
from collections import OrderedDict
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 闭合状态词表。
USAGE_STATUS_RECORDED = "usage_recorded"
USAGE_STATUS_UNKNOWN = "usage_unknown"
USAGE_STATUS_RECORDER_UNAVAILABLE = "usage_recorder_unavailable"
USAGE_STATUS_WORDS = frozenset({
    USAGE_STATUS_RECORDED,
    USAGE_STATUS_UNKNOWN,
    USAGE_STATUS_RECORDER_UNAVAILABLE,
})

# ── 用量覆盖闭合词表（GOAL-20261206-P5 WP4，ADR-0332）───────────────────────
# 宿主侧模型调用是否进入用量账本的三态词（session_usage_summary 的
# ``coverage`` 投影与带外行的 usage_json.coverage 标记共用同一词表）：
#: 有会话归属、已按 usage 事实入账。
COVERAGE_RECORDED = "recorded"
#: 已尽力入账但无会话归属通道（不编造归属：行落 session_id="" +
#: status=usage_unknown；不进任何会话投影，项目级汇总如实单列）。
COVERAGE_UNATTRIBUTED = "unattributed"
#: 未接入账本（遗留引擎主循环 TurnEvidence log only、compaction 等）。
COVERAGE_NOT_INCLUDED = "not_included"
COVERAGE_WORDS = frozenset({
    COVERAGE_RECORDED,
    COVERAGE_UNATTRIBUTED,
    COVERAGE_NOT_INCLUDED,
})

#: 事实块进入 totals 累计的字段（与 mapper build_usage_fact_block 同键）。
USAGE_TOTAL_FIELDS = ("input", "output", "cache_read", "cache_write", "total_tokens")

_SEEN_CAP = 512
_SESSIONS_CAP = 64


def _usd_float_to_micro(value: Any) -> int:
    """vendor UsageEntry 的 cost.total（USD float）→ micro-USD 整数。

    与 model_runtime.usage_ledger._to_micro_usd 同一舍入口径（银行家舍入）
    与防溢出上界；非法/超界 → 0（调用方按「无金额」处理，不写假值）。
    """
    import math

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not math.isfinite(float(value)) or value < 0:
        return 0
    micro = int(round(float(value) * 1_000_000))
    return micro if micro <= 10**20 else 0


class UsageLedger:
    """单会话进程内用量台账（有界、幂等、无第二事实源语义）。"""

    def __init__(self) -> None:
        self._seen: OrderedDict[str, str] = OrderedDict()
        self._last: Optional[dict[str, Any]] = None
        self._totals: dict[str, int] = {f: 0 for f in USAGE_TOTAL_FIELDS}
        self._counted = 0
        # ADR-0329（goal P5 WP2）：成本累计（合流进 session_usage_summary）。
        # vendor UsageEntry 的 cost 无 totalFromProvider 标志（既有事实），
        # 宿主按 message 路径同一 vendor 目录价的口径标 estimated；mapper
        # 已加性提取 cost_from_provider，未来条目携带该标志时如实升级为
        # provider（消费方零改动）。
        self._cost_micro = 0
        self._cost_entries = {"provider": 0, "estimated": 0, "unknown": 0}

    def observe(self, facts: Optional[dict[str, Any]]) -> Optional[str]:
        """吸收一条已解析的 usage 事实块；返回状态词（None=非事实）。"""
        if not isinstance(facts, dict) or facts.get("status") not in (
            USAGE_STATUS_RECORDED,
            USAGE_STATUS_UNKNOWN,
        ):
            return None
        entry_id = str(facts.get("entry_id") or "")
        status = str(facts["status"])
        if entry_id:
            prev = self._seen.get(entry_id)
            if prev is not None:
                # 幂等重放：同 entry id 只累计一次（状态以首次为准）
                return prev
            self._seen[entry_id] = status
            self._seen.move_to_end(entry_id)
            while len(self._seen) > _SEEN_CAP:
                self._seen.popitem(last=False)
        for field in USAGE_TOTAL_FIELDS:
            value = facts.get(field)
            if isinstance(value, int) and not isinstance(value, bool):
                self._totals[field] += value
        cost_total = facts.get("cost_total")
        micro = _usd_float_to_micro(cost_total)
        from_provider = facts.get("cost_from_provider") is True
        if micro > 0 or (from_provider and cost_total == 0):
            # provider 报价的合法 $0 是「确认为零」（M29 对齐）；其余非零按
            # 目录价口径记 estimated（vendor UsageEntry 无 provider 标志）。
            self._cost_micro += micro
            self._cost_entries["provider" if from_provider else "estimated"] += 1
        else:
            # cost 缺席/"unknown"/非法零 → 无成本事实（不补 0 冒充有账）。
            self._cost_entries["unknown"] += 1
        self._counted += 1
        self._last = facts
        return status

    def snapshot(self) -> dict[str, Any]:
        """有界投影：最近一次用量 + 累计（进程内观测，非持久事实源）。"""
        view: dict[str, Any] = {
            "available": self._last is not None,
            "totals": dict(self._totals),
            "usage_events_counted": self._counted,
            # ADR-0329 加性键（合流面；既有键语义不变）。
            "cost_total_micro_usd": self._cost_micro,
            "cost_entries": dict(self._cost_entries),
        }
        if self._last is not None:
            view["last_usage"] = dict(self._last)
        return view


_LEDGERS: "OrderedDict[str, UsageLedger]" = OrderedDict()


def ledger_for_session(session_id: str) -> UsageLedger:
    """per-session LRU 台账（进程内；重启即空，权威在 checkpoint/evidence）。"""
    key = str(session_id or "")
    ledger = _LEDGERS.get(key)
    if ledger is None:
        ledger = UsageLedger()
        _LEDGERS[key] = ledger
    _LEDGERS.move_to_end(key)
    while len(_LEDGERS) > _SESSIONS_CAP:
        _LEDGERS.popitem(last=False)
    return ledger


def observe_usage_event(session_id: str, event: Any) -> Optional[str]:
    """bridge/mapper 挂点：解析 + 入账（never-raise，绝不打断事件流）。"""
    try:
        from app.services.chat.pi_event_mapper import build_usage_fact_block

        facts = build_usage_fact_block(event)
        if facts is None:
            return None
        return ledger_for_session(session_id).observe(facts)
    except Exception:  # noqa: BLE001 — 记账绝不打断流
        logger.debug("[pi-usage-ledger] observe failed session=%s", session_id, exc_info=True)
        return None


def session_usage_projection(session_id: str) -> dict[str, Any]:
    """runtime/汇总投影用的有界快照（never-raise；缺席 → available=false）。

    只读路径：不向 per-session LRU 插入空台账（review P2 —— 汇总/续作面
    对任意会话 id 的高频读会把活跃会话的真实台账挤出 LRU）；从未观测过的
    会话与空台账同形（available=false，零累计）。
    """
    try:
        ledger = _LEDGERS.get(str(session_id or ""))
        return ledger.snapshot() if ledger is not None else {"available": False}
    except Exception:  # noqa: BLE001
        return {"available": False}


_USAGE_API_STATE_CACHE: dict[str, str] = {}


def vendor_usage_api_state() -> str:
    """vendor 运行时对 ``pi.appendUsage`` 的能力态（闭合三值）。

    ``available`` / ``unavailable`` / ``unknown`` —— 按能力快照
    （``EXTENSION_USAGE_API`` min v1.8.0，唯一 feature→min-version 映射点）
    判定；探针每进程至多一次并缓存（vendor pin 在进程内不变 —— 热回收
    重 spawn 同一 entry；dev 改 pin 走进程重启语义）。
    """
    if "state" in _USAGE_API_STATE_CACHE:
        return _USAGE_API_STATE_CACHE["state"]
    state = "unknown"
    try:
        from app.services.chat.pi_compat import (
            PiCapability,
            pi_capability_snapshot,
        )

        capable = pi_capability_snapshot().has(PiCapability.EXTENSION_USAGE_API)
        state = "available" if capable else "unavailable"
    except Exception:  # noqa: BLE001 — 判定失败诚实 unknown，不假设
        logger.debug("[pi-usage-ledger] capability probe failed", exc_info=True)
    _USAGE_API_STATE_CACHE["state"] = state
    return state
