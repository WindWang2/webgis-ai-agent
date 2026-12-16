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


def _admin_fc():
    """行政区面的常见列：市级 ct_name 恒定、区级 dt_name 各异（QA r22 Case 5）。"""
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104 + i * 0.1, 30]},
             "properties": {"ct_name": "成都市", "ct_adcode": "510100",
                            "dt_name": name, "dt_adcode": code, "school_count": count}}
            for i, (name, code, count) in enumerate(
                [("武侯区", "510104", 79), ("锦江区", "510105", 42), ("双流区", "510116", 78)])
        ],
    }


class TestIndistinctLabelFields:
    def test_constant_text_field_is_rejected_when_a_per_feature_name_field_exists(self):
        spec, error = apply_label_template(_admin_fc(), "{ct_name}：{school_count} 所")
        assert spec is None
        assert "ct_name" in error["error"] and "'成都市'" in error["error"]
        assert "dt_name" in error["correction_hint"] and "{dt_name}" in error["correction_hint"]
        # 数据没被改动
        assert all("label_text" not in f["properties"] for f in _admin_fc()["features"])

    def test_template_that_already_carries_a_per_feature_name_is_accepted(self):
        data = _admin_fc()
        spec, error = apply_label_template(data, "{ct_name}{dt_name}：{school_count} 所")
        assert error is None and spec == {"field": "label_text"}
        assert data["features"][0]["properties"]["label_text"] == "成都市武侯区：79 所"

    def test_nothing_better_to_suggest_or_single_feature_is_not_rejected(self):
        only_constant = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None, "properties": {"city": "甲市", "n": i}}
            for i in range(3)
        ]}
        spec, error = apply_label_template(only_constant, "{city}：{n}")
        assert error is None and spec == {"field": "label_text"}
        single = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None,
             "properties": {"ct_name": "成都市", "dt_name": "武侯区", "n": 1}},
        ]}
        assert apply_label_template(single, "{ct_name}：{n}")[1] is None

    def test_constant_numeric_field_is_not_a_name_field(self):
        data = _admin_fc()
        for feature in data["features"]:
            feature["properties"]["year"] = 2023
        spec, error = apply_label_template(data, "{dt_name}（{year}）：{school_count} 所")
        assert error is None
        assert data["features"][1]["properties"]["label_text"] == "锦江区（2023）：42 所"


@pytest.mark.asyncio
async def test_create_thematic_map_rejects_city_name_on_district_labels(registry):
    out = await registry.dispatch("create_thematic_map", {
        "geojson": _admin_fc(), "field": "school_count", "method": "equal_interval", "k": 3,
        "label_template": "{ct_name}：{school_count} 所",
    })
    assert "error" in out and "ct_name" in out["error"]
    assert "dt_name" in out["correction_hint"]
