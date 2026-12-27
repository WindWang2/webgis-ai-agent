from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from prototype.agent_harness.harness import AgentHarness
from prototype.agent_harness.models import AgentSession
from prototype.agent_harness.pi_turn_loop import resolve_pi_model
from prototype.agent_harness.server import create_app
from prototype.agent_harness.store import SQLiteStore
from prototype.agent_harness.turn_loop import MockTurnLoop


def _harness(permission_mode: str = "ask") -> tuple[AgentHarness, SQLiteStore]:
    store = SQLiteStore(":memory:")
    harness = AgentHarness(store, MockTurnLoop(step_delay=0))
    return harness, store


def _run(coro):
    return asyncio.run(coro)


def test_store_event_sequence_fork_and_search():
    store = SQLiteStore(":memory:")
    session = AgentSession(id="sess_root", title="成都缓冲区", model="mock-gis-1")
    store.create_session(session)
    store.append_event("sess_root", None, "session.created", session.to_dict())
    store.append_event("sess_root", "turn_1", "user.message", {"text": "把成都小学做 300m 缓冲区"})
    store.append_event("sess_root", "turn_1", "assistant.delta", {"channel": "text", "text": "好的"})

    events = store.list_events("sess_root")
    assert [e.seq for e in events] == [1, 2, 3]

    forked = AgentSession(
        id="sess_fork",
        title="分支",
        parent_session_id="sess_root",
        fork_from_seq=2,
    )
    store.create_session(forked)
    copied = store.copy_events("sess_root", "sess_fork", 2)
    assert [e.seq for e in copied] == [1, 2]
    new_event = store.append_event("sess_fork", None, "session.forked", {"from_session_id": "sess_root"})
    assert new_event.seq == 3
    assert len(store.list_sessions(search="成都")) == 2  # root + fork copied event
    assert len(store.list_sessions(search="分支")) == 1
    store.close()


def test_stream_turn_permission_approve_and_projection():
    harness, store = _harness()

    async def run():
        session = harness.create_session(title="新会话")
        events = []
        requested_tools = []
        async for event in harness.stream_turn(session.id, "把成都小学 POI 做 300m 缓冲区"):
            events.append(event)
            if event["type"] == "permission.requested":
                requested_tools.append(event["payload"]["tool"])
                harness.resolve_permission(event["payload"]["id"], "approved")
        return session.id, events, requested_tools

    session_id, events, requested_tools = _run(run())
    types = [e["type"] for e in events]
    # F380：数据查看（加点位图层 + 登记产物）与缓冲区一样都要过权限闸
    assert requested_tools == ["webgis_data_inspect", "webgis_buffer"]
    assert "permission.requested" in types
    assert "permission.decided" in types
    assert "subagent.started" in types
    assert "subagent.completed" in types
    assert "artifact.created" in types
    assert types[-1] == "turn.completed"

    bundle = harness.get_bundle(session_id)
    proj = bundle["projection"]
    assert bundle["session"]["title"].startswith("把成都小学")
    assert len(proj["messages"]) == 2
    assert proj["messages"][1]["role"] == "assistant"
    assert "缓冲区" in proj["messages"][1]["text"]
    assert "MockTurnLoop" not in proj["messages"][1]["text"]
    assert len(proj["tools"]) >= 3
    assert all(t["status"] == "completed" for t in proj["tools"])
    assert proj["plan"]["steps"][-1]["status"] == "done"
    assert len(proj["artifacts"]) == 2
    assert len(proj["map_layers"]) == 2
    assert {layer["id"] for layer in proj["map_layers"]} == {"chengdu_schools", "buffer_300m"}
    assert proj["subagents"][0]["status"] == "completed"
    assert proj["usage"]["total_tokens"] == 1700
    # Subagent got its own child session.
    child = proj["subagents"][0]["child_session_id"]
    assert harness.get_session(child) is not None
    assert harness.get_session(child).parent_session_id == session_id
    store.close()


def test_permission_denied_and_plan_mode():
    for mode in ("ask", "plan"):
        harness, store = _harness()
        session = harness.create_session(permission_mode=mode)

        async def run():
            events = []
            async for event in harness.stream_turn(session.id, "做缓冲区"):
                events.append(event)
                if event["type"] == "permission.requested":
                    # F380：数据查看现在也要过闸——ask 模式先批准点位图层、只拒绝缓冲区
                    # （plan 模式由 harness 自动拒绝全部，这里的决定不会覆盖）。
                    decision = (
                        "denied" if event["payload"]["tool"] == "webgis_buffer" else "approved"
                    )
                    harness.resolve_permission(event["payload"]["id"], decision)
            return events

        events = _run(run())
        decided = [e for e in events if e["type"] == "permission.decided"]
        assert decided and any(e["payload"]["decision"] == "denied" for e in decided)
        proj = harness.get_bundle(session.id)["projection"]
        assert any(t["status"] == "denied" for t in proj["tools"])
        assert proj["plan"]["steps"][2]["status"] == "cancelled"
        assert proj["artifacts"] == []
        # F380：ask 模式点位图层已获批上图、只缺缓冲区；plan 模式首个副作用步骤
        # （数据查看）就被自动拒绝，地图保持空白。
        assert [layer["id"] for layer in proj["map_layers"]] == (
            ["chengdu_schools"] if mode == "ask" else []
        )
        store.close()


def test_auto_permission_mode_and_general_turn():
    harness, store = _harness()
    session = harness.create_session(permission_mode="auto")

    async def run():
        return [e async for e in harness.stream_turn(session.id, "做缓冲区")]

    events = _run(run())
    decided = [e for e in events if e["type"] == "permission.decided"]
    assert decided[0]["payload"]["decision"] == "approved"
    proj = harness.get_bundle(session.id)["projection"]
    assert len(proj["artifacts"]) == 2
    store.close()


def test_followup_distance_uses_conversation_context():
    harness, store = _harness()
    session = harness.create_session(permission_mode="auto")

    async def run():
        _ = [e async for e in harness.stream_turn(session.id, "把成都小学做 300m 缓冲区")]
        return [e async for e in harness.stream_turn(session.id, "把缓冲区改成 500 米")]

    events = _run(run())
    decided = [e for e in events if e["type"] == "permission.decided"]
    assert decided and decided[0]["payload"]["decision"] == "approved"
    bundle = harness.get_bundle(session.id)
    proj = bundle["projection"]
    buf = next(layer for layer in proj["map_layers"] if layer["kind"] == "buffers")
    assert buf["distance_m"] == 500
    assert buf["name"] == "500m 缓冲区"
    assert len(proj["map_layers"]) == 2  # updated in place, not duplicated
    last_assistant = proj["messages"][-1]["text"]
    assert "500m" in last_assistant and "MockTurnLoop" not in last_assistant
    assert len(proj["messages"]) == 4  # two turns, four conversational messages
    store.close()


def test_cancel_while_waiting_for_permission():
    harness, store = _harness()
    session = harness.create_session(permission_mode="ask")

    async def run():
        agen = harness.stream_turn(session.id, "做缓冲区")
        events = []
        while True:
            event = await agen.__anext__()
            events.append(event)
            if event["type"] == "permission.requested":
                assert harness.cancel_turn(session.id) is True
            if event["type"] in {"turn.completed", "turn.cancelled", "turn.failed"}:
                break
        return events

    events = _run(run())
    assert events[-1]["type"] == "turn.cancelled"
    assert harness.active_turn_id == {}
    store.close()


def test_fork_compact_export_and_update_session():
    harness, store = _harness()
    session = harness.create_session(title="源会话")

    async def run_first():
        return [e async for e in harness.stream_turn(session.id, "查看地图状态")]

    _run(run_first())
    bundle = harness.get_bundle(session.id)
    seq = bundle["events"][-1]["seq"]
    forked = harness.fork_session(session.id, from_seq=seq, title="分支会话")
    assert forked.parent_session_id == session.id
    assert forked.fork_from_seq == seq
    forked_bundle = harness.get_bundle(forked.id)
    assert len([e for e in forked_bundle["events"] if e["type"] == "session.forked"]) == 1
    assert forked_bundle["events"][-2]["seq"] == seq

    event = harness.compact_session(session.id)
    assert event["type"] == "session.compacted"
    proj = harness.get_bundle(session.id)["projection"]
    assert proj["summary"] is not None
    assert "已压缩" in proj["summary"]["summary"]
    assert proj["context"]["compacted"] is True

    md = harness.export_markdown(session.id)
    assert "# 源会话" in md
    assert "Compacted summary" in md

    updated = harness.update_session(session.id, title="重命名", pinned=True, archived=True)
    assert updated.title == "重命名" and updated.pinned and updated.archived
    visible = harness.list_sessions()
    assert all(s.id != session.id for s in visible)  # archived hidden by default
    assert len(harness.list_sessions(include_archived=True)) == 2
    store.close()


def test_panel_action_prompts_generate_layers_and_artifacts():
    harness, store = _harness()
    session = harness.create_session(permission_mode="auto")

    async def run_overlay():
        return [e async for e in harness.stream_turn(session.id, "把「成都小学 POI」叠加到地图上")]

    overlay_events = _run(run_overlay())
    assert any(
        e["type"] == "map.layer.updated" and e["payload"]["id"] == "chengdu_schools"
        for e in overlay_events
    )

    async def run_analysis():
        return [e async for e in harness.stream_turn(session.id, "分析成都小学 POI 的空间热点")]

    analysis_events = _run(run_analysis())
    assert any(
        e["type"] == "map.layer.updated" and e["payload"]["id"] == "analysis_hotspot"
        for e in analysis_events
    )
    assert any(e["type"] == "artifact.created" for e in analysis_events)
    proj = harness.get_bundle(session.id)["projection"]
    assert {layer["id"] for layer in proj["map_layers"]} >= {
        "chengdu_schools",
        "analysis_hotspot",
    }
    assert any(a["name"] == "analysis_hotspot.geojson" for a in proj["artifacts"])
    store.close()


def test_school_distribution_prompt_maps_points():
    harness, store = _harness()
    # F380：展示点位会改地图（新增图层）+ 登记产物，现在同样先发 permission.requested；
    # 用 auto 模式让 harness 自动批准，保持本用例对分布场景本身的断言不变。
    session = harness.create_session(permission_mode="auto")

    async def run():
        return [e async for e in harness.stream_turn(session.id, "成都小学分布")]

    events = _run(run())
    layer_events = [
        e for e in events
        if e["type"] == "map.layer.updated" and e["payload"]["id"] == "chengdu_schools"
    ]
    assert layer_events and layer_events[0]["payload"]["count"] == 982
    decided = [e for e in events if e["type"] == "permission.decided"]
    assert decided and decided[0]["payload"]["tool"] == "webgis_data_inspect"
    assert decided[0]["payload"]["decision"] == "approved"
    proj = harness.get_bundle(session.id)["projection"]
    assert {layer["id"] for layer in proj["map_layers"]} == {"chengdu_schools"}
    last_assistant = proj["messages"][-1]["text"]
    assert "982" in last_assistant and "分布" in last_assistant
    store.close()


def test_pi_model_resolution():
    assert resolve_pi_model("pi/glm-5.3") == ("zai-coding-cn", "glm-5.3")
    assert resolve_pi_model("pi:zai-coding-cn/glm-5.3") == ("zai-coding-cn", "glm-5.3")
    assert resolve_pi_model("mock-gis-1") == ("zai-coding-cn", "glm-5.3")


def test_fastapi_sse_and_session_endpoints():
    store = SQLiteStore(":memory:")
    harness = AgentHarness(store, MockTurnLoop(step_delay=0))
    app = create_app(store=store, harness=harness, local_token="test-local-token-123")
    client = TestClient(
        app,
        base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer test-local-token-123"},
    )

    assert client.get("/api/health").json()["ok"] is True
    index = client.get("/")
    assert index.status_code == 200 and "rail-tabs" in index.text
    panel_asset = client.get("/static/panels/index.js")
    assert panel_asset.status_code == 200
    assert "javascript" in panel_asset.headers["content-type"]
    assert client.get("/static/%2e%2e/server.py").status_code == 404
    created = client.post("/api/sessions", json={"title": "API 会话", "permission_mode": "auto"})
    assert created.status_code == 200
    sid = created.json()["session"]["id"]

    with client.stream("POST", f"/api/sessions/{sid}/messages", json={"text": "做缓冲区"}) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = "".join(resp.iter_text())
    assert "permission.requested" in body
    assert "turn.completed" in body

    bundle = client.get(f"/api/sessions/{sid}").json()
    assert bundle["projection"]["usage"]["total_tokens"] == 1700
    assert client.post(f"/api/sessions/{sid}/compact").status_code == 200
    forked = client.post(f"/api/sessions/{sid}/fork", json={})
    assert forked.status_code == 200
    assert forked.json()["session"]["parent_session_id"] == sid
    export = client.get(f"/api/sessions/{sid}/export")
    assert export.status_code == 200 and "# API 会话" in export.text
    assert client.patch(f"/api/sessions/{sid}", json={"title": "改名"}).status_code == 200
    store.close()
