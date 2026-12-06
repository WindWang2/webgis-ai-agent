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


# ── 运行指标（WP4）────────────────────────────────────────────────────


class FailureReasonCount(BaseModel):
    reason: str
    count: int


class WorkflowRunMetricsResponse(BaseModel):
    """GET …/metrics 响应（窗口聚合；数据不足的维度诚实降级为 null）。"""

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


__all__ = [
    "FailureReasonCount",
    "HookActionResponse",
    "HookCreateRequest",
    "HookCreateResponse",
    "HookListResponse",
    "HookView",
    "ScheduleActionResponse",
    "ScheduleCreateRequest",
    "ScheduleListResponse",
    "ScheduleMutationResponse",
    "ScheduleUpdateRequest",
    "ScheduleView",
    "WebhookTriggerRequest",
    "WebhookTriggerResponse",
    "WorkflowRunMetricsResponse",
]
