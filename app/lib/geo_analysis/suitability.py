"""多因子加权叠加选址适宜性网格（MCDA weighted suitability overlay）。

qa-classic-gis（Open-15）[NEW_FEATURE]：经典 GIS 选址范式——规则网格 +
 proximity 子分 + 权重合成 + 排除区掩膜 + Top-N 推荐。

设计要点：
- 网格在度量 CRS（UTM/极区立体）内构建并回投影 WGS84（与 fishnet 同纪律）；
- 每因子归一化子分写入要素属性 ``sub_<name>``（0~1）——attract 近高远低、
  repel 远高近低，线性衰减到 decay_m 参考距离（可解释、可复算）；
- **composite 合成是权重归一的纯线性组合**——前端权重滑块可用同一公式
  在客户端零往返重算（数据基础即子分属性，实时推演的架构前提）；
- 排除区相交格 ``excluded=true`` 且 composite=None（禁建语义诚实，
  不伪装低分）；
- top_candidates 贪心降序 + 最小间距压制（防连片格占据全部名次）。
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Sequence

import numpy as np

from app.lib.geo_processor.core import GeoAnalysisResult, to_feature_collection

logger = logging.getLogger(__name__)

MAX_CELLS = 50000


def _to_metric_crs_and_geoms(features: Sequence[Dict[str, Any]], target_crs: str):
    """WGS84 要素几何列表 → 目标 CRS shapely 几何列表（批量投影单点收口）。"""
    import geopandas as gpd
    from shapely.geometry import shape

    geoms = []
    for f in features:
        try:
            geoms.append(shape(f.get("geometry") or {}))
        except Exception:
            continue
    if not geoms:
        return []
    gdf = gpd.GeoDataFrame(geometry=geoms, crs="EPSG:4326").to_crs(target_crs)
    return list(gdf.geometry)


def suitability_overlay(
    *,
    bounds: tuple[float, float, float, float],
    cell_size: float,
    factors: Sequence[Dict[str, Any]],
    exclusions: Sequence[Dict[str, Any]] | None = None,
    weights: Dict[str, float] | None = None,
    top_n: int = 3,
    min_separation_cells: float = 3.0,
) -> GeoAnalysisResult:
    """规则网格多因子加权适宜性评价。

    parameters
    ----------
    bounds : WGS84 (minx, miny, maxx, maxy)
    cell_size : 网格边长（米）
    factors : [{'name', 'effect'('attract'|'repel'), 'decay_m', 'weight', 'features'}]
    exclusions : 绝对排除区要素（相交即禁建）
    weights : 可选的因子名→权重覆写（缺省用因子自带 weight）
    top_n : 推荐候选数
    min_separation_cells : 候选最小间距（格边长倍数）
    """
    try:
        import geopandas as gpd
        from shapely.geometry import box
    except ImportError:
        return GeoAnalysisResult(False, None, "需要 geopandas/shapely", error_type="ImportError")

    # ---- 入参校验（诚实失败，不静默兜底） ----
    if not factors:
        return GeoAnalysisResult(False, None, "无评价因子", error_type="ValueError")
    clean_factors: List[Dict[str, Any]] = []
    for fac in factors:
        name = str(fac.get("name") or "").strip()
        if not name:
            return GeoAnalysisResult(False, None, "因子缺 name", error_type="ValueError")
        effect = str(fac.get("effect") or "attract")
        if effect not in ("attract", "repel"):
            return GeoAnalysisResult(False, None, f"因子 {name} effect 仅支持 attract/repel", error_type="ValueError")
        raw_feats = fac.get("features")
        if isinstance(raw_feats, str) and raw_feats.strip().startswith("ref:"):
            # 透明解引用漏网（嵌套结构）——诚实失败不静默空层
            return GeoAnalysisResult(
                False, None,
                f"因子 {name} 的 features 仍是 ref 提货券（{raw_feats[:40]}…）——嵌套 ref 未解引用",
                error_type="ValueError",
                correction_hint="将因子数据以内联 GeoJSON 传递，或经支持解引用的入口调用",
            )
        try:
            feats = to_feature_collection(raw_feats).get("features") or []
        except Exception:
            feats = []
        if not feats:
            return GeoAnalysisResult(
                False, None,
                f"因子 {name} 无要素——无法构成 proximity 面（空因子不参与评分）",
                error_type="ValueError",
                correction_hint="检查该因子图层数据获取是否成功",
            )
        decay = float(fac.get("decay_m") or 1000.0)
        if decay <= 0:
            return GeoAnalysisResult(False, None, f"因子 {name} decay_m 必须为正", error_type="ValueError")
        w = float((weights or {}).get(name, fac.get("weight", 1.0)))
        clean_factors.append({
            "name": name, "effect": effect, "decay_m": decay, "weight": w, "features": feats,
        })
    if sum(f["weight"] for f in clean_factors) <= 0:
        return GeoAnalysisResult(
            False, None, "因子权重总和为零——无法归一合成（零权重语义诚实拒绝）",
            error_type="ValueError", correction_hint="至少一个因子赋予正权重",
        )
    if cell_size <= 0:
        return GeoAnalysisResult(False, None, f"cell_size 必须为正（米），got {cell_size}", error_type="ValueError")

    xmin, ymin, xmax, ymax = (float(v) for v in bounds)

    # ---- 度量 CRS（与 fishnet 同纪律） ----
    try:
        if ymax > 84.0 or ymin < -80.0:
            metric_crs = "EPSG:3413" if (ymin + ymax) / 2 >= 0 else "EPSG:3031"
        else:
            metric_crs = str(
                gpd.GeoDataFrame(geometry=[box(xmin, ymin, xmax, ymax)], crs="EPSG:4326").estimate_utm_crs()
            )
    except Exception as exc:
        return GeoAnalysisResult(False, None, f"度量 CRS 推断失败: {exc}", error_type="ValueError")

    bounds_m = gpd.GeoDataFrame(geometry=[box(xmin, ymin, xmax, ymax)], crs="EPSG:4326").to_crs(metric_crs)
    mxmin, mymin, mxmax, mymax = (float(v) for v in bounds_m.total_bounds)
    est = ((mxmax - mxmin) / cell_size) * ((mymax - mymin) / cell_size)
    if est > MAX_CELLS:
        cell_size = float(math.sqrt(((mxmax - mxmin) * (mymax - mymin)) / MAX_CELLS))

    # ---- 建网（度量空间方格） ----
    cols = np.arange(mxmin, mxmax, cell_size)
    rows = np.arange(mymin, mymax, cell_size)
    xs = np.repeat(cols, len(rows))
    ys = np.tile(rows, len(cols))
    cell_polys = [box(x, y, x + cell_size, y + cell_size) for x, y in zip(xs, ys, strict=True)]
    centroids = np.array([(x + cell_size / 2.0, y + cell_size / 2.0) for x, y in zip(xs, ys, strict=True)])
    n_cells = len(cell_polys)

    # ---- 因子子分（质心到最近要素几何的度量距离） ----
    subscores: Dict[str, np.ndarray] = {}
    for fac in clean_factors:
        geoms_m = _to_metric_crs_and_geoms(fac["features"], metric_crs)
        if not geoms_m:
            return GeoAnalysisResult(
                False, None, f"因子 {fac['name']} 要素几何全部无效", error_type="ValueError",
            )
        from shapely.ops import unary_union
        merged = unary_union(geoms_m)
        # 逐格质心距离（N 格量级下 Python 循环可接受；50k 上限保险）
        dists = np.array([merged.distance(__import__("shapely").Point(cx, cy)) for cx, cy in centroids])
        if fac["effect"] == "attract":
            sub = np.clip(1.0 - dists / fac["decay_m"], 0.0, 1.0)
        else:
            sub = np.clip(dists / fac["decay_m"], 0.0, 1.0)
        subscores[fac["name"]] = sub

    # ---- 排除区掩膜（相交即排除，质心入内或搭边都算——禁建从严） ----
    # 字符串空值（"None"/"null"/""）按无排除区处理——agent 常把 Python None
    # 序列化成字符串直传（qa-classic-gis Open-15 r1：七次调用全携 "None"）。
    if isinstance(exclusions, str) and exclusions.strip().lower() in ("", "none", "null"):
        exclusions = None
    excluded_mask = np.zeros(n_cells, dtype=bool)
    try:
        excl_feats = to_feature_collection(exclusions).get("features") or [] if exclusions else []
    except Exception:
        excl_feats = []
    if excl_feats:
        from shapely.ops import unary_union
        excl_geoms = _to_metric_crs_and_geoms(excl_feats, metric_crs)
        if excl_geoms:
            excl_merged = unary_union(excl_geoms)
            excl_mask_list = [bool(excl_merged.intersects(p)) for p in cell_polys]
            excluded_mask = np.array(excl_mask_list, dtype=bool)

    # ---- 权重归一合成（0~100） ----
    wsum = sum(f["weight"] for f in clean_factors)
    composite = np.zeros(n_cells)
    for fac in clean_factors:
        composite += (fac["weight"] / wsum) * subscores[fac["name"]]
    composite = composite * 100.0

    # ---- 回投影 + 要素装配 ----
    cells_gdf = gpd.GeoDataFrame(geometry=cell_polys, crs=metric_crs).to_crs("EPSG:4326")
    try:
        from shapely.geometry import mapping
    except ImportError:
        mapping = None

    features = []
    for i, geom in enumerate(cells_gdf.geometry):
        props: Dict[str, Any] = {"cell_id": i, "excluded": bool(excluded_mask[i])}
        for fac in clean_factors:
            props[f"sub_{fac['name']}"] = round(float(subscores[fac["name"]][i]), 4)
        props["composite"] = None if excluded_mask[i] else round(float(composite[i]), 2)
        features.append({
            "type": "Feature",
            "geometry": mapping(geom) if mapping else geom.__geo_interface__,
            "properties": props,
        })

    # ---- Top-N 候选（贪心降序 + 最小间距压制） ----
    centroids_wgs = np.array([(g.centroid.x, g.centroid.y) for g in cells_gdf.geometry])
    valid_idx = [i for i in range(n_cells) if not excluded_mask[i]]
    order = sorted(valid_idx, key=lambda i: -composite[i])
    sep_m = min_separation_cells * cell_size
    # 度数粗换算（中纬度保守 1e-5°/m 量级——用经度方向校正值取小者从严）
    lat_mid = (ymin + ymax) / 2.0
    deg_per_m_lat = 1.0 / 111320.0
    deg_per_m_lon = 1.0 / max(111320.0 * math.cos(math.radians(lat_mid)), 1e-6)
    sep_lat = sep_m * deg_per_m_lat
    sep_lon = sep_m * deg_per_m_lon
    picks: List[int] = []
    for i in order:
        if len(picks) >= top_n:
            break
        cx, cy = centroids_wgs[i]
        ok = True
        for j in picks:
            jx, jy = centroids_wgs[j]
            if abs(cx - jx) < sep_lon and abs(cy - jy) < sep_lat:
                ok = False
                break
        if ok:
            picks.append(i)
    top_candidates = [
        {
            "rank": r + 1,
            "cell_id": i,
            "lon": round(float(centroids_wgs[i][0]), 6),
            "lat": round(float(centroids_wgs[i][1]), 6),
            "composite": round(float(composite[i]), 2),
            "excluded": False,
            **{f"sub_{fac['name']}": round(float(subscores[fac['name']][i]), 4) for fac in clean_factors},
        }
        for r, i in enumerate(picks)
    ]

    n_excl = int(excluded_mask.sum())

    # graduated legend_spec：composite 是 0~100 固定语义分值——断点必须固定
    # （非 quantile），权重调整后前端重算仍同尺（图例-重算跨态稳定）；
    # 低分红高分散的经典选址色带（RdYlGn）。
    legend_spec = None
    try:
        from app.lib.cartography.thematic_spec import resolve_thematic_colors
        fixed_breaks = [0, 20, 40, 60, 80, 100]
        colors = resolve_thematic_colors("RdYlGn", len(fixed_breaks) - 1, breaks=fixed_breaks, min_val=0, max_val=100)
        legend_spec = {
            "type": "graduated",
            "field": "composite",
            "breaks": fixed_breaks,
            "palette": "RdYlGn",
            "palette_colors": colors,
            "labels": [f"{fixed_breaks[i]}–{fixed_breaks[i + 1]}" for i in range(len(fixed_breaks) - 1)],
            "method": "fixed",
            "title": "综合适宜性得分",
        }
    except Exception:
        legend_spec = None

    data = {
        "type": "FeatureCollection",
        "features": features,
        "top_candidates": top_candidates,
        "mcda": {
            "cell_count": n_cells,
            "excluded_count": n_excl,
            "cell_size_m": cell_size,
            "factors": [
                {"name": f["name"], "effect": f["effect"], "decay_m": f["decay_m"], "weight": f["weight"]}
                for f in clean_factors
            ],
            "weights_sum": wsum,
        },
    }
    if legend_spec:
        data["legend_spec"] = legend_spec
    factor_desc = ", ".join(f"{f['name']}({f['effect']},w={f['weight']:g})" for f in clean_factors)
    summary = (
        f"适宜性网格 {n_cells} 格（{cell_size:.0f}m），排除 {n_excl} 格；"
        f"因子: {factor_desc}；Top-{len(top_candidates)} 最高 "
        f"{top_candidates[0]['composite'] if top_candidates else '—'}"
    )
    return GeoAnalysisResult(True, data, summary)
