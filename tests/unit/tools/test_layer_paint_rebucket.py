"""webgis_layer_upsert paint/layout 分桶归位（QA-25 Case-10 根因修复）。

LLM 高频把 line-cap/line-join 写进 paint——maplibre 里它们是 layout 属性，
style-spec 校验 error 级，前端 addLayer 静默吞错整层不上图、agent 零反馈。
写边界归位：paint 中发现的 layout 属性格式键移入 layout 并出具披露。
"""

from app.tools.cartography_tools import _rebucket_misplaced_layout_props


def test_line_cap_join_moved_from_paint_to_layout():
    layer = {
        "id": "x", "type": "line",
        "paint": {
            "line-color": ["get", "colour"], "line-width": 4.5,
            "line-cap": "round", "line-join": "round",
        },
    }
    out, corrections = _rebucket_misplaced_layout_props(dict(layer))
    assert "line-cap" not in out["paint"]
    assert "line-join" not in out["paint"]
    assert out["layout"]["line-cap"] == "round"
    assert out["layout"]["line-join"] == "round"
    assert out["paint"]["line-color"] == ["get", "colour"]
    assert corrections and any("line-cap" in c for c in corrections)


def test_correct_layer_untouched():
    layer = {
        "id": "x", "type": "line",
        "paint": {"line-color": "#fff", "line-width": 2, "line-offset": 3},
        "layout": {"line-cap": "round"},
    }
    out, corrections = _rebucket_misplaced_layout_props(dict(layer))
    assert out["paint"]["line-offset"] == 3
    assert out["layout"]["line-cap"] == "round"
    assert corrections == []


def test_layout_wins_on_conflict():
    """layout 已有同名键时不覆盖——agent 显式 layout 优先，paint 侧键丢弃并披露。"""
    layer = {
        "id": "x", "type": "line",
        "paint": {"line-cap": "butt"},
        "layout": {"line-cap": "round"},
    }
    out, corrections = _rebucket_misplaced_layout_props(dict(layer))
    assert out["layout"]["line-cap"] == "round"
    assert "line-cap" not in out["paint"]
    assert corrections


def test_circle_type_rebuckets_nothing_line_specific():
    """跨类型不误伤：circle 层 paint 里不会出现 line 布局键的合法场景。"""
    layer = {"id": "c", "type": "circle", "paint": {"circle-radius": 4}}
    out, corrections = _rebucket_misplaced_layout_props(dict(layer))
    assert out["paint"]["circle-radius"] == 4
    assert corrections == []
