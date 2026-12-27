"""会话分叉产品化 + 分叉对比（ADR-0342 WP3/WP4）。

``POST /chat/sessions/{id}/fork {turn_id}`` 的服务层：基于 fork/tree 恢复
接缝（``restore_continuation`` 的 typed 四态词表与 revalidate 语义）从
某一 turn 创建新会话：

- **新会话归属调用者**（Conversation 行立即落库 —— portable import 的
  「杜绝首个发言者认领窗口」同款纪律）；
- **继承该 turn 时刻的续作检查点**并 revalidate：unchanged →
  ``restore=resumed``（继续）/ 漂移 → ``requires_replan``（披露）；
  检查点缺席（ADR-0344 起逐 turn 别名保留最近 8 个；超出保留上限或
  早于功能上线的 turn 无检查点）→ ``restore=absent`` 如实空位，分叉
  照常成立；
- **用量起点清零**：新 session_id 在三本账（turn runtime / 带外行 /
  Pi 台账）中天然无行 —— 从零起算；source 分叉时刻的用量只作披露
  （``usage_baseline.source_at_fork``），**成本不继承**；
- **决策日志记分叉点与来源会话**（``recovery_action=session_forked``，
  tool_args.fork 携带 source/turn/checkpoint）；
- **幂等**：同 (source, turn) 重复分叉 → 返回既有分叉会话
  （``idempotent=true``），绝不产生重复分叉；
- **独立演进**：分叉后的两个会话各自记账、各自检查点 alias、互不干扰。

分叉元数据（``session-fork:meta`` alias，存 fork 会话侧；``session-fork:
index`` 存 source 侧）承载对比（WP4）的族判定：family root = meta.source
（无 meta → 自身）。``GET .../fork-compare?other=`` 只允许同一分叉族
（root 相等）对比，差异模型风格对齐 workflow compare（typed、确定性、
有界投影、不建第二事实源）。

typed 拒绝（:class:`SessionForkRefused`，端点层映射 404/422）：
``turn_not_found`` / ``fork_family_mismatch``。
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional, TypedDict

from app.services.chat.continuation_checkpoint import (
    RESTORE_OUTCOMES,
    _fork_inherited_payload,
    load_continuation_checkpoint_at_turn,
    revalidate_continuation,
    save_continuation_checkpoint,
)

logger = logging.getLogger(__name__)

FORK_META_ALIAS = "session-fork:meta"
FORK_INDEX_ALIAS = "session-fork:index"
FORK_REF_PREFIX = "fork"

#: 对比投影的有界纪律（决策条目 / 分叉族索引条目）。
_COMPARE_MAX_DECISIONS = 64
_FORK_INDEX_MAX_ENTRIES = 16

#: typed 拒绝词表（端点层映射：turn_not_found → 404；其余 → 422）。
FORK_REFUSAL_TURN_NOT_FOUND = "turn_not_found"
FORK_REFUSAL_FAMILY_MISMATCH = "fork_family_mismatch"


# ── ADR-0344 WP5：typed 结构（对外 JSON 形状不变；开放投影键用 object） ─────


class ForkMeta(TypedDict, total=False):
    """fork 会话侧元数据（``session-fork:meta`` alias 载荷）。"""

    source_session_id: str
    forked_from_turn: str
    created_at: float
    family_root: str
    #: restore typed 四态（resumed / requires_replan / absent / blocked）。
    restore: str
    checkpoint_found: bool
    checkpoint_id: str


class ForkIndexEntry(TypedDict):
    """source 侧分叉索引条目（幂等判重 + 族披露）。"""

    fork_session_id: str
    turn_id: str
    created_at: float


class UsageDisclosure(TypedDict, total=False):
    """用量披露块（informational；降级面带 reason，成本不继承）。"""

    available: bool
    totals: dict[str, object]
    cost_total_micro_usd: Optional[int]
    cost_source: Optional[str]
    reason: str
    note: str


class UsageBaseline(TypedDict, total=False):
    """分叉用量起点：不从 source 继承成本。"""

    inherited: bool
    cost_not_inherited: bool
    source_at_fork: UsageDisclosure


class RestoreBlock(TypedDict, total=False):
    """检查点继承 + revalidate 的 typed 四态块（与 restore_continuation
    同词表：resumed / requires_replan / absent / blocked）。"""

    restore_vocabulary: List[str]
    alias_inherited: bool
    restore: str
    checkpoint_found: bool
    reason_code: str
    checkpoint_id: str
    fingerprint: str
    verdict: str
    map_verdict: str
    map_verdict_reason: str
    ref_verdicts: dict[str, str]
    plan: dict[str, object]


class ForkResult(TypedDict):
    """``POST /chat/sessions/{id}/fork`` 的服务层返回形状。"""

    forked: bool
    idempotent: bool
    session_id: str
    source_session_id: str
    turn_id: str
    continuation: RestoreBlock
    usage_baseline: UsageBaseline


class DecisionEntry(TypedDict, total=False):
    """decision_log 单条白名单投影（因果序；自由文本零携带）。"""

    ts: str
    tool_chosen: str
    result_quality: str
    recovery_action: Optional[str]


class DecisionLogScan(TypedDict, total=False):
    """decision_log 扫描分型（IO 失败与事实 0 不混淆，review P2-5）。"""

    available: bool
    reason_code: str


class CheckpointStateProjection(TypedDict, total=False):
    """单侧检查点状态的四态压缩投影。"""

    status: str
    checkpoint_id: str
    sequence: Optional[int]
    reason_code: str


class ForkRoleProjection(TypedDict):
    """单侧族角色投影（fork / family_root）。"""

    role: str
    source_session_id: str
    forked_from_turn: str


class CompareSide(TypedDict, total=False):
    """fork-compare 单侧差异投影（有界、确定、不建第二事实源）。"""

    total_decisions: int
    decisions_after_fork: int
    recent_after_fork: List[DecisionEntry]
    decision_log_scan: DecisionLogScan
    checkpoint: CheckpointStateProjection
    usage: UsageDisclosure
    fork_meta: ForkRoleProjection


class ForkCompareResult(TypedDict):
    """``GET /chat/sessions/{id}/fork-compare`` 的服务层返回形状。"""

    session_id: str
    other_session_id: str
    family_root: str
    sessions: dict[str, CompareSide]
    decision_delta: int
    cost_delta_micro_usd: Optional[int]


class SessionForkRefused(ValueError):
    """typed 分叉拒绝（携带闭合词表 code；端点层映射 HTTP 状态）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = str(code)


# ── 分叉元数据（session_data alias；增值投影，never-raise 读面） ────────────


async def _store_put(session_id: str, data: dict, *, prefix: str) -> Optional[str]:
    """写入并返回 ref id（None = 写入失败/降级哨兵 —— 调用方跳过 alias）。"""
    try:
        from app.services.session_data import session_data_manager
        from app.services.session_data_redis import UNAVAILABLE_REF_PREFIX

        ref_id = await session_data_manager.store(
            session_id, data, prefix=prefix)
        if not isinstance(ref_id, str) or not ref_id \
                or ref_id.startswith(UNAVAILABLE_REF_PREFIX):
            return None
        return ref_id
    except Exception:  # noqa: BLE001 — 元数据是增值面，绝不阻断分叉
        logger.debug("[session-fork] meta store failed session=%s",
                     session_id, exc_info=True)
        return None


async def _alias_set(session_id: str, ref_id: str, alias: str) -> bool:
    try:
        from app.services.session_data import session_data_manager

        await session_data_manager.set_alias(session_id, ref_id, alias)
        return True
    except Exception:  # noqa: BLE001
        logger.debug("[session-fork] alias set failed session=%s",
                     session_id, exc_info=True)
        return False


async def _load_fork_meta(session_id: str) -> Optional[ForkMeta]:
    """fork 会话侧元数据（source / turn / created_at）；缺席 → None。"""
    try:
        from app.services.session_data import session_data_manager

        ref_id = await session_data_manager.resolve_alias(
            session_id, FORK_META_ALIAS)
        if ref_id == FORK_META_ALIAS:
            return None
        data = await session_data_manager.get(session_id, ref_id)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 — 读面 never-raise
        return None


async def _load_fork_index(source_session_id: str) -> List[ForkIndexEntry]:
    """source 侧分叉索引（幂等判重 + 对比族披露）；缺席 → []。"""
    try:
        from app.services.session_data import session_data_manager

        ref_id = await session_data_manager.resolve_alias(
            source_session_id, FORK_INDEX_ALIAS)
        if ref_id == FORK_INDEX_ALIAS:
            return []
        data = await session_data_manager.get(source_session_id, ref_id)
        entries = data.get("forks") if isinstance(data, dict) else None
        return [e for e in entries if isinstance(e, dict)] \
            if isinstance(entries, list) else []
    except Exception:  # noqa: BLE001 — 读面 never-raise
        return []


async def _append_fork_index(
    source_session_id: str, entry: ForkIndexEntry,
) -> bool:
    """source 索引追加（有界；覆写既有 alias ref —— 索引是可变小账本）。"""
    entries = await _load_fork_index(source_session_id)
    entries = [e for e in entries
               if str(e.get("fork_session_id") or "")
               != str(entry.get("fork_session_id") or "")]
    entries.append(entry)
    entries = entries[-_FORK_INDEX_MAX_ENTRIES:]
    ref_id = await _store_put(
        source_session_id, {"forks": entries}, prefix=FORK_REF_PREFIX)
    if not ref_id:
        return False
    return await _alias_set(source_session_id, ref_id, FORK_INDEX_ALIAS)


async def fork_family_root(session_id: str) -> str:
    """族根判定：有 fork meta → 其 source；否则自身（源会话即族根）。"""
    meta = await _load_fork_meta(session_id)
    source = str((meta or {}).get("source_session_id") or "")
    return source or str(session_id or "")


async def _family_root_deep(session_id: str) -> str:
    """真族根：沿 fork meta 链上行到无 meta 的会话（fork-tree 同语义，
    环防护 + 链深上限 32）。

    ``fork_family_root`` 是单跳口径（fork-compare 的既有事实）；合并的
    族判定对齐**树读面**的链上行口径（ADR-0344 WP3）—— depth ≥2 的
    分叉（F2 的 meta.source=F1、F1 的 meta.source=R）合并回 R 需要链根
    相等的判定（review P2-6：单跳口径会把孙子分叉恒判 422）。
    """
    current = str(session_id or "")
    walker = current
    for _ in range(_FORK_TREE_MAX_CHAIN):
        meta = await _load_fork_meta(walker)
        source = str((meta or {}).get("source_session_id") or "")
        if not source or source == walker:
            return walker
        walker = source
    return walker


# ── WP3：分叉 ──────────────────────────────────────────────────────────────


def _new_fork_session_id() -> str:
    return f"fork-{uuid.uuid4().hex[:12]}"


async def _turn_exists(db: Any, session_id: str, turn_id: str) -> bool:
    """turn 存在性（ChatTurnRuntime 每 turn 一行、turn_id unique）。"""
    from sqlalchemy import select

    from app.models.db_model import ChatTurnRuntime

    row = (await db.execute(
        select(ChatTurnRuntime.id).where(
            ChatTurnRuntime.session_id == session_id,
            ChatTurnRuntime.turn_id == turn_id,
        )
    )).first()
    return row is not None


async def _source_usage_at_fork(db: Any, session_id: str) -> UsageDisclosure:
    """source 分叉时刻用量披露块（informational；成本不继承）。"""
    try:
        from app.services.chat.model_runtime.usage_ledger import (
            session_usage_summary,
        )

        summary = await session_usage_summary(db, session_id)
        return {
            "available": True,
            "totals": summary.get("totals", {}),
            "cost_total_micro_usd": summary.get("cost_total_micro_usd"),
            "cost_source": summary.get("cost_source"),
        }
    except Exception:  # noqa: BLE001 — 披露缺席如实
        return {"available": False}


async def _restore_block(
    target_session_id: str,
    checkpoint: Optional[dict[str, object]],
    *,
    source_session_id: str,
    store: Any = None,
) -> RestoreBlock:
    """继承检查点的 revalidate 结果 → restore typed 四态块（与
    ``restore_continuation`` 同词表；review P1-1 修正：核验跑在 **source**
    的世界状态上 —— fork target 是全新会话，其 mapspec/refs 恒缺席，
    对 target revalidate 的 "unchanged" 是无证据断言）。

    - 检查点缺席 → ``absent``；unavailable/unknown_version → ``blocked``
      透传；写入 target 失败 → ``blocked``；
    - revalidate(source)：map_verdict（source 现值 vs 检查点 revision）+
      ref_verdicts（liveness + 指纹比对）真实证据：
      ``resumed`` 仅在计划可续作（resumable）时给出；``verdict`` 从
      map_verdict 派生 —— ``unchanged`` 仅在证据在场且相等时成立；
      证据缺席（unknown）→ verdict 如实 ``unknown``（计划仍 resumable
      时 restore=resumed，但无证据不变造 unchanged）；漂移 →
      ``requires_replan`` / ``rebind_required``。
    """
    block: RestoreBlock = {
        "restore_vocabulary": list(RESTORE_OUTCOMES),
        "alias_inherited": False,
    }
    if checkpoint is None:
        block.update({
            "restore": "absent",
            "checkpoint_found": False,
            "reason_code": "checkpoint_absent_for_turn",
        })
        return block
    if checkpoint.get("_unavailable") or checkpoint.get("_unknown_version"):
        block.update({
            "restore": "blocked",
            "checkpoint_found": True,
            "reason_code": str(
                checkpoint.get("reason_code")
                or ("unknown_checkpoint_version"
                    if checkpoint.get("_unknown_version")
                    else "store_unavailable")
            ),
        })
        return block
    saved = await save_continuation_checkpoint(
        target_session_id, checkpoint, store=store)
    if not saved:
        block.update({
            "restore": "blocked",
            "checkpoint_found": True,
            "reason_code": "checkpoint_write_failed",
        })
        return block
    # 核验对 source 世界状态（检查点所描述的世界）；继承照常落 target。
    # ADR-0344 WP2：核验分叉点时刻的检查点（任意 turn 分叉的真实恢复
    # 口径），非 source 的 latest —— latest 与分叉点漂移时按检查点判。
    reval = await revalidate_continuation(
        source_session_id, store=store, checkpoint=checkpoint)
    if reval.get("status") == "blocked":
        block.update({
            "restore": "blocked",
            "checkpoint_found": True,
            "reason_code": str(reval.get("reason_code") or ""),
        })
        return block
    if reval.get("status") != "ok":
        # revalidate 途中消失（race）——按缺席披露，分叉照常成立。
        block.update({
            "restore": "absent",
            "checkpoint_found": False,
            "reason_code": "checkpoint_absent_for_turn",
        })
        return block
    plan = reval.get("plan") or {}
    resumable = bool(plan.get("resumable"))
    map_verdict = str(reval.get("map_verdict") or "")
    # review P1-1：verdict 从证据派生 —— unchanged 仅在 map 证据在场且
    # 相等时成立；漂移 → rebind_required；证据缺席 → unknown 如实
    # （restore=resumed 与否仍由计划可续作性驱动）。
    if not resumable:
        verdict = "rebind_required"
    elif map_verdict == "unchanged":
        verdict = "unchanged"
    else:
        verdict = map_verdict or "unknown"
    block.update({
        "restore": "resumed" if resumable else "requires_replan",
        "checkpoint_found": True,
        "checkpoint_id": reval.get("checkpoint_id") or "",
        "fingerprint": reval.get("fingerprint") or "",
        "verdict": verdict,
        "map_verdict": map_verdict,
        "map_verdict_reason": str(reval.get("map_verdict_reason") or ""),
        "ref_verdicts": reval.get("ref_verdicts") or {},
        "plan": plan,
    })
    return block


async def fork_session_from_turn(
    db: Any,
    *,
    source_session_id: str,
    turn_id: str,
    user_id: Optional[str],
    owner_token: Optional[str],
) -> ForkResult:
    """从某一 turn 分叉出新会话（typed；归属调用者；幂等）。

    前置（端点层已保证 source 归属 = 调用者）：turn 存在 → 建新会话 →
    检查点继承 + revalidate → 用量起点披露 → fork meta/index 落账 →
    decision_log 记分叉点。
    """
    turn_id = str(turn_id or "").strip()
    if not turn_id:
        raise SessionForkRefused(
            FORK_REFUSAL_TURN_NOT_FOUND, "turn_id is required")
    source_session_id = str(source_session_id or "")

    # F335：「幂等判重 → 建 Conversation → 追加分叉索引」在 source 的
    # mutation_session_lock 内完成（与合并索引 _record_merge_entry 同一把
    # 锁）。此前三步都在锁外：同一属主并发对同一 source 分叉（同/不同
    # turn）时双方都通过判重各建一个会话，且无锁的「读—改—写 alias」让
    # 后写者覆盖前者的索引条目 —— 幂等失效 + 分叉谱系丢失。
    from app.services.distributed_lock import mutation_session_lock

    async with mutation_session_lock(
            source_session_id, fail_on_degraded=False):
        # 幂等：同 (source, turn) 已有分叉且会话仍存在 → 原样返回。
        index = await _load_fork_index(source_session_id)
        prior = next((e for e in index
                      if str(e.get("turn_id") or "") == turn_id), None)
        if prior is not None:
            prior_sid = str(prior.get("fork_session_id") or "")
            if prior_sid:
                from sqlalchemy import select

                from app.models.db_model import Conversation

                row = (await db.execute(
                    select(Conversation.id).where(Conversation.id == prior_sid)
                )).first()
                if row is not None:
                    meta = await _load_fork_meta(prior_sid) or {}
                    return {
                        "forked": True,
                        "idempotent": True,
                        "session_id": prior_sid,
                        "source_session_id": source_session_id,
                        "turn_id": turn_id,
                        "continuation": {
                            "restore_vocabulary": list(RESTORE_OUTCOMES),
                            "restore": str(meta.get("restore") or "absent"),
                            "checkpoint_found": bool(
                                meta.get("checkpoint_found")),
                            "checkpoint_id": str(meta.get("checkpoint_id") or ""),
                        },
                        "usage_baseline": {
                            "inherited": False,
                            "cost_not_inherited": True,
                            "source_at_fork": {
                                "available": False,
                                "note": "existing fork — see original response",
                            },
                        },
                    }

        if not await _turn_exists(db, source_session_id, turn_id):
            raise SessionForkRefused(
                FORK_REFUSAL_TURN_NOT_FOUND,
                f"turn {turn_id[:64]!r} does not exist in source session")

        # 新会话归属调用者（与 portable import 同款：行立即落库；匿名 caller
        # 必须携带 owner_token —— SEC-08，不造 legacy NULL/NULL 行）。
        effective_user = (
            user_id if user_id and str(user_id).strip()
            and str(user_id).lower() != "anonymous" else None
        )
        if effective_user is None and not owner_token:
            raise ValueError("fork requires caller identity (user or owner_token)")

        from app.models.db_model import Conversation

        fork_sid = _new_fork_session_id()
        created_at = time.time()
        db.add(Conversation(
            id=fork_sid,
            user_id=effective_user,
            owner_token=owner_token if not effective_user else None,
            title=f"Fork of {source_session_id[:24]} (turn {turn_id[:8]})",
        ))
        await db.commit()

        # 检查点继承（ADR-0344 WP1 逐 turn 别名保留最近 8 个 —— 保留期内
        # 任意 turn 都有真实恢复点；超出保留上限或早于功能上线的 turn 如实
        # absent，不伪造恢复点）。
        checkpoint = await load_continuation_checkpoint_at_turn(
            source_session_id, turn_id)
        if isinstance(checkpoint, dict) and checkpoint \
                and not checkpoint.get("_unavailable") \
                and not checkpoint.get("_unknown_version"):
            checkpoint = _fork_inherited_payload(
                checkpoint, fork_sid,
                source_session_id=source_session_id, turn_id=turn_id,
            )
        continuation = await _restore_block(
            fork_sid, checkpoint, source_session_id=source_session_id)
        # fork meta（对比族判定 + 幂等披露的事实源）。
        meta = {
            "source_session_id": source_session_id,
            "forked_from_turn": turn_id,
            "created_at": created_at,
            "family_root": source_session_id,
            "restore": continuation.get("restore") or "absent",
            "checkpoint_found": bool(continuation.get("checkpoint_found")),
            "checkpoint_id": str(continuation.get("checkpoint_id") or ""),
        }
        ref_id = await _store_put(fork_sid, meta, prefix=FORK_REF_PREFIX)
        if ref_id:
            await _alias_set(fork_sid, ref_id, FORK_META_ALIAS)
        # 索引最后落账且在锁内：它同时是幂等判重的事实源。
        await _append_fork_index(source_session_id, {
            "fork_session_id": fork_sid,
            "turn_id": turn_id,
            "created_at": created_at,
        })

    # 决策日志：分叉点 + 来源会话（同步写 —— 分叉是低频 mutating 事件，
    # 与 provider_switch 的后台通道不同；测试面确定性优先）。
    try:
        from app.services.chat.decision_log import (
            ToolDecisionRecord,
            log_tool_decision,
        )

        log_tool_decision(ToolDecisionRecord(
            session_id=fork_sid, round=0,
            user_message="(session fork)",
            active_domains=[], from_plan=False, subset_size=0, total_tools=0,
            tool_chosen=f"session:{source_session_id}",
            tool_args={"fork": {
                "source_session_id": source_session_id,
                "forked_from_turn": turn_id,
                "fork_session_id": fork_sid,
                "restore": continuation.get("restore") or "absent",
                "checkpoint_id": str(continuation.get("checkpoint_id") or ""),
            }},
            result_quality="ok", plan_step_matched=None,
            failure_class=None, recovery_action="session_forked",
        ))
    except Exception:  # noqa: BLE001 — 披露绝不反压分叉主流程
        logger.warning("[session-fork] decision_log write failed",
                       exc_info=True)

    usage_baseline = {
        "inherited": False,
        "cost_not_inherited": True,
        "source_at_fork": await _source_usage_at_fork(db, source_session_id),
    }
    return {
        "forked": True,
        "idempotent": False,
        "session_id": fork_sid,
        "source_session_id": source_session_id,
        "turn_id": turn_id,
        "continuation": continuation,
        "usage_baseline": usage_baseline,
    }


# ── WP4：分叉对比 ──────────────────────────────────────────────────────────


def _scan_session_decisions(
    session_id: str,
) -> tuple[List[DecisionEntry], bool]:
    """decision_log 的单会话读取（ADR-0351 WP3：走只读索引）。

    索引是 JSONL 的可重建派生物，按 session/round 组织；写入格式不变。
    返回形状与既有线性扫描完全一致（白名单投影，因果序全量列表）——
    review P2-5：IO 失败与「零决策」分型（scan_ok=False 时消费方如实
    披露，不把读失败呈现为事实 0）。有界裁剪（尾窗）由调用方执行。
    """
    from app.services.chat.decision_log_index import indexed_session_entries

    entries, scan_ok, _meta = indexed_session_entries(session_id)
    return [{
        "ts": str(entry.get("ts") or ""),
        "tool_chosen": str(entry.get("tool_chosen") or "")[:96],
        "result_quality": str(entry.get("result_quality") or "")[:24],
        "recovery_action": str(entry.get("recovery_action") or "")[:48] or None,
    } for entry in entries], scan_ok


def _parse_ts(value: Any) -> float:
    """ISO ts → epoch 秒（解析失败 → 0.0 —— 保守视为分叉前）。"""
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return 0.0


async def _checkpoint_state(session_id: str) -> CheckpointStateProjection:
    try:
        from app.services.chat.continuation_checkpoint import (
            inspect_continuation,
        )

        inspection = await inspect_continuation(session_id)
        return {
            "status": str(inspection.get("status") or "absent"),
            "checkpoint_id": str(inspection.get("checkpoint_id") or ""),
            "sequence": inspection.get("sequence"),
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        return {"status": "blocked", "reason_code": type(exc).__name__[:40]}


async def _usage_block(db: Any, session_id: str) -> UsageDisclosure:
    try:
        from app.services.chat.model_runtime.usage_ledger import (
            session_usage_summary,
        )

        summary = await session_usage_summary(db, session_id)
        return {
            "available": True,
            "totals": summary.get("totals", {}),
            "cost_total_micro_usd": summary.get("cost_total_micro_usd"),
            "cost_source": summary.get("cost_source"),
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        return {"available": False, "reason": type(exc).__name__[:40]}


async def compare_fork_sessions(
    db: Any,
    *,
    session_id: str,
    other_session_id: str,
) -> ForkCompareResult:
    """两个同族会话的对比（只读；typed；workflow compare 差异模型风格）。

    - 族判定：``fork_family_root`` 相等才可比（parent-child 或同源
      siblings）；否则 typed ``fork_family_mismatch``；
    - 决策日志：各侧「分叉后新增条目」—— fork 会话（有 meta）的全部
      自身条目（会话诞生即分叉点，无分叉前历史）；族根侧（无 meta）取
      ts ≥ 对侧 fork created_at（秒级 ts 截断：同秒内的歧义按「算分叉后」
      处理 —— 根侧 cutoff 取对侧 created_at 的**秒截断下界**）；
    - 用量与成本：各侧 totals/cost + cost delta（other − self）；
    - 检查点状态：各侧四态压缩投影。
    """
    session_id = str(session_id or "")
    other_session_id = str(other_session_id or "")
    if not other_session_id or other_session_id == session_id:
        raise SessionForkRefused(
            FORK_REFUSAL_FAMILY_MISMATCH,
            "other session must be a different session id")
    root_a = await fork_family_root(session_id)
    root_b = await fork_family_root(other_session_id)
    if root_a != root_b:
        raise SessionForkRefused(
            FORK_REFUSAL_FAMILY_MISMATCH,
            f"sessions are not in the same fork family ({root_a[:24]!r} "
            f"vs {root_b[:24]!r})")

    meta_a = await _load_fork_meta(session_id) or {}
    meta_b = await _load_fork_meta(other_session_id) or {}
    # 族根侧 cutoff：对侧 fork created_at 的秒截断下界（decision_log ts
    # 为秒级 —— 下界口径把同秒条目保守算作分叉后，不吞新增事实）。
    fork_created_at = float(meta_a.get("created_at") or 0.0) \
        or float(meta_b.get("created_at") or 0.0)
    root_cutoff = _parse_ts(
        datetime.fromtimestamp(fork_created_at, tz=timezone.utc)
        .isoformat(timespec="seconds")
    ) if fork_created_at else 0.0

    async def _side(
        sid: str, meta: Optional[ForkMeta], *, root_cutoff: float,
    ) -> CompareSide:
        matched, scan_ok = _scan_session_decisions(sid)
        if meta:
            # fork 会话：诞生即分叉点 —— 全部自身条目都是「分叉后」。
            post = matched
        else:
            post = [e for e in matched
                    if _parse_ts(e.get("ts")) >= root_cutoff]
        return {
            "total_decisions": len(matched),
            "decisions_after_fork": len(post),
            "recent_after_fork": post[-_COMPARE_MAX_DECISIONS:],
            # review P2-5：扫描 IO 失败分型（与事实 0 区分，不冒充）。
            "decision_log_scan": {
                "available": scan_ok,
                **({} if scan_ok else {"reason_code": "decision_log_unreadable"}),
            },
            "checkpoint": await _checkpoint_state(sid),
            "usage": await _usage_block(db, sid),
            "fork_meta": (
                {
                    "role": "fork",
                    "source_session_id": str(
                        meta.get("source_session_id") or ""),
                    "forked_from_turn": str(
                        meta.get("forked_from_turn") or ""),
                }
                if meta
                else {
                    "role": "family_root",
                    "source_session_id": "",
                    "forked_from_turn": "",
                }
            ),
        }

    side_a = await _side(session_id, meta_a, root_cutoff=root_cutoff)
    side_b = await _side(other_session_id, meta_b, root_cutoff=root_cutoff)

    cost_a = side_a["usage"].get("cost_total_micro_usd")
    cost_b = side_b["usage"].get("cost_total_micro_usd")
    cost_delta = (
        int(cost_b) - int(cost_a)
        if isinstance(cost_a, int) and isinstance(cost_b, int) else None
    )
    return {
        "session_id": session_id,
        "other_session_id": other_session_id,
        "family_root": root_a,
        "sessions": {"self": side_a, "other": side_b},
        "decision_delta": (
            side_b["decisions_after_fork"] - side_a["decisions_after_fork"]
        ),
        "cost_delta_micro_usd": cost_delta,
    }


# ── ADR-0344 WP3：分叉族树读面 ─────────────────────────────────────────────

#: 族树遍历的有界纪律（成员总数 / 上行链深度；索引本身 ≤16 条/会话）。
_FORK_TREE_MAX_MEMBERS = 64
_FORK_TREE_MAX_CHAIN = 32


class ForkTreeNode(TypedDict):
    """分叉族树节点（只读投影；族根的 fork 字段为空值）。"""

    session_id: str
    parent_session_id: str
    forked_from_turn: str
    created_at: Optional[float]
    #: 创建时（fork meta 落账时刻）的恢复结果 —— 事实披露，不重算。
    restore: str
    checkpoint_found: bool
    depth: int


class ForkTreeResult(TypedDict):
    """``GET /chat/sessions/{id}/fork-tree`` 的服务层返回形状。"""

    family_root: str
    members: List[ForkTreeNode]
    #: 成员总数触界截断披露（不静默丢节点）。
    truncated: bool


async def fork_family_tree(
    db: Any,
    *,
    session_id: str,
    user_id: Optional[str],
    owner_token: Optional[str],
) -> ForkTreeResult:
    """分叉族树（只读）：族根 + 逐节点来源 turn / 创建时间 / 恢复结果 / 深度。

    - 族判定沿 fork meta 链上行到无 meta 的会话（环防护 + 链深上限）；
      自族根向下按 fork index BFS（分叉族是树 —— 每个分叉只属于一个
      来源）；成员为「创建时快照」披露（fork meta 的 restore / 检查点
      事实），不重算 revalidate；
    - 只呈现仍存在**且归属调用者**的 Conversation 行（缺席/越权成员
      如实跳过，存在性不泄漏 —— 与 owner 守卫同方向）；可见性只过滤
      成员呈现，**不剪子树**（删除的中间 fork 行仍入队其后代 —— review
      P1-2）；探测异常 never-raise 降级为不可见（单成员 DB 故障不 500）；
    - 成员触 ``_FORK_TREE_MAX_MEMBERS`` 或上行链触
      ``_FORK_TREE_MAX_CHAIN`` 时 ``truncated=True``（不静默丢）；
    - 请求会话兜底：索引断链（父行删除/索引丢失）时仍如实呈现自身
      （端点守卫已证明其可见）。
    """
    session_id = str(session_id or "")

    async def _member_visible(sid: str) -> bool:
        """成员可见性 = 行存在且归属调用者（verify_session_owner 同谓词）。"""
        from fastapi import HTTPException

        from app.services.auth_history_bridge import verify_session_owner

        try:
            await verify_session_owner(
                db, sid, user_id=user_id, owner_token=owner_token)
            return True
        except HTTPException:
            return False
        except Exception:  # noqa: BLE001 — 探测面降级为不可见，绝不 500
            logger.debug("[session-fork] member visibility probe failed "
                         "sid=%s", sid, exc_info=True)
            return False

    # 1) 上行到族根（meta.source_session_id 链；环防护）。
    visited = {session_id}
    current = session_id
    chain_truncated = False
    while current:
        meta = await _load_fork_meta(current) or {}
        parent = str(meta.get("source_session_id") or "")
        if not parent or parent in visited:
            break
        if len(visited) >= _FORK_TREE_MAX_CHAIN:
            # 链深触界：root 为链上中继节点 —— 如实披露 truncated。
            chain_truncated = True
            break
        visited.add(parent)
        current = parent
    root = current or session_id

    # 2) 自族根向下 BFS（fork index = 各会话的分叉子节点账）。
    members: List[ForkTreeNode] = []
    truncated = chain_truncated
    seen: set = {root}
    queue: List[tuple[str, str, int]] = [(root, "", 0)]
    while queue:
        sid, parent, depth = queue.pop(0)
        meta = await _load_fork_meta(sid) if sid != root else None
        entry: ForkTreeNode = {
            "session_id": sid,
            "parent_session_id": parent,
            "forked_from_turn": str((meta or {}).get("forked_from_turn") or ""),
            "created_at": (
                float(meta.get("created_at"))
                if (meta or {}).get("created_at") is not None else None
            ),
            "restore": str((meta or {}).get("restore") or ""),
            "checkpoint_found": bool((meta or {}).get("checkpoint_found")),
            "depth": depth,
        }
        if await _member_visible(sid):
            members.append(entry)
            if len(members) >= _FORK_TREE_MAX_MEMBERS:
                truncated = True
                break
        # 子节点入队不受本节点可见性影响（review P1-2：删除行不剪子树）。
        for child in await _load_fork_index(sid):
            child_sid = str(child.get("fork_session_id") or "")
            if not child_sid or child_sid in seen:
                continue
            seen.add(child_sid)
            queue.append((child_sid, sid, depth + 1))

    # 3) 请求会话兜底（review P1-2）：BFS 经父 index 可达；父行删除或
    #    索引丢失造成断链时仍如实呈现自身（深度按 meta 链计，有界）。
    if session_id and all(m["session_id"] != session_id for m in members):
        self_meta = await _load_fork_meta(session_id) or {}
        chain_depth = 0
        walker = str(self_meta.get("source_session_id") or "")
        guard = 0
        while walker and walker != root and guard < _FORK_TREE_MAX_CHAIN:
            walker_meta = await _load_fork_meta(walker) or {}
            walker = str(walker_meta.get("source_session_id") or "")
            chain_depth += 1
            guard += 1
        if await _member_visible(session_id):
            members.append({
                "session_id": session_id,
                "parent_session_id": str(
                    self_meta.get("source_session_id") or ""),
                "forked_from_turn": str(
                    self_meta.get("forked_from_turn") or ""),
                "created_at": (
                    float(self_meta["created_at"])
                    if self_meta.get("created_at") is not None else None
                ),
                "restore": str(self_meta.get("restore") or ""),
                "checkpoint_found": bool(self_meta.get("checkpoint_found")),
                "depth": chain_depth + 1 if self_meta.get("source_session_id")
                else 0,
            })
    return {
        "family_root": root,
        "members": members,
        "truncated": truncated,
    }


# ── ADR-0347 WP5：分叉族合并（fork-merge） ────────────────────────────────

#: 合并状态 alias（存 target 侧；幂等判重的事实源 —— 三面里唯一没有
#: 既有唯一键的面是决策日志 JSONL，用量行有 DB 唯一键、产物有 registry
#: 幂等 upsert）。
FORK_MERGE_INDEX_ALIAS = "session-fork:merge-index"

#: 合并的有界纪律：单次来源数 / 每来源 digest 记账上限。
_MERGE_MAX_SOURCES = 8
_MERGE_INDEX_MAX_DIGESTS = 512


class MergeSourceReport(TypedDict, total=False):
    """单来源合并报告（有界、typed、不产假值）。"""

    source_session_id: str
    #: 本次调用是否有新条目落地（False = 纯幂等命中）。
    idempotent: bool
    decisions_merged: int
    usage_turns_merged: int
    usage_records_merged: int
    #: 合并行携带的成本合计（micro-USD；来源侧无成本事实 → None）。
    usage_cost_micro_usd_merged: Optional[int]
    artifacts_merged: int
    artifacts_skipped_existing: int
    #: ADR-0351 WP4：产物失败独立分型（逐件 + 聚合计数）；不混入决策条目。
    artifacts_skipped_conflicts: int
    artifacts_failed: List[dict[str, object]]
    artifacts_failure_counts: dict[str, int]
    #: ADR-0355 WP4：血缘诊断自身失败时的降级披露；缺席=诊断完整。
    artifacts_lineage_diagnostics: dict[str, object]
    #: 检查点不合并 —— 对来源检查点的 revalidate 披露（只读，typed 四态）。
    checkpoint_revalidate: dict[str, object]
    #: decision_log 扫描 IO 失败分型（与事实 0 区分，review P2-5 同纪律）。
    decision_log_scan: dict[str, object]


class ForkMergeResult(TypedDict):
    """``POST /chat/sessions/{id}/fork-merge`` 的服务层返回形状。"""

    merged: bool
    session_id: str
    family_root: str
    sources: List[MergeSourceReport]
    totals: dict[str, object]


async def _load_merge_index(target_session_id: str) -> List[dict]:
    """target 侧合并状态（per-source 记账）；缺席/损坏 → []。"""
    try:
        from app.services.session_data import session_data_manager

        ref_id = await session_data_manager.resolve_alias(
            target_session_id, FORK_MERGE_INDEX_ALIAS)
        if ref_id == FORK_MERGE_INDEX_ALIAS:
            return []
        data = await session_data_manager.get(target_session_id, ref_id)
        entries = data.get("merges") if isinstance(data, dict) else None
        return [e for e in entries if isinstance(e, dict)] \
            if isinstance(entries, list) else []
    except Exception:  # noqa: BLE001 — 读面 never-raise
        return []


async def _record_merge_entry(target_session_id: str, entry: dict) -> None:
    """合并状态追加/覆写（per-source 去重 + 裁界；fork index 同款纪律）。

    写路径持 target 的 ``mutation_session_lock``（review P2-10：读-改-写
    与 artifact 账本同一把锁，并发合并不丢 index 条目）。
    """
    from app.services.distributed_lock import mutation_session_lock

    async with mutation_session_lock(
            target_session_id, fail_on_degraded=False):
        entries = await _load_merge_index(target_session_id)
        sid = str(entry.get("source_session_id") or "")
        entries = [e for e in entries
                   if str(e.get("source_session_id") or "") != sid]
        entries.append(entry)
        entries = entries[-_FORK_INDEX_MAX_ENTRIES:]
        ref_id = await _store_put(
            target_session_id, {"merges": entries}, prefix=FORK_REF_PREFIX)
        if ref_id:
            await _alias_set(target_session_id, ref_id, FORK_MERGE_INDEX_ALIAS)


def _decision_digest(entry: DecisionEntry, position: int) -> str:
    """来源决策条目的稳定指纹 =（内容白名单投影， 自身扫描序位置）。

    JSONL append-only → 同一来源的扫描序稳定；位置入指纹使「同秒同工具
    同结果」的真实重复条目不会被幂等误吞（不吞事实）。
    """
    import hashlib

    basis = json.dumps([
        int(position),
        str(entry.get("ts") or ""),
        str(entry.get("tool_chosen") or ""),
        str(entry.get("result_quality") or ""),
        str(entry.get("recovery_action") or ""),
    ], ensure_ascii=False)
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]


def _target_side_source_keys(
    target_session_id: str, source_session_id: str, *, cap: int = 2048,
) -> set[tuple[str, str, str, str]]:
    """target 决策日志里已并入该来源条目的**二级判重键**集（P2-8）。

    一级幂等键是 merge-index 的「内容+位置」指纹；本集是它的裁界兜底：
    index 按 FIFO 裁界（16 来源 / 512 指纹）或读失败（never-raise → []）
    丢掉老指纹时，二级键（原始 ts + 工具 + 结果 + 恢复动作，从 target
    日志里 ``tool_args.fork_merge.source_session_id == source`` 的已并条
    目现场重建）保证重复合并不重复追加。流式扫描、有界 cap。
    """
    from app.services.chat.decision_log_index import indexed_fork_merge_entries

    keys: set[tuple[str, str, str, str]] = set()
    entries, scan_ok, _meta = indexed_fork_merge_entries(
        target_session_id, source_session_id)
    if not scan_ok:
        return keys
    for entry in entries:
        fm = entry.get("fork_merge")
        if not isinstance(fm, dict):
            continue
        keys.add((
            str(fm.get("original_ts") or ""),
            str(entry.get("tool_chosen") or "")[:96],
            str(entry.get("result_quality") or "")[:24],
            str(entry.get("recovery_action") or "")[:48],
        ))
        if len(keys) >= cap:
            break
    return keys


def _merged_turn_id(target_session_id: str, turn_id: str) -> str:
    """合并行的确定性派生 turn id（``mg-<sha256(target|turn)[:16]>``）。

    ``ChatTurnRuntime.turn_id`` 是**全局唯一**列（跨会话不可重复）——
    来源行的 id 归来源会话所有，target 侧复制必须改写。派生**掺入
    target**：同一来源行合并进不同 target 得到不同派生 id（review
    P1-3：全局唯一约束下二次合并不再 IntegrityError）；同一 (target,
    来源行) 重复合并得到同一派生 id（幂等）。真实 id 空间（
    ``turn-<hex>`` / ``oob:`` / ``<uuid>``）不带 ``mg-`` 前缀，反向碰撞
    概率可忽略。
    """
    import hashlib

    basis = f"{target_session_id}|{turn_id}"
    return "mg-" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


async def _merge_usage_rows(
    db: Any, target_session_id: str, source_session_id: str,
) -> tuple[int, int, Optional[int]]:
    """用量与成本台账合并（ChatTurnRuntime + ChatUsageRecord 行复制）。

    幂等键 = 既有 DB 唯一约束：来源行复制时 turn_id 改写为确定性派生
    id（``_merged_turn_id`` —— 全局唯一列约束 + 跨 target 隔离所需），
    target 侧先查已存在的派生 id，只复制缺席行 —— 重复合并不重复计入。
    **``mg-`` 前缀行不再传播**（review P2-7）：来源账本里此前合并进来的
    副本（mg- 行）跳过 —— 链式合并（S→F→T）不会把同一用量事实逐级
    复制多份；事实的原始行仍在原会话，跨分支需要就显式合并那个分支。
    明细行（``(turn_id, call_seq)`` 唯一）随其 turn 同批复制、id 同步
    改写。source 行只读不删（来源会话自己的台账不动）。返回
    (turns_merged, records_merged, cost_micro_usd_merged)。
    """
    from sqlalchemy import select

    from app.models.db_model import ChatTurnRuntime, ChatUsageRecord

    src_turns = (await db.execute(
        select(ChatTurnRuntime)
        .where(ChatTurnRuntime.session_id == source_session_id)
        .order_by(ChatTurnRuntime.created_at.asc(), ChatTurnRuntime.id.asc())
    )).scalars().all()
    # mg- 行是既往合并的副本，不作为「来源事实」再传播（P2-7）。
    src_turns = [r for r in src_turns
                 if not str(r.turn_id or "").startswith("mg-")]
    if not src_turns:
        return 0, 0, None

    derived = {row.turn_id: _merged_turn_id(target_session_id, row.turn_id)
               for row in src_turns}
    existing = set((await db.execute(
        select(ChatTurnRuntime.turn_id)
        .where(ChatTurnRuntime.session_id == target_session_id)
        .where(ChatTurnRuntime.turn_id.in_(list(derived.values())))
    )).scalars().all())

    turns_merged = 0
    cost_merged = 0
    cost_seen = False
    merged_source_ids: List[str] = []
    for row in src_turns:
        new_tid = derived[row.turn_id]
        if new_tid in existing:
            continue
        db.add(ChatTurnRuntime(**{
            c.name: getattr(row, c.name)
            for c in ChatTurnRuntime.__table__.columns
            if c.name not in ("id", "session_id", "turn_id")
        } | {"session_id": target_session_id, "turn_id": new_tid}))
        turns_merged += 1
        merged_source_ids.append(row.turn_id)
        if isinstance(row.cost_total, int):
            cost_merged += int(row.cost_total)
            cost_seen = True

    records_merged = 0
    if merged_source_ids:
        src_records = (await db.execute(
            select(ChatUsageRecord)
            .where(ChatUsageRecord.turn_id.in_(merged_source_ids))
            .order_by(ChatUsageRecord.turn_id.asc(),
                      ChatUsageRecord.call_seq.asc())
        )).scalars().all()
        for row in src_records:
            db.add(ChatUsageRecord(**{
                c.name: getattr(row, c.name)
                for c in ChatUsageRecord.__table__.columns
                if c.name not in ("id", "session_id", "turn_id")
            } | {"session_id": target_session_id,
                 "turn_id": derived[row.turn_id]}))
            records_merged += 1
    await db.flush()
    return (turns_merged, records_merged,
            cost_merged if cost_seen else None)


async def merge_fork_sessions(
    db: Any,
    *,
    session_id: str,
    source_session_ids: List[str],
    user_id: Optional[str],
    owner_token: Optional[str],
) -> ForkMergeResult:
    """分叉族合并（ADR-0347 WP5；typed；幂等）。

    把一个或多个分叉会话在分叉点之后产生的（a）决策日志条目、（b）用量
    与成本台账、（c）登记的产物血缘合并回 target 会话。分叉会话的账自
    诞生即分叉点（fork 会话无分叉前历史），故三面均以来源会话自身账为
    「分叉后」全量。

    冲突策略：
    - **决策日志按时间追加并标注来源**：来源条目按 ts 升序跨来源归并
      追加，``tool_args.fork_merge`` 携带来源会话与原始 ts；幂等 =
      per-source「内容+位置」指纹记账（``session-fork:merge-index``）；
    - **产物以来源登记为准**：条目原样落入 target 账本（status/replaces/
      created_at/inputs 保留），血缘边随落地在 target 图中重建
      （``artifact_registry.merge_session_artifacts``，同 id 幂等跳过）；
    - **续作检查点不合并**：target 保持自己的检查点（契约禁止静默继承
      外部检查点，PI_RUNTIME_CONTRACT §18.2/§21.3 —— 每会话单一 latest
      别名 + 单调 sequence，写入会覆盖 target 自己的续作位置）；对来源
      检查点给出 revalidate 披露（``revalidate_continuation``，只读
      typed 四态，``checkpoint_merged=false`` 显式在场）。

    **两阶段纪律（review P1-2）**：阶段一完成全部来源的存在性/归属/
    分叉/族根校验后才进入阶段二（任何 mutation 与指纹记账）—— 中途
    拒绝不留下「已记账未落账」的指纹，重试不会静默丢决策条目。

    族判定用**真族根**（``_family_root_deep``，meta 链上行，fork-tree
    同口径）—— depth ≥2 的分叉也能合并回族根（review P2-6；fork-compare
    的单跳口径不变）。

    typed 拒绝：来源不存在 / 非本人 → ``verify_session_owner`` 统一 404
    （存在性不泄漏）；非同族（来源无 fork meta 或真族根不等）、来源=
    自身、剥离空白后为空 → ``SessionForkRefused(fork_family_mismatch)``
    → 422。
    """
    target = str(session_id or "")
    # 输入规整：保序去重 + 有界（单次 ≤ 8 来源）；剥离空白后为空 →
    # typed 422（review P3-19：全空白输入不得伪装成空合并 200）。
    seen: set[str] = set()
    ordered: List[str] = []
    for sid in source_session_ids or []:
        sid = str(sid or "").strip()
        if sid and sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    ordered = ordered[:_MERGE_MAX_SOURCES]
    if not ordered:
        raise SessionForkRefused(
            FORK_REFUSAL_FAMILY_MISMATCH,
            "source_session_ids must contain at least one session id")

    from app.services.auth_history_bridge import verify_session_owner

    # ── 阶段一：全部来源校验前置（review P1-2：任何 mutation/指纹记账
    # 都不得先于全部校验 —— 否则中途 404 回滚后，已记账的指纹会让先前
    # 来源的决策条目在重试时被误判「已合并」而静默丢失）。──
    target_root_deep = await _family_root_deep(target)
    validated: List[tuple[str, ForkMeta]] = []
    for src in ordered:
        if src == target:
            raise SessionForkRefused(
                FORK_REFUSAL_FAMILY_MISMATCH,
                "merge source must be a different session")
        # 来源存在性 + 归属（不存在/非本人统一 404，存在性不泄漏）。
        await verify_session_owner(
            db=db, session_id=src,
            user_id=user_id, owner_token=owner_token,
        )
        # 非同族分叉拒绝：来源必须是真实分叉（有 fork meta）且真族根
        # （meta 链上行，fork-tree 同口径）相等。
        meta = await _load_fork_meta(src)
        if not meta:
            raise SessionForkRefused(
                FORK_REFUSAL_FAMILY_MISMATCH,
                f"source {src[:24]!r} is not a fork session")
        if await _family_root_deep(src) != target_root_deep:
            raise SessionForkRefused(
                FORK_REFUSAL_FAMILY_MISMATCH,
                f"source {src[:24]!r} is not in the same fork family")
        validated.append((src, meta))

    target_root = target_root_deep
    reports: List[MergeSourceReport] = []
    totals: dict[str, object] = {
        "decisions": 0, "usage_turns": 0, "usage_records": 0,
        "artifacts": 0,
    }

    pending_decisions: List[tuple[str, DecisionEntry]] = []
    merge_index = {str(e.get("source_session_id") or ""): e
                   for e in await _load_merge_index(target)}

    # ── 阶段二：逐来源合并（校验已全部通过，失败只剩 IO 类可重试面）。──
    for src, _meta in validated:
        state = merge_index.get(src) or {}
        seen_digests = {str(d) for d in (state.get("decision_digests") or [])}
        # 二级判重键（P2-8）：index 裁界/读失败丢老指纹时，target 日志里
        # 已并条目的现场键兜底「重复合并不重复追加」。
        source_keys = _target_side_source_keys(target, src)

        report = MergeSourceReport(source_session_id=src)

        # (b) 用量与成本（DB 唯一键幂等）。
        turns_n, records_n, cost_n = await _merge_usage_rows(db, target, src)
        report["usage_turns_merged"] = turns_n
        report["usage_records_merged"] = records_n
        report["usage_cost_micro_usd_merged"] = cost_n

        # (c) 产物血缘（registry 幂等 upsert，来源登记为准）。
        from app.services.artifact_registry import merge_session_artifacts

        artifact_report = await merge_session_artifacts(target, src)
        report["artifacts_merged"] = int(artifact_report.get("merged") or 0)
        report["artifacts_skipped_existing"] = int(
            artifact_report.get("skipped_existing") or 0)
        # ADR-0351 WP4：产物血缘重建失败独立分型、逐件披露 —— 不混入
        # 决策条目面（decisions_merged/decision_log_scan 保持独立）。
        report["artifacts_skipped_conflicts"] = int(
            artifact_report.get("skipped_conflicts") or 0)
        report["artifacts_failed"] = [
            dict(item) for item in (artifact_report.get("failures") or [])
            if isinstance(item, dict)
        ]
        report["artifacts_failure_counts"] = dict(
            artifact_report.get("failure_counts") or {})
        lineage_diag = artifact_report.get("lineage_diagnostics")
        if isinstance(lineage_diag, dict):
            report["artifacts_lineage_diagnostics"] = dict(lineage_diag)

        # (a) 决策日志：全量扫描（append-only → 扫描序稳定），按 ts 升序
        # 归并追加；新条目以「内容+位置」指纹判重。
        matched, scan_ok = _scan_session_decisions(src)
        report["decision_log_scan"] = {
            "available": scan_ok,
            **({} if scan_ok else {"reason_code": "decision_log_unreadable"}),
        }
        new_digests: List[str] = []
        appended = 0
        for pos, entry in enumerate(matched):
            digest = _decision_digest(entry, pos)
            if digest in seen_digests:
                continue
            # 二级键（P2-8）：内容已在 target 日志（一级指纹被裁界/读失败
            # 丢失）→ 只补记账，不重追加 —— 幂等不重复计入。
            secondary = (
                str(entry.get("ts") or ""),
                str(entry.get("tool_chosen") or "")[:96],
                str(entry.get("result_quality") or "")[:24],
                str(entry.get("recovery_action") or "")[:48],
            )
            new_digests.append(digest)
            if secondary in source_keys:
                continue
            pending_decisions.append((src, entry))
            appended += 1
        report["decisions_merged"] = appended

        # 检查点披露（只读 revalidate；绝不写入 target）。
        try:
            from app.services.chat.continuation_checkpoint import (
                revalidate_continuation,
            )

            reval = await revalidate_continuation(src)
            report["checkpoint_revalidate"] = {
                "status": str(reval.get("status") or "absent"),
                **({"map_verdict": str(reval["map_verdict"])}
                   if reval.get("map_verdict") else {}),
                **({"reason_code": str(reval["reason_code"])}
                   if reval.get("reason_code") else {}),
                "checkpoint_merged": False,
            }
        except Exception as exc:  # noqa: BLE001 — typed 降级，不产假值
            report["checkpoint_revalidate"] = {
                "status": "blocked",
                "reason_code": type(exc).__name__[:40],
                "checkpoint_merged": False,
            }

        report["idempotent"] = bool(
            turns_n == 0
            and report["artifacts_merged"] == 0
            and not appended
        )

        # 合并状态记账（幂等事实源 = 决策指纹集；其余两面的幂等键在
        # DB 唯一约束 / registry 同 id 跳过，状态里的计数只作披露）。
        await _record_merge_entry(target, {
            "source_session_id": src,
            "merged_at": time.time(),
            "decision_digests": (
                list(seen_digests) + new_digests
            )[-_MERGE_INDEX_MAX_DIGESTS:],
            "last_usage_turns_merged": turns_n,
            "last_artifacts_merged": report["artifacts_merged"],
            "last_artifact_failures": len(report["artifacts_failed"]),
        })

        totals["decisions"] = int(totals["decisions"]) + appended
        totals["usage_turns"] = int(totals["usage_turns"]) + turns_n
        totals["usage_records"] = (
            int(totals["usage_records"]) + records_n)
        totals["artifacts"] = (
            int(totals["artifacts"]) + report["artifacts_merged"])
        reports.append(report)

    # 决策日志按 ts 升序跨来源归并追加（标注来源会话与原始 ts）。
    pending_decisions.sort(key=lambda item: _parse_ts(item[1].get("ts")))
    if pending_decisions:
        from app.services.chat.decision_log import (
            ToolDecisionRecord,
            log_tool_decision,
        )

        for src, entry in pending_decisions:
            log_tool_decision(ToolDecisionRecord(
                session_id=target, round=0,
                user_message="",  # 自由文本零携带（投影纪律）
                active_domains=[], from_plan=False, subset_size=0,
                total_tools=0,
                tool_chosen=str(entry.get("tool_chosen") or "")[:96],
                tool_args={"fork_merge": {
                    "source_session_id": src,
                    "original_ts": str(entry.get("ts") or ""),
                }},
                result_quality=str(entry.get("result_quality") or "ok")[:24],
                plan_step_matched=None,
                failure_class=None,
                recovery_action=(
                    str(entry.get("recovery_action"))[:48]
                    if entry.get("recovery_action") else None),
            ))

    # 合并事件本身进 target 决策日志（session_forked 同款先例）。
    if any(not r.get("idempotent", True) for r in reports):
        try:
            from app.services.chat.decision_log import (
                ToolDecisionRecord,
                log_tool_decision,
            )

            log_tool_decision(ToolDecisionRecord(
                session_id=target, round=0,
                user_message="(fork family merge)",
                active_domains=[], from_plan=False, subset_size=0,
                total_tools=0,
                tool_chosen="fork-merge",
                tool_args={"fork_merge": {
                    "sources": [r["source_session_id"] for r in reports],
                    "decisions": totals["decisions"],
                    "usage_turns": totals["usage_turns"],
                    "artifacts": totals["artifacts"],
                    "checkpoints_merged": False,
                }},
                result_quality="ok", plan_step_matched=None,
                failure_class=None, recovery_action="session_merged",
            ))
        except Exception:  # noqa: BLE001 — 披露绝不反压合并主流程
            logger.warning("[session-fork] merge decision_log write failed",
                           exc_info=True)

    # 用量行复制在此提交（fork_session_from_turn 同款：mutating 服务层
    # 显式 commit —— get_async_db 不代提交）。
    await db.commit()
    return {
        "merged": True,
        "session_id": target,
        "family_root": target_root,
        "sources": reports,
        "totals": totals,
    }
