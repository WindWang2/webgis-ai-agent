"""scene.terrain 校验错误的恢复提示（Open-6 r5 证据）。

r5：模型 upsert 内联 raster-dem 源后两轮猜错源 id（layer id ≠ 派生
source id），裸错误「references missing raster-dem source 'X'」无任何
恢复路径——本轮终局 pitch=0。修复契约：REF/TYPE 两类错误必须携带
spec 内现有 raster-dem 源清单（零个时如实引导注册路径+派生 id 规则）。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def _validate(mapspec):
    from app.services.mapspec.coordinator import validate
    out = validate(mapspec)
    if isinstance(out, dict):
        return out.get("errors") or []
    return out or []


def test_missing_terrain_source_error_lists_available():
    spec = {
        "sources": {
            "fuji-terrain-dem-source": {"type": "raster-dem", "tiles": ["https://x/{z}/{x}/{y}.png"]},
            "other": {"type": "geojson"},
        },
        "layers": [],
        "scene": {"terrain": {"source": "fuji-terrain-dem", "exaggeration": 1.5}},
    }
    errors = _validate(spec) or []
    terrain_errs = [
        e for e in errors
        if isinstance(e, dict) and e.get("code") == "SCENE_TERRAIN_SOURCE_REF"
    ]
    assert terrain_errs, f"expected SCENE_TERRAIN_SOURCE_REF; got {errors!r}"
    msg = terrain_errs[0]["message"]
    assert "fuji-terrain-dem-source" in msg, (
        f"available raster-dem source id must be listed for recovery; msg={msg!r}"
    )


def test_wrong_type_error_lists_available():
    spec = {
        "sources": {
            "good-dem": {"type": "raster-dem"},
            "compute_terrain_x": {"type": "raster"},
        },
        "layers": [],
        "scene": {"terrain": {"source": "compute_terrain_x"}},
    }
    errors = _validate(spec) or []
    type_errs = [
        e for e in errors
        if isinstance(e, dict) and e.get("code") == "SCENE_TERRAIN_SOURCE_TYPE"
    ]
    assert type_errs, f"expected SCENE_TERRAIN_SOURCE_TYPE; got {errors!r}"
    assert "good-dem" in type_errs[0]["message"]


def test_no_raster_dem_sources_guides_registration():
    spec = {
        "sources": {"only-vector": {"type": "geojson"}},
        "layers": [],
        "scene": {"terrain": {"source": "nope"}},
    }
    errors = _validate(spec) or []
    terrain_errs = [
        e for e in errors
        if isinstance(e, dict) and e.get("code") == "SCENE_TERRAIN_SOURCE_REF"
    ]
    assert terrain_errs
    msg = terrain_errs[0]["message"]
    assert "no raster-dem source exists" in msg
    assert "-source" in msg  # 派生 id 规则披露
