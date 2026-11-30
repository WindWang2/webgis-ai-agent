"""SQV 成都旅程（GOAL-20261129-02 WP6 J1/J2）—— 服务级真实链路。

J1（成都小学 × 区县）：图上圈选（bbox 范围）→ 属性筛选 → 保存 → 物化 →
可见图层（MapSpec 真层）+ 表格（分页读面）+ 统计（各街道分组聚合）→
更改条件 → 旧 snapshot 不变 → 导出（content digest 回读）。

J2（两版本源 + revoke + 重启）：v1/v2 覆写 → stale 阻塞/显式确认 →
preview 零突变 → 源 revoke（alias 悬空）typed fail-closed → 重启后
（DB 行仍在 + 会话 ref 重放）物化内容确定性一致。

oracle：全部手算（fixture 属性表枚举），不调用生产 evaluator 生成期望。
"""
from __future__ import annotations

import hashlib
import json

import pytest

from app.services.spatial_query_views import materialize as sqv_materialize
from app.services.spatial_query_views import store as sqv_store

pytestmark = pytest.mark.asyncio

SESSION = "sqv-j1-chengdu"
OTHER = "sqv-j1-other"
ACTOR = {"user_id": "j1-user", "org_id": None}

#: 武侯区（合成近方形，成都）
WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.12, 30.6], [104.12, 30.72], [104.0, 30.72],
                     [104.0, 30.6]]],
}
#: 金牛区（北邻）
JINNIU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.72], [104.12, 30.72], [104.12, 30.82], [104.0, 30.82],
                     [104.0, 30.72]]],
}

#: 手算表：武侯区内小学（学生数, 街道, 建成年份编码）
WUHOU_SCHOOLS = [
    ("w-1", 620, "浆洗街街道", "2015-09"),
    ("w-2", 780, "望江路街道", "2018-03"),
    ("w-3", 540, "玉林街道", "2021-06"),
    ("w-4", 860, "浆洗街街道", "2010-05"),
    ("w-5", 300, "望江路街道", "2022-11"),
]
#: 区外（金牛/龙泉）——任何空间谓词都不得命中
OUT_SCHOOLS = [
    ("j-1", 700, "金牛区内", "2016-04"),
    ("l-1", 950, "龙泉驿", "2019-10"),
]


def _school(fid, students, street, built, lon, lat):
    return {"type": "Feature",
            "properties": {"_wfid": fid, "学生数": students, "街道": street,
                           "建成年月": built, "类型": "小学"},
            "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def _schools_fc():
    feats = []
    # 武侯区内（lon 104.02-104.10 / lat 30.62-30.70）
    coords = [(104.02, 30.62), (104.05, 30.64), (104.08, 30.66),
              (104.10, 30.62), (104.04, 30.70)]
    for (fid, students, street, built), (lon, lat) in zip(WUHOU_SCHOOLS, coords):
        feats.append(_school(fid, students, street, built, lon, lat))
    # 区外
    feats.append(_school("j-1", 700, "金牛区内", "2016-04", 104.05, 30.75))
    feats.append(_school("l-1", 950, "龙泉驿", "2019-10", 104.30, 30.60))
    return {"type": "FeatureCollection", "features": feats}


def _districts_fc():
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "武侯区"},
         "geometry": WUHOU},
        {"type": "Feature", "properties": {"name": "金牛区"},
         "geometry": JINNIU},
    ]}


REF_SCHOOLS = ""


async def _seed() -> str:
    from app.services.session_data import session_data_manager

    global REF_SCHOOLS
    if not REF_SCHOOLS:
        REF_SCHOOLS = await session_data_manager.store(
            SESSION, _schools_fc(), prefix="sqvfc")
        await session_data_manager.store(SESSION, _districts_fc(), prefix="sqvfc")
    return REF_SCHOOLS


def _def(ref, where, spatial=None):
    return json.dumps({
        "schema_version": 1,
        "source_ref": ref,
        "where": where,
        "spatial": spatial or {"kind": "within", "geometry": WUHOU},
        "order": "-学生数",
        "fields": ["_wfid", "学生数", "街道"],
    }, ensure_ascii=False)


def _digest_of_fc(features):
    return hashlib.sha256(json.dumps(
        {"type": "FeatureCollection", "features": features},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ═══ J1：圈选 → 筛选 → 保存 → 物化 → 图层/表格/统计 → 改条件 → 导出 ═══


class TestJ1ChengduSchoolJourney:
    async def test_full_journey(self):
        from app.services.feature_aggregate import aggregate_features
        from app.services.feature_pages import page_features
        from app.services.mapspec_store import mapspec_store
        from app.services.session_data import session_data_manager

        ref = await _seed()
        # 「圈选」= 用户在地图框选武侯一带 → 面板把视口 bbox 转为 within 谓词
        #（此处与 UI 同构：bboxPolygon(viewport.bounds)）。属性条件同 UI。
        bbox_circle = {
            "type": "Polygon",
            "coordinates": [[[104.01, 30.61], [104.11, 30.61], [104.11, 30.71],
                             [104.01, 30.71], [104.01, 30.61]]],
        }
        definition = _def(ref, {"op": "and", "terms": [
            {"field": "类型", "op": "eq", "value": "小学"},
            {"field": "学生数", "op": "gte", "value": 600}]},
            spatial={"kind": "within", "geometry": bbox_circle})

        # 1) 保存
        view = await sqv_store.save_view(SESSION, ACTOR, definition, title="武侯600+小学")
        assert view["source_revision"] >= 1

        # 2) 物化（手算：区内 ≥600 → w-1(620) w-2(780) w-4(860) = 3）
        receipt = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        assert receipt["feature_count"] == 3
        assert receipt["evidence"]["invalid_geometry"] == 0
        snapshot_ref = receipt["snapshot_ref"]

        # 3) 可见图层（MapSpec 真层，agent 面与面板同服务）
        applied = await sqv_materialize.apply_layer(
            SESSION, ACTOR, view["view_id"], origin="agent")
        assert applied["success"] is True
        spec = await mapspec_store.get_mapspec(SESSION)
        layer_ids = [lyr.get("id") for lyr in spec.get("layers", [])]
        assert applied["layer_id"] in layer_ids
        src_entry = (spec.get("sources") or {}).get(
            next(lyr for lyr in spec["layers"]
                 if lyr["id"] == applied["layer_id"])["source"])
        assert src_entry and (src_entry.get("ref_id") or src_entry.get("ref"))

        # 4) 表格（分页读面 = layer_browse 同一 feature_pages 真相）
        res = await session_data_manager.get_ref_data_shared(SESSION, snapshot_ref)
        fc = res.data
        page = page_features(fc, limit=2)
        assert page["returned"] == 2
        assert page["has_more"] is True
        page2 = page_features(fc, limit=10, cursor=page["next_cursor"])
        names = {f["properties"]["_wfid"]
                 for f in page["features"] + page2["features"]}
        assert names == {"w-1", "w-2", "w-4"}

        # 5) 统计（各街道分组聚合 = webgis_layer_aggregate 同一真相）
        agg = aggregate_features(fc, group_by="街道", agg="count")
        streets = {r["key"]: r["count"] for r in agg["rows"]}
        assert streets == {"浆洗街街道": 2, "望江路街道": 1}

        # 6) 更改条件（另存版本语义：旧 snapshot ref 不变可读）
        old_snapshot_ref = snapshot_ref
        old_digest = _digest_of_fc(fc["features"])
        updated = await sqv_store.update_view(
            view["view_id"], SESSION, expected_revision=view["revision"],
            definition_raw=_def(ref, {"op": "and", "terms": [
                {"field": "类型", "op": "eq", "value": "小学"},
                {"field": "学生数", "op": "gte", "value": 500}]},
                spatial={"kind": "within", "geometry": bbox_circle}))
        assert updated["snapshot"] is None  # 新定义未物化
        old_res = await session_data_manager.get_ref_data_shared(SESSION, old_snapshot_ref)
        assert old_res.success
        assert _digest_of_fc(old_res.data["features"]) == old_digest  # 旧快照逐字节可复现

        # 新定义物化（手算：区内 ≥500 → +w-3(540) = 4）
        receipt2 = await sqv_materialize.materialize(
            SESSION, ACTOR, view["view_id"], confirm_stale=False)
        assert receipt2["feature_count"] == 4
        assert receipt2["snapshot_ref"] != old_snapshot_ref

        # 7) 导出 = 派生 FC 内容回读（确定性 digest；格式交付走既有 data-delivery 面）
        out = await session_data_manager.get_ref_data_shared(
            SESSION, receipt2["snapshot_ref"])
        exported = json.dumps(out.data, ensure_ascii=False, sort_keys=True)
        assert hashlib.sha256(exported.encode()).hexdigest()[:16] \
            == hashlib.sha256(json.dumps(
                {"type": "FeatureCollection",
                 "features": out.data["features"]},
                ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        ids = sorted(f["properties"]["_wfid"] for f in out.data["features"])
        assert ids == ["w-1", "w-2", "w-3", "w-4"]

    async def test_cross_session_no_leak(self):
        ref = await _seed()
        view = await sqv_store.save_view(
            SESSION, ACTOR, _def(ref, {"field": "学生数", "op": "gte", "value": 600}),
            title="跨会话")
        with pytest.raises(Exception) as ei:
            await sqv_store.get_view(view["view_id"], OTHER)
        assert getattr(ei.value, "code", "") == "not_found"


# ═══ J2：两版本源 + stale + revoke + 重启确定性 ═══


class TestJ2VersionAndDurability:
    async def test_two_versions_and_confirm_switch(self):
        """手算：v1 快照 = {w-4,w-2,w-1}；v2 中 w-3(640) 新进入 → diff 仅新增。"""
        from app.services.session_data import session_data_manager

        ref = await _seed()
        view = await sqv_store.save_view(
            SESSION, ACTOR, _def(ref, {"field": "学生数", "op": "gte", "value": 600}),
            title="v1 视图")
        first = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        # 手算：≥600 且 within 武侯区 → w-1(620), w-2(780), w-4(860) = 3
        assert first["feature_count"] == 3

        # 源 v2：w-3 学生数 540→640（新进入 ≥600 集合）
        fc_v2 = _schools_fc()
        for f in fc_v2["features"]:
            if f["properties"]["_wfid"] == "w-3":
                f["properties"]["学生数"] = 640
        assert await session_data_manager.overwrite(SESSION, ref, fc_v2) is True

        # stale 阻塞 + preview 差异（手算：+w-3 新命中）
        with pytest.raises(Exception) as ei:
            await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        assert getattr(ei.value, "code", "") == "stale"
        preview = await sqv_materialize.preview(SESSION, view["view_id"])
        assert preview["stale"] is True
        assert preview["mutation"] == "none"
        # 手算：w-3(540→640) 本不在 v1 快照（<600 未命中）→ 纯新增。
        assert preview["diff"]["added_count"] == 1, json.dumps(
            preview["diff"], ensure_ascii=False)
        assert preview["diff"]["removed_count"] == 0
        assert preview["diff"]["changed_count"] == 0
        assert preview["diff"]["unchanged_count"] == 3

        # 显式确认切换（手算 v2：≥600 且区内 → 4）
        confirmed = await sqv_materialize.materialize(
            SESSION, ACTOR, view["view_id"], confirm_stale=True)
        assert confirmed["feature_count"] == 4
        assert confirmed["snapshot_ref"] != first["snapshot_ref"]

    async def test_revoke_fail_closed_and_restart_determinism(self):
        """源 revoke（alias 悬空）typed fail-closed；DB 视图重启可加载且
        重放物化内容确定性一致（同定义同源版本 → 同 content digest）。"""
        from app.services.session_data import session_data_manager

        sid = "sqv-j2-revoke"
        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"_wfid": "x-1", "学生数": 700},
             "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
        ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
        view = await sqv_store.save_view(
            sid, ACTOR,
            json.dumps({"schema_version": 1, "source_ref": ref,
                        "where": {"field": "学生数", "op": "gte", "value": 500},
                        "spatial": None}),
            title="revoke 视图")
        first = await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
        assert first["feature_count"] == 1

        # 「重启」= 清掉会话运行态（模拟会话过期/服务重启后 ref 丢失）；
        # DB 视图行仍在。
        await session_data_manager.clear_session(sid)
        views = await sqv_store.list_views(sid)
        assert len(views) == 1
        with pytest.raises(Exception) as ei:
            await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
        assert getattr(ei.value, "code", "") == "source_unavailable"

        # 重放：同内容源重新入库（同 definition）→ 物化内容 digest 与首跑一致。
        ref2 = await session_data_manager.store(sid, fc, prefix="sqvfc")
        raw = dict(view["definition"])
        raw["source_ref"] = ref2
        updated = await sqv_store.update_view(
            view["view_id"], sid, expected_revision=views[0]["revision"],
            definition_raw=json.dumps(raw, ensure_ascii=False))
        replay = await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
        assert replay["feature_count"] == first["feature_count"]
        assert replay["content_digest"] == first["content_digest"]
        assert updated["fingerprint"] != view["fingerprint"]  # 源 ref 变 → 指纹变
