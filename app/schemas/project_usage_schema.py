"""G-usage 项目级用量汇总 HTTP 契约（GOAL-20261206-P5 WP5，ADR-0332）。

逐字段镜像 ``app.services.chat.model_runtime.usage_ledger.\
project_usage_summary`` 的聚合形状。``extra="allow"``：未知字段原样透传
（与 session_context_views_schema 同策略，字段契约快照只增不改）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict


class UsageTotals(BaseModel):
    """token 分项（宿主 turn + 带外行 + Pi 台账投影合流口径）。"""

    model_config = ConfigDict(extra="allow")

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0


class UsageGroup(BaseModel):
    """一个分组键（session / model / caller）下的聚合投影。"""

    model_config = ConfigDict(extra="allow")

    key: str
    calls: int = 0
    totals: UsageTotals = UsageTotals()
    cost_total_micro_usd: Optional[int] = None
    cost_source: str = "unknown"


class ProjectUsageSummaryResponse(BaseModel):
    """``GET /api/v1/projects/{project_id}/usage-summary`` 响应。"""

    model_config = ConfigDict(extra="allow")

    project_id: str
    window_days: int
    group_by: str
    sessions_counted: int = 0
    calls: int = 0
    totals: UsageTotals = UsageTotals()
    cost_total_micro_usd: Optional[int] = None
    cost_source: str = "unknown"
    groups: List[UsageGroup] = []
    #: 无主带外行计数（session_id=""，不编造归属 —— 不参与本项目聚合，
    #: 只如实披露）。``coverage=unattributed``（pi_usage_ledger 闭合词表）。
    unattributed_calls: int = 0
    #: Pi 进程内台账有快照的会话数（best-effort 合流；0 = 无进程内快照）。
    pi_side_available_sessions: int = 0
    #: 聚合窗口截断披露：命中行数超过有界扫描上限时为 True（token 分项
    #: 按窗口行求和，不冒充全量；成本/计数走列聚合恒为全量）。
    tokens_truncated: bool = False
    notes: Dict[str, Any] = {}
