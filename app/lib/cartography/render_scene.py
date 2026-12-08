"""Canonical Render Scene — backend projection (V6, ADR-0120 W4).

前端 ``describeRenderScene``（frontend/lib/map-kit/render-scene.ts）与
``resolveMapComponents``（frontend/lib/map-components/resolve-components.ts）
的 Python 忠实镜像。五条渲染/导出链（live / PNG / 前端 SVG / 后端孪生 SVG /
publication PDF）共同消费同一 scene 语义 —— 跨语言 parity 由共享 golden
fixtures 锁定（tests/cartography/golden_corpus/render_scene/）。

契约：纯函数、确定性排序、无副作用。visibility 语义与孪生编译器同口径
（``layout.visibility != "none"`` 且顶层 ``visible is not False`` —— 脏值
``"false"`` 字符串照常渲染，R1-C2 一致性）。
"""
from __future__ import annotations

from dataclasses import dataclass, field as _dc_field
from typing import Any, Dict, List, Optional

# ── 组件解析（resolve-components.ts 镜像）─────────────────────────────────

CHROME_ANCHORS = (
    "top-left",
    "top-center",
    "top-right",
    "bottom-left",
    "bottom-center",
    "bottom-right",
    "none",
)

#: 类型默认槽位 —— 与前端 DEFAULT_COMPONENT_ANCHOR 同表（单一默认值源，
#: 双侧由 golden fixtures 锁定；改表必须双侧同步）。
DEFAULT_COMPONENT_ANCHOR: Dict[str, str] = {
    "title": "top-center",
    "subtitle": "top-center",
    "north_arrow": "top-right",
    "scale_bar": "bottom-right",
    "attribution": "bottom-left",
    "continuous_colorbar": "bottom-right",
    "legend": "bottom-left",
    "categorical_legend": "bottom-left",
    "annotation": "top-left",
    "statistics_panel": "top-left",
    "chart_panel": "top-left",
    "inset_map": "top-right",
    "methodology_note": "bottom-left",
    "uncertainty_panel": "bottom-right",
    "decision_panel": "top-left",
    "table_panel": "bottom-right",
    "map_border": "none",
    "graticule": "none",
}

_VALID_ANCHORS = set(CHROME_ANCHORS)


def _num(val: Any) -> Optional[float]:
    return val if isinstance(val, (int, float)) and not isinstance(val, bool) else None


@dataclass
class ResolvedComponent:
    """resolveMapComponent 的镜像产物。"""

    id: str
    type: str
    enabled: bool
    anchor: str
    floating: bool
    text: str
    variant: str
    layer_id: str
    collapsed: bool
    options: Dict[str, object]
    floating_rect: Optional[Dict[str, object]] = None
    #: 原始组件（style/options 原样携带，供 publication 消费）。
    raw: Dict[str, object] = _dc_field(default_factory=dict)

    def to_dict(self) -> Dict[str, object]:
        out: Dict[str, object] = {
            "id": self.id,
            "type": self.type,
            "enabled": self.enabled,
            "anchor": self.anchor,
            "floating": self.floating,
            "text": self.text,
            "variant": self.variant,
            "layerId": self.layer_id,
            "collapsed": self.collapsed,
            "options": self.options,
        }
        if self.floating_rect is not None:
            out["floatingRect"] = self.floating_rect
        return out


def resolve_component(component: Dict[str, object]) -> Optional[ResolvedComponent]:
    """单组件解析（placement > position > 类型默认）。"""
    if not isinstance(component, dict) or not isinstance(component.get("type"), str):
        return None
    placement = component.get("placement")
    if not isinstance(placement, dict):
        placement = {}
    floating = placement.get("mode") == "floating"
    floating_rect: Optional[Dict[str, object]] = None
    if floating:
        floating_rect = {
            "x": _num(placement.get("x")) or 0.0,
            "y": _num(placement.get("y")) or 0.0,
            "width": _num(placement.get("width")),
            "height": _num(placement.get("height")),
            "zIndex": _num(placement.get("zIndex")) if _num(placement.get("zIndex")) is not None else 40.0,
            "collapsed": placement.get("collapsed") == True,  # noqa: E712
        }

    anchor_candidate = (
        placement.get("anchor")
        if placement.get("mode") == "anchor" and isinstance(placement.get("anchor"), str)
        else component.get("position")
    )
    anchor = (
        anchor_candidate
        if isinstance(anchor_candidate, str) and anchor_candidate in _VALID_ANCHORS
        else DEFAULT_COMPONENT_ANCHOR.get(component["type"], "none")
    )

    options = component.get("options") if isinstance(component.get("options"), dict) else {}
    text_opt = options.get("text")
    variant_opt = options.get("variant")
    layer_id_opt = options.get("layerId")
    variant_field = component.get("variant")

    return ResolvedComponent(
        id=component.get("id") if isinstance(component.get("id"), str) else "",
        type=component["type"],
        enabled=component.get("enabled") is not False,
        anchor=anchor,
        floating=floating,
        text=text_opt if isinstance(text_opt, str) else "",
        variant=(
            variant_opt
            if isinstance(variant_opt, str) and variant_opt
            else (variant_field if isinstance(variant_field, str) and variant_field else "")
        ),
        layer_id=layer_id_opt if isinstance(layer_id_opt, str) else "",
        collapsed=placement.get("collapsed") is True,
        options=options,
        floating_rect=floating_rect,
        raw=component,
    )


def resolve_components(spec: Optional[Dict[str, object]]) -> List[ResolvedComponent]:
    """解析整个 spec 的组件列表（enabled 过滤留给消费端）。"""
    if not isinstance(spec, dict):
        return []
    layout = spec.get("layout")
    raw = layout.get("components") if isinstance(layout, dict) else None
    if not isinstance(raw, list):
        return []
    resolved = [resolve_component(c) for c in raw]
    return [r for r in resolved if r is not None]


# ── 图例条目单源（frontend/lib/map-kit/legend-model.ts 的 Python 镜像）───
# W5 收敛：数量/标题/条目推导唯一权威；跨语言 parity 由共享 fixtures 锁定。


def _significant(n: float) -> str:
    """legend-card.ts significant() 同口径。"""
    abs_n = abs(n)
    decimals = 0 if abs_n >= 100 else 1 if abs_n >= 10 else 2 if abs_n >= 1 else 3
    out = float(f"{n:.{decimals}f}")
    if out == 0 and n != 0:
        exp_str = f"{n:.1e}"
        return exp_str.replace("e-0", "e-").replace("e+0", "e+")
    if out == int(out):
        return str(int(out))
    return str(out)


def format_legend_value(n: Any) -> str:
    """legend-card.ts formatLegendValue() 的 Python 镜像（zh-CN 分组）。

    数值字符串按 TS ``Number()`` 口径 coerce（"5" → 5）；不可 coerce → "—"
    （TS NaN → '—' 同语义，R1-Min6 脏输入对齐）。指数格式去前导零
    （4.0e-04 → 4.0e-4，与 JS toExponential 同形）。
    """
    import math

    try:
        n_val = float(n)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(n_val):
        return "—"
    n = n_val
    abs_n = abs(n)
    if abs_n >= 1_000_000:
        return f"{_significant(n / 1_000_000)}M"
    if abs_n >= 10_000:
        return f"{_significant(n / 1_000)}k"
    if float(n).is_integer():
        return f"{int(n):,}"
    return _significant(n)


def _pick_continuous_color(colors: List[Any], t: float) -> str:
    if not colors:
        return "#888"
    # 半进位取整对齐前端镜像 Math.round（legend-model.ts:54）：Python
    # round 是银行家舍入，t*(n-1) 恰为 .5 时与前端取色分歧
    idx = min(len(colors) - 1, int(t * (len(colors) - 1) + 0.5))
    val = colors[idx]
    return val if isinstance(val, str) and val else "#888"


def derive_legend_items(legend_spec: Any) -> Optional[Dict[str, object]]:
    """legend_spec → 图例条目模型（前端 deriveLegendModel 同语义）。

    返回 None = 无可呈现条目（消费端不画空卡）；bivariate kind 只承载
    nodata 语义（专用色阵渲染器消费）。
    """
    if not isinstance(legend_spec, dict):
        return None
    spec = legend_spec
    entries: List[Dict[str, str]] = []
    nodata = spec.get("nodata")
    nodata_entry: Optional[Dict[str, str]] = None
    if isinstance(nodata, dict) and nodata.get("color"):
        label = nodata.get("label")
        nodata_entry = {
            "label": label if isinstance(label, str) and label else "无数据",
            "color": nodata["color"],
            "kind": "nodata",
        }

    def _title() -> str:
        title = spec.get("title")
        if isinstance(title, str) and title:
            return title
        fld = spec.get("field")
        return f"字段: {fld}" if isinstance(fld, str) and fld else "图例"

    def _finish(kind: str, allow_empty: bool = False) -> Optional[Dict[str, object]]:
        if nodata_entry:
            entries.append(nodata_entry)
        if not entries and not allow_empty:
            return None  # 无可呈现条目（前端同规则：不画空卡）
        model = {
            "kind": kind,
            "title": _title(),
            "entries": entries,
            "hasNodata": nodata_entry is not None,
        }
        # G04（CM-04 单位贯通）：legend_spec.unit 透传到模型（前端
        # legendUnitSuffix 同语义 —— 单位行文案由渲染端统一为「单位：…」）。
        unit = spec.get("unit")
        if isinstance(unit, str) and unit.strip():
            model["unit"] = unit.strip()
        # G26（P4）：G20 legend 的 notes（constant/all-nodata/approximate/
        # unit_unknown）透传到模型 —— 图例卡脚注行消费；缺席不添加键。
        notes = spec.get("notes")
        if isinstance(notes, list) and notes:
            kept = [str(n) for n in notes if str(n).strip()][:3]
            if kept:
                model["notes"] = kept
        return model

    legacy = spec.get("entries")
    if isinstance(legacy, list):
        for e in legacy:
            if isinstance(e, dict) and isinstance(e.get("color"), str) and e.get("color"):
                label = e.get("label")
                entries.append({
                    "color": e["color"],
                    "label": str(label) if label is not None and str(label).strip() != "" else "",
                    "kind": "class",
                })
        return _finish(str(spec.get("type", "categorical")))

    spec_type = spec.get("type")
    if spec_type == "bivariate":
        return _finish("bivariate", allow_empty=True)

    # G26（P4）：G20 RGB 复合图例（raster_expression.v1）—— 通道条目（band
    # 标签 + 冻结 stretch + unit 状态）；**不造连续物理量色标**（通道组合
    # 不是单一物理量）。此前该类型落空 → RGB 层无图例卡。
    if spec_type == "raster_rgb":
        channel_colors = {"R": "#dc2626", "G": "#16a34a", "B": "#2563eb"}
        for ch in spec.get("channels") or []:
            if not isinstance(ch, dict):
                continue
            channel = str(ch.get("channel") or "?")
            band_label = str(ch.get("band_label") or f"band {ch.get('band', '?')}")
            lo, hi = ch.get("min"), ch.get("max")
            span = ""
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) \
                    and not isinstance(lo, bool) and not isinstance(hi, bool):
                span = f" [{format_legend_value(lo)} – {format_legend_value(hi)}]"
            unit_status = str(ch.get("unit_status") or "unknown")
            unit_note = f"单位：{ch['unit']}" if ch.get("unit") else "单位未声明"
            entries.append({
                "label": f"{channel} ← {band_label}{span}（{unit_note}）"
                         if unit_status == "declared" else
                         f"{channel} ← {band_label}{span}（单位未知）",
                "color": channel_colors.get(channel, "#64748b"),
                "kind": "class",
            })
        model = _finish("categorical")
        if model is not None and not (isinstance(spec.get("title"), str)
                                      and spec.get("title")) \
                and not (isinstance(spec.get("field"), str) and spec.get("field")):
            model["title"] = "RGB 波段复合"
        return model

    if spec_type == "categorical":
        for c in spec.get("categories") or []:
            # 非 dict 条目不跳过（R1-Min6：与 TS 同口径 —— #888 + 空标签）
            c = c if isinstance(c, dict) else {}
            label = c.get("label")
            color = c.get("color")
            key = c.get("key", "")
            if key is None:
                key_str = ""
            elif key is True:
                key_str = "true"
            elif key is False:
                key_str = "false"
            else:
                key_str = str(key)
            entries.append({
                "label": str(label) if label is not None and str(label).strip() != "" else key_str,
                "color": color if isinstance(color, str) and color else "#888",
                "kind": "class",
            })
        return _finish("categorical")

    if spec_type == "graduated":
        breaks = spec.get("breaks")
        breaks = breaks if isinstance(breaks, list) else []
        colors = spec.get("palette_colors")
        colors = colors if isinstance(colors, list) else []
        # breaks 不预过滤（R1-Min6：与 TS 同口径 —— 非数值在标签层折为 "—"）
        n = min(max(len(breaks) - 1, 0), len(colors))
        labels = spec.get("labels")
        for i in range(n):
            override = labels[i] if isinstance(labels, list) and i < len(labels) else None
            entries.append({
                "label": str(override) if override is not None and str(override).strip() != ""
                else f"{format_legend_value(breaks[i])} – {format_legend_value(breaks[i + 1])}",
                "color": colors[i] if isinstance(colors[i], str) and colors[i] else "#888",
                "kind": "class",
            })
        return _finish("graduated")

    # continuous / divergent：min/mid/max 三读数（min/max 缺失 → 仅 nodata）
    mn, mx = spec.get("min"), spec.get("max")
    mn_num = isinstance(mn, (int, float)) and not isinstance(mn, bool)
    mx_num = isinstance(mx, (int, float)) and not isinstance(mx, bool)
    if mn_num and mx_num:
        colors = spec.get("palette_colors") or []
        mid = (mn + mx) / 2
        entries.append({"label": format_legend_value(mn), "color": _pick_continuous_color(colors, 0), "kind": "class"})
        entries.append({"label": format_legend_value(mid), "color": _pick_continuous_color(colors, 0.5), "kind": "class"})
        entries.append({"label": format_legend_value(mx), "color": _pick_continuous_color(colors, 1), "kind": "class"})
    return _finish("continuous")


def derive_legend_title(legend_spec: Any) -> str:
    """标题兜底单源（模型 None 时 oracle/快照仍需标题语义）。"""
    if not isinstance(legend_spec, dict):
        return "图例"
    title = legend_spec.get("title")
    if isinstance(title, str) and title:
        return title
    fld = legend_spec.get("field")
    return f"字段: {fld}" if isinstance(fld, str) and fld else "图例"


def legend_oracle(legend_spec: Any) -> Dict[str, object]:
    """(entryCount, hasNodata, title) —— 前端 oracle 同口径（W5 起由
    derive_legend_items 单源派生）。"""
    model = derive_legend_items(legend_spec)
    if model is None:
        return {
            "entryCount": 0,
            "hasNodata": False,
            "title": derive_legend_title(legend_spec),
        }
    return {
        "entryCount": len(model["entries"]),
        "hasNodata": model["hasNodata"],
        "title": model["title"],
    }


# ── scene 快照（describeRenderScene 镜像）────────────────────────────────


@dataclass
class RenderSceneLayer:
    id: str
    visible: bool
    has_legend_spec: bool
    has_label: bool

    def to_dict(self) -> Dict[str, object]:
        return {
            "id": self.id,
            "visible": self.visible,
            "hasLegendSpec": self.has_legend_spec,
            "hasLabel": self.has_label,
        }


@dataclass
class RenderSceneLegend:
    layer_id: str
    title: str
    entry_count: int
    has_nodata: bool

    def to_dict(self) -> Dict[str, object]:
        return {
            "layerId": self.layer_id,
            "title": self.title,
            "entryCount": self.entry_count,
            "hasNodata": self.has_nodata,
        }


@dataclass
class RenderSceneSnapshot:
    layers: List[RenderSceneLayer]
    components: List[Dict[str, object]]
    legends: List[RenderSceneLegend]
    degradation_codes: List[str]

    def to_dict(self) -> Dict[str, object]:
        return {
            "layers": [x.to_dict() for x in self.layers],
            "components": self.components,
            "legends": [x.to_dict() for x in self.legends],
            "degradationCodes": self.degradation_codes,
        }

    def to_json(self, **kwargs: Any) -> str:
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False, **kwargs)


def _layer_visible(layer: Dict[str, object]) -> bool:
    layout = layer.get("layout")
    visibility = layout.get("visibility") if isinstance(layout, dict) else None
    return visibility != "none" and layer.get("visible") is not False


def describe_render_scene(
    spec: Optional[Dict[str, object]],
    degradations: Optional[List[Dict[str, object]]] = None,
) -> RenderSceneSnapshot:
    """MapSpec dict → 语义快照（与前端 describeRenderScene 同投影）。

    组件快照键序对齐前端（id/type/position/variant/enabled/collapsed），
    排序 id 字典序 → type 字典序（localeCompare 的确定性近似：字典序；
    fixture 语料使用 ASCII id 规避 locale 差异）。
    """
    spec_layers = (
        spec.get("layers") if isinstance(spec, dict) and isinstance(spec.get("layers"), list) else []
    )
    layers: List[RenderSceneLayer] = []
    for layer_raw in spec_layers:
        if not isinstance(layer_raw, dict) or not isinstance(layer_raw.get("id"), str):
            continue
        layout = layer_raw.get("layout") if isinstance(layer_raw.get("layout"), dict) else {}
        layers.append(
            RenderSceneLayer(
                id=layer_raw["id"],
                visible=_layer_visible(layer_raw),
                has_legend_spec=isinstance(layer_raw.get("legend_spec"), dict),
                has_label=bool(layer_raw.get("label")) or bool(layout.get("labelField")),
            )
        )
    layers.sort(key=lambda x: x.id)

    components = [
        {
            "id": c.id,
            "type": c.type,
            "position": c.anchor,
            "variant": c.variant,
            "enabled": c.enabled,
            "collapsed": c.collapsed,
        }
        for c in sorted(resolve_components(spec), key=lambda c: (c.id, c.type))
    ]

    legends: List[RenderSceneLegend] = []
    for layer_raw in spec_layers:
        if not isinstance(layer_raw, dict) or not isinstance(layer_raw.get("id"), str):
            continue
        if not isinstance(layer_raw.get("legend_spec"), dict):
            continue
        oracle = legend_oracle(layer_raw["legend_spec"])
        legends.append(
            RenderSceneLegend(
                layer_id=layer_raw["id"],
                title=oracle["title"],
                entry_count=oracle["entryCount"],
                has_nodata=oracle["hasNodata"],
            )
        )
    legends.sort(key=lambda x: x.layer_id)

    codes = sorted({d.get("code") for d in (degradations or []) if isinstance(d, dict) and isinstance(d.get("code"), str)})

    return RenderSceneSnapshot(
        layers=layers,
        components=components,
        legends=legends,
        degradation_codes=codes,
    )


# ── 图例绘制计划（C14：绑定裁决单一真相）──────────────────────────────────
#
# 编译器 chrome 渲染循环（services/mapspec_to_svg._render_chrome_groups）与
# 导出语义语料（export_semantic_corpus._legend_boxes）此前各自镜像同一套
# 「哪个组件绑定哪个 legend_spec、未绑定取首解（仅一次）、单源条目派生、
# 截断到盒容量」决策 —— 镜像漂移即 corpus 误报/漏报。现收敛为本计划函数：
# 两端消费同一份 plan；本函数只做「画什么」决策，不承载像素。

#: 图例组件种词汇（封闭；与编译器 chrome 循环同源）。
LEGEND_COMPONENT_TYPES = ("legend", "categorical_legend")

#: 单图例盒条目上限（渲染截断口径；export_semantic_corpus 以别名再导出）。
MAX_LEGEND_ITEMS_PER_BOX = 12


@dataclass(frozen=True)
class LegendDrawPlan:
    """单个图例组件的绘制计划（决策面；model 为 derive_legend_items 产物）。"""

    component_id: str
    component_type: str
    layer_id: str
    model: Dict[str, object]
    entries_total: int

    @property
    def entries_shown(self) -> int:
        return min(self.entries_total, MAX_LEGEND_ITEMS_PER_BOX)


def plan_legend_draws(enabled: List[Any], layers: Any) -> List[LegendDrawPlan]:
    """enabled 组件 × 图层 legend_spec → 图例绘制计划（确定性）。

    语义（与既有两处镜像逐条对齐）：绑定 ``layer_id`` 优先；未绑定取首个
    携带 ``legend_spec`` 的图层（只取一次）；``derive_legend_items`` 单源
    派生，``None``（无可呈现条目）不入计划。计划保序（enabled 序）。
    """
    legend_specs_by_layer: Dict[Any, Dict[str, object]] = {}
    if isinstance(layers, list):
        for layer in layers:
            if isinstance(layer, dict) and isinstance(layer.get("legend_spec"), dict):
                legend_specs_by_layer[layer.get("id")] = layer["legend_spec"]
    plans: List[LegendDrawPlan] = []
    drawn_unbound = False
    for comp in enabled:
        if getattr(comp, "type", "") not in LEGEND_COMPONENT_TYPES:
            continue
        cid = getattr(comp, "layer_id", "") or ""
        spec_d: Optional[Dict[str, object]] = None
        if cid and cid in legend_specs_by_layer:
            spec_d = legend_specs_by_layer[cid]
        elif not cid and not drawn_unbound and legend_specs_by_layer:
            spec_d = next(iter(legend_specs_by_layer.values()))
            drawn_unbound = True
        if not isinstance(spec_d, dict):
            continue
        model = derive_legend_items(spec_d)
        if model is None:
            continue
        plans.append(LegendDrawPlan(
            component_id=str(getattr(comp, "id", "") or ""),
            component_type=str(getattr(comp, "type", "")),
            layer_id=str(cid),
            model=model,
            entries_total=len(model.get("entries") or []),
        ))
    return plans
