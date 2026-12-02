"""WP06 修复→再验证回执测试（GOAL-20261201-02 · G2）。

验收：
- 修复后同一 readiness 复评：before/after gate + digest + 残留问题；
- addressed 码消失才 resolved；unknown（证据不足）绝不 resolved；
- 预览锚 ≠ 执行输入锚 → conflict（WP10 场景 7）；
- 复评失败 → failed 回执（保留原资产，可追溯）；
- 修复产物 descriptor 铸造落库（语义身份证衔接 dispatch gate）；
- 回执有界、版本化。
"""
from __future__ import annotations

import pytest

from app.services.dataset_semantics.remediation_receipt import (
    RECEIPT_VERSION,
    STATUS_CONFLICT,
    STATUS_FAILED,
    STATUS_PARTIALLY_RESOLVED,
    STATUS_RESOLVED,
    STATUS_UNRESOLVED,
    _converge_status,
    build_remediation_receipt,
)


def _payload(*, null_value: bool, n: int = 60):
    feats = []
    for i in range(n):
        val = None if (null_value and i % 10 != 0) else i
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point",
                         "coordinates": [104.0 + i * 1e-4, 30.6]},
            "properties": {"name": f"p{i}", "value": val},
        })
    return {
        "type": "FeatureCollection",
        "features": feats,
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
    }


class TestStatusTable:
    def test_decision_table(self):
        assert _converge_status(
            before_gate="degraded", after_gate="ready",
            unresolved_codes=[]) == STATUS_RESOLVED
        assert _converge_status(
            before_gate="degraded", after_gate="unknown",
            unresolved_codes=[]) == STATUS_UNRESOLVED  # 证据不足 ≠ resolved
        assert _converge_status(
            before_gate="degraded", after_gate="blocked",
            unresolved_codes=[]) == STATUS_UNRESOLVED
        # 无正向改进证据 → unresolved（R1 修复：不再一律 partial）。
        assert _converge_status(
            before_gate="degraded", after_gate="degraded",
            unresolved_codes=[]) == STATUS_UNRESOLVED
        assert _converge_status(
            before_gate="degraded", after_gate="degraded",
            unresolved_codes=[], resolved_codes=["x"]) == STATUS_PARTIALLY_RESOLVED
        assert _converge_status(
            before_gate="degraded", after_gate="degraded",
            unresolved_codes=[], issues_improved=True) == STATUS_PARTIALLY_RESOLVED
        assert _converge_status(
            before_gate="degraded", after_gate="ready",
            unresolved_codes=["null_heavy_field"],
            resolved_codes=["other"]) == STATUS_PARTIALLY_RESOLVED


class TestResolvedPath:
    @pytest.mark.asyncio
    async def test_repair_resolves_null_heavy_field(self):
        receipt = await build_remediation_receipt(
            original_payload=_payload(null_value=True),
            repaired_payload=_payload(null_value=False),
            source_ref="ref:src-1",
            repaired_ref="ref:repaired-1",
            operations=["filter_null"],
            issue_codes=["null_heavy_field"],
            content_digest_before="a" * 64,
            content_digest_after="b" * 64,
        )
        assert receipt.status == STATUS_RESOLVED
        assert receipt.before_gate == "degraded"
        assert receipt.after_gate == "ready"
        assert "null_heavy_field" in receipt.resolved_codes
        assert not receipt.unresolved_codes
        assert receipt.before_issues_total > receipt.after_issues_total
        d = receipt.to_bounded_dict()
        assert d["version"] == RECEIPT_VERSION
        assert d["status"] == STATUS_RESOLVED
        assert d["evidence_tier"] == "bounded_sample"

    @pytest.mark.asyncio
    async def test_unaddressed_residual_degrades_to_partial(self):
        # 修复后仍有无关残留（这里用空几何注入）→ 不应宣称 resolved。
        repaired = _payload(null_value=False)
        repaired["features"][0]["geometry"] = None
        receipt = await build_remediation_receipt(
            original_payload=_payload(null_value=True),
            repaired_payload=repaired,
            issue_codes=["null_heavy_field"],
        )
        assert "null_heavy_field" in receipt.resolved_codes
        assert receipt.after_gate in ("degraded", "blocked")
        assert receipt.status in (STATUS_PARTIALLY_RESOLVED, STATUS_UNRESOLVED)


class TestConflictAndFailure:
    @pytest.mark.asyncio
    async def test_preview_anchor_mismatch_conflicts(self):
        receipt = await build_remediation_receipt(
            original_payload=_payload(null_value=True),
            repaired_payload=_payload(null_value=False),
            content_digest_before="c" * 64,
            expected_content_digest="d" * 64,
        )
        assert receipt.status == STATUS_CONFLICT
        assert receipt.conflict_reason
        # 冲突路径不跑复评（廉价失败）。
        assert receipt.before_gate == ""

    @pytest.mark.asyncio
    async def test_recheck_failure_is_failed_receipt(self):
        receipt = await build_remediation_receipt(
            original_payload="not-a-dict",
            repaired_payload=_payload(null_value=False),
        )
        assert receipt.status == STATUS_FAILED
        assert receipt.recheck_error


class TestDescriptorMinting:
    @pytest.mark.asyncio
    async def test_repaired_descriptor_minted_and_stored(
            self, tmp_path, monkeypatch):
        import app.services.dataset_semantics.store as store_mod
        from app.services.dataset_semantics.store import (
            DatasetSemanticStore,
            reset_dataset_semantic_store,
        )

        store = DatasetSemanticStore(base_dir=tmp_path)
        monkeypatch.setattr(store_mod, "_store", store)
        try:
            receipt = await build_remediation_receipt(
                original_payload=_payload(null_value=True),
                repaired_payload=_payload(null_value=False),
                source_ref="ref:src-1",
                repaired_ref="ref:repaired-1",
                operations=["filter_null"],
                issue_codes=["null_heavy_field"],
                session_id="sess-wp06",
                crs="EPSG:4326",
            )
            assert receipt.status == STATUS_RESOLVED
            assert receipt.descriptor_minted
            assert receipt.repaired_descriptor_fingerprint.startswith("dsd-v1:")
            rec = await store.get("sess-wp06", "ref:repaired-1")
            assert rec.ok
            assert (rec.descriptor.descriptor_fingerprint
                    == receipt.repaired_descriptor_fingerprint)
        finally:
            reset_dataset_semantic_store()

    @pytest.mark.asyncio
    async def test_mint_failure_does_not_fail_receipt(
            self, tmp_path, monkeypatch):
        import app.services.dataset_semantics.store as store_mod
        from app.services.dataset_semantics.store import (
            DatasetSemanticStore,
            reset_dataset_semantic_store,
        )

        class _BrokenStore(DatasetSemanticStore):
            async def put(self, session_id, dataset_key, descriptor):
                raise RuntimeError("store down")

        monkeypatch.setattr(store_mod, "_store", _BrokenStore(base_dir=tmp_path))
        try:
            receipt = await build_remediation_receipt(
                original_payload=_payload(null_value=True),
                repaired_payload=_payload(null_value=False),
                source_ref="ref:src-1",
                repaired_ref="ref:repaired-1",
                issue_codes=["null_heavy_field"],
                session_id="sess-wp06",
            )
            assert receipt.status == STATUS_RESOLVED  # 主裁决不受铸造失败影响
            assert not receipt.descriptor_minted
            assert receipt.descriptor_error
        finally:
            reset_dataset_semantic_store()


class TestReceiptHonestyFields:
    @pytest.mark.asyncio
    async def test_plan_id_and_truncated_codes(self):
        codes = [f"code_{i}" for i in range(20)]
        receipt = await build_remediation_receipt(
            original_payload=_payload(null_value=True),
            repaired_payload=_payload(null_value=False),
            operations=["filter_null"],
            issue_codes=codes,
            plan_id="plan-abc",
        )
        d = receipt.to_bounded_dict()
        assert d["plan_id"] == "plan-abc"
        assert d["codes_truncated"] is True
        assert len(d["addressed_codes"]) == 16
        # 收敛用全集：未列出的 addressed 码同样参与 resolved 判定。
        assert set(receipt.resolved_codes) == set(codes)

    @pytest.mark.asyncio
    async def test_no_improvement_is_unresolved(self):
        # 修复前后完全一致（无 addressed、无改进）→ unresolved。
        receipt = await build_remediation_receipt(
            original_payload=_payload(null_value=True),
            repaired_payload=_payload(null_value=True),
            operations=["make_valid"],
        )
        assert receipt.status == STATUS_UNRESOLVED

    @pytest.mark.asyncio
    async def test_descriptor_stored_flag(self, tmp_path, monkeypatch):
        import app.services.dataset_semantics.store as store_mod
        from app.services.dataset_semantics.store import (
            DatasetSemanticStore,
            reset_dataset_semantic_store,
        )

        store = DatasetSemanticStore(base_dir=tmp_path)
        monkeypatch.setattr(store_mod, "_store", store)
        try:
            receipt = await build_remediation_receipt(
                original_payload=_payload(null_value=True),
                repaired_payload=_payload(null_value=False),
                issue_codes=["null_heavy_field"],
                session_id="sess-wp06",
                repaired_ref="ref:repaired-1",
            )
            assert receipt.descriptor_minted is True
            assert receipt.descriptor_stored is True
        finally:
            reset_dataset_semantic_store()
