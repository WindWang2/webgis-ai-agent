"""ComponentRendererRegistry —— 组件渲染/导出支持的机器真值.

组件 descriptor 的 ``renderer_support`` / ``exporter_support`` 声明的是
「机器上真实存在消费方」的程度。此前这两张表写在 descriptor 里且与
前端/导出器现实漂移（graticule/map_border 声称 live 可渲染、legend 族
声称导出器消费——均不属实，见 .scratch/component-library-audit.md §2）。

本模块是唯一权威（single source of truth）：

- ``_SUPPORT_MATRIX``：per-type 的 live renderer / exporter 支持清单，
  对齐前端 map-components/registry.ts（11 种 native）与
  frontend/lib/map-kit/exporter.ts（仅消费 title/north_arrow/scale_bar/
  export_layout 四类 spec 组件）；
- ``ComponentRegistry.validate()`` 交叉对账 descriptor 声明 ↔ 本矩阵，
  漂移即 issue（测试锁定，防止再次撒谎）；
- ``export_component_catalog`` 把矩阵随契约文件导出给前端。

支持矩阵只描述「已实现」，不描述「应该有」——planned 组件（inset_map）
必须留空并在 descriptor.runtime_status 上标记，不得伪装 native。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, Field

LIVE_TARGET = "interactive"
EXPORT_TARGETS = ("png", "pdf", "svg", "print")

#: 导出 parity 豁免单源（ADR-0211）：这些类型不由 chrome 绘制面承接，但
#: 也不是「导出会丢」—— basemap 由导出管线自身消费（高 DPI 重渲底图）。
#: assess_export_parity 据此豁免，不再自维护第二份豁免表。
EXPORT_PARITY_EXEMPT_TYPES = ("basemap",)


class ComponentRendererSupport(BaseModel):
    """一个组件类型在当前机器上的渲染/导出消费实况。"""

    component_type: str
    renderers: List[str] = Field(default_factory=list)   # live 渲染目标（"interactive"）
    exporters: List[str] = Field(default_factory=list)   # 导出器消费目标（png/pdf/svg/print）
    #: F14（ADR-0211 增补）：publication **后端矢量链**（mapspec_to_svg，
    #: 矢量 PDF/独立 SVG 成品）是否真渲染该族。与 exporters（canvas 导出链）
    #: 是两个通道 —— 矩阵此前只描述 canvas 链，publication 真值散落在
    #: mapspec_to_svg 手工 frozenset，两边声称脱节无门约束。
    publication: bool = False
    note: str = ""


_SUPPORT_MATRIX: Dict[str, ComponentRendererSupport] = {
    # ── live chrome 家族（前端 map-components/registry.ts 注册渲染器）──
    "title": ComponentRendererSupport(
        component_type="title", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="exporter runExport 读取 options.text 绘制画布标题",
    ),
    "subtitle": ComponentRendererSupport(
        component_type="subtitle", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="ADR-0081：exporter 经共享 resolveMapComponents 读 subtitle 组件（canvas 与 PDF 文本层同链）",
    ),
    "north_arrow": ComponentRendererSupport(
        component_type="north_arrow", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="exporter 读取 enabled 开关；缺省时 chrome 注入 fallback",
    ),
    "scale_bar": ComponentRendererSupport(
        component_type="scale_bar", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="同 north_arrow（enabled 开关）",
    ),
    "legend": ComponentRendererSupport(
        component_type="legend", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="ADR-0081：spec 组件在场时导出读组件（enabled/layerId/anchor），HUD 发现仅兜底",
    ),
    "categorical_legend": ComponentRendererSupport(
        component_type="categorical_legend", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="同 legend",
    ),
    "continuous_colorbar": ComponentRendererSupport(
        component_type="continuous_colorbar", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="ADR-0081：导出绘制渐变 ramp + min/max/unit（与 live colorbar 同形态）",
    ),
    "annotation": ComponentRendererSupport(
        component_type="annotation", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note=(
            "终审 F1：annotation 导出走 drawChromeAnnotation（文本注释卡）；"
            "v2 注记框架扩展 callout/group 同链导出。此前矩阵谎报 exporters=[]"
            "（exporter 实际消费）—— 真值修复"
        ),
    ),
    "attribution": ComponentRendererSupport(
        component_type="attribution", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="ADR-0081：导出读 spec attribution 组件（请求 author 仍在 metadata 行）",
    ),
    "statistics_panel": ComponentRendererSupport(
        component_type="statistics_panel", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="ADR-0081：canvas 导出绘制统计卡（placement 感知；collapsed 导出折叠条）",
    ),
    "chart_panel": ComponentRendererSupport(
        component_type="chart_panel", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note="ADR-0081：canvas 导出绘制静态图表（与 live 同一数据协议 chart/chartRef）",
    ),
    "table_panel": ComponentRendererSupport(
        component_type="table_panel", publication=True, renderers=[LIVE_TARGET],
        exporters=["png", "pdf", "svg"],
        note=(
            "Runtime V4：交互表格面板（虚拟化 + 跨视图 SelectionContext 联动）。"
            "V4 落地 canvas 表格导出（drawChromeTable）：双通道取数与 live 同源"
            "（tableRef artifact / layerId 图层属性），有界快照（8 行 + 行列"
            "截断尾注披露）—— 表格是工作区交互面，导出画的是有界快照而非"
            "交互面复刻"
        ),
    ),
    # ── 仅导出/非 chrome 家族 ──────────────────────────────────────────
    "export_layout": ComponentRendererSupport(
        component_type="export_layout", renderers=[],
        exporters=["png", "pdf"],
        note="exporter 读取 paperSize/orientation/dpi 版面参数",
    ),
    "basemap": ComponentRendererSupport(
        component_type="basemap", renderers=[], exporters=[],
        note="类型占位：底图由 map-panel 底图逻辑承接，非 chrome 渲染",
    ),
    "graticule": ComponentRendererSupport(
        component_type="graticule", publication=True,
        renderers=["interactive"],
        exporters=["png", "pdf", "svg"],
        note=(
            "P3：live 经纬网渲染器落地（#1089 deferred 补齐）—— 与导出侧 "
            "_drawGraticules 共享 graticule-math 间隔/吸附语义（live SVG "
            "overlay，真实 bounds 比例定位）"
        ),
    ),
    "map_border": ComponentRendererSupport(
        component_type="map_border", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note=(
            "P6：全链路落地 —— live CSS 图框渲染器（map-border.tsx）+ "
            "导出 strokeRect（drawChromeMapBorder），三变体两侧同语义"
        ),
    ),
    # ── planned 家族（schema/registry/composition 支持，renderer 未实现）──
    # v2：inset_map 渲染器落地（live inset-map.tsx 静态 SVG 投影 + 导出
    # drawChromeInset 同链）—— 从 planned 家族转入 native 真值。
    "inset_map": ComponentRendererSupport(
        component_type="inset_map", publication=True,
        renderers=["interactive"],
        exporters=["png", "pdf", "svg"],
        note=(
            "v2 P1 全链路：live 轻量静态 SVG 投影（不 mount 第二个 maplibre "
            "runtime）+ 导出 drawChromeInset 同链；bbox 未填充时两侧同弃"
            "（不虚构范围）"
        ),
    ),
    # ── V3（ADR-0238 D6）：披露族导出真值升级 ─────────────────────────
    # 此前 exporters=[]（披露是工作区语义）；V3 落地 canvas 导出绘制
    # （drawChromeDisclosurePanel：方法论/不确定性/决策三面板归一化
    # 「标题 + 文本行」卡片），exporter.ts 同链分发 —— 不再靠豁免掩盖。
    "methodology_note": ComponentRendererSupport(
        component_type="methodology_note", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note=(
            "V3：方法论披露随产品渲染（稳定警告码 + 文案）；canvas 导出"
            "绘制警示色披露卡（drawChromeDisclosurePanel，collapsed 折叠条）"
        ),
    ),
    "uncertainty_panel": ComponentRendererSupport(
        component_type="uncertainty_panel", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note="V3：不确定性披露（区间/置信度/样本限制）live + canvas 导出同链",
    ),
    "decision_panel": ComponentRendererSupport(
        component_type="decision_panel", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note=(
            "V3：决策面板（候选排名 + 权重来源 + 硬约束否决）；canvas 导出"
            "绘制排名卡，weightSource 显式入卡"
        ),
    ),
    "design_candidates": ComponentRendererSupport(
        component_type="design_candidates", publication=False,
        renderers=["interactive"],
        # 只读交互面板（/goal carto-design）：交互渲染器在前端
        # design-candidates.tsx；导出面不带（候选对比是会话期决策面，
        # 不是出版图面内容）。
    ),
    # ── qa-cases-v2：param_slider 交互重算控件（无静态出版孪生）────────
    "param_slider": ComponentRendererSupport(
        component_type="param_slider", publication=False,
        renderers=["interactive"],
        # compute 型参数滑块（DBSCAN eps/minPts、瞭望塔高）：拖动经
        # /api/v1/analysis/rerun 重算并 user-mutation 写回图层数据源。
        # 交互控件不属于出版图面内容，导出面如实不带。
    ),
    # ── ac-05（ADR-0154）：label_layer 的真值是「经地图层渲染」────────
    # 标注不进 map-components chrome 注册表、也不进 exporter chrome：
    # MapSpec layer.label 的 symbol 子层由 runtime label-layout.ts（live）、
    # headless 编译器（导出画布）与 mapspec_to_svg（矢量导出）三条路径
    # 消费。组件本体是绑定/决策面（label_plan 字段挑选 + 策略编排），
    # 故 renderers/exporters 如实留空。
    "label_layer": ComponentRendererSupport(
        component_type="label_layer", renderers=[], exporters=[],
        note="labels render via MapSpec layer.label sublayer (runtime/compiler/SVG); component is the binding+strategy surface",
    ),
    # ── G3D05（ADR-0275）：三维制图产品组件族 ─────────────────────────
    # 场景披露：内容从 spec.scene 单一真相派生（live 面板 / canvas
    # drawChromeDisclosurePanel / 矢量孪生 _parse_disclosure 三链同源）。
    "scene_disclosure": ComponentRendererSupport(
        component_type="scene_disclosure", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note=(
            "G3D05：三维场景诚实披露卡 —— mode/exaggeration/垂直基准/"
            "比例尺可信度随 pitch 派生；三链渲染均读 spec.scene，"
            "组件 options 不复制场景状态"
        ),
    ),
    "exploration_chart_panel": ComponentRendererSupport(
        component_type="exploration_chart_panel", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note=(
            "G46：联合探索条件图表控件 —— live 由前端渲染器消费（facet 口径"
            "+条件发布）；导出链经 G46 导出投影为 chart_panel inline 数据"
            "（同编译面），此处 publication=True 声明导出通道可用性"
        ),
    ),
    "elevation_profile": ComponentRendererSupport(
        component_type="elevation_profile", publication=True,
        renderers=["interactive"], exporters=["png", "pdf", "svg"],
        note=(
            "G3D05：线路高程剖面 —— live 折线面板；导出复用图表渲染链"
            "（canvas drawChromeChart / 矢量孪生 render_chart_panel），"
            "points/profileRef 与 chart 同协议"
        ),
    ),
}


#: F14（ADR-0211 增补）：publication 矢量链组件族的**派生**真值 —— 不再是
#: mapspec_to_svg 手工 frozenset（旧两处真相会漂移）。``publication=True``
#: 的类型必须有真实 SVG chrome 渲染分支（golden corpus 矩阵一致性用例锁定），
#: product_completeness 的 delivery 披露据此刻画导出覆盖。
PUBLICATION_COMPONENT_TYPES = frozenset(
    t for t, s in _SUPPORT_MATRIX.items() if s.publication
)


class ComponentRendererRegistry:
    """type → 渲染/导出支持的只读索引（确定性、无 I/O）。"""

    def __init__(self) -> None:
        self._by_type: Dict[str, ComponentRendererSupport] = dict(_SUPPORT_MATRIX)

    def support_for(self, component_type: str) -> Optional[ComponentRendererSupport]:
        return self._by_type.get(component_type)

    def has_renderer(self, component_type: str, target: str = LIVE_TARGET) -> bool:
        support = self._by_type.get(component_type)
        return bool(support and target in support.renderers)

    def has_exporter(self, component_type: str, target: str) -> bool:
        support = self._by_type.get(component_type)
        return bool(support and target in support.exporters)

    def types_with_renderer(self, target: str = LIVE_TARGET) -> List[str]:
        return sorted(t for t in self._by_type if self.has_renderer(t, target))

    def types_with_exporter(self, target: str) -> List[str]:
        return sorted(t for t in self._by_type if self.has_exporter(t, target))

    def validate_against_descriptors(self) -> List[str]:
        """descriptor.renderer_support / exporter_support 必须与本矩阵一致。

        空列表 = 通过。返回的 issue 由 ComponentRegistry.validate() 与
        registry 校验测试消费——descriptor 撒谎会在测试层直接爆出。
        planned descriptor（inset_map）同样对账：支持声明必须诚实，
        与 runtime_status 无关。
        """
        from app.lib.cartography.component_registry import get_component_registry

        issues: List[str] = []
        registry = get_component_registry()
        for desc_id in registry.all_ids:
            desc = registry.get(desc_id)
            assert desc is not None
            support = self._by_type.get(desc.type)
            if support is None:
                issues.append(
                    f"component {desc.id}: type {desc.type} missing from renderer support matrix")
                continue
            if sorted(desc.renderer_support) != sorted(support.renderers):
                issues.append(
                    f"component {desc.id}: renderer_support {desc.renderer_support} "
                    f"drifts from matrix {support.renderers}")
            if sorted(desc.exporter_support) != sorted(support.exporters):
                issues.append(
                    f"component {desc.id}: exporter_support {desc.exporter_support} "
                    f"drifts from matrix {support.exporters}")
        # 矩阵反向覆盖：union 里的类型（如 basemap 无 descriptor）也必须有矩阵条目，
        # 否则 catalog 导出的支持字段会静默为空。
        from app.contracts.cartography_components import ComponentType
        from typing import get_args
        for t in get_args(ComponentType):
            if t not in self._by_type:
                issues.append(f"component type {t}: missing from renderer support matrix")
        return issues

    @property
    def all_types(self) -> List[str]:
        return sorted(self._by_type.keys())

    @property
    def count(self) -> int:
        return len(self._by_type)


_registry: Optional[ComponentRendererRegistry] = None


def get_component_renderer_registry() -> ComponentRendererRegistry:
    global _registry
    if _registry is None:
        _registry = ComponentRendererRegistry()
    return _registry


def reset_component_renderer_registry() -> None:
    global _registry
    _registry = None


__all__ = [
    "ComponentRendererSupport",
    "ComponentRendererRegistry",
    "get_component_renderer_registry",
    "reset_component_renderer_registry",
    "LIVE_TARGET",
    "EXPORT_PARITY_EXEMPT_TYPES",
]
