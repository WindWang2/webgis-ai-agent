"""颜色/图例 primitive（semantic_checks 的 god_modules 收敛拆分）。

从 ``semantic_checks`` 原地迁出的 paint/legend 颜色侧只读 helper：
normalize paint spec、提取方法/色带/输入分位、图例颜色序列、分类色映射、
数值与 CSS 颜色合法性判定。语义检查本体留在 ``semantic_checks``；
本模块不得反向 import 它（保持单向依赖，与
``semantic_checks_representation`` 同纪律）。
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterator
from typing import Any, Dict, List, Optional


def _normalize_paint_spec(prop: str, spec: Any) -> Optional[dict[str, object]]:
    """Normalize a paint property value into a method-discriminated spec.

    Recognizes two forms:
      1. The canonical StyleMethod dict (``{method: step|interpolate|match, ...}``).
      2. MapLibre-native categorical ``{property, type: "categorical", stops}``
         emitted by ``CompositeMapSpecBuilder`` — normalized to a ``match`` so
         the semantic checks no longer have a categorical blind spot.
    """
    if not isinstance(spec, dict):
        return None
    method = spec.get("method")
    if method in ("interpolate", "step", "match"):
        return spec
    # MapLibre-native categorical: {"property": field, "type": "categorical", "stops": [[val,color],...]}
    if spec.get("type") == "categorical" and spec.get("property"):
        stops = spec.get("stops") or []
        cases = [[s[0], s[1]] for s in stops if isinstance(s, (list, tuple)) and len(s) >= 2]
        default = cases[-1][1] if cases else "#999999"
        return {"method": "match", "field": spec.get("property"), "cases": cases, "default": default}
    # MapLibre-native interval stops: {"property", "type":"interval"|"exponential", "stops"}
    if spec.get("property") and spec.get("type") in ("interval", "exponential"):
        stops = spec.get("stops") or []
        norm_stops = [[s[0], s[1]] for s in stops if isinstance(s, (list, tuple)) and len(s) >= 2]
        if spec.get("type") == "interval":
            default = norm_stops[0][1] if norm_stops else "#999999"
            return {"method": "step", "field": spec.get("property"), "default": default,
                    "stops": norm_stops[1:] if norm_stops else []}
        return {"method": "interpolate", "field": spec.get("property"), "stops": norm_stops}
    return None


def _paint_methods(paint: dict[str, object]) -> Iterator[tuple[str, dict[str, object]]]:
    """Yield (prop_name, method_dict) for every data-driven paint property."""
    if not isinstance(paint, dict):
        return
    for prop, spec in paint.items():
        normalized = _normalize_paint_spec(prop, spec)
        if normalized is not None:
            yield prop, normalized


def _paint_output_colors(spec: dict[str, object]) -> List[str]:
    """Ordered output colors a StyleMethod produces (for legend equivalence)."""
    method = spec.get("method")
    if method == "step":
        colors = [spec.get("default")] if spec.get("default") is not None else []
        colors.extend(s[1] for s in (spec.get("stops") or []) if isinstance(s, (list, tuple)) and len(s) >= 2)
        return [c for c in colors if c is not None]
    if method == "interpolate":
        return [s[1] for s in (spec.get("stops") or []) if isinstance(s, (list, tuple)) and len(s) >= 2]
    if method == "match":
        return [c[1] for c in (spec.get("cases") or []) if isinstance(c, (list, tuple)) and len(c) >= 2]
    return []


def _paint_input_stops(spec: dict[str, object]) -> List[float]:
    """Ordered numeric inputs of a step/interpolate spec (for domain checks)."""
    method = spec.get("method")
    if method in ("step", "interpolate"):
        return [float(s[0]) for s in (spec.get("stops") or []) if isinstance(s, (list, tuple)) and len(s) >= 2 and _is_num(s[0])]
    return []


def _legend_colors(legend_spec: dict[str, object]) -> List[str]:
    """Ordered thematic colors declared by a legend_spec.

    For graduated/continuous/divergent the ramp is ``palette_colors`` (alias
    ``colors``). For categorical there is no ramp — colors live on each
    ``categories[{key,color,label}]`` entry, so they are extracted per-category.
    The previous ``or []`` made the categorical branch dead (a categorical spec
    has no ramp → ``[]`` → returned immediately), so categorical color drift was
    never detected. Fixed.
    """
    if not isinstance(legend_spec, dict):
        return []
    ramp = legend_spec.get("palette_colors") or legend_spec.get("colors")
    if isinstance(ramp, list) and ramp:
        return [c for c in ramp if isinstance(c, str)]
    # categorical: extract per-category colors in declared order.
    cats = legend_spec.get("categories") or []
    return [c.get("color") for c in cats if isinstance(c, dict) and c.get("color")]


def _categorical_color_map(legend_spec: dict[str, object]) -> Dict[Any, str]:
    """{key: color} for a categorical legend_spec (order-independent)."""
    out: Dict[Any, str] = {}
    for c in (legend_spec.get("categories") or []) if isinstance(legend_spec, dict) else []:
        if isinstance(c, dict) and c.get("key") is not None and c.get("color"):
            out[c.get("key")] = c.get("color")
    return out


def _approx_eq_list(a: List[float], b: List[float], tol: float = 1e-6) -> bool:
    """Order-sensitive float list equality within tolerance."""
    if len(a) != len(b):
        return False
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def _is_num(v: Any) -> bool:
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
    )


def _is_supported_color(value: Any) -> bool:
    """Validate colors accepted by MapLibre's CSS color grammar.

    Pillow intentionally rejects CSS4 alpha floats in ``rgba()`` even though
    MapLibre accepts them, so handle the bounded rgb/rgba forms explicitly and
    retain Pillow for named/hex/hsl colors.
    """
    if not isinstance(value, str) or not value.strip():
        return False
    color = value.strip()
    functional = re.fullmatch(r"rgba?\(([^)]*)\)", color, flags=re.IGNORECASE)
    if functional:
        parts = [part.strip() for part in functional.group(1).split(",")]
        expected = 4 if color.lower().startswith("rgba") else 3
        if len(parts) != expected:
            return False

        def _channel(part: str) -> bool:
            try:
                if part.endswith("%"):
                    return 0.0 <= float(part[:-1]) <= 100.0
                return 0.0 <= float(part) <= 255.0
            except ValueError:
                return False

        if not all(_channel(part) for part in parts[:3]):
            return False
        if expected == 4:
            try:
                alpha = parts[3]
                return (
                    0.0 <= float(alpha[:-1]) <= 100.0
                    if alpha.endswith("%")
                    else 0.0 <= float(alpha) <= 1.0
                )
            except ValueError:
                return False
        return True
    try:
        from PIL import ImageColor

        ImageColor.getcolor(color, "RGBA")
        return True
    except (ImportError, TypeError, ValueError):
        return False
