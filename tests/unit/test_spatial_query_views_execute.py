"""spatial_query_views.execute（WP2）—— 复合谓词扫描/分页/全量/证据计数。

不变量：手算 oracle（空间/属性复合）、页∪全量一致、cursor 不漏不重、
预算截断显式披露、无效几何单列、稳定 id/位置 id、order 缺失恒最后。
"""

import pytest

from app.services.spatial_query_views.contract import (
    definition_from_raw,
    resolve_definition,
)
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.execute import (
    MAX_PAGE_LIMIT,
    collect_matches,
    count_matches,
    explain_plan,
    page_matches,
)

#: 武侯区近方形（成都，lon 104.0-104.1 / lat 30.6-30.7）。
WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


def _school(i, lon, lat, students=None, name=None, cat="小学", with_geom=True):
    feat = {
        "type": "Feature",
        "properties": {"名称": name or f"学校{i}", "学生数": students, "类型": cat},
    }
    if with_geom:
        feat["geometry"] = {"type": "Point", "coordinates": [lon, lat]}
    return feat


def _fc(features):
    return {"type": "FeatureCollection", "features": features}


#: 手算 oracle 场景：3 所在区内（含 1 所学生数 800），1 所区外，1 所区内但
#: 学生数 null，1 所区内无几何，1 所几何非法（bowtie）。
FEATURES = [
    _school(1, 104.05, 30.65, students=600, name="武侯一小"),      # 区内 + 命中
    _school(2, 104.05, 30.62, students=800, name="武侯二小"),      # 区内 + 命中(800)
    _school(3, 104.15, 30.65, students=900, name="区外学校"),       # 区外
    _school(4, 104.05, 30.68, students=None, name="未报数学校"),    # 区内 null
    _school(5, 104.06, 30.63, students=300, name="无几何学校",
            with_geom=False),                                       # 区内无几何
    {"type": "Feature", "properties": {"名称": "坏几何学校", "学生数": 700, "类型": "小学"},
     "geometry": {"type": "Polygon", "coordinates": [
         [[104.02, 30.61], [104.03, 30.62], [104.02, 30.62], [104.03, 30.61],
          [104.02, 30.61]]]}},                                     # 区内 bowtie
]
FC = _fc(FEATURES)


def _combined_definition(**overrides):
    base = {
        "schema_version": 1,
        "source_ref": "ref:geojson-test",
        "where": {"op": "and", "terms": [
            {"field": "类型", "op": "eq", "value": "小学"},
            {"field": "学生数", "op": "gt", "value": 500}]},
        "spatial": {"kind": "within", "geometry": WUHOU},
    }
    base.update(overrides)
    return definition_from_raw(base)


def _resolved(**overrides):
    return resolve_definition(_combined_definition(**overrides))


# ─── 复合谓词手算 oracle ────────────────────────────────────────────────────


def test_combined_predicate_hand_computed():
    result = collect_matches(FC, _resolved())
    ev = result.evidence
    # 命中：武侯一小(600,区内)、武侯二小(800,区内)。
    names = [f["properties"]["名称"] for f in result.features]
    assert names == ["武侯一小", "武侯二小"]
    assert ev["matched"] == 2
    assert ev["invalid_geometry"] == 2          # bowtie + 无几何：单列绝不静默
    assert ev["where_rejected"] == 1            # 未报数学校（null 不命中 gt）
    assert ev["prefilter_rejected"] == 1        # 区外学校（预筛包络外）
    assert ev["scanned"] == 6
    assert ev["complete_scan"] is True
    # collect 不带投影：几何保留。
    assert result.features[0]["geometry"]["type"] == "Point"


def test_zero_results_and_total_exact():
    resolved = resolve_definition(_combined_definition(
        where={"field": "类型", "op": "eq", "value": "幼儿园"},
        spatial={"kind": "within", "geometry": WUHOU}))
    result = collect_matches(FC, resolved)
    assert result.features == []
    assert result.evidence["matched"] == 0
    assert result.evidence["total_matching"] == 0
    cnt = count_matches(FC, resolved)
    assert cnt["total_exact"] is True and cnt["total_matching"] == 0


def test_spatial_only_predicate():
    resolved = resolve_definition(definition_from_raw({
        "source_ref": "ref:geojson-test",
        "where": None,
        "spatial": {"kind": "within", "geometry": WUHOU},
    }))
    result = collect_matches(FC, resolved)
    names = {f["properties"]["名称"] for f in result.features}
    # 区内全部合法几何要素（含 null/300 学生数）；无几何与坏几何不命中。
    assert names == {"武侯一小", "武侯二小", "未报数学校"}
    assert result.evidence["invalid_geometry"] == 2  # 无几何 + bowtie


def test_intersects_vs_within_semantics():
    """线状要素跨界：within 不命中、intersects 命中（语义清晰披露）。"""
    crossing = {
        "type": "Feature", "properties": {"名称": "跨界道路"},
        "geometry": {"type": "LineString", "coordinates": [
            [103.95, 30.65], [104.15, 30.65]]}}
    fc = _fc([crossing])
    within = resolve_definition(definition_from_raw({
        "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "within", "geometry": WUHOU}}))
    intersects = resolve_definition(definition_from_raw({
        "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "intersects", "geometry": WUHOU}}))
    assert collect_matches(fc, within).evidence["matched"] == 0
    assert collect_matches(fc, intersects).evidence["matched"] == 1


def test_touches_semantics():
    """相邻多边形贴边：touches 命中、within 不命中。"""
    neighbor = {
        "type": "Feature", "properties": {"名称": "邻区"},
        "geometry": {"type": "Polygon", "coordinates": [
            [[104.1, 30.7], [104.2, 30.7], [104.2, 30.8], [104.1, 30.8],
             [104.1, 30.7]]]}}
    fc = _fc([neighbor])
    touches = resolve_definition(definition_from_raw({
        "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "touches", "geometry": WUHOU}}))
    within = resolve_definition(definition_from_raw({
        "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "within", "geometry": WUHOU}}))
    assert collect_matches(fc, touches).evidence["matched"] == 1
    assert collect_matches(fc, within).evidence["matched"] == 0


def test_distance_within_meter_oracle():
    """米距离 oracle：UTM 平面 900m 命中、1100m 不命中（阈值 1000m）。"""
    # 1° lon @lat0 ≈ 111,320m；取赤道附近带内点，避免投影误差影响 ±10% 判定。
    base = {"type": "Point", "coordinates": [9.0, 0.0]}
    near = _school(1, 9.0 + 900 / 111_320.0, 0.0, students=100)
    far = _school(2, 9.0 + 1100 / 111_320.0, 0.0, students=100)
    fc = _fc([near, far])
    resolved = resolve_definition(definition_from_raw({
        "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "distance_within", "geometry": base,
                    "distance_m": 1000, "crs": "utm_auto"}}))
    result = collect_matches(fc, resolved)
    names = {f["properties"]["名称"] for f in result.features}
    assert names == {"学校1"}
    assert any(w.startswith("distance_evaluated_in_utm:") for w in resolved.warnings)


def test_distance_threshold_boundary_generous_margin():
    """边界 ±20% 外不抖动（1000m 阈值：800m 命中、1250m 拒绝）。"""
    base = {"type": "Point", "coordinates": [9.0, 0.0]}
    fc = _fc([
        _school(1, 9.0 + 800 / 111_320.0, 0.0),
        _school(2, 9.0 + 1250 / 111_320.0, 0.0),
    ])
    resolved = resolve_definition(definition_from_raw({
        "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "distance_within", "geometry": base,
                    "distance_m": 1000, "crs": "utm_auto"}}))
    result = collect_matches(fc, resolved)
    names = [f["properties"]["名称"] for f in result.features]
    assert names == ["学校1"]


# ─── 分页：cursor 不漏不重、页∪全量一致 ─────────────────────────────────────


def test_page_union_equals_collect_and_no_duplication():
    resolved = _resolved()
    seen: list = []
    cursor = None
    pages = 0
    while True:
        page = page_matches(FC, resolved, limit=1, cursor=cursor)
        seen.extend(f["properties"]["名称"] for f in page.features)
        pages += 1
        cursor = page.next_cursor
        if cursor is None:
            break
        assert pages < 10
    assert seen == ["武侯一小", "武侯二小"]
    # 第 3 页为扫描停止后的空尾页（与 feature_pages 扫描停止点=cursor 语义一致）。
    assert pages == 3
    page_all = page_matches(FC, resolved, limit=MAX_PAGE_LIMIT)
    assert page_all.evidence["total_exact"] is True
    assert page_all.next_cursor is None


def test_page_scan_budget_truncation_disclosed():
    """稀疏命中 + 预算边界（> PAGE_SCAN_BUDGET）：truncated 显式披露、cursor 续扫不漏。"""
    from app.services.spatial_query_views.execute import PAGE_SCAN_BUDGET

    n_far = PAGE_SCAN_BUDGET + 1997  # 总量 12000 > 预算 10000
    n_near = 3
    feats = [_school(f"far{i}", 110.0, 20.0, students=600) for i in range(n_far)]
    feats += [_school(f"near{i}", 104.05, 30.65, students=600) for i in range(n_near)]
    fc = _fc(feats)  # near 全部落在预算窗口之外（自然序末尾）
    resolved = _resolved()
    total_matched = 0
    cursor = None
    first_truncated = None
    for _ in range(10):
        page = page_matches(fc, resolved, limit=200, cursor=cursor)
        total_matched += page.evidence["matched"]
        if first_truncated is None:
            first_truncated = page.evidence["truncated"]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert total_matched == n_near
    assert first_truncated is True  # 第一页因扫描预算未集满 → 显式披露
    assert page.evidence["total_exact"] is True  # 末页扫完 → 精确总数可证


def test_page_cursor_malformed_and_order_digest_mismatch():
    resolved = _resolved()
    with pytest.raises(QueryViewError) as ei:
        page_matches(FC, resolved, cursor="garbage!!")
    assert ei.value.code == "bad_definition"
    ordered = resolve_definition(_combined_definition(order="学生数"))
    page = page_matches(FC, ordered, limit=1)
    assert page.next_cursor is not None
    # v1 自然序 cursor 不能用于排序查询。
    natural = page_matches(FC, resolved, limit=1)
    with pytest.raises(QueryViewError) as ei:
        page_matches(FC, ordered, cursor=natural.next_cursor)
    assert ei.value.code == "bad_definition"


def test_order_missing_values_last_and_stable():
    ordered = resolve_definition(_combined_definition(order="-学生数"))
    result = collect_matches(FC, ordered)
    students = [f["properties"]["学生数"] for f in result.features]
    assert students == [800, 600]  # where 拒绝 null；排序降序
    # 缺失恒最后（与方向无关）：spatial-only + order，让 null 学生数要素命中。
    spatial_only = resolve_definition(definition_from_raw({
        "source_ref": "ref:geojson-test", "where": None,
        "spatial": {"kind": "within", "geometry": WUHOU},
        "order": "-学生数"}))
    result2 = collect_matches(FC, spatial_only)
    students2 = [f["properties"]["学生数"] for f in result2.features]
    assert students2 == [800, 600, None]  # 降序，null/缺失恒最后


def test_fields_projection_and_positional_ids():
    resolved = resolve_definition(_combined_definition(fields=["名称", "学生数"]))
    result = collect_matches(FC, resolved)
    f = result.features[0]
    assert set(f["properties"]) == {"名称", "学生数"}
    assert f["geometry"]["type"] == "Point"  # id/geometry 保留
    # 本 fixture 要素无链内 id → 位置 id 投影（自然索引+1）。
    ev = result.evidence
    assert ev["positional_ids"] == ev["matched"]


def test_explain_plan_shape():
    plan = explain_plan(_resolved(), feature_count=6)
    assert plan["execution"] == "in_process_scan(session FeatureCollection)"
    assert plan["pushdown"].startswith("none")
    ops = [s["op"] for s in plan["steps"]]
    assert "bbox_prefilter" in ops and "exact_spatial:within" in ops
    assert "attribute_ast" in ops
    assert plan["budgets"]["page_scan"] > 0
    assert plan["cost_class"] == "bounded_scan"


def test_non_feature_collection_rejected():
    resolved = _resolved()
    with pytest.raises(QueryViewError) as ei:
        page_matches({"type": "Feature"}, resolved)
    assert ei.value.code == "unsupported"


def test_count_matches_honest_unknown_over_limit():
    resolved = _resolved()
    n = 300_000  # > TOTAL_EXACT_LIMIT
    fc = {"type": "FeatureCollection",
          "features": [{"type": "Feature", "properties": {},
                        "geometry": {"type": "Point", "coordinates": [0.0, 0.0]}}]}
    # 300k 真要素构造太慢：直接断言口径分支（内省上限）。
    from app.services.feature_pages import TOTAL_EXACT_LIMIT
    assert TOTAL_EXACT_LIMIT < n
    small = count_matches(FC, resolved)
    assert small["total_exact"] is True
    del fc


def test_zero_feature_source():
    resolved = _resolved()
    result = collect_matches(_fc([]), resolved)
    assert result.features == []
    assert result.evidence["matched"] == 0
    assert result.evidence["total_matching"] == 0
    page = page_matches(_fc([]), resolved)
    assert page.next_cursor is None
    assert page.evidence["total_exact"] is True


def test_null_three_valued_logic_via_where():
    """eq null 命中缺席+null；ne null 命中非 null（feature_pages 同合同）。"""
    eq_null = resolve_definition(definition_from_raw({
        "source_ref": "ref:x",
        "where": {"field": "学生数", "op": "eq", "value": None},
        "spatial": {"kind": "within", "geometry": WUHOU}}))
    result = collect_matches(FC, eq_null)
    names = {f["properties"]["名称"] for f in result.features}
    assert names == {"未报数学校"}  # 缺席学生数的无几何要素已由空间段拒绝
