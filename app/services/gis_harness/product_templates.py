"""MapProductTemplate —— 完整地图产品组合的描述层。

一个「地图产品」= recipe（制图方法）+ 图层角色 + 组件 + 输出物。模板
描述**期望的制图成果**，不硬编码工具调用序列（数据/分析能力由
Tool Resolver 在执行期解析）—— 工具替换时模板无需重写。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from typing import Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, model_validator


class LayerRoleSpec(BaseModel):
    """产品模板里的一个图层角色（§16：layer_type 由 MapModel 推导）。

    演进：`map_model` 是制图模型 id（缺省取 `cartography`）；`layer_type`
    变为可选——显式给出时必须与 MapModelRegistry 的
    ``maplibre_layer_type``（或几何多态映射）一致，validation suite 锁定，
    禁止以后手写漂移。`source_artifact` 声明该角色消费的 artifact 语义
    类型；`style_slot` 引用样式模板 id（TemplateCatalog 校验存在性）。
    """
    role: str                      # primary / secondary / reference
    cartography: str               # visual_heatmap / point_overlay / …（MapModel id/别名）
    layer_type: str = ""           # 可选；缺省由 MapModel 推导
    map_model: str = ""            # 缺省 = cartography
    source_capability: str = ""    # 数据来源能力 id
    source_artifact: str = ""      # 消费的 artifact 语义类型
    style_slot: str = ""           # 样式模板 id（可选）
    description: str = ""

    @property
    def resolved_map_model(self) -> str:
        return self.map_model or self.cartography


class MapProductTemplate(BaseModel):
    id: str
    name: str
    description: str = ""
    recipe_id: str
    layer_roles: List[LayerRoleSpec]
    subject_categories: List[str] = []
    task_affinity: List[str] = []
    default_components: List[str] = []
    outputs: List[str] = ["interactive_map"]
    exports: List[str] = ["png"]
    title_pattern: str = ""
    compatible_map_models: List[str] = []
    priority: int = 50
    template_version: str = "1.0"
    deprecated: bool = False
    composition_template_id: str = ""
    component_overrides: Dict[str, object] = {}
    component_requirements: Dict[str, str] = {}
    # v2（P7）：产品原型归属 —— 模板是「原型 + 组合 + 组件」的实例化，
    # 差异应来自 subject/参数/组件构成而非新模板。固定词表：
    #   distribution_overview   点/事件/POI 分布概览（热力+点+统计）
    #   regional_comparison     行政区对比（choropleth+排名图+统计）
    #   density_analysis        密度/格网分析（heatmap/grid+colorbar）
    #   remote_sensing          遥感栅格产品（raster+colorbar+图框）
    #   simple_view             轻量浏览（仅点图+导航件）
    #   proportional_symbol     比例符号权重点图
    archetype: str = ""

    @model_validator(mode="after")
    def _derive_compatible_map_models(self) -> "MapProductTemplate":
        if not self.compatible_map_models:
            models: List[str] = []
            for role in self.layer_roles:
                mm = role.resolved_map_model
                if mm not in models:
                    models.append(mm)
            self.compatible_map_models = models
        return self


# 原型词表（v2 §10）：新模板必须归属其一（regression guard 锁定 ——
# 防垂直模板重新膨胀：school/hospital/earthquake 级差异属于 subject
# 参数，不是新模板）。
PRODUCT_ARCHETYPES = (
    "distribution_overview",
    "regional_comparison",
    "density_analysis",
    "remote_sensing",
    "simple_view",
    "proportional_symbol",
)


SEED_PRODUCT_TEMPLATES: List[MapProductTemplate] = [
    MapProductTemplate(
        # #719: generic default for poi_distribution_overview — find_for_recipe
        # prefers the template whose id equals the recipe id, so the education
        # Golden-case product is only selected via explicit template_id.
        id="poi_distribution_overview",
        name="POI 分布概览产品",
        description="通用 POI 分布概览：热力 + 点叠加 + 色条（主体无关）。",
        recipe_id="poi_distribution_overview",
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="heatmap", cartography="visual_heatmap",
                          source_capability="poi_query", description="主体分布热力"),
            LayerRoleSpec(role="secondary", layer_type="circle", cartography="point_overlay",
                          source_capability="poi_query", description="主体点叠加"),
        ],
        default_components=["title", "continuous_colorbar", "north_arrow", "scale_bar",
                            "attribution", "statistics_panel"],
        outputs=["interactive_map", "statistics", "summary"],
        exports=["png", "pdf"],
        title_pattern="{scope}{subject}分布",
        composition_template_id="composition.density_map",
        archetype="distribution_overview",
    ),
    MapProductTemplate(
        id="education_facility_distribution",
        name="教育设施分布产品",
        description="Golden case：学校类 POI 的完整分布产品（热力+点+行政区+统计）。",
        recipe_id="poi_distribution_overview",
        subject_categories=["小学", "中学", "大学", "学校"],
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="heatmap", cartography="visual_heatmap",
                          source_capability="poi_query", description="学校分布热力"),
            LayerRoleSpec(role="secondary", layer_type="circle", cartography="point_overlay",
                          source_capability="poi_query", description="学校点叠加"),
            LayerRoleSpec(role="reference", layer_type="fill", cartography="administrative_choropleth",
                          source_capability="admin_aggregation", description="区县边界/分级统计"),
        ],
        default_components=["title", "continuous_colorbar", "legend", "north_arrow", "scale_bar",
                            "attribution", "statistics_panel"],
        outputs=["interactive_map", "statistics", "summary"],
        exports=["png", "pdf", "csv"],
        title_pattern="{scope}{subject}分布",
        composition_template_id="composition.density_map",
        archetype="distribution_overview",
    ),
    MapProductTemplate(
        # P7（模板/配方整合）：与 poi_distribution_overview 结构完全相同
        # （同 recipe、同 composition、同 layer_roles），仅组件集略少 ——
        # 组件差异属于 composition 模板的职责，不是另一个产品模板。
        # 零外部引用（仅显式 template_id 可达）；标记 deprecated 并保留
        # 注册：旧持久会话的 template_selection.composition_template_id
        # 引用仍可解析（迁移兼容），selector 不再把它选进新计划。
        id="poi_density_overview",
        name="POI 密度概览产品（已并入 poi_distribution_overview）",
        description="deprecated：组件差异走 composition 模板，不再单独成模板。",
        recipe_id="poi_distribution_overview",
        deprecated=True,
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="heatmap", cartography="visual_heatmap",
                          source_capability="poi_query"),
            LayerRoleSpec(role="secondary", layer_type="circle", cartography="point_overlay",
                          source_capability="poi_query"),
        ],
        default_components=["title", "continuous_colorbar", "north_arrow", "scale_bar", "attribution"],
        outputs=["interactive_map", "summary"],
        exports=["png"],
        title_pattern="{scope}{subject}分布",
        composition_template_id="composition.density_map",
    ),
    MapProductTemplate(
        id="administrative_statistics_map",
        name="行政统计地图产品",
        description="各区数量/密度统计：choropleth + 统计面板 + CSV。",
        recipe_id="administrative_choropleth",
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="fill", cartography="administrative_choropleth",
                          source_capability="admin_aggregation"),
            LayerRoleSpec(role="secondary", layer_type="circle", cartography="point_overlay",
                          source_capability="poi_query"),
        ],
        default_components=["title", "legend", "north_arrow", "scale_bar", "attribution", "statistics_panel"],
        outputs=["interactive_map", "statistics", "table", "summary"],
        exports=["png", "pdf", "csv"],
        title_pattern="{scope}{subject}统计",
        composition_template_id="composition.statistical_map",
        archetype="regional_comparison",
    ),
    MapProductTemplate(
        id="simple_poi_view",
        name="轻量 POI 点图",
        description="『给我看看』：不过度分析，一张点图。",
        recipe_id="poi_distribution_overview",
        task_affinity=["simple_view"],
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="circle", cartography="simple_point_map",
                          source_capability="poi_query"),
        ],
        default_components=["title", "north_arrow", "scale_bar", "attribution"],
        outputs=["interactive_map"],
        exports=[],
        title_pattern="{scope}{subject}",
        composition_template_id="composition.minimal_interactive",
        archetype="simple_view",
    ),
    MapProductTemplate(
        id="grid_density_product",
        name="格网聚合密度产品",
        description="H3/渔网格网分级填色 + 点叠加：比热力可量化的密度表达。",
        recipe_id="grid_density_aggregate",
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="fill", cartography="aggregate_grid",
                          source_capability="grid_binning"),
            LayerRoleSpec(role="secondary", layer_type="circle", cartography="point_overlay",
                          source_capability="poi_query"),
        ],
        default_components=["title", "legend", "north_arrow", "scale_bar", "attribution"],
        outputs=["interactive_map", "statistics", "summary"],
        exports=["png"],
        title_pattern="{scope}{subject}格网分布",
        composition_template_id="composition.statistical_map",
        archetype="density_analysis",
    ),
    MapProductTemplate(
        id="proportional_symbol_product",
        name="比例符号气泡产品",
        description="圆面积 ∝ sqrt(value) 的权重点图：少样本带权场景的热力替代。",
        recipe_id="proportional_symbol_map",
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="circle", cartography="proportional_symbol",
                          source_capability="poi_query"),
        ],
        default_components=["title", "legend", "north_arrow", "scale_bar", "attribution"],
        outputs=["interactive_map"],
        exports=["png"],
        title_pattern="{scope}{subject}规模分布",
        composition_template_id="composition.standard_analysis",
        archetype="proportional_symbol",
    ),
    MapProductTemplate(
        # v2（P7 archetype）：遥感栅格产品 —— raster_distribution 配方的
        # 产品化接线（此前配方无产品模板，composition.remote_sensing_map
        # 不可达）。栅格 + 连续色条 + 图框 + 版式。
        id="remote_sensing_product",
        name="遥感栅格产品",
        description="栅格面/影像 + 连续色条 + 图框 + 导出版式（遥感原型）。",
        recipe_id="raster_distribution",
        archetype="remote_sensing",
        layer_roles=[
            LayerRoleSpec(role="primary", layer_type="raster", cartography="raster_surface",
                          source_capability="raster_source", description="栅格面/影像"),
        ],
        default_components=["title", "continuous_colorbar", "legend", "north_arrow", "scale_bar",
                            "attribution", "map_border", "export_layout"],
        outputs=["interactive_map", "summary"],
        exports=["png", "pdf"],
        title_pattern="{scope}{subject}栅格产品",
        composition_template_id="composition.remote_sensing_map",
    ),
]


# ── #2570 产品决策 1：数据语义 × 主表达兼容矩阵 ─────────────────────
# categorical（簇 id / 分类属性）与 density（热力/密度面）语义互斥：
# 密度面把离散身份搅拌成连续强度，簇分色专题被热斑淹没（QA-25 case12
# 五轮实证——用户聚类专题 100% 被平台自主 heatmap 主表达覆盖）。矩阵
# 裁决点：模板选择（TemplateSelector）与模板→图层授权（tool_map_product
# need_heatmap）。未知语义不裁决（保守：既有行为零变化）。
DATA_SEMANTIC_CATEGORICAL = "categorical"
DATA_SEMANTIC_CONTINUOUS_DENSITY = "continuous_density"

# 密度族表达模型（主表达=这些模型 ⇒ 消费连续强度语义）
_DENSITY_EXPRESSION_MODELS = frozenset({
    "visual_heatmap", "heatmap", "hotspot_overlay", "kde_contours",
})
# 离散身份族表达模型（categorical 语义的正例表达）
_CLUSTER_EXPRESSION_MODELS = frozenset({
    "point_cluster", "categorical_thematic", "simple_point_map",
    "proportional_symbol", "point_overlay",
})


def data_semantics_conflict(
    cartography: str, data_semantics: str,
) -> Optional[str]:
    """主表达模型 × 数据语义兼容裁决（纯函数）。

    返回冲突原因（不兼容）或 None（兼容 / 语义未知不裁决）。
    正例锚点：categorical × 密度 → 冲突；categorical × 簇/点族 → 兼容；
    continuous_density × 密度 → 兼容（确需密度时 density 主表达合法）。
    """
    sem = str(data_semantics or "").strip().lower()
    cart = str(cartography or "").strip().lower()
    if not sem or not cart:
        return None
    if sem == DATA_SEMANTIC_CATEGORICAL and cart in _DENSITY_EXPRESSION_MODELS:
        return f"categorical_data_with_density_expression:{cart}"
    return None


def template_primary_conflict(
    template: "MapProductTemplate", data_semantics: str,
) -> Optional[str]:
    """模板 primary 角色与数据语义的冲突原因（无 primary / 兼容 → None）。"""
    primary = next(
        (r for r in template.layer_roles if r.role == "primary"), None)
    if primary is None:
        return None
    return data_semantics_conflict(primary.resolved_map_model, data_semantics)


def data_semantics_from_query(query: str) -> str:
    """确定性语义信号：query 显式点名聚类/分类 → categorical；显式点名
    密度/热力 → continuous_density；都没有 → ""（不裁决）。

    只认用户显式措辞（user-wins by construction），不做隐式推断。
    """
    text = str(query or "").lower()
    if not text:
        return ""
    categorical_markers = (
        "聚类", "簇", "分类", "cluster", "dbscan", "kmeans", "聚类专题",
    )
    density_markers = ("密度", "热力", "热点", "heatmap", "kde", "density")
    is_categorical = any(m in text for m in categorical_markers)
    is_density = any(m in text for m in density_markers)
    # 双信号（如「聚类密度对比」）→ categorical 优先：密度词此时描述的
    # 是分析视角，产品身份以离散/连续语义中更特异的 categorical 为准。
    if is_categorical:
        return DATA_SEMANTIC_CATEGORICAL
    if is_density:
        return DATA_SEMANTIC_CONTINUOUS_DENSITY
    return ""


# #2570 产品决策 2：optional_analysis 中须显式 opt-in 的密度分析能力。
# preferred_analysis（密度身份配方 point_density）不受此门约束。
DENSITY_OPT_IN_CAPABILITIES = frozenset({"kde_density", "hotspot"})


def split_optional_analysis(
    optional: Sequence[str], query: str, *, present: Sequence[str] = (),
) -> Tuple[List[str], List[Dict[str, str]]]:
    """opt-in 门：optional_analysis 按 query 显式密度语义分流。

    返回 (admitted, skipped)：admitted 为可注入的能力；skipped 为被门拦下
    的 ``{"capability", "reason"}`` 审计行（不静默）。已在 ``present``
    （preferred_analysis 已含）的能力既不重复注入也不计跳过。preferred_
    analysis 不经此门。
    """
    opt_in = data_semantics_from_query(query) == DATA_SEMANTIC_CONTINUOUS_DENSITY
    already = set(present)
    admitted: List[str] = []
    skipped: List[Dict[str, str]] = []
    for extra in optional:
        if extra in already:
            continue
        if extra in DENSITY_OPT_IN_CAPABILITIES and not opt_in:
            skipped.append({
                "capability": str(extra),
                "reason": "density_analysis_opt_in_not_requested",
            })
            continue
        admitted.append(extra)
        # 与原 `if extra not in capabilities` 同义：optional 内重复项只注入一次。
        already.add(extra)
    return admitted, skipped


# legend_spec.type → chrome 组件。classified/graduated 必须挂离散 legend
# （colorbar 拒收 graduated → 空图例）；heatmap/continuous 只挂 colorbar，
# 除非绑定了分级层（#1389 C02/C06）。
_DISCRETE_LEGEND_TYPES = frozenset({"graduated", "classified", "categorical"})
_CONTINUOUS_LEGEND_TYPES = frozenset({"continuous", "heatmap", "bivariate"})
_GRADUATED_MODELS = frozenset({
    "administrative_choropleth", "aggregate_grid", "graduated",
    "classified_raster", "categorical_thematic", "hotspot_overlay",
})


def chrome_for_legend_type(
    legend_type: Optional[str] = None,
    *,
    bound_cartography: Optional[Sequence[str]] = None,
) -> List[str]:
    """Bind legend chrome to the actual legend_spec type.

    classified/graduated → discrete ``legend`` (not colorbar-only).
    categorical → ``categorical_legend``.
    continuous/heatmap → ``continuous_colorbar`` only, unless a graduated
    layer is bound (then colorbar + discrete legend).
    """
    lt = str(legend_type or "").strip().lower()
    bound = {str(x) for x in (bound_cartography or ()) if x}
    has_graduated_layer = bool(bound & _GRADUATED_MODELS)
    if lt == "categorical" or "categorical_thematic" in bound:
        return ["categorical_legend"]
    if lt in _DISCRETE_LEGEND_TYPES:
        return ["legend"]
    if lt in _CONTINUOUS_LEGEND_TYPES:
        if has_graduated_layer:
            return ["continuous_colorbar", "legend"]
        return ["continuous_colorbar"]
    if has_graduated_layer:
        return ["legend"]
    return ["continuous_colorbar"]


class ProductTemplateRegistry:
    def __init__(self) -> None:
        self._by_id: Dict[str, MapProductTemplate] = {}

    def load_builtins(self) -> None:
        self._by_id.clear()
        for tpl in SEED_PRODUCT_TEMPLATES:
            self.register(tpl)

    def register(self, tpl: MapProductTemplate) -> None:
        if tpl.id in self._by_id:
            # #1075(D-2): 静默跳过 → 显式告警。
            logger.warning("product template %r 重复注册：保留既有条目", tpl.id)
            return
        self._by_id[tpl.id] = tpl

    def get(self, template_id: str) -> Optional[MapProductTemplate]:
        return self._by_id.get(template_id)

    def values(self) -> List[MapProductTemplate]:
        """注册序全量视图（TemplateCatalog 等门面消费）。"""
        return list(self._by_id.values())

    def find_for_recipe(
        self, recipe_id: str, subject_category: str = "",
    ) -> Optional[MapProductTemplate]:
        """Deterministic selection: (1) a subject-specialized template
        matching the intent's subject token, (2) the generic template whose
        id equals the recipe id, (3) first registrant.
        #719: the old first-match returned the education Golden-case template
        for EVERY poi_distribution_overview request, mislabeling plan
        evidence (『成都餐厅分布』 claimed an 教育设施分布产品)."""
        matches = [t for t in self._by_id.values() if t.recipe_id == recipe_id]
        if not matches:
            return None
        if subject_category:
            for tpl in matches:
                if subject_category in tpl.subject_categories:
                    return tpl
        for tpl in matches:
            if tpl.id == recipe_id:
                return tpl
        # P7：兜底序优先非 deprecated（deprecated 仅作旧会话兼容解析，
        # 不进新计划）。
        live = [t for t in matches if not t.deprecated]
        return (live or matches)[0]

    @property
    def all_ids(self) -> List[str]:
        return sorted(self._by_id.keys())


_registry: Optional[ProductTemplateRegistry] = None


def get_product_template_registry() -> ProductTemplateRegistry:
    global _registry
    if _registry is None:
        _registry = ProductTemplateRegistry()
        _registry.load_builtins()
    return _registry


__all__ = [
    "MapProductTemplate",
    "LayerRoleSpec",
    "SEED_PRODUCT_TEMPLATES",
    "ProductTemplateRegistry",
    "get_product_template_registry",
    "chrome_for_legend_type",
    "DATA_SEMANTIC_CATEGORICAL",
    "DATA_SEMANTIC_CONTINUOUS_DENSITY",
    "data_semantics_conflict",
    "template_primary_conflict",
    "data_semantics_from_query",
    "DENSITY_OPT_IN_CAPABILITIES",
    "split_optional_analysis",
]
