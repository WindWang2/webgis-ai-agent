"""Task-supply ↔ existing durable job runtime adapter.

This is intentionally a thin bridge: ``AnalysisTask``/``DurableJobStore`` own
execution lifecycle, while ``TaskSupplyStore`` remains the plan authority.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _org_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def submit_plan_execution(
    *,
    session_id: str,
    plan,
    roles: set[str],
    caller_identity: Optional[tuple[Optional[str], Optional[str]]] = None,
    owner_token: Optional[str] = None,
) -> dict[str, Any]:
    """Submit/reuse one durable job; safe to call from a worker thread."""
    from app.services.jobs.context import JobOrigin, current_origin, use_origin
    from app.services.jobs.lifecycle import JobKind
    from app.services.jobs.submit import submit_durable_job
    from app.services.task_data_supply.tasks import task_data_supply_execute_task

    origin = current_origin()
    user_id, org_id = caller_identity or (None, None)
    if origin is None:
        origin = JobOrigin(
            session_id=session_id,
            owner_id=user_id,
            owner_token=owner_token,
            org_id=_org_int(org_id),
        )
    else:
        origin = origin.child(
            session_id=session_id,
            owner_id=user_id if user_id is not None else origin.owner_id,
            owner_token=owner_token or origin.owner_token,
            org_id=_org_int(org_id) if org_id is not None else origin.org_id,
        )
    params = {
        "plan_id": plan.plan_id,
        "roles": sorted(roles),
        "requirement_id": plan.requirement.requirement_id,
    }
    with use_origin(origin):
        return submit_durable_job(
            celery_task=task_data_supply_execute_task,
            task_type="task_data_supply",
            display_name="任务数据供给",
            params=params,
            task_kwargs={
                "session_id": session_id,
                "plan_id": plan.plan_id,
                "roles": sorted(roles),
            },
            kind=JobKind.task_data_supply,
            session_id=session_id,
            max_retries=3,
        )


def _job_row(job_id: str) -> Optional[dict[str, Any]]:
    from app.services.jobs import DurableJobStore, coerce_status
    from app.tools._utils import db_session

    with db_session() as db:
        row = DurableJobStore.get_sync(db, job_id)
        if row is None:
            return None
        summary = row.result_summary if isinstance(row.result_summary, dict) else {}
        return {
            "job_id": str(row.id),
            "job_status": coerce_status(row.status).value,
            "job_attempt": int(row.attempt or 1),
            "success": summary.get("success"),
            "results": summary.get("results") or [],
            "skipped": summary.get("skipped") or [],
            "error": row.error_trace,
        }


async def submit_plan_execution_async(
    *,
    session_id: str,
    plan,
    roles: set[str],
    caller_identity: Optional[tuple[Optional[str], Optional[str]]] = None,
    owner_token: Optional[str] = None,
) -> dict[str, Any]:
    """Async route/tool facade; persists the job mapping without owning state."""
    from app.services.task_data_supply.discovery import get_task_supply_store

    submitted = await asyncio.to_thread(
        submit_plan_execution,
        session_id=session_id,
        plan=plan,
        roles=roles,
        caller_identity=caller_identity,
        owner_token=owner_token,
    )
    job_id = str(submitted.get("job_id") or "")
    row = await asyncio.to_thread(_job_row, job_id) if job_id else None
    store = get_task_supply_store()
    durable = await store.get_async(session_id, plan.plan_id)
    if durable is not None and durable.state != "cancelled":
        durable.job_id = job_id
        durable.job_attempt = int((row or {}).get("job_attempt") or 1)
        durable.job_status = str((row or {}).get("job_status") or "queued")
        durable.last_error = str((row or {}).get("error") or "")[:300]
        await store.save_async(session_id, durable)
        plan = durable
    return {
        **submitted,
        "job_status": str((row or {}).get("job_status") or "queued"),
        "job_attempt": int((row or {}).get("job_attempt") or 1),
        "success": (row or {}).get("success"),
        "results": list((row or {}).get("results") or [])[:16],
        "skipped": list((row or {}).get("skipped") or [])[:16],
        "plan_state": plan.state,
    }


async def reconcile_plan_job(session_id: str, plan):
    """Refresh job observability from the durable row; never override cancellation."""
    if not plan.job_id or plan.state == "cancelled":
        return plan
    row = await asyncio.to_thread(_job_row, plan.job_id)
    if row is None:
        return plan
    from app.services.task_data_supply.discovery import get_task_supply_store

    plan.job_attempt = int(row["job_attempt"])
    plan.job_status = str(row["job_status"])
    plan.last_error = str(row.get("error") or "")[:300]
    store = get_task_supply_store()
    if row["job_status"] == "cancelled":
        await store.cancel_async(session_id, plan.plan_id, reason="durable job cancelled")
    else:
        await store.save_async(session_id, plan)
    return plan


def request_plan_job_cancel(plan) -> None:
    """Ask the existing durable runtime to stop; plan cancellation stays authoritative."""
    if not plan.job_id:
        return
    from app.services.jobs import DurableJobStore
    from app.services.jobs.cancellation import registry as cancellation_registry
    from app.tools._utils import db_session

    with db_session() as db:
        DurableJobStore.request_cancel_sync(db, plan.job_id)
        db.commit()
    cancellation_registry.cancel(plan.job_id, "supply plan cancelled")


async def request_plan_job_cancel_async(plan) -> None:
    await asyncio.to_thread(request_plan_job_cancel, plan)


__all__ = [
    "submit_plan_execution",
    "submit_plan_execution_async",
    "reconcile_plan_job",
    "request_plan_job_cancel",
    "request_plan_job_cancel_async",
]
