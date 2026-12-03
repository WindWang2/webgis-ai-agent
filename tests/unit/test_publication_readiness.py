"""出版前数据就绪披露测试（GOAL-20261201-02 WP09/F）。

覆盖：fresh / stale / descriptor_missing / not_ref 裁决；无会话 →
not_evaluated（不冒充 fresh）；失败 fail-open 披露。
"""
from __future__ import annotations

import pytest

from app.services.publication_export import evaluate_publication_readiness


@pytest.fixture()
async def seeded(tmp_path, monkeypatch):
    import app.services.dataset_semantics.store as store_mod
    from app.lib.gis.dataset_profile import DatasetProfile
    from app.services.dataset_semantics import derive_descriptor
    from app.services.dataset_semantics.store import (
        DatasetSemanticStore,
        reset_dataset_semantic_store,
    )

    store = DatasetSemanticStore(base_dir=tmp_path)
    monkeypatch.setattr(store_mod, "_store", store)
    sid = "sess-pub"
    p = DatasetProfile(
        source="ref_descriptor", feature_count=3,
        geometry_types=["Point"], crs="EPSG:4326",
        fields={"name": "string"}, fields_status="explicit",
        bbox=[104.0, 30.6, 104.3, 30.7],
    )
    feats = [{"geometry": {"type": "Point", "coordinates": [104.0, 30.6]},
              "properties": {"name": f"p{i}"}} for i in range(3)]
    ref = "ref:data-pub-1"
    descriptor = derive_descriptor(p, dataset_key=ref, features=feats)
    await store.put(sid, ref, descriptor)
    yield {"sid": sid, "ref": ref,
           "fp": descriptor.descriptor_fingerprint}
    reset_dataset_semantic_store()


def _payload(src: dict) -> dict:
    return {"version": 1, "sources": {"s1": src}, "layers": []}


@pytest.mark.asyncio
async def test_fresh_source(seeded):
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "ref": seeded["ref"],
                  "descriptor_fingerprint": seeded["fp"]}),
        seeded["sid"])
    assert out["evaluated"] is True
    assert out["verdict"] == "fresh"
    assert out["sources"][0]["status"] == "fresh"


@pytest.mark.asyncio
async def test_stale_source_disclosed(seeded):
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "ref": seeded["ref"],
                  "descriptor_fingerprint": "dsd-v1:" + "0" * 64}),
        seeded["sid"])
    assert out["verdict"] == "stale"
    assert out["stale_sources"] == ["s1"]
    assert out["sources"][0]["current"].startswith("dsd-v1:")


@pytest.mark.asyncio
async def test_missing_descriptor_disclosed(seeded):
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "ref": seeded["ref"]}),
        seeded["sid"])
    assert out["verdict"] == "partial"
    assert out["missing_sources"] == ["s1"]


@pytest.mark.asyncio
async def test_inline_sources_not_evaluated(seeded):
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "inlineData": {"type": "FeatureCollection"}}),
        seeded["sid"])
    assert out["verdict"] == "not_evaluated"
    assert out["sources"][0]["status"] == "not_ref"


@pytest.mark.asyncio
async def test_no_session_not_evaluated(seeded):
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "ref": seeded["ref"]}), "")
    assert out["verdict"] == "not_evaluated"
    assert out["evaluated"] is False


@pytest.mark.asyncio
async def test_store_failure_fail_open(seeded, monkeypatch):
    async def _boom(*a, **kw):
        raise RuntimeError("store down")

    from app.services.dataset_semantics import store as store_mod
    monkeypatch.setattr(store_mod.DatasetSemanticStore, "get", _boom)
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "ref": seeded["ref"],
                  "descriptor_fingerprint": seeded["fp"]}),
        seeded["sid"])
    # 单源读失败按 descriptor_missing 披露（fail-open，不阻断出版）。
    assert out["verdict"] == "partial"
    assert out["sources"][0]["status"] == "descriptor_missing"


@pytest.mark.asyncio
async def test_url_carried_ref_is_evaluated(seeded):
    """url 重载承载 ref: 的源必须按 ref 评估（不是 not_ref）。"""
    out = await evaluate_publication_readiness(
        _payload({"type": "geojson", "url": seeded["ref"],
                  "descriptor_fingerprint": seeded["fp"]}),
        seeded["sid"])
    assert out["sources"][0]["status"] == "fresh"
    assert out["verdict"] == "fresh"
