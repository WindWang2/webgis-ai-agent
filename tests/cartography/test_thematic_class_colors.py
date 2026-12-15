"""分级类色与换带自愈的真实性（视觉闭环 QA Case 10 r6）。

偏态分布的分位断点让多个窄类的中点落到同一色阶（第 2、3 类同为 #fed976），
carto.color.separability 判 fail 后整条色带被换成 Viridis，而图例仍标着
请求的色带名——读者看到的颜色与图例标签对不上。
"""
from app.lib.cartography.palettes import COLOR_PALETTES
from app.lib.cartography.quality_loop import _apply_palette_change
from app.lib.cartography.thematic_spec import resolve_thematic_colors

# QA Case 10 r6 实测断点（demand_per_school，分位分级）
_SKEWED_BREAKS = [915.34, 1373.27, 1733.11, 1899.69, 2483.54, 3955.12]


def test_graduated_classes_never_share_a_colour_when_ramp_is_long_enough():
    colors = resolve_thematic_colors(
        "YlOrRd", 5, _SKEWED_BREAKS, _SKEWED_BREAKS[0], _SKEWED_BREAKS[-1])
    assert len(set(colors)) == 5
    ramp = COLOR_PALETTES["YlOrRd"]
    # 等距取色覆盖整条色带：首类最浅、末类最深、按色带顺序单调推进
    assert colors[0] == ramp[0] and colors[-1] == ramp[-1]
    indexes = [ramp.index(c) for c in colors]
    assert indexes == sorted(indexes)


def test_already_distinct_classes_keep_midpoint_sampling():
    # 无重复时行为逐字不变（中点采样是既有合同）
    even = [0, 20, 40, 60, 80, 100]
    assert resolve_thematic_colors("Blues", 5, even, 0, 100) == COLOR_PALETTES["Blues"]


def test_ramp_shorter_than_class_count_is_left_to_the_separability_repair():
    # 7 类 > 色带 5 色：无法凭空造出可分辨的第 6、7 色，保持原采样交给换带修复
    assert len(resolve_thematic_colors("Blues", 7, list(range(8)), 0, 7)) == 7


def test_palette_change_repair_relabels_legend_to_the_colours_actually_used():
    layer = {
        "legend_spec": {
            "type": "graduated", "palette": "OrRd", "palette_id": "OrRd",
            "palette_colors": ["#ffffb2", "#fed976", "#fed976", "#feb24c", "#f03b20"],
            "why": "",
        },
        "paint": {"color": {
            "method": "step", "default": "#ffffb2",
            "stops": [[1, "#fed976"], [2, "#fed976"], [3, "#feb24c"], [4, "#f03b20"]],
        }},
    }
    _apply_palette_change(layer, COLOR_PALETTES["Viridis"])
    legend = layer["legend_spec"]
    assert legend["palette_colors"] == COLOR_PALETTES["Viridis"]
    assert legend["palette"] == "Viridis"
    assert legend["palette_id"] == "Viridis"
    assert "OrRd" in legend["why"] and "Viridis" in legend["why"]
    assert layer["paint"]["color"]["default"] == "#440154"


def test_palette_change_keeps_label_when_colours_are_not_a_catalogue_ramp():
    legend = {"palette": "Set2", "palette_id": "Set2", "palette_colors": ["#111111", "#222222"]}
    layer = {"legend_spec": legend, "paint": {}}
    _apply_palette_change(layer, ["#333333", "#444444"])
    assert legend["palette"] == "Set2"
    assert "why" not in legend
