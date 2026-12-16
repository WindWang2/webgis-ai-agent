"""Unit tests for MapSpec Layer Ingestion Pipeline (app/services/mapspec_layer_pipeline.py)."""
import copy
import numpy as np
from app.services.mapspec_layer_pipeline import process_layer_ingestion


def test_process_layer_ingestion_plain_geojson():
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                "properties": {}
            }
        ]
    }
    layer = {"id": "l1", "source": "s1"}
    mapspec = {}

    processed_layer, source_entry, suggested_view = process_layer_ingestion(
        mapspec, layer, source_data=geojson
    )

    assert processed_layer["id"] == "l1"
    assert source_entry["inlineData"] == geojson
    assert "profile" in source_entry
    assert source_entry["profile"]["featureCount"] == 1
    # Coordinates alone are not authoritative CRS evidence. Unknown CRS must
    # not silently produce a WGS84 camera target.
    assert suggested_view is None


def test_process_layer_ingestion_analysis_result():
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                "properties": {"val": 10}
            }
        ]
    }
    analysis = {
        "success": True,
        "algorithm": "spatial_hotspot",
        "data": geojson,
        "legend_spec": {
            "type": "graduated",
            "field": "val",
            "breaks": [0.0, 10.0, 20.0],
            "palette_colors": ["#0000ff", "#ff0000"]
        }
    }
    layer = {"id": "hotspot_layer", "source": "hotspot_source"}
    mapspec = {}

    processed_layer, source_entry, suggested_view = process_layer_ingestion(
        mapspec, layer, source_data=analysis
    )

    assert processed_layer["id"] == "hotspot_layer"
    assert processed_layer["type"] == "circle"
    assert processed_layer["paint"]["color"]["method"] == "step"
    assert source_entry["inlineData"] == geojson


def test_process_layer_ingestion_raster_payload(tmp_path):
    raster_data = {
        "success": True,
        "algorithm": "ndvi",
        "source_ref": "ref:raster/input",
        "array": np.array([[0.1, 0.5], [0.8, 0.2]], dtype=float),
        "bounds": [120.0, 30.0, 121.0, 31.0],
        "legend_spec": {"type": "continuous", "min": 0, "max": 1, "palette": "RdYlGn"}
    }
    layer = {"id": "ndvi_layer", "source": "ndvi_source"}
    mapspec = {}

    processed_layer, source_entry, suggested_view = process_layer_ingestion(
        mapspec, layer, source_data=raster_data, session_dir=tmp_path
    )

    assert processed_layer["id"] == "ndvi_layer"
    assert processed_layer["type"] == "raster"
    assert source_entry["type"] == "raster"
    assert "imageRef" in source_entry
    assert source_entry["bounds"] == [120.0, 30.0, 121.0, 31.0]
    assert processed_layer["provenance"]["source_ref"] == "ref:raster/input"
    assert processed_layer["provenance"]["result_ref"] == source_entry["imageRef"]
    assert suggested_view is None  # Rasters do not run GeoJSON auto-profiling


def test_process_layer_ingestion_preserves_existing_view():
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                "properties": {}
            }
        ]
    }
    layer = {"id": "l1", "source": "s1"}
    mapspec = {"view": {"center": [0.0, 0.0], "zoom": 1}}

    processed_layer, source_entry, suggested_view = process_layer_ingestion(
        mapspec, layer, source_data=geojson
    )

    # View was already explicitly set (even at origin [0,0]), so no new suggested_view is returned
    assert suggested_view is None


def test_plain_geojson_replacement_clears_stale_raster_source_type():
    geojson = {"type": "FeatureCollection", "features": []}
    mapspec = {
        "sources": {
            "shared": {
                "type": "raster",
                "imageRef": "ref:raster/old",
                "bounds": [0, 0, 1, 1],
            },
        },
    }

    _, source_entry, _ = process_layer_ingestion(
        mapspec,
        {"id": "replacement", "source": "shared"},
        source_data=geojson,
    )

    assert source_entry["type"] == "geojson"
    assert source_entry["inlineData"] == geojson
    assert "imageRef" not in source_entry
    assert "bounds" not in source_entry


def test_process_layer_ingestion_does_not_mutate_mapspec():
    # Purity invariant (Candidate #3): process_layer_ingestion reads mapspec only
    # to seed the source entry's existing keys and never writes back. MapSpecStore
    # remains the sole write authority. Locks the invariant so a future change
    # can't silently reintroduce aliasing mutation (the friction an earlier
    # review flagged, already prevented by the dict(existing_entry) copy).
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                "properties": {}
            }
        ]
    }
    layer = {"id": "l1", "source": "s1"}
    mapspec = {
        "sources": {"s1": {"type": "geojson", "existing": "KEEP"}},
        "view": {"center": [0.0, 0.0], "zoom": 1},
    }
    before = copy.deepcopy(mapspec)

    processed_layer, source_entry, suggested_view = process_layer_ingestion(
        mapspec, layer, source_data=geojson
    )

    # The mapspec document is byte-for-byte unchanged.
    assert mapspec == before
    # The returned source_entry carries the new data + preserved existing key,
    # proving the entry is a copy, not an alias into mapspec["sources"].
    assert "inlineData" in source_entry
    assert source_entry.get("existing") == "KEEP"
    assert "inlineData" not in mapspec["sources"]["s1"]


# ── #2222 回归：显式 ref 载体不被 provenance.result_ref 覆写 ──────────


def test_explicit_ref_carrier_survives_provenance_result_ref():
    """bivariate 提交 source_data={"ref_id": 派生 ref} 时，layer 上遗留的
    provenance.result_ref（上一代分析 ref）不得把 source 载体覆写回去 ——
    否则 paint 引用的派生字段不存在，全部要素透明。"""
    layer = {
        "id": "l1", "source": "s1",
        "provenance": {"result_ref": "ref:analysis_orig"},
    }
    _, source_entry, _ = process_layer_ingestion(
        {}, layer, source_data={"ref_id": "ref:g41display_derived"})
    assert source_entry.get("ref_id") == "ref:g41display_derived"
    assert source_entry.get("ref") == "ref:g41display_derived"


def test_provenance_result_ref_still_applies_without_explicit_ref():
    """无显式 ref 载体时 result_ref 仍是载体回退权威（既有语义不回退）。"""
    layer = {
        "id": "l2", "source": "s2",
        "provenance": {"result_ref": "ref:analysis_orig"},
    }
    _, source_entry, _ = process_layer_ingestion(
        {}, layer,
        source_data={"type": "FeatureCollection", "features": []})
    assert source_entry.get("ref_id") == "ref:analysis_orig"
    assert source_entry.get("ref") == "ref:analysis_orig"


def test_new_inline_carrier_survives_stale_provenance_result_ref():
    """UpsertLayer 以新 inline data 替换既有 ref 载体时，layer 上遗留的上一代
    provenance.result_ref 不得把 entry 改指回旧 ref 并丢弃新数据。"""
    new_data = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [121.0, 31.0]},
                "properties": {"v": 2},
            }
        ],
    }
    mapspec = {
        "sources": {
            "s1": {
                "type": "geojson",
                "ref": "ref:analysis_orig",
                "ref_id": "ref:analysis_orig",
                "data_fingerprint": "ref-sha256:stale",
            },
        },
    }
    layer = {
        "id": "l1", "source": "s1",
        "provenance": {"result_ref": "ref:analysis_orig"},
    }

    _, source_entry, _ = process_layer_ingestion(mapspec, layer, source_data=new_data)

    assert source_entry.get("inlineData") == new_data
    assert "ref" not in source_entry
    assert "ref_id" not in source_entry
    assert not str(source_entry.get("data_fingerprint", "")).startswith("ref-sha256:")



def test_source_object_is_normalized_to_stable_source_id():
    """layer.source 携带 source 对象时，在摄取边界归一为字符串 id。

    QA Case 7 r2：此前 sources.get(dict) 抛 unhashable type，图层创建失败。
    """
    layer, source, _ = process_layer_ingestion(
        {},
        {
            "id": "risk", "type": "fill",
            "source": {"ref_id": "ref:upload-risk", "type": "geojson"},
            "paint": {"fill-opacity": 0.5},
        },
        {"type": "geojson", "ref_id": "ref:upload-risk"},
    )
    assert layer["source"] == "ref:upload-risk"
    assert source["ref_id"] == "ref:upload-risk"


def test_invalid_source_type_is_rejected_clearly():
    import pytest

    with pytest.raises(ValueError, match="layer.source"):
        process_layer_ingestion({}, {"id": "x", "type": "fill", "source": 3})
