"""Dataset readiness REST 面测试（GOAL-20261201-02 WP08 后端）。

覆盖：端点与投影同源（同一函数）、守卫先于投影（fail-closed）、
有界响应形状。SEC-08 守卫本身由既有 ownership 契约测试覆盖。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import dataset_readiness as route_mod
from app.api.routes.dataset_readiness import (
    ReadinessRequest,
    dataset_readiness_preflight,
)


@pytest.fixture()
async def seeded(tmp_path, monkeypatch):
    import app.services.dataset_semantics.store as store_mod
    import app.services.session_data as session_data_mod
    from app.lib.gis.dataset_profile import DatasetProfile
    from app.services.dataset_semantics import derive_descriptor
    from app.services.dataset_semantics.store import (
        DatasetSemanticStore,
        reset_dataset_semantic_store,
    )
    from app.services.session_data import MemorySessionStore

    store = DatasetSemanticStore(base_dir=tmp_path)
    monkeypatch.setattr(store_mod, "_store", store)
    sdm = MemorySessionStore()
    monkeypatch.setattr(session_data_mod, "session_data_manager", sdm)
    sid = "sess-route-rdy"
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [104.0 + i * 1e-3, 30.6]},
         "properties": {"name": f"p{i}"}} for i in range(30)],
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}}
    ref = await sdm.store(sid, fc)
    p = DatasetProfile(
        source="ref_descriptor", feature_count=30,
        geometry_types=["Point"], crs="EPSG:4326",
        fields={"name": "string"}, fields_status="explicit",
        bbox=[104.0, 30.6, 104.3, 30.7],
    )
    await store.put(sid, ref, derive_descriptor(
        p, dataset_key=ref, features=fc["features"]))
    yield {"sid": sid, "ref": ref}
    reset_dataset_semantic_store()


@pytest.mark.asyncio
async def test_route_matches_projection(seeded, monkeypatch):
    async def _allow(*a, **kw):
        return None

    monkeypatch.setattr(route_mod, "_verify_session_access", _allow)
    out = await dataset_readiness_preflight(
        ReadinessRequest(session_id=seeded["sid"]), user=None, owner_token=None)
    assert out["success"] is True
    assert out["version"] == "dataset-readiness.v1"
    assert out["verdict"] == "ready"
    assert out["refs"][0]["ref"] == seeded["ref"]
    assert out["evidence_tiers"]["quality"] == "not_run"


@pytest.mark.asyncio
async def test_route_guard_precedes_projection(seeded, monkeypatch):
    async def _deny(*a, **kw):
        raise HTTPException(status_code=404, detail="Session not found")

    monkeypatch.setattr(route_mod, "_verify_session_access", _deny)
    with pytest.raises(HTTPException) as ei:
        await dataset_readiness_preflight(
            ReadinessRequest(session_id="sess-someone-else"),
            user=None, owner_token=None)
    assert ei.value.status_code == 404


@pytest.mark.asyncio
async def test_route_passes_analysis_kind_and_scope(seeded, monkeypatch):
    async def _allow(*a, **kw):
        return None

    monkeypatch.setattr(route_mod, "_verify_session_access", _allow)
    out = await dataset_readiness_preflight(
        ReadinessRequest(
            session_id=seeded["sid"], analysis_kind="density",
            task_scope={"place": "北京", "bbox": [116.0, 39.5, 116.8, 40.2]}),
        user=None, owner_token=None)
    assert "PREFLIGHT_DENSITY_NEEDS_DENOMINATOR" in out["reason_codes"]
    assert "PREFLIGHT_SCOPE_MISMATCH" in out["reason_codes"]
    assert out["verdict"] == "gaps"


@pytest.mark.asyncio
async def test_agent_tool_matches_route_projection(seeded):
    """普通用户（REST 投影）与 Agent 工具同口径：同一函数、同一裁决。"""
    from app.services.dataset_semantics.readiness_projection import (
        project_dataset_readiness,
    )
    from app.tools.registry import ToolRegistry
    from app.tools.semantic_tools import register_semantic_tools

    registry = ToolRegistry()
    register_semantic_tools(registry)
    out = await registry.dispatch(
        "inspect_dataset_readiness", {}, session_id=seeded["sid"])
    proj = (await project_dataset_readiness(
        seeded["sid"])).to_bounded_dict()
    assert out["success"] is True
    assert out["verdict"] == proj["verdict"] == "ready"
    assert out["refs"][0]["ref"] == proj["refs"][0]["ref"]
    assert out["evidence_tiers"] == proj["evidence_tiers"]
    assert out["version"] == proj["version"]
