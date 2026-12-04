"""对话子系统契约模型（V9 契约基石，ADR-0138）。

从 `app/api/routes/chat.py` 内联迁出；路由文件只 import。
校验器逻辑原样迁移（行为不变）；_bounded_canvas / _MAX_CANVAS_PX
随模型一并迁入（chat.py 回引）。
"""
from __future__ import annotations

import json
from typing import Annotated, Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_MAX_CANVAS_PX = 16384

#: 画布动作封闭词表（ADR-0194；词表权威定义在
#: app/services/gis_situation/canvas_affordance.py，schema 层用 Literal
#: 字面量避免 schemas → services 反向依赖）。
_CANVAS_ACTION_KINDS = (
    "box_select", "freehand_lasso", "polygon_lasso",
    "highlight", "measure", "snap_pick", "widget_reply",
)
CanvasActionKind = Literal[
    "box_select", "freehand_lasso", "polygon_lasso",
    "highlight", "measure", "snap_pick", "widget_reply",
]
assert set(_CANVAS_ACTION_KINDS) == set(CanvasActionKind.__args__)  # type: ignore[attr-defined]


class CanvasActionDTO(BaseModel):
    """一条画布可供性动作（前端 → 后端，ADR-0194 spec §1.2）。

    schema 层做接受面校验（封闭词表 + 有界字段）；服务端白名单投影
    （未知键剥离、几何坐标复核）在 canvas_affordance.normalize_envelope，
    两层校验各司其职。
    """

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(min_length=1, max_length=64)
    kind: CanvasActionKind
    geometry: Optional[dict] = None
    screen_px: Optional[dict] = None
    layer_refs: list[str] = Field(default_factory=list, max_length=8)
    map_view: Optional[dict] = None
    created_at: Optional[float] = Field(default=None, ge=0, le=9_007_199_254_740_991)
    meta: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _cap_meta_size(self):
        # meta 携带 widget_reply / measure_value / snap_targets 等自由结构，
        # 8KB 封顶（信封总闸 64KB 的单条预算；拒绝式，不做静默截断）。
        if len(json.dumps(self.meta, ensure_ascii=False, default=str).encode("utf-8")) > 8 * 1024:
            raise ValueError("canvas action meta exceeds 8KB")
        return self


class CanvasActionsEnvelopeDTO(BaseModel):
    """画布动作信封（ADR-0194 spec §1.1）。"""

    model_config = ConfigDict(extra="forbid")

    envelope_id: str = Field(default="", max_length=64)
    client_generation: Optional[int] = Field(
        default=None, ge=1, le=9_007_199_254_740_991
    )
    client_ts: Optional[float] = Field(default=None, ge=0, le=9_007_199_254_740_991)
    actions: list[CanvasActionDTO] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def _cap_serialized_size(self):
        if len(self.model_dump_json().encode("utf-8")) > 64 * 1024:
            raise ValueError("serialized canvas_actions envelope exceeds 64KB")
        return self


def _bounded_canvas(raw: Any) -> Optional[dict[str, int]]:
    """canvas 有界校验（V6 W8 证据门）。

    width/height 须为正整数（bool 除外；整数值 float 归一为 int）且
    ≤ _MAX_CANVAS_PX；缺席 / 非 dict / 非数字 / 非正 / 超限 → None
    （调用方省略该键 —— 按「证据缺席」诚实降级，不做像素级判定）。
    只返回 {width, height} 投影（不透传客户端多发键）。
    """
    if not isinstance(raw, dict):
        return None
    vals: list[int] = []
    for key in ("width", "height"):
        value = raw.get(key)
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            ivalue = value
        elif isinstance(value, float) and value.is_integer():
            ivalue = int(value)
        else:
            return None
        if not 0 < ivalue <= _MAX_CANVAS_PX:
            return None
        vals.append(ivalue)
    return {"width": vals[0], "height": vals[1]}


class ChatAttachmentRef(BaseModel):
    """G36（ADR-0291）：聊天附件引用 —— 只携 evidence ref，不携字节。

    bytes 仅经受权 intake 端点（multipart）进入 blob store；本 DTO 是
    ChatRequest 的加性字段（256KB 整闸不受影响）。服务端在 turn 发送时
    复验归属/存在/约束（bridge ``_resolve_turn_images``）。
    """

    evidence_id: str = Field(..., pattern=r"^vev-[0-9a-f]{16}$")
    purpose: str = Field(
        "context",
        max_length=32,
        description="用途标记（context/verify_reference 等；回执披露用）",
    )


class ChatRequest(BaseModel):
    """聊天请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "message": "对这份数据做缓冲区分析",
                    "session_id": "sess-123",
                    "map_state": None,
                    "skill_name": None,
                    "project_id": None,
                }
            ]
        }
    )

    message: str = Field(..., min_length=1, max_length=5000)
    # #1717: session_id / skill_name / project_id 是客户端可控字符串 ——
    # 补 max_length 与其它 schema 对齐（lakehouse_schema session_id=128），
    # 无界值会原样进入会话存储/技能目录查找/项目上下文装配。
    session_id: Optional[str] = Field(None, max_length=128)
    map_state: Optional[dict] = Field(None, description="当前的地图状态（视角、图层等）")
    # #1648：skill_name/project_id 为检索/归属键（注册表与项目 id 词表），
    # 128 字符帽 —— 与 MapProductRestoreRequest.session_id 同纪律。
    @field_validator("map_state", mode="before")
    @classmethod
    def _client_perception_only(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if not str(key).startswith("_")}
        return value

    skill_name: Optional[str] = Field(None, max_length=128, description="要激活的技能名称")
    project_id: Optional[str] = Field(
        None,
        max_length=64,
        description=(
            "Active project workspace id; when set, the chat context "
            "assembler renders the project-summary block (datasets + "
            "workflows) for this project. The session metadata store "
            "does not yet persist project_id, so the request body is "
            "the only way to associate a chat turn with a project."
        ),
    )
    # ADR-0194「画布即 Prompt」：前端画布动作随 turn 捎带（与即时端点
    # /canvas-actions 同源同 ingest，服务端内容寻重防双计）。None = 旧
    # 客户端 / 本轮无画布动作。
    canvas_actions: Optional[CanvasActionsEnvelopeDTO] = None
    # G36（ADR-0291）：受权视觉证据 refs（当前图/局部/参考图）。ref-only
    # 线格式 —— bytes 不进请求体；发送时服务端复验归属与约束。
    attachments: list[ChatAttachmentRef] = Field(
        default_factory=list, max_length=4)

    @model_validator(mode="after")
    def _cap_map_state_size(self):
        # #521: map_state is client-controlled and persisted via set_map_state
        # per key; without a bound a multi-MB payload stalls the event loop on
        # every turn start (and is capped nowhere else). Reject truthfully —
        # never silent truncation. NOTE: the bound is measured on the WHOLE
        # serialized request (model_dump_json, mirroring the
        # cartographic-observation DTO), not map_state alone — message is
        # bounded at 5000 chars, so this is the map_state budget with a small
        # constant slack, but the error text must not claim map_state itself
        # exceeded the limit.
        # #1717: 该闸此前以 `self.map_state is not None` 为前提 —— map_state
        # 缺席时整个请求体（超长 session_id / skill_name / project_id 等
        # 客户端可控字段）无任何尺寸上界。现改为全局请求体预算：字段级
        # max_length 之上再加 256KB 整闸，map_state 缺席时同样生效。
        if len(self.model_dump_json().encode("utf-8")) > 256 * 1024:
            raise ValueError("serialized chat request exceeds 256KB")
        return self


class CanvasActionsAckResponse(BaseModel):
    """POST /chat/sessions/{id}/canvas-actions 响应（ADR-0194 摄取裁决投影）。

    与 canvas_affordance.CanvasAffordanceAck.to_dict() 同形 —— V9 契约门
    要求 JSON 端点显式 response_model（ADR-0138），此处为线格式权威镜像。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "accepted": True,
                    "reason": "accepted",
                    "sequence": 17,
                    "accepted_actions": ["act-1"],
                    "rejected_actions": [],
                }
            ]
        }
    )

    accepted: bool
    reason: str = Field(default="", max_length=32)
    sequence: int = Field(default=0, ge=0)
    accepted_actions: list[str] = Field(default_factory=list, max_length=12)
    rejected_actions: list[dict] = Field(default_factory=list, max_length=12)


class ChatResponse(BaseModel):
    """聊天响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "session_id": "sess-123",
                    "content": "分析完成，结果已挂载到地图。",
                    "owner_token": "otok-...",
                }
            ]
        }
    )

    session_id: str
    content: str
    # SEC-08：新建匿名会话时由服务端签发，前端需存储并在后续请求头里回传。
    owner_token: Optional[str] = None
    # G43（ADR-0295）：本轮上下文装配回执摘要（有界；完整回执按
    # session+turn 查询 context-receipts 端点）。None = 无回执（legacy）。
    turn_receipt: Optional[dict] = None


class MapStatePushRequest(BaseModel):
    """POST /chat/sessions/{session_id}/map-state 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "viewport": {"center": [120.1, 30.2], "zoom": 10},
                    "layers": [],
                    "base_layer": "dark",
                    "seq": 7,
                }
            ]
        }
    )

    viewport: Optional[dict] = None
    layers: Optional[list] = Field(default=None, max_length=128)
    base_layer: Optional[str] = Field(default=None, max_length=500)
    # F4: monotonic client seq for the viewport write — an out-of-order older
    # POST landing after the turn-start write is rejected as stale.
    seq: Optional[int] = None

    @model_validator(mode="after")
    def _cap_serialized_size(self):
        # #521: client-controlled body. Viewport hints are persisted; layers
        # are accepted for old clients but not written (#643). Bound at 256KB
        # so a multi-MB push cannot stall the event loop's per-key json.dumps.
        if len(self.model_dump_json().encode("utf-8")) > 256 * 1024:
            raise ValueError("serialized map state push exceeds 256KB")
        return self


class CartographicRuntimeObservationRequest(BaseModel):
    """Bounded actual MapLibre evidence for one MapSpec generation."""

    # Client-minted wall-clock/monotonic hybrid. Arrival order is not state
    # order: a slow stale POST must not overwrite a newer live observation.
    client_generation: int = Field(ge=1, le=9_007_199_254_740_991)
    mapspec_fingerprint: str = Field(min_length=16, max_length=96)
    layers: list[dict[str, Any]] = Field(default_factory=list, max_length=128)
    viewport: dict[str, Any] = Field(default_factory=dict)
    style_loaded: bool
    reconcile_error: str = Field(default="", max_length=500)
    # P9 render observation（增维不换通道，全部 optional 向后兼容）：
    # mapspec_revision 是客户端诊断值 —— 守卫语义由服务端在接受门通过后
    # 盖章当前 _cartographic_mutation_revision（信任边界在服务端）。
    mapspec_revision: Optional[int] = Field(default=None, ge=0, le=9_007_199_254_740_991)
    # chrome 组件观察（resolveMapComponents 派生：id/type/enabled/mounted/
    # anchor/floating/collapsed/rect —— ID 与布尔，无载荷体）。
    components: list[dict[str, Any]] = Field(default_factory=list, max_length=32)
    # 有界 runtime error 环（dedup 后 ≤8 条：message≤160 + target）。
    runtime_errors: list[dict[str, Any]] = Field(default_factory=list, max_length=8)
    # V5 W5：chart_panel 渲染 telemetry（id/rendered/data_points —— ID、
    # 布尔与计数，无载荷体）。None = 客户端未上报（旧构建）—— 持久层
    # 省略该键，服务端按「telemetry 缺席」诚实披露而非误读为空集。
    charts: Optional[list[dict[str, Any]]] = Field(default=None, max_length=32)
    # bounded settle 结果（map 'idle' race 超时）。
    map_idle: Optional[bool] = None
    observed_at: Optional[int] = Field(default=None, ge=0, le=9_007_199_254_740_991)
    # V6 W8：地图容器像素尺寸（floating 组件 rect 的参照系 —— 确定性
    # offscreen/重叠检查的坐标基准）。None = 客户端未上报（旧构建），
    # 服务端按「证据缺席」降级：不做像素级判定，不产生误伤 finding。
    canvas: Optional[dict[str, Any]] = None
    # F13（ADR-0261 D3）：结构化 apply ACK（render_apply_ack.v1）。
    # DTO 层只做形状 + 尺寸门（词表/版本/stale 对账在 ingest 内经
    # validate_render_apply_ack 以服务端盖章 revision 完成后落库）。
    apply_ack: Optional[dict[str, Any]] = None
    # F13（ADR-0261 D5）：渲染性能探针块（render_perf_probes.v1）。
    # 归一在 DTO 层完成（纯数字/封闭键）—— 非法载荷 → None 按证据缺席。
    perf: Optional[dict[str, Any]] = None
    # G3DV2-B M1：scene3d 资产状态快照（纯 3D 会话的真 ACK 面 —— 前端
    # status ring 有界 16 条投影 {asset_id, code, reason?}）。词表与前端
    # scene3d/status.ts 同源；非法载荷 → None 按证据缺席（诚实降级，
    # 绝不 422 整个观察）。
    scene3d_assets: Optional[list[dict[str, Any]]] = None
    # G25 逐画幅真实观察（增维不换通道 —— 与 scene3d_assets 同款纪律）：
    # 浏览器多画幅运行时按 frame_id 上报每帧模式/落定 revision/快照指纹。
    # 词表 = OBSERVATION_MODES 去掉 export_verified（浏览器绝不冒充导出
    # 验证）；非法载荷 → None 按证据缺席（不 422 整个观察）。
    frames: Optional[list[dict[str, Any]]] = None

    @field_validator("frames", mode="before")
    @classmethod
    def _normalize_observation_frames(cls, value: Any) -> Any:
        # 与 canvas/scene3d_assets 同款：非 list/超界/词表外 mode/非法形状
        # → None（证据缺席）；合法条目只保留封闭投影（多余键不透传）。
        # 整批 ≤16（MAX_PLAN_FRAMES=12 之上留余量，取**最新** 16 条）。
        if not isinstance(value, list):
            return None
        allowed_modes = {
            "live_observed", "snapshot", "not_observed", "stale_observation",
        }
        out: list[dict[str, Any]] = []
        for entry in value[-16:]:
            if not isinstance(entry, dict):
                continue
            frame_id = entry.get("frame_id")
            mode = entry.get("mode")
            if not isinstance(frame_id, str) or not frame_id:
                continue
            if not isinstance(mode, str) or mode not in allowed_modes:
                continue
            item: dict[str, Any] = {
                "frame_id": frame_id[:64],
                "mode": mode,
            }
            revision = entry.get("mapspec_revision")
            if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
                item["mapspec_revision"] = revision
            content_revision = entry.get("content_revision")
            if isinstance(content_revision, int) and not isinstance(content_revision, bool):
                item["content_revision"] = content_revision
            fingerprint = entry.get("fingerprint")
            if isinstance(fingerprint, str) and fingerprint:
                item["fingerprint"] = fingerprint[:96]
            source_error = entry.get("source_error")
            if isinstance(source_error, str) and source_error:
                item["source_error"] = source_error[:160]
            out.append(item)
        return out or None

    @field_validator("canvas", mode="before")
    @classmethod
    def _normalize_canvas(cls, value: Any) -> Any:
        # 非法 canvas 不 422 —— 按证据缺席省略（旧客户端零新 finding
        # 语义）；只保留 {width, height} 投影（多发键不透传）。
        return _bounded_canvas(value)

    @field_validator("scene3d_assets", mode="before")
    @classmethod
    def _normalize_scene3d_assets(cls, value: Any) -> Any:
        # 与 canvas/perf 同款纪律：非 list / 超界 / 词表外 code / 非法形状
        # → None（证据缺席）；合法条目只保留 {asset_id, code, reason} 投影
        # （at 等多余键不透传 —— 持久层最小化）。整批 ≤16 与前端环投影同值。
        if not isinstance(value, list):
            return None
        allowed_codes = {
            "mounted", "unmounted", "loading", "load_failed",
            "unavailable", "degraded", "cancelled", "context_lost",
        }
        out: list[dict[str, Any]] = []
        # D7（评审）：超 16 条时保留**最新** 16 条（[-16:]）—— 与前端环投影
        # 的 slice(-16) 同向；曾用 [:16] 丢最新条目且无披露。
        for entry in value[-16:]:
            if not isinstance(entry, dict):
                continue
            asset_id = entry.get("asset_id")
            code = entry.get("code")
            if not isinstance(asset_id, str) or not asset_id:
                continue
            if not isinstance(code, str) or code not in allowed_codes:
                continue
            reason = entry.get("reason")
            item: dict[str, Any] = {
                "asset_id": asset_id[:64],
                "code": code,
            }
            if isinstance(reason, str) and reason:
                item["reason"] = reason[:120]
            out.append(item)
        return out or None

    @field_validator("apply_ack", mode="before")
    @classmethod
    def _gate_apply_ack(cls, value: Any) -> Any:
        # 形状 + 序列化尺寸门（64KB）：ACK 条目在 ingest 处经 fail-closed
        # 校验收敛；此处只防巨型载荷进 pydantic 深校验。
        if not isinstance(value, dict):
            return None
        if len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")) > 64 * 1024:
            return None
        return value

    @field_validator("perf", mode="before")
    @classmethod
    def _normalize_perf(cls, value: Any) -> Any:
        from app.lib.cartography.render_perf_probes import (
            normalize_render_perf_block,
        )

        return normalize_render_perf_block(value)


class MapActionAck(BaseModel):
    """单条地图动作终态 ACK（V3 闭环：前端上报命令执行终态）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "action_id": "act-1",
                    "command": "zoom_to_bbox",
                    "status": "succeeded",
                    "error": "",
                    "started_at": "",
                    "finished_at": "",
                    "duration_ms": 42.0,
                }
            ]
        }
    )

    action_id: str = Field(min_length=1, max_length=64)
    command: str = Field(max_length=64)
    status: Literal["succeeded", "failed", "cancelled", "superseded"]
    error: str = Field(default="", max_length=500)
    started_at: str = Field(default="", max_length=64)
    finished_at: str = Field(default="", max_length=64)
    # le=1e15 拒绝 Infinity/超大值（json.loads("1e999") 会解析成 inf，存进
    # duration_ms 会在序列化/聚合时产生非有限值）。
    duration_ms: Optional[float] = Field(default=None, ge=0, le=1e15)
    correlation: Optional[dict] = None
    requested: Optional[dict] = None
    actual: Optional[dict] = None

    @model_validator(mode="after")
    def _cap_serialized_size(self):
        # 单条 ACK 序列化上限 16KB —— requested/actual 是无界 dict，防超大上报
        # 撑爆会话存储。超限抛 ValueError -> FastAPI 返回 422。
        if len(self.model_dump_json().encode("utf-8")) > 16 * 1024:
            raise ValueError("serialized ack exceeds 16KB")
        return self


class MapActionAckRequest(BaseModel):
    """地图动作 ACK 批量上报体（V3 闭环），单批 ≤50 条。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "acks": [
                        {
                            "action_id": "act-1",
                            "command": "zoom_to_bbox",
                            "status": "succeeded",
                        }
                    ]
                }
            ]
        }
    )

    acks: list[MapActionAck] = Field(max_length=50)


class ToolExecuteRequest(BaseModel):
    """POST /chat/tools/execute 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "tool": "buffer_analysis",
                    "arguments": {"distance_km": 5},
                    "session_id": None,
                    "confirm_destructive": False,
                }
            ]
        }
    )

    tool: str
    arguments: dict = {}
    session_id: Optional[str] = None
    # tier-3 工具（如 create_new_skill —— 写盘 + importlib.exec_module 等同 RCE）
    # 必须显式确认才执行（审计 S30）。
    confirm_destructive: bool = False


class PlanConfirmRequest(BaseModel):
    """POST /chat/sessions/{session_id}/plans/{plan_id}/confirm 请求体。

    SEC-03：批准计划里 Tier 3 破坏性步骤的服务端挑战（challenge id 由
    execute_plan 的 CONFIRMATION_REQUIRED 响应发放）。
    """

    challenge_id: str = Field(min_length=1, max_length=128)


class ClarificationAnswerItem(BaseModel):
    """一条澄清应答：绑定 context_key（envelope 问题锚）。"""

    context_key: str = Field(min_length=1, max_length=64)
    value: str = Field(min_length=1, max_length=128)


class ClarificationAnswerRequest(BaseModel):
    """POST /chat/sessions/{session_id}/clarifications/answer 请求体（方向 3）。

    ``request_id`` + ``expected_revision`` 是 CAS 锚（ClarificationEnvelope
    的 requirement_revision）；answers 与 waive 二选一或并存（≤2）。
    actor 恒为 user（会话所有者）——agent 不得经此端点代答。
    """

    request_id: str = Field(min_length=1, max_length=64)
    expected_revision: Optional[int] = Field(None, ge=1)
    answers: List[ClarificationAnswerItem] = Field(default_factory=list, max_length=2)
    waive: List[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=2)

    @model_validator(mode="after")
    def _require_answers_or_waive(self) -> "ClarificationAnswerRequest":
        # #1648：answers 与 waive 至少其一非空 —— 双空提交在 schema 层拒绝
        # （422），不再穿透到服务层 clarification_answer_invalid 的 400
        # 兜底（契约形状与同文件其余请求体一致：先拒后过）。
        if not self.answers and not self.waive:
            raise ValueError("answers or waive required (at least one non-empty)")
        return self


# ── 响应模型（P2 新增）────────────────────────────────────────────────


class SessionSummary(BaseModel):
    """会话列表条目。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "sess-123",
                    "title": "缓冲区分析",
                    "createdAt": 1757548800000.0,
                    "updatedAt": 1757548900000.0,
                }
            ]
        }
    )

    id: str
    title: Optional[str] = None
    createdAt: Optional[float] = None
    updatedAt: Optional[float] = None


class SessionListResponse(BaseModel):
    """GET /chat/sessions 响应（审计 A5 分页；P4 补 has_more，additive）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"total": 1, "limit": 50, "offset": 0, "has_more": False, "sessions": []}
            ]
        }
    )

    total: int
    limit: int
    offset: int
    has_more: bool = False
    sessions: list[SessionSummary] = []


class SessionMessage(BaseModel):
    """会话消息条目。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "42",
                    "role": "user",
                    "content": "你好",
                    "timestamp": 1757548800000.0,
                }
            ]
        }
    )

    id: str
    role: str
    content: str
    timestamp: float
    # G36（ADR-0291）：用户消息的视觉附件元数据（恢复渲染缩略图/来源用；
    # 缺席 = 无附件 —— 旧消息零改动）。
    attachments: Optional[list[dict]] = None
    # G43（ADR-0295）：用户消息的本轮上下文回执摘要（缺席 = 无回执 ——
    # legacy/早于本功能的 turn，UI 显示 coverage limited）。
    context_receipt: Optional[dict] = None


class SessionDetailResponse(BaseModel):
    """GET /chat/sessions/{session_id} 响应（消息分页，最新端偏移）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "sess-123",
                    "title": "缓冲区分析",
                    "createdAt": 1757548800000.0,
                    "updatedAt": 1757548900000.0,
                    "limit": 200,
                    "offset": 0,
                    "total": 2,
                    "has_more": False,
                    "messages": [],
                }
            ]
        }
    )

    id: str
    title: Optional[str] = None
    createdAt: Optional[float] = None
    updatedAt: Optional[float] = None
    limit: int
    offset: int
    total: int
    has_more: bool
    messages: list[SessionMessage] = []


class SessionMapStateResponse(BaseModel):
    """GET /chat/sessions/{session_id}/map-state 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"session_id": "sess-123", "map_state": {"viewport": {}}}
            ]
        }
    )

    session_id: str
    map_state: Optional[dict[str, Any]] = None


class GeneratedFileItem(BaseModel):
    id: str
    name: str
    format: str
    # GOAL-20261201-04 additive：atlas/temporal/batch 为真实生产者投影
    # （图册 / 时序动画 / 参数化批量分析）。旧客户端按既有五值过滤不受
    # 影响（未知值自然不匹配）。
    source: Literal[
        "export", "report", "delivery", "georef", "brief",
        "atlas", "temporal", "batch",
    ]
    created_at: float | None
    download_url: str | None
    # GOAL-20261130-02 additive：生命周期/大小/媒体类型投影。旧客户端
    # 忽略未知键；None = 权威暂不可判别（诚实 unknown，不冒充 ready）。
    status: str | None = None
    size_bytes: int | None = None
    media_type: str | None = None
    progress: int | None = None


class SessionGeneratedFilesResponse(BaseModel):
    items: list[GeneratedFileItem]


class ChartArtifactResponse(BaseModel):
    """GET /chat/sessions/{session_id}/chart-artifacts/{ref_id} 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"chart": {"type": "bar", "data": []}}]
        }
    )

    chart: dict[str, Any]


class TableArtifactResponse(BaseModel):
    """GET /chat/sessions/{session_id}/table-artifacts/{ref_id} 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"table": {"columns": [], "rows": []}}]
        }
    )

    table: Any


class SessionPlanProgressRow(BaseModel):
    """SessionPlan 进度行投影。

    与服务端 ``CapabilityProgress`` 三键一一对应（capability/status/
    bound_ref，字段拼写给死）。此前声明 extra="allow" + step/status 两个
    幽灵字段，序列化会给每行注入 ``step: null`` —— 与路由实返投影不符
    （以实测为准修正，同 MutationApplyResponse 先例）。
    """

    capability: str
    status: str = "pending"
    bound_ref: str = ""


class SessionPlanStepView(BaseModel):
    """ADR-0180：kernel PlanStep 的 GET 投影行（additive，可选字段）。

    与 ``harness_kernel.models.PlanStep`` 对齐的有界子集 —— evidence 明细
    不上投影（只给最新 ref），避免 GET 载荷随证据条目线性膨胀。
    """

    id: str
    goal: str = ""
    capability: str = ""
    tool: str = ""
    status: str = "pending"
    depends_on: list[str] = []
    attempts: int = 0
    ref: str = ""
    host: str = "unknown"
    turn_id: str = ""


class SessionPlanViewResponse(BaseModel):
    """GET /chat/sessions/{session_id}/plan 响应（无信封时 204）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "session_id": "sess-123",
                    "envelope_id": "env-1",
                    "user_goal": "缓冲区分析",
                    "query": "缓冲区分析",
                    "plan_id": "plan-1",
                    "recipe_id": None,
                    "progress": [],
                    "replaced": False,
                    "superseded": False,
                    "updated_at": 1789123456.0,
                }
            ]
        }
    )

    session_id: str
    envelope_id: str
    user_goal: Optional[str] = None
    query: Optional[str] = None
    plan_id: Optional[str] = None
    recipe_id: Optional[str] = None
    progress: list[SessionPlanProgressRow] = []
    replaced: bool = False
    superseded: bool = False
    # 与 SessionPlan.updated_at 同源：time.time() 秒级浮点（信封落盘即刷新）。
    # 旧声明 Optional[str] 与路由实返 float 不符，每次 200 都触发
    # ResponseValidationError（以实测为准修正，同 MutationApplyResponse 先例）。
    updated_at: Optional[float] = None
    # ADR-0180 additive：kernel 步骤行（None = 旧信封/无步骤，前端零漂移）。
    steps: Optional[list[SessionPlanStepView]] = None


class CartographicObservationResponse(BaseModel):
    """POST /chat/sessions/{session_id}/cartographic-observation 响应。

    review 裁决键由服务端评审器派生（findings 等），extra="allow" 透传。
    """

    model_config = ConfigDict(extra="allow")

    observation_sequence: int = 0
    observation_accepted: bool = True
    observation_rejection_reason: Optional[str] = None
    overall_passed: Optional[bool] = None


class MapActionAckResponse(BaseModel):
    """POST /chat/sessions/{session_id}/map-action-ack 响应（V3 闭环回执）。

    字段全部 Optional + 路由侧 exclude_none：内部 result dict 只在
    非零/评审触发时携带对应键，wire 形态保持与历史一致（缺键 = 无）。
    """

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "examples": [
                {"accepted": 2, "duplicates": 0}
            ]
        },
    )

    accepted: Optional[int] = None
    duplicates: Optional[int] = None
    dropped: Optional[int] = None
    repair_action: Optional[dict[str, Any]] = None


class SkillsListResponse(BaseModel):
    """GET /chat/skills 响应（MD 技能目录，可选鉴权）。"""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"skills": []}]}
    )

    skills: list[Any] = []


class ClearSessionResponse(BaseModel):
    """DELETE /chat/sessions/{session_id} 响应。"""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"status": "ok"}]}
    )

    status: str


class RotateOwnerTokenResponse(BaseModel):
    """POST /chat/sessions/{session_id}/rotate-owner-token 响应（#1346）。

    owner_token 轮换结果：新 token 立即生效，旧 token 立即失效。
    """

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"owner_token": "new-owner-token"}]}
    )

    owner_token: str


class ToolsListResponse(BaseModel):
    """GET /chat/tools 响应（工具 schema 目录，含 tier-3）。"""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"tools": []}]}
    )

    tools: list[Any] = []


class ToolExecuteResponse(BaseModel):
    """POST /chat/tools/execute 响应（工具 dispatch 结果透传）。

    工具结果形态由具体工具决定（工具层契约自校验），本模型声明为
    任意键对象 —— 例外项记入 PR 附表与 ADR-0138。
    """

    model_config = ConfigDict(extra="allow")
