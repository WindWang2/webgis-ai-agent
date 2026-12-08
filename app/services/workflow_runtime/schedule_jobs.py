"""调度触发的 durable job 派发（ADR-0334 WP1）。

tick 到期后不再同步执行整个 run（at-most-once），而是投递 durable job
（``analysis_tasks`` 行 + Celery ``workflow_schedule_fire`` 任务）：

- **幂等键 = ``wf-schedule:{schedule_id}:{slot}``**（slot = 被认领的到期
  时刻 ISO，naive UTC）——重复投递（broker 重投 / 双 tick）经
  ``DurableJobStore.create_sync`` 的唯一约束复用同一 job 行，run 只创建
  一次；台账 ``(schedule_id, slot)`` 唯一约束是同一事实的第二道锁。
- **worker 崩溃恢复**：durable job 行持久化在 ``analysis_tasks``；
  lifespan ``_periodic_stale_job_sweep`` 把心跳丢失的 running 收敛为
  stale，任务中心 / ``start_retry`` 可重派（上限 ``max_retries``）。
  slot 因此不随 worker 进程消失。
- **重试语义**：沿用仓内 durable 约定（max_retries=3；stale → 手动/
  API 重试；失败 job 释放幂等键，允许显式重跑——台账行 status=failed
  保留错误码供历史面板披露）。

本模块刻意不依赖 ``submit_durable_job``：那个入口从 JobOrigin contextvar
取 owner/session（tick 均无）且绑定全局 ``db_session``——tick 需要用它
自己的 ``factory``（测试注入 sqlite）与确定性键。认领（pending→queued
条件更新）、终态守卫、心跳全部复用 :mod:`app.services.jobs` 机制。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session

from app.services.jobs.lifecycle import JobKind, JobStatus
from app.services.jobs.store import DurableJobStore

logger = logging.getLogger(__name__)

#: durable job task_type（≤50 字符；幂等键前缀同源）。
TASK_TYPE = "workflow_schedule_fire"
#: 重试上限沿用仓内默认（TaskQueueService.DEFAULT_RETRY_POLICY 的 max_retries 同值）。
MAX_RETRIES = 3


def slot_idempotency_key(schedule_id: str, slot: str) -> str:
    """确定性幂等键：``wf-schedule:{schedule_id}:{slot}``。

    长键钳制（review P2）：schedule_id 列宽 255、键最长可溢出
    ``analysis_tasks.idempotency_key`` String(128) —— 超限时以
    sha256(schedule_id)[:24] 替换原 id（确定性、可复算、防截断碰撞）。
    """
    key = f"wf-schedule:{schedule_id}:{slot}"
    if len(key) <= 128:
        return key
    import hashlib

    short_id = hashlib.sha256(schedule_id.encode("utf-8")).hexdigest()[:24]
    return f"wf-schedule:{short_id}:{slot}"


def slot_of(next_run_at: datetime) -> str:
    """被认领的到期时刻 → ISO 字符串（naive UTC；毫秒内稳定）。"""
    if next_run_at.tzinfo is not None:
        next_run_at = next_run_at.astimezone(dt_timezone.utc).replace(tzinfo=None)
    return next_run_at.replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class DispatchOutcome:
    """单次投递结果（tick 的 TickResult 消费）。"""

    job_id: Optional[int]
    reused: bool


def dispatch_schedule_fire(
    claim: Dict[str, Any],
    *,
    factory: Optional[Callable[[], Session]] = None,
    celery_send: Optional[Callable[..., Any]] = None,
) -> DispatchOutcome:
    """把一次到期触发投递为 durable job（幂等；入队失败不抛——返回失败账目）。

    claim 键：``schedule_id`` / ``slot`` / ``workflow_id`` / ``project_id`` /
    ``inputs_json``。``factory`` 为同步 Session 工厂（tick 传入自身 factory；
    缺省 SessionLocal）。``celery_send`` 可注入测试桩（缺省真实 Celery 任务）。
    """
    from app.core.database import SessionLocal

    if factory is None:
        factory = SessionLocal

    schedule_id = str(claim["schedule_id"])
    slot = str(claim["slot"])
    key = slot_idempotency_key(schedule_id, slot)
    parameters = {
        "schedule_id": schedule_id,
        "slot": slot,
        "workflow_id": str(claim["workflow_id"]),
        "project_id": str(claim["project_id"]),
    }
    task_kwargs = {
        "schedule_id": schedule_id,
        "slot": slot,
        "workflow_id": str(claim["workflow_id"]),
        "project_id": str(claim["project_id"]),
        "inputs_json": dict(claim.get("inputs_json") or {}),
    }
    dispatch_spec = {
        "task": "app.services.workflow_runtime.schedules.workflow_schedule_fire",
        "args": [],
        "kwargs": dict(task_kwargs),
    }

    with factory() as db:
        job = DurableJobStore.create_sync(
            db,
            dispatch_spec=dispatch_spec,
            task_type=TASK_TYPE,
            kind=JobKind.workflow,
            display_name=f"调度触发 {schedule_id} @ {slot}",
            parameters=parameters,
            idempotency_key=key,
            max_retries=MAX_RETRIES,
        )
        job_id = int(job.id)
        existing_celery_id = job.celery_task_id
        already_terminal = DurableJobStore.is_terminal_job(job)
        db.commit()

    if existing_celery_id or already_terminal:
        # 幂等命中：同一 (schedule_id, slot) 已有在途/已完成 job —— 不重复投递。
        logger.info(
            "[workflow-schedule] idempotent reuse job_id=%s schedule=%s slot=%s",
            job_id, schedule_id, slot,
        )
        return DispatchOutcome(job_id=job_id, reused=True)

    # 原子认领 pending → queued：并发双投只有一个成功（TOCTOU 关闭）。
    with factory() as db:
        claimed = DurableJobStore.transition_sync(
            db, job_id, JobStatus.queued, expected=[JobStatus.pending]
        )
        db.commit()
    if not claimed:
        logger.info(
            "[workflow-schedule] job_id=%s already claimed by concurrent dispatch", job_id
        )
        return DispatchOutcome(job_id=job_id, reused=True)

    send = celery_send
    if send is None:
        from app.services.workflow_runtime.schedule_tasks import (
            workflow_schedule_fire as _task,
        )

        def send(**kwargs: Any) -> Any:
            return _task.apply_async(args=[], kwargs=kwargs)

    try:
        result = send(job_id=job_id, **task_kwargs)
    except Exception as exc:
        # 入队失败：job 落 failed（否则停在 queued 无执行体），返回失败账目
        # 由 tick 写台账 failed 行（不炸 tick 循环）。
        logger.error("[workflow-schedule] enqueue failed job_id=%s: %s", job_id, exc)
        with factory() as db:
            DurableJobStore.mark_failed_sync(db, job_id, error=exc, message="enqueue failed")
            db.commit()
        return DispatchOutcome(job_id=None, reused=False)

    with factory() as db:
        DurableJobStore.set_celery_task_id_sync(db, job_id, result.id)
        db.commit()
    return DispatchOutcome(job_id=job_id, reused=False)


__all__ = [
    "DispatchOutcome",
    "MAX_RETRIES",
    "TASK_TYPE",
    "dispatch_schedule_fire",
    "slot_idempotency_key",
    "slot_of",
]
