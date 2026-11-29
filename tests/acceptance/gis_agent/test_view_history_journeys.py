"""视图历史旅程 J1–J8（GOAL-20261128-04 WP5）。

分层归属（诚实标注）：本文件是「后端回放层」journey —— 覆盖事件语义/
历史指代解析/受控恢复/并发负例/性能预算；浏览器层旅程见
frontend/e2e/journeys/j27-view-history.journey.ts。全链走生产函数（无影子
实现）：IR ingest 与回放同一路径、工具经真实 ToolRegistry、scope 消费经
真实数据面（feature_pages.count_matching —— 与 G24 selection handles 同一
计数链），断言**实际 bbox/feature IDs** 而非助手文字。
"""
from __future__ import annotations

import time
import uuid

import pytest

from app.services.feature_pages import count_matching
from app.services.gis_harness.interaction_ir.contracts import LedgerState
from app.services.gis_harness.interaction_ir.ingest import apply_event
from app.services.gis_situation.view_history import (
    MAX_VIEW_EPOCHS,
    project_view_history,
    resolve_view_ref,
)
from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry
from app.tools.view_history_tools import register_view_history_tools


def _sid(prefix: str) -> str:
    return f"vhj-{prefix}-{uuid.uuid4().hex[:8]}"


def _ev(seq: int, kind: str, payload: dict, instance: str = "t-vhj-0001", **extra) -> dict:
    tag = instance.replace("t-vhj-", "").replace("tab-", "")
    return {
        "event_id": f"vhj-{tag}-{seq:06d}", "client_instance_id": instance,
        "client_seq": seq, "kind": kind, "payload": payload, **extra,
    }


def _vp(seq, center, zoom, bounds, *, origin=None, revision=None, instance="t-vhj-0001"):
    payload = {"center": center, "zoom": zoom, "bounds": bounds}
    if origin is not None:
        payload["origin"] = origin
    if revision is not None:
        payload["map_revision"] = revision
    return _ev(seq, "viewport_settled", payload, instance=instance)


CHENGDU = ([104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85])
WUHOU = ([104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72])
JINJIANG = ([104.083, 30.664], 13.0, [104.02, 30.58, 104.18, 30.75])


def _schools_fc(count: int = 12):
    """成都附近合成学校点：前 8 所落在武侯框内（oracle 可手算）。"""
    features = []
    for i in range(count):
        if i < 8:
            lng, lat = 103.98 + i * 0.012, 30.60 + i * 0.012   # 武侯框内
        else:
            lng, lat = 104.20 + i * 0.004, 30.80 + i * 0.002   # 框外（北部）
        features.append({
            "type": "Feature", "id": f"sch-{i + 1}",
            "geometry": {"type": "Point", "coordinates": [lng, lat]},
            "properties": {"name": f"school-{i + 1}"},
        })
    return {"geojson": {"type": "FeatureCollection", "features": features}}


async def _seed(sid: str, events: list, extra: dict | None = None) -> None:
    state = LedgerState()
    for e in events:
        apply_event(state, e)
    await session_data_manager.set_map_state(sid, "_interaction_ir_ledger", state.events)
    await session_data_manager.set_map_state(sid, "_interaction_ir_meta", {
        "server_seq": state.server_seq, "dropped": 0,
    })
    if extra:
        await session_data_manager.set_map_state_fields(sid, extra)


@pytest.fixture()
def registry():
    reg = ToolRegistry()
    register_view_history_tools(reg)
    return reg


# ── J1：成都全市 → 武侯 → 框选 → 切专题 →「回到刚才那张图，按那个范围算密度」──


async def test_j1_back_reference_extent_feeds_real_analysis(registry):
    sid = _sid("j1")
    ref_id = await session_data_manager.store(sid, _schools_fc())
    await _seed(sid, [
        _vp(1, *CHENGDU, revision=3),
        # 用户缩放到武侯区（真实视口落定 → 新代）
        _vp(2, *WUHOU, revision=3),
        # 武侯框选（8 命中 + bbox 上行 —— SW-02 同款；选择真相在 selection 面）
        _ev(3, "feature_selected", {
            "layer_id": "schools", "dataset_ref": ref_id,
            "selected_ids": [f"sch-{i}" for i in range(1, 9)],
            "matched_count": 8, "bbox": WUHOU[2],
        }),
        # 用户切去锦江专题（显著移动 → 新代）
        _vp(4, *JINJIANG, revision=4),
    ], extra={"_cartographic_mutation_revision": 4})

    # 「回到刚才那张图」→ previous = 最新代（4，锦江）的更旧一代（2，武侯）。
    result = await registry.dispatch("webgis_view_scope", {
        "view_ref": "previous",
    }, session_id=sid)
    assert result["success"] is True
    assert result["status"] == "usable"
    assert result["epoch_seq"] == 2
    assert result["bbox"] == pytest.approx(WUHOU[2])
    assert result["data_mode"] == "current_in_extent"
    assert result["data_freshness"] == "current"
    assert result["map_revision_then"] == 3

    # 真实数据面消费：历史范围内**实际命中数**（非助手文字 —— 直接走
    # feature_pages.count_matching，与 G24 selection handles 同链）。
    payload = await session_data_manager.get(sid, ref_id)
    features = payload["geojson"]["features"]
    n = count_matching(features, where=None, bbox=tuple(result["bbox"]))
    assert n == 8  # 武侯框：8 所（oracle 手算）

    # 「回到成都全市」→ 显式 epoch_seq 1。
    chengdu = await registry.dispatch("webgis_view_scope", {
        "view_ref": "1", "data_mode": "pinned",
    }, session_id=sid)
    # pinned：版本不可达（当前 revision=4 ≠ then=3）→ typed 拒绝 + 替代
    assert chengdu["success"] is False
    assert chengdu["reason"] == "data_version_unavailable"
    chengdu_current = await registry.dispatch("webgis_view_scope", {
        "view_ref": "1", "data_mode": "current_in_extent",
    }, session_id=sid)
    assert chengdu_current["success"] is True
    assert chengdu_current["bbox"] == pytest.approx(CHENGDU[2])
    n2 = count_matching(features, where=None, bbox=tuple(chengdu_current["bbox"]))
    assert n2 == 12  # 成都全市框：12 所学校全在


# ── J2：只回上一视图，不改图层 ────────────────────────────────────────────


async def test_j2_restore_view_moves_camera_only(registry):
    sid = _sid("j2")
    await _seed(sid, [
        _vp(1, *CHENGDU, revision=5),
        _vp(2, *WUHOU, revision=5),
    ], extra={"_cartographic_mutation_revision": 5})
    before = await session_data_manager.get_map_state(sid)
    result = await registry.dispatch("webgis_view_restore", {
        "view_ref": "previous", "mode": "view",
    }, session_id=sid)
    assert result["success"] is True
    assert result["command"] == "set_map_view"
    assert result["params"]["center"] == pytest.approx(CHENGDU[0])
    assert result["view_origin"] == "restore"
    # MapSpec / 业务键零突变：map_state 只多了导航游标
    after = await session_data_manager.get_map_state(sid)
    assert "mapspec" not in after and "mapspec" not in before
    for key in ("_cartographic_mutation_revision", "_interaction_ir_ledger"):
        assert before.get(key) == after.get(key)
    assert after["_situation_view_cursor"] == {"epoch_seq": 1, "base_seq": 2}


# ── J3：显式恢复历史内容（preview 零写 → 确认后 CAS）────────────────────


async def test_j3_content_restore_gate(monkeypatch):
    """工具面零突变 + REST 确认门（preview/confirm 二段）。"""
    from unittest.mock import patch as _patch

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from unittest.mock import MagicMock

    from app.api.routes.view_history import router
    from app.services.auth_history_bridge import require_owned_session
    from app.services.session_data import MemorySessionStore

    sid = _sid("j3")
    store = MemorySessionStore()
    state = LedgerState()
    for e in [
        _vp(1, *CHENGDU, revision=2),
        _vp(2, *WUHOU, revision=5),
    ]:
        apply_event(state, e)
    ms = store._map_state.setdefault(sid, {})
    ms["_interaction_ir_ledger"] = state.events
    ms["_cartographic_mutation_revision"] = 5
    # 撤销点：revision 3 的提交前 checkpoint = revision 2 世代快照
    ms["_agent_undo_points"] = [{
        "revision": 3, "base_revision": 2,
        "pre_checkpoint_id": "ckpt_j3", "post_fingerprint": "fp3",
    }]

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[require_owned_session] = lambda: MagicMock()
    applied = {}

    async def _fake_rollback(sid_, ckpt, *, origin="", actor=""):
        applied["ckpt"] = ckpt
        return {"success": True, "mapspec": {"layers": []}, "ref_count": 0,
                "summary": "ok"}

    transport = ASGITransport(app=app)
    with _patch("app.services.session_data.session_data_manager", new=store), \
         _patch("app.services.mapspec_store.mapspec_store.rollback", new=_fake_rollback):
        async with AsyncClient(transport=transport, base_url="http://t") as client:
            # preview：零突变面 + checkpoint 可用性
            pv = await client.post(f"/api/v1/chat/sessions/{sid}/view-history/restore/preview",
                                   json={"view_ref": "1", "mode": "content"})
            assert pv.status_code == 200
            assert pv.json()["zero_mutation"] is True
            assert pv.json()["checkpoint"]["available"] is True
            assert pv.json()["checkpoint"]["checkpoint_id"] == "ckpt_j3"
            assert applied == {}  # preview 未写
            # 未确认 → 428（零写）
            r1 = await client.post(f"/api/v1/chat/sessions/{sid}/view-history/restore",
                                   json={"view_ref": "1", "mode": "content"})
            assert r1.status_code == 428
            assert applied == {}
            # 显式确认 → CAS 回滚一次
            r2 = await client.post(f"/api/v1/chat/sessions/{sid}/view-history/restore",
                                   json={"view_ref": "1", "mode": "content", "confirmed": True})
            assert r2.status_code == 200
            assert applied["ckpt"] == "ckpt_j3"


# ── J4：同名/近似历史视图 —— 不随机挑 ────────────────────────────────────


async def test_j4_duplicate_anchor_labels_require_disambiguation(registry):
    sid = _sid("j4")
    await _seed(sid, [
        _vp(1, *CHENGDU),
        _vp(2, *WUHOU),
        _vp(3, *JINJIANG),
    ])
    from app.services.gis_situation.view_history import project_view_history
    from app.services.gis_situation.view_history import save_view_anchor

    state = await session_data_manager.get_state_field(sid, "_interaction_ir_ledger")
    epochs = project_view_history(state)["epochs"]
    for target in ("3", "2"):
        resolution = resolve_view_ref(epochs, target)
        await save_view_anchor(sid, label="我的视图", epoch=dict(resolution["epoch"]))
    result = await registry.dispatch("webgis_view_scope", {
        "view_ref": "anchor:我的视图",
    }, session_id=sid)
    assert result["success"] is False
    assert result["reason"] == "anchor_ambiguous"
    candidates = result["candidates"]
    assert [c["epoch_seq"] for c in candidates] == [2, 3]
    # 不随机挑：无唯一解析就没有 scope 输出
    assert "bbox" not in result


# ── J5：伪造句柄/旧 revision/淘汰 ─────────────────────────────────────────


async def test_j5_forged_and_evicted_handles_typed_rejection(registry):
    sid = _sid("j5")
    other = _sid("j5other")
    await _seed(sid, [_vp(1, *CHENGDU)])
    # 跨会话伪造：另一会话的代号在本会话不可解析（owner 隔离 by 构造）
    await _seed(other, [_vp(1, *CHENGDU), _vp(2, *WUHOU)])
    r1 = await registry.dispatch("webgis_view_scope", {"view_ref": "2"}, session_id=sid)
    assert r1["success"] is False and r1["reason"] == "epoch_unavailable"
    # 恶意字符串句柄：词表外 typed 拒绝（不抛、不猜）
    r2 = await registry.dispatch("webgis_view_scope", {"view_ref": "'; DROP TABLE x"}, session_id=sid)
    assert r2["success"] is False and r2["reason"] == "unknown_ref"
    # 空史（伪造 anchor 名）
    r3 = await registry.dispatch("webgis_view_scope", {"view_ref": "anchor:不存在"}, session_id=other)
    assert r3["success"] is False and r3["reason"] == "unknown_anchor"


# ── J6：refresh/reconnect/多标签/在飞 Agent（重复/乱序/水位）──────────────


async def test_j6_replay_and_multitab_convergence():
    sid_events = [
        _vp(1, *CHENGDU, revision=2),
        _vp(2, *WUHOU, revision=2),
    ]
    # 重连重复批次（同 client_seq 整批重试）→ 摄入层 stale 收敛，无重复代
    s1 = LedgerState()
    for e in sid_events:
        apply_event(s1, e)
    dup_verdicts = [apply_event(s1, dict(e)) for e in sid_events]
    assert all(v.verdict in ("stale_seq", "duplicate") for v in dup_verdicts)
    epochs_after_replay = project_view_history(s1.events)["epochs"]
    assert [e["epoch_seq"] for e in epochs_after_replay] == [2, 1]

    # 多标签页：各自 client_seq 水位独立；乱序到达被 server_seq 定序收敛
    s2 = LedgerState()
    apply_event(s2, _vp(1, *CHENGDU, instance="tab-a"))
    apply_event(s2, _vp(1, *JINJIANG, instance="tab-b"))  # 不同实例独立水位
    apply_event(s2, _vp(2, *WUHOU, instance="tab-a"))
    epochs = project_view_history(s2.events)["epochs"]
    # 双标签交织的三个显著视图各占一代（server_seq 定序；跨实例独立水位）
    assert [e["epoch_seq"] for e in epochs] == [3, 2, 1]


# ── J7：恢复时旧请求到达 / 误 ack（游标语义无环）─────────────────────────


async def test_j7_stale_restore_after_fresh_navigation(registry):
    sid = _sid("j7")
    await _seed(sid, [
        _vp(1, *CHENGDU),
        _vp(2, *WUHOU),
        _vp(3, *JINJIANG),
    ])
    r1 = await registry.dispatch("webgis_view_restore", {"view_ref": "previous"}, session_id=sid)
    assert r1["epoch_seq"] == 2
    # 恢复后用户又导航（出现更新代 4）→ 旧恢复请求/旧句柄语义不再回跳：
    # previous 基准回落到「用户刚离开的恢复目标」（游标裁决），单调向旧。
    await _seed(sid, [
        _vp(1, *CHENGDU),
        _vp(2, *WUHOU),
        _vp(3, *JINJIANG),
        _vp(4, [110.0, 32.0], 9.0, [108, 30, 112, 34]),
    ])
    r2 = await registry.dispatch("webgis_view_restore", {"view_ref": "previous"}, session_id=sid)
    assert r2["success"] is True
    assert r2["epoch_seq"] == 2  # 游标指向的恢复目标（非列表相邻代 3）
    # 反复恢复单调向旧游走（2 → 1），方向永不翻转回更新代 —— 无 ping-pong
    r3 = await registry.dispatch("webgis_view_restore", {"view_ref": "previous"}, session_id=sid)
    assert r3["success"] is True
    assert r3["epoch_seq"] == 1
    r4 = await registry.dispatch("webgis_view_restore", {"view_ref": "previous"}, session_id=sid)
    assert r4["success"] is False and r4["reason"] == "no_older_view"


# ── J8：跨日期线 / 旋转 / 3D 不可靠 footprint —— 合法披露 ─────────────────


async def test_j8_antimeridian_and_degraded_disclosure(registry):
    sid = _sid("j8")
    await _seed(sid, [
        # 跨日期线（w>e）+ 大 pitch（3D footprint 不可靠）
        _vp(1, [179.9, 30.0], 10.0, [179.0, 20.0, -179.2, 40.0], revision=2),
        _vp(2, *WUHOU, revision=2),
    ], extra={"_cartographic_mutation_revision": 2})
    result = await registry.dispatch("webgis_view_scope", {"view_ref": "previous"}, session_id=sid)
    assert result["success"] is True
    assert result["epoch_seq"] == 1
    assert result["crosses_antimeridian"] is True
    assert result["boxes"] == [
        pytest.approx([179.0, 20.0, 180.0, 40.0]),
        pytest.approx([-180.0, 20.0, -179.2, 40.0]),
    ]
    # 披露在场：粗略范围（degraded）说明**必须**在结果里（合法披露，非可选）
    assert result.get("camera_quality") == "degraded"
    assert isinstance(result.get("disclosures"), list) and result["disclosures"]
    assert any("粗略" in d for d in result["disclosures"])


# ── 验收：有界性 / 无限增长 / 高频事件率（性能对照）────────────────────────


def test_bounded_history_and_projection_cost():
    """高频 pan/zoom（500 settled）投影：代数有界 ≤8、耗时预算、字节有界。"""
    import json

    events = []
    for i in range(1, 501):
        events.append(_vp(i, [104.0 + i * 0.01, 30.6], 10.0 + (i % 5),
                          [103.9, 30.5, 104.4 + i * 0.01, 30.8]))
    state = LedgerState()
    start = time.perf_counter()
    for e in events:
        apply_event(state, e)
    ingest_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    projection = project_view_history(state.events)
    project_ms = (time.perf_counter() - start) * 1000
    assert len(projection["epochs"]) <= MAX_VIEW_EPOCHS
    assert projection["evicted"] >= 0
    # 投影面字节有界（每代 ~400B 上限）
    blob = json.dumps(projection, ensure_ascii=False)
    assert len(blob.encode("utf-8")) < 8 * 1024
    # 预算：500 事件 ingest + 投影合计（宽松上限，回归护栏而非微观基准）
    assert ingest_ms < 1500, f"ingest {ingest_ms:.1f}ms"
    assert project_ms < 200, f"project {project_ms:.1f}ms"


def test_ledger_key_consistency():
    """LEDGER_KEY 单一权威（与 ingest 端点同键；防平行存储）。"""
    from app.services.gis_harness.interaction_ir.ingest import LEDGER_KEY

    assert LEDGER_KEY == "_interaction_ir_ledger"
