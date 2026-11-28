"""视图历史 situation 事实测试（GOAL-20261128-04 WP4）。

compile_situation 的 geographic.view_history 有界摘要：有史代 → known；
空会话 → unknown；投影渲染含「视图史」行；锚点计数/游标透传。
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.gis_harness.interaction_ir.contracts import LedgerState
from app.services.gis_harness.interaction_ir.ingest import apply_event
from app.services.session_data import MemorySessionStore


def _vp(seq, center, zoom, bounds, revision=None):
    payload = {"center": center, "zoom": zoom, "bounds": bounds}
    if revision is not None:
        payload["map_revision"] = revision
    return {
        "event_id": f"vs-{seq:08d}", "client_instance_id": "t-vs000001",
        "client_seq": seq, "kind": "viewport_settled", "payload": payload,
    }


def _seed_ledger(store: MemorySessionStore, sid: str, events) -> None:
    state = LedgerState()
    for e in events:
        apply_event(state, e)
    store._map_state.setdefault(sid, {})["_interaction_ir_ledger"] = state.events


@pytest.mark.asyncio
async def test_compile_situation_view_history_known_with_epochs():
    from app.services.gis_situation.compiler import compile_situation

    sid = "vh-situation-1"
    store = MemorySessionStore()
    _seed_ledger(store, sid, [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, [104.043, 30.642], 12.5, [103.95, 30.55, 104.08, 30.72], revision=3),
        _vp(3, [104.083, 30.664], 13.0, [104.02, 30.58, 104.18, 30.75], revision=4),
        _vp(4, [104.100, 30.670], 13.2, [104.02, 30.58, 104.18, 30.75], revision=4),
        _vp(5, [120.000, 35.000], 9.0, [118.0, 33.0, 122.0, 37.0], revision=5),
    ])
    with patch("app.services.mapspec.store.mapspec_store_instance", new=MagicMock()):
        situation = await compile_situation(sid, store=store)
    fact = situation.geographic.view_history
    assert fact.status == "known"
    assert fact.source == "gis_situation.view_history"
    value = fact.value
    assert 1 <= len(value["recent"]) <= 3
    newest = value["recent"][0]
    assert newest["seq"] == 5
    assert newest["origin"] == "user"
    assert value["anchor_count"] == 0


@pytest.mark.asyncio
async def test_compile_situation_view_history_unknown_when_empty():
    from app.services.gis_situation.compiler import compile_situation

    sid = "vh-situation-2"
    store = MemorySessionStore()
    with patch("app.services.mapspec.store.mapspec_store_instance", new=MagicMock()):
        situation = await compile_situation(sid, store=store)
    fact = situation.geographic.view_history
    assert fact.status == "unknown"


@pytest.mark.asyncio
async def test_projection_renders_view_history_line():
    from app.services.gis_situation.compiler import compile_situation
    from app.services.gis_situation.projection import render_situation_for_context

    sid = "vh-situation-3"
    store = MemorySessionStore()
    _seed_ledger(store, sid, [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, [104.043, 30.642], 12.5, [103.95, 30.55, 104.08, 30.72], revision=3),
    ])
    with patch("app.services.mapspec.store.mapspec_store_instance", new=MagicMock()):
        situation = await compile_situation(sid, store=store)
    rendered = render_situation_for_context(situation)
    assert "视图史" in rendered.text
    assert "#2(user" in rendered.text


@pytest.mark.asyncio
async def test_situation_to_dict_includes_view_history_roundtrip():
    from app.services.gis_situation.compiler import compile_situation
    from app.services.gis_situation.contract import GISSituation

    sid = "vh-situation-4"
    store = MemorySessionStore()
    _seed_ledger(store, sid, [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=3),
    ])
    with patch("app.services.mapspec.store.mapspec_store_instance", new=MagicMock()):
        situation = await compile_situation(sid, store=store)
    d = situation.to_dict()
    assert d["geographic"]["view_history"]["value"]["recent"][0]["seq"] == 1
    roundtrip = GISSituation.from_dict(d)
    assert roundtrip.geographic.view_history.status == "known"
