"""Workflow 定时调度器（ADR-0331/0334，additive）。

「何时运行」的单一通路：``workflow_schedules`` 行（cron / interval +
IANA 时区 + misfire 策略）由 :func:`tick` 轮询认领并触发既有
``WorkflowEngine.execute_workflow_run``（复用唯一 run 创建入口；
V5 ``driver.py`` 属 instance 体系，不接入——见 DECISIONS D1/D2）。

ADR-0334 起 tick 的**缺省触发通路为 durable job**（``schedule_jobs.
dispatch_schedule_fire``）：认领后投递 ``workflow_schedule_fire``，
幂等键 ``wf-schedule:{schedule_id}:{slot}``（slot = 被认领的到期时刻），
worker 崩溃后 slot 由 ``analysis_tasks`` 行承载、stale 清扫可重派——
不再有「认领提交后触发失败 = 该次执行丢失」的 at-most-once 缺口。
注入 ``trigger=`` 保持既有**同步**通路（既有单测的钉扎面；run_now
永远同步——立即运行绕过 slot 节拍语义）。每次实际触发在
``workflow_schedule_runs`` 台账写一行，``(schedule_id, slot)`` 唯一
约束与 durable 幂等键互为第二道锁（WP3）。

台账 ``status`` 语义（F374）：``pending`` **只**表示「tick 已认领、
durable job 待建 / 在途」——补偿扫描（:func:`recover_orphan_pending_ticks`）
据此补投硬崩丢在「台账已提交、job 未建」间隙的 slot。``run_now`` 走
同步通路、从不建 durable job，其台账行以 ``running``（同步在途）落账，
收尾写 ``triggered`` / ``failed``——与 ``pending`` 分开，补偿扫描才不会
把一次尚未跑完的手动运行当成孤儿再投递一遍。

锁语义：到期行选取 ``SELECT … ORDER BY next_run_at LIMIT n`` +
``with_for_update(skip_locked=True)``——PostgreSQL 行锁使多 worker 下
同一到期行只被一个 tick 认领；SQLite 方言自动忽略 FOR UPDATE 子句
（测试路径），可观察的「只触发一次」由「先提交者推进 next_run_at」
保证：第二个事务在行锁提交后读到的新 next_run_at 已越过 now。

misfire 语义（tick 时按「调度器是否跟得上」判定）：
- 到期行 ``next_run_at`` 之后到 now 之间**没有**已完全过去的更晚
  到期时刻（即本行就是最近一次该跑的）→ 正常触发（两种策略同）；
- 之间还有已过去的更晚到期时刻（worker 停摆错过 ≥1 次）→ ``skip``
  丢弃全部错过次数直接快进；``run_once`` 只补跑一次再快进。
快进目标一律 = 第一个严格晚于 now 的时刻（``compute_next_run``）。
misfire 两策略在 durable 通路下语义不变：skip 不投递、run_once 只投递一次。

语义边界（诚实披露）：同步通路（``trigger=`` 注入 / run_now）下认领
提交后触发失败 = **该次执行丢失**（at-most-once；``TickResult.run_id=
None`` + warning 日志 + 台账 failed 行为账目，``last_run_at`` 不回滚）。
durable 通路下投递后执行失败不丢 slot（job 行 + 重试上限兜底）。
SKIP LOCKED 的「只触发一次」在 PostgreSQL 行锁下严格成立；SQLite 测试
路径在**顺序化**前提下成立（第二事务在第一提交后读到的 next_run_at 已
越过 now）——交错读仍可双触发，生产库为 PostgreSQL。

库内时间统一 naive UTC（store.py ``_utcnow`` 同款）；时区只影响 cron
的本地化推进。cron 解析为标准库自实现 5 字段子集（零新依赖，
DECISIONS D3）：``*``、``*/n``、``a-b``、``a-b/n``、逗号列表；DOM 与
DOW 均受限时取 OR（Vixie 语义）；DOW 0/7 都表示周日。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple, TypedDict
from zoneinfo import ZoneInfo

from sqlalchemy import String, exists, func, literal, not_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.project import Workflow, WorkflowSchedule, WorkflowScheduleRun
from app.services.project_service import ProjectService
from app.services.workflow_runtime.schedule_jobs import dispatch_schedule_fire, slot_of
from app.services.workflow_runtime.templates import is_template

logger = logging.getLogger(__name__)

#: tick 单批认领上界（有界响应；锁持有时间与批大小成正比）。
TICK_BATCH_LIMIT = 16
#: run_now / tick 触发失败的 detail 截断。
_MAX_DETAIL = 255

_KINDS = ("cron", "interval")
_MISFIRES = ("skip", "run_once")

# ── typed 错误 ───────────────────────────────────────────────────────────


class ScheduleError(Exception):
    """typed 调度错误（路由映射：NOT_FOUND→404，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ── cron 解析（标准库自实现）────────────────────────────────────────────

_CRON_FIELDS: Tuple[Tuple[int, int, bool], ...] = (
    (0, 59, False),    # minute
    (0, 23, False),    # hour
    (1, 31, False),    # day of month
    (1, 12, False),    # month
    (0, 7, True),      # day of week（0=周日；7 亦为周日，解析后归一）
)
_CRON_FIELD_NAMES = ("minute", "hour", "day-of-month", "month", "day-of-week")


@dataclass(frozen=True)
class CronSpec:
    """5 字段约束集（frozenset；Vixie DOM/DOW OR 语义在判定函数内实现）。"""

    minutes: FrozenSet[int]
    hours: FrozenSet[int]
    days_of_month: FrozenSet[int]
    months: FrozenSet[int]
    days_of_week: FrozenSet[int]

    def matches_day(self, day_of_month: int, day_of_week: int) -> bool:
        dom_restricted = self.days_of_month != frozenset(range(1, 32))
        dow_restricted = self.days_of_week != frozenset(range(0, 7))
        if dom_restricted and dow_restricted:
            # Vixie：两者都受限 → 任一命中即可。
            return day_of_month in self.days_of_month or day_of_week in self.days_of_week
        if dom_restricted:
            return day_of_month in self.days_of_month
        if dow_restricted:
            return day_of_week in self.days_of_week
        return True


def _parse_field(field: str, lo: int, hi: int, name: str) -> FrozenSet[int]:
    """单个 cron 字段 → 允许值集合（``*``、``*/n``、``a-b``、``a-b/n``、列表）。"""
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            raise ScheduleError("INVALID_SCHEDULE", f"cron {name}: empty list item")
        step = 1
        body = part
        if "/" in part:
            body, _, step_str = part.partition("/")
            try:
                step = int(step_str)
            except ValueError:
                raise ScheduleError(
                    "INVALID_SCHEDULE", f"cron {name}: bad step '{step_str}'"
                ) from None
            if step < 1:
                raise ScheduleError("INVALID_SCHEDULE", f"cron {name}: step must be >= 1")
        if body == "*":
            start, end = lo, hi
        elif "-" in body:
            a, _, b = body.partition("-")
            try:
                start, end = int(a), int(b)
            except ValueError:
                raise ScheduleError(
                    "INVALID_SCHEDULE", f"cron {name}: bad range '{body}'"
                ) from None
        else:
            try:
                start = int(body)
            except ValueError:
                raise ScheduleError(
                    "INVALID_SCHEDULE", f"cron {name}: bad value '{body}'"
                ) from None
            end = start
        if start < lo or end > hi or start > end:
            raise ScheduleError(
                "INVALID_SCHEDULE",
                f"cron {name}: '{part}' out of range [{lo},{hi}]",
            )
        values.update(range(start, end + 1, step))
    if not values:
        raise ScheduleError("INVALID_SCHEDULE", f"cron {name}: empty")
    return frozenset(values)


def parse_cron(expr: str) -> CronSpec:
    """5 字段 cron 表达式 → CronSpec（DOW 7 归一为 0）。"""
    fields = (expr or "").split()
    if len(fields) != 5:
        raise ScheduleError(
            "INVALID_SCHEDULE",
            f"cron expression must have 5 fields (minute hour dom month dow), got {len(fields)}",
        )
    parsed = [
        _parse_field(field, lo, hi, name) for field, (lo, hi, _), name in zip(
            fields, _CRON_FIELDS, _CRON_FIELD_NAMES
        )
    ]
    dow = frozenset(0 if v == 7 else v for v in parsed[4])
    return CronSpec(parsed[0], parsed[1], parsed[2], parsed[3], dow)


def _validate_zone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or "UTC")
    except Exception:
        raise ScheduleError("INVALID_SCHEDULE", f"unknown timezone '{tz_name}'") from None


def parse_interval(expr: str) -> int:
    """interval 表达式 = 正整数秒（字符串承载）。"""
    try:
        seconds = int(str(expr).strip())
    except (TypeError, ValueError):
        raise ScheduleError("INVALID_SCHEDULE", f"interval must be integer seconds, got '{expr}'") from None
    if seconds < 1:
        raise ScheduleError("INVALID_SCHEDULE", "interval must be >= 1 second")
    return seconds


def parse_schedule(kind: str, expr: str, tz_name: str) -> Tuple[str, str, ZoneInfo]:
    """typed 校验（kind/expr/tz），返回规范化的 (kind, expr, ZoneInfo)。"""
    if kind not in _KINDS:
        raise ScheduleError("INVALID_SCHEDULE", f"kind must be one of {_KINDS}, got '{kind}'")
    tz = _validate_zone(tz_name)
    if kind == "cron":
        parse_cron(expr)
        return kind, " ".join((expr or "").split()), tz
    seconds = parse_interval(expr)
    return kind, str(seconds), tz


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(dt_timezone.utc).replace(tzinfo=None)
    return value


def _to_local(naive: datetime, tz: ZoneInfo) -> datetime:
    return naive.replace(tzinfo=dt_timezone.utc).astimezone(tz)


def _cron_next_local(spec: CronSpec, after_local: datetime) -> Optional[datetime]:
    """本地时刻 after_local 之后（严格晚于）的下一个 cron 时刻。

    字段级跳跃：月/日/时/分不满足时直接跳到该维度的下一个候选，
    最坏迭代数有界（~4 年分钟数上限钳制）。找不到（如 2 月 30 日）
    返回 None。
    """
    t = after_local.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = 366 * 24 * 60 * 4  # 4 年分钟数上界（防畸形表达式死循环）
    for _ in range(limit):
        if t.month not in spec.months:
            # 跳到下个月第一天 00:00
            year, month = (t.year + 1, 1) if t.month == 12 else (t.year, t.month + 1)
            t = t.replace(year=year, month=month, day=1, hour=0, minute=0)
            continue
        if not spec.matches_day(t.day, (t.weekday() + 1) % 7):
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if t.hour not in spec.hours:
            nxt = min((h for h in spec.hours if h > t.hour), default=None)
            if nxt is None:
                t = (t + timedelta(days=1)).replace(hour=0, minute=0)
            else:
                t = t.replace(hour=nxt, minute=0)
            continue
        if t.minute not in spec.minutes:
            nxt = min((m for m in spec.minutes if m > t.minute), default=None)
            if nxt is None:
                t = (t + timedelta(hours=1)).replace(minute=0)
            else:
                t = t.replace(minute=nxt)
            continue
        return t
    return None


def compute_next_run(
    kind: str,
    expr: str,
    tz_name: str,
    after: datetime,
) -> datetime:
    """严格晚于 ``after``（naive UTC）的下一触发时刻（naive UTC）。

    interval 返回 after + n 秒；cron 在调度时区内找 after 之后的第一
    个匹配分钟。找不到匹配（畸形受限表达式）时 cron 抛 ScheduleError。
    """
    tz = _validate_zone(tz_name)
    after = _naive_utc(after)
    if kind == "interval":
        return after + timedelta(seconds=parse_interval(expr))
    spec = parse_cron(expr)
    nxt = _cron_next_local(spec, _to_local(after, tz))
    if nxt is None:
        raise ScheduleError("INVALID_SCHEDULE", f"cron '{expr}' never matches")
    return _naive_utc(nxt)


def _is_latest_due(row: WorkflowSchedule, now: datetime) -> bool:
    """row.next_run_at 之后是否还有**已完全过去**的到期时刻（分钟粒度）。

    True  → 调度器跟得上，本时刻正常触发；False → 已错过 ≥1 次
    （(next_run_at, now) 内还有更早整分钟的到期时刻），按 misfire 处理。
    分钟粒度比较：tick 循环的秒级延迟（now 落在当前到期分钟内）不算
    错过——否则分钟级 cron 会被 skip 策略饿死。
    """
    nxt = compute_next_run(row.kind, row.expr, row.timezone, row.next_run_at)
    now_minute = now.replace(second=0, microsecond=0)
    return nxt >= now_minute


# ── CRUD（templates.py 同款：db 参数 + ProjectService 守卫）────────────


def create_schedule(
    db: Session,
    project_id: str,
    workflow_id: str,
    *,
    kind: str,
    expr: str,
    timezone_name: str = "UTC",
    misfire: str = "skip",
    inputs: Optional[Mapping[str, object]] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> WorkflowSchedule:
    """创建调度（写守卫 → workflow 归属/模板行校验 → 首次 next_run_at）。"""
    if misfire not in _MISFIRES:
        raise ScheduleError("INVALID_SCHEDULE", f"misfire must be one of {_MISFIRES}")
    project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
    if not project:
        raise ScheduleError("PROJECT_NOT_WRITABLE", "Project not found")
    workflow = db.execute(
        select(Workflow).where(
            Workflow.id == workflow_id, Workflow.project_id == project_id
        )
    ).scalar_one_or_none()
    if workflow is None:
        raise ScheduleError("WORKFLOW_NOT_FOUND", "Workflow not found")
    if is_template(workflow):
        # 与 POST run 守卫同码（小写点分；路由映射 409）。
        raise ScheduleError(
            "template_requires_instantiation",
            "schedule cannot target a template row; instantiate it first",
        )
    norm_kind, norm_expr, tz = parse_schedule(kind, expr, timezone_name)
    now = _naive_utc(datetime.now(dt_timezone.utc))
    row = WorkflowSchedule(
        id=f"wsched_{uuid.uuid4().hex[:16]}",
        project_id=project_id,
        workflow_id=workflow_id,
        kind=norm_kind,
        expr=norm_expr,
        timezone=tz.key,
        misfire=misfire,
        inputs_json=dict(inputs or {}),
        enabled=True,
        next_run_at=compute_next_run(norm_kind, norm_expr, tz.key, now),
        created_by=user_id,
        created_at=now,
    )
    db.add(row)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def list_schedules(
    db: Session,
    project_id: str,
    workflow_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[WorkflowSchedule]:
    """工作流的调度列表（读守卫；created_at 倒序）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise ScheduleError("PROJECT_NOT_WRITABLE", "Project not found")
    return list(
        db.execute(
            select(WorkflowSchedule)
            .where(
                WorkflowSchedule.project_id == project_id,
                WorkflowSchedule.workflow_id == workflow_id,
            )
            .order_by(WorkflowSchedule.created_at.desc(), WorkflowSchedule.id.desc())
        ).scalars().all()
    )


def get_schedule(
    db: Session,
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
    for_write: bool = False,
) -> Optional[WorkflowSchedule]:
    """守卫下的单调度；查不到/不属于该项目 → None（404 不泄漏）。"""
    guard = (
        ProjectService.get_project_for_write if for_write
        else ProjectService.get_project_with_auth
    )
    if not guard(db, project_id, user_id, org_id):
        return None
    row = db.execute(
        select(WorkflowSchedule).where(
            WorkflowSchedule.id == schedule_id,
            WorkflowSchedule.project_id == project_id,
            WorkflowSchedule.workflow_id == workflow_id,
        )
    ).scalar_one_or_none()
    return row


def update_schedule(
    db: Session,
    row: WorkflowSchedule,
    *,
    kind: Optional[str] = None,
    expr: Optional[str] = None,
    timezone_name: Optional[str] = None,
    misfire: Optional[str] = None,
    inputs: Optional[Mapping[str, object]] = None,
) -> WorkflowSchedule:
    """编辑调度（expr/kind/tz 变更 → next_run_at 立即按新语义重算）。"""
    new_kind = kind if kind is not None else row.kind
    new_expr = expr if expr is not None else row.expr
    new_tz = timezone_name if timezone_name is not None else row.timezone
    norm_kind, norm_expr, tz = parse_schedule(new_kind, new_expr, new_tz)
    if misfire is not None:
        if misfire not in _MISFIRES:
            raise ScheduleError("INVALID_SCHEDULE", f"misfire must be one of {_MISFIRES}")
        row.misfire = misfire
    # 仅「节拍定义」变更时重算 next_run_at（review P2-3）：只改 misfire/
    # inputs 不得重置既定节拍。
    beat_changed = (
        norm_kind != row.kind or norm_expr != row.expr or tz.key != row.timezone
    )
    row.kind = norm_kind
    row.expr = norm_expr
    row.timezone = tz.key
    if inputs is not None:
        row.inputs_json = dict(inputs)
    if beat_changed:
        now = _naive_utc(datetime.now(dt_timezone.utc))
        row.next_run_at = compute_next_run(norm_kind, norm_expr, tz.key, now)
    db.commit()
    db.refresh(row)
    return row


def delete_schedule(db: Session, row: WorkflowSchedule) -> None:
    db.delete(row)
    db.commit()


def pause_schedule(db: Session, row: WorkflowSchedule) -> WorkflowSchedule:
    """暂停：enabled=False（不再被 tick 认领；next_run_at 冻结）。"""
    row.enabled = False
    db.commit()
    db.refresh(row)
    return row


def resume_schedule(db: Session, row: WorkflowSchedule) -> WorkflowSchedule:
    """恢复：enabled=True 且 next_run_at 从现在重算——暂停期间不累计
    到期次数（避免恢复时的补跑风暴），misfire 语义只覆盖 worker 停摆。"""
    row.enabled = True
    now = _naive_utc(datetime.now(dt_timezone.utc))
    row.next_run_at = compute_next_run(row.kind, row.expr, row.timezone, now)
    db.commit()
    db.refresh(row)
    return row


# ── 调度日历（ADR-0336 WP7：下次 N 次运行预览 + 结构化人话字段）────────


#: preview_next 的点数上界（有界响应；前端日历面板的列表长度帽）。
PREVIEW_MAX_N = 20


def describe_schedule(kind: str, expr: str, timezone_name: str = "") -> Dict[str, Any]:
    """调度表达式的**结构化**描述（前端按 locale 组装人话文案）。

    cron：五字段的值集合 + 全域布尔（``*`` 判定）——不生成中英文句子
    （i18n 属前端）；interval：秒数。非法表达式 → typed ScheduleError
    （路由 422）。词表：与 parse_cron/parse_interval 同源，无第二解析器。
    """
    if timezone_name:
        _validate_zone(timezone_name)  # 形参给定时先校验（非法 typed 失败）
    if kind == "interval":
        return {"kind": "interval", "seconds": parse_interval(expr)}
    spec = parse_cron(expr)
    # 全域判定区间（DOW 7 归一为 0 后全集是 0..6，与 parse_cron 一致）。
    _RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))
    fields = (spec.minutes, spec.hours, spec.days_of_month, spec.months, spec.days_of_week)
    names = ("minute", "hour", "day_of_month", "month", "day_of_week")
    out: Dict[str, Any] = {"kind": "cron"}
    for name, values, (lo, hi) in zip(names, fields, _RANGES):
        out[name] = sorted(values)
        out[f"{name}_all"] = values == frozenset(range(lo, hi + 1))
    return out


def preview_next(
    row: WorkflowSchedule,
    n: int = 5,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """下次 N 次运行时间预览（时区感知；n 钳 1..``PREVIEW_MAX_N``）。

    逐点 ``compute_next_run`` 推进（与 tick 同一计算面，无第二解析器）；
    返回 naive UTC slot ISO + 调度时区本地时刻 ISO（含偏移量）+ 结构化
    人话字段（``describe_schedule``）。纯读面：不改行、不推进
    next_run_at。
    """
    n = min(max(int(n), 1), PREVIEW_MAX_N)
    cursor = _naive_utc(now or datetime.now(dt_timezone.utc))
    tz = _validate_zone(row.timezone)  # 提前校验：非法时区在循环前 typed 失败
    items: List[Dict[str, str]] = []
    for _ in range(n):
        try:
            nxt = compute_next_run(row.kind, row.expr, row.timezone, cursor)
        except ValueError as exc:
            # review P2-2：永不匹配的受限表达式（如 `0 9 31 2 *`）绕过
            # parse、在推进上界处炸（datetime 溢出 ValueError）——typed
            # 422 而非 500（与 ScheduleError 同路）。
            raise ScheduleError(
                "INVALID_SCHEDULE", f"cron '{row.expr}' never matches: {exc}") from exc
        items.append({
            "slot": nxt.isoformat(),
            "local": _to_local(nxt, tz).isoformat(),
        })
        cursor = nxt
    return {
        "kind": row.kind,
        "expr": row.expr,
        "timezone": row.timezone,
        "count": len(items),
        "items": items,
        "describe": describe_schedule(row.kind, row.expr, row.timezone),
    }


# ── 触发（复用唯一 run 创建入口，DECISIONS D1）────────────────────────


class ScheduleTriggerClaim(TypedDict):
    """锁外触发器接收的认领快照（提交后与 ORM 会话解耦）。

    ``inputs_json`` 与 ``WorkflowEngine.execute_workflow_run`` 的
    ``input_bindings: dict[str, object]`` 契约对齐：值是调用方提供的 JSON/
    Python 对象，键面不再是不可检查的开放 ``Any`` 包。
    """

    schedule_id: str
    workflow_id: str
    project_id: str
    inputs_json: dict[str, object]
    #: PR 台账/幂等键使用的认领 slot（master 的类型收紧与 durable dispatch 合并）。
    slot: str


def _default_trigger(claim: ScheduleTriggerClaim) -> Optional[str]:
    """认领后的 run 触发：SessionLocal + run_sync 持久 loop（project.py
    `_run_workflow_engine` 同款纪律；同步会话绝不跨线程）。

    本函数是**同步阻塞**的（整个 run 执行完才返回）——同步通路绝不持锁；
    async 调用方（lifespan 循环）用 to_thread 卸载整个 tick。线程内
    run_sync 在该线程持久 loop 上执行引擎协程。durable 通路（worker 内）
    复用同一函数建 run。
    """
    from app.core.async_runner import run_sync
    from app.core.database import SessionLocal

    def _worker() -> str:
        from app.agent_pi_bridge import get_tool_registry
        from app.services.workflow_engine import WorkflowEngine

        with SessionLocal() as db:
            # F339：触发时重核创建者仍 active 且具有该项目写权限 —— 创建后被停用
            # 或降为 viewer 的用户不得继续驱动定时 run 消耗 worker/工具额度。
            from app.models.project import WorkflowSchedule
            from app.services.project_service import ProjectService

            creator_id = claim.get("created_by")
            if not creator_id and claim.get("schedule_id"):
                sched_row = db.get(WorkflowSchedule, str(claim["schedule_id"]))
                creator_id = getattr(sched_row, "created_by", None) if sched_row else None
            if creator_id:
                proj = ProjectService.get_project_for_write(
                    db, str(claim.get("project_id") or ""), str(creator_id),
                )
                if proj is None:
                    logger.warning(
                        "[workflow-schedule] skip trigger %s: creator %s no longer active "
                        "or lacks write permission on project %s",
                        claim.get("schedule_id"), creator_id, claim.get("project_id"),
                    )
                    return ""
            run = run_sync(WorkflowEngine.execute_workflow_run(
                db,
                claim["workflow_id"],
                get_tool_registry(),
                input_bindings=dict(claim.get("inputs_json") or {}),
                expected_project_id=claim["project_id"],
                session_id=None,
            ))
            return str(run.id)

    try:
        return _worker()
    except Exception as exc:
        logger.warning("[workflow-schedule] trigger failed for %s: %s", claim.get("schedule_id"), exc)
        return None


@dataclass
class TickResult:
    """单次 tick 的认领/触发账目。"""

    schedule_id: str
    workflow_id: str
    project_id: str
    triggered: bool
    misfire_applied: str  # "" = 正常触发；"skip" / "run_once" = 停摆收敛；"already_triggered" = run_now 同 slot 落败
    run_id: Optional[str] = None
    #: durable 通路：durable job id（同步通路为 None）。
    job_id: Optional[int] = None
    #: 台账幂等键里的 slot（被认领的到期时刻 ISO）。
    slot: str = ""


# ── 执行历史台账（WP3）─────────────────────────────────────────────────


def _ledger_insert(
    db: Session,
    schedule_id: str,
    slot: str,
    now: datetime,
    *,
    status: str = "pending",
    error_code: Optional[str] = None,
) -> bool:
    """认领事务内写台账行（status=pending / skipped；run_now 为 running）；同 slot 已存在则跳过。

    幂等性：PG 下调度行本身被 FOR UPDATE 锁定，同 slot 的并发写者只能
    是持有同一行锁的 tick —— 不可能；SQLite 测试路径顺序化成立。唯一
    约束 ``uq_workflow_schedule_run_slot`` 兜底任何残余竞态（插入前
    先查，避免 IntegrityError 毒化认领事务）。

    ADR-0336 WP6：misfire-skip 也落账（``status=skipped``、
    ``error_code=misfire_skipped``、无 run_id）——「停摆期间丢掉的到期
    时刻」从词表预留变成执行历史的诚实行，历史面板可见。

    ``status`` 按通路区分：durable 认领 = ``pending``（补偿扫描的
    目标），同步 run_now = ``running``（从不补投，F374）。
    """
    existing = db.execute(
        select(WorkflowScheduleRun.id).where(
            WorkflowScheduleRun.schedule_id == schedule_id,
            WorkflowScheduleRun.slot == slot,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False
    # savepoint 包裹：任何残余竞态（理论上面级）只回滚本插入，不毒化
    # 整批认领事务。
    with db.begin_nested():
        db.add(WorkflowScheduleRun(
            schedule_id=schedule_id,
            slot=slot,
            status=status,
            triggered_at=now,
            error_code=error_code,
        ))
    return True


def _ledger_finish(
    factory: Callable[[], Session],
    schedule_id: str,
    slot: str,
    *,
    run_id: Optional[str],
    status: str,
    error_code: Optional[str] = None,
) -> None:
    """触发阶段收尾台账行（best-effort；失败不影响 tick 结果）。"""
    try:
        with factory() as db:
            db.execute(
                update(WorkflowScheduleRun)
                .where(
                    WorkflowScheduleRun.schedule_id == schedule_id,
                    WorkflowScheduleRun.slot == slot,
                )
                .values(
                    run_id=run_id,
                    status=status,
                    error_code=error_code,
                )
            )
            db.commit()
    except SQLAlchemyError:  # pragma: no cover - 台账收尾失败不影响结果
        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)


def list_schedule_runs(
    db: Session,
    project_id: str,
    workflow_id: str,
    schedule_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
    limit: int = 20,
    offset: int = 0,
) -> Tuple[List[WorkflowScheduleRun], int]:
    """调度执行历史（读守卫；triggered_at 倒序分页）。"""
    row = get_schedule(
        db, project_id, workflow_id, schedule_id,
        user_id=user_id, org_id=org_id,
    )
    if row is None:
        raise ScheduleError("PROJECT_NOT_WRITABLE", "Schedule not found")
    limit = min(max(int(limit), 1), 100)
    offset = max(int(offset), 0)
    base = select(WorkflowScheduleRun).where(
        WorkflowScheduleRun.schedule_id == schedule_id
    )
    total = int(db.execute(
        select(func.count()).select_from(base.subquery())
    ).scalar_one())
    items = list(
        db.execute(
            base.order_by(
                WorkflowScheduleRun.triggered_at.desc(), WorkflowScheduleRun.id.desc()
            ).offset(offset).limit(limit)
        ).scalars().all()
    )
    return items, total


#: 台账 pending 行超过该宽限期且**没有对应 durable job 行**即视为「认领已提交、
#: 投递前进程硬崩」丢失派发，由补偿扫描补建（默认 60s，远长于正常投递毫秒窗口）。
DEFAULT_PENDING_GRACE_S = 60.0

#: run_now 同步在途行的台账状态（见 :func:`_ledger_insert`）。
RUN_NOW_INFLIGHT_STATUS = "running"


def _no_durable_job_clause():
    """「该 slot 尚无 durable job 行」的 SQL 侧判定（F374）。

    ``NOT EXISTS (SELECT 1 FROM analysis_tasks WHERE idempotency_key =
    'wf-schedule:' || schedule_id || ':' || slot)``。下推到扫描查询里，
    「job 已建但台账行长期 pending」的行（job 被取消、重试耗尽后无人
    收尾）才不会占满 ``LIMIT`` 窗口、把真正的孤儿行挤出扫描范围。

    只覆盖**未触发长键钳制**的 slot（见 ``slot_idempotency_key``：键长
    超过 ``analysis_tasks.idempotency_key`` 的 128 字符时以
    sha256(schedule_id)[:24] 替换原 id）。钳制行在这里恒为「无 job」
    而被放行，由调用方的 Python 复核按真实幂等键剔除——复核是权威，
    本谓词只是缩小窗口内的噪声。
    """
    from app.models.db_model import AnalysisTask

    plain_key = (
        literal("wf-schedule:", String)
        + WorkflowScheduleRun.schedule_id
        + literal(":", String)
        + WorkflowScheduleRun.slot
    )
    return not_(exists().where(AnalysisTask.idempotency_key == plain_key))


def recover_orphan_pending_ticks(
    factory: Optional[Callable[[], Session]] = None,
    *,
    now: Optional[datetime] = None,
    grace_s: float = DEFAULT_PENDING_GRACE_S,
    limit: int = 32,
) -> int:
    """F374：补偿扫描长期 pending 但缺少 durable job 行的调度台账，幂等补投递。

    正常 durable 通路下台账行在 job 跑完前也是 ``pending`` —— 因此判据绝不只是
    status=pending，必须同时满足 ``analysis_tasks`` 中不存在
    ``idempotency_key = wf-schedule:{schedule_id}:{slot}`` 的 job 行（若 job 已建，
    ``dispatch_schedule_fire`` 本身也会按唯一幂等键复用，双保险绝不重复执行 run）。

    只认 ``pending``：``run_now`` 的同步在途行是 ``running``（无 durable job
    是其常态，不是孤儿），一个耗时超过宽限期的手动运行绝不能被这里再投一遍。
    「无 job 行」在 SQL 侧预筛（:func:`_no_durable_job_clause`，防 LIMIT 饿死），
    取出后仍逐行按真实幂等键复核（覆盖长键钳制）。
    """
    from app.models.db_model import AnalysisTask
    from app.services.workflow_runtime.schedule_jobs import (
        dispatch_schedule_fire, slot_idempotency_key,
    )

    if factory is None:
        from app.core.database import SessionLocal as factory  # type: ignore[assignment]
    now = _naive_utc(now or datetime.now(dt_timezone.utc))
    cutoff = now - timedelta(seconds=max(1.0, float(grace_s)))

    to_dispatch: List[Dict[str, Any]] = []
    with factory() as db:
        rows = list(db.execute(
            select(WorkflowScheduleRun, WorkflowSchedule)
            .join(WorkflowSchedule, WorkflowSchedule.id == WorkflowScheduleRun.schedule_id)
            .where(
                WorkflowScheduleRun.status == "pending",
                WorkflowScheduleRun.triggered_at < cutoff,
                WorkflowSchedule.enabled.is_(True),
                _no_durable_job_clause(),
            )
            .order_by(WorkflowScheduleRun.triggered_at.asc())
            .limit(max(1, min(int(limit), 128)))
        ).all())
        for run_row, sched_row in rows:
            key = slot_idempotency_key(str(run_row.schedule_id), str(run_row.slot))
            has_job = db.execute(
                select(AnalysisTask.id).where(AnalysisTask.idempotency_key == key).limit(1)
            ).scalar_one_or_none()
            if has_job is not None:
                continue
            to_dispatch.append({
                "schedule_id": str(run_row.schedule_id),
                "slot": str(run_row.slot),
                "workflow_id": str(sched_row.workflow_id),
                "project_id": str(sched_row.project_id),
                "inputs_json": dict(sched_row.inputs_json or {}),
                "created_by": sched_row.created_by,
            })

    recovered = 0
    for claim in to_dispatch:
        try:
            outcome = dispatch_schedule_fire(claim, factory=factory)
            if outcome.job_id is not None or outcome.reused:
                recovered += 1
                logger.info(
                    "[workflow-schedule] compensated orphan pending slot schedule=%s slot=%s job_id=%s",
                    claim["schedule_id"], claim["slot"], outcome.job_id,
                )
        except Exception as exc:  # noqa: BLE001 — 单行补投失败留待下一轮清扫
            logger.warning(
                "[workflow-schedule] orphan pending compensation failed schedule=%s slot=%s: %s",
                claim["schedule_id"], claim["slot"], exc,
            )
    return recovered


def tick(
    now: Optional[datetime] = None,
    *,
    factory: Optional[Callable[[], Session]] = None,
    trigger: Optional[Callable[[ScheduleTriggerClaim], Optional[str]]] = None,
    dispatch: Optional[Callable[[ScheduleTriggerClaim], object]] = None,
    limit: int = TICK_BATCH_LIMIT,
    pending_grace_s: float = DEFAULT_PENDING_GRACE_S,
) -> List[TickResult]:
    """轮询到期调度并触发（同步；async 调用方用 to_thread 卸载）。

    两阶段：① 单事务认领——SKIP LOCKED 取到期行，逐行判 misfire、
    快进 next_run_at、记 last_run_at、为实际触发写台账 pending 行，
    提交即释放锁；② 锁外触发——缺省投递 durable job
    （``schedule_jobs.dispatch_schedule_fire``，幂等键
    ``wf-schedule:{schedule_id}:{slot}``）；注入 ``trigger=`` 时走既有
    同步通路（单测钉扎面；run_now 同款语义）。
    """
    if factory is None:
        from app.core.database import SessionLocal as factory  # type: ignore[assignment]
    now = _naive_utc(now or datetime.now(dt_timezone.utc))

    # F374：每轮 tick 前先补偿扫描因硬崩丢在「台账已提交、job 未建」间隙的 pending 行。
    # best-effort：缺表（精简单测库）或 DB 异常绝不阻断主 tick。
    if pending_grace_s and pending_grace_s > 0 and trigger is None:
        try:
            recover_orphan_pending_ticks(factory, now=now, grace_s=pending_grace_s)
        except Exception:  # noqa: BLE001 — 补偿扫描绝不阻断 tick 主流程
            logger.debug("[workflow-schedule] pending compensation sweep skipped", exc_info=True)

    with factory() as db:
        rows = list(
            db.execute(
                select(WorkflowSchedule)
                .where(
                    WorkflowSchedule.enabled.is_(True),
                    WorkflowSchedule.next_run_at <= now,
                )
                .order_by(WorkflowSchedule.next_run_at.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).scalars().all()
        )
        # 认领账目 = 纯数据快照（提交后会话关闭，ORM 行属性不可再读）。
        claims: List[Tuple[ScheduleTriggerClaim, bool, str]] = []
        # WP6（ADR-0338）：预算阈值超限 + opt-in 暂停位的实时判定集合
        # （暂停判据 = 事件在账；禁用/删除预算或关掉暂停位即实时解除；
        # 调高阈值不解除——事件是 append-only 证据，ADR-0338 review P2-1）。
        from app.services.workflow_runtime.budgets import (
            BUDGET_PAUSE_ERROR_CODE,
            scheduling_paused_project_ids,
            scheduling_paused_workflow_ids,
        )

        paused_projects = scheduling_paused_project_ids(db)
        paused_workflows = scheduling_paused_workflow_ids(db)
        for row in rows:
            try:
                keeping_up = _is_latest_due(row, now)
                nxt = compute_next_run(row.kind, row.expr, row.timezone, now)
            except ScheduleError as exc:
                # 表达式失效（如时区库降级）：停用该行而非无限重试。
                logger.warning("[workflow-schedule] %s unparsable (%s); disabling", row.id, exc)
                row.enabled = False
                continue
            if (row.workflow_id in paused_workflows
                    or row.project_id in paused_projects):
                # 预算暂停（opt-in）：到期时刻如实落账收敛，不触发。
                will_run, applied = False, BUDGET_PAUSE_ERROR_CODE
            elif keeping_up:
                will_run, applied = True, ""
            elif row.misfire == "run_once":
                will_run, applied = True, "run_once"
            else:
                will_run, applied = False, "skip"
            # slot 取认领时刻的到期值（先取后推进；unique 即 durable 幂等锁）。
            slot = slot_of(row.next_run_at)
            if will_run:
                _ledger_insert(db, row.id, slot, now)
            else:
                # ADR-0336 WP6：misfire-skip 落账（诚实披露被丢弃的到期
                # 时刻；slot 唯一约束使同一次收敛只可能存在一行）。
                # ADR-0338 WP6：预算暂停同面落账（error_code=budget_paused）。
                _ledger_insert(
                    db, row.id, slot, now,
                    status="skipped",
                    error_code=BUDGET_PAUSE_ERROR_CODE
                    if applied == BUDGET_PAUSE_ERROR_CODE else "misfire_skipped")
            row.next_run_at = nxt
            row.last_run_at = now
            claims.append((
                {
                    "schedule_id": row.id,
                    "workflow_id": row.workflow_id,
                    "project_id": row.project_id,
                    "inputs_json": dict(row.inputs_json or {}),
                    "slot": slot,
                    "created_by": row.created_by,
                },
                will_run,
                applied,
            ))
        db.commit()

    results: List[TickResult] = []
    for claim, will_run, applied in claims:
        run_id: Optional[str] = None
        job_id: Optional[int] = None
        if will_run:
            if trigger is not None:
                # 同步通路（既有单测钉扎面 / 显式注入）。
                try:
                    run_id = trigger(claim)
                except Exception as exc:  # pragma: no cover - 触发失败不炸 tick
                    logger.warning("[workflow-schedule] trigger raised for %s: %s", claim["schedule_id"], exc)
                if run_id:
                    try:
                        with factory() as patch_db:
                            patch_row = patch_db.get(WorkflowSchedule, claim["schedule_id"])
                            if patch_row is not None:
                                patch_row.last_run_id = run_id
                            patch_db.commit()
                    except SQLAlchemyError:  # pragma: no cover - 回填失败不影响结果
                        # try 体只有 db.get/db.commit，异常面为 SQLAlchemyError 族；
                        # 非 SQLAlchemy 异常继续交给外层 tick 循环告警。保留审计所
                        # 需的 schedule/run 上下文，避免 best-effort 回填静默丢失。
                        logger.warning(
                            "[workflow-schedule] last_run_id backfill failed "
                            "schedule=%s run=%s",
                            claim["schedule_id"], run_id, exc_info=True,
                        )
                    _ledger_finish(
                        factory, claim["schedule_id"], claim["slot"],
                        run_id=run_id, status="triggered",
                    )
                else:
                    _ledger_finish(
                        factory, claim["schedule_id"], claim["slot"],
                        run_id=None, status="failed", error_code="TRIGGER_FAILED",
                    )
            else:
                # 缺省 durable 通路：投递后 slot 由 analysis_tasks 行承载
                # （worker 崩溃不丢）；台账行保持 pending，worker 收尾。
                try:
                    outcome = (
                        dispatch(claim) if dispatch is not None
                        else dispatch_schedule_fire(claim, factory=factory)
                    )
                    job_id = getattr(outcome, "job_id", None)
                    if job_id is None and not getattr(outcome, "reused", False):
                        _ledger_finish(
                            factory, claim["schedule_id"], claim["slot"],
                            run_id=None, status="failed", error_code="DISPATCH_FAILED",
                        )
                except Exception as exc:  # pragma: no cover - 投递失败不炸 tick
                    logger.warning("[workflow-schedule] dispatch raised for %s: %s", claim["schedule_id"], exc)
                    _ledger_finish(
                        factory, claim["schedule_id"], claim["slot"],
                        run_id=None, status="failed", error_code="DISPATCH_FAILED",
                    )
        results.append(TickResult(
            schedule_id=claim["schedule_id"],
            workflow_id=claim["workflow_id"],
            project_id=claim["project_id"],
            triggered=will_run,
            misfire_applied=applied,
            run_id=run_id,
            job_id=job_id,
            slot=claim["slot"],
        ))
    return results


def _same_slot_conflict(
    db: Session, schedule_id: str, slot: str, exc: SQLAlchemyError,
) -> bool:
    """同秒并发 run_now 的落败判定：唯一约束冲突**且**同 slot 台账行已在账。"""
    if not isinstance(exc, IntegrityError):
        return False
    return db.execute(
        select(WorkflowScheduleRun.id).where(
            WorkflowScheduleRun.schedule_id == schedule_id,
            WorkflowScheduleRun.slot == slot,
        )
    ).scalar_one_or_none() is not None


def _already_triggered(row: WorkflowSchedule, slot: str) -> TickResult:
    """run_now 落败于同 slot 竞争者的 typed 账目（不触发、不推进 last_run_*）。"""
    logger.info(
        "[workflow-schedule] run_now schedule=%s slot=%s already triggered by a "
        "concurrent run_now; skipping", row.id, slot)
    return TickResult(
        schedule_id=row.id,
        workflow_id=row.workflow_id,
        project_id=row.project_id,
        triggered=False,
        misfire_applied="already_triggered",
        run_id=None,
        slot=slot,
    )


def run_now(
    db: Session,
    row: WorkflowSchedule,
    *,
    trigger: Optional[Callable[[ScheduleTriggerClaim], Optional[str]]] = None,
) -> TickResult:
    """立即运行：不等 next_run_at；next_run_at 不动（不改既定节拍）。

    永远走同步通路（绕过 slot 节拍语义，ADR-0334 WP1 验收项）；
    台账照记（slot = 本次运行的 now）。

    同秒并发（review F185）：两个 run_now 落同一 slot 时，台账
    ``(schedule_id, slot)`` 唯一约束只让先落行者通过；落败方 typed 返回
    ``triggered=False`` / ``misfire_applied="already_triggered"``，**不再
    触发**（否则同一 slot 的工作流执行两遍）。

    台账状态（F374）：本通路同步执行、从不建 durable job，行以 ``running``
    落账、收尾写 ``triggered`` / ``failed``。它**不能**是 ``pending``——
    ``pending`` 专指「durable 已认领、job 待建」，补偿扫描
    (:func:`recover_orphan_pending_ticks`) 会把超过宽限期仍无 job 的
    ``pending`` 行再投一遍，一个耗时 > 60s 的手动运行就会被执行两次。
    ``running`` 行不参与补偿，所以 trigger 抛错时必须在这里把行收尾成
    ``failed``，否则它会永远停在 ``running``。
    """
    if trigger is None:
        trigger = _default_trigger
    now = _naive_utc(datetime.now(dt_timezone.utc))
    slot = slot_of(now)
    # rollback 会让 ORM 行属性过期：先把标识读出来，异常路径不再碰 row。
    schedule_id = row.id
    claim = {
        "schedule_id": schedule_id,
        "workflow_id": row.workflow_id,
        "project_id": row.project_id,
        "inputs_json": dict(row.inputs_json or {}),
        "slot": slot,
    }
    try:
        inserted = _ledger_insert(db, schedule_id, slot, now, status=RUN_NOW_INFLIGHT_STATUS)
        if not inserted:
            # 同 slot 已落账（前一次 run_now 已提交）—— 不能只让唯一约束兜住
            # 「检查与插入之间」的竞态，已存在账目也必须阻止第二次触发。
            db.rollback()
            return _already_triggered(row, slot)
    except IntegrityError as exc:
        # 唯一约束在 _ledger_insert 的 SAVEPOINT 刷写时浮出（竞争事务已落
        # 同 slot 行）。回滚后 typed 返回「已触发」；其余完整性错误原样抛出。
        db.rollback()
        if not _same_slot_conflict(db, row.id, slot, exc):
            raise
        return _already_triggered(row, slot)
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        # 同一冲突若推迟到提交才浮出（延迟约束等方言差异）：同样不再触发；
        # 其余提交错误保持既有「回滚后继续执行」语义。
        if _same_slot_conflict(db, row.id, slot, exc):
            return _already_triggered(row, slot)
    try:
        run_id = trigger(claim)
    except Exception:
        # trigger 用的是自己的会话（SessionLocal），本会话仍可用：把在途行
        # 收尾成 failed 后原样抛出（running 行不会被补偿扫描收尾）。
        db.rollback()
        db.execute(
            update(WorkflowScheduleRun)
            .where(
                WorkflowScheduleRun.schedule_id == schedule_id,
                WorkflowScheduleRun.slot == slot,
            )
            .values(run_id=None, status="failed", error_code="TRIGGER_FAILED")
        )
        db.commit()
        raise
    row.last_run_at = now
    if run_id:
        row.last_run_id = run_id
    db.execute(
        update(WorkflowScheduleRun)
        .where(
            WorkflowScheduleRun.schedule_id == row.id,
            WorkflowScheduleRun.slot == slot,
        )
        .values(
            run_id=run_id,
            status="triggered" if run_id else "failed",
            error_code=None if run_id else "TRIGGER_FAILED",
        )
    )
    db.commit()
    return TickResult(
        schedule_id=row.id,
        workflow_id=row.workflow_id,
        project_id=row.project_id,
        triggered=True,
        misfire_applied="run_now",
        run_id=run_id,
        slot=slot,
    )


__all__ = [
    "TICK_BATCH_LIMIT",
    "CronSpec",
    "ScheduleError",
    "ScheduleTriggerClaim",
    "TickResult",
    "compute_next_run",
    "create_schedule",
    "delete_schedule",
    "get_schedule",
    "list_schedule_runs",
    "list_schedules",
    "parse_cron",
    "parse_interval",
    "parse_schedule",
    "pause_schedule",
    "resume_schedule",
    "run_now",
    "tick",
    "update_schedule",
]
