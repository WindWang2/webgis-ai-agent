"""map_local_yearbook_choropleth 的多指标入参（视觉闭环 QA Case 10）。"""
import pytest

from app.tools import local_stats
from app.tools.local_stats import register_local_stats_tools
from app.tools.registry import ToolRegistry


@pytest.fixture
def _tool(monkeypatch):
    """注册后的真实工具函数（数据源打桩：不读本地 sqlite）。"""
    calls = {}

    def _query(**kw):
        calls["query"] = kw
        return {"rows": [{"adcode": "510104", "county": "锦江区", "indicators": {}}]}

    def _children(region, level, **kw):
        calls["children"] = (region, level, kw)
        return {"type": "FeatureCollection", "features": []}

    def _build(rows, boundaries, indicator, *, year=None, carry_indicators=()):
        calls["build"] = (indicator, tuple(carry_indicators), year)
        return {"count": 1}

    monkeypatch.setattr(local_stats, "query_county_panel", _query)
    monkeypatch.setattr("app.tools.local_admin.query_child_districts", _children)
    monkeypatch.setattr("app.services.local_yearbook.build_yearbook_choropleth", _build)
    registry = ToolRegistry()
    register_local_stats_tools(registry)
    calls["fn"] = registry.get("map_local_yearbook_choropleth")
    assert calls["fn"] is not None
    return calls

def test_string_indicator_keeps_legacy_single_call_shape(_tool):
    out = _tool["fn"]("成都市", "普通小学学校数", year=2023, region_level="city")
    assert out == {"count": 1}
    assert _tool["query"]["indicators"] == ["普通小学学校数"]
    assert _tool["build"] == ("普通小学学校数", (), 2023)


def test_list_indicator_first_classifies_rest_carry(_tool):
    out = _tool["fn"]("成都市", [" 普通小学学校数 ", "普通小学在校生数", "普通小学学校数"],
                      year=2023, region_level="city")
    assert out == {"count": 1}
    assert _tool["query"]["indicators"] == ["普通小学学校数", "普通小学在校生数"]
    assert _tool["build"] == ("普通小学学校数", ("普通小学在校生数",), 2023)


def test_multi_indicator_result_points_to_ratio_compute(_tool, monkeypatch):
    monkeypatch.setattr(
        "app.services.local_yearbook.build_yearbook_choropleth",
        lambda *args, **kwargs: {"count": 1, "result_ref": "ref:yearbook-test"},
    )
    out = _tool["fn"](
        "成都市", ["普通小学在校生数(人)", "普通小学学校数(个)"],
        year=2023, region_level="city",
    )
    action = out["next_action"]
    assert action["tool"] == "field_compute_preview"
    assert action["arguments"]["source_ref"] == "ref:yearbook-test"
    assert action["arguments"]["columns"][0]["expression"] == (
        "{普通小学在校生数(人)} / {普通小学学校数(个)}"
    )


def test_empty_indicator_list_is_a_self_correcting_error(_tool):
    out = _tool["fn"]("成都市", ["", "  "], year=2023)
    assert out["error"]
    assert "indicator" in out["correction_hint"]
    assert "query" not in _tool


def test_ratio_next_action_is_role_aware_when_supply_comes_first(_tool, monkeypatch):
    """视觉闭环 QA Case 10：意图层按「需求在前、供给在后」给指标，但模型可能
    反序书写——比率的分子/分母按角色识别，不能跟着书写顺序算反。"""
    monkeypatch.setattr(
        "app.services.local_yearbook.build_yearbook_choropleth",
        lambda *args, **kwargs: {"count": 1, "result_ref": "ref:yearbook-test"},
    )
    out = _tool["fn"](
        "成都市", ["普通小学学校数(个)", "年末总人口(万人)", "普通小学在校生数(人)"],
        year=2023, region_level="city",
    )
    column = out["next_action"]["arguments"]["columns"][0]
    assert column["expression"] == "{普通小学在校生数(人)} / {普通小学学校数(个)}"
    assert "YlOrRd" in out["next_action"]["instruction"]
