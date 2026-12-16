"""年鉴专题制图模板（ADR-0340 WP2）—— 查询结果 + 制图规范 → MapSpec 草稿。

三模板（``TEMPLATES`` 闭词表）：

- ``build_choropleth``：分级统计图 —— 复用
  ``local_yearbook.build_yearbook_choropleth`` 的行政区连接与 quantile
  class breaks（分级口径沿既有实现，不新造算法），fill 层 paint 用仓内
  ``{"method": "step", ...}`` 表达式约定 + ``graduated`` legend_spec；
- ``build_share``：占比图（donut）—— 屏幕空间 ``chart_panel`` 组件
  （``options.chart`` 载荷契约，``svg_charts.render_chart_panel`` 消费）；
- ``build_ranked``：排名图（bar）—— 同 chart_panel 通道，值降序 +
  有界截断（12 类，与 ``svg_charts.MAX_BARS`` 同帽）。

**确定性**：同输入两次输出逐字节相同 —— 区域键排序、浮点不抖动、
草稿内零时间戳/零随机源（时间戳只出现在调用方的产物层）。

**诚实披露**（WP2 红线）：零方差 / 空值主导 / 极值主导**不产假分级** ——
零方差返回 ``choropleth_zero_variance`` 披露且 legend_spec=None（不编造
区间）；空值主导 / 极值主导返回披露码、分级仅基于非空真值。全部披露码
闭词表见 ``DISCLOSURE_CODES``（与 WP4 qa.py 共享同一词表常量）。
"""
from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple, TypedDict

from app.services.local_yearbook import (
    _CHOROPLETH_BLUES,
    build_yearbook_choropleth,
    _pick_indicator_value,
)


class YearbookChartPoint(TypedDict):
    """chart_panel 载荷单点（donut/bar 共用）。"""

    name: str
    value: float


class YearbookDisclosure(TypedDict):
    """模板层披露条目（code 闭词表 = DISCLOSURE_CODES）。"""

    code: str
    detail: str


class TemplateSummary(TypedDict, total=False):
    """逐模板 summary（键集随模板不同，total=False 允许子集）。"""

    indicator: str
    year: Optional[int]
    matched: int
    features: int
    classes: int
    regions: int
    total: float
    ranked_total: int


class TemplateBuildResult(TypedDict):
    """``build_map`` 结果包络（mapspec 内部形状归 MapSpec 编译器所有）。"""

    template: str
    mapspec: Dict[str, object]
    legend_spec: Optional[Dict[str, object]]
    disclosures: List[YearbookDisclosure]
    summary: TemplateSummary

#: 模板词表（路由与前端同源）。
TEMPLATES: Tuple[str, ...] = ("choropleth", "share", "ranked")

#: 披露码闭词表（WP2 模板层产码；WP4 qa 消费同一词表）。
DISCLOSURE_CODES: Tuple[str, ...] = (
    "choropleth_zero_variance",
    "choropleth_null_dominant",
    "choropleth_outlier_dominant",
    "share_total_nonpositive",
    "ranked_capped_12",
    "label_collision",
    "ramp_low_contrast",
)

#: 空值主导判定：非空占比 < 50%。
NULL_DOMINANT_RATIO = 0.5
#: 极值主导判定：max ≥ 10 × median 且样本 ≥ 4（分位数对尾部稳健）。
OUTLIER_DOMINANT_RATIO = 10.0
OUTLIER_MIN_SAMPLES = 4
#: 排名图类目帽（与 svg_charts.MAX_BARS 同值，超额在模板层显式截断披露）。
RANKED_MAX_CATEGORIES = 12
#: 分级图标注预算（top_n 上界；全量标注在多边形拥挤场景必遮挡 → WP4 门）。
CHOROPLETH_LABEL_TOP_N = 8

#: 占比 / 排名图 donut/bar 载荷单序列点帽（与 svg_charts.MAX_POINTS 一致）。
CHART_MAX_POINTS = 64

#: 无数据填充色（与 local_yearbook legend nodata 色一致）。
_NODATA_COLOR = "#e5e7eb"


class TemplateError(Exception):
    """typed 模板构造错误（路由映射 400；code 为闭词表）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if number == number else None
    if isinstance(value, str):
        text = value.replace(",", "").replace("，", "").strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return number if number == number else None
    return None


def extract_series(
    rows: Sequence[Dict[str, object]],
    indicator: str,
    *,
    region_key: str = "county",
) -> List[Tuple[str, Optional[float]]]:
    """查询行 → [(区域名, 指标值|None)]（按区域名排序 —— 确定性基座）。

    值解析与 ``local_yearbook`` 同口径（精确 key 优先 + 大小写不敏感
    子串回退）。``region_key`` 允许 county / name / adcode（township 行
    用 name，panel 行用 county）。
    """
    needle = str(indicator or "").strip()
    if not needle:
        raise TemplateError("yearbook_indicator_required", "indicator 不能为空")
    series: List[Tuple[str, Optional[float]]] = []
    seen: Dict[str, None] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get(region_key) or row.get("name") or row.get("county") or "").strip()
        if not name:
            continue
        key = name
        if key in seen:
            # 同名区域取先出现的行（输入顺序即查询顺序 —— 确定性）。
            continue
        seen[key] = None
        indicators = row.get("indicators") if isinstance(row.get("indicators"), dict) else {}
        series.append((name, _pick_indicator_value(indicators, needle)))
    series.sort(key=lambda item: item[0])
    return series


def value_disclosures(
    values: List[float],
    *,
    matched: int,
    total: int,
) -> List[YearbookDisclosure]:
    """值集 → 披露码列表（零方差 / 空值主导 / 极值主导；detail 可读）。"""
    disclosures: List[YearbookDisclosure] = []
    if total > 0 and matched < total * NULL_DOMINANT_RATIO:
        disclosures.append({
            "code": "choropleth_null_dominant",
            "detail": f"非空值 {matched}/{total}（占比 "
                      f"{matched / total:.0%} < {NULL_DOMINANT_RATIO:.0%}）",
        })
    if values:
        vmax, vmin = max(values), min(values)
        if len(values) >= 2 and vmax == vmin:
            disclosures.append({
                "code": "choropleth_zero_variance",
                "detail": f"全部 {len(values)} 个非空值相等（{vmax:g}）——"
                          "无有效分级，不产假图例",
            })
        elif len(values) >= OUTLIER_MIN_SAMPLES:
            med = statistics.median(values)
            if med > 0 and vmax >= med * OUTLIER_DOMINANT_RATIO:
                disclosures.append({
                    "code": "choropleth_outlier_dominant",
                    "detail": f"max {vmax:g} ≥ {OUTLIER_DOMINANT_RATIO:g}×"
                              f"median {med:g}——分级被极值主导，阅读需披露",
                })
    return disclosures


def _fc_values(fc: Dict[str, object], field: str) -> Tuple[List[float], int, int]:
    """join 后 FeatureCollection → (非空值集, matched, total)。"""
    features = fc.get("features") if isinstance(fc.get("features"), list) else []
    values: List[float] = []
    matched = 0
    for feature in features:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
        raw = props.get(field)
        value = raw if isinstance(raw, float) else _as_float(raw)
        if value is not None:
            values.append(value)
            matched += 1
    return values, matched, len(list(features))


def _step_paint(
    field: str,
    breaks: List[float],
    colors: List[str],
) -> Dict[str, object]:
    """breaks + 色带 → step paint 表达式（仓内约定，SVG 编译器直读）。

    图例第 j 档 = ``[breaks[j], breaks[j+1])`` 用 ``colors[j]``；step 语义
    （``prop_val >= thresh`` 取最后命中 stop）→ 首档由 default 承载，
    stops = (breaks[i], colors[i]) for i in 1..n-2。
    """
    stops = [
        [breaks[i], colors[i]]
        for i in range(1, len(breaks))
        if i < len(colors)
    ]
    return {
        "method": "step",
        "field": field,
        "stops": stops,
        "default": colors[0] if colors else "#cbd5e1",
        "nodata": _NODATA_COLOR,
    }


def build_choropleth(
    rows: Sequence[Dict[str, object]],
    boundaries: Dict[str, object],
    indicator: str,
    *,
    year: Optional[int] = None,
    classes: int = 5,
    palette: str = "Blues",
    title: str = "",
    label_field: str = "dt_name",
    shared_breaks: Optional[Sequence[float]] = None,
) -> TemplateBuildResult:
    """分级统计图模板 → {template, mapspec, legend_spec, disclosures, summary}。

    连接与分级复用 ``build_yearbook_choropleth``（quantile class breaks
    既有口径）；零方差不产假图例（legend_spec=None + 披露码）。
    ``shared_breaks``（批量面）：跨区域同指标共享的分级断点（批量执行器
    用全体区域值集统一 quantile 计算）——传入时 legend/paint 直接采用，
    单图缺省 None = 逐区域独立分级（既有行为不变）。
    """
    joined = build_yearbook_choropleth(
        list(rows), boundaries, indicator, year=year)
    if "error" in joined:
        raise TemplateError(
            "yearbook_boundaries_invalid",
            str(joined.get("error") or "行政区边界不可用"))
    field = str(indicator).strip() or "value"
    values, matched, total = _fc_values(joined.get("data") or {}, field)
    disclosures = value_disclosures(values, matched=matched, total=total)
    zero_variance = any(d["code"] == "choropleth_zero_variance" for d in disclosures)
    legend = joined.get("legend_spec")
    if zero_variance:
        legend = None
    elif shared_breaks is not None and len(shared_breaks) >= 2:
        # 共享分级：legend 以传入断点重建（色档沿调色板取前 n 类）。
        breaks_list = [float(b) for b in shared_breaks]
        n_classes = max(1, len(breaks_list) - 1)
        legend = {
            "type": "graduated",
            "field": field,
            "title": str(indicator).strip(),
            "breaks": breaks_list,
            "palette": palette,
            "palette_colors": list(_CHOROPLETH_BLUES)[-n_classes:],
            "method": "quantile",
            "nodata": {"color": _NODATA_COLOR, "label": "无数据"},
        }
    elif isinstance(legend, dict):
        # 制图规范覆盖：色带名与分级数沿请求（legend 仍以既有 breaks 为准）。
        legend = dict(legend)
        if palette:
            legend["palette"] = palette
    has_legend = isinstance(legend, dict)
    colors = list((legend or {}).get("palette_colors") or [])
    breaks = list((legend or {}).get("breaks") or [])
    layer: Dict[str, object] = {
        "id": "yearbook-choropleth",
        "source": "yearbook",
        "type": "fill",
        "paint": {
            "fill-color": (
                _step_paint(field, breaks, colors)
                if has_legend and breaks and colors
                else {"method": "constant", "value": "#9ecae1"}
            ),
            "fill-opacity": 0.85,
            "fill-outline-color": "#64748b",
        },
        "legend_spec": legend,
        "label": {
            "field": label_field,
            "size": 10,
            "color": "#0f172a",
            "haloColor": "#ffffff",
            "haloWidth": 1,
            "mode": "top_n",
            "topN": CHOROPLETH_LABEL_TOP_N,
        },
        "visible": True,
    }
    draft: Dict[str, object] = {
        "version": "1.0",
        "sources": {"yearbook": {"type": "geojson", "inlineData": joined.get("data")}},
        "layers": [layer],
    }
    return {
        "template": "choropleth",
        "mapspec": draft,
        "legend_spec": legend,
        "disclosures": disclosures,
        "summary": {
            "indicator": field,
            "year": year,
            "matched": matched,
            "features": total,
            "classes": (len(breaks) - 1) if has_legend and len(breaks) >= 2 else 0,
        },
    }


def _chart_points(
    series: List[Tuple[str, Optional[float]]],
    *,
    max_categories: int,
    cap_code: Optional[str],
) -> Tuple[List[YearbookChartPoint], List[YearbookDisclosure]]:
    """排序序列 → chart 载荷点集（截断在模板层显式披露，不静默丢类目）。"""
    disclosures: List[YearbookDisclosure] = []
    points: List[YearbookChartPoint] = []
    for name, value in series:
        if value is None:
            continue
        points.append({"name": name, "value": round(float(value), 4)})
    if len(points) > max_categories:
        disclosures.append({
            "code": cap_code or "ranked_capped_12",
            "detail": f"类目 {len(points)} → {max_categories}（模板层显式截断）",
        })
        points = points[:max_categories]
    return points, disclosures


def build_share(
    rows: Sequence[Dict[str, object]],
    indicator: str,
    *,
    region_key: str = "county",
    title: str = "",
) -> TemplateBuildResult:
    """占比图模板（donut）→ 各区域指标占总量的百分比。

    总量 ≤ 0 → typed ``share_total_nonpositive``（占比无定义，不假绿）。
    """
    needle = str(indicator or "").strip()
    if not needle:
        raise TemplateError("yearbook_indicator_required", "indicator 不能为空")
    series = extract_series(rows, needle, region_key=region_key)
    values = [v for _, v in series if v is not None and v > 0]
    total = sum(values)
    if total <= 0:
        raise TemplateError(
            "share_total_nonpositive",
            f"指标 {needle!r} 非正值合计 {total:g}——占比无定义")
    disclosures: List[YearbookDisclosure] = []
    points: List[YearbookChartPoint] = []
    for name, value in series:
        if value is None or value <= 0:
            continue
        share = round(float(value) / total * 100.0, 4)
        points.append({"name": name, "value": share})
    if len(points) > CHART_MAX_POINTS:
        disclosures.append({
            "code": "ranked_capped_12",
            "detail": f"类目 {len(points)} → {CHART_MAX_POINTS}（载荷帽）",
        })
        points = points[:CHART_MAX_POINTS]
    chart = {
        "kind": "donut",
        "title": title or f"{needle} 占比（%）",
        "data": points,
    }
    draft: Dict[str, object] = {
        "version": "1.0",
        "sources": {},
        "layers": [],
        "layout": {
            "components": [{
                "id": "yearbook-share",
                "type": "chart_panel",
                "position": "top-right",
                "options": {"chart": chart},
            }],
        },
    }
    return {
        "template": "share",
        "mapspec": draft,
        "legend_spec": None,
        "disclosures": disclosures,
        "summary": {
            "indicator": needle,
            "regions": len(points),
            "total": round(total, 4),
        },
    }


def build_ranked(
    rows: Sequence[Dict[str, object]],
    indicator: str,
    *,
    region_key: str = "county",
    title: str = "",
) -> TemplateBuildResult:
    """排名图模板（bar，值降序）→ 有界 12 类（超额显式披露）。"""
    needle = str(indicator or "").strip()
    if not needle:
        raise TemplateError("yearbook_indicator_required", "indicator 不能为空")
    series = extract_series(rows, needle, region_key=region_key)
    ranked = [item for item in series if item[1] is not None]
    ranked.sort(key=lambda item: item[1], reverse=True)
    points, disclosures = _chart_points(
        ranked, max_categories=RANKED_MAX_CATEGORIES,
        cap_code="ranked_capped_12")
    chart = {
        "kind": "bar",
        "title": title or f"{needle} 排名",
        "data": points,
    }
    draft: Dict[str, object] = {
        "version": "1.0",
        "sources": {},
        "layers": [],
        "layout": {
            "components": [{
                "id": "yearbook-ranked",
                "type": "chart_panel",
                "position": "top-right",
                "options": {"chart": chart},
            }],
        },
    }
    return {
        "template": "ranked",
        "mapspec": draft,
        "legend_spec": None,
        "disclosures": disclosures,
        "summary": {
            "indicator": needle,
            "regions": len(points),
            "ranked_total": len(ranked),
        },
    }


def build_map(
    template: str,
    rows: Sequence[Dict[str, object]],
    indicator: str,
    boundaries: Optional[Dict[str, object]] = None,
    *,
    year: Optional[int] = None,
    classes: int = 5,
    palette: str = "Blues",
    region_key: str = "county",
    title: str = "",
    shared_breaks: Optional[Sequence[float]] = None,
) -> TemplateBuildResult:
    """分派入口（template 词表闭集合；词表外 typed 拒绝）。"""
    if template not in TEMPLATES:
        raise TemplateError(
            "yearbook_template_invalid",
            f"template {template!r} 词表外（{'|'.join(TEMPLATES)}）")
    if template == "choropleth":
        if boundaries is None:
            raise TemplateError(
                "yearbook_boundaries_required",
                "choropleth 模板需要行政区边界（boundaries）")
        return build_choropleth(
            rows, boundaries, indicator, year=year, classes=classes,
            palette=palette, title=title, label_field="dt_name",
            shared_breaks=shared_breaks)
    if template == "share":
        return build_share(rows, indicator, region_key=region_key, title=title)
    return build_ranked(rows, indicator, region_key=region_key, title=title)


__all__ = [
    "CHOROPLETH_LABEL_TOP_N",
    "DISCLOSURE_CODES",
    "NULL_DOMINANT_RATIO",
    "OUTLIER_DOMINANT_RATIO",
    "RANKED_MAX_CATEGORIES",
    "TEMPLATES",
    "TemplateError",
    "build_choropleth",
    "build_map",
    "build_ranked",
    "build_share",
    "extract_series",
    "value_disclosures",
]
