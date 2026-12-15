"""label_template（[NEW_FEATURE]，视觉闭环 QA Case 2 缺口 G）契约测试。"""
import pytest

from app.lib.cartography.label_template import (
    apply_label_template,
    render_label_template,
    template_fields,
)
from app.tools.registry import ToolRegistry
from app.tools.cartography import register_cartography_tools


@pytest.fixture
def registry():
    r = ToolRegistry()
    register_cartography_tools(r)
    return r


def _fc():
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104, 30]},
             "properties": {"name": "甲区", "count": 90}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.1, 30.1]},
             "properties": {"name": "乙区", "count": 79}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.2, 30.2]},
             "properties": {"name": "丙区", "count": 20}},
        ],
    }


class TestRenderLabelTemplate:
    def test_fields_deduped_in_order(self):
        assert template_fields("{a}-{b}-{a}") == ["a", "b"]

    def test_basic_render(self):
        assert render_label_template("{name}：{count} 所", {"name": "甲区", "count": 90}) == "甲区：90 所"

    def test_null_value_renders_empty_not_none(self):
        assert render_label_template("{name}：{count}", {"name": "甲区", "count": None}) == "甲区："

    def test_missing_value_renders_empty(self):
        assert render_label_template("{name}{other}", {"name": "甲区"}) == "甲区"

    def test_long_text_truncated_with_ellipsis(self):
        out = render_label_template("{name}", {"name": "超" * 200})
        assert len(out) == 120
        assert out.endswith("…")

    def test_whitespace_collapsed(self):
        assert render_label_template("{a}\n{b}", {"a": "x", "b": "y"}) == "x y"

    def test_cjk_and_unit_suffixed_fields_are_placeholders(self):
        # 年鉴列名常是中文并带单位括注（QA Case 10 r7：{年末总人口(万人)} 没被
        # 识别为占位符，花括号原样留在了地图标签里）
        assert template_fields("{dt_name}：{年末总人口(万人)}万人｜{school_count}") == [
            "dt_name", "年末总人口(万人)", "school_count"]
        assert render_label_template(
            "{年末总人口(万人)}万人", {"年末总人口(万人)": 90.5}) == "90.5万人"

    def test_floats_are_rounded_for_legibility(self):
        # str(value) 把 3.95123654173213 整串写上地图，标签互相压盖
        props = {"ratio": 3.95123654173213, "pop": 119024.90043504, "whole": 49.0,
                 "tiny": 0.004, "bad": float("nan"), "n": 49, "inf": float("inf")}
        assert render_label_template("{ratio}", props) == "3.95"
        assert render_label_template("{pop}", props) == "119024.9"
        assert render_label_template("{whole}", props) == "49"
        assert render_label_template("{tiny}", props) == "0.004"
        assert render_label_template("{n}", props) == "49"
        assert render_label_template("x{bad}{inf}", props) == "x"


class TestApplyLabelTemplate:
    def test_derives_label_text_on_every_feature(self):
        data = _fc()
        spec, err = apply_label_template(data, "{name}：{count} 所")
        assert err is None
        assert spec == {"field": "label_text"}
        texts = [f["properties"]["label_text"] for f in data["features"]]
        assert texts == ["甲区：90 所", "乙区：79 所", "丙区：20 所"]

    def test_unknown_field_rejected_with_available_hint(self):
        data = _fc()
        spec, err = apply_label_template(data, "{name}：{school_count}")
        assert spec is None
        assert "school_count" in err["error"]
        assert "count" in err["correction_hint"]
        # 拒绝时不改动数据
        assert all("label_text" not in f["properties"] for f in data["features"])

    def test_cjk_placeholder_for_missing_field_is_rejected(self):
        spec, err = apply_label_template(_fc(), "{县名}：{count}")
        assert spec is None
        assert "县名" in err["error"]
        assert "name" in err["correction_hint"]

    def test_empty_and_placeholderless_rejected(self):
        assert apply_label_template(_fc(), "")[1] is not None
        assert apply_label_template(_fc(), "   ")[1] is not None
        assert apply_label_template(_fc(), "没有占位符")[1] is not None


@pytest.mark.asyncio
async def test_create_thematic_map_with_label_template(registry):
    out = await registry.dispatch("create_thematic_map", {
        "geojson": _fc(), "field": "count", "method": "equal_interval", "k": 3,
        "label_template": "{name}：{count} 所",
    })
    assert "error" not in out
    assert out["label"] == {"field": "label_text"}
    texts = [f["properties"]["label_text"] for f in out["geojson"]["features"]]
    assert texts == ["甲区：90 所", "乙区：79 所", "丙区：20 所"]
    # 分级设色主链路不受影响
    assert out["legend_spec"]["type"] == "graduated"


@pytest.mark.asyncio
async def test_create_thematic_map_rejects_bad_template(registry):
    out = await registry.dispatch("create_thematic_map", {
        "geojson": _fc(), "field": "count", "method": "equal_interval", "k": 3,
        "label_template": "{name}：{nope}",
    })
    assert "error" in out
    assert "nope" in out["error"]


@pytest.mark.asyncio
async def test_create_thematic_map_without_template_unchanged(registry):
    out = await registry.dispatch("create_thematic_map", {
        "geojson": _fc(), "field": "count", "method": "equal_interval", "k": 3,
    })
    assert "label" not in out
    assert all("label_text" not in f["properties"] for f in out["geojson"]["features"])
