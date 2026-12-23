"""Canonical thematic-style contract — the single source of truth for thematic
cartography on both the MapSpec paint path and the legend path.

ADR-0078 supersedes ADR-0007. ADR-0007 deferred a unified cartographic-style
module because MapSpec ``paint`` was headless-only (``applyMapSpecToMap`` had
zero live callers). ADR-0036 replaced that orphan with ``MapSpecRuntime``,
which IS the live map path (``map-panel.tsx`` → ``hudStateToMapSpec`` →
``runtime.reconcile``). The revisit trigger is now satisfied, so the
``legend_spec`` payload — already the cross-boundary wire format and already a
discriminated union on both sides — is promoted from "legend-only" to the
canonical thematic style. Both MapSpec ``paint`` (StyleMethod) and the legend
UI derive from the SAME ``legend_spec``.

This module is a CONTRACT + pure helpers, not a service. It does not merge the
converters (ADR-0017 keeps ``analysis_cartography_converter`` and
``raster_cartography_converter`` as separate renderers) and it does not replace
``CartographyService`` (ADR-0012 keeps it as the classification engine).
Instead it:

  * owns the single classification-result path (delegates the algorithm to
    ``CartographyService.classify`` — never reimplements Jenks/quantile);
  * resolves palette colors through ONE function (fixing the historical
    three-way divergence: midpoint sampling vs verbatim truncation vs raw
    slice);
  * filters NaN/Inf/null ONCE so nulls cannot poison classification;
  * projects ``legend_spec`` → MapSpec ``paint.color`` StyleMethod through ONE
    pure function (``spec_to_paint``), consumed by both the vector converter
    and the semantic checks;
  * normalizes legacy ``legend_spec`` shapes so old payloads keep working.

Contract: ``legend_spec`` is a JSON-serializable discriminated union::

    {
      "type": "graduated" | "continuous" | "categorical" | "divergent",
      "field": str,                       # the data field (always present)
      # graduated:
      "breaks": [number],                 # class boundaries (len >= 2)
      # continuous / divergent:
      "min": number, "max": number,       # value domain
      "center": number,                   # divergent only
      # categorical:
      "categories": [{"key","color","label"}],
      # shared visual encoding:
      "palette": str,                     # palette identity (for traceability)
      "palette_colors": [str],            # resolved hex colors
      "labels": [str],                    # optional per-class labels
      "method": str,                      # optional classification method
      "nodata": {"color": str, "label": str} | null,  # optional no-data rule
      "unit": str | null, "title": str | null,        # optional
    }

Deterministic, framework-agnostic (no React/MapLibre instances, no numpy
beyond what ``CartographyService.classify`` already uses).
"""
from __future__ import annotations
from app.lib.cartography.defaults import (
    DEFAULT_CLASSIFICATION_METHOD,
    DEFAULT_CLASS_COUNT,
    DEFAULT_PALETTE,
)

import logging
import math
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from app.lib.cartography.palettes import (
    COLOR_PALETTES,
    get_color_from_palette,
    resolve_palette_colors,
)

if TYPE_CHECKING:
    from app.lib.cartography.symbology import SymbologyDecision

logger = logging.getLogger(__name__)

# Discriminant values for the canonical thematic-style union.
GRADUATED = "graduated"
CONTINUOUS = "continuous"
CATEGORICAL = "categorical"
DIVERGENT = "divergent"
BIVARIATE = "bivariate"          # V4：双变量色阵（3×3 match on class field）
UNCERTAINTY_OPACITY = "uncertainty_opacity"  # V4：透明度双编码（fill-opacity）
_THEMATIC_MODES = (GRADUATED, CONTINUOUS, CATEGORICAL, DIVERGENT)

#: Default no-data swatch when a thematic style declares no-data handling.
NODATA_DEFAULT: Dict[str, str] = {"color": "#cccccc", "label": "No data"}


# ─── value hygiene ──────────────────────────────────────────────────────────


def is_finite_number(val: Any) -> bool:
    """True for a real numeric value (int/float), excluding bool/NaN/Inf."""
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def finite_numbers(values: Sequence[Any]) -> List[float]:
    """Project a raw property stream to finite floats (NaN/Inf/None/bool/str dropped).

    This is the SINGLE place thematic classification filters bad values, so a
    stray NaN in one column can no longer poison ``np.quantile``/Jenks breaks.
    """
    out: List[float] = []
    for v in values:
        if is_finite_number(v):
            out.append(float(v))
    return out


# ─── palette resolution (single path) ───────────────────────────────────────


def resolve_thematic_colors(
    palette: str,
    k: int,
    breaks: Optional[Sequence[float]] = None,
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
) -> List[str]:
    """Resolve exactly ``k`` thematic colors for a palette, ONE consistent way.

    For graduated classification the colors are sampled at each class midpoint
    (normalized over ``[min_val, max_val]``) — the same scheme
    ``CartographyService.build_thematic_style`` already used. For non-graduated
    use (continuous/divergent ramps) the full resolved palette is returned.

    This collapses the historical divergence where ``build_thematic_style``
    sampled by midpoint, ``h3_binning`` took ``resolve_palette_colors(palette)[:5]``
    verbatim, and ``kde_contours`` sliced ``COLOR_PALETTES['Viridis'][:5]`` —
    three different color sets for the same palette name.
    """
    if k <= 0:
        return []
    if breaks is not None and len(breaks) >= 2 and is_finite_number(min_val) and is_finite_number(max_val):
        val_range = (float(max_val) - float(min_val)) or 1.0  # guard flat domain
        colors: List[str] = []
        for i in range(len(breaks) - 1):
            mid = (float(breaks[i]) + float(breaks[i + 1])) / 2.0
            normalized = (mid - float(min_val)) / val_range
            colors.append(get_color_from_palette(palette, normalized))
        # k 类不得共享同一色：偏态分布的分位断点会让多个窄类的中点落到同一
        # 色阶（相邻类 ΔE00=0，下游只能整条换带）。色带颜色数足够时改按
        # 类序等距取色——仍覆盖整条色带（首类最浅、末类最深）。
        from app.lib.cartography.palettes import canonical_palette_name

        ramp = COLOR_PALETTES.get(canonical_palette_name(palette)) or []
        if len(ramp) >= len(colors) and len(set(colors)) < len(colors):
            colors = [
                ramp[int(i * (len(ramp) - 1) / (len(colors) - 1) + 0.5)]
                for i in range(len(colors))
            ]
        return colors
    # Continuous/divergent ramp: the full resolved palette is the ramp itself.
    return resolve_palette_colors(palette)


# ─── canonical builders ─────────────────────────────────────────────────────


def build_graduated_spec(
    geojson: dict[str, object],
    field: str,
    method: Optional[str] = None,
    k: Optional[int] = None,
    palette: Optional[str] = None,
    *,
    nodata: Optional[Dict[str, str]] = None,
    unit: Optional[str] = None,
    title: Optional[str] = None,
    decision: Optional[SymbologyDecision] = None,
    clip_policy: Optional[str] = None,
    out_of_range_label: str = "超出门限（已截断）",
) -> Optional[dict[str, object]]:
    """Build a graduated ``legend_spec`` from a GeoJSON feature collection.

    Runs the SINGLE classification (``CartographyService.classify``) over the
    finite values of ``field`` and resolves colors through
    ``resolve_thematic_colors``. Returns ``None`` when there is too little
    numeric data to classify (matches the legacy ``build_thematic_style``
    contract so existing callers/tests are unaffected).

    AC-03（ADR-0152）：method/k/palette 缺省（None）时改由
    ``resolve_symbology`` 唯一裁决（不再回落 quantiles/5/YlOrRd 硬编码）；
    调用方已持有 ``decision`` 时直接传入，跳过重复裁决并携带 v2 溯源字段
    （k/palette_id/clip_policy/why）。clip_policy 非空时在分类前应用值域
    策略（clip_p99 截断 / log 空间分级），截断必须以 out_of_range 图例条目
    明示——禁止静默裁剪。
    """
    # E-3（#894）：分类算法已下沉本层（classify.py），不再反向 import
    # services 层的 CartographyService。
    from app.lib.cartography.classify import classify_values
    from app.lib.cartography.symbology import (
        apply_clip,
        symbology_decision_from_values,
    )

    features = (geojson or {}).get("features", []) or []
    # RFC 7946 允许 feature 的 "properties": null —— 键存在时 .get 的
    # 默认 {} 不生效，须 or {} 兜底，否则链式 .get(field) 抛 AttributeError
    raw = ((f.get("properties") or {}).get(field)
           for f in features if isinstance(f, dict))
    values = finite_numbers(raw)
    if len(values) < 2:
        return None

    if decision is None and (method is None or k is None or palette is None):
        # F10（M1 调用点迁移）：无调用方 decision 时语义统一推导定族
        # （signed→diverging 等）；失败保守降级 sequential，不阻断。
        _sem = None
        try:
            from app.lib.cartography.semantic_inputs import derive_semantic_inputs
            _sem = derive_semantic_inputs(str(field), value_samples=values)
        except Exception as exc:  # noqa: BLE001 - 语义推导不阻断
            logger.warning("semantic inputs derive failed for %s: %s", field, exc)
        decision = symbology_decision_from_values(
            values,
            requested_method=method,
            requested_k=k,
            requested_palette=palette,
            data_kind=(
                _sem.data_kind if _sem is not None and _sem.data_kind
                else "sequential"
            ),
            measurement_kind=(
                (_sem.contract_measurement_kind or None) if _sem is not None else None
            ),
        )
    if decision is not None:
        method = decision.method
        k = decision.k
        palette = decision.palette or palette or DEFAULT_PALETTE
        clip_policy = clip_policy or decision.clip_policy
    method = method or DEFAULT_CLASSIFICATION_METHOD
    k = k or DEFAULT_CLASS_COUNT
    palette = palette or DEFAULT_PALETTE

    # 值域策略（P4）：裁剪在分类前应用；log 在 log10 空间分级后回原域。
    classify_input = list(values)
    in_log_space = False
    clip_high_val = None
    n_clipped = 0
    if clip_policy == "clip_p99":
        classify_input, _lo, clip_high_val, n_clipped = apply_clip(values, "clip_p99")
        if n_clipped == 0:
            clip_policy = "none"
            clip_high_val = None
    elif clip_policy == "log" and min(values) > 0:
        classify_input = [math.log10(v) for v in values]
        in_log_space = True
    else:
        clip_policy = "none" if clip_policy in (None, "none") else clip_policy
        if clip_policy not in ("none", "head_tail"):
            clip_policy = "none"

    breaks = classify_values(classify_input, method, k)
    if not breaks:
        return None
    # #618-19 家族补齐（G33）：任何方法在（近）常数域上都可能产出**重复**
    # 断点（equal_interval 的 linspace 全等、std_dev/head_tail 的 [lo,hi]
    # 全等）——重复断点在 MapSpec 校验（NON_INCREASING_STOPS）必被拒绝。
    # 去重后统一归一化为 [v, v] 单级合同：不报出不存在的多类分布。
    breaks = sorted(set(breaks))
    if len(breaks) == 1:
        breaks = [breaks[0], breaks[0]]
    if len(breaks) < 2:
        return None
    if in_log_space:
        breaks = [float(10.0 ** b) for b in breaks]

    # 色带归一化域必须与分类域同源：clip_p99 生效时 breaks 已按**裁剪后**的
    # 值域计算，若 min/max 仍取未裁剪 values，离群极值把 [min,max] 撑大后各
    # 类中点归一化趋 0 → 颜色全塌向色带底端（近单色图）。log 策略的
    # classify_input 在 log 空间，breaks 已回原域，故仍用 values。
    color_domain = classify_input if clip_policy == "clip_p99" else values
    min_val, max_val = min(color_domain), max(color_domain)
    palette_colors = resolve_thematic_colors(palette, len(breaks) - 1, breaks, min_val, max_val)
    # print 上下文的降饱和是**渲染要求**（纸张媒体），作用于输出色本身；
    # CVD 模拟仅用于可分辨校验（CVD 用户看到的是真实色，不模拟输出）。
    if decision is not None and decision.context == "print" and palette_colors:
        from app.lib.cartography.palettes import print_desaturate

        palette_colors = print_desaturate(palette_colors)
    labels = [_graduated_label(breaks[i], breaks[i + 1]) for i in range(len(breaks) - 1)]

    spec: dict[str, object] = {
        "type": GRADUATED,
        "field": field,
        "breaks": [float(b) for b in breaks],
        "palette": palette,
        "palette_colors": palette_colors,
        "method": method,
        "labels": labels,
    }
    # Default a no-data rule so null/missing field values are diverted to the
    # no-data color on the live map instead of being coerced by `to-number`
    # into the lowest class (ADR-0078 no-data semantics).
    spec["nodata"] = nodata if nodata is not None else dict(NODATA_DEFAULT)
    if unit is not None:
        spec["unit"] = unit
    if title is not None:
        spec["title"] = title

    # ── legend_spec v2（ADR-0152）：纯加字段 ──
    spec["k"] = len(breaks) - 1
    spec["palette_id"] = palette
    spec["clip_policy"] = clip_policy
    spec["why"] = decision.why() if decision is not None else ""
    spec["nodata_label"] = spec["nodata"].get("label", "No data")
    if decision is not None:
        spec["context"] = decision.context
    if clip_policy == "clip_p99" and clip_high_val is not None and n_clipped:
        # 裁剪禁止静默：图例必须携带 out_of_range 条目（颜色与最高类一致
        # ——step 语义下越界值渲染为最高类色）。
        spec["out_of_range"] = {
            "color": palette_colors[-1] if palette_colors else "#cccccc",
            "label": out_of_range_label,
            "count": int(n_clipped),
            "upper": float(clip_high_val),
        }
        spec["out_of_range_label"] = out_of_range_label
    return spec


def build_graduated_spec_from_breaks(
    field: str,
    breaks: Sequence[float],
    palette: str,
    *,
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
    labels: Optional[Sequence[str]] = None,
    class_colors: Optional[Sequence[str]] = None,
    invert: bool = False,
    nodata: Optional[Dict[str, str]] = None,
    unit: Optional[str] = None,
    title: Optional[str] = None,
    method: str = "manual",
    why: str = "",
) -> Optional[dict[str, object]]:
    """G33：从**人工断点**构建 graduated ``legend_spec``（不重新分类）。

    与 ``build_graduated_spec`` 同一合同形状（breaks/palette_colors/labels/
    nodata/v2 溯源字段），但断点由作者精确给定——服务端调用前必须已验证
    严格递增；本函数防御性再验（非有限/长度<2 → None，调用方拒绝）。
    颜色经同一 ``resolve_thematic_colors``（类中点采样）解析；``invert``
    反转色序；``class_colors`` 按索引覆盖；``labels`` 缺省自动区间标签。

    ``method`` 记录真实来源（人工编辑传 "manual"），``why`` 携带作者证据
    ——「人工断点」提交后不得残留「自动 Jenks」的裁决证据（G33 §三.2）。
    """
    valid = [b for b in breaks or [] if is_finite_number(b)]
    if len(valid) != len(breaks or []) or len(valid) < 2:
        return None
    for i in range(1, len(valid)):
        if not valid[i - 1] < valid[i]:
            return None
    bs = [float(b) for b in valid]
    lo = float(min_val) if is_finite_number(min_val) else bs[0]
    hi = float(max_val) if is_finite_number(max_val) else bs[-1]
    colors = resolve_thematic_colors(palette, len(bs) - 1, bs, lo, hi)
    if invert:
        colors = list(reversed(colors))
    if class_colors:
        for i, c in enumerate(class_colors):
            if i < len(colors) and isinstance(c, str) and c:
                colors[i] = c
    if len(colors) != len(bs) - 1:
        # 防御：色数与类数不一致时拒绝（调用方报 INVALID），不悄悄截断。
        return None
    final_labels = [
        (labels[i] if labels and i < len(labels) and labels[i] else _graduated_label(bs[i], bs[i + 1]))
        for i in range(len(bs) - 1)
    ]
    spec: dict[str, object] = {
        "type": GRADUATED,
        "field": field,
        "breaks": bs,
        "palette": palette,
        "palette_colors": colors,
        "method": method,
        "labels": final_labels,
        "nodata": nodata if nodata is not None else dict(NODATA_DEFAULT),
    }
    if unit is not None:
        spec["unit"] = unit
    if title is not None:
        spec["title"] = title
    spec["k"] = len(bs) - 1
    spec["palette_id"] = palette
    spec["clip_policy"] = "none"
    spec["why"] = why
    spec["nodata_label"] = spec["nodata"].get("label", "No data")
    return spec


def build_categorical_spec(
    field: str,
    categories: Sequence[Dict[str, str]],
    *,
    palette: Optional[str] = None,
    nodata: Optional[Dict[str, str]] = None,
    title: Optional[str] = None,
    default: Optional[Dict[str, str]] = None,
) -> Optional[dict[str, object]]:
    """Build a categorical ``legend_spec`` from explicit ``{key,color,label}`` entries.

    LISA and other categorical emitters already know their category set; this
    normalizes them into the canonical shape with a stable field identity and
    per-category labels. Returns ``None`` when no valid categories are given.

    G33（加性）：条目可携带 ``key_type``（"number"|"string"|"bool"——源值的
    原始类型，paint match 据此发**类型化** case，数值 1 与文本 "1" 不再在
    live 端静默失配）；``default``（``{color,label}``）显式声明未列出值的
    颜色与图例文本（other 桶）。两者缺省时行为与历史逐字节一致。
    """
    cats: List[dict[str, object]] = []
    for c in categories or []:
        if isinstance(c, dict) and c.get("key") is not None and c.get("color"):
            entry: dict[str, object] = {
                "key": str(c["key"]),
                "color": str(c["color"]),
                "label": str(c.get("label") or c["key"]),
            }
            if c.get("key_type") in ("number", "string", "bool"):
                entry["key_type"] = c["key_type"]
            cats.append(entry)
        elif isinstance(c, (list, tuple)) and len(c) >= 2:
            cats.append({"key": str(c[0]), "color": str(c[1]), "label": str(c[2] if len(c) > 2 else c[0])})
    if not cats:
        return None

    spec: dict[str, object] = {
        "type": CATEGORICAL,
        "field": field,
        "categories": cats,
    }
    if palette:
        spec["palette"] = palette
    if nodata is not None:
        spec["nodata"] = nodata
    if title is not None:
        spec["title"] = title
    if isinstance(default, dict) and default.get("color"):
        spec["default"] = {"color": str(default["color"]), "label": str(default.get("label") or "Other")}
    return spec


def build_continuous_spec(
    min_val: float,
    max_val: float,
    palette: str,
    *,
    field: str = "",
    palette_colors: Optional[Sequence[str]] = None,
    nodata: Optional[Dict[str, str]] = None,
    unit: Optional[str] = None,
) -> Optional[dict[str, object]]:
    """Build a continuous ``legend_spec`` over ``[min_val, max_val]``.

    ``field`` is REQUIRED for the paint derivation to produce a data-driven
    interpolate expression (the legacy continuous shape omitted it, which
    silently fell back to constant paint). Emitters that know the field should
    pass it; when absent the legacy shape is preserved for backward compat but
    ``spec_to_paint`` will fall back to constant.
    """
    # Accept a flat domain (min == max, e.g. a degenerate KDE with one contour
    # band): emit a constant-domain legend rather than dropping it — the legend
    # overlay still appears, and spec_to_paint falls back to a constant color
    # (correct: a constant field has one class). Preserves the pre-ADR-0078
    # behavior where kde_contours emitted a legend whenever features existed.
    if not (is_finite_number(min_val) and is_finite_number(max_val) and float(min_val) <= float(max_val)):
        return None
    colors = list(palette_colors) if palette_colors else resolve_palette_colors(palette)
    if len(colors) < 2:
        return None

    spec: dict[str, object] = {
        "type": CONTINUOUS,
        "min": float(min_val),
        "max": float(max_val),
        "palette": palette,
        "palette_colors": colors,
    }
    if field:
        spec["field"] = field
    # Default no-data rule (see build_graduated_spec).
    spec["nodata"] = nodata if nodata is not None else dict(NODATA_DEFAULT)
    if unit is not None:
        spec["unit"] = unit
    return spec


def build_divergent_spec(
    values: Sequence[Any],
    field: str,
    center: float,
    palette: str,
    *,
    k: int = DEFAULT_CLASS_COUNT,
    nodata: Optional[Dict[str, str]] = None,
    unit: Optional[str] = None,
) -> Optional[dict[str, object]]:
    """Build a divergent ``legend_spec`` centered at ``center``.

    The domain is derived from the finite ``values`` (clamped to be symmetric
    around ``center`` so both arms of the diverging ramp are represented), and
    the breaks are symmetric quantile steps from ``center``. No producer emits
    divergent today; this builder + its projections + the DIVERGENT_DOMAIN
    check make the mode first-class so a future emitter cannot silently drift.
    """
    nums = finite_numbers(values)
    if len(nums) < 2 or not is_finite_number(center):
        return None
    lo, hi = min(nums), max(nums)
    # Symmetric half-range around center so the diverging ramp covers both arms.
    half = max(abs(lo - center), abs(hi - center)) or 1.0
    min_val = center - half
    max_val = center + half
    colors = resolve_palette_colors(palette)
    if len(colors) < 2:
        return None
    spec: dict[str, object] = {
        "type": DIVERGENT,
        "field": field,
        "center": float(center),
        "min": float(min_val),
        "max": float(max_val),
        "palette": palette,
        "palette_colors": colors,
    }
    # Default no-data rule (see build_graduated_spec).
    spec["nodata"] = nodata if nodata is not None else dict(NODATA_DEFAULT)
    if unit is not None:
        spec["unit"] = unit
    return spec


# ─── legend_spec → MapSpec paint.color StyleMethod (single projection) ───────


def spec_to_paint(
    legend_spec: Any,
    fallback_color: str = "#999999",
) -> Tuple[Optional[dict[str, object]], List[str]]:
    """Project a canonical ``legend_spec`` to a MapSpec ``paint.color`` StyleMethod.

    Returns ``(style_method_or_None, warnings)``. ``None`` signals "fall back to
    a constant color" — the caller decides the constant. This is the SINGLE
    construction site for the paint projection: the vector converter and the
    semantic checks both consume it, so paint and legend cannot diverge.

    Output is byte-identical to the converter's historical ``_convert_*_legend``
    functions (pinned by ``tests/unit/test_analysis_cartography_converter.py``).
    """
    warnings: List[str] = []
    if legend_spec is None:
        return None, warnings
    if not isinstance(legend_spec, dict):
        warnings.append("invalid_legend_spec: legend_spec must be a dictionary")
        return None, warnings

    ltype = legend_spec.get("type")

    if ltype == GRADUATED:
        return _graduated_to_step(legend_spec, warnings)

    if ltype in (CONTINUOUS, DIVERGENT):
        return _domain_to_interpolate(legend_spec, warnings)

    if ltype == CATEGORICAL:
        return _categorical_to_match(legend_spec, fallback_color, warnings)

    if ltype == BIVARIATE:
        return _bivariate_to_match(legend_spec, warnings)

    if ltype == UNCERTAINTY_OPACITY:
        return _uncertainty_to_interpolate(legend_spec, warnings)

    warnings.append(f"unrecognized_legend_type: {ltype}")
    return None, warnings


def _bivariate_to_match(
    legend_spec: dict[str, object], warnings: List[str]
) -> Tuple[Optional[dict[str, object]], List[str]]:
    """V4 双变量色阵投影：class field 的 match 表达式（索引 → 色阵色）。

    无数据（-1）与越界索引一律透明 —— 『没有数据』不得画成最低类。
    """
    colors = legend_spec.get("colors") or []
    field = legend_spec.get("class_field", "__biv_class")
    if field and isinstance(colors, list) and len(colors) >= 2:
        cases = [[i, c] for i, c in enumerate(colors) if c]
        if cases:
            # qa-classic-gis Open-13 AC1：legend_spec 声明 nodata 时缺数落
            # 中性灰（制图学标准降级）；未声明保持透明（无数据不得画成最低类）。
            return {
                "method": "match",
                "field": field,
                "cases": cases,
                "default": _nodata_color(legend_spec) or "rgba(0,0,0,0)",
            }, warnings
    warnings.append("bivariate_legend_invalid: missing class_field or colors")
    return None, warnings


def _uncertainty_to_interpolate(
    legend_spec: dict[str, object], warnings: List[str]
) -> Tuple[Optional[dict[str, object]], List[str]]:
    """V4 不确定性透明度通道：fill-opacity ← 不确定度反向插值。

    越不确定越透明（0.85 → 0.25）；min/max 为不确定度值域。
    """
    field = legend_spec.get("field", "")
    min_val = legend_spec.get("min")
    max_val = legend_spec.get("max")
    if field and is_finite_number(min_val) and is_finite_number(max_val) and (
        float(min_val) < float(max_val)
    ):
        return {
            "method": "interpolate",
            "field": field,
            "stops": [
                [round(float(min_val), 6), 0.85],
                [round(float(max_val), 6), 0.25],
            ],
        }, warnings
    warnings.append(
        "uncertainty_legend_invalid: missing field or min>=max")
    return None, warnings


def _nodata_color(legend_spec: dict[str, object]) -> Optional[str]:
    """legend_spec.nodata.color → StyleMethod 无数据色（H02 §B 双端一致）。"""
    nodata = legend_spec.get("nodata")
    if isinstance(nodata, dict):
        color = nodata.get("color")
        if isinstance(color, str) and color:
            return color
    return None


def _graduated_to_step(legend_spec: dict[str, object], warnings: List[str]) -> Tuple[Optional[dict[str, object]], List[str]]:
    field = legend_spec.get("field", "")
    breaks = legend_spec.get("breaks", [])
    palette_colors = legend_spec.get("palette_colors") or legend_spec.get("colors") or []

    valid_breaks = isinstance(breaks, list) and len(breaks) >= 2 and all(is_finite_number(b) for b in breaks)
    valid_colors = isinstance(palette_colors, list) and len(palette_colors) >= 1

    if field and valid_breaks and valid_colors:
        default_color = palette_colors[0]
        stops: List[List[Any]] = []
        for i in range(1, len(breaks) - 1):
            color_i = palette_colors[i] if i < len(palette_colors) else palette_colors[-1]
            stops.append([float(breaks[i]), color_i])
        # G33（#618-19 家族补齐）：单级退化域（[v, v]，常数字段）没有内部
        # 阈值——发一个哨兵 stop（阈值=类边界，同色），满足 MapSpec 校验的
        # step 最少 1 stop，同时保留 nodata guard 键（live 端 case 包装）。
        # 语义不变：全域一类一色。
        if not stops:
            stops = [[float(breaks[0]), default_color]]
        method: dict[str, object] = {
            "method": "step", "field": field, "default": default_color, "stops": stops,
        }
        nodata = _nodata_color(legend_spec)
        if nodata:
            method["nodata"] = nodata
        return method, warnings

    warnings.append("graduated_legend_invalid: insufficient breaks or palette_colors")
    return None, warnings


def _domain_to_interpolate(legend_spec: dict[str, object], warnings: List[str]) -> Tuple[Optional[dict[str, object]], List[str]]:
    field = legend_spec.get("field", "")
    min_val = legend_spec.get("min")
    max_val = legend_spec.get("max")
    palette_colors = legend_spec.get("palette_colors") or legend_spec.get("colors") or []

    if (
        field
        and is_finite_number(min_val)
        and is_finite_number(max_val)
        and float(min_val) < float(max_val)
        and isinstance(palette_colors, list)
        and len(palette_colors) >= 2
    ):
        n = len(palette_colors)
        step = (float(max_val) - float(min_val)) / (n - 1)
        stops = [[round(float(min_val) + i * step, 6), palette_colors[i]] for i in range(n)]
        method: dict[str, object] = {"method": "interpolate", "field": field, "stops": stops}
        nodata = _nodata_color(legend_spec)
        if nodata:
            method["nodata"] = nodata
        return method, warnings

    warnings.append("continuous_legend_invalid: missing field, palette_colors (min 2), or min must be strictly less than max")
    return None, warnings


def _categorical_to_match(
    legend_spec: dict[str, object], fallback_color: str, warnings: List[str]
) -> Tuple[Optional[dict[str, object]], List[str]]:
    field = legend_spec.get("field", "")
    categories = legend_spec.get("categories", [])

    if field and isinstance(categories, list) and len(categories) >= 1:
        cases: List[List[Any]] = []
        for cat in categories:
            if isinstance(cat, dict):
                key = cat.get("key")
                color = cat.get("color")
                if key is not None and color:
                    # G33：key_type 声明源值原始类型时发**类型化** case
                    #（MapLibre match 是严格类型比较——数值字段的字符串键在
                    # live 端从不命中，静默落到 default）。缺省行为不变。
                    key_type = cat.get("key_type")
                    if key_type == "number":
                        try:
                            num = float(key)
                            key = int(num) if num.is_integer() else num
                        except (TypeError, ValueError):
                            pass
                    elif key_type == "bool":
                        key = str(key).lower() == "true"
                    cases.append([key, color])
            elif isinstance(cat, (list, tuple)) and len(cat) >= 2:
                cases.append([cat[0], cat[1]])
        if cases:
            # Spec contract: default = last category color. G33（加性）：显式
            # legend_spec.default（other 桶）优先——作者声明过未列出值的语义
            # 时不得静默借用末类颜色。
            default_color = cases[-1][1] or fallback_color
            explicit = legend_spec.get("default")
            if isinstance(explicit, dict) and explicit.get("color"):
                default_color = str(explicit["color"])
            return {"method": "match", "field": field, "cases": cases, "default": default_color}, warnings
        warnings.append("categorical_legend_invalid: no valid category entries")
        return None, warnings

    warnings.append("categorical_legend_invalid: missing field or categories")
    return None, warnings


# ─── normalization & identity (backward compat) ─────────────────────────────


#: legend_spec v2 加字段全集 —— 与冻结 schema
#: docs/dev/ac-03-legend-spec-v2.schema.json 中 description 以 "v2:" 标记的
#: 字段一一对应（test_legend_spec_v2::test_v2_field_tuple_matches_frozen_schema
#: 锁定）。P3 审查修复：补齐此前遗漏的 context / out_of_range；unit 由冻结
#: schema 自身标记为 v2（"v2: unit of the thematic field"），非 v1 遗留。
LEGEND_SPEC_V2_FIELDS = (
    "k", "palette_id", "clip_policy", "why", "context",
    "nodata_label", "out_of_range_label", "out_of_range",
    "unit",
)


def upgrade_legend_spec_v2(legend_spec: Any) -> Optional[dict[str, object]]:
    """把 v1 ``legend_spec`` 升级为 v2 形状（ADR-0152）：**纯加字段**。

    v1 字段语义零变化（normalize_legend_spec 继续只做 v1 归一）；本函数在
    其上补齐 v2 溯源字段的缺省值——k 从断点/类别数推导，palette_id 取
    palette，clip_policy 缺省 none，why 缺省空串（无裁决证据时不编造）。
    非 dict 输入返回 None。
    """
    spec = normalize_legend_spec(legend_spec)
    if spec is None:
        return None
    ltype = spec.get("type")
    if "k" not in spec:
        if ltype == GRADUATED and isinstance(spec.get("breaks"), list) and len(spec["breaks"]) >= 2:
            spec["k"] = len(spec["breaks"]) - 1
        elif ltype == CATEGORICAL and isinstance(spec.get("categories"), list):
            spec["k"] = len(spec["categories"])
    if "palette_id" not in spec:
        spec["palette_id"] = spec.get("palette", "")
    spec.setdefault("clip_policy", "none")
    spec.setdefault("why", "")
    if "nodata_label" not in spec:
        nodata = spec.get("nodata")
        spec["nodata_label"] = (
            nodata.get("label", "No data") if isinstance(nodata, dict) else "No data"
        )
    spec.setdefault("out_of_range_label", "")
    return spec


def apply_symbology_v2(
    legend_spec: dict[str, object],
    decision: Any,
    *,
    unit: Optional[str] = None,
) -> dict[str, object]:
    """把 ``SymbologyDecision`` 的溯源信息以 v2 加字段写入 legend_spec。

    与 build_graduated_spec 的内联 v2 组装同口径；供已持有 decision 的
    入口（h3_binning / apply_template / heatmap_data）复用。
    """
    if not isinstance(legend_spec, dict) or decision is None:
        return legend_spec
    legend_spec.setdefault("k", decision.k)
    legend_spec.setdefault("palette_id", decision.palette or legend_spec.get("palette", ""))
    legend_spec.setdefault("clip_policy", getattr(decision, "clip_policy", "none"))
    legend_spec.setdefault("why", decision.why())
    legend_spec.setdefault("nodata_label", legend_spec.get("nodata_label", "No data"))
    legend_spec.setdefault("context", decision.context)
    # print 上下文：输出色本身降饱和（与 build_graduated_spec 同口径）。
    if (
        decision.context == "print"
        and isinstance(legend_spec.get("palette_colors"), list)
        and legend_spec["palette_colors"]
    ):
        from app.lib.cartography.palettes import print_desaturate

        legend_spec["palette_colors"] = print_desaturate(legend_spec["palette_colors"])
    if unit is not None:
        legend_spec.setdefault("unit", unit)
    # 裁剪禁止静默：clip_p99 实际发生截断时补 out_of_range 图例条目
    # （颜色与最高类一致——step 语义下越界值渲染为最高类色）。
    if (
        getattr(decision, "clip_policy", "none") == "clip_p99"
        and getattr(decision, "n_clipped", 0)
        and decision.clip_high is not None
        and "out_of_range" not in legend_spec
    ):
        colors = legend_spec.get("palette_colors") or []
        legend_spec["out_of_range"] = {
            "color": colors[-1] if colors else "#cccccc",
            "label": "超出门限（已按 P99 截断）",
            "count": int(decision.n_clipped),
            "upper": float(decision.clip_high),
        }
        legend_spec.setdefault("out_of_range_label", legend_spec["out_of_range"]["label"])
    return legend_spec


def normalize_legend_spec(legend_spec: Any) -> Optional[dict[str, object]]:
    """Normalize a legacy / inbound ``legend_spec`` into the canonical shape.

    Semantics-preserving: sorts graduated breaks deterministically, drops
    non-finite breaks, back-fills a missing ``field`` where another field on
    the spec implies it, and coerces legacy ``colors`` → ``palette_colors``.
    Returns ``None`` for non-dict input. Never raises.
    """
    if not isinstance(legend_spec, dict):
        return None
    spec = dict(legend_spec)
    ltype = spec.get("type")

    # Legacy `colors` alias → canonical `palette_colors`.
    if "palette_colors" not in spec and spec.get("colors"):
        spec["palette_colors"] = spec["colors"]

    if ltype == GRADUATED:
        breaks = [b for b in (spec.get("breaks") or []) if is_finite_number(b)]
        if len(breaks) >= 2:
            breaks = sorted(set(breaks))
        spec["breaks"] = breaks
        if not spec.get("field"):
            spec["field"] = ""
    elif ltype in (CONTINUOUS, DIVERGENT):
        # Continuous/Divergent may carry an explicit field; leave it as-is.
        pass
    elif ltype == CATEGORICAL:
        cats = []
        for c in (spec.get("categories") or []):
            if isinstance(c, dict) and c.get("key") is not None and c.get("color"):
                entry = {
                    "key": str(c["key"]),
                    "color": str(c["color"]),
                    "label": str(c.get("label") or c["key"]),
                }
                # G33：类型化类别键在归一化中保留（paint match 类型化依赖）。
                if c.get("key_type") in ("number", "string", "bool"):
                    entry["key_type"] = c["key_type"]
                cats.append(entry)
        spec["categories"] = cats
        if not spec.get("field"):
            spec["field"] = ""
    return spec


def thematic_field(legend_spec: Any) -> Optional[str]:
    """The single thematic field identity for a ``legend_spec`` (or None).

    Consumers that need "the field this thematic map encodes" (legend filter,
    MapSpec paint, semantic checks) all read this, so the legend filter, the
    paint expression and the consistency check can never reference three
    different fields.
    """
    if not isinstance(legend_spec, dict):
        return None
    field = legend_spec.get("field")
    if isinstance(field, str) and field:
        return field
    return None


def is_thematic(legend_spec: Any) -> bool:
    """True when a ``legend_spec`` carries a usable thematic encoding."""
    if not isinstance(legend_spec, dict):
        return False
    return legend_spec.get("type") in _THEMATIC_MODES and thematic_field(legend_spec) is not None


def palette_size(palette: str) -> int:
    """The declared number of swatches for a palette name (0 if unknown)."""
    colors = COLOR_PALETTES.get(palette)
    return len(colors) if colors else 0


def _graduated_label(lo: float, hi: float) -> str:
    return f"{lo:.2f} - {hi:.2f}"


__all__ = [
    "GRADUATED",
    "CONTINUOUS",
    "CATEGORICAL",
    "DIVERGENT",
    "NODATA_DEFAULT",
    "is_finite_number",
    "finite_numbers",
    "resolve_thematic_colors",
    "build_graduated_spec",
    "build_graduated_spec_from_breaks",
    "build_categorical_spec",
    "build_continuous_spec",
    "build_divergent_spec",
    "spec_to_paint",
    "normalize_legend_spec",
    "upgrade_legend_spec_v2",
    "apply_symbology_v2",
    "LEGEND_SPEC_V2_FIELDS",
    "thematic_field",
    "is_thematic",
    "palette_size",
]
