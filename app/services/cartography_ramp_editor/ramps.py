"""色带与分级编辑器 —— 色带校验服务（ADR-0346 WP2）。

- 内置目录：**只读引用**权威目录 ``palettes.COLOR_PALETTES``（18 条具名）
  + ``model_library.PALETTE_KINDS``（sequential / diverging / qualitative /
  perceptual_uniform + 色盲安全旗标）——不复制清单，零漂移；
- 自定义色带：``#rrggbb`` 列表，非法格式 typed 拒绝、颜色数 = 分级数
  硬校验（``ramp_color_count_mismatch``）；
- 可辨性检查：相邻类 ΔE00（``palettes.min_adjacent_delta_e``，与符号
  裁决引擎同源）过近 → **告警不阻断**（发布级裁决仍在 symbology 面）。

校验结果（``valid=False`` 不抛异常——错误列表是响应体的一等公民，
路由层 200 返回校验面，前端逐条定位）；结构性请求错误（形状非法）
仍由 pydantic 拦在 422。
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence

from app.lib.cartography.model_library import PALETTE_KINDS
from app.lib.cartography.palettes import (
    COLOR_PALETTES,
    min_adjacent_delta_e,
    sample_ramp_colors,
)

#: 自定义色带颜色格式（#rrggbb，与 style-intent HEX_RE 同口径）。
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

#: 相邻类可辨性告警阈值（ΔE00；裁决引擎的 k_cap 口径同源，告警不阻断）。
_LOW_DELTA_E_WARN = 10.0

#: 可辨性告警的豁免族：定性色带类间无序，ΔE 口径不适用语义。
_INTERPOLATION_KINDS = ("sequential", "diverging", "perceptual_uniform")


class RampValidationError(Exception):
    """结构性校验错误（请求形状层；词表内校验失败走返回值 errors 列表）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def catalog() -> Dict[str, object]:
    """内置色带目录（分族 + 色盲安全 + 颜色样例；模板选择面数据源）。"""
    items = []
    for name, colors in COLOR_PALETTES.items():
        meta = PALETTE_KINDS.get(name)
        items.append({
            "name": name,
            "kind": meta.kind if meta else "sequential",
            "colorblind_safe": bool(meta.colorblind_safe) if meta else False,
            "note_zh": meta.note_zh if meta else "",
            "colors": list(colors),
        })
    items.sort(key=lambda c: (c["kind"], c["name"]))
    return {"palettes": items}


def resolve_class_colors(
    *,
    palette: Optional[str],
    custom_colors: Optional[Sequence[str]],
    k: int,
) -> List[str]:
    """k 级颜色解析（单一出口）：目录名采样 / 自定义直取。

    校验先行的前提下调用（未过校验的输入可能得到空表/回退——与
    ``resolve_palette_colors`` 的目录回退纪律一致）。"""
    if custom_colors:
        return [str(c) for c in custom_colors][:k]
    if palette:
        return sample_ramp_colors(palette, k)
    return []


def validate_ramp(
    *,
    palette: Optional[str] = None,
    custom_colors: Optional[Sequence[str]] = None,
    k: Optional[int] = None,
    breaks: Optional[Sequence[float]] = None,
) -> Dict[str, object]:
    """色带校验：目录名存在性 / 自定义格式与数量 / 可辨性告警。

    ``palette`` 与 ``custom_colors`` 恰给其一（同时给 = 结构性歧义，
    ``RampValidationError``）；分级数从 ``breaks``（len-1）或 ``k``
    推导，两者皆缺 = 结构性缺失。返回校验面 dict（errors/warnings
    闭词表 code，前端逐条定位）。"""
    if (palette is None) == (custom_colors is None):
        raise RampValidationError(
            "ramp_source_ambiguous",
            "palette 与 custom_colors 必须恰给其一")
    if breaks is not None and k is not None and len(breaks) - 1 != k:
        raise RampValidationError(
            "ramp_breaks_k_mismatch",
            f"breaks 条数（{len(breaks)}）与 k（{k}）不一致")
    if breaks is not None:
        expected = len(breaks) - 1
    elif k is not None:
        expected = k
    else:
        raise RampValidationError(
            "ramp_class_count_required", "需要 breaks 或 k 之一")

    errors: List[Dict[str, object]] = []
    warnings: List[Dict[str, object]] = []
    colors: List[str] = []
    kind = "sequential"
    colorblind_safe = False

    if palette is not None:
        if palette not in COLOR_PALETTES:
            errors.append({
                "code": "ramp_palette_unknown",
                "message": f"未知色带 {palette!r}（目录见 GET …/ramp-editor 一层面）",
            })
        else:
            meta = PALETTE_KINDS.get(palette)
            kind = meta.kind if meta else "sequential"
            colorblind_safe = bool(meta.colorblind_safe) if meta else False
            if expected < 2:
                errors.append({
                    "code": "ramp_class_count_invalid",
                    "message": "分级数至少 2",
                })
            else:
                colors = sample_ramp_colors(palette, expected)
                if len(colors) != expected:
                    errors.append({
                        "code": "ramp_palette_sampling_failed",
                        "message": f"色带 {palette} 无法采样出 {expected} 级",
                    })
    else:
        custom = [str(c) for c in (custom_colors or [])]
        for i, c in enumerate(custom):
            if not _HEX_RE.match(c):
                errors.append({
                    "code": "ramp_color_invalid",
                    "message": f"第 {i} 个颜色 {c!r} 不是合法 #rrggbb",
                    "index": i,
                })
        if len(custom) != expected:
            errors.append({
                "code": "ramp_color_count_mismatch",
                "message": f"颜色数 {len(custom)} ≠ 分级数 {expected}",
            })
        if not errors:
            colors = custom
        # 自定义色带族由前端声明；缺省按 sequential 语义校验可辨性。
        kind = "sequential"
        colorblind_safe = False

    # 可辨性（告警不阻断）：相邻类 ΔE00 过近 → 披露（连续族语义）。
    if colors and len(colors) >= 2 and not errors:
        delta = min_adjacent_delta_e(colors)
        if delta is not None and delta < _LOW_DELTA_E_WARN:
            warnings.append({
                "code": "ramp_low_adjacent_distinguishability",
                "message": f"相邻类最小 ΔE00 = {delta:.1f} < {_LOW_DELTA_E_WARN}"
                           "（打印/小尺寸图例可能难分辨；建议拉开级差）",
                "min_delta_e": round(delta, 2),
            })

    return {
        "valid": not errors,
        "source": "palette" if palette is not None else "custom",
        "palette": palette,
        "kind": kind,
        "colorblind_safe": colorblind_safe,
        "class_count": expected,
        "colors": colors,
        "interpolation": "continuous" if (
            kind in _INTERPOLATION_KINDS and len(colors) >= 2) else "none",
        "errors": errors,
        "warnings": warnings,
    }


__all__ = [
    "RampValidationError",
    "catalog",
    "resolve_class_colors",
    "validate_ramp",
]
