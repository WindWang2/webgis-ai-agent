"""map_product：数据驱动尺寸通道自动选择带数值的图例（QA Case 6/9）。"""
from app.services.gis_harness.tool_map_product import _size_legend_variant


def test_interpolate_radius_selects_size_legend():
    layer = {"paint": {"radius": {
        "method": "interpolate", "field": "nearby_count",
        "stops": [[1, 16], [12, 576]], "output_transform": "sqrt",
    }}}
    assert _size_legend_variant(layer) == "size"


def test_interpolate_width_selects_line_legend():
    layer = {"paint": {"width": {
        "method": "interpolate", "field": "weight", "stops": [[0, 1], [100, 9]],
    }}}
    assert _size_legend_variant(layer) == "line"


def test_constant_or_missing_channel_keeps_recipe_legend():
    assert _size_legend_variant({"paint": {"radius": 5}}) == ""
    assert _size_legend_variant({"paint": {"radius": {
        "method": "constant", "value": 5,
    }}}) == ""
    assert _size_legend_variant({}) == ""
    assert _size_legend_variant(None) == ""


def test_match_paint_infers_categorical_legend_without_changing_style():
    from app.services.gis_harness.tool_map_product import _categorical_legend_for_layer

    layer = {
        "id": "risk", "type": "fill", "label": "内涝风险分区",
        "paint": {"fill-color": [
            "match", ["get", "risk_level"],
            "高", "#d73027", "中", "#fc8d59", "低", "#fee08b", "#bdbdbd",
        ]},
    }
    legend = _categorical_legend_for_layer(layer)
    assert legend["field"] == "risk_level"
    assert legend["title"] == "内涝风险分区"
    assert [(c["key"], c["color"]) for c in legend["categories"]] == [
        ("高", "#d73027"), ("中", "#fc8d59"), ("低", "#fee08b"),
    ]


def test_constant_paint_uses_layer_id_fallback_and_existing_legend_wins():
    from app.services.gis_harness.tool_map_product import _categorical_legend_for_layer

    shelters = _categorical_legend_for_layer({
        "id": "emergency-shelters", "type": "circle",
        "paint": {"circle-color": "#0072b2"},
    })
    assert shelters["title"] == "emergency-shelters"
    assert shelters["categories"][0]["color"] == "#0072b2"
    existing = {"legend_spec": {"type": "graduated"}, "type": "circle"}
    assert _categorical_legend_for_layer(existing) is None


def test_cluster_window_is_detected_for_heatmap_suppression():
    from app.services.gis_harness.tool_map_product import _has_point_cluster_window

    assert _has_point_cluster_window({"representation": {"windows": [
        {"min_zoom": 0, "max_zoom": 14, "mode": "point_cluster"},
        {"min_zoom": 14, "max_zoom": 24, "mode": "raw"},
    ]}}) is True
    assert _has_point_cluster_window({"representation": {"windows": [
        {"min_zoom": 0, "max_zoom": 24, "mode": "raw"},
    ]}}) is False
    assert _has_point_cluster_window({}) is False
