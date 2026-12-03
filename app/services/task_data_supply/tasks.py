"""Durable-job execution body for task data supply.

The plan remains authoritative in SessionStore.  This module only adapts the
existing durable job runtime (claim, heartbeat, cancellation, retry, terminal
fencing) to that plan; it does not introduce another scheduler or plan store.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Optional

from app.services.task_queue import celery_app

logger = logging.getLogger(__name__)


def _run_coro(coro):
    """Run a coroutine from sync Celery/eager contexts without loop corruption."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        from app.core.async_runner import run_sync

        return run_sync(coro)

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _default_session_factory():
    from app.tools._utils import db_session

    return db_session()


def _job_snapshot(factory: Callable[[], Any], job_id: str | int) -> Optional[dict]:
    from app.services.jobs import DurableJobStore, coerce_status

    with factory() as db:
        row = DurableJobStore.get_sync(db, job_id)
        if row is None:
            return None
        return {
            "id": int(row.id),
            "status": coerce_status(row.status).value,
            "attempt": int(row.attempt or 1),
            "session_id": row.session_id,
            "creator_id": row.creator_id,
            "owner_token": row.owner_token,
            "org_id": row.org_id,
            "parameters": row.parameters if isinstance(row.parameters, dict) else {},
            "error_trace": row.error_trace,
        }


def _session_authorized(snapshot: dict, factory: Callable[[], Any]) -> bool:
    """Revalidate the durable job's ownership proof against current session state."""
    from app.models.db_model import Conversation

    session_id = str(snapshot.get("session_id") or "")
    if not session_id:
        return False
    with factory() as db:
        conv = db.get(Conversation, session_id)
        if conv is None:
            return False
        owner_id = snapshot.get("creator_id")
        if owner_id:
            return str(conv.user_id or "") == str(owner_id)
        # Anonymous jobs persist only the one-way verifier.  Compare the two
        # verifiers directly; never attempt to reconstruct a transport token.
        expected = conv.owner_token
        presented = snapshot.get("owner_token")
        return bool(expected and presented and str(expected) == str(presented))


def _load_plan(store, session_id: str, plan_id: str):
    return _run_coro(store.get_async(session_id, plan_id))


def _save_plan(store, session_id: str, plan) -> None:
    _run_coro(store.save_async(session_id, plan))


def _cancel_plan(store, session_id: str, plan_id: str, reason: str) -> None:
    _run_coro(store.cancel_async(session_id, plan_id, reason=reason))


def _bind_job_fields(plan, snapshot: dict, status: str, error: str = "") -> None:
    plan.job_id = str(snapshot["id"])
    plan.job_attempt = int(snapshot.get("attempt") or 1)
    plan.job_status = str(status or "")[:32]
    if error:
        plan.last_error = str(error)[:300]


def _reconcile_terminal(snapshot: dict, store) -> Optional[dict]:
    params = snapshot.get("parameters") or {}
    session_id = str(snapshot.get("session_id") or params.get("session_id") or "")
    plan_id = str(params.get("plan_id") or "")
    if not session_id or not plan_id:
        return None
    plan = _load_plan(store, session_id, plan_id)
    if plan is None:
        return None
    status = snapshot["status"]
    if status == "cancelled" and plan.state != "cancelled":
        _cancel_plan(store, session_id, plan_id, "durable job cancelled")
        plan = _load_plan(store, session_id, plan_id)
        if plan is None:
            return None
    if plan.state != "cancelled":
        _bind_job_fields(plan, snapshot, status, snapshot.get("error_trace") or "")
        _save_plan(store, session_id, plan)
    delivery_status = "cancelled" if status == "cancelled" else "already_finished"
    return {
        "status": delivery_status,
        "job_status": status,
        "job_id": str(snapshot["id"]),
        "attempt": snapshot["attempt"],
    }


def _record_failure(plan, snapshot: dict, store, session_id: str, message: str) -> None:
    if plan.state == "cancelled":
        return
    code = str(message or "TASK_SUPPLY_EXECUTION_FAILED")[:300]
    if plan.job_status == "failed" and plan.last_error == code:
        return
    _bind_job_fields(plan, snapshot, "failed", code)
    pending = next((step for step in plan.steps if step.outcome == "pending"), None)
    if pending is not None:
        from app.services.task_data_supply.supply_plan import SupplyPlanner

        SupplyPlanner().record_outcome(
            plan,
            pending.role,
            outcome="failed",
            disclosure=code,
        )
    _save_plan(store, session_id, plan)


def execute_durable_plan_job(
    job_id: str | int,
    *,
    session_factory: Optional[Callable[[], Any]] = None,
    celery_task: Any = None,
    fault_injector: Optional[Callable[[str, Any], None]] = None,
) -> dict:
    """Execute one claimed durable job against the current SessionStore plan."""
    from app.services.jobs import (
        AlreadyFinished,
        DurableJobStore,
        JobStatus,
        OperationCancelled,
        coerce_status,
        durable_job,
        finish_job,
    )
    from app.services.task_data_supply.discovery import get_task_supply_store
    from app.services.task_data_supply.execution import execute_plan_steps

    factory = session_factory or _default_session_factory
    snapshot = _job_snapshot(factory, job_id)
    if snapshot is None:
        return {"status": "not_found", "job_id": str(job_id)}
    store = get_task_supply_store()
    if coerce_status(snapshot["status"]) in {
        JobStatus.cancelled, JobStatus.completed, JobStatus.failed, JobStatus.stale,
    }:
        return _reconcile_terminal(snapshot, store) or {
            "status": "already_finished", "job_id": str(job_id),
        }

    params = snapshot.get("parameters") or {}
    session_id = str(snapshot.get("session_id") or params.get("session_id") or "")
    plan_id = str(params.get("plan_id") or "")
    raw_roles = params.get("roles") or []
    roles = {str(role) for role in raw_roles if str(role)} if isinstance(raw_roles, list) else set()
    caller_identity = (
        snapshot.get("creator_id"),
        str(snapshot["org_id"]) if snapshot.get("org_id") is not None else None,
    )

    try:
        with durable_job(
            job_id,
            session_factory=factory,
            celery_task=celery_task,
        ) as handle:
            handle.checkpoint()
            if not session_id or not plan_id:
                raise ValueError("TASK_SUPPLY_JOB_PARAMS_INVALID")
            if params.get("session_id") and str(params["session_id"]) != session_id:
                raise ValueError("TASK_SUPPLY_JOB_SESSION_MISMATCH")
            if not _session_authorized(snapshot, factory):
                raise RuntimeError(
                    "TASK_SUPPLY_AUTHORIZATION_REVALIDATION_FAILED: "
                    "session ownership changed or was revoked"
                )
            plan = _load_plan(store, session_id, plan_id)
            if plan is None:
                raise RuntimeError("TASK_SUPPLY_PLAN_NOT_FOUND: durable plan missing")
            if plan.state == "cancelled":
                with factory() as db:
                    DurableJobStore.request_cancel_sync(db, job_id)
                    db.commit()
                raise OperationCancelled("supply plan cancelled", job_id=str(job_id))

            _bind_job_fields(plan, snapshot, "running")
            _save_plan(store, session_id, plan)
            handle.progress(5, "执行任务数据供给计划", force=True)

            def _checkpoint() -> None:
                handle.checkpoint()

            def _progress(value: int, message: str) -> None:
                handle.progress(value, message)

            results, skipped = _run_coro(execute_plan_steps(
                session_id,
                plan,
                roles=roles,
                caller_identity=caller_identity,
                store=store,
                checkpoint=_checkpoint,
                progress=_progress,
                fault_injector=fault_injector,
            ))
            handle.checkpoint()
            plan = _load_plan(store, session_id, plan_id)
            if plan is None:
                raise RuntimeError("TASK_SUPPLY_PLAN_NOT_FOUND: plan vanished after execution")
            if plan.state == "cancelled":
                with factory() as db:
                    DurableJobStore.request_cancel_sync(db, job_id)
                    db.commit()
                raise OperationCancelled("supply plan cancelled", job_id=str(job_id))
            failed_row = next(
                (row for row in results
                 if row.get("outcome") == "failed"
                 or (row.get("code") and row.get("outcome") != "cancelled")),
                None,
            )
            if failed_row is not None:
                message = str(
                    failed_row.get("error")
                    or failed_row.get("code")
                    or "TASK_SUPPLY_EXECUTION_FAILED"
                )[:300]
                _bind_job_fields(plan, snapshot, "failed", message)
                _save_plan(store, session_id, plan)
                raise RuntimeError(message)

            _bind_job_fields(plan, snapshot, "completed")
            plan.last_error = ""
            _save_plan(store, session_id, plan)
            if fault_injector is not None:
                fault_injector("after_settlement_replay", plan)
            result = {
                "success": True,
                "plan_id": plan_id,
                "plan_state": plan.state,
                "results": results[:16],
                "skipped": skipped[:16],
            }
            status = finish_job(
                job_id,
                result=result,
                session_factory=factory,
                worker_id=handle.worker_id,
                attempt=handle.attempt,
            )
            if coerce_status(status) == JobStatus.cancelled:
                _cancel_plan(store, session_id, plan_id, "cancelled while settling job")
                return {"status": "cancelled", "job_id": str(job_id)}
            return {"status": "completed", "job_id": str(job_id), "result": result}

    except AlreadyFinished:
        latest = _job_snapshot(factory, job_id)
        if latest is not None:
            return _reconcile_terminal(latest, store) or {
                "status": "already_finished", "job_id": str(job_id),
            }
        return {"status": "already_finished", "job_id": str(job_id)}
    except OperationCancelled:
        if session_id and plan_id:
            _cancel_plan(store, session_id, plan_id, "durable job cancelled")
        return {"status": "cancelled", "job_id": str(job_id)}
    except Exception as exc:  # noqa: BLE001 - task boundary returns typed status
        message = f"{type(exc).__name__}: {exc}"[:300]
        if session_id and plan_id:
            plan = _load_plan(store, session_id, plan_id)
            if plan is not None:
                _record_failure(plan, snapshot, store, session_id, message)
        return {"status": "failed", "job_id": str(job_id), "error": message}


@celery_app.task(name="task_data_supply.execute_plan", bind=True, max_retries=0)
def task_data_supply_execute_task(self, job_id: int = 0, **_kwargs: Any) -> dict:
    """Celery adapter; durable row is the only trusted source of parameters."""
    return execute_durable_plan_job(int(job_id), celery_task=self)


__all__ = ["execute_durable_plan_job", "task_data_supply_execute_task"]
