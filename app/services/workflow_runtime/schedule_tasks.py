"""Workflow 调度 tick 的 Celery 任务包装（ADR-0331）。

独立轻模块：只有 worker 进程（celery include 拉起）才导入——
``schedules.py`` 本体保持零 celery 依赖（API 进程与单测不背重链）。
应用内通路是 lifespan ``_periodic_workflow_schedule_tick``；本任务供
外部 beat / 运维显式调用（两条通路共用同一 :func:`tick`，不构成
第二调度器——DECISIONS D2）。
"""
from __future__ import annotations

import logging

from app.services.task_queue import celery_app
from app.services.workflow_runtime.schedules import TICK_BATCH_LIMIT, tick

logger = logging.getLogger(__name__)


@celery_app.task(name="app.services.workflow_runtime.schedules.workflow_schedule_tick")
def workflow_schedule_tick(limit: int = TICK_BATCH_LIMIT) -> int:
    """触发一次到期调度 tick，返回实际触发 run 的调度数。"""
    results = tick(limit=limit)
    triggered = sum(1 for r in results if r.triggered)
    if triggered:
        logger.info("[workflow-schedule] celery tick triggered %d schedule(s)", triggered)
    return triggered


__all__ = ["workflow_schedule_tick"]
