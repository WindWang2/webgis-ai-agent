"""trip_planning（真实路网「路线 + 沿线 POI」组合工具）回归。

不依赖网络：结果集合构造、授权规格、以及 route_with_poi 端到端（geocode / OSRM /
Overpass 与授权缝全部打桩）——验证一次调用即授权路线 / 起终点 / POI 三个 MapSpec
层并下发相机命令（Open-2 r1–r7：此前返回裸 GeoJSON，模型拿不到可挂载的引用）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from app.lib.cartography.mapspec_schema import MapSpecLayer
from app.tools import trip_planning as tp
from app.tools.registry import ToolRegistry

_OSRM = {
    "code": "Ok",
    "routes": [{
        "geometry": {"type": "LineString", "coordinates": [[139.76, 35.68], [139.78, 35.69], [139.79, 35.71]]},
        "distance": 5311.4,
        "duration": 470.9,
    }],
}
_POIS = {
    "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [139.77, 35.69]},
         "properties": {"name": "Cafe A", "amenity": "cafe"}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [139.785, 35.70]},
         "properties": {"shop": "convenience"}},
    ]
}


class _FakeRegistry:
    def __init__(self) -> None:
        self.calls: List[Any] = []

    def has(self, name: str) -> bool:
        return name in ("webgis_layer_upsert", "fly_to_location")

    async def dispatch(self, name: str, args: Dict[str, Any], session_id: Optional[str] = None) -> Dict[str, Any]:
        self.calls.append((name, args))
        if name == "webgis_layer_upsert":
            layer_id = args["layer"]["id"]
            return {
                "success": True, "layer_id": layer_id, "result_ref": f"ref:geojson-{layer_id}",
                "commands": [{"command": "add_layer", "params": {"layerId": layer_id}}],
                "mapspec": {"layers": [args["layer"]]}, "mapspec_fingerprint": "carto-sha256:test",
                "mutation_revision": len(self.calls),
            }
        return {"success": True, "command": "fly_to", "params": {"center": [1.0, 2.0], "pitch": args.get("pitch")}}


@pytest.fixture
def wired(monkeypatch):
    reg = _FakeRegistry()
    monkeypatch.setattr("app.agent_pi_bridge.try_get_tool_registry", lambda: reg)

    async def fake_geocode(name: str):
        return {"lng": 139.767, "lat": 35.681, "display_name": name}

    async def fake_get(provider: str, url: str, params: Any, **kwargs: Any):
        return _OSRM

    async def fake_overpass(query: str, limit: Optional[int] = None):
        return _POIS

    monkeypatch.setattr(tp, "_geocode_one", fake_geocode)
    monkeypatch.setattr(tp, "tracked_provider_get", fake_get)
    monkeypatch.setattr(tp, "_query_overpass", fake_overpass)
    return reg


def test_build_route_collections_roles_and_names():
    cols = tp.build_route_collections(
        {"lng": 1.0, "lat": 2.0}, {"lng": 3.0, "lat": 4.0}, [[1.0, 2.0], [3.0, 4.0]],
        _POIS["features"], origin_name="东京站", destination_name="浅草寺", profile="foot",
    )
    assert cols["route"]["features"][0]["geometry"]["type"] == "LineString"
    assert cols["route"]["features"][0]["properties"]["role"] == "route"
    assert [f["properties"]["role"] for f in cols["endpoints"]["features"]] == ["origin", "destination"]
    # 属性 id 供 ref 数据源的注记偏移定位（不依赖顶层字符串 feature id）
    assert [f["properties"]["id"] for f in cols["endpoints"]["features"]] == ["route-origin", "route-destination"]
    assert all("id" not in f for f in cols["endpoints"]["features"])
    assert cols["endpoints"]["features"][1]["properties"]["name"] == "浅草寺"
    assert "info" not in cols["route"]["features"][0]["properties"]
    poi = cols["poi"]["features"]
    assert [p["properties"]["name"] for p in poi] == ["Cafe A", "POI"]  # 无名 POI 用通用名
    assert all(p["properties"]["role"] == "poi" for p in poi)


def test_route_layer_specs_paint_and_labels():
    cols = tp.build_route_collections(
        {"lng": 1.0, "lat": 2.0}, {"lng": 3.0, "lat": 4.0}, [[1.0, 2.0], [3.0, 4.0]],
        _POIS["features"], origin_name="A", destination_name="B", profile="foot",
    )
    specs = tp.route_layer_specs(cols)
    # MapSpec 数组是顶 → 底：起终点最先授权，实际渲染压住 POI 与路线
    assert [s["layer"]["id"] for s in specs] == ["route-endpoints", "route-poi", "route-path"]
    assert specs[2]["layer"]["type"] == "line"
    # 路线 / POI：单类 categorical 图例 + 由同一图例派生的 match paint
    #（LEGEND_STYLE_EQUIVALENCE 要求二者配套；纯色 paint 会被判 fail）
    assert specs[2]["layer"]["legend_spec"]["title"] == "步行路线"
    assert specs[2]["layer"]["paint"]["color"]["method"] == "match"
    assert specs[2]["layer"]["paint"]["color"]["cases"] == [["route", "#1565c0"]]
    assert specs[1]["layer"]["legend_spec"]["title"] == "沿线 咖啡店·便利店"
    assert specs[1]["layer"]["paint"]["color"]["cases"] == [["poi", "#ef6c00"]]
    endpoint_color = specs[0]["layer"]["paint"]["color"]
    assert endpoint_color["method"] == "match" and endpoint_color["field"] == "role"
    assert dict(map(tuple, endpoint_color["cases"]))["origin"] == "#2e7d32"
    assert specs[1]["layer"]["label"]["field"] == "name"  # 2 个 POI ≤ 上限 → 带注记
    many = dict(cols)
    many["poi"] = {"type": "FeatureCollection", "features": [_POIS["features"][0]] * 41}
    assert "label" not in tp.route_layer_specs(many)[1]["layer"]  # 太多 → 不带注记
    # 检索类别按请求口径命名（不从要素标签推断，避免混入 shop=pet 之类的杂标签）
    assert tp.route_layer_specs(cols, categories=["cafe"])[1]["layer"]["name"] == "沿线 咖啡店"
    # 路程 / 耗时不挂路线层（沿线摆放会压住起点，r11 实测）：路线层从不带注记
    with_info = tp.build_route_collections(
        {"lng": 1.0, "lat": 2.0}, {"lng": 3.0, "lat": 4.0}, [[1.0, 2.0], [3.0, 4.0]],
        [], origin_name="A", destination_name="B", profile="cycling", route_info="骑行 3.10 km\n约 12 min",
    )
    layered = tp.route_layer_specs(with_info)
    assert "label" not in layered[2]["layer"]
    # 而是作为终点的第 2–3 行注记；注记按行数上移到圆点上方（默认居中会压住圆点）
    dest = with_info["endpoints"]["features"][1]["properties"]["name"]
    assert dest == "B\n骑行 3.10 km\n约 12 min"
    label = layered[0]["layer"]["label"]
    assert label["field"] == "name"
    overrides = label["authoring"]["overrides"]
    assert all(o["idKey"] == "id" and o["pinned"] is True for o in overrides)
    offsets = {o["featureId"]: o["offset"] for o in overrides}
    assert offsets["route-origin"] == {"dx": 0, "dy": tp.label_offset_em(1)}
    assert offsets["route-destination"]["dy"] < offsets["route-origin"]["dy"] < 0  # 多行 → 上移更多
    assert offsets["route-destination"] == {"dx": 0, "dy": tp.label_offset_em(3)}
    # 单行起点：注记块底边 = 圆点外沿 + 间距（不压圆点）
    one = tp.label_offset_em(1) * tp._ENDPOINT_LABEL_SIZE + tp._ENDPOINT_LABEL_SIZE * tp._LABEL_LINE_HEIGHT / 2
    assert round(abs(one), 1) == round(tp._ENDPOINT_RADIUS + tp._ENDPOINT_STROKE / 2 + tp._LABEL_GAP_PX, 1)
    # 授权规格过得了后端 MapSpec schema（label.authoring 是 v2.1 additive 字段）
    for spec in layered:
        validated = MapSpecLayer.model_validate({**spec["layer"], "source": spec["layer"]["source"]})
        assert (validated.label is not None) == ("label" in spec["layer"])


@pytest.mark.asyncio
async def test_route_with_poi_authors_three_layers_and_camera(wired):
    registry = ToolRegistry()
    tp.register_trip_tools(registry)
    out = await registry.dispatch(
        "route_with_poi",
        {"origin": "东京站", "destination": "浅草寺", "profile": "foot"},
        session_id="sess-1",
    )
    assert out["status"] == "success" and out["success"] is True
    assert out["distance_km"] == 5.311 and out["vertex_count"] == 3
    # 公共 OSRM 演示服务忽略 profile、按驾车给耗时（5.3 km / 471 s ≈ 41 km/h）：
    # 步行耗时不采信服务值，按 4.6 km/h 估算；服务原值仍如实保留并披露原因。
    assert out["duration_source"] == "estimated" and out["duration_min"] == 69.3
    assert out["service_duration_s"] == 470.9
    assert any("驾车口径" in w for w in out["warnings"])
    assert out["layer_ids"] == ["route-endpoints", "route-poi", "route-path"]
    assert out["poi"]["count"] == 2 and "data" not in out  # 不回裸 GeoJSON
    assert [c["command"] for c in out["commands"]] == ["add_layer"] * 3 + ["fly_to"]
    assert out["next_action"]["tool"] == "webgis_map_product"
    # 成品语义以路线为主层，与 MapSpec 顶→底的授权叠放序解耦
    assert out["next_action"]["arguments"]["layer_ids"] == ["route-path", "route-poi", "route-endpoints"]
    assert out["origin"]["name"] == "东京站" and out["destination"]["name"] == "浅草寺"
    upserts = [a for n, a in wired.calls if n == "webgis_layer_upsert"]
    assert all(isinstance(a["source_data"], dict) and a["source_data"]["type"] == "FeatureCollection" for a in upserts)
    # 图层名可读（此前落「分析结果: route-path」兜底名）；MapSpec 顶→底，起终点最先授权
    assert [a["layer"]["name"] for a in upserts] == ["起终点", "沿线 咖啡店·便利店", "步行路线"]
    # 相机按 MapLibre 512 口径取景：路线占画布约六成，而不是贴到街区级
    fly = wired.calls[[n for n, _ in wired.calls].index("fly_to_location")][1]
    assert 12.5 <= fly["zoom"] <= 13.5
    # 总路程 / 耗时直接标在终点注记上（不依赖模型自行加面板），三行各自不超自动换行宽度
    by_id = {a["layer"]["id"]: a for a in upserts}
    dest_name = by_id["route-endpoints"]["source_data"]["features"][1]["properties"]["name"]
    assert dest_name == "浅草寺\n步行 5.31 km\n约 69.3 min"
    assert all(len(line) <= 12 for line in dest_name.split("\n"))
    assert "label" not in by_id["route-path"]["layer"]
    assert by_id["route-endpoints"]["layer"]["label"]["field"] == "name"
    assert "已标在终点注记上" in out["next_action"]["instruction"]


@pytest.mark.asyncio
async def test_route_with_poi_coordinate_inputs_and_driving_profile_keep_service_duration(wired):
    registry = ToolRegistry()
    tp.register_trip_tools(registry)
    out = await registry.dispatch(
        "route_with_poi",
        {"origin": "[139.7653303, 35.681619]", "destination": "139.7955265,35.7134032", "profile": "driving"},
        session_id="sess-1",
    )
    assert out["status"] == "success"
    # 坐标输入不起地名：显示名给「起点 / 终点（lng, lat）」而不是原始坐标串
    assert out["origin"]["name"] == "起点（139.7653, 35.6816）"
    assert out["destination"]["name"] == "终点（139.7955, 35.7134）"
    # 驾车口径与服务一致（5.3 km / 471 s）→ 采信服务耗时
    assert out["duration_source"] == "service" and out["duration_min"] == 7.8
    assert not any("驾车口径" in w for w in out.get("warnings") or [])


def test_duration_for_profile_thresholds():
    # 步行：服务速度 41 km/h → 估算；5 km/h → 采信；服务无耗时 → 估算
    est, src = tp.duration_for_profile("foot", 4.916, 428.5)
    assert src == "estimated" and round(est / 60, 1) == 64.1
    assert tp.duration_for_profile("foot", 3.0, 2160.0) == (2160.0, "service")
    assert tp.duration_for_profile("foot", 3.0, None)[1] == "estimated"
    # 驾车：不做估算，原样返回
    assert tp.duration_for_profile("driving", 4.916, 428.5) == (428.5, "service")


@pytest.mark.asyncio
async def test_route_with_poi_without_session_returns_feature_collection(wired):
    registry = ToolRegistry()
    tp.register_trip_tools(registry)
    out = await registry.dispatch("route_with_poi", {"origin": "东京站", "destination": "浅草寺"}, session_id="")
    assert out["status"] == "success" and out["data"]["type"] == "FeatureCollection"
    assert len(out["data"]["features"]) == 1 + 2 + 2 and "layer_ids" not in out
