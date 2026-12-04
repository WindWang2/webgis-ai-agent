"""单 child 选择性重试 —— 小 durable job + receipt 合并回父批次。

纪律（WP2c）：
- 父批次**终态**才可重试（REST 层 409 挡活跃父）—— 活跃父的
  result_summary 由 executor 单写者持有，绕开写会引入双写者；
- 重试 = 同一 child_key 开**新 attempt**（新 child session、新实例行），
  既有 receipt/实例永不覆写（审计链完整）；
- 合并 = 父 result_summary 的 children 数组追加 + counts 重算
  （read-modify-write 单事务；父已终态无并发写者）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


def retry_single_child(job_id: int, child_key: str,
                       owner_scope: str = "") -> Dict[str, Any]:
    """提交单 child 重试 durable job（eager 模式下同步完成）。"""
    from app.services.batch_production.executor import (
        BatchExecutionError,
        load_manifest,
    )
    from app.services.jobs.lifecycle import JobKind
    from app.services.jobs.store import DurableJobStore
    from app.services.jobs.submit import submit_durable_job
    from app.tools._utils import db_session

    with db_session() as db:
        row = DurableJobStore.get_sync(db, int(job_id))
        parameters = getattr(row, "parameters", None) if row is not None \
            else None
        parent_summary = getattr(row, "result_summary", None) \
            if row is not None else None
        parent_session = getattr(row, "session_id", "") \
            if row is not None else ""
        # manifest ref/fp 在 task_kwargs（submit 幂等参数只含稳定字段）
        ds = getattr(row, "dispatch_spec", None) if row is not None else None
        kw = ds.get("kwargs") if isinstance(ds, dict) else None
        if isinstance(parameters, dict) and isinstance(kw, dict):
            for k in ("manifest_ref", "manifest_fp"):
                if kw.get(k) and not parameters.get(k):
                    parameters[k] = kw[k]
    if row is None:
        return {"ok": False, "code": "JOB_NOT_FOUND", "detail": str(job_id)}
    try:
        manifest = load_manifest(parameters,
                                 source_session_id=str(parent_session or ""))
    except BatchExecutionError as exc:
        return {"ok": False, "code": exc.code, "detail": exc.detail}
    spec = next((c for c in manifest["children"]
                 if c["key"] == child_key), None)
    if spec is None:
        return {"ok": False, "code": "CHILD_NOT_FOUND", "detail": child_key}

    prior_attempts = [
        c for c in (parent_summary or {}).get("children", [])
        if isinstance(c, dict) and c.get("child_key") == child_key]
    next_attempt = (max((int(c.get("attempt") or 0)
                         for c in prior_attempts), default=0) + 1)
    # 已成功 child 不可无守卫重跑（重跑失败会把最新 attempt 拉回 failed，
    # 回退成功计数）—— 显式重跑已成功 child 需走"新批次"。
    latest_status = ""
    if prior_attempts:
        latest = max(prior_attempts,
                     key=lambda c: int(c.get("attempt") or 0))
        latest_status = str(latest.get("status") or "")
    if latest_status == "succeeded":
        return {"ok": False, "code": "CHILD_ALREADY_SUCCEEDED",
                "detail": f"{child_key} 最新 attempt 已 succeeded；"
                          "重跑请提交新批次（新 execution key）"}
    # 会话名序数 = manifest 内 child 下标（与 executor 同构；
    # 固定 0 会让并发重试的不同 child 落同一 session → supersede 假失败）
    child_ordinal = next(
        (i for i, c in enumerate(manifest["children"])
         if c["key"] == child_key), 0)
    child_manifest = dict(manifest)
    child_manifest["children"] = [spec]
    child_manifest["failure_policy"] = "continue_independent"

    params = {
        "parent_job_id": int(job_id),
        "child_key": child_key,
        "attempt": next_attempt,
        "child_ordinal": child_ordinal,
        "manifest": child_manifest,
        "task_type": "batch_child_retry",
    }
    from app.services.batch_production.tasks import retry_batch_child_task

    result = submit_durable_job(
        celery_task=retry_batch_child_task,
        task_type="batch_child_retry",
        display_name=f"重试批次 child {child_key[:48]}"[:120],
        params=params,
        kind=JobKind.batch_production,
        session_id=parent_session or None,
        idempotent=True,
        max_retries=3,
    )
    return {
        "ok": True,
        "status": str(result.get("status") or ""),
        "attempt": next_attempt,
        "job_id": str(result.get("job_id") or ""),
        "message": str(result.get("message") or ""),
    }


def execute_child_retry(parent_job_id: int, child_key: str,
                        attempt: int, child_manifest: Dict[str, Any],
                        job: Any = None,
                        child_ordinal: int = 0) -> Dict[str, Any]:
    """任务体：跑单 child → 合并 receipt 回父 result_summary。

    合并纪律：读父行（单事务）→ 追加/替换同 attempt receipt → 重算
    counts → 写回。父已终态 ⇒ 无并发 executor 写者。
    """
    from app.services.batch_production.executor import (
        default_child_runner,
        summarize_receipts,
    )
    from app.services.model_authoring.service import get_service \
        as _get_authoring
    from app.services.workflow_runtime.service import get_service \
        as _get_runtime
    from app.tools._utils import db_session
    from sqlalchemy import update as _sa_update

    from app.models.db_model import AnalysisTask

    authoring = _get_authoring()
    runtime = _get_runtime()
    spec = child_manifest["children"][0]

    async def _run() -> Dict[str, Any]:
        ctx = {
            "job_id": parent_job_id,
            "child_index": int(child_ordinal),
            "child_key": child_key,
            "attempt": attempt,
            "spec": spec,
            "source_session_id": child_manifest["source_session_id"],
            "owner_scope": child_manifest.get("owner_scope") or "",
            "org_id": child_manifest.get("org_id") or None,
            "project_id": child_manifest["project_id"],
            "model_slug": child_manifest["model_slug"],
            "package": child_manifest["package"],
            "deadline_per_child_s": child_manifest["deadline_per_child_s"],
            "cancel_event": None,
            "instance_slot": {"instance_id": ""},
        }
        return await default_child_runner(
            ctx, authoring=authoring, runtime=runtime)

    from app.core.async_runner import run_sync

    receipt = run_sync(_run())
    receipt.setdefault("child_key", child_key)
    receipt.setdefault("attempt", attempt)
    receipt.setdefault("duration_ms", 0)

    with db_session() as db:
        # FOR UPDATE：并发 child-retry 的合并单写者化（PG 行锁；
        # SQLite 库级锁等效）—— 双写者丢 receipt 是审计链损坏。
        row = db.get(AnalysisTask, int(parent_job_id), with_for_update=True)
        if row is None:
            return {"ok": False, "code": "PARENT_NOT_FOUND",
                    "detail": str(parent_job_id)}
        summary = row.result_summary \
            if isinstance(row.result_summary, dict) else {}
        children = [c for c in (summary.get("children") or [])
                    if isinstance(c, dict)]
        # 同 (child_key, attempt) 幂等替换；否则追加
        children = [c for c in children
                    if not (c.get("child_key") == child_key
                            and int(c.get("attempt") or 0) == attempt)]
        children.append(receipt)
        children.sort(key=lambda c: str(c.get("child_key") or ""))
        new_summary = dict(summary)
        new_summary["children"] = children
        new_summary.update(summarize_receipts(children))
        # 汇总行/totals 基于 attempt-1 证据 —— retry 后标记 stale，
        # 诚实口径（counts 是新的；rows/totals 未重算）。
        batch = new_summary.get("batch")
        if isinstance(batch, dict):
            batch["summary_stale"] = True
            new_summary["batch"] = batch
        db.execute(
            _sa_update(AnalysisTask)
            .where(AnalysisTask.id == int(parent_job_id))
            .values(result_summary=new_summary))
        db.commit()
    return {"ok": True, "receipt": receipt}


__all__ = ["retry_single_child", "execute_child_retry"]
