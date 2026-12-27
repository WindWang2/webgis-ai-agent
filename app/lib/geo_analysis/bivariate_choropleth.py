"""Bivariate choropleth 产品粘连（qa-classic-gis Open-13） [NEW_FEATURE]。

converter 的 ``bivariate_choropleth`` 通道（ADR 语义色阵分类+legend+paint
单一投影）早已就绪，但没有任何 agent 面向工具发射其契约——type_hint 与
metadata(field_a/field_b/n/matrix/labels) 无从落地，通道无源。本模块是
最小薄粘连：校验字段 → 装配携带契约的 FeatureCollection，分类计算本身
由 converter 单一消费点执行（双端不双算）。
"""
from __future__ import annotations

from typing import Any, Dict

from app.lib.geo_processor.core import GeoAnalysisResult


def bivariate_choropleth_product(
    geojson: Dict[str, Any],
    *,
    field_x: str,
    field_y: str,
    label_x: str = "",
    label_y: str = "",
    n: int = 3,
    matrix: str = "BiPurpleOrange",
    method: str = "quantiles",
) -> GeoAnalysisResult:
    """装配双变量分级设色产品契约。

    输出 FC 原样携带输入要素（几何不动），顶层附 ``type_hint`` 与
    ``metadata`` 契约；缺数统计（任一字段非数值）即时计入 metadata
    披露——分类落格由 converter 统一执行，缺数格在那边落 -1/中性色。
    """
    if field_x == field_y:
        return GeoAnalysisResult(
            False, None, "双变量两字段必须不同",
            error_type="ValueError",
            correction_hint="选择两个不同的数值字段（如人均 GDP 与预期寿命）",
        )
    feats = (geojson or {}).get("features")
    if not isinstance(feats, list) or not feats:
        return GeoAnalysisResult(
            False, None, "输入不是有效 FeatureCollection",
            error_type="ValueError", correction_hint="提供含面要素的 GeoJSON",
        )

    def _finite(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")

    present_x = present_y = False
    missing = 0
    for f in feats:
        props = (f or {}).get("properties") or {}
        vx, vy = props.get(field_x), props.get(field_y)
        if _finite(vx):
            present_x = True
        if _finite(vy):
            present_y = True
        if not (_finite(vx) and _finite(vy)):
            missing += 1

    if not present_x:
        avail = sorted({k for f in feats[:20] for k in ((f or {}).get("properties") or {}) if k != "geometry"})[:12]
        return GeoAnalysisResult(
            False, None, f"字段 {field_x!r} 无有效数值",
            error_type="ValueError", correction_hint=f"可用字段: {avail}",
        )
    if not present_y:
        avail = sorted({k for f in feats[:20] for k in ((f or {}).get("properties") or {}) if k != "geometry"})[:12]
        return GeoAnalysisResult(
            False, None, f"字段 {field_y!r} 无有效数值",
            error_type="ValueError", correction_hint=f"可用字段: {avail}",
        )

    data = {
        "type": "FeatureCollection",
        "features": feats,
        "type_hint": "bivariate_choropleth",
        "metadata": {
            "field_a": field_x,
            "field_b": field_y,
            "label_a": label_x or field_x,
            "label_b": label_y or field_y,
            "n": int(n),
            "matrix": matrix,
            "method": method,
            "total_count": len(feats),
            "missing_count": missing,
        },
    }
    summary = (
        f"双变量产品装配: {len(feats)} 要素（{field_x} × {field_y}, n={n}, {matrix}）；"
        f"缺数 {missing} 要素将中性降级"
    )
    return GeoAnalysisResult(True, data, summary)
