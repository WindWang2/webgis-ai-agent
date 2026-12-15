"""年鉴专题制图模板（ADR-0340 WP2）单元测试。

覆盖面：三模板构造（choropleth / share / ranked）、确定性（两次输出
逐字节相同）、分级口径沿既有 quantile breaks、诚实披露码（零方差 /
空值主导 / 极值主导 / 类目截断）、typed 词表外拒绝、MapSpec 草稿可过
schema 校验与 SVG 编译（既有链冒烟）。

全部纯 dict fixture（零 DB / 零 PostGIS），与 test_yearbook_choropleth
同风格。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

import pytest

from app.services.local_cartography.templates import (
    DISCLOSURE_CODES,
    TEMPLATES,
    TemplateError,
    build_choropleth,
    build_map,
    build_ranked,
    build_share,
)

_IND = "地区生产总值(亿元)"


def _rows(values: List[Any]) -> List[Dict[str, Any]]:
    """panel 行 fixture（adcode + county + indicators）。"""
    rows = []
    for index, value in enumerate(values):
        rows.append({
            "adcode": f"5101{index:02d}",
            "county": f"区{index}",
            "indicators": {_IND: value},
        })
    return rows


def _boundaries(names: List[str]) -> Dict[str, Any]:
    """与 _rows 配套的 FeatureCollection（adcode 连接 + 名称回退）。"""
    features = []
    for index, name in enumerate(names):
        features.append({
            "type": "Feature",
            "properties": {
                "dt_adcode": f"5101{index:02d}",
                "dt_name": name,
            },
            "geometry": {"type": "Polygon", "coordinates": [
                [[index, 0], [index + 1, 0], [index + 1, 1], [index, 0]]],
            },
        })
    return {"type": "FeatureCollection", "features": features}


# ── 分级图 ───────────────────────────────────────────────────────────────


def test_choropleth_builds_graduated_mapspec():
    result = build_choropleth(
        _rows([120.5, 80.2, 60.1, 45.0, 30.3]),
        _boundaries([f"区{i}" for i in range(5)]), _IND, year=2020)
    assert result["template"] == "choropleth"
    assert result["disclosures"] == []
    draft = result["mapspec"]
    assert draft["version"] == "1.0"
    source = draft["sources"]["yearbook"]
    assert source["type"] == "geojson" and "inlineData" in source
    layer = draft["layers"][0]
    assert layer["type"] == "fill" and layer["source"] == "yearbook"
    paint = layer["paint"]["fill-color"]
    assert paint["method"] == "step" and paint["field"] == _IND
    assert paint["nodata"] == "#e5e7eb"
    legend = result["legend_spec"]
    assert legend["type"] == "graduated" and legend["method"] == "quantile"
    assert len(legend["breaks"]) >= 2
    assert legend["breaks"][0] == 30.3 and legend["breaks"][-1] == 120.5
    # stops 与既有 class breaks 对齐：首档 default，后续逐档 break。
    assert paint["stops"][0][0] == legend["breaks"][1]
    assert paint["default"] == legend["palette_colors"][0]


def test_choropleth_zero_variance_discloses_not_fake_classes():
    result = build_choropleth(
        _rows([100.0, 100.0, 100.0, 100.0]),
        _boundaries([f"区{i}" for i in range(4)]), _IND)
    codes = [d["code"] for d in result["disclosures"]]
    assert codes == ["choropleth_zero_variance"]
    assert result["legend_spec"] is None
    paint = result["mapspec"]["layers"][0]["paint"]["fill-color"]
    assert paint["method"] == "constant"


def test_choropleth_null_dominant_discloses():
    rows = _rows([10.0, 20.0, None, None, None])
    result = build_choropleth(rows, _boundaries([f"区{i}" for i in range(5)]), _IND)
    codes = [d["code"] for d in result["disclosures"]]
    assert "choropleth_null_dominant" in codes
    # 分级仍基于非空真值（2 个非空 → 2 档有效 breaks）。
    assert result["legend_spec"]["breaks"] == [10.0, 20.0]


def test_choropleth_outlier_dominant_discloses():
    result = build_choropleth(
        _rows([1000.0, 10.0, 11.0, 12.0, 13.0]),
        _boundaries([f"区{i}" for i in range(5)]), _IND)
    codes = [d["code"] for d in result["disclosures"]]
    assert "choropleth_outlier_dominant" in codes
    assert result["legend_spec"] is not None


def test_choropleth_invalid_boundaries_typed_reject():
    with pytest.raises(TemplateError) as excinfo:
        build_choropleth(_rows([1.0, 2.0]), {"error": "x"}, _IND)
    assert excinfo.value.code == "yearbook_boundaries_invalid"


def test_choropleth_mapspec_compiles_via_existing_chain():
    pytest.importorskip("app.services.mapspec_to_svg")
    from app.services.mapspec_to_svg import compile_mapspec_to_svg

    result = build_choropleth(
        _rows([120.5, 80.2, 60.1, 45.0, 30.3]),
        _boundaries([f"区{i}" for i in range(5)]), _IND)
    svg = compile_mapspec_to_svg(result["mapspec"], width=400, height=300)
    assert isinstance(svg, str) and "<svg" in svg


# ── 占比图 ───────────────────────────────────────────────────────────────


def test_share_builds_donut_chart_panel():
    result = build_share(_rows([60.0, 30.0, 10.0]), _IND)
    assert result["template"] == "share"
    comp = result["mapspec"]["layout"]["components"][0]
    assert comp["type"] == "chart_panel"
    chart = comp["options"]["chart"]
    assert chart["kind"] == "donut"
    shares = {p["name"]: p["value"] for p in chart["data"]}
    assert shares["区0"] == 60.0 and shares["区1"] == 30.0 and shares["区2"] == 10.0


def test_share_total_nonpositive_typed_reject():
    with pytest.raises(TemplateError) as excinfo:
        build_share(_rows([-1.0, -2.0]), _IND)
    assert excinfo.value.code == "share_total_nonpositive"
    assert excinfo.value.code in DISCLOSURE_CODES


# ── 排名图 ───────────────────────────────────────────────────────────────


def test_ranked_sorts_desc_and_bounded():
    values = [5.0, 30.0, 10.0, 20.0]
    result = build_ranked(_rows(values), _IND)
    points = result["mapspec"]["layout"]["components"][0]["options"]["chart"]["data"]
    assert [p["value"] for p in points] == [30.0, 20.0, 10.0, 5.0]
    assert points[0]["name"] == "区1"
    assert result["disclosures"] == []


def test_ranked_caps_at_12_with_disclosure():
    result = build_ranked(_rows([float(i) for i in range(15)]), _IND)
    points = result["mapspec"]["layout"]["components"][0]["options"]["chart"]["data"]
    assert len(points) == 12
    codes = [d["code"] for d in result["disclosures"]]
    assert codes == ["ranked_capped_12"]


# ── 确定性 / 词表 / 分派 ──────────────────────────────────────────────────


@pytest.mark.parametrize("template", ["choropleth", "share", "ranked"])
def test_templates_deterministic_two_runs_identical(template: str):
    """三模板各一例：同输入两次输出 JSON 逐字节相同（ADR-0340 验收）。"""
    kwargs: Dict[str, Any] = {}
    if template == "choropleth":
        kwargs["boundaries"] = _boundaries([f"区{i}" for i in range(5)])
    first = build_map(template, _rows([120.5, 80.2, 60.1, 45.0, 30.3]),
                      _IND, year=2020, **kwargs)
    second = build_map(template, _rows([120.5, 80.2, 60.1, 45.0, 30.3]),
                       _IND, year=2020, **kwargs)
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == \
        json.dumps(second, ensure_ascii=False, sort_keys=True)


def test_template_vocabulary_is_closed():
    assert TEMPLATES == ("choropleth", "share", "ranked")
    with pytest.raises(TemplateError) as excinfo:
        build_map("treemap", _rows([1.0]), _IND)
    assert excinfo.value.code == "yearbook_template_invalid"


def test_indicator_required_typed_reject():
    with pytest.raises(TemplateError) as excinfo:
        build_ranked(_rows([1.0]), "  ")
    assert excinfo.value.code == "yearbook_indicator_required"
