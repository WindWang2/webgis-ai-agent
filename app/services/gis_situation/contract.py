"""GISSituation —— 结构化 GIS 情境契约 v1（方向 2 S1，ADR-0252）。

把"聊天上下文"升级为有来源、有新鲜度、有 revision、有界的会话世界状态。
十一个 context 分区对齐任务书模型；每个分区由命名 SitFact 组成（严格
schema，extra=forbid —— 拼写错误在编译期暴露而非静默丢字段）。

红线（与 V6 三层块 / GISWorldState 同纪律）：
- **绝无 payload**：图层/数据集只携带 ref/类型/计数/摘要（有界）；
- **确定性**：同 store 输入同输出 —— 无 wall-clock（compiled_at 由调用方
  传入）、无随机、无 LLM；全部列表固定排序；
- **显式 unknown**：无证据是 known 语义的一部分，不猜默认值；
- **只读**：编译/投影不写任何权威状态（唯一例外：diff 层的前进快照，
  见 diff.py，单向只进不退）。
"""
from __future__ import annotations

from typing import Any, Dict, List

from pydantic import BaseModel, ConfigDict, Field

from app.services.gis_situation.facts import SitFact, unknown

COMPILER_VERSION = 1

#: 有界上限（编译期裁剪；投影层另有 byte cap）。
MAX_DATASET_FACTS = 24
MAX_LAYER_SUMMARIES = 100
MAX_SOURCE_SUMMARIES = 100
MAX_PROGRESS_ROWS = 16
MAX_INTERACTIONS = 12
MAX_PROVENANCE_EVIDENCE = 8


class SituationRevision(BaseModel):
    """复合 revision（字典序单调），四个独立单调分量：

    - ``mutation_revision``：MapSpec CAS 权威令牌；
    - ``observation_sequence``：runtime 渲染观察通道（reconciliation 驱动）；
    - ``frontend_sequence``：pre-turn 前端快照通道（每轮自增 —— 纯交互
      变化（无 mutation/无渲染 ACK）也推进 revision，否则快照滞留会让
      diff 每轮幻影重复）；
    - ``interaction_sequence``：S4 交互环。

    两观察通道计数器独立，不能取 max（会吞掉 pre-turn 的推进）。迟到的
    事件只允许推高对应分量；任何分量倒退即为 regressed（diff 层拒收，
    快照不前进 —— DC-5）。
    """

    model_config = ConfigDict(extra="forbid")

    mutation_revision: int = 0
    observation_sequence: int = 0
    frontend_sequence: int = 0
    interaction_sequence: int = 0

    def as_tuple(self) -> tuple:
        return (
            self.mutation_revision,
            self.observation_sequence,
            self.frontend_sequence,
            self.interaction_sequence,
        )

    def ge(self, other: "SituationRevision") -> bool:
        return all(current >= previous for current, previous in zip(self.as_tuple(), other.as_tuple(), strict=True))


class SituationIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    turn_id: str = ""
    revision: SituationRevision = Field(default_factory=SituationRevision)
    compiled_at: str = ""  # 调用方传入（session 冻结时钟策略）；确定性要求
    compiler_version: int = COMPILER_VERSION


class UserGoalContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: SitFact
    plan_id: SitFact
    recipe_id: SitFact
    progress: SitFact  # [{capability,status}] 有界


class GeographicContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    viewport: SitFact       # 前端 observed（center/zoom/bearing/pitch/bounds）
    framed_view: SitFact    # agent desired（mapspec.view，framed 语义）
    scope_name: SitFact     # 视口区域名（viewport_naming 派生）
    user_location: SitFact
    scale: SitFact          # zoom → 档位（derived.zoom，不是新事实源）
    crs: SitFact            # v1 无权威 CRS 事实 → 显式 unknown
    # GOAL-20261128-04 additive：有界视图史摘要（最近 ≤3 代 seq/origin/zoom/
    # center/revision + 锚点计数 + 导游标 + 淘汰披露）。「回到刚才那张图」的
    # 指代面；句柄解析权威在 gis_situation.view_history（工具按需取）。
    # default_factory=unknown：旧构造方（测试/既有调用）零改动兼容。
    view_history: SitFact = Field(
        default_factory=lambda: unknown(source="gis_situation.view_history"))


class TemporalContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_started_at: SitFact
    requested_period: SitFact   # SessionPlan 章节的时间要求（无则 unknown）
    data_coverage: SitFact      # 描述符时间覆盖摘要（有界）
    active_time_slice: SitFact  # v1 无权威时间片事实 → 显式 unknown


class DataContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    datasets: SitFact    # [{ref_id,alias,kind?,content_revision?,feature_count?}] 有界
    active_roles: SitFact  # {role: ref_id}（mapspec sources 的 context_role）
    quality: SitFact     # v1 无会话级质量事实 → unknown（ads facts 属 project 级）
    freshness: SitFact   # 观察到的最大 ref content_revision


class MapContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    desired_revision: SitFact
    fingerprint: SitFact
    layers: SitFact      # 有界摘要（id/type/visible/role）
    layer_count: SitFact
    layer_ids: SitFact = Field(default_factory=lambda: SitFact(source="mapspec.layers"))
    sources: SitFact     # 有界摘要
    basemap: SitFact
    observed: SitFact    # runtime 观察阶梯摘要（observation_states 派生）
    # PR-C：版面组件有界摘要（标题/副标题/指北针/比例尺/图例族…的 enabled +
    # 截断文本）。Map Studio 是主编辑面 —— 用户在 Studio 的改动必须进入
    # agent 情境，否则 agent 会凭旧认知覆盖。additive，缺省 unknown。
    layout: SitFact = Field(
        default_factory=lambda: SitFact(source="mapspec.layout.components"))
    # GOAL-20261130-04 WP3：纸面作者编辑现场（UI 经 REST 显式发布的
    # 当前页/选中组件（含毫米框+锁投影）/草稿存在性）。absent=未发布，
    # 不是无人编辑；未提交草稿内容不可见。缺省 unknown，旧构造方零改动。
    print_authoring: SitFact = Field(
        default_factory=lambda: SitFact(source="map_state._print_layout_author_context"))


class AnalysisContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_progress: SitFact  # {total,ready,running,complete,failed}
    stale_nodes: SitFact
    artifacts: SitFact      # 进度行 bound_ref 去重有界
    # ADR-0285 D1：当前选择的**声称面**（ClaimedScope 纯派生，零 IO——
    # kind/layer_id/dataset_ref/feature_ids ≤50/claimed_at_seq）。验证面
    # （ref 所有权/revision/存活）在 analysis_scope.validate_analysis_scope
    # 按需执行（工具拉取），编译期不解析大 payload。
    selection_scope: SitFact = Field(
        default_factory=lambda: unknown(source="map_state._interaction_ir_ledger")
    )
    # G05：情境化多方案候选的有界投影（候选摘要行/共享基准/活跃锁定）。
    # default_factory=unknown：旧构造方（测试/既有调用）零改动兼容 ——
    # 未接线场景显式 unknown，不猜默认。来源 = scenario_harness 注册表。
    scenarios: SitFact = Field(
        default_factory=lambda: unknown(source="map_state._scenario_candidates")
    )
    # GOAL-20261201-06：多视图比较现场（pane 身份/来源/同步/选择归属/渲染观测）。
    # default_factory=unknown：旧构造方零改动；未接线时不猜默认值。
    comparison: SitFact = Field(
        default_factory=lambda: unknown(source="map_state._map_comparison_scene")
    )


class CartographicContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: SitFact       # should_inject_verdict 门后三态（none 即 unknown 语义）
    product_status: SitFact
    render_status: SitFact
    recipe_id: SitFact


class InteractionContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected_feature: SitFact
    focus_layer_id: SitFact
    user_hidden_layers: SitFact   # durable user 决策（provenance 裁决）
    pending_mutations: SitFact    # 进行中后台任务（event_log 派生）
    recent_interactions: SitFact  # S4 交互环投影（有界）
    display_mode: SitFact         # is_3d
    # /goal 03 additive：持久要素编辑回执（EditActionReceipt 的 situation
    # 投影 —— journal 最近 ≤5 条，数据面事件非交互事件，不进 IR 词表）。
    # default_factory=unknown：旧构造方（测试/既有调用）零改动兼容。
    feature_edits: SitFact = Field(
        default_factory=lambda: unknown(source="map_state._feature_edit_journals")
    )


class DeliveryContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: SitFact       # v1：unknown（交付意图尚无会话级权威事实）
    display_mode: SitFact
    export_format: SitFact


class ConstraintsContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explicit: SitFact    # 用户显式约束（SessionPlan 章节；无则 unknown）
    budget: SitFact      # v1 unknown
    security: SitFact    # v1 unknown


class SituationEvidence(BaseModel):
    """编译证据面：哪些源在场、哪些失败、哪些被有界裁剪、溯源尾部。"""

    model_config = ConfigDict(extra="forbid")

    sources_ok: List[str] = Field(default_factory=list)
    sources_unavailable: List[str] = Field(default_factory=list)
    omitted: List[str] = Field(default_factory=list)  # 编译期裁剪记录（通道名）
    provenance_tail: List[Dict[str, Any]] = Field(default_factory=list)


class GISSituation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identity: SituationIdentity
    user_goal: UserGoalContext
    geographic: GeographicContext
    temporal: TemporalContext
    data: DataContext
    map: MapContext
    analysis: AnalysisContext
    cartographic: CartographicContext
    interaction: InteractionContext
    delivery: DeliveryContext
    constraints: ConstraintsContext
    evidence: SituationEvidence

    # ── 序列化 ──────────────────────────────────────────────────────────

    def to_dict(self) -> Dict[str, Any]:
        """紧凑 JSON 面（unknown 事实无 value；供快照持久化与 inspector）。"""
        return self.model_dump(mode="json", exclude_none=True)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GISSituation":
        return cls.model_validate(data)

    def iter_facts(self):
        """遍历 (context_name, fact_name, fact) —— 查询/diff/inspector 共用。"""
        for ctx_name in (
            "user_goal", "geographic", "temporal", "data", "map",
            "analysis", "cartographic", "interaction", "delivery",
            "constraints",
        ):
            ctx = getattr(self, ctx_name)
            for fact_name in ctx.model_dump():
                yield ctx_name, fact_name, getattr(ctx, fact_name)
