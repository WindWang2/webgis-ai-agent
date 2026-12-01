"""Real vendored Pi RPC + controlled provider stub + real dispatch journey (WP08).

The driver is isolated in a subprocess so pytest conftest imports cannot reset
Pi bridge singletons.  It boots the production ``webgis-tools`` extension and
the production ``/pi-tools/execute`` router, seeds a temporal MapSpec through
the real lifecycle engine, and drives three real tool calls:

1. ``webgis_comparison_open`` creates distinct stable pane identities.
2. ``webgis_comparison_configure(time=right/f-2020)`` uses the version read back
   from the real scene service.
3. A deliberately stale configure is refused with ``comparison_scene_changed``.

The parent MapSpec must remain byte-for-byte unchanged throughout.  The LLM
boundary is a loopback-only deterministic stub; no external provider or network
is used.  Missing vendor builds skip explicitly with the exact build command.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTENSION_PATH = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "index.mjs"

requires_node = pytest.mark.skipif(
    shutil.which("node") is None,
    reason="map-comparison Pi journey needs node on PATH",
)


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


NEEDS_BUILD_REASON = (
    "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
    "(explicit skip, never silent-green)"
)


def _needs_build() -> str:
    return NEEDS_BUILD_REASON if _vendor_entry() is None else ""


pytestmark = [
    pytest.mark.heavy,
    requires_node,
    pytest.mark.skipif(bool(_needs_build()), reason=_needs_build() or "vendor built"),
]


_STUB_JS = r"""
import http from 'node:http';
import { appendFileSync, readFileSync } from 'node:fs';

const controlFile = process.env.CONTROL_URL_FILE;
const logFile = process.env.STUB_LOG;
let requestCount = 0;

const srv = http.createServer((req, res) => {
  if (!req.url.includes('/chat/completions')) {
    res.writeHead(200, { 'content-type': 'text/plain' });
    res.end('ok');
    return;
  }
  let body = '';
  req.on('data', (chunk) => (body += chunk));
  req.on('end', async () => {
    requestCount += 1;
    const parsed = JSON.parse(body || '{}');
    const controlUrl = readFileSync(controlFile, 'utf8').trim();
    const controlResponse = await fetch(controlUrl, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ request: requestCount, model: parsed.model || '' }),
    });
    if (!controlResponse.ok) {
      res.writeHead(502, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: 'journey control failed', status: controlResponse.status }));
      return;
    }
    const step = await controlResponse.json();
    if (logFile) {
      appendFileSync(logFile, JSON.stringify({
        request: requestCount,
        tool: step.tool || null,
        args: step.args || null,
        text: step.text || null,
      }) + '\n');
    }
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (object) => res.write(`data: ${JSON.stringify(object)}\n\n`);
    const id = `c${requestCount}`;
    if (step.tool) {
      sse({
        id,
        object: 'chat.completion.chunk',
        created: 1,
        model: parsed.model || 'stub-model',
        choices: [{
          index: 0,
          delta: {
            tool_calls: [{
              index: 0,
              id: `call_${requestCount}`,
              type: 'function',
              function: {
                name: step.tool,
                arguments: JSON.stringify(step.args || {}),
              },
            }],
          },
        }],
      });
      sse({
        id,
        object: 'chat.completion.chunk',
        created: 1,
        model: parsed.model || 'stub-model',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }],
      });
    } else {
      sse({
        id,
        object: 'chat.completion.chunk',
        created: 1,
        model: parsed.model || 'stub-model',
        choices: [{ index: 0, delta: { content: step.text || 'done' } }],
      });
      sse({
        id,
        object: 'chat.completion.chunk',
        created: 1,
        model: parsed.model || 'stub-model',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
      });
    }
    res.write('data: [DONE]\n\n');
    res.end();
  });
});

srv.listen(0, '127.0.0.1', () => {
  process.stderr.write(`STUB_READY ${srv.address().port}\n`);
});
process.on('SIGTERM', () => process.exit(0));
"""


_DRIVER_SOURCE = r'''#!/usr/bin/env python3
"""Standalone bounded driver for the map-comparison Pi journey."""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO_ROOT = Path(sys.argv[1])
STUB_JS_PATH = Path(sys.argv[2])
VERDICT_OUT = Path(sys.argv[3])
EXTENSION_PATH = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "index.mjs"
WORK = Path(tempfile.mkdtemp(prefix="pi-map-comparison-"))
sys.path.insert(0, str(REPO_ROOT))

SESSION_ID = "pi-map-comparison-session"
TURN_ID = "turn-map-comparison-0001"
BRIDGE_SECRET = "map-comparison-journey-secret"
NEEDS_BUILD_REASON = (
    "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
    "(explicit skip, never silent-green)"
)

# All state is local to this driver process.  No external provider/network.
os.environ["PI_AUTOSTART"] = "false"
os.environ["USE_REDIS"] = "false"
os.environ["GIS_MANIFEST_STRICT"] = "0"
os.environ["DATABASE_URL"] = "sqlite:///" + str(WORK / "journey.db")
os.environ["DATA_DIR"] = str(WORK / "data")
os.environ["JWT_SECRET_KEY"] = "map-comparison-journey-jwt-secret"
os.environ["WEBGIS_BRIDGE_SECRET"] = BRIDGE_SECRET
os.environ["LLM_API_KEY"] = "stub-map-comparison-key"
os.environ["LLM_MODEL"] = "stub-map-comparison-model"
(WORK / "data").mkdir(parents=True, exist_ok=True)


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    sock.close()
    return port


def boot_stub() -> tuple[int, subprocess.Popen, Path]:
    control_file = WORK / "control_url.txt"
    control_file.write_text("", encoding="utf-8")
    log = WORK / "stub_requests.jsonl"
    log.write_text("", encoding="utf-8")
    err = WORK / "stub_err.log"
    env = {
        **os.environ,
        "CONTROL_URL_FILE": str(control_file),
        "STUB_LOG": str(log),
    }
    with err.open("w", encoding="utf-8") as fh:
        proc = subprocess.Popen(
            ["node", str(STUB_JS_PATH)],
            stdout=subprocess.DEVNULL,
            stderr=fh,
            env=env,
        )
    deadline = time.monotonic() + 15
    port = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("stub crashed: " + err.read_text(encoding="utf-8")[-400:])
        match = re.search(r"STUB_READY (\d+)", err.read_text(encoding="utf-8"))
        if match:
            port = int(match.group(1))
            break
        time.sleep(0.1)
    if port is None:
        proc.kill()
        raise RuntimeError("stub did not announce readiness")
    return port, proc, control_file


def emit(verdict: dict, code: int = 0) -> int:
    VERDICT_OUT.write_text(json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
    return code


def event_payload(event: dict) -> dict:
    result = event.get("result") if isinstance(event.get("result"), dict) else {}
    details = result.get("details") if isinstance(result.get("details"), dict) else {}
    if isinstance(details, dict) and ("command" in details or "error" in details):
        return details
    content = result.get("content") if isinstance(result.get("content"), list) else []
    text = ""
    if content and isinstance(content[0], dict):
        text = str(content[0].get("text") or "")
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {"text": text[:500]}
    return parsed if isinstance(parsed, dict) else {"text": text[:500]}


async def seed_temporal_map() -> dict:
    """Seed through the real MapSpec lifecycle engine, not a store bypass."""
    from app.services.mapspec.lifecycle_engine import MapSpecLifecycleEngine
    from app.services.mapspec.intents import (
        InitProjectIntent,
        SetTemporalViewIntent,
        UpsertLayerIntent,
    )
    from app.services.session_data import session_data_manager

    engine = MapSpecLifecycleEngine()
    first = await engine.apply_mutation(
        SESSION_ID,
        InitProjectIntent(view={"center": [104.05, 30.65], "zoom": 10}),
        origin="user",
        expected_revision=0,
    )
    if first.is_error:
        raise RuntimeError("InitProjectIntent failed: " + first.error_msg)

    features = []
    for index, year in enumerate((2020, 2020, 2025, 2025)):
        features.append({
            "type": "Feature",
            "properties": {"name": f"synthetic-school-{index}", "year": year},
            "geometry": {
                "type": "Point",
                "coordinates": [104.04 + index * 0.01, 30.64 + (index % 2) * 0.01],
            },
        })
    feature_collection = {"type": "FeatureCollection", "features": features}
    ref_id = await session_data_manager.store(
        SESSION_ID, feature_collection, prefix="map-comparison-journey"
    )
    descriptor = await session_data_manager.get_ref_descriptor(SESSION_ID, ref_id)
    content_revision = int((descriptor or {}).get("content_revision") or 1)

    second = await engine.apply_mutation(
        SESSION_ID,
        UpsertLayerIntent(
            layer={
                "id": "schools",
                "source": "schools",
                "type": "circle",
                "paint": {"circle-color": "#225588"},
            },
            source_data={"ref_id": ref_id},
        ),
        origin="user",
        expected_revision=first.mutation_revision,
    )
    if second.is_error:
        raise RuntimeError("UpsertLayerIntent failed: " + second.error_msg)

    temporal = {
        "enabled": True,
        "layers": [{"layer_id": "schools", "source_ref": ref_id}],
        "time_field": "year",
        "time_semantics": "snapshot",
        "time_representation": "year_int",
        "timezone": "UTC",
        "granularity": "year",
        "extent": ["2020-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"],
        "frames": [
            {
                "id": "f-2020",
                "label": "2020",
                "start": "2020-01-01T00:00:00+00:00",
                "end": "2021-01-01T00:00:00+00:00",
                "feature_count": 2,
            },
            {
                "id": "f-2025",
                "label": "2025",
                "start": "2025-01-01T00:00:00+00:00",
                "end": "2026-01-01T00:00:00+00:00",
                "feature_count": 2,
            },
        ],
        "cursor_frame": "f-2025",
        "playback": {"playing": False, "rate": 1.0},
        "source_ref": ref_id,
        "content_revision": content_revision,
    }
    third = await engine.apply_mutation(
        SESSION_ID,
        SetTemporalViewIntent(config=temporal),
        origin="user",
        expected_revision=second.mutation_revision,
    )
    if third.is_error:
        raise RuntimeError("SetTemporalViewIntent failed: " + third.error_msg)
    return {
        "ref_id": ref_id,
        "content_revision": content_revision,
        "mutation_revision": third.mutation_revision,
        "frame_ids": [frame["id"] for frame in temporal["frames"]],
    }


async def main() -> int:
    verdict = {
        "fail": [],
        "layers": {
            "vendored_pi_rpc": True,
            "production_extension": True,
            "production_pi_tools_route": True,
            "tool_dispatch_service": True,
            "mapspec_lifecycle_engine": True,
            "external_provider": False,
        },
        "journey": {},
    }
    stub = None
    server = None
    thread = None
    client = None
    control_file = None
    active_turn = False

    try:
        # model_config/Settings may snapshot env at first import. Boot the stub and
        # set LLM_BASE_URL before importing any app module (the established Pi
        # journey driver follows the same ordering).
        stub_port, stub, control_file = boot_stub()
        os.environ["LLM_BASE_URL"] = f"http://127.0.0.1:{stub_port}/v1"
        verdict["stub_port"] = stub_port

        from app.services.chat.pi_compat import pi_vendor_identity

        ident = pi_vendor_identity()
        verdict["vendor"] = {
            "entry_built": ident.entry_built,
            "entry_kind": ident.entry_kind,
            "head_commit": ident.head_commit,
            "expected_pin": ident.expected_pin,
            "matches_expected_pin": ident.matches_expected_pin,
        }
        if not ident.entry_built or ident.entry_path is None:
            verdict["fail"].append(NEEDS_BUILD_REASON)
            return emit(verdict, 1)
        if ident.matches_expected_pin is False:
            verdict["fail"].append("vendored Pi drifted from the recorded pin")

        from app.agent_pi_bridge import (
            register_active_pi_turn,
            set_tool_registry,
            unregister_active_pi_turn,
        )
        from app.services.chat.pi_native_surface import dump_surface_file
        from app.services.chat.pi_turn_context import attach_turn_context, issue_turn_token
        from app.services.map_comparison.scene_service import get_scene
        from app.services.mapspec.store import mapspec_store_instance
        from app.services.session_data import session_data_manager
        from app.tools import init_tools
        from app.tools.registry import ToolRegistry

        # 生产 Pi surface 必须从完整 live registry 导出；只注册对比工具会触发
        # 既有 native-tools fail-fast（webgis_map_intent 等），不是真实旅程。
        registry = ToolRegistry()
        init_tools(registry)
        required = {"webgis_comparison_open", "webgis_comparison_configure"}
        if not required.issubset(set(registry.list_tools())):
            verdict["fail"].append("comparison tools missing from real registry")
            return emit(verdict, 1)
        set_tool_registry(registry)

        seed = await seed_temporal_map()
        before_spec = await mapspec_store_instance.get_mapspec(SESSION_ID)
        before_state = await session_data_manager.get_map_state(SESSION_ID)
        before_spec_json = json.dumps(before_spec, sort_keys=True, separators=(",", ":"))
        before_revision = (before_state or {}).get("_cartographic_mutation_revision")
        verdict["seed"] = seed

        import uvicorn
        from fastapi import FastAPI, HTTPException

        app = FastAPI()
        from app.api.routes.pi_tools import router as pi_tools_router

        app.include_router(pi_tools_router)
        control = {
            "step": 0,
            "configure_expected_version": None,
            "stale_expected_version": None,
            "stale_current_version": None,
        }

        @app.post("/journey/next-step")
        async def next_step() -> dict:
            control["step"] += 1
            if control["step"] == 1:
                return {
                    "tool": "webgis_comparison_open",
                    "args": {
                        "kind": "side-by-side",
                        "left": {
                            "source": {"kind": "current"},
                            "family": "schools",
                            "time": {"mode": "linked"},
                        },
                        "right": {
                            "source": {"kind": "current"},
                            "family": "schools",
                            "time": {"mode": "linked"},
                        },
                        "sync": {"time": False},
                        "active_pane": "right",
                        "expected_version": 0,
                    },
                }
            if control["step"] == 2:
                scene = await get_scene(SESSION_ID)
                if scene is None or scene.status != "active":
                    raise HTTPException(status_code=409, detail="scene not active before configure")
                control["configure_expected_version"] = scene.version
                return {
                    "tool": "webgis_comparison_configure",
                    "args": {
                        "action": "time",
                        "side": "right",
                        "time": {"mode": "independent", "frame_id": "f-2020"},
                        "expected_version": scene.version,
                    },
                }
            if control["step"] == 3:
                scene = await get_scene(SESSION_ID)
                if scene is None or scene.status != "active":
                    raise HTTPException(status_code=409, detail="scene not active before stale configure")
                stale_version = max(0, scene.version - 1)
                control["stale_expected_version"] = stale_version
                control["stale_current_version"] = scene.version
                return {
                    "tool": "webgis_comparison_configure",
                    "args": {
                        "action": "time",
                        "side": "right",
                        "time": {"mode": "independent", "frame_id": "f-2025"},
                        "expected_version": stale_version,
                    },
                }
            return {"text": "map comparison journey complete"}

        api_port = free_port()
        os.environ["WEBGIS_API_BASE"] = f"http://127.0.0.1:{api_port}"
        control_file.write_text(
            f"http://127.0.0.1:{api_port}/journey/next-step", encoding="utf-8"
        )
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not server.started:
            time.sleep(0.1)
        if not server.started:
            raise RuntimeError("production pi-tools host did not start")

        surface_path = dump_surface_file(WORK / "native-tools.json")
        surface = json.loads(surface_path.read_text(encoding="utf-8"))
        surface_names = {row.get("name") for row in surface.get("tools") or []}
        verdict["surface"] = {
            "comparison_tools_present": sorted(required & surface_names),
            "tool_count": len(surface_names),
        }
        if not required.issubset(surface_names):
            raise RuntimeError("comparison tools missing from production surface dump")

        from app.services.chat import pi_rpc_client as rpc_module

        rpc_module.PI_AGENT_DIR = WORK / "agent"
        client = rpc_module.PiRpcClient(
            pi_rpc_entry=Path(ident.entry_path),
            session_dir=WORK / "pi-sessions",
            cwd=WORK,
            extension_paths=[str(EXTENSION_PATH)],
        )
        await client.start()

        turn_token = issue_turn_token(BRIDGE_SECRET, SESSION_ID, TURN_ID)
        await register_active_pi_turn(SESSION_ID, TURN_ID)
        active_turn = True
        prompt = attach_turn_context(
            "Open a two-pane comparison and set the right pane to the 2020 frame.",
            turn_token,
            active_tools_block="[WEBGIS_ACTIVE_TOOLS:" + json.dumps(sorted(required)) + "]",
        )
        await client.request("prompt", {"message": prompt})

        events = []
        deadline = time.monotonic() + 75
        settled = False
        while time.monotonic() < deadline:
            while not client.events.empty():
                event = client.events.get_nowait()
                if isinstance(event, dict):
                    events.append(event)
            if any(event.get("type") == "agent_settled" for event in events):
                settled = True
                break
            if client.process_died:
                break
            await asyncio.sleep(0.05)
        if not settled:
            verdict["fail"].append("Pi turn did not settle within 75 seconds")
        verdict["event_types"] = [event.get("type") for event in events]

        tool_events = [
            event for event in events
            if event.get("type") == "tool_execution_end"
            and event.get("toolName") in required
        ]
        payloads = []
        for event in tool_events:
            payloads.append({
                "tool": event.get("toolName"),
                "is_error": bool(event.get("isError")),
                "payload": event_payload(event),
            })
        verdict["journey"]["tool_results"] = payloads
        verdict["journey"]["control"] = control

        scene = await get_scene(SESSION_ID)
        after_spec = await mapspec_store_instance.get_mapspec(SESSION_ID)
        after_state = await session_data_manager.get_map_state(SESSION_ID)
        after_spec_json = json.dumps(after_spec, sort_keys=True, separators=(",", ":"))
        after_revision = (after_state or {}).get("_cartographic_mutation_revision")
        verdict["journey"]["mapspec_unchanged"] = before_spec_json == after_spec_json
        verdict["journey"]["mutation_revision_before"] = before_revision
        verdict["journey"]["mutation_revision_after"] = after_revision
        verdict["journey"]["final_scene"] = scene.model_dump(mode="json") if scene else None

        checks = {
            "settled": settled,
            "three_comparison_tool_results": len(payloads) == 3,
            "mapspec_unchanged": before_spec_json == after_spec_json,
            "mutation_revision_unchanged": before_revision == after_revision,
            "configure_used_real_version": control["configure_expected_version"] == 1,
            "stale_used_prior_version": control["stale_expected_version"] == 1,
            "stale_saw_current_version": control["stale_current_version"] == 2,
        }
        if len(payloads) == 3:
            opened, configured, stale = [row["payload"] for row in payloads]
            checks["open_command"] = opened.get("command") == "set_comparison"
            checks["configure_command"] = configured.get("command") == "set_comparison"
            checks["stale_refused"] = stale.get("error") == "comparison_scene_changed"
            open_params = opened.get("params") or {}
            configure_params = configured.get("params") or {}
            left = open_params.get("left") or {}
            right = open_params.get("right") or {}
            checks["distinct_view_ids"] = (
                bool(left.get("binding", {}).get("view_id"))
                and left.get("binding", {}).get("view_id")
                != right.get("binding", {}).get("view_id")
            )
            checks["right_independent_2020"] = (
                (configure_params.get("right") or {}).get("binding", {}).get("time")
                == {"mode": "independent", "frame_id": "f-2020"}
            )
            checks["scene_version_advanced"] = configure_params.get("scene_version") == 2
            checks["configure_verified"] = (
                len(configured.get("verifications") or []) == 2
                and all(
                    row.get("status") == "verified"
                    for row in configured.get("verifications") or []
                )
            )
        if scene is not None:
            checks["final_scene_session"] = scene.session_id == SESSION_ID
            checks["final_right_2020"] = (
                scene.right is not None
                and scene.right.binding.time.mode == "independent"
                and scene.right.binding.time.frame_id == "f-2020"
            )
            checks["final_scene_version"] = scene.version == 2
        verdict["journey"]["checks"] = checks
        for name, passed in checks.items():
            if not passed:
                verdict["fail"].append(name)
        return emit(verdict, 0 if not verdict["fail"] else 1)
    except Exception as exc:  # noqa: BLE001 - driver reports typed failure to pytest
        verdict["fail"].append(f"{type(exc).__name__}: {exc}")
        return emit(verdict, 1)
    finally:
        if active_turn:
            try:
                await unregister_active_pi_turn(SESSION_ID, TURN_ID)
            except Exception:
                pass
        if client is not None:
            try:
                await client.stop()
            except Exception:
                pass
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=8)
        if stub is not None:
            stub.terminate()
            try:
                stub.wait(timeout=3)
            except subprocess.TimeoutExpired:
                stub.kill()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
'''


def _run_driver(tmp_path: Path) -> dict:
    driver_path = tmp_path / "map_comparison_driver.py"
    stub_path = tmp_path / "map_comparison_stub.mjs"
    verdict_path = tmp_path / "map_comparison_verdict.json"
    driver_path.write_text(_DRIVER_SOURCE, encoding="utf-8")
    stub_path.write_text(_STUB_JS, encoding="utf-8")
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"}
    }
    result = subprocess.run(
        [sys.executable, str(driver_path), str(REPO_ROOT), str(stub_path), str(verdict_path)],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
        cwd=str(REPO_ROOT),
    )
    verdict = None
    if verdict_path.exists():
        try:
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
        except ValueError:
            verdict = None
    if verdict is None:
        raise AssertionError(
            "map-comparison driver produced no verdict: rc={} stdout={} stderr={}".format(
                result.returncode, result.stdout[-800:], result.stderr[-1200:]
            )
        )
    verdict["driver_returncode"] = result.returncode
    verdict["driver_stderr_tail"] = result.stderr[-1200:]
    return verdict


def test_pi_map_comparison_journey(tmp_path: Path) -> None:
    """Pi RPC -> extension -> route -> ToolDispatchService -> scene service."""
    if _vendor_entry() is None:
        pytest.skip(NEEDS_BUILD_REASON)
    verdict = _run_driver(tmp_path)
    assert verdict["driver_returncode"] == 0, verdict
    assert not verdict["fail"], verdict["fail"]
    journey = verdict["journey"]
    assert all(journey["checks"].values()), journey["checks"]
    assert journey["mapspec_unchanged"] is True
    assert journey["mutation_revision_before"] == journey["mutation_revision_after"]
    assert journey["final_scene"]["session_id"] == "pi-map-comparison-session"
    assert journey["final_scene"]["version"] == 2
    assert journey["final_scene"]["right"]["binding"]["time"] == {
        "mode": "independent",
        "frame_id": "f-2020",
    }
    tool_results = journey["tool_results"]
    assert [row["payload"].get("command") for row in tool_results[:2]] == [
        "set_comparison",
        "set_comparison",
    ]
    assert tool_results[2]["payload"]["error"] == "comparison_scene_changed"
