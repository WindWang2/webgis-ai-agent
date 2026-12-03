"""Real Pi vendor + controlled provider + dispatcher trace-to-model reuse journey."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import socket
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.lib.harness.replay.drift import capability_registry_digest
from app.lib.harness.replay.recorder import write_trace
from app.lib.harness.replay.schema import build_trace
from app.services.model_authoring.service import ModelAuthoringService
from app.services.model_authoring.store import ModelDraftStore
from app.services.session_data import session_data_manager
from app.services.tool_dispatch_service import ToolDispatchService
from app.services.workflow_runtime.registry import PackageRegistry
from app.services.workflow_runtime.reuse import ReuseIndex
from app.services.workflow_runtime.service import WorkflowRuntimeService
from app.services.workflow_runtime.store import InstanceStore
from app.tools import init_tools
from app.tools.registry import ToolRegistry


def _load_contract_module():
    path = Path(__file__).parent / "test_pi_vendor_contract.py"
    spec = importlib.util.spec_from_file_location("_pi_trace_contract_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_C = _load_contract_module()
pytestmark = [
    _C.pytest.mark.heavy,
    _C.requires_node,
    pytest.mark.skipif(os.getenv("PI_JOURNEY_E2E") != "1",
                       reason="opt-in real Pi journey (PI_JOURNEY_E2E=1)"),
    pytest.mark.skipif(bool(_C._needs_build()), reason=_C._needs_build() or "vendor built"),
]


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _schools(count: int, lon: float = 104.06, lat: float = 30.65):
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point",
         "coordinates": [lon + i * 0.001, lat + (i % 3) * 0.001]},
         "properties": {"school_id": i, "district": f"d{i % 3}"}}
        for i in range(count)
    ]}


def _satisfaction():
    return {"schema": "goal_satisfaction.v1", "goal_id": "goal-buffer",
            "contract_fingerprint": "fp" * 8, "verdict": "satisfied",
            "signal": "complete", "counts": {"fulfilled": 3},
            "requirements": [{"requirement_id": f"r{i}", "kind": "analysis",
                              "verdict": "fulfilled"} for i in range(3)],
            "missing_summary": [], "uncertainties": [], "summary_line": "完成"}


def _trace(calls, *, registry_digest):
    stages = [{"stage": "USER_INTENT", "prompt": "生成三档学校缓冲"},
              {"stage": "PARSED_INTENT", "goal": "学校三档缓冲"}]
    for cid, tool, args, ref in calls:
        stages.extend([
            {"stage": "TOOL_CALLS", "call_id": cid, "tool": tool, "arguments": args},
            {"stage": "TOOL_RESULTS", "call_id": cid, "tool": tool,
             "status": "ok", "geojson_ref": ref, "latency_ms": 5},
        ])
    stages.append({"stage": "FINAL_VERDICT", "verdict": "ready"})
    return build_trace(
        session_id="pi-trace-source", turn_id="pi-trace-turn",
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
            "rows_fingerprint": "rows-pi-buffer",
            "product_state_fingerprint": "product-pi-buffer",
        }, env={"registry_digest": capability_registry_digest(),
                 "tool_registry_digest": registry_digest}, final_text="完成")


def _execution_end(result: dict, tool: str) -> dict:
    ends = [e for e in result["lines"] if isinstance(e, dict)
            and e.get("type") == "tool_execution_end" and e.get("toolName") == tool]
    assert ends, f"no tool_execution_end for {tool}: {result['lines'][-3:]}"
    return ends[-1]


def _text(end: dict) -> str:
    assert not end.get("isError"), end
    content = (end.get("result") or {}).get("content") or []
    return content[0].get("text", "") if content else ""


def _payload(end: dict) -> dict:
    return json.loads(_text(end))


@pytest.fixture
def real_bridge_app(monkeypatch):
    import uvicorn
    from fastapi import FastAPI
    from app.api.routes.pi_tools import router

    secret = "contract-secret"
    monkeypatch.setenv("WEBGIS_BRIDGE_SECRET", secret)
    app = FastAPI()
    app.include_router(router)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/openapi.json", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    else:
        raise AssertionError("real Pi bridge app failed to boot")
    yield {"port": port, "secret": secret}
    server.should_exit = True
    thread.join(timeout=5)


def test_vendor_discovers_and_instantiates_verified_trace_model(monkeypatch, tmp_path, real_bridge_app):
    from app.agent_pi_bridge import (
        _PiCallerIdentity, register_active_pi_turn, set_tool_registry,
        try_get_tool_registry, unregister_active_pi_turn,
    )
    from app.core.database import SessionLocal
    from app.models.db_model import User
    from app.models.project import Project
    from app.services.chat.pi_native_surface import write_surface_file
    from app.services.chat.pi_turn_context import attach_turn_context, issue_turn_token
    from app.services.geocompute.executor import owner_scope_for
    from app.services.jobs.cancellation import CancellationToken
    from app.services.model_authoring import service as mas_service

    # Windows text=True defaults to the ANSI code page; vendor RPC is UTF-8.
    _orig_run = _C.subprocess.run
    def _utf8_run(*args, **kwargs):
        kwargs.setdefault("encoding", "utf-8")
        kwargs.setdefault("errors", "replace")
        return _orig_run(*args, **kwargs)
    monkeypatch.setattr(_C.subprocess, "run", _utf8_run)

    suffix = uuid.uuid4().hex[:8]
    user_id = f"pi-trace-user-{suffix}"
    project_id = f"proj-pi-trace-{suffix}"
    with SessionLocal() as db:
        db.add(User(id=user_id, username=user_id, email=f"{user_id}@journey.test",
                    role="editor", is_active=True))
        db.add(Project(id=project_id, owner_id=user_id, name="Pi 轨迹提炼旅程"))
        db.commit()

    fac = _factory()
    runtime = WorkflowRuntimeService(
        store=InstanceStore(factory=fac), registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    registry = ToolRegistry()
    init_tools(registry)
    authoring = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime,
        tool_registry=registry)
    monkeypatch.setattr(mas_service, "_service", authoring)
    saved_registry = try_get_tool_registry()
    set_tool_registry(registry)
    monkeypatch.setenv("HARNESS_REPLAY_DIR", str(tmp_path / "recordings"))

    source_session = "pi-trace-source"
    source_ref = asyncio.run(session_data_manager.store(
        source_session, _schools(9), prefix="schools"))
    dispatch = ToolDispatchService(registry=registry)
    executed = set()
    calls = []
    for index, distance in enumerate((500, 1000, 1500), start=1):
        args = {"geojson": source_ref, "distance": distance, "unit": "m"}
        result = asyncio.run(dispatch.dispatch(
            {"id": f"c{index}", "function": {
                "name": "buffer_analysis", "arguments": json.dumps(args)}},
            source_session, executed))
        assert result.status == "ok", result.error_msg
        calls.append((f"c{index}", "buffer_analysis", args, result.geojson_ref))
    trace = _trace(
        calls, registry_digest=str(registry.registry_fingerprint() or ""))
    write_trace(trace.to_dict(), session_id=source_session,
                turn_id=trace.turn_id, root=tmp_path / "recordings")

    preview = asyncio.run(authoring.preview_trace_promotion(
        project_id=project_id, session_id=source_session, turn_id=trace.turn_id,
        owner_scope=owner_scope_for({"user_id": user_id}, source_session),
        user_id=user_id, name="Pi 学校三档缓冲"))
    assert preview["eligible"] is True, preview["findings"]
    created = asyncio.run(authoring.create_draft_from_trace(
        project_id=project_id, session_id=source_session, turn_id=trace.turn_id,
        owner_scope=owner_scope_for({"user_id": user_id}, source_session),
        user_id=user_id, model_slug="pi_school_buffer", name="Pi 学校三档缓冲",
        confirm_reuse=True,
        preview_digest=f"{preview['trace_digest']}:{preview['document']['evidence']['model_fingerprint']}"))
    slug = created["draft"]["model_slug"]
    param_values = {p["name"]: value for p, value in zip(
        preview["document"]["params"], (500, "m", 1000, "m", 1500, "m"))}
    validation_session = "pi-validation-original"
    validation_ref = asyncio.run(session_data_manager.store(
        validation_session, _schools(9), prefix="schools"))
    validation = asyncio.run(authoring.validate_draft_execution(
        project_id=project_id, model_slug=slug,
        owner_scope=owner_scope_for({"user_id": user_id}, validation_session),
        session_id=validation_session, param_values=param_values,
        input_bindings={"data_subject": validation_ref}, level="original_replay"))
    assert validation["ok"] is True, validation["run"]
    asyncio.run(authoring.publish_model(
        project_id=project_id, model_slug=slug,
        owner_scope=owner_scope_for({"user_id": user_id}, source_session),
        change="major"))

    dump_path = tmp_path / "native-tools.json"
    write_surface_file(registry, dump_path)
    dump = json.loads(dump_path.read_text(encoding="utf-8"))
    target_names = {
        "webgis_model_builder_find_reusable",
        "webgis_model_builder_instantiate_run",
    }
    targets = {t["name"]: t for t in dump["tools"] if t["name"] in target_names}
    assert set(targets) == target_names
    assert all(t.get("exposure") == "deferred" for t in targets.values())
    assert not (target_names & set(dump["default_active"]))

    active_sessions = []
    try:
        # Turn 1: real vendor asks the governed catalog for a verified model.
        session_a = "pi-reuse-session"
        turn_a = "pi-reuse-turn"
        token_a = issue_turn_token(real_bridge_app["secret"], session_a, turn_a)
        prompt_a = attach_turn_context("查找可复用的学校缓冲模型", token_a)
        asyncio.run(register_active_pi_turn(
            session_a, turn_a, token=CancellationToken(),
            caller=_PiCallerIdentity(user_id=user_id, project_id=project_id)))
        active_sessions.append((session_a, turn_a))
        harness_a = _C._VendorHarness(
            0, tmp_path, mode="discovery",
            search_query="模型 检索 复用 学校",
            tool="webgis_model_builder_find_reusable",
            tool_args=json.dumps({"project_id": project_id, "query": "学校",
                                  "required_roles": "subject"}), dump=dump)
        harness_a.start_stub()
        try:
            result_a = harness_a.run_turn(
                prompt_a, api_base=f"http://127.0.0.1:{real_bridge_app['port']}")
        finally:
            harness_a.stop_stub()
        search_a = _text(_execution_end(result_a, "tool_search"))
        assert "webgis_model_builder_find_reusable" in search_a
        found = _payload(_execution_end(result_a, "webgis_model_builder_find_reusable"))
        assert found["matches"][0]["model_slug"] == slug, found
        log_a = _C._read_stub_log(harness_a)
        assert log_a and "webgis_model_builder_find_reusable" not in log_a[0]["tools"]
        assert "webgis_model_builder_find_reusable" in log_a[1]["tools"]

        # Turn 2: same real vendor discovers and instantiates on new data.
        session_b = "pi-run-session"
        turn_b = "pi-run-turn"
        new_ref = asyncio.run(session_data_manager.store(
            session_b, _schools(5, lon=105.0, lat=31.0), prefix="schools"))
        token_b = issue_turn_token(real_bridge_app["secret"], session_b, turn_b)
        prompt_b = attach_turn_context("用刚才的模型处理新学校数据", token_b)
        asyncio.run(register_active_pi_turn(
            session_b, turn_b, token=CancellationToken(),
            caller=_PiCallerIdentity(user_id=user_id, project_id=project_id)))
        active_sessions.append((session_b, turn_b))
        harness_b = _C._VendorHarness(
            0, tmp_path, mode="discovery",
            search_query="模型 运行 实例化 学校",
            tool="webgis_model_builder_instantiate_run",
            tool_args=json.dumps({
                "project_id": project_id, "model_slug": slug,
                "input_bindings": json.dumps({"data_subject": new_ref}),
                "param_values": json.dumps(param_values), "deadline_s": 120,
            }), dump=dump)
        harness_b.start_stub()
        try:
            result_b = harness_b.run_turn(
                prompt_b, api_base=f"http://127.0.0.1:{real_bridge_app['port']}")
        finally:
            harness_b.stop_stub()
        search_b = _text(_execution_end(result_b, "tool_search"))
        assert "webgis_model_builder_instantiate_run" in search_b
        ran = _payload(_execution_end(result_b, "webgis_model_builder_instantiate_run"))
        assert ran["status"] == "succeeded", ran
        log_b = _C._read_stub_log(harness_b)
        assert log_b and "webgis_model_builder_instantiate_run" not in log_b[0]["tools"]
        assert "webgis_model_builder_instantiate_run" in log_b[1]["tools"]
        nodes = asyncio.to_thread(runtime.store.get_nodes, ran["instance_id"])
        node_rows = asyncio.run(nodes)
        assert node_rows and all(n["state"] == "SUCCEEDED" for n in node_rows), node_rows
    finally:
        for session_id, turn_id in active_sessions:
            asyncio.run(unregister_active_pi_turn(session_id, turn_id))
        set_tool_registry(saved_registry)
        if saved_registry is None:
            from app.lib.gis.runtime_manifest import invalidate_runtime_manifest_cache
            invalidate_runtime_manifest_cache()
