"""Workflow Schedules / Webhook Hooks / Run Metrics 契约模型（ADR-0331）。

请求/响应模型从路由迁出集中管理（workflow_runtime_schema.py 同款纪律）；
所有 JSON 端点必须挂 response_model（tests/unit/api_contract/
test_response_model_coverage.py 强制），typed 错误经全局错误信封进入
``data``（tests/unit/api_contract/test_error_envelope.py）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

_MAX_EXPR = 255
_MAX_TZ = 64
_MAX_INPUTS_BYTES = 4096


# ── 定时调度（WP1）────────────────────────────────────────────────────


class ScheduleCreateRequest(BaseModel):
    """POST /projects/{p}/workflows/{w}/schedules 请求体。"""

    kind: str = Field(pattern="^(cron|interval)$", description="调度种类：cron | interval")
    expr: str = Field(min_length=1, max_length=_MAX_EXPR, description="cron 5 字段表达式或间隔秒数")
    timezone: str = Field(default="UTC", min_length=1, max_length=_MAX_TZ, description="IANA 时区名")
    misfire: str = Field(default="skip", pattern="^(skip|run_once)$", description="错过触发策略")
    inputs: Optional[Dict[str, Any]] = Field(default=None, description="触发时注入的 input_bindings")


class ScheduleUpdateRequest(BaseModel):
    """PUT …/schedules/{schedule_id} 请求体（全部可选；expr 变更即重算 next_run_at）。"""

    kind: Optional[str] = Field(default=None, pattern="^(cron|interval)$")
    expr: Optional[str] = Field(default=None, min_length=1, max_length=_MAX_EXPR)
    timezone: Optional[str] = Field(default=None, min_length=1, max_length=_MAX_TZ)
    misfire: Optional[str] = Field(default=None, pattern="^(skip|run_once)$")
    inputs: Optional[Dict[str, Any]] = None


class ScheduleView(BaseModel):
    """调度行投影。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    project_id: str
    kind: str
    expr: str
    timezone: str
    misfire: str
    inputs_json: Optional[Dict[str, Any]] = None
    enabled: bool
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    last_run_id: Optional[str] = None
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None


class ScheduleMutationResponse(BaseModel):
    """创建/更新/暂停/恢复/删除/立即运行的统一响应。"""

    schedule: ScheduleView
    #: run_now 触发产物（其余动作为 null）。
    run_id: Optional[str] = None
    #: run_now 失败时的原因（schedule 状态仍已更新）。
    run_error: Optional[str] = None


class ScheduleActionResponse(BaseModel):
    """DELETE 等无投影动作的确认响应。"""

    ok: bool
    id: str


class ScheduleListResponse(BaseModel):
    """GET …/schedules 响应。"""

    items: List[ScheduleView]
    total: int


class ScheduleRunView(BaseModel):
    """调度执行历史台账行投影（ADR-0334 WP3）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    schedule_id: str
    #: 被认领的到期时刻（naive UTC ISO；run_now 为其触发时刻）。
    slot: str
    run_id: Optional[str] = None
    #: pending（durable job 已认领）/ running（run_now 同步在途）/ triggered /
    #: failed / skipped（misfire 或预算暂停收敛）。
    status: str
    triggered_at: Optional[datetime] = None
    error_code: Optional[str] = None


class ScheduleRunListResponse(BaseModel):
    """GET …/schedules/{schedule_id}/runs 响应（triggered_at 倒序分页）。"""

    items: List[ScheduleRunView]
    total: int
    limit: int
    offset: int


# ── Webhook 触发（WP2）────────────────────────────────────────────────


class HookCreateRequest(BaseModel):
    """POST …/hooks 请求体（当前无额外字段，预留扩展位）。"""

    pass


class HookView(BaseModel):
    """钩子投影（**永不**含 token/secret 明文或摘要）。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    project_id: str
    algo: str
    enabled: bool
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None


class HookCreateResponse(BaseModel):
    """创建响应：明文 token/secret **只在本次响应出现一次**。"""

    hook: HookView
    token: str = Field(min_length=16, description="触发 URL 末段；仅创建响应返回明文")
    secret: str = Field(min_length=16, description="HMAC 签名密钥；仅创建响应返回明文")


class HookListResponse(BaseModel):
    items: List[HookView]
    total: int


class HookActionResponse(BaseModel):
    ok: bool
    id: str


class HookRotateResponse(BaseModel):
    """轮换响应（ADR-0334 WP2）：新明文 secret **只在本次响应出现一次**；
    旧签名在 ``grace_until`` 前仍被接受，到期后只认新 secret。"""

    hook: HookView
    secret: str = Field(min_length=16, description="新 HMAC 签名密钥；仅本次响应返回明文")
    grace_until: datetime = Field(description="旧签名宽限截止（UTC）")


class WebhookTriggerRequest(BaseModel):
    """POST /hooks/workflows/{token} 请求体（签名覆盖原始字节，本模型仅入参形状）。"""

    model_config = ConfigDict(extra="allow")

    delivery_id: Optional[str] = Field(default=None, max_length=255, description="幂等键；缺省时服务端生成")
    inputs: Optional[Dict[str, Any]] = None


class WebhookTriggerResponse(BaseModel):
    """202 响应：run 已创建（同步执行完成后返回）。"""

    delivery_id: str
    run_id: str
    workflow_id: str
    status: str = "accepted"


# ── 运行指标（WP4 / ADR-0334 WP6 时间序列）────────────────────────────


class FailureReasonCount(BaseModel):
    reason: str
    count: int


class MetricSeriesPoint(BaseModel):
    """单个时间桶的窗口口径指标（桶内样本不足的维度诚实降级为 null）。"""

    bucket_start: datetime = Field(description="桶起点（UTC；hour/day 桶界）")
    run_count: int
    success_rate: Optional[float] = None
    p50_ms: Optional[int] = None
    p95_ms: Optional[int] = None
    reuse_hit_rate: Optional[float] = None
    # ── v5（ADR-0338 WP5）additive 成本列 ──────────────────────────
    #: 桶内已物化运行成本合计（micro-USD；无物化样本 → None）。
    cost_total_micro_usd: Optional[int] = None
    #: 桶内成本来源闭合（ADR-0329 四态；无样本 → None）。
    cost_source: Optional[str] = None


class WorkflowRunMetricsResponse(BaseModel):
    """GET …/metrics 响应（窗口聚合；数据不足的维度诚实降级为 null）。

    ADR-0334 WP6 增补（additive，BREAKING=0）：``bucket`` + ``series[]``
    —— 按桶的同类口径时间序列；不传 ``bucket`` 参数时 series 为空列表
    （旧客户端不受影响）。
    """

    workflow_id: str
    run_count: int
    #: completed / (completed + failed)；分母 0 → None。
    success_rate: Optional[float] = None
    p50_ms: Optional[int] = None
    p95_ms: Optional[int] = None
    #: 窗口内 run_fingerprint 与更早 run 重复的比例（结果复用代理）；
    #: 样本 < 2 → None。
    reuse_hit_rate: Optional[float] = None
    failure_reasons: List[FailureReasonCount] = Field(default_factory=list)
    window_days: int
    #: "hour" | "day"；未请求时间序列时为 None。
    bucket: Optional[str] = None
    #: 时间桶序列（bucket_start 升序、含空桶——空桶 run_count=0 其余 null）。
    series: List[MetricSeriesPoint] = Field(default_factory=list)
    # ── v5（ADR-0338 WP5）additive 成本列 ──────────────────────────
    #: 窗口内已物化运行成本合计（micro-USD；无物化样本 → None）。
    cost_total_micro_usd: Optional[int] = None
    #: 窗口成本来源闭合（provider/estimated/mixed/unknown；无样本 → None）。
    cost_source: Optional[str] = None
    # ── v6（ADR-0341 WP4）additive SLA 列 ──────────────────────────
    #: SLA 达成率（窗口内终态 run 判据重放；无 SLA/无样本 → None）。
    sla_compliance_rate: Optional[float] = None
    #: 纳入达成率重放的终态 run 数（诚实披露分母）。
    sla_evaluated_runs: int = 0
    #: 目标域启用的 SLA 数。
    sla_count: int = 0
    #: 违约判据分布（max_duration_ms / min_success_rate / max_queue_minutes）。
    sla_breach_reasons: Dict[str, int] = Field(default_factory=dict)


__all__ = [
    "FailureReasonCount",
    "HookActionResponse",
    "HookCreateRequest",
    "HookCreateResponse",
    "HookListResponse",
    "HookRotateResponse",
    "HookView",
    "MetricSeriesPoint",
    "ScheduleActionResponse",
    "ScheduleCreateRequest",
    "ScheduleListResponse",
    "ScheduleMutationResponse",
    "ScheduleRunListResponse",
    "ScheduleRunView",
    "ScheduleUpdateRequest",
    "ScheduleView",
    "WebhookTriggerRequest",
    "WebhookTriggerResponse",
    "WorkflowRunMetricsResponse",
]
