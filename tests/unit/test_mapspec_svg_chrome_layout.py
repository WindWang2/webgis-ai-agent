"""The extracted SVG chrome helper preserves coordinates, escaping and coverage.

G04（#2000）：chrome 挪位以组件锚点为唯一门 —— 历史锚点保持历史坐标
（全局 ``constraint_layout`` 标记不再是门），非历史锚点按角比例落位。
"""
from xml.etree import ElementTree as ET

import pytest

from app.lib.cartography.render_scene import resolve_component
from app.lib.cartography.svg_marginalia import render_north_arrow, render_scale_bar
from app.services.mapspec_svg_chrome_layout import (
    _constraint_chrome_xy,
    _render_title_chrome,
)


def test_historical_anchors_keep_default_coordinates():
    """历史锚点 → None（默认坐标路径）；锚点唯一门下无 mapspec 输入。"""
    component = resolve_component({"id": "n", "type": "north_arrow", "position": "top-right"})
    assert _constraint_chrome_xy(component, "north_arrow", 800, 600, 20) is None


@pytest.mark.parametrize("kind, anchor, expected", [
    ("north_arrow", "bottom-left", (50.0, 550.0)),
    ("scale_bar", "top-left", (20.0, 40.0)),
    ("legend", "top-right", (620.0, 28.0)),
    ("categorical_legend", "top-right", (620.0, 28.0)),
    ("attribution", "top-right", (660.0, 34.0)),
    ("title", "bottom-left", (170.0, 580.0)),
    ("subtitle", "bottom-right", (630.0, 580.0)),
])
def test_anchor_coordinates_stay_unchanged(kind, anchor, expected):
    component = resolve_component({"id": "c", "type": kind, "position": anchor})
    assert _constraint_chrome_xy(component, kind, 800, 600, 20) == expected


def test_none_component_returns_none():
    assert _constraint_chrome_xy(None, "legend", 800, 600, 20) is None


def test_title_markup_escapes_text_and_reports_only_nonempty_types():
    title_text = '<script>alert("x")</script>&'
    title = resolve_component({"id": "t", "type": "title", "options": {"text": title_text}})
    subtitle = resolve_component({"id": "s", "type": "subtitle", "options": {"text": ""}})
    parts, rendered = _render_title_chrome(title, subtitle, 800, 600, 20)
    root = ET.fromstring(parts[0])
    assert rendered == ["title"]
    assert root.find("text").text == title_text
    assert root.find("script") is None
    assert "&lt;script&gt;" in parts[0]


def test_authored_north_and_scale_typography_reach_svg_text():
    north = ET.fromstring(render_north_arrow(
        50, 50, font_family="Noto Sans SC Embedded", font_size=14, font_weight="normal",
    ))
    north_text = north.find("text")
    assert north_text is not None
    assert north_text.get("font-family") == "Noto Sans SC Embedded"
    assert north_text.get("font-size") == "14"

    scale = ET.fromstring(render_scale_bar(
        10, 50, [0, 0, 1, 1], 800,
        font_family="Noto Sans SC Embedded", font_size=13, font_weight="normal",
    ))
    scale_text = scale.find("text")
    assert scale_text is not None
    assert scale_text.get("font-family") == "Noto Sans SC Embedded"
    assert scale_text.get("font-size") == "13"


def test_temporal_title_keeps_coverage_without_title_components():
    note = "时间: Day <1>（粒度 day，窗口 [2026-01-01 ~ 2026-01-02]）"
    parts, rendered = _render_title_chrome(None, None, 800, 600, 20, temporal_note=note)
    root = ET.fromstring(parts[0])
    assert rendered == ["subtitle"]
    assert "时间: Day <1>" in "".join(root.itertext())
    assert "2026-01-01" in parts[0] and "2026-01-02" in parts[0]
    assert "&lt;1&gt;" in parts[0]
    assert _render_title_chrome(None, None, 800, 600, 20) == ([], [])
