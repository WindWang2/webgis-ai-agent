"""批次提交 —— 计划 → durable job（幂等；复用 build_execution_key 门法）。

职责（WP2）：
- manifest 构建（executor 从 job 行读取；不进 Celery 消息体，规避
  dispatch_spec 截断）；
- 幂等键 = ``(batch_production, source_session, {plan_fingerprint},
  owner, org)`` —— 重复提交回同一 job 行（``analysis_task_reused``），
  不重复写任何分析资产；
- owner 三元组从显式参数传入（REST/工具面各自鉴权后调用；不依赖
  contextvar origin —— Celery worker 无请求上下文）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from app.services.batch_production.executor import build_manifest
from app.services.jobs.submit import build_execution_key, submit_durable_job

logger = logging.getLogger(__name__)

#: durable job 的 task_type（≤50 字符；幂等键前缀）。
BATCH_TASK_TYPE = "batch_production"


def submit_batch_run(
    *, request_dict: Dict[str, Any], plan: Dict[str, Any],
    owner_id: Optional[str] = None,
    owner_token: Optional[str] = None, session_id: Optional[str] = None,
    org_id: Optional[str] = None, project_id: Optional[str] = None,
    owner_scope: str = "",
) -> Dict[str, Any]:
    """提交批次 durable job（幂等）。

    ``owner_scope`` 进 manifest（executor 在 worker 进程重建 owner 语境；
    REST 路径已在鉴权层验证归属）。返回 submit_durable_job 的工具面
    dict（status/job_id/task_id/idempotent_reuse）。
    """
    from app.services import batch_production as _pkg  # noqa: F401

    manifest = build_manifest(request_dict=request_dict, plan=plan)
    manifest["owner_scope"] = owner_scope
    if org_id:
        manifest["org_id"] = org_id

    fingerprint = str(plan.get("fingerprint") or "")
    idem_params = {
        "plan_fingerprint": fingerprint,
        "model_slug": manifest["model_slug"],
        "children_count": len(manifest["children"]),
    }
    idem_key = build_execution_key(
        BATCH_TASK_TYPE, session_id or manifest.get("source_session_id") or None,
        idem_params, owner_id=owner_id, org_id=org_id)

    params = {
        # 幂等键人读摘要（脱敏由 jobs redaction 统一处理）
        "plan_fingerprint": fingerprint,
        "model_slug": manifest["model_slug"],
        "children_count": len(manifest["children"]),
        "failure_policy": manifest["failure_policy"],
        "max_concurrency": manifest["max_concurrency"],
        # manifest 是 executor 的事实源（JSON 列，无 dispatch 截断风险）
        "manifest": manifest,
    }

    from app.services.batch_production.tasks import run_batch_production

    result = submit_durable_job(
        celery_task=run_batch_production,
        task_type=BATCH_TASK_TYPE,
        display_name=(f"批量生产 {manifest['model_slug']} "
                      f"×{len(manifest['children'])}")[:120],
        params=params,
        kind=_batch_job_kind(),
        session_id=session_id or manifest.get("source_session_id") or None,
        idempotent=True,
        max_retries=3,
    )
    if not result.get("idempotent_reuse"):
        logger.info(
            "[batch] submitted job=%s children=%s fp=%s",
            result.get("job_id"), len(manifest["children"]), fingerprint)
    return result


def _batch_job_kind():
    from app.services.jobs.lifecycle import JobKind

    return JobKind.batch_production


__all__ = ["submit_batch_run", "BATCH_TASK_TYPE"]
