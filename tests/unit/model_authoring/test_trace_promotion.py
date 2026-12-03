"""Evidence-bound successful trace → ModelDocument promotion contracts."""
from __future__ import annotations

import asyncio
import pytest

from app.lib.harness.replay.determinism import behavior_digest
from app.lib.harness.replay.schema import build_trace
from app.schemas.model_authoring_schema import ModelLayoutPos
from app.services.artifact_registry import ArtifactRecord
from app.services.model_authoring.trace_promotion import (
    TracePromotionAuthorization,
    TracePromotionEvidence,
    preview_trace_promotion,
)


class _Registry:
    def __init__(self):
        self.registry_fingerprint = lambda: "registry-v1"

    def descriptor(self, name):
        return type("Desc", (), {
            "capabilities": {
                "buffer_analysis": ("proximity_buffer",),
                "clip_layer": ("geometry_clip",),
                "spatial_aggregate": ("admin_aggregation",),
            }[name],
            "status": "stable",
            "version": "1.0",
        })()

    def args_model(self, name):
        schemas = {
            "buffer_analysis": {
                "distance": {"type": "number", "minimum": 1, "maximum": 10000},
                "unit": {"type": "string", "enum": ["m", "km"]},
            },
            "clip_layer": {},
            "spatial_aggregate": {
                "admin_field": {"type": "string", "maxLength": 64},
            },
        }

        class _Model:
            def model_json_schema(self):
                return {"properties": schemas[name]}

        return _Model()


def _satisfaction():
    return {
        "schema": "goal_satisfaction.v1",
        "goal_id": "goal-schools",
        "contract_fingerprint": "fp" * 8,
        "verdict": "satisfied",
        "signal": "complete",
        "counts": {"fulfilled": 3},
        "requirements": [
            {"requirement_id": f"r{i}", "kind": "analysis", "verdict": "fulfilled"}
            for i in range(3)
        ],
        "missing_summary": [],
        "uncertainties": [],
        "summary_line": "任务级裁决",
    }


def _product():
    return {
        "goal_satisfaction": _satisfaction(),
        "task_complete": True,
        "intent_acceptance": {"accepted": True, "intent_verified": True, "unmet": []},
        "goal_verification": {"overall": "pass", "contradictions": []},
        "checked_revision": 1,
        "render_seq": 1,
        "rows_fingerprint": "rows-fingerprint",
        "product_state_fingerprint": "product-state-fingerprint",
    }


def _trace(calls=None):
    calls = calls or [
        ("c1", "buffer_analysis", {"geojson": "ref:schools", "distance": 500, "unit": "m"}, "ref:buffer1"),
        ("c2", "buffer_analysis", {"geojson": "ref:buffer1", "distance": 1000, "unit": "m"}, "ref:buffer2"),
        ("c3", "buffer_analysis", {"geojson": "ref:buffer2", "distance": 1500, "unit": "m"}, "ref:buffer3"),
    ]
    stages = [
        {"stage": "USER_INTENT", "prompt": "统计学校缓冲并与行政区裁剪"},
        {"stage": "PARSED_INTENT", "goal": "学校缓冲裁剪统计"},
    ]
    for cid, tool, args, ref in calls:
        stages.extend([
            {"stage": "TOOL_CALLS", "call_id": cid, "tool": tool, "arguments": args},
            {"stage": "TOOL_RESULTS", "call_id": cid, "tool": tool,
             "status": "ok", "geojson_ref": ref, "latency_ms": 5},
        ])
    stages.append({"stage": "FINAL_VERDICT", "verdict": "ready"})
    return build_trace(
        session_id="sess-source", turn_id="turn-source",
        chain_dict={"stages": stages, "total_records": len(stages),
                    "completeness": 1.0, "covered_stages": sorted({s["stage"] for s in stages})},
        turn_summary={"outcome": {"status": "ok"}, "work": {"artifacts": 3}},
        map_product=_product(),
        env={"registry_digest": __import__(
            "app.lib.harness.replay.drift", fromlist=["capability_registry_digest"]
        ).capability_registry_digest(), "tool_registry_digest": "registry-v1"},
        final_text="已完成学校缓冲裁剪统计",
    )


def _artifacts():
    return [
        ArtifactRecord(artifact_id="ref:buffer1", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
                       metadata={"tool_call_id": "c1"}),
        ArtifactRecord(artifact_id="ref:buffer2", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer1"], revision=1,
                       metadata={"tool_call_id": "c2"}),
        ArtifactRecord(artifact_id="ref:buffer3", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer2"], revision=1,
                       metadata={"tool_call_id": "c3"}),
    ]


def _descriptor(count=20, geometry="Polygon"):
    return {
        "feature_count": count,
        "content_revision": 1,
        "geometry_types": [geometry],
        "profile_digest": {
            "v": 1, "category": "vector", "quality": "partial",
            "revision": 1, "row_count": count, "geometry_types": [geometry],
        },
    }


def _descriptors():
    return {
        "ref:schools": _descriptor(geometry="Point"),
        "ref:boundary": _descriptor(3, "Polygon"),
        "ref:buffer1": _descriptor(),
        "ref:buffer2": _descriptor(),
        "ref:buffer3": _descriptor(),
    }


def _auth(*, approved=True):
    return TracePromotionAuthorization(
        owner_scope="u:tester", project_id="project-1",
        session_id="sess-source", turn_id="turn-source",
        approved_by="tester", allow_reuse=approved,
    )


def _preview(trace=None, artifacts=None, descriptors=None, auth=None):
    return preview_trace_promotion(
        TracePromotionEvidence(
            trace=trace or _trace(),
            artifacts=artifacts if artifacts is not None else _artifacts(),
            descriptors=descriptors if descriptors is not None else _descriptors(),
            registry_fingerprint="registry-v1",
        ),
        auth or _auth(),
        registry=_Registry(),
        name="学校缓冲裁剪统计",
    )


def test_successful_trace_builds_typed_dag_and_required_params():
    preview = _preview()
    assert preview.eligible is True, preview.findings
    assert preview.document is not None
    doc = preview.document
    assert doc.source.kind == "successful_trace"
    assert doc.source.ref == preview.trace_digest
    edges = {(e.from_node, e.to_node) for e in doc.edges}
    assert ("data_subject", "buffer_analysis") in edges
    assert ("buffer_analysis", "buffer_analysis_2") in edges
    assert ("buffer_analysis_2", "buffer_analysis_3") in edges
    params = {p.name: p for p in doc.params}
    distance = params["buffer_analysis_distance"]
    assert distance.required is True
    assert distance.default is None
    assert distance.minimum == 1 and distance.maximum == 10000
    assert params["buffer_analysis_unit"].choices == ("m", "km")
    assert preview.evidence.validation_level == "not_evaluated"
    assert preview.evidence.checked_revision == 1
    assert preview.evidence.render_seq == 1
    assert preview.evidence.rows_fingerprint == "rows-fingerprint"
    assert preview.idempotency_key.startswith("tp_")


def test_layout_and_evidence_do_not_change_scientific_fingerprint():
    first = _preview().document
    second = first.model_copy(deep=True)
    second.layout = {"buffer_analysis": ModelLayoutPos(x=10, y=20)}
    second.evidence = second.evidence.model_copy(
        update={"validation_level": "static", "validation_receipt": "r" * 64})
    assert second.document_fingerprint() == first.document_fingerprint()


def test_unapproved_trace_is_typed_rejection():
    preview = _preview(auth=_auth(approved=False))
    assert preview.eligible is False
    assert preview.document is None
    assert "TRACE_REUSE_NOT_AUTHORIZED" in {f.code for f in preview.findings}


def test_trace_digest_mismatch_is_rejected():
    trace = _trace()
    trace.behavior_digest = "0" * 64
    preview = _preview(trace=trace)
    assert preview.eligible is False
    assert "TRACE_DIGEST_MISMATCH" in {f.code for f in preview.findings}


def test_missing_artifact_lineage_fails_closed():
    artifacts = _artifacts()
    artifacts[1].inputs = []
    preview = _preview(artifacts=artifacts)
    assert preview.eligible is False
    assert "ARTIFACT_LINEAGE_MISSING" in {f.code for f in preview.findings}


def test_unknown_tool_is_not_promoted():
    trace = _trace()
    trace.tool_calls[1]["tool_name"] = "unknown_tool"
    trace.behavior_digest = behavior_digest(trace.to_dict())
    preview = _preview(trace=trace)
    assert preview.eligible is False
    assert "TOOL_UNKNOWN" in {f.code for f in preview.findings}


def test_sensitive_parameter_is_not_written_to_document():
    trace = _trace()
    trace.tool_calls[0]["arguments"]["api_key"] = "sk-secret"
    trace.behavior_digest = behavior_digest(trace.to_dict())
    preview = _preview(trace=trace)
    assert preview.eligible is True
    payload = preview.document.model_dump_json()
    assert "sk-secret" not in payload
    assert "api_key" not in payload
    assert any(f.code == "PARAM_SENSITIVE" for f in preview.findings)


def test_fan_out_keeps_skill_association_typed_unsupported():
    calls = [
        ("c1", "buffer_analysis", {"geojson": "ref:schools", "distance": 100, "unit": "m"}, "ref:buffer1"),
        ("c2", "buffer_analysis", {"geojson": "ref:schools", "distance": 200, "unit": "m"}, "ref:buffer2"),
        ("c3", "buffer_analysis", {"geojson": "ref:schools", "distance": 300, "unit": "m"}, "ref:buffer3"),
    ]
    trace = _trace(calls)
    artifacts = [
        ArtifactRecord(artifact_id=f"ref:buffer{i}", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
                       metadata={"tool_call_id": f"c{i}"})
        for i in range(1, 4)
    ]
    preview = _preview(trace=trace, artifacts=artifacts)
    assert preview.eligible is True, preview.findings
    assert preview.skill_association is not None
    assert preview.skill_association.supported is False
    assert "linear" in preview.skill_association.reason


def test_fan_in_is_rejected_because_authoring_contract_has_one_input_port():
    calls = [
        ("c1", "buffer_analysis", {"geojson": "ref:schools", "distance": 100, "unit": "m"}, "ref:buffer1"),
        ("c2", "buffer_analysis", {"geojson": "ref:schools", "distance": 200, "unit": "m"}, "ref:buffer2"),
        ("c3", "clip_layer", {"geojson": "ref:buffer1", "boundary": "ref:buffer2"}, "ref:clip"),
    ]
    trace = _trace(calls)
    artifacts = [
        ArtifactRecord(artifact_id="ref:buffer1", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
                       metadata={"tool_call_id": "c1"}),
        ArtifactRecord(artifact_id="ref:buffer2", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
                       metadata={"tool_call_id": "c2"}),
        ArtifactRecord(artifact_id="ref:clip", artifact_type="feature_collection",
                       producer_tool="clip_layer", inputs=["ref:buffer1", "ref:buffer2"], revision=1,
                       metadata={"tool_call_id": "c3"}),
    ]
    descriptors = _descriptors()
    descriptors["ref:clip"] = _descriptor()
    preview = _preview(trace=trace, artifacts=artifacts, descriptors=descriptors)
    assert preview.eligible is False
    assert preview.document is None
    assert "FAN_IN_UNSUPPORTED" in {f.code for f in preview.findings}


@pytest.mark.parametrize("status", ["repeated", "issued", "cancelled", "failed", "unknown", ""])
def test_non_ok_call_status_fails_closed_even_with_success_hint(status):
    trace = _trace()
    trace.tool_calls[1]["status"] = status
    trace.tool_calls[1]["result_ref"]["success"] = True
    trace.behavior_digest = behavior_digest(trace.to_dict())
    preview = _preview(trace=trace)
    assert preview.eligible is False
    assert preview.document is None
    assert "TRACE_CALL_NOT_SUCCESSFUL" in {f.code for f in preview.findings}


@pytest.mark.parametrize("field,value,code", [
    ("task_complete", False, "TASK_NOT_COMPLETE"),
    ("intent_verified", False, "INTENT_NOT_VERIFIED"),
    ("goal_verification_overall", "not_evaluated", "GOAL_VERIFICATION_NOT_PASSED"),
    ("checked_revision", 0, "EVIDENCE_FRESHNESS_MISSING"),
    ("render_seq", 0, "EVIDENCE_FRESHNESS_MISSING"),
    ("rows_fingerprint", "", "EVIDENCE_FRESHNESS_MISSING"),
    ("product_state_fingerprint", "", "EVIDENCE_FRESHNESS_MISSING"),
])
def test_completion_and_freshness_evidence_fail_closed(field, value, code):
    trace = _trace()
    product = trace.verdict["map_product"]
    if field == "intent_verified":
        product["intent_acceptance"]["intent_verified"] = value
    elif field == "goal_verification_overall":
        product["goal_verification"]["overall"] = value
    else:
        product[field] = value
    trace.behavior_digest = behavior_digest(trace.to_dict())
    preview = _preview(trace=trace)
    assert preview.eligible is False
    assert code in {f.code for f in preview.findings}


def test_truncated_and_degraded_trace_fail_closed():
    truncated = _trace()
    truncated.truncated = True
    truncated.behavior_digest = behavior_digest(truncated.to_dict())
    assert "TRACE_TRUNCATED" in {f.code for f in _preview(trace=truncated).findings}

    degraded = _trace()
    degraded.recording["degraded"] = True
    degraded.behavior_digest = behavior_digest(degraded.to_dict())
    assert "TRACE_DEGRADED" in {f.code for f in _preview(trace=degraded).findings}


def test_partial_chain_and_missing_result_stage_fail_closed():
    partial = _trace()
    partial.chain["completeness"] = 0.01
    partial.chain["stages"] = [rec for rec in partial.chain["stages"]
                               if rec.get("stage") not in {"TOOL_RESULTS", "FINAL_VERDICT"}]
    partial.behavior_digest = behavior_digest(partial.to_dict())
    assert "TRACE_CHAIN_INCOMPLETE" in {f.code for f in _preview(trace=partial).findings}

    low_coverage = _trace()
    low_coverage.chain["completeness"] = 0.01
    low_coverage.behavior_digest = behavior_digest(low_coverage.to_dict())
    assert "TRACE_CHAIN_INCOMPLETE" not in {
        f.code for f in _preview(trace=low_coverage).findings}

    invalid_coverage = _trace()
    invalid_coverage.chain["completeness"] = 1.01
    invalid_coverage.behavior_digest = behavior_digest(invalid_coverage.to_dict())
    assert "TRACE_CHAIN_INCOMPLETE" in {
        f.code for f in _preview(trace=invalid_coverage).findings}

    missing = _trace()
    missing.chain["stages"] = [rec for rec in missing.chain["stages"]
                               if rec.get("stage") != "TOOL_RESULTS"]
    missing.behavior_digest = behavior_digest(missing.to_dict())
    codes = {f.code for f in _preview(trace=missing).findings}
    assert "TRACE_REQUIRED_STAGE_MISSING" in codes
    assert "TRACE_RESULT_MISSING" in codes


def test_export_strips_private_promotion_evidence():
    from app.services.model_authoring.export import export_document, parse_import_document

    doc = _preview().document
    exported = export_document(doc)
    assert "evidence" not in exported["document"]
    parsed = parse_import_document(exported)
    assert parsed.evidence is None
    assert parsed.document_fingerprint() == doc.document_fingerprint()


def test_model_diff_separates_layout_from_scientific_changes():
    from app.services.model_authoring.diff import diff_model_documents

    first = _preview().document
    layout = first.model_copy(deep=True)
    layout.layout = {"buffer_analysis": ModelLayoutPos(x=5, y=6)}
    layout_diff = diff_model_documents(first, layout)
    assert layout_diff["layout_only"] is True
    assert layout_diff["scientific_changed"] is False

    science = first.model_copy(deep=True)
    science.params[0].maximum = 20000
    science_diff = diff_model_documents(first, science)
    assert science_diff["scientific_changed"] is True
    assert science_diff["layout_only"] is False

    reordered = first.model_copy(deep=True)
    reordered.nodes.reverse()
    reordered_diff = diff_model_documents(first, reordered)
    assert reordered_diff["scientific_changed"] is True
    assert reordered_diff["evidence_invalidated"] is True
    assert any(c["kind"] == "node_order_changed"
               for c in reordered_diff["changes"])


def test_linear_successful_chain_can_preview_existing_skill_contract():
    calls = [
        ("c1", "buffer_analysis", {"geojson": "ref:schools", "distance": 100, "unit": "m"}, "ref:buffer1"),
        ("c2", "buffer_analysis", {"geojson": "ref:buffer1", "distance": 200, "unit": "m"}, "ref:buffer2"),
        ("c3", "buffer_analysis", {"geojson": "ref:buffer2", "distance": 300, "unit": "m"}, "ref:buffer3"),
    ]
    trace = _trace(calls)
    artifacts = [
        ArtifactRecord(artifact_id="ref:buffer1", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
                       metadata={"tool_call_id": "c1"}),
        ArtifactRecord(artifact_id="ref:buffer2", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer1"], revision=1,
                       metadata={"tool_call_id": "c2"}),
        ArtifactRecord(artifact_id="ref:buffer3", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer2"], revision=1,
                       metadata={"tool_call_id": "c3"}),
    ]
    descriptors = _descriptors()
    descriptors.update({
        "ref:buffer1": _descriptor(),
        "ref:buffer2": _descriptor(),
        "ref:buffer3": _descriptor(),
    })
    preview = _preview(trace=trace, artifacts=artifacts, descriptors=descriptors)
    assert preview.eligible is True, preview.findings
    assert preview.skill_association is not None
    assert preview.skill_association.supported is True, preview.skill_association
    assert preview.skill_association.skill_id.startswith("induced.")
    assert preview.skill_association.step_count == 3


def test_unknown_parameter_fails_closed_but_free_text_is_excluded():
    unknown = _trace()
    unknown.tool_calls[0]["arguments"]["unexpected_knob"] = 7
    unknown.behavior_digest = behavior_digest(unknown.to_dict())
    rejected = _preview(trace=unknown)
    assert rejected.eligible is False
    assert "PARAM_UNKNOWN" in {f.code for f in rejected.findings}

    free_text = _trace()
    free_text.tool_calls[0]["arguments"]["title"] = "private free text"
    free_text.behavior_digest = behavior_digest(free_text.to_dict())
    preview = _preview(trace=free_text)
    assert preview.eligible is True, preview.findings
    assert "private free text" not in preview.document.model_dump_json()
    assert any(f.code == "PARAM_FREE_TEXT" for f in preview.findings)


def test_shape_only_preview_is_rejected_before_confirmation():
    descriptors = _descriptors()
    descriptors["ref:buffer1"].pop("profile_digest")
    preview = _preview(descriptors=descriptors)
    assert preview.eligible is False
    assert "ARTIFACT_IDENTITY_INSUFFICIENT" in {f.code for f in preview.findings}


def test_nested_duplicate_and_multi_output_calls_fail_closed():
    nested = _trace()
    nested.tool_calls[1]["parent_tool_call_id"] = "c1"
    nested.behavior_digest = behavior_digest(nested.to_dict())
    assert "NESTED_CALL_UNSUPPORTED" in {f.code for f in _preview(trace=nested).findings}

    duplicate = _trace()
    duplicate.tool_calls[1]["tool_call_id"] = "c1"
    duplicate.behavior_digest = behavior_digest(duplicate.to_dict())
    assert "TRACE_CALL_ID_CONFLICT" in {f.code for f in _preview(trace=duplicate).findings}

    multi = _trace()
    artifacts = _artifacts()
    artifacts.append(ArtifactRecord(
        artifact_id="ref:extra", artifact_type="feature_collection",
        producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
        metadata={"tool_call_id": "c1"}))
    descriptors = _descriptors()
    descriptors["ref:extra"] = _descriptor()
    preview = _preview(trace=multi, artifacts=artifacts, descriptors=descriptors)
    assert "MULTI_OUTPUT_UNSUPPORTED" in {f.code for f in preview.findings}


def test_cycle_fails_closed():
    calls = [
        ("c1", "buffer_analysis", {"geojson": "ref:buffer2", "distance": 100, "unit": "m"}, "ref:buffer1"),
        ("c2", "buffer_analysis", {"geojson": "ref:buffer3", "distance": 200, "unit": "m"}, "ref:buffer2"),
        ("c3", "buffer_analysis", {"geojson": "ref:buffer1", "distance": 300, "unit": "m"}, "ref:buffer3"),
    ]
    trace = _trace(calls)
    artifacts = [
        ArtifactRecord(artifact_id="ref:buffer1", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer2"], revision=1,
                       metadata={"tool_call_id": "c1"}),
        ArtifactRecord(artifact_id="ref:buffer2", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer3"], revision=1,
                       metadata={"tool_call_id": "c2"}),
        ArtifactRecord(artifact_id="ref:buffer3", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:buffer1"], revision=1,
                       metadata={"tool_call_id": "c3"}),
    ]
    preview = _preview(trace=trace, artifacts=artifacts)
    assert preview.eligible is False
    assert "MODEL_INVALID" in {f.code for f in preview.findings}


def test_artifact_anchor_changes_with_content_revision():
    from app.services.model_authoring.trace_promotion import build_artifact_anchors

    records = _artifacts()
    first = build_artifact_anchors(records, _descriptors(), refs=["ref:schools"])
    changed = dict(_descriptors())
    changed["ref:schools"]["content_revision"] = 2
    second = build_artifact_anchors(records, changed, refs=["ref:schools"])
    assert first != second


def test_shape_only_descriptor_is_not_an_exact_anchor():
    from app.services.model_authoring.trace_promotion import build_artifact_anchors

    descriptor = _descriptor()
    descriptor.pop("profile_digest")
    with pytest.raises(ValueError, match="exact content identity"):
        build_artifact_anchors(_artifacts(), {"ref:schools": descriptor}, refs=["ref:schools"])


def test_prior_turn_artifact_is_an_external_input_not_a_current_output():
    calls = [
        ("c1", "buffer_analysis", {"geojson": "ref:prior", "distance": 100, "unit": "m"}, "ref:buffer1"),
        ("c2", "buffer_analysis", {"geojson": "ref:buffer1", "distance": 200, "unit": "m"}, "ref:buffer2"),
        ("c3", "buffer_analysis", {"geojson": "ref:buffer2", "distance": 300, "unit": "m"}, "ref:buffer3"),
    ]
    trace = _trace(calls)
    artifacts = _artifacts()
    artifacts.append(ArtifactRecord(
        artifact_id="ref:prior", artifact_type="feature_collection",
        producer_tool="query_local_poi", inputs=[], revision=1))
    descriptors = _descriptors()
    descriptors["ref:prior"] = _descriptor(geometry="Point")
    preview = _preview(trace=trace, artifacts=artifacts, descriptors=descriptors)
    assert preview.eligible is True, preview.findings
    assert any(node.kind == "data_input" for node in preview.document.nodes)


def test_validation_package_namespace_is_private():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.database import Base
    from app.services.gis_harness.workflow_v4.package import WorkflowPackage
    from app.services.model_authoring.service import _validation_package_id
    from app.services.workflow_runtime.registry import (
        PackageRegistry, is_validation_package,
    )

    generated = _validation_package_id("validation_report", "a" * 64)
    assert len(generated) <= 64
    assert is_validation_package(generated)
    assert generated != _validation_package_id("validation_report", "b" * 64)

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    registry = PackageRegistry(factory=sessionmaker(bind=engine))
    package = WorkflowPackage(
        package_id="umodel_validation_probe__validation__", version="0.0.0",
        compiled_form={"typed_dag": {"nodes": [{"node_id": "n"}]}},
        fingerprint="f" * 64)
    registry.register(package, owner_scope="u:tester", allow_validation=True)
    assert registry.publish(
        "umodel_validation_probe__validation__", "0.0.0", owner_scope="u:tester") is None
    assert registry.resolve("umodel_validation_probe__validation__", owner_scope="u:tester") is None
    assert registry.resolve(
        "umodel_validation_probe__validation__", owner_scope="u:tester",
        allow_validation=True) is not None
    assert registry.list_packages(owner_scope="u:tester") == []
    assert registry.list_versions(
        "umodel_validation_probe__validation__", owner_scope="u:tester") == []

    normal = WorkflowPackage(
        package_id="umodel_validation_report", version="1.0.0",
        compiled_form={"typed_dag": {"nodes": [{"node_id": "n"}]}},
        fingerprint="e" * 64)
    registry.register(normal, owner_scope="u:tester")
    assert registry.resolve("umodel_validation_report", owner_scope="u:tester") is not None


def test_ambiguous_field_parameter_returns_typed_finding():
    calls = [
        ("c1", "buffer_analysis", {"geojson": "ref:schools", "distance": 100, "unit": "m"}, "ref:buffer1"),
        ("c2", "clip_layer", {"geojson": "ref:buffer1", "boundary": "ref:boundary"}, "ref:clip"),
        ("c3", "spatial_aggregate", {"points": "ref:clip", "polygons": "ref:boundary",
                                     "admin_field": "district"}, "ref:stats"),
    ]
    trace = _trace(calls)
    artifacts = [
        ArtifactRecord(artifact_id="ref:buffer1", artifact_type="feature_collection",
                       producer_tool="buffer_analysis", inputs=["ref:schools"], revision=1,
                       metadata={"tool_call_id": "c1"}),
        ArtifactRecord(artifact_id="ref:clip", artifact_type="feature_collection",
                       producer_tool="clip_layer", inputs=["ref:buffer1", "ref:boundary"],
                       revision=1, metadata={"tool_call_id": "c2"}),
        ArtifactRecord(artifact_id="ref:stats", artifact_type="stats_table",
                       producer_tool="spatial_aggregate", inputs=["ref:clip", "ref:boundary"],
                       revision=1, metadata={"tool_call_id": "c3"}),
    ]
    descriptors = _descriptors()
    descriptors["ref:clip"] = _descriptor()
    descriptors["ref:stats"] = _descriptor(3)
    preview = _preview(trace=trace, artifacts=artifacts, descriptors=descriptors)
    assert preview.eligible is False
    assert "FIELD_INPUT_AMBIGUOUS" in {f.code for f in preview.findings}


def test_diff_treats_provenance_and_metadata_as_fingerprint_changes():
    from app.services.model_authoring.diff import diff_model_documents

    first = _preview().document
    for field, value in (("name", "改名"), ("description", "新说明")):
        changed = first.model_copy(deep=True)
        setattr(changed, field, value)
        result = diff_model_documents(first, changed)
        assert result["scientific_changed"] is True
        assert result["evidence_invalidated"] is True
        assert result["layout_only"] is False
    provenance = first.model_copy(deep=True)
    provenance.template_id = "other-template"
    assert diff_model_documents(first, provenance)["provenance_changed"] is True


def test_tool_session_override_is_rejected():
    from app.tools.model_authoring_tools import _verified_tool_session

    assert _verified_tool_session("ctx-session", "other-session") == (
        "", "SESSION_MISMATCH")
    assert _verified_tool_session("ctx-session", "ctx-session") == (
        "ctx-session", "")


def test_failed_validation_instance_is_terminally_tombstoned():
    from app.services.model_authoring.service import ModelAuthoringService

    class _Store:
        def __init__(self):
            self.row = {"status": "running", "revision": 1}
            self.events = []

        def get_instance(self, instance_id, owner_scope):
            return dict(self.row)

        def update_instance(self, instance_id, *, owner_scope,
                            expected_revision, fields):
            assert expected_revision == self.row["revision"]
            self.row.update(fields)
            self.row["revision"] += 1
            return dict(self.row)

        def append_event(self, instance_id, **kwargs):
            self.events.append(kwargs)

    class _Runtime:
        def __init__(self):
            self.store = _Store()

    runtime = _Runtime()
    service = ModelAuthoringService(runtime=runtime)
    asyncio.run(service._tombstone_validation_instance(
        "validation-instance", owner_scope="u:tester"))
    assert runtime.store.row["status"] == "cancelled"
    assert runtime.store.row["error_code"] == "VALIDATION_FAILED"
    assert runtime.store.events[0]["kind"] == "recovery_finalize"
