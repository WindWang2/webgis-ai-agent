"""OSRM 真实路网路由工具（免 Key，公开 API）。

背景（Open-2 真实路网导航）：Agent 需要「真实步行/骑行/车路网路径 + 总距离 +
预计耗时」，但仓库此前没有直接的 OSRM 工具——只能用 plan_route（Amap/Baidu，
需 API Key）或 network_shortest_path（先 Overpass 拉路网再本地 NetworkGraphEngine，
链路长、易卡）。本工具直接调用公开的 OSRM demo server
（router.project-osrm.org），返回真实路网折线（多顶点、贴合道路转弯）与
distance/duration，供 Agent 直接组装路线、起终点与沿线 POI。

通用性：任何需要真实路网路由的场景（不限于某个城市/地标）。不 Mock——真实
调用 OSRM，失败时退避重试并如实返回错误（绝不退化为起终点直线）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Mapping

from pydantic import BaseModel, Field

from app.lib.public_api_cache import cached_get_json
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

#: OSRM demo server（公开、免 Key、真实路网）。fake-ip 白名单已含此域名。
_OSRM_BASE = "https://router.project-osrm.org/route/v1"
_OSRM_TRIP_BASE = "https://router.project-osrm.org/trip/v1"

def _coerce_point(value: Any, name: str) -> tuple[float, float]:
    """起终点归一化为 (lng, lat)。接受 [lng,lat] / {lng,lat} / {coordinates:[...]}，
    以及这些形式的 JSON 字符串或逗号分隔字符串（模型常把数组写成字符串）。
    """
    if isinstance(value, str):
        text = value.strip()
        # '[lng,lat]' / '{"lng":...}' / '{"coordinates":[...]}' 等 JSON 字符串。
        if text.startswith("[") or text.startswith("{"):
            try:
                value = json.loads(text)
            except ValueError:
                value = None  # 非 JSON → 落到下方错误分支（如实报错）
        elif "," in text:
            # 'lng,lat' 纯逗号分隔字符串。
            parts = text.split(",")
            if len(parts) >= 2:
                try:
                    return float(parts[0]), float(parts[1])
                except ValueError:
                    value = None  # 非数值 → 落到下方错误分支（如实报错）
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return float(value[0]), float(value[1])
    if isinstance(value, dict):
        if "coordinates" in value:
            c = value["coordinates"]
            return float(c[0]), float(c[1])
        if "lng" in value and "lat" in value:
            return float(value["lng"]), float(value["lat"])
        if "lon" in value and "lat" in value:
            return float(value["lon"]), float(value["lat"])
    raise ValueError(f"{name} 坐标无法解析为 (lng, lat)：{value!r}")


class OsrmRouteArgs(BaseModel):
    origin: Any = Field(..., description="起点：[lng,lat] 或 {lng,lat} 或 GeoJSON Point")
    destination: Any = Field(..., description="终点：[lng,lat] 或 {lng,lat} 或 GeoJSON Point")
    profile: str = Field(default="foot", description="出行方式：foot（步行）/driving（驾车）/cycling（骑行）")


def register_osrm_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="osrm_route",
        description=(
            "用公开 OSRM（router.project-osrm.org，免 Key、真实路网）规划起点到终点的"
            "步行/骑行/驾车路径，返回贴合道路的多顶点折线（GeoJSON LineString，顶点数"
            "通常远大于 20）+ 总距离 distance_m + 预计耗时 duration_s + 起终点坐标。"
            "适用于真实路网导航、沿途 POI 检索、服务覆盖等场景。不要用于只需要直线"
            "距离的场合。profile：foot（步行）/driving（驾车）/cycling（骑行）。"
        ),
        tier=2,
        domains=["network"],
        capabilities=["external_route_planning"],
        args_model=OsrmRouteArgs,
        side_effect="cacheable_read",
        deterministic=False,
        network=True,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("路由", "路网", "导航", "osrm", "步行", "路径规划", "shortest path"),
        failure_modes=("unreachable", "invalid_args", "no_route"),
    )
    async def osrm_route(
        origin: Any,
        destination: Any,
        profile: str = "foot",
        session_id: str = "",
    ) -> dict:
        olng, olat = _coerce_point(origin, "origin")
        dlng, dlat = _coerce_point(destination, "destination")
        prof = (profile or "foot").strip().lower()
        if prof not in ("foot", "driving", "cycling"):
            return {"status": "error", "code": "invalid_args", "message": f"profile 不支持 {profile!r}（foot/driving/cycling）"}

        url = (
            f"{_OSRM_BASE}/{prof}/{olng:.6f},{olat:.6f};{dlng:.6f},{dlat:.6f}"
            f"?overview=full&geometries=geojson&steps=false"
        )
        # 短时缓存（PUBLIC_API_CACHE_DIR 可选落盘）：同一路径复跑不打爆免费 API。
        last_error = "osrm: not attempted"
        for attempt in range(3):
            result = await cached_get_json("osrm", url, timeout=30)
            if isinstance(result, dict) and "error" not in result:
                return _shape_result(result, olng, olat, dlng, dlat, prof, cached=False)
            last_error = result.get("error") if isinstance(result, dict) else str(result)
            if attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
        return {
            "status": "error", "code": "unreachable",
            "message": f"OSRM 请求失败：{last_error}",
            "hint": "OSRM demo server 偶发过载，稍后重试；勿退化为起终点直线。",
        }

    # TSP 闭环配送工具（osrm_trip）同域注册——函数在模块尾部定义，
    # 调用期解析无碍。
    register_osrm_trip_tool(registry)


class OsrmTripArgs(BaseModel):
    waypoints: Any = Field(..., description="途经点列表（首个为起始仓库）：[[lng,lat],...]，3~12 个")
    profile: str = Field(default="driving", description="出行方式：driving（驾车）/foot（步行）/cycling（骑行）")


def _coerce_waypoints(value: Any) -> list[tuple[float, float]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("waypoints 无法解析为坐标数组")
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        raise ValueError("waypoints 至少需要 3 个点（1 仓库+2 配送点）")
    if len(value) > 12:
        raise ValueError("waypoints 最多 12 个点（OSRM demo server 公共约束）")
    return [_coerce_point(v, f"waypoints[{i}]") for i, v in enumerate(value)]


def _shape_result(
    data: Mapping[str, Any], olng: float, olat: float, dlng: float, dlat: float,
    profile: str, cached: bool,
) -> dict:
    routes = (data or {}).get("routes") or []
    if not routes:
        return {"status": "error", "code": "no_route", "message": "OSRM 未返回可行路径", "hint": "起终点可能不在路网覆盖内或不可达。"}
    r = routes[0]
    geom = r.get("geometry") or {}
    coords = geom.get("coordinates") or []
    return {
        "status": "success",
        "profile": profile,
        "distance_m": r.get("distance"),
        "duration_s": r.get("duration"),
        "vertex_count": len(coords),
        "route": {
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "distance_m": r.get("distance"),
                "duration_s": r.get("duration"),
                "profile": profile,
                "vertex_count": len(coords),
            },
        },
        "origin": {"lng": olng, "lat": olat},
        "destination": {"lng": dlng, "lat": dlat},
        "distance_km": round((r.get("distance") or 0) / 1000, 3),
        "duration_min": round((r.get("duration") or 0) / 60, 1),
        "source": "OSRM (router.project-osrm.org), real road network",
        "cached": cached,
    }


def register_osrm_trip_tool(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="osrm_trip",
        description=(
            "TSP 旅行商最优闭环配送（公开 OSRM trip 端点，免 Key、真实路网）。"
            "输入 1 个起始仓库+若干配送点（首个坐标固定为起点，roundtrip 闭环），"
            "返回真实路网下的最优访问顺序（visit_order 为原始输入索引的重排）、"
            "贴合路网的闭环折线 geometry、总里程 distance_m 与预计耗时 duration_s。"
            "对照基线：同时返回输入顺序（未优化乱序）的里程/耗时——节省百分比"
            "由工具直接算好（savings_pct），杜绝模型手算错。适用于多点配送路线"
            "优化、巡检路径规划。不要用于点对点导航（用 osrm_route）。"
        ),
        tier=2,
        domains=["network"],
        capabilities=["external_route_planning"],
        args_model=OsrmTripArgs,
        side_effect="cacheable_read",
        deterministic=False,
        network=True,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("tsp", "旅行商", "配送", "闭环", "路线优化", "osrm", "trip"),
        failure_modes=("unreachable", "invalid_args", "no_route"),
    )
    async def osrm_trip(
        waypoints: Any,
        profile: str = "driving",
        session_id: str = "",
    ) -> dict:
        try:
            pts = _coerce_waypoints(waypoints)
        except ValueError as exc:
            return {"status": "error", "code": "invalid_args", "message": str(exc)}
        prof = (profile or "driving").strip().lower()
        if prof not in ("foot", "driving", "cycling"):
            return {"status": "error", "code": "invalid_args", "message": f"profile 不支持 {profile!r}"}

        coord_str = ";".join(f"{lng:.6f},{lat:.6f}" for lng, lat in pts)
        trip_url = (
            f"{_OSRM_TRIP_BASE}/{prof}/{coord_str}"
            f"?roundtrip=true&source=first&overview=full&geometries=geojson"
        )
        # 乱序对照：route 端点按原始输入顺序串联（同点集同闭环），
        # 与 trip 最优序对照即得节省——OSRM route 多点串联即按序路径。
        route_url = (
            f"{_OSRM_BASE}/{prof}/{coord_str};{pts[0][0]:.6f},{pts[0][1]:.6f}"
            f"?overview=false&geometries=geojson&steps=false"
        )

        last_error = "osrm trip: not attempted"
        trip_result = None
        for attempt in range(3):
            trip_result = await cached_get_json("osrm_trip", trip_url, timeout=30)
            if isinstance(trip_result, dict) and "error" not in trip_result:
                break
            last_error = trip_result.get("error") if isinstance(trip_result, dict) else str(trip_result)
            trip_result = None
            if attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
        if trip_result is None:
            return {"status": "error", "code": "unreachable", "message": f"OSRM trip 不可达：{last_error}"}

        trips = trip_result.get("trips") or []
        if not trips:
            return {"status": "error", "code": "no_route", "message": "OSRM trip 返回空（点可能不可达）"}
        trip = trips[0]
        # waypoint_index = 输入原始索引；trip 的 waypoints 数组按访问顺序排列
        wps = trip_result.get("waypoints") or []
        visit_order = [int(w.get("waypoint_index", i)) for i, w in enumerate(wps)]
        opt_dist = float(trip.get("distance") or 0.0)
        opt_dur = float(trip.get("duration") or 0.0)
        geometry = (trip.get("geometry") or {})

        # 乱序对照（尽力而为：对照失败不阻塞主结果，诚实披露）
        naive_dist = None
        naive_dur = None
        route_result = await cached_get_json("osrm", route_url, timeout=30)
        if isinstance(route_result, dict) and "error" not in route_result:
            routes = route_result.get("routes") or []
            if routes:
                naive_dist = float(routes[0].get("distance") or 0.0)
                naive_dur = float(routes[0].get("duration") or 0.0)

        savings_pct = None
        savings_km = None
        if naive_dist and naive_dist > 0:
            savings_km = round((naive_dist - opt_dist) / 1000.0, 3)
            savings_pct = round(100.0 * (naive_dist - opt_dist) / naive_dist, 2)

        return {
            "status": "ok",
            "profile": prof,
            "waypoint_count": len(pts),
            "visit_order": visit_order,
            "optimized": {
                "distance_m": opt_dist,
                "duration_s": opt_dur,
                "distance_km": round(opt_dist / 1000.0, 3),
                "geometry": geometry,
            },
            "unoptimized_baseline": {
                "distance_m": naive_dist,
                "duration_s": naive_dur,
                "distance_km": round(naive_dist / 1000.0, 3) if naive_dist else None,
                "note": "输入顺序闭环对照（overview=false 未取几何）",
            },
            "savings_km": savings_km,
            "savings_pct": savings_pct,
            "api_url": trip_url,
            "source": "OSRM demo server (router.project-osrm.org)",
        }
