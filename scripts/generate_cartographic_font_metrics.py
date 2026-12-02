#!/usr/bin/env python3
"""Generate the deterministic bundled-font advance manifest used by Python/TS."""
from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
FONT_PATH = ROOT / "app/lib/cartography/fonts/NotoSansSC-Regular-subset.ttf"
OUTPUT_PATH = ROOT / "app/lib/cartography/fonts/metrics-v1.json"
FRONTEND_OUTPUT_PATH = ROOT / "frontend/lib/label-font-metrics.v1.json"
EXPECTED_SHA256 = "e663ffa46b7db86f2be8eb6a88f111c19307d6f4a72e71b64bf137fa4eb1fcc7"


def build_manifest() -> bytes:
    raw = FONT_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED_SHA256:
        raise SystemExit("bundled font hash does not match metrics-v1 pin")
    font = TTFONT_BYTES(raw)
    cmap = font.getBestCmap() or {}
    hmtx = font["hmtx"]
    upem = int(font["head"].unitsPerEm)
    advances = {
        str(code_point): round(float(hmtx[glyph_name][0]) / upem, 6)
        for code_point, glyph_name in sorted(cmap.items())
    }
    wide_ranges: list[list[int]] = []
    range_start = -1
    for code_point in range(0x110000):
        if unicodedata.east_asian_width(chr(code_point)) in {"W", "F"}:
            if range_start < 0:
                range_start = code_point
        elif range_start >= 0:
            wide_ranges.append([range_start, code_point - 1])
            range_start = -1
    if range_start >= 0:
        wide_ranges.append([range_start, 0x10FFFF])
    manifest = {
        "schema_version": "cartographic_font_metrics.v1",
        "font_id": "noto-sans-sc-embedded",
        "family": "Noto Sans SC",
        "weight": "normal",
        "style": "normal",
        "sha256": EXPECTED_SHA256,
        "upem": upem,
        "ascent": float(font["hhea"].ascent),
        "descent": float(font["hhea"].descent),
        "glyph_count": int(font["maxp"].numGlyphs),
        "codepoint_count": len(cmap),
        "wide_ranges": wide_ranges,
        "advances": advances,
    }
    return (json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def TTFONT_BYTES(raw: bytes):
    from io import BytesIO

    return TTFont(BytesIO(raw), lazy=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify the checked-in manifest")
    args = parser.parse_args()
    payload = build_manifest()
    if args.check:
        for path in (OUTPUT_PATH, FRONTEND_OUTPUT_PATH):
            if not path.exists() or path.read_bytes().replace(b"\r\n", b"\n") != payload:
                raise SystemExit(f"{path} is missing or stale; run scripts/generate_cartographic_font_metrics.py")
        print(f"metrics-v1.json verified: {len(payload)} bytes")
        return 0
    OUTPUT_PATH.write_bytes(payload)
    FRONTEND_OUTPUT_PATH.write_bytes(payload)
    print(f"wrote {OUTPUT_PATH} and {FRONTEND_OUTPUT_PATH}: {len(payload)} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
