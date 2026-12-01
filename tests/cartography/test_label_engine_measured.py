"""Opt-in measured font metrics in the existing deterministic label engine."""
from __future__ import annotations

import pytest

from app.lib.cartography import label_engine
from app.lib.cartography.font_metrics import FontResourceError
from app.lib.cartography.label_engine import LabelEngineInput, LabelFeature, solve_labels

pytestmark = pytest.mark.cartography


def _line_input(text: str, *, profile: str | None = None) -> LabelEngineInput:
    return LabelEngineInput(
        features=[LabelFeature(
            id="road", text=text, kind="line",
            geometry=[[float(index * 10), 0.0] for index in range(101)],
            font_size=12.0,
        )],
        viewport=[-100.0, -100.0, 1100.0, 100.0],
        repeat_distance=0.0,
        typography_profile=profile,
    )


def test_legacy_label_engine_keeps_estimate_based_candidate_counts() -> None:
    narrow = solve_labels(_line_input("iiii"))
    wide = solve_labels(_line_input("WWWW"))
    assert narrow.stats["candidates"] == wide.stats["candidates"]
    assert "diagnostics" not in narrow.model_dump()


def test_measured_profile_changes_line_candidates_using_real_advances() -> None:
    narrow = solve_labels(_line_input("iiii", profile="bundled-noto-v1"))
    wide = solve_labels(_line_input("WWWW", profile="bundled-noto-v1"))
    assert narrow.stats["candidates"] > wide.stats["candidates"]
    assert narrow.stats["missing_glyph_labels"] == 0


def test_measured_profile_reports_missing_glyphs_without_silent_tofu() -> None:
    result = solve_labels(_line_input("学校😀", profile="bundled-noto-v1"))
    diagnostic = next(item for item in result.diagnostics if item["code"] == "missing_glyphs")
    assert diagnostic["feature_id"] == "road"
    assert diagnostic["glyphs"] == ["😀"]
    assert diagnostic["fallback_used"] is True
    assert result.stats["missing_glyph_labels"] == 1


def test_requested_font_failure_is_typed_and_never_falls_back_to_estimates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable() -> None:
        raise FontResourceError("bundled font is unavailable")

    monkeypatch.setattr(label_engine, "get_bundled_font_profile", unavailable)
    result = solve_labels(_line_input("学校", profile="bundled-noto-v1"))
    assert result.placements == []
    assert result.suppressed[0].reason == "font_resource_unavailable"
    assert result.diagnostics[0]["code"] == "font_resource_unavailable"
    assert result.diagnostics[0]["severity"] == "error"
