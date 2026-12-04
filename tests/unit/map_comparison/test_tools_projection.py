"""Map Comparison 工具与情境投影测试（GOAL-20261201-06 WP08）。"""

from __future__ import annotations

import importlib
import uuid

import pytest

from app.services.mapspec.store import mapspec_store_instance
from app.services.map_comparison.projection import (
    comparison_situation_value,
    resolve_comparison_reference,
)
from app.services.map_comparison.scene_service import get_scene, save_named_scene
from app.tools import _TOOL_MODULES
from app.tools.map_comparison_tools import register_map_comparison_tools
from app.tools.registry import ToolRegistry

TOOLS = {
    "webgis_comparison_inspect",
    "webgis_comparison_open",
    "webgis_comparison_configure",
    "webgis_comparison_close",
}


@pytest.fixture
def registry():
    registry = ToolRegistry()
    register_map_comparison_tools(registry)
    return registry


def _sid() -> str:
    return f"cmp-tool-{uuid.uuid4().hex[:8]}"


async def _seed_current(session_id: str) -> None:
    saved = await mapspec_store_instance.save_mapspec(
        session_id,
        {
            "version": "1.0",
            "sources": {"schools": {"type": "geojson", "inlineData": {"type": "FeatureCollection", "features": []}}},
            "layers": [{"id": "schools__pts", "source": "schools", "type": "circle"}],
        },
        mutation_revision=1,
    )
    assert saved.get("mapspec"), saved


def test_tools_registered_in_full_assembly():
    registry = ToolRegistry()
    for module_name, function_name in _TOOL_MODULES:
        module = importlib.import_module(module_name)
        getattr(module, function_name)(registry)
    assert TOOLS <= set(registry.tool_names())


@pytest.mark.asyncio
async def test_open_inspect_configure_close_real_dispatch(registry):
    sid = _sid()
    await _seed_current(sid)
    before = await mapspec_store_instance.get_mapspec(sid)

    opened = await registry.dispatch(
        "webgis_comparison_open",
        {
            "kind": "side-by-side",
            "left": {"source": {"kind": "current"}, "family": "schools"},
            "right": {"source": {"kind": "current"}, "family": "schools"},
            "sync": {"bearing": False, "time": True},
        },
        session_id=sid,
    )
    assert opened["success"] is True, opened
    assert opened["command"] == "set_comparison"
    params = opened["params"]
    assert params["active"] is True
    assert params["left"]["binding"]["view_id"] != params["right"]["binding"]["view_id"]
    assert params["sync"]["bearing"] is False
    assert len(opened["verifications"]) == 2
    assert all(row["status"] == "verified" for row in opened["verifications"])
    # 工具只改场景状态，绝不改 MapSpec。
    assert await mapspec_store_instance.get_mapspec(sid) == before

    inspected = await registry.dispatch("webgis_comparison_inspect", {"reference": "left"}, session_id=sid)
    assert inspected["success"] is True
    assert inspected["resolved"]["side"] == "left"
    assert inspected["resolved"]["pane"]["view_id"] == params["left"]["binding"]["view_id"]
    assert inspected["comparison"]["active"]["version"] == params["scene_version"]

    swapped = await registry.dispatch(
        "webgis_comparison_configure",
        {"action": "swap", "expected_version": params["scene_version"]},
        session_id=sid,
    )
    assert swapped["success"] is True
    swapped_params = swapped["params"]
    assert swapped_params["left"]["binding"]["view_id"] == params["right"]["binding"]["view_id"]
    assert swapped_params["right"]["binding"]["view_id"] == params["left"]["binding"]["view_id"]

    timed = await registry.dispatch(
        "webgis_comparison_configure",
        {
            "action": "time", "side": "left", "expected_version": swapped_params["scene_version"],
            "time": {"mode": "independent", "frame_id": "f-2025"},
        },
        session_id=sid,
    )
    # 当前合成 spec 没有 temporal → typed frame_unavailable，但场景配置已提交。
    assert timed["success"] is True
    assert timed["params"]["left"]["binding"]["time"] == {"mode": "independent", "frame_id": "f-2025"}
    assert any(row["code"] == "frame_unavailable" for row in timed["verifications"])

    closed = await registry.dispatch(
        "webgis_comparison_close",
        {"expected_version": timed["params"]["scene_version"]},
        session_id=sid,
    )
    assert closed["success"] is True
    assert closed["params"]["active"] is False
    assert (await get_scene(sid)).status == "closed"
    assert await mapspec_store_instance.get_mapspec(sid) == before


@pytest.mark.asyncio
async def test_configure_stale_version_refused_with_current_scene(registry):
    sid = _sid()
    await _seed_current(sid)
    opened = await registry.dispatch(
        "webgis_comparison_open",
        {"left": {"source": {"kind": "current"}}, "right": {"source": {"kind": "current"}}},
        session_id=sid,
    )
    stale = await registry.dispatch(
        "webgis_comparison_configure",
        {"action": "sync", "expected_version": 0, "sync": {"pan": False}},
        session_id=sid,
    )
    assert stale["success"] is False
    assert stale["error"] == "comparison_scene_changed"
    assert stale["current_scene"]["version"] == opened["params"]["scene_version"]
    assert (await get_scene(sid)).sync.pan is True


@pytest.mark.asyncio
async def test_inspect_reference_ambiguity_and_projection(registry):
    sid = _sid()
    await _seed_current(sid)
    empty = await registry.dispatch("webgis_comparison_inspect", {}, session_id=sid)
    assert empty["success"] is True
    assert empty["comparison"] is None

    await registry.dispatch(
        "webgis_comparison_open",
        {"left": {"source": {"kind": "current"}}, "right": {"source": {"kind": "current"}}},
        session_id=sid,
    )
    value = await comparison_situation_value(sid)
    assert value["active"]["panes"]["left"]["view_id"]
    assert value["named_count"] == 0
    assert (await resolve_comparison_reference(sid, "right"))["status"] == "ok"
    assert (await resolve_comparison_reference(sid, "baseline"))["status"] == "ok"
    ambiguous = await resolve_comparison_reference(sid, "之前的对比")
    assert ambiguous["status"] == "unresolvable"
    assert ambiguous["reason"] == "no_previous_comparison"


@pytest.mark.asyncio
async def test_duplicate_named_labels_are_ambiguous_not_guessed(registry):
    sid = _sid()
    await _seed_current(sid)
    await registry.dispatch(
        "webgis_comparison_open",
        {"left": {"source": {"kind": "current"}}, "right": {"source": {"kind": "current"}}},
        session_id=sid,
    )
    first = await save_named_scene(sid, "same label")
    second = await save_named_scene(sid, "same label")
    resolved = await resolve_comparison_reference(sid, "same label")
    assert resolved["status"] == "unresolvable"
    assert resolved["reason"] == "ambiguous_reference"
    assert len(resolved["candidates"]) >= 2
    assert (await resolve_comparison_reference(sid, first.scene_ref_id))["scene_ref_id"] == first.scene_ref_id
    assert (await resolve_comparison_reference(sid, second.scene_ref_id))["scene_ref_id"] == second.scene_ref_id


@pytest.mark.asyncio
async def test_invalid_source_and_duplicate_identity_rejected(registry):
    sid = _sid()
    await _seed_current(sid)
    bad = await registry.dispatch(
        "webgis_comparison_open",
        {"right": {"source": {"kind": "candidate"}}},
        session_id=sid,
    )
    assert bad["success"] is False
    assert "candidate_id" in bad["message"]
    assert await get_scene(sid) is None
