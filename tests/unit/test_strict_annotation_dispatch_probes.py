"""注解波次 dispatch/校验层探针（goal P5 WP2，独立 review P2-2）。

背景：``test_strict_projection_types`` 锁的是「投影 vs 原生 union」的
pydantic 等价性（``WithJsonSchema`` 不影响校验，该层天然一致）；真正的
风险缝隙在「**注解 vs 各工具运行时消费合同**」。本文件对每个吃坐标列表
的注解点出 registry 校验层正例——工具体文档化接受的形态必须穿透 pydantic
校验（review P0-1 的 ``search_poi_polygon`` bbox/坐标环被拒正是从这个
缝隙溜进来的）。

只触达**校验层**（``registry._models[name]``），不执行工具体：无网络、
无求解器。
"""
from __future__ import annotations

import pytest

from app.tools import init_tools
from app.tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    reg = ToolRegistry()
    init_tools(reg)
    return reg


def _validate(registry: ToolRegistry, tool: str, args: dict):
    """工具体接受的形态必须过 args 模型校验（P0-1 缝隙的回归探针）。

    返回校验后的模型实例，供各探针断言判别字段保形往返（放行且不吞形）。
    """
    model = registry._models[tool]
    return model.model_validate(args)


class TestSearchPoiPolygon:
    """review P0-1：工具体与 param_descriptions 明文支持的三种形态。"""

    def test_bbox_form_passes_validation(self, registry):
        validated = _validate(registry, "search_poi_polygon", {
            "polygon": [104.0, 30.0, 105.0, 31.0]})     # 4 元素 bbox
        assert validated.polygon == [104.0, 30.0, 105.0, 31.0]  # bbox 保形

    def test_coordinate_ring_form_passes_validation(self, registry):
        validated = _validate(registry, "search_poi_polygon", {
            "polygon": [[104.0, 30.0], [105.0, 30.0], [105.0, 31.0]]})
        assert validated.polygon == [[104.0, 30.0], [105.0, 30.0], [105.0, 31.0]]

    def test_geojson_string_form_passes_validation(self, registry):
        validated = _validate(registry, "search_poi_polygon", {
            "polygon": 'ref:uploaded-polygon-1'})
        assert validated.polygon == 'ref:uploaded-polygon-1'  # ref 文本保形

    def test_geojson_dict_form_passes_validation(self, registry):
        validated = _validate(registry, "search_poi_polygon", {
            "polygon": {"type": "Feature", "geometry": {
                "type": "Polygon",
                "coordinates": [[[104.0, 30.0], [105.0, 30.0],
                                 [105.0, 31.0], [104.0, 30.0]]]}}})
        assert validated.polygon["geometry"]["type"] == "Polygon"

    def test_malformed_ring_reaches_body_error_not_validation(self, registry):
        """畸形点（缺分量/非数值标量点）在校验层放行 → 由工具体给 typed
        坐标错误（test_chinese_maps_split 钉定的「坐标点」错误通道保持；
        review P0-1 的回归探针——PolygonArg 环元素必须容忍标量/内层列表）。"""
        passed = _validate(registry, "search_poi_polygon", {
            "polygon": [[104.0, 30.0], [105.0, 30.0], [105.0]]})
        assert len(passed.polygon) == 3  # 缺分量环元素原样放行
        passed2 = _validate(registry, "search_poi_polygon", {
            "polygon": [[104.0, 30.0], [105.0, 30.0], ["oops", 30.0]]})
        assert passed2.polygon[2] == ["oops", 30.0]  # 非数值标量点原样放行
        passed3 = _validate(registry, "search_poi_polygon", {
            "polygon": ["104.0", "30.0"]})               # 非数值标量点直达工具体
        assert passed3.polygon == ["104.0", "30.0"]


class TestNetworkPointContracts:
    """review P1-1：引擎 ``_layer_items``/``_parse_point`` 合同（坐标对或
    要素 dict），注解不得收窄裸坐标对列表形态。"""

    def test_demand_layer_coordinate_pairs_pass(self, registry):
        validated = _validate(registry, "network_accessibility", {
            "network": "osm_road",
            "demand_layer": [[104.0, 30.6], [104.2, 30.7]],
            "facilities": [[104.1, 30.65]],
        })
        assert validated.demand_layer == [[104.0, 30.6], [104.2, 30.7]]

    def test_demand_layer_featurecollection_dict_passes(self, registry):
        validated = _validate(registry, "network_accessibility", {
            "network": "osm_road",
            "demand_layer": {"type": "FeatureCollection", "features": []},
            "facilities": [{"coordinates": [104.1, 30.65]}],
        })
        assert validated.demand_layer["type"] == "FeatureCollection"
        assert validated.facilities[0]["coordinates"] == [104.1, 30.65]

    def test_od_matrix_origins_coordinate_pairs_pass(self, registry):
        validated = _validate(registry, "network_od_matrix", {
            "network": "osm_road",
            "origins": [[104.0, 30.6]],
            "destinations": [[104.2, 30.7]],
        })
        assert validated.origins == [[104.0, 30.6]]
        assert validated.destinations == [[104.2, 30.7]]

    def test_shortest_path_point_forms_pass(self, registry):
        validated = _validate(registry, "network_shortest_path", {
            "network": "osm_road",
            "origin": [104.0, 30.6],
            "destination": {"coordinates": [104.2, 30.7]},
        })
        assert validated.origin == [104.0, 30.6]
        assert validated.destination["coordinates"] == [104.2, 30.7]

    def test_closest_facility_fc_or_list_pass(self, registry):
        validated = _validate(registry, "network_closest_facility", {
            "network": "osm_road",
            "incidents": {"type": "FeatureCollection", "features": []},
            "facilities": [[104.1, 30.65]],
        })
        assert validated.incidents["type"] == "FeatureCollection"
        assert validated.facilities == [[104.1, 30.65]]


class TestSpatialStatsGeojson:
    """safe_parse 三栖合同：str 文本 / dict / 全 dict 列表。"""

    def test_geojson_text_form_passes(self, registry):
        validated = _validate(registry, "moran_i", {
            "geojson": '{"type":"FeatureCollection","features":[]}',
            "value_field": "price"})
        assert validated.geojson == '{"type":"FeatureCollection","features":[]}'
        assert validated.value_field == "price"

    def test_geojson_feature_list_form_passes(self, registry):
        validated = _validate(registry, "moran_i", {
            "geojson": [{"type": "Feature"}, {"type": "Feature"}],
            "value_field": "price"})
        assert isinstance(validated.geojson, list)
        assert len(validated.geojson) == 2

    def test_kde_levels_int_and_list_forms_pass(self, registry):
        as_int = _validate(registry, "kde_contours",
                           {"geojson": {"a": 1}, "levels": 8})
        assert as_int.levels == 8
        as_list = _validate(registry, "kde_contours",
                            {"geojson": {"a": 1}, "levels": [100.0, 200.0]})
        assert as_list.levels == [100.0, 200.0]

    def test_voronoi_clip_bounds_and_buffer_distances_pass(self, registry):
        voronoi = _validate(registry, "voronoi_polygons",
                            {"geojson": {"a": 1},
                             "clip_bounds": [104.0, 30.0, 105.0, 31.0]})
        assert voronoi.clip_bounds == [104.0, 30.0, 105.0, 31.0]
        buffers = _validate(registry, "multi_ring_buffer",
                            {"geojson": {"a": 1}, "distances": [500.0, 1000.0]})
        assert buffers.distances == [500.0, 1000.0]

    def test_advanced_spatial_layers_and_points_pass(self, registry):
        clip = _validate(registry, "clip_layer", {
            "target_layer": "ref:parcels", "mask_layer": "ref:district"})
        assert clip.target_layer == "ref:parcels"
        # spatial_aggregate points/polygons 走 safe_parse 合同：全 dict 列表
        aggregate = _validate(registry, "spatial_aggregate", {
            "points": [{"type": "Feature"}, {"type": "Feature"}],
            "polygons": {"type": "FeatureCollection", "features": []}})
        assert len(aggregate.points) == 2
        assert aggregate.polygons["type"] == "FeatureCollection"
        # nearest_facility 走 to_utm_gdf 的 GeoJSON 合同（要素 dict/FC/文本，
        # 非坐标对）—— source/target 用要素形态
        nearest = _validate(registry, "nearest_facility", {
            "source_points": {"type": "FeatureCollection", "features": []},
            "target_points": [{"type": "Feature"}]})
        assert nearest.source_points["type"] == "FeatureCollection"
        assert len(nearest.target_points) == 1
