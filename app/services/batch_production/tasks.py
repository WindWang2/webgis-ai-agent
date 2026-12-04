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
from pydantic import JsonValue

from app.services.task_queue import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="app.services.batch_production.tasks.run_batch_production",
    bind=True,
)
def run_batch_production(
    self, job_id: int | None = None, **_extra: JsonValue,
) -> dict[str, JsonValue]:  # noqa: ANN201
    # ``**_extra``：task_kwargs（如 manifest_ref/fp）随 dispatch_spec 落行
    # 供 executor 读取；任务体只消费 job_id（其余忽略，不进业务路径）。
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


@celery_app.task(
    name="app.services.batch_production.tasks.retry_batch_child_task",
    bind=True,
)
def retry_batch_child_task(
    self, job_id: int | None = None,
    parent_job_id: int | None = None,
    child_key: str = "",
    attempt: int = 1,
    manifest: dict | None = None,
) -> dict[str, JsonValue]:  # noqa: ANN201
    """单 child 选择性重试（durable；receipt 合并回父 result_summary）。

    提交面（``child_retry.retry_single_child``）把 parent/child/attempt
    放进 params；本任务体收到的 ``job_id`` 是**重试 job**自身 id，父 id
    经 ``parent_job_id`` 显式传递。
    """
    from app.services.batch_production.child_retry import execute_child_retry
    from app.services.jobs.worker import AlreadyFinished, durable_job, finish_job

    child_ordinal = 0
    _ = manifest  # 兼容直传（eager 测试）
    try:
        with durable_job(int(job_id), celery_task=self) as job:
            # 参数事实源 = 本重试 job 行的 parameters（提交面写入）——
            # task kwargs 只注入 job_id（submit_durable_job 纪律），
            # 大 manifest 走行内 JSON 不进消息体（无 dispatch 截断风险）。
            if not (parent_job_id and child_key and manifest):
                from app.services.jobs.store import DurableJobStore
                from app.tools._utils import db_session

                with db_session() as db:
                    row = DurableJobStore.get_sync(db, int(job_id))
                    params = getattr(row, "parameters", None) or {}
                parent_job_id = params.get("parent_job_id")
                child_key = str(params.get("child_key") or "")
                attempt = int(params.get("attempt") or 1)
                child_ordinal = int(params.get("child_ordinal") or 0)
                manifest = params.get("manifest")
            if not (parent_job_id and child_key and manifest):
                finish_job(int(job_id), result={
                    "status": "rejected",
                    "message": "child retry requires parent params"})
                return {"status": "rejected",
                        "message": "child retry requires parent params"}
            result = execute_child_retry(
                int(parent_job_id), child_key, int(attempt),
                dict(manifest), job=job, child_ordinal=child_ordinal)
            job.progress(100, f"child {child_key} 重试完成")
            finish_job(int(job_id), result={
                "child_key": child_key, "attempt": int(attempt),
                "status": (result.get("receipt") or {}).get("status", "?"),
            })
            return result
    except AlreadyFinished:
        raise
