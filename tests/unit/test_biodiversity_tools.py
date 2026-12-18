"""biodiversity_tools（GBIF 观测 + H3 六边形 2.5D 挤出）回归。

不依赖网络：GBIF 查询 URL、results→要素、挤出元数据、取景估算、工具注册。
真实 GBIF / 授权缝在 QA 真机链路（open_4_r*）验证。
"""
from __future__ import annotations

from app.tools.biodiversity_tools import (
    build_gbif_search_url,
    auto_resolution,
    dense_core_bbox,
    extrusion_meta,
    fc_bbox,
    fit_zoom,
    gbif_results_to_fc,
    register_biodiversity_tools,
)
from app.tools.registry import ToolRegistry


def test_build_gbif_search_url_params():
    url = build_gbif_search_url(country="au", taxon_key=212, bbox=[145.0, -22.0, 152.0, -14.0], year="2020,2024", limit=300)
    assert url.startswith("https://api.gbif.org/v1/occurrence/search?")
    assert "hasCoordinate=true" in url and "country=AU" in url and "taxonKey=212" in url
    assert "year=2020%2C2024" in url and "limit=300" in url and "offset=0" in url
    assert "geometry=POLYGON" in url and "145.0+-22.0" in url
    # 缺省 basis 不带；limit 夹在页上限内
    plain = build_gbif_search_url(country="CN", limit=5000)
    assert "limit=300" in plain and "basisOfRecord" not in plain


def test_gbif_results_to_fc_drops_rows_without_coordinates():
    rows = [
        {"key": 1, "decimalLat": -16.9, "decimalLon": 145.8, "scientificName": "Acridotheres tristis",
         "species": "Acridotheres tristis", "year": 2026, "basisOfRecord": "HUMAN_OBSERVATION", "countryCode": "AU"},
        {"key": 2, "decimalLat": None, "decimalLon": 145.8},
        {"key": 3, "decimalLat": "bad", "decimalLon": 1.0},
        "not-a-dict",
    ]
    feats = gbif_results_to_fc(rows)
    assert len(feats) == 1
    assert feats[0]["geometry"] == {"type": "Point", "coordinates": [145.8, -16.9]}
    assert feats[0]["properties"]["scientific_name"] == "Acridotheres tristis"
    assert feats[0]["properties"]["gbif_key"] == 1
    assert gbif_results_to_fc(None) == []
    # 现行接口命名 decimalLatitude / decimalLongitude（2026 实测响应）
    current = gbif_results_to_fc([{"gbifID": 5938030384, "decimalLatitude": -19.25351, "decimalLongitude": 146.82175,
                                   "scientificName": "Egretta sacra", "species": "Egretta sacra", "year": 2026}])
    assert len(current) == 1
    assert current[0]["geometry"]["coordinates"] == [146.82175, -19.25351]
    assert current[0]["properties"]["gbif_key"] == 5938030384


def test_extrusion_meta_scales_with_hex_size():
    meta = extrusion_meta("count", 5, "次")
    assert meta["height_field"] == "count" and meta["transform"] == "log1p"
    assert meta["max_visual_height_m"] > meta["min_visual_height_m"] > 0
    assert extrusion_meta("count", 7, "次")["max_visual_height_m"] < meta["max_visual_height_m"]  # 更细格子更矮
    assert extrusion_meta("count", 0, "次")["max_visual_height_m"] <= 60000.0  # 上限夹取


def test_fit_zoom_and_bbox_for_hexagons():
    hexes = [
        {"geometry": {"type": "Polygon", "coordinates": [[[145.0, -16.0], [145.5, -16.0], [145.5, -15.6], [145.0, -15.6], [145.0, -16.0]]]}},
        {"geometry": {"type": "Polygon", "coordinates": [[[146.0, -17.0], [146.5, -17.0], [146.5, -16.6], [146.0, -16.6], [146.0, -17.0]]]}},
    ]
    bbox = fc_bbox(hexes)
    assert bbox == [145.0, -17.0, 146.5, -15.6]
    cx, cy, zoom = fit_zoom(bbox)
    assert cx == 145.75 and cy == -16.3
    assert 3.0 <= zoom <= 11.0
    assert fc_bbox([]) is None


def test_biodiversity_tools_registered():
    reg = ToolRegistry()
    register_biodiversity_tools(reg)
    assert reg.descriptor("gbif_occurrences") is not None
    assert reg.descriptor("hexbin_extrusion") is not None


def test_fc_bbox_handles_tuple_coordinates_and_mixed_geometry():
    """H3 聚合输出的坐标是 tuple（不是 list）：旧实现对 tuple 判不出环，bbox=None，
    相机命令因此不下发（Open-4 r1 视角未倾斜）。"""
    h3_like = [
        {"geometry": {"type": "Polygon", "coordinates": (((117.72, 40.84), (117.70, 40.76), (117.78, 40.72)),)}},
        {"geometry": {"type": "Point", "coordinates": [116.4, 39.9]}},
    ]
    assert fc_bbox(h3_like) == [116.4, 39.9, 117.78, 40.84]


def test_auto_resolution_matches_extent_scale():
    """范围越大分辨率越粗：城市级（~60 km）用细格，国家级（~3000 km）用粗格。"""
    assert auto_resolution([116.0, 39.5, 116.6, 40.0]) >= 5
    assert auto_resolution([93.0, 24.0, 140.0, 53.0]) <= 3
    assert auto_resolution(None) == 5


def test_dense_core_bbox_focuses_on_high_counts():
    feats = [
        {"geometry": {"type": "Point", "coordinates": [100.0 + i, 30.0]}, "properties": {"count": 1}}
        for i in range(20)
    ]
    feats += [
        {"geometry": {"type": "Point", "coordinates": [116.0 + i * 0.1, 39.0]}, "properties": {"count": 50}}
        for i in range(3)
    ]
    core = dense_core_bbox(feats, "count", cover=0.6)
    assert core == [116.0, 39.0, 116.2, 39.0]  # 三个 50 的格子已覆盖 >60%，不含散点
    assert dense_core_bbox(feats[:3], "count") == [100.0, 30.0, 101.0, 30.0]  # 2 个即达 60%


def test_extrusion_meta_explicit_max_height():
    meta = extrusion_meta("count", 3, "次", max_height_m=350_000)
    assert meta["max_visual_height_m"] == 350000.0 and meta["min_visual_height_m"] == 28000.0
    assert extrusion_meta("count", 3, "次", max_height_m=10)["max_visual_height_m"] == 300.0  # 下限
