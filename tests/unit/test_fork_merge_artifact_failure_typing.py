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


# ── ADR-0353 WP6③：整体读写失败按阶段原因码披露 ────────────────────


class _SourceLoadBoomStore(_FakeSessionStore):
    """source 账本读取抛错的 store（模拟整体读失败；钩 resolve_alias ——
    账本缺席时 _load_records 在 get 之前就返回 {}，钩不到读路径）。"""

    async def resolve_alias(self, session_id: str, ref_or_alias: str) -> str:
        if session_id == "src":
            raise OSError("disk unavailable while reading source ledger")
        return await super().resolve_alias(session_id, ref_or_alias)


class _TargetSaveBoomStore(_FakeSessionStore):
    """target 账本写入抛错的 store（模拟整体写失败；store/overwrite 双钩 ——
    新账本走 store，既有账本走 overwrite）。"""

    async def overwrite(self, session_id: str, ref_id: str, data: object,
                        *, expected_revision=None) -> bool:
        if session_id == "target":
            raise OSError("disk full while writing target ledger")
        return await super().overwrite(session_id, ref_id, data,
                                       expected_revision=expected_revision)

    async def store(self, session_id: str, data: object, prefix: str = "data") -> str:
        if session_id == "target":
            raise OSError("disk full while writing target ledger")
        return await super().store(session_id, data, prefix=prefix)


@pytest.mark.asyncio
async def test_source_load_io_failure_is_reason_coded_not_silent_empty(monkeypatch):
    """source 账本读失败 → ``artifact_merge_io_failure`` + 阶段披露，
    不再以空报告冒充「source 无产物」（ADR-0353 WP6③）。"""
    import app.services.session_data as sd_mod
    from app.services.artifact_registry import ARTIFACT_MERGE_IO_FAILURE

    store = _SourceLoadBoomStore()
    monkeypatch.setattr(sd_mod, "session_data_manager", store)
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 0
    assert _failure_codes(report) == [ARTIFACT_MERGE_IO_FAILURE]
    item = report["failures"][0]
    assert item["stage"] == "source_load"
    assert "OSError" in str(item["detail"])
    assert report["failure_counts"] == {ARTIFACT_MERGE_IO_FAILURE: 1}


@pytest.mark.asyncio
async def test_target_save_io_failure_is_reason_coded_with_stage(monkeypatch):
    """target 账本写失败 → 同款原因码、阶段 ``target_save``（非静默）。"""
    import app.services.session_data as sd_mod
    from app.services.artifact_registry import ARTIFACT_MERGE_IO_FAILURE

    store = _TargetSaveBoomStore()
    monkeypatch.setattr(sd_mod, "session_data_manager", store)
    await _register("src", "ref:geojson-io", producer_tool="tool_a")
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 0
    assert _failure_codes(report) == [ARTIFACT_MERGE_IO_FAILURE]
    assert report["failures"][0]["stage"] == "target_save"


@pytest.mark.asyncio
async def test_absent_source_ledger_stays_honest_empty_report(monkeypatch):
    """区分事实 0 与失败：成功读到的空账本（缺席）仍是干净空报告。"""
    import app.services.session_data as sd_mod

    store = _FakeSessionStore()
    monkeypatch.setattr(sd_mod, "session_data_manager", store)
    report = await merge_session_artifacts("target", "src-empty")
    assert report == {
        "merged": 0, "skipped_existing": 0, "skipped_conflicts": 0,
        "failures": [], "failure_counts": {},
    }


@pytest.mark.asyncio
async def test_generic_merge_exception_gets_its_own_reason_code(monkeypatch):
    """非 IO 的编排异常兜底用独立原因码 ``artifact_merge_failed``（review
    P1-5）：不冒充 IO 失败，on-call 分诊不被误导。"""
    import app.services.distributed_lock as dl
    from app.services.artifact_registry import ARTIFACT_MERGE_FAILED

    # 先注册（走真锁），再换上坏锁 —— 只让 merge 编排吃到非 IO 异常。
    await _register("src", "ref:geojson-generic", producer_tool="tool_a")

    def _boom_lock(session_id, *, fail_on_degraded=True):
        class _Boom:
            async def __aenter__(self):
                raise RuntimeError("lock registry corrupted")

            async def __aexit__(self, *exc):
                return False

        return _Boom()

    monkeypatch.setattr(dl, "mutation_session_lock", _boom_lock)
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 0
    codes = [str(i.get("reason_code")) for i in report["failures"]]
    assert codes == [ARTIFACT_MERGE_FAILED]
    assert report["failures"][0]["stage"] == "merge"
    assert report["failure_counts"] == {ARTIFACT_MERGE_FAILED: 1}


@pytest.mark.asyncio
async def test_lineage_diagnostic_failure_does_not_undercount_saved_merge(
    fake_store, monkeypatch,
):
    """ADR-0355 WP4：产物登记保存成功后，血缘诊断阶段抛错不得把
    ``merged`` 打回 0 —— 计数是已落账事实；诊断失败只在诊断字段以
    ``artifact_merge_diagnostic_failed`` 披露。"""
    import app.services.artifact_registry as ar

    await _register("src", "ref:geojson-diag-count", producer_tool="tool_a")

    def _boom(*args, **kwargs):
        raise RuntimeError("diagnostic index corrupted")

    # raising=False：修复前该 seam 尚不存在，红灯落在行为断言而不是
    # monkeypatch 自身；修复后生产路径必须调用它。
    monkeypatch.setattr(
        ar, "_diagnose_lineage_failures", _boom, raising=False)
    report = await merge_session_artifacts("target", "src")
    assert report["merged"] == 1
    assert report["lineage_diagnostics"] == {
        "available": False,
        "reason_code": "artifact_merge_diagnostic_failed",
    }
    assert "artifact_merge_diagnostic_failed" in _failure_codes(report)
    assert report["failure_counts"]["artifact_merge_diagnostic_failed"] == 1
    # 诊断级 failure 与条目级 failure 同构键集（artifact_id/input 显式
    # 为 None 而非缺席），机器消费方无需按 reason_code 分支键的存在性。
    diag_failures = [i for i in report["failures"]
                     if i.get("reason_code") == "artifact_merge_diagnostic_failed"]
    assert diag_failures and all(
        "artifact_id" in i and "input" in i and i["artifact_id"] is None
        for i in diag_failures)
    records = await _load_records("target", fake_store)
    assert "ref:geojson-diag-count" in records
