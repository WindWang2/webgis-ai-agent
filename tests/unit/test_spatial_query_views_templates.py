"""查询视图模板测试（WP5）—— 工厂实例化与手写定义 fingerprint 等价。

模板不是第二模型器：实例走同一 definition_from_raw/resolve_definition/
compile 链；参数显式；evidence 口径一致（同一 execute 面）。
"""
import pytest

from app.services.spatial_query_views.contract import (
    definition_from_raw,
    resolve_definition,
)
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.execute import collect_matches
from app.services.spatial_query_views.templates import (
    TEMPLATE_IDS,
    attr_spatial_intersect_template,
    build_template,
    category_in_region_template,
    time_spatial_window_template,
)

WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


def _definition(**overrides):
    base = {
        "schema_version": 1,
        "source_ref": "ref:geojson-t",
        "where": {"field": "学生数", "op": "gte", "value": 550},
        "spatial": {"kind": "within", "geometry": WUHOU},
    }
    base.update(overrides)
    return base


# ─── 模板 1：属性+空间交集 ──────────────────────────────────────────────────


def test_template1_literal_matches_handwritten_fingerprint():
    t = attr_spatial_intersect_template(
        source_ref="ref:geojson-t", predicate_geometry=WUHOU,
        field="学生数", op="gte", value=550)
    handwritten = resolve_definition(definition_from_raw(_definition()))
    assert t.title == "属性+空间交集"
    assert resolve_definition(t).fingerprint == handwritten.fingerprint


def test_template1_parametrized_threshold():
    t = attr_spatial_intersect_template(
        source_ref="ref:geojson-t", predicate_geometry=WUHOU,
        field="学生数", op="gte")  # value=None → 参数占位
    assert len(t.params) == 1
    assert t.params[0].name == "min_value"
    resolved = resolve_definition(t)  # 默认 0
    assert resolved.where["value"] == 0
    resolved2 = resolve_definition(t, {"min_value": 800})
    assert resolved2.where["value"] == 800
    assert resolved2.fingerprint != resolved.fingerprint


# ─── 模板 2：区内同类实体参数筛选 ───────────────────────────────────────────


def test_template2_literal_categories():
    t = category_in_region_template(
        source_ref="ref:geojson-t", region_geometry=WUHOU,
        category_field="类型", categories=["小学"], numeric_field="学生数",
        numeric_min=550)
    resolved = resolve_definition(t)
    terms = resolved.where["terms"]
    assert {"field": "类型", "op": "in", "values": ["小学"]} in terms
    assert {"field": "学生数", "op": "gte", "value": 550} in terms
    # 与手写组合定义 fingerprint 等价。
    handwritten = resolve_definition(definition_from_raw(_definition(
        where={"op": "and", "terms": [
            {"field": "类型", "op": "in", "values": ["小学"]},
            {"field": "学生数", "op": "gte", "value": 550}]})))
    assert resolved.fingerprint == handwritten.fingerprint


def test_template2_parametrized_categories():
    t = category_in_region_template(
        source_ref="ref:geojson-t", region_geometry=WUHOU,
        category_field="类型")
    resolved = resolve_definition(t, {"category": ["小学", "中学"]})
    assert resolved.where["terms"][0]["values"] == ["小学", "中学"]
    assert t.spatial.kind == "within"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(t)  # 无默认必填
    assert ei.value.code == "bad_param"


# ─── 模板 3：时间区间+空间范围 ──────────────────────────────────────────────


def test_template3_literal_time_window():
    t = time_spatial_window_template(
        source_ref="ref:geojson-t", predicate_geometry=WUHOU,
        time_field="建成年份", time_start="2020-01", time_end="2024-01")
    resolved = resolve_definition(t)
    assert resolved.where["terms"][0] == {
        "field": "建成年份", "op": "between", "gte": "2020-01", "lte": "2024-01"}
    assert resolved.spatial["kind"] == "within"


def test_template3_parametrized_time_and_distance():
    t = time_spatial_window_template(
        source_ref="ref:geojson-t", predicate_geometry=WUHOU,
        time_field="建成年份", distance_within_m=800.0)
    assert t.spatial.kind == "distance_within"
    assert len(t.params) == 2  # time_start / time_end 必填占位
    resolved = resolve_definition(t, {"time_start": "2020-01", "time_end": "2024-01"})
    assert resolved.where["terms"][0]["gte"] == "2020-01"
    assert t.spatial.kind == "distance_within"
    assert any(w.startswith("distance_evaluated_in_utm:") for w in resolved.warnings)
    with pytest.raises(QueryViewError):
        resolve_definition(t, {"time_start": "2020-01"})  # 缺 end


def test_template3_time_window_semantics_on_features():
    """字典序时间窗口 × 空间范围的手算 oracle（时间字段字符串 between）。"""
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"建成年份": "2021-06"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"建成年份": "2019-01"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"建成年份": None},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"建成年份": "2025-06"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
    ]}
    t = time_spatial_window_template(
        source_ref="ref:geojson-t", predicate_geometry=WUHOU,
        time_field="建成年份", time_start="2020-01", time_end="2024-01")
    result = collect_matches(fc, resolve_definition(t))
    assert result.evidence["matched"] == 1  # 仅 2021-06
    # null/缺失/窗外时间都不命中 where（诚实三值逻辑）。
    assert result.evidence["where_rejected"] == 3
    assert result.evidence["invalid_geometry"] == 0


# ─── 模板注册面 ─────────────────────────────────────────────────────────────


def test_build_template_registry_and_unknown_reject():
    assert set(TEMPLATE_IDS) == set(
        ("attr_spatial_intersect", "category_in_region", "time_spatial_window"))
    # 各模板注册面可用性（工厂可调用；专属用例逐模板实例化）。
    from app.services.spatial_query_views.templates import TEMPLATE_FACTORIES

    assert callable(TEMPLATE_FACTORIES["attr_spatial_intersect"])
    assert callable(TEMPLATE_FACTORIES["category_in_region"])
    assert callable(TEMPLATE_FACTORIES["time_spatial_window"])
    with pytest.raises(QueryViewError) as ei:
        build_template("nope", source_ref="ref:x")
    assert ei.value.code == "bad_param"
