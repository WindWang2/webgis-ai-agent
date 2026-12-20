"""全球尺度 Dorling 圆面积变形统计图（Open-19 场景通用能力）。

- ``dorling_cartogram``：输入带数量字段的国家/区域要素（多边形或点），
  以质心为锚、圆面积严格正比于数量（r ∝ sqrt(value)，共同面积系数），
  经 solve_dorling 力导向防重叠求解（锚点引力保宏观方位、斥力消重叠），
  输出测地线圆多边形 FeatureCollection 并授权填充层。

设计注记：G47 ``compute_layout`` 服务链面向单区域精细邻接变形（共享边
推导+质量门），其 geography 准备层硬性拒绝经度跨度 >180° 的全球数据
（日期线未实现）。本工具直用同一 ``solve_dorling`` 求解核、空邻接——
全球 schematic 尺度下大洋天然分隔，斥力主导、邻接权重意义甚微；
锚点引力保持大洲宏观相对方位。同一求解器契约，不同准备层取舍。
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Mapping, MutableMapping, Optional, Sequence, Tuple

from app.tools.layer_authoring import author_layers, fly_to_command, view_for_bbox
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

JsonDict = MutableMapping[str, Any]

_R_EARTH = 6378137.0
#: 最大圆半径占图面对角线比例（Dorling 经典：最大圆醒目但不吞并邻居）。
_MAX_RADIUS_RATIO = 0.055
_MIN_CIRCLE_VERTICES = 32


def mercator_project(lon: float, lat: float) -> Tuple[float, float]:
    """WGS84 → Web Mercator 米（布局计算平面）。"""
    latc = max(-85.0, min(85.0, float(lat)))
    x = math.radians(float(lon)) * _R_EARTH
    y = math.log(math.tan(math.pi / 4.0 + math.radians(latc) / 2.0)) * _R_EARTH
    return x, y


def mercator_unproject(x: float, y: float) -> Tuple[float, float]:
    """Web Mercator 米 → WGS84。"""
    lon = math.degrees(float(x) / _R_EARTH)
    lat = math.degrees(2.0 * math.atan(math.exp(float(y) / _R_EARTH)) - math.pi / 2.0)
    return lon, lat


def centroid_of_feature(feat: Mapping[str, Any]) -> Tuple[float, float]:
    """要素质心（点直取；多边形/多多边形取 shapely centroid）。"""
    geom = feat.get("geometry") or {}
    gtype = geom.get("type")
    if gtype == "Point":
        return float(geom["coordinates"][0]), float(geom["coordinates"][1])
    from shapely.geometry import shape
    g = shape(dict(geom))
    c = g.centroid
    return float(c.x), float(c.y)


def radius_scale(items: Sequence[Tuple[str, float]], *, max_radius_m: float) -> Dict[str, float]:
    """共同面积系数：r_i = max_r * sqrt(v_i / v_max)——面积严格正比于值。"""
    vals = {k: float(v) for k, v in items if v and float(v) > 0}
    if not vals:
        return {}
    vmax = max(vals.values())
    return {k: float(max_radius_m) * math.sqrt(v / vmax) for k, v in vals.items()}


def circle_polygon(lon: float, lat: float, radius_m: float, *, vertices: int = 48) -> List[List[float]]:
    """测地线圆环（闭合、vertices+1 点；复用 geodesy 通道的 Geod.fwd 语义）。"""
    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    n = max(_MIN_CIRCLE_VERTICES, int(vertices))
    ring: List[List[float]] = []
    for i in range(n):
        az = 360.0 * i / n
        lon2, lat2, _ = geod.fwd(float(lon), float(lat), az, float(radius_m))
        ring.append([round(lon2, 6), round(lat2, 6)])
    ring.append(ring[0][:])
    return ring


def register_dorling_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="dorling_cartogram",
        description=(
            "Dorling 圆面积变形统计图：输入带数量字段的区域要素（国家多边形或质心点），"
            "圆面积严格正比于数量、力导向防重叠布局（大洲宏观方位保持）、"
            "测地线圆多边形填充层上图。quantity_field 必须 count/amount 可加总量"
            "（人口/GDP 总量等；率/密度/人均被语义拒绝）。"
            "\n何时不用：单区域精细邻接变形（共享边保持拓扑）——那是 G47 作者"
            "工作台场景；本工具面向全球 schematic 尺度。"
        ),
        tier=2,
        domains=["cartography", "statistics"],
        side_effect="state_mutation",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="json",
        result_size_policy="ref_offload",
        param_descriptions={
            "geojson": "输入要素（ref:xxx 或 FC）——每要素需数量字段与稳定 id/name",
            "quantity_field": "数量字段名（人口/总量；拒绝率/密度语义）",
            "label_field": "注记字段名（默认 name）",
            "color_field": "可选：分类着色字段（如大洲 region）",
            "layer_id": "输出层 id（默认 dorling-circles）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "全球人口变形图：dorling_cartogram(geojson=countries_ref, quantity_field='population', color_field='region')",
        ],
        anti_examples=["人均GDP变形（率语义被拒——先乘人口得总量或换 choropleth）"],
        failure_modes=("invalid_args", "missing_data", "authoring_failed"),
        tags=("dorling", "cartogram", "变形", "圆", "人口", "力导向"),
    )
    async def dorling_cartogram(
        geojson: Any,
        quantity_field: str,
        label_field: str = "name",
        color_field: str = "",
        layer_id: str = "dorling-circles",
        session_id: str = "",
    ) -> dict:
        from app.lib.geo_processor.core import safe_parse
        from app.services.cartogram_authoring.solver import SolveParams, solve_dorling

        qf = str(quantity_field or "").strip()
        if not qf:
            return {"success": False, "code": "invalid_args", "message": "quantity_field 必填"}
        if qf.lower() in {"rate", "ratio", "percent", "per_capita", "density"}:
            return {"success": False, "code": "invalid_args",
                    "message": f"{qf} 是率/密度语义——Dorling 面积必须可加总量（count/amount）"}
        try:
            data = safe_parse(geojson)
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "code": "missing_data", "message": f"输入无法解析：{exc}"[:300]}
        feats_in = (data or {}).get("features") if isinstance(data, Mapping) else None
        if not isinstance(feats_in, list) or not feats_in:
            return {"success": False, "code": "missing_data", "message": "输入无要素"}

        # 萃取：id/label/锚点/数量
        rows: List[JsonDict] = []
        skipped = 0
        for idx, feat in enumerate(feats_in):
            if not isinstance(feat, Mapping) or not feat.get("geometry"):
                skipped += 1
                continue
            props = feat.get("properties") if isinstance(feat.get("properties"), Mapping) else {}
            fid = str(feat.get("id") or props.get("cca3") or props.get("iso_a3") or props.get("iso3") or props.get("name") or f"f{idx}")
            try:
                value = float(props.get(qf))
            except (TypeError, ValueError):
                skipped += 1
                continue
            if not math.isfinite(value) or value <= 0:
                skipped += 1
                continue
            try:
                lon, lat = centroid_of_feature(feat)
            except Exception:  # noqa: BLE001
                skipped += 1
                continue
            rows.append({
                "id": fid,
                "label": str(props.get(label_field) or props.get("name") or fid)[:80],
                "lon": lon, "lat": lat, "value": value,
                "color_key": str(props.get(color_field) or "") if color_field else "",
                "props": dict(props),
            })
        if len(rows) < 3:
            return {"success": False, "code": "missing_data",
                    "message": f"有效要素不足（{len(rows)}<3，跳过 {skipped}）——检查数量字段与几何"}

        # 投影锚点 + 图幅尺度 → 最大半径
        for r in rows:
            r["x"], r["y"] = mercator_project(r["lon"], r["lat"])
        xs = [r["x"] for r in rows]; ys = [r["y"] for r in rows]
        diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
        max_radius = max(20000.0, diag * _MAX_RADIUS_RATIO)
        radii_map = radius_scale([(r["id"], r["value"]) for r in rows], max_radius_m=max_radius)

        anchors = [(r["x"], r["y"]) for r in rows]
        radii = [radii_map[r["id"]] for r in rows]
        ids = [r["id"] for r in rows]
        params = SolveParams(max_iterations=400, repulsion=1.0, attraction=0.35,
                             damping=0.7, max_step_ratio=0.5, tolerance=1e-3)
        outcome = solve_dorling(anchors=anchors, radii=radii, feature_ids=ids, edges=[], params=params)
        positions = outcome.positions

        # 反投影 + 测地圆多边形 FC
        out_feats: List[JsonDict] = []
        for i, r in enumerate(rows):
            lon2, lat2 = mercator_unproject(positions[i][0], positions[i][1])
            # 反投影后半径按纬度比例折算（Mercator 米 ≠ 地面米，cos(lat) 修正）
            scale_fix = math.cos(math.radians(max(-80.0, min(80.0, lat2))))
            ground_r = max(5000.0, radii[i] * scale_fix)
            ring = circle_polygon(lon2, lat2, ground_r, vertices=48)
            props = dict(r["props"])
            props.update({
                "name": r["label"],
                "dorling_value": round(r["value"], 1),
                "radius_m": round(ground_r, 0),
                "displaced_km": round(math.hypot(positions[i][0] - r["x"], positions[i][1] - r["y"]) / 1000.0, 1),
            })
            if color_field:
                props["region"] = r["color_key"]
            out_feats.append({
                "type": "Feature", "id": r["id"],
                "properties": props,
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            })
        fc: JsonDict = {"type": "FeatureCollection", "features": out_feats}
        values = [r["value"] for r in rows]
        biggest = max(rows, key=lambda r: r["value"])

        result: JsonDict = {
            "success": True,
            "summary": (
                f"Dorling 变形图：{len(out_feats)} 个圆（最大 {biggest['label']} "
                f"{biggest['value']:,.0f}），求解 {outcome.iterations} 轮迭代"
                f"（{'收敛' if outcome.converged else outcome.stop_reason}），"
                f"面积严格正比于{qf}。跳过 {skipped} 个无效要素。"
            ),
            "circle_count": len(out_feats),
            "iterations": outcome.iterations,
            "converged": outcome.converged,
            "value_range": [min(values), max(values)],
            "skipped": skipped,
        }
        if not session_id:
            result["warnings"] = ["缺少 session_id：未授权图层"]
            return result
        paint: JsonDict = {"fill-opacity": 0.78, "fill-outline-color": "#ffffff"}
        if color_field:
            keys = sorted({r["color_key"] for r in rows if r["color_key"]})
            palette = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac"]
            expr: List[Any] = ["match", ["get", "region"]]
            for k, c in zip(keys, palette):
                expr.extend([k, c])
            expr.append("#999999")
            paint["fill-color"] = expr
        else:
            paint["fill-color"] = "#4e79a7"
        legend = None
        if color_field:
            keys = sorted({r["color_key"] for r in rows if r["color_key"]})
            palette = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac"]
            legend = {
                "type": "categorical",
                "field": "region",
                "title": f"大洲/区域（圆面积∝{qf}）",
                "categories": [{"key": k, "label": k, "color": c} for k, c in zip(keys, palette)],
            }
        source_id = f"{layer_id}-source"
        authored = await author_layers(session_id, [{
            "role": "dorling_circles",
            "layer": {"id": layer_id, "source": source_id, "type": "fill", "paint": paint},
            "source_data": {
                "geojson": fc,
                "type_hint": "dorling_cartogram",
                "legend_spec": legend,
                "algorithm": "dorling_cartogram",
            },
        }])
        result.update({
            "layer_ids": authored["layer_ids"],
            "layers": authored["layers"],
            "commands": list(authored["commands"]),
            "mapspec": authored["mapspec"],
            "layer_id": authored["layer_id"],
            "authoring_failures": authored["failures"],
        })
        if authored["layers"]:
            lons = [pt[0] for f in out_feats for pt in f["geometry"]["coordinates"][0][:8]]
            lats = [pt[1] for f in out_feats for pt in f["geometry"]["coordinates"][0][:8]]
            view = view_for_bbox([min(lons), min(lats), max(lons), max(lats)], min_zoom=1.0, max_zoom=6.0)
            cam = await fly_to_command(session_id, view)
            if cam:
                result["commands"].append(cam)
        if authored["failures"] and not authored["layers"]:
            result["success"] = False
            result["code"] = "authoring_failed"
        return result
