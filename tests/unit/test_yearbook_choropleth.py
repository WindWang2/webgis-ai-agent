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
