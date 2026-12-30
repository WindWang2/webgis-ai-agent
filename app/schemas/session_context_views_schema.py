"""G37 会话模型运行配置 + G43 上下文资料工作台 HTTP 响应契约。

逐字段镜像 ``app.services.chat.model_runtime``（目录/偏好/用量）与
``app.services.turn_context_store`` / ``app.services.context_assembly``
（资料目录/策略/预览/回执）的运行时形状。所有模型 ``extra="allow"``：
未知字段原样透传，保证挂模前后响应体逐字节一致。
"""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

#: 自由结构 JSON 对象载荷（metadata/bindings/outputs/manifest 等字段）。
#: #1550 接缝具名化（debt ratchet dict_str_any）：字段注解统一写
#: ``JsonPayload``；运行时与 ``JsonPayload`` 是同一个对象，pydantic
#: 校验/序列化行为不变。
JsonPayload = Dict[str, Any]


# ── G37 会话模型视图 ──────────────────────────────────────────────────────


class SessionModelCatalogItem(BaseModel):
    """目录项公开投影（session_catalog.public_payload）。"""

    model_config = ConfigDict(extra="allow")

    item_id: str = ""
    model_id: Optional[str] = None
    label: Optional[str] = None
    provider: Optional[str] = None
    available: Optional[bool] = None
    unavailable_reason: Optional[str] = None


class SessionModelPreference(BaseModel):
    model_config = ConfigDict(extra="allow")

    mode: str
    model_id: Optional[str] = None
    thinking_level: Optional[str] = None
    session_token_cap: Optional[int] = None
    revision: int = 0


class SessionModelLastTurn(BaseModel):
    model_config = ConfigDict(extra="allow")

    turn_id: str = ""
    status: str = ""
    mode: str = ""
    requested_model: Optional[str] = None
    effective_model: Optional[str] = None
    thinking_requested: Optional[str] = None
    thinking_effective: Optional[str] = None
    response_model: Optional[str] = None
    catalog_generation: Optional[str] = None
    created_at: Optional[str] = None


class SessionModelViewResponse(BaseModel):
    """GET /sessions/{id}/model（目录 + preference + 目标解析 + 最近回执）。"""

    model_config = ConfigDict(extra="allow")

    session_id: str
    catalog_generation: str = ""
    catalog: List[JsonPayload] = Field(default_factory=list)
    preference: SessionModelPreference
    target: JsonPayload = Field(default_factory=dict)
    last_turn: Optional[SessionModelLastTurn] = None
    pending_next_turn: bool = False
    thinking_controllable: bool = False
    budget: JsonPayload = Field(default_factory=dict)


class SessionModelPutResponse(BaseModel):
    """PUT /sessions/{id}/model（CAS 写入回执；生效在 turn 边界）。"""

    model_config = ConfigDict(extra="allow")

    session_id: str
    preference: SessionModelPreference
    effective_when: str
    pending_next_turn: bool = False
    thinking_controllable: bool = False


class SessionUsageTokenBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    input: int = 0
    output: int = 0
    cacheRead: int = 0
    cacheWrite: int = 0
    total: int = 0


class SessionUsageTurn(BaseModel):
    model_config = ConfigDict(extra="allow")

    turn_id: str = ""
    status: str = ""
    mode: str = ""
    requested_model: Optional[str] = None
    effective_model: Optional[str] = None
    thinking_requested: Optional[str] = None
    thinking_effective: Optional[str] = None
    response_model: Optional[str] = None
    tokens: SessionUsageTokenBlock = Field(default_factory=SessionUsageTokenBlock)
    cost_total_micro_usd: Optional[int] = None
    cost_source: Optional[str] = None
    complete: Optional[bool] = None
    records: JsonPayload = Field(default_factory=dict)
    created_at: Optional[str] = None


class SessionUsageResponse(BaseModel):
    """GET /sessions/{id}/usage（累计 + 最近 turn + coverage 分层）。"""

    model_config = ConfigDict(extra="allow")

    session_id: str
    totals: SessionUsageTokenBlock = Field(default_factory=SessionUsageTokenBlock)
    turns_recorded: int = 0
    turns_incomplete: int = 0
    cost_total_micro_usd: Optional[int] = None
    cost_source: str = "unknown"
    recent_turns: List[SessionUsageTurn] = Field(default_factory=list)
    coverage: JsonPayload = Field(default_factory=dict)
    # WP3/B6（GOAL-20261127-01）：预算块（cap=生效上限；None=无预算控制；
    # used/remaining 仅在 cap 有界时出现）—— 与 budget_admission 同一权威。
    budget: JsonPayload = Field(default_factory=dict)


class SessionRuntimeResponse(BaseModel):
    """GET /sessions/{id}/runtime（WP4 运行质量聚合投影，只读）。

    turns = 账本最近 turn（含 attempt 链）；provider_health = 路由健康表
    白名单投影（进程级，无用户内容）；vendor_session_stats = vendor 视角
    对账块（不可达时 available=false + reason，不伪造）；
    vendor_diagnostics = vendor stderr 诊断的 typed 投影（GOAL-20261128-01
    WP3）：进程级配置诊断，与 provider_health 同属「进程级运营元数据」；
    ``available=true`` 时含环内行数、vendor 诊断行计数与最后一条 models.json
    诊断块（``models_config{category, severity, detail}``：category 为封闭词表，
    detail 只含正则提取的 token、形态校验的 typebox 条目与常量
    ``File: <path>``），不可达时 available=false + reason。**原始 stderr 行与
    锚点行自由文本都不出进程**；出面的文本经路径/URL/秘密形态净化。
    """

    model_config = ConfigDict(extra="allow")

    session_id: str
    turns: List[JsonPayload] = Field(default_factory=list)
    totals: JsonPayload = Field(default_factory=dict)
    budget: JsonPayload = Field(default_factory=dict)
    provider_health: JsonPayload = Field(default_factory=dict)
    vendor_session_stats: JsonPayload = Field(default_factory=dict)
    vendor_diagnostics: JsonPayload = Field(default_factory=dict)
    #: GOAL-20261129-01 WP3：续作位置（检查点四态投影）+ token 可见性
    #: （estimated plan_budget 分列 actual vendor contextUsage）。
    #: 检查点缺席/存储不可用 → available=false + reason（不伪造）。
    continuation: JsonPayload = Field(default_factory=dict)
    #: GOAL-20261130-01 WP5：能力代际状态（**用户级有界投影** —— 只两个闭词
    #: 表状态词 ``surface_state``/``config_state``，不含指纹、worker 计数、
    #: 路径；admin 细节在 /metrics/digest 的 pi_capability_epoch 段）。
    #: 桥缺席 → available=false + reason（不伪造）。
    capability_epoch: JsonPayload = Field(default_factory=dict)


class PiObservabilityResponse(BaseModel):
    """GET /sessions/{id}/pi-observability（ADR-0339 WP1，只读聚合）。

    Pi 运行时状态的统一可观测面（「看得见、测得准、省得下」）：全部块为
    既有权威的**有界投影**，非第二事实源；任何块不可用 → ``available=false
    + reason``（typed 降级，不伪造空值）。

    - ``provider_health``：路由健康表白名单投影（进程级运营元数据，与
      runtime 端点同源同字段）；
    - ``strict_fallback``：strict 上送回落事件计数与信号统计（strict_compat
      进程台账）；
    - ``provider_switch``：provider 故障切换披露（ADR-0339 WP2：会话过滤的
      切换/回切事件 + 全局计数；decision_log 结构化事件的同源投影）；
    - ``usage_summary``：会话用量合流摘要（含 ADR-0339 WP3 的
      ``cache_hit_rate`` 加性视图；分母 0 = unknown，不写假值）；
    - ``continuation_checkpoint``：续作检查点四态位置（absent/blocked/ok）。
    """

    model_config = ConfigDict(extra="allow")

    session_id: str
    provider_health: JsonPayload = Field(default_factory=dict)
    strict_fallback: JsonPayload = Field(default_factory=dict)
    provider_switch: JsonPayload = Field(default_factory=dict)
    usage_summary: JsonPayload = Field(default_factory=dict)
    cache_hit_rate: JsonPayload = Field(default_factory=dict)
    continuation_checkpoint: JsonPayload = Field(default_factory=dict)
    #: ADR-0347 WP3：工具面预算（两道 schema 预算的占用/余量/被挤出名单，
    #: canonical 单域代表查询 —— 代码树治理面，非会话事实；registry 缺席
    #: → available=false typed 降级）。
    tool_budget: JsonPayload = Field(default_factory=dict)
    #: ADR-0366（GOAL-20261230-P 组 C）：决策辅助触发观测 —— 会话过滤的
    # 最近观测（触发原因码/候选集/置信/采纳）+ 进程合计与延迟分位。
    decision_assist: JsonPayload = Field(default_factory=dict)
    #: ADR-0366（组 C）：直呼面观测 —— deferred 长尾直呼的代理/拒绝/直调
    # 计数（vendor 侧 directCallError 回答在 vendor 进程内完成，宿主观测面
    # 为其宿主可见的代理与拒绝事件，note 字段如实标注口径）。
    direct_call_surface: JsonPayload = Field(default_factory=dict)
    #: ADR-0366（组 B）：catalog 中毒自愈观测 —— 触发/冷却跳过/respawn/失败
    # 计数 + 最近样本 + 会话过滤审计事件（迁移 0134 表，缺席诚实降级）。
    catalog_selfheal: JsonPayload = Field(default_factory=dict)


# ── G43 上下文资料视图 ────────────────────────────────────────────────────


class ContextSourcesResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str
    project_id: str = ""
    sources: List[JsonPayload] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)


class SourcePolicyView(BaseModel):
    """SourcePolicy.as_bounded_dict 形状。"""

    model_config = ConfigDict(extra="allow")

    schema: str = ""
    session_id: str = ""
    mode: str = "auto"
    preferred: List[str] = Field(default_factory=list)
    excluded: List[str] = Field(default_factory=list)
    policy_version: int = 0


class ContextPolicyResponse(BaseModel):
    """GET/PUT /sessions/{id}/context-policy 共用。"""

    model_config = ConfigDict(extra="allow")

    session_id: str
    policy: SourcePolicyView
    effective_when: Optional[str] = None
    scope_note: str = ""


class ContextPreviewBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    domain: str = ""
    available: bool = False
    reason: str = ""
    est_tokens: int = 0
    chars: Optional[int] = None


class ContextPreviewResponse(BaseModel):
    """POST /sessions/{id}/context-preview（只读投影；非发送回执）。"""

    model_config = ConfigDict(extra="allow")

    schema: str
    session_id: str
    generated_at: str
    is_preview: bool
    disclaimer: str = ""
    policy: Optional[SourcePolicyView] = None
    blocks: List[ContextPreviewBlock] = Field(default_factory=list)
    sources: List[JsonPayload] = Field(default_factory=list)
    estimate: JsonPayload = Field(default_factory=dict)
    not_previewed: List[str] = Field(default_factory=list)


class ContextReceiptsResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str
    receipts: List[JsonPayload] = Field(default_factory=list)
    coverage_note: str = ""


class ContextReceiptResponse(BaseModel):
    """单 turn 完整回执（turn_context_store._receipt_read_model 形状）。"""

    model_config = ConfigDict(extra="allow")

    receipt_id: Optional[int] = None
    session_id: Optional[str] = None
    turn_id: Optional[str] = None
    run_id: Optional[str] = None
    assembly_mode: Optional[str] = None
    policy_version: Optional[int] = None
    digest: Optional[str] = None
    status: Optional[str] = None
    not_sent_reason: Optional[str] = None
    disposition: Optional[str] = None
    turn_outcome: Optional[str] = None
    user_message_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    payload: JsonPayload = Field(default_factory=dict)


# ── ADR-0337 WP4：portable session 导出 / 导入契约 ──────────────────────────


class PortableSessionExportResponse(BaseModel):
    """``GET /chat/sessions/{id}/export`` 的 portable bundle（脱敏 + 有界）。"""

    model_config = ConfigDict(extra="allow")

    format: str = "webgis.portable_session"
    version: int = 1
    exported_at: str = ""
    source_session_id: str = ""
    bundle_fingerprint: str = ""
    continuation_checkpoint: Optional[JsonPayload] = None
    usage_summary: JsonPayload = Field(default_factory=dict)
    decision_log_summary: JsonPayload = Field(default_factory=dict)


class PortableSessionImportRequest(BaseModel):
    """``POST /chat/sessions/import`` 请求体（冲突策略封闭词表）。"""

    model_config = ConfigDict(extra="forbid")

    bundle: JsonPayload = Field(..., description="export_session 产出的 portable bundle")
    conflict_policy: str = Field(
        default="rename", description="skip | rename | overwrite",
    )


class PortableSessionImportResponse(BaseModel):
    """导入结果（typed：imported / skipped / 校验错误由端点层 422/413 承载）。"""

    model_config = ConfigDict(extra="allow")

    imported: bool = False
    skipped: bool = False
    session_id: str = ""
    conflict_policy: str = ""
    checkpoint_imported: bool = False
    identity_preserved: bool = False
    source_session_id: str = ""
    bundle_fingerprint: str = ""


# ── ADR-0342 WP3/WP4：会话分叉 / 分叉对比契约 ──────────────────────────────


class SessionForkRequest(BaseModel):
    """``POST /chat/sessions/{id}/fork`` 请求体（turn 定位分叉点）。"""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(
        ..., min_length=1, max_length=64,
        description="source 会话中作为分叉点的 turn id",
    )


class SessionForkResponse(BaseModel):
    """分叉结果（typed：新会话 + 检查点继承四态 + 用量起点披露）。"""

    model_config = ConfigDict(extra="allow")

    forked: bool = False
    idempotent: bool = False
    session_id: str = ""
    source_session_id: str = ""
    turn_id: str = ""
    #: restore typed 四态（resumed / requires_replan / absent / blocked）
    #: —— 与 restore_continuation 同词表（检查点继承 + revalidate 结果）。
    continuation: JsonPayload = Field(default_factory=dict)
    #: 用量起点：inherited=False / cost_not_inherited=True +
    #: source_at_fork（分叉时刻 source 用量，informational）。
    usage_baseline: JsonPayload = Field(default_factory=dict)


class SessionForkCompareResponse(BaseModel):
    """``GET /chat/sessions/{id}/fork-compare?other=``（只读对比）。

    同族判定（family root 相等）在服务层；差异模型风格对齐 workflow
    compare：各侧决策日志（分叉后新增）/ 用量与成本（含 cost delta）/
    检查点状态，全部为既有权威的有界投影。
    """

    model_config = ConfigDict(extra="allow")

    session_id: str = ""
    other_session_id: str = ""
    family_root: str = ""
    sessions: JsonPayload = Field(default_factory=dict)
    decision_delta: Optional[int] = None
    cost_delta_micro_usd: Optional[int] = None


class SessionForkMergeRequest(BaseModel):
    """``POST /chat/sessions/{id}/fork-merge`` 请求体（ADR-0347 WP5）。

    一个或多个同族分叉会话合并回本会话；空列表拒绝，单次 ≤ 8 来源
    （服务层同款有界纪律，输入面双重兜底）。
    """

    model_config = ConfigDict(extra="forbid")

    source_session_ids: List[Annotated[str, StringConstraints(
        min_length=1, max_length=255)]] = Field(
        ..., min_length=1, max_length=8,
        description="同族分叉会话 id 列表（保序去重后逐个合并；条目级 "
                    "非空——全空白由服务层 typed 422 兜底）",
    )


class SessionForkMergeResponse(BaseModel):
    """分叉族合并结果（typed：per-source 报告 + 全局合计 + 检查点披露）。

    决策日志按时间追加并标注来源；产物以来源登记为准重建血缘边；续作
    检查点不合并（``checkpoint_revalidate.checkpoint_merged=false`` 显式
    在场），仅对来源检查点给只读 revalidate 披露。幂等：同一来源重复
    合并不重复计入（``idempotent=true``）。
    """

    model_config = ConfigDict(extra="allow")

    merged: bool = False
    session_id: str = ""
    family_root: str = ""
    sources: List[JsonPayload] = Field(default_factory=list)
    totals: JsonPayload = Field(default_factory=dict)
