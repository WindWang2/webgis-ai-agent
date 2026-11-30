"""批次汇总投影单测（WP3a）。

诚实语义：成功分母只计 succeeded；失败/取消/跳过不填 0；跨 child 求和
仅在 region_disjoint=True 且全部成功 child 有度量时给出；度量缺失 =
typed 原因（not_comparable），绝不静默 0。
"""
from __future__ import annotations

import asyncio

import pytest


def _receipt(key: str, status: str = "succeeded", *, labels=None,
             output_refs=None, input_map=None, session="cs") -> dict:
    return {
        "child_key": key, "attempt": 1, "status": status,
        "error_code": "" if status == "succeeded" else "NODE_FAILED",
        "error_detail": "", "labels": labels or {}, "child_session": session,
        "param_values": {}, "input_map": input_map or {},
        "output_refs": output_refs or {}, "output_refs_truncated": 0,
        "reuse_nodes": 0, "instance_id": f"wi-{key}", "duration_ms": 5,
    }


def _manifest(**over) -> dict:
    base = {
        "manifest_version": 1, "plan_fingerprint": "f" * 32,
        "package": {"package_id": "u", "version": "1", "fingerprint": "p"},
        "model_slug": "m", "project_id": "proj",
        "source_session_id": "src-sess",
        "failure_policy": "continue_independent",
        "max_concurrency": 2, "deadline_per_child_s": 60,
        "summary_fields": [], "region_disjoint": False,
        "owner_scope": "u:abc",
        "children": [],
    }
    base.update(over)
    return base


class TestMetricExtraction:
    def test_row_count_from_feature_collection(self) -> None:
        from app.services.batch_production.summary import extract_metric
        from app.services.session_data import session_data_manager

        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None, "properties": {}}
            for _ in range(7)]}
        ref = asyncio.run(session_data_manager.store("cs1", fc))
        value, reason = asyncio.run(extract_metric(
            "row_count", {"out": ref}, {}, "cs1", node_id="out"))
        assert value == 7 and reason == ""

    def test_scalar_property_from_single_object(self) -> None:
        from app.services.batch_production.summary import extract_metric
        from app.services.session_data import session_data_manager

        ref = asyncio.run(session_data_manager.store(
            "cs2", {"total": 12, "unit_note": "schools"}))
        value, reason = asyncio.run(extract_metric(
            "total", {"out": ref}, {}, "cs2", node_id="out"))
        assert value == 12 and reason == ""

    def test_property_from_single_feature(self) -> None:
        from app.services.batch_production.summary import extract_metric
        from app.services.session_data import session_data_manager

        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None,
             "properties": {"area_km2": 61.5}}]}
        ref = asyncio.run(session_data_manager.store("cs3", fc))
        value, reason = asyncio.run(extract_metric(
            "area_km2", {"in": ref}, {}, "cs3", node_id="in"))
        assert value == pytest.approx(61.5) and reason == ""

    def test_missing_payload_typed_reason(self) -> None:
        from app.services.batch_production.summary import extract_metric

        value, reason = asyncio.run(extract_metric(
            "total", {"out": "ref:missing"}, {}, "csX", node_id="out"))
        assert value is None
        assert reason == "output_unreadable"

    def test_multifeature_named_field_not_scalar(self) -> None:
        from app.services.batch_production.summary import extract_metric
        from app.services.session_data import session_data_manager

        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None,
             "properties": {"cnt": i}} for i in range(3)]}
        ref = asyncio.run(session_data_manager.store("cs4", fc))
        value, reason = asyncio.run(extract_metric(
            "cnt", {"out": ref}, {}, "cs4", node_id="out"))
        assert value is None
        assert reason == "output_not_scalar"


class TestBuildSummary:
    def test_rows_sorted_and_denominator_honest(self) -> None:
        from app.services.batch_production.summary import build_summary

        receipts = [
            _receipt("b", labels={"region": "B"}),
            _receipt("a", "failed", labels={"region": "A"}),
            _receipt("c", "skipped", labels={"region": "C"}),
            _receipt("d", "cancelled", labels={"region": "D"}),
        ]
        out = asyncio.run(build_summary(_manifest(), receipts))
        assert [r["child_key"] for r in out["rows"]] == ["a", "b", "c", "d"]
        assert out["counts"]["succeeded"] == 1
        assert out["counts"]["failed"] == 1
        # 未声明 summary_fields → 无度量无求和（reason 为空 = 无可比项）
        assert out["totals"] == {}
        assert out["totals_reason"] == ""

    def test_totals_only_when_disjoint_and_complete(self) -> None:
        from app.services.batch_production.summary import build_summary

        fields = [{"node_id": "out", "field": "row_count", "unit": "count"}]
        from app.services.session_data import session_data_manager

        refs = {}
        for tag, n in (("a", 3), ("b", 4)):
            fc = {"type": "FeatureCollection", "features": [
                {"type": "Feature", "geometry": None, "properties": {}}
                for _ in range(n)]}
            refs[tag] = asyncio.run(session_data_manager.store(
                f"cs-{tag}", fc))
        receipts = [
            _receipt("a", labels={"region": "A"},
                     output_refs={"out": refs["a"]}, session="cs-a"),
            _receipt("b", labels={"region": "B"},
                     output_refs={"out": refs["b"]}, session="cs-b"),
        ]

        # region_disjoint=False → 拒绝求和
        out = asyncio.run(build_summary(_manifest(summary_fields=fields), receipts))
        assert out["totals"] == {}
        assert out["totals_reason"] == "region_disjoint_false"

        # disjoint + 全成功 + 度量齐全 → 求和 7
        out2 = asyncio.run(build_summary(
            _manifest(summary_fields=fields, region_disjoint=True), receipts))
        assert out2["totals"]["row_count"]["sum"] == 7
        assert out2["totals"]["row_count"]["unit"] == "count"
        assert out2["totals"]["row_count"]["children_counted"] == 2
        # 逐 child 值在 rows[].metrics（扁平；持久深度预算内）
        got = {r["child_key"]: r["metrics"]["row_count"]
               for r in out2["rows"]}
        assert got == {"a": 3.0, "b": 4.0}
        assert out2["totals_reason"] == ""

    def test_partial_success_blocks_totals(self) -> None:
        from app.services.batch_production.summary import build_summary

        fields = [{"node_id": "out", "field": "row_count", "unit": "count"}]
        from app.services.session_data import session_data_manager

        fc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None, "properties": {}}]}
        ref_a = asyncio.run(session_data_manager.store("cs-a", fc))
        receipts = [
            _receipt("a", labels={"region": "A"},
                     output_refs={"out": ref_a}, session="cs-a"),
            _receipt("b", "failed", labels={"region": "B"},
                     output_refs={"out": "ref:missing"}, session="cs-b"),
        ]
        out = asyncio.run(build_summary(
            _manifest(summary_fields=fields, region_disjoint=True), receipts))
        assert out["totals"] == {}
        assert out["totals_reason"] == "children_not_all_measured"

    def test_metric_missing_is_not_zero(self) -> None:
        from app.services.batch_production.summary import build_summary

        fields = [{"node_id": "out", "field": "row_count", "unit": "count"}]
        receipts = [
            _receipt("a", labels={"region": "A"},
                     output_refs={"out": "ref:missing"}),
        ]
        out = asyncio.run(build_summary(
            _manifest(summary_fields=fields, region_disjoint=True), receipts))
        row = out["rows"][0]
        assert row["metrics"]["row_count"] is None
        assert row["metric_reasons"]["row_count"] == "output_unreadable"
