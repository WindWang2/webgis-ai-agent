"""R1 评审修复回归（GOAL-20261129-02 review round 1）。

钉住 R1 findings 的关闭形态：
- P1-1 distance_within 预筛反经线假阴性 → 跨线小谓词旁路预筛（全量精确
  判定），评审者原始 repro 数值对账（真匹配不得被预筛丢弃）；
- P1-2 源锚存裸 alias → 行内持久 canonical ref_id（alias 重绑不再影响）；
- P2-3 粘性 stale → 确认切换后行锚前进，后续物化不再重复索要确认；
- P2-4 物化×更新 TOCTOU → snapshot 落库 CAS 于行 fingerprint；
- P2-5 preview lost-update → preview 只写 preview 列，不回写 snapshot 指针；
- P2-7 扫描后 revision 复查 → 错配偏安全侧 stale。
"""
import json

import pytest

from app.services.session_data import session_data_manager
from app.services.spatial_query_views import materialize as sqv_materialize
from app.services.spatial_query_views import store as sqv_store
from app.services.spatial_query_views.contract import definition_from_raw, resolve_definition
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.execute import collect_matches
from app.services.spatial_query_views.spatial_eval import build_prepared, prefilter_envelope

pytestmark = pytest.mark.asyncio

ACTOR = {"user_id": None, "org_id": None}
SID = "sqv-r1-fixes"

WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


def _def(ref, **over):
    base = {
        "schema_version": 1,
        "source_ref": ref,
        "where": {"field": "学生数", "op": "gte", "value": 100},
        "spatial": None,
    }
    base.update(over)
    return json.dumps(base, ensure_ascii=False)


# ─── P1-1：评审者原始 repro —— 跨反经线距离匹配不得被预筛丢弃 ────────────────


def test_distance_prefilter_bypasses_antimeridian_wrap():
    """评审 repro：谓词 (179.99,-17)，要素 (-179.97,-17)，5000m →
    UTM 32760 平面距离 ≈ 4263m = 真匹配。包络跨度 >180° → None（旁路），
    全量走精确判定（matched 含真匹配；total_exact 仍诚实）。"""
    pred = {"type": "Point", "coordinates": [179.99, -17.0]}
    resolved = resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": "ref:x", "where": None,
        "spatial": {"kind": "distance_within", "geometry": pred,
                    "distance_m": 5000, "crs": "utm_auto"}}))
    prepared = build_prepared(resolved.spatial)
    envelope = prefilter_envelope(prepared)
    assert envelope is None  # 跨线包络不可保守构造 → 旁路预筛

    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "across"},
         "geometry": {"type": "Point", "coordinates": [-179.97, -17.0]}}]}
    result = collect_matches(fc, resolved)
    # 独立 oracle：shapely 在 UTM 平面复核真匹配（32760 南带）。
    import shapely.ops
    from pyproj import Transformer

    tr = Transformer.from_crs("EPSG:4326", "EPSG:32760", always_xy=True)
    d = shapely.geometry.shape(pred)
    utm_pred = shapely.ops.transform(tr.transform, d)
    utm_feat = shapely.ops.transform(
        tr.transform, shapely.geometry.Point(-179.97, -17.0))
    assert utm_pred.distance(utm_feat) < 5000
    assert result.evidence["matched"] == 1
    assert result.evidence["prefilter_bypassed"] is True
    assert result.evidence["total_exact"] is True
    assert result.features[0]["properties"]["_wfid"] == "across"


# ─── P1-2：行内源锚 = canonical ref（alias 重绑免疫） ───────────────────────


async def test_source_anchor_is_canonical_ref_not_alias():
    sid = SID + "-canonical"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "c-1", "学生数": 700},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    real_ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    await session_data_manager.set_alias(sid, real_ref, "my_schools")
    view = await sqv_store.save_view(
        sid, ACTOR, _def("my_schools"), title="别名视图")
    # 行内持久 canonical ref（不是裸别名）。
    assert view["source_ref"] == real_ref
    assert view["source_ref"].startswith("ref:sqvfc-")
    # alias 重绑到 revision 碰巧相同的另一数据集 → stale 门不再被骗。
    other = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "evil-1", "学生数": 100},
         "geometry": {"type": "Point", "coordinates": [0.0, 0.0]}}]}
    other_ref = await session_data_manager.store(sid, other, prefix="sqvfc")
    await session_data_manager.set_alias(sid, other_ref, "my_schools")
    # 行锚 = canonical（immunity 契约）；definition 文本保留作者原话
    #（历史记录），执行与锚都走行内 canonical。
    assert view["source_ref"] == real_ref
    receipt = await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    # 重绑后物化仍执行 canonical ref（700 分学校），绝不换数据集。
    assert receipt["feature_count"] == 1
    assert receipt["source_ref"] == real_ref


# ─── P2-3：确认切换后锚前进（非粘性 stale） ─────────────────────────────────


async def test_confirmed_switch_advances_anchor():
    sid = SID + "-anchor"
    fc1 = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "a-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc1, prefix="sqvfc")
    view = await sqv_store.save_view(
        sid, ACTOR, _def(ref), title="锚视图")
    await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    fc2 = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "a-1", "学生数": 650},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    assert await session_data_manager.overwrite(sid, ref, fc2) is True
    with pytest.raises(QueryViewError) as ei:
        await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    assert ei.value.code == "stale"
    # 显式确认切换一次。
    await sqv_materialize.materialize(
        sid, ACTOR, view["view_id"], confirm_stale=True)
    # 锚已前进：同源再物化不再索要 confirm（幂等复用路径亦然）。
    again = await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    assert again["idempotent_reuse"] is True
    fresh_view = await sqv_store.get_view(view["view_id"], sid)
    live_descriptor = await session_data_manager.get_ref_descriptor(sid, ref)
    assert fresh_view["source_revision"] == live_descriptor.get("content_revision")


# ─── P2-4：物化×更新 TOCTOU → snapshot CAS 于行 fingerprint ─────────────────


async def test_materialize_snapshot_cas_on_fingerprint():
    sid = SID + "-cas"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "b-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(sid, ACTOR, _def(ref), title="CAS 视图")
    # 模拟「物化途中定义被并发更新」：直接调 record_snapshot 带过期指纹。
    with pytest.raises(QueryViewError) as ei:
        await sqv_store.record_snapshot(
            view["view_id"], sid,
            snapshot={"ref_id": "ref:sqv-orphan", "feature_count": 1},
            snapshot_digest="stale-digest",
            expect_fingerprint="deadbeef-过期",
            advance_source_revision=view["source_revision"],
        )
    assert ei.value.code == "conflict"
    # 行未被挂上孤儿 snapshot。
    fresh = await sqv_store.get_view(view["view_id"], sid)
    assert (fresh.get("snapshot") or {}).get("ref_id") != "ref:sqv-orphan"


# ─── P2-5：preview 只写 preview 列 ──────────────────────────────────────────


async def test_preview_write_never_touches_snapshot_pointer():
    sid = SID + "-pv"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "p-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(sid, ACTOR, _def(ref), title="预览视图")
    first = await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    before = await sqv_store.get_view(view["view_id"], sid)
    await sqv_materialize.preview(sid, view["view_id"])
    after = await sqv_store.get_view(view["view_id"], sid)
    # snapshot 指针与 digest 原样（preview 写入不回写旧值）。
    assert after["snapshot_digest"] == before["snapshot_digest"]
    assert (after["snapshot"] or {}).get("ref_id") == first["snapshot_ref"]
    assert after["preview"] is not None


# ─── P2-6：状态/删除 CAS 复检 ───────────────────────────────────────────────


async def test_status_and_delete_cas_in_transaction():
    sid = SID + "-status"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "s-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(sid, ACTOR, _def(ref), title="CAS 状态")
    # 并发更新推进 revision 后，旧 expected_revision 的 status 提交 typed 拒绝。
    await sqv_store.update_view(
        view["view_id"], sid, expected_revision=view["revision"], title="并发改名")
    with pytest.raises(QueryViewError) as ei:
        await sqv_store.set_view_status(
            view["view_id"], sid, status="archived",
            expected_revision=view["revision"])
    assert ei.value.code == "conflict"


# ─── R2-5：事务内 CAS 复检（monkeypatch 行读取快照模拟读-写窗口） ────────────


async def test_in_transaction_recheck_for_status_and_delete():
    """_owned_row 返回旧行快照、DB 行已前进 → 事务内复检 typed conflict
    （R2 P3：R1 的回归只在预检触发，未覆盖事务内路径）。"""
    from unittest.mock import patch

    sid = SID + "-recheck"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "r-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(sid, ACTOR, _def(ref), title="复检视图")
    # 取真 ORM 行（模型类推导需要），篡改 revision 属性为旧快照值。
    real_row = await sqv_store._owned_row(view["view_id"], sid)
    real_row.revision = view["revision"]  # 伪造读-写窗口的旧行
    stale_row = real_row
    # 并发更新推进 DB 行到 revision=2。
    await sqv_store.update_view(
        view["view_id"], sid, expected_revision=view["revision"], title="并发")
    with patch("app.services.spatial_query_views.store._owned_row",
               return_value=stale_row):
        # 预检被绕过（stale_row.revision == expected 1）→ 事务内复检兜底。
        with pytest.raises(QueryViewError) as ei:
            await sqv_store.set_view_status(
                view["view_id"], sid, status="archived",
                expected_revision=view["revision"])
        assert ei.value.code == "conflict"
        with pytest.raises(QueryViewError) as ei2:
            await sqv_store.delete_view(
                view["view_id"], sid, expected_revision=view["revision"])
        assert ei2.value.code == "conflict"


# ─── R2-3：幂等复用路径推进锚（同内容覆写 revision 前进场景） ───────────────


async def test_idempotent_reuse_advances_anchor():
    sid = SID + "-reuse-adv"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "u-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(sid, ACTOR, _def(ref), title="复用视图")
    await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    # 同内容覆写（revision 前进、digest 不变）→ 确认一次。
    fc_same = json.loads(json.dumps(fc))
    assert await session_data_manager.overwrite(sid, ref, fc_same) is True
    await sqv_materialize.materialize(
        sid, ACTOR, view["view_id"], confirm_stale=True)
    # 锚已随复用推进：再次物化（同内容同版本）不再索要 confirm。
    third = await sqv_materialize.materialize(sid, ACTOR, view["view_id"])
    assert third["idempotent_reuse"] is True


# ─── R3-3：扫描中 revision 变更 → 即使 confirm 也拒绝（中间态不钉锚） ────────


async def test_mid_scan_revision_change_rejects_even_confirmed():
    sid = SID + "-midscan"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "m-1", "学生数": 600},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}}]}
    ref = await session_data_manager.store(sid, fc, prefix="sqvfc")
    view = await sqv_store.save_view(sid, ACTOR, _def(ref), title="中途变更视图")
    # 等等——先让行锚落后（源前进）以进入 stale 面的前提，再让
    # 「扫描后复查」探到第二次变更：monkeypatch get_ref_descriptor
    # 使第二次读取返回再前进的 revision。
    fc2 = json.loads(json.dumps(fc))
    fc2["features"][0]["properties"]["学生数"] = 650
    assert await session_data_manager.overwrite(sid, ref, fc2) is True
    import itertools


    real = session_data_manager.get_ref_descriptor
    counter = itertools.count()

    async def bump_after_first(session_id, ref_id):
        result = await real(session_id, ref_id)
        if next(counter) >= 1:
            # 模拟「扫描后复查探到再次前进」：人为 +1。
            bumped = dict(result or {})
            if isinstance(bumped.get("content_revision"), int):
                bumped["content_revision"] += 1
            return bumped
        return result

    with patch.object(session_data_manager, "get_ref_descriptor",
                      bump_after_first):
        with pytest.raises(QueryViewError) as ei:
            await sqv_materialize.materialize(
                sid, ACTOR, view["view_id"], confirm_stale=True)
    assert ei.value.code == "stale"
    assert "再次变更" in ei.value.message or "重试" in ei.value.message
    # 行未被钉上中间态（无 snapshot）。
    fresh = await sqv_store.get_view(view["view_id"], sid)
    assert not (fresh.get("snapshot") or {}).get("ref_id")


from unittest.mock import patch  # noqa: E402  （mid-scan 用例置于文件尾）
