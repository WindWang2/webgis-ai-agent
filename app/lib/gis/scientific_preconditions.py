"""Scientific Preconditions —— 可复用科学前置条件库 + 判定引擎（VNext §11）。

设计：

- 每个前置条件是一个**命名谓词**，吃 resolver profile 里的有界事实
  （featureCount/geometryTypes/crs/crsClass/temporalObservationCount/
  bandCount/bandSemantics/numericFields/hasTimeField/valueVariance...），
  输出五值判定：
      PASS / PASS_WITH_WARNINGS / REQUIRES_TRANSFORM /
      INSUFFICIENT_DATA / INVALID_METHOD
- 事实缺失 → PASS（未知 ≠ 不满足；resolver 既有哲学）。事实存在且违反
  才判罚 —— 这样画像粗（descriptor 派生）的调用方零成本兼容；
- 支持参数化 id（``min_temporal_observations:8``）；
- descriptor 声明 ``scientific_preconditions=["..."]``，resolver 执行门，
  实现/工具侧同 id 复用（运行时防线用 scientific_errors 抛错）。

不在此层做的事：不加载 FeatureCollection、不算实际方差（除非画像携带
``valueVariance`` 事实）、不查网络连通性（那是 engine 运行时事实）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from app.lib.gis.crs_safety import classify_crs, recommend_metric_crs

PreconditionVerdict = str  # PASS | PASS_WITH_WARNINGS | REQUIRES_TRANSFORM | INSUFFICIENT_DATA | INVALID_METHOD

_MAX_MSG = 160


@dataclass
class PreconditionResult:
    precondition_id: str
    verdict: PreconditionVerdict
    message: str = ""
    transform_hint: str = ""
    facts_used: Dict[str, object] = field(default_factory=dict)
    # G02：显式 deferred 标志 —— verdict=PASS 且本标志为 True 表示
    # 「通过是因为事实缺席（未知 ≠ 满足）」，而非证据支持的方法学通过。
    # 显式字段而非 facts_used 启发式：temporal_field_required 等 checker
    # 的 fact-backed PASS 不带 facts_used，启发式必错。五值 verdict 语义
    # 与候选资格完全不变（deferred-PASS 仍是 PASS）；差异只进入
    # not_evaluated 披露面与最终制品的科学 evidence 对账。
    deferred: bool = False

    def __post_init__(self) -> None:
        self.message = self.message[:_MAX_MSG]


#: PASS 判决的证据态词表（G02）：proven_pass = 事实在场且满足；
#: unknown_deferred = 事实缺席（诚实降级，最终制品须以 not_evaluated 披露）。
PRECONDITION_EVIDENCE_STATES = ("proven_pass", "unknown_deferred")


def pass_evidence_state(result: PreconditionResult) -> str:
    """PASS 判决的证据态分类（非 PASS 返回空串）。

    unknown ≠ pass 的单一语义出口：resolver 保持 deferred-PASS 的候选
    资格（兼容承诺），但 evidence/制品层据此区分「证明通过」与
    「未评估通过」—— 后者在 final gate 前必须以 not_evaluated 披露。
    """
    if result.verdict != "PASS":
        return ""
    return "unknown_deferred" if result.deferred else "proven_pass"


# ── 事实读取助手（缺省安全）──────────────────────────────────────────
def _fact(profile: Dict[str, object], key: str, *types: type) -> Optional[Any]:
    v = (profile or {}).get(key)
    if v is None:
        return None
    if types and not isinstance(v, types):
        return None
    return v


def _int_fact(profile: Dict[str, object], key: str) -> Optional[int]:
    v = _fact(profile, key, int, float)
    if v is None or isinstance(v, bool):
        return None
    return int(v)


def _fields_known(profile: Dict[str, object]) -> bool:
    return bool(isinstance((profile or {}).get("fields"), dict)
                and (profile or {}).get("fields"))


def _numeric_fields(profile: Dict[str, object]) -> List[str]:
    v = _fact(profile, "numericFields", list)
    return [str(x) for x in v] if v else []


# ── 前置条件实现 ─────────────────────────────────────────────────────
def _check_numeric_field_required(profile: Dict[str, object]) -> PreconditionResult:
    rid = "numeric_field_required"
    if not _fields_known(profile):
        return PreconditionResult(rid, "PASS", "fields unknown — deferred", deferred=True)
    # V4（ADR-0104 #4）：键缺席 = 证据缺席 ≠ 证据证明违反 —— deferred。
    # 此前「fields 已知但 numericFields 键不在」直接 INSUFFICIENT_DATA，
    # 而该键在 descriptor 派生画像上从无生产方 → 结构性 false-reject。
    # 修复后只有**在场且为空**的清单（权威口径，见
    # DatasetProfile.to_resolver_profile 的权威规则）才构成真缺席拒绝。
    if "numericFields" not in (profile or {}):
        return PreconditionResult(rid, "PASS", "numeric fields unknown — deferred", deferred=True)
    numeric = _numeric_fields(profile)
    if numeric:
        return PreconditionResult(rid, "PASS", facts_used={"numericFields": len(numeric)})
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA",
        "画像字段已知但无数值字段 —— 本方法需要至少一个数值属性")


def _check_nonzero_variance(profile: Dict[str, object]) -> PreconditionResult:
    rid = "nonzero_variance_required"
    var = _fact(profile, "valueVariance", int, float)
    if var is None:
        return PreconditionResult(rid, "PASS", "variance unknown — deferred", deferred=True)
    if float(var) > 0.0:
        return PreconditionResult(rid, "PASS", facts_used={"valueVariance": float(var)})
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA",
        "数值字段方差为 0（常量场）—— 统计量无意义",
        facts_used={"valueVariance": float(var)})


def _check_projected_crs(profile: Dict[str, object]) -> PreconditionResult:
    rid = "projected_crs_required"
    crs = _fact(profile, "crs", str)
    if not crs:
        return PreconditionResult(rid, "PASS", "crs unknown — deferred", deferred=True)
    data_class = classify_crs(crs)
    if data_class == "unknown":
        return PreconditionResult(rid, "PASS_WITH_WARNINGS", "CRS is unparseable; metric suitability is unknown", deferred=True)
    if data_class == "projected_local_metric":
        return PreconditionResult(rid, "PASS", facts_used={"crsClass": data_class})
    bbox = _fact(profile, "bbox", list) or None
    hint = recommend_metric_crs(bbox, crs)
    return PreconditionResult(
        rid, "REQUIRES_TRANSFORM",
        f"CRS {crs} 为地理坐标（度）—— 距离/面积方法需先投影",
        transform_hint=f"reproject to metric CRS ({hint})" if hint else "reproject to metric CRS",
        facts_used={"crsClass": data_class})


def _check_local_metric_crs(profile: Dict[str, object]) -> PreconditionResult:
    rid = "local_metric_crs_required"
    crs = _fact(profile, "crs", str)
    if not crs:
        return PreconditionResult(rid, "PASS", "crs unknown — deferred", deferred=True)
    data_class = classify_crs(crs)
    if data_class == "unknown":
        return PreconditionResult(rid, "PASS_WITH_WARNINGS", "CRS is unparseable; metric suitability is unknown", deferred=True)
    if data_class == "projected_local_metric":
        return PreconditionResult(rid, "PASS", facts_used={"crsClass": data_class})
    bbox = _fact(profile, "bbox", list) or None
    hint = recommend_metric_crs(bbox, crs)
    if data_class == "projected":
        return PreconditionResult(
            rid, "REQUIRES_TRANSFORM",
            f"CRS {crs} 是投影但非局部度量（如 Web Mercator 尺度失真）",
            transform_hint=f"reproject to {hint or 'local metric CRS (UTM)'}",
            facts_used={"crsClass": data_class})
    return PreconditionResult(
        rid, "REQUIRES_TRANSFORM",
        f"CRS {crs} 为地理坐标（度）—— 需局部度量投影",
        transform_hint=f"reproject to metric CRS ({hint})" if hint else "reproject to metric CRS",
        facts_used={"crsClass": data_class})


def _check_temporal_field_required(profile: Dict[str, object]) -> PreconditionResult:
    rid = "temporal_field_required"
    has_time = _fact(profile, "hasTimeField", bool)
    if has_time is None:
        return PreconditionResult(rid, "PASS", "time field status unknown — deferred", deferred=True)
    if has_time:
        return PreconditionResult(rid, "PASS")
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA", "数据无时间字段 —— 时序方法不适用")


def _check_min_temporal_observations(n_min: int, profile: Dict[str, object]) -> PreconditionResult:
    rid = f"min_temporal_observations:{n_min}"
    count = _int_fact(profile, "temporalObservationCount")
    if count is None:
        return PreconditionResult(rid, "PASS", "observation count unknown — deferred", deferred=True)
    if count >= n_min:
        return PreconditionResult(rid, "PASS", facts_used={"temporalObservationCount": count})
    if count >= max(2, n_min // 2):
        return PreconditionResult(
            rid, "PASS_WITH_WARNINGS",
            f"时序观测数 {count} < 建议 {n_min} —— 趋势推断证据不足，只能描述性解读",
            facts_used={"temporalObservationCount": count})
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA",
        f"时序观测数 {count} 过少（< {max(2, n_min // 2)}）—— 不能做趋势声明",
        facts_used={"temporalObservationCount": count})


def _make_min_temporal(n_min: int) -> Callable[[Dict[str, object]], PreconditionResult]:
    def _check(profile: Dict[str, object]) -> PreconditionResult:
        return _check_min_temporal_observations(n_min, profile)
    return _check


def _check_raster_band_required(n_bands: int, profile: Dict[str, object]) -> PreconditionResult:
    rid = f"raster_band_required:{n_bands}"
    count = _int_fact(profile, "bandCount")
    if count is None:
        return PreconditionResult(rid, "PASS", "band count unknown — deferred", deferred=True)
    if count >= n_bands:
        return PreconditionResult(rid, "PASS", facts_used={"bandCount": count})
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA",
        f"栅格波段数 {count} < 所需 {n_bands}",
        facts_used={"bandCount": count})


def _make_raster_band(n_bands: int) -> Callable[[Dict[str, object]], PreconditionResult]:
    def _check(profile: Dict[str, object]) -> PreconditionResult:
        return _check_raster_band_required(n_bands, profile)
    return _check


def _check_band_semantics_required(profile: Dict[str, object]) -> PreconditionResult:
    rid = "band_semantics_required"
    roles = _fact(profile, "bandSemantics", list)
    if roles is None:
        return PreconditionResult(rid, "PASS", "band semantics unknown — deferred", deferred=True)
    if [r for r in roles if str(r)]:
        return PreconditionResult(rid, "PASS", facts_used={"bandSemantics": len(roles)})
    return PreconditionResult(
        rid, "REQUIRES_TRANSFORM",
        "波段语义角色未标注 —— 需显式 band_map 映射（拒绝按位置猜测）",
        transform_hint="declare band_map roles (red/nir/...)")


def _check_point_support_required(profile: Dict[str, object]) -> PreconditionResult:
    rid = "point_support_required"
    types = _fact(profile, "geometryTypes", list)
    if not types:
        return PreconditionResult(rid, "PASS", "geometry unknown — deferred", deferred=True)
    families = {str(t) for t in types}
    if families <= {"Point", "MultiPoint"}:
        return PreconditionResult(rid, "PASS", facts_used={"geometryTypes": sorted(families)})
    if families & {"Point", "MultiPoint"}:
        return PreconditionResult(rid, "PASS_WITH_WARNINGS", "mixed point/non-point geometry support; restrict inputs to points", facts_used={"geometryTypes": sorted(families)})
    return PreconditionResult(
        rid, "INVALID_METHOD",
        f"几何族 {sorted(families)} 不是点支撑 —— 方法需要点过程支撑")


def _check_positive_weights_required(profile: Dict[str, object]) -> PreconditionResult:
    rid = "positive_weights_required"
    has_negative = _fact(profile, "hasNegativeWeights", bool)
    if has_negative is None:
        return PreconditionResult(rid, "PASS", "weight signs unknown — deferred", deferred=True)
    if not has_negative:
        return PreconditionResult(rid, "PASS")
    return PreconditionResult(
        rid, "INVALID_METHOD", "权重含负值 —— 该方法要求非负权重")


def _check_grid_identity_match(profile: Dict[str, object]) -> PreconditionResult:
    """grid_identity_match —— 光学/SAR 跨模态对齐的网格恒等前置。

    画像携带 grid 事实（crs/width/height/transform 任一）时核查双模态
    网格键一致性；事实缺席 = deferred（不在证据缺席时虚构结论）。
    """
    rid = "grid_identity_match"
    grid = profile.get("grid") if isinstance(profile.get("grid"), dict) else None
    if not grid:
        return PreconditionResult(rid, "PASS", "grid facts unknown — deferred", deferred=True)
    missing = [k for k in ("crs", "width", "height") if grid.get(k) in (None, "")]
    if missing:
        return PreconditionResult(
            rid, "REQUIRES_TRANSFORM",
            f"网格恒等键缺失: {missing} —— 跨模态对齐要求 crs/width/height/"
            "transform 逐键可核（绝不静默重采样）",
            transform_hint="complete grid identity (crs/width/height/transform)")
    return PreconditionResult(
        rid, "PASS", facts_used={"grid": sorted(k for k in grid)})


def _check_binary_field_required(profile: Dict[str, object]) -> PreconditionResult:
    rid = "binary_field_required"
    if not _fields_known(profile):
        return PreconditionResult(rid, "PASS", "fields unknown — deferred", deferred=True)
    # V4：与 numeric_field_required 同修复 —— binaryFields 键缺席 = 证据
    # 缺席 → deferred；在场且为空（权威口径）才是真缺席拒绝。
    if "binaryFields" not in (profile or {}):
        return PreconditionResult(rid, "PASS", "binary fields unknown — deferred", deferred=True)
    binary = _fact(profile, "binaryFields", list) or []
    if binary:
        return PreconditionResult(rid, "PASS", facts_used={"binaryFields": len(binary)})
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA",
        "画像字段已知但无 0/1 二值字段 —— Join Count 类方法需要二值属性",
        transform_hint="derive a binary field (e.g. above/below threshold)",
    )


def _check_min_numeric_samples(n_min: int, profile: Dict[str, object]) -> PreconditionResult:
    rid = f"min_numeric_samples:{n_min}"
    count = _int_fact(profile, "numericSampleCount")
    if count is None:
        # featureCount 是上界代理（有数值字段时近似成立）
        count = _int_fact(profile, "featureCount")
    if count is None:
        return PreconditionResult(rid, "PASS", "sample count unknown — deferred", deferred=True)
    if count >= n_min:
        return PreconditionResult(rid, "PASS", facts_used={"sampleCount": count})
    if count >= max(2, int(n_min * 0.5)):
        return PreconditionResult(
            rid, "PASS_WITH_WARNINGS",
            f"有效样本 {count} < 建议 {n_min} —— 结果置信度有限",
            facts_used={"sampleCount": count})
    return PreconditionResult(
        rid, "INSUFFICIENT_DATA",
        f"有效样本 {count} < 最低可评估样本 {max(2, int(n_min * 0.5))}"
        f"（方法学下限 {n_min}）",
        facts_used={"sampleCount": count})


def _make_min_numeric(n_min: int) -> Callable[[Dict[str, object]], PreconditionResult]:
    def _check(profile: Dict[str, object]) -> PreconditionResult:
        return _check_min_numeric_samples(n_min, profile)
    return _check


# ── 注册表 ───────────────────────────────────────────────────────────
# 固定 id → checker；参数化 id（prefix:N）由 _resolve_checker 解析。
_PRECONDITIONS: Dict[str, Callable[[Dict[str, object]], PreconditionResult]] = {
    "numeric_field_required": _check_numeric_field_required,
    "nonzero_variance_required": _check_nonzero_variance,
    "projected_crs_required": _check_projected_crs,
    "local_metric_crs_required": _check_local_metric_crs,
    "temporal_field_required": _check_temporal_field_required,
    "min_temporal_observations:4": _make_min_temporal(4),
    "min_temporal_observations:8": _make_min_temporal(8),
    "raster_band_required:1": _make_raster_band(1),
    "raster_band_required:2": _make_raster_band(2),
    "raster_band_required:5": _make_raster_band(5),
    "band_semantics_required": _check_band_semantics_required,
    "point_support_required": _check_point_support_required,
    "positive_weights_required": _check_positive_weights_required,
    "binary_field_required": _check_binary_field_required,
    "grid_identity_match": _check_grid_identity_match,
    "min_numeric_samples:8": _make_min_numeric(8),
    "min_numeric_samples:20": _make_min_numeric(20),
    "min_numeric_samples:30": _make_min_numeric(30),
}

_PARAMETRIC_PREFIXES = {
    "min_temporal_observations": (int, (2, 365)),
    "raster_band_required": (int, (1, 500)),
    "min_numeric_samples": (int, (2, 10_000_000)),
}

PRECONDITION_DESCRIPTIONS: Dict[str, str] = {
    "numeric_field_required": "画像字段已知时，至少一个数值字段",
    "nonzero_variance_required": "数值场方差 > 0（画像携带方差事实时）",
    "projected_crs_required": "CRS 已知时须为投影（度被拒 + 重投影建议）",
    "local_metric_crs_required": "局部度量投影（UTM/极方位；Web Mercator 被拒）",
    "temporal_field_required": "时间字段存在（画像已知时）",
    "min_temporal_observations:N": "时序观测数 ≥ N（软警告带）",
    "raster_band_required:N": "栅格波段数 ≥ N",
    "band_semantics_required": "波段语义角色已标注（拒绝位置猜测）",
    "point_support_required": "几何为点支撑",
    "positive_weights_required": "权重非负（画像已知时）",
    "binary_field_required": "存在 0/1 二值字段（画像已知时；Join Count 类）",
    "min_numeric_samples:N": "有效数值样本 ≥ N（软警告带）",
    "grid_identity_match": "跨模态对齐的网格恒等（crs/width/height/transform 逐键可核；绝不静默重采样）",
}


def _resolve_checker(precondition_id: str) -> Optional[Callable[[Dict[str, object]], PreconditionResult]]:
    if precondition_id in _PRECONDITIONS:
        return _PRECONDITIONS[precondition_id]
    prefix = precondition_id.split(":", 1)[0]
    if prefix in _PARAMETRIC_PREFIXES:
        type_factory, (lo, hi) = _PARAMETRIC_PREFIXES[prefix]
        value_part = precondition_id.split(":", 1)[1] if ":" in precondition_id else ""
        try:
            n = type_factory(value_part)  # type: ignore[call-arg]
        except (TypeError, ValueError):
            return None
        if not (lo <= n <= hi):
            return None
        if prefix == "min_temporal_observations":
            return _make_min_temporal(n)
        if prefix == "raster_band_required":
            return _make_raster_band(n)
        if prefix == "min_numeric_samples":
            return _make_min_numeric(n)
    return None


def precondition_exists(precondition_id: str) -> bool:
    return _resolve_checker(precondition_id) is not None


def evaluate_precondition(
    precondition_id: str, profile: Optional[Dict[str, object]],
) -> PreconditionResult:
    checker = _resolve_checker(precondition_id)
    if checker is None:
        return PreconditionResult(
            precondition_id, "INVALID_METHOD",
            f"unknown precondition id: {precondition_id}")
    return checker(profile or {})


def evaluate_preconditions(
    precondition_ids: List[str], profile: Optional[Dict[str, object]],
) -> List[PreconditionResult]:
    return [evaluate_precondition(pid, profile) for pid in precondition_ids]


def combine_verdicts(results: List[PreconditionResult]) -> PreconditionVerdict:
    """多条件聚合：最严判决胜（INVALID_METHOD > INSUFFICIENT_DATA >
    REQUIRES_TRANSFORM > PASS_WITH_WARNINGS > PASS）。"""
    order = {
        "INVALID_METHOD": 4, "INSUFFICIENT_DATA": 3, "REQUIRES_TRANSFORM": 2,
        "PASS_WITH_WARNINGS": 1, "PASS": 0,
    }
    worst = "PASS"
    for r in results:
        if order.get(r.verdict, 0) > order[worst]:
            worst = r.verdict
    return worst
