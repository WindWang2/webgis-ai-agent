"""MapSpec-to-SVG Compiler Target (Python Backend).

Compiles a declarative MapSpec into resolution-independent SVG vector markup
with DPI resolution scaling for WeasyPrint PDF report generation.

W4 correctness contract (``compile_mapspec_to_svg_detailed``): visibility
semantics (``layout.visibility=="none"`` / top-level ``visible:False`` layers
are skipped, MapLibre-consistent), enforced thresholds
(``spec.thresholds.maxFeatures`` / ``timeoutMs`` — deterministic truncation
and cooperative timeout instead of decorative fields), label text fitting
(``fit_label_text`` + ``label_truncated`` diagnostics) and structured
diagnostics on the authoritative render-diagnostics vocabulary.
"""

from app.services.mapspec_svg_bounds import bounded_source_bounds
from app.services.mapspec_svg_labels import (
    _line_repeat_anchors, _svg_label_text, _svg_layers, valid_geographic_coordinates,
)
from app.services.mapspec_filter import evaluate_filter, supported_filter
from app.lib.cartography.render_scene import ResolvedComponent
import logging
import math as _math
import time as _time
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Dict, List, Optional, Set, Tuple

from app.lib.cartography.label_engine import (
    MAX_SVG_LABEL_CHARS as _MAX_SVG_LABEL_CHARS,
)
from app.lib.cartography.label_engine import (
    fit_label_text as _fit_label_text,
)
from app.lib.cartography.label_collision import (
    MAX_LABELS_PER_EXPORT as _MAX_LABELS_PER_EXPORT,
)
from app.lib.cartography.label_collision import (
    MAX_OBSTACLES_PER_SOLVE as _MAX_OBSTACLES_PER_LAYER,
)
from app.lib.cartography.label_collision import (
    CollisionLabel as _CollisionLabel,
)
from app.lib.cartography.label_collision import (
    estimate_label_box as _estimate_collision_box,
)
from app.lib.cartography.label_collision import (
    solve_export_labels as _solve_export_labels,
)
from app.lib.cartography.label_authoring import (
    resolve_feature_identity as _resolve_feature_identity,
)
from app.lib.cartography.label_collision import (
    ObstacleBox as _ObstacleBox,
)
from app.lib.cartography.label_obstacles import (
    extract_component_obstacles as _extract_component_obstacles,
)
from app.lib.cartography.label_obstacles import (
    extract_line_obstacles as _extract_line_obstacles,
)
from app.lib.cartography.label_obstacles import (
    extract_polygon_boundary_obstacles as _extract_polygon_boundary_obstacles,
)
from app.lib.cartography.label_obstacles import (
    extract_zone_obstacles as _extract_zone_obstacles,
)
from app.lib.cartography.label_obstacles import (
    interleave_budgeted as _interleave_budgeted,
)
from app.lib.cartography.label_field_guard import (
    check_label_fields as _check_label_fields,
)
from app.lib.cartography.label_field_guard import (
    inline_source_field_set as _inline_source_field_set,
)
from app.lib.cartography.font_metrics import get_bundled_font_profile
from app.lib.cartography.label_typography import (
    measure_label_layout,
    wrap_label_multilingual as _wrap_label_multilingual,
    wrap_label_text_layout,
)
from app.lib.cartography.render_scene import (
    MAX_LEGEND_ITEMS_PER_BOX as _MAX_LEGEND_ITEMS_PER_BOX,
)
from app.lib.cartography.render_scene import (
    plan_legend_draws as _plan_legend_draws,
)
from app.lib.cartography.render_scene import (
    resolve_components as _resolve_components,
)
from app.lib.cartography.svg_marginalia import (
    CHROME_MARGIN as _CHROME_MARGIN,
)
from app.lib.cartography.svg_marginalia import (
    render_attribution as _render_attribution,
)
from app.lib.cartography.svg_marginalia import (
    render_frame_border as _render_frame_border,
)
from app.lib.cartography.svg_marginalia import (
    render_graticule as _render_graticule,
)
from app.lib.cartography.svg_marginalia import (
    render_inset_locator as _render_inset_locator,
)
from app.lib.cartography.svg_marginalia import (
    render_legend_box as _render_legend_box,
)
from app.lib.cartography.svg_marginalia import (
    render_legend_box_authored as _render_legend_box_authored,
)
from app.lib.cartography.svg_marginalia import (
    render_north_arrow as _render_north_arrow,
)
from app.lib.cartography.svg_marginalia import (
    render_scale_bar as _render_scale_bar,
)
from app.lib.cartography.svg_marginalia import (
    PANEL_WIDTH as _PANEL_W,
)
from app.lib.cartography.svg_marginalia import (
    STATS_MAX_ROWS as _STATS_MAX_ROWS_MARGINALIA,
)
from app.lib.cartography.svg_marginalia import (
    _panel_card as _panel_card,
)
from app.lib.cartography.svg_marginalia import (
    _panel_text as _panel_text,
)
from app.lib.cartography.svg_marginalia import (
    colorbar_height as _colorbar_height,
)
from app.lib.cartography.svg_marginalia import (
    render_annotation_card as _render_annotation_card,
)
from app.lib.cartography.svg_marginalia import (
    render_callout as _render_callout,
)
from app.lib.cartography.svg_marginalia import (
    render_colorbar as _render_colorbar,
)
from app.lib.cartography.svg_marginalia import (
    render_disclosure_panel as _render_disclosure_panel,
)
from app.lib.cartography.svg_marginalia import (
    render_statistics_panel as _render_statistics_panel,
)
from app.lib.cartography.svg_marginalia import (
    render_table_panel as _render_table_panel,
)
from app.lib.cartography.svg_charts import (
    chart_panel_height as _chart_panel_height,
)
from app.lib.cartography.svg_charts import (
    render_chart_panel as _render_chart_panel,
)
from app.lib.cartography.representation import (
    export_adjudicate_layer,
    export_zoom_of_mapspec,
)
from app.lib.cartography.multiscale.export_adjudication import (
    export_source_override as _export_source_override,
)
from app.lib.cartography.render_diagnostics import (
    MAX_DIAGNOSTICS_PER_EXPORT as _MAX_DIAGNOSTICS_PER_EXPORT,
)
from app.lib.cartography.data_tiers import TIER_EXPORT_FEATURES
from app.lib.cartography.render_diagnostics import (
    diagnostic as _render_diagnostic,
)

#: G40：类别值与声明 key_type 不符的哨兵（typed 匹配失败，绝不字符串化
#: 并类 —— S02）。
_sentinel_mismatch = object()
from app.services.mapspec_expr import (
    ACTIVE_EXPORT_ZOOM,
    DEFAULT_EXPORT_ZOOM,
    MAPLIBRE_EXPR_OPS,
    evaluate_map_libre_expression,
    interpolate_value,
)

from app.services.mapspec_svg_payloads import (
    _escape_svg_attr as _escape_svg_attr,
    _safe_float as _safe_float,
    _fmt_num as _fmt_num,
    _table_height as _table_height,
    _panel_payload as _panel_payload,
    _parse_stats_rows as _parse_stats_rows,
    _parse_disclosure as _parse_disclosure,
    _parse_scene_disclosure as _parse_scene_disclosure,
    _profile_to_chart as _profile_to_chart,
    _parse_annotation as _parse_annotation,
    _colorbar_spec as _colorbar_spec,
    _table_payload as _table_payload,
)

from app.services.mapspec_svg_chrome_layout import (
    _constraint_chrome_xy,
    _render_title_chrome,
    render_authored_text_block as _render_authored_text_block,
)

# ── 2.2 additive（GOAL-20261126-04）：diagram_symbol 图符 oracle 消费面 ──
# 权威形状 = app/lib/cartography/diagram_symbols（contracts 尺度 + geometry
# 几何 + qualification 资格 + layout 布局）；本编译器只是消费方，禁止自算
# 半径/角度/长度（golden parity 与 live GL custom layer 同源）。
from app.lib.cartography.diagram_symbols import (  # noqa: E402
    DIAGRAM_SYMBOL_KINDS as _DIAGRAM_SYMBOL_KINDS,
    DEFAULT_MAX_GLYPHS as _DIAGRAM_MAX_GLYPHS,
    DiagramSymbolError as _DiagramSymbolError,
    build_glyph_geometry as _diagram_build_glyph_geometry,
    compute_glyph_scale as _diagram_compute_glyph_scale,
    glyph_bound_radius as _diagram_glyph_bound_radius,
    normalize_size_policy as _diagram_normalize_size_policy,
    qualify_features as _diagram_qualify_features,
    solve_diagram_symbol_layout as _diagram_solve_layout,
)
from app.lib.cartography.palettes import (  # noqa: E402
    resolve_palette_colors as _diagram_palette_colors,
)

logger = logging.getLogger(__name__)

#: 单图层特征数上限默认值（spec.thresholds.maxFeatures 缺省时）。
DEFAULT_MAX_FEATURES = TIER_EXPORT_FEATURES
#: 编译超时默认值毫秒（spec.thresholds.timeoutMs 缺省时）。
DEFAULT_EXPORT_TIMEOUT_MS = 30000.0
#: 单标签字符上限（label engine 契约常量再导出 —— 本编译器截断口径）。
MAX_SVG_LABEL_CHARS = _MAX_SVG_LABEL_CHARS

#: P3：哨兵 hillshade 绑定（mode="hillshade-unavailable"）可携带的精确
#: 披露码（词表注册码，冻结面裁决后经 sentinel["disclosure"] 发射）。
#: 无哨兵时 hillshade 层走既有 hillshade_not_vectorizable（字节不变）。
_HILLSHADE_SENTINEL_DISCLOSURE_CODES = ("hillshade_dem_missing",)


@dataclass
class SvgCompilation:
    """``compile_mapspec_to_svg_detailed`` 的结构化产物。

    ``svg`` 与旧 ``compile_mapspec_to_svg`` 的 str 返回逐字节相同；
    ``diagnostics`` 为权威词表 ``RenderDiagnostic.to_dict()`` 载荷（发射序、
    封顶 ``MAX_DIAGNOSTICS_PER_EXPORT`` 条）；``feature_count`` 统计实际
    产出 ≥1 个 SVG 元素的要素数；``truncated_features`` / ``timed_out``
    标记两种有损降级是否发生。
    """

    svg: str
    diagnostics: List[Dict[str, Any]]
    feature_count: int
    truncated_features: bool
    timed_out: bool
    #: F14（ADR-0211 增补 D3）：chrome 装配覆盖回执 —— rendered = 实际画出的
    #: 组件族（去重排序）；omitted = enabled 但未进成品的组件（结构化降级，
    #: {component_id, type, code}）。非 include_chrome 路径恒空（旧形状不变）。
    rendered_component_types: List[str] = dataclass_field(default_factory=list)
    omitted_components: List[Dict[str, str]] = dataclass_field(default_factory=list)
    flow_verification: Optional[Dict[str, Any]] = None
    #: G26：数值栅格层的地理对齐嵌入回执（每层一条；PDF HTML 面分层层叠
    #: 与导出 manifest 消费。无栅格嵌入时恒空 —— 旧调用面形状不变）。
    raster_placements: List[Dict[str, Any]] = dataclass_field(default_factory=list)
    #: G34 additive：纸面作者计划的**有界绘制回执**（mm 几何 / lines /
    #: legend 完整性 / 比例尺 / 有效 extent / 字体状态）。不含整页 SVG、
    #: 字体 bytes 或栅格数组；无 print_layout 时恒为空 dict。
    print_layout_receipt: Dict[str, Any] = dataclass_field(default_factory=dict)


def _resolve_export_thresholds(
    mapspec: Any,
    max_features: Any,
    timeout_ms: Any,
) -> Tuple[int, float]:
    """解析特征数 / 超时预算：显式入参 > ``spec.thresholds`` > 默认值。

    非法值（非数值、NaN/Inf、bool、<=0）按缺省链路回退，绝不抛错；
    显式 ``timeout_ms=0`` 是合法预算（立即协作中止），用于确定性测试。
    """
    thresholds = mapspec.get("thresholds") if isinstance(mapspec, dict) else None
    if not isinstance(thresholds, dict):
        thresholds = {}

    def _valid(val: Any, *, allow_zero: bool) -> bool:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False
        try:
            f = float(val)
        except (ValueError, TypeError, OverflowError):
            return False
        if not _math.isfinite(f):
            return False
        return f >= 0 if allow_zero else f > 0

    if _valid(max_features, allow_zero=False):
        cap = int(max_features)
    elif _valid(thresholds.get("maxFeatures"), allow_zero=False):
        cap = int(thresholds["maxFeatures"])
    else:
        cap = DEFAULT_MAX_FEATURES

    if _valid(timeout_ms, allow_zero=True):
        t_ms = float(timeout_ms)
    elif _valid(thresholds.get("timeoutMs"), allow_zero=True):
        t_ms = float(thresholds["timeoutMs"])
    else:
        t_ms = DEFAULT_EXPORT_TIMEOUT_MS
    return min(cap, TIER_EXPORT_FEATURES), min(t_ms, DEFAULT_EXPORT_TIMEOUT_MS)


def resolve_spec_timeout_ms(mapspec: Any) -> float:
    """与编译器同口径解析导出超时预算（毫秒）—— report_service 包
    ``asyncio.wait_for`` 时共用此值，避免两处口径漂移。"""
    return _resolve_export_thresholds(mapspec, None, None)[1]



def _merc_y(lat: float) -> float:
    """Non-linear Web Mercator Y projection for screen latitude mapping.

    merc_y(lat) = log(tan(pi/4 + (lat * pi) / 360))
    """
    try:
        lat_val = float(lat)
        if not _math.isfinite(lat_val):
            lat_val = 0.0
    except (ValueError, TypeError, OverflowError):
        lat_val = 0.0
    clamped_lat = max(-85.05112878, min(85.05112878, lat_val))
    return _math.log(_math.tan(_math.pi / 4.0 + (clamped_lat * _math.pi) / 360.0))


def _compute_oversample_boost(target_dpi: float) -> int:
    """Oversample zoom boost for high-DPI raster basemap tiles.

    Mirrors the TS twin's ``computeOversampleBoost`` (in
    ``frontend/lib/map-kit/oversample.ts``): ``log2(dpi/96)`` clamped to
    ``[0, 2]`` (0 at 96 DPI, +1 at 192 DPI, +2 at 300+ DPI). Per spec #268 / #260.
    Handles invalid log inputs (target_dpi <= 0, NaN, Inf) defensively.
    """
    try:
        dpi_val = float(target_dpi)
        if not _math.isfinite(dpi_val) or dpi_val <= 0:
            return 0
        return min(2, max(0, round(_math.log2(dpi_val / 96.0))))
    except Exception:
        return 0


def _lon_to_tile_x(lon: float, zoom: int) -> int:
    try:
        if not _math.isfinite(lon):
            lon = 0.0
        z = max(0, min(30, int(zoom)))
        n = 2 ** z
        return max(0, min(n - 1, int(_math.floor((lon + 180.0) / 360.0 * n))))
    except Exception:
        return 0


def _lat_to_tile_y(lat: float, zoom: int) -> int:
    try:
        if not _math.isfinite(lat):
            lat = 0.0
        z = max(0, min(30, int(zoom)))
        n = 2 ** z
        lat_rad = _math.radians(max(-85.05112878, min(85.05112878, float(lat))))
        tan_val = _math.tan(lat_rad)
        cos_val = _math.cos(lat_rad)
        sec_val = (1.0 / cos_val) if abs(cos_val) > 1e-15 else 1.0
        val = tan_val + sec_val
        if val <= 0 or not _math.isfinite(val):
            return 0
        return max(0, min(n - 1, int(_math.floor((1.0 - _math.log(val) / _math.pi) / 2.0 * n))))
    except Exception:
        return 0


def _tile_x_to_lon(x: int, zoom: int) -> float:
    try:
        z = max(0, min(30, int(zoom)))
        n = 2 ** z
        return (x / float(n)) * 360.0 - 180.0
    except Exception:
        return -180.0


def _tile_y_to_lat(y: int, zoom: int) -> float:
    try:
        z = max(0, min(30, int(zoom)))
        n = 2 ** z
        y_val = _math.pi * (1.0 - 2.0 * y / float(n))
        return _math.degrees(_math.atan(_math.sinh(y_val)))
    except Exception:
        return 0.0


def _substitute_tile_url(template: str, x: int, y: int, z: int) -> str:
    try:
        url = str(template).replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
        url = url.replace("{TILEMATRIX}", str(z)).replace("{TILECOL}", str(x)).replace("{TILEROW}", str(y))
        if "{s}" in url:
            subdomains = ["a", "b", "c", "0", "1", "2", "3"]
            s = subdomains[abs(x + y) % len(subdomains)]
            url = url.replace("{s}", s)
        return url
    except Exception:
        return str(template)


def _resolve_paint_value(
    val: Any,
    props: Any = None,
    fallback: Any = None,
    zoom: Optional[float] = None,
) -> Any:
    if val is None:
        return fallback
    if isinstance(val, (list, tuple)):
        # #1726 项 2：MapLibre 表达式数组在导出 zoom 处求值（与 TS 孪生
        # mapspec-to-svg.ts ``resolvePaintValue`` 同口径）—— 此前
        # ``if not isinstance(val, dict): return val`` 把表达式数组原样
        # 返回，热力图半径等退化成 _safe_float 缺省值，双路径几何分歧。
        # 词表外算子不求值（原样返回 → 调用方 fail-open 缺省）。
        if val and isinstance(val[0], str) and val[0] in MAPLIBRE_EXPR_OPS:
            active_zoom = (
                ACTIVE_EXPORT_ZOOM.get() if zoom is None else float(zoom)
            )
            if not _math.isfinite(active_zoom):
                active_zoom = DEFAULT_EXPORT_ZOOM
            return evaluate_map_libre_expression(val, props, active_zoom, fallback)
        return val
    if not isinstance(val, dict):
        return val

    method = val.get("method")
    if not isinstance(method, str):
        return val

    if method == "constant":
        return val.get("value", fallback)

    if method == "field":
        f = val.get("field")
        if props and isinstance(props, dict) and f and f in props and props[f] is not None:
            return props[f]
        return fallback

    if method == "match":
        f = val.get("field")
        prop_val = props.get(f) if (props and isinstance(props, dict) and f) else None
        cases = val.get("cases", [])
        if prop_val is not None and isinstance(cases, list):
            for pair in cases:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    # G33：与 MapLibre match 同为**类型敏感**比较——case 是
                    # 数值时只匹配数值属性（bool 除外），case 是字符串时只
                    # 匹配字符串属性。此前 ``str()==str()`` 使数值 1 命中文
                    # 本 "1"（live 端从不命中）——类型化 case 落地后双端对齐。
                    case = pair[0]
                    if isinstance(case, bool):
                        if isinstance(prop_val, bool) and prop_val == case:
                            return pair[1]
                    elif isinstance(case, (int, float)):
                        if (
                            isinstance(prop_val, (int, float))
                            and not isinstance(prop_val, bool)
                            and float(prop_val) == float(case)
                        ):
                            return pair[1]
                    elif str(prop_val) == str(case):
                        return pair[1]
        return val.get("default", fallback)

    if method == "step":
        f = val.get("field")
        raw_val = props.get(f) if (props and isinstance(props, dict) and f) else None
        # H02 §B：nodata guard —— null/missing 分派无数据色（与 live
        # withNoDataGuard / TS 孪生 noDataHit 同语义，空串归数值路径：
        # to-number("")==0 落最低类，三端一致）；NaN 行为保持不变。
        nodata = val.get("nodata")
        if isinstance(nodata, str) and nodata and raw_val is None:
            return nodata
        prop_val = _safe_float(raw_val, default=float("nan"))
        stops = val.get("stops", [])
        if not isinstance(stops, list) or not stops:
            return val.get("default", fallback)
        res = val.get("default") if "default" in val else (stops[0][1] if len(stops[0]) >= 2 else fallback)
        if _math.isfinite(prop_val):
            for stop in stops:
                if isinstance(stop, (list, tuple)) and len(stop) >= 2:
                    thresh = _safe_float(stop[0], default=float("nan"))
                    if _math.isfinite(thresh) and prop_val >= thresh:
                        res = stop[1]
        return res

    if method == "interpolate":
        f = val.get("field")
        raw_val = props.get(f) if (props and isinstance(props, dict) and f) else None
        nodata = val.get("nodata")
        if isinstance(nodata, str) and nodata and raw_val is None:
            return nodata
        prop_val = _safe_float(raw_val, default=float("nan"))
        stops = val.get("stops", [])
        if not isinstance(stops, list) or not stops:
            return val.get("default", fallback)
        if not _math.isfinite(prop_val):
            raw_result = stops[0][1] if (len(stops[0]) >= 2) else fallback
        else:
            first_stop = stops[0]
            last_stop = stops[-1]
            x_min = _safe_float(first_stop[0], default=float("-inf"))
            x_max = _safe_float(last_stop[0], default=float("inf"))

            if prop_val <= x_min:
                raw_result = first_stop[1]
            elif prop_val >= x_max:
                raw_result = last_stop[1]
            else:
                raw_result = last_stop[1]
                for i in range(len(stops) - 1):
                    s0, s1 = stops[i], stops[i + 1]
                    x0 = _safe_float(s0[0], default=float("nan"))
                    x1 = _safe_float(s1[0], default=float("nan"))
                    if _math.isfinite(x0) and _math.isfinite(x1) and x0 <= prop_val <= x1:
                        if x1 == x0:
                            raw_result = s0[1]
                        else:
                            t = (prop_val - x0) / (x1 - x0)
                            raw_result = interpolate_value(s0[1], s1[1], t)
                        break
        # G33：输出变换（"sqrt"）—— 比例圆符号「面积∝数值」：stops 携带
        # r²（面积线性于数值），输出取 √ 得半径。与 live compileStyleMethod
        # 同口径（数值输出恒非负）。
        if val.get("output_transform") == "sqrt":
            num = _safe_float(raw_result, default=float("nan"))
            if _math.isfinite(num) and num >= 0:
                return _math.sqrt(num)
            return fallback
        return raw_result

    return val.get("value", fallback)


def _source_geojson(src: dict[str, object]) -> Any:
    """#714: the canonical writer (mapspec_source.store_data) emits
    ``inlineData`` / ``ref`` / ``url`` / ``dataPath`` — never ``data``. Read
    the canonical key first; keep the legacy ``data`` read for hand-built
    specs (report_service hydrates ``ref:`` sources into ``inlineData``
    before calling)."""
    inline = src.get("inlineData")
    if isinstance(inline, dict):
        return inline
    return src.get("data")


#: publication 矢量链可渲染的 chrome 组件族 —— F14 起从支持矩阵
#: （``component_renderers._SUPPORT_MATRIX`` 的 ``publication`` 通道）**派生**，
#: 本模块 re-export 保持既有 import 面（product_completeness 的 delivery 披露
#: 据此查询；ADR-0211 单一来源语义不变，但真值点收敛到矩阵 —— 组件 ABI 驱动，
#: 新增 chrome 渲染分支 = 矩阵置 ``publication=True``，一致性由
#: golden corpus 矩阵用例 + 统一 completeness 对账用例锁定）。
from app.lib.cartography.component_renderers import (  # noqa: E402
    PUBLICATION_COMPONENT_TYPES,
)

_PUBLICATION_TYPES = PUBLICATION_COMPONENT_TYPES

#: 覆盖回执的省略条目上界（单源：export_lineage._MAX_COVERAGE_OMITTED，
#: review P2-3：不再三处 literal 重复）。
from app.services.export_lineage import (  # noqa: E402
    _MAX_COVERAGE_OMITTED as _MAX_COVERED_OMITTED,
)
#: 表格卡装配前高度估计（review P2-7：渲染几何同表，消除右下栈重叠估算差）。


def _view_bearing(mapspec: dict[str, object]) -> float:
    """MapSpec ``view.bearing``（度；缺席/非法 → 0，不虚构方位）。"""
    view = mapspec.get("view") if isinstance(mapspec, dict) else None
    if not isinstance(view, dict):
        return 0.0
    bearing = view.get("bearing")
    if isinstance(bearing, bool) or not isinstance(bearing, (int, float)):
        return 0.0
    return float(bearing)


def _temporal_note(mapspec: dict[str, object]) -> str:
    """GOAL 03 M6 时序注记（temporal 启用时当前帧标签；缺席 → 空）。"""
    temporal_cfg = mapspec.get("temporal") if isinstance(mapspec, dict) else None
    if not (isinstance(temporal_cfg, dict) and temporal_cfg.get("enabled")):
        return ""
    frames = temporal_cfg.get("frames") or []
    cursor = temporal_cfg.get("cursor_frame")
    frame = next(
        (f for f in frames if isinstance(f, dict) and f.get("id") == cursor), None,
    )
    if frame is None:
        return ""
    return (
        f"时间: {frame.get('label', cursor)}"
        f"（粒度 {temporal_cfg.get('granularity') or ''}，"
        f"窗口 [{frame.get('start')} ~ {frame.get('end')}）"
    )


def _render_authored_chrome(
    mapspec: dict[str, object],
    draw_plan: dict[str, object],
    geo_bounds: List[float],
    canvas_w: float,
    canvas_h: float,
    project: Any,
) -> Tuple[str, dict[str, object]]:
    """G34 opt-in：把作者计划的毫米框/字体/文本行/图例排版真正画进 SVG。

    这是 WP11 的最终绘制消费面：``print_layout=None`` 时本函数完全不会被
    调用，legacy 导出逐字节不变。所有几何单位 = viewBox user unit。
    """
    parts: List[str] = []
    rendered: List[str] = []
    omitted: List[Dict[str, str]] = []
    diags: List[Tuple[str, str, str]] = []
    rect = draw_plan.get("map_rect") or {}
    scale = draw_plan.get("scale") or {}
    dpi = float(draw_plan.get("dpi") or 300.0)
    from app.services.print_layout_authoring.units import mm_to_canvas_units

    # 纸面地图槽：真实边框 + 独立 oracle 属性（不是 CSS truncate，不隐藏内容）
    parts.append(
        f'<g class="chrome-print-map-slot" '
        f'data-g34-map-x-mm="{_fmt_num(float(rect.get("x", 0)) / max(draw_plan.get("units_per_mm") or 1.0, 1e-9))}" '
        f'data-g34-map-y-mm="{_fmt_num(float(rect.get("y", 0)) / max(draw_plan.get("units_per_mm") or 1.0, 1e-9))}" '
        f'data-g34-map-width-mm="{_fmt_num(float(rect.get("width", 0)) / max(draw_plan.get("units_per_mm") or 1.0, 1e-9))}" '
        f'data-g34-map-height-mm="{_fmt_num(float(rect.get("height", 0)) / max(draw_plan.get("units_per_mm") or 1.0, 1e-9))}" '
        f'data-g34-effective-extent="{" ".join(str(v) for v in (scale.get("effective_extent") or []))}" '
        f'data-g34-fit="{draw_plan.get("map_fit") or ""}" '
        f'data-g34-scale-mpp="{_fmt_num(float(scale.get("meters_per_unit") or 0.0))}">'
        f'<rect x="{_fmt_num(float(rect.get("x", 0)))}" y="{_fmt_num(float(rect.get("y", 0)))}" '
        f'width="{_fmt_num(float(rect.get("width", 0)))}" height="{_fmt_num(float(rect.get("height", 0)))}" '
        f'fill="none" stroke="#94a3b8" stroke-width="1" /></g>'
    )

    text_kinds = {"title", "subtitle", "text_block", "page_number", "toc",
                  "attribution", "disclosure"}
    for draw in draw_plan.get("components") or []:
        kind = str(draw.get("kind") or "")
        cid = str(draw.get("id") or "")
        if not draw.get("visible", True):
            omitted.append({"component_id": cid, "type": kind, "code": "component_hidden"})
            continue
        fragment = ""
        if kind in text_kinds:
            fragment = _render_authored_text_block(draw)
            if not fragment and (draw.get("text") or {}).get("status") == "blocked":
                omitted.append({"component_id": cid, "type": kind,
                                "code": "text_overflow_blocked"})
                diags.append(("text_overflow_blocked", "policy=block", cid))
        elif kind == "legend":
            fragment = _render_legend_box_authored(draw, draw_plan)
            lp = draw.get("legend") or {}
            if not lp.get("complete"):
                omitted.append({"component_id": cid, "type": kind,
                                "code": lp.get("code") or "legend_incomplete"})
                diags.append((lp.get("code") or "legend_incomplete",
                              f"{lp.get('entries_rendered')}/{lp.get('entries_total')}", cid))
        elif kind == "scale_bar":
            box = draw.get("box") or {}
            eff = list(scale.get("effective_extent") or geo_bounds)
            fragment = _render_scale_bar(
                float(box.get("x") or 0.0),
                float(box.get("y") or 0.0) + float(box.get("height") or 0.0) * 0.6,
                eff, float(rect.get("width") or canvas_w),
                target_px=mm_to_canvas_units(30.0, dpi),
                font_family=str(draw.get("font_family") or "sans-serif"),
                font_size=float(draw.get("font_size_units") or 10.0),
                font_weight=str(draw.get("font_weight") or "600"),
            )
        elif kind == "north_arrow":
            box = draw.get("box") or {}
            fragment = _render_north_arrow(
                float(box.get("x") or 0.0) + float(box.get("width") or 0.0) / 2.0,
                float(box.get("y") or 0.0) + float(box.get("height") or 0.0) / 2.0,
                bearing=_view_bearing(mapspec),
                font_family=str(draw.get("font_family") or "sans-serif"),
                font_size=float(draw.get("font_size_units") or 12.0),
                font_weight=str(draw.get("font_weight") or "bold"),
            )
        elif kind == "graticule":
            fragment = _render_graticule(geo_bounds, project, lines=6)
        elif kind == "map_border":
            box = draw.get("box") or rect
            fragment = (
                f'<rect x="{_fmt_num(float(box.get("x") or 0.0))}" '
                f'y="{_fmt_num(float(box.get("y") or 0.0))}" '
                f'width="{_fmt_num(float(box.get("width") or 0.0))}" '
                f'height="{_fmt_num(float(box.get("height") or 0.0))}" '
                f'fill="none" stroke="#0f172a" stroke-width="1" />'
            )
        elif kind not in ("map_slot", "group"):
            # map_slot is consumed by the page frame above; group is structural.
            omitted.append({"component_id": cid, "type": kind,
                            "code": "publication_component_omitted"})
            diags.append(("publication_component_omitted",
                          "authoring kind unsupported", cid))
        if fragment:
            parts.append(fragment)
            if kind not in rendered:
                rendered.append(kind)
    return "".join(parts), {
        "rendered": rendered, "omitted": omitted, "diagnostics": diags,
        "print_layout": draw_plan.get("version"),
    }


def _render_chrome_groups(
    mapspec: dict[str, object],
    geo_bounds: List[float],
    canvas_w: float,
    canvas_h: float,
    project: Any,
    draw_plan: Any = None,
) -> Tuple[str, dict[str, object]]:
    """W7：canonical scene 组件 → publication 整饰 SVG 组（include_chrome）。

    版面 = academic print 布局：title/subtitle 顶部（top-center 居中），
    north_arrow 右上、scale_bar 右下、legend 左下（图例单源条目）、
    attribution 左下角、map_border 全幅框、graticule 数据区经纬网、
    inset_map = locator（上下文 = geo_bounds 4 倍外扩）。
    组件 disabled / 缺席 → 对应整饰不画（user-wins，无 HUD 兜底 fabricated）。

    F14（ADR-0211 增补 D2/D3）：panel/colorbar/annotation/disclosure 族
    同链装配（canvas drawChrome* 同语义镜像，见 svg_marginalia/svg_charts），
    并产出组件覆盖回执 ``{"rendered", "omitted", "diagnostics"}``：
    rendered = 实际画出的组件族；omitted = enabled 但未进成品（ref 不可用 /
    kind 不支持 / 配置无效 / 矩阵未置位）—— 结构化降级，绝不静默丢失。
    """
    if draw_plan is not None:
        # G34 opt-in：作者计划走真实绘制消费面；legacy 路径完全不进入这里。
        return _render_authored_chrome(
            mapspec, draw_plan, geo_bounds, canvas_w, canvas_h, project)

    resolved = _resolve_components(mapspec)
    enabled = [c for c in resolved if c.enabled]
    parts: List[str] = []
    rendered: List[str] = []
    omitted: List[Dict[str, str]] = []
    chrome_diags: List[Tuple[str, str, str]] = []  # (code, detail, component_id)
    truncations: List[str] = []
    m = _CHROME_MARGIN

    def _first_of_type(t: str) -> Optional[ResolvedComponent]:
        return next((c for c in enabled if c.type == t), None)

    def _mark_rendered(t: str) -> None:
        if t not in rendered:
            rendered.append(t)

    def _record_omitted(comp: Any, code: str, detail: str = "") -> None:
        omitted.append({
            "component_id": str(getattr(comp, "id", "") or "")[:64],
            "type": str(getattr(comp, "type", "") or "")[:32],
            "code": code,
        })
        chrome_diags.append((code, detail, str(getattr(comp, "id", "") or "")))

    # 全幅帧框
    border = _first_of_type("map_border")
    if border is not None:
        variant = border.variant or ""
        parts.append(
            '<g class="chrome-map-border">'
            + _render_frame_border(canvas_w, canvas_h, academic=variant != "minimal")
            + "</g>")
        _mark_rendered("map_border")

    # 经纬网（数据区）
    grat = _first_of_type("graticule")
    if grat is not None:
        parts.append(_render_graticule(geo_bounds, project, lines=6))
        _mark_rendered("graticule")

    # 标题 / 副标题（top-center 居中；文本来自组件 options.text）
    title = _first_of_type("title")
    subtitle = _first_of_type("subtitle")
    title_parts, title_types = _render_title_chrome(
        title, subtitle, canvas_w, canvas_h, m,
        temporal_note=_temporal_note(mapspec),
    )
    parts.extend(title_parts)
    for title_type in title_types:
        _mark_rendered(title_type)

    # 指北针（右上；#2003 —— N 随 view.bearing 旋转，与 live/canvas 同语义）
    north = _first_of_type("north_arrow")
    if north is not None:
        moved_north = _constraint_chrome_xy(
            north, "north_arrow", canvas_w, canvas_h, m,
        )
        _bearing = _view_bearing(mapspec)
        if moved_north is None:
            parts.append(
                _render_north_arrow(canvas_w - m - 30.0, m + 30.0, bearing=_bearing)
            )
        else:
            parts.append(
                _render_north_arrow(moved_north[0], moved_north[1], bearing=_bearing)
            )
        _mark_rendered("north_arrow")

    # 比例尺（右下，投影感知）
    scale = _first_of_type("scale_bar")
    if scale is not None:
        moved_scale = _constraint_chrome_xy(
            scale, "scale_bar", canvas_w, canvas_h, m,
        )
        if moved_scale is None:
            parts.append(
                _render_scale_bar(canvas_w - m - 150.0, canvas_h - m - 8.0, geo_bounds, canvas_w)
            )
        else:
            parts.append(
                _render_scale_bar(moved_scale[0], moved_scale[1], geo_bounds, canvas_w)
            )
        _mark_rendered("scale_bar")

    # 图例族（C14：绑定裁决单源化 —— lib plan_legend_draws，chrome 渲染循环
    # 与 export_semantic_corpus 消费同一份计划，消除逻辑镜像的漂移面）。
    legend_bottom = canvas_h - m - 28.0
    for legend_plan in _plan_legend_draws(enabled, mapspec.get("layers")):
        legend_model = legend_plan.model
        n_entries = legend_plan.entries_shown
        if legend_plan.entries_total > _MAX_LEGEND_ITEMS_PER_BOX:
            truncations.append(
                f"legend entries {legend_plan.entries_total}→{_MAX_LEGEND_ITEMS_PER_BOX}")
        legend_box_y = canvas_h - m - (24.0 * n_entries + 42.0)
        legend_bottom = min(legend_bottom, legend_box_y)
        legend_comp = next(
            (c for c in enabled if c.id == legend_plan.component_id), None,
        )
        moved_legend = _constraint_chrome_xy(
            legend_comp, legend_plan.component_type,
            canvas_w, canvas_h, m,
        )
        if moved_legend is None:
            parts.append(_render_legend_box(m, legend_box_y, legend_model))
        else:
            box_w, box_h = 176.0, 42.0 + 20.0 * n_entries
            lx, ly = moved_legend
            anchor = getattr(legend_comp, "anchor", "")
            if str(anchor).startswith("bottom"):
                ly -= box_h
            lx = min(max(lx, m), max(m, canvas_w - m - box_w))
            ly = min(max(ly, m), max(m, canvas_h - m - box_h))
            parts.append(_render_legend_box(lx, ly, legend_model))
        _mark_rendered(legend_plan.component_type)

    # 区位插图（locator）
    inset = _first_of_type("inset_map")
    if inset is not None:
        try:
            w0, s0, e0, n0 = (float(v) for v in geo_bounds)
            lng_pad = max((e0 - w0) * 1.5, 0.5)
            lat_pad = max((n0 - s0) * 1.5, 0.5)
            context = [w0 - lng_pad, s0 - lat_pad, e0 + lng_pad, n0 + lat_pad]
            authored = (inset.options or {}).get("bbox")
            if isinstance(authored, (list, tuple)) and len(authored) == 4:
                context = list(authored)
            fragment = _render_inset_locator(canvas_w - m - 150.0, m + 60.0, (150.0, 110.0), context, geo_bounds)
            if fragment:
                parts.append(fragment)
                _mark_rendered("inset_map")
        except (ValueError, TypeError, OverflowError):
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    # 署名（左下）
    attr = _first_of_type("attribution")
    if attr is not None and attr.text:
        moved_attr = _constraint_chrome_xy(
            attr, "attribution", canvas_w, canvas_h, m,
        )
        if moved_attr is None:
            parts.append(_render_attribution(m + 4.0, canvas_h - m - 14.0, attr.text))
        else:
            parts.append(_render_attribution(moved_attr[0], moved_attr[1], attr.text))
        _mark_rendered("attribution")

    # ── F14 新族：面板/色带/注记（stack 布局，确定性）──────────────────
    # 左上栈：annotation / statistics_panel / chart_panel / decision_panel
    # 右下栈：continuous_colorbar / table_panel / uncertainty_panel（自底向上）
    # 左下：methodology_note（图例盒上方；无图例时贴底）

    def _emit_truncations() -> None:
        for t in truncations:
            chrome_diags.append(("publication_layout_truncated", t, ""))
        # review P2-3：覆盖回执被有界截断时显式披露（不静默消失）
        if len(omitted) > _MAX_COVERED_OMITTED:
            chrome_diags.append((
                "diagnostics_truncated",
                f"component omissions {len(omitted)}→{_MAX_COVERED_OMITTED}", ""))

    # review P1-1：栈容量边界（越界面板不画 + 结构化披露，绝不满页溢出裁切）
    _TL_BOTTOM = canvas_h - m - 40.0      # 左上栈下界（给底部 chrome 留白）
    _BR_TOP = m + 40.0                    # 右下栈上界

    def _tl_fits(h: float) -> bool:
        return tl_y + h <= _TL_BOTTOM

    def _br_fits(h: float) -> bool:
        return br_y - h >= _BR_TOP

    def _render_collapsed_bar(x: float, y: float, kind: str, title: str) -> str:
        """review P1-6：collapsed 面板 → 折叠标题条（canvas E-2 同语义：
        live 折叠、导出亦折叠，不展开用户折叠的面板）。"""
        h = 30.0
        body = (_panel_card(x, y, _PANEL_W, h)
                + _panel_text(x + 10.0, y + 19.0, title or "面板",
                              size=10.0, weight="bold")
                + _panel_text(x + _PANEL_W - 12.0, y + 19.0, "已折叠",
                              size=8.0, fill="#64748b", anchor="end"))
        return (f'<g class="chrome-panel" data-kind='
                f'"{_escape_svg_attr(kind)}">{body}</g>')

    tl_y = m + 8.0
    for comp in enabled:
        if comp.type in ("annotation", "statistics_panel", "chart_panel",
                         "decision_panel", "elevation_profile"):
            # review P0-1②：组件级防御 —— 单组件渲染异常降级为该组件的
            # 结构化省略回执，绝不放大为整页编译失败（全空白 + 零证据）。
            try:
                frag = ""
                frag_h = 0.0
                collapsed = bool(getattr(comp, "collapsed", False))
                if comp.type == "annotation":
                    lines, callouts = _parse_annotation(comp)
                    if not lines and not callouts:
                        continue  # 空注记不画卡（无内容不伪造）
                    # review P1-4：镜像 canvas 语义 —— callout 投影成功即只画
                    # callout（二选一）；投影失败才降级静态卡（且只画一次）。
                    if callouts:
                        try:
                            for lng, lat in callouts:
                                px, py = project((lng, lat))
                                parts.append(_render_callout(
                                    float(px), float(py), lines or [""]))
                            _mark_rendered("annotation")
                            continue
                        except Exception:  # noqa: BLE001 — 投影失败降级静态卡
                            if not lines:
                                _record_omitted(
                                    comp, "component_skipped_invalid",
                                    "callout 投影失败且无静态文本")
                                continue
                    if lines:
                        if collapsed:
                            frag = _render_collapsed_bar(m, tl_y, "annotation",
                                                         "注记")
                            frag_h = 30.0
                        else:
                            frag = _render_annotation_card(m, tl_y, lines)
                            frag_h = 10.0 + 15.0 * len(lines)
                elif comp.type == "statistics_panel":
                    stat_rows = _parse_stats_rows(comp)
                    if not stat_rows:
                        _record_omitted(comp, "component_skipped_invalid",
                                        "statistics_panel options.stats 缺失或为空")
                        continue
                    s_title = (comp.options or {}).get("stats", {}).get("title")
                    s_title = s_title if isinstance(s_title, str) and s_title else "统计"
                    if collapsed:
                        frag = _render_collapsed_bar(m, tl_y, "statistics", s_title)
                        frag_h = 30.0
                    else:
                        frag = _render_statistics_panel(m, tl_y, s_title, stat_rows)
                        frag_h = 34.0 + 16.0 * len(stat_rows)
                        raw_items = (comp.options or {}).get("stats", {}).get("items") or []
                        if len(stat_rows) < len([
                            i for i in raw_items if isinstance(i, dict)
                            and (i.get("label") is not None or i.get("value") is not None)
                        ]):
                            truncations.append(
                                f"statistics rows→{_STATS_MAX_ROWS_MARGINALIA}")
                elif comp.type == "chart_panel":
                    chart = _panel_payload(comp, "chart")
                    if chart is None:
                        ref = (comp.options or {}).get("chartRef")
                        _record_omitted(
                            comp, "chart_ref_unavailable",
                            f"ref {ref} 不可用" if isinstance(ref, str) and ref
                            else "inline 载荷非法")
                        continue
                    if collapsed:
                        c_title = (chart or {}).get("title") if isinstance(chart, dict) else ""
                        frag = _render_collapsed_bar(
                            m, tl_y, "chart",
                            c_title if isinstance(c_title, str) and c_title else "图表")
                        frag_h = 30.0
                    else:
                        frag, status, chart_trunc = _render_chart_panel(m, tl_y, chart)
                        # review P1-2：截断注记逐条如实入披露（detail 不再恒定）
                        truncations.extend(chart_trunc)
                        if status == "invalid":
                            _record_omitted(comp, "chart_ref_unavailable", "inline 载荷非法")
                            continue
                        if status == "unsupported":
                            kind = (chart or {}).get("type") or (chart or {}).get("kind") or ""
                            _record_omitted(comp, "chart_kind_unsupported_export",
                                            str(kind)[:32])
                            parts.append(frag)  # 占位卡入图（同前端占位语义）
                            tl_y += 58.0
                            continue
                        frag_h = _chart_panel_height(chart)
                elif comp.type == "elevation_profile":
                    # G3D05：剖面 = 距离-高程折线，投影为 line chart 复用
                    # 矢量图表链（同一渲染器，无第二套折线绘制）。points
                    # 缺席且 profileRef 绑定 → 结构化省略（不伪造内联数据）。
                    chart = _profile_to_chart(comp)
                    if chart is None:
                        ref = (comp.options or {}).get("profileRef")
                        _record_omitted(
                            comp, "profile_ref_unavailable",
                            f"ref {ref} 不可用" if isinstance(ref, str) and ref
                            else "profile points 缺失或非法")
                        continue
                    if collapsed:
                        frag = _render_collapsed_bar(m, tl_y, "profile",
                                                     chart.get("title") or "高程剖面")
                        frag_h = 30.0
                    else:
                        frag, status, prof_trunc = _render_chart_panel(
                            m, tl_y, chart, kind_label="profile")
                        truncations.extend(prof_trunc)
                        if status != "drawn":
                            _record_omitted(comp, "profile_ref_unavailable",
                                            "剖面载荷非法")
                            continue
                        frag_h = _chart_panel_height(chart)
                else:  # decision_panel
                    d_title, d_rows, _accent, strikes = _parse_disclosure(comp)
                    if not d_rows:
                        continue  # live 同语义：无行不画空态卡
                    if collapsed:
                        frag = _render_collapsed_bar(m, tl_y, "decision", d_title)
                        frag_h = 30.0
                    else:
                        frag = _render_disclosure_panel(m, tl_y, "decision", d_title,
                                                        d_rows, strike_rows=strikes)
                        frag_h = 34.0 + 14.0 * len(d_rows)
                if frag:
                    if not _tl_fits(frag_h):
                        # review P1-1：容量不足 → 面板省略 + 披露（不越界）
                        truncations.append(
                            f"{comp.type} omitted (layout capacity)")
                        _record_omitted(comp, "publication_component_omitted",
                                        "版面容量不足")
                        continue
                    parts.append(frag)
                    _mark_rendered(comp.type)
                    tl_y += frag_h + 10.0
            except Exception as exc:  # noqa: BLE001 — P0-1②：单组件降级
                logger.warning("[mapspec-to-svg] component %s render failed: %s",
                               getattr(comp, "id", "?"), exc)
                _record_omitted(comp, "component_skipped_invalid",
                                type(exc).__name__)

    # 右下栈（自底向上）：colorbar / table / uncertainty
    br_y = canvas_h - m - 34.0
    _cb_seq = 0
    for comp in enabled:
        if comp.type == "continuous_colorbar":
            try:
                spec_c = _colorbar_spec(mapspec, comp)
                if spec_c is None:
                    continue  # E-5：无 palette 不绘制（不伪造默认 ramp），无码
                _cb_seq += 1
                h_cb = _colorbar_height(spec_c)
                if not _br_fits(h_cb):
                    truncations.append("continuous_colorbar omitted (layout capacity)")
                    _record_omitted(comp, "publication_component_omitted",
                                    "版面容量不足")
                    continue
                frag = _render_colorbar(
                    canvas_w - m - _PANEL_W, br_y - h_cb, spec_c,
                    gradient_id=f"chrome-cb-grad-{_cb_seq}")  # review P1-3
                if frag:
                    parts.append(frag)
                    _mark_rendered(comp.type)
                    br_y -= h_cb + 10.0
            except Exception as exc:  # noqa: BLE001 — P0-1②：单组件降级
                logger.warning("[mapspec-to-svg] component %s render failed: %s",
                               getattr(comp, "id", "?"), exc)
                _record_omitted(comp, "component_skipped_invalid",
                                type(exc).__name__)
        elif comp.type == "table_panel":
            try:
                table = _table_payload(comp)
                if table is None:
                    ref = (comp.options or {}).get("tableRef")
                    _record_omitted(
                        comp, "table_ref_unavailable",
                        f"ref {ref} 不可用" if isinstance(ref, str) and ref
                        else "无可用表格数据")
                    continue
                columns, rows, total = table
                t_title = (comp.options or {}).get("title")
                t_title = t_title if isinstance(t_title, str) and t_title else "数据表"
                collapsed = bool(getattr(comp, "collapsed", False))
                if collapsed:
                    h_tb = 30.0
                    frag = _render_collapsed_bar(canvas_w - m - _PANEL_W,
                                                 br_y - h_tb, "table", t_title)
                else:
                    if rows and len(rows) > 8:
                        truncations.append(f"table rows {len(rows)}→8")
                    h_tb = _table_height(rows, total)
                    if not _br_fits(h_tb):
                        truncations.append("table_panel omitted (layout capacity)")
                        _record_omitted(comp, "publication_component_omitted",
                                        "版面容量不足")
                        continue
                    frag = _render_table_panel(canvas_w - m - _PANEL_W,
                                               br_y - h_tb, t_title, columns,
                                               rows, total)
                if frag:
                    parts.append(frag)
                    _mark_rendered(comp.type)
                    br_y -= h_tb + 10.0
            except Exception as exc:  # noqa: BLE001 — P0-1②：单组件降级
                logger.warning("[mapspec-to-svg] component %s render failed: %s",
                               getattr(comp, "id", "?"), exc)
                _record_omitted(comp, "component_skipped_invalid",
                                type(exc).__name__)
        elif comp.type == "uncertainty_panel":
            try:
                u_title, u_rows, _a, _s = _parse_disclosure(comp)
                if not u_rows:
                    continue
                collapsed = bool(getattr(comp, "collapsed", False))
                if collapsed:
                    frag_h_u = 30.0
                    frag = _render_collapsed_bar(canvas_w - m - _PANEL_W,
                                                 br_y - frag_h_u, "uncertainty",
                                                 u_title)
                else:
                    frag_h_u = 34.0 + 14.0 * len(u_rows)
                    if not _br_fits(frag_h_u):
                        truncations.append("uncertainty_panel omitted (layout capacity)")
                        _record_omitted(comp, "publication_component_omitted",
                                        "版面容量不足")
                        continue
                    frag = _render_disclosure_panel(canvas_w - m - _PANEL_W,
                                                    br_y - frag_h_u, "uncertainty",
                                                    u_title, u_rows)
                parts.append(frag)
                _mark_rendered(comp.type)
                br_y -= frag_h_u + 10.0
            except Exception as exc:  # noqa: BLE001 — P0-1②：单组件降级
                logger.warning("[mapspec-to-svg] component %s render failed: %s",
                               getattr(comp, "id", "?"), exc)
                _record_omitted(comp, "component_skipped_invalid",
                                type(exc).__name__)

    # 左下：methodology_note（图例盒上方；无图例时贴底）
    for comp in enabled:
        if comp.type != "methodology_note":
            continue
        try:
            meth_title, meth_rows, accent, _sk = _parse_disclosure(comp)
            if not meth_rows:
                continue
            collapsed = bool(getattr(comp, "collapsed", False))
            if collapsed:
                frag_h_m = 30.0
                frag = _render_collapsed_bar(m, legend_bottom - frag_h_m - 10.0,
                                             "methodology", meth_title)
            else:
                frag_h_m = 34.0 + 14.0 * len(meth_rows)
                frag = _render_disclosure_panel(
                    m, legend_bottom - frag_h_m - 10.0, "methodology",
                    meth_title, meth_rows, accent=accent)
            parts.append(frag)
            _mark_rendered(comp.type)
        except Exception as exc:  # noqa: BLE001 — P0-1②：单组件降级
            logger.warning("[mapspec-to-svg] component %s render failed: %s",
                           getattr(comp, "id", "?"), exc)
            _record_omitted(comp, "component_skipped_invalid",
                            type(exc).__name__)

    # G3D05（ADR-0275）：场景披露 —— 内容派生自 spec.scene 单一真相。
    # 矢量孪生是平面 2D 投影：比例尺在本通道可信，但三维场景已降级，
    # 披露行必须如实写明（不冒充透视成品、也不静默吞掉降级事实）。
    for comp in enabled:
        if comp.type != "scene_disclosure":
            continue
        try:
            sd_title, sd_rows = _parse_scene_disclosure(mapspec, comp)
            if not sd_rows:
                continue
            collapsed = bool(getattr(comp, "collapsed", False))
            if collapsed:
                frag_h_sd = 30.0
                frag = _render_collapsed_bar(m, legend_bottom - frag_h_sd - 10.0,
                                             "scene", sd_title)
            else:
                frag_h_sd = 34.0 + 14.0 * len(sd_rows)
                frag = _render_disclosure_panel(
                    m, legend_bottom - frag_h_sd - 10.0, "scene",
                    sd_title, sd_rows, accent=False)
            parts.append(frag)
            _mark_rendered(comp.type)
        except Exception as exc:  # noqa: BLE001 — P0-1②：单组件降级
            logger.warning("[mapspec-to-svg] component %s render failed: %s",
                           getattr(comp, "id", "?"), exc)
            _record_omitted(comp, "component_skipped_invalid",
                            type(exc).__name__)

    # 矩阵未置位的 enabled 组件 = publication 矢量链丢弃（catch-all 回执）。
    # review P2-2：结构上非 chrome 的类型（绑定面/canvas-only）豁免 ——
    # 它们本就不该由 chrome 绘制，告警属语义噪音。
    for comp in enabled:
        if comp.type not in _PUBLICATION_TYPES and comp.type not in (
                "basemap", "export_layout", "label_layer"):
            _record_omitted(comp, "publication_component_omitted",
                            "publication 矩阵未置位")

    _emit_truncations()
    coverage = {
        "rendered": sorted(rendered),
        "omitted": omitted[:16],
        "diagnostics": chrome_diags[:24],
    }
    if not parts:
        return "", coverage
    return '  <g class="mapspec-chrome">\n    ' + "\n    ".join(parts) + "\n  </g>\n", coverage


def _flow_direction_anchors(
    geom: dict[str, object],
    project: Any,
    spacing: float,
) -> List[Tuple[float, float, float]]:
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype == "LineString":
        parts = [coords]
    elif gtype == "MultiLineString":
        parts = coords if isinstance(coords, list) else []
    else:
        parts = []
    anchors: List[Tuple[float, float, float]] = []
    for part in parts:
        if not isinstance(part, list) or len(part) < 2:
            continue
        repeated = _line_repeat_anchors(part, project, _dpi_spacing=spacing)
        if repeated:
            anchors.extend(repeated)
        else:
            mi = len(part) // 2
            a = part[mi - 1] if mi >= 1 else part[0]
            b = part[mi] if mi < len(part) else part[-1]
            ax, ay = (float(v) for v in project(a))
            bx, by = (float(v) for v in project(b))
            anchors.append((
                (ax + bx) / 2.0,
                (ay + by) / 2.0,
                _math.degrees(_math.atan2(by - ay, bx - ax)),
            ))
        if len(anchors) >= 4:
            break
    return anchors[:4]


# ══ 2.2 additive（GOAL-20261126-04）：diagram_symbol 图符 SVG 渲染 ══
# 角度约定冻结（oracle geometry.py）：0° = 12 点钟、顺时针为正。SVG y-down
# 坐标系下"屏幕顺时针" = 弧指令 sweep-flag 1；点变换 x = cx + r·sin(θ)、
# y = cy − r·cos(θ)。glyph-local px @1x × dpi_scale 进画布（与 circle 半径
# 同一 DPI 纪律）；oracle 已按 GEOMETRY_DECIMALS=3 量化，本端不再二次量化，
# 只按孪生统一的 _fmt_num 输出几何属性。


def _diagram_glyph_point(
    cx: float, cy: float, r: float, angle_deg: float,
) -> Tuple[float, float]:
    """oracle 角度（0°=12 点钟顺时针）→ SVG y-down 平面点。"""
    rad = _math.radians(angle_deg)
    return cx + r * _math.sin(rad), cy - r * _math.cos(rad)


def _diagram_slice_path(
    cx: float, cy: float, r: float, start_deg: float, end_deg: float,
) -> str:
    """组成比例扇形 path：``M 圆心 L 弧起 A 弧止 Z``（span>180 → large-arc 1）。

    span≈360° 的整圆扇区在弧指令下起=终点退化 → 两个半圆弧（同一 path
    图元，渲染器逐位确定）；零角/零半径返回空串（调用方按 oracle 会计
    计数跳过，不画垃圾）。
    """
    span = end_deg - start_deg
    if span <= 0.0 or r <= 0.0:
        return ""
    sx, sy = _diagram_glyph_point(cx, cy, r, start_deg)
    ex, ey = _diagram_glyph_point(cx, cy, r, end_deg)
    if span >= 359.999:
        mx, my = _diagram_glyph_point(cx, cy, r, start_deg + 180.0)
        rr = _fmt_num(r)
        return (
            f"M {_fmt_num(cx)},{_fmt_num(cy)} L {_fmt_num(sx)},{_fmt_num(sy)} "
            f"A {rr} {rr} 0 1 1 {_fmt_num(mx)},{_fmt_num(my)} "
            f"A {rr} {rr} 0 1 1 {_fmt_num(sx)},{_fmt_num(sy)} Z"
        )
    large = 1 if span > 180.0 else 0
    return (
        f"M {_fmt_num(cx)},{_fmt_num(cy)} L {_fmt_num(sx)},{_fmt_num(sy)} "
        f"A {_fmt_num(r)} {_fmt_num(r)} 0 {large} 1 {_fmt_num(ex)},{_fmt_num(ey)} Z"
    )


def _diagram_donut_slice_path(
    cx: float, cy: float, r_out: float, r_in: float,
    start_deg: float, end_deg: float,
) -> str:
    """环形扇带 path：外弧顺时针（sweep 1）→ 内弧逆时针（sweep 0）闭合。

    单轮廓环带（不用 evenodd 双环），渲染语义与 GL 环带 strip 同构。
    """
    span = end_deg - start_deg
    if span <= 0.0 or r_out <= 0.0 or r_in <= 0.0:
        return ""
    osx, osy = _diagram_glyph_point(cx, cy, r_out, start_deg)
    oex, oey = _diagram_glyph_point(cx, cy, r_out, end_deg)
    iex, iey = _diagram_glyph_point(cx, cy, r_in, end_deg)
    isx, isy = _diagram_glyph_point(cx, cy, r_in, start_deg)
    large = 1 if span > 180.0 else 0
    if span >= 359.999:
        omx, omy = _diagram_glyph_point(cx, cy, r_out, start_deg + 180.0)
        imx, imy = _diagram_glyph_point(cx, cy, r_in, start_deg + 180.0)
        ro, ri = _fmt_num(r_out), _fmt_num(r_in)
        return (
            f"M {_fmt_num(osx)},{_fmt_num(osy)} "
            f"A {ro} {ro} 0 1 1 {_fmt_num(omx)},{_fmt_num(omy)} "
            f"A {ro} {ro} 0 1 1 {_fmt_num(osx)},{_fmt_num(osy)} "
            f"L {_fmt_num(isx)},{_fmt_num(isy)} "
            f"A {ri} {ri} 0 1 0 {_fmt_num(imx)},{_fmt_num(imy)} "
            f"A {ri} {ri} 0 1 0 {_fmt_num(isx)},{_fmt_num(isy)} Z"
        )
    return (
        f"M {_fmt_num(osx)},{_fmt_num(osy)} "
        f"A {_fmt_num(r_out)} {_fmt_num(r_out)} 0 {large} 1 {_fmt_num(oex)},{_fmt_num(oey)} "
        f"L {_fmt_num(iex)},{_fmt_num(iey)} "
        f"A {_fmt_num(r_in)} {_fmt_num(r_in)} 0 {large} 0 {_fmt_num(isx)},{_fmt_num(isy)} Z"
    )


def _diagram_oracle_num(v: Any) -> str:
    """oracle 量化值（3 位小数）→ 有界字符串（data-* 会计/对账面）。

    几何属性走孪生统一 ``_fmt_num``（2 位）；oracle 数值（radius_px 等）
    是 golden 对账事实，保真 3 位输出。
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "0"
    if not _math.isfinite(f):
        return "0"
    s = f"{f:.3f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _diagram_count(v: Any) -> int:
    """有界会计计数（非整数输入按 0 —— 会计面不造假）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return int(v) if _math.isfinite(float(v)) and v >= 0 else 0


def _diagram_disclosure_detail(code: str, message: str) -> str:
    """图符降级披露的 detail（typed code 保留原文；整体有界防响应放大）。"""
    return f"diagram_symbol:{code}:{message}"[:160]


def _render_diagram_symbol_layer_svg(
    block: dict[str, object],
    features: List[Any],
    project: Any,
    dpi_scale: float,
    layer_id: Any,
    emit_diag: Any,
) -> str:
    """``diagram_symbol`` 块 → 图符 SVG 片段（无异常逃出渲染循环）。

    诚实纪律（与 oracle 域同源）：
    - 几何/尺度/资格/布局全部消费 diagram_symbols oracle；渲染端零自算；
    - 资格/几何/布局 typed 错误 → ``chart_ref_unavailable`` 披露（词表内
      最接近的既有码：图符引用的数据在导出时不可用 → 图符未进入导出件），
      detail 携带 ``diagram_symbol:<code>:<message>``（有界）；
    - 布局证据（collision/budget/small/blocked 省略计数）以 data-* 属性进
      图面 —— 会计在产物里，不在日志里；被避让图符不绘制、其值绝不并入
      其他图符。
    """
    kind = str(block.get("kind") or "")
    if kind not in _DIAGRAM_SYMBOL_KINDS:
        # 词汇表外 kind：typed 披露 + 图符不绘制（诚实降级，非静默消失）。
        emit_diag(
            "chart_ref_unavailable",
            detail=_diagram_disclosure_detail("UNKNOWN_KIND", f"kind={kind!r}"),
            layer_id=layer_id,
        )
        return ""
    try:
        categories = [str(c) for c in block.get("categories") or []]
        fields = [str(f) for f in block.get("fields") or []]
        missing_policy = str(block.get("missing_policy") or "omit")
        id_field = str(block.get("id_field") or "id")
        unit = block.get("unit")
        units = {f: str(unit) for f in fields} if unit is not None else None
        sp_raw = block.get("size_policy")
        size_policy = _diagram_normalize_size_policy(
            kind, dict(sp_raw) if isinstance(sp_raw, dict) else {})
        qualified = _diagram_qualify_features(
            features, kind=kind, categories=categories, fields=fields,
            missing_policy=missing_policy, units=units, id_field=id_field,
        )
        scale = _diagram_compute_glyph_scale(kind, qualified["values"], size_policy)
        layout = str(block.get("layout") or "stacked")
        geometries = [
            _diagram_build_glyph_geometry(kind, row, scale, size_policy, layout=layout)
            for row in qualified["values"]
        ]
        bound_radii = [_diagram_glyph_bound_radius(g) for g in geometries]
        # review A#3：qualification 会剔除"全类别缺失"要素行 → 布局输入
        # 必须按 glyph_feature_ids 重排对齐（与 service/_features_qualified_order
        # 及前端孪生同构），否则等长卫兵整层拒绝。
        fid_order = {
            str(fid): feat for feat, fid in
            ((f, (f.get("id") if isinstance(f, dict) and f.get("id") is not None
                  else (f.get("properties") or {}).get(id_field)))
             for f in features)
            if fid is not None
        }
        features_aligned = [
            fid_order[str(fid)] for fid in qualified["glyph_feature_ids"]
            if str(fid) in fid_order
        ]
        plan = _diagram_solve_layout(
            features_aligned, qualified, bound_radii,
            # 无界图符数量拒绝：max_glyphs 硬帽显式进布局政策（超帽 →
            # omitted_budget 会计，不画）。
            layout_policy={"max_glyphs": _DIAGRAM_MAX_GLYPHS},
        )
    except _DiagramSymbolError as exc:
        emit_diag(
            "chart_ref_unavailable",
            detail=_diagram_disclosure_detail(exc.code, exc.message),
            layer_id=layer_id,
        )
        return ""
    except Exception:  # noqa: BLE001 - 图符分支绝不击穿渲染循环（有痕降级）
        emit_diag(
            "chart_ref_unavailable",
            detail=_diagram_disclosure_detail("RENDER_FAILED", "internal"),
            layer_id=layer_id,
        )
        return ""

    evidence = plan.get("evidence") or {}
    if _diagram_count(evidence.get("blocked")) > 0:
        # 锚定阻塞（几何缺失/无效/越界）→ 沿用词表既有坐标披露码留痕；
        # 计数细节在层组 data-blocked 属性（双通道，不只日志）。
        emit_diag(
            "layer_coordinates_invalid",
            detail=f"diagram_symbol blocked={_diagram_count(evidence.get('blocked'))}",
            layer_id=layer_id,
        )

    geo_by_fid: Dict[str, dict[str, object]] = {}
    for fid, geometry in zip(qualified["glyph_feature_ids"], geometries):
        geo_by_fid[str(fid)] = geometry

    palette_id = block.get("palette_id")
    palette = _diagram_palette_colors(
        palette_id if isinstance(palette_id, str) and palette_id else "Set1")
    slot_of_cat = {c: i for i, c in enumerate(categories)}

    def _slot_color(cat: str) -> str:
        # color_slot = 类别序索引；超出色板库存循环使用（图例侧同口径披露）。
        return palette[slot_of_cat.get(cat, 0) % len(palette)]

    parts: List[str] = []
    for planned in plan.get("glyphs") or []:
        if not isinstance(planned, dict):
            continue
        fid = str(planned.get("feature_id") or "")
        geometry = geo_by_fid.get(fid)
        position = planned.get("position")
        if not isinstance(geometry, dict) or \
                not isinstance(position, (list, tuple)) or len(position) < 2:
            continue
        try:
            lon_p, lat_p = float(position[0]), float(position[1])
            cx, cy = (float(v) for v in project([lon_p, lat_p]))
        except (TypeError, ValueError, IndexError):
            continue

        g_attrs = [
            'data-diagram-symbol="1"',
            f'data-kind="{_escape_svg_attr(kind)}"',
            f'data-feature-id="{_escape_svg_attr(fid)}"',
            f'data-priority-rank="{_diagram_count(planned.get("priority_rank"))}"',
        ]
        if planned.get("leader_line"):
            g_attrs.append('data-leader-line="true"')
        body: List[str] = []
        # 引线（位移超阈值）：细线从绘制位置回指真实锚点（读者必须知道
        # 符号被挪过 —— layout plan 的 leader_line 事实，逐字消费）。
        if planned.get("leader_line"):
            anchor = planned.get("anchor")
            if isinstance(anchor, (list, tuple)) and len(anchor) >= 2:
                try:
                    ax, ay = (float(v) for v in project(
                        [float(anchor[0]), float(anchor[1])]))
                    body.append(
                        f'<line x1="{_fmt_num(cx)}" y1="{_fmt_num(cy)}" '
                        f'x2="{_fmt_num(ax)}" y2="{_fmt_num(ay)}" '
                        f'stroke="#475569" stroke-width="{_fmt_num(dpi_scale)}" />'
                    )
                except (TypeError, ValueError):
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

        g_kind = str(geometry.get("kind"))
        if g_kind in ("composition_pie", "composition_donut"):
            radius = _safe_float(geometry.get("radius_px"), 0.0) * dpi_scale
            inner = _safe_float(geometry.get("inner_radius_px"), 0.0) * dpi_scale
            g_attrs.append(
                f'data-radius-px="{_diagram_oracle_num(geometry.get("radius_px"))}"')
            g_attrs.append(
                f'data-zero-slices="{_diagram_count(geometry.get("zero_slices"))}"')
            for sl in geometry.get("slices") or []:
                if not isinstance(sl, dict):
                    continue
                start = _safe_float(sl.get("start_angle_deg"), 0.0)
                end = _safe_float(sl.get("end_angle_deg"), 0.0)
                # 零角扇区不绘制（share=0；会计已在 data-zero-slices）。
                if end - start <= 0.0:
                    continue
                d = (
                    _diagram_donut_slice_path(cx, cy, radius, inner, start, end)
                    if g_kind == "composition_donut"
                    else _diagram_slice_path(cx, cy, radius, start, end)
                )
                if not d:
                    continue
                cat = str(sl.get("category") or "")
                body.append(
                    f'<path d="{d}" fill="{_escape_svg_attr(_slot_color(cat))}" '
                    f'data-category="{_escape_svg_attr(cat)}" '
                    f'data-value="{_diagram_oracle_num(sl.get("value"))}" />'
                )
        elif g_kind == "series_bars":
            g_attrs.append(
                f'data-zero-values="{_diagram_count(geometry.get("zero_values"))}"')
            for seg in geometry.get("segments") or []:
                if not isinstance(seg, dict):
                    continue
                x0 = _safe_float(seg.get("x0"), 0.0)
                x1 = _safe_float(seg.get("x1"), 0.0)
                y0 = _safe_float(seg.get("y0"), 0.0)
                y1 = _safe_float(seg.get("y1"), 0.0)
                # 零值段零长度不绘制（会计在 data-zero-values）；glyph-local
                # y 轴向上 → SVG y-down：rect y = cy − y1·s（基线 y=0 翻折）。
                if x1 - x0 <= 0.0 or y1 - y0 <= 0.0:
                    continue
                cat = str(seg.get("category") or "")
                body.append(
                    f'<rect x="{_fmt_num(cx + x0 * dpi_scale)}" '
                    f'y="{_fmt_num(cy - y1 * dpi_scale)}" '
                    f'width="{_fmt_num((x1 - x0) * dpi_scale)}" '
                    f'height="{_fmt_num((y1 - y0) * dpi_scale)}" '
                    f'fill="{_escape_svg_attr(_slot_color(cat))}" '
                    f'data-category="{_escape_svg_attr(cat)}" '
                    f'data-value="{_diagram_oracle_num(seg.get("value"))}" />'
                )
        elif g_kind == "segmented_proportional":
            g_attrs.append(
                f'data-zero-segments="{_diagram_count(geometry.get("zero_segments"))}"')
            for seg in geometry.get("segments") or []:
                if not isinstance(seg, dict):
                    continue
                r_seg = _safe_float(seg.get("radius_px"), 0.0) * dpi_scale
                start = _safe_float(seg.get("start_angle_deg"), 0.0)
                end = _safe_float(seg.get("end_angle_deg"), 0.0)
                # 零值 → 半径 0（不可见；会计在 data-zero-segments）。
                if r_seg <= 0.0 or end - start <= 0.0:
                    continue
                d = _diagram_slice_path(cx, cy, r_seg, start, end)
                if not d:
                    continue
                cat = str(seg.get("category") or "")
                body.append(
                    f'<path d="{d}" fill="{_escape_svg_attr(_slot_color(cat))}" '
                    f'data-category="{_escape_svg_attr(cat)}" '
                    f'data-value="{_diagram_oracle_num(seg.get("value"))}" />'
                )

        parts.append(f'<g {" ".join(g_attrs)}>\n' + "".join(body) + "</g>\n")

    layer_attrs = (
        '<g data-diagram-symbol-layer="1"'
        f' data-kind="{_escape_svg_attr(kind)}"'
        f' data-placed="{_diagram_count(evidence.get("placed"))}"'
        f' data-omitted-collision="{_diagram_count(evidence.get("omitted_collision"))}"'
        f' data-omitted-budget="{_diagram_count(evidence.get("omitted_budget"))}"'
        f' data-omitted-small="{_diagram_count(evidence.get("omitted_small"))}"'
        f' data-blocked="{_diagram_count(evidence.get("blocked"))}"'
        f' data-layout-digest="{_escape_svg_attr(str(plan.get("digest") or ""))}"'
        '>\n'
    )
    return layer_attrs + "".join(parts) + "</g>\n"


def compile_mapspec_to_svg(
    mapspec: dict[str, object],
    target_dpi: int = 300,
    width: int = 1200,
    height: int = 800,
    padding: int = 40,
) -> str:
    """兼容入口：签名与 str 返回与 W4 之前逐字节一致。"""
    return compile_mapspec_to_svg_detailed(
        mapspec, target_dpi=target_dpi, width=width, height=height,
        padding=padding,
    ).svg


def compile_mapspec_to_svg_detailed(
    mapspec: dict[str, object],
    target_dpi: int = 300,
    width: int = 1200,
    height: int = 800,
    padding: int = 40,
    max_features: Any = None,
    timeout_ms: Any = None,
    include_chrome: bool = False,
    bounds: Any = None,
    max_labels: Any = None,
    raster_bindings: Any = None,
    print_layout: Any = None,
    paper_mm: Any = None,
    page_id: str = "",
    atlas_page: Any = None,
    symbol_assets: Any = None,
) -> SvgCompilation:
    """G26：``raster_bindings``（layer_id → 冻结绑定 dict）在场时，数值
    栅格层按冻结表达以地理对齐 data-URI 窗口嵌入（图层顺序保持）；缺席
    时 numeric_raster 源诚实披露 ``layer_ref_unavailable``（不再静默丢层）。
    其余参数语义不变。

    G34 additive：``print_layout`` 在场时，作者的毫米组件框 / 字体 / 文本行
    / 图例排版 / 地图槽 fit 进入**真实绘制面**（``_render_authored_chrome``
    与 ``project()``）；``paper_mm`` / ``page_id`` / ``atlas_page`` 只用于
    页级覆写与回执。四者全缺席时原签名与原输出逐字节不变。

    G40 additive：``symbol_assets``（content_digest → SymbolAssetDocument
    model_dump dict）在场时，携带 ``symbol_asset`` 绑定块的图层按规范化
    资产绘制（点符号 defs/use + 变换障碍；面纹理 pattern；类别映射 typed
    匹配）。缺席/缺 digest → ``symbol_asset_unavailable`` 诊断 + 不画
    （绝不默认圆伪装，S23）。参数恒缺席时原输出逐字节不变。
    """
    cap, timeout_ms_val = _resolve_export_thresholds(
        mapspec, max_features, timeout_ms)
    # W6/MINOR-8：标签预算解析——显式入参 > spec labels.maxLabels > 默认；
    # 均被 MAX_LABELS_PER_EXPORT 封顶（防 spec 放大预算）。
    try:
        _labels_budget = int(max_labels)
    except (ValueError, TypeError, OverflowError):
        _labels_budget = None
    _layout_for_labels = mapspec.get("layout") if isinstance(mapspec, dict) else None
    if _labels_budget is None and isinstance(_layout_for_labels, dict):
        _lc = _layout_for_labels.get("labels")
        if isinstance(_lc, dict):
            try:
                _labels_budget = int(_lc.get("maxLabels"))
            except (ValueError, TypeError, OverflowError):
                _labels_budget = None
    if _labels_budget is None:
        _labels_budget = _MAX_LABELS_PER_EXPORT
    _labels_budget = min(max(0, _labels_budget), _MAX_LABELS_PER_EXPORT)
    timeout_s = timeout_ms_val / 1000.0
    start_mono = _time.monotonic()
    diagnostics: List[dict[str, object]] = []
    # 方向 5（C6）：导出 = 固定 zoom 的一次裁决（spec.view.zoom authored；
    # 前端孪生 options.zoom??view.zoom 同口径 —— 缺省 8）。
    _export_zoom = export_zoom_of_mapspec(mapspec if isinstance(mapspec, dict) else {})
    # #1726 项 2：导出 zoom 进 ContextVar —— paint 表达式求值器
    # （_resolve_paint_value）按同一 zoom 求值，与 TS 孪生
    # ``activeExportZoom`` 的 set/restore 语义同款（并发导出互不污染）。
    _zoom_token = ACTIVE_EXPORT_ZOOM.set(_export_zoom)
    feature_count = 0
    truncated_features = False
    timed_out = False
    _layer_render_failures: List[str] = []

    # W6：确定性标签碰撞模式（spec.layout.labels.collision == "deterministic"，
    # v1.1 additive）。缺省关闭 —— legacy 路径 byte-stable。
    _layout_cfg = mapspec.get("layout") if isinstance(mapspec, dict) else None
    _labels_cfg = _layout_cfg.get("labels") if isinstance(_layout_cfg, dict) else None
    collision_mode = isinstance(_labels_cfg, dict) and _labels_cfg.get("collision") == "deterministic"
    # G34 纸面路径固定使用 vendored 字体；只有 opt-in print_layout 才启用实测
    # 标签度量，legacy 导出继续走冻结的 estimate golden。
    _measured_font_profile = get_bundled_font_profile() if print_layout else None
    # G16（v2.1 additive）：geometry_v1 = 带身份线/面边界/circle/禁入面/
    # 页面组件障碍 + 公平预算交错 + 自身墨迹豁免；缺省 circles_legacy
    # 行为逐字节不变（新规则只在显式声明下生效）。
    _obstacle_policy = (
        _labels_cfg.get("obstaclePolicy") if isinstance(_labels_cfg, dict) else None
    )
    geometry_v1 = collision_mode and _obstacle_policy == "geometry_v1"
    _authoring_seen_fids: Dict[str, set] = {}  # layer_id → 命中覆写的 fid 集
    _segment_obstacle_groups: List[List[_ObstacleBox]] = []  # 图层级（绘制序）
    _circle_obstacles_v1: List[_ObstacleBox] = []
    label_requests: List[dict[str, object]] = []
    # W2.1（ADR-0283 D3）：点符号图元障碍盒（circle 层；AABB，中心即锚点，
    # 边长 = 2×(radius + stroke/2)）。每层采样前 _MAX_OBSTACLES_PER_LAYER
    # 个点（资源包络，与求解侧 MAX_OBSTACLES_PER_SOLVE 同值）；求解器侧
    # 再做全局截断并在 stats 记 obstacles_truncated。line/polygon 图元障碍
    # 为后续波次（接线面：line 需逐段 AABB 采样，先只接 circle）。
    # Circle obstacles include the label's own point across layers. All
    # candidates must avoid visible ink; exhaustion is disclosed suppression.
    glyph_obstacles: List[Tuple[float, float, float, float]] = []
    # G26：数值栅格嵌入回执（绑定在场时逐层填充；见 _embed_numeric_raster_window）
    raster_placements: List[dict[str, object]] = []

    # ── G40：规范化符号资产消费面（纯函数；缺 digest 诚实披露不伪装）──
    _symasset_docs: dict[str, object] = {}
    if isinstance(symbol_assets, dict) and symbol_assets:
        from app.lib.cartography.symbol_asset import SymbolAssetDocument
        for _sa_digest, _sa_doc in symbol_assets.items():
            if isinstance(_sa_doc, SymbolAssetDocument):
                _symasset_docs[str(_sa_digest)] = _sa_doc
            elif isinstance(_sa_doc, dict):
                try:
                    _symasset_docs[str(_sa_digest)] = \
                        SymbolAssetDocument.model_validate(_sa_doc)
                except Exception:  # noqa: BLE001 - 损坏文档不进绘制面
                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    _symasset_defs: Dict[str, str] = {}       # defs_id → 片段（去重，S25）
    _symasset_def_seq = 0                     # defs 硬帽内单调命名
    _MAX_SYMASSET_DEFS = 128

    def _symasset_doc_for(digest: Any) -> Optional[Any]:
        doc = _symasset_docs.get(str(digest or ""))
        if doc is not None and str(getattr(doc, "content_digest", "")) == str(digest):
            return doc
        return None

    def _symasset_defs_id(doc: Any, params: dict[str, object]) -> Optional[str]:
        """点符号 defs 注册（同 digest+params 去重；超帽 None=不画+诊断）。"""
        nonlocal _symasset_def_seq
        from app.lib.cartography.symbol_asset import params_digest as _pd
        defs_id = f"cartoasset-{str(doc.content_digest)[7:19]}-{_pd(doc.kind, params)}"
        if defs_id in _symasset_defs:
            return defs_id
        if len(_symasset_defs) >= _MAX_SYMASSET_DEFS:
            return None
        from app.lib.cartography.symbol_asset_svg import point_symbol_def
        color = params.get("color")
        _symasset_defs[defs_id] = point_symbol_def(
            defs_id, doc, color_override=str(color) if color else None)
        _symasset_def_seq += 1
        return defs_id

    def _symasset_pattern_id(doc: Any, params: dict[str, object]) -> Optional[str]:
        """面纹理 pattern 注册（同 digest+params 去重；超帽 None=不画+诊断）。"""
        nonlocal _symasset_def_seq
        from app.lib.cartography.symbol_asset import params_digest as _pd
        pat_id = f"cartoap-{str(doc.content_digest)[7:19]}-{_pd(doc.kind, params)}"
        if pat_id in _symasset_defs:
            return pat_id
        if len(_symasset_defs) >= _MAX_SYMASSET_DEFS:
            return None
        from app.lib.cartography.symbol_asset_svg import texture_pattern_def
        _symasset_defs[pat_id] = texture_pattern_def(
            pat_id, doc, params, dpi_scale=dpi_scale)
        _symasset_def_seq += 1
        return pat_id

    def _symasset_for_feature(
        binding: dict[str, object], props: dict[str, object],
    ) -> Optional[Tuple[Any, dict[str, object]]]:
        """要素级绑定解析（类别映射 typed 匹配；S02 不字符串化并类）。

        返回 (doc, params)；不可解析（缺 digest/类别不匹配且无 other）时
        返回 None —— 调用方发诊断并跳过该要素（不画默认圆伪装）。
        """
        cb = binding.get("category_binding")
        main_doc = _symasset_doc_for(binding.get("content_digest"))
        main_params = dict(binding.get("params") or {})
        if not isinstance(cb, dict):
            return (main_doc, main_params) if main_doc is not None else None
        field = str(cb.get("field") or "")
        raw = props.get(field) if field else None
        key_type = str(cb.get("key_type") or "string")
        # typed 规范化：值与声明型不符 → 不并入任何数值/字符串近邻类别。
        norm_key: Any = None
        if key_type == "number":
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                norm_key = None if raw is None else _sentinel_mismatch
            else:
                norm_key = float(raw)
        elif key_type == "bool":
            norm_key = raw if isinstance(raw, bool) else (
                None if raw is None else _sentinel_mismatch)
        else:
            norm_key = raw if isinstance(raw, str) else (
                None if raw is None else _sentinel_mismatch)
        if norm_key is _sentinel_mismatch:
            # 型不匹配（如 key_type=number 而属性是 "1"）→ 显式走 other 规则
            norm_key = None
        if norm_key is not None:
            for rule in cb.get("map") or []:
                if not isinstance(rule, dict):
                    continue
                rk = rule.get("key")
                if key_type == "number":
                    matched = (not isinstance(rk, bool)
                               and isinstance(rk, (int, float))
                               and float(rk) == norm_key)
                else:
                    matched = rk == norm_key
                if matched:
                    doc = _symasset_doc_for(rule.get("content_digest"))
                    if doc is None:
                        return None
                    return doc, dict(rule.get("params") or main_params)
        # 未匹配 / 缺字段 → other 规则（显式声明；缺省 keep_current=主绑定）
        if str(cb.get("other_mode") or "keep_current") == "fallback_asset":
            doc = _symasset_doc_for(cb.get("other_content_digest"))
            if doc is None:
                return None
            return doc, dict(cb.get("other_params") or main_params)
        return (main_doc, main_params) if main_doc is not None else None

    def _emit_diag(code: str, detail: str = "", layer_id: Any = None,
                   component_id: Any = None) -> None:
        """按权威词表发射诊断（封顶防 DoS；未知码由工厂拒绝为 None）。"""
        if len(diagnostics) >= _MAX_DIAGNOSTICS_PER_EXPORT:
            return
        d = _render_diagnostic(
            code,
            detail=detail,
            layer_id=str(layer_id) if layer_id is not None else None,
            component_id=str(component_id) if component_id else None,
        )
        if d is not None:
            diagnostics.append(d.to_dict())

    try:
        if not isinstance(mapspec, dict):
            mapspec = {}

        # G3D05（ADR-0275）：矢量孪生无法保留三维透视模型 —— mode!=2d
        # 必发结构化降级收据（不冒充可编辑 3D 矢量；2d 语义零噪音）。
        _scene = mapspec.get("scene")
        if isinstance(_scene, dict) and _scene.get("mode") in ("3d", "2.5d"):
            _emit_diag("svg_3d_perspective_degrade",
                       detail=str(_scene.get("mode")))

        try:
            target_dpi_val = float(target_dpi)
            if not _math.isfinite(target_dpi_val) or target_dpi_val <= 0:
                target_dpi_val = 300.0
        except (ValueError, TypeError, OverflowError):
            target_dpi_val = 300.0
        target_dpi_val = min(target_dpi_val, 600.0)
        dpi_scale = target_dpi_val / 72.0

        try:
            width_val = int(width) if _math.isfinite(float(width)) and width > 0 else 1200
        except (ValueError, TypeError, OverflowError):
            width_val = 1200

        try:
            height_val = int(height) if _math.isfinite(float(height)) and height > 0 else 800
        except (ValueError, TypeError, OverflowError):
            height_val = 800

        try:
            padding_val = int(padding) if _math.isfinite(float(padding)) and padding >= 0 else 40
        except (ValueError, TypeError, OverflowError):
            padding_val = 40

        width_val, height_val = min(width_val, 16384), min(height_val, 16384)
        padding_val = min(padding_val, width_val // 2, height_val // 2)
        scaled_width = width_val * dpi_scale
        scaled_height = height_val * dpi_scale
        scaled_padding = padding_val * dpi_scale

        sources = mapspec.get("sources", {})
        rendered_source_ids = list(dict.fromkeys(
            layer.get("source") for layer in _svg_layers(mapspec.get("layers", []))
            if isinstance(layer, dict) and layer.get("visible") is not False
            and (layer.get("layout") if isinstance(layer.get("layout"), dict) else {}).get("visibility") != "none"
            and export_adjudicate_layer(layer, _export_zoom) in ("render", "render_heatmap")
        ))
        (min_x, min_y, max_x, max_y), bounds_truncated, bounds_timeout = bounded_source_bounds(
            sources, rendered_source_ids, _source_geojson, valid_geographic_coordinates,
            max_features=cap, deadline=start_mono + timeout_s)
        if bounds_truncated:
            truncated_features = True
        if bounds_timeout:
            timed_out = True
            _emit_diag("export_timeout_partial", detail="extent discovery deadline")

        if (
            not _math.isfinite(min_x)
            or not _math.isfinite(max_x)
            or not _math.isfinite(min_y)
            or not _math.isfinite(max_y)
            or max_x < min_x
            or max_y < min_y
        ):
            min_x, max_x = -180.0, 180.0
            min_y, max_y = -80.0, 80.0

        # P3：零宽/退化视图（单点要素 + 栅格 DEM 的合成文档）会让晕渲
        # 窗口渲染 typed 失败（0 宽画布）。合并首个声明了有效 bounds 的
        # raster-dem 源（MapSpec 源级 bounds 证据）—— 只在退化时兜底且
        # **仅 raster-dem**：numeric_raster 的退化视图语义由既有测试锁定
        # （窗口失败诚实披露，见 test_window_failure_disclosed_*），不得
        # 改变；非退化视图字节不变。
        if max_x <= min_x or max_y <= min_y:
            for _sid in rendered_source_ids:
                _sb_src = sources.get(_sid) if isinstance(sources, dict) else None
                if not isinstance(_sb_src, dict) \
                        or str(_sb_src.get("type") or "") != "raster-dem":
                    continue
                _sb = _sb_src.get("bounds")
                if not isinstance(_sb, (list, tuple)) or len(_sb) != 4:
                    continue
                try:
                    _sb_vals = [float(v) for v in _sb]
                except (TypeError, ValueError, OverflowError):
                    continue
                if all(_math.isfinite(v) for v in _sb_vals) \
                        and _sb_vals[2] > _sb_vals[0] and _sb_vals[3] > _sb_vals[1]:
                    min_x, min_y = _sb_vals[0], _sb_vals[1]
                    max_x, max_y = _sb_vals[2], _sb_vals[3]
                    break

        # W9：显式 bounds（frame extent/view 覆写；publication 帧几何）。
        # additive —— 缺省 None 保持自动范围语义不变。
        if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
            try:
                _b = [float(v) for v in bounds]
                if all(_math.isfinite(v) for v in _b) and _b[2] > _b[0] and _b[3] > _b[1]:
                    min_x, min_y, max_x, max_y = _b[0], _b[1], _b[2], _b[3]
            except (ValueError, TypeError, OverflowError):
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

        geo_bounds = [min_x, min_y, max_x, max_y]

        # ── G34 opt-in：作者计划 → 真实绘制计划（仅此处建立一次）──────
        _g34_draw: Optional[dict[str, object]] = None
        _g34_map: Optional[dict[str, object]] = None
        if isinstance(print_layout, dict) and print_layout:
            from app.lib.cartography.print_layout_schema import parse_print_layout
            from app.services.print_layout_authoring.compile import (
                build_draw_plan, build_map_projection, serializable_receipt,
            )

            _raw_plan = print_layout
            _parsed = parse_print_layout(_raw_plan, strict=True)
            _g34_draw = build_draw_plan(
                mapspec, _parsed.model_dump(mode="json", exclude_none=True),
                target_dpi=target_dpi_val, geo_bounds=geo_bounds,
                page_id=page_id, paper_mm=paper_mm, atlas_page=atlas_page,
                symbol_assets=_symasset_docs or None,
            )
            _g34_map = build_map_projection(
                geo_bounds, _g34_draw["map_rect"], _g34_draw["map_fit"])
            _g34_draw["_receipt"] = serializable_receipt(_g34_draw)
            for _d in _g34_draw.get("diagnostics") or []:
                _emit_diag(str(_d.get("code") or "print_layout_diagnostic"),
                           detail=str(_d.get("component_id") or ""))

        range_x = (max_x - min_x) if (_math.isfinite(max_x - min_x) and (max_x - min_x) > 0) else 1.0
        range_y = (max_y - min_y) if (_math.isfinite(max_y - min_y) and (max_y - min_y) > 0) else 1.0

        merc_min_y = _merc_y(min_y)
        merc_max_y = _merc_y(max_y)
        range_merc_y = (merc_max_y - merc_min_y) if (_math.isfinite(merc_max_y - merc_min_y) and (merc_max_y - merc_min_y) > 0) else 1.0

        def project(coord: Any) -> Tuple[str, str]:
            try:
                if not isinstance(coord, (list, tuple)) or len(coord) < 2:
                    lon, lat = 0.0, 0.0
                else:
                    lon = float(coord[0]) if _math.isfinite(float(coord[0])) else 0.0
                    lat = float(coord[1]) if _math.isfinite(float(coord[1])) else 0.0
            except (ValueError, TypeError, OverflowError):
                lon, lat = 0.0, 0.0

            if _g34_map is not None:
                # G34：地图槽等比映射（经度与墨卡托 Y 共用同一 scale，
                # contain/crop 都不做非等比拉伸；有效范围由回执披露）。
                px = _g34_map["x"](lon)
                py = _g34_map["y"](lat)
                if not _math.isfinite(px):
                    px = 0.0
                if not _math.isfinite(py):
                    py = 0.0
                return _fmt_num(px), _fmt_num(py)

            w_span = scaled_width - scaled_padding * 2
            h_span = scaled_height - scaled_padding * 2

            px = scaled_padding + ((lon - min_x) / range_x) * w_span
            norm_y = (_merc_y(lat) - merc_min_y) / range_merc_y
            py = scaled_height - scaled_padding - norm_y * h_span

            if not _math.isfinite(px):
                px = 0.0
            if not _math.isfinite(py):
                py = 0.0

            return _fmt_num(px), _fmt_num(py)

        elements_svg = ""

        # W2.2（ADR-0283 D3）：显式标注字段缺失守卫 —— 内联源字段集
        # （前 1000 要素属性键并集，确定性）为证据；ref/瓦片源不可评估
        # → 诚实跳过。显式字段缺失时不以其他字段替代，守卫
        # 补的是"缺失必须披露"。
        _guard_fields_cache: Dict[str, Optional[Set[str]]] = {}

        def _source_fields_for_guard(source_id: str) -> Optional[Set[str]]:
            if source_id not in _guard_fields_cache:
                _src_entry = (
                    sources.get(source_id) if isinstance(sources, dict) else None
                )
                _guard_fields_cache[source_id] = (
                    _inline_source_field_set(_source_geojson(_src_entry))
                    if isinstance(_src_entry, dict) else None
                )
            return _guard_fields_cache[source_id]

        for _guard_finding in _check_label_fields(mapspec, _source_fields_for_guard):
            _emit_diag(
                "label_field_missing",
                detail=(
                    f"layer={_guard_finding['layer_id']} "
                    f"field={_guard_finding['field']}"
                ),
                layer_id=_guard_finding["layer_id"],
            )

        # G26：数值栅格出版窗口嵌入（与矢量层同一投影闭包 —— proj_x 线性
        # lon、proj_y 线性 merc-y，对画布像素网格为 EPSG:3857 仿射；窗口
        # 渲染器据此重投影，放置矩形与矢量要素逐像素同口径）。
        def _canvas_x(lon: float) -> float:
            if _g34_map is not None:
                return _g34_map["x"](lon)
            return scaled_padding + ((lon - min_x) / range_x) * (
                scaled_width - scaled_padding * 2)

        def _canvas_y(lat: float) -> float:
            if _g34_map is not None:
                return _g34_map["y"](lat)
            norm_y = (_merc_y(lat) - merc_min_y) / range_merc_y
            return scaled_height - scaled_padding - norm_y * (
                scaled_height - scaled_padding * 2)

        # G34：栅格窗口的画布钳制边界 = 地图槽矩形；legacy = 整幅画布。
        _g34_clip = (_g34_draw or {}).get("map_rect") if _g34_draw else None
        _clip_x0 = float(_g34_clip["x"]) if _g34_clip else 0.0
        _clip_y0 = float(_g34_clip["y"]) if _g34_clip else 0.0
        _clip_x1 = (_clip_x0 + float(_g34_clip["width"])) if _g34_clip else float(scaled_width)
        _clip_y1 = (_clip_y0 + float(_g34_clip["height"])) if _g34_clip else float(scaled_height)

        def _embed_numeric_raster_window(layer: dict[str, object],
                                         binding: dict[str, object],
                                         opacity_attr: str) -> str:
            import base64 as _b64
            from app.services.raster_authoring.publication_window import (
                render_publication_window,
            )

            lid = str(layer.get("id") or "")
            # P3：mode 分派 —— hillshade 绑定走 Horn 晕渲窗口渲染（分析侧
            # 同组合），成功诊断码按 mode 分派（三码互斥的 embedded 面）。
            _is_hillshade = str(binding.get("mode") or "") == "hillshade"
            _embedded_code = ("hillshade_embedded_frozen_window" if _is_hillshade
                              else "raster_window_embedded")
            # 目标网格分辨率 = 声明覆盖矩形（缺省=整个视图）在画布上的像素
            # 尺寸；实际覆盖以渲染结果为准（部分相交 → 只盖交集）。
            decl = binding.get("source_bounds")
            try:
                bw = max(min_x, float(decl[0])) if isinstance(decl, list) and len(decl) == 4 else min_x
                bs = max(min_y, float(decl[1])) if isinstance(decl, list) and len(decl) == 4 else min_y
                be = min(max_x, float(decl[2])) if isinstance(decl, list) and len(decl) == 4 else max_x
                bn = min(max_y, float(decl[3])) if isinstance(decl, list) and len(decl) == 4 else max_y
            except (TypeError, ValueError):
                bw, bs, be, bn = min_x, min_y, max_x, max_y
            out_w = max(1, int(round(_canvas_x(be) - _canvas_x(bw))))
            out_h = max(1, int(round(_canvas_y(bs) - _canvas_y(bn))))
            if _is_hillshade:
                from app.services.raster_authoring.publication_hillshade import (
                    render_hillshade_publication_window,
                )

                res = render_hillshade_publication_window(
                    str(binding.get("path") or ""),
                    tuple(binding.get("stat_key") or (0, 0)),
                    [min_x, min_y, max_x, max_y], out_w, out_h,
                    cell_size=float(binding.get("cell_size") or 0.0),
                    azimuth=float(binding.get("azimuth") or 315.0),
                    altitude=float(binding.get("altitude") or 45.0),
                )
            else:
                res = render_publication_window(
                    str(binding.get("path") or ""), tuple(binding.get("stat_key") or (0, 0)),
                    binding.get("spec") or {},
                    [min_x, min_y, max_x, max_y], out_w, out_h,
                )
            if res.overlap == "none":
                _emit_diag(
                    "raster_window_no_overlap",
                    detail=f"layer={lid} view=({min_x:.4f},{min_y:.4f},"
                           f"{max_x:.4f},{max_y:.4f})",
                    layer_id=lid,
                )
                raster_placements.append({
                    "layer_id": lid, "style_id": binding.get("style_id"),
                    "data_revision": binding.get("data_revision"),
                    "overlap": "none", "x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0,
                    "bounds_wsen": None, "width": res.width, "height": res.height,
                    "notes": list(res.notes), "embedded": False,
                })
                return ""
            # 放置矩形 = 实际覆盖范围经同一投影闭包（clamp 到画布）。
            aw, as_, ae, an = res.bounds_wsen
            x0 = max(_canvas_x(aw), _clip_x0)
            x1 = min(_canvas_x(ae), _clip_x1)
            y0 = max(_canvas_y(an), _clip_y0)
            y1 = min(_canvas_y(as_), _clip_y1)
            if (x1 - x0) < 0.5 or (y1 - y0) < 0.5:
                if _is_hillshade:
                    # P3（review C P2-1）：晕渲画布覆盖退化 → 按 D4 矩阵发
                    # hillshade 专码 + 窗口失败标记（omission reason 收窄为
                    # hillshade_not_vectorizable，词表外码不出现在晕渲层）。
                    _emit_diag(
                        "hillshade_not_vectorizable",
                        detail=f"layer={lid} coverage degenerate in canvas",
                        layer_id=lid,
                    )
                    _emit_diag(
                        "layer_ref_unavailable",
                        detail="hillshade_window_failed:DEGENERATE_COVERAGE",
                        layer_id=lid,
                    )
                else:
                    _emit_diag(
                        "raster_window_no_overlap",
                        detail=f"layer={lid} coverage degenerate in canvas",
                        layer_id=lid,
                    )
                return ""
            degraded = []
            if res.truncated:
                degraded.append("resolution_capped")
            if res.overlap == "partial":
                degraded.append("partial_coverage")
            if res.all_nodata:
                degraded.append("all_nodata")
            if res.constant:
                degraded.append("constant_stretch")
            degraded.extend(n for n in res.notes if n not in degraded)
            if degraded:
                _emit_diag(
                    "raster_window_degraded",
                    detail=f"layer={lid} " + ",".join(degraded[:6]),
                    layer_id=lid,
                )
            uri = "data:image/png;base64," + _b64.b64encode(res.png_bytes).decode("ascii")
            fragment = (
                f'<image x="{_fmt_num(x0)}" y="{_fmt_num(y0)}" '
                f'width="{_fmt_num(x1 - x0)}" height="{_fmt_num(y1 - y0)}" '
                f'href="{uri}" opacity="{opacity_attr}" '
                f'data-g26-raster="{_escape_svg_attr(lid)}" '
                f'data-g26-style="{_escape_svg_attr(str(binding.get("style_id") or ""))}" '
                f'preserveAspectRatio="none" />\n'
            )
            _emit_diag(
                _embedded_code,
                detail=f"layer={lid} style={str(binding.get('style_id'))[:16]} "
                       f"grid={res.width}x{res.height} "
                       f"bounds=({aw:.4f},{as_:.4f},{ae:.4f},{an:.4f})",
                layer_id=lid,
            )
            raster_placements.append({
                "layer_id": lid,
                "style_id": binding.get("style_id"),
                "data_revision": binding.get("data_revision"),
                "overlap": res.overlap,
                "x": round(x0, 2), "y": round(y0, 2),
                "w": round(x1 - x0, 2), "h": round(y1 - y0, 2),
                "bounds_wsen": [round(v, 6) for v in res.bounds_wsen],
                "width": res.width, "height": res.height,
                "notes": list(res.notes),
                "truncated": res.truncated,
                "embedded": True,
            })
            return fragment

        layers = mapspec.get("layers", [])
        if isinstance(layers, list):
            from app.lib.cancellation import (
                OperationCancelled as _OperationCancelled,
                checkpoint as _cancel_checkpoint,
            )

            for layer in _svg_layers(layers):
                # P3：协作式取消检查点（逐层；无 token 时零开销）。窗口
                # 渲染/编码是本链最重的同步段 —— 检查点放在层粒度。
                _cancel_checkpoint()
                if not isinstance(layer, dict):
                    continue
                # W2.1：本层图元障碍采样计数（每层最多取前 200 个点符号）
                _layer_glyph_obs_n = 0

                # W4 可见性语义（与 MapLibre 一致）：layout.visibility=="none"
                # 或顶层 visible:False 的图层不进导出产物。sources 不动
                # （范围计算仍读全量 sources，保持既有输出不变）。
                _layer_layout = (
                    layer.get("layout") if isinstance(layer.get("layout"), dict) else {}
                )
                if _layer_layout.get("visibility") == "none" or layer.get("visible") is False:
                    continue

                # 方向 5（C6）：结构 zoom 门 / 表达窗口在导出 zoom 处裁决
                # （与前端孪生 mapspec-to-svg.ts 同一语义 —— 门外的层不进
                # 导出件 + 诊断留痕，导出不再复活 live 被门掉的层）。
                _adjudication = export_adjudicate_layer(layer, _export_zoom)
                if _adjudication == "hidden":
                    _emit_diag(
                        "layer_representation_hidden",
                        detail=f"zoom={_export_zoom}",
                        layer_id=layer.get("id"),
                    )
                    continue
                if _adjudication == "gated":
                    _emit_diag(
                        "layer_gated_by_zoom",
                        detail=f"zoom={_export_zoom}",
                        layer_id=layer.get("id"),
                    )
                    continue
                if _adjudication == "render_heatmap":
                    layer = dict(layer)
                    layer["type"] = "heatmap"

                # W4 阈值执行：逐图层协作式超时检查（预算耗尽即停止添加要素，
                # 产物以 export_timeout_partial 诊断诚实标注为部分产物）。
                if not timed_out and (_time.monotonic() - start_mono) >= timeout_s:
                    timed_out = True
                    _emit_diag(
                        "export_timeout_partial",
                        detail=f"elapsed>={int(timeout_ms_val)}ms",
                        layer_id=layer.get("id"),
                    )
                if timed_out:
                    break

                _lid = layer.get("id")
                _lid = str(_lid) if _lid is not None else None
                _layer_type = layer.get("type", "circle")
                # G16：本层 authoring 覆写索引（featureId → override dict）
                # + 源 content_revision（stale 判定）。无 authoring → 空。
                _label_cfg_map = layer.get("label")
                _authoring_by_fid: Dict[str, dict[str, object]] = {}
                if isinstance(_label_cfg_map, dict):
                    _authoring_cfg = _label_cfg_map.get("authoring")
                    if isinstance(_authoring_cfg, dict):
                        for _ov in _authoring_cfg.get("overrides") or []:
                            if isinstance(_ov, dict) and isinstance(_ov.get("featureId"), str):
                                _authoring_by_fid[_ov["featureId"]] = _ov
                _source_rev_now: Optional[float] = None
                _src_layer = sources.get(layer.get("source")) if isinstance(sources, dict) else None
                if isinstance(_src_layer, dict):
                    _rev_raw = _src_layer.get("content_revision")
                    if isinstance(_rev_raw, (int, float)) and not isinstance(_rev_raw, bool):
                        _source_rev_now = float(_rev_raw)


                # AC-06：background 无源层（spec 契约 source:"" 哨兵）—— 全画布
                # 底色矩形，不再被下方 `not src` 短路静默丢弃（与前端孪生同字节；
                # 缺省色取 MapLibre 文档默认 #000000）。
                if _layer_type == "background":
                    _bg_paint = layer.get("paint", {})
                    if not isinstance(_bg_paint, dict):
                        _bg_paint = {}
                    _bg_color = _escape_svg_attr(_resolve_paint_value(
                        _bg_paint.get("background-color") or _bg_paint.get("color"), None, "#000000"))
                    _bg_opacity = _escape_svg_attr(_fmt_num(_safe_float(
                        _resolve_paint_value(
                            _bg_paint.get("background-opacity") or _bg_paint.get("opacity"), None, 1.0), 1.0)))
                    elements_svg += (
                        f'<rect x="0" y="0" width="{_fmt_num(scaled_width)}" '
                        f'height="{_fmt_num(scaled_height)}" '
                        f'fill="{_bg_color}" fill-opacity="{_bg_opacity}" />\n'
                    )
                    continue

                # AC-06/P3：hillshade（raster-dem 地形晕渲）。绑定三态：
                # mode=hillshade → 预渲染 Horn 晕渲以地理对齐冻结栅格窗口
                # 嵌入（同一图层顺序 —— G26 数值栅格同管线）；mode=
                # hillshade-unavailable（哨兵，冻结面注入）→ 按精确披露码
                # 结构化披露（dem 缺席 vs 窗口失败）；无绑定 → 既有披露
                # （字节不变，覆盖不冻结绑定的调用面：纯 vector-pdf 路由 /
                # 前端孪生语料）。
                if _layer_type == "hillshade":
                    _hs_binding = None
                    _hs_sentinel: Optional[dict[str, object]] = None
                    if isinstance(raster_bindings, dict):
                        _hs_candidate = raster_bindings.get(str(_lid or ""))
                        if isinstance(_hs_candidate, dict):
                            if str(_hs_candidate.get("mode") or "") == "hillshade":
                                _hs_binding = _hs_candidate
                            elif str(_hs_candidate.get("mode") or "") == "hillshade-unavailable":
                                _hs_sentinel = _hs_candidate
                    if _hs_binding is not None:
                        _hs_paint = layer.get("paint") if isinstance(layer.get("paint"), dict) else {}
                        _hs_opacity = _fmt_num(_safe_float(
                            _resolve_paint_value(
                                _hs_paint.get("opacity"), None, 1.0), 1.0))
                        # 窗口渲染失败必须披露 —— 同数值栅格窗口纪律
                        # （绝不走「无诊断消失」路径）。
                        try:
                            elements_svg += _embed_numeric_raster_window(
                                layer, _hs_binding, _hs_opacity)
                        except Exception as _hs_exc:  # noqa: BLE001
                            from app.schemas.raster_spec import (
                                RasterExpressionError as _REE,
                            )
                            _hs_code = (
                                getattr(_hs_exc, "code", "")
                                if isinstance(_hs_exc, _REE) else "RENDER_FAILED")
                            # P3（review C P2-1）：D4 矩阵承诺的晕渲诊断码
                            # （DEM 在但窗口失败 → hillshade_not_vectorizable）
                            # + 机器映射标记（omission reason 由冻结面收窄）。
                            _emit_diag(
                                "hillshade_not_vectorizable",
                                detail=f"layer={_lid} window failed: {_hs_code}",
                                layer_id=_lid,
                            )
                            _emit_diag(
                                "layer_ref_unavailable",
                                detail=f"hillshade_window_failed:{_hs_code}",
                                layer_id=_lid,
                            )
                        continue
                    if _hs_sentinel is not None:
                        # 哨兵：精确披露码由冻结面裁决（三码互斥的
                        # dem_missing / not_vectorizable 语义）。
                        _emit_diag(
                            str(_hs_sentinel.get("disclosure")
                                or "hillshade_not_vectorizable"),
                            detail=str(_lid) if _lid else "",
                            layer_id=_lid,
                        )
                        continue
                    _emit_diag(
                        "hillshade_not_vectorizable",
                        detail=str(_lid) if _lid else "",
                        layer_id=_lid,
                    )
                    continue
                try:
                    src_id = layer.get("source")
                    # GOAL 04（M6 同合同）：活跃 artifact 窗携带源覆盖时，
                    # 导出从派生工件源取数（与前端孪生/livec compiler 同一
                    # 裁决语义）；统计/图例口径仍为 original_source。
                    _src_override = _export_source_override(layer, _export_zoom)
                    if _src_override:
                        src_id = _src_override
                        _emit_diag(
                            "layer_generalized_artifact",
                            detail=str(src_id),
                            layer_id=layer.get("id"),
                        )
                    src = sources.get(src_id, {}) if isinstance(sources, dict) else {}
                    if not isinstance(src, dict) or not src:
                        continue

                    paint = layer.get("paint", {})
                    if not isinstance(paint, dict):
                        paint = {}
                    layer_type = layer.get("type", "circle")

                    if layer_type == "raster":
                        raw_opacity = _resolve_paint_value(paint.get("raster-opacity") or paint.get("opacity"), None, 1.0)
                        opacity = _escape_svg_attr(_fmt_num(_safe_float(raw_opacity, 1.0)))
                        # G26：numeric_raster 源 + 冻结绑定 → 地理对齐窗口
                        # 嵌入（同一图层顺序）；无绑定的调用面 → 诚实披露
                        # （此前 tiles 缺席时静默丢层）。
                        if isinstance(src, dict) and src.get("type") == "numeric_raster":
                            _binding = None
                            if isinstance(raster_bindings, dict):
                                _binding = raster_bindings.get(str(layer.get("id") or ""))
                            if isinstance(_binding, dict):
                                # 窗口渲染失败必须披露 —— 本层 try 的宽
                                # except（既有矢量容错）会静默吞掉异常，
                                # 数值栅格绝不能走「无诊断消失」路径。
                                try:
                                    elements_svg += _embed_numeric_raster_window(
                                        layer, _binding, opacity)
                                except Exception as _win_exc:  # noqa: BLE001
                                    from app.schemas.raster_spec import (
                                        RasterExpressionError as _REE,
                                    )
                                    _win_code = (
                                        getattr(_win_exc, "code", "")
                                        if isinstance(_win_exc, _REE) else "RENDER_FAILED")
                                    _emit_diag(
                                        "layer_ref_unavailable",
                                        detail=f"numeric_raster_window_failed:{_win_code}",
                                        layer_id=layer.get("id"),
                                    )
                                continue
                            _emit_diag(
                                "layer_ref_unavailable",
                                detail="numeric_raster_offline_snapshot_required",
                                layer_id=layer.get("id"),
                            )
                            continue
                        tiles = src.get("tiles") or ([src.get("url")] if src.get("url") else [])
                        tile_url_template = tiles[0] if (isinstance(tiles, list) and tiles and tiles[0]) else ""
                        # G20：会话绑定的数值栅格瓦片 URL 离线不可解析 ——
                        # 绝不输出打开后空白的 <image>；复用权威词表
                        # layer_ref_unavailable 明确披露需要嵌入快照。
                        if "style_id=" in tile_url_template or "__SESSION_ID__" in tile_url_template:
                            _emit_diag(
                                "layer_ref_unavailable",
                                detail="numeric_raster_offline_snapshot_required",
                                layer_id=layer.get("id"),
                            )
                            continue
                        if tile_url_template:
                            zoom_boost = _compute_oversample_boost(target_dpi_val)
                            is_template = any(k in tile_url_template for k in ("{x}", "{y}", "{z}", "{TILECOL}", "{TILEROW}", "{TILEMATRIX}"))
                            if is_template:
                                try:
                                    denom = max(max(range_x, range_y), 0.0001)
                                    if not _math.isfinite(denom) or denom <= 0:
                                        denom = 360.0
                                    log_arg = 360.0 / denom
                                    if log_arg <= 0 or not _math.isfinite(log_arg):
                                        calculated_base = 0
                                    else:
                                        calculated_base = max(0, min(19, int(_math.floor(_math.log2(log_arg)))))
                                except Exception:
                                    calculated_base = 0

                                z = max(0, min(19, calculated_base + zoom_boost))
                                x_min = _lon_to_tile_x(min_x, z)
                                x_max = _lon_to_tile_x(max_x, z)
                                y_min = _lat_to_tile_y(max_y, z)
                                y_max = _lat_to_tile_y(min_y, z)

                                merc_min_y = _merc_y(min_y)
                                merc_max_y = _merc_y(max_y)
                                range_merc_y = (merc_max_y - merc_min_y) or 1.0

                                def proj_x(lon: float) -> float:
                                    return scaled_padding + ((lon - min_x) / range_x) * (scaled_width - scaled_padding * 2)

                                def proj_y(lat: float) -> float:
                                    norm_y = (_merc_y(lat) - merc_min_y) / range_merc_y
                                    return scaled_height - scaled_padding - norm_y * (scaled_height - scaled_padding * 2)

                                for tx in range(x_min, x_max + 1):
                                    for ty in range(y_min, y_max + 1):
                                        lon_w = _tile_x_to_lon(tx, z)
                                        lon_e = _tile_x_to_lon(tx + 1, z)
                                        lat_n = _tile_y_to_lat(ty, z)
                                        lat_s = _tile_y_to_lat(ty + 1, z)

                                        t_px = proj_x(lon_w)
                                        t_py = proj_y(lat_n)
                                        t_pw = proj_x(lon_e) - proj_x(lon_w)
                                        t_ph = proj_y(lat_s) - proj_y(lat_n)

                                        t_url = _escape_svg_attr(_substitute_tile_url(tile_url_template, tx, ty, z))
                                        elements_svg += f'<image x="{_fmt_num(t_px)}" y="{_fmt_num(t_py)}" width="{_fmt_num(t_pw)}" height="{_fmt_num(t_ph)}" href="{t_url}" opacity="{opacity}" data-oversample-boost="{zoom_boost}" preserveAspectRatio="none" />\n'
                            else:
                                tile_url = _escape_svg_attr(tile_url_template)
                                elements_svg += f'<image x="0" y="0" width="{_fmt_num(scaled_width)}" height="{_fmt_num(scaled_height)}" href="{tile_url}" opacity="{opacity}" data-oversample-boost="{zoom_boost}" preserveAspectRatio="none" />\n'
                        continue

                    data = _source_geojson(src)
                    if not isinstance(data, dict):
                        # H02（任务书 §D）：ref 未水合的层不得静默消失 ——
                        # 与 TS 孪生 layer_ref_unavailable 同码披露（review
                        # P2-3：Python 出版链同样适用"严禁 silent omit"）。
                        _emit_diag(
                            "layer_ref_unavailable",
                            detail="",
                            layer_id=layer.get("id"),
                        )
                        continue
                    features = data.get("features", [data]) if data.get("type") == "FeatureCollection" else [data]
                    if not isinstance(features, list):
                        features = [data]

                    layer_filter = layer.get("filter")
                    if layer_filter is not None:
                        if not supported_filter(layer_filter):
                            _emit_diag("layer_filter_unsupported", layer_id=_lid)
                            continue
                        selected = []
                        for feat in features:
                            if _time.monotonic() >= start_mono + timeout_s:
                                timed_out = True
                                _emit_diag("export_timeout_partial", detail="filter deadline", layer_id=_lid)
                                break
                            if isinstance(feat, dict) and evaluate_filter(layer_filter, feat):
                                selected.append(feat)
                                if len(selected) > max(0, cap - feature_count):
                                    break
                        features = selected

                    # W4 阈值执行：每图层特征数超限 → 确定性截断（保持原
                    # 顺序取前 N）+ features_truncated 诊断。
                    remaining = max(0, cap - feature_count)
                    if len(features) > remaining:
                        features = features[:remaining]
                        truncated_features = True
                        _emit_diag("features_truncated", detail=str(cap), layer_id=_lid)

                    # ── 2.2 additive（GOAL-20261126-04）：diagram_symbol
                    # 图符分支。块缺席 → 本段零开销、层走既有 paint 路径
                    # （存量 spec 行为逐字节不变）。块在场 → 几何/尺度/资格/
                    # 布局全部消费 diagram_symbols oracle（与 live GL custom
                    # layer 同一布局计划 —— golden parity）；此处只计算片段，
                    # 逐要素 paint 循环结束后置顶拼接（live custom layer 叠
                    # 在 base 层之上 —— SVG 文档序同语义）。typed 失败路径
                    # 返回空串 + 结构化披露，绝不输出半个图符。
                    _diagram_block = layer.get("diagram_symbol")
                    _diagram_svg = ""
                    if isinstance(_diagram_block, dict) and _diagram_block:
                        _diagram_svg = _render_diagram_symbol_layer_svg(
                            _diagram_block, features, project, dpi_scale,
                            _lid, _emit_diag,
                        )

                    invalid_coordinates_diagnosed = False
                    for feat in features:
                        if not isinstance(feat, dict):
                            continue
                        if not timed_out and (_time.monotonic() - start_mono) >= timeout_s:
                            timed_out = True
                            _emit_diag(
                                "export_timeout_partial",
                                detail=f"elapsed>={int(timeout_ms_val)}ms",
                                layer_id=_lid,
                            )
                        if timed_out:
                            break
                        n_svg_before = len(elements_svg)
                        geom = feat.get("geometry")
                        if not isinstance(geom, dict):
                            continue
                        if not valid_geographic_coordinates(geom.get("coordinates")):
                            if not invalid_coordinates_diagnosed:
                                _emit_diag("layer_coordinates_invalid", layer_id=_lid)
                                invalid_coordinates_diagnosed = True
                            continue
                        props = feat.get("properties") if isinstance(feat.get("properties"), dict) else {}

                        if layer_type == "circle" and geom.get("type") == "Point":
                            coords = geom.get("coordinates")
                            if not coords:
                                continue
                            # ── G40：点符号资产绑定优先（规范形 use + 变换
                            # 障碍；不画默认圆 —— 缺资产诚实披露）。──
                            _sym_binding = (
                                layer.get("symbol_asset")
                                if isinstance(layer.get("symbol_asset"), dict)
                                else None
                            )
                            if _sym_binding is not None and \
                                    _sym_binding.get("kind") == "point_symbol":
                                _sa_resolved = _symasset_for_feature(
                                    _sym_binding, props)
                                if _sa_resolved is None:
                                    _emit_diag(
                                        "symbol_asset_unavailable",
                                        detail=str(_sym_binding.get("asset_id") or "")[:80],
                                        layer_id=_lid)
                                else:
                                    _sa_doc, _sa_params = _sa_resolved
                                    _defs_id = _symasset_defs_id(_sa_doc, _sa_params)
                                    if _defs_id is None:
                                        _emit_diag(
                                            "symbol_asset_def_budget",
                                            layer_id=_lid)
                                    else:
                                        from app.lib.cartography.symbol_asset_svg import (
                                            point_symbol_obstacle_box,
                                            point_symbol_use,
                                        )
                                        x, y = project(coords)
                                        elements_svg += point_symbol_use(
                                            _defs_id, float(x), float(y),
                                            _sa_doc, _sa_params,
                                            dpi_scale=dpi_scale)
                                        if (
                                            collision_mode
                                            and _layer_glyph_obs_n < _MAX_OBSTACLES_PER_LAYER
                                        ):
                                            # 变换后保守外接盒（anchor 偏移 +
                                            # 旋转 + 缩放 + stroke 近似已含）；
                                            # 带身份进 v1 接口（同 circle 语义）。
                                            _obs = point_symbol_obstacle_box(
                                                float(x), float(y), _sa_doc,
                                                _sa_params, dpi_scale=dpi_scale)
                                            if geometry_v1:
                                                _fid_sa, _ = _resolve_feature_identity(feat)
                                                _circle_obstacles_v1.append(_ObstacleBox(
                                                    box=_obs, kind="circle",
                                                    layer_id=_lid, feature_id=_fid_sa))
                                            else:
                                                glyph_obstacles.append(_obs)
                                            _layer_glyph_obs_n += 1
                                continue
                            coords = geom.get("coordinates")
                            if not coords:
                                continue
                            x, y = project(coords)
                            base_r = _safe_float(_resolve_paint_value(paint.get("circle-radius") or paint.get("radius"), props, 5.0), 5.0)
                            r = _fmt_num(base_r * dpi_scale)
                            color = _escape_svg_attr(_resolve_paint_value(paint.get("circle-color") or paint.get("color"), props, "#3b82f6"))
                            opacity = _escape_svg_attr(_fmt_num(_safe_float(_resolve_paint_value(paint.get("circle-opacity") or paint.get("opacity"), props, 1.0), 1.0)))

                            base_stroke_w = _safe_float(_resolve_paint_value(paint.get("circle-stroke-width") or paint.get("stroke-width") or paint.get("strokeWidth"), props, 0.0), 0.0)
                            stroke_attr = ""
                            if base_stroke_w > 0:
                                stroke_w = _fmt_num(base_stroke_w * dpi_scale)
                                stroke_color = _escape_svg_attr(_resolve_paint_value(paint.get("circle-stroke-color") or paint.get("stroke-color") or paint.get("strokeColor"), props, "#000000"))
                                stroke_opacity = _escape_svg_attr(_fmt_num(_safe_float(_resolve_paint_value(paint.get("circle-stroke-opacity") or paint.get("stroke-opacity") or paint.get("strokeOpacity"), props, 1.0), 1.0)))
                                stroke_attr = f' stroke="{stroke_color}" stroke-width="{stroke_w}" stroke-opacity="{stroke_opacity}"'

                            elements_svg += f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}" fill-opacity="{opacity}"{stroke_attr} />\n'

                            # W2.1（ADR-0283 D3）：circle 点符号 → 图元障碍盒
                            # （外扩 = radius + stroke/2；project 返回 fmt_num
                            # 字符串，数值用途转 float）。仅在 collision 模式
                            # 收集（legacy 路径零开销、byte-stable 不受影响）。
                            if (
                                collision_mode
                                and _layer_glyph_obs_n < _MAX_OBSTACLES_PER_LAYER
                            ):
                                _obs_ext = base_r * dpi_scale + (
                                    base_stroke_w * dpi_scale / 2.0
                                    if base_stroke_w > 0 else 0.0
                                )
                                _ogx, _ogy = float(x), float(y)
                                _obs_box = (
                                    _ogx - _obs_ext, _ogy - _obs_ext,
                                    _ogx + _obs_ext, _ogy + _obs_ext,
                                )
                                if geometry_v1:
                                    # G16：circle 补身份（circle 恒不豁免
                                    # 自身 —— 点符号避让是设计；身份供
                                    # 跨层区分与诊断）。
                                    _fid_c, _ = _resolve_feature_identity(feat)
                                    _circle_obstacles_v1.append(_ObstacleBox(
                                        box=_obs_box, kind="circle",
                                        layer_id=_lid, feature_id=_fid_c))
                                else:
                                    glyph_obstacles.append(_obs_box)
                                _layer_glyph_obs_n += 1

                        elif layer_type == "line" and geom.get("type") in ("LineString", "MultiLineString"):
                            layout = layer.get("layout", {}) if isinstance(layer.get("layout"), dict) else {}
                            coords = geom.get("coordinates")
                            if not coords:
                                continue
                            lines = [coords] if geom.get("type") == "LineString" else coords
                            if not isinstance(lines, list):
                                continue
                            base_w = _safe_float(_resolve_paint_value(paint.get("line-width") or paint.get("width"), props, 2.0), 2.0)
                            line_w = _fmt_num(base_w * dpi_scale)
                            color = _escape_svg_attr(_resolve_paint_value(paint.get("line-color") or paint.get("color"), props, "#2563eb"))
                            opacity = _escape_svg_attr(_fmt_num(_safe_float(_resolve_paint_value(paint.get("line-opacity") or paint.get("opacity"), props, 1.0), 1.0)))

                            extra_attrs = ""
                            linecap = _resolve_paint_value(layout.get("line-linecap") or paint.get("line-linecap") or layout.get("lineCap") or paint.get("lineCap"), props, None)
                            if linecap and isinstance(linecap, str):
                                extra_attrs += f' stroke-linecap="{_escape_svg_attr(linecap)}"'

                            linejoin = _resolve_paint_value(layout.get("line-linejoin") or paint.get("line-linejoin") or layout.get("lineJoin") or paint.get("lineJoin"), props, None)
                            if linejoin and isinstance(linejoin, str):
                                extra_attrs += f' stroke-linejoin="{_escape_svg_attr(linejoin)}"'

                            raw_dash = _resolve_paint_value(paint.get("line-dasharray") or layout.get("line-dasharray") or paint.get("dasharray"), props, None)
                            if raw_dash is not None:
                                dash_str = ""
                                if isinstance(raw_dash, (list, tuple)):
                                    dash_str = ",".join(_fmt_num(_safe_float(v, 0.0) * dpi_scale) for v in raw_dash)
                                elif isinstance(raw_dash, str) and raw_dash.strip():
                                    import re
                                    parts = [p for p in re.split(r"[\s,]+", raw_dash.strip()) if p]
                                    try:
                                        dash_str = ",".join(_fmt_num(_safe_float(p, 0.0) * dpi_scale) for p in parts)
                                    except Exception:
                                        dash_str = _escape_svg_attr(raw_dash)
                                if dash_str:
                                    extra_attrs += f' stroke-dasharray="{dash_str}"'

                            for line_coords in lines:
                                if not isinstance(line_coords, list) or not line_coords:
                                    continue
                                path_str = " L ".join(",".join(project(c)) for c in line_coords)
                                elements_svg += f'<path d="M {path_str}" stroke="{color}" stroke-width="{line_w}" stroke-opacity="{opacity}" fill="none"{extra_attrs} />\n'

                        elif layer_type in ("fill", "fill-extrusion") and geom.get("type") in ("Polygon", "MultiPolygon"):
                            coords = geom.get("coordinates")
                            if not coords:
                                continue
                            polygons = [coords] if geom.get("type") == "Polygon" else coords
                            if not isinstance(polygons, list):
                                continue
                            # ── G40：面纹理资产绑定优先（pattern 填充 +
                            # evenodd 洞语义既有；背景色合同在参数）。──
                            _sym_binding = (
                                layer.get("symbol_asset")
                                if isinstance(layer.get("symbol_asset"), dict)
                                else None
                            )
                            if _sym_binding is not None and \
                                    _sym_binding.get("kind") == "area_texture":
                                _sa_resolved = _symasset_for_feature(
                                    _sym_binding, props)
                                if _sa_resolved is None:
                                    _emit_diag(
                                        "symbol_asset_unavailable",
                                        detail=str(_sym_binding.get("asset_id") or "")[:80],
                                        layer_id=_lid)
                                    continue
                                _sa_doc, _sa_params = _sa_resolved
                                _pat_id = _symasset_pattern_id(_sa_doc, _sa_params)
                                if _pat_id is None:
                                    _emit_diag("symbol_asset_def_budget", layer_id=_lid)
                                    continue
                                _bg = str(_sa_params.get("bg_color") or "transparent")
                                _outline = _escape_svg_attr(_resolve_paint_value(
                                    paint.get("fill-outline-color") or paint.get("strokeColor"),
                                    props, "#1d4ed8"))
                                _outline_w = _fmt_num(1.0 * dpi_scale)
                                for poly_rings in polygons:
                                    if not isinstance(poly_rings, list) or not poly_rings:
                                        continue
                                    _ring_paths = []
                                    for ring in poly_rings:
                                        if not isinstance(ring, list) or not ring:
                                            continue
                                        _pts = " L ".join(",".join(project(c)) for c in ring)
                                        _ring_paths.append(f"M {_pts} Z")
                                    if not _ring_paths:
                                        continue
                                    _d_str = " ".join(_ring_paths)
                                    if _bg not in ("transparent", "none"):
                                        elements_svg += (
                                            f'<path d="{_d_str}" fill="{_escape_svg_attr(_bg)}" '
                                            f'fill-rule="evenodd" stroke="none" />\n')
                                    elements_svg += (
                                        f'<path d="{_d_str}" fill="url(#{_pat_id})" '
                                        f'fill-rule="evenodd" stroke="{_outline}" '
                                        f'stroke-width="{_outline_w}" />\n')
                                continue
                            default_color = "#94a3b8" if layer_type == "fill-extrusion" else "#60a5fa"
                            default_opacity = 0.8 if layer_type == "fill-extrusion" else 0.6
                            default_outline = "#475569" if layer_type == "fill-extrusion" else "#1d4ed8"

                            color = _escape_svg_attr(_resolve_paint_value(paint.get("fill-extrusion-color") or paint.get("fill-color") or paint.get("color"), props, default_color))
                            opacity = _escape_svg_attr(_fmt_num(_safe_float(_resolve_paint_value(paint.get("fill-extrusion-opacity") or paint.get("fill-opacity") or paint.get("opacity"), props, default_opacity), default_opacity)))
                            outline = _escape_svg_attr(_resolve_paint_value(paint.get("fill-extrusion-base-color") or paint.get("fill-outline-color") or paint.get("fill-outline") or paint.get("strokeColor"), props, default_outline))
                            outline_w = _fmt_num(1.0 * dpi_scale)
                            extra_attrs = ""
                            if layer_type == "fill-extrusion":
                                extra_attrs = ' data-export-degraded="true" data-export-degraded-reason="3d_perspective_not_vectorized"'

                            for poly_rings in polygons:
                                if not isinstance(poly_rings, list) or not poly_rings:
                                    continue
                                ring_paths = []
                                for ring in poly_rings:
                                    if not isinstance(ring, list) or not ring:
                                        continue
                                    pts = " L ".join(",".join(project(c)) for c in ring)
                                    ring_paths.append(f"M {pts} Z")
                                if not ring_paths:
                                    continue
                                d_str = " ".join(ring_paths)
                                elements_svg += f'<path d="{d_str}" fill="{color}" fill-opacity="{opacity}" fill-rule="evenodd" stroke="{outline}" stroke-width="{outline_w}"{extra_attrs} />\n'

                        elif layer_type == "heatmap":
                            pts = []
                            gtype = geom.get("type")
                            coords = geom.get("coordinates")
                            if gtype == "Point" and isinstance(coords, (list, tuple)):
                                pts.append(coords)
                            elif gtype in ("MultiPoint", "LineString") and isinstance(coords, list):
                                pts.extend(coords)
                            elif gtype == "Polygon" and isinstance(coords, list) and coords and isinstance(coords[0], list):
                                pts.extend(coords[0])

                            base_r = _safe_float(_resolve_paint_value(paint.get("heatmap-radius") or paint.get("radius") or paint.get("circle-radius"), props, 15.0), 15.0)
                            r = _fmt_num(base_r * dpi_scale)
                            color = _escape_svg_attr(_resolve_paint_value(paint.get("heatmap-color") or paint.get("color"), props, "#ef4444"))
                            opacity = _escape_svg_attr(_fmt_num(_safe_float(_resolve_paint_value(paint.get("heatmap-opacity") or paint.get("opacity"), props, 0.6), 0.6)))

                            for pt in pts:
                                if not isinstance(pt, (list, tuple)) or len(pt) < 2:
                                    continue
                                x, y = project(pt)
                                elements_svg += f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}" fill-opacity="{opacity}" />\n'

                        elif layer_type in ("symbol", "text"):
                            layout = layer.get("layout", {})
                            if not isinstance(layout, dict):
                                layout = {}
                            # G16：要素级 authoring 覆写（身份解析 + hidden/
                            # text 决策）。pinned/offset 在锚点解析后接入。
                            _fid_lbl, _idk_lbl = _resolve_feature_identity(feat)
                            _ov_lbl = _authoring_by_fid.get(_fid_lbl) if _fid_lbl else None
                            # 键 = 宿主原始层 id（__label_of；无则渲染层
                            # 自身）—— 与失效披露的推导键一致；先注册空集，
                            # 纯 orphan 覆写也能被披露（见 ADR-0289）。
                            _seen_key = (
                                layer.get("__label_of")
                                if isinstance(layer.get("__label_of"), str)
                                else (_lid or "")
                            )
                            if _authoring_by_fid:
                                _authoring_seen_fids.setdefault(_seen_key, set())
                            if _ov_lbl is not None and _fid_lbl is not None:
                                _authoring_seen_fids.setdefault(_seen_key, set()).add(_fid_lbl)
                            _hidden_by_user = bool(_ov_lbl and _ov_lbl.get("hidden") is True)
                            if _hidden_by_user and not collision_mode:
                                # legacy 模式：显式隐藏 → 不画（零元素）。
                                continue
                            text_field_pattern = layout.get("text-field", paint.get("text-field", "{name}"))
                            raw_text = _svg_label_text(text_field_pattern, props)
                            if _ov_lbl and isinstance(_ov_lbl.get("text"), str):
                                # 显式文字覆写（≤120 code point，写入口径已
                                # 校验）：字段文字缺失也照样显示 —— 用户文字
                                # 就是文字，且「修改标签文字」≠「修改数据」。
                                raw_text = _ov_lbl["text"]
                            if raw_text is None:
                                _emit_diag("label_expression_unsupported", str(layer.get("id", "")))
                            if not raw_text:
                                continue

                            # W4：接入 label engine 文本适配契约 —— 长文本按
                            # MAX_SVG_LABEL_CHARS 截断并发射 label_truncated，
                            # 不再原样嵌入溢出画布。
                            text_value = str(raw_text)
                            fitted_text, text_truncated = _fit_label_text(
                                text_value, max_chars=_MAX_SVG_LABEL_CHARS)
                            if text_truncated:
                                _emit_diag(
                                    "label_truncated",
                                    detail=f"layer={_lid} len={len(text_value)}",
                                    layer_id=_lid,
                                )

                            gtype = geom.get("type")
                            coords = geom.get("coordinates")
                            coord = None
                            if gtype == "Point":
                                coord = coords
                            elif gtype == "LineString" and isinstance(coords, list) and coords:
                                coord = coords[len(coords) // 2]
                            elif gtype == "MultiLineString" and isinstance(coords, list) and coords and coords[0]:
                                coord = coords[0][len(coords[0]) // 2]
                            elif gtype in ("Polygon", "MultiPolygon") and isinstance(coords, list):
                                p_min_x, p_max_x = float("inf"), float("-inf")
                                p_min_y, p_max_y = float("inf"), float("-inf")

                                def extract_poly_pts(c: Any) -> None:
                                    nonlocal p_min_x, p_max_x, p_min_y, p_max_y
                                    if (
                                        isinstance(c, (list, tuple))
                                        and len(c) >= 2
                                        and isinstance(c[0], (int, float))
                                        and isinstance(c[1], (int, float))
                                    ):
                                        try:
                                            xv, yv = float(c[0]), float(c[1])
                                            if _math.isfinite(xv) and _math.isfinite(yv):
                                                p_min_x = min(p_min_x, xv)
                                                p_max_x = max(p_max_x, xv)
                                                p_min_y = min(p_min_y, yv)
                                                p_max_y = max(p_max_y, yv)
                                        except (ValueError, TypeError, OverflowError):
                                            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                                    elif isinstance(c, list):
                                        for sub in c:
                                            extract_poly_pts(sub)

                                extract_poly_pts(coords)
                                if (
                                    _math.isfinite(p_min_x)
                                    and _math.isfinite(p_max_x)
                                    and _math.isfinite(p_min_y)
                                    and _math.isfinite(p_max_y)
                                ):
                                    coord = [(p_min_x + p_max_x) / 2.0, (p_min_y + p_max_y) / 2.0]

                            if not coord:
                                continue

                            x, y = project(coord)
                            base_size = _safe_float(_resolve_paint_value(layout.get("text-size") or paint.get("text-size") or layout.get("labelSize") or paint.get("labelSize"), props, 12.0), 12.0)
                            # G16：legacy 模式的手工偏移 —— canonical em ×
                            # 出口字号（= base × dpi/72），与 collision 求解
                            # 器同式；DPI 变化不改变相对位置语义。
                            _ov_off = _ov_lbl.get("offset") if _ov_lbl else None
                            if isinstance(_ov_off, dict) and not collision_mode:
                                try:
                                    x = _fmt_num(float(x) + float(_ov_off["dx"]) * base_size * dpi_scale)
                                    y = _fmt_num(float(y) + float(_ov_off["dy"]) * base_size * dpi_scale)
                                except (KeyError, TypeError, ValueError):
                                    logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                            font_size = _fmt_num(base_size * dpi_scale)
                            letter_spacing = _fmt_num(_safe_float(
                                layout.get("text-letter-spacing") or 0.0, 0.0
                            ) * dpi_scale)
                            color = _escape_svg_attr(_resolve_paint_value(paint.get("text-color") or layout.get("text-color") or paint.get("labelColor") or layout.get("labelColor"), props, "#000000"))
                            opacity = _escape_svg_attr(_fmt_num(_safe_float(_resolve_paint_value(paint.get("text-opacity") or layout.get("text-opacity") or paint.get("labelOpacity") or layout.get("labelOpacity"), props, 1.0), 1.0)))
                            font_raw = layout.get("text-font") or paint.get("text-font") or (
                                "Noto Sans SC Embedded, Noto Sans CJK SC, sans-serif"
                                if _measured_font_profile is not None else "sans-serif"
                            )
                            font_family = _escape_svg_attr(", ".join(font_raw) if isinstance(font_raw, list) else font_raw)

                            raw_anchor = str(layout.get("text-anchor") or paint.get("text-anchor") or "center")
                            svg_text_anchor = "middle"
                            svg_dominant_baseline = "central"

                            if raw_anchor == "top":
                                svg_text_anchor = "middle"
                                svg_dominant_baseline = "hanging"
                            elif raw_anchor == "bottom":
                                svg_text_anchor = "middle"
                                svg_dominant_baseline = "ideographic"
                            elif raw_anchor in ("left", "start"):
                                svg_text_anchor = "start"
                                svg_dominant_baseline = "central"
                            elif raw_anchor in ("right", "end"):
                                svg_text_anchor = "end"
                                svg_dominant_baseline = "central"
                            elif raw_anchor == "top-left":
                                svg_text_anchor = "start"
                                svg_dominant_baseline = "hanging"
                            elif raw_anchor == "top-right":
                                svg_text_anchor = "end"
                                svg_dominant_baseline = "hanging"
                            elif raw_anchor == "bottom-left":
                                svg_text_anchor = "start"
                                svg_dominant_baseline = "ideographic"
                            elif raw_anchor == "bottom-right":
                                svg_text_anchor = "end"
                                svg_dominant_baseline = "ideographic"

                            text_escaped = _escape_svg_attr(fitted_text)

                            base_halo_w = _safe_float(_resolve_paint_value(paint.get("text-halo-width") or layout.get("text-halo-width") or paint.get("haloWidth") or layout.get("haloWidth") or paint.get("textHaloWidth"), props, 0.0), 0.0)
                            halo_w = None
                            halo_color = None
                            halo_opacity = None
                            if base_halo_w > 0:
                                halo_w = _fmt_num(base_halo_w * dpi_scale * 2.0)
                                halo_color = _escape_svg_attr(_resolve_paint_value(paint.get("text-halo-color") or layout.get("text-halo-color") or paint.get("haloColor") or layout.get("haloColor") or paint.get("textHaloColor"), props, "#ffffff"))
                                halo_opacity_val = _resolve_paint_value(paint.get("text-halo-opacity") or layout.get("text-halo-opacity") or paint.get("haloOpacity") or layout.get("haloOpacity"), props, 1.0)
                                halo_opacity = _escape_svg_attr(_fmt_num(_safe_float(halo_opacity_val, 1.0)))

                            if (layer.get("metadata") or {}).get("flow_part") == "direction":
                                _spacing = _safe_float(layout.get("symbol-spacing"), 250.0) * dpi_scale
                                _flow_anchors = _flow_direction_anchors(geom, project, _spacing)
                                for _ax, _ay, _angle in _flow_anchors:
                                    _transform = f"rotate({_fmt_num(_angle)} {_fmt_num(_ax)} {_fmt_num(_ay)})"
                                    if halo_w is not None:
                                        elements_svg += f'<text x="{_fmt_num(_ax)}" y="{_fmt_num(_ay)}" transform="{_transform}" font-size="{font_size}" font-family="{font_family}" letter-spacing="{letter_spacing}" fill="none" stroke="{halo_color}" stroke-width="{halo_w}" stroke-opacity="{halo_opacity}" stroke-linejoin="round" stroke-linecap="round" text-anchor="{svg_text_anchor}" dominant-baseline="{svg_dominant_baseline}">{text_escaped}</text>\n'
                                    elements_svg += f'<text x="{_fmt_num(_ax)}" y="{_fmt_num(_ay)}" transform="{_transform}" font-size="{font_size}" font-family="{font_family}" letter-spacing="{letter_spacing}" fill="{color}" fill-opacity="{opacity}" text-anchor="{svg_text_anchor}" dominant-baseline="{svg_dominant_baseline}">{text_escaped}</text>\n'
                                continue

                            if collision_mode:
                                # W6：确定性碰撞模式 —— 不内联发射，收集
                                # 请求供全图求解（标签组置顶，制图惯例）。
                                # feature_count 按收集计数（求解抑制的要素
                                # 在诊断 label_collision_relaxed 中披露）。
                                #
                                # Track B（M9）三项确定性收敛（TS 孪生同构，
                                # INTERFACE_CONTRACTS §6）：
                                # 1) 折行：CJK 按字/拉丁按词，宽度 ≈8em
                                #    （13 窄字符位；对齐 live MapLibre
                                #    text-max-width 8em 缺省），≤2 行；行内
                                #    仍受 MAX_SVG_LABEL_CHARS 截断兜底；
                                # 2) 重要度：layer.label.priorityField 数值
                                #    代理 → 求解 priority=稳定名次（缺失时
                                #    保持收集序 —— 与 schema「缺省按原序」
                                #    契约一致，live Top-N 同向：值大先保）；
                                # 3) 线 repeat：symbol-placement=line 时按
                                #    MapLibre symbol-spacing 缺省 250px 等距
                                #    生成 ≤4 个锚点候选（对齐 live 沿线多贴；
                                #    非 line placement 保持单中点锚）。
                                if _measured_font_profile is not None:
                                    _measured_wrap = wrap_label_text_layout(
                                        text_value,
                                        max_width=base_size * dpi_scale * 8.0,
                                        max_lines=2,
                                        font_size=base_size * dpi_scale,
                                        font_profile=_measured_font_profile,
                                        ellipsis="…",
                                        wrap_mode="auto",
                                    )
                                    wrap_lines = list(_measured_wrap.lines)
                                    if _measured_wrap.truncated:
                                        _emit_diag(
                                            "label_truncated",
                                            detail=(
                                                f"layer={_lid} measured-wrap-drop "
                                                f"len={len(text_value)}"
                                            ),
                                            layer_id=_lid,
                                        )
                                    if _measured_wrap.missing_glyphs:
                                        _emit_diag(
                                            "glyph_or_sprite_missing",
                                            detail=(
                                                f"layer={_lid} glyphs="
                                                f"{','.join(_measured_wrap.missing_glyphs)}"
                                            ),
                                            layer_id=_lid,
                                        )
                                else:
                                    wrap_lines = _wrap_label_multilingual(
                                        text_value, max_chars=13, max_lines=2)
                                    # 折行宽度预算 13 窄字符位（≈8em）保证单行
                                    # ≤~21 code points，恒低于 MAX_SVG_LABEL_CHARS；
                                    # >60 的整文本已在上文 legacy 口径发射
                                    # label_truncated。15-59 字名折行截尾
                                    # （R3 评审：静默丢字读者无从得知）→ 补发
                                    # wrapped 口径诊断（区分 legacy 的 60 截断）。
                                    if sum(len(_wl) for _wl in wrap_lines) < len(text_value):
                                        _emit_diag(
                                            "label_truncated",
                                            detail=f"layer={_lid} wrapped-drop len={len(text_value)}",
                                            layer_id=_lid,
                                        )
                                _coll_text = "\n".join(wrap_lines)

                                _label_cfg = layer.get("label")
                                _pf = None
                                if isinstance(_label_cfg, dict):
                                    _pf = _label_cfg.get("priorityField") or _label_cfg.get("priority_field")
                                _importance = None
                                if isinstance(_pf, str) and _pf:
                                    _pv = props.get(_pf)
                                    if isinstance(_pv, (int, float)) and not isinstance(_pv, bool) and _math.isfinite(_pv):
                                        _importance = float(_pv)

                                _gtype_c = geom.get("type")
                                _coords_c = geom.get("coordinates")
                                _lkind = "point"
                                if _gtype_c == "LineString" and isinstance(_coords_c, list) and len(_coords_c) >= 2:
                                    _lkind = "line"
                                elif _gtype_c in ("Polygon", "MultiPolygon"):
                                    _lkind = "polygon"

                                # 锚点集：默认单锚（point/polygon 中心、line
                                # 中点）；line + symbol-placement=line → 等距
                                # repeat 锚（≤4，间距 250px×dpi_scale）。
                                _anchors: List[Tuple[float, float, float]] = []
                                if (
                                    _lkind == "line"
                                    and str(layout.get("symbol-placement") or "") == "line"
                                ):
                                    _anchors = _line_repeat_anchors(
                                        _coords_c, project, _dpi_spacing=250.0 * dpi_scale
                                    )
                                if not _anchors:
                                    _lang0 = 0.0
                                    if _lkind == "line":
                                        _mi = len(_coords_c) // 2
                                        _pa = project(_coords_c[_mi - 1] if _mi >= 1 else _coords_c[0])
                                        _pb = project(_coords_c[_mi] if _mi >= 1 else _coords_c[1])
                                        # project() 返回 fmt_num 字符串 —— 角度计算前转 float
                                        _lang0 = _math.degrees(_math.atan2(
                                            float(_pb[1]) - float(_pa[1]),
                                            float(_pb[0]) - float(_pa[0]),
                                        ))
                                    _anchors = [(float(x), float(y), _lang0)]
                                _label_letter_spacing = _safe_float(
                                    layout.get("text-letter-spacing") or 0.0, 0.0
                                ) * dpi_scale
                                _label_line_height = _safe_float(
                                    layout.get("text-line-height") or 1.2, 1.2
                                )
                                for _ai, (_ax, _ay, _alang) in enumerate(_anchors):
                                    _id_suffix = "" if _ai == 0 else f"-r{_ai}"
                                    # R1-P2：非 pin 的手工偏移对确定性求解 =
                                    # 位移锚点（8 方位候选绕位移后锚点；与
                                    # live text-offset / legacy 内联同语义 ——
                                    # 三端一致，不静默丢弃）。
                                    _ov_off_all = (
                                        _ov_lbl.get("offset")
                                        if (_ov_lbl and isinstance(_ov_lbl.get("offset"), dict)
                                            and _ov_lbl.get("pinned") is not True and _ai == 0)
                                        else None
                                    )
                                    if isinstance(_ov_off_all, dict):
                                        try:
                                            _ax += float(_ov_off_all["dx"]) * base_size * dpi_scale
                                            _ay += float(_ov_off_all["dy"]) * base_size * dpi_scale
                                        except (KeyError, TypeError, ValueError):
                                            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
                                    label_requests.append({
                                        "id": f"lbl{len(label_requests)}{_id_suffix}-{_lid}-{_fmt_num(coord[0])}-{_fmt_num(coord[1])}",
                                        "text": _coll_text,
                                        "kind": _lkind,
                                        "x": _ax,
                                        "y": _ay,
                                        # R2-P3：callout 引线端点 = 原始要素
                                        # 锚点（非 pin 位移不改锚 —— 位移只
                                        # 是标签放置的搜索基准）。
                                        "anchor_x": float(x),
                                        "anchor_y": float(y),
                                        "angle": _alang,
                                        "font_px": base_size * dpi_scale,
                                        "font_size_attr": font_size,
                                        "color": color,
                                        "opacity": opacity,
                                        "font_family": font_family,
                                        "halo_w": halo_w,
                                        "halo_clearance": float(halo_w or 0.0) / 2.0,
                                        "letter_spacing": _label_letter_spacing,
                                        "line_height": _label_line_height,
                                        "halo_color": halo_color,
                                        "halo_opacity": halo_opacity,
                                        # G16（R1-P1）：身份按宿主原始层
                                        # id（__label_of）—— 与障碍抽取侧
                                        # 同键，自身墨迹豁免才可达。
                                        "layer_id": (
                                            layer.get("__label_of")
                                            if isinstance(layer.get("__label_of"), str)
                                            else _lid
                                        ),
                                        "importance": _importance,
                                        # G16 authoring（hidden 请求也进求解 ——
                                        # suppressed(hidden_by_user) 是证据，
                                        # 不占预算）。repeat 锚（-rN）只让首
                                        # 锚携带 pin/hidden/priority（覆写
                                        # 寻址的是要素，不是第 N 个重复位）。
                                        **({"hidden": True} if (_hidden_by_user and _ai == 0) else {}),
                                        **({
                                            "pinned": True,
                                            "offset_em": (
                                                float(_ov_lbl["offset"]["dx"]),
                                                float(_ov_lbl["offset"]["dy"]),
                                            ),
                                        } if (_ov_lbl and _ov_lbl.get("pinned") and _ai == 0 and isinstance(_ov_lbl.get("offset"), dict)) else
                                        ({"pinned": True} if (_ov_lbl and _ov_lbl.get("pinned") and _ai == 0) else {})),
                                        **({"user_priority": int(_ov_lbl["priority"])}
                                           if (_ov_lbl and isinstance(_ov_lbl.get("priority"), int) and _ai == 0) else {}),
                                        **({"feature_id": _fid_lbl}
                                           if (_fid_lbl and _ai == 0) else {}),
                                        **({"callout": True}
                                           if (_ov_lbl and _ov_lbl.get("callout") is True
                                               and _ai == 0) else {}),
                                    })
                                feature_count += 1
                                continue

                            if halo_w is not None:
                                elements_svg += f'<text x="{x}" y="{y}" font-size="{font_size}" font-family="{font_family}" letter-spacing="{letter_spacing}" fill="none" stroke="{halo_color}" stroke-width="{halo_w}" stroke-opacity="{halo_opacity}" stroke-linejoin="round" stroke-linecap="round" text-anchor="{svg_text_anchor}" dominant-baseline="{svg_dominant_baseline}">{text_escaped}</text>\n'

                            elements_svg += f'<text x="{x}" y="{y}" font-size="{font_size}" font-family="{font_family}" letter-spacing="{letter_spacing}" fill="{color}" fill-opacity="{opacity}" text-anchor="{svg_text_anchor}" dominant-baseline="{svg_dominant_baseline}">{text_escaped}</text>\n'

                        # W4：feature_count 统计实际产出 ≥1 个 SVG 元素的要素
                        # （各分支的守卫 continue 会跳过本计数，语义正确）。
                        if len(elements_svg) > n_svg_before:
                            feature_count += 1

                    if _diagram_svg:
                        # 图符置顶：live GL custom layer 叠在 base paint 之上
                        # —— SVG 文档序后者在上，同序（图符不参与 feature_count
                        # 语义：其计数/会计在层组 data-* 属性里）。
                        elements_svg += _diagram_svg

                    # G16 geometry_v1：线/面边界逐段墨迹障碍（每层一次，
                    # 实际 paint 宽；长线降采样段 AABB + 视口预筛在抽取
                    # 器内 —— 绝不用整线巨型 bbox 禁满画布）。面**填充**
                    # 不是障碍（区内标签可放；禁入面走 forbiddenZones）。
                    if geometry_v1 and layer_type == "line":
                        _seg_obs = _extract_line_obstacles(
                            features,
                            layer_id=_lid or "",
                            project=lambda pt: (
                                float(project(pt)[0]), float(project(pt)[1])),
                            stroke_width=lambda _props: (
                                _safe_float(_resolve_paint_value(
                                    paint.get("line-width") or paint.get("width"),
                                    _props, 2.0), 2.0) * dpi_scale),
                            viewport=[0.0, 0.0, float(scaled_width), float(scaled_height)],
                        )
                        if _seg_obs:
                            _segment_obstacle_groups.append(_seg_obs)
                    elif geometry_v1 and layer_type in ("fill", "fill-extrusion"):
                        # outline 恒 1.0 base 宽（fill 分支实际画出的口径）。
                        _poly_obs = _extract_polygon_boundary_obstacles(
                            features,
                            layer_id=_lid or "",
                            project=lambda pt: (
                                float(project(pt)[0]), float(project(pt)[1])),
                            stroke_width=lambda _props: 1.0 * dpi_scale,
                            viewport=[0.0, 0.0, float(scaled_width), float(scaled_height)],
                        )
                        if _poly_obs:
                            _segment_obstacle_groups.append(_poly_obs)

                except Exception as _layer_exc:  # noqa: BLE001 — 单图层降级留痕
                    logger.warning(
                        "[mapspec-to-svg] layer %s render failed: %s",
                        _lid, _layer_exc)
                    _layer_render_failures.append(str(_lid or ""))
                    _emit_diag(
                        "layer_render_failed",
                        detail=f"{_lid}: {type(_layer_exc).__name__}: {_layer_exc}"[:220],
                        layer_id=_lid,
                    )
                    continue

        # G16：覆写失效披露（有界 ≤8 条/类）。orphan = 覆写目标在当前数据
        # 不存在（不应用、绝不漂移到别的要素）；stale = revision 变化但身份
        # 未断（照常应用 + 待复核标记）。
        if _authoring_seen_fids and not timed_out:
            # timed_out：层迭代中途截断 —— orphan 判定不可靠，整体不披露。
            _orphan_n = 0
            _stale_n = 0
            for _layer_a in layers:
                if not isinstance(_layer_a, dict):
                    continue
                _label_a = _layer_a.get("label")
                if not (isinstance(_label_a, dict) and isinstance(
                        (_label_a.get("authoring") or {}).get("overrides")
                        if isinstance(_label_a.get("authoring"), dict) else None, list)):
                    continue
                # seen 键 = 宿主原始层 id（symbol 分支按 __label_of 注册；
                # 原生 symbol/text 层即自身 id —— 两种情况都等于原始层 id）。
                # raster/heatmap/background/hillshade 无标签（无从核验 ——
                # 保守不披露）。
                _layer_type_a = str(_layer_a.get("type", "circle"))
                if _layer_type_a in ("raster", "heatmap", "background", "hillshade"):
                    continue
                _layer_id_a = str(_layer_a.get("id"))
                # R1-P2：不可见/zoom 门外/超时的层从未进入标签迭代 —— 其
                # 覆写不是 orphan（未评估 ≠ 不存在），不误报。
                _layout_a = (
                    _layer_a.get("layout")
                    if isinstance(_layer_a.get("layout"), dict) else {}
                )
                if (_layout_a.get("visibility") == "none"
                        or _layer_a.get("visible") is False):
                    continue
                if export_adjudicate_layer(_layer_a, _export_zoom) in (
                        "hidden", "gated"):
                    continue
                _seen = _authoring_seen_fids.get(_layer_id_a, set())
                _authoring_a = (
                    (_layer_a or {}).get("label", {}) or {}
                ) if isinstance((_layer_a or {}).get("label"), dict) else {}
                _authoring_list = (
                    _authoring_a.get("authoring", {}) or {}
                ).get("overrides") or [] if isinstance(
                    _authoring_a.get("authoring"), dict) else []
                _src_a = sources.get((_layer_a or {}).get("source")) if isinstance(sources, dict) else None
                _rev_a = (
                    _src_a.get("content_revision")
                    if isinstance(_src_a, dict)
                    and isinstance(_src_a.get("content_revision"), (int, float))
                    and not isinstance(_src_a.get("content_revision"), bool)
                    else None
                )
                for _ov_a in _authoring_list:
                    if not isinstance(_ov_a, dict):
                        continue
                    _fid_a = _ov_a.get("featureId")
                    if not isinstance(_fid_a, str) or _fid_a in _seen:
                        continue
                    _orphan_n += 1
                for _ov_a in _authoring_list:
                    if not isinstance(_ov_a, dict):
                        continue
                    _rev_ov = _ov_a.get("sourceRevision")
                    if (
                        _rev_ov is not None and _rev_a is not None
                        and isinstance(_rev_ov, (int, float))
                        and not isinstance(_rev_ov, bool)
                        and float(_rev_ov) != float(_rev_a)
                    ):
                        _stale_n += 1
            if _orphan_n:
                _emit_diag("label_authoring_orphan", detail=f"count={_orphan_n}")
            if _stale_n:
                _emit_diag("label_authoring_stale", detail=f"count={_stale_n}")

        viewbox_w = _fmt_num(scaled_width)
        viewbox_h = _fmt_num(scaled_height)

        labels_group = ""
        if collision_mode and label_requests:
            # Track B（M9）：priority = 重要度稳定名次 —— layer.label
            # .priorityField 数值大者先保（live Top-N 同向），并列按收集序；
            # 无 priorityField/importance 全缺 → 名次=收集序（schema「缺省
            # 按原序」契约，既有行为不变）。
            _order = sorted(
                range(len(label_requests)),
                key=lambda i: (
                    -(label_requests[i]["importance"]
                      if isinstance(label_requests[i].get("importance"), (int, float))
                      else float("-inf")),
                    i,
                ),
            )
            _rank_of = {orig: rank for rank, orig in enumerate(_order)}
            # G16 geometry_v1：zones → components → 线/面段（图层绘制序）
            # → circles 公平交错到 MAX_OBSTACLES_PER_SOLVE；截断数入
            # label_obstacles_budget 诊断（后层关键墨迹不被静默丢掉）。
            if geometry_v1:
                _vp_solve = [0.0, 0.0, float(scaled_width), float(scaled_height)]
                _zone_obs = _extract_zone_obstacles(
                    ((_labels_cfg or {}).get("forbiddenZones") or []),
                    project=lambda pt: (
                        float(project(pt)[0]), float(project(pt)[1])),
                    viewport=_vp_solve,
                ) if isinstance(_labels_cfg, dict) else []
                _comp_obs = _extract_component_obstacles(
                    (mapspec.get("layout") or {}).get("components") or []
                    if isinstance(mapspec.get("layout"), dict) else [],
                    viewport=_vp_solve,
                    scale=dpi_scale,  # 页面 px → SVG units
                )
                _all_obs, _obs_trunc_n = _interleave_budgeted(
                    [_zone_obs, _comp_obs, *_segment_obstacle_groups,
                     _circle_obstacles_v1])
                if _obs_trunc_n > 0:
                    _emit_diag(
                        "label_obstacles_budget",
                        detail=(
                            f"kept={len(_all_obs)} truncated={_obs_trunc_n} "
                            f"policy=geometry_v1(interleaved)"
                        ),
                    )
                solve_obstacles: List[Any] = _all_obs or None
            else:
                solve_obstacles = glyph_obstacles or None
            solution = _solve_export_labels(
                [
                    _CollisionLabel(
                        id=r["id"], text=r["text"], kind=r["kind"],
                        x=r["x"], y=r["y"], angle=r["angle"],
                        font_size=r["font_px"], priority=_rank_of[i],
                        letter_spacing=float(r.get("letter_spacing") or 0.0),
                        line_height=float(r.get("line_height") or 1.2),
                        halo=float(r.get("halo_clearance") or 0.0),
                        hidden=r.get("hidden"),
                        pinned=r.get("pinned"),
                        offset_em=r.get("offset_em"),
                        user_priority=r.get("user_priority"),
                        layer_id=r.get("layer_id"),
                        feature_id=r.get("feature_id"),
                    )
                    for i, r in enumerate(label_requests)
                ],
                [0.0, 0.0, float(scaled_width), float(scaled_height)],
                max_labels=_labels_budget,
                obstacles=solve_obstacles,
                font_profile=_measured_font_profile,
            )
            by_id = {r["id"]: r for r in label_requests}
            for diagnostic in solution.diagnostics[:128]:
                diagnostic_code = str(diagnostic.get("code") or "glyph_or_sprite_missing")
                diagnostic_code = {
                    "missing_glyphs": "glyph_or_sprite_missing",
                    "invalid_metrics": "invalid_metrics",
                }.get(diagnostic_code, diagnostic_code)
                diagnostic_detail = (
                    f"label={diagnostic.get('label_id')} "
                    f"glyphs={','.join(diagnostic.get('glyphs') or [])}"
                )
                if diagnostic.get("message"):
                    diagnostic_detail += f" message={diagnostic['message']}"
                _emit_diag(
                    diagnostic_code,
                    detail=diagnostic_detail,
                    layer_id=diagnostic.get("layer_id"),
                )
            parts: List[str] = []
            callout_parts: List[str] = []
            for p in solution.placements:
                if p.status != "placed":
                    continue
                r = by_id[p.id]
                # G16：受控 callout —— 锚点 → 标签盒边的引线（置于文字
                # 之下；引线不参与碰撞/障碍 —— 不是允许文字重叠的借口，
                # 端点=要素锚点与标签盒边（可解释））。
                if r.get("callout"):
                    if _measured_font_profile is not None:
                        _callout_layout = measure_label_layout(
                            r["text"], font_size=r["font_px"],
                            font_profile=_measured_font_profile,
                        )
                        _w_c, _h_c = _callout_layout.width, _callout_layout.height
                    else:
                        _w_c, _h_c = _estimate_collision_box(r["text"], r["font_px"])
                    if r["kind"] == "point":
                        _bx1, _by1 = p.x, p.y
                    else:
                        _bx1, _by1 = p.x - _w_c / 2.0, p.y - _h_c / 2.0
                    _ax_c, _ay_c = (
                        (float(r["anchor_x"]), float(r["anchor_y"]))
                        if r.get("anchor_x") is not None and r.get("anchor_y") is not None
                        else (float(r["x"]), float(r["y"]))
                    )
                    _cx_c = _bx1 + _w_c / 2.0
                    _cy_c = _by1 + _h_c / 2.0
                    _dx_c, _dy_c = _cx_c - _ax_c, _cy_c - _ay_c
                    _t_edge = 1.0
                    for _d_comp, _lo, _hi in (
                        (_dx_c, _bx1, _bx1 + _w_c),
                        (_dy_c, _by1, _by1 + _h_c),
                    ):
                        if abs(_d_comp) > 1e-9:
                            for _bnd in (_lo, _hi):
                                _t_b = (_bnd - (_ax_c if _d_comp is _dx_c else _ay_c)) / _d_comp
                                if 1e-9 < _t_b < _t_edge:
                                    _t_edge = _t_b
                    _ex_c = _ax_c + _dx_c * _t_edge
                    _ey_c = _ay_c + _dy_c * _t_edge
                    callout_parts.append(
                        f'<line x1="{_fmt_num(_ax_c)}" y1="{_fmt_num(_ay_c)}" '
                        f'x2="{_fmt_num(_ex_c)}" y2="{_fmt_num(_ey_c)}" '
                        f'stroke="#64748b" stroke-width="{_fmt_num(0.75 * dpi_scale)}" '
                        f'stroke-opacity="0.9" />'
                    )
                _fs = r["font_px"]
                _lines = r["text"].split("\n")
                _measured_layout = None
                if _measured_font_profile is not None:
                    _measured_layout = measure_label_layout(
                        r["text"], font_size=_fs,
                        font_profile=_measured_font_profile,
                        letter_spacing=float(r.get("letter_spacing") or 0.0),
                        line_height=float(r.get("line_height") or 1.2),
                        halo=float(r.get("halo_clearance") or 0.0),
                    )
                if r["kind"] == "point":
                    # 渲染映射：求解盒左下角 → 首行基线；实测 profile 使用
                    # 字体 ascent/descent 与 line extent，legacy 保持原口径。
                    if _measured_layout is not None:
                        _h = _measured_layout.height
                        _ty = p.y + _measured_layout.baseline_offset
                        _line_step = _measured_layout.line_extent
                    else:
                        _h = _estimate_collision_box(r["text"], _fs)[1]
                        _ty = p.y + _h - 0.25 * _fs
                        _line_step = 1.2 * _fs
                    _tx, _anchor, _baseline, _transform = p.x, "start", "auto", ""
                else:
                    _tx, _ty = p.x, p.y
                    _anchor, _baseline = "middle", "central"
                    _line_step = (_measured_layout.line_extent if _measured_layout is not None
                                  else 1.2 * _fs)
                    _transform = (
                        f' transform="rotate({_fmt_num(p.angle)} {_fmt_num(p.x)} {_fmt_num(p.y)})"'
                        if p.angle != 0.0 else ""
                    )

                def _line_y(k: int, n: int) -> float:
                    # point：首行基线 + k×1.2em；line/polygon：行组中心对齐。
                    if r["kind"] == "point":
                        return _ty + k * _line_step
                    return _ty + (k - (n - 1) / 2.0) * _line_step

                def _text_body() -> str:
                    if len(_lines) == 1:
                        return _escape_svg_attr(_lines[0])
                    # 多行 tspan：每行绝对 y（fmtNum 确定性）；单行标签保持
                    # 既有无 tspan 形态（byte 稳定）。
                    return "".join(
                        f'<tspan x="{_fmt_num(_tx)}" y="{_fmt_num(_line_y(k, len(_lines)))}">'
                        f"{_escape_svg_attr(ln)}</tspan>"
                        for k, ln in enumerate(_lines)
                    )

                _halo_main = ""
                if r["halo_w"] is not None:
                    _halo_main = (
                        f'<text x="{_fmt_num(_tx)}" y="{_fmt_num(_ty)}" font-size="{r["font_size_attr"]}" '
                        f'font-family="{r["font_family"]}" letter-spacing="{_fmt_num(float(r.get("letter_spacing") or 0.0))}" '
                        f'fill="none" stroke="{r["halo_color"]}" '
                        f'stroke-width="{r["halo_w"]}" stroke-opacity="{r["halo_opacity"]}" '
                        f'stroke-linejoin="round" stroke-linecap="round" '
                        f'text-anchor="{_anchor}" dominant-baseline="{_baseline}"{_transform}>'
                        f'{_text_body()}</text>\n'
                    )
                parts.append(
                    _halo_main
                    + f'<text x="{_fmt_num(_tx)}" y="{_fmt_num(_ty)}" font-size="{r["font_size_attr"]}" '
                    f'font-family="{r["font_family"]}" letter-spacing="{_fmt_num(float(r.get("letter_spacing") or 0.0))}" '
                    f'fill="{r["color"]}" fill-opacity="{r["opacity"]}" '
                    f'text-anchor="{_anchor}" dominant-baseline="{_baseline}"{_transform}>'
                    f'{_text_body()}</text>'
                )
            _sup_n = solution.suppressed_count
            if _sup_n:
                # W2.1：障碍在场时 detail 追加 obstacles 计数（复用既有码，
                # 不新增降级码；legacy 无障碍路径 detail 保持 byte-stable）。
                _obs_count = len(glyph_obstacles) if glyph_obstacles else (
                    len(_all_obs) if geometry_v1 and _all_obs else 0)
                _obs_note = f" obstacles={_obs_count}" if _obs_count else ""
                _emit_diag(
                    "label_collision_relaxed",
                    detail=(
                        f"placed={solution.stats['placed']} suppressed={_sup_n}"
                        f"{_obs_note}"
                    ),
                )
            if solution.budget_exceeded:
                _emit_diag("label_budget_exceeded", detail=str(_labels_budget))
            # G16：pinned 冲突如实披露（user-wins —— 不自动解锁/移动）。
            _pin_stats = solution.stats
            if _pin_stats.get("pinned_conflicts") or _pin_stats.get(
                    "pinned_obstacle_overlaps") or _pin_stats.get("pinned_offscreen"):
                _emit_diag(
                    "label_pinned_conflict",
                    detail=(
                        f"label={_pin_stats.get('pinned_conflicts', 0)} "
                        f"obstacle={_pin_stats.get('pinned_obstacle_overlaps', 0)} "
                        f"offscreen={_pin_stats.get('pinned_offscreen', 0)}"
                    ),
                )
            _hidden_n = _pin_stats.get("hidden_by_user", 0)
            if _hidden_n:
                _emit_diag(
                    "label_authoring_applied",
                    detail=f"hidden={_hidden_n} pinned={_pin_stats.get('pinned_placed', 0)}",
                )
            if parts or callout_parts:
                # 引线先画（文字压在其上 —— 引线是可解释端点的装饰，
                # 不是额外文字位）。
                labels_group = (
                    '  <g class="mapspec-labels">\n    '
                    + "\n    ".join(callout_parts + parts)
                    + "\n  </g>\n"
                )

        chrome_group = ""
        chrome_coverage: dict[str, object] = {"rendered": [], "omitted": [], "diagnostics": []}
        a11y_role_attr = ""
        a11y_title_elems = ""
        if include_chrome:
            chrome_group, chrome_coverage = _render_chrome_groups(
                mapspec, geo_bounds, scaled_width, scaled_height, project,
                draw_plan=_g34_draw)
            # F14 D3：组件级降级回执进诊断流（词表校验 + 全局封顶同既有路径）
            for _code, _detail, _cid in chrome_coverage.get("diagnostics") or []:
                _emit_diag(_code, _detail, None, _cid)
            # W11 可访问性：publication 产物 role="img" + <title>/<desc>。
            # legacy 路径不注入（byte-stable）。
            _title_text = ""
            for _c in _resolve_components(mapspec):
                if _c.type == "title" and _c.enabled and _c.text:
                    _title_text = _c.text
                    break
            a11y_role_attr = ' role="img"'
            _t = _escape_svg_attr(_title_text or "WebGIS 专题地图导出")
            a11y_title_elems = (
                f"<title>{_t}</title><desc>WebGIS AI Agent 专题地图导出（矢量）</desc>"
            )

        if bounds_truncated and not any(item.get("code") == "features_truncated" for item in diagnostics):
            _emit_diag("features_truncated", detail=str(cap))
        # G34：地理图形裁剪到纸面地图槽（contain 留白 / crop 明确裁切，
        # 绝不越出纸面组件区域；clip 不改变 project 的等比语义）。
        _g34_defs = ""
        _g34_clip_attr = ""
        if _g34_draw is not None:
            _clip = _g34_draw["map_rect"]
            _clip_id = "g34-map-clip"
            _g34_defs = (
                f'<defs><clipPath id="{_clip_id}"><rect '
                f'x="{_fmt_num(float(_clip["x"]))}" y="{_fmt_num(float(_clip["y"]))}" '
                f'width="{_fmt_num(float(_clip["width"]))}" '
                f'height="{_fmt_num(float(_clip["height"]))}" /></clipPath></defs>'
            )
            _g34_clip_attr = f' clip-path="url(#{_clip_id})"'
        # G40：符号资产 defs（插入序确定；同 digest+params 已去重）。
        _symasset_defs_str = ""
        if _symasset_defs:
            _symasset_defs_str = (
                '<defs>' + "".join(_symasset_defs.values()) + '</defs>')
        _layer_degraded_attr = ""
        if _layer_render_failures:
            _reasons = "layer_render_failed"
            _layer_degraded_attr = (
                f' data-export-degraded="true" data-export-degraded-reason="{_reasons}"'
            )
        svg_output = f"""<svg{a11y_role_attr}{_layer_degraded_attr} width="{width_val}" height="{height_val}" viewBox="0 0 {viewbox_w} {viewbox_h}" xmlns="http://www.w3.org/2000/svg">{a11y_title_elems}{_g34_defs}{_symasset_defs_str}
  <rect width="100%" height="100%" fill="#ffffff" />
  <g class="mapspec-vector-layers"{_g34_clip_attr}>
    {elements_svg}
  </g>
{labels_group}{chrome_group}</svg>"""
        from app.services.flow_product.export import verify_flow_map_spec

        flow_verification = verify_flow_map_spec(mapspec, rendered_svg=svg_output)
        for issue in flow_verification["issues"]:
            _emit_diag(issue["code"], issue["detail"], issue["layer_id"])
        return SvgCompilation(
            svg=svg_output,
            diagnostics=diagnostics,
            feature_count=feature_count,
            truncated_features=truncated_features,
            timed_out=timed_out,
            rendered_component_types=chrome_coverage.get("rendered") or [],
            omitted_components=chrome_coverage.get("omitted") or [],
            flow_verification=flow_verification,
            raster_placements=raster_placements,
            print_layout_receipt=(_g34_draw or {}).get("_receipt") or {},
        )

    except _OperationCancelled:
        # P3：协作式取消不是编译失败 —— 降级桩会伪装成「成功降级图」，
        # 取消回执必须原样穿出（job 运行时统一收敛为 cancelled 终态）。
        raise
    except Exception as _compile_exc:
        if isinstance(print_layout, dict) and print_layout:
            # 作者计划编译失败必须诚实披露，不得伪装成一张空白成功图。
            _emit_diag("print_layout_compile_failed",
                       detail=f"{type(_compile_exc).__name__}: {str(_compile_exc)[:160]}")
        # P1 review fix：整函数 catch-all 的空白占位图不得伪装成一张"成功的
        # 空图" —— 任何路径（不止 print_layout）都以产物内
        # data-export-degraded 标记如实披露（与 3D 透视降级、report 超时
        # 占位同一词汇；词表内无"整链编译失败"码，故走产物内披露）。
        w_fallback = min(width, 16384) if isinstance(width, (int, float)) and width > 0 else 1200
        h_fallback = min(height, 16384) if isinstance(height, (int, float)) and height > 0 else 800
        return SvgCompilation(
            svg=f"""<svg data-export-degraded="true" data-export-degraded-reason="svg_compile_failed" width="{int(w_fallback)}" height="{int(h_fallback)}" viewBox="0 0 {int(w_fallback)} {int(h_fallback)}" xmlns="http://www.w3.org/2000/svg">
  <rect width="100%" height="100%" fill="#ffffff" />
  <g class="mapspec-vector-layers">
  </g>
</svg>""",
            diagnostics=diagnostics,
            feature_count=feature_count,
            truncated_features=truncated_features,
            timed_out=timed_out,
            print_layout_receipt=(
                {"status": "compile_failed", "page_id": page_id}
                if isinstance(print_layout, dict) and print_layout else {}),
        )

    finally:
        # 与 set 配对（异常路径同样还原）—— 嵌套/并发编译不泄漏 zoom。
        ACTIVE_EXPORT_ZOOM.reset(_zoom_token)

