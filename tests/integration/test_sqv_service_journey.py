"""SQV（GOAL-20261129-02）服务旅程：持久化 + 物化 + stale/diff + apply 层。

真实链：definition_from_raw → save_view（SQLite 行）→ 源 ref（强版本
session store）→ preview（零突变 + diff）→ materialize（幂等 + 派生 ref +
artifact 台账）→ 源覆写（revision 前进）→ stale 显式确认 → apply_layer
（MapSpec CAS）→ 回读验证。oracle 全手算（fixture 属性表枚举）。
"""
from __future__ import annotations

import pytest

from app.services.spatial_query_views import materialize as sqv_materialize
from app.services.spatial_query_views import store as sqv_store
from app.services.spatial_query_views.contract import definition_from_raw
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.materialize import diff_snapshots

pytestmark = pytest.mark.asyncio

SESSION = "sqv-journey-session"
OTHER_SESSION = "sqv-journey-other"
ACTOR = {"user_id": "sqv-user", "org_id": None}

WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


def _school(i, lon, lat, students, cat="小学", wfid=None):
    props = {"名称": f"学校{i}", "学生数": students, "类型": cat}
    if wfid:
        props["_wfid"] = wfid
    return {"type": "Feature", "properties": props,
            "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def _fc_v1():
    """v1 源：区内 3（600/800/300），区外 1。手算 oracle 基准。"""
    return {"type": "FeatureCollection", "features": [
        _school(1, 104.05, 30.65, 600, wfid="w-1"),
        _school(2, 104.05, 30.62, 800, wfid="w-2"),
        _school(3, 104.06, 30.63, 300, wfid="w-3"),
        _school(4, 104.15, 30.65, 900, wfid="w-4"),  # 区外
    ]}


def _fc_v2():
    """v2 源：w-1 改属性（600→700）、w-3 删除、新增 w-5。diff 手算基准。"""
    return {"type": "FeatureCollection", "features": [
        _school(1, 104.05, 30.65, 700, wfid="w-1"),   # changed
        _school(2, 104.05, 30.62, 800, wfid="w-2"),   # unchanged
        _school(4, 104.15, 30.65, 900, wfid="w-4"),   # 区外不变
        _school(5, 104.02, 30.68, 550, wfid="w-5"),   # added（区内）
    ]}


DEFINITION = {
    "schema_version": 1,
    "source_ref": "",  # 运行时填充
    "where": {"op": "and", "terms": [
        {"field": "类型", "op": "eq", "value": "小学"},
        {"field": "学生数", "op": "gte", "value": 550}]},
    "spatial": {"kind": "within", "geometry": WUHOU},
    "order": "-学生数",
    "params": [],
}

REF = ""


async def _seed_source() -> str:
    from app.services.session_data import session_data_manager

    global REF
    if not REF:
        REF = await session_data_manager.store(SESSION, _fc_v1(), prefix="sqvfc")
    return REF


async def _make_view(title="区内达标小学") -> dict:
    ref = await _seed_source()
    raw = dict(DEFINITION)
    raw["source_ref"] = ref
    return await sqv_store.save_view(SESSION, ACTOR, raw, title=title)


# ─── diff_snapshots 单元（稳定 id × 内容 digest） ───────────────────────────


def test_diff_snapshots_hand_computed():
    old = _fc_v1()["features"]
    new = _fc_v2()["features"]
    diff = diff_snapshots(old, new)
    assert diff["added_count"] == 1          # w-5
    assert diff["removed_count"] == 1        # w-3（含属性变化不掩盖删除）
    assert diff["changed_count"] == 1        # w-1（学生数 600→700）
    assert diff["unchanged_count"] == 2      # w-2、w-4
    assert diff["added_sample"] == ["w-5"]
    assert diff["removed_sample"] == ["w-3"]
    assert diff["changed_sample"] == ["w-1"]


# ─── CRUD：保存/CAS/归属 ────────────────────────────────────────────────────


class TestViewCrud:
    async def test_save_get_list(self):
        view = await _make_view()
        assert view["revision"] == 1
        assert view["title"] == "区内达标小学"
        assert view["source_revision"] >= 1
        assert view["fingerprint"]
        got = await sqv_store.get_view(view["view_id"], SESSION)
        assert got["definition"]["source_ref"] == REF
        views = await sqv_store.list_views(SESSION)
        assert any(v["view_id"] == view["view_id"] for v in views)

    async def test_no_existence_leak_across_sessions(self):
        view = await _make_view()
        with pytest.raises(QueryViewError) as ei:
            await sqv_store.get_view(view["view_id"], OTHER_SESSION)
        assert ei.value.code == "not_found"

    async def test_update_cas_conflict_and_success(self):
        view = await _make_view()
        with pytest.raises(QueryViewError) as ei:
            await sqv_store.update_view(
                view["view_id"], SESSION, expected_revision=99, title="x")
        assert ei.value.code == "conflict"
        updated = await sqv_store.update_view(
            view["view_id"], SESSION, expected_revision=view["revision"],
            title="新标题")
        assert updated["revision"] == view["revision"] + 1
        assert updated["title"] == "新标题"

    async def test_update_definition_clears_snapshot(self):
        view = await _make_view()
        # 先物化出 snapshot。
        await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        after = await sqv_store.get_view(view["view_id"], SESSION)
        assert after["snapshot"] and after["snapshot"].get("ref_id")
        # 定义变化 → snapshot 指针清空（旧 ref 保留在会话，可复现）。
        ref = await _seed_source()
        raw = dict(DEFINITION)
        raw["source_ref"] = ref
        raw["where"] = {"field": "学生数", "op": "gte", "value": 100}
        updated = await sqv_store.update_view(
            view["view_id"], SESSION, expected_revision=after["revision"],
            definition_raw=raw)
        assert updated["snapshot"] is None
        assert updated["snapshot_digest"] is None
        assert updated["fingerprint"] != view["fingerprint"]

    async def test_archive_and_delete(self):
        view = await _make_view()
        archived = await sqv_store.set_view_status(
            view["view_id"], SESSION, status="archived",
            expected_revision=view["revision"])
        assert archived["status"] == "archived"
        assert not any(
            v["view_id"] == view["view_id"]
            for v in await sqv_store.list_views(SESSION))
        with pytest.raises(QueryViewError) as ei:
            await sqv_store.set_view_status(
                view["view_id"], SESSION, status="bogus",
                expected_revision=archived["revision"])
        assert ei.value.code == "bad_definition"
        out = await sqv_store.delete_view(
            view["view_id"], SESSION,
            expected_revision=archived["revision"])
        assert out["deleted"] is True
        with pytest.raises(QueryViewError):
            await sqv_store.get_view(view["view_id"], SESSION)
        # delete 需要 CAS（R1 P2）：错 revision typed 拒绝。
        view2 = await _make_view()
        with pytest.raises(QueryViewError) as ei2:
            await sqv_store.delete_view(
                view2["view_id"], SESSION, expected_revision=99)
        assert ei2.value.code == "conflict"


# ─── 物化：幂等 / stale / diff ──────────────────────────────────────────────


class TestMaterialize:
    async def test_materialize_creates_ref_with_receipt(self):
        view = await _make_view()
        receipt = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        assert receipt["snapshot_ref"].startswith("ref:sqv-")
        assert receipt["feature_count"] == 2  # 手算：600、800 ≥550 且区内
        assert receipt["idempotent_reuse"] is False
        assert receipt["evidence"]["invalid_geometry"] == 0
        # 派生 ref 真实可读，内容即查询结果。
        from app.services.session_data import session_data_manager

        res = await session_data_manager.get_ref_data_shared(
            SESSION, receipt["snapshot_ref"])
        assert res.success
        names = sorted(f["properties"]["名称"] for f in res.data["features"])
        assert names == ["学校1", "学校2"]

    async def test_materialize_idempotent_reuse(self):
        view = await _make_view()
        first = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        second = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        assert second["idempotent_reuse"] is True
        assert second["snapshot_ref"] == first["snapshot_ref"]

    async def test_source_change_blocks_and_confirms(self):
        """源前进 → typed stale（不无声重算）；confirm_stale 显式切换。"""
        from app.services.session_data import session_data_manager

        view = await _make_view()
        first = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        assert session_data_manager is not None
        # 覆写源 → revision 前进。
        ok = await session_data_manager.overwrite(SESSION, REF, _fc_v2())
        assert ok is True
        with pytest.raises(QueryViewError) as ei:
            await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        assert ei.value.code == "stale"
        assert ei.value.detail["anchor_revision"] == first["source_revision"]
        assert ei.value.detail["live_revision"] == first["source_revision"] + 1
        # 旧 snapshot 不变（旧 ref 仍可读）。
        old_res = await session_data_manager.get_ref_data_shared(
            SESSION, first["snapshot_ref"])
        assert len(old_res.data["features"]) == 2
        # 显式确认切换。
        confirmed = await sqv_materialize.materialize(
            SESSION, ACTOR, view["view_id"], confirm_stale=True)
        assert confirmed["snapshot_ref"] != first["snapshot_ref"]
        # 手算 v2：w-1(700)、w-2(800)、w-5(550) —— 全部区内且 ≥550。
        assert confirmed["feature_count"] == 3
        res = await session_data_manager.get_ref_data_shared(
            SESSION, confirmed["snapshot_ref"])
        names = sorted(f["properties"]["_wfid"] for f in res.data["features"])
        assert names == ["w-1", "w-2", "w-5"]

    async def test_preview_zero_mutation_with_diff(self):
        """preview 零突变 + 手算 diff（独立源，不共享全局 REF）。"""
        from app.services.session_data import session_data_manager

        ref = await session_data_manager.store(SESSION, _fc_v1(), prefix="sqvfc")
        raw = dict(DEFINITION)
        raw["source_ref"] = ref
        view = await sqv_store.save_view(SESSION, ACTOR, raw, title="预览视图")
        await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        refs_before = len(await session_data_manager.list_refs(SESSION))
        await session_data_manager.overwrite(SESSION, ref, _fc_v2())
        out = await sqv_materialize.preview(SESSION, view["view_id"])
        assert out["stale"] is True
        assert out["mutation"] == "none"
        assert out["diff"]["added_count"] == 1      # w-5 新命中
        assert out["diff"]["changed_count"] == 1    # w-1（600→700，属性变）
        assert out["diff"]["removed_count"] == 0    # 无命中要素被删除
        assert out["diff"]["unchanged_count"] == 1  # w-2
        refs_after = len(await session_data_manager.list_refs(SESSION))
        assert refs_after == refs_before  # 零突变：无新 ref

    async def test_source_unavailable_fail_closed(self):
        view = await _make_view()
        raw = dict(DEFINITION)
        raw["source_ref"] = "ref:geojson-nonexistent00"
        # 锚在更新时刻即 fail-closed（无锚视图会让 stale 语义失效）。
        with pytest.raises(QueryViewError) as ei:
            await sqv_store.update_view(
                view["view_id"], SESSION, expected_revision=view["revision"],
                definition_raw=raw)
        assert ei.value.code == "source_unavailable"


# ─── apply 层：MapSpec CAS（真层，非视觉 filter） ───────────────────────────


class TestApplyLayer:
    async def test_apply_requires_materialized_snapshot(self):
        view = await _make_view()
        with pytest.raises(QueryViewError) as ei:
            await sqv_materialize.apply_layer(
                SESSION, ACTOR, view["view_id"], origin="agent")
        assert ei.value.code == "not_found"

    async def test_apply_creates_real_mapspec_layer(self):
        from app.services.mapspec_store import mapspec_store

        view = await _make_view()
        receipt = await sqv_materialize.materialize(SESSION, ACTOR, view["view_id"])
        # user 路径不带 revision → typed 拒绝（CAS 纪律）。
        with pytest.raises(QueryViewError) as ei:
            await sqv_materialize.apply_layer(SESSION, ACTOR, view["view_id"])
        assert ei.value.code == "conflict"
        result = await sqv_materialize.apply_layer(
            SESSION, ACTOR, view["view_id"], origin="agent")
        assert result["success"] is True, result
        assert result["snapshot_ref"] == receipt["snapshot_ref"]
        assert result["condition_note"]
        spec = await mapspec_store.get_mapspec(SESSION)
        layers = spec.get("layers", []) if isinstance(spec, dict) else []
        match = [lyr for lyr in layers if lyr.get("id") == result["layer_id"]]
        assert len(match) == 1
        layer = match[0]
        # 派生层是真实数据层（provenance + 条件披露 + ref 指针）。
        assert layer["provenance"]["result_ref"] == receipt["snapshot_ref"]
        assert layer["provenance"]["fingerprint"] == view["fingerprint"]
        assert layer["metadata"]["condition_note"]
        src = (spec.get("sources") or {}).get(layer["source"], {})
        assert src.get("ref_id") == receipt["snapshot_ref"] or \
            src.get("ref") == receipt["snapshot_ref"]


# ─── definition_from_raw 与行往返 ───────────────────────────────────────────


async def test_definition_roundtrip_via_row():
    view = await _make_view()
    redef = definition_from_raw(view["definition"])
    from app.services.spatial_query_views.contract import resolve_definition

    r2 = resolve_definition(redef)
    assert r2.fingerprint == view["fingerprint"]
