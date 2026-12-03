"""WP07 bounded pagination, checkpoint, and cancellation contracts."""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from app.schemas.data_fabric_schema import QueryResult, QuerySpec
from app.services.data_fabric.fingerprint import dataset_fingerprint_service
from app.services.data_fabric.materialization_service import materialization_service
from app.services.data_fabric.query.models import DatasetVersion, QuerySpecV2, query_fingerprint
from app.services.session_data import MemorySessionStore
from app.services.session_data_protocol import (
    get_session_store,
    set_active_session_store,
)


def _feature(index: int, *, padding: int = 0) -> dict:
    return {
        "type": "Feature",
        "id": str(index),
        "geometry": {"type": "Point", "coordinates": [100.0 + index, 20.0]},
        "properties": {"value": index, "padding": "x" * padding},
    }


def _page(features: list[dict], *, cursor: str | None = None,
          has_more: bool = False, version: str | None = None,
          response_bytes: int = 128) -> QueryResult:
    evidence = {
        "rows_fetched": len(features),
        "rows_returned": len(features),
        "response_bytes": response_bytes,
        "content_sha256": dataset_fingerprint_service.calculate_data_fingerprint(features),
        "dataset_version": (
            DatasetVersion(
                descriptor_fingerprint="descriptor-v1",
                content_hint=version,
                revision_strength="strong" if version else "weak",
            ).model_dump()
            if version else None
        ),
    }
    return QueryResult(
        dataset_id="paged",
        query_spec=QuerySpec(limit=2),
        features=features,
        total_count=len(features),
        total_matching=None,
        returned_count=len(features),
        truncated=has_more,
        has_more=has_more,
        next_cursor=cursor,
        result_mode="features",
        metadata={"query_evidence": evidence},
    )


class _PagedAdapter:
    def __init__(self, pages: list[QueryResult], *, cancel_after_first: bool = False):
        self.pages = pages
        self.calls: list[QuerySpec] = []
        self.profile = SimpleNamespace(id="wp07-paged-adapter")
        self.cancel_after_first = cancel_after_first

    def query(self, dataset_id: str, query_spec: QuerySpec) -> QueryResult:
        from app.lib.cancellation import current_token

        self.calls.append(copy.deepcopy(query_spec))
        page = self.pages[min(len(self.calls) - 1, len(self.pages) - 1)]
        if self.cancel_after_first and len(self.calls) == 1:
            token = current_token()
            if token is not None:
                token.cancel("stop between pages")
        return page


@pytest.fixture
def pagination_store(monkeypatch):
    backend = MemorySessionStore()
    previous = get_session_store()
    set_active_session_store(backend)
    monkeypatch.setattr(
        "app.services.data_fabric.materialization_service.session_data_manager",
        backend,
    )
    yield backend
    set_active_session_store(previous)


def test_query_fingerprint_includes_pagination_resource_budgets():
    base = QuerySpecV2()
    assert query_fingerprint(base) != query_fingerprint(
        base.model_copy(update={"execution": base.execution.model_copy(update={"max_pages": 1})})
    )
    assert query_fingerprint(base) != query_fingerprint(
        base.model_copy(update={"execution": base.execution.model_copy(update={"max_vertices": 1000})})
    )
    assert query_fingerprint(base) != query_fingerprint(
        base.model_copy(update={"execution": base.execution.model_copy(update={"deadline_s": 1.0})})
    )


def test_task_supply_projects_pagination_and_version_evidence():
    from app.services.data_fabric.query.normalize import normalize_query_spec
    from app.services.task_data_supply.execution import (
        _EXECUTE_MAX_ROWS,
        _fetch_evidence_from_result,
        _query_spec_from_ads,
    )

    evidence = {
        "pages_read": 3,
        "bytes_read": 4096,
        "pagination_strategy": "offset",
        "pagination_complete": False,
        "pagination_stop_reason": "row_budget",
        "version_drift_detected": False,
        "version_note": "weak version; snapshot consistency unverified",
    }
    projected = _fetch_evidence_from_result({
        "query_evidence": evidence,
        "verification": {"ok": True, "method": "session_ref_readback"},
    })
    assert projected == {
        **evidence,
        "verification": {"ok": True, "method": "session_ref_readback"},
    }

    spec = _query_spec_from_ads({"bbox": [100, 20, 101, 21]})
    normalized = normalize_query_spec(spec)
    assert normalized.page.limit == 10_000
    assert normalized.execution.max_rows == _EXECUTE_MAX_ROWS
    assert normalized.execution.max_pages == 200


@pytest.mark.asyncio
async def test_multi_page_materialization_is_complete_and_verified(pagination_store):
    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True),
        _page(features[2:], cursor=None, has_more=False),
    ])

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2, max_pages=5),
        session_id="wp07-complete",
        task_supply_dedup_key="wp07-complete-key",
    )

    assert result["success"] is True
    assert result["feature_count"] == 4
    assert result["truncated"] is False
    assert result["verification"]["ok"] is True
    evidence = result["query_evidence"]
    assert evidence["pages_read"] == 2
    assert evidence["bytes_read"] == 256
    assert evidence["pagination_complete"] is True
    assert len(adapter.calls) == 2
    assert adapter.calls[1].cursor == "next-2"
    stored = await pagination_store.get("wp07-complete", result["ref_id"])
    assert [item["id"] for item in stored["features"]] == ["0", "1", "2", "3"]


@pytest.mark.asyncio
async def test_byte_budget_stop_is_partial_and_truthful(pagination_store):
    features = [_feature(i, padding=256) for i in range(6)]
    adapter = _PagedAdapter([
        _page(features[0:2], cursor="next-2", has_more=True, response_bytes=400),
        _page(features[2:4], cursor="next-4", has_more=True, response_bytes=400),
        _page(features[4:6], cursor=None, has_more=False, response_bytes=400),
    ])

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2, max_bytes=1024),
        session_id="wp07-byte-budget",
        task_supply_dedup_key="wp07-byte-budget-key",
    )

    assert result["success"] is True
    assert result["truncated"] is True
    evidence = result["query_evidence"]
    assert evidence["pagination_complete"] is False
    assert evidence["pagination_stop_reason"] == "byte_budget"
    assert evidence["pages_read"] == 2
    assert evidence["bytes_read"] == 800
    assert len(adapter.calls) == 2
    refs = await pagination_store.list_refs("wp07-byte-budget")
    assert len(refs) == 1
    assert next(iter(refs)).startswith("ref:data-fabric-")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("spec_extra", "expected_stop", "expected_pages"),
    [
        ({"max_rows": 4}, "row_budget", 2),
        ({"max_pages": 1}, "page_budget", 1),
    ],
)
async def test_budget_stop_is_partial_and_truthful(
    pagination_store, spec_extra, expected_stop, expected_pages,
):
    features = [_feature(i) for i in range(6)]
    adapter = _PagedAdapter([
        _page(features[0:2], cursor="next-2", has_more=True),
        _page(features[2:4], cursor="next-4", has_more=True),
        _page(features[4:6], cursor=None, has_more=False),
    ])

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2, **spec_extra),
        session_id=f"wp07-budget-{expected_stop}",
        task_supply_dedup_key=f"wp07-budget-{expected_stop}",
    )

    assert result["success"] is True
    assert result["truncated"] is True
    assert result["has_more"] is True
    evidence = result["query_evidence"]
    assert evidence["pagination_complete"] is False
    assert evidence["pagination_stop_reason"] == expected_stop
    assert evidence["pages_read"] == expected_pages
    assert len(adapter.calls) == expected_pages
    refs = await pagination_store.list_refs(f"wp07-budget-{expected_stop}")
    assert len(refs) == 1
    assert next(iter(refs)).startswith("ref:data-fabric-")


@pytest.mark.asyncio
async def test_cancel_between_pages_cleans_temporary_refs(pagination_store):
    from app.lib.cancellation import CancellationToken, OperationCancelled, use_token

    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True),
        _page(features[2:], cursor=None, has_more=False),
    ], cancel_after_first=True)
    token = CancellationToken(job_id="wp07-cancel")

    with use_token(token), pytest.raises(OperationCancelled):
        await materialization_service.materialize_dataset(
            adapter, "paged", QuerySpec(limit=2),
            session_id="wp07-cancel",
            task_supply_dedup_key="wp07-cancel-key",
        )

    assert len(adapter.calls) == 1
    refs = await pagination_store.list_refs("wp07-cancel")
    assert refs == {}


@pytest.mark.asyncio
async def test_version_drift_fails_without_final_ref(pagination_store):
    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True, version="rev-1"),
        _page(features[2:], cursor=None, has_more=False, version="rev-2"),
    ])

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2),
        session_id="wp07-drift",
        task_supply_dedup_key="wp07-drift-key",
    )

    assert result["success"] is False
    assert result["ref_id"] is None
    assert result["error_type"] == "SOURCE_BAD_RESPONSE"
    assert "version changed" in result["error"]
    assert len(adapter.calls) == 2
    assert await pagination_store.list_refs("wp07-drift") == {}


@pytest.mark.asyncio
async def test_subsecond_deadline_remainder_stops_before_invalid_page_spec(
    pagination_store, monkeypatch,
):
    from types import SimpleNamespace

    clock = [0.0]
    monkeypatch.setattr(
        "app.services.data_fabric.materialization_service.time",
        SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 1000.0),
    )
    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True),
        _page(features[2:], cursor=None, has_more=False),
    ])
    original_query = adapter.query

    def slow_query(dataset_id, query_spec):
        result = original_query(dataset_id, query_spec)
        clock[0] += 0.6
        return result

    monkeypatch.setattr(adapter, "query", slow_query)
    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2, deadline_s=1.0),
        session_id="wp07-deadline",
        task_supply_dedup_key="wp07-deadline-key",
    )

    assert result["success"] is True
    assert result["feature_count"] == 2
    assert result["truncated"] is True
    assert result["query_evidence"]["pagination_stop_reason"] == "deadline"
    assert result["query_evidence"]["pages_read"] == 1
    assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_vertex_budget_stop_is_partial_and_truthful(pagination_store):
    def dense_feature(index: int) -> dict:
        return {
            "type": "Feature",
            "id": str(index),
            "geometry": {
                "type": "LineString",
                "coordinates": [[100.0 + i / 1000, 20.0] for i in range(600)],
            },
            "properties": {"value": index},
        }

    features = [dense_feature(0), dense_feature(1)]
    adapter = _PagedAdapter([
        _page(features[:1], cursor="next-2", has_more=True),
        _page(features[1:], cursor=None, has_more=False),
    ])
    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=1, max_vertices=1000),
        session_id="wp07-vertex-budget",
        task_supply_dedup_key="wp07-vertex-budget-key",
    )

    assert result["success"] is True
    assert result["feature_count"] == 1
    assert result["truncated"] is True
    assert result["query_evidence"]["pagination_stop_reason"] == "vertex_budget"
    assert result["query_evidence"]["pages_read"] == 2
    assert len(adapter.calls) == 2
    refs = await pagination_store.list_refs("wp07-vertex-budget")
    assert len(refs) == 1
    assert next(iter(refs)).startswith("ref:data-fabric-")


@pytest.mark.asyncio
async def test_wfs2_without_query_plan_still_uses_offset_pagination(pagination_store):
    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], has_more=True),
        _page(features[2:], has_more=False),
    ])
    adapter.profile.source_type = "wfs"
    adapter.version = "2.0.0"

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2),
        session_id="wp07-wfs2-fallback",
        task_supply_dedup_key="wp07-wfs2-fallback",
    )

    assert result["success"] is True
    assert result["feature_count"] == 4
    assert result["query_evidence"]["pagination_strategy"] == "offset"
    assert adapter.calls[1].offset == 2


@pytest.mark.asyncio
async def test_cleanup_does_not_delete_concurrent_run_refs(pagination_store):
    key = "shared-key"
    concurrent_ref = await pagination_store.store(
        "wp07-cleanup-race",
        {"type": "FeatureCollection", "features": [],
         "properties": {"pagination_key": key, "run_id": "other-run"}},
        prefix="fabric-page",
    )

    await materialization_service._cleanup_pagination(
        "wp07-cleanup-race", None, [], key, "current-run",
    )

    assert concurrent_ref in await pagination_store.list_refs("wp07-cleanup-race")


@pytest.mark.asyncio
async def test_asyncio_cancellation_cleans_checkpoint_and_pages(
    pagination_store, monkeypatch,
):
    import asyncio

    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True),
        _page(features[2:], cursor=None, has_more=False),
    ])
    original = materialization_service._save_pagination_checkpoint

    async def cancel_after_checkpoint(*args, **kwargs):
        await original(*args, **kwargs)
        raise asyncio.CancelledError()

    monkeypatch.setattr(
        materialization_service, "_save_pagination_checkpoint",
        cancel_after_checkpoint,
    )
    with pytest.raises(asyncio.CancelledError):
        await materialization_service.materialize_dataset(
            adapter, "paged", QuerySpec(limit=2),
            session_id="wp07-async-cancel",
            task_supply_dedup_key="wp07-async-cancel-key",
        )

    assert len(adapter.calls) == 1
    assert await pagination_store.list_refs("wp07-async-cancel") == {}


@pytest.mark.asyncio
async def test_crash_after_checkpoint_resumes_without_refetching_first_page(
    pagination_store, monkeypatch,
):
    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True),
        _page(features[2:], cursor=None, has_more=False),
    ])
    original = materialization_service._save_pagination_checkpoint
    calls = 0

    async def crash_after_checkpoint(*args, **kwargs):
        nonlocal calls
        ref = await original(*args, **kwargs)
        calls += 1
        if calls == 1:
            raise _InjectedCrash()
        return ref

    monkeypatch.setattr(
        materialization_service, "_save_pagination_checkpoint",
        crash_after_checkpoint,
    )
    with pytest.raises(_InjectedCrash):
        await materialization_service.materialize_dataset(
            adapter, "paged", QuerySpec(limit=2),
            session_id="wp07-resume",
            task_supply_dedup_key="wp07-resume-key",
        )
    assert len(adapter.calls) == 1

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2),
        session_id="wp07-resume",
        task_supply_dedup_key="wp07-resume-key",
    )

    assert result["success"] is True
    assert result["feature_count"] == 4
    assert result["query_evidence"]["pages_read"] == 2
    assert len(adapter.calls) == 2
    assert adapter.calls[1].cursor == "next-2"


@pytest.mark.asyncio
async def test_crash_after_page_store_adopts_orphan_without_refetching(
    pagination_store, monkeypatch,
):
    features = [_feature(i) for i in range(4)]
    adapter = _PagedAdapter([
        _page(features[:2], cursor="next-2", has_more=True),
        _page(features[2:], cursor=None, has_more=False),
    ])
    original = materialization_service._save_pagination_checkpoint
    calls = 0

    async def crash_before_checkpoint(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _InjectedCrash()
        return await original(*args, **kwargs)

    monkeypatch.setattr(
        materialization_service, "_save_pagination_checkpoint",
        crash_before_checkpoint,
    )
    with pytest.raises(_InjectedCrash):
        await materialization_service.materialize_dataset(
            adapter, "paged", QuerySpec(limit=2),
            session_id="wp07-orphan",
            task_supply_dedup_key="wp07-orphan-key",
        )
    assert len(adapter.calls) == 1
    assert len(await pagination_store.list_refs("wp07-orphan")) == 1

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2),
        session_id="wp07-orphan",
        task_supply_dedup_key="wp07-orphan-key",
    )

    assert result["success"] is True
    assert result["feature_count"] == 4
    assert result["query_evidence"]["pages_read"] == 2
    assert len(adapter.calls) == 2
    assert adapter.calls[1].cursor == "next-2"


class _InjectedCrash(BaseException):
    """Hard crash stand-in: bypasses ordinary Exception cleanup."""


@pytest.mark.asyncio
async def test_wfs10_expanded_offset_request_obeys_row_budget(pagination_store):
    features = [_feature(i) for i in range(6)]
    adapter = _PagedAdapter([
        _page(features[0:2], has_more=True),
        _page(features[2:4], has_more=True),
        _page(features[4:6], has_more=False),
    ])
    adapter.version = "1.0.0"

    result = await materialization_service.materialize_dataset(
        adapter, "paged", QuerySpec(limit=2, max_rows=3),
        session_id="wp07-wfs10",
        task_supply_dedup_key="wp07-wfs10-key",
    )

    assert result["success"] is True
    assert result["feature_count"] == 2
    assert result["query_evidence"]["pagination_stop_reason"] == "row_budget"
    assert len(adapter.calls) == 1
