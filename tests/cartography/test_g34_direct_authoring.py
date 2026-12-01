"""G34 直接交互后端面回归（GOAL-20261130-04 WP3）。

覆盖三类新面，全部零持久化或有界：

* ``author_context``：UI 显式发布的编辑现场 —— 发布/复核/缺席/有界。
* 草稿预览（``preview(plan_override=...)``）：只读编译、零持久化、
  ``plan_source=draft`` 与 committed 明确区分；不提交不当事实。
* situation ``print_authoring`` 事实：对 committed 计划复核后的投影。

写链路/CAS/锁回归仍在 ``test_g34_apply_chain.py`` 与 T01-T38 oracle。
"""
from __future__ import annotations

import copy
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.api.routes import print_layout as print_layout_route
from app.api.routes.print_layout import (
    AuthorContextBody,
    AuthorContextClearBody,
    clear_author_context,
    publish_author_context,
)
from app.core.auth import get_current_user_optional
from app.services.auth_history_bridge import require_owned_session
from app.services.mapspec_store import mapspec_store
from app.services.print_layout_authoring import author_context, service


async def _seed_with_plan(sid: str) -> int:
    await mapspec_store.init_project(
        sid, view={"center": [104.0, 30.5], "zoom": 10.0})
    rev = int((await service.inspect(sid)).get("mapspec_revision") or 0)
    out = await service.apply(sid, {"initialize": True, "operations": []},
                              expected_revision=rev)
    assert out["committed"] is True, out
    return int(out["mutation_revision"])


@pytest.fixture(autouse=True)
def _isolated_author_context():
    author_context.reset_for_tests()
    yield
    author_context.reset_for_tests()


# ── author_context 注册表 ─────────────────────────────────────────────────


def test_ac_publish_and_project_roundtrip():
    author_context.publish("s1", {
        "page_id": "p1", "selected_ids": ["legend", "title"],
        "revision_seen": 7, "draft_dirty": True,
    })
    plan = {
        "components": [
            {"id": "legend", "kind": "legend",
             "frame": {"x": 15.0, "y": 186.0, "width": 110.0, "height": 14.0}},
            {"id": "title", "kind": "title",
             "frame": {"x": 15.0, "y": 10.0, "width": 180.0, "height": 18.0}},
        ],
    }
    ctx = author_context.project("s1", plan, ["legend"])
    assert ctx is not None
    assert ctx["page_id"] == "p1"
    assert ctx["draft_dirty"] is True
    assert ctx["revision_seen"] == 7
    ids = [row["id"] for row in ctx["selected"]]
    assert ids == ["legend", "title"]
    legend = ctx["selected"][0]
    assert legend["locked"] is True
    assert legend["frame_mm"]["x"] == 15.0
    assert ctx["selected"][1]["locked"] is False


def test_ac_unknown_ids_dropped_and_disclosed():
    author_context.publish("s1", {"selected_ids": ["ghost", "title"]})
    plan = {"components": [{"id": "title", "kind": "title",
                            "frame": {"x": 1, "y": 2, "width": 3, "height": 4}}]}
    ctx = author_context.project("s1", plan, [])
    assert [r["id"] for r in ctx["selected"]] == ["title"]
    assert ctx["unknown_ids"] == ["ghost"], "stale selection must be disclosed"


def test_ac_absent_is_none_not_empty():
    assert author_context.project("nobody", {"components": []}, []) is None
    author_context.publish("s1", {"selected_ids": []})
    assert author_context.project("s1", None, []) is None, \
        "no committed plan → absent (Agent must not treat as empty selection)"


def test_ac_publish_bounds_reject_oversized():
    with pytest.raises(author_context.AuthorContextError) as exc:
        author_context.publish("s1", {"selected_ids": [f"c{i}" for i in range(33)]})
    assert exc.value.code == "AUTHOR_CONTEXT_BUDGET_EXCEEDED"
    assert author_context.peek("s1") is None, "rejected publish leaves zero trace"
    with pytest.raises(author_context.AuthorContextError):
        author_context.publish("s1", {"selected_ids": ["ok", 42]})
    with pytest.raises(author_context.AuthorContextError):
        author_context.publish("s1", {"revision_seen": -1})


def test_ac_session_budget_is_bounded_fifo():
    for i in range(author_context.MAX_AUTHOR_CONTEXT_SESSIONS + 8):
        author_context.publish(f"sess-{i}", {"selected_ids": []})
    assert author_context.peek("sess-0") is None, "oldest evicted"
    assert author_context.peek("sess-8") is not None, "0..7 evicted in order"
    assert author_context.peek(f"sess-{author_context.MAX_AUTHOR_CONTEXT_SESSIONS + 7}") is not None


def test_ac_older_sequence_cannot_overwrite_newer_publish():
    author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 8})
    with pytest.raises(author_context.AuthorContextError) as exc:
        author_context.publish("s1", {"selected_ids": ["title"], "sequence": 7})
    assert exc.value.code == "AUTHOR_CONTEXT_STALE_SEQUENCE"
    assert author_context.peek("s1")["selected_ids"] == ["legend"]
    assert author_context.peek("s1")["sequence"] == 8

    # 缺省 sequence 的旧客户端仍可发布，且不得清掉已知顺序。
    author_context.publish("s1", {"selected_ids": ["scale"]})
    assert author_context.peek("s1")["selected_ids"] == ["scale"]
    assert author_context.peek("s1")["sequence"] == 8
    with pytest.raises(author_context.AuthorContextError):
        author_context.publish("s1", {"selected_ids": ["title"], "sequence": 7})


def test_ac_clear_tombstone_rejects_late_publish_until_higher_sequence():
    author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 5})
    cleared = author_context.clear("s1")
    assert cleared["sequence_tombstone"] == 5
    assert author_context.clear("s1")["sequence_tombstone"] == 5

    for payload, code in [
        ({"selected_ids": ["title"]}, "AUTHOR_CONTEXT_SEQUENCE_REQUIRED"),
        ({"selected_ids": ["title"], "sequence": 4}, "AUTHOR_CONTEXT_STALE_SEQUENCE"),
        ({"selected_ids": ["title"], "sequence": 5}, "AUTHOR_CONTEXT_STALE_SEQUENCE"),
    ]:
        with pytest.raises(author_context.AuthorContextError) as exc:
            author_context.publish("s1", payload)
        assert exc.value.code == code
        assert author_context.peek("s1") is None

    author_context.publish("s1", {"selected_ids": ["scale"], "sequence": 6})
    assert author_context.peek("s1")["selected_ids"] == ["scale"]
    assert author_context.peek("s1")["sequence"] == 6


def test_ac_clear_uses_max_of_observed_and_provided_highest_sequence():
    author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 8})
    assert author_context.clear("s1", sequence=6)["sequence_tombstone"] == 8
    with pytest.raises(author_context.AuthorContextError) as exc:
        author_context.publish("s1", {"selected_ids": ["title"], "sequence": 8})
    assert exc.value.code == "AUTHOR_CONTEXT_STALE_SEQUENCE"

    assert author_context.clear("s1", sequence=10)["sequence_tombstone"] == 10
    with pytest.raises(author_context.AuthorContextError) as exc:
        author_context.publish("s1", {"selected_ids": ["title"], "sequence": 10})
    assert exc.value.code == "AUTHOR_CONTEXT_STALE_SEQUENCE"
    author_context.publish("s1", {"selected_ids": ["title"], "sequence": 11})
    assert author_context.peek("s1")["sequence"] == 11


def test_ac_clear_rejects_delayed_sequence_equal_to_provided_highest():
    assert author_context.clear("s1", sequence=6)["sequence_tombstone"] == 6
    with pytest.raises(author_context.AuthorContextError) as exc:
        author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 6})
    assert exc.value.code == "AUTHOR_CONTEXT_STALE_SEQUENCE"
    assert author_context.peek("s1") is None


def test_ac_cleared_sequence_tombstones_are_bounded_fifo():
    for i in range(author_context.MAX_AUTHOR_CONTEXT_SESSIONS + 8):
        author_context.clear(f"cleared-{i}")
    assert "cleared-0" not in author_context._CLEARED_SEQUENCES
    assert "cleared-8" in author_context._CLEARED_SEQUENCES
    assert f"cleared-{author_context.MAX_AUTHOR_CONTEXT_SESSIONS + 7}" in \
        author_context._CLEARED_SEQUENCES


def test_ac_clear_is_idempotent():
    author_context.publish("s1", {"selected_ids": []})
    assert author_context.clear("s1")["success"] is True
    assert author_context.clear("s1")["success"] is True
    assert author_context.peek("s1") is None


def test_ac_project_uses_page_overrides_lock_family_and_revision_staleness():
    author_context.publish("s1", {
        "page_id": "p2", "selected_ids": ["legend__v2"], "revision_seen": 7,
    })
    plan = {
        "components": [{
            "id": "legend__v2", "kind": "legend",
            "frame": {"x": 15.0, "y": 186.0, "width": 110.0, "height": 14.0},
        }],
        "atlas": {"pages": [{
            "page_id": "p2", "enabled": True,
            "overrides": [{
                "component_id": "legend__v2",
                "frame": {"x": 200.0, "y": 100.0, "width": 50.0, "height": 20.0},
            }],
        }]},
    }
    stale = author_context.project(
        "s1", plan, ["legend"], current_revision=8)
    assert stale is not None
    assert stale["page_found"] is True
    assert stale["selected"][0]["frame_mm"]["x"] == 200.0
    assert stale["selected"][0]["locked"] is True
    assert stale["revision_seen"] == 7
    assert stale["current_revision"] == 8
    assert stale["revision_status"] == "stale"
    assert stale["stale"] is True

    current = author_context.project(
        "s1", plan, ["legend"], current_revision=7)
    assert current is not None
    assert current["revision_status"] == "current"
    assert current["stale"] is False

    unknown = author_context.project("s1", plan, ["legend"])
    assert unknown is not None
    assert unknown["revision_status"] == "unknown"
    assert unknown["stale"] is False


async def test_author_context_route_rejects_body_query_session_mismatch():
    body = AuthorContextBody(
        session_id="victim", page_id="p2", selected_ids=["legend"],
        revision_seen=1, draft_dirty=True)
    with pytest.raises(HTTPException) as exc:
        await publish_author_context(
            body=body, session_id="attacker", owner_token=None,
            conv=SimpleNamespace(id="attacker"))
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "AUTHOR_CONTEXT_SESSION_MISMATCH"
    assert author_context.peek("victim") is None
    assert author_context.peek("attacker") is None


async def test_author_context_routes_use_verified_query_session():
    body = AuthorContextBody(
        session_id="s1", page_id="p2", selected_ids=["legend"],
        revision_seen=1, draft_dirty=True, sequence=3)
    published = await publish_author_context(
        body=body, session_id="s1", owner_token=None,
        conv=SimpleNamespace(id="s1"))
    assert published["success"] is True
    assert author_context.peek("s1")["selected_ids"] == ["legend"]
    assert author_context.peek("s1")["sequence"] == 3

    with pytest.raises(HTTPException) as exc:
        await clear_author_context(
            session_id="s1", owner_token=None,
            conv=SimpleNamespace(id="other"))
    assert exc.value.status_code == 422
    assert author_context.peek("s1") is not None

    cleared = await clear_author_context(
        session_id="s1", owner_token=None, conv=SimpleNamespace(id="s1"))
    assert cleared["cleared"] is True
    assert author_context.peek("s1") is None


async def test_author_context_delete_accepts_query_or_body_sequence():
    author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 5})
    cleared = await clear_author_context(
        session_id="s1", sequence=6, body=None, owner_token=None,
        conv=SimpleNamespace(id="s1"))
    assert cleared["sequence_tombstone"] == 6

    author_context.publish("s1", {"selected_ids": ["scale"], "sequence": 7})
    cleared = await clear_author_context(
        session_id="s1", sequence=None,
        body=AuthorContextClearBody(sequence=8), owner_token=None,
        conv=SimpleNamespace(id="s1"))
    assert cleared["sequence_tombstone"] == 8


async def test_author_context_delete_rejects_conflicting_sequence_sources():
    author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 9})
    with pytest.raises(HTTPException) as exc:
        await clear_author_context(
            session_id="s1", sequence=9,
            body=AuthorContextClearBody(sequence=10), owner_token=None,
            conv=SimpleNamespace(id="s1"))
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "AUTHOR_CONTEXT_SEQUENCE_MISMATCH"
    assert author_context.peek("s1")["sequence"] == 9


def _print_layout_http_app() -> FastAPI:
    app = FastAPI()
    app.include_router(print_layout_route.router, prefix="/api/v1")

    async def fake_owned(session_id: str):
        return SimpleNamespace(id=session_id)

    app.dependency_overrides[require_owned_session] = fake_owned
    app.dependency_overrides[get_current_user_optional] = lambda: None
    return app


@pytest.mark.parametrize(("path", "body", "service_attr"), [
    ("/propose", {"session_id": "other", "operations": []}, "propose"),
    ("/apply", {"session_id": "other", "operations": [], "expected_revision": 1}, "apply"),
    ("/preview", {"session_id": "other"}, "preview"),
    ("/export", {"session_id": "other", "format": "svg"}, "submit_export"),
    ("/templates", {"session_id": "other", "action": "scope"}, "templates"),
    ("/author-context", {"session_id": "other", "selected_ids": []}, None),
])
async def test_every_post_route_rejects_body_query_session_mismatch(
    monkeypatch, path, body, service_attr,
):
    mocks = []
    for attr in ("propose", "apply", "preview", "submit_export", "templates"):
        mock = AsyncMock()
        monkeypatch.setattr(print_layout_route.service, attr, mock)
        mocks.append(mock)
    publish_mock = AsyncMock()
    monkeypatch.setattr(author_context, "publish", publish_mock)

    app = _print_layout_http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/api/v1/print-layout{path}?session_id=s1", json=body)
    assert response.status_code == 422, response.text
    expected_code = ("AUTHOR_CONTEXT_SESSION_MISMATCH" if service_attr is None
                     else "PRINT_LAYOUT_SESSION_MISMATCH")
    assert response.json()["detail"]["code"] == expected_code
    for mock in [*mocks, publish_mock]:
        mock.assert_not_called()


async def test_post_route_requires_query_session_id(monkeypatch):
    propose = AsyncMock()
    monkeypatch.setattr(print_layout_route.service, "propose", propose)
    app = _print_layout_http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/print-layout/propose",
            json={"session_id": "s1", "operations": []})
    assert response.status_code == 422, response.text
    propose.assert_not_called()


async def test_http_response_contract_accepts_lock_lists(monkeypatch):
    monkeypatch.setattr(print_layout_route.service, "inspect", AsyncMock(return_value={
        "success": True, "status": "configured", "locks": [],
        "mapspec_revision": 1,
    }))
    monkeypatch.setattr(print_layout_route.service, "propose", AsyncMock(return_value={
        "success": True, "status": "validated", "locks": [],
    }))
    app = _print_layout_http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        inspected = await client.get("/api/v1/print-layout/inspect?session_id=s1")
        proposed = await client.post(
            "/api/v1/print-layout/propose?session_id=s1",
            json={"session_id": "s1", "operations": []},
        )
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["locks"] == []
    assert proposed.status_code == 200, proposed.text
    assert proposed.json()["locks"] == []


async def test_http_pages_response_accepts_non_empty_binding_changed(monkeypatch):
    monkeypatch.setattr(print_layout_route.service, "prepare_pages", AsyncMock(return_value={
        "success": True, "status": "ok",
        "planner_page_count": 2, "page_budget": 20, "page_count": 2,
        "toc": [], "pages": [], "disabled_pages": [],
        "binding_changed": ["p2"], "exceeds_budget": False,
    }))
    app = _print_layout_http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/print-layout/pages?session_id=s1")
    assert response.status_code == 200, response.text
    assert response.json()["binding_changed"] == ["p2"]


async def test_http_delete_author_context_accepts_sequence_query_and_body():
    app = _print_layout_http_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        cleared = await client.delete(
            "/api/v1/print-layout/author-context?session_id=s1&sequence=6")
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["sequence_tombstone"] == 6

        author_context.publish("s1", {"selected_ids": ["legend"], "sequence": 7})
        cleared = await client.request(
            "DELETE", "/api/v1/print-layout/author-context?session_id=s1",
            json={"sequence": 8},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["sequence_tombstone"] == 8


# ── inspect 携带作者上下文 ────────────────────────────────────────────────


async def test_inspect_carries_author_context_when_published():
    sid = "g34-wp3-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    before = await service.inspect(sid)
    assert before["author_context"] is None, "absent until UI publishes"

    author_context.publish(sid, {"selected_ids": ["legend"],
                                 "revision_seen": max(0, before["mapspec_revision"] - 1),
                                 "draft_dirty": True})
    after = await service.inspect(sid)
    ctx = after["author_context"]
    assert ctx is not None
    assert [r["id"] for r in ctx["selected"]] == ["legend"]
    assert ctx["selected"][0]["frame_mm"]["width"] == 110.0
    assert ctx["draft_dirty"] is True
    assert ctx["current_revision"] == before["mapspec_revision"]
    assert ctx["revision_status"] == "stale"
    assert ctx["stale"] is True


# ── 草稿预览（只读、零持久化） ────────────────────────────────────────────


async def test_preview_plan_override_compiles_draft_without_persisting():
    sid = "g34-wp3-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    spec_before = copy.deepcopy(await mapspec_store.get_mapspec(sid))
    rev_before = int((await service.inspect(sid))["mapspec_revision"])

    draft = copy.deepcopy((await service.inspect(sid))["plan"])
    legend = next(c for c in draft["components"] if c["id"] == "legend")
    legend["frame"] = {"x": 180.0, "y": 150.0, "width": 100.0, "height": 40.0}

    out = await service.preview(sid, include_svg=False, plan_override=draft)
    assert out["success"] is True, out
    assert out["plan_source"] == "draft"
    assert out.get("plan_fingerprint"), "draft preview must fingerprint its plan"
    # 真实编译产物里 legend 的毫米框是**草稿**位置
    assert out["receipt"]["component_boxes_mm"]["legend"]["x"] == 180.0

    spec_after = await mapspec_store.get_mapspec(sid)
    assert spec_after == spec_before, "draft preview must not persist anything"
    assert int((await service.inspect(sid))["mapspec_revision"]) == rev_before, \
        "draft preview must not consume a CAS revision"


async def test_preview_plan_source_committed_when_no_override():
    sid = "g34-wp3-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    out = await service.preview(sid, include_svg=False)
    assert out["success"] is True
    assert out["plan_source"] == "committed"
    assert "plan_fingerprint" not in out


async def test_preview_invalid_plan_override_is_typed_blocked():
    sid = "g34-wp3-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    bad = {"version": "print_layout.v9", "components": []}
    out = await service.preview(sid, include_svg=False, plan_override=bad)
    assert out["success"] is False
    assert out["code"] == "PRINT_LAYOUT_INVALID"
    assert out["plan_source"] == "draft"


async def test_preview_draft_that_violates_locks_is_reported_not_applied():
    """草稿把手已锁组件挪走 → 预览仍编译（ghost 语义），但 apply 会被拒。

    这里验证**预览路径不产生任何提权**：即使草稿含会被锁拒绝的改动，
    预览回执也只是 hypothetical；commit 仍走 apply 的锁收口。
    """
    sid = "g34-wp3-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    spec = copy.deepcopy(await mapspec_store.get_mapspec(sid))
    spec.setdefault("workbench", {})["lockedComponentIds"] = ["legend"]
    await mapspec_store.save_mapspec(sid, spec)

    draft = copy.deepcopy((await service.inspect(sid))["plan"])
    legend = next(c for c in draft["components"] if c["id"] == "legend")
    legend["frame"] = {"x": 200.0, "y": 20.0, "width": 80.0, "height": 20.0}
    out = await service.preview(sid, include_svg=False, plan_override=draft)
    assert out["success"] is True, out
    assert out["receipt"]["component_boxes_mm"]["legend"]["x"] == 200.0

    # 同一草稿经 propose/apply 会被锁整笔拒绝（前端预检 + 后端权威双保险）
    dry = await service.propose(sid, {"operations": [
        {"op": "set_frame", "component_ids": ["legend"],
         "frame": {"x": 200.0, "y": 20.0, "width": 80.0, "height": 20.0}}]})
    assert dry["success"] is False
    assert dry["code"] == "PRINT_LAYOUT_LOCKED_COMPONENT"


# ── situation print_authoring 事实 ───────────────────────────────────────


async def test_situation_print_authoring_fact_roundtrip():
    from app.services.gis_situation.compiler import compile_map
    from app.services.gis_situation.contract import SituationEvidence

    sid = "g34-wp3-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    spec = await mapspec_store.get_mapspec(sid)
    map_state = {"_cartographic_mutation_revision": 5}

    # 未发布 → unknown
    ctx_unknown = compile_map(map_state, spec, None, SituationEvidence(),
                              session_id=sid)
    assert ctx_unknown.print_authoring.status == "unknown"

    author_context.publish(sid, {"page_id": "",
                                 "selected_ids": ["legend", "scale"],
                                 "revision_seen": 5, "draft_dirty": False})
    ctx = compile_map(map_state, spec, None, SituationEvidence(),
                      session_id=sid)
    fact = ctx.print_authoring
    assert fact.status == "known"
    value = fact.value
    assert [r["id"] for r in value["selected"]] == ["legend", "scale"]
    assert value["draft_dirty"] is False

    # 提交推进后未重新发布：情境必须标 stale，不能冒充当前编辑现场。
    ctx_stale = compile_map({"_cartographic_mutation_revision": 6}, spec, None,
                            SituationEvidence(), session_id=sid)
    assert ctx_stale.print_authoring.status == "stale"
    assert ctx_stale.print_authoring.value["stale"] is True

    # 旧构造方（不传 session_id / 无计划）零改动兼容
    ctx_legacy = compile_map({}, {"layers": []}, None, SituationEvidence())
    assert ctx_legacy.print_authoring.status == "unknown"


def test_situation_projection_renders_print_authoring_line():
    """真实 [GIS 情境] 块里出现纸面作者现场行（手织最小 GISSituation）。"""
    from app.services.gis_situation.contract import (
        AnalysisContext, CartographicContext, ConstraintsContext,
        DataContext, DeliveryContext, GeographicContext,
        InteractionContext, SituationEvidence, SituationIdentity,
        SituationRevision, TemporalContext, UserGoalContext, GISSituation,
    )
    from app.services.gis_situation.compiler import compile_map
    from app.services.gis_situation.facts import known, unknown
    from app.services.gis_situation.projection import render_situation_for_context

    sid = "proj-" + uuid.uuid4().hex[:6]
    spec = {"layout": {"print_layout": {
        "version": "print_layout.v1",
        "components": [
            {"id": "legend", "kind": "legend",
             "frame": {"x": 15.0, "y": 186.0, "width": 110.0, "height": 14.0}},
        ],
    }}}
    author_context.publish(sid, {"selected_ids": ["legend"], "revision_seen": 3, "draft_dirty": True})
    ctx = compile_map({"_cartographic_mutation_revision": 3}, spec, None,
                      SituationEvidence(), session_id=sid)

    situation = GISSituation(
        identity=SituationIdentity(
            session_id=sid,
            revision=SituationRevision(mutation_revision=3, observation_sequence=1,
                                       interaction_sequence=1),
            compiled_at="2026-11-30 00:00:00",
        ),
        user_goal=UserGoalContext(
            goal=unknown(source="session_plan.user_goal"),
            plan_id=unknown(source="plan"),
            recipe_id=unknown(source="recipe"),
            progress=unknown(source="progress"),
        ),
        geographic=GeographicContext(
            viewport=unknown(source="obs.viewport"),
            framed_view=unknown(source="mapspec.view"),
            scope_name=unknown(source="viewport_naming.lookup"),
            user_location=unknown(source="user_location"),
            scale=unknown(source="derived.zoom"),
            crs=unknown(source="ref_descriptor.crs"),
        ),
        temporal=TemporalContext(
            session_started_at=unknown(source="started_at"),
            requested_period=unknown(source="time"),
            data_coverage=unknown(source="ref_descriptor"),
            active_time_slice=unknown(source="temporal"),
        ),
        data=DataContext(
            datasets=unknown(source="ref_descriptor"),
            active_roles=unknown(source="context_role"),
            quality=unknown(source="data_fabric.facts"),
            freshness=unknown(source="ref_descriptor.content_revision"),
        ),
        map=ctx,
        analysis=AnalysisContext(
            plan_progress=unknown(source="plan_graph"),
            stale_nodes=unknown(source="stale"),
            artifacts=unknown(source="bound_ref"),
        ),
        cartographic=CartographicContext(
            verdict=unknown(source="_cartographic_review"),
            product_status=unknown(source="map_product"),
            render_status=unknown(source="render_status"),
            recipe_id=unknown(source="recipe_id"),
        ),
        interaction=InteractionContext(
            selected_feature=unknown(source="selected_feature"),
            focus_layer_id=unknown(source="focus_layer_id"),
            user_hidden_layers=unknown(source="provenance"),
            pending_mutations=unknown(source="event_log"),
            recent_interactions=unknown(source="interactions"),
            display_mode=known(False, source="is_3d"),
        ),
        delivery=DeliveryContext(
            target=unknown(source="map_product"),
            display_mode=known(False, source="is_3d"),
            export_format=unknown(source="map_product"),
        ),
        constraints=ConstraintsContext(
            explicit=unknown(source="constraints"),
            budget=unknown(source="budget"),
            security=unknown(source="security"),
        ),
        evidence=SituationEvidence(sources_ok=["map_state", "mapspec"]),
    )
    projection = render_situation_for_context(situation)
    assert "纸面作者现场" in projection.text
    assert "legend" in projection.text
    assert "draft=dirty" in projection.text
