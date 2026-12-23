"""R4 全仓审查修复回归（publication executor）—— review F186（P3）。

发布物化此前只比对要素数：草稿后同会话编辑内容（要素数不变）会静默
替换发布内容。修复以冻结 spec 源上的 ref ``content_revision`` 对比其当前
值（同一口径的草稿时刻数据身份），不符 = typed ``snapshot_data_drift``。

共享 fixture 见 ``tests/unit/publication/conftest.py``（真 sqlite + 真物化
落盘 + 打桩会话数据面）。
"""
from __future__ import annotations

import asyncio

import pytest

from app.models.map_publication import MapPublication
from app.services.publication import executor
from tests.unit.publication.conftest import (
    DISTRICTS_FC,
    OWNER_TOKEN_A,
    SCHOOL_MAPSPEC,
    SCHOOLS_FC,
    SESSION_A,
)

pytestmark = pytest.mark.asyncio

_META = {"title": "区县学校分布专题图", "license": "CC0-SIMULATED"}
_REFS = {"ref:schools-1": SCHOOLS_FC, "ref:districts-1": DISTRICTS_FC}


def _spec(revisions: dict) -> dict:
    """MapSpec，其 geojson 源盖着给定 ref content_revision（pipeline P3-1 盖章）。"""
    sources = {
        key: {**entry, "content_revision": revisions[entry["ref_id"]]}
        for key, entry in SCHOOL_MAPSPEC["sources"].items()
    }
    return {**SCHOOL_MAPSPEC, "sources": sources}


def _install_world(monkeypatch, *, spec: dict, refs: dict, revisions: dict) -> None:
    """打桩会话世界：mapspec store + 会话 ref 数据 + ref 描述符（revision）。"""
    from app.services import session_data as session_data_module
    from app.services.mapspec import store as mapspec_store_module

    class _StubStore:
        async def get_mapspec(self, session_id, state_hint=None):
            return spec if session_id == SESSION_A else None

    class _StubManager:
        async def get(self, session_id, ref):
            if session_id != SESSION_A:
                return None
            return refs.get(ref)

        async def get_ref_descriptor(self, session_id, ref):
            if session_id != SESSION_A or ref not in revisions:
                return None
            return {"ref_id": ref, "content_revision": revisions[ref]}

    monkeypatch.setattr(mapspec_store_module, "mapspec_store_instance", _StubStore())
    monkeypatch.setattr(session_data_module, "session_data_manager", _StubManager())


def _edited_same_count_fc() -> dict:
    """草稿后同会话编辑：改一个要素的属性与位置 —— 要素数不变。"""
    features = [dict(f) for f in SCHOOLS_FC["features"]]
    features[0] = {
        **features[0],
        "properties": {**features[0]["properties"], "students": 999_999},
        "geometry": {"type": "Point", "coordinates": [116.9, 39.1]},
    }
    return {**SCHOOLS_FC, "features": features}


async def _create_draft(world) -> str:
    from app.services.publication.service import create_draft

    async with world["db_factory"]() as db:
        row = await create_draft(
            db,
            session_id=SESSION_A,
            owner_token=OWNER_TOKEN_A,
            creator_id=None,
            org_id=None,
            meta_params=_META,
            selected_layer_ids=["lyr-schools", "lyr-districts"],
            field_whitelists={
                "lyr-schools": ["school_name", "level", "students"],
                "lyr-districts": ["district_name", "population"],
            },
        )
        return row.id


async def _publication(world, publication_id: str) -> MapPublication:
    async with world["db_factory"]() as db:
        return await db.get(MapPublication, publication_id)


async def test_f186_same_count_content_edit_after_draft_is_conflict(world, monkeypatch):
    """同要素数的内容编辑 → typed 冲突，行保持 draft、不落 published。"""
    revisions = {"ref:schools-1": 3, "ref:districts-1": 1}
    _install_world(monkeypatch, spec=_spec(revisions), refs=_REFS, revisions=revisions)
    draft_id = await _create_draft(world)

    # 草稿后编辑 schools 要素（要素数不变），ref content_revision 前进。
    _install_world(
        monkeypatch, spec=_spec(revisions),
        refs={**_REFS, "ref:schools-1": _edited_same_count_fc()},
        revisions={**revisions, "ref:schools-1": 4})

    with pytest.raises(executor.PublicationMaterializeError) as exc_info:
        await asyncio.to_thread(executor.materialize_publication, draft_id)

    assert exc_info.value.reason == "snapshot_data_drift"
    assert "lyr-schools" in exc_info.value.message
    assert "content_revision" in exc_info.value.message
    row = await _publication(world, draft_id)
    assert row.status == "draft"
    assert row.materialized == 0


async def test_f186_unchanged_data_publishes(world, monkeypatch):
    """数据未变（revision 一致）→ 照常发布。"""
    revisions = {"ref:schools-1": 3, "ref:districts-1": 1}
    _install_world(monkeypatch, spec=_spec(revisions), refs=_REFS, revisions=revisions)
    draft_id = await _create_draft(world)

    result = await asyncio.to_thread(executor.materialize_publication, draft_id)

    assert result["status"] == "published"
    assert set(result["layers"]) == {"lyr-schools", "lyr-districts"}
    row = await _publication(world, draft_id)
    assert row.status == "published"
    assert row.materialized == 1


async def test_f186_unstamped_source_is_still_covered_by_content_hash(world, monkeypatch):
    """源未盖 ``content_revision`` 也能识别同要素数内容编辑 —— 草稿冻结的
    ``content_sha256`` 直接比对投影后内容，不依赖描述符 revision（F186 补全）。"""
    revisions = {"ref:schools-1": 3, "ref:districts-1": 1}
    _install_world(monkeypatch, spec=SCHOOL_MAPSPEC, refs=_REFS, revisions=revisions)
    draft_id = await _create_draft(world)
    _install_world(
        monkeypatch, spec=SCHOOL_MAPSPEC,
        refs={**_REFS, "ref:schools-1": _edited_same_count_fc()},
        revisions={**revisions, "ref:schools-1": 4})

    with pytest.raises(executor.PublicationMaterializeError) as exc_info:
        await asyncio.to_thread(executor.materialize_publication, draft_id)

    assert exc_info.value.reason == "snapshot_data_drift"
    assert "内容已改" in exc_info.value.message
    assert (await _publication(world, draft_id)).status == "draft"


async def test_f186_legacy_snapshot_without_content_hash_falls_back(world, monkeypatch):
    """兼容边界：修复前创建的存量快照没有 ``content_sha256`` 字段，源也未盖
    revision 时退回要素数核对（如实声明该回退边界，不冒充新快照的保护力）。"""
    revisions = {"ref:schools-1": 3, "ref:districts-1": 1}
    _install_world(monkeypatch, spec=SCHOOL_MAPSPEC, refs=_REFS, revisions=revisions)
    draft_id = await _create_draft(world)
    async with world["db_factory"]() as db:
        row = await db.get(MapPublication, draft_id)
        snap = dict(row.snapshot)
        snap["layers"] = [
            {k: v for k, v in lyr.items() if k != "content_sha256"}
            for lyr in snap.get("layers") or []
        ]
        row.snapshot = snap
        await db.commit()
    _install_world(
        monkeypatch, spec=SCHOOL_MAPSPEC,
        refs={**_REFS, "ref:schools-1": _edited_same_count_fc()},
        revisions=revisions)

    result = await asyncio.to_thread(executor.materialize_publication, draft_id)
    assert result["status"] == "published"


async def test_f186_live_revision_unavailable_still_checks_content_hash(world, monkeypatch):
    """ref 描述符不可得但数据未变 → 内容哈希一致照常发布；若内容已改，
    即便拿不到 live revision，投影哈希同样拦截（替代旧降级语义）。"""
    revisions = {"ref:schools-1": 3, "ref:districts-1": 1}
    _install_world(monkeypatch, spec=_spec(revisions), refs=_REFS, revisions=revisions)
    draft_id = await _create_draft(world)
    _install_world(monkeypatch, spec=_spec(revisions), refs=_REFS, revisions={})
    result = await asyncio.to_thread(executor.materialize_publication, draft_id)
    assert result["status"] == "published"

    draft2 = await _create_draft(world)
    _install_world(
        monkeypatch, spec=_spec(revisions),
        refs={**_REFS, "ref:schools-1": _edited_same_count_fc()}, revisions={})
    with pytest.raises(executor.PublicationMaterializeError) as exc_info:
        await asyncio.to_thread(executor.materialize_publication, draft2)
    assert exc_info.value.reason == "snapshot_data_drift"


async def test_f186_count_drift_still_rejected_with_stamped_revision(world, monkeypatch):
    """既有的要素数漂移核对不受影响（revision 未变也算漂移）。"""
    revisions = {"ref:schools-1": 3, "ref:districts-1": 1}
    _install_world(monkeypatch, spec=_spec(revisions), refs=_REFS, revisions=revisions)
    draft_id = await _create_draft(world)
    _install_world(
        monkeypatch, spec=_spec(revisions),
        refs={**_REFS, "ref:schools-1": {
            **SCHOOLS_FC, "features": SCHOOLS_FC["features"][:-1]}},
        revisions=revisions)

    with pytest.raises(executor.PublicationMaterializeError) as exc_info:
        await asyncio.to_thread(executor.materialize_publication, draft_id)

    assert exc_info.value.reason == "snapshot_data_drift"


def test_f186_frozen_source_revisions_resolution():
    """纯函数：只收 geojson + ref 引用 + 数值 revision 的源；ref 解析与
    hydrate_geojson_sources 同口径（ref / ref_id / url=ref:）。"""
    revisions = executor._frozen_source_revisions(
        {"sources": {
            "a": {"type": "geojson", "ref_id": "ref:a", "content_revision": 2},
            "b": {"type": "geojson", "url": "ref:b", "content_revision": 1.0},
            "inline": {"type": "geojson", "inlineData": {"type": "FeatureCollection"},
                       "content_revision": 7},
            "unstamped": {"type": "geojson", "ref_id": "ref:u"},
            "remote": {"type": "geojson", "url": "https://x/y.json",
                       "content_revision": 4},
            "vector": {"type": "vector", "ref_id": "ref:v", "content_revision": 5},
        }},
        [
            {"layer_id": "l-a", "source_id": "a", "data_mode": "materialized"},
            {"layer_id": "l-b", "source_id": "b", "data_mode": "materialized"},
            {"layer_id": "l-inline", "source_id": "inline", "data_mode": "materialized"},
            {"layer_id": "l-u", "source_id": "unstamped", "data_mode": "materialized"},
            {"layer_id": "l-remote", "source_id": "remote", "data_mode": "materialized"},
            {"layer_id": "l-vector", "source_id": "vector", "data_mode": "materialized"},
            {"layer_id": "l-missing", "source_id": "nope", "data_mode": "materialized"},
        ])

    assert revisions == {"l-a": ("ref:a", 2), "l-b": ("ref:b", 1)}
