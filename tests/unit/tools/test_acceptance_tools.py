"""webgis_map_acceptance_inspect Pi 工具回归（GOAL-20261128-03 WP5）。

- 正规注册进 ToolRegistry（descriptor/domains/tier/args_model 一致性）；
- dispatch 链真实贯通（dispatcher 注入 session_id —— 模型不可指定他人
  会话）；inspect/preview/diff 三模式走与 REST 相同的服务面；
- 无 MapSpec → typed SOURCE_UNAVAILABLE（不伪造验收）；
- refs-only：回执不含 spec 全文/图像载荷。
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry


@pytest.fixture(autouse=True)
async def _clean(session_id):
    await session_data_manager.clear_session(session_id)
    yield
    await session_data_manager.clear_session(session_id)
    import shutil

    from app.services.mapspec.store import BASE_STORAGE_DIR

    d = BASE_STORAGE_DIR / session_id
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def session_id():
    return f"acc-tool-{uuid.uuid4().hex[:8]}"


def _registry():
    from app.tools.acceptance_tools import register_acceptance_tools

    reg = ToolRegistry()
    register_acceptance_tools(reg)
    return reg


async def _seed_spec(session_id: str) -> int:
    from app.services.mapspec_store import mapspec_store
    from app.services.raster_authoring.service import current_revision

    doc = {
        "version": 1,
        "sources": {"s1": {"type": "geojson",
                           "data": {"type": "FeatureCollection",
                                    "features": [{"type": "Feature",
                                                  "geometry": {"type": "Point",
                                                               "coordinates": [104.0, 30.6]},
                                                  "properties": {}}]}}},
        "layers": [{"id": "L1", "source": "s1", "type": "circle"}],
    }
    await mapspec_store.save_mapspec(session_id, doc)
    return await current_revision(session_id)


def test_registry_registration_shape():
    reg = _registry()
    assert "webgis_map_acceptance_inspect" in reg._tools


def test_inspect_journey_via_dispatch(session_id):
    """真实 dispatch 链：seed → inspect → 四态摘要 + items（refs-only）。"""
    asyncio.run(session_data_manager.clear_session(session_id))
    revision = asyncio.run(_seed_spec(session_id))
    reg = _registry()
    result = asyncio.run(reg.dispatch(
        "webgis_map_acceptance_inspect", {"mode": "inspect"},
        session_id=session_id,
    ))
    assert result["success"] is True, result
    assert result["revision"] == revision
    summary = result["summary"]
    for key in ("total", "verified", "blocking", "degraded", "unknown", "stale"):
        assert key in summary
    assert isinstance(result["items"], list) and result["items"]
    # refs-only：不接受 spec 全文。
    assert "mapspec" not in result
    layer_ids = {i["scope"].get("layer_id") for i in result["items"]
                 if i["scope"].get("layer_id")}
    assert "L1" in layer_ids


def test_inspect_without_mapspec_is_typed(session_id):
    asyncio.run(session_data_manager.clear_session(session_id))
    reg = _registry()
    result = asyncio.run(reg.dispatch(
        "webgis_map_acceptance_inspect", {"mode": "inspect"},
        session_id=session_id,
    ))
    assert result["success"] is False
    assert result["code"] == "SOURCE_UNAVAILABLE"


def test_preview_never_fabricates_artifacts(session_id):
    asyncio.run(session_data_manager.clear_session(session_id))
    asyncio.run(_seed_spec(session_id))
    reg = _registry()
    result = asyncio.run(reg.dispatch(
        "webgis_map_acceptance_inspect",
        {"mode": "preview", "formats": ["vector_svg"]},
        session_id=session_id,
    ))
    assert result["success"] is True
    assert result["artifacts"] == []
    assert result["plans"][0]["format"] == "vector_svg"


def test_diff_requires_both_reports(session_id):
    reg = _registry()
    result = asyncio.run(reg.dispatch(
        "webgis_map_acceptance_inspect", {"mode": "diff"},
        session_id=session_id,
    ))
    assert result["success"] is False
    assert result["code"] == "PAYLOAD_INVALID"


# ═══ GOAL-20261129-04 WP5：修复事务 Pi 工具族（plan/preview/apply）═══


def test_remediation_tools_registered():
    reg = _registry()
    for name in ("webgis_map_remediation_plan",
                 "webgis_map_remediation_apply"):
        assert name in reg._tools


def test_remediation_plan_journey_via_dispatch(session_id):
    """seed（图例缺位）→ plan → upsert 候选绑定 finding 与能力引用。"""
    asyncio.run(session_data_manager.clear_session(session_id))
    from app.services.mapspec.lifecycle_engine import (
        InitProjectIntent,
        MapSpecLifecycleEngine,
        UpsertLayerIntent,
    )

    async def _seed():
        engine = MapSpecLifecycleEngine()
        await engine.apply_mutation(session_id, InitProjectIntent())
        await engine.apply_mutation(
            session_id,
            UpsertLayerIntent(
                layer={"id": "L1", "source": "s1", "type": "fill",
                       "paint": {},
                       "legend_spec": {"kind": "graduated"}},
                source_data={"type": "FeatureCollection",
                             "features": [{"type": "Feature",
                                           "geometry": {"type": "Point",
                                                        "coordinates": [104.0, 30.6]},
                                           "properties": {}}]},
            ),
            origin="agent",
        )
        from app.services.session_plan import ensure_session_plan_slot

        await ensure_session_plan_slot(session_id)

    asyncio.run(_seed())
    reg = _registry()
    result = asyncio.run(reg.dispatch(
        "webgis_map_remediation_plan", {"mode": "plan"},
        session_id=session_id,
    ))
    assert result["success"] is True, result
    assert result["plan_id"].startswith("remed-")
    kinds = [c["kind"] for c in result["candidates"]]
    assert "component_upsert" in kinds
    upsert = next(c for c in result["candidates"]
                  if c["kind"] == "component_upsert")
    assert upsert["finding_id"] == "layout:required_component:legend"
    assert upsert["capability_ref"] == "mutation:patch_component"
    assert upsert["requires_user"] is True

    # preview：upsert 候选给出 before=None / after created 投影（零修改）。
    preview = asyncio.run(reg.dispatch(
        "webgis_map_remediation_plan",
        {"mode": "preview", "plan_id": result["plan_id"]},
        session_id=session_id,
    ))
    assert preview["success"] is True
    assert any(p["kind"] == "component_upsert" for p in preview["previews"])

    # 未批准 apply → typed APPROVAL_REQUIRED（agent 不可替用户批准）。
    denied = asyncio.run(reg.dispatch(
        "webgis_map_remediation_apply",
        {"plan_id": result["plan_id"], "approved": False},
        session_id=session_id,
    ))
    assert denied["success"] is False
    assert denied["code"] == "APPROVAL_REQUIRED"
    assert "Ask the user first" in denied["correction_hint"]

    # 批准 apply → 真实提交（mutation revision = base+1）。
    applied = asyncio.run(reg.dispatch(
        "webgis_map_remediation_apply",
        {"plan_id": result["plan_id"], "approved": True,
         "expected_revision": result["base_revision"]},
        session_id=session_id,
    ))
    assert applied["success"] is True, applied
    assert applied["applied"], applied
    assert applied["mutation_revision"] == result["base_revision"] + 1
    assert "inspect" in applied["note"]


def test_remediation_plan_without_mapspec_is_typed(session_id):
    asyncio.run(session_data_manager.clear_session(session_id))
    reg = _registry()
    result = asyncio.run(reg.dispatch(
        "webgis_map_remediation_plan", {"mode": "plan"},
        session_id=session_id,
    ))
    assert result["success"] is False
    assert result["code"] == "SOURCE_UNAVAILABLE"
