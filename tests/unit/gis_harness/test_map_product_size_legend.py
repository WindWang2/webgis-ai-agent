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
