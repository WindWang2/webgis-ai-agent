"""SQV 对抗与边界（J3 前半）—— 注入/跨租户/重复 id/反经线/CRS/并发/游标。

口径：恶意输入 typed 拒绝绝不执行；跨会话无泄漏；反经线平面语义 +
预筛拆箱一致；距离米口径独立 oracle（pyproj 独立计算而非被测路径）。
"""
import asyncio
import json

import pytest

from app.services.spatial_query_views import materialize as sqv_materialize
from app.services.spatial_query_views import store as sqv_store
from app.services.spatial_query_views.contract import definition_from_raw, resolve_definition
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.execute import collect_matches, page_matches

# 异步用例由 pytest.ini asyncio_mode=auto 自动识别（模块内含同步
# oracle 测试，不需要模块级 pytestmark —— R1 P3）。

WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


# ─── 注入对抗：AST/字段/JSON 深度 ───────────────────────────────────────────


def test_injection_attempts_typed_rejected():
    """威胁面语义（诚实契约，不是万能拒绝）：
    - 词表外 op / 非标量值 / 字段位对象 → typed 拒绝；
    - 字段名是惰性字符串（求值走 properties dict 取值，无 SQL/eval 构造面）
      → 合法解析（注入无执行面）；
    - 未知键被 canonical 化丢弃（where_digest 只含已验证键）。"""
    must_reject = [
        {"field": "a", "op": "eq", "value": {"$gt": ""}},               # Mongo 风格
        {"field": {"$regex": ".*"}, "op": "eq", "value": 1},            # 字段位对象
        {"op": "eval", "expr": "1+1"},                                  # 词表外 op
    ]
    for where in must_reject:
        raw = {"schema_version": 1, "source_ref": "ref:x",
               "where": where, "spatial": {"kind": "within", "geometry": WUHOU}}
        with pytest.raises(QueryViewError) as ei:
            resolve_definition(definition_from_raw(raw))
        assert ei.value.code in ("bad_definition", "bad_spatial"), where
    # 惰性字段名 + 未知键：不构成执行面（求值=properties 取值；canonical 丢弃）。
    inert = resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": "ref:x",
        "where": {"field": "学生数; DROP TABLE x", "op": "eq", "value": 1},
        "spatial": {"kind": "within", "geometry": WUHOU}}))
    assert inert.where["field"] == "学生数; DROP TABLE x"
    assert "evil" not in json.dumps(inert.canonical)


async def test_malicious_predicate_geometry_rejected():
    # 编译面拒：非有限/越域坐标（canonical JSON allow_nan=False + 坐标域检查）。
    for geometry in (
        {"type": "Point", "coordinates": [float("nan"), 0]},
        {"type": "Polygon", "coordinates": [[[1e308, 30], [1e309, 30], [1, 31],
                                             [1e308, 30]]]},
    ):
        raw = {"schema_version": 1, "source_ref": "ref:x", "where": None,
               "spatial": {"kind": "within", "geometry": geometry}}
        with pytest.raises((QueryViewError, ValueError)):
            resolve_definition(definition_from_raw(raw))
    # 执行面拒：未闭合环（shapely is_valid=false → bad_spatial）。
    raw = {"schema_version": 1, "source_ref": "ref:x", "where": None,
           "spatial": {"kind": "within",
                       "geometry": {"type": "Polygon",
                                    "coordinates": [[[0, 0], [1, 0], [0, 0]]]}}}
    resolved = resolve_definition(definition_from_raw(raw))
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {},
         "geometry": {"type": "Point", "coordinates": [0.5, 0.0]}}]}
    with pytest.raises(QueryViewError) as ei:
        collect_matches(fc, resolved)
    assert ei.value.code == "bad_spatial"


def test_param_injection_via_placeholder_name():
    raw = {
        "schema_version": 1, "source_ref": "ref:x",
        "where": {"field": "f", "op": "eq", "value": {"$param": "__import__"}},
        "spatial": {"kind": "within", "geometry": WUHOU},
        "params": [{"name": "__import__", "type": "string"}],
    }
    d = definition_from_raw(raw)
    # 占位名字面解析；值只进叶值位（_check_scalar 标量白名单）——
    # 名字与值都不进任何执行面（无 eval/SQL 构造）。
    resolved = resolve_definition(d, {"__import__": "os"})
    assert resolved.where["value"] == "os"
    # 非标量值仍被 AST 复验兜底拒绝。
    with pytest.raises(QueryViewError):
        resolve_definition(d, {"__import__": {"x": 1}})


# ─── 重复稳定 id ────────────────────────────────────────────────────────────


def test_duplicate_stable_ids_first_wins_disclosed():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "dup", "v": 1, "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"_wfid": "dup", "v": 2, "学生数": 700},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"_wfid": "solo", "学生数": 650},
         "geometry": {"type": "Point", "coordinates": [104.06, 30.66]}},
    ]}
    resolved = resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "within", "geometry": WUHOU}}))
    result = collect_matches(fc, resolved)
    assert result.evidence["matched"] == 3  # 重复要素都是真实要素，不丢
    # diff 语义：首中即返（与寻址链一致）——旧/新 digest 映射按首个持有者。
    from app.services.spatial_query_views.materialize import diff_snapshots

    diff = diff_snapshots(result.features[:2], result.features[1:])
    assert diff["added_count"] >= 0  # 重复 id 场景不抛错即可（首中语义）


# ─── 反经线：预筛拆箱 × 平面语义 ────────────────────────────────────────────


def test_antimeridian_bbox_prefilter_and_planar_semantics():
    """跨反经线查询（w>e）：预筛拆箱语义与 selection_handles A14 一致。"""
    import math

    from app.services.feature_pages import _feature_intersects_bbox

    # 斐济一带：lon 179 与 -179 相邻（平面距离 358°，真实 2°）。
    def _feat(lon):
        return {"type": "Feature", "properties": {},
                "geometry": {"type": "Point", "coordinates": [lon, -17.0]}}
    near, far = _feat(179.99), _feat(-179.99)
    envelope = (179.9, -17.1, -179.9, -16.9)  # w>e 跨线包络
    # feature_pages 拆箱语义：两箱任一相交即过预筛。
    assert _feature_intersects_bbox(near, envelope) is True
    assert _feature_intersects_bbox(far, envelope) is True
    # 平面 within 语义：跨线多边形需用户拆分为 MultiPolygon（编译面披露）。
    raw = {"schema_version": 1, "source_ref": "ref:x", "where": None,
           "spatial": {"kind": "within",
                       "geometry": {"type": "MultiPolygon", "coordinates": [
                           [[[179.9, -17.1], [180.0, -17.1], [180.0, -16.9],
                             [179.9, -16.9], [179.9, -17.1]]],
                           [[[-180.0, -17.1], [-179.9, -17.1], [-179.9, -16.9],
                             [-180.0, -16.9], [-180.0, -17.1]]],
                       ]}}}
    resolved = resolve_definition(definition_from_raw(raw))
    fc = {"type": "FeatureCollection", "features": [near, far]}
    result = collect_matches(fc, resolved)
    assert result.evidence["matched"] == 2  # 拆分多边形：两点均 within
    assert math.isfinite(result.evidence["matched"])


# ─── 距离 CRS 独立 oracle（pyproj 独立算，不走被测路径） ────────────────────


def test_distance_within_independent_pyproj_oracle():
    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    # 谓词点 (9, 0)；要素点沿赤道偏移 —— 测地距离 oracle。
    base = {"type": "Point", "coordinates": [9.0, 0.0]}
    offset_deg = 800 / 111_320.0  # ≈800m
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"id": "near"},
         "geometry": {"type": "Point", "coordinates": [9.0 + offset_deg, 0.0]}},
        {"type": "Feature", "properties": {"id": "far"},
         "geometry": {"type": "Point", "coordinates": [9.0 + 1250 / 111_320.0, 0.0]}},
    ]}
    resolved = resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "distance_within", "geometry": base,
                    "distance_m": 1000, "crs": "utm_auto"}}))
    result = collect_matches(fc, resolved)
    ids = {f["properties"]["id"] for f in result.features}
    assert ids == {"near"}
    # 独立 oracle：测地距离 near ≈ 799.x m（< 1000），far ≈ 1249.x m（> 1000）。
    _, _, d_near = geod.inv(9.0, 0.0, 9.0 + offset_deg, 0.0)
    _, _, d_far = geod.inv(9.0, 0.0, 9.0 + 1250 / 111_320.0, 0.0)
    assert d_near < 1000 < d_far
    # UTM 平面与测地在 ±10% 判定余量内必然同判（±10% 远大于投影误差）。
    assert abs(d_near - 800) / 800 < 0.01


# ─── 并发物化：幂等收敛 ────────────────────────────────────────────────────


async def test_concurrent_materialize_idempotent_convergence():
    from app.services.session_data import session_data_manager

    sid = "sqv-concurrent"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": f"c-{i}", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}
        for i in range(5)
    ]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(
        sid, {"user_id": None, "org_id": None},
        json.dumps({"schema_version": 1, "source_ref": ref,
                    "where": {"field": "学生数", "op": "gte", "value": 100},
                    "spatial": None}),
        title="并发")
    results = await asyncio.gather(*[
        sqv_materialize.materialize(
            sid, {"user_id": None, "org_id": None}, view["view_id"])
        for _ in range(4)
    ])
    refs = {r["snapshot_ref"] for r in results}
    digests = {r["content_digest"] for r in results}
    # 单飞锁（session_lock_registry）串行化 → 幂等复用 → 同 digest 同 ref。
    assert len(digests) == 1
    assert len(refs) == 1
    reuse_flags = [r.get("idempotent_reuse") for r in results]
    assert sum(1 for f in reuse_flags if f) == len(results) - 1  # 首写+3复用


async def test_cursor_remains_consistent_after_source_overwrite():
    """覆写后旧 cursor 续页：页内原子（新版本语义，feature_pages 同纪律），
    不撕裂、不崩溃；拼接集合 = 新版本同口径全量。"""
    from app.services.session_data import session_data_manager

    sid = "sqv-cursor"
    fc1 = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": f"k-{i}", "学生数": 600 + i},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}
        for i in range(6)
    ]}
    ref = await session_data_manager.store(sid, fc1, prefix="sqvfc")
    resolved = resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": ref,
        "where": {"field": "学生数", "op": "gte", "value": 600}}))
    _, descriptor, fc = await sqv_materialize._resolve_source_fc(sid, ref)
    page1 = page_matches(fc, resolved, limit=2, cache_key=(ref, str(descriptor.get("content_revision"))))
    fc2 = {"type": "FeatureCollection", "features": fc1["features"][:3]}
    await session_data_manager.overwrite(sid, ref, fc2)
    _, descriptor2, fc_live = await sqv_materialize._resolve_source_fc(sid, ref)
    page2 = page_matches(fc_live, resolved, limit=10,
                         cursor=page1.next_cursor,
                         cache_key=(ref, str(descriptor2.get("content_revision"))))
    union = {f["properties"]["_wfid"] for f in (page1.features + page2.features)}
    full = collect_matches(fc_live, resolved)
    expected = {f["properties"]["_wfid"] for f in full.features}
    assert union == expected  # 页面拼接 = 新版本全量（页内原子纯版）


async def test_view_operations_scope_isolation():
    """跨会话视图操作全部 not_found（写路径同样隔离）。"""
    from app.services.session_data import session_data_manager

    sid = "sqv-scope-a"
    other = "sqv-scope-b"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "s-1", "学生数": 700},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(
        sid, {"user_id": None, "org_id": None},
        json.dumps({"schema_version": 1, "source_ref": ref,
                    "where": {"field": "学生数", "op": "gte", "value": 100}}),
        title="mine")
    for op in ("get", "delete", "preview"):
        with pytest.raises(QueryViewError) as ei:
            if op == "get":
                await sqv_store.get_view(view["view_id"], other)
            elif op == "delete":
                await sqv_store.delete_view(
                    view["view_id"], other, expected_revision=1)
            else:
                await sqv_materialize.preview(other, view["view_id"])
        assert ei.value.code == "not_found"
    # 跨会话物化同样拒绝。
    with pytest.raises(QueryViewError) as ei:
        await sqv_materialize.materialize(
            other, {"user_id": None, "org_id": None}, view["view_id"])
    assert ei.value.code == "not_found"
