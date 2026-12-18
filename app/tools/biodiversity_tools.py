"""公开生物多样性观测（GBIF）+ 六边形聚合 2.5D 挤出（Open-4 场景通用能力）。

- ``gbif_occurrences``：GBIF Occurrence API 真实检索（国家 / bbox / 年份 / 分类单元 /
  记录_basis），学名经 GBIF species match 解析为 taxonKey（不写死任何物种 key）；
  分页拉取后返回带经纬度的观测点 FeatureCollection（dispatch seam 自动铸 ref 并挂层），
  并以 ``next_action`` 把 ref 交给下一步聚合。
- ``hexbin_extrusion``：把点要素聚合到 H3 六边形，按 ``extrusion_3d`` 契约授权
  fill-extrusion 层（柱高与颜色同源于「观测频次」字段），并把相机切到倾斜视角。

通用性：任意国家 / 区域 / 分类单元 / 分辨率；不 Mock——接口失败、无记录、无匹配
学名都如实返回。
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Iterator, List, Mapping, MutableMapping, Optional, Sequence, Tuple
from urllib.parse import urlencode

from pydantic import BaseModel, Field

from app.lib.cartography.quantile_breaks import graduated_legend
from app.lib.public_api_cache import cached_get_json
from app.lib.runtime.next_action import PENDING_RESULT_REF
from app.tools.layer_authoring import author_layers
from app.tools.registry import ToolRegistry, tool
from app.tools.layer_authoring import fly_to_command, view_for_bbox

logger = logging.getLogger(__name__)

#: JSON 对象（避免新增 ``dict[str, Any]`` 债务棘轮计数）。
JsonDict = MutableMapping[str, Any]

_GBIF = "https://api.gbif.org/v1"
#: GBIF occurrence/search 单页上限。
_GBIF_PAGE = 300
#: 单次工具调用最多拉取的记录数（分页；保护免 Key 接口）。
_MAX_RECORDS = 2000
_MAX_PAGES = 8
#: H3 分辨率 → 平均六边形边长（km，H3 官方平均面积换算；用于柱高上限的比例尺）。
_H3_EDGE_KM = {0: 1107.7, 1: 418.7, 2: 158.2, 3: 59.8, 4: 22.6, 5: 8.5, 6: 3.2, 7: 1.2, 8: 0.46, 9: 0.17}
#: 观测频次挤出用的色带（与高度同字段：越高越暖）。
_COUNT_PALETTE = "YlOrRd"
#: 相机：倾斜透视（2.5D）默认俯仰/方位。
_DEFAULT_PITCH = 55.0
_DEFAULT_BEARING = -20.0


def _finite(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def build_gbif_search_url(
    *,
    country: Optional[str] = None,
    taxon_key: Optional[int] = None,
    bbox: Optional[Sequence[float]] = None,
    year: Optional[str] = None,
    basis_of_record: Optional[str] = None,
    limit: int = _GBIF_PAGE,
    offset: int = 0,
) -> str:
    """GBIF ``/occurrence/search`` 查询 URL（只带坐标有效的记录）。"""
    params: List[Tuple[str, str]] = [
        ("hasCoordinate", "true"),
        ("limit", str(max(1, min(int(limit), _GBIF_PAGE)))),
        ("offset", str(max(0, int(offset)))),
    ]
    if country:
        params.append(("country", country.strip().upper()))
    if taxon_key:
        params.append(("taxonKey", str(int(taxon_key))))
    if bbox:
        w, s, e, n = (float(v) for v in bbox)
        params.append(("geometry", f"POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"))
    if year:
        params.append(("year", str(year)))
    if basis_of_record:
        params.append(("basisOfRecord", basis_of_record))
    return f"{_GBIF}/occurrence/search?{urlencode(params)}"


def gbif_results_to_fc(results: Sequence[Any]) -> List[dict]:
    """GBIF results[] → 带坐标的观测点要素（缺经纬度/非数值的记录丢弃）。

    坐标字段兼容两代命名：现行接口 ``decimalLatitude`` / ``decimalLongitude``，
    旧文档写法 ``decimalLat`` / ``decimalLon``。
    """
    features: List[dict] = []
    for idx, row in enumerate(results or []):
        if not isinstance(row, dict):
            continue
        lat = _finite(row.get("decimalLatitude", row.get("decimalLat")))
        lon = _finite(row.get("decimalLongitude", row.get("decimalLon")))
        if lat is None or lon is None:
            continue
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "gbif_key": row.get("gbifID", row.get("key")),
                "scientific_name": row.get("scientificName"),
                "species": row.get("species"),
                "genus": row.get("genus"),
                "family": row.get("family"),
                "order": row.get("order"),
                "class": row.get("class"),
                "event_date": row.get("eventDate"),
                "year": row.get("year"),
                "month": row.get("month"),
                "basis_of_record": row.get("basisOfRecord"),
                "country_code": row.get("countryCode"),
                "dataset_key": row.get("datasetKey"),
            },
        })
    return features


async def resolve_taxon(name: str) -> Tuple[Optional[int], JsonDict]:
    """学名 / 分类名 → GBIF backbone usageKey（species match；不写死分类 key）。"""
    url = f"{_GBIF}/species/match?{urlencode({'name': name, 'verbose': 'false'})}"
    res = await cached_get_json("gbif", url, ttl_s=86400, timeout=30)
    if not isinstance(res, dict) or "error" in res:
        return None, {"error": str(res.get("error") if isinstance(res, dict) else res)}
    key = _finite(res.get("usageKey"))
    info: JsonDict = {
        "usage_key": int(key) if key is not None else None,
        "scientific_name": res.get("scientificName"),
        "rank": res.get("rank"),
        "status": res.get("status"),
        "match_type": res.get("matchType"),
        "confidence": res.get("confidence"),
    }
    if res.get("matchType") in ("NONE", "HIGHERRANK") and isinstance(res.get("alternatives"), list):
        info["alternatives"] = [
            {"usage_key": a.get("usageKey"), "scientific_name": a.get("scientificName"), "rank": a.get("rank")}
            for a in res["alternatives"][:5] if isinstance(a, dict)
        ]
    return (int(key) if key is not None else None), info


def extrusion_meta(field: str, resolution: int, unit: str, *, max_height_m: Optional[float] = None) -> JsonDict:
    """``metadata.extrusion`` 契约：柱高与六边形尺度成比例（同分辨率下视图一致）。

    ``max_height_m`` 给出时按取景 zoom 换算的屏幕高度定上限（2.5D 视觉高度，
    非真实高度）；未给出时沿用「与六边形边长成比例、≤ 60 km」。
    """
    edge_km = _H3_EDGE_KM.get(int(resolution), 8.5)
    if max_height_m is None:
        max_h = min(60000.0, max(300.0, edge_km * 1000.0 * 0.9))
    else:
        max_h = min(2_000_000.0, max(300.0, float(max_height_m)))
    return {
        "height_field": field,
        "height_unit": unit,
        "transform": "log1p",
        "scale_factor": 1.0,
        "min_visual_height_m": round(max_h * 0.08, 1),
        "max_visual_height_m": round(max_h, 1),
        "opacity": 0.88,
    }


def dense_core_bbox(features: Sequence[Mapping[str, Any]], field: str, cover: float = 0.6) -> Optional[List[float]]:
    """观测最密集的核心区：按值从高到低累加到 ``cover`` 比例的那部分六边形的范围。

    全国 / 大区域散点若按全范围取景，格子只有几像素、柱体看不见；2.5D 取景落在
    核心区才有可读的高度差。与地点无关，只看数据分布。
    """
    rows: List[Tuple[float, Mapping[str, Any]]] = []
    total = 0.0
    for feature in features:
        value = _finite((feature.get("properties") or {}).get(field))
        if value is None or value <= 0:
            continue
        rows.append((value, feature))
        total += value
    if not rows or total <= 0:
        return None
    rows.sort(key=lambda row: row[0], reverse=True)
    picked: List[Mapping[str, Any]] = []
    acc = 0.0
    for value, feature in rows:
        picked.append(feature)
        acc += value
        if acc >= cover * total:
            break
    return fc_bbox(picked)


def fit_zoom(bbox: Sequence[float]) -> Tuple[float, float, float]:
    """六边形范围 → ``(中心经, 中心纬, zoom)``（按经度跨度估算，夹在 3–11）。"""
    w, s, e, n = (float(v) for v in bbox)
    span = max(e - w, (n - s) * 1.4, 1e-6)
    zoom = math.log2(360.0 / span) + 1.0
    return (w + e) / 2.0, (s + n) / 2.0, min(11.0, max(3.0, round(zoom, 1)))


def _coord_pairs(node: Any) -> Iterator[Tuple[float, float]]:
    """递归展开任意嵌套的坐标序列（list / tuple；Point / Line / Polygon / Multi*）。"""
    if not isinstance(node, (list, tuple)):
        return
    head = node[:2]
    if len(head) == 2 and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in head
    ):
        yield float(node[0]), float(node[1])
        return
    for child in node:
        yield from _coord_pairs(child)


def fc_bbox(features: Sequence[Mapping[str, Any]]) -> Optional[List[float]]:
    """要素集 → ``[w, s, e, n]``；无有效坐标返回 None（H3 聚合输出的坐标是 tuple）。"""
    xs: List[float] = []
    ys: List[float] = []
    for feature in features:
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        for x, y in _coord_pairs(coords):
            xs.append(x)
            ys.append(y)
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def auto_resolution(bbox: Optional[Sequence[float]]) -> int:
    """按范围自动选 H3 分辨率：约 30 个六边形跨满长边（取不超目标的最高分辨率，夹在 2–8）。

    国家 / 区域级数据若用细分辨率（如 5），格子只有几像素宽、柱体看不见；
    分辨率应与视野尺度匹配，而不是固定值。
    """
    if not bbox:
        return 5
    w, s, e, n = (float(v) for v in bbox)
    lat = max(-85.0, min(85.0, (s + n) / 2.0))
    span_km = max((e - w) * 111.32 * math.cos(math.radians(lat)), (n - s) * 110.57, 1e-3)
    target = span_km / 30.0
    candidates = [res for res, edge in _H3_EDGE_KM.items() if 2 <= res <= 8 and edge <= target]
    return min(candidates) if candidates else 8


class GbifOccurrencesArgs(BaseModel):
    country: Optional[str] = Field(default=None, description="ISO-3166 国家/地区代码（如 AU、CN、US）")
    taxon: Optional[str] = Field(default=None, description="分类单元学名或类名（如 Aves=鸟类、Pelecanus conspicillatus）；经 GBIF 物种匹配解析")
    bbox: Optional[List[float]] = Field(
        default=None,
        description="空间范围 [w, s, e, n]（可与 country 叠加）",
        # 分页拉取且记录数 ≤ _MAX_RECORDS，抓取成本与面积无关。
        json_schema_extra={"bbox_budget_km2": None},
    )
    year: Optional[str] = Field(default=None, description="年份或区间（如 2020 或 2015,2024）")
    basis_of_record: Optional[str] = Field(default="HUMAN_OBSERVATION", description="记录依据（缺省野外观测 HUMAN_OBSERVATION；传空串不过滤）")
    limit: int = Field(default=600, description="最多拉取记录数（≤2000）")


class HexbinExtrusionArgs(BaseModel):
    points: Any = Field(..., description="点要素集：ref:xxx 引用或 GeoJSON（如 gbif_occurrences 的结果）")
    resolution: Optional[int] = Field(
        default=None,
        description="H3 分辨率 0–12（边长：3≈60 km、4≈23 km、5≈8.5 km、6≈3.2 km）。留空=按数据范围自动选择（约 45 格跨满视野）；"
                    "只有在明确了更小的关注区时才手动调高",
    )
    stat_method: str = Field(default="count", description="聚合统计：count / sum / mean（sum/mean 需 stat_field）")
    stat_field: Optional[str] = Field(default=None, description="sum/mean 的数值字段名")
    palette: str = Field(default=_COUNT_PALETTE, description="频次色带（柱高与颜色同字段）")
    layer_id: str = Field(default="hexbin-3d", description="挤出图层 id")
    pitch: float = Field(default=_DEFAULT_PITCH, description="相机俯仰角 0–85（2.5D 建议 45–60）")
    bearing: float = Field(default=_DEFAULT_BEARING, description="相机方位角 -180–180")


def register_biodiversity_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="gbif_occurrences",
        description=(
            "公开 GBIF 生物多样性接口（免 Key）：按国家 / 空间范围 / 年份 / 分类单元（学名或"
            "类名，如 Aves 鸟类）检索真实野外观测记录，返回带经纬度的观测点并上图，"
            "附记录数、物种数与时间范围。适用于物种分布、生物多样性、观测密度制图。"
        ),
        tier=2,
        domains=["statistics"],
        capabilities=["dataset_materialization"],
        args_model=GbifOccurrencesArgs,
        side_effect="cacheable_read",
        deterministic=False,
        network=True,
        latency_class="slow",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="geojson_fc",
        result_size_policy="ref_offload",
        tags=("生物多样性", "物种", "观测", "鸟类", "gbif", "occurrence", "biodiversity"),
        failure_modes=("invalid_args", "taxon_not_found", "api_unavailable", "no_records"),
    )
    async def gbif_occurrences(
        country: Optional[str] = None,
        taxon: Optional[str] = None,
        bbox: Optional[List[float]] = None,
        year: Optional[str] = None,
        basis_of_record: Optional[str] = "HUMAN_OBSERVATION",
        limit: int = 600,
        session_id: str = "",
    ) -> dict:
        if not country and not bbox:
            return {"success": False, "code": "invalid_args", "message": "需提供 country 或 bbox 之一"}
        taxon_info: JsonDict = {}
        taxon_key: Optional[int] = None
        if taxon and taxon.strip():
            taxon_key, taxon_info = await resolve_taxon(taxon.strip())
            if taxon_key is None:
                return {
                    "success": False, "code": "taxon_not_found",
                    "message": f"GBIF 物种匹配未找到 {taxon!r}",
                    "match": taxon_info,
                }
        target = max(1, min(int(limit or 600), _MAX_RECORDS))
        basis = (basis_of_record or "").strip() or None
        features: List[dict] = []
        first_url = build_gbif_search_url(
            country=country, taxon_key=taxon_key, bbox=bbox, year=year,
            basis_of_record=basis, limit=min(_GBIF_PAGE, target), offset=0,
        )
        total: Optional[int] = None
        end_of_records = False
        for page in range(_MAX_PAGES):
            url = first_url if page == 0 else build_gbif_search_url(
                country=country, taxon_key=taxon_key, bbox=bbox, year=year,
                basis_of_record=basis, limit=min(_GBIF_PAGE, target - len(features)),
                offset=len(features),
            )
            raw = await cached_get_json("gbif", url, timeout=45)
            if not isinstance(raw, dict) or "error" in raw:
                return {"success": False, "code": "api_unavailable",
                        "message": f"GBIF 请求失败：{(raw or {}).get('error') if isinstance(raw, dict) else raw}"}
            if total is None:
                total = _finite(raw.get("count"))
            batch = gbif_results_to_fc(raw.get("results") or [])
            features.extend(batch)
            end_of_records = bool(raw.get("endOfRecords"))
            if end_of_records or not batch or len(features) >= target:
                break
        if not features:
            return {
                "success": False, "code": "no_records",
                "message": "GBIF 在给定条件下没有带坐标的观测记录（可放宽年份 / 范围 / 记录依据）",
                "api_url": first_url,
            }
        features = features[:target]
        species = {f["properties"].get("species") for f in features if f["properties"].get("species")}
        years = sorted({int(y) for y in (f["properties"].get("year") for f in features) if _finite(y)})
        return {
            "success": True,
            "data": {"type": "FeatureCollection", "features": features},
            "feature_count": len(features),
            "api_url": first_url,
            "taxon": {"query": taxon, **taxon_info} if taxon else None,
            "country": country,
            "bbox": bbox,
            "year": year,
            "basis_of_record": basis,
            "total_matching": int(total) if total is not None else None,
            "end_of_records": end_of_records or len(features) >= target,
            "species_count": len(species),
            "species_sample": sorted(species)[:8],
            "year_range": [years[0], years[-1]] if years else None,
            "summary": (
                f"GBIF 真实观测记录 {len(features)} 条（{len(species)} 个物种"
                + (f"，{years[0]}–{years[-1]}" if years else "")
                + f"；匹配总数 {int(total)}" if total is not None else ""
                + "）已作为点图层上图。"
            ),
            "next_action": {
                "tool": "hexbin_extrusion",
                "arguments": {"points": PENDING_RESULT_REF},
                "instruction": "把这份观测点聚合为 H3 六边形并以 2.5D 挤出柱展示频次（resolution 留空=按数据范围自动选择），不要重复取数。",
            },
        }

    @tool(
        registry,
        name="hexbin_extrusion",
        description=(
            "把点要素聚合为 H3 六边形蜂窝，并按观测频次做 2.5D 挤出：柱高与颜色映射同一"
            "字段（count/sum/mean），图例与相机倾斜视角一并给出。适用于观测密度、设施"
            "密度的 3D 蜂窝图。points 可传 gbif_occurrences 等工具返回的 ref:xxx。"
        ),
        tier=2,
        domains=["statistics"],
        capabilities=["grid_binning"],
        args_model=HexbinExtrusionArgs,
        side_effect="state_mutation",
        deterministic=True,
        network=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("六边形", "蜂窝", "h3", "聚合", "3d", "挤出", "2.5d", "extrusion", "hexbin"),
        failure_modes=("invalid_args", "missing_data", "authoring_failed"),
    )
    async def hexbin_extrusion(
        points: Any,
        resolution: Optional[int] = None,
        stat_method: str = "count",
        stat_field: Optional[str] = None,
        palette: str = _COUNT_PALETTE,
        layer_id: str = "hexbin-3d",
        pitch: float = _DEFAULT_PITCH,
        bearing: float = _DEFAULT_BEARING,
        session_id: str = "",
    ) -> dict:
        from app.lib.geo_analysis.aggregation import h3_binning
        from app.lib.geo_processor.core import safe_parse

        requested = resolution
        if requested is not None and not (0 <= int(requested) <= 12):
            return {"success": False, "code": "invalid_args", "message": "resolution 需在 0–12"}
        method = (stat_method or "count").strip().lower()
        if method not in ("count", "sum", "mean"):
            return {"success": False, "code": "invalid_args", "message": f"stat_method 不支持 {stat_method!r}"}
        try:
            data = safe_parse(points)
        except Exception as exc:  # noqa: BLE001 — 解析失败如实返回
            return {"success": False, "code": "missing_data", "message": f"点要素无法解析：{exc}"[:300]}
        points_bbox = fc_bbox((data.get("features") or []) if isinstance(data, Mapping) else [])

        def _bin(res: int) -> Tuple[Optional[JsonDict], List[Mapping[str, Any]], str, List[Any]]:
            binned = h3_binning(data, int(res), stat_field, method)
            if not getattr(binned, "success", False):
                return None, [], "", []
            payload = binned.to_llm_response() if hasattr(binned, "to_llm_response") else {}
            fc_out = (payload or {}).get("data") if isinstance(payload, dict) else None
            feats = (fc_out or {}).get("features") or []
            if not fc_out or not feats:
                return None, [], "", []
            # lib 的列名：count → "count"；sum/mean 且 stat_field 有效 → "sum"/"mean"；
            # 降级（stat_method_effective=count）→ "count"。
            effective = str(fc_out.get("stat_method_effective") or method)
            fld = "count" if effective == "count" else effective
            return fc_out, feats, fld, [f.get("properties", {}).get(fld) for f in feats]

        resolution = auto_resolution(points_bbox) if requested is None else int(requested)
        fc, features, field, values = await asyncio.to_thread(_bin, resolution)
        if not fc:
            return {"success": False, "code": "missing_data", "message": "聚合结果为空（点要素可能没有有效坐标）"}
        # 取景：观测最密集的核心区（覆盖约 60% 的记录）。显式给出的分辨率若在取景
        # zoom 下每格不足 6 像素（如全国数据用 5），同样降到合适的尺度并如实披露。
        bbox_all = fc_bbox(features)
        core = dense_core_bbox(features, field) or bbox_all
        frame_zoom = view_for_bbox(core, min_zoom=3.0, max_zoom=15.0)[2] if core else 3.0
        km_per_px = 40075.0 / (256.0 * 2 ** frame_zoom)
        resolution_note = ""
        if _H3_EDGE_KM.get(resolution, 0) and _H3_EDGE_KM[resolution] < 6 * km_per_px:
            lowered = auto_resolution(core)
            if lowered < resolution:
                fc2, feats2, field2, values2 = await asyncio.to_thread(_bin, lowered)
                if fc2:
                    resolution_note = (
                        f"resolution {resolution} 在取景 zoom（{frame_zoom:g}）下每格不足 6 像素，"
                        f"已自动降为 {lowered}；需要更细的蜂窝请先缩小范围。"
                    )
                    resolution, fc, features, field, values = lowered, fc2, feats2, field2, values2
                    bbox_all = fc_bbox(features)
                    core = dense_core_bbox(features, field) or bbox_all
        finite_vals = [v for v in values if _finite(v) is not None]
        if not finite_vals:
            return {"success": False, "code": "missing_data", "message": f"聚合字段 {field!r} 无有效数值"}
        unit = "次" if field == "count" else ""
        legend = graduated_legend(
            field, values, palette=palette, title="观测频次（每格）" if field == "count" else f"{field}（每格）",
            unit=unit,
        )
        # 柱高是 2.5D 视觉高度：按取景 zoom 换算，最高柱约为六边形宽度的 2.2 倍像素。
        max_height_m = 2.2 * 2.0 * _H3_EDGE_KM.get(int(resolution), 8.5) / km_per_px * 1000.0 / max(
            math.cos(math.radians(max(0.0, min(85.0, float(pitch))))), 0.1
        )
        extrusion = extrusion_meta(field, int(resolution), unit, max_height_m=max_height_m)
        bbox = core or bbox_all
        source_id = f"{layer_id}-source"
        result: JsonDict = {
            "success": True,
            "summary": (
                f"已聚合为 {len(features)} 个 H3 六边形（resolution {resolution}，边长约 "
                f"{_H3_EDGE_KM.get(int(resolution), 0):g} km）：每格 {field} "
                f"{min(finite_vals):g}–{max(finite_vals):g}，柱高与颜色同字段映射（log1p 视觉高度）。"
                + ("取景落在观测最密集的核心区。" if core and bbox_all and core != bbox_all else "")
            ),
            "hex_count": len(features),
            "resolution": int(resolution),
            "stat_field": field,
            "value_range": [min(finite_vals), max(finite_vals)],
            "legend_spec": legend,
            "extrusion": extrusion,
            "view": {"pitch": float(pitch), "bearing": float(bearing), "bbox": bbox},
        }
        if not session_id:
            result["warnings"] = ["缺少 session_id：未授权挤出图层"]
            return result
        authored = await author_layers(session_id, [{
            "role": "hexbin_extrusion",
            "layer": {"id": layer_id, "source": source_id, "type": "fill-extrusion"},
            "source_data": {
                "geojson": fc,
                "type_hint": "extrusion_3d",
                "legend_spec": legend,
                "algorithm": "h3_binning",
                "metadata": {"extrusion": extrusion},
            },
        }])
        result.update({
            "layer_ids": authored["layer_ids"],
            "layers": authored["layers"],
            "commands": list(authored["commands"]),
            "mapspec": authored["mapspec"],
            "mapspec_fingerprint": authored["mapspec_fingerprint"],
            "mutation_revision": authored["mutation_revision"],
            "layer_id": authored["layer_id"],
            "authoring_failures": authored["failures"],
        })
        # 相机：倾斜透视（2.5D）。zoom/中心按核心区范围估算；不改变图层数据。
        if authored["layers"] and bbox:
            view = view_for_bbox(bbox, min_zoom=3.0, max_zoom=15.0)
            cam = await fly_to_command(session_id, view, bearing=float(bearing), pitch=float(pitch))
            if cam:
                result["commands"].append(cam)
            result["view"]["center_zoom"] = list(view)
        if resolution_note:
            result["resolution_effective"] = int(resolution)
            result.setdefault("warnings", []).append(resolution_note)
        if authored["failures"] and not authored["layers"]:
            result["success"] = False
            result["code"] = "authoring_failed"
        return result
