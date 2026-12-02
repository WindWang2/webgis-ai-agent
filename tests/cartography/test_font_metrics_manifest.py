"""The checked-in advance manifest is reproducible and matches the font authority."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.lib.cartography.font_metrics import get_bundled_font_profile

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "app/lib/cartography/fonts/metrics-v1.json"


def test_metrics_manifest_is_reproducible() -> None:
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/generate_cartographic_font_metrics.py"), "--check"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert MANIFEST.read_bytes() == (ROOT / "frontend/lib/label-font-metrics.v1.json").read_bytes()


def test_manifest_advances_match_python_font_profile() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    profile = get_bundled_font_profile()
    for text in ("iii", "WWW", "学校", "成都小学 A4 2026"):
        expected = sum(manifest["advances"][str(ord(character))] for character in text) * 12
        assert profile.measure(text, font_size=12).width == round(expected, 6)
