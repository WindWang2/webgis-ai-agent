"""GOAL-20261129-01 WP2 — 版本化续作检查点（continuation checkpoint）。

在既有权威之上做**单一版本化投影**（不另造 journal，不复制载荷）：

- turn journal（receipts / unsettled 分类）、SessionPlan envelope（目标/步骤）、
  MapSpec 现值（revision / 用户锁）、``recovery_summary``（失效 refs /
  durable jobs）、``durable_context.recovery_state``（source fingerprints /
  循环预算）——各自仍是唯一事实源；本模块只冻结「settled turn 时刻」的
  续作位置并呈现四态任务视图。
- 不持久化完整 prompt / 思维文本 / 凭据（固定词表构造 +
  ``FORBIDDEN_PROJECTION_KEYS`` 泄漏面断言）。
- 确定性排序、每数组有界、内容指纹（复用 ``content_fingerprint`` 单一实现，
  挥发键不参与）、schema 版本兼容（未来版本 typed 呈现，绝不按 v1 猜）。
- 存储：``session_data_manager`` alias（``continuation-checkpoint:latest``
  最新指针 + ADR-0344 起逐 turn 别名 ``continuation-checkpoint:<turn_id>``
  （每会话保留最近 8 个），prefix ``continuation``）——kernel checkpoint
  ring 同款既有持久资源；
  存储不可用 → typed ``blocked``（fail closed），inspect 绝不抛出冒充。
- inspect 是**只读**投影：已完成 / 待执行 / 需重新验证 / 无法恢复 +
  候选下一步；歧义呈有限选项，绝不自动执行副作用操作（工具执行唯一
  入口仍是 ToolRegistry / ToolDispatchService）。

WP3 挂点：``compaction`` 字段（压缩事实由 compaction 事件消费方回填）；
WP4 消费：``inspect`` 的再验证 verdict 词表
``unchanged / rebind_required / stale / revoked / unknown``。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from app.services.chat.context_projections import content_fingerprint

logger = logging.getLogger(__name__)

CHECKPOINT_SCHEMA = "gis.continuation_checkpoint.v1"
CHECKPOINT_VERSION = 1
CHECKPOINT_PREFIX = "continuation"
CHECKPOINT_ALIAS = "continuation-checkpoint:latest"

# ── ADR-0344 WP1：逐 turn 检查点保留 ────────────────────────────────────────
#: 逐 turn 别名 = ``continuation-checkpoint:<turn_id>``（latest 指针语义
#: 不变；分叉因此能拿到任意保留期内 turn 的真实恢复点）。
CHECKPOINT_TURN_ALIAS_PREFIX = "continuation-checkpoint:"
#: 逐 turn 保留索引（记录写入顺序，承载「保留最近 N 个」的清理判定）。
CHECKPOINT_INDEX_ALIAS = "continuation-checkpoint:index"
#: 每会话保留最近 8 个逐 turn 检查点（写入第 9 个时清理最早的别名与 ref）。
MAX_RETAINED_TURN_CHECKPOINTS = 8
#: 别名空间保留字：turn_id 命中时不落逐 turn 别名（避免与 latest/index
#: 别名碰撞；生产 turn_id 形如 ``turn-<hex12>``，此守卫只对异常输入生效）。
_TURN_ALIAS_RESERVED = ("latest", "index")

#: 有界纪律（goal §6 WP2：确定性排序、大小上限）。
MAX_GOAL_TEXT = 480
MAX_STEP_ENTRIES = 16
MAX_REFS = 16
MAX_RECEIPTS = 16
MAX_JOBS = 8
MAX_LOCKED_LAYERS = 8
MAX_CANDIDATES = 5
#: 每条步骤 goal/摘要的有界截断（对齐 PlanStep.goal ≤300）。
MAX_STEP_TEXT = 300

#: 泄漏面封闭词表（构造即排除；测试断言永不出现）。
FORBIDDEN_PROJECTION_KEYS = (
    "llm_raw_context", "messages", "prompt", "api_key", "secret",
    "password", "credential", "tool_payload", "thinking",
)

#: WP4 再验证 verdict 封闭词表。
REVALIDATION_VERDICTS = (
    "unchanged", "rebind_required", "stale", "revoked", "unknown",
)

# ── ADR-0335 WP3：fork/tree 恢复加载 Checkpoint 接缝 ────────────────────────
#: restore 动词闭合词表（``restore_continuation`` 的 ``restore`` 键）。
RESTORE_OUTCOMES = ("resumed", "requires_replan", "absent", "blocked")
#: vendor tree 恢复不支持的 typed reason_code（事实披露，非能力缺陷：
#: worker 以 ``--no-session`` spawn —— pi_rpc_client.VENDOR_RPC_BASE_FLAGS）。
TREE_RESTORE_UNSUPPORTED = "tree_restore_unsupported"
#: #2390 M1 的历史 residual 值（ADR-0335；ADR-0337 三入口接线后清偿——
#: 保留常量供测试/文档对照，生产面不再产出）。
HOST_FORK_UNWIRED = "host_fork_unwired"
#: ADR-0337 WP3：宿主恢复入口已接线（产品入口清单——事实披露，单一来源：
#: residual 快照与 restore_continuation 返回块共用，doctor/工具/HTTP 各面
#: 不各说各话）；ADR-0342 WP3：会话分叉 HTTP 产品入口入列（第 4 入口）。
HOST_FORK_ENTRIES = (
    "tool_action:webgis_continuation_inspect:action=restore",
    "runtime:GET /chat/sessions/{id}/runtime?restore=1&source=",
    "panel:ContinuationPanel restore action",
    "http:POST /chat/sessions/{id}/fork",
)
_HOST_FORK_WIRED_NOTE = (
    "host restore entries wired (tool action / runtime param / panel); "
    "restore remains read-only disclosure — vendor tree capability still "
    "governed by the --no-session probe"
)
#: 恢复不继承 alias 的披露句（alias_note 固定文案）。
_RESTORE_ALIAS_NOTE = (
    "target does not inherit source checkpoint alias; first settle rebuilds "
    "it via refresh_after_settle from sequence=1"
)

#: 挥发键——不参与内容指纹（时间戳），其余任何事实变化都改变指纹。
_VOLATILE_KEYS = ("fingerprint", "created_at")

_JOB_TERMINAL_STATUSES = frozenset({
    "completed", "succeeded", "failed", "cancelled", "aborted", "done",
})


async def _load_plan(session_id: str, store: Any = None) -> Any:
    """SessionPlan envelope 读取（薄间接层：测试 monkeypatch 面）。"""
    from app.services.session_plan import load_session_plan

    return await load_session_plan(session_id, store=store)


def _bound_text(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _invalidate_session_l1(session_id: str) -> None:
    """关键跨进程读前丢弃进程内 L1 缓存（不阻断主路径）。"""
    try:
        from app.services.session_data import session_data_manager

        invalidate = getattr(session_data_manager, "invalidate_local_cache", None)
        if callable(invalidate):
            invalidate(session_id)
    except Exception:  # noqa: BLE001 — L1 失效尽力而为
        pass


async def _mapspec_facts(session_id: str) -> dict[str, object]:
    """MapSpec 现值的只读事实（revision / 用户锁；缺席如实）。"""
    facts: dict[str, object] = {"revision": None, "user_locks": {}}
    try:
        from app.services.mapspec.store import mapspec_store_instance

        spec = await mapspec_store_instance.get_mapspec(session_id)
    except Exception:  # noqa: BLE001 — 检查点是增值投影，绝不阻断
        spec = None
    if isinstance(spec, dict):
        facts["revision"] = spec.get("revision")
        workbench = spec.get("workbench")
        locked = workbench.get("lockedLayerIds", []) if isinstance(workbench, dict) else []
        facts["user_locks"] = {
            "locked_layers": [str(x) for x in locked][:MAX_LOCKED_LAYERS],
        }
    return facts


async def _summary_facts(session_id: str) -> dict[str, object]:
    """recovery_summary 权威投影复用（失效 refs / durable jobs / 约束）。

    ``build_recovery_summary`` 本身 best-effort、绝不抛；异常时字段留空。
    """
    facts: dict[str, object] = {
        "invalid_source_refs": [], "durable_jobs": [], "user_constraints": {},
    }
    try:
        from app.services.chat.recovery_summary import build_recovery_summary

        summary = await build_recovery_summary(session_id)
    except Exception:  # noqa: BLE001
        return facts
    if not isinstance(summary, dict) or summary.get("status") != "ok":
        return facts
    facts["invalid_source_refs"] = list(summary.get("invalid_source_refs") or [])
    facts["durable_jobs"] = list(summary.get("durable_jobs") or [])
    constraints = summary.get("user_constraints")
    if isinstance(constraints, dict):
        facts["user_constraints"] = constraints
    return facts


async def _durable_facts(session_id: str, refs: Optional[List[dict[str, object]]]) -> dict[str, object]:
    """durable_context.recovery_state 的 fingerprints / 循环预算。"""
    out: dict[str, object] = {"refs": [], "budget": {}}
    if refs is not None:
        out["refs"] = list(refs)[:MAX_REFS]
        return out
    try:
        from app.services.gis_harness.durable_context import load_recovery_state

        state = await load_recovery_state(session_id)
    except Exception:  # noqa: BLE001
        return out
    if not isinstance(state, dict) or state.get("_unavailable"):
        return out
    fps = state.get("source_fingerprints")
    if isinstance(fps, list):
        out["refs"] = [
            {"ref": str(e.get("ref") or ""), "fingerprint": str(e.get("fingerprint") or "")}
            for e in fps[:MAX_REFS] if isinstance(e, dict)
        ]
    loops = state.get("loops")
    if isinstance(loops, dict):
        out["budget"] = dict(loops)
    return out


async def _journal_facts(session_id: str, *, turn_id: str) -> dict[str, object]:
    """turn journal 尾部事实：settled receipts + 未终局悬挂分类。"""
    out: dict[str, object] = {"receipts": [], "unsettled": []}
    try:
        from app.services.turn_journal.ledger import TurnEventLedger

        ledger = TurnEventLedger()
        # R1 P1-3：尾读（latest_first=True 先取最新 64 行再反转为因果序）
        # —— 头读会在 >64 行的长任务会话里永远冻结最老 receipts。
        events = await ledger.list_events(
            session_id, limit=64, latest_first=True)
    except Exception:  # noqa: BLE001 — 无 DB / 账本关闭时诚实留空
        return out
    if not events:
        return out
    from app.services.turn_journal.ledger import TERMINAL_TURN_KIND

    by_turn: Dict[str, List[dict[str, object]]] = {}
    for event in events:
        by_turn.setdefault(str(event.get("turn_id") or ""), []).append(event)
    for t_id, rows in by_turn.items():
        terminal = any(e.get("kind") == TERMINAL_TURN_KIND for e in rows)
        if not terminal or not t_id:
            continue
        # settled turn：只冻结 receipt 事实（tool 终态 + mutation 回执）。
        for e in rows:
            kind = e.get("kind")
            if kind in ("tool_succeeded", "tool_failed", "map_mutated"):
                detail = e.get("detail") or {}
                out["receipts"].append({
                    "kind": str(kind),
                    "tool": str(detail.get("tool") or ""),
                    "tool_call_id": str(e.get("causal_id") or ""),
                    "turn_id": t_id,
                    "ok": kind != "tool_failed",
                })
    # 保持账本因果序（事件列表本身按 id 升序返回；turn_id 是随机串，
    # 字典序与时间无关——按其排序取"尾 16"是 R1 P1-3 指出的错误语义）。
    out["receipts"] = out["receipts"][-MAX_RECEIPTS:]
    # 未终局 turn：悬挂步骤分类（resume.py 保守词表）——待执行面。
    # build_recovery_plan_sync 是同步 DB 读，to_thread 包裹（resume.py 同款）。
    try:
        from app.services.turn_journal.resume import build_recovery_plan_sync
        import asyncio

        plan = await asyncio.to_thread(build_recovery_plan_sync, ledger, session_id)
        for hang_turn in plan.get("unsettled_turns", []):
            for hang in hang_turn.get("hanging_steps", []):
                out["unsettled"].append({
                    "step_id": hang.get("step_id") or "",
                    "tool": hang.get("tool") or "",
                    "classification": hang.get("classification") or "",
                    "reason": hang.get("reason") or "",
                })
    except Exception:  # noqa: BLE001
        pass
    out["unsettled"] = out["unsettled"][:MAX_STEP_ENTRIES]
    # GOAL-20261201-01（WP06/WP07）：组合执行事实（只读投影；从既有
    # tool_* 事件按 vendor 嵌套 id 约定重建，不落第二账本）。只有真实嵌套
    # 活动（子调用/嵌套拒绝）才携带；下一 turn 的续作上下文据此知道上次
    # 组合做过什么、哪些子步骤失败可补做。
    try:
        from app.services.chat.pi_composition.journal_projection import (
            composition_summary_from_events,
        )

        target_turn = str(turn_id or "")
        rows = by_turn.get(target_turn) if target_turn else None
        if rows is None:
            for t_id, turn_rows in reversed(list(by_turn.items())):
                if any(
                    str(e.get("kind") or "") in ("tool_started", "tool_succeeded", "tool_failed")
                    for e in turn_rows
                ):
                    rows = turn_rows
                    break
        if rows:
            comp = composition_summary_from_events(rows)
            if comp.get("nested_calls") or comp.get("nested_rejected"):
                out["composition"] = comp
    except Exception:  # noqa: BLE001 — 投影是增值，绝不阻断 checkpoint
        pass
    return out


def _plan_step_facts(plan: Any) -> dict[str, object]:
    """envelope 步骤 → completed / pending（含状态原因，计划序确定性）。"""
    completed: List[dict[str, object]] = []
    pending: List[dict[str, object]] = []
    for step in getattr(plan, "steps", None) or []:
        status = str(getattr(step, "status", "") or "")
        goal = _bound_text(getattr(step, "goal", ""), MAX_STEP_TEXT)
        if status == "succeeded":
            latest = step.latest_evidence()
            completed.append({
                "step_id": str(getattr(step, "id", "") or ""),
                "goal": goal,
                "evidence_ref": str(getattr(latest, "ref", "") or "") if latest else "",
            })
        elif status in ("pending", "running", "failed", "cancelled", "skipped"):
            reason = {
                "pending": "awaiting execution",
                "running": "in flight at checkpoint (unsettled)",
                "failed": "failed — needs repair or replan",
                "cancelled": "cancelled by user or system",
                "skipped": "skipped — confirm still required",
            }.get(status, "unknown status")
            latest = step.latest_evidence()
            if latest is not None and getattr(latest, "error", ""):
                reason = _bound_text(latest.error, 200)
            pending.append({
                "step_id": str(getattr(step, "id", "") or ""),
                "goal": goal,
                "status": status,
                "reason": reason,
            })
        if len(completed) >= MAX_STEP_ENTRIES and len(pending) >= MAX_STEP_ENTRIES:
            break
    return {
        "completed": completed[:MAX_STEP_ENTRIES],
        "pending": pending[:MAX_STEP_ENTRIES],
    }


def _build_payload(
    *,
    session_id: str,
    sequence: int,
    plan: Any,
    mapspec: dict[str, object],
    summary: dict[str, object],
    durable: dict[str, object],
    journal: dict[str, object],
    turn_id: str,
    source: str,
    compaction: Optional[dict[str, object]],
    usage: Optional[dict[str, object]] = None,
) -> dict[str, object]:
    goal_text = _bound_text(getattr(plan, "user_goal", "") if plan else "", MAX_GOAL_TEXT)
    steps = _plan_step_facts(plan) if plan is not None else {"completed": [], "pending": []}
    payload: dict[str, object] = {
        "v": CHECKPOINT_VERSION,
        "schema": CHECKPOINT_SCHEMA,
        "session_id": session_id,
        "sequence": int(sequence),
        "checkpoint_id": "",
        "task": {
            "goal_text": goal_text,
            "goal_source": "plan" if goal_text else "unknown",
            "turn_id": str(turn_id or ""),
        },
        "completed": steps["completed"],
        "pending": steps["pending"],
        "mapspec": {"revision": mapspec.get("revision")},
        "refs": sorted(
            durable.get("refs", []),
            key=lambda r: str(r.get("ref") or ""),
        )[:MAX_REFS],
        "receipts": journal.get("receipts", [])[:MAX_RECEIPTS],
        "unsettled": journal.get("unsettled", []),
        # GOAL-20261201-01：组合事实（加性可选键；无嵌套活动时缺席）。
        **({"composition": journal["composition"]} if journal.get("composition") else {}),
        "user_locks": {
            "locked_layers": mapspec.get("user_locks", {}).get("locked_layers", []),
            **{
                k: summary.get("user_constraints", {}).get(k)
                for k in ("hidden_layers", "label_overrides", "active_frame")
                if summary.get("user_constraints", {}).get(k) is not None
            },
        },
        "jobs": [
            {"id": str(j.get("id") or ""), "status": str(j.get("status") or "")}
            for j in summary.get("durable_jobs", [])[:MAX_JOBS]
        ],
        "invalid_source_refs": summary.get("invalid_source_refs", [])[:MAX_REFS],
        "budget": durable.get("budget", {}),
        "compaction": compaction or {},
        # ADR-0326（goal P5 WP3）：最近一次扩展用量事实（闭合词表，加性可选
        # 键；无用量记录时缺席）—— 与 compaction 同款向前携带。
        **({"usage": usage} if usage else {}),
        "source": str(source or "settle"),
        "created_at": time.time(),
        "fingerprint": "",
    }
    revision = payload["mapspec"]["revision"]
    payload["checkpoint_id"] = (
        f"cc-{session_id[:12]}-c{sequence}-r{revision if revision is not None else 0}"
    )
    fingerprint_input = {
        k: v for k, v in payload.items() if k not in _VOLATILE_KEYS
    }
    payload["fingerprint"] = content_fingerprint(fingerprint_input)
    return payload


async def build_continuation_checkpoint(
    session_id: str,
    *,
    turn_id: str = "",
    source: str = "settle",
    refs: Optional[List[dict[str, object]]] = None,
    compaction: Optional[dict[str, object]] = None,
    usage: Optional[dict[str, object]] = None,
    store: Any = None,
) -> dict[str, object]:
    """冻结当前续作位置（只读权威 + 投影；绝不写权威）。"""
    _invalidate_session_l1(session_id)
    plan = await _load_plan(session_id, store=store)
    mapspec = await _mapspec_facts(session_id)
    summary = await _summary_facts(session_id)
    durable = await _durable_facts(session_id, refs)
    journal = await _journal_facts(session_id, turn_id=turn_id)
    previous = await load_continuation_checkpoint(session_id, store=store)
    sequence = 1
    # compaction 事实向前携带：mid-turn compaction 事件消费（source=
    # compaction）落账后，同 turn 的 settle 刷新（source=settle，无新压缩
    # 事实）不得把它抹掉 —— 压缩记录是会话级「最近一次压缩」事实，向前
    # 携带到被下一次真实压缩替换为止。
    carried_compaction = compaction
    if carried_compaction is None and isinstance(previous, dict) \
            and not previous.get("_unknown_version") \
            and not previous.get("_unavailable"):
        prev_comp = previous.get("compaction")
        if isinstance(prev_comp, dict) and prev_comp:
            carried_compaction = prev_comp
    # usage 事实向前携带（ADR-0326）：与 compaction 同语义 —— 会话级
    # 「最近一次带外用量」，向前携带到被下一次真实用量替换为止。
    carried_usage = usage
    if carried_usage is None and isinstance(previous, dict) \
            and not previous.get("_unknown_version") \
            and not previous.get("_unavailable"):
        prev_usage = previous.get("usage")
        if isinstance(prev_usage, dict) and prev_usage:
            carried_usage = prev_usage
    if isinstance(previous, dict) and not previous.get("_unknown_version") \
            and not previous.get("_unavailable"):
        try:
            sequence = int(previous.get("sequence") or 0) + 1
        except (TypeError, ValueError):
            sequence = 1
    return _build_payload(
        session_id=session_id,
        sequence=sequence,
        plan=plan,
        mapspec=mapspec,
        summary=summary,
        durable=durable,
        journal=journal,
        turn_id=turn_id,
        source=source,
        compaction=carried_compaction,
        usage=carried_usage,
    )


def turn_checkpoint_alias(turn_id: str) -> str:
    """逐 turn 检查点别名（ADR-0344 WP1）：``continuation-checkpoint:<turn_id>``。"""
    return f"{CHECKPOINT_TURN_ALIAS_PREFIX}{turn_id or ''}"


async def _load_turn_checkpoint_index(
    session_id: str,
    *,
    store: Any = None,
) -> List[str]:
    """逐 turn 保留索引读取（写入顺序；缺席/损坏 → []，never-raise）。"""
    alias = CHECKPOINT_INDEX_ALIAS
    try:
        backend = store if store is not None else _default_store()
        ref_id = await backend.resolve_alias(session_id, alias)
        if ref_id == alias:
            return []
        data = await backend.get(session_id, ref_id)
    except Exception:  # noqa: BLE001 — 索引是清理判定的增值面，读失败不阻断
        return []
    entries = data.get("turn_ids") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    seen: List[str] = []
    for e in entries:
        t = str(e or "")
        if t and t not in seen:
            seen.append(t)
    return seen


async def _save_turn_checkpoint_index(
    session_id: str,
    turn_ids: List[str],
    *,
    store: Any = None,
) -> None:
    """逐 turn 保留索引写入（新 ref + alias 覆盖；增值面，never-raise）。"""
    try:
        backend = store if store is not None else _default_store()
        ref_id = await backend.store(
            session_id,
            {"turn_ids": [str(t) for t in turn_ids[:MAX_RETAINED_TURN_CHECKPOINTS]]},
            prefix=CHECKPOINT_PREFIX,
        )
        await backend.set_alias(session_id, ref_id, CHECKPOINT_INDEX_ALIAS)
    except Exception:  # noqa: BLE001 — 索引写失败只留日志（下轮写入重建）
        logger.warning(
            "[continuation-checkpoint] turn index save failed session=%s",
            session_id, exc_info=True,
        )


async def _evict_turn_checkpoint(
    session_id: str,
    turn_id: str,
    *,
    store: Any = None,
) -> None:
    """清理超限的逐 turn 检查点：删 ref（生产后端同款 delete_ref 纪律会
    连带删除指向它的全部别名）。后端缺 delete_ref（旧替身）→ 降级为仅
    从索引摘除（别名残留由 LRU/悬空自愈兜底）。never-raise。"""
    try:
        backend = store if store is not None else _default_store()
        alias = turn_checkpoint_alias(turn_id)
        ref_id = await backend.resolve_alias(session_id, alias)
        if ref_id == alias:
            return
        delete = getattr(backend, "delete_ref", None)
        if callable(delete):
            await delete(session_id, ref_id)
    except Exception:  # noqa: BLE001 — 清理是增值面，绝不阻断写入主路径
        logger.debug(
            "[continuation-checkpoint] turn checkpoint evict failed "
            "session=%s turn=%s", session_id, turn_id, exc_info=True,
        )


async def save_turn_checkpoint_alias(
    session_id: str,
    checkpoint: dict[str, object],
    *,
    store: Any = None,
) -> bool:
    """逐 turn 别名写入 + 保留上限清理（ADR-0344 WP1；增值绝不阻断）。

    - ``task.turn_id`` 为空或命中别名保留字（latest/index）→ 不落逐 turn
      别名（返回 False，latest 写入不受影响）；
    - 载荷以**独立新 ref** 存储（latest 别名走原地覆写，共享 ref 会让
      覆写抹掉历史序列 —— 保留语义的物理前提）；
    - 保留索引按写入顺序记账（同 turn 重存不改顺序，只重指别名）；
      超过 ``MAX_RETAINED_TURN_CHECKPOINTS`` 时从最旧端清理别名与 ref。
    """
    turn_id = str((checkpoint.get("task") or {}).get("turn_id") or "") \
        if isinstance(checkpoint, dict) else ""
    if not turn_id or turn_id in _TURN_ALIAS_RESERVED:
        return False
    try:
        backend = store if store is not None else _default_store()
        ref_id = await backend.store(
            session_id, checkpoint, prefix=CHECKPOINT_PREFIX)
        await backend.set_alias(
            session_id, ref_id, turn_checkpoint_alias(turn_id))
        index = await _load_turn_checkpoint_index(session_id, store=backend)
        if turn_id not in index:
            index.append(turn_id)
        while len(index) > MAX_RETAINED_TURN_CHECKPOINTS:
            evicted = index.pop(0)
            await _evict_turn_checkpoint(session_id, evicted, store=backend)
        await _save_turn_checkpoint_index(session_id, index, store=backend)
        return True
    except Exception:  # noqa: BLE001 — 检查点是增值，绝不阻断 turn
        logger.warning(
            "[continuation-checkpoint] turn alias save failed session=%s "
            "turn=%s", session_id, turn_id, exc_info=True,
        )
        return False


async def save_continuation_checkpoint(
    session_id: str,
    checkpoint: dict[str, object],
    *,
    store: Any = None,
) -> bool:
    """alias 最新指针写入（kernel ring 同款既有资源；增值绝不阻断）。"""
    if not isinstance(checkpoint, dict) or \
            checkpoint.get("schema") != CHECKPOINT_SCHEMA:
        return False
    try:
        backend = store if store is not None else _default_store()
        ref_id = await backend.resolve_alias(session_id, CHECKPOINT_ALIAS)
        if ref_id != CHECKPOINT_ALIAS:
            if not await backend.overwrite(session_id, ref_id, checkpoint):
                new_ref = await backend.store(
                    session_id, checkpoint, prefix=CHECKPOINT_PREFIX)
                await backend.set_alias(session_id, new_ref, CHECKPOINT_ALIAS)
        else:
            new_ref = await backend.store(
                session_id, checkpoint, prefix=CHECKPOINT_PREFIX)
            await backend.set_alias(session_id, new_ref, CHECKPOINT_ALIAS)
        # ADR-0344 WP1：latest 指针语义不变；同载荷另落逐 turn 别名
        # （独立 ref，保留最近 8 个；失败只留日志，不影响 latest 写入）。
        await save_turn_checkpoint_alias(session_id, checkpoint, store=backend)
        return True
    except Exception:  # noqa: BLE001 — 检查点是增值，绝不阻断 turn
        logger.warning(
            "[continuation-checkpoint] save failed session=%s", session_id,
            exc_info=True,
        )
        return False


async def load_continuation_checkpoint(
    session_id: str,
    *,
    store: Any = None,
) -> Optional[dict[str, object]]:
    """读最新检查点；typed 三态：v1 投影 / unknown_version / unavailable。"""
    try:
        backend = store if store is not None else _default_store()
        ref_id = await backend.resolve_alias(session_id, CHECKPOINT_ALIAS)
        if ref_id == CHECKPOINT_ALIAS:
            return None
        data = await backend.get(session_id, ref_id)
    except Exception:  # noqa: BLE001 — fail closed（typed），不冒充缺席
        logger.warning(
            "[continuation-checkpoint] load failed session=%s", session_id,
            exc_info=True,
        )
        return {"_unavailable": True, "reason_code": "store_unavailable"}
    if not isinstance(data, dict):
        return None
    if data.get("schema") != CHECKPOINT_SCHEMA or data.get("v") != CHECKPOINT_VERSION:
        return {
            "_unknown_version": True,
            "schema": data.get("schema"),
            "v": data.get("v"),
        }
    return data


async def inspect_continuation(
    session_id: str,
    *,
    store: Any = None,
) -> dict[str, object]:
    """四态任务位置视图（只读；歧义呈有限选项，绝不执行副作用）。"""
    checkpoint = await load_continuation_checkpoint(session_id, store=store)
    if checkpoint is None:
        return {"status": "absent", "session_id": session_id}
    if checkpoint.get("_unavailable"):
        return {
            "status": "blocked",
            "reason_code": "store_unavailable",
            "session_id": session_id,
        }
    if checkpoint.get("_unknown_version"):
        return {
            "status": "blocked",
            "reason_code": "unknown_checkpoint_version",
            "schema": checkpoint.get("schema"),
            "session_id": session_id,
        }

    completed = list(checkpoint.get("completed") or [])
    pending = list(checkpoint.get("pending") or [])
    needs_revalidation: List[dict[str, object]] = []
    for entry in checkpoint.get("refs", [])[:MAX_REFS]:
        verdict = await _revalidate_ref_full(session_id, entry)
        if verdict != "unchanged":
            needs_revalidation.append({
                "ref": entry.get("ref") or "",
                "verdict": verdict,
            })
    unrecoverable: List[dict[str, object]] = []
    plan = await _load_plan(session_id, store=store)
    if plan is None:
        unrecoverable.append({
            "authority": "session_plan",
            "reason": "plan envelope absent — goal/steps cannot resume",
        })
    candidates = [
        {
            "step_id": p.get("step_id") or "",
            "goal": p.get("goal") or "",
            "suggestion": "resume" if p.get("status") in ("pending", "running")
            else "replan",
            "reason": p.get("reason") or "",
        }
        for p in pending[:MAX_CANDIDATES]
    ]
    return {
        "status": "ok",
        "session_id": session_id,
        "checkpoint_id": checkpoint.get("checkpoint_id") or "",
        "fingerprint": checkpoint.get("fingerprint") or "",
        "sequence": checkpoint.get("sequence"),
        # ADR-0342 WP3：检查点定位的 turn（分叉动作的事实源；加性可选键，
        # 检查点 payload 的 task.turn_id 同源投影）。
        "turn_id": str((checkpoint.get("task") or {}).get("turn_id") or ""),
        "compaction": checkpoint.get("compaction") or {},
        # ADR-0326（goal P5 WP3）：最近一次带外用量事实（无记录 → 空字典，
        # runtime 投影层按能力快照区分 unavailable/no_usage_observed）。
        "usage": checkpoint.get("usage") or {},
        "task_position": {
            "completed": completed,
            "pending": pending,
            "needs_revalidation": needs_revalidation,
            "unrecoverable": unrecoverable,
        },
        "next_step_candidates": candidates,
    }


async def _revalidate_ref_full(session_id: str, entry: dict[str, object]) -> str:
    """单 ref 全量再验证（WP4 词表；verify-not-assume——无证据只判 unknown）。

    - ``session_data_manager.has`` 为 False → ``stale``（引用对象已不在）；
    - liveness 面异常/不可用 → ``unknown``（绝不猜 live）；

    指纹语义（R1 P1-1 修正，与**两条真实生产链**同源）：

    - ingest 链（``data_ingest/pipeline.py`` → ``context_bridge`` →
      ``recovery_state.source_fingerprints``）存的是
      ``compute_payload_fingerprint`` 的 **32-hex 截断** → 判定用 hex 前缀
      比对（≥16 位才可信；前缀匹配 = unchanged，不匹配 = rebind_required）；
    - mapspec 链（``mapspec_store``）存 ``"ref-sha256:"+sha256(ref_id)`` ——
      是 **ref id 的哈希、非载荷指纹**，结构上无法验证内容漂移 → 诚实
      ``unknown``（不发明 rebind_required 假警报，也不假 unchanged）；
    - 其他形状/现读失败/has-get 不一致 → ``unknown``。
    """
    import re as _re

    ref = str(entry.get("ref") or "")
    if not ref:
        return "unknown"
    try:
        from app.services.session_data import session_data_manager

        has_fn = getattr(session_data_manager, "has", None)
        if callable(has_fn):
            live = bool(has_fn(session_id, ref))
        else:
            live = bool(await session_data_manager.ref_exists(session_id, ref))
            if not live:
                ensure = getattr(session_data_manager, "_ensure_connected", None)
                if callable(ensure):
                    # RedisSessionStore.ref_exists 遇 RedisError 时返回 False；
                    # 确认 Redis 仍可达后再判 stale，否则诚实 unknown。
                    client = await ensure()
                    await client.ping()
    except Exception:  # noqa: BLE001 — liveness 面不可用 ≠ 对象消失
        return "unknown"
    if not live:
        return "stale"
    stored_fp = str(entry.get("fingerprint") or "").strip()
    if not stored_fp:
        return "unknown"
    try:
        content = await session_data_manager.get(session_id, ref)
    except Exception:  # noqa: BLE001
        return "unknown"
    if content is None:
        # has() 与 get() 不一致：保守要求再验证，不猜。
        return "unknown"
    try:
        from app.services.data_ingest.pipeline import compute_payload_fingerprint

        # R2 P2-b：大载荷 json.dumps+sha256 卸载线程（与 ingest pipeline
        # 同纪律）——runtime 路由水合/工具调用都在事件循环上。
        current_fp = await asyncio.to_thread(
            compute_payload_fingerprint, content)
    except Exception:  # noqa: BLE001
        return "unknown"
    if _re.fullmatch(r"[0-9a-f]{16,64}", stored_fp):
        # hex 指纹（生产为 32 位截断）：前缀比对（同源语义）。仅接受
        # compute_payload_fingerprint 形状——R2 P3-a：其他哈希语义的短 hex
        # 值（如 content_fingerprint 的 sha256[:16]）当前无生产者如此存储；
        # 未来引入会恒假警报（安全向），届时须先统一生产侧形状。
        return "unchanged" if current_fp.startswith(stored_fp) else "rebind_required"
    # 非 payload 指纹形状（如 ref-id 哈希）：无法验证内容漂移 → 诚实 unknown。
    return "unknown"





def _continue_plan_from(
    pending: List[dict[str, object]],
    *,
    map_verdict: str,
    ref_verdicts: Dict[str, str],
    unsettled: List[dict[str, object]],
    blocked: List[dict[str, object]],
) -> dict[str, object]:
    """从已提交检查点生成下一步计划（typed；**计划不是执行**）。

    保守规则：任何漂移（map rebind_required / 任一 ref 非 unchanged）→
    全部 pending 进 ``requires_replan``（重新规划，重锚到现权威）；无漂移
    → ``resumable``。悬挂 mutation 步骤按 resume.py 分类进
    ``requires_receipt_check``（同 mutation_id 幂等重放建议——由人/模型
    下一 turn 决策，绝不自动重跑）。
    """
    drifted = map_verdict == "rebind_required" or any(
        v != "unchanged" for v in ref_verdicts.values())
    if drifted:
        resumable: List[dict[str, object]] = []
        requires_replan = [
            {**p, "suggestion": "replan"}
            for p in pending
        ]
    else:
        resumable = [{**p, "suggestion": "resume"} for p in pending]
        requires_replan = []
    #: R1 P3-6：settled_receipt_present = mutation 回执已落账（已生效）——
    #: 诚实建议是 no_action；replay 建议只属于真正悬挂的两类。
    _RECEIPT_CHECK_SUGGESTIONS = {
        "settled_receipt_present": "no_action",
        "needs_receipt_check": "replay_with_same_mutation_id",
        "safe_replay": "replay",
    }
    receipt_check = [
        {**u, "suggestion": _RECEIPT_CHECK_SUGGESTIONS.get(
            u.get("classification"), "replan")}
        for u in unsettled
        if u.get("classification") in _RECEIPT_CHECK_SUGGESTIONS
    ]
    return {
        "resumable": resumable,
        "requires_replan": requires_replan,
        "requires_receipt_check": receipt_check,
        "blocked": list(blocked),
    }


async def revalidate_continuation(
    session_id: str,
    *,
    store: Any = None,
    checkpoint: Optional[dict[str, object]] = None,
) -> dict[str, object]:
    """全量再验证（只读；verify-not-assume）。

    - refs：liveness + 指纹比对（``_revalidate_ref_full``）；
    - map revision：用户改图层 → ``rebind_required``（已完成写操作永不
      重复执行——plan 里只含 pending 步骤，completed 由 journal receipt
      幂等保护）；
    - durable jobs：非终态条目对现取终态再校验；
    - 用户锁：锁定层从 workbench 消失 → ``lost_layers`` 如实。
    词表 ``revoked`` 为**保留词**：当前无权威生产者（ref 撤销信号源
    未接入），不发明判定；接入后在此收口。

    ADR-0344 WP2：``checkpoint`` 显式传入时核验**该**检查点（任意 turn
    分叉核验分叉点时刻的恢复点，而非 source 的 latest）——缺席时仍读
    latest（既有行为不变）。
    """
    if checkpoint is None:
        checkpoint = await load_continuation_checkpoint(session_id, store=store)
    if checkpoint is None:
        return {"status": "absent", "session_id": session_id}
    if checkpoint.get("_unavailable"):
        return {"status": "blocked", "reason_code": "store_unavailable",
                "session_id": session_id}
    if checkpoint.get("_unknown_version"):
        return {"status": "blocked", "reason_code": "unknown_checkpoint_version",
                "session_id": session_id}

    _invalidate_session_l1(session_id)
    current = await _mapspec_facts(session_id)
    cp_revision = (checkpoint.get("mapspec") or {}).get("revision")
    now_revision = current.get("revision")
    if cp_revision is None or now_revision is None:
        map_verdict = "unknown"
        map_verdict_reason = "revision evidence unavailable on one side"
    elif int(now_revision) == int(cp_revision):
        map_verdict = "unchanged"
        map_verdict_reason = ""
    else:
        map_verdict = "rebind_required"
        map_verdict_reason = (
            f"mapspec revision drifted checkpoint={cp_revision} now={now_revision}"
        )

    ref_verdicts: Dict[str, str] = {}
    for entry in checkpoint.get("refs", [])[:MAX_REFS]:
        ref_verdicts[str(entry.get("ref") or "")] = await _revalidate_ref_full(
            session_id, entry)

    fresh = await _summary_facts(session_id)
    fresh_jobs = {
        str(j.get("id") or ""): str(j.get("status") or "")
        for j in fresh.get("durable_jobs", [])
    }
    job_verdicts: List[dict[str, object]] = []
    for job in checkpoint.get("jobs", []):
        jid = str(job.get("id") or "")
        now_status = fresh_jobs.get(jid)
        if now_status is None:
            verdict = "gone"
        elif now_status in _JOB_TERMINAL_STATUSES:
            verdict = "terminal_now"
        elif now_status == str(job.get("status") or ""):
            verdict = "unchanged"
        else:
            verdict = "changed"
        job_verdicts.append({
            "id": jid, "status_at_checkpoint": job.get("status") or "",
            "status_now": now_status, "verdict": verdict,
        })

    now_locked = [
        str(x) for x in (current.get("user_locks", {}) or {}).get(
            "locked_layers", [])
    ]
    cp_locked = [
        str(x) for x in (checkpoint.get("user_locks") or {}).get(
            "locked_layers", [])
    ]
    user_lock_verdict = {
        "lost_layers": [x for x in cp_locked if x not in now_locked],
        "retained_layers": [x for x in cp_locked if x in now_locked],
    }

    blocked: List[dict[str, object]] = []
    plan_authority = await _load_plan(session_id, store=store)
    if plan_authority is None:
        blocked.append({
            "authority": "session_plan",
            "reason": "plan envelope absent — continue requires new plan",
        })
    plan = _continue_plan_from(
        checkpoint.get("pending", []) or [],
        map_verdict=map_verdict,
        ref_verdicts=ref_verdicts,
        unsettled=checkpoint.get("unsettled", []) or [],
        blocked=blocked,
    )
    return {
        "status": "ok",
        "session_id": session_id,
        "checkpoint_id": checkpoint.get("checkpoint_id") or "",
        "fingerprint": checkpoint.get("fingerprint") or "",
        "verdict_vocabulary": list(REVALIDATION_VERDICTS),
        "map_verdict": map_verdict,
        "map_verdict_reason": map_verdict_reason,
        "ref_verdicts": ref_verdicts,
        "job_verdicts": job_verdicts,
        "user_lock_verdict": user_lock_verdict,
        "plan": plan,
    }


async def continue_plan(
    session_id: str,
    *,
    store: Any = None,
) -> dict[str, object]:
    """从已提交检查点生成下一步计划（typed；绝不执行副作用）。"""
    out = await revalidate_continuation(session_id, store=store)
    if out.get("status") != "ok":
        return {
            "status": out.get("status"),
            "reason_code": out.get("reason_code", ""),
            "session_id": session_id,
        }
    return {"status": "ok", **out["plan"]}


async def load_continuation_checkpoint_at_turn(
    session_id: str,
    turn_id: str,
    *,
    store: Any = None,
) -> Optional[dict[str, object]]:
    """按 turn 定位续作检查点（ADR-0342 WP3 分叉产品化；ADR-0344 WP1 逐 turn 保留）。

    先查逐 turn 别名 ``continuation-checkpoint:<turn_id>``（每会话保留
    最近 ``MAX_RETAINED_TURN_CHECKPOINTS`` 个，写入点在 turn 结算处）——
    命中即返回该 turn 结算时刻的真实恢复点；缺席再回落「latest 检查点的
    ``task.turn_id`` 与请求 turn 一致」（功能上线前既有会话的兼容面）。
    ``_unavailable`` / ``_unknown_version`` 三态原样上抛（消费方按
    blocked 分型）；两路都缺席 → ``None``（typed 缺席，不伪造历史恢复点）。
    """
    turn_id = str(turn_id or "")
    if turn_id and turn_id not in _TURN_ALIAS_RESERVED:
        alias = turn_checkpoint_alias(turn_id)
        try:
            backend = store if store is not None else _default_store()
            ref_id = await backend.resolve_alias(session_id, alias)
            if ref_id != alias:
                data = await backend.get(session_id, ref_id)
                if isinstance(data, dict):
                    if data.get("schema") == CHECKPOINT_SCHEMA \
                            and data.get("v") == CHECKPOINT_VERSION:
                        return data
                    return {
                        "_unknown_version": True,
                        "schema": data.get("schema"),
                        "v": data.get("v"),
                    }
                # 别名解析成功但载荷缺席（悬空 alias 的防御性兜底）→
                # 落到 latest 回落路径，不冒充 unavailable。
        except Exception:  # noqa: BLE001 — fail closed（typed），不冒充缺席
            logger.warning(
                "[continuation-checkpoint] turn load failed session=%s "
                "turn=%s", session_id, turn_id, exc_info=True,
            )
            return {"_unavailable": True, "reason_code": "store_unavailable"}
    checkpoint = await load_continuation_checkpoint(session_id, store=store)
    if checkpoint is None or checkpoint.get("_unavailable") \
            or checkpoint.get("_unknown_version"):
        return checkpoint
    task = checkpoint.get("task") or {}
    if str(task.get("turn_id") or "") != str(turn_id or ""):
        return None
    return checkpoint


def _fork_inherited_payload(
    source_checkpoint: dict[str, object],
    target_session_id: str,
    *,
    source_session_id: str,
    turn_id: str,
) -> dict[str, object]:
    """把 source 检查点改写为 target 的初始检查点（ADR-0342 WP3）。

    - ``session_id`` → target；``sequence`` → 1（恢复不继承 alias 的既有
      纪律：首次 settle 由 ``refresh_after_settle`` 以 sequence=1 重建，
      分叉继承同样不抬序列）；
    - ``checkpoint_id`` / ``fingerprint`` 按 target 身份重算（指纹只覆盖
      非挥发键，构造纪律与 ``_build_payload`` 同源）；
    - 加性 ``fork`` 事实键（来源会话 + 分叉 turn + 继承标记）—— 决策日志
      「分叉点与来源会话」的检查点面载体。
    """
    payload = {k: v for k, v in source_checkpoint.items()
               if k not in _VOLATILE_KEYS}
    payload["session_id"] = str(target_session_id)
    payload["sequence"] = 1
    revision = (payload.get("mapspec") or {}).get("revision") \
        if isinstance(payload.get("mapspec"), dict) else None
    payload["checkpoint_id"] = (
        f"cc-{target_session_id[:12]}-c1-r{revision if revision is not None else 0}"
    )
    payload["fork"] = {
        "source_session_id": str(source_session_id),
        "forked_from_turn": str(turn_id or ""),
        "inherited": True,
    }
    payload["fingerprint"] = content_fingerprint(payload)
    return payload


async def restore_continuation(
    target_session_id: str,
    source_session_id: str,
    *,
    store: Any = None,
) -> dict[str, object]:
    """会话 fork/tree 恢复时加载并 revalidate 续作 Checkpoint（ADR-0335 WP3，
    CONTEXT.md:533「A future Pi fork/tree restore loads a Checkpoint」的宿主
    侧接缝；只读 —— 绝不执行副作用、绝不伪造恢复）。

    - source 检查点存在 → ``revalidate_continuation(source)``：unchanged →
      ``restore=resumed``（``plan.resumable`` 即续作建议，随下一 turn 投影
      披露）；map/ref 漂移 → ``requires_replan``（逐项 verdict 披露，
      ``plan.requires_replan``）；stale/revoked 沿 revalidate 既有口径
      （revoked 保留词不动）；
    - source 检查点缺席 → ``restore=absent``（恢复照走、如实空位）；
    - store 故障/未知版本 → ``restore=blocked`` + 既有 reason_code 透传；
    - vendor tree 恢复能力 = **事实披露**（``vendor_tree.supported`` 由
      ``pi_rpc_client.vendor_persisted_sessions_enabled`` 探针判定；当前
      ``--no-session`` 部署恒 false + ``reason_code=tree_restore_unsupported``
      —— RPC 协议有 fork/get_tree 命令面，但 vendor 侧无可恢复会话态）；
    - **宿主恢复入口（ADR-0337 WP3 接线）**：三入口（工具动作 /
      runtime ``?restore=1&source=`` / ContinuationPanel）经
      ``continuation_restore_residuals()`` 与本函数返回块同源披露
      ``host_fork_entry.wired=True`` + ``entries``（``HOST_FORK_ENTRIES``
      单一事实源）——恢复仍是只读披露，不伪造 vendor tree 能力；
    - **所有权纪律**：target 不静默继承 source 的 alias
      （``alias_inherited=False`` + ``alias_note`` 披露）—— 恢复后 target
      检查点缺席，首次 settle 由 ``refresh_after_settle`` 以 sequence=1
      重建（对照 recovery_ledger「恢复不重获完整预算」先例）。

    never-raise（与模块写入侧同纪律）：任何意外 → ``blocked`` +
    ``reason_code=restore_failed``，绝不打断恢复主流程。
    """
    supported = False
    try:
        from app.services.chat.pi_rpc_client import (
            vendor_persisted_sessions_enabled,
        )

        supported = bool(vendor_persisted_sessions_enabled())
    except Exception:  # noqa: BLE001 — 探针失败保守披露不支持，不伪造能力
        logger.debug("[continuation] vendor tree probe failed", exc_info=True)
    out: dict[str, object] = {
        "target_session_id": str(target_session_id or ""),
        "source_session_id": str(source_session_id or ""),
        "restore_vocabulary": list(RESTORE_OUTCOMES),
        "vendor_tree": {
            "supported": supported,
            "reason_code": None if supported else TREE_RESTORE_UNSUPPORTED,
        },
        # ADR-0337 WP3：三入口已接线（与 continuation_restore_residuals 同源
        # 的单一事实披露）；恢复仍是只读语义，不伪造 vendor tree 能力。
        "host_fork_entry": {
            "wired": True,
            "entries": list(HOST_FORK_ENTRIES),
            "note": _HOST_FORK_WIRED_NOTE,
        },
        "alias_inherited": False,
    }
    try:
        checkpoint = await load_continuation_checkpoint(
            str(source_session_id or ""), store=store)
        if checkpoint is None:
            out.update({"restore": "absent", "checkpoint_found": False,
                        "verdict": "absent"})
            return out
        if checkpoint.get("_unavailable") or checkpoint.get("_unknown_version"):
            out.update({
                "restore": "blocked", "checkpoint_found": True,
                "reason_code": str(
                    checkpoint.get("reason_code")
                    or ("unknown_checkpoint_version"
                        if checkpoint.get("_unknown_version")
                        else "store_unavailable")
                ),
            })
            return out
        reval = await revalidate_continuation(
            str(source_session_id or ""), store=store)
        if reval.get("status") == "blocked":
            out.update({"restore": "blocked", "checkpoint_found": True,
                        "reason_code": str(reval.get("reason_code") or "")})
            return out
        if reval.get("status") != "ok":
            # 检查点存在但 revalidate 途中消失（race）——按缺席披露。
            out.update({"restore": "absent", "checkpoint_found": False,
                        "verdict": "absent"})
            return out
        plan = reval.get("plan") or {}
        resumable = bool(plan.get("resumable"))
        out.update({
            "restore": "resumed" if resumable else "requires_replan",
            "checkpoint_found": True,
            "checkpoint_id": reval.get("checkpoint_id") or "",
            "fingerprint": reval.get("fingerprint") or "",
            "verdict": "unchanged" if resumable else "rebind_required",
            "map_verdict": reval.get("map_verdict") or "",
            "map_verdict_reason": reval.get("map_verdict_reason") or "",
            "ref_verdicts": reval.get("ref_verdicts") or {},
            "job_verdicts": reval.get("job_verdicts") or [],
            "user_lock_verdict": reval.get("user_lock_verdict") or {},
            "verdict_vocabulary": list(REVALIDATION_VERDICTS),
            "plan": plan,
            "alias_note": _RESTORE_ALIAS_NOTE,
        })
        return out
    except Exception as exc:  # noqa: BLE001 — 恢复面绝不打断主流程
        logger.debug("[continuation] restore failed target=%s source=%s",
                     target_session_id, source_session_id, exc_info=True)
        out.update({"restore": "blocked", "checkpoint_found": None,
                    "reason_code": "restore_failed",
                    "error": _bound_error_text(exc)})
        return out


def continuation_restore_residuals() -> dict[str, object]:
    """Doctor/contract residual snapshot for fork/tree restore (ADR-0337 WP3).

    ADR-0335 时的 residual（``host_fork_unwired``）已由三入口接线清偿：
    工具动作 / runtime 查询参数 / ContinuationPanel 动作（清单 =
    :data:`HOST_FORK_ENTRIES` 单一事实源）。恢复语义仍是只读披露；
    vendor tree 能力仍由 ``--no-session`` 探针判定，不伪造。
    """
    from app.services.chat.pi_rpc_client import vendor_persisted_sessions_enabled

    vendor_supported = False
    try:
        vendor_supported = bool(vendor_persisted_sessions_enabled())
    except Exception:  # noqa: BLE001 — probe never raises into doctor
        vendor_supported = False
    return {
        "restore_continuation_defined": True,
        "host_fork_entry_wired": True,
        "host_fork_entries": list(HOST_FORK_ENTRIES),
        "host_fork_residual": None,
        "vendor_tree_supported": vendor_supported,
        "vendor_tree_reason_code": (
            None if vendor_supported else TREE_RESTORE_UNSUPPORTED
        ),
        "note": _HOST_FORK_WIRED_NOTE,
    }


def _bound_error_text(value: Any, limit: int = 160) -> str:
    """vendor errorMessage 的有界净化（控制字符剥离；只进事实块）。"""
    text = str(value or "")
    cleaned = "".join(ch if ch.isprintable() else " " for ch in text)
    return cleaned.strip()[:limit]


def extract_compaction_facts(event: Any) -> Optional[dict[str, object]]:
    """``compaction_end`` 事件 → 有界 typed 事实（纯函数；WP3 / WP2 证据保持）。

    C23 wire 契约：成功时 ``result`` 携带
    ``{summary, firstKeptEntryId, tokensBefore, estimatedTokensAfter, …}``；
    失败/中止时 ``result`` 缺席 + ``errorMessage``/``aborted``。vendor
    summary 文本**不进**事实块（有界事实，不携带内容——压缩摘要的事实
    话语权归权威重建，ADR-0288 W09）。非 compaction_end → None。
    """
    from app.services.chat.pi_event_mapper import (
        COMPACTION_UNKNOWN,
        build_compaction_fact_block,
    )

    typed_facts = build_compaction_fact_block(event)
    if typed_facts is None:
        return None
    ok = typed_facts["status"] == "completed"
    tb = typed_facts["tokens_before"]
    ta = typed_facts["estimated_tokens_after"]
    fk = typed_facts["first_kept_entry_id"]
    facts: dict[str, object] = {
        "ok": ok,
        "reason": typed_facts["reason"],
        "tokens_before": tb if tb != COMPACTION_UNKNOWN else None,
        "estimated_tokens_after": ta if ta != COMPACTION_UNKNOWN else None,
        "first_kept_entry_id": fk if fk != COMPACTION_UNKNOWN else None,
        "aborted": bool(event.get("aborted")),
        "will_retry": bool(event.get("willRetry")),
        "typed_facts": typed_facts,
    }
    if not ok:
        facts["error"] = _bound_error_text(event.get("errorMessage"))
    return facts


async def observe_compaction_event(
    session_id: str,
    turn_id: str,
    event: Any,
) -> None:
    """bridge drain 挂点：``compaction_end`` → 事实抽取 + 检查点刷新。

    压缩改变上下文形状的那一刻刷新续作位置（证据保持）：压缩前完成的
    工作、待执行步骤与 ref 指纹随之冻结进新序列；失败压缩同样落账
    （诚实记录，不隐瞒 partial/unknown）。全链 never-raise。
    """
    facts = extract_compaction_facts(event)
    if facts is None:
        return
    await refresh_after_settle(
        session_id, turn_id, source="compaction", compaction=facts,
    )


async def refresh_after_settle(
    session_id: str,
    turn_id: str,
    *,
    source: str = "settle",
    compaction: Optional[dict[str, object]] = None,
    usage: Optional[dict[str, object]] = None,
) -> None:
    """生产点包装：构建并保存最新检查点（全链 never-raise）。

    调用方（Pi bridge settle seam / WP3 compaction 事件消费 / ADR-0326
    usage 事件消费）以增值投影待之：任何失败只留日志，绝不影响结算/事件语义。
    """
    try:
        checkpoint = await build_continuation_checkpoint(
            session_id, turn_id=turn_id, source=source, compaction=compaction,
            usage=usage,
        )
        saved = await save_continuation_checkpoint(session_id, checkpoint)
        if not saved:
            logger.info(
                "[continuation-checkpoint] settle refresh not persisted "
                "session=%s turn=%s", session_id, turn_id,
            )
    except Exception:  # noqa: BLE001 — 增值投影，绝不阻断调用方
        logger.warning(
            "[continuation-checkpoint] settle refresh failed session=%s "
            "turn=%s", session_id, turn_id, exc_info=True,
        )


async def observe_usage_event(
    session_id: str,
    turn_id: str,
    event: Any,
) -> None:
    """bridge drain 挂点：``entry_appended``（type=usage）→ 台账入账 + 检查点刷新。

    ADR-0326（goal P5 WP3；review P1-1 收口）：本函数是用量事件的**唯一宿主
    挂点**（streaming / 非流式两个 drain 循环共用）—— 非流式循环不经
    ``map_event_to_sse``，台账入账放 mapper 观测面会漏掉非流式 turn。幂等由
    entry id 保证（台账环 + 下方检查点同 id 跳过），双循环/重放不双计。
    与 compaction 同款 never-raise；usage 事件低频（带外模型调用级，非
    token 级），整档重建成本与 compaction 消费同量级。
    """
    try:
        from app.services.chat.pi_event_mapper import build_usage_fact_block

        facts = build_usage_fact_block(event)
    except Exception:  # noqa: BLE001 — 增值投影，绝不阻断事件流
        logger.debug(
            "[continuation-checkpoint] usage facts extraction failed "
            "session=%s turn=%s", session_id, turn_id, exc_info=True,
        )
        return
    if facts is None:
        return
    # 台账入账（进程内存观测面；review P1-1：单缝收口）。
    try:
        from app.services.chat.pi_usage_ledger import ledger_for_session

        ledger_for_session(session_id).observe(facts)
    except Exception:  # noqa: BLE001 — 记账绝不打断流
        logger.debug(
            "[continuation-checkpoint] usage ledger observe failed "
            "session=%s turn=%s", session_id, turn_id, exc_info=True,
        )
    # 检查点刷新（review P2-2：同 entry id 已在档 → 跳过，重放不漂移
    # sequence/checkpoint_id/fingerprint）。
    try:
        previous = await load_continuation_checkpoint(session_id)
        prev_usage = previous.get("usage") if isinstance(previous, dict) else None
        if (
            isinstance(prev_usage, dict)
            and prev_usage.get("entry_id")
            and prev_usage.get("entry_id") == facts.get("entry_id")
        ):
            return
    except Exception:  # noqa: BLE001 — 防御性幂等检查，失败按首次处理
        logger.debug(
            "[continuation-checkpoint] usage dedupe probe failed "
            "session=%s turn=%s", session_id, turn_id, exc_info=True,
        )
    await refresh_after_settle(
        session_id, turn_id, source="usage", usage=facts,
    )


def _default_store() -> Any:
    from app.services.session_data import session_data_manager

    return session_data_manager
