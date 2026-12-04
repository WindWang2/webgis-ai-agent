"""Adversarial typography inputs stay bounded and cannot become SVG control flow."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from app.lib.cartography.font_metrics import MAX_MEASURE_CODE_POINTS, get_bundled_font_profile
from app.lib.cartography.print_layout_schema import empty_print_layout
from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed

pytestmark = pytest.mark.cartography


def test_label_text_is_escaped_and_cannot_inject_svg_script():
    malicious = '</text><script>alert(1)</script>&"'
    document = {
        "version": "2.1",
        "sources": {
            "points": {
                "type": "geojson",
                "inlineData": {
                    "type": "FeatureCollection",
                    "features": [{
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [104.0, 30.5]},
                        "properties": {"name": malicious},
                    }],
                },
            },
        },
        "layers": [{
            "id": "points", "type": "circle", "source": "points",
            "paint": {"circle-radius": 4}, "label": {"field": "name", "mode": "all"},
        }],
        "layout": {
            "components": [],
            "print_layout": empty_print_layout(),
        },
        "view": {"center": [104.0, 30.5], "zoom": 10,
                 "bounds": [103.5, 30.0, 104.5, 31.0]},
    }
    compiled = compile_mapspec_to_svg_detailed(
        document,
        target_dpi=150,
        width=1188,
        height=840,
        include_chrome=True,
        bounds=document["view"]["bounds"],
        print_layout=document["layout"]["print_layout"],
        paper_mm=(297.0, 210.0),
    )
    root = ET.fromstring(compiled.svg)
    assert not root.findall(".//script")
    text_content = "".join(element.text or "" for element in root.iter() if element.tag.endswith("text"))
    assert "<script>alert(1)</script>" in text_content


def test_map_label_letter_spacing_is_rendered_and_measured() -> None:
    document = {
        "version": "2.1",
        "sources": {"points": {"type": "geojson", "inlineData": {
            "type": "FeatureCollection", "features": [{
                "type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0, 30.5]},
                "properties": {"id": "s1", "name": "成都小学"},
            }],
        }}},
        "layers": [{
            "id": "points", "type": "circle", "source": "points",
            "label": {"field": "name", "mode": "all",
                      "authoring": {"overrides": [{"featureId": "s1", "pinned": True}]}},
            "layout": {"text-size": 12, "text-letter-spacing": 2},
            "paint": {"text-color": "#1e293b", "circle-radius": 4},
        }],
        "layout": {
            "labels": {"collision": "deterministic"},
            "print_layout": empty_print_layout(),
        },
        "view": {"center": [104.0, 30.5], "zoom": 10,
                 "bounds": [103.5, 30.0, 104.5, 31.0]},
    }
    compiled = compile_mapspec_to_svg_detailed(
        document, target_dpi=72, width=600, height=400, include_chrome=True,
        bounds=document["view"]["bounds"],
        print_layout=document["layout"]["print_layout"], paper_mm=(297.0, 210.0),
    )
    assert 'letter-spacing="2"' in compiled.svg


def test_font_metrics_reject_oversized_text_before_measurement():
    profile = get_bundled_font_profile()
    with pytest.raises(ValueError, match="code points"):
        profile.measure("中" * (MAX_MEASURE_CODE_POINTS + 1), font_size=12)
