"""精确空间谓词求值（WP1/WP2 执行内核）。

诚实口径（DECISIONS D4）：
- ``within/intersects/touches``：EPSG:4326 **平面 lon/lat** 语义（shapely
  精确布尔；与 PostGIS ``geometry`` 语义同口径），反经线按平面语义
  （跨线谓词请拆分为 MultiPolygon —— 编译面已披露
  ``antimeridian_planar_semantics``）。
- ``distance_within``：谓词几何与要素几何都变换到谓词质心所在 UTM 带
  （EPSG:326xx/327xx），在投影平面取**米**距离。这是显式 CRS 口径，
  receipt/警示披露 ``distance_evaluated_in_utm:EPSG:xxxxx``。带外远点
  （跨带/反经线）按该投影平面距离判定 —— 不冒充测地距离。
- 无效要素几何（``is_valid()=False`` / 空几何 / 非几何）：**不命中**，
  计入 ``invalid_geometry`` 拒绝计数 —— 绝不静默跳过（execute 层披露）。
- 性能：谓词几何 ``shapely.prepare``；要素侧逐要素求值，bbox 预筛在
  execute 层先行（本模块只做精确判定）。
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.prepared import prep

from app.services.spatial_query_views.errors import QueryViewError

#: spatial 求值判定结果：matched / not_matched / invalid_geometry。
MATCHED = "matched"
NOT_MATCHED = "not_matched"
INVALID_GEOMETRY = "invalid_geometry"


class PreparedSpatial:
    """编译后的空间谓词（不可变；单查询构建一次复用全扫描）。"""

    __slots__ = (
        "kind", "predicate_geom", "prepared", "distance_m", "epsg",
        "transformer", "pred_bounds",
    )

    def __init__(
        self,
        kind: str,
        predicate_geom: BaseGeometry,
        distance_m: Optional[float] = None,
        epsg: Optional[int] = None,
        transformer: Any = None,
    ) -> None:
        self.kind = kind
        self.predicate_geom = predicate_geom
        self.prepared = prep(predicate_geom)
        self.distance_m = distance_m
        self.epsg = epsg
        self.transformer = transformer
        self.pred_bounds = predicate_geom.bounds  # 预筛辅助（execute 层用）


def build_prepared(spatial: Dict[str, Any]) -> PreparedSpatial:
    """校验后的 spatial dict → 编译谓词。结构错误 typed ``bad_spatial``。"""
    try:
        geom = shape(spatial["geometry"])
    except (KeyError, ValueError, TypeError, AttributeError) as e:
        raise QueryViewError("bad_spatial", f"谓词几何无法解析: {e}") from e
    if geom.is_empty:
        raise QueryViewError("bad_spatial", "谓词几何为空")
    if not geom.is_valid:
        raise QueryViewError(
            "bad_spatial",
            f"谓词几何不合法（{geom.is_valid_reason if hasattr(geom, 'is_valid_reason') else 'invalid'}）；"
            "请先修复（如仓内 spatial_repair 管道）或提供有效几何")
    kind = spatial["kind"]
    if kind == "distance_within":
        distance = spatial.get("distance_m")
        if distance is None or distance <= 0:
            raise QueryViewError("bad_spatial", "distance_within 需要 distance_m")
        epsg, transformer = _utm_transformer(geom)
        utm_geom = _transform_geom(geom, transformer)
        return PreparedSpatial(kind, utm_geom, distance_m=float(distance),
                               epsg=epsg, transformer=transformer)
    return PreparedSpatial(kind, geom)


# ─── UTM 变换 ───────────────────────────────────────────────────────────────


def _utm_transformer(geom: BaseGeometry) -> Tuple[int, Any]:
    from pyproj import Transformer

    centroid = geom.centroid
    lon = float(centroid.x)
    lat = float(centroid.y)
    zone = min(max(int(math.floor((lon + 180.0) / 6.0)) + 1, 1), 60)
    epsg = (32700 if lat < 0 else 32600) + zone
    transformer = Transformer.from_crs(
        "EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    return epsg, transformer


def _transform_geom(geom: BaseGeometry, transformer: Any) -> BaseGeometry:
    import shapely.ops

    return shapely.ops.transform(transformer.transform, geom)


# ─── 要素求值 ───────────────────────────────────────────────────────────────


def feature_verdict(feature: Any, prepared: PreparedSpatial) -> str:
    """单要素 × 编译谓词 → MATCHED / NOT_MATCHED / INVALID_GEOMETRY。

    缺几何/空几何/非法几何 → INVALID_GEOMETRY（execute 层计数披露）。
    """
    if not isinstance(feature, dict):
        return INVALID_GEOMETRY
    geom_json = feature.get("geometry")
    if not isinstance(geom_json, dict) or geom_json.get("type") is None:
        return INVALID_GEOMETRY
    try:
        geom = shape(geom_json)
    except (ValueError, TypeError, AttributeError, KeyError):
        return INVALID_GEOMETRY
    if geom.is_empty:
        return INVALID_GEOMETRY
    if not geom.is_valid:
        return INVALID_GEOMETRY

    kind = prepared.kind
    if kind == "distance_within":
        utm_feature = _transform_geom(geom, prepared.transformer)
        distance = prepared.predicate_geom.distance(utm_feature)
        return MATCHED if distance <= prepared.distance_m else NOT_MATCHED
    if kind == "within":
        return MATCHED if prepared.prepared.contains(geom) else NOT_MATCHED
    if kind == "intersects":
        return MATCHED if prepared.prepared.intersects(geom) else NOT_MATCHED
    if kind == "touches":
        return MATCHED if prepared.prepared.touches(geom) else NOT_MATCHED
    # 词表外（契约层已挡；防御性显式拒绝）。
    return NOT_MATCHED


def prefilter_envelope(
    prepared: PreparedSpatial,
) -> Optional[Tuple[float, float, float, float]]:
    """精确谓词的**预筛包络**（EPSG:4326 度；保守放大，绝不漏）。

    distance_within：UTM 平面距离换算回度数（按质心纬度的米/度系数，
    ×1.25 保守余量）——预筛只做粗筛，精确判定仍由 :func:`feature_verdict`
    在投影平面完成；换算误差只会放大预筛、不会漏要素。
    within/intersects/touches：谓词几何原始包络（平面语义下即精确边界）。

    反经线守卫（R1 P1）：逆变换角点经度跨 ±180（跨度 > 180°）时，
    min/max 拉平会把真实邻域**展开成不含它的平面区间**——预筛将漏掉
    真匹配且 `total_exact` 仍宣称精确。此时返回 None（调用方跳过预筛，
    全量走精确判定），绝不冒充 exact。
    """
    minx, miny, maxx, maxy = prepared.pred_bounds
    if prepared.kind != "distance_within":
        return (minx, miny, maxx, maxy)
    # PreparedSpatial 距离口径下 pred_bounds 是 UTM 米制包络 → 换回度数。
    assert prepared.epsg is not None and prepared.transformer is not None
    inv = _inverse_transformer(prepared.epsg)
    # 距离余量：UTM 米包络 + distance_m → 度（用包络中心纬度近似换算）。
    cx = (minx + maxx) / 2.0
    cy = (miny + maxy) / 2.0
    lon_c, lat_c = inv.transform(cx, cy)
    meters_per_deg_lat = 111_320.0
    meters_per_deg_lon = max(1.0, 111_320.0 * math.cos(math.radians(lat_c)))
    pad_m = prepared.distance_m or 0.0
    pad_lat = pad_m / meters_per_deg_lat * 1.25
    pad_lon = pad_m / meters_per_deg_lon * 1.25
    # 采包络四角与中心逆变换，取包络（跨带时仍保守放大）。
    corners = [inv.transform(minx, miny), inv.transform(minx, maxy),
               inv.transform(maxx, miny), inv.transform(maxx, maxy)]
    lons = [c[0] for c in corners] + [lon_c]
    lats = [c[1] for c in corners] + [lat_c]
    # 终态包络（含 padding）校验：越出经度域（>180/<-180，如带边缘点补
    # padding 后出现 180.05）或跨度跨反经线 → 平面区间不保守（要么排除真
    # 邻域、要么含无效经度）→ 放弃预筛（诚实 > 便宜；全量走精确判定，
    # evidence 披露 prefilter_bypassed）。
    env_min_lon = min(lons) - pad_lon
    env_max_lon = max(lons) + pad_lon
    if env_max_lon > 180.0 or env_min_lon < -180.0 \
            or (env_max_lon - env_min_lon) > 180.0:
        return None
    return (env_min_lon, min(lats) - pad_lat,
            env_max_lon, max(lats) + pad_lat)


def _inverse_transformer(epsg: int) -> Any:
    from pyproj import Transformer

    return Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)


__all__ = [
    "MATCHED",
    "NOT_MATCHED",
    "INVALID_GEOMETRY",
    "PreparedSpatial",
    "build_prepared",
    "feature_verdict",
    "prefilter_envelope",
]
