"""凹包（concave hull）原语 —— qa-cases-v2（Case-12 DBSCAN 商圈边界）。

shapely 2.x 原生 ``concave_hull``（ratio 参数化：0=最凹贴合点群轮廓，
1=凸包）。按分组字段逐簇生成，噪点簇（-1）显式排除——DBSCAN 语义契约：
label -1 是离群点而非簇，外包它会把噪点合法化为商圈。

坐标帧：输入 EPSG:4326 点集。凹包是拓扑谓词（点 inclusion），形状贴合度
与 CRS 无关（比率参数在 shapely 内部按坐标单位自适应），故不强制投影——
与 convex_hull 家族一致的既有惯例。
"""
from __future__ import annotations

from typing import Any, Dict

from shapely import concave_hull as shapely_concave_hull
from shapely.geometry import mapping
from shapely.ops import unary_union

from app.lib.geo_processor.core import GeoAnalysisResult
from app.lib.geo_analysis._scaffold import Failure, validated_input


def concave_hulls_by_group(
    geojson: dict,
    group_field: str = "cluster",
    ratio: float = 0.3,
    noise_label: int = -1,
    min_points: int = 3,
) -> GeoAnalysisResult:
    """生成分组凹包边界 FC。

    - ratio ∈ [0,1]：0 最凹，1 凸包。fail-closed 校验。
    - group 值等于 noise_label 的点不参与任何 hull（DBSCAN 噪点语义）。
    - 组内点数 < min_points 无法成面 → 跳过并在 summary 披露（不静默吞）。
    """
    if not (0.0 <= ratio <= 1.0):
        return GeoAnalysisResult(
            False, None,
            f"ratio 必须在 [0,1]（got {ratio}）",
            error_type="InvalidParameter",
        )
    out = validated_input(
        geojson,
        failure=Failure(
            "Invalid input or no features found",
            code="INVALID_GEOMETRY",
            hint="provide a GeoJSON FeatureCollection with point geometries",
        ),
    )
    if isinstance(out, GeoAnalysisResult):
        return out
    gdf = out.gdf

    if group_field not in gdf.columns:
        return GeoAnalysisResult(
            False, None,
            f"分组字段 '{group_field}' 不在要素属性中（现有: {sorted(str(c) for c in gdf.columns if c != 'geometry')[:8]}）",
            error_type="InvalidParameter",
        )

    groups: Dict[Any, list] = {}
    for _, row in gdf.iterrows():
        label = row[group_field]
        try:
            label_key = int(label)
        except (TypeError, ValueError):
            continue
        if label_key == noise_label:
            continue
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        groups.setdefault(label_key, []).append(geom)

    if not groups:
        return GeoAnalysisResult(
            False, None,
            "无非噪点分组可成面（检查 group_field 取值与 noise_label 设定）",
            error_type="InsufficientData",
        )

    features = []
    skipped = []
    for label in sorted(groups):
        geoms = groups[label]
        if len(geoms) < min_points:
            skipped.append({"group": label, "points": len(geoms)})
            continue
        union = unary_union(geoms)
        hull = shapely_concave_hull(union, ratio=ratio)
        if hull.is_empty:
            skipped.append({"group": label, "points": len(geoms), "reason": "empty_hull"})
            continue
        features.append({
            "type": "Feature",
            "geometry": mapping(hull),
            "properties": {
                "group": label,
                group_field: label,
                "point_count": len(geoms),
                "hull_ratio": ratio,
            },
        })

    if not features:
        return GeoAnalysisResult(
            False, None,
            f"所有分组点数不足 {min_points} 或凹包为空（skipped={len(skipped)}）",
            error_type="InsufficientData",
        )

    fc = {"type": "FeatureCollection", "features": features}
    skip_note = f"；跳过 {len(skipped)} 组（点数不足）" if skipped else ""
    summary = f"凹包边界：{len(features)} 个分组各生成贴合点群轮廓的凹包（ratio={ratio}，噪点 label={noise_label} 已排除）{skip_note}。"
    return GeoAnalysisResult(True, fc, summary)
