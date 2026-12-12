"""Workflow 指标面（ADR-0331/0334）。

两块并存、互不依赖：
- 既有 dispatch gauge（V5 instance 面的进程内容量）；
- ADR-0331 运行指标（``workflow_runs`` 数据面的窗口聚合）——
  :func:`workflow_run_metrics` 纯 SQL 读 + Python 百分位，诚实降级：
  无样本/分母为零的维度返回 None，不编造数值。
- ADR-0334 WP6 时间序列：:func:`workflow_run_metrics_series` 把同一
  窗口按 hour/day 桶切分，每桶独立套用同一聚合口径（含空桶）。
"""
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Dict, List, Optional, Tuple

from prometheus_client import Gauge
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import WorkflowRun
from app.schemas.workflow_schedule_schema import (
    FailureReasonCount,
    MetricSeriesPoint,
    WorkflowRunMetricsResponse,
)
from app.services.workflow_runtime import sla
from app.services.workflow_runtime.run_costs import (
    materialize_run_costs,
    run_cost_block,
)

DISPATCH_ACTIVE = Gauge(
    "workflow_dispatch_slots_in_use",
    "Workflow dispatch slots currently held in this process.",
)
DISPATCH_CAPACITY = Gauge(
    "workflow_dispatch_slots_per_loop",
    "Configured workflow dispatch capacity per event loop.",
)

logger = logging.getLogger(__name__)

#: 失败原因归一化截断（error_message 首行前缀；有界响应）。
_REASON_MAX = 64
#: 失败原因分布返回条数上界。
_FAILURE_TOP = 5
#: reuse_hit_rate 最小样本量（<2 无法谈「复用率」）。
_REUSE_MIN_SAMPLES = 2


def _percentile(sorted_values: List[int], q: float) -> Optional[int]:
    """线性插值百分位（q ∈ [0,1]；空表 → None）。"""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return int(round(sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac))


def _normalize_reason(message: Optional[str]) -> str:
    text = (message or "").strip().splitlines()[0] if (message or "").strip() else ""
    return text[:_REASON_MAX]


def _cost_aggregate(rows: List[WorkflowRun]) -> tuple[Optional[int], Optional[str]]:
    """窗口/桶成本聚合（v5 WP5）：已物化成本块求和 + cost_source 闭合。

    只认已物化块（调用方先 materialize_run_costs）；无任何块 → (None, None)
    （诚实降级——不编造零成本）。
    """
    total = 0
    sources: set = set()
    counted = 0
    for r in rows:
        block = run_cost_block(r)
        if block is None:
            continue
        cost = block.get("cost_total_micro_usd")
        if isinstance(cost, int):
            total += cost
        sources.add(str(block.get("cost_source") or "unknown"))
        counted += 1
    if counted == 0:
        return None, None
    known = sources - {"unknown"}
    if not known:
        return total, "unknown" if sources else None
    if known == {"provider"}:
        return total, "provider"
    if known == {"estimated"}:
        return total, "estimated"
    return total, "mixed"


def workflow_run_metrics(
    db: Session,
    *,
    workflow_id: str,
    window_days: int = 30,
    now: Optional[datetime] = None,
) -> WorkflowRunMetricsResponse:
    """窗口聚合：run_count / success_rate / p50 / p95 / reuse_hit_rate /
    failure_reasons（ADR-0331 D9 定义；诚实降级见各字段 docstring）。"""
    window = min(max(int(window_days), 1), 365)
    now = now or datetime.now(dt_timezone.utc).replace(tzinfo=None)
    since = now - timedelta(days=window)
    rows = list(
        db.execute(
            select(WorkflowRun)
            .where(
                WorkflowRun.workflow_id == workflow_id,
                WorkflowRun.created_at >= since,
                WorkflowRun.created_at <= now,
            )
            .order_by(WorkflowRun.created_at.asc(), WorkflowRun.id.asc())
        ).scalars().all()
    )
    # v5（WP5）：读路径物化（幂等）后成本列可见。
    materialize_run_costs(db, rows)
    # ADR-0341 WP4：终态 run 的 SLA 旁路评估（幂等位 + 状态机事件）。
    for _run in rows:
        sla.evaluate_slas_safely(db, _run)
    run_count = len(rows)

    completed = sum(1 for r in rows if r.status == "completed")
    failed = sum(1 for r in rows if r.status == "failed")
    denominator = completed + failed
    success_rate: Optional[float] = None
    if denominator > 0:
        success_rate = round(completed / denominator, 4)

    durations_ms: List[int] = []
    for r in rows:
        if r.started_at is None or r.completed_at is None:
            continue
        delta_ms = (r.completed_at - r.started_at).total_seconds() * 1000.0
        if delta_ms >= 0:
            durations_ms.append(int(round(delta_ms)))
    durations_ms.sort()
    p50 = _percentile(durations_ms, 0.50)
    p95 = _percentile(durations_ms, 0.95)

    # 结果复用代理（D9）：窗口内 run_fingerprint 与**更早** run 重复的
    # 比例——WorkflowRun 面无 V5 节点级 reuse 证据（DECISIONS D9）。
    reuse_hit_rate: Optional[float] = None
    seen: Dict[str, int] = {}
    hits = 0
    fingerprinted = 0
    for r in rows:
        fp = (r.run_fingerprint or "").strip()
        if not fp:
            continue
        fingerprinted += 1
        if fp in seen:
            hits += 1
        seen[fp] = seen.get(fp, 0) + 1
    if fingerprinted >= _REUSE_MIN_SAMPLES:
        reuse_hit_rate = round(hits / fingerprinted, 4)

    counter: Counter[str] = Counter()
    for r in rows:
        if r.status == "failed" and (r.error_message or "").strip():
            counter[_normalize_reason(r.error_message)] += 1
    failure_reasons = [
        FailureReasonCount(reason=reason, count=count)
        for reason, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:_FAILURE_TOP]
    ]

    return WorkflowRunMetricsResponse(
        workflow_id=workflow_id,
        run_count=run_count,
        success_rate=success_rate,
        p50_ms=p50,
        p95_ms=p95,
        reuse_hit_rate=reuse_hit_rate,
        failure_reasons=failure_reasons,
        window_days=window,
        **dict(zip(("cost_total_micro_usd", "cost_source"),
                   _cost_aggregate(rows))),
    )


# ── 时间序列（ADR-0334 WP6）───────────────────────────────────────────

#: 合法分桶粒度（UTC 桶界）。
_BUCKETS = ("hour", "day")


def _bucket_floor(dt: datetime, bucket: str) -> datetime:
    """桶起点对齐（UTC；naive 进 naive 出）。"""
    if bucket == "hour":
        return dt.replace(minute=0, second=0, microsecond=0)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _bucket_step(bucket: str) -> timedelta:
    return timedelta(hours=1) if bucket == "hour" else timedelta(days=1)


def _bucket_window(
    rows: List[WorkflowRun],
    *,
    since: datetime,
    now: datetime,
    bucket: str,
) -> Dict[datetime, List[WorkflowRun]]:
    """窗口行按桶分组（含空桶——序列必须连续，空桶 run_count=0）。"""
    grouped: Dict[datetime, List[WorkflowRun]] = {}
    start = _bucket_floor(since, bucket)
    cursor = start
    while cursor <= now:
        grouped[cursor] = []
        cursor += _bucket_step(bucket)
    for r in rows:
        key = _bucket_floor(r.created_at, bucket)
        if key in grouped:
            grouped[key].append(r)
    return grouped


def _aggregate_rows(rows: List[WorkflowRun]) -> Tuple[int, Optional[float], Optional[int], Optional[int], Optional[float]]:
    """单桶/单窗口的同一口径聚合（与 workflow_run_metrics 逐字段一致）。"""
    run_count = len(rows)
    completed = sum(1 for r in rows if r.status == "completed")
    failed = sum(1 for r in rows if r.status == "failed")
    denominator = completed + failed
    success_rate: Optional[float] = None
    if denominator > 0:
        success_rate = round(completed / denominator, 4)
    durations_ms: List[int] = []
    for r in rows:
        if r.started_at is None or r.completed_at is None:
            continue
        delta_ms = (r.completed_at - r.started_at).total_seconds() * 1000.0
        if delta_ms >= 0:
            durations_ms.append(int(round(delta_ms)))
    durations_ms.sort()
    p50 = _percentile(durations_ms, 0.50)
    p95 = _percentile(durations_ms, 0.95)
    reuse_hit_rate: Optional[float] = None
    seen: Dict[str, int] = {}
    hits = 0
    fingerprinted = 0
    for r in rows:
        fp = (r.run_fingerprint or "").strip()
        if not fp:
            continue
        fingerprinted += 1
        if fp in seen:
            hits += 1
        seen[fp] = seen.get(fp, 0) + 1
    if fingerprinted >= _REUSE_MIN_SAMPLES:
        reuse_hit_rate = round(hits / fingerprinted, 4)
    return run_count, success_rate, p50, p95, reuse_hit_rate


def workflow_run_metrics_series(
    db: Session,
    *,
    workflow_id: str,
    window_days: int = 30,
    bucket: str = "day",
    now: Optional[datetime] = None,
) -> WorkflowRunMetricsResponse:
    """窗口聚合 + 按桶时间序列（ADR-0334 WP6）。

    口径与 :func:`workflow_run_metrics` 逐字段一致，按桶独立计算与
    降级（桶内样本 < 2 的 reuse → null；桶内无可判分母 → null）。
    序列覆盖整个窗口（含空桶，run_count=0）；非法 bucket → ValueError
    （路由映射 422 INVALID_BUCKET）。hour 桶窗口钳制到 30 天（有界响应
    ≤721 桶——floor(since) 可比 since 早至多 23 小时）；day 桶 ≤366。
    """
    if bucket not in _BUCKETS:
        raise ValueError(f"bucket must be one of {_BUCKETS}, got '{bucket}'")
    window = min(max(int(window_days), 1), 365)
    if bucket == "hour":
        window = min(window, 30)
    now = (now or datetime.now(dt_timezone.utc)).replace(tzinfo=None)
    since = now - timedelta(days=window)
    rows = list(
        db.execute(
            select(WorkflowRun)
            .where(
                WorkflowRun.workflow_id == workflow_id,
                WorkflowRun.created_at >= since,
                WorkflowRun.created_at <= now,
            )
            .order_by(WorkflowRun.created_at.asc(), WorkflowRun.id.asc())
        ).scalars().all()
    )
    run_count, success_rate, p50, p95, reuse_hit_rate = _aggregate_rows(rows)
    # v5（WP5）：读路径物化（幂等）后成本列/成本序列可见。
    materialize_run_costs(db, rows)
    # ADR-0341 WP4：终态 run 的 SLA 旁路评估（幂等位 + 状态机事件）。
    for _run in rows:
        sla.evaluate_slas_safely(db, _run)
    grouped = _bucket_window(rows, since=since, now=now, bucket=bucket)
    # 与无 bucket 路径同口径：窗口级失败原因分布照常返回（review P2）。
    counter: Counter[str] = Counter()
    for r in rows:
        if r.status == "failed" and (r.error_message or "").strip():
            counter[_normalize_reason(r.error_message)] += 1
    failure_reasons = [
        FailureReasonCount(reason=reason, count=count)
        for reason, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:_FAILURE_TOP]
    ]
    series = []
    for key, items in sorted(grouped.items()):
        run_count_b, success_rate_b, p50_b, p95_b, reuse_b = _aggregate_rows(items)
        cost_total_b, cost_source_b = _cost_aggregate(items)
        series.append(MetricSeriesPoint(
            bucket_start=key,
            run_count=run_count_b,
            success_rate=success_rate_b,
            p50_ms=p50_b,
            p95_ms=p95_b,
            reuse_hit_rate=reuse_b,
            cost_total_micro_usd=cost_total_b,
            cost_source=cost_source_b,
        ))
    cost_total, cost_source = _cost_aggregate(rows)
    return WorkflowRunMetricsResponse(
        workflow_id=workflow_id,
        run_count=run_count,
        success_rate=success_rate,
        p50_ms=p50,
        p95_ms=p95,
        reuse_hit_rate=reuse_hit_rate,
        failure_reasons=failure_reasons,
        window_days=window,
        bucket=bucket,
        series=series,
        cost_total_micro_usd=cost_total,
        cost_source=cost_source,
    )


__all__ = [
    "DISPATCH_ACTIVE",
    "DISPATCH_CAPACITY",
    "workflow_run_metrics",
    "workflow_run_metrics_series",
]
