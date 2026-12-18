"""fork-merge 产物血缘重建失败的独立分型（ADR-0351 WP4）。

三类失败逐件披露、互不混入决策条目失败：
``source_artifact_missing``（血缘输入在来源与目标账本都不存在）、
``target_registration_conflict``（同 id 目标登记与来源不一致）、
``lineage_edge_duplicate``（来源登记的血缘边重复）。
"""
from __future__ import annotations

import uuid

import pytest

from app.services.artifact_registry import (
    ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE,
    ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING,
    ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT,
    _load_records,
    merge_session_artifacts,
    register_artifact,
)


class _FakeSessionStore:
    def __init__(self) -> None:
        self._store: dict[str, dict[str, object]] = {}
        self._aliases: dict[str, dict[str, str]] = {}

    async def resolve_alias(self, session_id: str, ref_or_alias: str) -> str:
        return self._aliases.get(session_id, {}).get(ref_or_alias, ref_or_alias)

    async def store(self, session_id: str, data: object, prefix: str = "data") -> str:
        ref = f"ref:{prefix}-{uuid.uuid4().hex[:16]}"
        self._store.setdefault(session_id, {})[ref] = data
        return ref

    async def overwrite(self, session_id: str, ref_id: str, data: object,
                        *, expected_revision=None) -> bool:
        if ref_id in self._store.get(session_id, {}):
            self._store[session_id][ref_id] = data
            return True
        return False

    async def set_alias(self, session_id: str, ref_id: str, alias: str) -> None:
        self._aliases.setdefault(session_id, {})[alias] = ref_id

    async def delete_ref(self, session_id: str, ref_id: str) -> bool:
        existed = ref_id in self._store.get(session_id, {})
        self._store.get(session_id, {}).pop(ref_id, None)
        aliases = self._aliases.get(session_id, {})
        for alias in [a for a, r in aliases.items() if r == ref_id]:
            aliases.pop(alias)
        return existed

    async def get(self, session_id: str, ref_id_or_alias: str) -> object:
        ref = await self.resolve_alias(session_id, ref_id_or_alias)
        return self._store.get(session_id, {}).get(ref)


@pytest.fixture
def fake_store(monkeypatch):
    store = _FakeSessionStore()
    import app.services.session_data as sd

    monkeypatch.setattr(sd, "session_data_manager", store)
    return store


async def _register(session_id: str, ref: str, **kw) -> None:
    await register_artifact(session_id, artifact_id=ref, **kw)


def _failure_codes(report: dict) -> list[str]:
    return [str(item.get("reason_code") or "")
            for item in report.get("failures") or []]


@pytest.mark.asyncio
async def test_identical_existing_target_is_idempotent_skip_not_failure(fake_store):
    await _register("src", "ref:geojson-same", producer_tool="tool_a")
    first = await merge_session_artifacts("target", "src")
    assert first["merged"] == 1
    second = await merge_session_artifacts("target", "src")
    assert second["merged"] == 0
    assert second["skipped_existing"] == 1
    assert second["failures"] == []


@pytest.mark.asyncio
async def test_conflicting_target_registration_is_typed_and_target_wins(fake_store):
    await _register("target", "ref:geojson-conflict", producer_tool="target_tool")
    await _register("src", "ref:geojson-conflict", producer_tool="source_tool")
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 0
    assert report["skipped_existing"] == 0
    assert report["skipped_conflicts"] == 1
    assert _failure_codes(report) == [ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT]
    item = report["failures"][0]
    assert item["artifact_id"] == "ref:geojson-conflict"
    records = await _load_records("target", fake_store)
    assert records["ref:geojson-conflict"].producer_tool == "target_tool"


@pytest.mark.asyncio
async def test_missing_lineage_input_is_typed_without_blocking_registration(fake_store):
    await _register(
        "src", "ref:heatmap-child", artifact_type="density_surface",
        inputs=["ref:geojson-absent"])
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 1
    assert _failure_codes(report) == [ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING]
    item = report["failures"][0]
    assert item["artifact_id"] == "ref:heatmap-child"
    assert item["input"] == "ref:geojson-absent"
    records = await _load_records("target", fake_store)
    assert records["ref:heatmap-child"].inputs == ["ref:geojson-absent"]


@pytest.mark.asyncio
async def test_duplicate_lineage_edge_is_typed_separately(fake_store):
    await _register("src", "ref:geojson-base")
    await _register(
        "src", "ref:heatmap-child",
        inputs=["ref:geojson-base", "ref:geojson-base"])
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 2
    assert _failure_codes(report) == [ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE]
    item = report["failures"][0]
    assert item["artifact_id"] == "ref:heatmap-child"
    assert item["input"] == "ref:geojson-base"


@pytest.mark.asyncio
async def test_input_registered_later_in_source_is_not_false_missing(fake_store):
    await _register("src", "ref:heatmap-child", inputs=["ref:geojson-late-base"])
    await _register("src", "ref:geojson-late-base")
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 2
    assert report["failures"] == []


@pytest.mark.asyncio
async def test_input_already_registered_in_target_satisfies_lineage(fake_store):
    await _register("target", "ref:geojson-base")
    await _register("src", "ref:heatmap-child", inputs=["ref:geojson-base"])
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 1
    assert report["failures"] == []


@pytest.mark.asyncio
async def test_multiple_failure_kinds_are_itemized_and_counted(fake_store):
    await _register("target", "ref:conflict", producer_tool="target_tool")
    await _register("src", "ref:conflict", producer_tool="source_tool")
    await _register("src", "ref:missing-child", inputs=["ref:missing-input"])
    await _register("src", "ref:base")
    await _register("src", "ref:dup-child", inputs=["ref:base", "ref:base"])
    report = await merge_session_artifacts("target", "src")
    codes = sorted(_failure_codes(report))
    assert codes == sorted([
        ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT,
        ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING,
        ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE,
    ])
    assert report["failure_counts"] == {
        ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT: 1,
        ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING: 1,
        ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE: 1,
    }
    assert len(report["failures"]) == 3


@pytest.mark.asyncio
async def test_conflict_repeats_as_disclosure_not_silent_skip(fake_store):
    await _register("target", "ref:geojson-conflict", producer_tool="target_tool")
    await _register("src", "ref:geojson-conflict", producer_tool="source_tool")
    first = await merge_session_artifacts("target", "src")
    second = await merge_session_artifacts("target", "src")
    assert _failure_codes(first) == [ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT]
    assert _failure_codes(second) == [ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT]
