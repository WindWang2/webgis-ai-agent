"""测地/晨昏覆加工具面（Open-9 [NEW_FEATURE]）。

架构必然性：execute_python 沙箱按设计剥离 repo sys.path ——
``app.lib.gis.solar``/``geodesy``/``longitude`` 纯函数库对模型脚本不可达。
本工具把三个纯几何计算暴露为模型可直接调用的覆加缝：

- ``solar_terminator``：UTC 时刻 → 夜侧多边形（晨昏线波浪边界 + 直射点证据）
- ``geodesic_circle``：中心+半径 → WGS84 椭球测地圆（跨 ±180 经 split_geometry_at_antimeridian 正确拆段）
- ``split_track``：位置序列 → 反子午线拆段轨迹（正弦波轨道无横穿全图拉丝）

交付：内联小载荷 GeoJSON Feature（osrm_route 同款模式 —— 环 130~190 顶点，
inline_small 预算内）；模型再以 webgis_layer_upsert/图层事务挂载。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, List, Optional

from app.lib.gis.geodesy import geodesic_arc_split, geodesic_circle_ring
from app.lib.gis.longitude import split_geometry_at_antimeridian
from app.lib.gis.solar import night_terminator_ring, subsolar_point
from app.tools.registry import ToolRegistry, tool

#: 输入坐标/顶点数有界（防滥用与载荷爆炸）。
_MAX_TRACK_POINTS = 2000
_MAX_RADIUS_KM = 20000.0  # 地球半周长 ~20015km——更大无几何意义


def _err(msg: str, code: str = "invalid_args") -> dict[str, str]:
    return {"status": "error", "code": code, "message": msg}


def _parse_when(raw: Any) -> tuple[Optional[datetime], Optional[str]]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return datetime.now(timezone.utc), None
    if not isinstance(raw, str):
        return None, "when_utc 应为 ISO8601 文本（如 2026-06-21T12:00:00Z）"
    text = raw.strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, f"when_utc 不是合法 ISO8601：{text[:60]}"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc), None


def _parse_center(raw: Any) -> tuple[Optional[List[float]], Optional[str]]:
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) != 2:
            return None, "center 文本应为 'lng,lat'"
        try:
            raw = [float(parts[0]), float(parts[1])]
        except ValueError:
            return None, "center 坐标非数值"
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None, "center 应为 [lng, lat]"
    try:
        lng, lat = float(raw[0]), float(raw[1])
    except (TypeError, ValueError):
        return None, "center 坐标非数值"
    if not (math.isfinite(lng) and math.isfinite(lat)):
        return None, "center 坐标非有限值"
    if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
        return None, "center 超出 WGS84 合法域"
    return [lng, lat], None


def _parse_coordinates(raw: Any) -> tuple[Optional[List[List[float]]], Optional[str]]:
    import json as _json

    if isinstance(raw, str):
        try:
            raw = _json.loads(raw)
        except _json.JSONDecodeError:
            return None, "coordinates 不是合法 JSON"
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        return None, "coordinates 应为 [[lng,lat],...]（至少 2 点）"
    if len(raw) > _MAX_TRACK_POINTS:
        return None, f"coordinates 超界（{len(raw)} > {_MAX_TRACK_POINTS}）"
    out: List[List[float]] = []
    for i, pt in enumerate(raw):
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return None, f"coordinates[{i}] 应为 [lng, lat]"
        try:
            lng, lat = float(pt[0]), float(pt[1])
        except (TypeError, ValueError):
            return None, f"coordinates[{i}] 非数值"
        if not (math.isfinite(lng) and math.isfinite(lat)):
            return None, f"coordinates[{i}] 非有限值"
        if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
            return None, f"coordinates[{i}] 超出 WGS84 合法域"
        out.append([lng, lat])
    return out, None


def register_geodesy_overlay_tools(registry: ToolRegistry) -> None:
    """注册测地覆加工具（tier=2，domains=["cartography"]）。"""

    @tool(
        registry,
        name="geodesy_overlay",
        tier=2,
        domains=["cartography"],
        capabilities=["thematic_cartography"],
        description=(
            "测地/晨昏几何覆加计算（纯几何，无网络）："
            "solar_terminator=给定 UTC 时刻的全球昼夜晨昏线夜侧多边形（真实波浪边界，"
            "约覆盖一半地表）；geodesic_circle=WGS84 椭球测地圆（高纬自然变形，"
            "跨 ±180 已正确拆段——ISS 可视覆盖圈/测地缓冲）；great_circle_arc=两点间大圆航线"
            "（椭球面等距插值、向高纬自然弯曲、跨 ±180 拆段无拉丝——跨洋航线/光缆路径）；split_track=位置序列"
            "跨反子午线拆段轨迹（轨道正弦波无横穿全图的水平拉丝）。"
            "\n何时用：航天追踪（ISS 星下点轨迹+覆盖圈+晨昏线）、测地缓冲、昼夜态势。"
            "\n交付：内联 GeoJSON Feature（小载荷）—— 再以 webgis_layer_upsert 等"
            "图层事务挂载；属性携带计算证据（直射点/半径/时刻）。"
        ),
        param_descriptions={
            "op": "solar_terminator | geodesic_circle | great_circle_arc | split_track",
            "when_utc": "ISO8601 时刻（solar_terminator 用；缺省=当前 UTC）",
            "center": "[lng, lat]（geodesic_circle 用）",
            "radius_km": "半径公里（geodesic_circle 用；0 < r ≤ 20000）",
            "coordinates": "[[lng,lat],...]（split_track 用；≤2000 点）",
            "start": "[lng,lat] 起点（great_circle_arc 用）",
            "end": "[lng,lat] 终点（great_circle_arc 用）",
            "n_points": "弧插值点数（great_circle_arc 用，默认 96，2~512）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "晨昏线夜影：geodesy_overlay(op='solar_terminator')",
            "ISS 覆盖圈：geodesy_overlay(op='geodesic_circle', center=[109.6, 9.3], radius_km=2235)",
            "轨道拆段：geodesy_overlay(op='split_track', coordinates=[[170,40],[175,45],[-179,48]])",
        ],
        anti_examples=["两点直线距离开球面缓冲——用 geodesic_circle 而非像素圆"],
        side_effect="artifact_creation",
        # P3 契约收口：内联 GeoJSON Feature 是会话可见产物（artifact_write），
        # 与 storymap_author 同族口径（artifact_creation ∈ 进展追踪 mutation 集）。
        data_mutations=["artifact_write"],
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        result_size_policy="inline_small",
        output_semantic_type="geojson",
        tags=("晨昏线", "terminator", "测地圆", "geodesic", "轨道", "antimeridian", "ISS", "昼夜"),
        failure_modes=("invalid_args",),
    )
    async def geodesy_overlay(
        op: str,
        when_utc: Optional[str] = None,
        center: Any = None,
        radius_km: Optional[float] = None,
        coordinates: Any = None,
        start: Any = None,
        end: Any = None,
        n_points: Optional[int] = None,
        session_id: str = "",
    ) -> dict[str, object]:
        kind = (op or "").strip().lower()

        if kind == "solar_terminator":
            when, err = _parse_when(when_utc)
            if err:
                return _err(err)
            try:
                ring = night_terminator_ring(when)
            except ValueError as exc:
                return _err(str(exc))
            slat, slon = subsolar_point(when)
            coords = [[[lng, lat] for lng, lat in ring]]
            return {
                "status": "success",
                "feature": {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": coords},
                    "properties": {
                        "kind": "night_terminator",
                        "when_utc": when.isoformat(),
                        "subsolar_lat": round(slat, 4),
                        "subsolar_lon": round(slon, 4),
                        "model": "spherical/noaa-series",
                    },
                },
                "vertex_count": len(ring),
                "message": "夜侧多边形（晨昏线波浪边界）；建议半透明深色填充叠加。",
            }

        if kind == "geodesic_circle":
            c, err = _parse_center(center)
            if err:
                return _err(err)
            try:
                rkm = float(radius_km) if radius_km is not None else 0.0
            except (TypeError, ValueError):
                return _err("radius_km 非数值")
            if not (math.isfinite(rkm) and 0 < rkm <= _MAX_RADIUS_KM):
                return _err(f"radius_km 须在 (0, {_MAX_RADIUS_KM}]")
            try:
                ring = geodesic_circle_ring(c[0], c[1], rkm * 1000.0, n=128)
            except ValueError as exc:
                return _err(str(exc))
            geom: dict[str, object] = {
                "type": "Polygon",
                "coordinates": [[[lng, lat] for lng, lat in ring]],
            }
            parts = split_geometry_at_antimeridian(geom)
            if len(parts) == 1:
                out_geom: dict[str, object] = parts[0]
            elif all(p.get("type") == "Polygon" for p in parts):
                out_geom = {
                    "type": "MultiPolygon",
                    "coordinates": [p["coordinates"] for p in parts],
                }
            else:
                out_geom = {"type": "GeometryCollection", "geometries": parts}
            return {
                "status": "success",
                "feature": {
                    "type": "Feature",
                    "geometry": out_geom,
                    "properties": {
                        "kind": "geodesic_circle",
                        "center_lng": c[0],
                        "center_lat": c[1],
                        "radius_km": rkm,
                        "datum": "WGS84",
                        "antimeridian_split": len(parts) > 1,
                    },
                },
                "parts": len(parts),
                "message": "WGS84 测地圆（高纬自然变形）；跨 ±180 已拆段无拉丝。",
            }

        if kind == "great_circle_arc":
            s, err = _parse_center(start)
            if err:
                return _err(f"start: {err}")
            e, err = _parse_center(end)
            if err:
                return _err(f"end: {err}")
            try:
                nn = int(n_points) if n_points is not None else 96
            except (TypeError, ValueError):
                return _err("n_points 非整数")
            if not (2 <= nn <= 512):
                return _err("n_points 须在 [2,512]")
            try:
                parts = geodesic_arc_split(list(s), list(e), n=nn)
            except ValueError as exc:
                return _err(str(exc))
            lines = [[[lng, lat] for lng, lat in part] for part in parts if len(part) >= 2]
            if not lines:
                return _err("arc 计算为空")
            if len(lines) == 1:
                out_geom = {"type": "LineString", "coordinates": lines[0]}
            else:
                out_geom = {"type": "MultiLineString", "coordinates": lines}
            return {
                "status": "success",
                "feature": {
                    "type": "Feature",
                    "geometry": out_geom,
                    "properties": {
                        "kind": "great_circle_arc",
                        "start_lng": s[0],
                        "start_lat": s[1],
                        "end_lng": e[0],
                        "end_lat": e[1],
                        "datum": "WGS84",
                        "antimeridian_split": len(lines) > 1,
                    },
                },
                "parts": len(lines),
                "message": "两点间大圆航线（椭球面等距插值、向高纬弯曲）；跨 ±180 已拆段无拉丝。",
            }

        if kind == "split_track":
            pts, err = _parse_coordinates(coordinates)
            if err:
                return _err(err)
            geom = {"type": "LineString", "coordinates": pts}
            parts = split_geometry_at_antimeridian(geom)
            if len(parts) == 1 and parts[0].get("type") == "LineString":
                out_geom = parts[0]
                n_seg = 1
            else:
                lines: List[Any] = []
                for p in parts:
                    if p.get("type") == "LineString":
                        lines.append(p["coordinates"])
                    elif p.get("type") == "MultiLineString":
                        lines.extend(p.get("coordinates") or [])
                if len(lines) == 1:
                    out_geom = {"type": "LineString", "coordinates": lines[0]}
                else:
                    out_geom = {"type": "MultiLineString", "coordinates": lines}
                n_seg = len(lines)
            return {
                "status": "success",
                "feature": {
                    "type": "Feature",
                    "geometry": out_geom,
                    "properties": {
                        "kind": "antimeridian_split_track",
                        "input_points": len(pts),
                        "segments": n_seg,
                    },
                },
                "segments": n_seg,
                "message": f"轨迹已按反子午线拆为 {n_seg} 段（无横穿全图拉丝）。",
            }

        return _err(f"op 不支持：{op!r}（solar_terminator/geodesic_circle/split_track）")


__all__ = ["register_geodesy_overlay_tools"]
