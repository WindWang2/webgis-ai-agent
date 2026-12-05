"""统计支撑转换（support transformation）—— 面→面 areal interpolation 数值内核。

定位：面→面统计支撑转换（areal interpolation）的保守面积权重变体
（Tobler 1979 面插值脉络；Sadahiro 2000 精确交叠权重族的工程化子集）。
与 :mod:`app.lib.geo_analysis.dasymetric` 的分工：

- dasymetric 产**碎片层**（source∩control 的面要素集，供渲染）；
- 本内核产**目标面聚合**（每个目标面拿到一个估计值）+ **源级残差账本**
  （每个源面保留 allocated/residual/covered 面积，总量缺口不静默）。

红线（语义）：
- **总量（extensive/count）语义**：内核只做可加总量的面积权重再分配。
  率/密度/均值不可直接转换 —— 率 = 分子、分母**各自** apply 后再逐目标
  相除（服务层编排，见 app/services/support_transform/execute.py）；
  零/负分母 → 率为 None（no_value 语义：零分母不是零率）。
- **未知不可暗推**：缺键源值 → missing_value_sources 披露（不编造 0）；
  NaN 显式传入 → non_finite_value 拒绝（调用方应先归 missing）；负值未
  显式 allow_negative → 拒绝；允许时保号穿传（不钳制不截断）。
- **目标层必须真分区**：目标两两相交面积 > tolerance_m2 → 拒绝
  （overlap_target）；边界接触（面积≈0）不算重叠。
- **确定性**：无 RNG；行按（源输入序 × 目标 stable id 升序）固定累加序；
  逐目标用收集后 math.fsum 一次性求和（fsum 精确可交换，重排输入逐位
  一致）；同输入逐位一致。

红线（有界）：
- 源/目标面数硬上限各 20,000（对齐 DASYMETRIC_MAX_*）；
- sindex 候选对（bbox 级）硬上限 5,000,000 —— 分块计数，超限立即拒绝
  （先拒绝不 OOM，不求交）。

红线（CRS 诚实）：
- 输入帧必须是**同一投影米制帧**（classify_crs = projected_local_metric）；
  geographic / 世界级投影 / unknown → extent_unsupported；
- 极区（|lat|>84°）或经度跨度 >6°（跨 UTM 带/日期线）同样
  extent_unsupported —— 诚实拒绝而非近似：单带横轴墨卡托在带缘有数十个
  百分点的面积失真（descriptor limitations 记录 v1 边界）。

面积权威：复用 :func:`app.lib.geo_analysis.aggregation._metric_zone_area_m2`
（真 m²：UTM/极地回退/geodesic 披露）—— 仓库内唯一面积实现，本模块只
复用、不复制第二套。
"""
from __future__ import annotations

import hashlib
import logging
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import geopandas as gpd
import numpy as np
import shapely

from app.lib.geo_analysis.evidence import build_quality_evidence
from app.lib.geo_processor.core import GeoAnalysisResult, to_utm_gdf

logger = logging.getLogger(__name__)

#: 产物 schema 版本（metadata.schema_version；语义变化必须升版）
SUPPORT_TRANSFORM_SCHEMA_VERSION = 1
#: 数值内核版本（metadata.kernel_version；改数值语义必须同步升版）
KERNEL_VERSION = "1.0.0"

#: 有界硬上限（先拒绝不 OOM）：源/目标面数（对齐 DASYMETRIC_MAX_*）
SUPPORT_TRANSFORM_MAX_SOURCE_FEATURES = 20_000
SUPPORT_TRANSFORM_MAX_TARGET_FEATURES = 20_000
#: sindex 候选对（bbox 级，含目标分区预检）硬上限 —— 分块计数，超限拒绝
MAX_SINDEX_CANDIDATE_PAIRS = 5_000_000

#: 退化对面积下界（m²）：边界/点接触（面积≈0）不形成面积权重
_DEGENERATE_PAIR_AREA_M2 = 1e-6
#: v1 支撑范围：单 UTM 带（~6°）+ 非极区 —— 超界诚实拒绝（不近似）
_MAX_LON_SPAN_DEG = 6.0
_MAX_ABS_LAT_DEG = 84.0

#: typed 拒绝码（封闭词表）
ERROR_CODES = frozenset({
    "invalid_geometry",      # 几何不可用（全空/全无效/不可解析）
    "overlap_target",        # 目标层非真分区
    "extent_unsupported",    # 非同一投影米制帧 / 极区 / 跨带
    "cap_exceeded",          # 面数 / sindex 候选对超硬上限
    "no_overlap",            # 源∩目标全空
    "empty_target",          # 目标层为空
    "unknown_semantics",     # 字段语义未声明（服务层合同主用）
    "negative_not_allowed",  # 负值未显式允许
    "missing_field",         # 值字段不存在
    "non_finite_value",      # NaN/inf 显式传入
    "degenerate_source",     # 重复 stable id / 零面积源
})

#: 逐目标方法标签（封闭词表）
_METHOD_AREA = "area_weighted"
_METHOD_NO_SOURCE_COVERAGE = "no_source_coverage"
#: 逐源方法标签
_SRC_METHOD_AREA = "area_weighted"
_SRC_METHOD_NO_TARGET = "no_target_coverage"
_SRC_METHOD_MISSING = "missing_value"

#: 披露字符串列表的输出上界（全量计数恒在场）
_DISCLOSURE_LIST_CAP = 32
_SINDEX_QUERY_CHUNK = 256
_INTERSECTION_CHUNK = 50_000


class SupportTransformError(Exception):
    """typed 拒绝：code ∈ ERROR_CODES（封闭词表）；correction_hint 自愈提示。"""

    def __init__(self, code: str, message: str, correction_hint: str = "") -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown SupportTransformError code: {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.correction_hint = correction_hint


@dataclass(frozen=True)
class CrosswalkRow:
    """一条稀疏权重行：源×目标相交碎片（面积 > tolerance_m2 才存在）。"""

    source_id: str
    target_id: str
    weight: float                 # intersection_area_m2 / source_area_m2
    intersection_area_m2: float


@dataclass
class CrosswalkTable:
    """稀疏面积权重交叉表（行按 (源输入序, target_id 升序) 排）。"""

    rows: List[CrosswalkRow]
    source_ids: List[str]
    target_ids: List[str]
    source_areas_m2: Dict[str, float]
    target_areas_m2: Dict[str, float]
    area_crs: str
    tolerance_m2: float
    source_fingerprint: str
    target_fingerprint: str
    dropped_degenerate_pairs: int
    dropped_invalid_source: int = 0
    dropped_invalid_target: int = 0
    _rows_by_source: Dict[str, List[CrosswalkRow]] = field(
        default_factory=dict, repr=False, compare=False)
    _rows_by_target: Dict[str, List[CrosswalkRow]] = field(
        default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self._rows_by_source:
            by_source: Dict[str, List[CrosswalkRow]] = {}
            by_target: Dict[str, List[CrosswalkRow]] = {}
            for row in self.rows:
                by_source.setdefault(row.source_id, []).append(row)
                by_target.setdefault(row.target_id, []).append(row)
            self._rows_by_source = by_source
            self._rows_by_target = by_target

    def rows_for_source(self, source_id: str) -> List[CrosswalkRow]:
        """某源的权重行（已按 target_id 升序）。"""
        return self._rows_by_source.get(source_id, [])

    def rows_for_target(self, target_id: str) -> List[CrosswalkRow]:
        """某目标的权重行（源输入序）。"""
        return self._rows_by_target.get(target_id, [])

    def weight_for(self, source_id: str, target_id: str) -> float:
        """查询辅助：无相交对 → 0.0（无面积即无权重，不抛错）。"""
        for row in self._rows_by_source.get(source_id, ()):
            if row.target_id == target_id:
                return row.weight
        return 0.0


@dataclass
class AllocationResult:
    """分配账本：目标面聚合 + 源级残差（守恒恒等式的两侧都显式在场）。"""

    target_values: Dict[str, float]              # fsum 累计（估计值）
    target_values_rounded: Optional[Dict[str, int]]  # largest_remainder 报告用
    source_allocated: Dict[str, float]
    source_residual: Dict[str, float]
    source_covered_area_m2: Dict[str, float]
    target_coverage: Dict[str, float]            # covered/target_area (0..1)
    target_methods: Dict[str, str]               # area_weighted|no_source_coverage
    source_methods: Dict[str, str]               # area_weighted|no_target_coverage|missing_value
    missing_value_sources: List[str]
    mass_conserving: bool
    conservation_max_abs_error: float
    conservation_rel_error: float


# ── 稳定 id / 指纹（与 dasymetric._source_id 同策略）───────────────────────


def stable_layer_ids(gdf: gpd.GeoDataFrame) -> List[str]:
    """逐面 stable id：id/name/code 属性优先，退回输入行序 str(index)。

    与 dasymetric._source_id 同策略（属性词表一致）；重复 id 由
    build_area_crosswalk 以 degenerate_source 拒绝。
    """
    ids: List[str] = []
    columns = [c for c in ("id", "name", "code") if c in gdf.columns]
    series = [gdf[c].tolist() for c in columns]
    index_values = [str(v) for v in gdf.index.tolist()]
    for pos in range(len(gdf)):
        sid = ""
        for col_values in series:
            v = col_values[pos]
            if v is not None and str(v) != "":
                sid = str(v)
                break
        ids.append(sid if sid else index_values[pos])
    return ids


def layer_fingerprint(prefix: str, ids: Sequence[str],
                      geoms: Sequence[Any]) -> str:
    """sha256("\\n".join(sorted(f"{prefix}{id}:{wkb_hex}")))。

    prefix ∈ {"source:", "target:"}；只含保留（有效）要素 —— 指纹钉住
    参与计算的几何集合，重排输入不变（sorted），几何漂移即变。
    （wkb 走 shapely.to_wkb 矢量化 —— 与 .wkb_hex 逐字节一致。）
    """
    hexes = shapely.to_wkb(np.asarray(list(geoms), dtype=object), hex=True)
    payload = "\n".join(sorted(
        f"{prefix}{sid}:{h}" for sid, h in zip(ids, hexes, strict=True)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ── 几何清洗（丢弃+计数披露；GeometryCollection 取 polygon parts）──────────


def _clean_areal_layer(gdf: gpd.GeoDataFrame, layer: str) -> Tuple[gpd.GeoDataFrame, int]:
    """丢弃空/无效/非面几何（计数披露；确定性保序，属性列保留）。

    - None/empty → 丢弃；invalid → make_valid，仍不可用 → 丢弃；
    - GeometryCollection → 取其中 polygon/multipolygon parts（并集），
      无 polygon → 丢弃；
    - Point/LineString 等非面几何 → 丢弃（支撑转换是面→面）。

    （判定全部矢量化：20k 层的清洗是常数级，不进逐要素 Python 循环 ——
    逐个处理的只有 GeometryCollection 的 parts 提取，通常为 0 个。）
    """
    arr = np.asarray(gdf.geometry.to_numpy(), dtype=object).copy()
    if len(arr) == 0:
        return gpd.GeoDataFrame({"geometry": []}, crs=gdf.crs), 0
    none_mask = np.array([g is None for g in arr], dtype=bool)
    if none_mask.any():
        arr[none_mask] = shapely.from_wkt("POLYGON EMPTY")
    dropped = int(none_mask.sum())
    # 修复无效几何（矢量化，仅无效子集）
    fix = ~shapely.is_valid(arr) & ~shapely.is_empty(arr)
    if fix.any():
        arr[fix] = shapely.make_valid(arr[fix])
    empty = shapely.is_empty(arr)
    valid = shapely.is_valid(arr)
    type_ids = shapely.get_type_id(arr)   # 3=Polygon, 6=MultiPolygon, 7=GC
    areal = (type_ids == 3) | (type_ids == 6)
    unusable = empty | ~valid
    gc_mask = (type_ids == 7) & ~unusable
    dropped += int(unusable.sum())
    kept_positions = np.where(areal & ~unusable)[0].tolist()
    gc_replacements: Dict[int, Any] = {}
    for pos in np.where(gc_mask)[0].tolist():   # 通常为空集
        parts = [g for g in shapely.get_parts(arr[pos])
                 if shapely.get_type_id(g) in (3, 6)
                 and not bool(shapely.is_empty(g))]
        if parts:
            pos_i = int(pos)
            kept_positions.append(pos_i)
            gc_replacements[pos_i] = (
                shapely.union_all(parts) if len(parts) > 1 else parts[0])
        else:
            dropped += 1
    # Point/LineString 等非面几何（非 GC、非空、有效）→ 丢弃计数
    dropped += int((~areal & ~gc_mask & ~unusable).sum())
    if dropped:
        logger.info(
            "[support_transform] dropped %d unusable geometries from %s layer",
            dropped, layer)
    if not kept_positions:
        return gpd.GeoDataFrame({"geometry": []}, crs=gdf.crs), dropped
    kept_positions.sort()   # 确定性保序
    out = gdf.iloc[kept_positions].copy()
    out["geometry"] = [gc_replacements.get(pos, arr[pos])
                       for pos in kept_positions]
    out.index = range(len(out))
    return out, dropped


# ── CRS / 范围门（诚实拒绝而非近似）────────────────────────────────────────


def _check_metric_frame(gdf: gpd.GeoDataFrame, layer: str) -> str:
    """单层 CRS 门：projected_local_metric 才可入内核（其余 extent_unsupported）。"""
    from app.lib.gis.crs_safety import classify_crs

    crs = gdf.crs
    crs_str = str(crs) if crs is not None else ""
    data_class = classify_crs(crs_str) if crs_str else "unknown"
    if data_class != "projected_local_metric":
        raise SupportTransformError(
            "extent_unsupported",
            f"{layer} layer CRS {crs_str or '(undeclared)'} is "
            f"{data_class or 'unknown'}, not a local metric frame",
            correction_hint=(
                "先用 to_utm_gdf / coordinate_operations 把两层投影到同一个"
                "局部米制帧（UTM 分带或极方位），再调用内核；内核不做隐式投影"),
        )
    return crs_str


def _check_extent_supported(gdf: gpd.GeoDataFrame, crs_str: str, layer: str) -> None:
    """范围门：|lat|>84°（极区）或经度跨度>6°（跨带/日期线）→ 拒绝。

    单 UTM 带在带缘的面积失真随经距增长（数十个百分点），跨带/极区用
    单帧近似是科学造假 —— v1 明确拒绝（descriptor limitations 记录边界）。
    """
    from pyproj import Transformer

    from app.lib.gis.longitude import minimal_longitude_interval

    minx, miny, maxx, maxy = (float(v) for v in gdf.total_bounds)
    lons, lats = Transformer.from_crs(
        crs_str, "EPSG:4326", always_xy=True).transform(
        [minx, maxx, minx, maxx], [miny, miny, maxy, maxy])
    if max(abs(float(v)) for v in lats) > _MAX_ABS_LAT_DEG:
        raise SupportTransformError(
            "extent_unsupported",
            f"{layer} layer extent reaches |lat| > {_MAX_ABS_LAT_DEG}° (polar); "
            "v1 areal weights refuse rather than approximate",
            correction_hint="极区请使用极方位度量帧并等待 v2 支撑边界扩展",
        )
    true_min, true_max = minimal_longitude_interval([float(v) for v in lons])
    if true_max - true_min > _MAX_LON_SPAN_DEG:
        raise SupportTransformError(
            "extent_unsupported",
            f"{layer} layer spans >{_MAX_LON_SPAN_DEG}° longitude "
            "(multi-zone / dateline); a single metric frame would distort "
            "areas near the zone edges",
            correction_hint="按 UTM 带拆分区域分别转换，或等待 v2 geodesic 权重",
        )


# ── sindex 候选（分块计数，先拒绝不 OOM）────────────────────────────────────


def _bbox_candidate_pairs(tree_sindex: Any, query_geoms: Sequence[Any]) -> Any:
    """分块 bbox 候选查询；总候选对超硬上限立即 cap_exceeded。

    返回 (2, N) 数组：第 0 行 = 查询侧**全局**位置（块起点已折算），
    第 1 行 = tree 侧位置。超限时即刻抛出 —— 中间块不求交、不物化大数组
    （「先拒绝不 OOM」发生在任何几何运算之前）。
    """
    total = 0
    chunks: List[Any] = []
    for start in range(0, len(query_geoms), _SINDEX_QUERY_CHUNK):
        batch = list(query_geoms[start:start + _SINDEX_QUERY_CHUNK])
        pairs = tree_sindex.query(batch)  # (2, k)：批内位置 × tree 位置
        total += int(pairs.shape[1])
        if total > MAX_SINDEX_CANDIDATE_PAIRS:
            raise SupportTransformError(
                "cap_exceeded",
                f"sindex candidate pairs {total} exceed hard cap "
                f"{MAX_SINDEX_CANDIDATE_PAIRS}",
                correction_hint="缩小区域/加粗网格后再转换；上限先拒绝不 OOM",
            )
        pairs = np.array(pairs, dtype=np.intp, copy=True)
        pairs[0] += start  # 批内位置 → 全局位置
        chunks.append(pairs)
    if not chunks:
        return np.empty((2, 0), dtype=np.intp)
    if len(chunks) == 1:
        return chunks[0]
    return np.concatenate(chunks, axis=1)


def _deterministic_pair_order(candidate: Any) -> Any:
    """候选对排序：源位置升序为主、目标 tree 位置升序为次（确定性累加序）。"""
    if candidate.ndim != 2 or candidate.shape[1] == 0:
        return np.empty((2, 0), dtype=np.intp)
    order = np.lexsort((candidate[1], candidate[0]))
    return candidate[:, order]


# ── 面积（复用既有权威）═══════════════════════════════════════════════════


def _layer_area_m2(gdf: gpd.GeoDataFrame, ids: Sequence[str]) -> Dict[str, float]:
    """真 m² 面积（复用 aggregation._metric_zone_area_m2 既有权威）。

    复用而非第二套实现：私有函数的同包复用有仓库先例（与 dasymetric 复用
    core.to_utm_gdf 同一纪律）；frames 已过 projected_local_metric 门，
    _metric_zone_area_m2 在此帧走直接量测路径（轴因子换算非米单位）。
    """
    from app.lib.geo_analysis.aggregation import _metric_zone_area_m2

    areas, _crs_used, _cls = _metric_zone_area_m2(gdf)
    out: Dict[str, float] = {}
    for sid, area in zip(ids, areas.tolist(), strict=True):
        out[sid] = float(area)
    return out


# ── 交叉表构建 ═════════════════════════════════════════════════════════════


def build_area_crosswalk(
    source_gdf: gpd.GeoDataFrame,
    target_gdf: gpd.GeoDataFrame,
    *,
    tolerance_m2: float = 1e-6,
) -> CrosswalkTable:
    """构建源×目标稀疏面积权重交叉表（面→面支撑转换的第一步）。

    校验与政策（每条都有测试钉住）：
    - 两层必须同一投影米制帧（geographic/world/unknown → extent_unsupported）；
    - 极区 / 经度跨度>6° → extent_unsupported（诚实拒绝而非近似）；
    - 面数硬上限（源/目标各 20,000）→ cap_exceeded；
    - stable id：id/name/code 属性优先，退回行序；重复 id → degenerate_source；
    - 无效/空几何丢弃+计数；全无效 → invalid_geometry；空目标层 → empty_target；
    - 零面积源（≤ tolerance_m2，值无法面积插值）→ degenerate_source；
    - 目标层真分区（两两相交面积 > tolerance_m2 → overlap_target）；
    - 退化对（相交面积 ≤ tolerance_m2，含边界接触）丢弃+计数；
    - weight = intersection_area / source_area（source_area 复用
      :func:`aggregation._metric_zone_area_m2` 真 m² 权威实现）；
    - 无任何相交 → no_overlap。

    确定性：sindex 候选按（源位置升序, 目标 tree 位置升序）排序后聚合，
    行再按（源输入序, target_id 升序）排 —— 同输入逐位一致；重排列输入
    指纹与行多重集不变。
    """
    if tolerance_m2 <= 0.0:
        raise ValueError("tolerance_m2 must be positive")
    if not isinstance(source_gdf, gpd.GeoDataFrame) or not isinstance(
            target_gdf, gpd.GeoDataFrame):
        raise SupportTransformError(
            "invalid_geometry",
            "source/target must be GeoDataFrames",
            correction_hint="用 to_utm_gdf 把 FeatureCollection 解析成 GeoDataFrame",
        )

    src_crs = _check_metric_frame(source_gdf, "source")
    tgt_crs = _check_metric_frame(target_gdf, "target")
    if src_crs != tgt_crs:
        raise SupportTransformError(
            "extent_unsupported",
            f"layers must share one projected metric frame "
            f"(source={src_crs}, target={tgt_crs})",
            correction_hint="把目标层 to_crs(源层帧) 后再构建交叉表",
        )

    # ── 面数硬上限（先拒绝不 OOM；对齐 DASYMETRIC_MAX_*）──────────────────
    if len(source_gdf) > SUPPORT_TRANSFORM_MAX_SOURCE_FEATURES:
        raise SupportTransformError(
            "cap_exceeded",
            f"source features {len(source_gdf)} exceed cap "
            f"{SUPPORT_TRANSFORM_MAX_SOURCE_FEATURES}",
        )
    if len(target_gdf) > SUPPORT_TRANSFORM_MAX_TARGET_FEATURES:
        raise SupportTransformError(
            "cap_exceeded",
            f"target features {len(target_gdf)} exceed cap "
            f"{SUPPORT_TRANSFORM_MAX_TARGET_FEATURES}",
        )
    if len(source_gdf) == 0:
        raise SupportTransformError(
            "invalid_geometry", "source layer is empty",
            correction_hint="源统计面需要非空 Polygon/MultiPolygon 集")
    if len(target_gdf) == 0:
        raise SupportTransformError(
            "empty_target", "target layer is empty",
            correction_hint="目标支撑面需要非空 Polygon/MultiPolygon 集")

    # ── 几何清洗（丢弃+计数）───────────────────────────────────────────────
    src, src_dropped = _clean_areal_layer(source_gdf, "source")
    tgt, tgt_dropped = _clean_areal_layer(target_gdf, "target")
    if src.empty:
        raise SupportTransformError(
            "invalid_geometry",
            "no usable source polygons after geometry cleaning",
            correction_hint=f"输入 {len(source_gdf)} 个源几何全部不可用")
    if tgt.empty:
        raise SupportTransformError(
            "empty_target",
            "no usable target polygons after geometry cleaning",
            correction_hint=f"输入 {len(target_gdf)} 个目标几何全部不可用")

    # ── 范围门（极区/跨带诚实拒绝；对清洗后的工作集）───────────────────────
    _check_extent_supported(src, src_crs, "source")
    _check_extent_supported(tgt, tgt_crs, "target")

    # ── stable id（重复 → degenerate_source）与真 m² 面积 ─────────────────
    src_ids = stable_layer_ids(src)
    tgt_ids = stable_layer_ids(tgt)
    for layer_name, ids in (("source", src_ids), ("target", tgt_ids)):
        seen: set[str] = set()
        dupes: set[str] = set()
        for sid in ids:
            if sid in seen:
                dupes.add(sid)
            seen.add(sid)
        if dupes:
            raise SupportTransformError(
                "degenerate_source",
                f"duplicate stable ids in {layer_name} layer: "
                f"{sorted(dupes)[:8]}",
                correction_hint="stable id 取 id/name/code 属性；请先保证层内唯一",
            )
    src_areas = _layer_area_m2(src, src_ids)
    tgt_areas = _layer_area_m2(tgt, tgt_ids)
    for sid, area in src_areas.items():
        if area <= tolerance_m2:
            raise SupportTransformError(
                "degenerate_source",
                f"source {sid} has degenerate area {area} m2; its value "
                "cannot be areally interpolated",
                correction_hint="零面积源不可携带可加总量 —— 请先清理几何",
            )

    src_geoms = src.geometry.to_numpy()
    tgt_geoms = tgt.geometry.to_numpy()

    # ── 目标真分区预检（两两相交面积 > tolerance_m2 → overlap_target）──────
    _check_target_partition(tgt, tgt_geoms, tgt_ids, tolerance_m2)

    # ── 稀疏候选（分块计数 → cap_exceeded 先拒绝）→ 确定性排序 ────────────
    candidate = _bbox_candidate_pairs(tgt.sindex, src_geoms)
    ordered = _deterministic_pair_order(candidate)
    n_pairs = int(ordered.shape[1])

    rows: List[CrosswalkRow] = []
    dropped_degenerate = 0
    for chunk_start in range(0, n_pairs, _INTERSECTION_CHUNK):
        chunk = ordered[:, chunk_start:chunk_start + _INTERSECTION_CHUNK]
        s_pos = chunk[0]
        t_pos = chunk[1]
        inter = shapely.intersection(src_geoms[s_pos], tgt_geoms[t_pos])
        empty = shapely.is_empty(inter)
        areas = shapely.area(inter)
        for k in range(len(areas)):
            if empty[k]:
                continue  # bbox 假候选（无任何交叠）：静默跳过
            a = float(areas[k])
            if a <= tolerance_m2:
                dropped_degenerate += 1  # 边界/点接触：丢弃+计数（不静默）
                continue
            sp = int(s_pos[k])
            tp = int(t_pos[k])
            sid = src_ids[sp]
            rows.append(CrosswalkRow(
                source_id=sid,
                target_id=tgt_ids[tp],
                weight=a / src_areas[sid],
                intersection_area_m2=a,
            ))

    if not rows:
        raise SupportTransformError(
            "no_overlap",
            "no source intersects any target",
            correction_hint="两层范围无交叠 —— 检查坐标/支撑是否指同一区域",
        )

    # 行序：源输入序（src_ids 顺序），源内 target_id 升序
    src_order = {sid: pos for pos, sid in enumerate(src_ids)}
    rows.sort(key=lambda r: (src_order[r.source_id], r.target_id))

    return CrosswalkTable(
        rows=rows,
        source_ids=src_ids,
        target_ids=tgt_ids,
        source_areas_m2=src_areas,
        target_areas_m2=tgt_areas,
        area_crs=src_crs,
        tolerance_m2=tolerance_m2,
        source_fingerprint=layer_fingerprint("source:", src_ids, src_geoms),
        target_fingerprint=layer_fingerprint("target:", tgt_ids, tgt_geoms),
        dropped_degenerate_pairs=dropped_degenerate,
        dropped_invalid_source=src_dropped,
        dropped_invalid_target=tgt_dropped,
    )


def _check_target_partition(
    tgt: gpd.GeoDataFrame,
    tgt_geoms: Any,
    tgt_ids: List[str],
    tolerance_m2: float,
) -> None:
    """目标层真分区校验：任一两两相交面积 > tolerance_m2 → overlap_target。

    边界接触（面积≈0 的线/点相交）不算重叠 —— 分区格网共享边是合法输入。
    bbox 候选分块计数共享 5M 硬上限（先拒绝不 OOM）。
    """
    candidate = _bbox_candidate_pairs(tgt.sindex, tgt_geoms)
    if candidate.ndim != 2 or candidate.shape[1] == 0:
        return
    left = candidate[0]
    right = candidate[1]
    keep = left < right  # 无序对去重（自对 i==j 一并剔除）
    left = left[keep]
    right = right[keep]
    if len(left) == 0:
        return
    for chunk_start in range(0, len(left), _INTERSECTION_CHUNK):
        sl = slice(chunk_start, chunk_start + _INTERSECTION_CHUNK)
        inter = shapely.intersection(tgt_geoms[left[sl]], tgt_geoms[right[sl]])
        areas = shapely.area(inter)
        over = areas > tolerance_m2
        if bool(over.any()):
            first = int(over.argmax())
            a = int(left[sl][first])
            b = int(right[sl][first])
            raise SupportTransformError(
                "overlap_target",
                f"target layer is not a partition: {tgt_ids[a]} × {tgt_ids[b]} "
                f"overlap by {float(areas[first])} m2",
                correction_hint="目标支撑面必须互斥真分区；重叠层请先融合/拆分",
            )


# ── 值提取 ════════════════════════════════════════════════════════════════


def extract_source_values(
    gdf: gpd.GeoDataFrame,
    value_field: str,
    *,
    allow_negative: bool = False,
) -> Tuple[Dict[str, float], List[str], Dict[str, int]]:
    """从源层提取 {stable_id: value}（NaN/非数值→missing 披露，不编造 0）。

    返回 (values, missing_ids, disclosures)：
    - 缺字段 → missing_field（typed 拒绝，附可用字段提示）；
    - NaN / 不可解析值 → 归 missing（id 保序进 missing_ids）；
    - inf / -inf → non_finite_value 拒绝（调用方不可静默放行）；
    - 负值且 not allow_negative → negative_not_allowed 拒绝；允许时保号
      且 negative_values 计数披露。
    """
    if not value_field:
        raise SupportTransformError(
            "missing_field", "value_field is required",
            correction_hint="显式指定源统计面的总量字段名（如 population）")
    if value_field not in gdf.columns:
        available = [c for c in gdf.columns if c != "geometry"][:12]
        raise SupportTransformError(
            "missing_field",
            f"source layer is missing value field '{value_field}'",
            correction_hint=f"源面可用的数值字段: {available}")
    ids = stable_layer_ids(gdf)
    raw_values = gdf[value_field].tolist()
    values: Dict[str, float] = {}
    missing: List[str] = []
    disclosures = {"negative_values": 0, "missing_values": 0}
    for sid, raw in zip(ids, raw_values, strict=True):
        try:
            v = float(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            missing.append(sid)
            disclosures["missing_values"] += 1
            continue
        if math.isnan(v):
            missing.append(sid)
            disclosures["missing_values"] += 1
            continue
        if not math.isfinite(v):
            raise SupportTransformError(
                "non_finite_value",
                f"source {sid} has non-finite value {v!r} for '{value_field}'",
                correction_hint="NaN 请先归 missing（省略该源键）；inf 不接受")
        if v < 0.0 and not allow_negative:
            raise SupportTransformError(
                "negative_not_allowed",
                f"source {sid} has negative value {v!r} for '{value_field}'",
                correction_hint="负总量无面积权重语义；确认语义后显式 allow_negative=True")
        if v < 0.0:
            disclosures["negative_values"] += 1
        values[sid] = v
    return values, missing, disclosures


# ── 分配（apply）═══════════════════════════════════════════════════════════


def apply_crosswalk(
    table: CrosswalkTable,
    source_values: Dict[str, float],
    *,
    rounding: str = "none",
    allow_negative: bool = False,
    conservation_rtol: float = 1e-9,
) -> AllocationResult:
    """把源值按交叉表权重分配到目标面（目标聚合 + 源级残差账本）。

    语义（每条都有测试钉住）：
    - 只接受 table.source_ids 内的键；缺键源 → missing_value_sources（其
      面积仍算覆盖，不分配不编造）；多余键 → KeyError；
    - NaN/inf 显式值 → non_finite_value 拒绝（调用方先把 NaN 归 missing）；
    - 负值且 not allow_negative → negative_not_allowed；允许时按权重保号
      分配（负总量合法穿传，不钳制不截断）；
    - 无行源 → 全额 residual，method 记 no_target_coverage；
    - 逐目标：各源贡献收集后 math.fsum 一次性求和（fsum 精确可交换 →
      重排输入逐位一致）；逐源 residual = value − fsum(allocated)；
    - rounding="largest_remainder"：仅全部值为整数时允许（否则 ValueError）；
      逐源把 floor 后的余数按小数部分降序、并列按 target_id 升序分给前
      k 个目标；逐源总和严格 = 原整数；输出是**报告用舍入**（float 估计
      仍在 target_values，不冒充观测）；
    - 守恒恒等式 Σtarget_values + Σsource_residual = Σsource_values
      （fsum 构造下浮点内严格成立）。
    """
    if rounding not in ("none", "largest_remainder"):
        raise ValueError(
            f"rounding must be 'none' or 'largest_remainder', got {rounding!r}")
    if conservation_rtol <= 0.0:
        raise ValueError("conservation_rtol must be positive")
    known = set(table.source_ids)
    for key in source_values:
        if key not in known:
            raise KeyError(
                f"source_values key {key!r} is not a source id of the crosswalk")
    parsed: Dict[str, float] = {}
    for key, raw in source_values.items():
        if isinstance(raw, bool):
            raise SupportTransformError(
                "non_finite_value",
                f"source {key} value is a boolean, not a quantity",
                correction_hint="source_values 必须是 {stable_id: float}")
        try:
            v = float(raw)
        except (TypeError, ValueError) as exc:
            raise SupportTransformError(
                "non_finite_value",
                f"source {key} value {raw!r} is not a real number",
                correction_hint="source_values 必须是 {stable_id: float}") from exc
        if not math.isfinite(v):
            raise SupportTransformError(
                "non_finite_value",
                f"source {key} value is not finite ({v!r})",
                correction_hint="NaN 请先归 missing（省略该源键）；inf 不接受")
        if v < 0.0 and not allow_negative:
            raise SupportTransformError(
                "negative_not_allowed",
                f"source {key} value is negative ({v!r}) and allow_negative is False",
                correction_hint="确认负总量语义后显式 allow_negative=True")
        if rounding == "largest_remainder" and not float(v).is_integer():
            raise ValueError(
                "largest_remainder requires integer-valued inputs; "
                f"source {key} value {v!r} is not an integer")
        parsed[key] = v

    target_contribs: Dict[str, List[float]] = {tid: [] for tid in table.target_ids}
    rounded_values: Optional[Dict[str, int]] = (
        {tid: 0 for tid in table.target_ids}
        if rounding == "largest_remainder" else None)
    source_allocated: Dict[str, float] = {}
    source_residual: Dict[str, float] = {}
    source_covered: Dict[str, float] = {}
    source_methods: Dict[str, str] = {}
    missing_sources: List[str] = []
    max_abs_err = 0.0
    max_rel_err = 0.0

    for sid in table.source_ids:
        rows = table.rows_for_source(sid)
        source_covered[sid] = math.fsum(r.intersection_area_m2 for r in rows)
        if sid not in parsed:
            # 缺键源：面积仍算覆盖；不分配、不编造残差（missing 是「未知」
            # —— 记 0/0 并披露，排除在守恒断言之外）
            missing_sources.append(sid)
            source_allocated[sid] = 0.0
            source_residual[sid] = 0.0
            source_methods[sid] = _SRC_METHOD_MISSING
            continue
        value = parsed[sid]
        if not rows:
            # 无行源：全额残差（值不丢），method 诚实标签
            source_allocated[sid] = 0.0
            source_residual[sid] = value
            source_methods[sid] = _SRC_METHOD_NO_TARGET
            max_abs_err = max(max_abs_err, abs(0.0 + value - value))
            continue
        contribs = [value * r.weight for r in rows]
        allocated = math.fsum(contribs)
        residual = value - allocated
        source_allocated[sid] = allocated
        source_residual[sid] = residual
        source_methods[sid] = _SRC_METHOD_AREA
        err = abs(allocated + residual - value)
        max_abs_err = max(max_abs_err, err)
        if value != 0.0:
            max_rel_err = max(max_rel_err, err / abs(value))
        for r, c in zip(rows, contribs, strict=True):
            target_contribs[r.target_id].append(c)
        if rounded_values is not None:
            for tid, piece in _largest_remainder_rows(value, rows, contribs):
                rounded_values[tid] += piece

    target_values = {tid: math.fsum(target_contribs[tid])
                     for tid in table.target_ids}

    target_coverage: Dict[str, float] = {}
    target_methods: Dict[str, str] = {}
    for tid in table.target_ids:
        area = table.target_areas_m2.get(tid, 0.0)
        covered = math.fsum(
            r.intersection_area_m2 for r in table.rows_for_target(tid))
        target_coverage[tid] = (covered / area) if area > 0.0 else 0.0
        target_methods[tid] = (
            _METHOD_AREA if covered > 0.0 else _METHOD_NO_SOURCE_COVERAGE)

    mass_conserving = all(
        abs(source_allocated[sid] + source_residual[sid] - parsed[sid])
        <= max(1e-6, conservation_rtol * abs(parsed[sid]))
        for sid in parsed)
    return AllocationResult(
        target_values=target_values,
        target_values_rounded=rounded_values,
        source_allocated=source_allocated,
        source_residual=source_residual,
        source_covered_area_m2=source_covered,
        target_coverage=target_coverage,
        target_methods=target_methods,
        source_methods=source_methods,
        missing_value_sources=missing_sources,
        mass_conserving=mass_conserving,
        conservation_max_abs_error=max_abs_err,
        conservation_rel_error=max_rel_err,
    )


def _largest_remainder_rows(
    value: float,
    rows: Sequence[CrosswalkRow],
    contribs: Sequence[float],
) -> List[Tuple[str, int]]:
    """逐源最大余数法：floors + 余数降序（并列 target_id 升序）补差。

    数学事实：floor 逐项 ≤ 逐项 → Σfloor ≤ Σcontribs；deficit = int(value)
    − Σfloor ∈ [0, n]（fsum 权重近精确；浮点极端偏差由 clamp 与
    mass_conserving 恒等式兜底）。并列按 target_id 升序决胜。
    """
    floors = [math.floor(c) for c in contribs]
    base = sum(floors)  # 纯整数和（精确）
    deficit = int(value) - base
    deficit = max(0, min(len(rows), deficit))
    remainders = [c - f for c, f in zip(contribs, floors, strict=True)]
    order = sorted(range(len(rows)),
                   key=lambda i: (-remainders[i], rows[i].target_id))
    bumped = set(order[:deficit])
    return [
        (row.target_id, floors[i] + (1 if i in bumped else 0))
        for i, row in enumerate(rows)
    ]


# ── FC 级入口（transform_extensive_field）══════════════════════════════════


def transform_extensive_field(
    source_fc: dict | str,
    target_fc: dict | str,
    value_field: str,
    *,
    rounding: str = "none",
    allow_negative: bool = False,
    tolerance_m2: float = 1e-6,
    output_crs: str | None = "EPSG:4326",
) -> GeoAnalysisResult:
    """面→面 extensive/count 字段转换：解析 → 交叉表 → 分配 → 目标面 FC。

    - 解析复用 :func:`to_utm_gdf`（EPSG:4326 等地理帧自动投影到 UTM ——
      投影后的米制帧才进内核并再次过 CRS/范围门）；
    - 产出**目标面 FeatureCollection**：每目标 properties 携带
      ``{target_id, value_field, value_field_coverage, value_field_method}``
      （rounding=largest_remainder 时另有 ``value_field_rounded``）；
    - metadata 块披露 schema/kernel 版本、area_crs、容差、守恒误差、残差
      总量、missing/degenerate 计数、源/目标 fingerprint、输入 ref 版本透传；
    - ``evidence`` 复用 :func:`build_quality_evidence`；
    - success=False 时 ``error_type`` = SupportTransformError.code，
      ``correction_hint`` 透传。

    语义红线：本入口只做 extensive/count（可加总量）。率/均值不可直接
    转换 —— 率 = 分子、分母各自 apply 后再逐目标相除（服务层编排：
    app/services/support_transform/execute.py；零/负分母 → None）。
    """
    try:
        return _transform_extensive(
            source_fc, target_fc, value_field,
            rounding=rounding,
            allow_negative=allow_negative,
            tolerance_m2=tolerance_m2,
            output_crs=output_crs,
        )
    except SupportTransformError as exc:
        return GeoAnalysisResult(
            success=False, data=None, summary=exc.message,
            error_type=exc.code, correction_hint=exc.correction_hint or None,
        )
    except Exception as exc:  # noqa: BLE001 — 有界披露失败（不静默崩溃）
        logger.error("[support_transform] failed: %s", exc, exc_info=True)
        return GeoAnalysisResult(
            success=False, data=None,
            summary=f"support transform failed: {exc}",
            error_type=type(exc).__name__,
        )


def _parse_fc(geojson: Any, layer: str) -> Tuple[gpd.GeoDataFrame, str]:
    """GeoJSON（dict/str）→ UTM GeoDataFrame（复用权威解析）。"""
    gdf, crs = to_utm_gdf(geojson)
    if gdf is None or gdf.empty:
        raise SupportTransformError(
            "invalid_geometry",
            f"invalid {layer} FeatureCollection (empty or unparseable)",
            correction_hint=f"{layer} 层需要非空 Polygon/MultiPolygon "
                            "FeatureCollection",
        )
    return gdf, str(crs)


def _transform_extensive(
    source_fc: Any,
    target_fc: Any,
    value_field: str,
    *,
    rounding: str,
    allow_negative: bool,
    tolerance_m2: float,
    output_crs: str | None,
) -> GeoAnalysisResult:
    src, src_crs = _parse_fc(source_fc, "source")
    tgt, tgt_crs = _parse_fc(target_fc, "target")
    frame_note = ""
    if tgt_crs != src_crs:
        tgt = tgt.to_crs(src_crs)
        frame_note = "target reprojected onto source frame"

    # 清洗先行：值提取与交叉表用同一工作集（丢面的值不冒充在场 —— 计数
    # 披露 + 非零值丢失单独计数，绝不静默）。
    src_clean, src_dropped = _clean_areal_layer(src, "source")
    tgt_clean, tgt_dropped = _clean_areal_layer(tgt, "target")
    if src_clean.empty:
        raise SupportTransformError(
            "invalid_geometry",
            "no usable source polygons after geometry cleaning",
            correction_hint=f"输入 {len(src)} 个源几何全部不可用")
    if tgt_clean.empty:
        raise SupportTransformError(
            "empty_target",
            "no usable target polygons after geometry cleaning",
            correction_hint=f"输入 {len(tgt)} 个目标几何全部不可用")

    values, _missing_ids, _disc = extract_source_values(
        src_clean, value_field, allow_negative=allow_negative)
    dropped_with_value = _count_dropped_with_value(
        src, src_clean, value_field, allow_negative=allow_negative)

    table = build_area_crosswalk(
        src_clean, tgt_clean, tolerance_m2=tolerance_m2)
    alloc = apply_crosswalk(
        table, values, rounding=rounding, allow_negative=allow_negative)

    # 目标特征按 target_id 升序输出（确定性、重排输入不变）
    geom_by_id = dict(zip(stable_layer_ids(tgt_clean),
                          tgt_clean.geometry.tolist(), strict=True))
    features: List[Dict[str, Any]] = []
    for tid in sorted(table.target_ids):
        props: Dict[str, Any] = {
            "target_id": tid,
            value_field: alloc.target_values[tid],
            f"{value_field}_coverage": round(alloc.target_coverage[tid], 9),
            f"{value_field}_method": alloc.target_methods[tid],
        }
        if alloc.target_values_rounded is not None:
            props[f"{value_field}_rounded"] = int(
                alloc.target_values_rounded[tid])
        features.append({
            "type": "Feature",
            "id": tid,
            "geometry": geom_by_id[tid].__geo_interface__,
            "properties": props,
        })

    out_crs = table.area_crs
    if output_crs and out_crs != str(output_crs):
        gdf_out = gpd.GeoDataFrame.from_features(
            features, crs=out_crs).to_crs(str(output_crs))
        features = [
            {**f, "geometry": g.__geo_interface__}
            for f, g in zip(features, gdf_out.geometry, strict=True)
        ]
        out_crs = str(output_crs)

    residual_total = math.fsum(alloc.source_residual.values())
    metadata: Dict[str, Any] = {
        "support_transform": True,
        "schema_version": SUPPORT_TRANSFORM_SCHEMA_VERSION,
        "kernel_version": KERNEL_VERSION,
        "value_field": value_field,
        "method": "area_weighted",
        "estimate": True,   # 估计值标签：area-weighted areal interpolation
        "rounding": rounding,
        "area_crs": table.area_crs,
        "output_crs": out_crs,
        "tolerance_m2": tolerance_m2,
        "sources": len(table.source_ids),
        "targets": len(table.target_ids),
        "crosswalk_rows": len(table.rows),
        "conservation_max_abs_error": alloc.conservation_max_abs_error,
        "conservation_rel_error": alloc.conservation_rel_error,
        "mass_conserving": alloc.mass_conserving,
        "source_total": math.fsum(values.values()),
        "allocated_total": math.fsum(alloc.source_allocated.values()),
        "residual_total": residual_total,
        "missing_value_count": len(alloc.missing_value_sources),
        "missing_value_sources":
            alloc.missing_value_sources[:_DISCLOSURE_LIST_CAP],
        "dropped_degenerate_pairs": table.dropped_degenerate_pairs,
        "dropped_invalid_source": src_dropped,
        "dropped_invalid_target": tgt_dropped,
        "dropped_with_value_count": dropped_with_value,
        "source_fingerprint": table.source_fingerprint,
        "target_fingerprint": table.target_fingerprint,
        "note": "extensive/count 总量的面积权重再分配；率=分子分母分别转换后"
                "再除（服务层编排），内核不做率/均值",
        "rate_policy": "numerator/denominator transformed separately at "
                       "service layer; zero or negative denominator -> None",
    }
    if frame_note:
        metadata["frame_note"] = frame_note
    _passthrough_input_version(source_fc, "source", metadata)
    _passthrough_input_version(target_fc, "target", metadata)

    fc: Dict[str, Any] = {
        "type": "FeatureCollection",
        "features": features,
        "metadata": metadata,
    }
    return GeoAnalysisResult(
        success=True,
        data=fc,
        summary=(
            f"Support transform: {len(table.source_ids)} sources → "
            f"{len(table.target_ids)} targets via {len(table.rows)} area-weight "
            f"rows ({table.area_crs}; mass_conserving={alloc.mass_conserving})."
        ),
        evidence=build_quality_evidence(
            input_count=len(table.source_ids),
            output_count=len(table.target_ids),
            working_crs=table.area_crs,
            dropped_invalid=src_dropped + tgt_dropped,
            empty_count=sum(
                1 for m in alloc.target_methods.values()
                if m == _METHOD_NO_SOURCE_COVERAGE),
            extra={
                "method": "area_weighted",
                "mass_conserving": alloc.mass_conserving,
                "missing_value_count": len(alloc.missing_value_sources),
                "dropped_degenerate_pairs": table.dropped_degenerate_pairs,
                "conservation_max_abs_error": alloc.conservation_max_abs_error,
                "crosswalk_rows": len(table.rows),
            },
        ),
    )


def _count_dropped_with_value(
    raw_src: gpd.GeoDataFrame,
    clean_src: gpd.GeoDataFrame,
    value_field: str,
    *,
    allow_negative: bool,
) -> int:
    """清洗中被丢弃、但携带着非零有限值的源面数（质量丢失的诚实披露）。

    提取政策与主路径一致：inf/负值（未允许）在此同样 typed 拒绝 ——
    拒绝优先于披露（不做「丢了几何就豁免值政策」的暗推）。
    """
    if value_field not in raw_src.columns:
        return 0
    raw_values, _missing, _disc = extract_source_values(
        raw_src, value_field, allow_negative=allow_negative)
    kept = set(stable_layer_ids(clean_src))
    dropped_ids = [sid for sid in stable_layer_ids(raw_src) if sid not in kept]
    return sum(
        1 for sid in dropped_ids
        if sid in raw_values and raw_values[sid] != 0.0)


def _passthrough_input_version(fc: Any, layer: str, metadata: Dict[str, Any]) -> None:
    """输入 FC metadata 的 ref/version 透传（lineage 可复算的最小锚点）。"""
    if not isinstance(fc, dict):
        return
    meta = fc.get("metadata")
    if not isinstance(meta, dict):
        return
    for key in ("version", "ref", "content_revision"):
        if key in meta and meta[key] is not None:
            metadata[f"input_{layer}_{key}"] = str(meta[key])[:128]
