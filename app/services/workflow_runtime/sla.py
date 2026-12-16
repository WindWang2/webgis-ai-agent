"""运行 SLA 监控（ADR-0341 WP4）—— 声明 / 读路径评估 / 事件 / 达成率。

``workflow_slas``：project / workflow 目标维度（与 ``workflow_budgets``
同款 scope 词表）× 三项判据（均可空 = 该项不判）：
- ``max_duration_ms``：最大运行时长（``started_at → completed_at``，
  终态 run）；
- ``min_success_rate``：窗口内终态 run 成功率下限（created_at 起算，
  与指标窗口同源）；
- ``max_queue_minutes``：最大排队时长——**仅调度 run 有排队证据面**
  （``workflow_schedule_runs.triggered_at → run.started_at``）；手工 run
  无排队证据 → 该项跳过（``queue_evidence: none`` 诚实披露，不造数）。

评估（读路径物化纪律——**不改执行引擎**，``workflow_engine.py`` 非
本波所有权，与 v5 成本归集同款）：终态 run 的第一次 SLA 面读取
（指标端点 / SLA 面板）经 ``evaluate_slas_for_run`` 旁路评估：
- 幂等位：``last_evaluated_run_id``——同一 run 至多评估一次；
- 状态机：``NULL/ok → breached`` 发 ``sla_breached``；``breached → ok``
  发 ``sla_recovered``；首评即 ok 不发事件（无先前违约证据）；
- 事件 = ``workflow_notifications`` typed 通知（SAVEPOINT 旁路面）。

指标（达成率）：``sla_compliance``——窗口内终态 run 中 SLA 达成（评估
判据全过）占比 + 违约分布（诚实面：``evaluated_runs=0`` → rate=None）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta as dt_timedelta, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import WorkflowRun
from app.models.workflow_governance import WorkflowSla
from app.services.project_service import ProjectService

#: 状态机词表。
SLA_STATE_OK = "ok"
SLA_STATE_BREACHED = "breached"

#: 通知类型（notifications.py 词表同源引用）。
_NOTIFICATION_BREACHED = "sla_breached"
_NOTIFICATION_RECOVERED = "sla_recovered"

#: 成功率下限词表界（0 < rate <= 1）。
_MIN_RATE, _MAX_RATE = 0.0, 1.0


class SlaError(Exception):
    """typed SLA 错误（路由映射：NOT_FOUND→404，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


# ── CRUD ────────────────────────────────────────────────────────────────


def _validate_criteria(
    *,
    max_duration_ms: Optional[int],
    min_success_rate: Optional[float],
    max_queue_minutes: Optional[int],
) -> None:
    if max_duration_ms is not None and (not isinstance(max_duration_ms, int) or max_duration_ms <= 0):
        raise SlaError("SLA_DURATION_INVALID", "max_duration_ms 必须是正整数（毫秒）")
    if min_success_rate is not None and (
            not isinstance(min_success_rate, (int, float))
            or isinstance(min_success_rate, bool)
            or not (_MIN_RATE < float(min_success_rate) <= _MAX_RATE)):
        raise SlaError("SLA_RATE_INVALID", "min_success_rate 必须在 (0, 1] 区间")
    if max_queue_minutes is not None and (not isinstance(max_queue_minutes, int) or max_queue_minutes <= 0):
        raise SlaError("SLA_QUEUE_INVALID", "max_queue_minutes 必须是正整数（分钟）")


def create_sla(
    db: Session,
    *,
    project_id: str,
    scope: str,
    max_duration_ms: Optional[int] = None,
    min_success_rate: Optional[float] = None,
    max_queue_minutes: Optional[int] = None,
    workflow_id: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowSla:
    """创建 SLA 声明（写守卫；至少一项判据；scope=workflow 同项目校验）。"""
    if scope not in ("project", "workflow"):
        raise SlaError("SLA_SCOPE_INVALID", "scope 必须是 project 或 workflow")
    _validate_criteria(
        max_duration_ms=max_duration_ms,
        min_success_rate=min_success_rate,
        max_queue_minutes=max_queue_minutes)
    if (max_duration_ms is None and min_success_rate is None
            and max_queue_minutes is None):
        raise SlaError("SLA_CRITERIA_REQUIRED",
                       "至少声明一项判据（max_duration_ms / min_success_rate / max_queue_minutes）")
    if not ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        raise SlaError("PROJECT_NOT_WRITABLE", "Project not found")
    if scope == "workflow":
        from app.models.project import Workflow

        if not workflow_id:
            raise SlaError("SLA_WORKFLOW_REQUIRED", "scope=workflow 需要 workflow_id")
        workflow = db.execute(
            select(Workflow).where(
                Workflow.id == workflow_id, Workflow.project_id == project_id)
        ).scalar_one_or_none()
        if workflow is None:
            raise SlaError("WORKFLOW_NOT_FOUND", "Workflow not found")
    else:
        workflow_id = None
    row = WorkflowSla(
        id=f"wsla_{uuid.uuid4().hex[:20]}",
        scope=scope,
        project_id=project_id,
        workflow_id=workflow_id,
        max_duration_ms=max_duration_ms,
        min_success_rate=float(min_success_rate) if min_success_rate is not None else None,
        max_queue_minutes=max_queue_minutes,
        enabled=True,
        created_by=user_id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_slas(
    db: Session,
    *,
    project_id: str,
    workflow_id: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[WorkflowSla]:
    """项目 SLA 清单（读守卫；可选 workflow 过滤）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise SlaError("PROJECT_NOT_WRITABLE", "Project not found")
    stmt = select(WorkflowSla).where(WorkflowSla.project_id == project_id)
    if workflow_id is not None:
        stmt = stmt.where(WorkflowSla.workflow_id == workflow_id)
    return list(
        db.execute(stmt.order_by(WorkflowSla.created_at.desc())).scalars().all()
    )


def update_sla(
    db: Session,
    sla_id: str,
    *,
    enabled: Optional[bool] = None,
    max_duration_ms: Optional[int] = None,
    min_success_rate: Optional[float] = None,
    max_queue_minutes: Optional[int] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowSla:
    """更新 SLA（判据 / 启停；写守卫）。"""
    row = db.get(WorkflowSla, sla_id)
    if row is None:
        raise SlaError("SLA_NOT_FOUND", "SLA not found")
    if not ProjectService.get_project_for_write(
            db, row.project_id, user_id, org_id):
        raise SlaError("PROJECT_NOT_WRITABLE", "Project not found")
    _validate_criteria(
        max_duration_ms=max_duration_ms,
        min_success_rate=min_success_rate,
        max_queue_minutes=max_queue_minutes)
    if max_duration_ms is not None:
        row.max_duration_ms = max_duration_ms
    if min_success_rate is not None:
        row.min_success_rate = float(min_success_rate)
    if max_queue_minutes is not None:
        row.max_queue_minutes = max_queue_minutes
    if enabled is not None:
        row.enabled = bool(enabled)
    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return row


def delete_sla(
    db: Session, sla_id: str, *,
    user_id: Optional[str] = None, org_id: Optional[int] = None,
) -> None:
    """删除 SLA（通知账保留——append-only 证据）。"""
    row = db.get(WorkflowSla, sla_id)
    if row is None:
        raise SlaError("SLA_NOT_FOUND", "SLA not found")
    if not ProjectService.get_project_for_write(
            db, row.project_id, user_id, org_id):
        raise SlaError("PROJECT_NOT_WRITABLE", "Project not found")
    db.delete(row)
    db.commit()


# ── 评估（读路径物化面）──────────────────────────────────────────────────


def _run_duration_ms(run: WorkflowRun) -> Optional[int]:
    """运行时长（started_at → completed_at；非终态/缺时间戳 → None）。"""
    if run.started_at is None or run.completed_at is None:
        return None
    delta = run.completed_at - run.started_at
    return max(0, int(delta.total_seconds() * 1000))


def _run_queue_minutes(
    db: Session, run: WorkflowRun,
) -> tuple[Optional[float], str]:
    """排队时长 + 证据披露（仅调度 run 有 triggered_at 证据面）。

    返回 (分钟数或 None, evidence)：手工 run → (None, 'none') 诚实披露
    （不造数）；调度 run 有 triggered_at → 实测分钟（负值截 0）。"""
    if run.started_at is None:
        return None, "none"
    from app.models.project import WorkflowScheduleRun

    sched = db.execute(
        select(WorkflowScheduleRun).where(
            WorkflowScheduleRun.run_id == str(run.id))
    ).scalars().first()
    if sched is None or getattr(sched, "triggered_at", None) is None:
        return None, "none"
    delta = run.started_at - sched.triggered_at
    return max(0.0, delta.total_seconds() / 60.0), "schedule_triggered_at"


def _violations(
    db: Session,
    sla: WorkflowSla,
    run: WorkflowRun,
    success_rate: Optional[float],
) -> List[str]:
    """单 run 违约判据清单（空 = 达成）。成功率判据按窗口口径对齐。"""
    out: List[str] = []
    if sla.max_duration_ms is not None:
        duration = _run_duration_ms(run)
        # 非终态/缺时间戳不造数：时长判据跳过（不视为违约）。
        if duration is not None and duration > int(sla.max_duration_ms):
            out.append("max_duration_ms")
    if sla.min_success_rate is not None and success_rate is not None:
        if float(success_rate) < float(sla.min_success_rate):
            out.append("min_success_rate")
    if sla.max_queue_minutes is not None:
        minutes, evidence = _run_queue_minutes(db, run)
        if evidence != "none" and minutes is not None \
                and minutes > float(sla.max_queue_minutes):
            out.append("max_queue_minutes")
    return out


def _window_success_rate(
    db: Session, sla: WorkflowSla, *, window_days: int = 30,
) -> Optional[float]:
    """SLA 目标域窗口内终态 run 成功率（created_at 窗口 + 域对齐）。"""
    since = _utcnow() - dt_timedelta(days=max(1, min(int(window_days), 365)))
    stmt = select(WorkflowRun.status).where(
        WorkflowRun.status.in_(("completed", "failed")),
        WorkflowRun.created_at >= since)
    if sla.scope == "workflow":
        stmt = stmt.where(WorkflowRun.workflow_id == sla.workflow_id)
    else:
        stmt = stmt.where(WorkflowRun.project_id == sla.project_id)
    statuses = list(db.execute(stmt).scalars().all())
    if not statuses:
        return None
    ok = sum(1 for s in statuses if s == "completed")
    return ok / len(statuses)


def evaluate_slas_for_run(db: Session, run: WorkflowRun) -> List[Dict[str, Any]]:
    """终态 run 的 SLA 旁路评估（读路径入口调用；幂等 + 状态机事件）。

    对目标域匹配的**启用** SLA（scope=workflow 精确匹配；scope=project
    匹配项目全量）：``last_evaluated_run_id == run.id`` 跳过（每 run 至
    多一次）；判据违约 → ``last_state=breached`` + ``sla_breached``
    通知（首评违约同样发——首评即违约是真实的第一次违约证据）；全过 →
    ``ok``（先前 breached → ``sla_recovered`` 通知；首评 ok 不发）。
    返回动作清单（测试/调用方审计面）。
    """
    if (run.status or "") not in ("completed", "failed"):
        return []
    slas = list(
        db.execute(
            select(WorkflowSla).where(
                WorkflowSla.enabled.is_(True),
                WorkflowSla.project_id == (run.project_id or ""),
            )
        ).scalars().all()
    )
    if not slas:
        return []
    actions: List[Dict[str, Any]] = []
    from app.services.workflow_runtime.notifications import record_notification

    # review P1-3：窗口成功率按**目标域**缓存（(scope, workflow_id) 键）——
    # workflow 域 SLA 与 project 域 SLA 混布时不得互用彼此的成功率。
    rate_cache: Dict[tuple, Optional[float]] = {}
    for sla in slas:
        if sla.scope == "workflow" and sla.workflow_id != run.workflow_id:
            continue
        if sla.last_evaluated_run_id == str(run.id):
            continue  # 每 run 至多评估一次（幂等位）
        domain_key = (sla.scope, sla.workflow_id if sla.scope == "workflow" else None)
        if sla.min_success_rate is not None:
            if domain_key not in rate_cache:
                rate_cache[domain_key] = _window_success_rate(db, sla)
        success_rate = rate_cache.get(domain_key)
        violations = _violations(db, sla, run, success_rate)
        prev_state = sla.last_state
        new_state = SLA_STATE_BREACHED if violations else SLA_STATE_OK
        sla.last_state = new_state
        sla.last_evaluated_run_id = str(run.id)
        sla.last_evaluated_at = _utcnow()
        notification_type: Optional[str] = None
        if violations:
            notification_type = _NOTIFICATION_BREACHED
        elif prev_state == SLA_STATE_BREACHED:
            notification_type = _NOTIFICATION_RECOVERED
        if notification_type:
            record_notification(
                db,
                project_id=sla.project_id,
                notification_type=notification_type,
                payload={
                    "sla_id": sla.id,
                    "scope": sla.scope,
                    "workflow_id": sla.workflow_id,
                    "run_id": str(run.id),
                    "violations": violations,
                    "prev_state": prev_state,
                    "success_rate": success_rate,
                },
            )
        actions.append({
            "sla_id": sla.id,
            "prev_state": prev_state,
            "state": new_state,
            "violations": violations,
            "notified": notification_type,
        })
    db.commit()
    return actions


def evaluate_slas_safely(db: Session, run: WorkflowRun) -> None:
    """SLA 旁路评估包装（失败 rollback + 告警，不阻断读路径）。"""
    try:
        evaluate_slas_for_run(db, run)
    except Exception:  # pragma: no cover - SLA 旁路面不炸读路径
        db.rollback()
        import logging

        logging.getLogger(__name__).warning(
            "[workflow-sla] evaluation failed run=%s", run.id, exc_info=True)


# ── 达成率（指标面）──────────────────────────────────────────────────────


def sla_compliance(
    db: Session,
    *,
    project_id: str,
    workflow_id: Optional[str] = None,
    window_days: int = 30,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Dict[str, Any]:
    """SLA 达成率（指标端点 additive 面；诚实降级）。

    窗口内终态 run × 目标域启用 SLA 的判据重放（**不消费状态机位**——
    达成率是窗口聚合证据，评估副作用只走 ``evaluate_slas_for_run``）；
    无样本 → ``rate=None``（不产假数）。排队判据仅对有证据面的 run 生效。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise SlaError("PROJECT_NOT_WRITABLE", "Project not found")
    slas = [
        s for s in list_slas(db, project_id=project_id, user_id=user_id, org_id=org_id)
        if s.enabled and (workflow_id is None or s.scope == "project"
                          or s.workflow_id == workflow_id)
    ]
    since = _utcnow() - dt_timedelta(days=max(1, min(int(window_days), 365)))
    window_clause = WorkflowRun.status.in_(("completed", "failed"))         & (WorkflowRun.created_at >= since)
    if workflow_id is not None:
        window_clause = window_clause & (WorkflowRun.workflow_id == workflow_id)
    else:
        window_clause = window_clause & (WorkflowRun.project_id == project_id)
    runs = list(db.execute(select(WorkflowRun).where(window_clause)).scalars().all())
    # review P3-10：分母只计 **SLA 覆盖域** 的 run（workflow 域 SLA 只对
    # 其目标 workflow；无 project 域 SLA 时其他 workflow 的 run 不抬升率）。
    covered_workflows = {s.workflow_id for s in slas if s.scope == "workflow"}
    has_project_sla = any(s.scope == "project" for s in slas)
    runs = [
        r for r in runs
        if has_project_sla or (r.workflow_id in covered_workflows)
    ]
    if not runs or not slas:
        return {"sla_count": len(slas), "evaluated_runs": 0, "compliant_runs": 0,
                "rate": None, "breach_reasons": {}}
    compliant = 0
    reasons: Dict[str, int] = {}
    for run in runs:
        run_ok = True
        for sla in slas:
            if sla.scope == "workflow" and sla.workflow_id != run.workflow_id:
                continue
            success_rate = None
            if sla.min_success_rate is not None:
                success_rate = _window_success_rate(db, sla, window_days=window_days)
            violations = _violations(db, sla, run, success_rate)
            if violations:
                run_ok = False
                for v in violations:
                    reasons[v] = reasons.get(v, 0) + 1
        if run_ok:
            compliant += 1
    return {
        "sla_count": len(slas),
        "evaluated_runs": len(runs),
        "compliant_runs": compliant,
        "rate": compliant / len(runs),
        "breach_reasons": reasons,
    }


def sla_view(row: WorkflowSla) -> Dict[str, Any]:
    """SLA 响应投影（判据 + 状态机位如实披露）。"""
    return {
        "id": row.id,
        "scope": row.scope,
        "project_id": row.project_id,
        "workflow_id": row.workflow_id,
        "max_duration_ms": row.max_duration_ms,
        "min_success_rate": row.min_success_rate,
        "max_queue_minutes": row.max_queue_minutes,
        "enabled": bool(row.enabled),
        "last_state": row.last_state,
        "last_evaluated_run_id": row.last_evaluated_run_id,
        "last_evaluated_at": str(row.last_evaluated_at or ""),
        "created_by": row.created_by,
        "created_at": str(row.created_at or ""),
        "updated_at": str(row.updated_at or ""),
    }


__all__ = [
    "SLA_STATE_BREACHED",
    "SLA_STATE_OK",
    "SlaError",
    "create_sla",
    "delete_sla",
    "evaluate_slas_for_run",
    "evaluate_slas_safely",
    "list_slas",
    "sla_compliance",
    "sla_view",
    "update_sla",
]
