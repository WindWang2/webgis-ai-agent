"""Measured label layout contracts with Pillow-derived width oracles."""
from __future__ import annotations

import pytest
from PIL import ImageFont

from app.lib.cartography.font_metrics import (
    BUNDLED_FONT_PATH, MAX_MEASURE_CODE_POINTS, FontMetricsAuthority,
)
from app.lib.cartography.label_typography import (
    estimate_label_box,
    fit_label_text,
    fit_label_text_layout,
    measure_label_layout,
    wrap_label_multilingual,
    wrap_label_text,
    wrap_label_text_layout,
)

pytestmark = pytest.mark.cartography


@pytest.fixture(scope="module")
def profile():
    return FontMetricsAuthority().profile()


def _width(text: str, size: float, spacing: float = 0.0) -> float:
    font = ImageFont.truetype(str(BUNDLED_FONT_PATH), round(size * 100))
    # Independent unshaped oracle for these non-emoji examples.
    return sum(font.getlength(ch) / 100 for ch in text) + spacing * max(0, len(text) - 1)


def test_measured_apis_reject_nonfinite_or_negative_geometry(profile) -> None:
    with pytest.raises(ValueError, match="finite"):
        measure_label_layout("AAAA", font_size=1e308, font_profile=profile)
    with pytest.raises(ValueError, match="finite"):
        measure_label_layout("A", font_size=10, line_height=1e308, halo=1e308, font_profile=profile)
    with pytest.raises(ValueError, match="non-negative"):
        profile.measure("AB", font_size=10, letter_spacing=-100)


def test_tiny_shrink_step_is_rejected_instead_of_hanging() -> None:
    with pytest.raises(ValueError, match="4096"):
        wrap_label_text_layout(
            "unfittable", max_width=1, max_lines=1, font_size=10,
            min_font_size=1, shrink_step=1e-300,
        )


def test_wrapping_uses_linear_measurement_calls_at_the_text_budget(
    profile, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.lib.cartography import label_typography

    calls = 0
    original = label_typography._line_width

    def counted(*args, **kwargs) -> float:
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(label_typography, "_line_width", counted)
    result = wrap_label_text_layout(
        "中" * MAX_MEASURE_CODE_POINTS, max_width=100000, max_lines=2,
        font_size=10, font_profile=profile,
    )
    assert result.truncated is False
    assert calls < MAX_MEASURE_CODE_POINTS * 4


def test_explicit_measurement_normalizes_crlf_metadata_across_twins(profile) -> None:
    layout = measure_label_layout("A\r\nB", font_profile=profile)
    assert layout.lines == ("A", "B")
    assert layout.visible_text == "A\nB"
    assert layout.source_text == "A\r\nB"


def test_measured_vertical_box_contains_ascent_and_descent(profile) -> None:
    layout = measure_label_layout("Ag", font_size=12, font_profile=profile)
    assert layout.height >= layout.ascent - layout.descent
    assert layout.baseline_offset >= layout.ascent
    assert layout.line_extent >= layout.ascent - layout.descent
    halo_layout = measure_label_layout("Ag", font_size=12, font_profile=profile, halo=2)
    assert halo_layout.baseline_offset == pytest.approx(2 + layout.baseline_offset)


def test_measured_apis_enforce_text_budget_without_a_font_profile() -> None:
    text = "A" * (MAX_MEASURE_CODE_POINTS + 1)
    with pytest.raises(ValueError, match="code points"):
        measure_label_layout(text)
    with pytest.raises(ValueError, match="code points"):
        wrap_label_text_layout(text, max_width=10, max_lines=2)


def test_cjk_number_units_remain_coherent() -> None:
    for text, token in (("面积12平方公里", "12平方公里"), ("温度25摄氏度", "25摄氏度")):
        result = wrap_label_text_layout(text, max_width=30, max_lines=5, font_size=10)
        assert token in "".join(result.lines)


def test_cjk_number_units_remain_coherent_ts_parity_fixture() -> None:
    # The TS measured test uses the same expected tokens and width adapter.
    assert "12平方公里" in "".join(wrap_label_text_layout(
        "面积12平方公里", max_width=30, max_lines=5, font_size=10,
    ).lines)


def test_legacy_defaults_remain_byte_for_byte_compatible() -> None:
    assert estimate_label_box("ABCD", 12.0) == pytest.approx((28.8, 14.4))
    assert estimate_label_box("A中\n北京", 12.0) == pytest.approx((24.0, 28.8))
    assert fit_label_text("北京市", max_chars=2) == ("北…", True)
    assert wrap_label_text("hello", max_chars=3, max_lines=2) == ["hel", "lo"]
    assert wrap_label_multilingual("Central Park West Side", max_chars=12) == [
        "Central Park", "West Side",
    ]
    assert wrap_label_multilingual("   ", wrap_mode="latin_word") == [""]


def test_measured_box_uses_font_metrics_and_layout_metadata(profile) -> None:
    text = "A中0km"
    width, height = estimate_label_box(
        text, 17.0, font_profile=profile, letter_spacing=0.75,
        line_height=1.4, halo=2.0,
    )
    assert width == pytest.approx(_width(text, 17.0, 0.75) + 4.0, abs=1e-3)
    expected_extent = max(17.0 * 1.4, profile.ascent / profile.upem * 17.0 - profile.descent / profile.upem * 17.0)
    assert height == pytest.approx(expected_extent + 4.0)
    layout = measure_label_layout(
        text, font_size=17.0, font_profile=profile, letter_spacing=0.75,
        line_height=1.4, halo=2.0, rotation_deg=30.0,
        alignment="center", baseline="middle",
    )
    assert layout.alignment == "center" and layout.baseline == "middle"
    assert layout.rotation_deg == 30.0
    assert layout.ascent == pytest.approx(19.72)
    assert layout.descent == pytest.approx(-4.896)
    assert layout.box[2] - layout.box[0] > layout.width
    rotated_width, rotated_height = estimate_label_box(
        text, 17.0, font_profile=profile, letter_spacing=0.75,
        line_height=1.4, halo=2.0, rotation_deg=30.0,
    )
    assert rotated_width == pytest.approx(layout.box[2] - layout.box[0])
    assert rotated_height == pytest.approx(layout.box[3] - layout.box[1])
    assert layout.font_identity["font_id"] == "noto-sans-sc-embedded"


def test_cjk_wrap_never_starts_with_closing_or_ends_with_opening_punctuation(profile) -> None:
    result = wrap_label_text_layout(
        "北京，上海。", max_width=_width("北京，", 10), max_lines=2,
        font_size=10, font_profile=profile,
    )
    assert result.lines == ("北京，", "上海。")
    assert result.truncated is False and result.overflow is False
    quoted = wrap_label_text_layout(
        "“你好”世界", max_width=_width("“你好”", 10), max_lines=2,
        font_size=10, font_profile=profile,
    )
    assert quoted.lines[0] == "“你好”"
    assert quoted.lines[1] == "世界"


def test_latin_word_integrity_and_number_unit_coherence(profile) -> None:
    latin = wrap_label_text_layout(
        "Central Park West", max_width=_width("Central Park", 10), max_lines=2,
        font_size=10, font_profile=profile, wrap_mode="latin_word",
    )
    assert latin.lines == ("Central Park", "West")
    units = wrap_label_text_layout(
        "距离12.5km剩余", max_width=_width("距离12.5km", 10), max_lines=2,
        font_size=10, font_profile=profile,
    )
    assert units.lines == ("距离12.5km", "剩余")
    spaced_units = wrap_label_text_layout(
        "距离12 km剩余", max_width=_width("距离12", 10), max_lines=3,
        font_size=10, font_profile=profile,
    )
    assert spaced_units.lines == ("距离", "12 km", "剩余")
    assert units == wrap_label_text_layout(
        "距离12.5km剩余", max_width=_width("距离12.5km", 10), max_lines=2,
        font_size=10, font_profile=profile,
    )


def test_long_words_are_split_only_at_graphemes_without_semantic_loss(profile) -> None:
    word = "Supercalifragilistic"
    result = wrap_label_text_layout(
        word, max_width=_width("Supercali", 10), max_lines=20,
        font_size=10, font_profile=profile, wrap_mode="latin_word",
    )
    assert result.truncated is False
    assert result.omitted_text == ""
    assert "".join(result.lines) == word
    assert all(_width(line, 10) <= _width("Supercali", 10) + 1e-3 for line in result.lines)


def test_combining_zwj_variation_and_regional_clusters_are_not_split(profile) -> None:
    clusters = ["e\u0301", "👩\u200d💻", "🇨🇳", "A\ufe0f"]
    for cluster in clusters:
        result = wrap_label_text_layout(
            cluster + cluster, max_width=profile.measure(cluster + cluster, font_size=10).width,
            max_lines=1, font_size=10, font_profile=profile,
        )
        assert result.lines == (cluster + cluster,)
        assert result.truncated is False


def test_missing_emoji_and_no_space_failure_are_visible(profile) -> None:
    result = wrap_label_text_layout(
        "😀", max_width=5.0, max_lines=1, font_size=10, font_profile=profile,
    )
    assert result.lines == ("😀",)
    assert result.overflow is True
    assert result.truncated is False and result.omitted_text == ""
    assert result.missing_glyphs == ("😀",)
    assert result.fallback_used is True
    with pytest.raises(ValueError):
        wrap_label_text_layout("A", max_width=0, font_profile=profile)


def test_ellipsis_truncation_reports_exact_omitted_semantic_text(profile) -> None:
    result = wrap_label_text_layout(
        "abcdefghij", max_width=_width("abc…", 10), max_lines=1,
        font_size=10, font_profile=profile, ellipsis="…",
    )
    assert result.lines == ("abc…",)
    assert result.truncated is True and result.overflow is True
    assert result.omitted_text == "defghij"
    assert result.truncated_graphemes == 7
    fitted = fit_label_text_layout(
        "abcdefghij", max_width=_width("abc…", 10), font_size=10,
        font_profile=profile, ellipsis="…",
    )
    assert fitted.lines == ("abc…",) and fitted.omitted_text == "defghij"


def test_min_font_size_shrinks_only_when_it_can_preserve_semantics(profile) -> None:
    text = "北京市中心"
    result = wrap_label_text_layout(
        text, max_width=_width("北京市中心", 6), max_lines=1,
        font_size=10, min_font_size=6, shrink_step=2, font_profile=profile,
    )
    assert result.lines == (text,)
    assert result.applied_font_size == 6
    assert result.truncated is False
    blocked = wrap_label_text_layout(
        text, max_width=_width("北京市中心", 6), max_lines=1,
        font_size=10, min_font_size=8, shrink_step=1, font_profile=profile,
    )
    assert blocked.applied_font_size == 8
    assert blocked.truncated is True
    assert blocked.omitted_text


def test_explicit_newlines_and_empty_text_have_deterministic_layout(profile) -> None:
    result = wrap_label_text_layout(
        "A\n\n北京", max_width=100, max_lines=2, font_size=10, font_profile=profile,
    )
    assert result.lines == ("A", "北京…")
    assert result.truncated is True and result.overflow is True
    assert result.omitted_text == "\n"
    empty = wrap_label_text_layout("", max_width=100, font_size=10, font_profile=profile)
    assert empty.lines == ("",) and empty.height == empty.line_extent
    assert empty.truncated is False and empty.omitted_text == ""


def test_optional_profile_on_existing_functions_is_additive(profile) -> None:
    text = "Central Park West"
    expected = wrap_label_text_layout(
        text, max_width=_width("Central Park", 10), max_lines=2,
        font_size=10, font_profile=profile,
    ).lines
    assert wrap_label_multilingual(
        text, max_chars=100, max_lines=2, font_profile=profile,
        max_width=_width("Central Park", 10), font_size=10,
    ) == list(expected)
    assert wrap_label_text(
        text, max_chars=100, max_lines=2, font_profile=profile,
        max_width=_width("Central Park", 10), font_size=10,
    ) == list(expected)
    assert fit_label_text(
        text, max_chars=100, font_profile=profile,
        max_width=_width("Central Park…", 10), font_size=10,
    )[0] == "Central Park…"


def test_invalid_layout_options_fail_explicitly(profile) -> None:
    with pytest.raises(ValueError):
        wrap_label_text_layout("A", max_width=10, font_size=0, font_profile=profile)
    with pytest.raises(ValueError):
        wrap_label_text_layout("A", max_width=10, font_size=10, min_font_size=11, font_profile=profile)
    with pytest.raises(ValueError):
        wrap_label_text_layout("A", max_width=10, font_size=10, line_height=0, font_profile=profile)
    with pytest.raises(ValueError):
        measure_label_layout("A", font_size=10, font_profile=profile, alignment="diagonal")
