"""内联声明式 source 对象的类型/内容保留（Open-6 r5 证据）。

r3/r5 双重证据：模型经 webgis_layer_upsert 传
``layer.source = {type: "raster-dem", tiles: [...], encoding: "terrarium"}``
（声明式瓦片源——3D 地形的唯一合法形态），pipeline 归一化只提取 id 而
**丢弃整个声明内容**——source entry 回落默认 ``{"type": "geojson"}``，
派生 ``{layer}-source`` 类型被抹除。后果链：

1. set_map_scene 校验 ``scene.terrain source 'X' is 'raster', expected
   'raster-dem'`` / ``references missing raster-dem source`` 恒拒——
   模型两次正确构造均失败，pitch=0 终局；
2. 同一 defect 在 r3 以「geojson 源指向 .tif」范畴错误形态出现过。

修复契约：layer.source 为 dict 且带声明式内容键时，声明键（type/tiles/
encoding/tileSize/minzoom/maxzoom/url/scheme/bounds/attribution 等）
必须合并进 source entry——identity 键（id/ref/ref_id）除外。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def test_inline_raster_dem_source_content_preserved():
    from app.services.mapspec.pipeline import process_layer_ingestion

    layer = {
        "id": "fuji-terrain-dem",
        "type": "raster",
        "paint": {"raster-opacity": 0.35},
        "source": {
            "type": "raster-dem",
            "tiles": ["https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"],
            "encoding": "terrarium",
            "tileSize": 256,
            "minzoom": 8,
            "maxzoom": 15,
        },
    }
    processed_layer, source_entry, _ = process_layer_ingestion(
        {}, layer, source_data=None
    )
    # 1) id 归一化不变（派生 {layer}-source）
    assert processed_layer["source"] == "fuji-terrain-dem-source"
    # 2) 声明式内容必须存活——type 不得回落 geojson
    assert source_entry.get("type") == "raster-dem", (
        f"declarative source type erased; entry={source_entry!r}"
    )
    assert source_entry.get("tiles") == [
        "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
    ]
    assert source_entry.get("encoding") == "terrarium"
    assert source_entry.get("tileSize") == 256


def test_inline_source_with_explicit_id_keeps_id_and_content():
    from app.services.mapspec.pipeline import process_layer_ingestion

    layer = {
        "id": "hillshade-lyr",
        "type": "raster",
        "source": {
            "id": "my-dem",
            "type": "raster-dem",
            "url": "https://example.com/dem.json",
        },
    }
    processed_layer, source_entry, _ = process_layer_ingestion(
        {}, layer, source_data=None
    )
    assert processed_layer["source"] == "my-dem"
    assert source_entry.get("type") == "raster-dem"
    assert source_entry.get("url") == "https://example.com/dem.json"
    # identity 键不复制进 entry 内容（id 已是表键）
    assert "id" not in source_entry


def test_string_source_regression_unaffected():
    """字符串 source id 的既有行为不回归（默认 geojson 类型保留）。"""
    from app.services.mapspec.pipeline import process_layer_ingestion

    geojson = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}, "properties": {}}
        ],
    }
    processed_layer, source_entry, _ = process_layer_ingestion(
        {}, {"id": "l1", "source": "s1"}, source_data=geojson
    )
    assert processed_layer["source"] == "s1"
    assert source_entry.get("type") == "geojson"
