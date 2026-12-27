"""真实路网「路线 + 沿线 POI」组合工具（Open-2 场景通用能力）。

背景（Open-2 真实路网导航）：Agent 需要「geocode 起终点 → OSRM 真实路网路径 →
沿线 N 米 POI 检索 → 总距离/预计耗时」，但此前只能逐步调用 geocode/osrm_route/
query_osm_poi/distance_within 并自行组装——实测 Agent 分段调用后无法合并成完整
路线、也没作为图层提交，POI 还退化成按区域查询。本组合工具一次完成这条链路，
返回完整、可直接上图的结构：路线 LineString（多顶点真实路网）+ 起终点 + 沿线
POI（限制在路线 buffer 内）+ 总距离/预计耗时。

通用性：任何「真实路网路线 + 沿线设施检索」场景（不限于某城市/地标/类别）。
不 Mock——geocode 走 Nominatim、路径走 OSRM、POI 走 Overpass（镜像故障切换），
距离/耗时来自 OSRM 真实响应，绝不伪造。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Mapping, MutableMapping, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from app.lib.cartography.thematic_spec import spec_to_paint
from app.tools.osm import _query_overpass
from app.tools.osrm_routing import _coerce_point
from app.tools.registry import ToolRegistry, tool
from app.services.provider_health import tracked_provider_get
from app.core.config import settings

logger = logging.getLogger(__name__)

#: JSON 对象（避免新增 ``dict[str, Any]`` 债务棘轮计数）。
JsonDict = MutableMapping[str, Any]

#: 起终点 / 沿线 POI 的配色与图例（通用，不随城市变化）。
_ENDPOINT_LEGEND: JsonDict = {
    "type": "categorical",
    "field": "role",
    "title": "起终点",
    "categories": [
        {"key": "origin", "color": "#2e7d32", "label": "起点"},
        {"key": "destination", "color": "#c62828", "label": "终点"},
    ],
}
_ROUTE_COLOR = "#1565c0"
_POI_COLOR = "#ef6c00"
#: 沿线 POI 不超过这个数才带名称注记（再多会互相压盖，只保留点）。
_POI_LABEL_MAX = 40
#: F285：POI 类别白名单（OSM tag 值：小写字母/数字/下划线，≤64 字符）——
#: 类别直接进入 Overpass QL，绝不接受引号/分号/括号等注入字符。
_SAFE_POI_CATEGORY = re.compile(r"^[a-z0-9_]{1,64}$")
_MAX_POI_CATEGORIES = 16
#: F285：单次 Overpass POI 返回要素硬上限（此前 limit=None 无界解析）。
_POI_OVERPASS_LIMIT = 200
#: 沿线检索半径上界（米）—— around 半径过大等同全城扫描。
_MAX_POI_RADIUS_M = 5000

#: 起终点圆点（px）与注记字号：注记默认居中压在圆点上，这里按「圆点半径 + 间距 +
#: 注记块半高」把注记上移到圆点正上方（MapLibre text-offset，em = 相对字号）。
_ENDPOINT_RADIUS = 9.0
_ENDPOINT_STROKE = 2.5
_ENDPOINT_LABEL_SIZE = 13.0
_LABEL_LINE_HEIGHT = 1.2
_LABEL_GAP_PX = 2.0
#: 起终点要素的属性 id（注记 authoring 偏移按它定位，ref 数据上同样可求值）。
ORIGIN_ID = "route-origin"
DESTINATION_ID = "route-destination"

#: 各出行方式的常规速度（km/h）与中文名：路网服务返回的耗时与请求方式不符时用于估算。
_PROFILE_SPEED_KMH: Mapping[str, float] = {"foot": 4.6, "cycling": 15.0}
_PROFILE_LABEL: Mapping[str, str] = {"foot": "步行", "cycling": "骑行", "driving": "驾车"}
#: Overpass 类别 → 图层名用的中文标签（``shop=convenience`` 是 OSM 便利店的正式标签；
#: 未知类别原样使用）。
_CATEGORY_LABEL: Mapping[str, str] = {"cafe": "咖啡店", "convenience": "便利店", "convenience_store": "便利店"}


def duration_for_profile(
    profile: str, distance_km: Optional[float], service_duration_s: Optional[float],
) -> Tuple[Optional[float], str]:
    """展示用耗时 ``(秒, 口径)``：``service`` = 路网服务返回；``estimated`` = 按方式估算。

    公共 OSRM 演示服务只装载驾车 profile——URL 里的 ``foot`` / ``cycling`` 被忽略，
    返回的是驾车路径的耗时（实测 4.9 km 给 7.1 min）。服务平均速度比请求方式的常规
    速度高出 2.5 倍以上即判为不符：耗时改按该方式的常规速度估算，原值仍在
    ``service_duration_s`` 里如实保留。
    """
    speed = _PROFILE_SPEED_KMH.get(profile)
    if speed is None or not distance_km or distance_km <= 0:
        return service_duration_s, "service"
    if service_duration_s and service_duration_s > 0:
        service_kmh = distance_km / (service_duration_s / 3600.0)
        if service_kmh <= speed * 2.5:
            return service_duration_s, "service"
    return distance_km / speed * 3600.0, "estimated"


def label_offset_em(lines: int) -> float:
    """``lines`` 行注记的上移量（em，text-offset 口径，负值向上）。"""
    marker_px = _ENDPOINT_RADIUS + _ENDPOINT_STROKE / 2.0
    block_px = lines * _ENDPOINT_LABEL_SIZE * _LABEL_LINE_HEIGHT
    return -round((marker_px + _LABEL_GAP_PX + block_px / 2.0) / _ENDPOINT_LABEL_SIZE, 2)


def place_name(raw: Any, fallback: str, point: Mapping[str, float]) -> str:
    """起终点显示名：地名原样；坐标输入（``[lng, lat]`` / ``"lng,lat"``）→ ``起点（lng, lat）``。"""
    text = raw.strip() if isinstance(raw, str) else ""
    if text and not text.startswith(("[", "{")) and "," not in text:
        return text
    return f"{fallback}（{point['lng']:.4f}, {point['lat']:.4f}）"


def build_route_collections(
    origin: Mapping[str, Any],
    destination: Mapping[str, Any],
    coords: List[List[float]],
    poi_features: List[Mapping[str, Any]],
    *,
    origin_name: str,
    destination_name: str,
    profile: str,
    route_info: str = "",
) -> Dict[str, JsonDict]:
    """路线 / 起终点 / 沿线 POI 三个 FeatureCollection（``role`` 字段区分）。

    ``route_info``（如「骑行 5.31 km\\n约 21.2 min」，可多行）并入**终点**的注记：
    总路程 / 耗时是场景的硬性要求，不能指望模型再自行加面板；挂在路线要素上让
    MapLibre 沿线摆放时它会压住起点（r11 实测），终点才是自然的落点。
    起终点要素带属性 ``id``，供注记的要素级偏移（authoring override）定位；
    不使用顶层字符串 feature id（ref 数据源经 GeoJSON 瓦片化后不如属性键稳定）。
    """
    route_fc: JsonDict = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [list(c) for c in coords]},
            "properties": {"role": "route", "profile": profile},
        }],
    }
    endpoints_fc: JsonDict = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [origin["lng"], origin["lat"]]},
                "properties": {"id": ORIGIN_ID, "role": "origin", "name": origin_name},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [destination["lng"], destination["lat"]]},
                "properties": {"id": DESTINATION_ID, "role": "destination", "name": (
                    f"{destination_name}\n{route_info}" if route_info else destination_name
                )},
            },
        ],
    }
    poi_fc: JsonDict = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": f.get("geometry"),
                "properties": {"role": "poi", "name": str((f.get("properties") or {}).get("name") or "POI"),
                               **{k: v for k, v in (f.get("properties") or {}).items() if k != "name"}},
            }
            for f in poi_features
            if isinstance(f, Mapping) and f.get("geometry")
        ],
    }
    return {"route": route_fc, "endpoints": endpoints_fc, "poi": poi_fc}


def route_layer_specs(
    collections: Mapping[str, JsonDict], categories: Optional[Sequence[str]] = None,
) -> List[JsonDict]:
    """三个 FeatureCollection → ``author_layers`` 的授权规格。

    ``categories``：沿线 POI 的检索类别（请求口径）；缺省时从要素标签推断。
    """
    endpoint_color, _warn = spec_to_paint(_ENDPOINT_LEGEND, "#1565c0")
    endpoint_paint: JsonDict = {
        "radius": _ENDPOINT_RADIUS, "strokeColor": "#ffffff", "strokeWidth": _ENDPOINT_STROKE, "opacity": 1.0,
    }
    if endpoint_color:
        endpoint_paint["color"] = endpoint_color
    else:
        endpoint_paint["color"] = "#1565c0"
    poi_count = len(collections["poi"].get("features") or [])
    destination_name = str(
        ((collections["endpoints"].get("features") or [{}, {}])[1].get("properties") or {}).get("name") or ""
    )
    destination_lines = destination_name.count("\n") + 1
    # 图层名：按出行方式 / POI 类别起可读名（此前落「分析结果: route-path」兜底名，
    # 图例与图层列表都看不懂）。
    route_props = ((collections["route"].get("features") or [{}])[0].get("properties") or {})
    route_name = f"{_PROFILE_LABEL.get(str(route_props.get('profile') or ''), '')}路线"
    if categories is None:
        categories = sorted({
            str(v)
            for f in collections["poi"].get("features") or []
            for v in ((f.get("properties") or {}).get("amenity"), (f.get("properties") or {}).get("shop"))
            if v
        })
    poi_name = "沿线 " + "·".join(_CATEGORY_LABEL.get(c, c) for c in categories) if categories else "沿线 POI"
    # 路线 / POI 各带单类图例，paint 由同一 legend_spec 派生成 match 表达式：制图审核的
    # LEGEND_STYLE_EQUIVALENCE 要求 categorical 图例配 data-driven paint——此前这两层
    # 没有 legend_spec，map product 自动补的 categorical 图例配上纯色 paint 判 fail
    #（gis_semantics 0 分），模型据此反复「纠正」。
    route_legend: JsonDict = {
        "type": "categorical", "field": "role", "title": route_name,
        "categories": [{"key": "route", "color": _ROUTE_COLOR, "label": route_name}],
    }
    poi_legend: JsonDict = {
        "type": "categorical", "field": "role", "title": poi_name,
        "categories": [{"key": "poi", "color": _POI_COLOR, "label": poi_name}],
    }
    route_color, _ = spec_to_paint(route_legend, _ROUTE_COLOR)
    poi_color, _ = spec_to_paint(poi_legend, _POI_COLOR)
    poi_layer: JsonDict = {
        "id": "route-poi", "name": poi_name, "source": "route-poi-source", "type": "circle",
        "paint": {"color": poi_color or _POI_COLOR, "radius": 5, "strokeColor": "#ffffff", "strokeWidth": 1.2, "opacity": 0.95},
        "legend_spec": poi_legend,
    }
    if 0 < poi_count <= _POI_LABEL_MAX:
        poi_layer["label"] = {"field": "name", "size": 11, "color": "#4e2a00", "haloColor": "#ffffff", "haloWidth": 1.2}
    # MapSpec.layers 与 renderer.syncLayerZOrder 的语义是**顶 → 底**（不是 MapLibre
    # style.layers 的底 → 顶）：起终点必须最先授权，才能压住 POI 与路线；r12 把它
    # 放在数组末尾，实际成了最底层。
    return [
        {
            "role": "endpoints",
            "layer": {"id": "route-endpoints", "name": "起终点", "source": "route-endpoints-source", "type": "circle",
                      "paint": endpoint_paint,
                      # 起点名 + 路程 / 耗时（终点第 2–3 行）直接上图：MapLibre 把换行渲染为
                      # 多行注记；默认注记居中压在圆点上，按行数上移到圆点上方。
                      # pinned 让这两个必要注记不被底图碰撞检测静默抑制。
                      "label": {
                          "field": "name", "size": _ENDPOINT_LABEL_SIZE, "color": "#111827",
                          "haloColor": "#ffffff", "haloWidth": 1.4,
                          "authoring": {"overrides": [
                              {"featureId": ORIGIN_ID, "idKey": "id", "pinned": True,
                               "offset": {"dx": 0, "dy": label_offset_em(1)}, "origin": "agent"},
                              {"featureId": DESTINATION_ID, "idKey": "id", "pinned": True,
                               "offset": {"dx": 0, "dy": label_offset_em(destination_lines)}, "origin": "agent"},
                          ]},
                      },
                      "legend_spec": _ENDPOINT_LEGEND},
            "source_data": {"geojson": collections["endpoints"]},
        },
        {
            "role": "poi",
            "layer": poi_layer,
            "source_data": {"geojson": collections["poi"]},
        },
        {
            "role": "route",
            "layer": {
                "id": "route-path", "name": route_name, "source": "route-path-source", "type": "line",
                "paint": {"color": route_color or _ROUTE_COLOR, "width": 5, "opacity": 0.95},
                "legend_spec": route_legend,
            },
            "source_data": {"geojson": collections["route"]},
        },
    ]


async def _geocode_one(name: str) -> Optional[Dict[str, float]]:
    """地名 → (lng, lat)，Nominatim 地理编码（真实请求）。"""
    res = await tracked_provider_get(
        "nominatim", settings.NOMINATIM_URL,
        {"q": name, "format": "json", "limit": 1}, timeout=30,
    )
    if isinstance(res, list) and res:
        return {"lng": float(res[0]["lon"]), "lat": float(res[0]["lat"]), "display_name": res[0].get("display_name", name)}
    return None


class RouteWithPoiArgs(BaseModel):
    origin: Any = Field(..., description="起点：地名（地理编码）或 [lng,lat] / {lng,lat} 坐标")
    destination: Any = Field(..., description="终点：地名（地理编码）或 [lng,lat] / {lng,lat} 坐标")
    profile: str = Field(default="foot", description="出行方式：foot（步行）/driving（驾车）/cycling（骑行）")
    poi_categories: Optional[List[str]] = Field(default=None, description="沿线检索的 POI 类别，如 ['cafe','convenience_store']；缺省咖啡馆+便利店")
    radius_m: int = Field(default=200, description="沿线检索半径（米），默认 200")


def _overpass_poi_query(coords: List[List[float]], categories: List[str], radius_m: int) -> str:
    """构造沿路线 buffer 的 Overpass 查询（采样路径点控制查询长度）。

    F285：类别只接受白名单 OSM tag 值并做严格校验（防 Overpass QL 注入），
    半径也在此处二次钳制（直接调用方同样受保护）。
    """
    try:
        radius = int(radius_m)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"radius_m 非整数: {radius_m!r}") from exc
    if not 1 <= radius <= _MAX_POI_RADIUS_M:
        raise ValueError(f"radius_m 须在 [1, {_MAX_POI_RADIUS_M}]")
    clean_cats: List[str] = []
    for cat in categories:
        text = str(cat).strip().lower()
        if not _SAFE_POI_CATEGORY.fullmatch(text):
            raise ValueError(f"非法 POI 类别: {cat!r}")
        clean_cats.append(text)

    sampled = coords[:: max(1, len(coords) // 40)]
    if coords[-1] != sampled[-1]:
        sampled.append(coords[-1])
    path = ",".join(f"{c[1]:.6f},{c[0]:.6f}" for c in sampled)
    cat_map = {"cafe": 'node["amenity"="cafe"]', "convenience_store": 'node["shop"="convenience"]', "convenience": 'node["shop"="convenience"]'}
    parts = []
    for cat in clean_cats:
        sel = cat_map.get(cat)
        if not sel:
            # 通用：把类别当 OSM amenity 值检索（已过白名单校验，无 QL 特殊字符）
            sel = f'node["amenity"]="{cat}"'
        parts.append(f'{sel}(around:{radius},{path});')
    body = "\n  ".join(parts) if parts else f'node["amenity"="cafe"](around:{radius},{path});'
    # 只返回查询体（_query_overpass 会统一补 [out:json] 与 out body geom 包装），
    # 不要再自带 out 声明/out body，否则会被重复包装导致 Overpass 400。
    return "(\n  " + body + "\n)"


def register_trip_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="route_with_poi",
        description=(
            "真实路网「路线 + 沿线 POI」一次完成：geocode 起终点（或直接用坐标）→ "
            "OSRM 真实路网路径（多顶点折线，非直线）→ 沿线 radius_m 内 POI 检索（限制在"
            "路线 buffer 内，不是按区域）→ 返回路线 LineString + 起终点 + 沿线 POI + "
            "总距离 distance_m + 预计耗时 duration_s。适用于真实路网导航、沿途设施检索、"
            "服务覆盖分析。profile：foot/driving/cycling。"
        ),
        tier=2,
        domains=["network"],
        capabilities=["external_route_planning"],
        args_model=RouteWithPoiArgs,
        side_effect="cacheable_read",
        deterministic=False,
        network=True,
        latency_class="slow",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("路由", "路网", "导航", "osrm", "沿线POI", "沿途设施", "路线规划", "route with poi"),
        failure_modes=("geocode_failed", "no_route", "overpass_unavailable", "invalid_args"),
    )
    async def route_with_poi(
        origin: Any,
        destination: Any,
        profile: str = "foot",
        poi_categories: Optional[List[str]] = None,
        radius_m: int = 200,
        session_id: str = "",
    ) -> dict:
        raw_cats = poi_categories or ["cafe", "convenience_store"]
        if len(raw_cats) > _MAX_POI_CATEGORIES:
            return {"status": "error", "code": "invalid_args",
                    "message": f"poi_categories 最多 {_MAX_POI_CATEGORIES} 个"}
        cats: List[str] = []
        for cat in raw_cats:
            text = str(cat).strip().lower()
            if not _SAFE_POI_CATEGORY.fullmatch(text):
                return {"status": "error", "code": "invalid_args",
                        "message": f"poi_categories 含非法类别: {cat!r}（仅接受字母/数字/下划线）"}
            cats.append(text)
        try:
            radius = int(radius_m)
        except (TypeError, ValueError):
            return {"status": "error", "code": "invalid_args",
                    "message": f"radius_m 非整数: {radius_m!r}"}
        if not 1 <= radius <= _MAX_POI_RADIUS_M:
            return {"status": "error", "code": "invalid_args",
                    "message": f"radius_m 须在 [1, {_MAX_POI_RADIUS_M}]"}
        radius_m = radius
        # 1) geocode（地名 → 坐标；已是坐标则直接用）
        async def resolve(pt: Any, label: str) -> Tuple[Optional[Dict[str, float]], Optional[str]]:
            if isinstance(pt, str) and not pt.strip().startswith("[") and not pt.strip().startswith("{") and "," not in pt:
                g = await _geocode_one(pt)
                if g is None:
                    return None, f"{label} 地理编码失败：{pt!r}"
                return g, None
            try:
                lng, lat = _coerce_point(pt, label)
                return {"lng": lng, "lat": lat}, None
            except ValueError as e:
                return None, str(e)

        o, err = await resolve(origin, "origin")
        if o is None:
            return {"status": "error", "code": "geocode_failed", "message": err}
        d, err = await resolve(destination, "destination")
        if d is None:
            return {"status": "error", "code": "geocode_failed", "message": err}

        # 2) OSRM 真实路网路径
        from app.tools.osrm_routing import _shape_result, _OSRM_BASE
        prof = (profile or "foot").strip().lower()
        if prof not in ("foot", "driving", "cycling"):
            return {"status": "error", "code": "invalid_args", "message": f"profile 不支持 {profile!r}"}
        url = (
            f"{_OSRM_BASE}/{prof}/{o['lng']:.6f},{o['lat']:.6f};{d['lng']:.6f},{d['lat']:.6f}"
            f"?overview=full&geometries=geojson&steps=false"
        )
        route_res = await tracked_provider_get("osrm", url, {}, timeout=40)
        shaped = _shape_result(route_res, o["lng"], o["lat"], d["lng"], d["lat"], prof, cached=False)
        if shaped.get("status") != "success":
            return {"status": "error", "code": "no_route", "message": shaped.get("message", "OSRM 未返回可行路径"), "hint": shaped.get("hint")}
        coords = shaped["route"]["geometry"]["coordinates"]

        # 3) 沿线 POI（Overpass，镜像故障切换；限制在路线 buffer 内）
        poi_features: List[Mapping[str, Any]] = []
        poi_error = None
        try:
            q = _overpass_poi_query(coords, cats, radius_m)
            poi_res = await _query_overpass(q, limit=_POI_OVERPASS_LIMIT)
            if poi_res.get("error"):
                poi_error = poi_res["error"]
            else:
                poi_features = list(poi_res.get("features", []))[:_POI_OVERPASS_LIMIT]
        except Exception as e:  # noqa: BLE001 — POI 失败不阻断路线交付（如实披露）
            poi_error = str(e)

        origin_name = place_name(origin, "起点", o)
        destination_name = place_name(destination, "终点", d)
        shown_duration_s, duration_source = duration_for_profile(prof, shaped["distance_km"], shaped["duration_s"])
        shown_duration_min = (
            round(shown_duration_s / 60.0, 1) if shown_duration_s else shaped["duration_min"]
        )
        # 两行各自不超过运行时 CJK 注记的自动换行宽度（8 em），上图时行数可控。
        route_info = (
            f"{_PROFILE_LABEL.get(prof, prof)} {float(shaped['distance_km'] or 0.0):.2f} km\n"
            f"约 {shown_duration_min:g} min"
        )
        collections = build_route_collections(
            o, d, coords, poi_features,
            origin_name=origin_name, destination_name=destination_name, profile=prof, route_info=route_info,
        )
        result: JsonDict = {
            "status": "success",
            "success": True,
            "profile": prof,
            "origin": {**o, "name": origin_name},
            "destination": {**d, "name": destination_name},
            "distance_m": shaped["distance_m"],
            "distance_km": shaped["distance_km"],
            # 展示用耗时按请求方式给出口径；路网服务的原值另存，不混用。
            "duration_s": shown_duration_s,
            "duration_min": shown_duration_min,
            "duration_source": duration_source,
            "service_duration_s": shaped["duration_s"],
            "vertex_count": shaped["vertex_count"],
            "route": {"geometry": shaped["route"]["geometry"], "distance_m": shaped["distance_m"]},
            "poi": {
                "count": len(poi_features),
                "categories": cats,
                "radius_m": radius_m,
                "error": poi_error,
                "sample": [
                    str((f.get("properties") or {}).get("name") or "")
                    for f in poi_features[:5] if isinstance(f, Mapping)
                ],
            },
            "source": "Nominatim (geocoding) + OSRM (real road network) + Overpass (along-route POI)",
        }

        # 4) 直接授权路线 / 起终点 / 沿线 POI 三个 MapSpec 层（一次调用即上图，不依赖
        #    模型再自行挂载），并把相机带到整条路线。
        from app.tools.layer_authoring import (
            author_layers,
            coords_bbox,
            fly_to_command,
            view_for_bbox_webmercator,
        )

        if session_id:
            authored = await author_layers(session_id, route_layer_specs(collections, categories=list(cats)))
            result.update({
                "layer_ids": authored["layer_ids"],
                "layers": authored["layers"],
                "commands": list(authored["commands"]),
                "mapspec": authored["mapspec"],
                "mapspec_fingerprint": authored["mapspec_fingerprint"],
                "mutation_revision": authored["mutation_revision"],
                "authoring_failures": authored["failures"],
            })
            if authored["layers"]:
                bbox = coords_bbox(list(coords) + [[o["lng"], o["lat"]], [d["lng"], d["lat"]]])
                if bbox:
                    # MapLibre 口径的屏幕占比取景（留 40% 边距给注记 / 图例），上限 16：
                    # 极短路线不至于贴到街区级把路线本身挤出画面。
                    cam = await fly_to_command(
                        session_id, view_for_bbox_webmercator(bbox, canvas=(1000, 700), fill=0.6, max_zoom=16.0),
                    )
                    if cam:
                        result["commands"].append(cam)
            else:
                # 授权缝不可用：退回 seam 认可的形状（调度缝自动挂层）
                result["data"] = {"type": "FeatureCollection", "features": [
                    *collections["route"]["features"], *collections["endpoints"]["features"],
                    *collections["poi"]["features"],
                ]}
        else:
            result["data"] = {"type": "FeatureCollection", "features": [
                *collections["route"]["features"], *collections["endpoints"]["features"],
                *collections["poi"]["features"],
            ]}
        duration_note = ""
        if duration_source == "estimated":
            service_speed = (
                f"对应平均 {shaped['distance_km'] / (shaped['duration_s'] / 3600.0):.0f} km/h，是驾车口径"
                if shaped["duration_s"] else "缺失"
            )
            duration_note = (
                f"路网服务返回的耗时 {shaped['duration_min']} min {service_speed}；"
                f"{_PROFILE_LABEL[prof]}耗时已改按 {_PROFILE_SPEED_KMH[prof]:g} km/h 估算。"
            )
            result.setdefault("warnings", []).append(duration_note)
        result["summary"] = (
            f"{_PROFILE_LABEL.get(prof, prof)}路线「{origin_name} → {destination_name}」：{shaped['distance_km']} km / "
            f"{shown_duration_min} min（{'按方式估算' if duration_source == 'estimated' else '路网服务返回'}；"
            f"{shaped['vertex_count']} 个路网顶点）；沿线 {radius_m} m 内 "
            f"{'/'.join(cats)} {len(poi_features)} 个"
            + (f"（POI 检索失败：{poi_error}）" if poi_error else "")
            + (f"；{duration_note}" if duration_note else "")
            + (f"；图层 {' / '.join(result.get('layer_ids') or [])} 已上图" if result.get("layer_ids") else "")
        )
        if result.get("layer_ids"):
            # 成品工具仍以路线为主图层（影响图例与计划绑定）；这与 MapSpec 的
            # 顶→底叠放序是两件事，不让渲染顺序改变产品语义。
            product_layer_ids = [
                layer_id for layer_id in ("route-path", "route-poi", "route-endpoints")
                if layer_id in result["layer_ids"]
            ]
            result["next_action"] = {
                "tool": "webgis_map_product",
                "arguments": {"layer_ids": product_layer_ids,
                              "title": f"{origin_name} → {destination_name} {_PROFILE_LABEL.get(prof, prof)}路线与沿线 POI"},
                "instruction": (
                    f"路线、起终点、沿线 POI 已上图（总路程 {shaped['distance_km']} km，预计 {shown_duration_min} min"
                    f"{'，按方式估算' if duration_source == 'estimated' else ''}，已标在终点注记上）；"
                    f"调用 webgis_map_product 配标题与图例后收口，标题沿用「{_PROFILE_LABEL.get(prof, prof)}路线」与图层一致；"
                    "不要重新取数、重新挂层、改版式或另加起终点标记（起终点圆点与注记已在上层）。"
                ),
            }
        return result
