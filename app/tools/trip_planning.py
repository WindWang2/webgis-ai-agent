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
from typing import Any, Dict, List, Mapping, Optional, Tuple

from pydantic import BaseModel, Field

from app.tools.osm import _query_overpass
from app.tools.osrm_routing import _coerce_point
from app.tools.registry import ToolRegistry, tool
from app.services.provider_health import tracked_provider_get
from app.core.config import settings

logger = logging.getLogger(__name__)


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
    """构造沿路线 buffer 的 Overpass 查询（采样路径点控制查询长度）。"""
    sampled = coords[:: max(1, len(coords) // 40)]
    if coords[-1] != sampled[-1]:
        sampled.append(coords[-1])
    path = ",".join(f"{c[1]:.6f},{c[0]:.6f}" for c in sampled)
    cat_map = {"cafe": 'node["amenity"="cafe"]', "convenience_store": 'node["shop"="convenience"]', "convenience": 'node["shop"="convenience"]'}
    parts = []
    for cat in categories:
        sel = cat_map.get(cat) or cat_map["cafe"] if cat == "cafe" else cat_map.get(cat)
        if not sel:
            # 通用：把类别当 OSM amenity/shop 值检索
            sel = f'node["amenity"="{cat}"]' if cat not in ("convenience_store", "convenience") else cat_map["convenience_store"]
        parts.append(f'{sel}(around:{radius_m},{path});')
    body = "\n  ".join(parts) if parts else f'node["amenity"="cafe"](around:{radius_m},{path});'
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
        domains=["network", "route", "osm"],
        args_model=RouteWithPoiArgs,
        side_effect="cacheable_read",
        deterministic=True,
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
        cats = poi_categories or ["cafe", "convenience_store"]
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
            q = _overpass_poi_query(coords, cats, int(radius_m or 200))
            poi_res = await _query_overpass(q, limit=None)
            if poi_res.get("error"):
                poi_error = poi_res["error"]
            else:
                poi_features = poi_res.get("features", [])
        except Exception as e:  # noqa: BLE001 — POI 失败不阻断路线交付（如实披露）
            poi_error = str(e)

        return {
            "status": "success",
            "profile": prof,
            "origin": o,
            "destination": d,
            "distance_m": shaped["distance_m"],
            "duration_s": shaped["duration_s"],
            "distance_km": shaped["distance_km"],
            "duration_min": shaped["duration_min"],
            "vertex_count": shaped["vertex_count"],
            "route": shaped["route"],
            "poi": {
                "type": "FeatureCollection",
                "features": poi_features,
                "count": len(poi_features),
                "categories": cats,
                "radius_m": radius_m,
                "error": poi_error,
            },
            "source": "Nominatim (geocoding) + OSRM (real road network) + Overpass (along-route POI)",
        }
