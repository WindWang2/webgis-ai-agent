"""Measured typography publication journey — synthetic Chengdu fixture.

This is a real service/compiler/renderer/artifact path, not a mocked component
test. SVG, PDF and PNG are read back with independent parsers. The fixture is
synthetic and contains no production data.
"""
from __future__ import annotations

import copy
import io
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from app.lib.cartography.print_layout_schema import empty_print_layout
from app.lib.cartography.publication_ir import PAGE_PROFILES
from app.services.gis_world_state.mutation import apply_gis_mutation
from app.services.mapspec.intents import SetLayoutIntent, UpsertLayerIntent
from app.services.mapspec_store import mapspec_store
from app.services.print_layout_authoring import service

DISTRICT_NAMES = ("锦江区", "青羊区", "金牛区", "武侯区", "成华区")
TITLE = "成都市小学分布与行政区名注记（合成数据）"
SUBTITLE = "固定画幅下的中文、图例与数据来源一致性验证"
ATTRIBUTION = "数据来源：本地合成 fixture（非真实生产数据）"
LEGEND_LABELS = ("公办小学", "民办小学")


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path: Path):
    import app.services.mapspec.store as store_module
    from app.core.config import settings

    monkeypatch.setattr(store_module, "BASE_STORAGE_DIR", tmp_path / "mapspec")
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")


def _districts() -> dict:
    features = []
    for index, name in enumerate(DISTRICT_NAMES):
        col = index % 3
        row = index // 3
        west = 103.82 + col * 0.14
        south = 30.42 + row * 0.16
        east = west + 0.12
        north = south + 0.14
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [
                (west + east) / 2.0, (south + north) / 2.0,
            ]},
            "properties": {"name": name, "district_id": f"district-{index + 1}"},
        })
    return {"type": "FeatureCollection", "features": features}


def _schools() -> dict:
    features = []
    for index in range(20):
        col = index % 5
        row = index // 5
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [
                103.84 + col * 0.082 + (row % 2) * 0.006,
                30.45 + row * 0.058,
            ]},
            "properties": {
                "name": f"合成小学{index + 1:02d}",
                "district": DISTRICT_NAMES[index % len(DISTRICT_NAMES)],
                "kind": "public" if index % 2 == 0 else "private",
            },
        })
    return {"type": "FeatureCollection", "features": features}


def _print_plan(profile: str) -> dict:
    width, height = PAGE_PROFILES[profile]
    plan = empty_print_layout(profile)
    components = {component["id"]: component for component in plan["components"]}
    components["title"]["frame"] = {
        "x": 15.0, "y": 10.0, "width": width - 30.0, "height": 20.0,
    }
    components["title"]["text"] = {"mode": "literal", "value": TITLE}
    components["map"]["frame"] = {
        "x": 10.0, "y": 38.0, "width": width - 20.0, "height": height - 103.0,
    }
    components["legend"]["frame"] = {
        "x": 15.0, "y": height - 42.0,
        "width": min(110.0, width - 110.0), "height": 28.0,
    }
    components["legend"]["legend"]["columns"] = 2
    components["scale"]["frame"] = {
        "x": width - 87.0, "y": height - 24.0, "width": 72.0, "height": 12.0,
    }
    components["attribution"]["frame"] = {
        "x": 15.0, "y": height - 12.0, "width": width - 30.0, "height": 5.0,
    }
    components["attribution"]["text"] = {"mode": "literal", "value": ATTRIBUTION}
    plan["components"].append({
        "id": "subtitle", "kind": "subtitle", "z": 1,
        "locked": False, "visible": True,
        "frame": {"x": 15.0, "y": 30.0, "width": width - 30.0, "height": 6.0},
        "typography": {
            "font_id": "noto-sans-sc-embedded", "size_pt": 10.0,
            "line_height": 1.2, "weight": "normal", "style": "normal",
            "align": "left", "letter_spacing_pt": 0.0, "color": "#475569",
            "wrap_mode": "word", "overflow_policy": "expand",
        },
        "text": {"mode": "literal", "value": SUBTITLE},
    })
    return plan


async def _seed(profile: str) -> tuple[str, int, int]:
    session_id = "typography-journey-" + uuid.uuid4().hex[:10]
    width, height = PAGE_PROFILES[profile]
    await mapspec_store.init_project(
        session_id,
        view={
            "center": [104.05, 30.55], "zoom": 10.0,
            "bounds": [103.78, 30.38, 104.32, 30.82],
        },
    )
    revision = int((await service.inspect(session_id))["mapspec_revision"])
    districts = _districts()
    schools = _schools()
    layers = [
        ({
            "id": "districts", "type": "circle", "source": "districts-source",
            "paint": {"circle-radius": 5, "circle-color": "#2563eb"},
            "label": {"field": "name", "mode": "all"},
        }, districts),
        ({
            "id": "schools", "type": "circle", "source": "schools-source",
            "paint": {"circle-radius": 4, "circle-color": "#dc2626"},
            "label": {"field": "name", "mode": "top_n", "topN": 8,
                      "priorityField": "kind"},
            "legend_spec": {
                "type": "categorical", "title": "学校类型", "unit": "所",
                "categories": [
                    {"key": "public", "color": "#dc2626", "label": LEGEND_LABELS[0]},
                    {"key": "private", "color": "#2563eb", "label": LEGEND_LABELS[1]},
                ],
            },
        }, schools),
    ]
    for layer, feature_collection in layers:
        result = await apply_gis_mutation(
            session_id,
            UpsertLayerIntent(layer=layer, source_data=feature_collection),
            origin="user",
            actor="test:typography-journey",
            expected_revision=revision,
        )
        assert not result.is_error, result.error_msg
        revision = int(result.mutation_revision)

    components = [
        {"id": "title", "type": "title", "enabled": True,
         "options": {"text": TITLE}},
        {"id": "subtitle", "type": "subtitle", "enabled": True,
         "options": {"text": SUBTITLE}},
        {"id": "legend", "type": "legend", "enabled": True,
         "options": {"layerId": "schools"}},
        {"id": "scale", "type": "scale_bar", "enabled": True},
        {"id": "attribution", "type": "attribution", "enabled": True,
         "options": {"text": ATTRIBUTION}},
    ]
    result = await apply_gis_mutation(
        session_id,
        SetLayoutIntent(
            components=components,
            print_layout=_print_plan(profile),
            labels={"collision": "deterministic", "obstaclePolicy": "geometry_v1"},
        ),
        origin="user",
        actor="test:typography-journey",
        expected_revision=revision,
    )
    assert not result.is_error, result.error_msg
    return session_id, int(result.mutation_revision), len(schools["features"])


def _svg_text(svg: str) -> str:
    root = ET.fromstring(svg)
    return "\n".join(
        "".join(element.itertext())
        for element in root.iter()
        if element.tag.endswith("text")
    )


def _normalized(text: str) -> str:
    return "".join(text.split())


def _read_export(filename: str) -> bytes:
    from app.services.export_paths import exports_root

    return (exports_root() / filename).read_bytes()


@pytest.mark.parametrize("profile", ["a4_landscape", "a4_portrait", "a3_landscape"])
async def test_measured_typography_cross_format_publication_journey(profile: str):
    session_id, revision, school_count = await _seed(profile)
    assert school_count == 20
    assert await mapspec_store.get_mapspec(session_id) is not None
    inspection = await service.inspect(session_id)
    typography = {item["component_id"]: item for item in inspection["typography"]}
    assert typography["title"]["font"]["requested_font_id"] == "noto-sans-sc-embedded"
    assert typography["title"]["text"]["truncated"] is False
    assert inspection["validation"]["ok"] is True

    preview = await service.preview(session_id, dpi=150, include_svg=True)
    assert preview["success"] is True, preview
    preview_text = _normalized(_svg_text(preview["svg"]))
    expected_text = (TITLE, SUBTITLE, ATTRIBUTION, *DISTRICT_NAMES, *LEGEND_LABELS)
    for text in expected_text:
        assert _normalized(text) in preview_text, (profile, text)

    exported: dict[str, bytes] = {}
    for fmt in ("svg", "pdf", "png"):
        receipt = await service.submit_export(session_id, fmt=fmt, dpi=150)
        assert receipt["success"] is True, (profile, fmt, receipt)
        assert receipt["checksum"]
        assert receipt["verification"]["ok"] is True, receipt["verification"]
        exported[fmt] = _read_export(receipt["filename"])

    width_mm, height_mm = PAGE_PROFILES[profile]
    svg_root = ET.fromstring(exported["svg"].decode("utf-8"))
    assert svg_root.get("width", "").endswith("mm")
    assert svg_root.get("height", "").endswith("mm")
    svg_text = _normalized(_svg_text(exported["svg"].decode("utf-8")))
    for text in expected_text:
        assert _normalized(text) in svg_text, (profile, "svg", text)

    pdf_reader = PdfReader(io.BytesIO(exported["pdf"]))
    assert len(pdf_reader.pages) == 1
    pt_per_mm = 72.0 / 25.4
    box = pdf_reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(width_mm * pt_per_mm, abs=0.5)
    assert float(box.height) == pytest.approx(height_mm * pt_per_mm, abs=0.5)
    pdf_text = _normalized("\n".join(page.extract_text() or "" for page in pdf_reader.pages))
    for text in expected_text:
        assert _normalized(text) in pdf_text, (profile, "pdf", text)

    with Image.open(io.BytesIO(exported["png"])) as image:
        assert image.format == "PNG"
        expected_size = (
            round(width_mm * 150 / 25.4),
            round(height_mm * 150 / 25.4),
        )
        assert image.size == expected_size
        extrema = image.convert("RGB").getextrema()
        assert any(low != high for low, high in extrema), "PNG must not be blank"

    # The fixture count and committed revision are unchanged by read-only export.
    document = await mapspec_store.get_mapspec(session_id)
    assert document is not None
    assert int((await service.inspect(session_id))["mapspec_revision"]) == revision


async def test_error_render_diagnostic_blocks_paper_export(monkeypatch):
    from types import SimpleNamespace
    from app.services import mapspec_to_svg

    session_id, _revision, _count = await _seed("a4_landscape")
    monkeypatch.setattr(mapspec_to_svg, "compile_mapspec_to_svg_detailed", lambda *args, **kwargs: SimpleNamespace(
        diagnostics=[{"code": "invalid_metrics", "severity": "error", "detail": "label=bad"}],
        print_layout_receipt={"status": "compiled"},
    ))
    preview = await service.preview(session_id, dpi=150, include_svg=False)
    assert preview["success"] is False
    assert preview["code"] == "RENDER_DIAGNOSTIC_BLOCKED"
    exported = await service.submit_export(session_id, fmt="svg", dpi=150)
    assert exported["success"] is False
    assert exported["code"] == "RENDER_DIAGNOSTIC_BLOCKED"
    assert exported["diagnostics"][0]["code"] == "invalid_metrics"


@pytest.mark.parametrize("variant,title_size,subtitle_size", [
    ("academic", 22.0, 10.0),
    ("report", 18.0, 9.0),
    ("presentation", 16.0, 8.0),
])
async def test_existing_print_template_authoring_preserves_three_typography_profiles(
    variant: str, title_size: float, subtitle_size: float,
):
    """Three real templates use the existing save/apply seam, not a new library."""
    session_id, revision, _count = await _seed("a4_landscape")
    document = await mapspec_store.get_mapspec(session_id)
    assert document is not None
    plan = service.plan_of(document)
    assert plan is not None
    components = copy.deepcopy(plan["components"])
    by_id = {component["id"]: component for component in components}
    by_id["title"]["typography"]["size_pt"] = title_size
    by_id["subtitle"]["typography"]["size_pt"] = subtitle_size
    template_id = f"tpl:typography-{variant}"

    saved = await service.apply(session_id, {"operations": [{
        "op": "save_template", "template_id": template_id, "name": variant,
        "paper_profile": "a4_landscape", "components": components,
    }]}, expected_revision=revision)
    assert saved["committed"] is True, saved
    revision = int(saved["mutation_revision"])

    changed = await service.apply(session_id, {"operations": [{
        "op": "set_typography", "component_ids": ["title"],
        "typography": {"size_pt": 30.0},
    }]}, expected_revision=revision)
    assert changed["committed"] is True, changed
    revision = int(changed["mutation_revision"])

    applied = await service.apply(session_id, {"operations": [{
        "op": "apply_template", "template_id": template_id,
    }]}, expected_revision=revision)
    assert applied["committed"] is True, applied
    inspection = await service.inspect(session_id)
    plan_components = {item["id"]: item for item in inspection["plan"]["components"]}
    assert plan_components["title"]["typography"]["size_pt"] == title_size
    assert plan_components["subtitle"]["typography"]["size_pt"] == subtitle_size

    preview = await service.preview(session_id, dpi=120, include_svg=True)
    assert preview["success"] is True, preview
    assert TITLE in _svg_text(preview["svg"])
    for fmt in ("svg", "pdf", "png"):
        exported = await service.submit_export(session_id, fmt=fmt, dpi=120)
        assert exported["success"] is True, (variant, fmt, exported)
        assert exported["verification"]["ok"] is True


async def test_missing_glyph_is_disclosed_in_preview_and_real_artifact_evidence():
    session_id, revision, _count = await _seed("a4_landscape")
    applied = await service.apply(
        session_id,
        {"operations": [{
            "op": "set_text", "component_ids": ["title"],
            "text": {"mode": "literal", "value": "成都学校分布😀"},
        }]},
        expected_revision=revision,
    )
    assert applied["committed"] is True, applied

    preview = await service.preview(session_id, dpi=150, include_svg=False)
    assert preview["success"] is True, preview
    assert any(item.get("code") == "MISSING_GLYPHS" for item in preview["warnings"])

    exported = await service.submit_export(session_id, fmt="svg", dpi=150)
    assert exported["success"] is True, exported
    rows = exported["verification"]["rows"]
    coverage = next(row for row in rows if row["check"] == "typography_font_coverage")
    assert coverage["ok"] is False and coverage["severity"] == "warning"
    assert coverage["detail"]["component_id"] == "title"
    assert coverage["detail"]["missing_glyphs"] == ["😀"]
    assert coverage["detail"]["measure_source"] == "fontTools:cmap+hmtx"
