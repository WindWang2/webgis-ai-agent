"""WP04: real adapter fetch contracts and independently verified materialization."""
from __future__ import annotations

import hashlib
import json

import pytest

from app.schemas.data_fabric_schema import ConnectionProfile, QuerySpec
from app.services.data_fabric.materialization_service import materialization_service
from app.services.session_data import session_data_manager
from tests.data.fabric_fixtures import FakeSourceServer, _feature, stac_search_doc


@pytest.fixture
def pagination_store(monkeypatch):
    from app.services.session_data import MemorySessionStore

    backend = MemorySessionStore()
    monkeypatch.setattr(
        "app.services.data_fabric.materialization_service.session_data_manager",
        backend,
    )
    return backend


def _sha(features: list[dict]) -> str:
    return hashlib.sha256(
        json.dumps(features, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _assert_fetch_evidence(
    result,
    expected_features: list[dict],
    source_type: str,
    expected_bbox: list[float],
) -> None:
    evidence = result.metadata["query_evidence"]
    assert evidence["capability_snapshot"]["source_type"] == source_type
    assert evidence["response_bytes"] > 0
    assert evidence["rows_fetched"] == len(expected_features)
    assert evidence["rows_returned"] == len(expected_features)
    assert evidence["content_sha256"] == _sha(expected_features)
    assert evidence["fetched_bbox"] == pytest.approx(expected_bbox)


@pytest.mark.asyncio
async def test_wfs_fetch_contract_materialization_chain(patched_safe_sessions):
    from app.services.data_fabric.adapters.wfs_adapter import WFSAdapter

    features = [_feature("1"), _feature("2", x=116.5, y=40.0)]
    server = FakeSourceServer()
    server.add_wfs(features=features)
    patched_safe_sessions(server)
    adapter = WFSAdapter(ConnectionProfile(
        id="wp04-wfs", source_type="wfs",
        endpoint_url=server.base_url + "/wfs", name="wp04 wfs",
    ))

    assert adapter.probe() is True
    result = adapter.query("ads:parcels", QuerySpec(limit=10))
    _assert_fetch_evidence(result, features, "wfs", [116.4, 39.9, 116.5, 40.0])

    session_id = "wp04-wfs-materialization"
    materialized = await materialization_service.materialize(
        "ads:parcels", result, session_id=session_id,
    )
    assert materialized["success"] is True
    assert materialized["content_sha256"] == _sha(features)

    stored = await session_data_manager.get(session_id, materialized["ref_id"])
    assert stored is not None
    assert len(stored["features"]) == len(features)
    assert _sha(stored["features"]) == _sha(features)
    assert stored["properties"]["query_evidence"]["content_sha256"] == _sha(features)


@pytest.mark.asyncio
async def test_stac_fetch_contract_materialization_chain(patched_safe_sessions):
    from app.services.data_fabric.adapters.stac_adapter import STACAdapter

    item_ids = ("scene-001", "scene-002")
    expected = stac_search_doc(item_ids)["features"]
    server = FakeSourceServer()
    server.add_stac(item_ids=item_ids)
    patched_safe_sessions(server)
    adapter = STACAdapter(ConnectionProfile(
        id="wp04-stac", source_type="stac",
        endpoint_url=server.base_url + "/stac", name="wp04 stac",
    ))

    assert adapter.probe() is True
    result = adapter.query("scene-001", QuerySpec(limit=10))
    evidence = result.metadata["query_evidence"]
    assert evidence["capability_snapshot"]["source_type"] == "stac"
    assert evidence["response_bytes"] > 0
    assert evidence["rows_fetched"] == len(expected)
    assert evidence["rows_returned"] == len(expected)
    assert evidence["content_sha256"] == _sha(expected)
    assert evidence["fetched_bbox"] == pytest.approx([100.0, 20.0, 130.0, 50.0])

    session_id = "wp04-stac-materialization"
    materialized = await materialization_service.materialize(
        "scene-001", result, session_id=session_id,
    )
    assert materialized["success"] is True
    assert materialized["content_sha256"] == _sha(expected)

    stored = await session_data_manager.get(session_id, materialized["ref_id"])
    assert stored is not None
    assert len(stored["features"]) == len(expected)
    assert _sha(stored["features"]) == _sha(expected)
    assert stored["properties"]["query_evidence"]["content_sha256"] == _sha(expected)


@pytest.mark.asyncio
async def test_wfs_multi_page_materialization_is_complete(
    patched_safe_sessions, pagination_store,
):
    from app.services.data_fabric.adapters.wfs_adapter import WFSAdapter

    features = [_feature(str(i), x=116.4 + i * 0.01, y=39.9) for i in range(5)]
    server = FakeSourceServer()
    server.add_wfs(features=features)
    patched_safe_sessions(server)
    adapter = WFSAdapter(ConnectionProfile(
        id="wp07-wfs-pages", source_type="wfs",
        endpoint_url=server.base_url + "/wfs", name="wp07 wfs pages",
    ))

    result = await materialization_service.materialize_dataset(
        adapter, "ads:parcels", QuerySpec(limit=2, max_pages=10),
        session_id="wp07-wfs-pages",
        task_supply_dedup_key="wp07-wfs-pages",
    )

    assert result["success"] is True
    assert result["feature_count"] == 5
    assert result["truncated"] is False
    assert result["verification"]["ok"] is True
    evidence = result["query_evidence"]
    assert evidence["pages_read"] == 3
    assert evidence["pagination_strategy"] == "offset"
    assert evidence["pagination_complete"] is True
    assert evidence["rows_fetched"] == 5
    assert evidence["dataset_version"]["revision_strength"] == "weak"
    get_feature_urls = [url for url in server.requested_urls if "REQUEST=GetFeature" in url]
    assert len(get_feature_urls) == 3
    assert "STARTINDEX=2" in get_feature_urls[1]
    assert "STARTINDEX=4" in get_feature_urls[2]
    stored = await pagination_store.get("wp07-wfs-pages", result["ref_id"])
    assert [item["id"] for item in stored["features"]] == [str(i) for i in range(5)]


@pytest.mark.asyncio
async def test_wfs10_expanded_request_stops_before_row_budget_overfetch(
    patched_safe_sessions, pagination_store,
):
    from app.services.data_fabric.adapters.wfs_adapter import WFSAdapter

    features = [_feature(str(i), x=116.4 + i * 0.01, y=39.9) for i in range(6)]
    server = FakeSourceServer()
    server.add_wfs(features=features)
    patched_safe_sessions(server)
    adapter = WFSAdapter(ConnectionProfile(
        id="wp07-wfs10-pages", source_type="wfs",
        endpoint_url=server.base_url + "/wfs", name="wp07 wfs10 pages",
    ))
    assert adapter.probe() is True
    adapter.version = "1.0.0"

    result = await materialization_service.materialize_dataset(
        adapter, "ads:parcels", QuerySpec(limit=2, max_rows=3),
        session_id="wp07-wfs10-pages",
        task_supply_dedup_key="wp07-wfs10-pages",
    )

    assert result["success"] is True
    assert result["feature_count"] == 2
    assert result["truncated"] is True
    assert result["query_evidence"]["pagination_stop_reason"] == "row_budget"
    get_feature_urls = [url for url in server.requested_urls if "REQUEST=GetFeature" in url]
    assert len(get_feature_urls) == 1
    assert "COUNT=2" in get_feature_urls[0]


@pytest.mark.asyncio
async def test_stac_multi_page_cursor_materialization_is_complete(
    patched_safe_sessions, pagination_store,
):
    from app.services.data_fabric.adapters.stac_adapter import STACAdapter

    item_ids = tuple(f"scene-{i:03d}" for i in range(5))
    expected = stac_search_doc(item_ids)["features"]
    server = FakeSourceServer()
    server.add_stac(item_ids=item_ids)
    patched_safe_sessions(server)
    adapter = STACAdapter(ConnectionProfile(
        id="wp07-stac-pages", source_type="stac",
        endpoint_url=server.base_url + "/stac", name="wp07 stac pages",
    ))

    result = await materialization_service.materialize_dataset(
        adapter, "scene-000", QuerySpec(limit=2, max_pages=10),
        session_id="wp07-stac-pages",
        task_supply_dedup_key="wp07-stac-pages",
    )

    assert result["success"] is True
    assert result["feature_count"] == 5
    assert result["truncated"] is False
    assert result["verification"]["ok"] is True
    evidence = result["query_evidence"]
    assert evidence["pages_read"] == 3
    assert evidence["pagination_strategy"] == "cursor"
    assert evidence["pagination_complete"] is True
    assert evidence["rows_fetched"] == 5
    assert evidence["dataset_version"]["revision_strength"] == "weak"
    search_urls = [url for url in server.requested_urls if url.endswith("/stac/search")]
    assert len(search_urls) == 3
    stored = await pagination_store.get("wp07-stac-pages", result["ref_id"])
    assert [item["id"] for item in stored["features"]] == list(item_ids)
    assert _sha(stored["features"]) == _sha(expected)


@pytest.mark.asyncio
async def test_manager_catalog_item_uses_same_multi_page_materialization_chain(
    patched_safe_sessions, pagination_store,
):
    from app.core.database import SessionLocal
    from app.models.data_fabric import (
        CatalogItemModel,
        DataSourceModel,
        MaterializationModel,
    )
    from app.services.data_fabric.manager import DataFabricManager

    features = [_feature(str(i), x=116.4 + i * 0.01, y=39.9) for i in range(5)]
    server = FakeSourceServer()
    server.add_wfs(features=features)
    patched_safe_sessions(server)
    source_id = "wp07-manager-source"
    item_id = "wp07-manager-item"
    session_id = "wp07-manager-session"

    with SessionLocal() as db:
        db.query(MaterializationModel).filter_by(dataset_id=item_id).delete()
        db.query(CatalogItemModel).filter_by(id=item_id).delete()
        db.query(DataSourceModel).filter_by(id=source_id).delete()
        db.add(DataSourceModel(
            id=source_id,
            org_id=None,
            owner_id="wp07-owner",
            name="wp07 manager source",
            source_type="wfs",
            endpoint_url=server.base_url + "/wfs",
            connection_profile={},
            capabilities_json=[],
        ))
        db.add(CatalogItemModel(
            id=item_id,
            source_id=source_id,
            name="ads:parcels",
            title="wp07 parcels",
            geometry_type="Point",
            feature_type="vector",
            crs="EPSG:4326",
            bbox_json=None,
            tags_json=[],
            descriptor_json={},
            meta_profile_json={},
            fingerprint="fp-wp07-manager",
            availability="available",
        ))
        db.commit()

        try:
            result = await DataFabricManager.materialize_catalog_item(
                db=db,
                session_id=session_id,
                item_id=item_id,
                query_spec=QuerySpec(limit=2, max_pages=10),
                task_supply_dedup_key="wp07-manager-key",
            )
            assert result["success"] is True
            assert result["feature_count"] == 5
            assert result["truncated"] is False
            assert result["query_evidence"]["pages_read"] == 3
            assert result["verification"]["ok"] is True
            audit = db.query(MaterializationModel).filter_by(dataset_id=item_id).one()
            assert audit.record_count == 5
            assert audit.query_fingerprint == result["query_evidence"]["query_fingerprint"]
            stored = await pagination_store.get(session_id, result["ref_id"])
            assert len(stored["features"]) == 5
        finally:
            db.query(MaterializationModel).filter_by(dataset_id=item_id).delete()
            db.query(CatalogItemModel).filter_by(id=item_id).delete()
            db.query(DataSourceModel).filter_by(id=source_id).delete()
            db.commit()
