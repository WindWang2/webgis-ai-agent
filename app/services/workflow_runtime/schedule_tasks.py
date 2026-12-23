"""Workflow 调度 tick 的 Celery 任务包装（ADR-0331/0334）。

独立轻模块：只有 worker 进程（celery include 拉起）才导入——
``schedules.py`` 本体保持零 celery 依赖（API 进程与单测不背重链）。

两个任务共用同一 tick 语义，不构成第二调度器（DECISIONS D2）：
- ``workflow_schedule_tick``：外部 beat / 运维显式触发的 tick 包装。
- ``workflow_schedule_fire``（ADR-0334 WP1）：tick durable 通路的目标
  任务——``schedule_jobs.dispatch_schedule_fire`` 投递，本任务在
  ``durable_job`` 上下文（认领 CAS / 心跳 / 终态 / 重复投递守卫）内
  创建 run（与同步通路同一 ``_default_trigger`` 函数），并把台账行与
  ``schedule.last_run_id/last_run_at`` 收尾。应用内通路是 lifespan
  ``_periodic_workflow_schedule_tick``；本任务供外部 beat / 运维显式
  调用（两条通路共用同一 :func:`tick`，不构成第二调度器——DECISIONS D2）。
"""
from __future__ import annotations

import logging

from app.services.task_queue import celery_app
from app.services.jobs.worker import AlreadyFinished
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


@celery_app.task(name="app.services.workflow_runtime.schedules.workflow_schedule_fire")
def workflow_schedule_fire(
    job_id: int,
    schedule_id: str,
    slot: str,
    workflow_id: str,
    project_id: str,
    inputs_json: dict | None = None,
) -> str | None:
    """durable 触发体：认领 durable job → 创建 run → 收尾台账与溯源指针。

    重复投递（acks_late 重投 / 双 broker 消息）由 ``durable_job`` 入口
    守卫拒绝（AlreadyFinished）——run 只创建一次。台账行收尾在 run
    创建之后：triggered 记 run_id；异常路径标 failed + RUN_FAILED，
    durable job 本体由 ``durable_job`` 落 failed（可经 start_retry 重派，
    上限 max_retries）。

    安全与幂等（review P1-1/P1-2 清偿）：
    - **投递面校验**：任务体不信任消息 kwargs——先读 durable job 行，
      断言 ``task_type`` 与 ``parameters`` 逐键相等（不一致 = 伪造/错投
      消息 → AlreadyFinished，绝不用消息值触发 run）；
    - **重试幂等**：台账行已 ``triggered`` 且有 run_id（前次执行创建过
      run 但进程在 finish_job 前死亡）→ 跳过执行，直接以既有 run 收尾
      ——start_retry 重投不会重复执行 workflow。收尾前先经
      ``durable_job`` 认领（review F184：重入队行 ``worker_id=NULL``，
      不认领直接 ``finish_job`` 会被缺省围栏拒绝，行被 ack 却永久 queued）；
      入口守卫拒绝（已终态 / 他人持有 / 已取消）时行保持原状。
    """
    from sqlalchemy import select as _select

    from app.core.database import SessionLocal
    from app.models.db_model import AnalysisTask
    from app.services.jobs.worker import durable_job
    from app.services.workflow_runtime import schedules as SCHED
    from app.services.workflow_runtime.schedule_jobs import TASK_TYPE

    def _verify_message_against_job() -> str:
        """行参数交叉校验（权威 = job 行；消息只是寻址）。返回可信 run 触发
        参数；校验失败抛 AlreadyFinished（消息不作数，job 保持可重派）。"""
        with SessionLocal() as db:
            job = db.get(AnalysisTask, int(job_id))
            if job is None or job.task_type != TASK_TYPE:
                raise AlreadyFinished(
                    f"job {job_id} is not a {TASK_TYPE} job; message refused")
            params = job.parameters if isinstance(job.parameters, dict) else {}
            expected = {
                "schedule_id": str(schedule_id),
                "slot": str(slot),
                "workflow_id": str(workflow_id),
                "project_id": str(project_id),
            }
            for key, value in expected.items():
                if str(params.get(key, "")) != value:
                    raise AlreadyFinished(
                        f"job {job_id} parameter {key} mismatch; message refused")
            return str(params.get("schedule_id", schedule_id))

    def _ledger_run_if_already_triggered() -> str | None:
        """P1-2：前次执行已创建 run（台账 triggered）→ 返回该 run id，
        本次重投不重复执行 workflow。"""
        from app.models.project import WorkflowScheduleRun

        with SessionLocal() as db:
            row = db.execute(
                _select(WorkflowScheduleRun).where(
                    WorkflowScheduleRun.schedule_id == str(schedule_id),
                    WorkflowScheduleRun.slot == str(slot),
                )
            ).scalar_one_or_none()
            if row is not None and row.status == "triggered" and row.run_id:
                return str(row.run_id)
        return None

    try:
        _verify_message_against_job()
    except AlreadyFinished:
        raise
    trusted_schedule_id = str(schedule_id)
    already_run = _ledger_run_if_already_triggered()
    if already_run is not None:
        from app.services.jobs.worker import durable_job, finish_job

        logger.info(
            "[workflow-schedule] retry after crash: ledger already triggered "
            "schedule=%s slot=%s run=%s; skipping execution",
            schedule_id, slot, already_run,
        )
        # review F184：与正常执行通路同一纪律 —— 先认领（CAS + 入口守卫）
        # 再以认领身份收尾；finish_job 的缺省围栏是本进程 worker_identity()，
        # 而 start_retry 重入队的行 worker_id=NULL，不认领直接 finish 恒 0 行。
        try:
            with durable_job(job_id, session_factory=SessionLocal) as handle:
                finish_job(
                    job_id,
                    result={"run_id": already_run, "schedule_id": schedule_id,
                            "slot": slot, "skipped_execution": True},
                    session_factory=SessionLocal,
                    worker_id=handle.worker_id,
                    attempt=handle.attempt,
                )
        except AlreadyFinished:
            # 入口守卫拒绝：job 已终态（重复投递）/ 已被其它 worker 认领 /
            # 已取消 —— 行保持原状（durable_job 已逐案记日志）；台账 run 仍
            # 如实幂等返回。
            logger.info(
                "[workflow-schedule] crash-recovery finish skipped job_id=%s "
                "(terminal / claimed elsewhere / cancelled); row left untouched",
                job_id,
            )
        return already_run

    claim = {
        "schedule_id": trusted_schedule_id,
        "slot": slot,
        "workflow_id": workflow_id,
        "project_id": project_id,
        "inputs_json": dict(inputs_json or {}),
    }
    try:
        with durable_job(job_id, session_factory=SessionLocal) as handle:
            run_id = SCHED._default_trigger(claim)
            if not run_id:
                raise RuntimeError("workflow run could not be created")
            from app.models.project import WorkflowSchedule
            from datetime import datetime, timezone as dt_timezone

            with SessionLocal() as db:
                row = db.get(WorkflowSchedule, schedule_id)
                if row is not None:
                    row.last_run_id = run_id
                    row.last_run_at = datetime.now(dt_timezone.utc).replace(tzinfo=None)
                    db.commit()
            SCHED._ledger_finish(
                SessionLocal, schedule_id, slot,
                run_id=run_id, status="triggered",
            )
        # durable_job 正常退出不自动落终态——任务体拿到 run 后显式收尾
        # （与仓内其余 fire 任务同一纪律）。
        from app.services.jobs.worker import finish_job

        finish_job(
            job_id,
            result={"run_id": run_id, "schedule_id": schedule_id, "slot": slot},
            session_factory=SessionLocal,
            worker_id=handle.worker_id,
            attempt=handle.attempt,
        )
    except AlreadyFinished:
        # 重复投递 / 已认领 / 消息校验拒绝：台账已由首次执行收尾或本轮
        # 未触发——绝不改写历史。
        raise
    except Exception as exc:
        logger.warning(
            "[workflow-schedule] fire failed schedule=%s slot=%s: %s",
            schedule_id, slot, exc,
        )
        SCHED._ledger_finish(
            SessionLocal, schedule_id, slot,
            run_id=None, status="failed", error_code="RUN_FAILED",
        )
        raise
    return run_id


__all__ = ["workflow_schedule_fire", "workflow_schedule_tick"]
