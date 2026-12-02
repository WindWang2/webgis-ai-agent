"""Opt-in measured metrics in the existing export collision twin."""
from __future__ import annotations

import pytest

from app.lib.cartography.font_metrics import get_bundled_font_profile
from app.lib.cartography.label_collision import CollisionLabel, solve_export_labels

pytestmark = pytest.mark.cartography


def _label(text: str) -> CollisionLabel:
    return CollisionLabel(id="label", text=text, kind="point", x=10.0, y=50.0, font_size=12.0)


def test_legacy_collision_path_keeps_estimate_based_placement() -> None:
    result = solve_export_labels([_label("WWW")], [0.0, 0.0, 25.0, 100.0])
    assert result.placements[0].status == "placed"
    assert "missing_glyph_labels" not in result.stats
    assert result.diagnostics == []


def test_measured_profile_uses_real_advances_for_viewport_rejection() -> None:
    profile = get_bundled_font_profile()
    wide = solve_export_labels(
        [_label("WWW")], [0.0, 0.0, 25.0, 100.0], font_profile=profile,
    )
    narrow = solve_export_labels(
        [_label("iii")], [0.0, 0.0, 25.0, 100.0], font_profile=profile,
    )
    assert wide.placements[0].status == "suppressed"
    assert narrow.placements[0].status == "placed"
    assert wide.stats["missing_glyph_labels"] == 0


def test_halo_clearance_is_part_of_collision_box() -> None:
    profile = get_bundled_font_profile()
    label = CollisionLabel(
        id="halo", text="A", kind="point", x=10.0, y=50.0,
        font_size=12.0, halo=10.0,
    )
    result = solve_export_labels(
        [label], [0.0, 0.0, 25.0, 100.0], font_profile=profile,
    )
    assert result.placements[0].status == "suppressed"


def test_measured_profile_emits_bounded_missing_glyph_diagnostic() -> None:
    result = solve_export_labels(
        [_label("学校😀")], [0.0, 0.0, 100.0, 100.0],
        font_profile=get_bundled_font_profile(),
    )
    diagnostic = next(item for item in result.diagnostics if item["code"] == "missing_glyphs")
    assert diagnostic["label_id"] == "label"
    assert diagnostic["glyphs"] == ["😀"]
    assert diagnostic["fallback_used"] is True
    assert result.stats["missing_glyph_labels"] == 1
