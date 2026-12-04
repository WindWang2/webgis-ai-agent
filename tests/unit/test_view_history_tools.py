"""视图历史工具族测试（GOAL-20261128-04 WP2/WP3）。

真实 registry dispatch + 真实 in-memory session store（与
test_interaction_scope_tool 同款）：注册面、历史范围解析、camera-only /
pinned 版本不可达 typed 拒绝、恢复命令与导航游标、锚点容量/重名。
"""
from __future__ import annotations

import uuid

import pytest

from app.services.gis_harness.interaction_ir.contracts import LedgerState
from app.services.gis_harness.interaction_ir.ingest import apply_event, LEDGER_KEY
from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry
from app.tools.view_history_tools import register_view_history_tools


def _sid() -> str:
    return f"vhist-{uuid.uuid4().hex[:10]}"


@pytest.fixture()
def registry():
    reg = ToolRegistry()
    register_view_history_tools(reg)
    return reg


def _vp(seq: int, *, center, zoom, bounds=None, origin=None, revision=None) -> dict:
    payload: dict = {"center": center, "zoom": zoom}
    if bounds is not None:
        payload["bounds"] = bounds
    if origin is not None:
        payload["origin"] = origin
    if revision is not None:
        payload["map_revision"] = revision
    return {
        "event_id": f"vt-{seq:08d}", "client_instance_id": "t-vh000001",
        "client_seq": seq, "kind": "viewport_settled", "payload": payload,
    }


async def _seed_ledger(sid: str, events: list, *, mutation_revision=None) -> None:
    state = LedgerState()
    for e in events:
        apply_event(state, e)
    await session_data_manager.set_map_state(sid, LEDGER_KEY, state.events)
    await session_data_manager.set_map_state(sid, "_interaction_ir_meta", {
        "server_seq": state.server_seq, "dropped": 0,
    })
    if mutation_revision is not None:
        await session_data_manager.set_map_state(
            sid, "_cartographic_mutation_revision", mutation_revision)


async def _dispatch(registry, name: str, args: dict, sid: str) -> dict:
    return await registry.dispatch(name, args, session_id=sid)


# ── webgis_view_scope ─────────────────────────────────────────────────────


async def test_scope_registered(registry):
    assert "webgis_view_scope" in registry._tools
    assert registry._models.get("webgis_view_scope") is not None


async def test_scope_previous_view_usable_current_mode(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72], revision=3),
    ], mutation_revision=3)
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "previous"}, sid)
    assert result["success"] is True
    assert result["status"] == "usable"
    assert result["epoch_seq"] == 1
    assert result["bbox"] == pytest.approx([103.85, 30.55, 104.25, 30.85])
    assert result["data_mode"] == "current_in_extent"
    assert result["data_freshness"] == "current"
    assert result["map_drifted"] is False


async def test_scope_pinned_version_unavailable_typed_rejection(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72], revision=5),
    ], mutation_revision=5)
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "1", "data_mode": "pinned"}, sid)
    assert result["success"] is False
    assert result["status"] == "unusable"
    assert result["reason"] == "data_version_unavailable"
    assert "current_in_extent" in result["correction_hint"]


async def test_scope_pinned_auto_epoch_honest_refusal(registry):
    """自动史只有相机/MapSpec revision 弱证据 —— pinned 如实拒绝并引导锚点
    （分级裁决：数据版本 pin 只在锚点面强成立）。"""
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=7),
    ], mutation_revision=7)
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "1", "data_mode": "pinned"}, sid)
    assert result["success"] is False
    assert result["reason"] == "data_version_unavailable"
    assert "锚点" in result["correction_hint"]


async def test_scope_pinned_anchor_strong_semantics(registry):
    """锚点保存时服务端快照数据集 revision → pinned 逐 ref 对账：
    全一致 → usable pinned；漂移 → typed 拒绝。"""
    from app.services.gis_situation.view_history import (
        save_view_anchor,
    )
    from app.services.session_data import session_data_manager as store

    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=7),
    ], mutation_revision=7)
    await save_view_anchor(
        sid, label="全市视图",
        epoch={
            "epoch_seq": 1, "origin": "user",
            "camera": {"center": [104.065, 30.659], "zoom": 10.0},
            "bounds": [103.85, 30.55, 104.25, 30.85],
            "crosses_antimeridian": False, "map_revision": 7,
            "camera_quality": "ok",
        },
        data_revisions={"ref:ds-a": 3, "ref:ds-b": 5},
    )
    # descriptor 缺席 = 不可验证 → typed 拒绝（fail-closed，不冒充 pin）
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "anchor:全市视图", "data_mode": "pinned"}, sid)
    assert result["success"] is False
    assert result["reason"] == "data_version_unavailable"
    assert "ref:ds-a" in (result.get("missing_refs") or [])

    # descriptor 全一致 → pinned usable（monkeypatch descriptor 读取）
    async def _fake_desc(sid_, ref):
        revisions = {"ref:ds-a": 3, "ref:ds-b": 5}
        return {"content_revision": revisions.get(ref)}

    orig = store.get_ref_descriptor
    store.get_ref_descriptor = _fake_desc  # type: ignore[method-assign]
    try:
        ok = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "anchor:全市视图", "data_mode": "pinned"}, sid)
    finally:
        store.get_ref_descriptor = orig  # type: ignore[method-assign]
    assert ok["success"] is True
    assert ok["data_freshness"] == "pinned"
    assert ok["pinned_refs"] == 2


async def test_scope_camera_only_epoch_typed_unusable(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0),  # 无 bounds（旧事件）
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72]),
    ])
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "1"}, sid)
    assert result["success"] is False
    assert result["reason"] == "no_verified_extent"


async def test_scope_out_of_range_bounds_not_usable(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[-5000.0, 30.55, 104.25, 30.85]),
    ])
    result = await _dispatch(registry, "webgis_view_scope", {"view_ref": "1"}, sid)
    assert result["success"] is False
    assert result["reason"] == "no_verified_extent"


async def test_scope_empty_history_typed(registry):
    sid = _sid()
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "previous"}, sid)
    assert result["success"] is False
    assert result["reason"] == "empty_history"


async def test_scope_antimeridian_split_boxes(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[179.5, 30.0], zoom=10.0,
            bounds=[179.0, 29.0, -179.5, 31.0], revision=2),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72], revision=2),
    ], mutation_revision=2)
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "previous"}, sid)
    assert result["success"] is True
    assert result["crosses_antimeridian"] is True
    assert result["boxes"] == [
        pytest.approx([179.0, 29.0, 180.0, 31.0]),
        pytest.approx([-180.0, 29.0, -179.5, 31.0]),
    ]
    # P3：跨反子午线只带拆分 boxes（raw w>e bbox 不再并存 —— 误用面）
    assert "bbox" not in result


async def test_scope_invalid_data_mode(registry):
    sid = _sid()
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "previous", "data_mode": "freeze"}, sid)
    assert result["reason"] == "invalid_data_mode"


# ── webgis_view_restore ───────────────────────────────────────────────────


async def test_restore_view_returns_camera_command_and_cursor(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72], revision=3),
    ])
    result = await _dispatch(registry, "webgis_view_restore",
                             {"view_ref": "previous"}, sid)
    assert result["success"] is True
    assert result["command"] == "set_map_view"
    assert result["params"]["center"] == pytest.approx([104.065, 30.659])
    assert result["view_origin"] == "restore"
    assert result["cursor_epoch_seq"] == 1
    cursor = await session_data_manager.get_state_field(sid, "_situation_view_cursor")
    assert cursor == {"epoch_seq": 1, "base_seq": 2}


async def test_restore_previous_after_cursor_walks_older(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85]),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72]),
        _vp(3, center=[104.083, 30.664], zoom=13.0,
            bounds=[104.02, 30.58, 104.18, 30.75]),
    ])
    r1 = await _dispatch(registry, "webgis_view_restore", {"view_ref": "previous"}, sid)
    assert r1["epoch_seq"] == 2
    r2 = await _dispatch(registry, "webgis_view_restore", {"view_ref": "previous"}, sid)
    assert r2["epoch_seq"] == 1  # 单调向旧（无 ping-pong）
    r3 = await _dispatch(registry, "webgis_view_restore", {"view_ref": "previous"}, sid)
    assert r3["success"] is False and r3["reason"] == "no_older_view"


async def test_restore_content_requires_confirmation(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=2),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72], revision=4),
    ])
    result = await _dispatch(registry, "webgis_view_restore",
                             {"view_ref": "1", "mode": "content"}, sid)
    assert result["success"] is True
    assert result["confirmation_required"] is True
    assert result["command"] is None  # 工具面零突变（REST preview→confirm 才执行）
    # P2-3：未发生的恢复不写导航游标
    cursor = await session_data_manager.get_state_field(sid, "_situation_view_cursor")
    assert cursor is None


async def test_restore_invalid_mode(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85])])
    result = await _dispatch(registry, "webgis_view_restore",
                             {"view_ref": "1", "mode": "hard"}, sid)
    assert result["reason"] == "invalid_mode"


# ── webgis_view_anchor ────────────────────────────────────────────────────


async def test_anchor_save_list_delete_cycle(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72], revision=3),
    ])
    saved = await _dispatch(registry, "webgis_view_anchor",
                            {"action": "save", "label": "武侯学区",
                             "view_ref": "previous", "note": "框选前"}, sid)
    assert saved["success"] is True
    assert saved.get("pinned_refs", 0) >= 0
    anchor_id = saved["anchor_id"]
    listed = await _dispatch(registry, "webgis_view_anchor", {"action": "list"}, sid)
    assert listed["count"] == 1
    assert listed["anchors"][0]["label"] == "武侯学区"
    deleted = await _dispatch(registry, "webgis_view_anchor",
                              {"action": "delete", "anchor_id": anchor_id}, sid)
    assert deleted["success"] is True
    empty = await _dispatch(registry, "webgis_view_anchor", {"action": "list"}, sid)
    assert empty["count"] == 0


async def test_anchor_save_requires_label(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85])])
    result = await _dispatch(registry, "webgis_view_anchor",
                             {"action": "save"}, sid)
    assert result["reason"] == "label_required"


async def test_anchor_duplicate_labels_resolvable_not_random(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85]),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72]),
        _vp(3, center=[104.083, 30.664], zoom=13.0,
            bounds=[104.02, 30.58, 104.18, 30.75]),
    ])
    await _dispatch(registry, "webgis_view_anchor",
                    {"action": "save", "label": "我的视图", "view_ref": "3"}, sid)
    await _dispatch(registry, "webgis_view_anchor",
                    {"action": "save", "label": "我的视图", "view_ref": "2"}, sid)
    # scope 解析重名 → 候选（不随机挑）
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "anchor:我的视图"}, sid)
    assert result["success"] is False
    assert result["reason"] == "anchor_ambiguous"
    assert len(result["candidates"]) == 2
    # 按 anchor_id 删除其一后可唯一解析
    listed = await _dispatch(registry, "webgis_view_anchor", {"action": "list"}, sid)
    victim = next(a["anchor_id"] for a in listed["anchors"] if a["epoch_seq"] == 2)
    await _dispatch(registry, "webgis_view_anchor",
                    {"action": "delete", "anchor_id": victim}, sid)
    ok = await _dispatch(registry, "webgis_view_scope",
                         {"view_ref": "anchor:我的视图"}, sid)
    assert ok["success"] is True and ok["epoch_seq"] == 3


async def test_anchor_capacity_limit_typed(registry):
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85])])
    from app.services.gis_situation.view_history import (
        ViewAnchor,
        ANCHOR_REGISTRY_KEY,
        MAX_VIEW_ANCHORS,
    )
    camera = {"center": [104.065, 30.659], "zoom": 10.0}
    snapshot = {
        "epoch_seq": 1, "origin": "user", "camera": camera,
        "bounds": [103.85, 30.55, 104.25, 30.85],
        "crosses_antimeridian": False, "map_revision": 1,
        "camera_quality": "ok",
    }
    entries = {}
    for i in range(MAX_VIEW_ANCHORS):
        a = ViewAnchor(anchor_id=f"vwa-{i:012d}", label=f"锚点{i}", epoch=snapshot)
        entries[a.anchor_id] = a.model_dump(mode="json")
    await session_data_manager.set_map_state(sid, ANCHOR_REGISTRY_KEY, entries)
    result = await _dispatch(registry, "webgis_view_anchor",
                             {"action": "save", "label": "超限"}, sid)
    assert result["success"] is False
    assert result["reason"] == "view_anchor_limit"


async def test_anchor_session_isolation(registry):
    """锚点属于会话注册表 —— 另一会话不可见（owner 隔离 by construction）。"""
    sid, other = _sid(), _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85])])
    await _dispatch(registry, "webgis_view_anchor",
                    {"action": "save", "label": "仅本会话"}, sid)
    listed = await _dispatch(registry, "webgis_view_anchor", {"action": "list"}, other)
    assert listed["count"] == 0
    result = await _dispatch(registry, "webgis_view_scope",
                             {"view_ref": "anchor:仅本会话"}, other)
    assert result["success"] is False
    assert result["reason"] in ("unknown_anchor", "empty_history")


async def test_anchor_default_ref_names_newest_epoch(registry):
    """P1-1 回归：缺省（不传 view_ref）= 命名**最新一张** —— 与工具描述
    「缺省=最新一张」一致；有游标时也不得错挂到 older 代。"""
    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85]),
        _vp(2, center=[104.043, 30.642], zoom=12.0,
            bounds=[103.95, 30.55, 104.08, 30.72]),
        _vp(3, center=[104.083, 30.664], zoom=13.0,
            bounds=[104.02, 30.58, 104.18, 30.75]),
    ])
    saved = await _dispatch(registry, "webgis_view_anchor",
                            {"action": "save", "label": "缺省命名"}, sid)
    assert saved["success"] is True
    assert saved["epoch_seq"] == 3  # 最新一张（非 previous 的 2）
    # 先做一次恢复（写游标 epoch 2），缺省命名仍指向最新代 3。
    await _dispatch(registry, "webgis_view_restore", {"view_ref": "previous"}, sid)
    saved2 = await _dispatch(registry, "webgis_view_anchor",
                             {"action": "save", "label": "缺省命名2"}, sid)
    assert saved2["success"] is True
    assert saved2["epoch_seq"] == 3


async def test_scope_pinned_anchor_drift_typed_refusal(registry):
    """P1-3 回归：锚点快照后数据集 revision 前进 → typed 拒绝（逐 ref 列出），
    绝不静默换数据（审查 C P1-3 的精确负例）。"""
    from app.services.gis_situation.view_history import save_view_anchor
    from app.services.session_data import session_data_manager as store

    sid = _sid()
    await _seed_ledger(sid, [
        _vp(1, center=[104.065, 30.659], zoom=10.0,
            bounds=[103.85, 30.55, 104.25, 30.85], revision=7),
    ], mutation_revision=7)
    await save_view_anchor(
        sid, label="漂移视图",
        epoch={
            "epoch_seq": 1, "origin": "user",
            "camera": {"center": [104.065, 30.659], "zoom": 10.0},
            "bounds": [103.85, 30.55, 104.25, 30.85],
            "crosses_antimeridian": False, "map_revision": 7,
            "camera_quality": "ok",
        },
        data_revisions={"ref:ds-a": 3},
    )

    async def _fake_desc(sid_, ref):
        # 数据已前进：锚点快照 3 → 当前 4（MapSpec revision 未动）
        return {"content_revision": 4}

    orig = store.get_ref_descriptor
    store.get_ref_descriptor = _fake_desc  # type: ignore[method-assign]
    try:
        result = await _dispatch(registry, "webgis_view_scope",
                                 {"view_ref": "anchor:漂移视图", "data_mode": "pinned"}, sid)
    finally:
        store.get_ref_descriptor = orig  # type: ignore[method-assign]
    assert result["success"] is False
    assert result["reason"] == "data_version_unavailable"
    assert result["drifted_refs"] == ["ref:ds-a"]
    assert "current_in_extent" in result["correction_hint"]


async def test_scope_history_store_read_failed_distinct_reason(registry, monkeypatch):
    """P3 回归：史面存储读失败 ≠ 空史 —— fail-closed 分型。"""
    from app.services.session_data import session_data_manager as store

    sid = _sid()

    async def _boom(sid_, field):
        raise RuntimeError("storage down")

    orig = store.get_state_field
    store.get_state_field = _boom  # type: ignore[method-assign]
    try:
        result = await _dispatch(registry, "webgis_view_scope",
                                 {"view_ref": "previous"}, sid)
    finally:
        store.get_state_field = orig  # type: ignore[method-assign]
    assert result["success"] is False
    assert result["reason"] == "view_history_unavailable"
