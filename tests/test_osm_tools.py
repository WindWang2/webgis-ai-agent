"""OSM 工具测试"""
import pytest
import json
from unittest.mock import patch
from app.tools.registry import ToolRegistry
from app.tools.osm import (
    register_osm_tools,
    _overpass_to_geojson,
    _stitch_way_rings,
    _relation_polygon_geometry,
)


def test_osm_tools_registered():
    registry = ToolRegistry()
    register_osm_tools(registry)
    tools = registry.list_tools()
    assert "query_osm_poi" in tools
    assert "query_osm_roads" in tools
    assert "query_osm_buildings" in tools
    assert "query_osm_boundary" in tools


def test_overpass_to_geojson():
    overpass_data = json.dumps({
        "elements": [
            {"type": "node", "id": 1, "lat": 39.9, "lon": 116.4, "tags": {"name": "测试点"}},
            {"type": "way", "id": 2, "geometry": [{"lat": 39.9, "lon": 116.4}, {"lat": 39.91, "lon": 116.41}]},
        ]
    })
    geojson = _overpass_to_geojson(overpass_data)
    assert geojson["type"] == "FeatureCollection"
    assert len(geojson["features"]) == 2
    assert geojson["features"][0]["geometry"]["type"] == "Point"
    assert geojson["features"][1]["geometry"]["type"] == "LineString"


def test_overpass_to_geojson_empty():
    geojson = _overpass_to_geojson('{"elements": []}')
    assert geojson["features"] == []


@pytest.mark.asyncio
async def test_query_osm_poi_mock():
    registry = ToolRegistry()
    register_osm_tools(registry)

    # 经 ProviderHealthTracker 统一执行缝（#311）：Nominatim 地理编码 → Overpass 查询
    geo_data = [{"boundingbox": ["39.8","40.0","116.3","116.5"], "importance": 0.9, "lat": "39.9", "lon": "116.4"}]
    overpass_data = {"elements": [{"type": "node", "id": 1, "lat": 39.9, "lon": 116.4, "tags": {"name": "Test Restaurant"}}]}

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            return overpass_data
        return geo_data

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_poi", {"area": "北京", "category": "restaurant"})
        assert result["type"] == "poi_query"
        assert result["area"] == "北京"
        assert result["count"] == 1
        assert len(result["geojson"]["features"]) == 1


@pytest.mark.asyncio
async def test_query_osm_poi_enforces_limit_contract():
    """limit 必须同时作用于 Overpass 查询与最终返回（大 bbox 否则返回数万要素）。"""
    registry = ToolRegistry()
    register_osm_tools(registry)

    geo_data = [{"boundingbox": ["39.8", "40.0", "116.3", "116.5"], "importance": 0.9, "lat": "39.9", "lon": "116.4"}]
    # Overpass 返回 1000 个点（模拟 limit 失效/服务端语义差异）
    overpass_data = {"elements": [
        {"type": "node", "id": i, "lat": 39.9, "lon": 116.4, "tags": {"name": f"p{i}"}}
        for i in range(1000)
    ]}

    sent_queries = []

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            sent_queries.append(kwargs["data"]["data"])
            return overpass_data
        return geo_data

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_poi", {"area": "北京", "limit": 50})

    assert result["count"] == 50
    assert len(result["geojson"]["features"]) == 50
    # Overpass 查询里必须带输出上限
    assert "out body geom 50;" in sent_queries[0]


@pytest.mark.asyncio
async def test_query_osm_roads_enforces_limit_contract():
    """query_osm_roads 同样截断（大区域 + 低等级路极易超量）。"""
    registry = ToolRegistry()
    register_osm_tools(registry)

    geo_data = [{"boundingbox": ["39.8", "40.0", "116.3", "116.5"], "importance": 0.9, "lat": "39.9", "lon": "116.4"}]
    overpass_data = {"elements": [
        {"type": "way", "id": i, "geometry": [{"lat": 39.9, "lon": 116.4}, {"lat": 39.91, "lon": 116.41}],
         "tags": {"highway": "residential"}}
        for i in range(500)
    ]}

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            return overpass_data
        return geo_data

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_roads", {"area": "北京", "limit": 100})

    assert result["count"] == 100
    assert len(result["geojson"]["features"]) == 100


@pytest.mark.asyncio
async def test_query_osm_poi_fallback_empty_search_terms():
    registry = ToolRegistry()
    register_osm_tools(registry)

    geo_data = [{"boundingbox": ["39.8", "40.0", "116.3", "116.5"], "importance": 0.9, "lat": "39.9", "lon": "116.4"}]
    # Overpass returns empty features, triggering fallback to Nominatim search
    overpass_empty = {"elements": []}
    nom_poi_data = [{"lat": "39.91", "lon": "116.41", "name": "Custom Place", "type": "custom"}]

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            return overpass_empty
        if name == "nominatim":
            if "q" in params and params["q"] in ("北京", "custom_cat"):
                if params["q"] == "custom_cat":
                    return nom_poi_data
                return geo_data
        return []

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_poi", {"area": "北京", "category": "custom_cat"})

    assert result["count"] == 1
    assert result["geojson"]["features"][0]["properties"]["name"] == "Custom Place"



# ─── #773: provenance stamps + marked Overpass→Nominatim fallback ────────────


@pytest.mark.asyncio
async def test_osm_envelopes_carry_source_and_fetched_at_773():
    """#773: query_osm_poi/roads/buildings envelopes must stamp source and
    fetched_at so a stored layer ref keeps an auditable origin."""
    registry = ToolRegistry()
    register_osm_tools(registry)

    geo_data = [{"boundingbox": ["39.8", "40.0", "116.3", "116.5"], "importance": 0.9, "lat": "39.9", "lon": "116.4"}]
    overpass_poi = {"elements": [{"type": "node", "id": 1, "lat": 39.9, "lon": 116.4, "tags": {"name": "R"}}]}
    overpass_ways = {"elements": [{"type": "way", "id": 2, "geometry": [{"lat": 39.9, "lon": 116.4}, {"lat": 39.91, "lon": 116.41}], "tags": {"highway": "primary"}}]}

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            return overpass_poi if "amenity" in kwargs["data"]["data"] else overpass_ways
        return geo_data

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        poi = await registry.dispatch("query_osm_poi", {"area": "北京", "category": "restaurant"})
        roads = await registry.dispatch("query_osm_roads", {"area": "北京", "road_type": "primary"})
        buildings = None
        # buildings query needs ways with building tag
        b_overpass = {"elements": [{"type": "way", "id": 3, "geometry": [{"lat": 39.9, "lon": 116.4}, {"lat": 39.9, "lon": 116.5}, {"lat": 39.95, "lon": 116.5}, {"lat": 39.9, "lon": 116.4}], "tags": {"building": "yes"}}]}
        async def fake_b(name, url, params, **kwargs):
            if name == "overpass":
                return b_overpass
            return geo_data
        with patch("app.tools.osm.tracked_provider_get", side_effect=fake_b):
            buildings = await registry.dispatch("query_osm_buildings", {"area": "北京"})

    for res in (poi, roads, buildings):
        assert res["source"] == "overpass"
        assert isinstance(res["fetched_at"], str) and res["fetched_at"]
        assert "fallback_note" not in res  # no fallback fired


@pytest.mark.asyncio
async def test_osm_poi_nominatim_fallback_is_marked_773():
    """#773: when the Nominatim fallback fires, the envelope must say so —
    source="nominatim" plus a fallback_note explaining the enumeration
    semantics changed (named matches, not a census)."""
    registry = ToolRegistry()
    register_osm_tools(registry)

    geo_data = [{"boundingbox": ["39.8", "40.0", "116.3", "116.5"], "importance": 0.9, "lat": "39.9", "lon": "116.4"}]
    overpass_empty = {"elements": []}
    nom_hits = [{"lat": "39.91", "lon": "116.41", "name": "School A", "type": "school"}]

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            return overpass_empty
        if params.get("q") == "school":
            return nom_hits
        # the geocode-bbox lookup (q="北京", format=json, limit=5)
        return geo_data

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_poi", {"area": "北京", "category": "school"})

    assert result["count"] == 1
    assert result["source"] == "nominatim"
    assert result["fallback_note"]
    assert "Nominatim" in result["fallback_note"]
    assert result["fetched_at"]


@pytest.mark.asyncio
async def test_osm_boundary_nominatim_fallback_is_marked_773():
    """#773: the boundary tool's Overpass→Nominatim polygon swap is marked with
    source + fallback_note (a Nominatim best match ≠ the requested
    admin_level relation)."""
    registry = ToolRegistry()
    register_osm_tools(registry)

    overpass_empty = {"elements": []}
    nom_boundary = [{
        "lat": "39.9", "lon": "116.4", "name": "海淀区",
        "display_name": "海淀区, 北京",
        "geojson": {"type": "Polygon", "coordinates": [[[116.0, 39.9], [116.1, 39.9], [116.1, 40.0], [116.0, 39.9]]]},
    }]

    async def fake_tracked(name, url, params, **kwargs):
        if name == "overpass":
            return overpass_empty
        return nom_boundary

    with patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_boundary", {"name": "海淀区", "admin_level": 8})

    assert result["source"] == "nominatim"
    assert result["fallback_note"]
    assert result["fetched_at"]


def test_stitch_way_rings_merges_rings_when_bridge_way_arrives_late():
    """回归：桥接 way 晚到时，两条已存在的链必须合并为一个环，而不是各被
    首尾补点成两个伪环（导致 relation 边界变成 MultiPolygon）。"""
    def geom(points):
        return [{"lon": lon, "lat": lat} for lon, lat in points]

    # 方形边界拆成四段，顺序：底边左半、顶边、右侧（桥接两条已存在的链）、左侧
    ways = [
        {"geometry": geom([(0, 0), (5, 0), (10, 0)])},
        {"geometry": geom([(0, 10), (5, 10), (10, 10)])},
        {"geometry": geom([(10, 0), (10, 10)])},
        {"geometry": geom([(0, 10), (0, 0)])},
    ]

    rings = _stitch_way_rings(ways)
    assert len(rings) == 1
    assert rings[0] == [
        [0, 0], [5, 0], [10, 0], [10, 10], [5, 10], [0, 10], [0, 0],
    ]

    el = {
        "type": "relation",
        "id": 1,
        "members": [dict(w, type="way", role="outer") for w in ways],
        "tags": {"boundary": "administrative", "admin_level": "8"},
    }
    polygon = _relation_polygon_geometry(el)
    assert polygon["type"] == "Polygon"
    assert len(polygon["coordinates"]) == 1


@pytest.mark.asyncio
async def test_osm_boundary_multi_match_is_disclosed_qa11():
    """qa-classic-gis Open-11: Overpass 全域精确名匹配可命中多个全球同名实体
    （"San Francisco" 全球 11 个 relation）。信封必须显式披露歧义——multi_match
    标记 + 候选清单 + correction_hint——而不是静默返回一锅炖，否则下游 dissolve
    会拼出跨洲怪物边界。"""
    registry = ToolRegistry()
    register_osm_tools(registry)

    def _poly(x0, y0, x1, y1):
        return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}

    multi_fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": _poly(-122.52, 37.70, -122.35, 37.84),
             "properties": {"osm_type": "relation", "osm_id": 111968, "name": "San Francisco"}},
            {"type": "Feature", "geometry": _poly(125.9, 8.4, 126.1, 8.6),
             "properties": {"osm_type": "relation", "osm_id": 3870466, "name": "San Francisco"}},
        ],
    }

    with patch("app.tools.osm._query_overpass", return_value=multi_fc):
        result = await registry.dispatch("query_osm_boundary", {"name": "San Francisco", "admin_level": 8})

    assert result.get("multi_match") is True, "多实体同名命中必须显式标记 multi_match"
    cands = result.get("candidates") or []
    assert len(cands) == 2, "候选清单必须逐实体列出"
    ids = {c.get("osm_id") for c in cands}
    assert ids == {111968, 3870466}
    for c in cands:
        assert c.get("bbox"), "每个候选必须带 bbox 供消歧"
    hint = result.get("correction_hint") or ""
    assert hint, "必须给出消歧引导"
    assert "bbox" in hint.lower() or "osm_id" in hint.lower()


@pytest.mark.asyncio
async def test_osm_boundary_single_match_not_flagged_qa11():
    """单实体命中不得误报歧义。"""
    registry = ToolRegistry()
    register_osm_tools(registry)
    single_fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Polygon", "coordinates": [[[-122.52, 37.7], [-122.35, 37.7], [-122.35, 37.84], [-122.52, 37.7]]]},
             "properties": {"osm_type": "relation", "osm_id": 111968, "name": "San Francisco"}},
        ],
    }
    with patch("app.tools.osm._query_overpass", return_value=single_fc):
        result = await registry.dispatch("query_osm_boundary", {"name": "San Francisco", "admin_level": 8})
    assert not result.get("multi_match"), "单实体不得标记 multi_match"
    assert result.get("count") == 1


@pytest.mark.asyncio
async def test_osm_boundary_bbox_param_scopes_overpass_query_qa11():
    """bbox 约束参数必须真实进入 Overpass 查询体——消歧的机械通道。"""
    registry = ToolRegistry()
    register_osm_tools(registry)
    captured = {}

    async def fake_query(query, limit=None):
        captured["query"] = query
        return {"type": "FeatureCollection", "features": []}

    empty_nom = []
    async def fake_tracked(name, url, params, **kwargs):
        return empty_nom

    with patch("app.tools.osm._query_overpass", side_effect=fake_query), \
         patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        await registry.dispatch("query_osm_boundary", {
            "name": "San Francisco", "admin_level": 8,
            "bbox": [-122.52, 37.70, -122.35, 37.84],
        })

    q = captured.get("query") or ""
    assert "37.7" in q and "-122.52" in q, f"bbox 必须出现在 Overpass 查询体内，实际: {q[:200]}"


@pytest.mark.asyncio
async def test_osm_boundary_overpass_exception_falls_back_to_nominatim_qa11():
    """qa-classic-gis Open-11：Overpass 抛错（全镜像 502/限流）时应与空结果同权
    走 Nominatim 降级——边界链不因上游抖动整体猝死。provenance 标记必须在案。"""
    registry = ToolRegistry()
    register_osm_tools(registry)

    async def boom(*a, **k):
        raise RuntimeError("Overpass 暂时不可用（频率限制或服务故障），请稍后重试")

    nom_boundary = [{
        "lat": "37.7", "lon": "-122.4", "name": "San Francisco",
        "display_name": "San Francisco, California, United States",
        "geojson": {"type": "Polygon", "coordinates": [[[-122.5, 37.7], [-122.3, 37.7], [-122.3, 37.9], [-122.5, 37.7]]]},
    }]

    async def fake_tracked(name, url, params, **kwargs):
        return nom_boundary

    with patch("app.tools.osm._query_overpass", side_effect=boom), \
         patch("app.tools.osm.tracked_provider_get", side_effect=fake_tracked):
        result = await registry.dispatch("query_osm_boundary", {"name": "San Francisco", "admin_level": 8})

    assert result.get("source") == "nominatim", f"Overpass 异常必须降级 Nominatim，实际: {result.get('source')} err={result.get('error')}"
    assert result.get("fallback_note")
    assert result.get("count") == 1
