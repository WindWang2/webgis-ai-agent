"""OGC STAC 遥感目录检索与快视叠加（Open-18 场景通用能力）。

- ``stac_imagery_search``：Element84 Earth Search 公开 STAC 目录（GET /search，
  免 Key）检索 Sentinel-2 L2A 等集合——按 bbox+回溯天数+云量上限过滤，
  归一化条目（id/datetime/cloud_cover/thumbnail/bbox/footprint），
  足迹框 FeatureCollection 授权上图（线框+云量注记），并给出最低云量
  影像的快视叠加载荷（bbox→四角坐标契约，供 add_raster_layer 命令通道）。

通用性：任意区域/时段/云量阈值；不 Mock——检索失败、无条目、缺 thumbnail
都如实披露。GET /search 实证 200（Open-18 Phase0）；thumbnail 主机
sentinel-cogs.s3.us-west-2.amazonaws.com 由 ``*.amazonaws.com`` 通配覆盖。
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, List, Mapping, MutableMapping, Optional, Sequence
from urllib.parse import urlencode

from app.lib.public_api_cache import cached_get_json
from app.tools.layer_authoring import author_layers, fly_to_command, view_for_bbox
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

JsonDict = MutableMapping[str, Any]

_STAC_SEARCH = "https://earth-search.aws.element84.com/v1/search"
_DEFAULT_COLLECTION = "sentinel-2-l2a"
_MAX_LIMIT = 50
_OVERLAY_OPACITY = 0.75


def _finite(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def build_stac_search_url(
    *, bbox: Sequence[float], days: int, limit: int, collection: str = _DEFAULT_COLLECTION,
    end: Optional[datetime] = None,
) -> str:
    """STAC GET /search URL（bbox+datetime 区间+limit）。"""
    bb = [_finite(v) for v in (bbox or [])]
    if len(bb) != 4 or any(v is None for v in bb):
        raise ValueError(f"bbox 需四元数值 [w,s,e,n]，收到 {bbox!r}")
    w, s, e, n = bb  # type: ignore[misc]
    if not (-180 <= w < e <= 180) or not (-90 <= s < n <= 90):
        raise ValueError(f"bbox 经纬度域非法：{bbox!r}")
    if int(days) <= 0 or int(days) > 365 * 3:
        raise ValueError(f"days 需在 (0, 1095]，收到 {days!r}")
    if int(limit) <= 0:
        raise ValueError(f"limit 需 >0，收到 {limit!r}")
    end_dt = end or datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=int(days))
    rng = f"{start_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}/{end_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    q = urlencode({
        "collections": str(collection or _DEFAULT_COLLECTION),
        "bbox": f"{w},{s},{e},{n}",
        "datetime": rng,
        "limit": str(min(int(limit), _MAX_LIMIT)),
    })
    return f"{_STAC_SEARCH}?{q}"


def normalize_stac_items(raw_features: Any, *, max_cloud: float = 100.0) -> List[JsonDict]:
    """STAC items → 归一化条目：云量过滤+日期降序+thumbnail/footprint 齐备性校验。"""
    if not isinstance(raw_features, list):
        return []
    cloud_cap = _finite(max_cloud)
    if cloud_cap is None:
        cloud_cap = 100.0
    out: List[JsonDict] = []
    for it in raw_features:
        if not isinstance(it, Mapping):
            continue
        geom = it.get("geometry")
        if not isinstance(geom, Mapping) or not geom.get("coordinates"):
            continue
        props = it.get("properties") if isinstance(it.get("properties"), Mapping) else {}
        dt = str(props.get("datetime") or "")
        if not dt:
            continue
        cloud = _finite(props.get("eo:cloud_cover"))
        if cloud is None:
            continue
        if cloud > cloud_cap:
            continue
        assets = it.get("assets") if isinstance(it.get("assets"), Mapping) else {}
        thumb = ""
        for key in ("thumbnail", "preview", "visual"):
            asset = assets.get(key)
            if isinstance(asset, Mapping) and str(asset.get("href") or "").lower().startswith("http"):
                href = str(asset["href"])
                # thumbnail 优先但必须是图片（visual 是 tif 不可直渲）
                if key == "visual" and not href.lower().endswith((".png", ".jpg", ".jpeg")):
                    continue
                thumb = href
                break
        bb = it.get("bbox")
        if not (isinstance(bb, list) and len(bb) == 4):
            # footprint 几何包络兜底
            try:
                xs = [c[0] for c in geom["coordinates"][0]]
                ys = [c[1] for c in geom["coordinates"][0]]
                bb = [min(xs), min(ys), max(xs), max(ys)]
            except Exception:  # noqa: BLE001
                continue
        out.append({
            "id": str(it.get("id") or ""),
            "datetime": dt,
            "cloud_cover": round(float(cloud), 1),
            "thumbnail_url": thumb,
            "bbox": [float(v) for v in bb],
            "geometry": dict(geom),
        })
    out.sort(key=lambda x: x["datetime"], reverse=True)
    return out


def footprint_fc(items: Sequence[Mapping[str, Any]]) -> JsonDict:
    """条目 → 足迹框 FeatureCollection（属性携带目录元数据）。"""
    feats: List[JsonDict] = []
    for it in items:
        feats.append({
            "type": "Feature",
            "properties": {
                "item_id": it.get("id", ""),
                "datetime": it.get("datetime", ""),
                "cloud_cover": it.get("cloud_cover"),
                "thumbnail_url": it.get("thumbnail_url", ""),
                "label": f"{str(it.get('datetime', ''))[:10]} 云量{it.get('cloud_cover')}%",
            },
            "geometry": it.get("geometry"),
        })
    return {"type": "FeatureCollection", "features": feats}


def quicklook_overlay_payload(item: Mapping[str, Any], *, opacity: float = _OVERLAY_OPACITY) -> JsonDict:
    """最低云量条目 → 快视叠加载荷（bbox→四角坐标，add_raster_layer 同构契约）。"""
    w, s, e, n = [float(v) for v in item["bbox"]]
    return {
        "image_url": str(item.get("thumbnail_url") or ""),
        "item_id": str(item.get("id") or ""),
        "bbox": [w, s, e, n],
        "coordinates": [[w, n], [e, n], [e, s], [w, s]],
        "opacity": max(0.05, min(1.0, float(opacity))),
    }


def build_cloud_slider_actions(
    items: Sequence[Mapping[str, Any]],
    *,
    max_cloud: float,
    place_label: str = "",
    bin_count: int = 10,
) -> List[JsonDict]:
    """目录条目云量分布 → ui_actions.mount_widget（histogram_slider，ADR-0194）。

    复用 Open-15 suitability_grid 的部件授权缝：工具结果携带 ui_actions，
    SSE mapper 经 validate_widget_spec 下发前端。用户拖动断点应用后
    widget_reply 唤醒 agent 重跑 stac_imagery_search(max_cloud=新值)——
    目录与叠加层同步刷新（Open-18 AC3）。bins 是真实目录云量分布，
    绝不虚构。
    """
    clouds = [float(it["cloud_cover"]) for it in items
              if isinstance(it, Mapping) and it.get("cloud_cover") is not None]
    if not clouds:
        return []
    nbins = max(4, min(20, int(bin_count)))
    width = 100.0 / nbins
    bins: List[JsonDict] = []
    for i in range(nbins):
        lo = i * width
        hi = (i + 1) * width
        # 右端闭区间仅最后一格（云量 100 必须落格）
        cnt = sum(1 for c in clouds if (lo <= c < hi) or (i == nbins - 1 and c == hi))
        bins.append({"lo": round(lo, 2), "hi": round(hi, 2), "count": cnt})
    label = str(place_label or "").strip()
    title = f"{label}云量过滤" if label else "云量过滤"
    return [{
        "action": "mount_widget",
        "widget": {
            "widget_id": "stac-cloud-filter",
            "kind": "histogram_slider",
            "title": title,
            "payload": {
                "field": "eo:cloud_cover",
                "bins": bins,
                "breaks": [float(max_cloud)],
                "min": 0.0,
                "max": 100.0,
                "unit": "%",
            },
        },
    }]


def register_stac_imagery_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="stac_imagery_search",
        description=(
            "OGC STAC 遥感目录检索（Element84 Earth Search 公开实例，免 Key）："
            "按 bbox+回溯天数+云量上限检索 Sentinel-2 L2A 影像条目，足迹框上图"
            "（线框+日期/云量注记），并自动把最低云量影像的快视图按地理范围"
            "叠加到地图（半透明）。返回完整目录条目（id/日期/云量/thumbnail）"
            "供交互筛选。"
            "\n何时不用：需要真彩色大图渲染级镶嵌（thumbnail 是低分辨率快视）；"
            "非光学集合（SAR 等无 thumbnail 快视）。"
        ),
        tier=2,
        domains=["dataset", "remote_sensing"],
        side_effect="state_mutation",
        network=True,
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="small",
        output_semantic_type="json",
        result_size_policy="bounded",
        param_descriptions={
            "bbox": "检索范围 [w,s,e,n]（WGS84）",
            "days": "回溯天数（默认 90）",
            "max_cloud": "云量上限百分比（默认 100=不过滤；过滤建议 15-30）",
            "limit": "目录条目上限（默认 20，≤50）",
            "place_label": "区域中文名（图例标题用）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "旧金山湾区近90天低云影像：stac_imagery_search(bbox=[-122.55,37.6,-122.3,37.85], days=90, max_cloud=30, place_label='旧金山湾区')",
        ],
        anti_examples=["DEM 地形分析（用 fetch_dem/compute_terrain）"],
        failure_modes=("invalid_args", "network", "missing_data", "authoring_failed"),
        tags=("stac", "遥感", "sentinel", "卫星", "影像", "快视", "云量", "目录"),
    )
    async def stac_imagery_search(
        bbox: Sequence[float],
        days: int = 90,
        max_cloud: float = 100.0,
        limit: int = 20,
        place_label: str = "",
        session_id: str = "",
    ) -> dict:
        try:
            url = build_stac_search_url(bbox=bbox, days=int(days), limit=min(int(limit), _MAX_LIMIT))
        except ValueError as exc:
            return {"success": False, "code": "invalid_args", "message": str(exc)[:300]}
        res = await cached_get_json("stac-earth-search", url, ttl_s=1800, timeout=40, json_content_type="application/json")
        if not isinstance(res, Mapping) or res.get("error"):
            err = (res or {}).get("error", "empty") if isinstance(res, Mapping) else "non-json"
            return {"success": False, "code": "network", "message": f"STAC 检索失败：{err}"[:300]}
        raw_feats = res.get("features") or []
        matched = res.get("numberMatched")
        items = normalize_stac_items(raw_feats, max_cloud=float(max_cloud))
        label = (place_label or "").strip() or "目标区"
        if not items:
            return {
                "success": False, "code": "missing_data",
                "message": f"{label} 近 {days} 天无云量≤{max_cloud}% 的影像条目（原始命中 {len(raw_feats)} 条，matched={matched}）——放宽云量或延长时段",
                "matched": matched,
            }
        fc = footprint_fc(items)
        best = min(items, key=lambda it: it["cloud_cover"])
        overlay = quicklook_overlay_payload(best)
        catalog = [{
            "id": it["id"], "datetime": it["datetime"][:10], "cloud_cover": it["cloud_cover"],
            "thumbnail_url": it["thumbnail_url"], "bbox": it["bbox"],
        } for it in items]
        legend = {
            "type": "categorical",
            "field": "item_id",
            "title": f"Sentinel-2 影像足迹——{label}（{len(items)} 景）",
            "categories": [],
        }
        layer_id = "stac-footprints"
        source_id = f"{layer_id}-source"
        result: JsonDict = {
            "success": True,
            "summary": (
                f"{label}近 {days} 天 Sentinel-2 L2A 影像 {len(items)} 景"
                f"（云量≤{max_cloud}%，matched={matched}）：最低云量 {best['cloud_cover']}% "
                f"（{best['datetime'][:10]}，{best['id']}）快视已叠加。足迹框已上图。"
            ),
            "catalog": catalog,
            "item_count": len(items),
            "best_item": {"id": best["id"], "datetime": best["datetime"][:10], "cloud_cover": best["cloud_cover"]},
            "overlay": overlay,
        }
        # ADR-0194：云量直方图滑块部件（Open-18 AC3）——用户拖断点应用
        # → widget_reply 唤醒重跑本工具（max_cloud=新值）→ 目录/叠加同步刷新。
        slider_actions = build_cloud_slider_actions(items, max_cloud=float(max_cloud), place_label=label)
        if slider_actions:
            result["ui_actions"] = slider_actions
        if not session_id:
            result["warnings"] = ["缺少 session_id：未授权图层"]
            return result
        authored = await author_layers(session_id, [{
            "role": "stac_footprints",
            "layer": {
                "id": layer_id,
                "source": source_id,
                "type": "fill",
                "paint": {
                    "fill-color": "#22aaff",
                    "fill-opacity": 0.08,
                    "fill-outline-color": "#1a88cc",
                },
            },
            "source_data": {
                "geojson": fc,
                "type_hint": "stac_footprint",
                "legend_spec": legend,
                "algorithm": "stac_imagery_search",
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
        # 快视叠加：add_raster_layer 命令通道（四角坐标契约）。
        if overlay["image_url"]:
            result["commands"].append({
                "command": "add_raster_layer",
                "params": {
                    "id": "stac-quicklook",
                    "url": overlay["image_url"],
                    "bbox": overlay["bbox"],
                    "opacity": overlay["opacity"],
                },
            })
        if authored["layers"]:
            w, s, e, n = [float(v) for v in bbox]
            view = view_for_bbox([w, s, e, n], min_zoom=7.0, max_zoom=13.0)
            cam = await fly_to_command(session_id, view)
            if cam:
                result["commands"].append(cam)
        if authored["failures"] and not authored["layers"]:
            result["success"] = False
            result["code"] = "authoring_failed"
        return result
