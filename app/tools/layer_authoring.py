"""组合工具的图层授权 helper（工具内经注册表复用 ``webgis_layer_upsert`` 授权缝）。

背景（Open-2 视觉闭环 QA r7）：组合工具一次调用产出多份可上图结果（路线 +
起终点 + 沿线 POI；风向箭头 + 站点注记）。若只把裸 GeoJSON 回给模型，模型拿不到
``result_ref``，也未必会把结果作为图层提交 —— 实测陷入工具检索循环直至回合超时。
本 helper 让组合工具直接走与模型显式调用 ``webgis_layer_upsert`` **完全相同**的
授权缝（MapSpec 期望态 + 制图审核 + runtime_patch + add_layer 命令），返回聚合
封套：

- 以「主层」（第一份成功授权的层）那份 upsert 结果为底 —— 外形与单次 upsert
  结果同构（``mapspec`` / ``runtime_patch`` / ``mapspec_fingerprint`` /
  ``mutation_revision`` 等），但 ``mapspec`` 取**最后**一次 upsert 的权威文档
  （累积了全部层）；
- ``layers`` / ``layer_ids`` 列出全部已授权层；``commands`` 合并各层的 add_layer；
- 单层失败如实进 ``failures``（不吞、不阻断其余层）。

最终权威 mapspec 随 step_result 上行，前端 ``syncSpecLayersToStore`` 把其中每个
图层镜像成 HUD 行。先例：``scene_orchestration_tools`` 的 ``registry.dispatch``。
"""
from __future__ import annotations

import logging
import math
from typing import Any, Iterable, Iterator, List, MutableMapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

#: JSON 对象（避免新增 ``dict[str, Any]`` 债务棘轮计数）。
JsonDict = MutableMapping[str, Any]

#: 聚合封套里不直接沿用主层结果的键（由聚合逻辑重算 / 由调用方覆盖）。
_NOT_COPIED = ("commands", "next_action", "layer_id", "result_ref", "summary")


def _normalize_upsert_input(layer: Any, source_data: Any) -> Tuple[Any, Any, Optional[str]]:
    """把包装 / 分析结果形态的 ``source_data`` 归一为 upsert 会落 **ref** 的形态。

    SSE 证据通道对 mapspec 只保留元数据投影（``cartographic_projection``：要素体
    不随事件上行），所以经事件提交到前端的源必须是 ref 背书的。而 ``{"geojson": fc}``
    / 分析结果 dict 走 MapSpec 管线时，要素只以内联载体落入源条目——前端拿到的投影
    源既无 ref 也无内联体，图层空白（Open-4 r1：蜂窝挤出层已授权却不上图）。这里先
    在工具内完成「分析结果 → 图层」的转换，再把**顶层 FC** 交给 upsert：其内联分支会
    先把要素 store 成 ref 并写入 ``provenance.result_ref``，管线据此只保留 ref 载体。
    """
    if not isinstance(source_data, dict) or source_data.get("type") in ("Feature", "FeatureCollection"):
        return layer, source_data, None
    try:
        from app.services.analysis_cartography_converter import (
            convert_analysis_to_mapspec_layer,
            is_analysis_result,
        )

        if is_analysis_result(source_data):
            layer, inline_geojson, _warnings = convert_analysis_to_mapspec_layer(
                source_data, dict(layer) if isinstance(layer, dict) else {}
            )
        else:
            inline_geojson = source_data.get("data") if "data" in source_data else source_data.get("geojson")
    except Exception as exc:  # noqa: BLE001 — 转换失败按原样交给 upsert（由其如实报错）
        logger.warning("[layer_authoring] analysis conversion failed, passing through: %s", exc)
        return layer, source_data, None
    if isinstance(inline_geojson, dict) and inline_geojson.get("type") in ("Feature", "FeatureCollection"):
        return layer, inline_geojson, None
    return layer, source_data, None


async def author_layers(
    session_id: Optional[str],
    specs: Sequence[JsonDict],
) -> JsonDict:
    """按序把 ``[{"role", "layer", "source_data"}]`` 授权进会话 MapSpec。

    ``source_data`` 与 ``webgis_layer_upsert`` 同契约：内联 GeoJSON、``ref:`` 引用
    或 raster 源描述。返回聚合封套（见模块说明）。
    """
    out: JsonDict = {
        "success": False,
        "partial": False,
        "layers": [],
        "layer_ids": [],
        "failures": [],
        "commands": [],
        "mapspec": None,
        "mapspec_fingerprint": None,
        "mutation_revision": None,
        "runtime_patch": None,
        "runtime_projection_fingerprint": None,
        "layer_id": None,
        "result_ref": None,
        "warnings": [],
    }
    if not session_id:
        out["failures"].append({"role": "*", "error": "缺少 session_id，图层未授权"})
        return out
    from app.agent_pi_bridge import try_get_tool_registry

    registry = try_get_tool_registry()
    if registry is None or not registry.has("webgis_layer_upsert"):
        out["failures"].append({"role": "*", "error": "工具注册表不可用，图层未授权"})
        return out

    primary: Optional[JsonDict] = None
    latest_mapspec_carrier: Optional[JsonDict] = None
    last_ref: Optional[str] = None
    for spec in specs:
        role = str(spec.get("role") or (spec.get("layer") or {}).get("id") or "")
        # 同源多图层：未给 source_data 的后续层沿用上一层铸出的 ref（共用源条目）。
        source_data = spec.get("source_data") if spec.get("source_data") is not None else last_ref
        layer_spec, source_data, prep_error = _normalize_upsert_input(spec.get("layer"), source_data)
        if prep_error:
            out["failures"].append({"role": role, "error": prep_error})
            continue
        try:
            res = await registry.dispatch(
                "webgis_layer_upsert",
                {"layer": layer_spec, "source_data": source_data},
                session_id=session_id,
            )
        except Exception as exc:  # noqa: BLE001 — 单层失败披露，不阻断其余层
            out["failures"].append({"role": role, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        if not isinstance(res, dict) or not res.get("success"):
            message = (
                res.get("message") or res.get("code") or res.get("summary") or res
            ) if isinstance(res, dict) else res
            out["failures"].append({"role": role, "error": str(message)[:300]})
            continue
        out["layers"].append({
            "role": role,
            "layer_id": res.get("layer_id"),
            "result_ref": res.get("result_ref"),
            # 该层提交后的 MapSpec 修订号：历史版本 / 卷帘「某层单独成图」的回溯锚点。
            "mutation_revision": res.get("mutation_revision"),
        })
        out["layer_ids"].append(res.get("layer_id"))
        if isinstance(res.get("result_ref"), str):
            last_ref = res["result_ref"]
        out["commands"].extend(res.get("commands") or [])
        if isinstance(res.get("mapspec"), dict):
            latest_mapspec_carrier = res
        if primary is None:
            primary = res

    if primary is None:
        return out

    # 以最后一次 upsert 的结果为底（保留 is_compiled / cartographic_review /
    # findings / render_work 等元数据；其 mapspec 累积了全部层，指纹与修订同代）。
    carrier = latest_mapspec_carrier or primary
    for key, value in carrier.items():
        if key not in _NOT_COPIED:
            out[key] = value
    out["layer_id"] = primary.get("layer_id")
    out["result_ref"] = primary.get("result_ref")
    if isinstance(carrier.get("warnings"), list):
        out["warnings"] = [w for w in carrier["warnings"] if isinstance(w, str)]
    out["success"] = not out["failures"]
    out["partial"] = bool(out["failures"]) and bool(out["layers"])
    return out


def coords_bbox(coords: Iterable[Sequence[float]]) -> Optional[List[float]]:
    """坐标序列 → ``[w, s, e, n]``；空序列返回 None。"""
    xs: List[float] = []
    ys: List[float] = []
    for c in coords:
        try:
            xs.append(float(c[0]))
            ys.append(float(c[1]))
        except (IndexError, TypeError, ValueError):
            continue
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def geojson_coords(obj: Any) -> Iterator[Sequence[float]]:
    """递归遍历 GeoJSON（FC / Feature / 几何 / 坐标嵌套），产出叶子坐标序列。

    只沿 ``features`` / ``geometries`` / ``geometry`` / ``coordinates`` 下行，
    不触碰 properties（属性里的数组不是坐标）。
    """
    if isinstance(obj, (list, tuple)):
        if len(obj) >= 2 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in obj[:2]
        ):
            yield obj
            return
        for child in obj:
            yield from geojson_coords(child)
    elif isinstance(obj, dict):
        for key in ("features", "geometries", "geometry", "coordinates"):
            if key in obj:
                yield from geojson_coords(obj[key])


#: MapLibre 的世界宽度 = 瓦片边长 × 2^zoom，瓦片边长是 **512**（不是传统 256）：
#: zoom 0 时世界 512 px。按 256 估算会多放大整整一级（Open-5 r2：全球取景裁掉
#: 美洲西岸与东亚）。
_MAPLIBRE_TILE_PX = 512.0


def view_for_bbox(
    bbox: Sequence[float], *, min_zoom: float = 3.0, max_zoom: float = 16.0,
    canvas: Tuple[int, int] = (1000, 700), fill: float = 0.6,
) -> Tuple[float, float, float]:
    """bbox → ``(中心经, 中心纬, zoom)``：按地表公里数估算取景 zoom（**256 约定**）。

    历史口径：按 ``256·2^z`` 像素世界宽估算，比 MapLibre（512）实际多放大一级；
    唯一消费者 biodiversity_tools 的 ``km_per_px`` 用同一约定，二者自洽、已通过
    视觉验证，这里不改口径。新代码取景请用 ``view_for_bbox_webmercator``。
    """
    w, s, e, n = (float(v) for v in bbox)
    lat = max(-85.0, min(85.0, (s + n) / 2.0))
    span_x_km = max((e - w) * 111.32 * max(math.cos(math.radians(lat)), 0.05), 1e-3)
    span_y_km = max((n - s) * 110.57, 1e-3)
    zoom_x = math.log2(canvas[0] * fill * 40075.0 / (span_x_km * 256.0))
    zoom_y = math.log2(canvas[1] * fill * 40075.0 / (span_y_km * 256.0))
    zoom = min(zoom_x, zoom_y)
    return (w + e) / 2.0, lat, min(max_zoom, max(min_zoom, round(zoom, 1)))


#: Web Mercator 可表达的纬度上限（±85.0511°）。
_MERCATOR_MAX_LAT = 85.05112878


def _mercator_y(lat: float) -> float:
    """纬度 → Web Mercator 纵坐标，单位换成「与经度同刻度的度」。"""
    lat = max(-_MERCATOR_MAX_LAT, min(_MERCATOR_MAX_LAT, lat))
    return math.degrees(math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0)))


def _mercator_lat(y: float) -> float:
    """Web Mercator 纵坐标（度刻度）→ 纬度。"""
    return math.degrees(2.0 * math.atan(math.exp(math.radians(y))) - math.pi / 2.0)


def view_for_bbox_webmercator(
    bbox: Sequence[float], *, canvas: Tuple[int, int] = (1000, 700), fill: float = 0.9,
    min_zoom: float = 0.0, max_zoom: float = 18.0,
) -> Tuple[float, float, float]:
    """bbox → ``(中心经, 中心纬, zoom)``：按 Web Mercator **屏幕占比**取景（MapLibre 口径）。

    ``view_for_bbox`` 按地表公里数取景，适合近景 / 倾斜视角；大范围（全球、高纬）
    时它与屏幕不符——Mercator 的经度跨度与纬度无关、高纬纵向被拉伸。这里把两个
    方向都换算成「占世界宽度的比例」（世界宽 = ``512·2^z`` 像素）后取较小 zoom，
    中心纬度取 Mercator 纵坐标中点。
    """
    w, s, e, n = (float(v) for v in bbox)
    span_x = max(e - w, 1e-6)
    ys, yn = _mercator_y(s), _mercator_y(n)
    span_y = max(yn - ys, 1e-6)
    zoom_x = math.log2(canvas[0] * fill * 360.0 / (span_x * _MAPLIBRE_TILE_PX))
    zoom_y = math.log2(canvas[1] * fill * 360.0 / (span_y * _MAPLIBRE_TILE_PX))
    zoom = min(max_zoom, max(min_zoom, min(zoom_x, zoom_y)))
    return (w + e) / 2.0, _mercator_lat((ys + yn) / 2.0), round(zoom, 1)


async def fly_to_command(
    session_id: str, view: Tuple[float, float, float], *, bearing: float = 0.0, pitch: float = 0.0,
) -> Optional[JsonDict]:
    """经 ``fly_to_location`` 工具取相机命令（与模型直调同一通道）；失败返回 None。"""
    from app.agent_pi_bridge import try_get_tool_registry

    registry = try_get_tool_registry()
    if registry is None or not registry.has("fly_to_location"):
        return None
    longitude, latitude, zoom = view
    try:
        res = await registry.dispatch(
            "fly_to_location",
            {"longitude": longitude, "latitude": latitude, "zoom": zoom, "bearing": bearing, "pitch": pitch},
            session_id=session_id,
        )
    except Exception as exc:  # noqa: BLE001 — 相机失败只影响视角，不影响图层
        logger.warning("[layer_authoring] fly_to dispatch failed: %s", exc)
        return None
    if isinstance(res, dict) and res.get("command"):
        return {"command": res["command"], "params": res.get("params") or {}}
    return None
