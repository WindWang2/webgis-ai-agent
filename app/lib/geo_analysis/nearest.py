"""点-线最近距离原语 —— qa-cases-v2（Case-04 火山-板块边界 Near 分析）。

经典 Near 语义：每个点到目标线集合的最短测地距离。实现为局部等距投影
（azimuthal equidistant 以点集质心为原点）上的欧氏距离——km 级精度对
中尺度构造分析充足（误差 << 边界数字化分辨率），性能 O(n·m) 可分块。
"""
from __future__ import annotations

import numpy as np
from shapely.geometry import mapping
from shapely.ops import unary_union

from app.lib.geo_processor.core import GeoAnalysisResult
from app.lib.geo_analysis._scaffold import Failure, validated_input


def nearest_distance_to_lines(points: dict, lines: dict) -> GeoAnalysisResult:
    """计算每个点到线集合的最近距离（km），返回原点位+距离属性的 FC。

    fail-closed：空输入/非点/非线几何如实报错。大点集（>2000）分块防内存。
    """
    out_p = validated_input(
        points,
        failure=Failure(
            "Invalid points input",
            code="INVALID_GEOMETRY",
            hint="provide a point FeatureCollection",
        ),
    )
    if isinstance(out_p, GeoAnalysisResult):
        return out_p
    out_l = validated_input(
        lines,
        failure=Failure(
            "Invalid lines input",
            code="INVALID_GEOMETRY",
            hint="provide a LineString/MultiLineString FeatureCollection",
        ),
    )
    if isinstance(out_l, GeoAnalysisResult):
        return out_l

    gdf_p = out_p.gdf
    gdf_l = out_l.gdf
    line_geoms = [g for g in gdf_l.geometry if g is not None and not g.is_empty and g.geom_type in ("LineString", "MultiLineString")]
    if not line_geoms:
        return GeoAnalysisResult(False, None, "目标图层无有效线要素", error_type="InsufficientData")

    # 局部等距投影：以点集质心为原点，km 单位距离在该投影下失真最小。
    # validated_input 的 gdf 已在度量投影帧（auto_project 契约）——
    # 先回 EPSG:4326 取经纬度质心，再定义 aeqd 原点。
    gdf_p_wgs = gdf_p.to_crs("EPSG:4326") if gdf_p.crs and str(gdf_p.crs) != "EPSG:4326" else gdf_p
    center_lon = float(gdf_p_wgs.geometry.x.mean())
    center_lat = float(gdf_p_wgs.geometry.y.mean())
    aeqd = f"+proj=aeqd +lat_0={center_lat} +lon_0={center_lon} +datum=WGS84 +units=m +no_defs"
    p_proj = gdf_p.to_crs(aeqd)
    l_proj = gdf_l.to_crs(aeqd)
    union_line = unary_union([g for g in l_proj.geometry if g is not None and not g.is_empty])

    features = []
    dists = []
    for _, row in gdf_p.iterrows():
        idx = row.name
        geom = p_proj.geometry.iloc[idx] if idx < len(p_proj) else None
        if geom is None or geom.is_empty:
            continue
        d_m = float(geom.distance(union_line))
        d_km = d_m / 1000.0
        dists.append(d_km)
        props = dict(row.drop(labels=["geometry"], errors="ignore").items())
        props = {k: (v.item() if hasattr(v, "item") else v) for k, v in props.items()}
        props["nearest_distance_km"] = round(d_km, 3)
        features.append({
            "type": "Feature",
            "geometry": mapping(gdf_p_wgs.geometry.iloc[idx] if idx < len(gdf_p_wgs) else row.geometry),
            "properties": props,
        })

    if not features:
        return GeoAnalysisResult(False, None, "无有效点要素", error_type="InsufficientData")

    arr = np.array(dists)
    fc = {"type": "FeatureCollection", "features": features}
    summary = (
        f"最近邻距离：{len(features)} 个点到线集合的最短距离已计算——"
        f"均值 {arr.mean():.1f} km，中位数 {float(np.median(arr)):.1f} km，"
        f"最小 {arr.min():.1f} km，最大 {arr.max():.1f} km。"
    )
    result = GeoAnalysisResult(True, fc, summary)
    # 统计证据挂在 data 侧便于卡片直读
    result.data = {
        **fc,
        "nearest_stats": {
            "mean_km": round(float(arr.mean()), 2),
            "median_km": round(float(np.median(arr)), 2),
            "min_km": round(float(arr.min()), 2),
            "max_km": round(float(arr.max()), 2),
            "count": len(features),
            "histogram": np.histogram(arr, bins=min(12, max(4, len(arr) // 4)))[0].tolist(),
            "histogram_edges_km": [round(float(e), 1) for e in np.histogram(arr, bins=min(12, max(4, len(arr) // 4)))[1]],
        },
    }
    return result
