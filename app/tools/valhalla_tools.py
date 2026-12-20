"""Valhalla 真实路网等时圈（Open-16 场景通用能力）。

- ``valhalla_isochrone``：Valhalla 公开实例（POST /isochrone）真实路网等时圈——
  多环带（5/10/15 min）多模式（pedestrian/bicycle/auto 可同传）一次取回，
  归一化为带 contour/costing/测地面积 的 FeatureCollection，按大环在先排序
  （MapLibre source-order 渲染：先绘垫底，嵌套半透明内圈不被遮盖），
  按 costing+band 复合键 match 着色并授权 fill 层；categorical 图例挂在
  costing 字段上，图例芯片即模式切换开关（复用分类过滤基建）。

通用性：任意地点/环带/模式组合；不 Mock——Valhalla 失败如实 typed 披露。
"""
from __future__ import annotations

import logging
import math
from typing import Any, List, Mapping, MutableMapping, Optional, Sequence, Tuple
from urllib.parse import quote
import json as _json

from app.lib.public_api_cache import cached_get_json
from app.tools.layer_authoring import author_layers, fly_to_command, view_for_bbox
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

JsonDict = MutableMapping[str, Any]

_VALHALLA = "https://valhalla1.openstreetmap.de/isochrone"
#: 模式词表（Valhalla costing 官方值）与中文标签。
_COSTING_ZH = {"pedestrian": "步行", "bicycle": "骑行", "auto": "驾车"}
#: 模式色系（同族深浅表环带，异族色相分模式）：内环深、外环浅。
#: 步行=蓝族 / 骑行=橙族 / 驾车=紫族——色盲安全发蓝色族系。
_MODE_PALETTES = {
    "pedestrian": ["#08519c", "#3182bd", "#6baed6"],   # 深→浅（短→长时）
    "bicycle": ["#a63603", "#e6550d", "#fd8d3c"],
    "auto": ["#54278f", "#756bb1", "#9e9ac8"],
}
_MAX_CONTOURS = 6
_MAX_CONTOUR_MIN = 120.0


def _finite(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _sanitize_fill_color(raw: Any) -> str:
    """Valhalla fillColor 防御归一：双井号/裸 hex/空串 → 合法 #hex 或 ''。

    背景（Open-16 r2 视觉归因）：Valhalla 会把请求 contour.color 拼 ``#`` 回显
    ——若请求已带 ``#`` 则响应 ``fillColor='##xxxxxx'`` 非法色，match 表达式
    色值全灭。请求侧发裸 hex 是主修复；提取侧再做一层归一防镜像实例差异。
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    while text.startswith("##"):
        text = text[1:]
    if not text.startswith("#"):
        text = "#" + text
    return text


def build_valhalla_request(
    *, lat: float, lon: float, contours: Sequence[float], costing: str
) -> JsonDict:
    """Valhalla ``POST /isochrone`` 请求体（多环带 polygons=true）。"""
    latf = _finite(lat)
    lonf = _finite(lon)
    if latf is None or lonf is None or not (-90.0 <= latf <= 90.0) or not (-180.0 <= lonf <= 180.0):
        raise ValueError(f"非法中心坐标 lat={lat!r} lon={lon!r}")
    cost = str(costing or "").strip().lower()
    if cost not in _COSTING_ZH:
        raise ValueError(f"costing 需为 {sorted(_COSTING_ZH)} 之一，收到 {costing!r}")
    times: List[float] = []
    for t in contours or []:
        tf = _finite(t)
        if tf is None or tf <= 0 or tf > _MAX_CONTOUR_MIN:
            raise ValueError(f"contour 分钟数需在 (0, {_MAX_CONTOUR_MIN}]，收到 {t!r}")
        times.append(tf)
    if not times or len(times) > _MAX_CONTOURS:
        raise ValueError(f"contours 需 1–{_MAX_CONTOURS} 个，收到 {len(times)} 个")
    times = sorted(set(times))
    palette = _MODE_PALETTES[cost]
    body: JsonDict = {
        "locations": [{"lat": latf, "lon": lonf}],
        "costing": cost,
        "polygons": True,
        "contours": [],
        # 等时圈面专有：denoise 去毛刺、generalize 简化顶点（瓦片负载）。
        "denoise": 1.0,
        "generalize": 200.0,
    }
    for t in times:
        # 色族按时间升序取深→浅（短时深、长时浅）；环数多于色数循环。
        color = palette[min(len(palette) - 1, int(times.index(t) * len(palette) / max(1, len(times))))]
        # Valhalla 回显 fillColor 时自加 '#'——请求发裸 hex 防 '##' 非法色。
        body["contours"].append({"time": t, "color": color.lstrip("#")})
    return body


def normalize_valhalla_fc(raw: Any, *, costing: str) -> JsonDict:
    """Valhalla 响应 → 归一化 FC：contour/costing/测地面积/环带标签，大环在先。

    Valhalla 返回顺序不定（实测 5/15/10 乱序）——本函数按 contour 降序重排，
    保证嵌套半透明渲染内圈可见。
    """
    from app.lib.geo_analysis.aggregation import _geodesic_polygon_area_m2
    from pyproj import Geod
    from shapely.geometry import shape

    cost = str(costing or "").strip().lower()
    feats_in = (raw or {}).get("features") if isinstance(raw, Mapping) else None
    if not isinstance(feats_in, list):
        return {"type": "FeatureCollection", "features": []}
    geod = Geod(ellps="WGS84")
    out: List[JsonDict] = []
    for feat in feats_in:
        if not isinstance(feat, Mapping):
            continue
        geom_doc = feat.get("geometry")
        if not isinstance(geom_doc, Mapping) or not geom_doc.get("coordinates"):
            continue
        try:
            geom = shape(dict(geom_doc))
        except Exception:  # noqa: BLE001 — 异型几何跳过不吞整体
            continue
        if geom.is_empty:
            continue
        props_in = feat.get("properties") if isinstance(feat.get("properties"), Mapping) else {}
        contour = _finite(props_in.get("contour"))
        if contour is None:
            continue
        area_m2 = _geodesic_polygon_area_m2(geom, geod)
        minutes = int(round(contour))
        out.append({
            "type": "Feature",
            "properties": {
                "contour": contour,
                "minutes": minutes,
                "costing": cost,
                "costing_zh": _COSTING_ZH.get(cost, cost),
                "band_key": f"{cost}_{minutes}",
                "band_label": f"{_COSTING_ZH.get(cost, cost)}{minutes}分钟",
                "area_km2": round(area_m2 / 1e6, 3),
                "fill_color": _sanitize_fill_color(props_in.get("fillColor") or props_in.get("color") or ""),
            },
            "geometry": geom_doc,
        })
    # 大环在先（contour 降序）：source-order 先绘垫底，内圈不被遮盖。
    out.sort(key=lambda f: (-float(f["properties"]["contour"])))
    return {"type": "FeatureCollection", "features": out}


def sort_features_global_area_desc(fc: JsonDict) -> None:
    """跨模式合并 FC 全局面接降序就位（in-place）——大环垫底小环在上。

    单模式 normalize 只保证 contour 降序；多模式 extend 后骑行大环会压在
    步行小环之上（source-order 后绘者居上）。area_km2 已在 normalize 逐环
    测地计算，此处按它全局重排。
    """
    feats = fc.get("features")
    if not isinstance(feats, list):
        return
    feats.sort(key=lambda f: -float((f.get("properties") or {}).get("area_km2") or 0.0))


def ring_band_stats(fc: Mapping[str, Any]) -> JsonDict:
    """按模式分组的环带统计：环带序列、最大覆盖面积、总面积对照。"""
    stats: JsonDict = {}
    for feat in (fc or {}).get("features") or []:
        p = feat.get("properties") or {}
        cost = str(p.get("costing") or "")
        if not cost:
            continue
        entry = stats.setdefault(cost, {"bands": [], "areas_km2": {}, "max_area_km2": 0.0, "costing_zh": p.get("costing_zh", cost)})
        contour = p.get("contour")
        area = _finite(p.get("area_km2")) or 0.0
        if contour is not None and contour not in entry["bands"]:
            entry["bands"].append(contour)
        if contour is not None:
            entry["areas_km2"][str(int(round(float(contour))))] = round(area, 3)
        entry["max_area_km2"] = max(entry["max_area_km2"], round(area, 3))
    for entry in stats.values():
        entry["bands"] = sorted(entry["bands"])
    return stats


def _match_band_paint(fc: Mapping[str, Any]) -> List[Any]:
    """按 band_key → fill 色构造 match 表达式（色随 Valhalla fillColor，缺省色族兜底）。"""
    expr: List[Any] = ["match", ["get", "band_key"]]
    seen: set = set()
    for feat in fc.get("features") or []:
        p = feat.get("properties") or {}
        key = str(p.get("band_key") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        color = str(p.get("fill_color") or "") or "#6baed6"
        expr.extend([key, color])
    expr.append("#9e9ac8")
    return expr


def register_valhalla_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="valhalla_isochrone",
        description=(
            "Valhalla 真实路网等时圈：以经纬度中心计算 5/10/15 分钟（可自定义）"
            "步行/骑行/驾车等时圈多边形——非正圆、真实路网辐射状，多模式可同传"
            "（costings=['pedestrian','bicycle']）一次取回对比。返回嵌套半透明"
            "填充层（大环垫底、内圈清晰）、按模式分组的面积统计与模式切换图例；"
            "设施落圈计数交给 spatial join 类工具后处理。"
            "\n何时不用：无路网依赖的直线半径缓冲（用 buffer）；超大范围等时圈"
            "（contour>60min 公共实例易超时，拆小或降精度）。"
        ),
        tier=2,
        domains=["network", "dataset"],
        capabilities=["service_area", "accessibility"],
        side_effect="state_mutation",
        network=True,
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="small",
        output_semantic_type="json",
        result_size_policy="bounded",
        param_descriptions={
            "lat": "中心纬度（WGS84）",
            "lon": "中心经度（WGS84）",
            "contours": "环带分钟数列表，如 [5,10,15]（1–6 个，每个 ≤120）",
            "costings": "出行模式列表，子集 of ['pedestrian','bicycle','auto']；多模式同传产出对比层",
            "place_label": "地点中文名（注记/图例标题用，如 '柏林亚历山大广场'）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "柏林亚历山大广场步行+骑行对比：valhalla_isochrone(lat=52.5219, lon=13.4132, contours=[5,10,15], costings=['pedestrian','bicycle'], place_label='亚历山大广场')",
        ],
        anti_examples=["直线半径覆盖估算（用 buffer 工具）"],
        failure_modes=("invalid_args", "network", "missing_data", "authoring_failed"),
        tags=("等时圈", "isochrone", "valhalla", "路网", "可达性", "15分钟生活圈"),
    )
    async def valhalla_isochrone(
        lat: float,
        lon: float,
        contours: Optional[Sequence[float]] = None,
        costings: Optional[Sequence[str]] = None,
        place_label: str = "",
        session_id: str = "",
    ) -> dict:
        times = list(contours or [5, 10, 15])
        modes = [str(c).strip().lower() for c in (costings or ["pedestrian"])]
        for mode in modes:
            try:
                build_valhalla_request(lat=lat, lon=lon, contours=times, costing=mode)
            except ValueError as exc:
                return {"success": False, "code": "invalid_args", "message": str(exc)[:300]}

        merged: List[JsonDict] = []
        errors: List[str] = []
        for mode in modes:
            body = build_valhalla_request(lat=lat, lon=lon, contours=times, costing=mode)
            # GET json= 通道：tracked_provider_get 的 POST data 是表单编码（Overpass
            # 先例），Valhalla 要 JSON body——而其实测原生支持 GET ?json=<urlencoded>
            # 等价形态（Open-16 Phase0 实测 200 多环带非正圆），零基建改动直通。
            url = _VALHALLA + "?json=" + quote(_json.dumps(body, separators=(",", ":")))
            res = await cached_get_json(
                "valhalla", url, ttl_s=3600, timeout=45,
                json_content_type="application/json",
            )
            if not isinstance(res, Mapping) or res.get("error"):
                errors.append(f"{mode}: {(res or {}).get('error', 'empty response') if isinstance(res, Mapping) else 'non-json'}")
                continue
            fc = normalize_valhalla_fc(res, costing=mode)
            merged.extend(fc["features"])
        fc_merged: JsonDict = {"type": "FeatureCollection", "features": merged}
        sort_features_global_area_desc(fc_merged)
        if not merged:
            return {
                "success": False, "code": "network",
                "message": "Valhalla 全部模式取数失败：" + "；".join(errors)[:280],
            }
        fc_all: JsonDict = {"type": "FeatureCollection", "features": merged}
        stats = ring_band_stats(fc_all)
        total_bands = len(merged)
        mode_list = "、".join(f"{_COSTING_ZH.get(m, m)}" for m in modes if m in stats)
        label = (place_label or "").strip() or f"({round(float(lat), 4)}, {round(float(lon), 4)})"
        # 图例：categorical 挂 costing 字段——芯片点击即模式独处过滤（既有基建）。
        legend_entries = []
        for mode, entry in stats.items():
            legend_entries.append({
                "value": mode,
                "label": f"{entry['costing_zh']}（最大 {entry['max_area_km2']:g} km²）",
                "color": _MODE_PALETTES.get(mode, ["#3182bd"])[1],
            })
        legend = {
            "type": "categorical",
            "field": "costing",
            "title": f"等时圈出行模式——{label}",
            "categories": [
                {"key": e["value"], "label": e["label"], "color": e["color"]}
                for e in legend_entries
            ],
        }
        paint_match = _match_band_paint(fc_all)
        lons = []
        lats = []
        for feat in merged:
            for ring in (feat["geometry"].get("coordinates") or [])[:1]:
                for xy in ring:
                    if isinstance(xy, (list, tuple)) and len(xy) >= 2:
                        lons.append(xy[0])
                        lats.append(xy[1])
        bbox = [min(lons), min(lats), max(lons), max(lats)] if lons else [float(lon) - 0.02, float(lat) - 0.02, float(lon) + 0.02, float(lat) + 0.02]
        layer_id = "isochrone-" + "-".join(modes[:2])
        source_id = f"{layer_id}-source"
        result: JsonDict = {
            "success": True,
            "summary": (
                f"{label} {mode_list}真实路网等时圈：{total_bands} 个环带多边形"
                f"（{'/'.join(str(int(t)) for t in sorted(set(times)))} 分钟），"
                + "；".join(
                    f"{e['costing_zh']}最大覆盖 {e['max_area_km2']:g} km²"
                    for e in stats.values()
                )
                + "。嵌套半透明渲染（大环垫底），图例芯片可切换模式对比。"
            ),
            "band_stats": stats,
            "contour_count": total_bands,
            "legend_spec": legend,
            "center": [float(lon), float(lat)],
            "bbox": bbox,
        }
        if errors:
            result.setdefault("warnings", []).append("部分模式失败：" + "；".join(errors)[:200])
        if not session_id:
            result["warnings"] = result.get("warnings", []) + ["缺少 session_id：未授权图层"]
            return result
        authored = await author_layers(session_id, [{
            "role": "valhalla_isochrone",
            "layer": {
                "id": layer_id,
                "source": source_id,
                "type": "fill",
                "paint": {
                    "fill-color": paint_match,
                    "fill-opacity": 0.45,
                    "fill-outline-color": "#444444",
                },
            },
            "source_data": {
                "geojson": fc_all,
                "type_hint": "isochrone_bands",
                "legend_spec": legend,
                "algorithm": "valhalla_isochrone",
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
            view = view_for_bbox(bbox, min_zoom=9.0, max_zoom=15.0)
            cam = await fly_to_command(session_id, view)
            if cam:
                result["commands"].append(cam)
        if authored["failures"] and not authored["layers"]:
            result["success"] = False
            result["code"] = "authoring_failed"
        return result
