"""User-origin MapSpec mutation 契约模型（V9 契约基石，ADR-0138）。

从 `app/api/routes/mapspec_mutations.py` 内联迁出（verbatim，行为不变）。
14 个 intent 模型组成 discriminated union，路由作为请求体。
"""
from __future__ import annotations

import math
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.contracts.cartography_components import ComponentPlacement


class ClientMutationIdMixin(BaseModel):
    """方向 8（ADR-0257）：客户端幂等键（可选，向后兼容）。

    前端乐观队列为每笔用户 mutation 生成（uuid v4）；服务端以
    ``c:<client_mutation_id>`` 为 mutation_id 做锁内幂等去重 —— 同 id 重放
    （网络超时后的重试）返回已提交世代而非二次执行。缺席 = 服务端铸造，
    行为与 master 一致。
    """

    client_mutation_id: Optional[str] = Field(
        default=None, min_length=8, max_length=128,
        pattern=r'^[A-Za-z0-9._:-]+$',
    )


class PatchLayerPresentationBody(ClientMutationIdMixin):
    intent: Literal["patch_layer_presentation"]
    expected_revision: int = Field(ge=0)
    layer_id: str = Field(min_length=1, max_length=200)
    visible: Optional[bool] = None
    opacity: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class PatchLayerStyleBody(ClientMutationIdMixin):
    """#1077：spec 承载层的持久样式突变（用户样式面板 durable 通道）。

    paint 顶层键合并（部分更新）；族谓词与 presentation patch 一致。
    """

    intent: Literal["patch_layer_style"]
    expected_revision: int = Field(ge=0)
    layer_id: str = Field(min_length=1, max_length=200)
    paint: dict[str, Any] = Field(min_length=1)


class PatchLayerLabelAuthoringBody(ClientMutationIdMixin):
    """G16 要素级标注 authoring（UI 标签编辑手势与 Pi 工具共用）。

    ops 原子（任一拒绝 → 整笔 400 + per-op findings）；labels_config
    只收 obstaclePolicy/forbiddenZones（其余键 422）。
    """

    intent: Literal["patch_layer_label_authoring"]
    expected_revision: int = Field(ge=0)
    layer_id: str = Field(min_length=1, max_length=200)
    ops: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)
    labels_config: Optional[Dict[str, Any]] = None


class PatchComponentBody(ClientMutationIdMixin):
    """组件局部突变（UI 拖拽/缩放/折叠收尾提交）。

    placement 结构在边界即校验（非法布局 422 而非事务回滚）；
    enabled 支持『隐藏组件』；collapse 走 placement.collapsed。
    """

    intent: Literal["patch_component"]
    expected_revision: int = Field(ge=0)
    component_id: str = Field(min_length=1, max_length=128)
    # PR-C：upsert 新建组件（Map Studio 首次开启指北针/比例尺/标题…）必须
    # 声明类型；仅 patch 已有组件时可省略。合法性由 mutate_component 校验。
    component_type: Optional[str] = Field(None, min_length=1, max_length=64)
    enabled: Optional[bool] = None
    position: Optional[str] = None
    placement: Optional[ComponentPlacement] = None
    variant: Optional[str] = Field(None, max_length=64)
    style: Optional[dict[str, Any]] = None
    options: Optional[dict[str, Any]] = None
    upsert: bool = False


class SetViewBody(ClientMutationIdMixin):
    intent: Literal["set_view"]
    expected_revision: int = Field(ge=0)
    center: Optional[list[float]] = None
    zoom: Optional[float] = None
    pitch: Optional[float] = None
    bearing: Optional[float] = None

    @field_validator("center", "zoom", "pitch", "bearing")
    @classmethod
    def _finite_view_values(cls, v: Any) -> Any:
        """NaN/Inf 视图值在边界拒绝（JSON 解析默认放行 NaN，不可写入 MapSpec）。"""
        if v is None:
            return v
        values = v if isinstance(v, list) else [v]
        if any(not math.isfinite(float(x)) for x in values):
            raise ValueError("view values must be finite")
        return v


class SetSceneBody(ClientMutationIdMixin):
    """G3D05（ADR-0275）：用户场景控制器写通道。

    与 Agent 的 set_map_scene 工具汇入同一 SetSceneIntent 事务管线
    （幂等/409/503 语义一致）；scene=None = 清除场景回平面。shape 由
    引擎内 MapSceneConfig 严格校验，非法值整笔拒绝。
    """

    intent: Literal["set_scene"]
    expected_revision: int = Field(ge=0)
    scene: Optional[dict[str, Any]] = None


class RemoveLayerBody(ClientMutationIdMixin):
    intent: Literal["remove_layer"]
    expected_revision: int = Field(ge=0)
    layer_id: str = Field(min_length=1, max_length=200)


class RemoveComponentBody(ClientMutationIdMixin):
    """Component Lifecycle V3（Runtime V4 §18）：组件真删除（用户侧入口）。"""

    intent: Literal["remove_component"]
    expected_revision: int = Field(ge=0)
    component_id: str = Field(min_length=1, max_length=128)


class DuplicateComponentBody(ClientMutationIdMixin):
    """Component Lifecycle V3（§19）：复制多实例组件。"""

    intent: Literal["duplicate_component"]
    expected_revision: int = Field(ge=0)
    component_id: str = Field(min_length=1, max_length=128)
    new_id: Optional[str] = Field(None, min_length=1, max_length=128)


class RebindComponentBody(ClientMutationIdMixin):
    """Component Lifecycle V3（§19）：重绑定（chartRef/tableRef/layerId）。

    绑定字段在纯函数层按类型白名单校验；目标存在性由引擎事务内的
    pre-commit 守卫复核（layer 在场 / artifact ref 活性）。
    """

    intent: Literal["rebind_component"]
    expected_revision: int = Field(ge=0)
    component_id: str = Field(min_length=1, max_length=128)
    chart_ref: Optional[str] = Field(None, min_length=1, max_length=200)
    table_ref: Optional[str] = Field(None, min_length=1, max_length=200)
    layer_id: Optional[str] = Field(None, min_length=1, max_length=200)


class ReorderLayersBody(ClientMutationIdMixin):
    intent: Literal["reorder_layers"]
    expected_revision: int = Field(ge=0)
    layer_ids: list[str] = Field(min_length=1, max_length=128)


class SetLayoutBody(ClientMutationIdMixin):
    intent: Literal["set_layout"]
    expected_revision: int = Field(ge=0)
    legend: Optional[dict[str, Any]] = None
    controls: Optional[list[dict[str, Any]]] = Field(default=None, max_length=64)
    margins: Optional[dict[str, Any]] = None
    # 导出标签通道；None = 不触碰，局部 merge。
    labels: Optional[dict[str, Any]] = Field(default=None, max_length=16)
    # CartographyComponent 列表（id/type/enabled/position/priority/style/options）
    components: Optional[list[dict[str, Any]]] = Field(default=None, max_length=128)
    # G15：spec 级 atlas 帧整表写入（MapSpecFrame 列表；None = 不触碰）
    frames: Optional[list[dict[str, Any]]] = Field(default=None, max_length=200)
    # G34：纸面作者计划整笔写入（print_layout.v1；None = 不触碰）。
    # 关闭词表/未知版本/越界由 print_layout_schema 在 handler 严格复验。
    print_layout: Optional[dict[str, Any]] = None


class SetTimeBody(ClientMutationIdMixin):
    intent: Literal["set_time"]
    expected_revision: int = Field(ge=0)
    enabled: Optional[bool] = None
    field: Optional[str] = None
    type: Optional[str] = None
    extent: Optional[list[Any]] = None
    current: Optional[Any] = None
    window: Optional[Any] = None
    playback: Optional[dict[str, Any]] = None
    step: Optional[float] = None
    speed: Optional[float] = None


class SetTemporalViewBody(ClientMutationIdMixin):
    """时态控制层用户面写入（GOAL 03；temporal_view.v1 契约体）。

    config/patch/remove 语义与 SetTemporalViewIntent 一一对应；用户
    时间轴交互（seek/pause/速度）走 patch + expected_revision CAS。
    """

    intent: Literal["set_temporal_view"]
    expected_revision: int = Field(ge=0)
    config: Optional[dict[str, Any]] = None
    patch: Optional[dict[str, Any]] = None
    remove: bool = False


class SetFrameProductBody(ClientMutationIdMixin):
    """多画幅产品层用户面写入（G15；frame_product.v1 契约体）。

    config/patch/remove 语义与 SetFrameProductIntent 一一对应；用户工作台
    画幅编辑（激活画幅/排序/标题/同步组/图例策略）走 patch +
    expected_revision CAS。
    """

    intent: Literal["set_frame_product"]
    expected_revision: int = Field(ge=0)
    config: Optional[dict[str, Any]] = None
    patch: Optional[dict[str, Any]] = None
    remove: bool = False


class InitProjectBody(ClientMutationIdMixin):
    intent: Literal["init_project"]
    expected_revision: int = Field(ge=0)
    view: Optional[dict[str, Any]] = None


class SetWorkbenchStateBody(ClientMutationIdMixin):
    """Workbench V5 组织态持久化（分组树/成员/锁/模式；引擎内结构+256KB 校验）。

    V6：base_workbench_revision —— workbench 级 CAS（引擎比对存储 doc 的
    `_rev` 盖章）；提供且不一致 → 409 superseded（回灌当前 doc）。缺省 =
    V5 语义。
    """

    intent: Literal["patch_workbench_state"]
    expected_revision: int = Field(ge=0)
    doc: dict[str, Any]
    base_workbench_revision: Optional[int] = Field(default=None, ge=0)


class PatchWorkbenchDeltaBody(ClientMutationIdMixin):
    """Workbench V6 组织态**增量**补丁（绝对值语义；引擎内管线应用+全量校验）。

    见 app/services/collab/delta.py：setGroups（部分字段 create/patch）/
    removeGroupIds（级联）/ membershipSet / membershipClear / locksAdd /
    locksRemove。mode 不在 delta 域。patch ≤64KB、各列表 ≤2000。
    """

    intent: Literal["patch_workbench_delta"]
    expected_revision: int = Field(ge=0)
    delta: dict[str, Any]


class UndoAgentCommitBody(ClientMutationIdMixin):
    """PR-D：撤销/重做一段 Agent 地图提交（Ctrl+Z 撤销整笔 Agent 提交）。

    ``(base_revision, agent_revision]`` 必须是连续的 Agent 提交；服务端在锁内
    校验当前制图指纹（用户在其后有未撤销的改动 → 拒绝，不覆盖用户编辑）。
    """

    intent: Literal["undo_agent_commit"]
    expected_revision: int = Field(ge=0)
    base_revision: int = Field(ge=0)
    agent_revision: int = Field(ge=1)
    direction: Literal["undo", "redo"] = "undo"


class ApplyFlowProductBody(ClientMutationIdMixin):
    intent: Literal["apply_flow_product"]
    expected_revision: int = Field(ge=0)
    product_ref: str = Field(min_length=8, max_length=200, pattern=r"^ref:flow-product-[A-Za-z0-9-]+$")
    family_id: str = Field(min_length=1, max_length=96, pattern=r"^odf_[A-Za-z0-9_-]+$")


class ApplyTrajectoryProductBody(ClientMutationIdMixin):
    intent: Literal["apply_trajectory_product"]
    expected_revision: int = Field(ge=0)
    product_ref: str = Field(min_length=8, max_length=200, pattern=r"^ref:traj-product-[A-Za-z0-9-]+$")
    family_id: str = Field(min_length=1, max_length=96, pattern=r"^traj_[A-Za-z0-9_-]+$")


UserMapSpecMutationRequest = Annotated[
    Union[
        ApplyFlowProductBody,
        ApplyTrajectoryProductBody,
        PatchLayerPresentationBody,
        PatchLayerStyleBody,
        PatchLayerLabelAuthoringBody,
        PatchComponentBody,
        SetViewBody,
        SetSceneBody,
        RemoveLayerBody,
        RemoveComponentBody,
        DuplicateComponentBody,
        RebindComponentBody,
        ReorderLayersBody,
        SetLayoutBody,
        SetTimeBody,
        SetTemporalViewBody,
        SetFrameProductBody,
        InitProjectBody,
        SetWorkbenchStateBody,
        PatchWorkbenchDeltaBody,
        UndoAgentCommitBody,
    ],
    Field(discriminator="intent"),
]


#: 历史别名（V9 前路由内定义的名字保持不变）
MapSpecMutationUnion = UserMapSpecMutationRequest


# ── 响应模型（P2 新增）────────────────────────────────────────────────


class MutationApplyResponse(BaseModel):
    """POST /chat/sessions/{session_id}/mapspec/mutations 响应。

    字段按 handler 实际返回逐项镜像（前端游标推进消费 ``mapspec`` +
    ``mutation_revision``，见 frontend/lib/mapspec/user-mutation.ts）。
    #1239 初版模型 {session_id, revision} 与实测形状不符，以实测为准重写。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "success": True,
                    "mapspec": {"version": "1.0"},
                    "warnings": [],
                    "is_compiled": True,
                    "checkpoint_id": "ckpt_1",
                    "mapspec_fingerprint": "carto-sha256:...",
                    "runtime_observation_seq": 0,
                    "mutation_revision": 7,
                    "origin": "user",
                }
            ]
        }
    )

    success: bool
    mapspec: Dict[str, Any]
    warnings: List[str] = Field(default_factory=list)
    is_compiled: bool = False
    checkpoint_id: Optional[str] = None
    mapspec_fingerprint: Optional[str] = None
    runtime_observation_seq: int = 0
    mutation_revision: int
    origin: str = "user"
    # 方向 8（ADR-0257）：信封回声 + 幂等重放标记（缺省 = 旧行为）。
    duplicate: bool = False
    mutation_id: Optional[str] = None
    producer_class: Optional[str] = None
    client_mutation_id: Optional[str] = None


class WorkbenchStateResponse(BaseModel):
    """GET /chat/sessions/{session_id}/workbench/state 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"session_id": "sess-123", "revision": 7, "doc": {}}]
        },
        extra="allow",
    )

    session_id: str
    revision: int
    doc: Optional[dict[str, Any]] = None


class WorkbenchArtifactStatusResponse(BaseModel):
    """GET /chat/sessions/{session_id}/workbench/artifact-status 响应。

    派生投影（V6 Must-have H，零新真相），形状由
    app/services/collab/artifact_status.py 决定 —— 开放对象。
    """

    model_config = ConfigDict(extra="allow")
