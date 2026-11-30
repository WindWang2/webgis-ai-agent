"""批次生产 Celery 任务 —— durable_job 薄壳（计算全部在 executor）。

与 ``app.services.atlas_batch.tasks.run_atlas_export`` 同模式：
``job_id`` 由 ``submit_durable_job`` 注入 kwargs；``durable_job`` 上下文
负责认领/取消看门狗/进度节流/终态收敛；任务体只做三件事：

1. ``execute_batch_production``（typed 失败 = job failed，child 级证据
   已先行直写 result_summary）；
2. 成功 → ``finish_job(result=批次终态投影)``；
3. 取消/重复投递沿框架既有语义（OperationCancelled → cancelled；
   AlreadyFinished → 跳过）。
"""
from __future__ import annotations

import logging
from typing import JsonValue

from app.services.task_queue import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="app.services.batch_production.tasks.run_batch_production",
    bind=True,
)
def run_batch_production(
    self, job_id: int | None = None,
) -> dict[str, JsonValue]:  # noqa: ANN201
    """有界参数批次生产（durable job；幂等/取消/重试由框架承载）。"""
    from app.services.batch_production.executor import (
        BatchExecutionError,
        execute_batch_production,
    )
    from app.services.jobs.worker import AlreadyFinished, durable_job, finish_job

    if job_id is None:
        return {"status": "rejected",
                "message": "batch production requires a durable job_id"}

    try:
        with durable_job(job_id, celery_task=self) as job:
            result = execute_batch_production(int(job_id), job=job)
            job.progress(100, "批次生产完成")
            summary_ref = str(
                ((result.get("batch") or {}).get("summary_ref") or ""))
            finish_job(int(job_id), result=result,
                       result_ref=summary_ref or None)
            return result
    except AlreadyFinished:
        # 重复投递（acks_late 重投）：入口守卫已跳过执行
        raise
    except BatchExecutionError as exc:
        # 全部 child 失败等批次级 typed 失败：child 证据已在
        # result_summary；这里只落单行错误摘要（§24 纪律）。
        logger.error("[batch] job=%s failed: %s", job_id, exc)
        raise
