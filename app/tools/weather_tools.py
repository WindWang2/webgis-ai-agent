"""公开实时气象工具（Open-Meteo 实时要素 + RainViewer 雷达回波；免 Key、真实请求）。

背景（Open-3「实时气象雷达栅格叠加与矢量风场」）：Agent 需要「区域内站点的实时
气温/风速/风向 → 旋转箭头」与「实时降雨雷达栅格半透明叠加」。此前仓库没有任何
气象数据接入。本模块提供两个通用工具：

- ``weather_current_points``：一组站点（显式坐标 / 地名 geocode / bbox 网格）的
  Open-Meteo current 要素，派生「风向箭头旋转角」字段后**直接授权**两个 MapSpec
  层：按风向字段旋转、按风速分级着色的 symbol 箭头层 + 站点气温/风速注记层。
  风向是气象「来向」，箭头表示「去向」（+180°）；右向字形再 −90°。
- ``weather_radar_overlay``：RainViewer 雷达回波——后端拉取 bbox 内 XYZ 瓦片并
  镶嵌为单张透明 PNG（会话栅格 ref），以 raster-opacity 半透明叠加；回波图例
  取自 RainViewer 官方 dBZ→颜色表（不手写色表）。

通用性：任意站点 / 任意范围；不 Mock——接口失败、瓦片缺失、字段缺失都如实披露。
"""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import io
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, MutableMapping, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from app.core.config import settings
from app.lib.cartography.quantile_breaks import graduated_legend
from app.lib.cartography.thematic_spec import spec_to_paint
from app.lib.public_api_cache import cached_get_json
from app.services.provider_health import health_tracker
from app.tools.layer_authoring import author_layers
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

#: JSON 对象（避免新增 ``dict[str, Any]`` 债务棘轮计数）。
JsonDict = MutableMapping[str, Any]

_OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
_RAINVIEWER_MAPS = "https://api.rainviewer.com/public/weather-maps.json"
#: RainViewer 官方 dBZ→RGBA 颜色表（Universal Blue 是唯一仍维护的色系）。
_RAINVIEWER_COLORS_CSV = "https://www.rainviewer.com/files/rainviewer_api_colors_table.csv"
_RAINVIEWER_SCHEME_COLUMN = "Universal Blue"
_CURRENT_FIELDS = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,"
    "weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
)

#: 一次请求的站点上限（注记可读性 + Open-Meteo 单次多点多上限）。
MAX_POINTS = 64
#: 风速分级色带（Viridis：深紫 → 青绿 → 黄；浅色底图上各级均可辨）。
_WIND_PALETTE = "Viridis"
#: 风场两层的共用源条目 id（同一份站点要素：箭头层 + 注记层）。
_WEATHER_SOURCE_ID = "weather-stations-source"
#: Open-Meteo 风速单位代码 → 图面注记单位。
_WIND_UNIT_LABEL = {"kmh": "km/h", "ms": "m/s", "mph": "mph"}
#: 雷达回波图例的 dBZ 分级 ``(下界, 上界, 代表 dBZ)``：类色取官方表在代表值处的色
#: （官方 Universal Blue 降雨段：弱回波灰褐半透明 → 青/蓝 → 黄/橙 → 红 → 品红/白）。
_RADAR_DBZ_CLASSES: Tuple[Tuple[int, int, int], ...] = (
    (-10, 14, 2), (15, 24, 20), (25, 34, 30), (35, 44, 40), (45, 54, 50), (55, 95, 60),
)
_MERCATOR_LAT_LIMIT = 85.05112878
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
#: 同一会话的雷达叠加串行化（模型常并发按子区域分块调用；串行后「已覆盖即复用」判定才可靠）。
_RADAR_LOCKS: Dict[str, asyncio.Lock] = {}
#: 同一会话、同一雷达帧最多授权的栅格层数（超出只复用，不叠加）。
_MAX_LAYERS_PER_FRAME = 4


# ─── 站点归一化 ─────────────────────────────────────────────────────────────


def _finite(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _first(d: JsonDict, *keys: str) -> Any:
    for key in keys:
        if key in d and d[key] is not None:
            return d[key]
    return None


def parse_stations(
    points: Optional[Sequence[Any]], bbox: Optional[Sequence[float]], grid_step: Optional[float]
) -> Tuple[List[JsonDict], Optional[str]]:
    """归一化站点列表：``[{"name", "lat", "lon"}]``（缺坐标的留待 geocode）。

    ``points`` 元素接受 dict（name/lat/lon 或 latitude/longitude）或纯地名 str；
    或给出 ``bbox=[w,s,e,n] + grid_step`` 生成网格采样点。返回 ``(stations, error)``。
    """
    stations: List[JsonDict] = []
    if points:
        if len(points) > MAX_POINTS:
            return [], f"站点数 {len(points)} 超过上限 {MAX_POINTS}（请减少点或增大 grid_step）"
        for p in points:
            if isinstance(p, str):
                name = p.strip()
                if name:
                    stations.append({"name": name, "lat": None, "lon": None})
                continue
            if not isinstance(p, dict):
                continue
            name = str(_first(p, "name", "label") or "").strip()
            lat = _finite(_first(p, "lat", "latitude"))
            lon = _finite(_first(p, "lon", "lng", "longitude"))
            if lat is not None and lon is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return [], f"站点 {name or p!r} 坐标越界：lat={lat}, lon={lon}"
            stations.append({"name": name, "lat": lat, "lon": lon})
    elif bbox and grid_step:
        if len(bbox) != 4:
            return [], "bbox 需为 [w, s, e, n]"
        try:
            w, s, e, n = (float(v) for v in bbox)
            step = float(grid_step)
        except (TypeError, ValueError):
            return [], "bbox/grid_step 需为数值"
        if not all(math.isfinite(v) for v in (w, s, e, n, step)):
            return [], "bbox/grid_step 需为有限数值"
        if not (step > 0 and s < n):
            return [], "grid_step 需 > 0 且 bbox 南纬 < 北纬"
        if w > e:  # 跨日期变更线：东界 +360° 归一
            e += 360.0
        if not (-90 <= s <= 90 and -90 <= n <= 90 and -180 <= w <= 180 and e - w <= 360):
            return [], "bbox 经纬度越界"
        # 循环前先按网格规模封顶：极小 grid_step 若先生成再查点数，会在
        # MAX_POINTS 检查前阻塞事件循环并耗尽内存（F221）。
        lat_span = (n - s + 1e-9) / step
        lon_span = (e - w + 1e-9) / step
        if not (math.isfinite(lat_span) and math.isfinite(lon_span)):
            return [], f"网格点数超过上限 {MAX_POINTS}（请减少点或增大 grid_step）"
        n_lat = int(math.floor(lat_span)) + 1
        n_lon = int(math.floor(lon_span)) + 1
        if n_lat * n_lon > MAX_POINTS:
            return [], f"网格点数 {n_lat * n_lon} 超过上限 {MAX_POINTS}（请减少点或增大 grid_step）"
        for i in range(n_lat):
            lat = s + i * step
            if lat > n + 1e-9:
                break
            for j in range(n_lon):
                lon = w + j * step
                if lon > e + 1e-9:
                    break
                name = f"{lon:.1f}E {lat:.1f}N" if lon <= 180 else f"{lon - 360:.1f}E {lat:.1f}N"
                stations.append({
                    "name": name, "lat": round(lat, 4), "lon": round(lon, 4),
                    "grid": True,
                })
    else:
        return [], "需提供 points（站点列表）或 bbox + grid_step（网格采样）"
    if not stations:
        return [], "站点列表为空"
    if len(stations) > MAX_POINTS:
        return [], f"站点数 {len(stations)} 超过上限 {MAX_POINTS}（请减少点或增大 grid_step）"
    return stations, None


async def _geocode_station(name: str) -> Optional[Tuple[float, float]]:
    """地名 → (lat, lon)，Nominatim（1 req/s：调用方负责节流）。"""
    from urllib.parse import quote

    url = f"{settings.NOMINATIM_URL}?q={quote(name)}&format=json&limit=1"
    res = await cached_get_json("nominatim", url, ttl_s=86400, timeout=30)
    if isinstance(res, list) and res:
        lat, lon = _finite(res[0].get("lat")), _finite(res[0].get("lon"))
        if lat is not None and lon is not None:
            return lat, lon
    return None


# ─── Open-Meteo ─────────────────────────────────────────────────────────────


def build_meteo_url(lats: Sequence[float], lons: Sequence[float], wind_unit: str) -> str:
    return (
        f"{_OPEN_METEO}?latitude={','.join(f'{v:.4f}' for v in lats)}"
        f"&longitude={','.join(f'{v:.4f}' for v in lons)}"
        f"&current={_CURRENT_FIELDS}&wind_speed_unit={wind_unit}"
    )


def station_feature(idx: int, station: JsonDict, current: JsonDict, wind_unit: str) -> dict:
    """站点要素：原始 current 字段 + 派生「风去向 / 箭头旋转角 / 注记文本」。"""
    lat, lon = float(station["lat"]), float(station["lon"])
    direction = _finite(current.get("wind_direction_10m"))
    speed = _finite(current.get("wind_speed_10m"))
    temp = _finite(current.get("temperature_2m"))
    unit_label = _WIND_UNIT_LABEL.get(wind_unit, wind_unit)
    bearing_to = (direction + 180.0) % 360.0 if direction is not None else None
    rotation = (bearing_to - 90.0) % 360.0 if bearing_to is not None else 0.0
    name = str(station.get("name") or "")
    label_parts = [name] if name and not station.get("grid") else []
    if temp is not None:
        label_parts.append(f"{temp:.1f}°C")
    if speed is not None:
        label_parts.append(f"{speed:.0f}{unit_label}")
    props: JsonDict = {
        "station_id": idx,
        "name": name,
        "latitude": lat,
        "longitude": lon,
        "temperature_2m": temp,
        "apparent_temperature": _finite(current.get("apparent_temperature")),
        "relative_humidity_2m": current.get("relative_humidity_2m"),
        "precipitation": current.get("precipitation"),
        "weather_code": current.get("weather_code"),
        "wind_speed_10m": speed,
        "wind_speed_unit": wind_unit,
        "wind_gusts_10m": _finite(current.get("wind_gusts_10m")),
        "wind_direction_10m": direction,
        "wind_bearing_to": round(bearing_to, 1) if bearing_to is not None else None,
        "arrow_rotation_deg": round(rotation, 1),
        "label_text": " ".join(label_parts),
    }
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


def wind_speed_legend(speeds: Sequence[Any], unit: str, k: int = 5) -> Optional[dict]:
    """风速分位分级图例（palette 与 paint 同源自 legend_spec 投影）。"""
    unit_label = _WIND_UNIT_LABEL.get(unit, unit)
    return graduated_legend(
        "wind_speed_10m", speeds, palette=_WIND_PALETTE, title=f"风速 ({unit_label})", unit=unit_label, k=k,
    )


def wind_arrow_layer(
    layer_id: str, legend: Optional[dict], glyph: str, size_px: int,
    source_id: str = _WEATHER_SOURCE_ID,
) -> dict:
    """风向箭头 symbol 层：字形按 ``arrow_rotation_deg`` 字段旋转（贴地、不顺倒）。"""
    paint: JsonDict = {"strokeColor": "#ffffff", "strokeWidth": 1.2}
    if legend:
        color, _warn = spec_to_paint(legend, "#2563eb")
        if color:
            paint["color"] = color
    layer: JsonDict = {
        "id": layer_id,
        "source": source_id,
        "type": "symbol",
        "paint": paint,
        "layout": {
            "text-field": glyph,
            "text-size": int(size_px),
            "text-rotate": ["coalesce", ["get", "arrow_rotation_deg"], 0],
            "text-rotation-alignment": "map",
            "text-keep-upright": False,
            "text-allow-overlap": True,
            "text-ignore-placement": True,
        },
    }
    if legend:
        layer["legend_spec"] = legend
    return layer


def station_label_layer(layer_id: str, source_id: str = _WEATHER_SOURCE_ID) -> dict:
    """站点注记层：小圆点 + 气温/风速文字（``label`` 契约，字段 label_text）。"""
    return {
        "id": layer_id,
        "source": source_id,
        "type": "circle",
        "paint": {"color": "#111827", "radius": 2.5, "strokeColor": "#ffffff", "strokeWidth": 1.0, "opacity": 0.9},
        "label": {"field": "label_text", "size": 12, "color": "#111827", "haloColor": "#ffffff", "haloWidth": 1.2},
    }


# ─── RainViewer ─────────────────────────────────────────────────────────────


def mercator_xy(lon: float, lat: float, z: int) -> Tuple[float, float]:
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(max(-_MERCATOR_LAT_LIMIT, min(_MERCATOR_LAT_LIMIT, lat)))
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return x, y


def tile_bounds(x: int, y: int, z: int) -> List[float]:
    n = 2 ** z
    west = x / n * 360.0 - 180.0
    east = (x + 1) / n * 360.0 - 180.0
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return [west, south, east, north]


def tile_grid(bbox: Sequence[float], max_zoom: int, max_tiles: int) -> Tuple[int, int, int, int, int]:
    """覆盖 bbox 的瓦片范围 ``(z, x0, x1, y0, y1)``：取瓦片数不超过上限的最大 zoom。"""
    w, s, e, n = (float(v) for v in bbox)
    if w > e:  # 跨日期变更线：东界 +360°
        e += 360.0
    z = max(0, int(max_zoom))
    while True:
        x0f, y0f = mercator_xy(w, n, z)
        x1f, y1f = mercator_xy(e, s, z)
        x0, x1 = math.floor(x0f), math.floor(x1f)
        y0, y1 = math.floor(y0f), math.floor(y1f)
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= max_tiles or z <= 0:
            return z, x0, x1, y0, y1
        z -= 1


def mosaic_bounds(z: int, x0: int, x1: int, y0: int, y1: int) -> List[float]:
    n = 2 ** z
    west = x0 / n * 360.0 - 180.0
    east = (x1 + 1) / n * 360.0 - 180.0
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y1 + 1) / n))))
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y0 / n))))
    return [round(west, 6), round(south, 6), round(east, 6), round(north, 6)]


def covering_overlay(entries: Sequence[dict], frame_epoch: int, zoom: int, bbox: Sequence[float]) -> Optional[dict]:
    """会话内已有的雷达叠加里，是否有「同一帧、zoom 不低于请求、范围包含请求 bbox」的。

    命中则返回该条记录（调用方据此**不重复叠加**——模型常误以为单次请求有面积
    上限而把区域拆成多块反复调用，叠加多层半透明栅格并把相机带偏）。
    """
    w, s, e, n = (float(v) for v in bbox)
    if w > e:  # 跨日期变更线：与 tile_grid 同一归一口径
        e += 360.0
    for entry in entries or []:
        if not isinstance(entry, dict) or entry.get("frame_epoch") != frame_epoch:
            continue
        if int(entry.get("zoom") or 0) < int(zoom):
            continue
        bounds = entry.get("bounds") or []
        if len(bounds) != 4:
            continue
        bw, bs, be, bn = (float(v) for v in bounds)
        if bw <= w + 1e-6 and be >= e - 1e-6 and bs <= s + 1e-6 and bn >= n - 1e-6:
            return dict(entry)
    return None


def pick_frame(meta: dict, offset_min: int) -> Optional[dict]:
    """选取最接近「最新观测帧 + offset 分钟」的帧（负数回看、正数进入临近预报）。"""
    radar = (meta or {}).get("radar") or {}
    frames = list(radar.get("past") or []) + list(radar.get("nowcast") or [])
    past = radar.get("past") or []
    if not frames or not past:
        return None
    target = int(past[-1]["time"]) + int(offset_min) * 60
    frame = min(frames, key=lambda f: abs(int(f["time"]) - target))
    out = dict(frame)
    out["kind"] = "nowcast" if frame in (radar.get("nowcast") or []) else "past"
    return out


def parse_color_table(text: str) -> Dict[int, str]:
    """RainViewer 官方颜色表 CSV → {dBZ: '#rrggbbaa'}（Universal Blue 列）。"""
    rows = list(csv.reader(io.StringIO(text)))
    if len(rows) < 2:
        return {}
    header = rows[0]
    col = header.index(_RAINVIEWER_SCHEME_COLUMN) if _RAINVIEWER_SCHEME_COLUMN in header else 3
    table: Dict[int, str] = {}
    for row in rows[1:]:
        if len(row) <= col:
            continue
        try:
            dbz = int(row[0])
        except ValueError:
            continue
        color = row[col].strip()
        # CSV 先列降雨段、再列降雪段（dBZ 重复）：同一 dBZ 以首次出现的降雨色为准；
        # 弱回波段是半透明色（保留 RGB），全透明行（无回波）跳过。
        if len(color) == 9 and not color.endswith("00") and dbz not in table:
            table[dbz] = "#" + color[1:7]
    return table


def radar_echo_legend(table: Dict[int, str]) -> Optional[dict]:
    """雷达回波图例：按 dBZ 分级，类色取官方表在该区间的中值（无表则不编造）。"""
    if not table:
        return None
    categories = []
    last = len(_RADAR_DBZ_CLASSES) - 1
    for index, (lo, hi, probe) in enumerate(_RADAR_DBZ_CLASSES):
        color = None
        for delta in range(0, 30):
            for candidate in (probe + delta, probe - delta):
                if candidate in table and lo <= candidate <= hi:
                    color = table[candidate]
                    break
            if color:
                break
        if not color:
            continue
        if index == 0:
            label = f"<{hi + 1} dBZ"
        elif index == last:
            label = f"≥{lo} dBZ"
        else:
            label = f"{lo}–{hi} dBZ"
        categories.append({"key": f"{lo}_{hi}", "color": color, "label": label})
    if not categories:
        return None
    return {
        "type": "categorical",
        "field": "dBZ",
        "categories": categories,
        "title": "雷达回波强度 (dBZ)",
        "note": "RainViewer Universal Blue 官方色表",
    }


async def _fetch_png(url: str) -> Optional[bytes]:
    """经共享 aiohttp 客户端拉取 PNG 瓦片（provider 健康追踪：熔断/限流）。

    WP4 出站收口：瓦片 URL 的 host 取自 RainViewer 元数据应答（服务端可控），
    抓取前过 SSRF 预检门（与 worldbank boundaries 同口径）——拒绝即计入
    provider 失败并返回 None，不发起请求。
    """
    from aiohttp import ClientTimeout

    from app.core.network import get_shared_client, get_ssl_context
    from app.services.data_fabric.security import DataFabricSecurity, DataFabricSecurityError

    try:
        DataFabricSecurity.validate_url(url, allow_private=False)
    except DataFabricSecurityError as exc:
        await health_tracker.record_error("rainviewer", exc)
        return None
    if not await health_tracker.record_attempt("rainviewer"):
        return None
    try:
        session = await get_shared_client()
        async with session.get(
            url,
            ssl=get_ssl_context(),
            proxy=settings.HTTPS_PROXY or settings.HTTP_PROXY,
            timeout=ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                await health_tracker.record_error("rainviewer")
                return None
            data = await resp.read()
    except Exception as exc:  # noqa: BLE001 — 瓦片失败计数后返回 None（由调用方披露）
        await health_tracker.record_error("rainviewer", exc)
        return None
    if not data.startswith(_PNG_SIGNATURE):
        await health_tracker.record_error("rainviewer")
        return None
    await health_tracker.record_success("rainviewer")
    return data


#: 官方色表进程内缓存（静态表，24h）：(fetched_at, table)。
_COLOR_TABLE_CACHE: Dict[str, Tuple[float, Dict[int, str]]] = {}


async def official_color_table() -> Dict[int, str]:
    """RainViewer 官方 dBZ→颜色表（CSV 文本；失败返回空表，调用方不编造图例）。"""
    hit = _COLOR_TABLE_CACHE.get(_RAINVIEWER_COLORS_CSV)
    if hit is not None and time.time() - hit[0] < 86400:
        return hit[1]
    text = await _fetch_text("rainviewer-api", _RAINVIEWER_COLORS_CSV)
    table = parse_color_table(text) if text else {}
    if table:
        _COLOR_TABLE_CACHE[_RAINVIEWER_COLORS_CSV] = (time.time(), table)
    return table


async def _fetch_text(provider: str, url: str) -> Optional[str]:
    """经共享 aiohttp 客户端拉取文本（provider 健康追踪：熔断/限流）。"""
    from aiohttp import ClientTimeout

    from app.core.network import get_shared_client, get_ssl_context

    if not await health_tracker.record_attempt(provider):
        return None
    try:
        session = await get_shared_client()
        async with session.get(
            url,
            ssl=get_ssl_context(),
            proxy=settings.HTTPS_PROXY or settings.HTTP_PROXY,
            timeout=ClientTimeout(total=20),
        ) as resp:
            if resp.status != 200:
                await health_tracker.record_error(provider)
                return None
            text = await resp.text()
    except Exception as exc:  # noqa: BLE001 — 失败计数后返回 None（由调用方披露）
        await health_tracker.record_error(provider, exc)
        return None
    await health_tracker.record_success(provider)
    return text


def mosaic_tiles(tiles: Dict[Tuple[int, int], bytes], x0: int, x1: int, y0: int, y1: int) -> Tuple[bytes, float]:
    """瓦片拼接为 RGBA PNG；返回 ``(png_bytes, 非透明像元占比 0–100)``。"""
    from PIL import Image

    size = 256
    canvas = Image.new("RGBA", ((x1 - x0 + 1) * size, (y1 - y0 + 1) * size), (0, 0, 0, 0))
    opaque = 0
    for (x, y), raw in tiles.items():
        tile = Image.open(io.BytesIO(raw))
        tile.load()
        if tile.size != (size, size):
            tile = tile.resize((size, size))
        if tile.mode != "RGBA":
            tile = tile.convert("RGBA")
        canvas.paste(tile, ((x - x0) * size, (y - y0) * size))
        opaque += sum(tile.getchannel("A").histogram()[1:])
    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    total = canvas.size[0] * canvas.size[1]
    return buf.getvalue(), (100.0 * opaque / total if total else 0.0)


# ─── 工具注册 ───────────────────────────────────────────────────────────────


class WeatherCurrentPointsArgs(BaseModel):
    points: Optional[List[Any]] = Field(
        default=None,
        description="站点列表：[{name, lat, lon}] 或 [{name: '东京'}]（地名走地理编码）或 ['东京', '首尔']",
    )
    bbox: Optional[List[float]] = Field(
        default=None,
        description="网格采样范围 [w, s, e, n]（与 grid_step 搭配）",
        # 采样点 ≤ MAX_POINTS，抓取成本与面积无关：不受全局面积预算拦截。
        json_schema_extra={"bbox_budget_km2": None},
    )
    grid_step: Optional[float] = Field(default=None, description="网格采样步长（度）")
    wind_speed_unit: str = Field(default="kmh", description="风速单位：kmh / ms / mph")
    arrow_glyph: str = Field(
        default="▶",
        description="风向箭头字形（右向字形；旋转角自动换算）。缺省 ▶ 在常见字体回退里均可出字",
    )
    arrow_size: int = Field(default=22, description="箭头字号（px）")
    add_map_layers: bool = Field(default=True, description="是否直接授权风向箭头层 + 站点注记层到地图")


class WeatherRadarOverlayArgs(BaseModel):
    bbox: List[float] = Field(
        ...,
        description="雷达叠加范围 [w, s, e, n]",
        # 瓦片数由 max_tiles 封顶（范围大只降 zoom），抓取成本与面积无关。
        json_schema_extra={"bbox_budget_km2": None},
    )
    frame_offset_min: int = Field(default=0, description="相对最新观测帧的分钟偏移（负数回看过去帧，正数取临近预报帧）")
    opacity: float = Field(default=0.55, description="栅格不透明度 0.05–1（半透明以保留底图轮廓）")
    max_zoom: int = Field(
        default=5,
        description="瓦片最大 zoom（区域级 5 ≈ 4.5 km/px）。范围无面积上限：bbox 较大时自动降低 zoom",
    )
    max_tiles: int = Field(
        default=48,
        description=(
            "单次瓦片预算，只用于自动选 zoom，**不限制覆盖范围**（范围永远 = 整个 bbox）。"
            "分辨率由 max_zoom 决定：同一 max_zoom 下整幅 bbox 与分块结果逐像素相同，"
            "所以不要为了分辨率把 bbox 分块"
        ),
    )


def register_weather_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="weather_current_points",
        description=(
            "公开 Open-Meteo 实时气象（免 Key）：一组站点（坐标或地名）或 bbox 网格的"
            "实时气温、风速、风向，直接生成「按风向旋转、按风速着色的箭头符号层 + "
            "站点气温/风速注记层」并上图，返回站点数与风速/气温范围。适用于天气态势、"
            "风场、气温分布图。"
        ),
        tier=2,
        domains=["raster"],
        capabilities=["dataset_materialization"],
        args_model=WeatherCurrentPointsArgs,
        side_effect="state_mutation",
        deterministic=False,
        network=True,
        latency_class="slow",
        memory_class="light",
        scale_class="small",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("气象", "天气", "风场", "风向", "风速", "气温", "open-meteo", "weather", "wind"),
        failure_modes=("invalid_args", "geocode_failed", "api_unavailable", "no_data"),
    )
    async def weather_current_points(
        points: Optional[List[Any]] = None,
        bbox: Optional[List[float]] = None,
        grid_step: Optional[float] = None,
        wind_speed_unit: str = "kmh",
        arrow_glyph: str = "▶",
        arrow_size: int = 22,
        add_map_layers: bool = True,
        session_id: str = "",
    ) -> dict:
        unit = (wind_speed_unit or "kmh").strip().lower()
        if unit not in ("kmh", "ms", "mph"):
            return {"success": False, "code": "invalid_args", "message": f"wind_speed_unit 不支持 {wind_speed_unit!r}（kmh/ms/mph）"}
        stations, err = parse_stations(points, bbox, grid_step)
        if err:
            return {"success": False, "code": "invalid_args", "message": err}

        # 地名 → 坐标（Nominatim 1 req/s：串行 + 节流）
        pending = [s for s in stations if s["lat"] is None or s["lon"] is None]
        for i, s in enumerate(pending):
            if i:
                await asyncio.sleep(1.1)
            hit = await _geocode_station(s["name"])
            if hit is None:
                return {"success": False, "code": "geocode_failed", "message": f"站点地理编码失败：{s['name']!r}"}
            s["lat"], s["lon"] = hit

        url = build_meteo_url([s["lat"] for s in stations], [s["lon"] for s in stations], unit)
        raw = await cached_get_json("open-meteo", url, timeout=30)
        if not isinstance(raw, (dict, list)):
            return {"success": False, "code": "api_unavailable", "message": str((raw or {}).get("error") if isinstance(raw, dict) else raw)}
        if isinstance(raw, dict) and "error" in raw:
            return {"success": False, "code": "api_unavailable", "message": f"Open-Meteo: {raw.get('error')} {raw.get('reason') or ''}".strip()}
        blocks = raw if isinstance(raw, list) else [raw]
        if len(blocks) != len(stations):
            return {"success": False, "code": "no_data", "message": f"Open-Meteo 返回 {len(blocks)} 个站点，期望 {len(stations)}"}

        features = []
        skipped = 0
        for idx, (station, block) in enumerate(zip(stations, blocks)):
            current = (block or {}).get("current")
            if not isinstance(current, dict) or current.get("wind_speed_10m") is None:
                skipped += 1
                continue
            features.append(station_feature(idx, station, current, unit))
        if not features:
            return {"success": False, "code": "no_data", "message": "Open-Meteo 未返回任何站点的 current 字段"}

        speeds = [f["properties"]["wind_speed_10m"] for f in features]
        temps = [t for t in (f["properties"]["temperature_2m"] for f in features) if t is not None]
        dirs = [d for d in (f["properties"]["wind_direction_10m"] for f in features) if d is not None]
        legend = wind_speed_legend(speeds, unit)
        fc = {"type": "FeatureCollection", "features": features}
        unit_label = _WIND_UNIT_LABEL.get(unit, unit)
        summary = f"{len(features)} 个站点实时气象：风速 {min(speeds):g}–{max(speeds):g} {unit_label}"
        if temps:
            summary += f"，气温 {min(temps):.1f}–{max(temps):.1f}°C"
        if dirs:
            summary += f"，风向 {min(dirs):.0f}°–{max(dirs):.0f}°"
        result: JsonDict = {
            "success": True,
            "source": "Open-Meteo current (api.open-meteo.com)",
            "api_url": url,
            "station_count": len(features),
            "feature_count": len(features),
            "skipped_count": skipped,
            "wind_speed_unit": unit,
            "wind_speed_range": [min(speeds), max(speeds)],
            "temperature_range": [min(temps), max(temps)] if temps else None,
            "wind_direction_range": [min(dirs), max(dirs)] if dirs else None,
            "legend_spec": legend,
            "summary": summary,
        }
        if add_map_layers and session_id:
            # 第一层带内联要素（铸 ref），第二层沿用同一 ref（共用源条目）。
            authored = await author_layers(session_id, [
                {"role": "wind_arrows", "layer": wind_arrow_layer("wind-arrows", legend, arrow_glyph, arrow_size), "source_data": fc},
                {"role": "station_labels", "layer": station_label_layer("weather-stations")},
            ])
            result.update({
                "layer_ids": authored["layer_ids"],
                "layers": authored["layers"],
                "commands": authored["commands"],
                "mapspec": authored["mapspec"],
                "mapspec_fingerprint": authored["mapspec_fingerprint"],
                "mutation_revision": authored["mutation_revision"],
                "runtime_patch": authored["runtime_patch"],
                "runtime_projection_fingerprint": authored["runtime_projection_fingerprint"],
                "layer_id": authored["layer_id"],
                "result_ref": authored["result_ref"],
                "authoring_failures": authored["failures"],
                "next_action": {
                    "tool": "webgis_map_product",
                    "arguments": {"layer_ids": authored["layer_ids"]},
                    "instruction": "带全部 layer_ids 调用 webgis_map_product 完成整饰与复合图例（风速色阶）后再收口；不要重复取数或检索工具面。",
                },
            })
            if authored["failures"] and not authored["layers"]:
                result["success"] = False
                result["code"] = "authoring_failed"
        elif add_map_layers:
            result["data"] = fc  # 无会话上下文：退回裸 FC（dispatch seam 仍会自动挂层）
            result["warnings"] = ["缺少 session_id：未授权箭头/注记层，退回自动结果层"]
        return result

    @tool(
        registry,
        name="weather_radar_overlay",
        description=(
            "公开 RainViewer 实时降雨雷达（免 Key）：后端拉取 bbox 内最新雷达回波瓦片，"
            "拼接为一张透明 PNG 以栅格图层半透明叠加到底图上（保留底图轮廓），并附"
            "官方 dBZ 回波图例。可回看过去帧或取临近预报帧。适用于天气态势、降雨监测图。"
        ),
        tier=2,
        domains=["raster"],
        capabilities=["raster_source"],
        args_model=WeatherRadarOverlayArgs,
        side_effect="artifact_creation",
        deterministic=False,
        network=True,
        latency_class="slow",
        memory_class="medium",
        scale_class="small",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("气象", "天气", "雷达", "降雨", "回波", "rainviewer", "radar", "precipitation"),
        failure_modes=("invalid_args", "api_unavailable", "no_frame"),
    )
    async def weather_radar_overlay(
        bbox: List[float],
        frame_offset_min: int = 0,
        opacity: float = 0.55,
        max_zoom: int = 5,
        max_tiles: int = 48,
        session_id: str = "",
    ) -> dict:
        try:
            w, s, e, n = (float(v) for v in bbox)
        except (TypeError, ValueError):
            return {"success": False, "code": "invalid_args", "message": "bbox 需为 [w, s, e, n] 数值"}
        if not (-90 <= s < n <= 90) or not (-180 <= w <= 180 and -180 <= e <= 180):
            return {"success": False, "code": "invalid_args", "message": f"bbox 越界：{bbox}"}
        alpha = min(1.0, max(0.05, float(opacity)))
        max_tiles = max(1, min(int(max_tiles), 64))
        lock = _RADAR_LOCKS.setdefault(session_id or "-", asyncio.Lock()) if session_id else None
        if lock is not None:
            await lock.acquire()
        try:
            return await _weather_radar_overlay_locked(
                bbox=[w, s, e, n], frame_offset_min=frame_offset_min, alpha=alpha,
                max_zoom=int(max_zoom), max_tiles=max_tiles, session_id=session_id,
            )
        finally:
            if lock is not None:
                lock.release()


async def _weather_radar_overlay_locked(
    *, bbox: List[float], frame_offset_min: int, alpha: float, max_zoom: int,
    max_tiles: int, session_id: str,
) -> dict:
    w, s, e, n = (float(v) for v in bbox)
    meta = await cached_get_json("rainviewer-api", _RAINVIEWER_MAPS, ttl_s=300, timeout=20)
    if not isinstance(meta, dict) or "error" in meta:
        return {"success": False, "code": "api_unavailable", "message": f"RainViewer 元数据失败：{(meta or {}).get('error') if isinstance(meta, dict) else meta}"}
    frame = pick_frame(meta, int(frame_offset_min))
    if frame is None:
        return {"success": False, "code": "no_frame", "message": "RainViewer 未返回任何雷达帧"}
    host = str(meta.get("host") or "").rstrip("/")
    frame_epoch = int(frame["time"])
    frame_iso = datetime.fromtimestamp(frame_epoch, tz=timezone.utc).isoformat(timespec="minutes")
    z, x0, x1, y0, y1 = tile_grid([w, s, e, n], int(max_zoom), max_tiles)

    # 同会话、同帧、zoom 不低于请求且范围已覆盖 → 不重复叠加（如实告知）。
    prior: list = []
    if session_id:
        from app.services.session_data import session_data_manager

        try:
            state = await session_data_manager.get_map_state(session_id) or {}
            prior = [x for x in (state.get("weather_radar") or []) if isinstance(x, dict)]
        except Exception as exc:  # noqa: BLE001 — 状态不可读只意味着无法判重，照常叠加
            logger.debug("[weather] radar state unreadable: %s", exc)
        covered = covering_overlay(prior, frame_epoch, z, [w, s, e, n])
        same_frame = [x for x in prior if x.get("frame_epoch") == frame_epoch]
        if not covered and len(same_frame) >= _MAX_LAYERS_PER_FRAME:
            return {
                "success": True,
                "reused": True,
                "summary": (
                    f"本会话同一雷达帧（{frame_iso}）已叠加 {len(same_frame)} 层，达到上限；"
                    "该帧其余范围请直接复用已叠加图层（雷达范围没有面积上限，单次整幅 bbox 即可覆盖）。"
                ),
                "covered_by": same_frame[0],
                "next_action": {
                    "tool": "webgis_map_product",
                    "instruction": "带全部 layer_ids 调用 webgis_map_product 完成整饰后收口；不要再叠加雷达。",
                },
            }
        if covered:
            return {
                "success": True,
                "reused": True,
                "summary": (
                    f"请求范围已被本会话同一雷达帧（{frame_iso}）的已叠加图层覆盖"
                    f"（已有 zoom {covered.get('zoom')} ≥ 请求的 {z}），未重复叠加。"
                    "雷达范围没有面积上限；需要更高分辨率请提高 max_zoom / max_tiles，"
                    "不要按子区域重复调用。"
                ),
                "covered_by": covered,
                "next_action": {
                    "tool": "webgis_map_product",
                    "instruction": "雷达与风场图层已就绪：带全部 layer_ids 调用 webgis_map_product 完成整饰后收口。",
                },
            }
    coords = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    gate = asyncio.Semaphore(6)
    sample_url = None

    async def grab(x: int, y: int) -> Optional[bytes]:
        nonlocal sample_url
        url = f"{host}{frame['path']}/256/{z}/{x % (2 ** z)}/{y}/2/1_1.png"
        if sample_url is None:
            sample_url = url
        async with gate:
            return await _fetch_png(url)

    fetched = await asyncio.gather(*(grab(x, y) for x, y in coords))
    tiles = {c: raw for c, raw in zip(coords, fetched) if raw}
    failed = len(coords) - len(tiles)
    if not tiles:
        return {
            "success": False, "code": "api_unavailable",
            "message": f"RainViewer 瓦片全部失败（{len(coords)} 张，zoom {z}）；可能触发速率限制或熔断，请稍后重试。",
        }
    png, coverage = await asyncio.to_thread(mosaic_tiles, tiles, x0, x1, y0, y1)
    bounds = mosaic_bounds(z, x0, x1, y0, y1)

    table = await official_color_table()
    legend = radar_echo_legend(table)

    raster_id = "weather-radar-" + hashlib.sha256(f"{frame_epoch}:{z}:{x0}:{x1}:{y0}:{y1}".encode()).hexdigest()[:16]
    image: Any
    image_ref: Optional[str] = None
    if session_id:
        from app.services.mapspec.store import mapspec_store_instance
        from app.services.raster_store import save_png

        try:
            session_dir = mapspec_store_instance.get_session_dir(session_id)
            image_ref = await asyncio.to_thread(save_png, session_dir, raster_id, png)
            image = image_ref
        except Exception as exc:  # noqa: BLE001 — 落盘失败退回 data URL（仍可上图）
            logger.warning("[weather] radar raster store failed, fallback to data URL: %s", exc)
            image_ref = None
            image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    else:
        image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")

    result: JsonDict = {
        "success": True,
        "type": "heatmap_raster",
        "raster_kind": "radar_echo",
        "command": "add_heatmap_raster",
        "image": image,
        "bbox": bounds,
        "raster_opacity": alpha,
        "legend_spec": legend,
        "summary": (
            f"RainViewer 雷达回波 {frame_iso}（{frame.get('kind')}）已整幅半透明叠加到 bbox "
            f"[{w:g},{s:g},{e:g},{n:g}]（不透明度 {alpha:g}）：{len(tiles)} 张瓦片 zoom {z}，"
            f"回波覆盖 {coverage:.1f}% 像元。范围无面积上限——大范围只会自动降低 zoom；"
            "同一帧无需按子区域重复调用（重复调用会叠多层）。"
        ),
        "algorithm": "rainviewer_radar_echo",
        "analysis_type": (
            f"radar_echo frame={frame_iso} kind={frame.get('kind')} tiles={len(tiles)}/{len(coords)} "
            f"zoom={z} coverage_pct={coverage:.1f}"
        ),
        "next_action": {
            "tool": "webgis_map_product",
            "instruction": "雷达与风场图层就绪后，带全部 layer_ids 调用 webgis_map_product 完成整饰"
                           "（复合图例：风速色阶 + 雷达回波 dBZ）再收口；不要为子区域重复叠加雷达。",
        },
        "source": "RainViewer (api.rainviewer.com + tilecache.rainviewer.com), Universal Blue",
        "frame": {"time": frame_iso, "epoch": frame_epoch, "kind": frame.get("kind"), "path": frame.get("path")},
        "tiles": {"zoom": z, "count": len(tiles), "failed": failed, "sample_url": sample_url},
        "coverage_pct": round(coverage, 2),
        "image_bytes": len(png),
    }
    if image_ref:
        result["result_ref"] = image_ref
    if session_id:
        try:
            from app.services.session_data import session_data_manager

            await session_data_manager.set_map_state(session_id, "weather_radar", [
                *(prior or [])[-7:],
                {"frame_epoch": frame_epoch, "frame": frame_iso, "zoom": z, "bounds": bounds,
                 "result_ref": image_ref},
            ])
        except Exception as exc:  # noqa: BLE001 — 判重记录失败只影响后续去重，不影响本次叠加
            logger.debug("[weather] radar state write failed: %s", exc)
    if failed:
        result["warnings"] = [f"{failed} 张瓦片拉取失败（透明留空）"]
    if legend is None:
        result.setdefault("warnings", []).append("RainViewer 官方色表不可用：未附回波图例")
    return result
