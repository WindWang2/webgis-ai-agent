"""remediation_planning.v1 —— 验收 finding → 修复候选的红测（GOAL-20261129-04 WP1）。

红测先行契约：

- D4 映射表逐类落地：每类 finding 产出正确 kind / capability_ref；
- executable 只引用 KNOWN_CAPABILITIES 词表（提不出无效工具）；
- 过期证据（item.stale / report.stale）绝不编译可执行候选；
- 数据口径归用户（needs_user_data），固有格式限制给替代格式；
- user-wins 锁裁决（locked layer/component → skipped）；
- 去重、排序、有界（MAX_CANDIDATES）与 deterministic plan_fingerprint。
"""
from __future__ import annotations

import copy

from app.lib.cartography.remediation_planning import (
    CAP_EXPORT_VERIFY,
    CAP_NONE,
    CAP_PATCH_COMPONENT,
    CAP_REOBSERVE,
    CAP_RUNTIME_REPAIR,
    KIND_ACCEPT_LIMITATION,
    KIND_COMPONENT_PLACEMENT,
    KIND_COMPONENT_UPSERT,
    KIND_EXPORT_VERIFY,
    KIND_NEEDS_OBSERVATION,
    KIND_NEEDS_USER_DATA,
    KIND_RUNTIME_RESTORE,
    KNOWN_CAPABILITIES,
    build_remediation_plan,
)


def _item(id_, check, status, *, reason="", scope=None, stale=False,
          stale_reason="", severity="warning", repairability="none",
          suggested=""):
    item = {
        "id": id_, "check": check, "layer": "content", "scope": scope or {},
        "status": status, "evidence_class": "deterministic", "evidence": [],
        "stale": stale, "repairability": repairability, "severity": severity,
    }
    if reason:
        item["reason_code"] = reason
    if stale_reason:
        item["stale_reason"] = stale_reason
    if suggested:
        item["suggested_action"] = suggested
    return item


def _report(items, *, revision=7, fingerprint="carto-sha256:" + "a" * 64,
            stale=False, stale_reason=""):
    return {
        "report": {
            "schema_version": "cartography_acceptance.v1",
            "session_id": "sess-1",
            "mapspec_revision": revision,
            "mapspec_fingerprint": fingerprint,
            "frame_id": "",
            "stale": stale,
            **({"stale_reason": stale_reason} if stale_reason else {}),
            "summary": {},
            "generated_from": {},
            "items": items,
        },
    }


class TestMappingTable:
    def test_visibility_divergence_maps_to_runtime_restore(self):
        plan = build_remediation_plan(_report([
            _item("content:layer_visible:l1", "content_layer_visible",
                  "degraded", reason="visibility_diverged",
                  scope={"layer_id": "l1"},
                  repairability="auto_safe",
                  suggested="restore_desired_visibility_or_reapply_style"),
        ]))
        assert plan["summary"]["candidate_total"] == 1
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_RUNTIME_RESTORE
        assert cand["capability_ref"] == CAP_RUNTIME_REPAIR
        assert cand["executable"] is True
        assert cand["requires_user"] is False
        assert cand["params"] == {"layer_id": "l1"}

    def test_asset_failure_is_not_executable(self):
        plan = build_remediation_plan(_report([
            _item("content:layer_visible:l2", "content_layer_visible",
                  "degraded", reason="tile_load_failed",
                  scope={"layer_id": "l2"}),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_NEEDS_OBSERVATION
        assert cand["executable"] is False
        assert cand["requires_user"] is True
        assert cand["unsupported_reason"] == "asset_or_data_availability"

    def test_empty_data_is_user_decision(self):
        plan = build_remediation_plan(_report([
            _item("content:data_present:l3", "content_data_present",
                  "blocking", reason="empty_layer_data",
                  scope={"layer_id": "l3"}, severity="error"),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_NEEDS_USER_DATA
        assert cand["capability_ref"] == CAP_NONE
        assert cand["executable"] is False
        assert cand["requires_user"] is True

    def test_layout_conflict_maps_to_component_placement(self):
        plan = build_remediation_plan(_report([
            _item("layout:component:legend", "layout_component_present",
                  "blocking", reason="layout_conflict",
                  scope={"component_id": "legend"}, severity="error"),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_COMPONENT_PLACEMENT
        assert cand["capability_ref"] == CAP_PATCH_COMPONENT
        assert cand["executable"] is True
        assert cand["requires_user"] is True

    def test_missing_required_component_maps_to_upsert(self):
        plan = build_remediation_plan(_report([
            _item("layout:required_component:legend",
                  "layout_required_component_present", "blocking",
                  reason="thematic_legend_missing",
                  scope={"component_id": "legend"}, severity="error"),
            _item("layout:required_component:title",
                  "layout_required_component_present", "degraded",
                  reason="export_component_missing",
                  scope={"component_id": "title"}),
        ]))
        kinds = [c["kind"] for c in plan["candidates"]]
        assert kinds == [KIND_COMPONENT_UPSERT, KIND_COMPONENT_UPSERT]
        assert all(c["capability_ref"] == CAP_PATCH_COMPONENT
                   for c in plan["candidates"])
        # blocking（legend）排在 degraded（title）前
        assert plan["candidates"][0]["params"]["component_type"] == "legend"

    def test_component_mount_gap_needs_reobservation(self):
        plan = build_remediation_plan(_report([
            _item("layout:component:c1", "layout_component_present",
                  "degraded", reason="component_not_mounted",
                  scope={"component_id": "c1"}),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_NEEDS_OBSERVATION
        assert cand["executable"] is False

    def test_artifact_not_verified_maps_to_export_verify(self):
        plan = build_remediation_plan(_report([
            _item("format:vector_pdf:default", "format_deliverable_vector_pdf",
                  "degraded", reason="artifact_not_verified",
                  scope={"format": "vector_pdf"}),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_EXPORT_VERIFY
        assert cand["capability_ref"] == CAP_EXPORT_VERIFY
        assert cand["executable"] is True
        assert cand["params"] == {"format": "vector_pdf"}

    def test_failed_verification_requires_user(self):
        plan = build_remediation_plan(_report([
            _item("format:png:default", "format_deliverable_canvas_png",
                  "blocking", reason="artifact_verification_failed",
                  scope={"format": "canvas_png"}, severity="error"),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_EXPORT_VERIFY
        assert cand["requires_user"] is True

    def test_inherent_limitation_suggests_alt_format(self):
        plan = build_remediation_plan(_report([
            _item("format:browser_svg:default", "format_deliverable_browser_svg",
                  "degraded", reason="canvas_svg_not_vector",
                  scope={"format": "browser_svg"}),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_ACCEPT_LIMITATION
        assert cand["executable"] is False
        assert cand["params"]["alt_format"] == "vector_svg"

    def test_unverified_live_render_needs_observation(self):
        plan = build_remediation_plan(_report([
            _item("format:live:default", "format_deliverable_live",
                  "unknown", reason="live_render_not_settled",
                  scope={"format": "live"}),
        ]))
        cand = plan["candidates"][0]
        assert cand["kind"] == KIND_NEEDS_OBSERVATION

    def test_verified_findings_produce_no_candidate(self):
        plan = build_remediation_plan(_report([
            _item("content:data_present:l1", "content_data_present",
                  "verified", scope={"layer_id": "l1"}, severity="info"),
        ]))
        assert plan["summary"]["candidate_total"] == 0
        assert plan["summary"]["finding_total"] == 1

    def test_unknown_check_produces_no_candidate(self):
        plan = build_remediation_plan(_report([
            _item("x:y:z", "future_unknown_check", "blocking",
                  reason="whatever", scope={}),
        ]))
        assert plan["summary"]["candidate_total"] == 0


class TestEvidenceHonesty:
    def test_stale_item_never_executable(self):
        plan = build_remediation_plan(_report([
            _item("layout:component:legend", "layout_component_present",
                  "blocking", reason="layout_conflict",
                  scope={"component_id": "legend"}, stale=True,
                  stale_reason="component_changed_since_evidence"),
        ]))
        cand = plan["candidates"][0]
        assert cand["executable"] is False
        assert cand["unsupported_reason"] == "evidence_stale"
        assert cand["capability_ref"] == CAP_REOBSERVE

    def test_stale_report_downgrades_executable_candidates(self):
        items = [
            _item("content:layer_visible:l1", "content_layer_visible",
                  "degraded", reason="visibility_diverged",
                  scope={"layer_id": "l1"}),
            _item("layout:required_component:title",
                  "layout_required_component_present", "degraded",
                  reason="export_component_missing",
                  scope={"component_id": "title"}),
        ]
        plan = build_remediation_plan(
            _report(items, stale=True, stale_reason="observation_stale"))
        assert plan["report_stale"] is True
        assert all(c["executable"] is False for c in plan["candidates"])
        assert all(c["unsupported_reason"] == "report_stale"
                   for c in plan["candidates"])

    def test_all_capability_refs_in_closed_vocabulary(self):
        items = [
            _item("content:layer_visible:l1", "content_layer_visible",
                  "degraded", reason="visibility_diverged",
                  scope={"layer_id": "l1"}),
            _item("layout:required_component:legend",
                  "layout_required_component_present", "blocking",
                  reason="thematic_legend_missing",
                  scope={"component_id": "legend"}, severity="error"),
            _item("format:png:default", "format_deliverable_canvas_png",
                  "degraded", reason="artifact_not_verified",
                  scope={"format": "canvas_png"}),
            _item("content:data_present:l2", "content_data_present",
                  "blocking", reason="empty_layer_data",
                  scope={"layer_id": "l2"}, severity="error"),
        ]
        plan = build_remediation_plan(_report(items))
        assert plan["candidates"]
        assert all(c["capability_ref"] in KNOWN_CAPABILITIES
                   for c in plan["candidates"])


class TestUserWinsAndBounds:
    def test_locked_component_skipped(self):
        plan = build_remediation_plan(
            _report([
                _item("layout:component:title", "layout_component_present",
                      "blocking", reason="layout_conflict",
                      scope={"component_id": "title"}, severity="error"),
            ]),
            locked_component_ids=("title",))
        assert plan["summary"]["candidate_total"] == 0
        assert plan["skipped"][0]["reason"] == "user_locked"

    def test_locked_layer_blocks_runtime_restore(self):
        plan = build_remediation_plan(
            _report([
                _item("content:layer_visible:l1", "content_layer_visible",
                      "degraded", reason="visibility_diverged",
                      scope={"layer_id": "l1"}),
            ]),
            locked_layer_ids=("l1",))
        assert plan["summary"]["candidate_total"] == 0
        assert plan["skipped"][0]["reason"] == "user_locked"

    def test_duplicate_scope_deduped(self):
        base = _item("layout:component:legend", "layout_component_present",
                     "blocking", reason="layout_conflict",
                     scope={"component_id": "legend"}, severity="error")
        dup = copy.deepcopy(base)
        dup["id"] = "layout:component:legend:dup"
        plan = build_remediation_plan(_report([base, dup]))
        assert plan["summary"]["candidate_total"] == 1
        assert any(s["reason"] == "duplicate_candidate" for s in plan["skipped"])

    def test_candidates_bounded_with_omission_count(self):
        items = [
            _item(f"content:layer_visible:l{i}", "content_layer_visible",
                  "degraded", reason="visibility_diverged",
                  scope={"layer_id": f"l{i}"})
            for i in range(20)
        ]
        plan = build_remediation_plan(_report(items))
        assert plan["summary"]["candidate_total"] == 12
        assert plan["summary"]["omitted"] == 8

    def test_blocking_sorted_before_degraded(self):
        items = [
            _item("content:layer_visible:low", "content_layer_visible",
                  "degraded", reason="visibility_diverged",
                  scope={"layer_id": "low"}),
            _item("content:data_present:high", "content_data_present",
                  "blocking", reason="empty_layer_data",
                  scope={"layer_id": "high"}, severity="error"),
        ]
        plan = build_remediation_plan(_report(items))
        # blocking 候选排第一（尽管它非可执行）
        assert plan["candidates"][0]["finding_status"] == "blocking"


class TestDeterminism:
    def test_plan_fingerprint_stable_and_identity_bound(self):
        items = [
            _item("layout:required_component:title",
                  "layout_required_component_present", "degraded",
                  reason="export_component_missing",
                  scope={"component_id": "title"}),
        ]
        p1 = build_remediation_plan(_report(items))
        p2 = build_remediation_plan(_report(copy.deepcopy(items)))
        assert p1["plan_fingerprint"] == p2["plan_fingerprint"]
        p3 = build_remediation_plan(_report(copy.deepcopy(items), revision=8))
        assert p1["plan_fingerprint"] != p3["plan_fingerprint"]
        assert p1["plan_fingerprint"].startswith("remed-sha256:")

    def test_missing_report_is_honest_empty_plan(self):
        plan = build_remediation_plan({})
        assert plan["report_stale"] is True
        assert plan["report_stale_reason"] == "missing_report"
        assert plan["candidates"] == []
