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

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.services.provider_health import tracked_provider_get
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

#: OSRM demo server（公开、免 Key、真实路网）。fake-ip 白名单已含此域名。
_OSRM_BASE = "https://router.project-osrm.org/route/v1"

#: 本 QA 会话内的响应缓存目录（同一路径复跑避免打爆免费 API）。
_CACHE_DIR = Path(".qa_artifacts") / "api_cache"


def _cache_key(url: str) -> Path:
    return _CACHE_DIR / f"osrm_{hashlib.sha256(url.encode()).hexdigest()[:24]}.json"


def _coerce_point(value: Any, name: str) -> tuple[float, float]:
    """起终点归一化为 (lng, lat)。接受 [lng,lat] / {lng,lat} / {coordinates:[...]}。"""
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
            except Exception:  # noqa: BLE001 — 非 JSON 则落到后面的错误分支
                pass
        elif "," in text:
            # 'lng,lat' 纯逗号分隔字符串。
            parts = text.split(",")
            if len(parts) >= 2:
                try:
                    return float(parts[0]), float(parts[1])
                except ValueError:
                    pass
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
        domains=["network", "route", "osm"],
        args_model=OsrmRouteArgs,
        side_effect="cacheable_read",
        deterministic=True,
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
        cache_path = _cache_key(url)
        # 同一路径的会话内缓存（避免重跑打爆免费 API）。
        if cache_path.exists() and (time.time() - cache_path.stat().st_mtime) < 3600:
            try:
                data = json.loads(cache_path.read_text())
                return _shape_result(data, olng, olat, dlng, dlat, prof, cached=True)
            except Exception:  # noqa: BLE001 — 缓存不可读则重新拉取
                pass

        last_error = "osrm: not attempted"
        for attempt in range(3):
            result = await tracked_provider_get("osrm", url, {}, timeout=30)
            if isinstance(result, dict) and "error" not in result:
                try:
                    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    cache_path.write_text(json.dumps(result, ensure_ascii=False))
                except Exception:  # noqa: BLE001 — 缓存写失败不影响返回
                    pass
                return _shape_result(result, olng, olat, dlng, dlat, prof, cached=False)
            last_error = result.get("error") if isinstance(result, dict) else str(result)
            if attempt < 2:
                import asyncio
                await asyncio.sleep(1.5 * (attempt + 1))
        return {
            "status": "error", "code": "unreachable",
            "message": f"OSRM 请求失败：{last_error}",
            "hint": "OSRM demo server 偶发过载，稍后重试；勿退化为起终点直线。",
        }


def _shape_result(data: dict, olng, olat, dlng, dlat, profile, cached: bool) -> dict:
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
