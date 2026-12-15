"""Tests for palette resolution (ADR-0037 Win 4)."""
from app.lib.cartography.palettes import COLOR_PALETTES, resolve_palette_colors


def test_resolve_known_palette_returns_its_colors():
    """A known palette name resolves to its COLOR_PALETTES entry (as a fresh list)."""
    result = resolve_palette_colors("YlOrRd")
    assert result == list(COLOR_PALETTES["YlOrRd"])
    # Returns a copy, not the internal list — mutating must not leak.
    result.append("#000000")
    assert "#000000" not in COLOR_PALETTES["YlOrRd"]


def test_resolve_unknown_palette_falls_back_to_default():
    """An unknown palette name falls back to YlOrRd."""
    result = resolve_palette_colors("does-not-exist")
    assert result == list(COLOR_PALETTES["YlOrRd"])


def test_resolve_unknown_palette_with_custom_fallback():
    """The fallback argument is honored when the primary is unknown."""
    result = resolve_palette_colors("does-not-exist", fallback="Blues")
    assert result == list(COLOR_PALETTES["Blues"])


def test_resolve_returns_list_type():
    """Always returns a list (callers index/slice it)."""
    assert isinstance(resolve_palette_colors("Viridis"), list)
    assert isinstance(resolve_palette_colors("nope"), list)


def test_contrast_ratio_fails_closed_on_non_string():
    """非 str 输入不得抛 AttributeError（文档承诺非法色按黑处理）。"""
    from app.lib.cartography.palettes import contrast_ratio

    assert contrast_ratio(None, "#ffffff") == 21.0
    assert contrast_ratio("#ffffff", None) == 21.0
    assert contrast_ratio(None, None) == 1.0


def test_grayscale_ramp_separation_uses_parsed_rgb_for_functional_colors():
    """rgb()/rgba() 不能按"不透黑"算亮度（白底 alpha 合成须生效）。"""
    from app.lib.cartography.palettes import grayscale_ramp_separation

    sep = grayscale_ramp_separation(["#000000", "rgba(0, 0, 0, 0.5)"])
    assert sep is not None and sep > 0.0


# ── 色盲友好的语义别名（[NEW_FEATURE] 视觉闭环 QA Case 8）────────────────


def test_colour_blind_requests_resolve_to_cvd_safe_ramps():
    """「色盲友好」这类要求被直接当色带名传进来时，不再静默回落 YlOrRd：
    顺序需求 → Viridis（感知均匀、红绿色盲可辨），发散需求 → PuOr。"""
    from app.lib.cartography.palettes import canonical_palette_name

    for alias in ("色盲友好", "色盲安全", "红绿色盲友好", "colorblind", "Color-Blind-Safe",
                  "cvd_safe", "CVD-SAFE", " cb safe "):
        assert canonical_palette_name(alias) == "Viridis", alias
    for alias in ("红绿替代", "色盲安全发散", "diverging colorblind-safe", "Diverging_CVD_Safe"):
        assert canonical_palette_name(alias) == "PuOr", alias
    assert resolve_palette_colors("色盲友好") == list(COLOR_PALETTES["Viridis"])


def test_canonical_palette_name_is_case_insensitive_but_keeps_fallback():
    from app.lib.cartography.palettes import (
        canonical_palette_name,
        get_color_from_palette,
    )

    assert canonical_palette_name("viridis") == "Viridis"
    assert canonical_palette_name("YlOrRd") == "YlOrRd"
    assert canonical_palette_name("does-not-exist") == "YlOrRd"
    assert canonical_palette_name("does-not-exist", fallback="Blues") == "Blues"
    # 非字符串 / 空串：与历史行为一致，回落且不抛错
    assert canonical_palette_name(None) == "YlOrRd"
    assert canonical_palette_name("") == "YlOrRd"
    assert canonical_palette_name("   ") == "YlOrRd"
    # 分级取色与整条色带走同一个解析
    assert get_color_from_palette("色盲友好", 0.0) == COLOR_PALETTES["Viridis"][0]
    assert get_color_from_palette("does-not-exist", 0.0) == COLOR_PALETTES["YlOrRd"][0]


def test_every_alias_target_is_a_registered_palette():
    from app.lib.cartography.palettes import PALETTE_NAME_ALIASES

    for alias, target in PALETTE_NAME_ALIASES.items():
        assert target in COLOR_PALETTES, f"{alias} → {target} 不在 COLOR_PALETTES"
        assert alias not in COLOR_PALETTES, "别名不得与规范名撞车"
