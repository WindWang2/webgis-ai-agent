"""宿主收口安全网（app.services.chat.pi_turn_closing）。

视觉闭环 QA r10–r12 的主导残留：地图产品定稿后模型直接结束回合而不调用
finalize_display，本轮中间层留在图上（Case 10 r11 早期专题面叠成紫褐、
Case 6 r12 街道视角被缓冲面盖满）。回合落定时由宿主按「产品绑定层 ∪ 往轮
可见层」收口 —— 往轮成果层原样保留，只收起本轮新建且未绑定的层。
"""
from datetime import datetime, timedelta, timezone
import json

import pytest

from app import agent_pi_bridge
from app.services.chat import pi_post_dispatch, pi_turn_closing
from app.services.chat.pi_turn_closing import (
    CLOSING_STATE_KEY,
    record_turn_map_activity,
    settle_display_closing,
)
from app.services.mapspec.lifecycle_engine import (
    InitProjectIntent,
    MapSpecLifecycleEngine,
    PatchLayerPresentationIntent,
    UpsertLayerIntent,
)
from app.services.mapspec.store import BASE_STORAGE_DIR, mapspec_store_instance
from app.services.session_data import session_data_manager
from app.services.tool_dispatch_service import ToolDispatchService
from app.tools.layer_manager import register_layer_management_tools
from app.tools.registry import ToolRegistry

TURN = "turn-closing-1"
POLYGON_FC = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [
        [[104.0, 30.6], [104.08, 30.6], [104.08, 30.68], [104.0, 30.6]]]},
     "properties": {"v": 1}},
]}


@pytest.fixture
def registry():
    reg = ToolRegistry()
    register_layer_management_tools(reg)
    agent_pi_bridge.set_tool_registry(reg)
    yield reg
    agent_pi_bridge.set_tool_registry(ToolRegistry())


@pytest.fixture
async def session(tmp_path, monkeypatch, registry):
    monkeypatch.setattr("app.services.mapspec.store.BASE_STORAGE_DIR", tmp_path)
    sid = "pi-turn-closing-session"
    await session_data_manager.clear_session(sid)
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(sid, InitProjectIntent())
    return sid, engine


async def _cleanup(sid):
    await session_data_manager.clear_session(sid)
    import shutil

    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


def _layer(layer_id: str, computed_at: datetime, **extra) -> dict:
    return {
        "id": layer_id,
        "source": f"s-{layer_id}",
        "type": "fill",
        "paint": {"color": "#fed976"},
        "provenance": {"algorithm": "test_tool", "computed_at": computed_at.isoformat()},
        **extra,
    }


async def _layer_state(sid: str, layer_id: str) -> dict:
    spec = await mapspec_store_instance.get_mapspec(sid)
    layer = next(lyr for lyr in spec["layers"] if lyr["id"] == layer_id)
    intent = layer.get("cartographic_intent") or {}
    return {
        "expected_visible": intent.get("expected_visible"),
        "visibility": (layer.get("layout") or {}).get("visibility", "visible"),
    }


@pytest.fixture
def disclosure_spy(monkeypatch):
    """披露管线替身：只记录调用（管线自身另有测试），不触发终验/投影。"""
    calls = []

    async def _fake(d):
        calls.append(d)
        return pi_post_dispatch.DisclosureOutcome()

    monkeypatch.setattr(pi_post_dispatch, "apply_post_dispatch_disclosure", _fake)
    return calls


@pytest.mark.asyncio
async def test_activity_marker_records_product_and_model_finalize(session):
    sid, _ = session
    try:
        await record_turn_map_activity(sid, TURN, "create_thematic_map", {"success": True})
        assert (await session_data_manager.get_map_state(sid)).get(CLOSING_STATE_KEY) is None

        # 未定稿（draft / 失败）的产品不记
        await record_turn_map_activity(sid, TURN, "webgis_map_product", {
            "status": "draft", "layers": [{"layer_id": "x"}]})
        assert (await session_data_manager.get_map_state(sid)).get(CLOSING_STATE_KEY) is None

        await record_turn_map_activity(sid, TURN, "webgis_map_product", {
            "status": "finalized", "success": True, "mutation_revision": 9,
            "layers": [{"layer_id": "c"}, {"layer_id": "c"}, {"role": "x"}]})
        marker = (await session_data_manager.get_map_state(sid))[CLOSING_STATE_KEY]
        assert marker == {"turn_id": TURN, "product_bound": ["c"], "product_revision": 9}

        await record_turn_map_activity(sid, TURN, "finalize_display", {"success": True})
        marker = (await session_data_manager.get_map_state(sid))[CLOSING_STATE_KEY]
        assert marker["product_bound"] == ["c"] and marker["finalized"] is True
    finally:
        await _cleanup(sid)


@pytest.mark.asyncio
async def test_closing_hides_this_turn_unbound_layers_and_keeps_prior(session, disclosure_spy):
    sid, engine = session
    try:
        now = datetime.now(timezone.utc)
        prior = now - timedelta(minutes=10)
        fresh = now + timedelta(seconds=1)
        for layer_id, stamped in (("prior-a", prior), ("fresh-b", fresh), ("fresh-c", fresh)):
            await engine.apply_mutation(sid, UpsertLayerIntent(
                layer=_layer(layer_id, stamped), source_data=POLYGON_FC))
        await engine.apply_mutation(sid, UpsertLayerIntent(
            layer=_layer("prior-hidden-d", prior), source_data=POLYGON_FC))
        # 往轮被用户/模型收起的层：保持隐藏
        await engine.apply_mutation(
            sid, PatchLayerPresentationIntent(layer_id="prior-hidden-d", visible=False))
        # 前端图层面板回显的活动层（finalize 的存在性闸门据此解析层 id）
        await session_data_manager.set_map_state(sid, "layers", [
            {"id": "prior-a"}, {"id": "fresh-c"}])
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, {
            "turn_id": TURN, "product_bound": ["fresh-c"]})

        sse = await settle_display_closing(sid, TURN, turn_started_at=now)

        assert sse and "step_result" in sse and "FINALIZE_DISPLAY" in sse
        data = json.loads(next(
            line[len("data: "):] for line in sse.splitlines() if line.startswith("data: ")))
        assert data["host_issued"] == "display_closing"
        assert data["step_id"] == f"{TURN}/host-closing"
        assert data["tool"] == "finalize_display"
        assert data["result"]["final_display"]["hidden_patched"] == ["fresh-b"]
        assert await _layer_state(sid, "fresh-b") == {
            "expected_visible": False, "visibility": "none"}
        assert await _layer_state(sid, "prior-a") == {
            "expected_visible": True, "visibility": "visible"}
        assert await _layer_state(sid, "fresh-c") == {
            "expected_visible": True, "visibility": "visible"}
        assert await _layer_state(sid, "prior-hidden-d") == {
            "expected_visible": False, "visibility": "none"}

        # 经真实 finalize_display 工具派发 + 同一披露管线
        [disclosure] = disclosure_spy
        assert disclosure.tool_name == "finalize_display"
        assert disclosure.status == "ok"
        assert disclosure.turn_id == TURN and disclosure.active_turn_id == TURN
        assert disclosure.arguments["show_refs"][:1] == ["fresh-c"]
        assert "prior-a" in disclosure.arguments["show_refs"]
        assert "fresh-b" not in disclosure.arguments["show_refs"]
        assert disclosure.map_actions, "收口命令必须铸 action_id（前端 ack 用）"

        # 幂等：只介入一次
        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
    finally:
        await _cleanup(sid)


@pytest.mark.asyncio
async def test_no_closing_when_this_turn_layers_are_all_bound(session, disclosure_spy):
    sid, engine = session
    try:
        now = datetime.now(timezone.utc)
        await engine.apply_mutation(sid, UpsertLayerIntent(
            layer=_layer("fresh-c", now + timedelta(seconds=1)), source_data=POLYGON_FC))
        await session_data_manager.set_map_state(sid, "layers", [{"id": "fresh-c"}])
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, {
            "turn_id": TURN, "product_bound": ["fresh-c"]})

        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
        assert disclosure_spy == []
    finally:
        await _cleanup(sid)


@pytest.mark.asyncio
async def test_no_closing_when_model_already_finalized_or_marker_is_stale(session, disclosure_spy):
    sid, engine = session
    try:
        now = datetime.now(timezone.utc)
        await engine.apply_mutation(sid, UpsertLayerIntent(
            layer=_layer("fresh-b", now + timedelta(seconds=1)), source_data=POLYGON_FC))
        # 模型已自行收口
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, {
            "turn_id": TURN, "product_bound": ["fresh-c"], "finalized": True})
        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
        # 标记属于别的回合
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, {
            "turn_id": "turn-other", "product_bound": ["fresh-c"]})
        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
        # 没有标记
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, None)
        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
        assert disclosure_spy == []
        assert await _layer_state(sid, "fresh-b") == {
            "expected_visible": True, "visibility": "visible"}
    finally:
        await _cleanup(sid)


@pytest.mark.asyncio
async def test_closing_never_raises_and_honors_kill_switch(session, disclosure_spy, monkeypatch):
    sid, engine = session
    try:
        now = datetime.now(timezone.utc)
        await engine.apply_mutation(sid, UpsertLayerIntent(
            layer=_layer("fresh-b", now + timedelta(seconds=1)), source_data=POLYGON_FC))
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, {
            "turn_id": TURN, "product_bound": ["fresh-c"]})

        monkeypatch.setenv("PI_TURN_DISPLAY_CLOSING", "0")
        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
        assert disclosure_spy == []

        monkeypatch.setenv("PI_TURN_DISPLAY_CLOSING", "1")

        async def _boom(*args, **kwargs):
            raise RuntimeError("store down")

        monkeypatch.setattr(
            mapspec_store_instance, "get_mapspec", _boom)
        # never-raise：结算照常返回 None
        assert await settle_display_closing(sid, TURN, turn_started_at=now) is None
    finally:
        await _cleanup(sid)


def test_created_before_turn_is_conservative():
    now = datetime.now(timezone.utc)
    assert pi_turn_closing._created_before_turn(
        {"provenance": {"computed_at": (now - timedelta(minutes=1)).isoformat()}}, now)
    assert not pi_turn_closing._created_before_turn(
        {"provenance": {"computed_at": (now + timedelta(minutes=1)).isoformat()}}, now)
    # 缺失 / 无法解析 → 当作往轮层（只保留）
    assert pi_turn_closing._created_before_turn({}, now)
    assert pi_turn_closing._created_before_turn(
        {"provenance": {"computed_at": "not-a-date"}}, now)


def test_shared_dispatch_service_is_used_by_closing(registry):
    # 宿主收口经 bridge 的共享派发服务（ToolRegistry 单一执行真相）
    assert isinstance(agent_pi_bridge._get_shared_dispatch_service(), ToolDispatchService)


@pytest.mark.asyncio
async def test_closing_runs_the_real_disclosure_pipeline(session):
    """不替换披露管线：宿主签发的收口与模型调用走同一条后置披露（计划证据 /
    cartography harness / 证据链），各段 never-raise，收口结果照常下发。"""
    sid, engine = session
    try:
        now = datetime.now(timezone.utc)
        await engine.apply_mutation(sid, UpsertLayerIntent(
            layer=_layer("fresh-b", now + timedelta(seconds=1)), source_data=POLYGON_FC))
        await engine.apply_mutation(sid, UpsertLayerIntent(
            layer=_layer("fresh-c", now + timedelta(seconds=1)), source_data=POLYGON_FC))
        await session_data_manager.set_map_state(sid, "layers", [{"id": "fresh-c"}])
        await session_data_manager.set_map_state(sid, CLOSING_STATE_KEY, {
            "turn_id": TURN, "product_bound": ["fresh-c"]})

        sse = await settle_display_closing(sid, TURN, turn_started_at=now)

        assert sse and "FINALIZE_DISPLAY" in sse
        assert (await _layer_state(sid, "fresh-b"))["expected_visible"] is False
    finally:
        await _cleanup(sid)
