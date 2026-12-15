"""年鉴分级图把指标接到行政区面上，而不是只画县界。"""

from app.services.local_yearbook import build_yearbook_choropleth


def test_join_colors_counties_by_indicator_value():
    rows = [
        {"adcode": "510104", "county": "锦江区", "indicators": {"人均地区生产总值(元/人)": 120000}},
        {"adcode": "510105", "county": "青羊区", "indicators": {"人均地区生产总值(元/人)": 80000}},
    ]
    boundaries = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"dt_adcode": "510104", "dt_name": "锦江区"},
             "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
            {"type": "Feature", "properties": {"dt_name": "青羊区"},
             "geometry": {"type": "Polygon", "coordinates": [[[1, 0], [2, 0], [2, 1], [1, 0]]]}},
        ],
    }
    result = build_yearbook_choropleth(
        rows, boundaries, "人均地区生产总值", year=2020,
    )
    assert result["algorithm"] == "map_local_yearbook_choropleth"
    assert result["count"] == 2
    assert result["legend_spec"]["field"] == "人均地区生产总值"
    assert result["legend_spec"]["title"] == "人均地区生产总值"
    assert result["legend_spec"]["type"] == "graduated"
    assert result["legend_spec"]["palette_colors"][0] != "#f7fbff"
    values = [f["properties"]["人均地区生产总值"] for f in result["data"]["features"]]
    assert values == [120000.0, 80000.0]
    assert "type" not in result or result.get("type") != "FeatureCollection"


def test_carry_indicators_attach_extra_fields_without_changing_classification():
    """供需 / 双变量对比：一个面层同时带供给（分级）与需求（属性）字段。

    视觉闭环 QA Case 10 缺口：年鉴分级图一次只能接一个指标，「各区人口/
    需求规模 vs 学校供给」要落在同一张面上时没有通路。
    """
    rows = [
        {"adcode": "510104", "county": "锦江区",
         "indicators": {"普通小学学校数(个)": 38, "普通小学在校生数(人)": 67026}},
        {"adcode": "510105", "county": "青羊区",
         "indicators": {"普通小学学校数(个)": 33}},
    ]
    boundaries = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"dt_adcode": "510104", "dt_name": "锦江区"},
             "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
            {"type": "Feature", "properties": {"dt_name": "青羊区"},
             "geometry": {"type": "Polygon", "coordinates": [[[1, 0], [2, 0], [2, 1], [1, 0]]]}},
        ],
    }
    result = build_yearbook_choropleth(
        rows, boundaries, "普通小学学校数(个)", year=2023,
        carry_indicators=["普通小学在校生数(人)"],
    )
    first, second = result["data"]["features"]
    assert first["properties"]["普通小学学校数(个)"] == 38.0
    assert first["properties"]["普通小学在校生数(人)"] == 67026.0
    assert second["properties"]["普通小学学校数(个)"] == 33.0
    assert "普通小学在校生数(人)" not in second["properties"]  # 缺数不伪造
    assert result["legend_spec"]["field"] == "普通小学学校数(个)"
    assert result["metadata"]["carried_indicators"] == ["普通小学在校生数(人)"]
    # 分级结果与单指标调用逐位一致；单指标调用不出现 carried_indicators
    single = build_yearbook_choropleth(
        rows, boundaries, "普通小学学校数(个)", year=2023)
    assert single["legend_spec"] == result["legend_spec"]
    assert "carried_indicators" not in single["metadata"]
    assert "普通小学在校生数(人)" not in single["data"]["features"][0]["properties"]


def test_carry_indicators_dedupes_and_skips_the_main_indicator():
    rows = [{"adcode": "510104", "county": "锦江区",
             "indicators": {"a": 1.0, "b": 2.0}}]
    boundaries = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"dt_adcode": "510104"},
         "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]}
    result = build_yearbook_choropleth(
        rows, boundaries, "a", carry_indicators=["a", "b", "b", ""])
    assert result["metadata"]["carried_indicators"] == ["b"]
    assert result["data"]["features"][0]["properties"]["b"] == 2.0
