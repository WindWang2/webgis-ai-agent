"""Unified session cancellation seam (ADR-0100, /goal §11).

Before this module, "cancel what this session is doing" was three
hand-maintained choreographies (task cancel / job cancel / session delete),
each independently wiring tracker-token + durable-cancel + bridge-abort —
and each needing its own memory of the #1066 lesson (the tracker token and
the bridge turn token are independent signals; forget the bridge and the
subprocess keeps running). New cancel paths kept re-learning that.

This module owns the two reusable joints:

- :func:`abort_active_pi_turn` — the single bridge-abort primitive. Resolves
  the OWNING worker via the session-keyed ``_active_turns`` table (V5-B;
  no entry → no active turn → no abort), and applies the CONC-F7 bound so a
  stuck Pi can never hold a caller hostage. Never raises — cancellation must
  not be blocked by its own cleanup.
- :func:`cancel_agent_task_and_turn` — the agent-task cascade shared by
  ``DELETE /tasks/{task_id}`` and ``DELETE /jobs/{job_id}`` (agent class):
  tracker terminalization + durable-job cancel requests + registry ignition +
  bridge abort. One implementation, two routes, zero drift.

Session deletion keeps its richer tombstone choreography in chat.py but MUST
abort through :func:`abort_active_pi_turn` — the module is the only place
that talks to the bridge about cancellation.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: CONC-F7: abort RPC budget when Pi is stuck in a long tool. Same bound the
#: disconnect path uses; a session-level cancel must never hold the caller.
ABORT_TIMEOUT_S = 5.0


async def abort_active_pi_turn(
    session_id: Optional[str],
    *,
    timeout: float = ABORT_TIMEOUT_S,
    reason: str = "",
    source: str = "user",
) -> Dict[str, Any]:
    """Abort the session's active Pi turn through its OWNING worker bridge.

    Resolution: the session-keyed ``_active_turns`` entry's ``bridge``
    (pool-correct owner). No entry → no active turn → no abort (the old
    call sites all guarded on the same entry; a blind singleton abort could
    hit another session's turn on the shared subprocess — V5-B).

    ``source`` (F03): who ordered the stop — forwarded to the bridge so the
    settle seam records the honest kernel terminal (user → ``cancelled``,
    system/policy → ``aborted``). Defaults to ``user``: every current
    caller cancels on behalf of the user.

    Returns ``{"aborted": bool, "detail": str}`` plus a typed skip block
    (``skipped`` + ``reason_code``) when the bridge skipped the abort
    without issuing any cancel RPC (#2428: the bridge's skip paths return
    ``{"skipped": True, "reason_code": ...}`` — an empty dict can no longer
    be misreported as ``aborted=True``). Abort failures are logged
    and reported, never raised (cancellation must not fail because its
    subprocess was already gone).
    """
    if not session_id:
        return {"aborted": False, "detail": "no session id"}
    try:
        from app.agent_pi_bridge import get_active_turn_entry

        entry = get_active_turn_entry(session_id)
        if entry is None:
            return {"aborted": False, "detail": "no active turn"}
        try:
            result = await asyncio.wait_for(
                entry.bridge.abort(session_id, source=source), timeout=timeout
            )
            # #2428：区分「已发送取消 RPC 并确认（桥接只有真正发出 abort
            # RPC 才会返回非 skipped 结果）」与「桥接跳过（未发送 RPC，
            # 带显式 skipped 标记 + 原因码）」。跳过时如实报告未中止及
            # 原因，调用方据此决定是否重试或上报，绝不冒充已中止。
            # 标记识别走闭合词表前缀（abort_skip_）—— vendor 原始响应
            # 携带同键同值字段不会被误分（review P3-11）。
            reason = result.get("reason_code") if isinstance(result, dict) else None
            if isinstance(result, dict) and result.get("skipped") is True \
                    and isinstance(reason, str) and reason.startswith("abort_skip_"):
                logger.warning(
                    "[SessionCancel] abort skipped for session %s: %s",
                    session_id, reason,
                )
                return {
                    "aborted": False,
                    "skipped": True,
                    "reason_code": reason,
                    "detail": str(result)[:200],
                }
            return {"aborted": True, "detail": str(result)[:200]}
        except asyncio.TimeoutError:
            logger.warning(
                "[SessionCancel] abort timed out (%ss) for session %s%s",
                timeout, session_id,
                f" reason={reason}" if reason else "",
            )
            return {"aborted": False, "detail": "abort timeout"}
        except Exception as e:  # noqa: BLE001 — abort 失败不阻断取消
            logger.warning(
                "[SessionCancel] abort failed for session %s: %s", session_id, e
            )
            return {"aborted": False, "detail": f"abort error: {e}"[:200]}
    except Exception as e:  # noqa: BLE001 — 结构性失败也绝不上抛
        logger.warning(
            "[SessionCancel] abort_active_pi_turn(%s) failed: %s", session_id, e
        )
        return {"aborted": False, "detail": f"seam error: {e}"[:200]}


async def cancel_agent_task_and_turn(
    db: Any,
    task_id: str,
    *,
    registry_cancel_reason: str = "parent agent task cancelled",
) -> Dict[str, Any]:
    """Agent-task cancellation cascade (shared by task + job routes).

    1. tracker.cancel — terminalize steps, ignite the task token, collect the
       turn's durable job ids;
    2. durable cancel requests land in the DB (cross-process truth) + local
       registry ignition (same-process immediacy), COMMITTED before step 3 —
       review M-C2: the old inline choreographies committed before the abort;
       a crash inside the 5s abort window must never lose the durable cancel;
    3. abort the session's active Pi turn via :func:`abort_active_pi_turn`
       (#1066: the tracker token does not reach the subprocess) — in a
       ``finally`` so per-job DB failures can never starve the abort.
    """
    from app.lib.cancellation import registry as cancellation_registry
    from app.services.jobs.store import DurableJobStore
    from app.services.chat.engine_instance import try_get_chat_engine

    engine = try_get_chat_engine()
    if engine is None:
        logger.warning(
            "[session_cancellation] ChatEngine not initialized; skipping tracker cancellation for task %s",
            task_id,
        )
        task_info = None
        background_job_ids = []
        cancelled = False
    else:
        tracker = engine.tracker
        task_info = tracker.get(task_id)
        background_job_ids = (
            list(task_info.background_job_ids) if task_info else []
        )
        cancelled = tracker.cancel(task_id)
    try:
        for job_id in background_job_ids:
            try:
                if db is not None and hasattr(db, "begin_nested"):
                    async with db.begin_nested():
                        await DurableJobStore.request_cancel(db, job_id)
                else:
                    await DurableJobStore.request_cancel(db, job_id)
                cancellation_registry.cancel(str(job_id), registry_cancel_reason)
            except Exception:  # noqa: BLE001 — one job must not roll back the rest
                logger.warning(
                    "[session_cancellation] request_cancel failed task=%s job=%s",
                    task_id, job_id, exc_info=True,
                )
        # review M-C2：先落库（持久事实）再桥接 abort —— 5s abort 窗口内
        # 的崩溃绝不丢取消请求（旧编排的顺序，回归点）。db 为 None（管理
        # 路径/测试替身）时跳过提交，取消仍走 tracker+abort。
        # 单个 job 失败不跳过 commit：前面已成功的取消必须留下。
        if db is not None and hasattr(db, "commit"):
            try:
                await db.commit()
            except Exception:  # noqa: BLE001
                logger.warning(
                    "[session_cancellation] cancel commit failed task=%s",
                    task_id, exc_info=True,
                )
    finally:
        # review M-Adv6：abort 在 finally —— per-job DB 写失败绝不再饿死
        # 桥接取消（#1066 的原始失败面）。
        session_id = task_info.session_id if task_info else None
        abort = await abort_active_pi_turn(
            session_id, reason=f"agent task {task_id} cancelled"
        )
    return {
        "cancelled": cancelled,
        "durable_cancels": background_job_ids,
        "pi_abort": abort,
    }


__all__ = [
    "abort_active_pi_turn",
    "cancel_agent_task_and_turn",
    "ABORT_TIMEOUT_S",
]
