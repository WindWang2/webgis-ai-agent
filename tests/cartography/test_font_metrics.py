"""Independent-oracle contracts for the bounded cartography font authority."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PIL import ImageFont

from app.lib.cartography.font_metrics import (
    BUNDLED_FONT_PATH,
    EXPECTED_FONT_SHA256,
    MAX_MEASURE_CODE_POINTS,
    MAX_MISSING_GLYPHS,
    FontMetricsAuthority,
    FontResourceError,
    iter_graphemes,
)

pytestmark = pytest.mark.cartography


def _pillow_advance(text: str, size: float) -> float:
    font = ImageFont.truetype(str(BUNDLED_FONT_PATH), round(size * 100))
    # This oracle input contains only independent BMP code points; sum Pillow
    # advances without using the production grapheme iterator.
    return sum(font.getlength(ch) / 100 for ch in text)


def test_bundled_font_identity_is_pinned() -> None:
    authority = FontMetricsAuthority()
    profile = authority.profile()
    assert BUNDLED_FONT_PATH.is_file()
    assert BUNDLED_FONT_PATH.stat().st_size == 2_313_872
    assert hashlib.sha256(BUNDLED_FONT_PATH.read_bytes()).hexdigest() == EXPECTED_FONT_SHA256
    assert profile.identity == {
        "font_id": "noto-sans-sc-embedded",
        "family": "Noto Sans SC",
        "weight": "normal",
        "style": "normal",
        "sha256": EXPECTED_FONT_SHA256,
        "upem": 1000,
        "ascent": 1160.0,
        "descent": -288.0,
        "embedded": True,
    }
    assert profile.fallback_used is False


def test_cmap_coverage_and_bounded_missing_glyph_report() -> None:
    profile = FontMetricsAuthority().profile()
    assert profile.has_glyph("中") and profile.has_glyph("A") and profile.has_glyph("0")
    assert profile.has_glyph("。") and profile.has_glyph("，")
    assert not profile.has_glyph("😀")
    assert not profile.has_glyph("𠀀")  # Ext-B is intentionally absent.
    assert profile.missing_glyphs("A中😀😀𠀀") == ("😀", "𠀀")
    assert not profile.has_glyph("1\ufe0f\u20e3")
    assert profile.missing_glyphs("1\ufe0f\u20e3") == ("1\ufe0f\u20e3",)
    assert profile.measure("1\ufe0f\u20e3", font_size=10).width == 10
    assert profile.measure("1\ufe0f\u20e3", font_size=10).fallback_used is True
    distinct_missing = "".join(chr(0x1F600 + i) for i in range(MAX_MISSING_GLYPHS + 5))
    report = profile.missing_glyphs(distinct_missing)
    assert len(report) == MAX_MISSING_GLYPHS


def test_measurement_matches_pillow_for_multilingual_text_and_spacing() -> None:
    profile = FontMetricsAuthority().profile()
    text = "A中0km 12.5% 北京"
    measured = profile.measure(text, font_size=17.0, letter_spacing=0.75)
    expected = _pillow_advance(text, 17.0) + 0.75 * (len(text) - 1)
    assert measured.width == pytest.approx(expected, abs=1e-3)
    assert measured.missing_glyphs == ()
    assert measured.fallback_used is False


def test_missing_glyph_fallback_is_disclosed_not_measured_as_present() -> None:
    profile = FontMetricsAuthority().profile()
    measured = profile.measure("A😀", font_size=10.0)
    expected = _pillow_advance("A", 10.0) + 10.0  # emoji is East Asian Wide.
    assert measured.width == pytest.approx(expected)
    assert measured.missing_glyphs == ("😀",)
    assert measured.fallback_used is True
    assert "MISSING_GLYPHS" in measured.fallback_reasons


def test_unsupported_emoji_clusters_use_one_disclosed_fallback_em() -> None:
    profile = FontMetricsAuthority().profile()
    for cluster in ("👩\u200d💻", "👍🏽", "🇨🇳"):
        measured = profile.measure(cluster, font_size=10.0)
        assert measured.width == 10.0
        assert measured.fallback_used is True
        assert "MISSING_GLYPHS" in measured.fallback_reasons


def test_variant_fallback_is_explicit() -> None:
    profile = FontMetricsAuthority().profile(weight="bold", style="italic")
    assert (profile.weight, profile.style) == ("normal", "normal")
    assert (profile.requested_weight, profile.requested_style) == ("bold", "italic")
    assert profile.fallback_used is True
    assert set(profile.fallback_reasons) == {"WEIGHT_UNAVAILABLE", "STYLE_UNAVAILABLE"}


def test_graphemes_keep_combining_zwj_variation_regional_and_modifier_sequences() -> None:
    text = "e\u0301👩\u200d💻🇨🇳👍🏽A\ufe0f\r\n中"
    assert list(iter_graphemes(text)) == [
        "e\u0301", "👩\u200d💻", "🇨🇳", "👍🏽", "A\ufe0f", "\r\n", "中",
    ]


def test_combining_marks_are_zero_width_and_do_not_receive_letter_spacing() -> None:
    profile = FontMetricsAuthority().profile()
    plain = profile.measure("A", font_size=12.0)
    marked = profile.measure("A\u0301", font_size=12.0, letter_spacing=3.0)
    assert marked.width == plain.width


def test_caches_are_lru_bounded_and_deterministic() -> None:
    authority = FontMetricsAuthority(
        max_profile_entries=2, max_measure_entries=4, max_grapheme_entries=4,
    )
    profile = authority.profile()
    for text in ("A", "B", "C", "D", "E", "F"):
        profile.measure(text, font_size=10.0)
    for text in ("G", "H", "I", "J", "K"):
        profile.measure(text, font_size=11.0)
    authority.profile(weight="bold")
    authority.profile(style="italic")
    authority.profile(weight="bold", style="italic")
    info = authority.cache_info()
    assert info["profiles"] == 2
    assert info["measurements"] == 4
    assert info["graphemes"] == 4
    assert info["hits"] + info["misses"] > 0
    first = profile.measure("北京市123km", font_size=14.0, letter_spacing=1.0)
    authority.clear_cache()
    second = profile.measure("北京市123km", font_size=14.0, letter_spacing=1.0)
    assert first == second


def test_invalid_measurements_and_resource_failures_are_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    profile = FontMetricsAuthority().profile()
    with pytest.raises(ValueError):
        profile.measure("A", font_size=0)
    with pytest.raises(ValueError):
        profile.measure("A", font_size=10, letter_spacing=float("nan"))
    with pytest.raises(ValueError):
        FontMetricsAuthority(max_measure_entries=0)
    import app.lib.cartography.font_metrics as font_metrics

    monkeypatch.setattr(font_metrics, "BUNDLED_FONT_PATH", Path("/tmp/not-a-controlled-font.ttf"))
    with pytest.raises(FontResourceError):
        FontMetricsAuthority().profile()


def test_long_input_measurement_is_not_cached() -> None:
    authority = FontMetricsAuthority(max_measure_entries=2)
    profile = authority.profile()
    from app.lib.cartography.font_metrics import MAX_CACHED_TEXT_GRAPHEMES

    profile.measure("中" * (MAX_CACHED_TEXT_GRAPHEMES + 1), font_size=10)
    assert authority.cache_info()["measurements"] == 0


def test_measurement_rejects_input_above_hard_code_point_budget() -> None:
    profile = FontMetricsAuthority().profile()
    with pytest.raises(ValueError, match="code points"):
        profile.measure("中" * (MAX_MEASURE_CODE_POINTS + 1), font_size=10)
    with pytest.raises(ValueError, match="code points"):
        profile.missing_glyphs("中" * (MAX_MEASURE_CODE_POINTS + 1))
