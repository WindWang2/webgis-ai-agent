"""色带校验服务测试（ADR-0346 WP2）—— 目录 / 自定义 / 可辨性告警。"""
import pytest

from app.services.cartography_ramp_editor.ramps import (
    RampValidationError,
    catalog,
    resolve_class_colors,
    validate_ramp,
)


# ── 目录 ─────────────────────────────────────────────────────────────

def test_catalog_covers_authoritative_palettes():
    """目录 = 权威 COLOR_PALETTES 只读投影（18 条、四族在册）。"""
    cat = catalog()
    names = [p["name"] for p in cat["palettes"]]
    assert len(names) == 18
    for required in ("YlOrRd", "RdBu", "Set1", "Viridis", "Gray"):
        assert required in names
    kinds = {p["kind"] for p in cat["palettes"]}
    assert kinds == {"sequential", "diverging", "qualitative",
                     "perceptual_uniform"}


def test_catalog_carries_colorblind_flags():
    cat = catalog()
    by_name = {p["name"]: p for p in cat["palettes"]}
    assert by_name["Viridis"]["colorblind_safe"] is True
    assert by_name["RdYlGn"]["colorblind_safe"] is False


# ── 结构性请求错误 ───────────────────────────────────────────────────

def test_source_ambiguous_rejected():
    with pytest.raises(RampValidationError) as ei:
        validate_ramp(palette="Blues", custom_colors=["#112233"], k=3)
    assert ei.value.code == "ramp_source_ambiguous"


def test_source_missing_rejected():
    with pytest.raises(RampValidationError) as ei:
        validate_ramp(k=3)
    assert ei.value.code == "ramp_source_ambiguous"


def test_class_count_missing_rejected():
    with pytest.raises(RampValidationError) as ei:
        validate_ramp(palette="Blues")
    assert ei.value.code == "ramp_class_count_required"


def test_breaks_k_mismatch_rejected():
    with pytest.raises(RampValidationError) as ei:
        validate_ramp(palette="Blues", breaks=[0, 1, 2], k=5)
    assert ei.value.code == "ramp_breaks_k_mismatch"


# ── 目录名校验 ───────────────────────────────────────────────────────

def test_unknown_palette_rejected():
    r = validate_ramp(palette="NotAPalette", k=4)
    assert r["valid"] is False
    assert r["errors"][0]["code"] == "ramp_palette_unknown"


def test_named_palette_valid_with_breaks():
    r = validate_ramp(palette="YlOrRd", breaks=[0, 10, 20, 30, 40])
    assert r["valid"] is True
    assert r["errors"] == []
    assert len(r["colors"]) == 4
    assert r["source"] == "palette"


def test_named_palette_kind_disclosed():
    r = validate_ramp(palette="RdBu", k=5)
    assert r["valid"] is True
    assert r["kind"] == "diverging"
    assert r["interpolation"] == "continuous"


# ── 自定义色带 ───────────────────────────────────────────────────────

def test_custom_colors_valid():
    r = validate_ramp(custom_colors=["#ff0000", "#00ff00", "#0000ff"], k=3)
    assert r["valid"] is True
    assert r["colors"] == ["#ff0000", "#00ff00", "#0000ff"]


def test_invalid_hex_rejected_with_index():
    r = validate_ramp(custom_colors=["#ff0000", "red", "#12345", "#12345678"],
                      k=4)
    assert r["valid"] is False
    codes = [e["code"] for e in r["errors"]]
    assert codes.count("ramp_color_invalid") == 3
    assert [e["index"] for e in r["errors"] if e["code"] == "ramp_color_invalid"] == [1, 2, 3]


def test_color_count_mismatch_rejected():
    r = validate_ramp(custom_colors=["#ff0000", "#00ff00"], k=3)
    assert r["valid"] is False
    assert r["errors"][0]["code"] == "ramp_color_count_mismatch"


# ── 可辨性（告警不阻断）───────────────────────────────────────────────

def test_low_distinguishability_warns_not_blocks():
    """近黑三色 ΔE00 过近 → warning 在案且 valid 仍 True。"""
    r = validate_ramp(
        custom_colors=["#000000", "#050505", "#0a0a0a"], k=3)
    assert r["valid"] is True
    assert any(w["code"] == "ramp_low_adjacent_distinguishability"
               for w in r["warnings"])


def test_well_separated_custom_no_warning():
    r = validate_ramp(
        custom_colors=["#000000", "#ffffff"], k=2)
    assert r["valid"] is True
    assert r["warnings"] == []


# ── 颜色解析出口 ─────────────────────────────────────────────────────

def test_resolve_custom_prefers_custom():
    assert resolve_class_colors(palette="Blues",
                                custom_colors=["#112233", "#445566"],
                                k=2) == ["#112233", "#445566"]


def test_resolve_named_samples_k():
    colors = resolve_class_colors(palette="YlOrRd", custom_colors=None, k=5)
    assert len(colors) == 5
    assert all(c.startswith("#") for c in colors)


def test_qualitative_kind_interpolation_none():
    r = validate_ramp(palette="Set1", k=3)
    assert r["kind"] == "qualitative"
    assert r["interpolation"] == "none"
