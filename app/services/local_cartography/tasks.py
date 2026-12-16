"""Yearbook batch Celery task —— durable_job 薄壳（计算全部在 batch executor）。

与 ``atlas_batch.tasks.run_atlas_export`` 同模式：``job_id`` 由
``submit_durable_job`` 注入 kwargs；``durable_job`` 上下文负责认领/取消
看门狗/进度节流/终态收敛；任务体只做编排（图级失败已记录在
``result.maps[]`` 不炸 job；executor 顶层异常 = job failed，进度行留
最后 checkpoint 作证据）。
"""
from __future__ import annotations

from pydantic import JsonValue
import logging

from app.services.task_queue import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.services.local_cartography.tasks.run_yearbook_batch", bind=True)
def run_yearbook_batch(self, job_id: int | None = None) -> dict[str, JsonValue]:  # noqa: ANN201
    """年鉴批量出图（durable job；幂等/取消/重试由框架承载）。"""
    from app.services.jobs.worker import AlreadyFinished, durable_job, finish_job
    from app.services.local_cartography.batch import execute_yearbook_job

    if job_id is None:
        return {"status": "rejected", "message": "yearbook batch requires a durable job_id"}

    try:
        with durable_job(job_id, celery_task=self) as job:
            result = execute_yearbook_job(int(job_id), job=job)
            job.progress(100, "年鉴批量出图完成")
            finish_job(job_id, result=result, result_ref=str(
                (result.get("artifacts") or {}).get("index") or ""))
            return result
    except AlreadyFinished:
        # 重复投递（acks_late 重投）：入口守卫已跳过执行
        raise
