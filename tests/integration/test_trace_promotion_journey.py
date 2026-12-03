"""Real dispatcher → trace promotion → draft validation → publish journey."""
from __future__ import annotations

import asyncio
import copy
import json
import math
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.lib.harness.replay.determinism import behavior_digest
from app.lib.harness.replay.drift import capability_registry_digest
from app.lib.harness.replay.recorder import collect_turn, read_trace, write_trace
from app.lib.harness.replay.schema import build_trace
from app.lib.runtime.evidence import TURN_EVIDENCE, Outcome, TurnEvidence
from app.lib.runtime.context import bind_runtime_context
from app.lib.runtime.gis_trace import Stage, get_gis_trace_registry
from app.schemas.model_authoring_schema import ModelDocument
from app.services.model_authoring.service import ModelAuthoringError, ModelAuthoringService
from app.services.model_authoring.store import ModelDraftStore
from app.services.session_data import session_data_manager
from app.services.tool_dispatch_service import ToolDispatchService
from app.services.workflow_runtime.registry import PackageRegistry
from app.services.workflow_runtime.reuse import ReuseIndex
from app.services.workflow_runtime.service import WorkflowRuntimeService
from app.services.workflow_runtime.store import InstanceStore
from app.tools import init_tools
from app.tools.registry import ToolRegistry

pytestmark = pytest.mark.heavy


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _schools(count: int, *, lon: float = 104.06, lat: float = 30.65):
    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point",
                             "coordinates": [lon + i * 0.001, lat + (i % 3) * 0.001]},
                "properties": {"school_id": i, "district": f"d{i % 3}"},
            }
            for i in range(count)
        ],
    }


def _satisfaction():
    return {
        "schema": "goal_satisfaction.v1",
        "goal_id": "goal-buffer-sweep",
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
        "summary_line": "三档缓冲均完成",
    }


def _trace_from_calls(calls, *, registry_digest):
    stages = [
        {"stage": "USER_INTENT", "prompt": "为学校生成 500/1000/1500 米缓冲"},
        {"stage": "PARSED_INTENT", "goal": "学校三档缓冲分析"},
    ]
    for cid, tool, args, ref in calls:
        stages.extend([
            {"stage": "TOOL_CALLS", "call_id": cid, "tool": tool, "arguments": args},
            {"stage": "TOOL_RESULTS", "call_id": cid, "tool": tool,
             "status": "ok", "geojson_ref": ref, "latency_ms": 5},
        ])
    stages.append({"stage": "FINAL_VERDICT", "verdict": "ready"})
    return build_trace(
        session_id="trace-source", turn_id="turn-buffer-sweep",
        chain_dict={"stages": stages, "total_records": len(stages),
                    "completeness": 1.0, "covered_stages": sorted({s["stage"] for s in stages})},
        turn_summary={"outcome": {"status": "ok"}, "work": {"artifacts": 3}},
        map_product={
            "goal_satisfaction": _satisfaction(),
            "task_complete": True,
            "intent_acceptance": {"accepted": True, "intent_verified": True, "unmet": []},
            "goal_verification": {"overall": "pass", "contradictions": []},
            "checked_revision": 1,
            "render_seq": 1,
            "rows_fingerprint": "rows-buffer-sweep",
            "product_state_fingerprint": "product-buffer-sweep",
        },
        env={"registry_digest": capability_registry_digest(),
             "tool_registry_digest": registry_digest},
        final_text="三档缓冲已完成",
    )


def _buffer_area_m2(payload):
    """Independent oracle: shapely + pyproj, not the production buffer helper."""
    import geopandas as gpd

    features = payload.get("features") if isinstance(payload, dict) else payload
    gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    projected = gdf.to_crs("EPSG:32648")
    return float(projected.area.sum())


@pytest.fixture
def env(monkeypatch, tmp_path):
    fac = _factory()
    runtime = WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    tool_registry = ToolRegistry()
    init_tools(tool_registry)
    authoring = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac),
        runtime=runtime, tool_registry=tool_registry)
    monkeypatch.setenv("HARNESS_REPLAY_DIR", str(tmp_path / "recordings"))
    return authoring, runtime, tool_registry, tmp_path / "recordings"


def test_real_dispatch_trace_to_verified_published_model(env):
    authoring, runtime, tool_registry, recording_root = env
    source_session = "trace-source"
    source_ref = asyncio.run(session_data_manager.store(
        source_session, _schools(9), prefix="schools"))
    dispatch = ToolDispatchService(registry=tool_registry)
    executed = set()
    calls = []
    for index, distance in enumerate((500, 1000, 1500), start=1):
        args = {"geojson": source_ref, "distance": distance, "unit": "m"}
        result = asyncio.run(dispatch.dispatch(
            {"id": f"c{index}", "function": {
                "name": "buffer_analysis", "arguments": json.dumps(args)}},
            source_session, executed))
        assert result.status == "ok", result.error_msg
        assert result.geojson_ref and result.geojson_ref.startswith("ref:")
        calls.append((f"c{index}", "buffer_analysis", args, result.geojson_ref))

    trace = _trace_from_calls(
        calls, registry_digest=str(tool_registry.registry_fingerprint() or ""))
    write_trace(trace.to_dict(), session_id=source_session,
                turn_id=trace.turn_id, root=recording_root)

    preview = asyncio.run(authoring.preview_trace_promotion(
        project_id="project-1", session_id=source_session,
        turn_id=trace.turn_id, owner_scope="u:tester", user_id="tester",
        name="学校三档缓冲"))
    assert preview["eligible"] is True, preview["findings"]
    document = preview["document"]
    assert document["source"]["kind"] == "successful_trace"
    assert len([n for n in document["nodes"] if n["kind"] == "transform"]) == 3
    assert len(document["params"]) == 6

    created = asyncio.run(authoring.create_draft_from_trace(
        project_id="project-1", session_id=source_session,
        turn_id=trace.turn_id, owner_scope="u:tester", user_id="tester",
        model_slug="school_buffer_sweep", name="学校三档缓冲",
        confirm_reuse=True,
        preview_digest=f"{preview['trace_digest']}:{preview['document']['evidence']['model_fingerprint']}"))
    assert created["idempotent_reuse"] is False
    assert "evidence_json" not in created["draft"]
    slug = created["draft"]["model_slug"]

    async def _repeat_create(target_slug):
        return await authoring.create_draft_from_trace(
            project_id="project-1", session_id=source_session,
            turn_id=trace.turn_id, owner_scope="u:tester", user_id="tester",
            model_slug=target_slug, name="学校三档缓冲", confirm_reuse=True,
            preview_digest=f"{preview['trace_digest']}:{preview['document']['evidence']['model_fingerprint']}")

    async def _repeat_pair(target_slug):
        return await asyncio.gather(
            _repeat_create(target_slug), _repeat_create(target_slug))

    repeated = asyncio.run(_repeat_pair(slug))
    assert all(item["idempotent_reuse"] is True for item in repeated)
    raced = asyncio.run(_repeat_pair("school_buffer_sweep_race"))
    assert sorted(item["idempotent_reuse"] for item in raced) == [False, True]
    assert raced[0]["draft"]["id"] == raced[1]["draft"]["id"]

    source_kind_draft = asyncio.run(authoring.get_draft("project-1", slug))
    source_kind_doc = ModelDocument.model_validate(source_kind_draft["document"])
    manual_doc = source_kind_doc.model_copy(deep=True)
    manual_doc.source.kind = "manual"
    with pytest.raises(ModelAuthoringError) as source_kind_bypass:
        asyncio.run(authoring.update_document(
            project_id="project-1", model_slug=slug, document=manual_doc,
            expected_revision=source_kind_draft["revision_no"]))
    assert source_kind_bypass.value.code == "SOURCE_IMMUTABLE"

    original_session = "validation-original"
    original_ref = asyncio.run(session_data_manager.store(
        original_session, _schools(9), prefix="schools"))
    with pytest.raises(ModelAuthoringError) as cross_session:
        asyncio.run(authoring.validate_draft_execution(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            session_id=original_session,
            param_values={p["name"]: value for p, value in zip(
                document["params"], (500, "m", 1000, "m", 1500, "m"))},
            input_bindings={"data_subject": source_ref}, level="original_replay"))
    assert cross_session.value.code == "EVIDENCE_UNVERIFIABLE"
    param_values = {p["name"]: value for p, value in zip(
        document["params"], (500, "m", 1000, "m", 1500, "m"))}
    original = asyncio.run(authoring.validate_draft_execution(
        project_id="project-1", model_slug=slug, owner_scope="u:tester",
        session_id=original_session, param_values=param_values,
        input_bindings={"data_subject": original_ref}, level="original_replay"))
    assert original["ok"] is True, original["run"]
    assert original["level"] == "original_replay"
    assert original["validation_receipt"]

    with pytest.raises(ModelAuthoringError) as long_ref:
        asyncio.run(authoring.validate_draft_execution(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            session_id=original_session, param_values=param_values,
            input_bindings={"data_subject": "ref:" + "x" * 120},
            level="original_replay"))
    assert long_ref.value.code == "REF_TOO_LONG"
    # Shape rejection happens before instance creation, so no orphan remains.
    assert "instance_id" not in long_ref.value.extra

    wrong_original = {p["name"]: value for p, value in zip(
        document["params"], (999, "m", 1000, "m", 1500, "m"))}
    with pytest.raises(ModelAuthoringError) as original_mismatch:
        asyncio.run(authoring.validate_draft_execution(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            session_id=original_session, param_values=wrong_original,
            input_bindings={"data_subject": original_ref}, level="original_replay"))
    assert original_mismatch.value.code == "ORIGINAL_REPLAY_MISMATCH"
    with pytest.raises(ModelAuthoringError) as identical_transfer:
        asyncio.run(authoring.validate_draft_execution(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            session_id=original_session, param_values=param_values,
            input_bindings={"data_subject": original_ref}, level="transfer"))
    assert identical_transfer.value.code == "TRANSFER_NOT_DIFFERENT"

    transfer_session = "validation-transfer"
    transfer_ref = asyncio.run(session_data_manager.store(
        transfer_session, _schools(5, lon=105.0, lat=31.0), prefix="schools"))
    transfer_params = {p["name"]: value for p, value in zip(
        document["params"], (250, "m", 750, "m", 1250, "m"))}
    transfer = asyncio.run(authoring.validate_draft_execution(
        project_id="project-1", model_slug=slug, owner_scope="u:tester",
        session_id=transfer_session, param_values=transfer_params,
        input_bindings={"data_subject": transfer_ref}, level="transfer"))
    assert transfer["ok"] is True, transfer["run"]
    assert transfer["level"] == "transfer"

    for result, count, distances in (
        (original, 9, (500, 1000, 1500)),
        (transfer, 5, (250, 750, 1250)),
    ):
        transform_nodes = [n for n in result["nodes"]
                           if n["node_id"].startswith("transform:buffer:")]
        assert len(transform_nodes) == 3
        for node, distance in zip(sorted(transform_nodes, key=lambda n: n["node_id"]), distances):
            payload = asyncio.run(session_data_manager.get(
                original_session if result is original else transfer_session,
                node["output_ref"]))
            features = payload.get("features") if isinstance(payload, dict) else payload
            assert len(features) == count
            assert all(f["geometry"]["type"] in ("Polygon", "MultiPolygon")
                       for f in features)
            expected = count * math.pi * distance * distance
            assert _buffer_area_m2(payload) == pytest.approx(expected, rel=0.02)

    current_draft = asyncio.run(authoring.get_draft("project-1", slug))
    current_doc = ModelDocument.model_validate(current_draft["document"])
    tampered_doc = current_doc.model_copy(deep=True)
    tampered_doc.evidence.artifact_digests = ("0" * 64,)
    tampered_draft = asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=tampered_doc,
        expected_revision=current_draft["revision_no"]))
    with pytest.raises(ModelAuthoringError) as tampered_evidence:
        asyncio.run(authoring.publish_model(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            change="major"))
    assert tampered_evidence.value.code == "EVIDENCE_STALE"
    asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=current_doc,
        expected_revision=tampered_draft["revision_no"]))

    stale_receipt_doc = current_doc.model_copy(deep=True)
    stale_receipt_doc.params[0].maximum = 20000
    stale_receipt_doc.evidence.model_fingerprint = stale_receipt_doc.document_fingerprint()
    stale_receipt_draft = asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=stale_receipt_doc,
        expected_revision=current_draft["revision_no"] + 2))
    with pytest.raises(ModelAuthoringError) as stale_receipt:
        asyncio.run(authoring.publish_model(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            change="major"))
    assert stale_receipt.value.code == "EVIDENCE_STALE"
    asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=current_doc,
        expected_revision=stale_receipt_draft["revision_no"]))

    source_payload = read_trace(source_session, trace.turn_id, root=recording_root)
    assert source_payload is not None
    tampered = copy.deepcopy(source_payload)
    tampered["verdict"]["map_product"]["rows_fingerprint"] = "tampered-after-validation"
    tampered["behavior_digest"] = behavior_digest(tampered)
    write_trace(tampered, session_id=source_session,
                turn_id=trace.turn_id, root=recording_root)
    with pytest.raises(ModelAuthoringError) as stale:
        asyncio.run(authoring.publish_model(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            change="major"))
    assert stale.value.code == "EVIDENCE_STALE"
    write_trace(source_payload, session_id=source_session,
                turn_id=trace.turn_id, root=recording_root)

    published = asyncio.run(authoring.publish_model(
        project_id="project-1", model_slug=slug, owner_scope="u:tester",
        change="major"))
    assert published["package_id"] == "umodel_school_buffer_sweep"
    # next_version treats an unpublished model as 1.0.0 before applying change.
    assert published["version"] == "2.0.0"

    found = asyncio.run(authoring.find_reusable_models(
        project_id="project-1", owner_scope="u:tester", query="学校"))
    assert found["matches"][0]["model_slug"] == slug

    assert asyncio.run(session_data_manager.delete_ref(transfer_session, transfer_ref)) is True
    with pytest.raises(ModelAuthoringError) as stale_validation:
        asyncio.run(authoring.publish_model(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            change="major"))
    assert stale_validation.value.code == "EVIDENCE_STALE"

    reuse_session = "reuse-transfer"
    reuse_ref = asyncio.run(session_data_manager.store(
        reuse_session, _schools(4, lon=106.0, lat=32.0), prefix="schools"))
    instance = asyncio.run(authoring.instantiate_model(
        project_id="project-1", model_slug=slug, owner_scope="u:tester",
        session_id=reuse_session, param_values=transfer_params,
        input_bindings={"data_subject": reuse_ref}))
    run = asyncio.run(authoring.run_model_instance(
        instance_id=instance["instance"]["instance_id"],
        owner_scope="u:tester", project_id="project-1",
        param_values=transfer_params))
    assert run["run"]["status"] == "succeeded", run["run"]

    edited_draft = asyncio.run(authoring.get_draft("project-1", slug))
    edited_doc = ModelDocument.model_validate(edited_draft["document"])
    edited_doc.params[0].maximum = 20000
    edited_draft = asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=edited_doc,
        expected_revision=edited_draft["revision_no"]))
    revalidated = asyncio.run(authoring.validate_draft_execution(
        project_id="project-1", model_slug=slug, owner_scope="u:tester",
        session_id=original_session, param_values=param_values,
        input_bindings={"data_subject": original_ref}, level="original_replay"))
    assert revalidated["ok"] is True
    relabelled_draft = asyncio.run(authoring.get_draft("project-1", slug))
    relabelled_doc = ModelDocument.model_validate(relabelled_draft["document"])
    relabelled_doc.evidence.validation_level = "transfer"
    relabelled_draft = asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=relabelled_doc,
        expected_revision=relabelled_draft["revision_no"]))
    with pytest.raises(ModelAuthoringError) as relabelled:
        asyncio.run(authoring.publish_model(
            project_id="project-1", model_slug=slug, owner_scope="u:tester",
            change="major"))
    assert relabelled.value.code == "EVIDENCE_STALE"
    restored_draft = asyncio.run(authoring.get_draft("project-1", slug))
    restored_doc = ModelDocument.model_validate(restored_draft["document"])
    restored_doc.evidence.validation_level = "original_replay"
    asyncio.run(authoring.update_document(
        project_id="project-1", model_slug=slug, document=restored_doc,
        expected_revision=restored_draft["revision_no"]))
    stale_pointer = asyncio.run(authoring.find_reusable_models(
        project_id="project-1", owner_scope="u:tester", query="学校"))
    assert stale_pointer["matches"] == []

    asyncio.run(authoring.deprecate_model(
        model_slug=slug, version=published["version"], owner_scope="u:tester",
        project_id="project-1"))
    deprecated = asyncio.run(authoring.find_reusable_models(
        project_id="project-1", owner_scope="u:tester", query="学校"))
    assert deprecated["matches"] == []

    exported = asyncio.run(authoring.export_model("project-1", slug))
    imported = asyncio.run(authoring.import_model(
        project_id="project-1", payload=exported, model_slug="imported_trace_model",
        created_by="tester"))
    assert imported["source_kind"] == "manual"
    assert imported["document"]["source"]["kind"] == "manual"
    assert imported["document"].get("evidence") is None


def test_production_recorder_contract_is_promotable(env):
    authoring, _runtime, tool_registry, recording_root = env
    session_id = "recorder-source"
    turn_id = "recorder-turn"
    source_ref = asyncio.run(session_data_manager.store(
        session_id, _schools(9), prefix="schools"))
    dispatch = ToolDispatchService(registry=tool_registry)
    executed = set()
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry

    saved_registry = try_get_tool_registry()
    set_tool_registry(tool_registry)
    chain = get_gis_trace_registry().start(turn_id, session_id)
    chain.record(Stage.USER_INTENT, prompt="为学校生成三档缓冲")
    chain.record(Stage.PARSED_INTENT, goal="学校三档缓冲分析")
    try:
        with bind_runtime_context(session_id=session_id, turn_id=turn_id, run_id="recorder-run"):
            for index, distance in enumerate((500, 1000, 1500), start=1):
                call_id = f"c{index}"
                args = {"geojson": source_ref, "distance": distance, "unit": "m"}
                result = asyncio.run(dispatch.dispatch(
                    {"id": call_id, "function": {
                        "name": "buffer_analysis", "arguments": json.dumps(args)}},
                    session_id, executed))
                assert result.status == "ok", result.error_msg
        for index, distance in enumerate((500, 1000, 1500), start=1):
            call_id = f"c{index}"
            args = {"geojson": source_ref, "distance": distance, "unit": "m"}
            assert any(rec.payload.get("call_id") == call_id
                       for rec in chain.stage_records(Stage.TOOL_RESULTS))
            chain.record(Stage.TOOL_CALLS, call_id=call_id,
                         tool="buffer_analysis", arguments=args)
            chain.record(Stage.ARGUMENTS, call_id=call_id,
                         tool="buffer_analysis", args=str(args))
        chain.record(Stage.FINAL_VERDICT, verdict="ready")
        evidence = TurnEvidence(
            request_id="recorder-request", session_id=session_id,
            turn_id=turn_id, run_id="recorder-run")
        evidence.settle(Outcome.SUCCEEDED)
        TURN_EVIDENCE.register(evidence)
        product = {
            "goal_satisfaction": _satisfaction(),
            "task_complete": True,
            "intent_acceptance": {"accepted": True, "intent_verified": True, "unmet": []},
            "goal_verification": {"overall": "pass", "contradictions": []},
            "checked_revision": 1,
            "render_seq": 1,
            "rows_fingerprint": "rows-recorder",
            "product_state_fingerprint": "product-recorder",
        }
        trace_dict = collect_turn(
            session_id=session_id, turn_id=turn_id,
            final_text="三档缓冲已完成", map_product=product)
        assert trace_dict["recording"]["degraded"] is False
        assert trace_dict["env"]["tool_registry_digest"] == tool_registry.registry_fingerprint()
        assert trace_dict["work"]["artifacts"] == 0
        assert [c["status"] for c in trace_dict["tool_calls"]] == ["ok", "ok", "ok"]
        assert [c["result_ref"].get("geojson_ref") for c in trace_dict["tool_calls"]]
        write_trace(trace_dict, session_id=session_id,
                    turn_id=turn_id, root=recording_root)
        preview = asyncio.run(authoring.preview_trace_promotion(
            project_id="project-1", session_id=session_id, turn_id=turn_id,
            owner_scope="u:tester", user_id="tester", name="录制器三档缓冲"))
        assert preview["eligible"] is True, preview["findings"]
    finally:
        TURN_EVIDENCE.remove(turn_id)
        get_gis_trace_registry().drop(turn_id)
        set_tool_registry(saved_registry)
