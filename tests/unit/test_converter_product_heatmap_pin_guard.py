"""#2570 产品决策 4：产品来源热图不得固化 visual_heatmap user pin（A4a）。

QA-25 case12 实证链：产品模板 primary heatmap → converter 把平台自主
构图的热图 pin 成「用户显式选择」，设计候选浮层据此冻结当前方案且
finalize 后不自闭合。修复：converter 对 algorithm=webgis_map_product
的热图不再 pin（表达计划仍按尺度计算，但 grammar-face 不冻结）。
"""
import pytest

from app.services.analysis_cartography_converter import (
    convert_analysis_to_mapspec_layer,
)

pytestmark = pytest.mark.cartography


def _dense_points_payload(algorithm: str) -> dict:
    return {
        "algorithm": algorithm,
        "type_hint": "heatmap",
        "geojson": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [
                        104.06 + (i % 25) * 0.01, 30.66 + (i // 25) * 0.01]},
                    "properties": {"name": f"p{i}"},
                }
                for i in range(600)
            ],
        },
        "metadata": {"render_type": "native", "palette": "turbo"},
    }


def _pinned_heatmap_window(layer: dict) -> bool:
    """representation 落笔为单一全域窗口且 REPR.PIN.HONORED = pin 生效。"""
    rep = layer.get("representation")
    if not isinstance(rep, dict):
        return False
    windows = rep.get("windows") or []
    return any(
        isinstance(w, dict)
        and "REPR.PIN.HONORED" in (w.get("reasonCodes") or w.get("reason_codes") or [])
        for w in windows
    )


def test_product_origin_heatmap_does_not_pin_user_wins():
    converted, _, _ = convert_analysis_to_mapspec_layer(
        _dense_points_payload("webgis_map_product"))
    assert converted.get("type") == "heatmap"
    assert not _pinned_heatmap_window(converted), (
        "平台自主构图的热图不得固化 visual_heatmap user pin"
        f"（representation={converted.get('representation')}）")


def test_user_tool_heatmap_pin_unchanged():
    """用户显式热图工具（非产品 origin）的 pin 保持既有 user-wins 行为。"""
    converted, _, _ = convert_analysis_to_mapspec_layer(
        _dense_points_payload("heatmap_data"))
    assert converted.get("type") == "heatmap"
    assert _pinned_heatmap_window(converted), (
        "用户显式热图的 user pin 必须保持（既有行为零变化）")


def test_cluster_hint_pin_still_wins_over_heatmap():
    """point_cluster hint 的 pin 优先级高于热图（既有语义不变）。"""
    payload = _dense_points_payload("webgis_map_product")
    payload["type_hint"] = "point_cluster"
    converted, _, _ = convert_analysis_to_mapspec_layer(payload)
    rep = converted.get("representation")
    windows = (rep or {}).get("windows") or []
    assert any(
        isinstance(w, dict) and w.get("mode") == "point_cluster"
        for w in windows
    ), f"cluster hint 必须落 point_cluster 窗口（rep={rep}）"
