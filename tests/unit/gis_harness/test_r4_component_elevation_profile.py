"""R4 评审修复（package F —— gis_harness components）：F195 回归。

``elevation_profile`` 组件的更新路径（``webgis_component_update`` →
``mutate_component``）此前对合并后的 ``options`` 不跑
``validate_elevation_profile_payload`` —— 负里程 / 越界 lon-lat 被持久化并
驱动地图光标。现在数据绑定键（points / profileRef）被突变时对**合并后**的
options 跑与工厂同一校验；纯样式/位置突变不受影响。
"""
from __future__ import annotations

import shutil
import uuid

import pytest

from app.services.gis_harness.components import (
    ComponentPayloadError,
    CartographyComponent,
    elevation_profile_component,
    mutate_component,
)
from app.services.mapspec_store import mapspec_store
from app.services.session_data import session_data_manager

_GOOD_POINTS = [
    {"distance_m": 0.0, "elevation_m": 100.0},
    {"distance_m": 10.0, "elevation_m": 120.0},
]


@pytest.fixture
async def clean_session():
    sid = f"r4-profile-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(sid)
    yield sid
    await session_data_manager.clear_session(sid)
    from app.services.mapspec.store import BASE_STORAGE_DIR

    d = BASE_STORAGE_DIR / sid
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
async def registry():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    return reg


async def _seed_profile(sid: str, options: dict | None = None) -> str:
    if options is None:
        comp = elevation_profile_component(points=[dict(p) for p in _GOOD_POINTS])
    else:
        comp = CartographyComponent(
            id="elevation-profile", type="elevation_profile", position="bottom-left",
            priority=44, variant="default", options=options,
        )
    await mapspec_store.layout_set(sid, components=[comp.to_mapspec()])
    return comp.id


async def _stored_options(sid: str, component_id: str) -> dict:
    spec = await mapspec_store.get_mapspec(sid)
    return next(
        c for c in spec["layout"]["components"] if c["id"] == component_id
    )["options"]


# ── 纯函数层：mutate_component ───────────────────────────────────────────


def _profile() -> CartographyComponent:
    return elevation_profile_component(points=[dict(p) for p in _GOOD_POINTS])


def test_f195_mutate_component_rejects_out_of_range_lat():
    bad = [
        {"distance_m": 0.0, "elevation_m": 1.0, "lon": 116.4, "lat": 999.0},
        {"distance_m": 10.0, "elevation_m": 2.0},
    ]
    with pytest.raises(ComponentPayloadError, match="lat"):
        mutate_component([_profile()], component_id="elevation-profile", options={"points": bad})


def test_f195_mutate_component_rejects_negative_distance():
    bad = [
        {"distance_m": -5.0, "elevation_m": 1.0},
        {"distance_m": 10.0, "elevation_m": 2.0},
    ]
    with pytest.raises(ComponentPayloadError, match="distance_m"):
        mutate_component([_profile()], component_id="elevation-profile", options={"points": bad})


def test_f195_mutate_component_rejects_unpaired_lon():
    bad = [
        {"distance_m": 0.0, "elevation_m": 1.0, "lon": 116.4},
        {"distance_m": 10.0, "elevation_m": 2.0},
    ]
    with pytest.raises(ComponentPayloadError, match="lon/lat"):
        mutate_component([_profile()], component_id="elevation-profile", options={"points": bad})


def test_f195_mutate_component_rejects_malformed_profile_ref():
    with pytest.raises(ComponentPayloadError, match="profileRef"):
        mutate_component(
            [_profile()], component_id="elevation-profile",
            options={"profileRef": "not-a-ref"},
        )


def test_f195_mutate_component_valid_points_are_stored():
    good = [
        {"distance_m": 0.0, "elevation_m": 1.0, "lon": 116.4, "lat": 39.9},
        {"distance_m": 12.5, "elevation_m": 2.0},
    ]
    out, change = mutate_component(
        [_profile()], component_id="elevation-profile", options={"points": good, "unit": "ft"}
    )
    assert change["options"]["to"]["points"] == good
    assert out[0].options["unit"] == "ft"


def test_f195_profile_ref_patch_drops_points_and_is_validated():
    out, _change = mutate_component(
        [_profile()], component_id="elevation-profile",
        options={"profileRef": "ref:profile-abc", "unit": "m"},
    )
    assert "points" not in out[0].options
    assert out[0].options["profileRef"] == "ref:profile-abc"


def test_f195_style_only_patch_on_unbound_component_is_not_blocked():
    """模板形态（无 points/profileRef）的组件：纯样式/位置突变照常 —— 校验只在
    数据绑定键被突变时执行。"""
    template_like = CartographyComponent(
        id="elevation-profile", type="elevation_profile", position="bottom-left",
        priority=44, variant="default", options={"variant": "default", "unit": "m"},
    )
    out, change = mutate_component(
        [template_like], component_id="elevation-profile",
        options={"unit": "ft"}, enabled=False,
    )
    assert change is not None
    assert out[0].options == {"variant": "default", "unit": "ft"}
    assert out[0].enabled is False


# ── 工具面：webgis_component_update 经 registry.dispatch ─────────────────


@pytest.mark.asyncio
async def test_f195_update_with_out_of_range_lat_is_rejected_and_not_stored(registry, clean_session):
    cid = await _seed_profile(clean_session)
    res = await registry.dispatch(
        "webgis_component_update",
        {
            "session_id": clean_session,
            "component_id": cid,
            "options": {"points": [
                {"distance_m": 0.0, "elevation_m": 1.0, "lon": 116.4, "lat": 999.0},
                {"distance_m": 10.0, "elevation_m": 2.0},
            ]},
        },
        session_id=clean_session,
    )
    assert res["success"] is False
    assert "lat" in res["message"]
    assert res["correction_hint"]
    assert (await _stored_options(clean_session, cid))["points"] == _GOOD_POINTS


@pytest.mark.asyncio
async def test_f195_update_with_negative_distance_is_rejected(registry, clean_session):
    cid = await _seed_profile(clean_session)
    res = await registry.dispatch(
        "webgis_component_update",
        {
            "session_id": clean_session,
            "component_id": cid,
            "options": {"points": [
                {"distance_m": 0.0, "elevation_m": 1.0},
                {"distance_m": -1.0, "elevation_m": 2.0},
            ]},
        },
        session_id=clean_session,
    )
    assert res["success"] is False
    assert "distance_m" in res["message"]
    assert (await _stored_options(clean_session, cid))["points"] == _GOOD_POINTS


@pytest.mark.asyncio
async def test_f195_valid_update_is_stored(registry, clean_session):
    cid = await _seed_profile(clean_session)
    good = [
        {"distance_m": 0.0, "elevation_m": 1.0, "lon": 116.4, "lat": 39.9},
        {"distance_m": 12.5, "elevation_m": 2.0},
    ]
    res = await registry.dispatch(
        "webgis_component_update",
        {
            "session_id": clean_session,
            "component_id": cid,
            "options": {"points": good, "unit": "ft"},
        },
        session_id=clean_session,
    )
    assert res["success"] is True, res
    stored = await _stored_options(clean_session, cid)
    assert stored["points"] == good
    assert stored["unit"] == "ft"


@pytest.mark.asyncio
async def test_f195_style_only_update_still_works(registry, clean_session):
    cid = await _seed_profile(clean_session, options={"variant": "default", "unit": "m"})
    res = await registry.dispatch(
        "webgis_component_update",
        {"session_id": clean_session, "component_id": cid, "options": {"unit": "ft"}},
        session_id=clean_session,
    )
    assert res["success"] is True, res
    assert (await _stored_options(clean_session, cid))["unit"] == "ft"


@pytest.mark.asyncio
async def test_f195_engine_transaction_path_rejects_invalid_points(clean_session):
    """非工具调用方（UI 路由 / tool_dispatch_service）走 mapspec_store.patch_component
    → mutation_handlers → mutate_component：同一校验在事务内拒绝且不持久化。"""
    cid = await _seed_profile(clean_session)
    res = await mapspec_store.patch_component(
        clean_session,
        component_id=cid,
        options={"points": [
            {"distance_m": 0.0, "elevation_m": 1.0, "lon": 116.4, "lat": 999.0},
            {"distance_m": 10.0, "elevation_m": 2.0},
        ]},
    )
    assert res.get("success") is False
    assert (await _stored_options(clean_session, cid))["points"] == _GOOD_POINTS
