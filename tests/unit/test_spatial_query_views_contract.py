"""spatial_query_views.contract（WP1）—— 定义契约/参数化/fingerprint/资格面。

不变量：
- 属性谓词走 feature_pages 唯一真相（绑定后复验，逐算子同语义）；
- 空间谓词封闭词表 + 几何结构/顶点/坐标域 typed 拒绝；
- 参数占位解析（缺省/未知/类型/范围 typed）；
- canonical fingerprint 稳定性/差异性；模板指纹与实例指纹分工。
"""
import json

import pytest

from app.services.feature_pages import evaluate_where
from app.services.spatial_query_views.contract import (
    MAX_PREDICATE_VERTICES,
    collect_referenced_fields,
    compile_receipt,
    definition_from_raw,
    fingerprint_of,
    resolve_definition,
)
from app.services.spatial_query_views.errors import QueryViewError

POLYGON = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


def _definition(**overrides):
    base = {
        "schema_version": 1,
        "source_ref": "ref:geojson-abc123",
        "where": {"field": "类型", "op": "eq", "value": "小学"},
    }
    base.update(overrides)
    return base


# ─── raw → typed 模型 ───────────────────────────────────────────────────────


def test_definition_from_raw_dict_and_json_string():
    d1 = definition_from_raw(_definition())
    d2 = definition_from_raw(json.dumps(_definition(), ensure_ascii=False))
    assert d1.source_ref == d2.source_ref == "ref:geojson-abc123"
    assert d1.where == d2.where


def test_definition_rejects_oversize_and_non_object():
    huge = _definition(where={"field": "n", "op": "in", "values": ["x" * 40_000]})
    with pytest.raises(QueryViewError) as ei:
        definition_from_raw(huge)
    assert ei.value.code == "bad_definition"
    with pytest.raises(QueryViewError) as ei:
        definition_from_raw([1, 2])
    assert ei.value.code == "bad_definition"
    with pytest.raises(QueryViewError) as ei:
        definition_from_raw("{not json")
    assert ei.value.code == "bad_definition"


def test_definition_requires_at_least_one_predicate():
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(where=None)))
    assert ei.value.code == "bad_definition"


def test_definition_unknown_top_level_field_rejected():
    with pytest.raises(QueryViewError) as ei:
        definition_from_raw(_definition(sql="select 1"))
    assert ei.value.code == "bad_definition"


# ─── where（属性段，feature_pages 真相） ────────────────────────────────────


def test_where_unknown_op_typed_reject():
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(
            _definition(where={"field": "类型", "op": "regex", "value": "x"})))
    assert ei.value.code == "bad_definition"


def test_where_meta_parity_with_feature_pages():
    """绑定后的 AST 与 feature_pages 直连验证的 AST 在同一要素上逐算子同结果。"""
    features = [
        {"properties": {"学生数": 500, "名称": "实验小学"}},
        {"properties": {"学生数": 200, "名称": "希望小学"}},
        {"properties": {}},  # 缺席字段
        {"properties": {"学生数": None, "名称": None}},
    ]
    for where in (
        {"field": "学生数", "op": "gte", "value": 300},
        {"field": "名称", "op": "contains", "value": "实验"},
        {"field": "学生数", "op": "eq", "value": None},
        {"field": "学生数", "op": "ne", "value": None},
        {"op": "and", "terms": [
            {"field": "学生数", "op": "gt", "value": 100},
            {"field": "名称", "op": "startswith", "value": "希望"}]},
        {"op": "not", "term": {"field": "学生数", "op": "between", "gte": 100, "lte": 400}},
    ):
        resolved = resolve_definition(definition_from_raw(_definition(where=where)))
        for f in features:
            assert evaluate_where(resolved.where, f) == evaluate_where(where, f), where


# ─── spatial（空间段） ──────────────────────────────────────────────────────


def test_spatial_closed_vocabulary():
    with pytest.raises(QueryViewError) as ei:
        definition_from_raw(_definition(
            where=None,
            spatial={"kind": "overlaps", "geometry": POLYGON}))
    assert ei.value.code == "bad_definition"


def test_distance_within_requires_distance_and_crs():
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(
            where=None, spatial={"kind": "distance_within", "geometry": POLYGON})))
    assert ei.value.code == "bad_spatial"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(
            where=None,
            spatial={"kind": "distance_within", "geometry": POLYGON,
                     "distance_m": 500})))
    assert ei.value.code == "bad_spatial"
    # intersects 不接受 distance/crs。
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(
            where=None,
            spatial={"kind": "intersects", "geometry": POLYGON, "distance_m": 500})))
    assert ei.value.code == "bad_spatial"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(
            where=None,
            spatial={"kind": "within", "geometry": POLYGON, "crs": "utm_auto"})))
    assert ei.value.code == "bad_spatial"


def test_spatial_geometry_structure_guards():
    with pytest.raises(QueryViewError) as ei:  # 词表外几何类型
        resolve_definition(definition_from_raw(_definition(
            where=None,
            spatial={"kind": "within",
                     "geometry": {"type": "GeometryCollection", "geometries": []}})))
    assert ei.value.code == "bad_spatial"
    with pytest.raises(QueryViewError) as ei:  # 无坐标
        resolve_definition(definition_from_raw(_definition(
            where=None,
            spatial={"kind": "within", "geometry": {"type": "Polygon", "coordinates": []}})))
    assert ei.value.code == "bad_spatial"
    with pytest.raises(QueryViewError) as ei:  # 越界经纬度
        resolve_definition(definition_from_raw(_definition(
            where=None,
            spatial={"kind": "within",
                     "geometry": {"type": "Point", "coordinates": [200.0, 0.0]}})))
    assert ei.value.code == "bad_spatial"
    # 顶点预算（字节省的多点构造，避免先触 32KB 定义帽）。
    big_multipoint = {
        "type": "MultiPoint",
        "coordinates": [[104, 30] if i % 2 == 0 else [104.001, 30.001]
                        for i in range(MAX_PREDICATE_VERTICES + 4)],
    }
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(
            where=None, spatial={"kind": "within", "geometry": big_multipoint})))
    assert ei.value.code == "bad_spatial"


def test_spatial_warnings_planar_and_antimeridian():
    resolved = resolve_definition(definition_from_raw(_definition(
        where=None, spatial={"kind": "intersects", "geometry": POLYGON})))
    assert "planar_lonlat_semantics" in resolved.warnings
    wide = {
        "type": "Polygon",
        "coordinates": [[[170.0, 10.0], [-170.0, 10.0], [-170.0, 15.0], [170.0, 15.0],
                         [170.0, 10.0]]],
    }
    resolved2 = resolve_definition(definition_from_raw(_definition(
        where=None, spatial={"kind": "intersects", "geometry": wide})))
    assert "antimeridian_planar_semantics" in resolved2.warnings


# ─── 参数化 ─────────────────────────────────────────────────────────────────


def test_param_substitution_in_where_value():
    d = definition_from_raw(_definition(params=[
        {"name": "min_students", "type": "number", "default": 500},
    ]))
    d.where = {"field": "学生数", "op": "gte", "value": {"$param": "min_students"}}
    resolved = resolve_definition(d)
    assert resolved.where["value"] == 500
    resolved2 = resolve_definition(d, {"min_students": 800})
    assert resolved2.where["value"] == 800
    # 实例指纹随参数变；模板指纹不变。
    assert resolved2.fingerprint != resolved.fingerprint
    assert resolved2.definition_digest == resolved.definition_digest


def test_param_list_for_in_values_container_position():
    d = definition_from_raw(_definition(
        where={"field": "类型", "op": "in", "values": {"$param": "cats"}},
        params=[{"name": "cats", "type": "string_list",
                 "default": ["小学", "中学"]}]))
    resolved = resolve_definition(d)
    assert resolved.where["values"] == ["小学", "中学"]


def test_param_missing_and_unknown_typed():
    d = definition_from_raw(_definition(params=[
        {"name": "min_students", "type": "number"},
    ]))
    d.where = {"field": "学生数", "op": "gte", "value": {"$param": "min_students"}}
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(d)
    assert ei.value.code == "bad_param"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(d, {"nope": 1})
    assert ei.value.code == "bad_param"


def test_param_type_and_range_checks():
    d = definition_from_raw(_definition(params=[
        {"name": "min_students", "type": "number", "minimum": 0, "maximum": 10000},
    ]))
    d.where = {"field": "学生数", "op": "gte", "value": {"$param": "min_students"}}
    with pytest.raises(QueryViewError) as ei:  # bool 不是 number
        resolve_definition(d, {"min_students": True})
    assert ei.value.code == "bad_param"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(d, {"min_students": 20000})
    assert ei.value.code == "bad_param"
    # 字符串 choices。
    d2 = definition_from_raw(_definition(params=[
        {"name": "cat", "type": "string", "choices": ["小学", "中学"]},
    ]))
    d2.where = {"field": "类型", "op": "eq", "value": {"$param": "cat"}}
    assert resolve_definition(d2, {"cat": "中学"}).where["value"] == "中学"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(d2, {"cat": "幼儿园"})
    assert ei.value.code == "bad_param"


def test_distance_param_placeholder():
    d = definition_from_raw(_definition(
        where=None,
        spatial={"kind": "distance_within", "geometry": POLYGON,
                 "distance_m": {"$param": "buf"}, "crs": "utm_auto"},
        params=[{"name": "buf", "type": "number", "default": 800}]))
    resolved = resolve_definition(d)
    assert resolved.spatial["distance_m"] == 800.0
    assert any(w.startswith("distance_evaluated_in_utm:") for w in resolved.warnings)
    with pytest.raises(QueryViewError) as ei:  # 超上限
        resolve_definition(d, {"buf": 500_000})
    assert ei.value.code == "bad_param"


# ─── fingerprint ────────────────────────────────────────────────────────────


def test_fingerprint_determinism_and_difference():
    r1 = resolve_definition(definition_from_raw(_definition()))
    r2 = resolve_definition(definition_from_raw(_definition()))
    assert r1.fingerprint == r2.fingerprint
    r3 = resolve_definition(definition_from_raw(_definition(
        where={"field": "类型", "op": "eq", "value": "中学"})))
    assert r3.fingerprint != r1.fingerprint
    # 源版本钉进指纹。
    r4 = resolve_definition(definition_from_raw(_definition(source_revision=3)))
    assert r4.fingerprint != r1.fingerprint
    # fingerprint_of 的 canonical 稳定性（键序无关）。
    assert fingerprint_of({"a": 1, "b": [2, 3]}) == fingerprint_of({"b": [2, 3], "a": 1})


# ─── 资格面 ─────────────────────────────────────────────────────────────────


def test_collect_referenced_fields():
    resolved = resolve_definition(definition_from_raw(_definition(
        where={"op": "and", "terms": [
            {"field": "类型", "op": "eq", "value": "小学"},
            {"field": "学生数", "op": "gte", "value": 100}]},
        order="-学生数",
        fields=["类型", "学生数", "街道"])))
    fields = collect_referenced_fields(resolved)
    assert fields[0] == "类型"
    assert fields[1] == "学生数"
    assert "街道" in fields  # fields 投影字段入列（order 的裸字段名同列）


def test_compile_receipt_eligible_unknown_and_type_mismatch():
    resolved = resolve_definition(definition_from_raw(_definition(
        where={"op": "and", "terms": [
            {"field": "类型", "op": "eq", "value": "小学"},
            {"field": "学生数", "op": "gte", "value": 100},
            {"field": "幽灵字段", "op": "eq", "value": 1}]})))
    receipt = compile_receipt(resolved, {"类型": "string", "学生数": "number"})
    assert receipt["field_eligibility"] == "rejected"
    codes = {i["code"] for i in receipt["issues"]}
    assert "unknown_field" in codes
    # 字符串字段 × 数值算子。
    resolved2 = resolve_definition(definition_from_raw(_definition(
        where={"field": "类型", "op": "gte", "value": "x"})))
    receipt2 = compile_receipt(resolved2, {"类型": "string"})
    assert receipt2["field_eligibility"] == "rejected"
    assert any(i["code"] == "type_mismatch" for i in receipt2["issues"])
    # 干净字段。
    resolved3 = resolve_definition(definition_from_raw(_definition(
        where={"field": "学生数", "op": "gte", "value": 100})))
    receipt3 = compile_receipt(resolved3, {"学生数": "number"})
    assert receipt3["field_eligibility"] == "eligible"
    # 无源画像 → deferred（执行面再验）。
    assert compile_receipt(resolved3)["field_eligibility"] == "deferred"


# ─── order / fields ─────────────────────────────────────────────────────────


def test_order_and_fields_validation():
    ok = resolve_definition(definition_from_raw(_definition(order="-学生数")))
    assert ok.order == "-学生数"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(order="学生\x00数")))
    assert ei.value.code == "bad_definition"
    with pytest.raises(QueryViewError) as ei:
        resolve_definition(definition_from_raw(_definition(
            where={"field": "a", "op": "eq", "value": 1}, fields=["a", ""])))
    assert ei.value.code == "bad_definition"
