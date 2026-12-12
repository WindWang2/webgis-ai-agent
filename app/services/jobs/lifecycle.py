"""Unified job lifecycle contract (ADR-0052).

单一生命周期语义：Agent task / 空间分析 job / Celery worker job 共用同一套状态与
同一套合法迁移。历史上有三套互不相通的 task state（内存 TaskTracker、
analysis_tasks 表、TaskQueueService._task_owners），状态名与语义都不一致；这里把
语义收敛到一处，并用显式迁移表挡住非法写入。

状态名沿用 analysis_tasks 表原有 CHECK 值（pending/queued/running/completed/
failed/cancelled），只新增两个必要状态 —— 这样迁移是 additive 的，老数据行不需要
改写：

    pending      已创建，尚未入队（= 规范里的 created）
    queued       已交给 worker/队列
    running      worker 正在执行
    cancelling   已收到取消请求，worker 尚未确认（非终态）
    cancelled    取消已生效（终态）
    completed    成功（= 规范里的 succeeded）
    failed       失败（终态）
    stale        worker 失联，心跳超时被清扫（终态）

关键不变式（见 test_job_lifecycle.py）：
  1. 终态不可再迁移 —— late success 不能覆盖 cancelled。
  2. cancelling 只能走向 cancelled/failed —— worker 若在 cancelling 期间跑完，
     结果按取消处理，绝不回写 completed（规范 §14）。
  3. failed/stale 只能通过显式新 attempt 回到 queued；cancelled 永不重试
     （规范 §17：取消绝不能自动 retry）。
"""
from __future__ import annotations

from enum import Enum


class JobStatus(str, Enum):
    """统一 job 状态。值与 analysis_tasks.status CHECK 约束一致。"""

    pending = "pending"
    queued = "queued"
    running = "running"
    cancelling = "cancelling"
    cancelled = "cancelled"
    completed = "completed"
    failed = "failed"
    stale = "stale"


class JobKind(str, Enum):
    """job 归属的执行域。决定前端图标/分组与可重试性默认值。"""

    agent = "agent"          # Agent turn 级任务（原 TaskTracker task）
    analysis = "analysis"    # 空间/遥感分析 job（Celery）
    workflow = "workflow"    # WorkflowRun
    explorer = "explorer"    # Explorer chain
    atlas_export = "atlas_export"  # 批量图册发布 job（Celery；页级 checkpoint/重试）
    # G23（持久数据操作）：DB 列是 String(20) 无 CHECK —— 新 kind 纯加性。
    data_import = "data_import"        # 导入批次提交（进程内 durable runner）
    field_compute = "field_compute"    # 字段计算执行（进程内 durable runner）
    # G30（可执行技能作业）：技能作业运行（prepare→start 的 durable 执行体）
    skill_job = "skill_job"
    temporal_media = "temporal_media"  # G35 时序地图动画媒体（Celery；逐帧 checkpoint/取消）
    data_join = "data_join"            # G38 数据关联执行（进程内 durable runner）
    # G39（数值栅格采样）：点集/沿线采样执行（进程内 durable runner）
    raster_sampling = "raster_sampling"
    # G45（坐标操作执行）：坐标操作全量派生重投影（进程内 durable runner）
    coord_operations = "coord_operations"
    # G44（业务字段合同）：完整数据版本评估（进程内 durable runner）
    field_contract_assess = "field_contract_assess"
    # G48（控制点影像配准）：直传 6 参数仿射重投影与 COG 交付（进程内 durable runner）
    georeference = "georeference"
    # G47（Dorling 圆面积 cartogram）：示意布局求解（进程内 durable runner）
    cartogram_layout = "cartogram_layout"
    # goal-carto-design-series（WP5）：系列出版生产（Celery；逐成员 checkpoint/取消）
    series_production = "series_production"
    # 04 线（交互式只读地图发布）：冻结快照物化 + CAS published（Celery）
    map_publication = "map_publication"
    # GOAL-20261130-05（ADR-0313）：有界参数批次父层（Celery；child =
    # workflow_instances 批次指针列，父状态纯派生；逐 child checkpoint/取消）
    batch_production = "batch_production"
    # GOAL-20261201-07：任务驱动地理数据供给（复用 durable job 运行时）
    task_data_supply = "task_data_supply"
    # GOAL-20261212-P3（ADR-0340）：年鉴批量专题制图 job（Celery；逐图
    # checkpoint/取消；每图一份产物与 QA 结果，复用 durable job 运行时）
    yearbook_batch = "yearbook_batch"


#: 终态集合：执行已结束，不再有 worker 在推进它。
#: 注意「终态」≠「不可变」—— failed/stale 可以通过**显式新 attempt** 回到 queued
#: （见 IMMUTABLE_STATUSES 与 DurableJobStore.start_retry）。
TERMINAL_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.cancelled, JobStatus.completed, JobStatus.failed, JobStatus.stale}
)

#: 永不可再迁移的状态。这是最强不变式：
#:   * cancelled 不能被 worker 的 late success 改成 completed（规范 §14）；
#:   * completed 不能被任何后续写入改掉。
#: 取消也因此永远不会被 retry（规范 §17）—— cancelled 没有任何后继。
IMMUTABLE_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.cancelled, JobStatus.completed}
)

#: 可取消状态集合。
CANCELLABLE_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.pending, JobStatus.queued, JobStatus.running}
)

#: 允许通过新 attempt 重试的终态。cancelled 不在其中 —— 规范 §17。
RETRYABLE_STATUSES: frozenset[JobStatus] = frozenset({JobStatus.failed, JobStatus.stale})

#: 活跃（非终态）状态集合。前端轮询只在存在活跃 job 时进行。
ACTIVE_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.pending, JobStatus.queued, JobStatus.running, JobStatus.cancelling}
)

#: 显式迁移表。任何不在表中的 (from, to) 都是非法迁移。
ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.pending: frozenset(
        {
            JobStatus.queued,
            JobStatus.running,
            JobStatus.cancelling,
            JobStatus.cancelled,
            JobStatus.failed,
        }
    ),
    JobStatus.queued: frozenset(
        {
            JobStatus.running,
            JobStatus.cancelling,
            JobStatus.cancelled,
            JobStatus.failed,
            JobStatus.stale,
        }
    ),
    JobStatus.running: frozenset(
        {
            JobStatus.cancelling,
            JobStatus.completed,
            JobStatus.failed,
            JobStatus.stale,
        }
    ),
    # cancelling 绝不走向 completed：worker 的 late success 按取消收敛。
    JobStatus.cancelling: frozenset({JobStatus.cancelled, JobStatus.failed}),
    JobStatus.cancelled: frozenset(),
    JobStatus.completed: frozenset(),
    # failed/stale 只能经**显式新 attempt** 回到 queued（store.start_retry 会递增
    # attempt 并保留首次失败的 error_trace）。直接 failed → running 是被禁止的。
    JobStatus.failed: frozenset({JobStatus.queued}),
    JobStatus.stale: frozenset({JobStatus.queued}),
}


class InvalidJobTransition(ValueError):
    """非法状态迁移。携带 from/to 便于日志与测试断言。"""

    def __init__(self, current: JobStatus, target: JobStatus, job_id: str | int | None = None):
        self.current = current
        self.target = target
        self.job_id = job_id
        where = f" job={job_id}" if job_id is not None else ""
        super().__init__(f"illegal job transition {current.value} -> {target.value}{where}")


def coerce_status(value: JobStatus | str | None) -> JobStatus:
    """把 DB / API 传入的字符串收敛为 JobStatus。

    未知值（例如未来版本写入的状态）按 pending 处理而非抛错，避免一行坏数据
    让整个任务中心 500。
    """
    if isinstance(value, JobStatus):
        return value
    if not value:
        return JobStatus.pending
    try:
        return JobStatus(str(value))
    except ValueError:
        return JobStatus.pending


def is_terminal(status: JobStatus | str | None) -> bool:
    return coerce_status(status) in TERMINAL_STATUSES


def is_active(status: JobStatus | str | None) -> bool:
    return coerce_status(status) in ACTIVE_STATUSES


def can_transition(current: JobStatus | str | None, target: JobStatus | str) -> bool:
    """target 是否是 current 的合法后继。同状态自迁移视为非法（调用方应走幂等分支）。"""
    cur = coerce_status(current)
    tgt = coerce_status(target)
    return tgt in ALLOWED_TRANSITIONS.get(cur, frozenset())


def validate_transition(
    current: JobStatus | str | None,
    target: JobStatus | str,
    job_id: str | int | None = None,
) -> JobStatus:
    """校验并返回 target；非法则抛 InvalidJobTransition。"""
    cur = coerce_status(current)
    tgt = coerce_status(target)
    if tgt not in ALLOWED_TRANSITIONS.get(cur, frozenset()):
        raise InvalidJobTransition(cur, tgt, job_id)
    return tgt


def sources_for(target: JobStatus | str) -> frozenset[JobStatus]:
    """能合法迁移到 target 的所有前驱状态。

    store 层用它构造原子条件更新的 ``WHERE status IN (...)`` —— 迁移规则只在本
    模块定义一次，避免各处手写状态列表逐渐漂移。
    """
    tgt = coerce_status(target)
    return frozenset(src for src, allowed in ALLOWED_TRANSITIONS.items() if tgt in allowed)


def is_cancellable(status: JobStatus | str | None) -> bool:
    return coerce_status(status) in CANCELLABLE_STATUSES


def is_retryable_status(status: JobStatus | str | None) -> bool:
    return coerce_status(status) in RETRYABLE_STATUSES
