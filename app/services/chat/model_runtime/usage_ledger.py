"""G37：原生 usage 采集与持久宿主账本（WP08/WP09）。

数据源纪律（与 vendor pin b4afdddf 实读对齐）：
- 只消费 ``message_end``（终态 usage / responseModel / stopReason 都在事
  件本身）；``message_update`` 上的累计 usage 只作实时面参考，不入账
  （增量口径会漏缓存/最终值）。
- ``role=toolResult`` 的 ``usage`` 是原生已合计的 nested 模型工作 —— 记
  ``kind=tool_result`` 一次，绝不与父 assistant 调用再相加（M21）。
- ``reasoning ⊂ output``、``cacheWrite1h ⊂ cacheWrite``（vendor 语义，
  原样保留分项，不重复计入合计）。
- 费用：``cost.totalFromProvider=true`` → provider-reported；否则若宿主
  价格表有该模型条目 → estimated（带版本）；否则 unknown（零不当免费，
  M28/M29）。金额一律 micro-USD 整数（1e-6 USD），避免浮点累计。
- ``(turn_id, call_seq)`` 唯一 → 重放/重复回调不重复计费；内容完全相同
  的两次真实调用是两个 call_seq（M24）。

持久化在事件循环外（独立短事务 + ``asyncio.create_task``）：SSE 流绝不
被账本写阻塞；持久失败 → 汇总行缺失/``complete=False`` → 面上如实
incomplete（M32），绝不伪造零值。
"""
from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, TypedDict, Unpack, cast

from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import NotRequired

logger = logging.getLogger(__name__)

#: 宿主价格表版本（catalog estimate 的来源标识；provider-reported 不经此表）。
PRICE_TABLE_VERSION = "llm_price.v1"

#: micro-USD 整数转换的防溢出上界（~9e13 USD；超出视为异常数据拒记金额）。
_MAX_COST_MICRO_USD = 10**20

#: price 表：model_id → (input_usd_per_1m, output_usd_per_1m)。空 = 全部
#: unknown。当前仅测试/部署注入（env ``SESSION_MODEL_PRICE_TABLE_JSON``），
#: 缺席时不从 cost_class 推测金额（任务书红线）。
_PRICE_TABLE: Dict[str, tuple[float, float]] = {}


def _load_price_table() -> Dict[str, tuple[float, float]]:
    import json
    import os

    raw = os.getenv("SESSION_MODEL_PRICE_TABLE_JSON", "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        table: Dict[str, tuple[float, float]] = {}
        for mid, entry in (data or {}).items():
            in_usd = float(entry.get("input_usd_per_1m", 0) or 0)
            out_usd = float(entry.get("output_usd_per_1m", 0) or 0)
            if in_usd >= 0 and out_usd >= 0:
                table[str(mid)] = (in_usd, out_usd)
        return table
    except Exception:  # noqa: BLE001 — 价格表损坏 = 无价（unknown），不阻断
        logger.warning("[usage-ledger] SESSION_MODEL_PRICE_TABLE_JSON parse failed; prices unknown", exc_info=True)
        return {}


def _price_table() -> Dict[str, tuple[float, float]]:
    global _PRICE_TABLE
    if not _PRICE_TABLE:
        _PRICE_TABLE = _load_price_table()
    return _PRICE_TABLE


def reset_price_table_cache() -> None:
    """测试钩子：清空价格表缓存（改 env 后重读）。"""
    global _PRICE_TABLE
    _PRICE_TABLE = {}


def _to_micro_usd(usd: float) -> Optional[int]:
    if not isinstance(usd, (int, float)) or not math.isfinite(usd) or usd < 0:
        return None
    micro = int(round(float(usd) * 1_000_000))
    if micro > _MAX_COST_MICRO_USD:
        return None
    return micro


def _bounded_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return None
        return max(0, int(value))
    return None


@dataclass(frozen=True)
class MessageUsageFact:
    """一条 message_end 提炼出的记账事实（纯函数产物，无 I/O）。"""

    kind: str                       # assistant | tool_result | other
    provider: Optional[str]
    model: Optional[str]
    response_model: Optional[str]
    usage: Dict[str, Optional[int]]
    cost_total_micro_usd: Optional[int]
    cost_from_provider: Optional[bool]
    stop_reason: Optional[str]
    message_ts: Optional[int] = None  # vendor message.timestamp（同 turn 内重复投递去重键）


def extract_usage_fact(event: dict) -> Optional[MessageUsageFact]:
    """从 ``message_end`` 事件提炼记账事实（纯函数）。

    非携带 usage 的消息（user/system）→ None。字段缺席保持 None（诚实未
    知），绝不以 0 冒充「确认为零」。
    """
    if not isinstance(event, dict) or event.get("type") != "message_end":
        return None
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    role = message.get("role")
    usage = message.get("usage")
    if not isinstance(usage, dict):
        # toolResult 的 usage 可缺席 = 该工具无 nested 模型工作 → 不入账
        # （无中生有的零值行只会污染 coverage 语义）。
        if role == "assistant":
            usage = {}
        else:
            return None

    kind = {"assistant": "assistant", "toolResult": "tool_result"}.get(str(role), "other")
    cost = usage.get("cost") if isinstance(usage.get("cost"), dict) else {}
    cost_total = cost.get("total")
    from_provider = cost.get("totalFromProvider") if isinstance(cost.get("totalFromProvider"), bool) else None

    micro: Optional[int] = None
    if isinstance(cost_total, (int, float)):
        micro = _to_micro_usd(float(cost_total))
        if micro == 0 and from_provider is not True:
            # M29：无价目时 runtime 的默认零不构成「确认为零」—— 归 unknown
            # （缺价），绝不显示成 estimated $0 / 免费。
            micro = None

    return MessageUsageFact(
        kind=kind,
        provider=message.get("provider") if isinstance(message.get("provider"), str) else None,
        model=message.get("model") if isinstance(message.get("model"), str) else None,
        response_model=(
            message.get("responseModel")
            if isinstance(message.get("responseModel"), str) else None
        ),
        usage={
            "input": _bounded_int(usage.get("input")),
            "output": _bounded_int(usage.get("output")),
            "cacheRead": _bounded_int(usage.get("cacheRead")),
            "cacheWrite": _bounded_int(usage.get("cacheWrite")),
            "cacheWrite1h": _bounded_int(usage.get("cacheWrite1h")),
            "reasoning": _bounded_int(usage.get("reasoning")),
            "totalTokens": _bounded_int(usage.get("totalTokens")),
        },
        cost_total_micro_usd=micro,
        cost_from_provider=from_provider,
        stop_reason=(
            message.get("stopReason")
            if isinstance(message.get("stopReason"), str) else None
        ),
        message_ts=(
            int(message["timestamp"])
            if isinstance(message.get("timestamp"), (int, float))
            else None
        ),
    )


def estimate_cost_micro_usd(fact: MessageUsageFact) -> Optional[int]:
    """宿主价格表估算（仅当 provider 未上报金额时）。

    价格表条目按 ``input_usd_per_1m/output_usd_per_1m``；cache 维按 input
    价近似（无独立价时不猜）。无条目 → None（unknown）。
    """
    if fact.cost_total_micro_usd is not None and fact.cost_from_provider:
        return None  # provider-reported 已有，无需估算
    table = _price_table()
    model_id = fact.model or ""
    if model_id not in table:
        return None
    in_usd, out_usd = table[model_id]
    usage = fact.usage
    in_tok = usage.get("input") or 0
    out_tok = usage.get("output") or 0
    cache_read = usage.get("cacheRead") or 0
    if in_tok + out_tok + cache_read == 0:
        return None
    usd = (in_tok + cache_read) * in_usd / 1_000_000 + out_tok * out_usd / 1_000_000
    return _to_micro_usd(usd)


class TurnUsageCollector:
    """单 turn 的内存采集器（事件循环内 O(1) 更新，落盘交给后台任务）。

    ``call_seq`` 只在**真实 message_end 到达**时递增 —— 重放/重复投递由
    ``(turn_id, call_seq)`` 唯一约束在 DB 侧兜底（插入冲突 = 已记，跳过）。
    """

    def __init__(self, session_id: str, turn_id: str, run_id: str = "") -> None:
        self.session_id = session_id
        self.turn_id = turn_id
        self.run_id = run_id
        self.facts: List[MessageUsageFact] = []
        self.write_failures = 0
        self.expected_records = 0
        # R1-P3-4：governor output 回流一次性标志 —— persist 幂等（upsert）
        # 但 governor 累加不幂等；重复 finalize 同一 collector 不得双计。
        self.governor_feedback_done = False
        # review-P3：同 turn 内同一 message 的重复投递去重（vendor 每条消息
        # 带唯一 timestamp；缺席时不去重 —— DB 唯一约束兜底跨 persist 场景）。
        self._seen_message_ts: set = set()

    def observe(self, event: dict) -> Optional[MessageUsageFact]:
        fact = extract_usage_fact(event)
        if fact is None:
            return None
        if fact.message_ts is not None:
            key = (fact.kind, fact.message_ts)
            if key in self._seen_message_ts:
                return None  # 重复投递：同一消息只记一次
            self._seen_message_ts.add(key)
        self.facts.append(fact)
        self.expected_records += 1
        return fact

    @property
    def totals(self) -> Dict[str, int]:
        """账本聚合口径：input+output+cacheRead+cacheWrite（vendor total
        语义；reasoning ⊂ output、cacheWrite1h ⊂ cacheWrite 不另加）。"""
        t = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}
        for fact in self.facts:
            u = fact.usage
            t["input"] += u.get("input") or 0
            t["output"] += u.get("output") or 0
            t["cacheRead"] += u.get("cacheRead") or 0
            t["cacheWrite"] += u.get("cacheWrite") or 0
        t["total"] = t["input"] + t["output"] + t["cacheRead"] + t["cacheWrite"]
        return t

    @property
    def cost_view(self) -> tuple[Optional[int], str]:
        """(micro_usd 合计或 None, 来源)。来源规则：
        - 全部 provider-reported → provider；
        - 无 provider 值且全部可估算 → estimated；
        - 混合 → mixed（金额只合计已知部分，面上分开披露）；
        - 全未知 → (None, unknown)。"""
        provider_sum: List[int] = []
        estimated_sum: List[int] = []
        unknown = False
        for fact in self.facts:
            if fact.cost_total_micro_usd is not None and fact.cost_from_provider:
                # 供应商上报（totalFromProvider=true）
                provider_sum.append(fact.cost_total_micro_usd)
            elif fact.cost_total_micro_usd is not None:
                # runtime 目录价估算（Pi models.json 价目；非 provider 账单）
                estimated_sum.append(fact.cost_total_micro_usd)
            else:
                est = estimate_cost_micro_usd(fact)
                if est is not None:
                    estimated_sum.append(est)
                else:
                    unknown = True
        if not self.facts:
            return (None, "unknown")
        if unknown:
            if provider_sum or estimated_sum:
                return (sum(provider_sum) + sum(estimated_sum), "mixed")
            return (None, "unknown")
        if provider_sum and estimated_sum:
            return (sum(provider_sum) + sum(estimated_sum), "mixed")
        if provider_sum:
            return (sum(provider_sum), "provider")
        return (sum(estimated_sum), "estimated")


async def persist_turn_records(
    collector: TurnUsageCollector,
    *,
    runtime_epoch: str = "",
    catalog_generation: str = "",
    config_generation: str = "",
    preference_revision: Optional[int] = None,
    mode: str = "inherit",
    requested_model: str = "",
    thinking_requested: Optional[str] = None,
    effective_provider: Optional[str] = None,
    effective_model: Optional[str] = None,
    thinking_effective: Optional[str] = None,
    status: str = "pending",
    failure_reason: Optional[str] = None,
    finalize: bool = False,
    provider_retry_attempts: int = 0,
    route_reason_codes: str = "",
    last_provider_failure_kind: str = "",
) -> bool:
    """把 turn 回执 + usage 明细写入宿主账本（独立短事务）。

    幂等：turn 行 upsert（按 turn_id）；明细行按 ``(turn_id, call_seq)``
    插入，冲突跳过。``finalize=True`` 时结算（complete=records 全部落盘）。
    返回是否全部落盘成功（失败时调用方保持/标记 incomplete）。

    WP3（GOAL-20261127-01）：``provider_retry_attempts`` /
    ``route_reason_codes``（| 分隔有界串）/ ``last_provider_failure_kind``
    构成 attempt 链关联（不建新表）；finalize 时把**真实** output tokens
    回流 governor session 账本（B4 缺口闭合 —— governor 此前只收组装估算）。
    """
    from datetime import datetime, timezone

    from sqlalchemy import select

    from app.core.database import async_db_session
    from app.models.db_model import ChatTurnRuntime, ChatUsageRecord

    totals = collector.totals
    cost_micro, cost_source = collector.cost_view
    now = datetime.now(timezone.utc)
    try:
        # 本次持久化成功则清零历史失败计数（失败由下方 except 重新标记）。
        collector.write_failures = 0
        async with async_db_session() as db:
            row = (
                await db.execute(
                    select(ChatTurnRuntime).where(ChatTurnRuntime.turn_id == collector.turn_id)
                )
            ).scalar_one_or_none()
            if row is None:
                row = ChatTurnRuntime(
                    session_id=collector.session_id,
                    turn_id=collector.turn_id,
                    run_id=collector.run_id or None,
                    runtime_epoch=runtime_epoch,
                    catalog_generation=catalog_generation,
                    config_generation=config_generation,
                    preference_revision=preference_revision,
                    mode=mode,
                    requested_model=requested_model,
                    thinking_requested=thinking_requested,
                    applied_at=now,
                )
                db.add(row)
            row.status = status
            row.failure_reason = failure_reason
            row.effective_provider = effective_provider
            row.effective_model = effective_model
            row.thinking_effective = thinking_effective
            # WP3：attempt 链有界列（超界截断 —— 理由码串 ≤255、失败词表 ≤32）。
            row.provider_retry_attempts = max(0, int(provider_retry_attempts or 0))
            row.route_reason_codes = str(route_reason_codes or "")[:255]
            row.last_provider_failure_kind = str(last_provider_failure_kind or "")[:32]
            row.tokens_input = totals["input"]
            row.tokens_output = totals["output"]
            row.tokens_cache_read = totals["cacheRead"]
            row.tokens_cache_write = totals["cacheWrite"]
            row.tokens_total = totals["total"]
            row.cost_total = cost_micro
            row.cost_source = cost_source
            row.records_expected = collector.expected_records
            row.records_written = len(collector.facts) - collector.write_failures
            if finalize:
                row.settled_at = now
                row.complete = collector.write_failures == 0
            await db.flush()

            for seq, fact in enumerate(collector.facts):
                exists = (
                    await db.execute(
                        select(ChatUsageRecord.id).where(
                            ChatUsageRecord.turn_id == collector.turn_id,
                            ChatUsageRecord.call_seq == seq,
                        )
                    )
                ).scalar_one_or_none()
                if exists is not None:
                    continue
                record_micro = fact.cost_total_micro_usd
                record_from_provider = fact.cost_from_provider
                usage_payload = dict(fact.usage)
                if record_micro is not None and record_from_provider is True:
                    usage_payload["cost_source"] = "provider"
                else:
                    est = estimate_cost_micro_usd(fact)
                    if record_micro is None and est is not None:
                        record_micro, record_from_provider = est, False
                    if record_micro is not None:
                        # review-P3：estimated 随行盖价格来源版本戳（可审计
                        # —— 价格表换版后旧行可对账）。
                        usage_payload["cost_source"] = "estimated"
                        usage_payload["price_table"] = (
                            "pi-model-catalog"
                            if fact.cost_total_micro_usd is not None
                            else PRICE_TABLE_VERSION
                        )
                # response_model 只在 assistant 消息上回填 turn 汇总（物理
                # 响应身份；toolResult 无此概念）。
                db.add(ChatUsageRecord(
                    session_id=collector.session_id,
                    turn_id=collector.turn_id,
                    call_seq=seq,
                    kind=fact.kind,
                    provider=fact.provider,
                    model=fact.model,
                    response_model=fact.response_model,
                    usage_json=usage_payload,
                    cost_total=record_micro,
                    cost_from_provider=record_from_provider,
                    stop_reason=fact.stop_reason,
                ))
                if fact.kind == "assistant" and fact.response_model:
                    row.response_model = fact.response_model
            await db.commit()
        # WP3（B4）：结算成功 → 真实 output tokens 回流 governor session 账本
        #（此前 governor 只收组装估算；真实数是预算/背压的事实源）。fail-open：
        # governor 缺席/异常绝不影响账本主事务（已提交）。
        if finalize and not collector.governor_feedback_done:
            try:
                from app.services.governor.governor import get_governor

                get_governor().ledger.record_output_tokens(
                    collector.session_id, collector.turn_id, totals["output"],
                )
                collector.governor_feedback_done = True
            except Exception:  # noqa: BLE001 — 回流是增值面
                logger.debug(
                    "[usage-ledger] governor output-token feedback failed "
                    "session=%s turn=%s",
                    collector.session_id, collector.turn_id, exc_info=True,
                )
        return True
    except Exception:  # noqa: BLE001 — 账本持久失败绝不打断 turn 流
        collector.write_failures = len(collector.facts)
        logger.error(
            "[usage-ledger] persist failed session=%s turn=%s (marked incomplete)",
            collector.session_id, collector.turn_id, exc_info=True,
        )
        return False


#: fire-and-forget persist 任务的强引用表 —— 只 create_task 不持引用会被
#: GC 回收（coroutine 永不完成，usage 面静默少 turn）。done 回调移除。
_persist_tasks: set[asyncio.Task] = set()


class PersistTurnKwargs(TypedDict, total=False):
    """``persist_turn_records`` 可选关键字的确切键面。"""

    runtime_epoch: str
    catalog_generation: str
    config_generation: str
    preference_revision: Optional[int]
    mode: str
    requested_model: str
    thinking_requested: Optional[str]
    effective_provider: Optional[str]
    effective_model: Optional[str]
    thinking_effective: Optional[str]
    status: str
    failure_reason: Optional[str]
    finalize: bool
    provider_retry_attempts: int
    route_reason_codes: str
    last_provider_failure_kind: str


def spawn_persist_task(
    collector: TurnUsageCollector,
    **kwargs: Unpack[PersistTurnKwargs],
) -> asyncio.Task:
    """fire-and-forget 落盘（SSE 循环内调用，绝不 await）。"""
    task = asyncio.create_task(persist_turn_records(collector, **kwargs))
    _persist_tasks.add(task)
    task.add_done_callback(_persist_tasks.discard)
    return task


# ── 宿主侧带外调用入账（ADR-0329，goal P5 WP1）─────────────────────────────
#
# 宿主侧绕过 vendor/Pi 主循环直连 provider 的模型调用（决策辅助 classify、
# 规划器、标题生成等）此前 usage 直接丢弃或只进 evidence 日志。本节把它们
# 记入既有 chat_usage_records 表：
# - 不写 chat_turn_runtime：该表 status 有 DB 级闭词表约束
#   （``ck_ctr_status``，无带外语义），且合成行会污染 budget admission 的
#   cumulative/last_input 与 ``_latest_receipt`` 回执面 —— 预算 admission
#   语义（g37 红线）必须保持只看真实 turn。
# - 幂等键 = 合成 ``turn_id="oob:<caller>:<hash(event_id)>"`` +
#   ``call_seq=0`` 的既有唯一约束：同事件重放插入冲突即跳过。
# - 状态词对齐 Pi 台账闭合词表（pi_usage_ledger.usage_recorded /
#   usage_unknown；字面复用，避免 model_runtime → chat 的模块级依赖）。

#: 合成 turn_id 保留命名空间（真实 vendor turn id 绝不以此开头）。
OUT_OF_BAND_TURN_ID_PREFIX = "oob:"

#: usage_json 来源标记（与 caller 一起标识带出账的调用方）。
OUT_OF_BAND_SOURCE = "host_out_of_band"

#: 带外状态词（与 pi_usage_ledger 闭合词表同字面）。
USAGE_STATUS_RECORDED = "usage_recorded"
USAGE_STATUS_UNKNOWN = "usage_unknown"

#: 无主行覆盖标记（与 pi_usage_ledger.COVERAGE_UNATTRIBUTED 同字面；
#: 字面复用避免 model_runtime → chat 的模块级依赖，与状态词同纪律）。
COVERAGE_UNATTRIBUTED = "unattributed"

#: usage_json 里有界词的长度上界（caller/event_id；与列宽无关，防滥用）。
_OUT_OF_BAND_WORD_CAP = 64

#: 汇总侧 token 分项聚合的有界窗口（超出部分如实标注 truncated）。
OUT_OF_BAND_TOKENS_WINDOW = 200


class OutOfBandPersistKwargs(TypedDict):
    """``persist_out_of_band_record`` 的关键字合约。

    前四项是入账所需最小事实；其余键与持久化函数的可选参数一一对应。
    """

    session_id: str
    caller: str
    event_id: str
    fact: MessageUsageFact
    status: NotRequired[str]
    duration_ms: NotRequired[Optional[int]]
    requested_model: NotRequired[str]
    unattributed: NotRequired[bool]


class CostEntries(TypedDict):
    """成本来源计数（三闭合桶，完整投影）。"""

    provider: int
    estimated: int
    unknown: int


class TokenUsageParts(TypedDict):
    """四分项 token 累加器（total 由 ``_totals_view`` 派生）。"""

    input: int
    output: int
    cacheRead: int
    cacheWrite: int


class TokenUsageTotals(TokenUsageParts):
    """四分项 + total 的对外投影。"""

    total: int


class OutOfBandUsageTotals(TypedDict):
    """带外行有界聚合投影（``out_of_band_usage_totals`` 返回形状）。"""

    available: bool
    calls: int
    cost_total_micro_usd: Optional[int]
    cost_entries: CostEntries
    tokens: TokenUsageTotals
    tokens_truncated: bool


class PiSideProjection(TypedDict):
    """Pi 进程内台账投影的既有事实形状（缺席时仅 available=false）。"""

    available: bool
    totals: NotRequired[dict[str, int]]
    usage_events_counted: NotRequired[int]
    cost_total_micro_usd: NotRequired[int]
    cost_entries: NotRequired[dict[str, int]]


class SessionUsageBudget(TypedDict):
    """预算块：cap/token_cap 恒在；used/remaining 仅在有界 cap 时出现。"""

    cap: Optional[int]
    token_cap: Optional[int]
    used: NotRequired[int]
    remaining: NotRequired[int]


class UsageRecordCounts(TypedDict):
    expected: int
    written: int


class SessionUsageRecentTurn(TypedDict):
    """最近 turn 明细投影（与 SessionUsageResponse 的加性契约对齐）。"""

    turn_id: str
    status: str
    mode: str
    requested_model: str
    effective_model: Optional[str]
    thinking_requested: Optional[str]
    thinking_effective: Optional[str]
    response_model: Optional[str]
    provider_retry_attempts: int
    route_reason_codes: List[str]
    last_provider_failure_kind: Optional[str]
    tokens: TokenUsageTotals
    cost_total_micro_usd: Optional[int]
    cost_source: str
    complete: bool
    records: UsageRecordCounts
    created_at: Optional[str]


class SessionPiSideSummary(TypedDict):
    available: bool
    usage_events_counted: int
    totals: dict[str, int]
    cost_total_micro_usd: int
    cost_entries: dict[str, int]


class UsageCoverage(TypedDict):
    recorded: List[str]
    unattributed: List[str]
    not_included: List[str]


class SessionUsageSummary(TypedDict):
    """``session_usage_summary`` 返回的完整顶层形状。"""

    session_id: str
    totals: TokenUsageTotals
    turns_recorded: int
    turns_incomplete: int
    cost_total_micro_usd: Optional[int]
    cost_source: str
    budget: SessionUsageBudget
    out_of_band: OutOfBandUsageTotals
    pi_side: SessionPiSideSummary
    recent_turns: List[SessionUsageRecentTurn]
    coverage: UsageCoverage
    # ADR-0339 WP3：prompt cache 命中率加性视图（分母 0 = unknown，不写假值）
    cache_hit_rate: CacheHitRateView


class UsageGroupAccumulator(TypedDict):
    """项目级 groups 的内部累加槽。"""

    calls: int
    cost: Optional[int]
    totals: TokenUsageParts
    labels: set[str]


class ProjectUsageGroup(TypedDict):
    key: str
    calls: int
    totals: TokenUsageTotals
    cost_total_micro_usd: Optional[int]
    cost_source: str
    cache_hit_rate: CacheHitRateView


class ProjectUsageSummary(TypedDict):
    """``project_usage_summary`` 返回的完整顶层形状。"""

    project_id: str
    window_days: int
    group_by: str
    sessions_counted: int
    calls: int
    totals: TokenUsageTotals
    cost_total_micro_usd: Optional[int]
    cost_source: str
    groups: List[ProjectUsageGroup]
    unattributed_calls: int
    tokens_truncated: bool
    notes: dict[str, object]
    cache_hit_rate: CacheHitRateView


def out_of_band_turn_id(
    caller: str, event_id: str, session_id: str = "",
) -> str:
    """幂等键 → 合成明细行 turn_id（确定性；≤64 字符含前缀）。

    ``event_id`` 取 provider 响应 id（跨重放稳定）；缺席时由调用方生成
    uuid —— 此时幂等只在同对象重试间成立（诚实边界，ADR-0329）。
    ``session_id`` 参与哈希：``(turn_id, call_seq)`` 唯一约束是**全局**的，
    不含 session 会让行为异常 provider 的跨会话同 id 响应被误判成重放
    （第二会话的账静默丢失）—— 幂等域 = (session, caller, event_id)。
    caller 有界裁到 27：``4 + 27 + 1 + 32 = 64`` 恰为 turn 列宽上界
    （review P3-a —— 未来长 caller 词不得 DataError 炸持久化）。
    """
    import hashlib

    caller_key = _out_of_band_word(caller)[:27]
    digest = hashlib.sha256(
        f"{str(session_id or '')}\x1f{caller_key}\x1f"
        f"{str(event_id or '')}".encode("utf-8")
    ).hexdigest()
    return f"{OUT_OF_BAND_TURN_ID_PREFIX}{caller_key}:{digest[:32]}"


def _out_of_band_word(value: Any) -> str:
    """有界单行词（去控制字符 —— 与 mapper._bounded_usage_word 同口径）。"""
    if not isinstance(value, str):
        return ""
    clean = "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    return clean.strip()[:_OUT_OF_BAND_WORD_CAP]


def build_out_of_band_fact(
    usage: Any,
    *,
    model: str = "",
    provider: str = "",
    response_model: str = "",
    stop_reason: str = "",
) -> tuple[Optional[MessageUsageFact], str]:
    """OpenAI 兼容响应 ``usage`` → (记账事实, 闭合状态词)。

    - usage 对象整体缺席/非映射 → ``(None, usage_unknown)``：无 usage 可记
      （调用方跳过持久化，绝不伪造 0 行）；
    - ``prompt_tokens``/``completion_tokens`` 齐全 → ``usage_recorded``；
      任一缺席 → ``usage_unknown``（缺席字段不入 usage 分项，不补 0）；
    - F334：``prompt_tokens_details.cached_tokens`` 已含在 ``prompt_tokens``
      内 → 归一为 ``cacheRead``，``input`` 只记未命中部分（账本四分项口径，
      与 Pi 台账 ``input`` 不含 cache_read 的语义一致）；
    - cost：``usage.cost.total``（USD float，``totalFromProvider`` 真时算
      provider 报价）→ micro-USD；无 cost → None（落盘时按价格表估算或
      unknown，与 message_end 路径同一套逻辑）。
    """
    if not isinstance(usage, dict) or not usage:
        return None, USAGE_STATUS_UNKNOWN
    details_in = usage.get("prompt_tokens_details")
    details_out = usage.get("completion_tokens_details")
    input_tok = _bounded_int(usage.get("prompt_tokens"))
    output_tok = _bounded_int(usage.get("completion_tokens"))
    cached_tok = (
        _bounded_int(details_in.get("cached_tokens"))
        if isinstance(details_in, dict) else None
    )
    # F334：OpenAI 兼容 ``prompt_tokens`` **已含** ``cached_tokens``，而账本
    # 口径是 input（未命中）与 cacheRead 分列、四分项直接求和（totals /
    # 预算 admission / 估价 ``(input + cacheRead) × input 价``）—— 不做减法
    # 会把缓存部分计两遍（1000 prompt / 800 cached 记成 1800 而非 1000），
    # 虚增费用并提前触发会话 token 预算拒绝。缓存维缺席时保持原样。
    if cached_tok is not None and input_tok is not None:
        cached_tok = min(max(cached_tok, 0), input_tok)  # 异常 provider 钳到 prompt
        input_tok = input_tok - cached_tok
    usage_dict: Dict[str, Optional[int]] = {
        "input": input_tok,
        "output": output_tok,
        "cacheRead": cached_tok,
        "cacheWrite": None,   # OpenAI 兼容响应无 cache-write 通道；缺席诚实
        "cacheWrite1h": None,
        "reasoning": (
            _bounded_int(details_out.get("reasoning_tokens"))
            if isinstance(details_out, dict) else None
        ),
        "totalTokens": _bounded_int(usage.get("total_tokens")),
    }
    status = (
        USAGE_STATUS_RECORDED
        if input_tok is not None and output_tok is not None
        else USAGE_STATUS_UNKNOWN
    )

    cost = usage.get("cost") if isinstance(usage.get("cost"), dict) else {}
    cost_total = cost.get("total")
    from_provider = (
        cost.get("totalFromProvider")
        if isinstance(cost.get("totalFromProvider"), bool) else None
    )
    micro: Optional[int] = None
    if isinstance(cost_total, (int, float)):
        micro = _to_micro_usd(float(cost_total))
        if micro == 0 and from_provider is not True:
            micro = None   # M29：零不构成「确认为零」，归缺价 unknown

    return MessageUsageFact(
        kind="assistant",
        provider=provider or None,
        model=model or None,
        response_model=response_model or None,
        usage=usage_dict,
        cost_total_micro_usd=micro,
        cost_from_provider=from_provider if micro is not None else None,
        stop_reason=stop_reason or None,
    ), status


async def persist_out_of_band_record(
    *,
    session_id: str,
    caller: str,
    event_id: str,
    fact: MessageUsageFact,
    status: str = USAGE_STATUS_RECORDED,
    duration_ms: Optional[int] = None,
    requested_model: str = "",
    unattributed: bool = False,
) -> bool:
    """宿主带外模型调用 → chat_usage_records 单行入账（独立短事务）。

    幂等：合成 turn_id 按 (caller, event_id) 确定性推导，与 call_seq=0 的
    唯一约束共同保证同事件重放只记一次。成本：provider 报价优先，否则
    价格表估算（盖版本戳），缺价 → cost_total=None（不写假值）。
    返回是否落盘成功（幂等命中也算成功）。

    ``unattributed``（ADR-0332 WP4）：True 时允许 ``session_id=""`` 落行
    （调用方无会话归属通道且显式声明愿意无主入账）—— 行带
    ``usage_json.coverage="unattributed"`` + ``status=usage_unknown``，
    绝不编造归属：不进任何会话投影（session_id 不匹配），项目级汇总按
    unattributed 桶单列。默认 False 保持既有「无归属诚实跳过」语义。
    """
    from sqlalchemy import select

    from app.core.database import async_db_session
    from app.models.db_model import ChatUsageRecord

    if (not session_id and not unattributed) or fact is None:
        # 无会话归属且未声明无主入账 / 无事实：诚实跳过（不写无主行）。
        return False
    if not session_id:
        session_id = ""
        status = USAGE_STATUS_UNKNOWN
    bounded_caller = _out_of_band_word(caller) or "unknown"
    turn_id = out_of_band_turn_id(bounded_caller, event_id, session_id)
    cost_micro = fact.cost_total_micro_usd
    cost_from_provider = fact.cost_from_provider
    usage_payload = {k: v for k, v in fact.usage.items() if v is not None}
    usage_payload.update({
        "source": OUT_OF_BAND_SOURCE,
        "caller": bounded_caller,
        "event_id": _out_of_band_word(event_id),
        "status": status if status in (USAGE_STATUS_RECORDED, USAGE_STATUS_UNKNOWN)
        else USAGE_STATUS_UNKNOWN,
    })
    if not session_id:
        # ADR-0332 WP4：无主行的覆盖标记（闭合词表 pi_usage_ledger）。
        usage_payload["coverage"] = COVERAGE_UNATTRIBUTED
    if isinstance(duration_ms, int) and not isinstance(duration_ms, bool) \
            and duration_ms >= 0:
        usage_payload["duration_ms"] = min(int(duration_ms), 10**9)
    if requested_model:
        usage_payload["requested_model"] = _out_of_band_word(requested_model)
    if cost_micro is not None and cost_from_provider is True:
        usage_payload["cost_source"] = "provider"
    else:
        est = estimate_cost_micro_usd(fact)
        if cost_micro is None and est is not None:
            cost_micro, cost_from_provider = est, False
        if cost_micro is not None:
            usage_payload["cost_source"] = "estimated"
            usage_payload["price_table"] = (
                "pi-model-catalog"
                if fact.cost_total_micro_usd is not None
                else PRICE_TABLE_VERSION
            )
    try:
        async with async_db_session() as db:
            exists = (
                await db.execute(
                    select(ChatUsageRecord.id).where(
                        ChatUsageRecord.turn_id == turn_id,
                        ChatUsageRecord.call_seq == 0,
                    )
                )
            ).scalar_one_or_none()
            if exists is not None:
                return True   # 幂等重放：同事件只记一次
            db.add(ChatUsageRecord(
                session_id=session_id,
                turn_id=turn_id,
                call_seq=0,
                kind="assistant",
                provider=fact.provider,
                model=fact.model,
                response_model=fact.response_model,
                usage_json=usage_payload,
                cost_total=cost_micro,
                cost_from_provider=cost_from_provider,
                stop_reason=fact.stop_reason,
            ))
            await db.commit()
        return True
    except Exception as exc:  # noqa: BLE001 — 带外入账绝不打断调用方主流程
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            # 并发同事件双 persist：唯一约束兜底 = 已记（exists-check 与
            # insert 之间的 TOCTOU 窗口），返回 True（幂等命中非失败）。
            logger.debug(
                "[usage-ledger] out-of-band idempotent hit session=%s "
                "caller=%s", session_id, bounded_caller,
            )
            return True
        logger.error(
            "[usage-ledger] out-of-band persist failed session=%s caller=%s",
            session_id, bounded_caller, exc_info=True,
        )
        return False


def spawn_out_of_band_persist(
    **kwargs: Unpack[OutOfBandPersistKwargs],
) -> Optional[asyncio.Task]:
    """fire-and-forget 带外入账（调用点内使用，绝不 await/绝不抛）。"""
    try:
        task = asyncio.create_task(persist_out_of_band_record(**kwargs))
        _persist_tasks.add(task)
        task.add_done_callback(_persist_tasks.discard)
        return task
    except Exception:  # noqa: BLE001 — 无运行事件循环时诚实放弃
        logger.debug("[usage-ledger] out-of-band spawn failed", exc_info=True)
        return None


def _pi_side_projection(session_id: str) -> PiSideProjection:
    """Pi 扩展台账有界投影（never-raise；缺席 → available=false）。"""
    try:
        from app.services.chat.pi_usage_ledger import session_usage_projection

        proj = session_usage_projection(session_id)
        if isinstance(proj, dict):
            # pi_usage_ledger.snapshot 的键面在本文件顶部显式建模；cast 只
            # 命名该跨模块契约，不改变/重排任何运行时数据。
            return cast(PiSideProjection, proj)
        return {"available": False}
    except Exception:  # noqa: BLE001 — 合流绝不因 Pi 台账缺席而失败
        logger.debug("[usage-ledger] pi usage projection unavailable", exc_info=True)
        return {"available": False}


def _cost_source_from_labels(labels: set) -> str:
    """贡献来源标签集 → 闭合四态（与 TurnUsageCollector.cost_view 同口径）。

    全 provider → provider；全 estimated → estimated；掺未知/多源 → mixed；
    空或全未知 → unknown（金额 None 由调用方按已知合计缺省处理）。
    """
    known = labels - {"unknown"}
    if not labels or not known:
        return "unknown"
    if "unknown" in labels or len(known) > 1:
        return "mixed"
    return next(iter(known))


def _oob_cost_labels(entries: Any) -> set:
    """计数块（provider/estimated/unknown）→ 非零来源标签集。"""
    if not isinstance(entries, dict):
        return set()
    return {
        word for word in ("provider", "estimated", "unknown")
        if int(entries.get(word) or 0) > 0
    }


def current_out_of_band_session() -> str:
    """读取带外调用当前的会话归属（``bind_out_of_band_scope`` ContextVar）。

    ADR-0332 WP4 统一入口：无签名会话通道的调用方（intent_slots 的私有线
   程事件循环、whatif_narrative 的 advisor、工具面 spatial_reasoning）在
    入账前经本读取器解析归属 —— 调用链上游已绑 ``bind_out_of_band_scope``
    时返回 session_id，否则空串（调用方走 unattributed 通道，不编造归属）。
    never-raise：传输模块缺席 → 空串。
    """
    try:
        from app.services.chat.pi_decision_assist_transport import (
            _OUT_OF_BAND_SCOPE,
        )

        return str(_OUT_OF_BAND_SCOPE.get() or "")
    except Exception:  # noqa: BLE001 — 归属解析失败按无主处理
        return ""


def record_out_of_band_call(
    *,
    session_id: str,
    caller: str,
    response: Any,
    model: str = "",
    requested_model: str = "",
    duration_ms: Optional[int] = None,
    unattributed_ok: bool = False,
) -> None:
    """调用点便捷入口：OpenAI 兼容响应 → 提取 usage → 后台入账。

    never-raise（usage 记账的任何失败都只留诊断日志）；无会话归属或响应
    无 usage 对象时诚实跳过。``event_id`` 取 provider 响应 id，缺席时按
    调用时刻生成 uuid（同事件重放场景由调用方保证传同一 id）。

    ``unattributed_ok``（ADR-0332 WP4）：True 且无会话归属时仍入账 ——
    行落 ``session_id=""`` + ``status=usage_unknown`` +
    ``coverage=unattributed``（闭合词表），绝不编造归属；False（默认）
    保持既有诚实跳过语义。
    """
    try:
        if not session_id and not unattributed_ok:
            logger.info(
                "[usage-ledger] out-of-band usage not recorded: caller=%s "
                "(no session attribution)", caller,
            )
            return
        response_model = ""
        if isinstance(response, dict) and isinstance(response.get("model"), str):
            response_model = response.get("model") or ""
        fact, status = build_out_of_band_fact(
            response.get("usage") if isinstance(response, dict) else None,
            model=model,
            response_model=response_model,
        )
        if fact is None:
            return   # 无 usage 可记（诚实边界，不伪造）
        if not session_id and unattributed_ok:
            status = USAGE_STATUS_UNKNOWN
        event_id = ""
        if isinstance(response, dict) and isinstance(response.get("id"), str):
            event_id = _out_of_band_word(response.get("id"))
        if not event_id:
            import uuid

            event_id = uuid.uuid4().hex
        spawn_out_of_band_persist(
            session_id=str(session_id),
            caller=caller,
            event_id=event_id,
            fact=fact,
            status=status,
            duration_ms=duration_ms,
            requested_model=requested_model,
            unattributed=bool(unattributed_ok and not session_id),
        )
    except Exception:  # noqa: BLE001 — 记账绝不打断调用方
        logger.debug(
            "[usage-ledger] out-of-band record failed caller=%s", caller,
            exc_info=True,
        )


async def out_of_band_usage_totals(
    db: AsyncSession, session_id: str, *, window: int = OUT_OF_BAND_TOKENS_WINDOW,
) -> OutOfBandUsageTotals:
    """带外记录的有界聚合（session_usage_summary 合流用）。

    成本/计数走列聚合（全量、准确）；token 分项从最近 ``window`` 行的
    usage_json 求和，超出窗口时如实标注 ``tokens_truncated``（绝不冒充
    全量）。never-raise：表缺席/查询失败 → available=false。
    """
    from sqlalchemy import func, select

    from app.models.db_model import ChatUsageRecord

    empty: OutOfBandUsageTotals = {
        "available": False, "calls": 0, "cost_total_micro_usd": None,
        "cost_entries": {"provider": 0, "estimated": 0, "unknown": 0},
        "tokens": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
                   "total": 0},
        "tokens_truncated": False,
    }
    try:
        prefix = f"{OUT_OF_BAND_TURN_ID_PREFIX}%"
        scoped = ChatUsageRecord.session_id == session_id, (
            ChatUsageRecord.turn_id.like(prefix)
        )
        counted = (
            await db.execute(
                select(
                    func.count(ChatUsageRecord.id),
                    # 不 coalesce：全缺价（SUM=NULL）≠ 真实 $0 —— 前者必须
                    # 保持 None（unknown），绝不显示成 0 冒充「确认为零」。
                    func.sum(ChatUsageRecord.cost_total),
                ).where(*scoped)
            )
        ).one()
        if not int(counted[0] or 0):
            return empty
        label_rows = (
            await db.execute(
                select(
                    ChatUsageRecord.cost_from_provider,
                    func.count(ChatUsageRecord.id),
                )
                .where(*scoped)
                .group_by(ChatUsageRecord.cost_from_provider)
            )
        ).all()
        labels: CostEntries = {"provider": 0, "estimated": 0, "unknown": 0}
        for flag, n in label_rows:
            if flag is True:
                labels["provider"] += int(n)
            elif flag is False:
                labels["estimated"] += int(n)
            else:
                labels["unknown"] += int(n)
        rows = (
            await db.execute(
                select(ChatUsageRecord.usage_json)
                .where(*scoped)
                .order_by(ChatUsageRecord.created_at.desc())
                .limit(max(1, int(window)))
            )
        ).scalars().all()
        tokens = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
        for payload in rows:
            if not isinstance(payload, dict):
                continue
            tokens["input"] += int(payload.get("input") or 0)
            tokens["output"] += int(payload.get("output") or 0)
            tokens["cacheRead"] += int(payload.get("cacheRead") or 0)
            tokens["cacheWrite"] += int(payload.get("cacheWrite") or 0)
        tokens["total"] = sum(tokens.values())
        return {
            "available": True,
            "calls": int(counted[0] or 0),
            "cost_total_micro_usd": (
                int(counted[1]) if counted[1] is not None else None
            ),
            "cost_entries": labels,
            "tokens": tokens,
            "tokens_truncated": int(counted[0]) > len(rows),
        }
    except Exception:  # noqa: BLE001 — 合流投影绝不阻断摘要主查询
        logger.debug("[usage-ledger] oob totals unavailable", exc_info=True)
        return empty


async def session_usage_summary(
    db: AsyncSession, session_id: str, limit_turns: int = 20,
) -> SessionUsageSummary:
    """会话累计 + 最近 turn 明细（API/工具/预算投影共用口径）。

    coverage 如实分层：assistant/tool_result 为主链已采；compaction 与
    辅助调用不在本账本（面披露），对账走 Pi session_stats 快照。
    """
    from sqlalchemy import func, select

    from app.models.db_model import ChatTurnRuntime

    totals_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(ChatTurnRuntime.tokens_input), 0),
                func.coalesce(func.sum(ChatTurnRuntime.tokens_output), 0),
                func.coalesce(func.sum(ChatTurnRuntime.tokens_cache_read), 0),
                func.coalesce(func.sum(ChatTurnRuntime.tokens_cache_write), 0),
                func.coalesce(func.sum(ChatTurnRuntime.tokens_total), 0),
                func.count(ChatTurnRuntime.id),
                func.sum(func.coalesce(ChatTurnRuntime.cost_total, 0)),
            ).where(ChatTurnRuntime.session_id == session_id)
        )
    ).one()
    incomplete = (
        await db.execute(
            select(func.count(ChatTurnRuntime.id)).where(
                ChatTurnRuntime.session_id == session_id,
                ChatTurnRuntime.complete == False,  # noqa: E712
            )
        )
    ).scalar_one()

    recent_rows = (
        await db.execute(
            select(ChatTurnRuntime)
            .where(ChatTurnRuntime.session_id == session_id)
            .order_by(ChatTurnRuntime.created_at.desc())
            .limit(limit_turns)
        )
    ).scalars().all()

    # review-P3：来源标签对**全部** turn 聚合（SQL 分组），不再用最近 N 行
    # 采样 —— 部分未知的总额不会被采样窗口误标成单一来源。
    cost_source_rows = (
        await db.execute(
            select(ChatTurnRuntime.cost_source, func.count(ChatTurnRuntime.id))
            .where(ChatTurnRuntime.session_id == session_id)
            .group_by(ChatTurnRuntime.cost_source)
        )
    ).all()
    cost_sources = {row[0] for row in cost_source_rows}

    # ADR-0329（goal P5 WP2）：两套账本合流 —— ① 宿主带外记录
    # （chat_usage_records 的 ``oob:`` 命名空间行，WP1 入账产物）与
    # ② Pi 扩展台账（vendor ``pi.appendUsage`` 事实：cache_warm/扩展带外
    # 调用）并入会话汇总。budget 块保持只看真实 turn（admission 权威
    # g37 不变）；合流增量在 totals/cost 中计入、在 coverage 披露块分列。
    oob = await out_of_band_usage_totals(db, session_id)
    pi = _pi_side_projection(session_id)
    pi_totals = pi.get("totals") if isinstance(pi.get("totals"), dict) else {}
    oob_tokens = oob.get("tokens") if isinstance(oob.get("tokens"), dict) else {}

    cost_sum = totals_row[6]
    cost_labels: set = set(cost_sources)
    if oob.get("available"):
        cost_labels |= _oob_cost_labels(oob.get("cost_entries"))
        oob_cost = oob.get("cost_total_micro_usd")
        if oob_cost is not None:
            cost_sum = (cost_sum or 0) + int(oob_cost)
    pi_counted = int(pi.get("usage_events_counted") or 0)
    if pi.get("available") and pi_counted > 0:
        cost_labels |= _oob_cost_labels(pi.get("cost_entries"))
        # 只有存在**有成本事实**的条目（provider/estimated 计数 > 0）才把
        # Pi 侧金额并进合计 —— 全缺价（成本累计为 0）时绝不把宿主 None
        # 翻成 0 冒充「确认为零」（review P1：不写假值红线）。
        pi_entries = pi.get("cost_entries") if isinstance(
            pi.get("cost_entries"), dict) else {}
        if (int(pi_entries.get("provider") or 0)
                + int(pi_entries.get("estimated") or 0)) > 0:
            cost_sum = (cost_sum or 0) + int(pi.get("cost_total_micro_usd") or 0)

    # F267：展示口径必须与 admission（budget_admission）共用累计口径 ——
    # 含真实 turn + 带外行 + Pi 台账，而不是只看 turns（否则展示余量高于
    # 准入实际会拒绝的余量）。
    merged_totals = {
        "input": (
            int(totals_row[0] or 0) + int(oob_tokens.get("input") or 0)
            + int(pi_totals.get("input") or 0)
        ),
        "output": (
            int(totals_row[1] or 0) + int(oob_tokens.get("output") or 0)
            + int(pi_totals.get("output") or 0)
        ),
        "cacheRead": (
            int(totals_row[2] or 0) + int(oob_tokens.get("cacheRead") or 0)
            + int(pi_totals.get("cache_read") or 0)
        ),
        "cacheWrite": (
            int(totals_row[3] or 0) + int(oob_tokens.get("cacheWrite") or 0)
            + int(pi_totals.get("cache_write") or 0)
        ),
        "total": (
            int(totals_row[4] or 0) + int(oob_tokens.get("total") or 0)
            + int(pi_totals.get("total_tokens") or 0)
        ),
    }
    # WP3/B6（GOAL-20261127-01）：预算块与 admission（budget_admission）
    # 同一权威 —— 生效 cap（用户自设 > 部署默认）+ 合流实数累计 + 余量。
    # 前端 session-model-selector 一直读 usage.budget?.token_cap（此前恒
    # undefined 的契约缺陷在此闭合）。cap=None = 无预算控制（如实 unlimited）。
    from app.services.chat.model_runtime.session_model_prefs import (
        effective_session_token_cap,
    )

    cap = await effective_session_token_cap(db, session_id)
    budget: SessionUsageBudget = {"cap": cap, "token_cap": cap}
    if cap is not None:
        budget["used"] = int(merged_totals["total"])
        budget["remaining"] = max(0, int(cap) - int(merged_totals["total"]))
    return {
        "session_id": session_id,
        "totals": merged_totals,
        # ADR-0339 WP3：prompt cache 命中率（merged 三账本口径；分母 0 =
        # unknown，不写假值）。
        "cache_hit_rate": cache_hit_rate_view(merged_totals),
        "turns_recorded": int(totals_row[5] or 0),
        "turns_incomplete": int(incomplete or 0),
        "cost_total_micro_usd": (
            int(cost_sum) if cost_sum is not None else None
        ),
        "cost_source": _cost_source_from_labels(cost_labels),
        "budget": budget,
        # ADR-0329 加性披露块（extra="allow" 未声明键 —— 字段契约快照零漂移；
        # typed 字段只增不改）。
        "out_of_band": oob,
        "pi_side": {
            "available": bool(pi.get("available")),
            "usage_events_counted": pi_counted,
            "totals": dict(pi_totals),
            "cost_total_micro_usd": int(pi.get("cost_total_micro_usd") or 0),
            "cost_entries": dict(pi.get("cost_entries") or {}),
        },
        "recent_turns": [
            {
                "turn_id": r.turn_id,
                "status": r.status,
                "mode": r.mode,
                "requested_model": r.requested_model,
                "effective_model": r.effective_model,
                "thinking_requested": r.thinking_requested,
                "thinking_effective": r.thinking_effective,
                "response_model": r.response_model,
                # WP3：attempt 链投影（有界；空串/0 = 未观察到）
                "provider_retry_attempts": r.provider_retry_attempts,
                "route_reason_codes": [
                    c for c in str(r.route_reason_codes or "").split("|") if c
                ],
                "last_provider_failure_kind": r.last_provider_failure_kind or None,
                "tokens": {
                    "input": r.tokens_input, "output": r.tokens_output,
                    "cacheRead": r.tokens_cache_read, "cacheWrite": r.tokens_cache_write,
                    "total": r.tokens_total,
                },
                "cost_total_micro_usd": r.cost_total,
                "cost_source": r.cost_source,
                "complete": r.complete,
                "records": {"expected": r.records_expected, "written": r.records_written},
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reversed(recent_rows)
        ],
        # ADR-0332 WP4：coverage 投影改用 pi_usage_ledger 闭合三态词表
        # （recorded / unattributed / not_included）。intent_slots、
        # whatif_narrative、spatial_reasoning 三类宿主侧模型调用已接入带外
        # 入账（host_out_of_band 通道），从 not_included 移入 recorded；
        # 无归属通道的调用以 unattributed 行落账（session_id=""，不进本
        # 会话投影，项目级汇总单列）。
        "coverage": {
            "recorded": [
                "pi_main_model_calls",
                "pi_tool_result_nested_usage",
                # ADR-0329 + ADR-0332 WP4：带外与 Pi 台账入账面（caller 细分
                # 见 out_of_band 块）
                "host_out_of_band_calls (decision_assist/planner/"
                "title_generator/intent_slot_extraction/whatif_narrative/"
                "spatial_reasoning)",
                # ADR-0335 WP4：legacy 引擎主循环可达（Pi runtime 不可用时
                # 的 fallback 引擎），主循环每轮模型调用经 host_out_of_band
                # 通道按 caller=legacy_host_engine_main_loop 入账（执行点
                # execution_engine 非流式/流式两处），不再 TurnEvidence-only。
                "host_out_of_band_calls (legacy_host_engine_main_loop)",
                "pi_extension_out_of_band_usage (vendor appendUsage entries)",
            ],
            "unattributed": [
                # ADR-0332 WP4：无会话归属通道的带外调用（usage_unknown 行，
                # session_id="" —— 不编造归属；见 out_of_band 块计数）。
                "host_out_of_band_calls_without_session "
                "(intent_slot_extraction/whatif_narrative/spatial_reasoning)",
            ],
            "not_included": [
                "compaction_model_work (reconcile via session_stats)",
            ],
        },
    }


# ── 项目级用量汇总（GOAL-20261206-P5 WP5，ADR-0332）─────────────────────────
#
# 会话 → 项目的桥：``session_source_policies.project_id``（主键 session_id，
# 天然 1:1；不新增表）。聚合 = 既有三账本在项目维度重排：
#   1. chat_turn_runtime 真实 turn（列聚合，全量准确）；
#   2. chat_usage_records 带外行（``oob:%``；token 分项按有界窗口行求和，
#      超窗如实 tokens_truncated —— 与会话级同口径）；
#   3. Pi 进程内台账投影（best-effort：仅 LRU 快照在场的会话，逐会话
#      session_usage_projection 求和，pi_side_available_sessions 披露）。
# 无主带外行（session_id=""，ADR-0332 WP4）不编造归属 —— 不进任何项目，
# 只回 ``unattributed_calls`` 计数。cost_source 沿闭合四态归并。

_PROJECT_OOB_ROWS_WINDOW = 500


def _window_cutoff_utc(now: datetime, window_days: int) -> datetime:
    """用量窗口 cutoff 的确定性归一（ADR-0335 WP4，P2-9 清偿）。

    ``created_at`` 列为 naive ``DateTime``（仓库既有约定：default 写
    ``datetime.now(timezone.utc)``，psycopg2 落库即 UTC 墙钟；写侧等价
    仅在 PG 会话 TZ=UTC 的部署假设下成立——migrations 禁改使其为既有
    部署前提，TZ≠UTC 会话的写侧同源漂移不在本波可修面，review P2-11
    如实披露）。此前把
    **aware** cutoff 直接绑定给该列：psycopg2 发送 timestamptz 参数时按
    **数据库会话时区** 折算 naive —— 服务器/会话 TZ ≠ UTC 的部署里窗口
    边界整体漂移 ±TZ。现统一为：aware → 转 UTC → 剥 tzinfo（= UTC 墙钟
    语义，与列内存储逐一对齐）；naive 输入按 UTC 解释（不按本地时区猜）。
    """
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    return now - timedelta(days=int(window_days))


def _merge_usage_totals(target: TokenUsageParts, source: Mapping[str, object]) -> None:
    """分项合流（键面双词表兼容，review P1-1）：

    - 宿主行/账本词汇：``input/output/cacheRead/cacheWrite``；
    - Pi 台账 snapshot 词汇：``input/output/cache_read/cache_write``
      （pi_usage_ledger.USAGE_TOTAL_FIELDS）。cache 两键双读，缺席归零
      —— 任何一侧键面漂移都不再静默丢账。
    """
    target["input"] += int(source.get("input") or 0)
    target["output"] += int(source.get("output") or 0)
    target["cacheRead"] += int(
        source.get("cacheRead") if source.get("cacheRead") is not None
        else source.get("cache_read") or 0
    )
    target["cacheWrite"] += int(
        source.get("cacheWrite") if source.get("cacheWrite") is not None
        else source.get("cache_write") or 0
    )


def _totals_view(agg: TokenUsageParts) -> TokenUsageTotals:
    return {
        "input": agg["input"],
        "output": agg["output"],
        "cacheRead": agg["cacheRead"],
        "cacheWrite": agg["cacheWrite"],
        "total": sum(agg.values()),
    }


class CacheHitRateView(TypedDict):
    """prompt cache 命中率加性视图（ADR-0339 WP3）。

    ``rate = cache_read / (input + cache_read)``；分母为 0（无任何 prompt
    输入事实）→ ``rate=None`` + ``state="unknown"`` —— 不写假值（goal 边界）。
    """

    rate: Optional[float]
    state: str  # measured | unknown（闭合词表）
    cache_read: int
    input: int


def cache_hit_rate_view(totals: Mapping[str, object]) -> CacheHitRateView:
    """从 token totals 计算 prompt cache 命中率（纯函数，双键面兼容）。

    键面与 ``_merge_usage_totals`` 同款：宿主词汇 ``cacheRead`` 与 Pi 台账
    词汇 ``cache_read`` 双读，缺席归零。四舍五入到 1e-6（投影稳定性）。
    """
    cache_read = int(
        totals.get("cacheRead") if totals.get("cacheRead") is not None
        else totals.get("cache_read") or 0
    )
    input_tokens = int(totals.get("input") or 0)
    if input_tokens + cache_read <= 0:
        return {
            "rate": None, "state": "unknown",
            "cache_read": cache_read, "input": input_tokens,
        }
    return {
        "rate": round(cache_read / (input_tokens + cache_read), 6),
        "state": "measured",
        "cache_read": cache_read,
        "input": input_tokens,
    }


async def project_usage_summary(
    db: AsyncSession,
    project_id: str,
    *,
    window_days: int = 30,
    group_by: str = "session",
    oob_window: int = _PROJECT_OOB_ROWS_WINDOW,
) -> ProjectUsageSummary:
    """项目维度用量聚合（``GET /projects/{id}/usage-summary`` 数据面）。

    ``group_by`` ∈ ``session | model | caller``（词表外按 session 处理，
    notes 披露）。never-raise 至可用空投影（表缺席/查询失败 → 零值，不产
    假数；空项目 = 全零 + ``sessions_counted=0``）。token 分项带外部分按
    有界窗口行求和（超窗 ``tokens_truncated=True``）；成本/计数走列聚合
    （全量）。Pi 台账为进程内 best-effort 快照（不在场的会话不计入，
    绝不从 DB 反推）。
    """
    import time as _time
    from datetime import datetime, timezone
    from sqlalchemy import func, select

    from app.models.db_model import ChatTurnRuntime, ChatUsageRecord, SessionSourcePolicyRow

    started = _time.monotonic()
    window_days = max(1, min(int(window_days), 3650))
    if group_by not in ("session", "model", "caller"):
        group_by = "session"
    cutoff = _window_cutoff_utc(datetime.now(timezone.utc), window_days)
    empty_totals: TokenUsageParts = {
        "input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
    }

    notes: dict[str, object] = {}
    try:
        session_rows = (
            await db.execute(
                select(SessionSourcePolicyRow.session_id).where(
                    SessionSourcePolicyRow.project_id == str(project_id),
                )
            )
        ).scalars().all()
    except Exception as exc:  # noqa: BLE001 — 桥表缺席按空项目（不产假数）
        notes["session_bridge"] = f"unavailable ({type(exc).__name__})"
        session_rows = []
    session_ids = sorted({str(s) for s in session_rows if s})

    totals: TokenUsageParts = dict(empty_totals)
    cost_sum: Optional[int] = None
    cost_labels: set = set()
    calls = 0
    groups_acc: dict[str, UsageGroupAccumulator] = {}
    tokens_truncated = False

    def _group(key: str) -> UsageGroupAccumulator:
        slot = groups_acc.get(key)
        if slot is None:
            slot = {
                "calls": 0,
                "cost": None,
                "totals": dict(empty_totals),
                "labels": set(),
            }
            groups_acc[key] = slot
        return slot

    def _add_cost(slot: UsageGroupAccumulator, value: Optional[int], label: str) -> None:
        if value is not None:
            slot["cost"] = (slot["cost"] or 0) + int(value)
        slot["labels"].add(label)

    if session_ids:
        # 1) 真实 turn（列聚合；group 键 = 会话/模型/固定 caller 词）。
        rows = (
            await db.execute(
                select(
                    ChatTurnRuntime.session_id,
                    ChatTurnRuntime.effective_model,
                    ChatTurnRuntime.requested_model,
                    ChatTurnRuntime.tokens_input,
                    ChatTurnRuntime.tokens_output,
                    ChatTurnRuntime.tokens_cache_read,
                    ChatTurnRuntime.tokens_cache_write,
                    ChatTurnRuntime.cost_total,
                    ChatTurnRuntime.cost_source,
                    ChatTurnRuntime.created_at,
                ).where(
                    ChatTurnRuntime.session_id.in_(session_ids),
                    ChatTurnRuntime.created_at >= cutoff,
                )
            )
        ).all()
        for (sid, eff_model, req_model, tin, tout, tcr, tcw, cost, csrc, _ca) in rows:
            usage = {
                "input": int(tin or 0), "output": int(tout or 0),
                "cacheRead": int(tcr or 0), "cacheWrite": int(tcw or 0),
            }
            _merge_usage_totals(totals, usage)
            label = str(csrc) if csrc in ("provider", "estimated", "mixed", "unknown") \
                else "unknown"
            cost_labels.add(label)
            if cost is not None:
                cost_sum = (cost_sum or 0) + int(cost)
            calls += 1
            key = {
                "session": sid,
                "model": str(eff_model or req_model or "unknown"),
                "caller": "pi_session_turn",
            }[group_by]
            slot = _group(key)
            slot["calls"] += 1
            _merge_usage_totals(slot["totals"], usage)
            _add_cost(slot, cost, label)

        # 2) 带外行（成本/计数列聚合；token 分项按窗口行）。
        oob_rows = (
            await db.execute(
                select(
                    ChatUsageRecord.session_id,
                    ChatUsageRecord.model,
                    ChatUsageRecord.usage_json,
                    ChatUsageRecord.cost_total,
                    ChatUsageRecord.cost_from_provider,
                    ChatUsageRecord.created_at,
                ).where(
                    ChatUsageRecord.session_id.in_(session_ids),
                    ChatUsageRecord.turn_id.like(f"{OUT_OF_BAND_TURN_ID_PREFIX}%"),
                    ChatUsageRecord.created_at >= cutoff,
                )
            )
        ).all()
        for (sid, model, payload, cost, from_provider, _ca) in oob_rows:
            calls += 1
            slot_key_src = "unknown"
            if isinstance(payload, dict):
                slot_key_src = str(payload.get("caller") or "unknown")
                usage = {
                    "input": int(payload.get("input") or 0),
                    "output": int(payload.get("output") or 0),
                    "cacheRead": int(payload.get("cacheRead") or 0),
                    "cacheWrite": int(payload.get("cacheWrite") or 0),
                }
                _merge_usage_totals(totals, usage)
                label = (
                    "provider" if from_provider is True
                    else "estimated" if from_provider is False and cost is not None
                    else "unknown"
                )
                key = {
                    "session": sid,
                    "model": str(model or payload.get("model") or "unknown"),
                    "caller": slot_key_src,
                }[group_by]
                slot = _group(key)
                slot["calls"] += 1
                _merge_usage_totals(slot["totals"], usage)
                _add_cost(slot, cost, label)
            else:
                key = {"session": sid, "model": "unknown", "caller": slot_key_src}[group_by]
                slot = _group(key)
                slot["calls"] += 1
                _add_cost(slot, cost, "unknown")
            if cost is not None:
                cost_sum = (cost_sum or 0) + int(cost)
        if len(oob_rows) > oob_window:
            # token 分项的行级求和只在有界窗口内做（与 out_of_band_usage_totals
            # 同纪律）：超窗时如实标注（成本/计数仍全量）。
            window_rows = (
                await db.execute(
                    select(ChatUsageRecord.usage_json, ChatUsageRecord.session_id)
                    .where(
                        ChatUsageRecord.session_id.in_(session_ids),
                        ChatUsageRecord.turn_id.like(f"{OUT_OF_BAND_TURN_ID_PREFIX}%"),
                        ChatUsageRecord.created_at >= cutoff,
                    )
                    .order_by(ChatUsageRecord.created_at.desc())
                    .limit(int(oob_window))
                )
            ).all()
            tokens_truncated = True
            notes["tokens_window"] = {
                "rows_scanned": len(window_rows), "rows_total": len(oob_rows),
            }
            # 重建 totals：turn 分量 + 窗口内 oob 分量（诚实窗口投影）。
            turn_totals = dict(empty_totals)
            for row in rows:
                turn_totals["input"] += int(row[3] or 0)
                turn_totals["output"] += int(row[4] or 0)
                turn_totals["cacheRead"] += int(row[5] or 0)
                turn_totals["cacheWrite"] += int(row[6] or 0)
            totals = dict(turn_totals)
            for payload, _sid in window_rows:
                if isinstance(payload, dict):
                    _merge_usage_totals(totals, payload)

        # 3) Pi 进程内台账投影（best-effort：LRU 快照在场才会话计入）。
        try:
            from app.services.chat.pi_usage_ledger import session_usage_projection

            pi_sessions = 0
            for sid in session_ids:
                proj = session_usage_projection(sid)
                if isinstance(proj, dict) and proj.get("available"):
                    pi_sessions += 1
                    pi_totals = proj.get("totals") or {}
                    if isinstance(pi_totals, dict):
                        _merge_usage_totals(totals, pi_totals)
                        slot = _group(
                            sid if group_by == "session" else "pi_extension_ledger"
                        )
                        _merge_usage_totals(slot["totals"], pi_totals)
                    if group_by == "session":
                        groups_acc[sid]["calls"] += int(proj.get("usage_events_counted") or 0)
                    calls += int(proj.get("usage_events_counted") or 0)
            notes["pi_side"] = {
                "available_sessions": pi_sessions,
                "of_sessions": len(session_ids),
                # review P2-2：Pi 台账是进程生命周期累计（无窗口）——窗口
                # 语义只在 turn/oob 两个 DB 分量上成立，此处如实披露。
                "unwindowed": True,
                # review P2-4：group_by=model/caller 时 Pi 事件全并入单一
                # "pi_extension_ledger" 键（台账无模型维度）。
                "group_key": (
                    "per_session" if group_by == "session" else "pi_extension_ledger"
                ),
            }
        except Exception:  # noqa: BLE001 — Pi 投影缺席不阻断聚合
            notes["pi_side"] = {"available_sessions": 0, "of_sessions": len(session_ids)}

    # 无主带外行计数（不编造归属，只披露）。
    try:
        unattributed = (
            await db.execute(
                select(func.count(ChatUsageRecord.id)).where(
                    ChatUsageRecord.session_id == "",
                    ChatUsageRecord.turn_id.like(f"{OUT_OF_BAND_TURN_ID_PREFIX}%"),
                    ChatUsageRecord.created_at >= cutoff,
                )
            )
        ).scalar_one()
    except Exception:  # noqa: BLE001
        unattributed = 0

    if session_ids and cost_sum is None:
        # 全窗口零成本事实（SUM=NULL ≠ 真实 $0）→ 保持 None（M29 口径）。
        cost_sum = None

    groups: List[ProjectUsageGroup] = []
    for key in sorted(groups_acc):
        slot = groups_acc[key]
        groups.append({
            "key": key,
            "calls": slot["calls"],
            "totals": _totals_view(slot["totals"]),
            "cost_total_micro_usd": slot["cost"],
            "cost_source": _cost_source_from_labels(slot["labels"]),
            # ADR-0339 WP3：组级命中率（与组 totals 同口径的加性视图）。
            "cache_hit_rate": cache_hit_rate_view(_totals_view(slot["totals"])),
        })

    return {
        "project_id": str(project_id),
        "window_days": window_days,
        "group_by": group_by,
        "sessions_counted": len(session_ids),
        "calls": calls,
        "totals": _totals_view(totals),
        "cost_total_micro_usd": cost_sum,
        "cost_source": _cost_source_from_labels(cost_labels),
        "groups": groups,
        # review P2-1：无主行计数是**全库窗口**口径（无主行无法归属项目，
        # 各项目响应报同一值——披露口径而非按项目过滤的假数）。
        "unattributed_calls": int(unattributed or 0),
        "tokens_truncated": tokens_truncated,
        # ADR-0339 WP3：项目级 prompt cache 命中率（顶层窗口化 totals 口径）。
        "cache_hit_rate": cache_hit_rate_view(_totals_view(totals)),
        "notes": {
            **notes,
            "unattributed_scope": "global",
            # review P2-3：tokens_truncated 时 token 分项只在顶层窗口化，
            # groups 的 oob 分项仍为全量 → Σgroups.totals ≠ totals（成本/
            # 计数两侧恒全量一致）；如实披露。
            "tokens_split_on_truncation": bool(tokens_truncated),
            "elapsed_ms": int((_time.monotonic() - started) * 1000),
        },
    }


__all__ = [
    "COVERAGE_UNATTRIBUTED",
    "OUT_OF_BAND_SOURCE",
    "OUT_OF_BAND_TOKENS_WINDOW",
    "OUT_OF_BAND_TURN_ID_PREFIX",
    "PRICE_TABLE_VERSION",
    "MessageUsageFact",
    "TurnUsageCollector",
    "build_out_of_band_fact",
    "current_out_of_band_session",
    "estimate_cost_micro_usd",
    "cache_hit_rate_view",
    "extract_usage_fact",
    "out_of_band_turn_id",
    "out_of_band_usage_totals",
    "persist_out_of_band_record",
    "persist_turn_records",
    "project_usage_summary",
    "record_out_of_band_call",
    "reset_price_table_cache",
    "session_usage_summary",
    "spawn_out_of_band_persist",
    "spawn_persist_task",
]
