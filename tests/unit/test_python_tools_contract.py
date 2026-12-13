"""Contract tests for Milestone 2: Python tools registration, strict hygiene,
discovery, fail-closed session enforcement, error shapes, and slimming."""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from app.core.config import settings
from app.services.chat.pi_native_surface import (
    EXECUTE_PROXY_NAME,
    NATIVE_TOOL_NAMES,
    pi_surface_for_spawn,
    registered_surface_names,
    resolve_pi_tool_call,
)
from app.services.chat.pi_strict_hygiene import build_strict_tool_manifest
from app.services.llm_result_formatter import (
    MSG_MAX_BYTES,
    is_error_dict,
    slim_tool_result,
    wrap_error_dict_for_llm,
)
from app.services.session_data import session_data_manager
from app.services.tool_catalog import ToolCatalog
from app.tools import init_tools
from app.tools.categories import classify_tool
from app.tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    reg = ToolRegistry()
    init_tools(reg)
    return reg


def test_python_tools_registered_with_expected_tier2_metadata(registry: ToolRegistry) -> None:
    for tool_name in ("execute_python", "python_workspace"):
        assert registry.has(tool_name), f"{tool_name} must be registered"
        desc = registry.descriptor(tool_name)
        assert desc.tier == 2
        assert desc.domains == ("python",)
        assert desc.effective_security_tier == 2
        assert desc.execution_policy == "async"
        assert desc.network is False
        assert desc.deterministic is False
        assert desc.result_size_policy == "bounded"
        assert desc.capabilities == ("python_code_execution",)
        assert desc.capability_source == "declared"
        assert classify_tool(tool_name, registry.get(tool_name).__module__) == "analysis"

    exec_desc = registry.descriptor("execute_python")
    assert exec_desc.latency_class == "medium"
    assert exec_desc.side_effect.value == "artifact_creation"
    ws_desc = registry.descriptor("python_workspace")
    assert ws_desc.latency_class == "fast"
    assert ws_desc.side_effect.value == "state_mutation"


def test_session_id_stripped_from_llm_schema_and_input_refs_is_ref_cursor(
    registry: ToolRegistry,
) -> None:
    schemas = {
        s["function"]["name"]: s["function"]["parameters"]
        for s in registry.get_schemas_subset({"execute_python", "python_workspace"})
    }
    for name in ("execute_python", "python_workspace"):
        params = schemas[name]
        assert "session_id" not in params.get("properties", {})
        assert "session_id" not in params.get("required", [])

    model = registry.args_model("execute_python")
    assert model is not None
    assert "input_refs" in registry._declared_ref_cursor_keys(model)


def test_python_tools_are_strict_clean_and_strict_upload() -> None:
    manifest = build_strict_tool_manifest()
    for name in ("execute_python", "python_workspace"):
        assert name in manifest, f"{name} missing from strict-tool-manifest"
        assert manifest[name]["strict_clean"] is True
        assert manifest[name]["strict_upload"] is True


@pytest.mark.asyncio
async def test_list_available_tools_includes_python_domain(registry: ToolRegistry) -> None:
    schema = next(
        s for s in registry.get_schemas()
        if s["function"]["name"] == "list_available_tools"
    )
    enum_values = schema["function"]["parameters"]["properties"]["domain"]["enum"]
    assert "python" in enum_values

    listed = await registry.dispatch("list_available_tools", {"domain": "python"})
    names = {item["name"] for item in listed["tools"]}
    assert {"execute_python", "python_workspace"} <= names


def test_catalog_and_pi_surface_discovery(registry: ToolRegistry) -> None:
    catalog = ToolCatalog(registry, sticky_ttl=0)
    assert "python" in ToolCatalog.detect_domains("请用 pandas 写一段 python 脚本清洗 CSV")
    assert "python" not in ToolCatalog.detect_domains("帮我分析一下当前地图上的数据情况")

    schemas = catalog.select_schemas("请用 pandas 写一段 python 脚本清洗 CSV", session_id="cat-py")
    selected_names = {s["function"]["name"] for s in schemas}
    assert {"execute_python", "python_workspace"} <= selected_names

    surface = pi_surface_for_spawn(registry)
    by_name = {t["name"]: t for t in surface["tools"]}
    assert "execute_python" not in NATIVE_TOOL_NAMES
    assert "python_workspace" not in NATIVE_TOOL_NAMES
    assert by_name["execute_python"]["exposure"] == "deferred"
    assert by_name["python_workspace"]["exposure"] == "deferred"

    reg_names = registered_surface_names(registry)
    direct = resolve_pi_tool_call("execute_python", {"code": "print(1)"}, registered_surface=reg_names)
    assert direct.kind == "execute"
    assert direct.name == "execute_python"
    proxied = resolve_pi_tool_call(
        EXECUTE_PROXY_NAME,
        {"toolName": "python_workspace", "arguments": {"action": "list"}},
        registered_surface=reg_names,
    )
    assert proxied.kind == "execute"
    assert proxied.name == "python_workspace"


@pytest.mark.asyncio
async def test_python_tools_fail_closed_without_bound_session(registry: ToolRegistry) -> None:
    exec_fn = registry.get("execute_python")
    ws_fn = registry.get("python_workspace")
    assert exec_fn is not None and ws_fn is not None

    res_exec = await exec_fn(code="RESULT = 1", session_id="spoofed-session")
    assert is_error_dict(res_exec) is True
    assert res_exec["code"] == "MISSING_SESSION"

    res_ws = await ws_fn(action="list", session_id="spoofed-session")
    assert is_error_dict(res_ws) is True
    assert res_ws["code"] == "MISSING_SESSION"


@pytest.mark.asyncio
async def test_execute_python_and_workspace_dispatch_roundtrip(
    registry: ToolRegistry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    session_id = "py-contract-session"

    # Stage a GeoJSON ref into session_data_manager and verify input_refs cursor stays intact
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0, 30.6]}, "properties": {"val": 10}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.1, 30.7]}, "properties": {"val": 20}},
        ],
    }
    ref_id = await session_data_manager.store(session_id, fc, prefix="geojson")

    write_res = await registry.dispatch(
        "python_workspace",
        {"action": "write", "path": "helper.py", "content": "def total(vals):\n    return sum(vals)\n"},
        session_id=session_id,
    )
    assert write_res["success"] is True
    assert write_res["path"] == "helper.py"

    list_res = await registry.dispatch("python_workspace", {"action": "list"}, session_id=session_id)
    assert list_res["success"] is True
    assert any(f["path"] == "helper.py" for f in list_res["files"])

    read_res = await registry.dispatch(
        "python_workspace", {"action": "read", "path": "helper.py"}, session_id=session_id
    )
    assert read_res["success"] is True
    assert "def total" in read_res["content"]

    code = (
        "import json\n"
        "from helper import total\n"
        "with open('_inputs/manifest.json', 'r', encoding='utf-8') as f:\n"
        "    manifest = json.load(f)\n"
        "ref_path = list(manifest['inputs'].values())[0]['relative_path']\n"
        "with open(ref_path, 'r', encoding='utf-8') as f:\n"
        "    gj = json.load(f)\n"
        "vals = [feat['properties']['val'] for feat in gj['features']]\n"
        "out_gj = {'type': 'FeatureCollection', 'features': gj['features'][:1]}\n"
        "with open('subset.geojson', 'w', encoding='utf-8') as f:\n"
        "    json.dump(out_gj, f)\n"
        "print('COMPUTED_SUM=' + str(total(vals)) + '_' + 'X' * 120)\n"
        "RESULT = {'sum': total(vals), 'count': len(vals)}\n"
    )
    ok_res = await registry.dispatch(
        "execute_python",
        {"code": code, "input_refs": [ref_id]},
        session_id=session_id,
    )
    assert ok_res["success"] is True
    assert ok_res["ok"] is True
    assert ok_res["exit_code"] == 0
    assert ok_res["result_data"] == {"sum": 30, "count": 2}
    assert "geojson" not in ok_res
    assert ok_res.get("type") != "FeatureCollection"
    assert len(ok_res["geojson_refs"]) == 1
    assert ok_res["geojson_refs"][0].startswith("ref:geojson-")
    assert "COMPUTED_SUM=30_" in ok_res["stdout"]

    # Runtime error produces canonical error dict with traceback preview
    err_res = await registry.dispatch(
        "execute_python",
        {"code": "x = 1 / 0"},
        session_id=session_id,
    )
    assert is_error_dict(err_res) is True
    assert err_res["ok"] is False
    assert err_res["code"] == "PYTHON_EXECUTION_ERROR"
    assert err_res["error_type"] == "execution_error"
    assert "ZeroDivisionError" in err_res["message"]
    assert "ZeroDivisionError" in err_res["correction_hint"]
    wrapped = wrap_error_dict_for_llm("execute_python", err_res)
    assert "ZeroDivisionError" in wrapped

    # Timeout produces PYTHON_TIMEOUT error dict
    timeout_res = await registry.dispatch(
        "execute_python",
        {"code": "import time\ntime.sleep(5)", "timeout_s": 1},
        session_id=session_id,
    )
    assert is_error_dict(timeout_res) is True
    assert timeout_res["code"] == "PYTHON_TIMEOUT"
    assert timeout_res["error_type"] == "timeout"
    assert timeout_res["timed_out"] is True

    # Delete workspace file
    del_res = await registry.dispatch(
        "python_workspace", {"action": "delete", "path": "helper.py"}, session_id=session_id
    )
    assert del_res["success"] is True


def test_slim_tool_result_preserves_bounded_python_outputs() -> None:
    long_stdout = "LINE_" + ("A" * 350) + "_END"
    long_stderr = "WARN_" + ("B" * 250) + "_END"
    raw = {
        "success": True,
        "ok": True,
        "exit_code": 0,
        "timed_out": False,
        "script": "analyze.py",
        "summary": "Python 执行成功（exit=0, 120ms）",
        "stdout": long_stdout,
        "stderr": long_stderr,
        "result_data": {"mean": 42.5, "n": 100},
        "created_files": ["report.csv", "plot.png"],
        "modified_files": [],
        "geojson_refs": ["ref:geojson-123"],
        "artifacts": [
            {
                "workspace_path": "report.csv",
                "filename": "pyexec_report_1.csv",
                "ref_id": "ref:export/pyexec_report_1.csv",
                "download_url": "/api/v1/export/download/pyexec_report_1.csv",
                "media_type": "text/csv; charset=utf-8",
                "bytes": 256,
            }
        ],
    }
    slimmed = slim_tool_result(raw, json.dumps(raw, ensure_ascii=False), None)
    assert len(slimmed.encode("utf-8")) <= MSG_MAX_BYTES
    parsed = json.loads(slimmed)
    assert parsed["exit_code"] == 0
    assert parsed["timed_out"] is False
    assert parsed["stdout"] == long_stdout
    assert parsed["stderr"] == long_stderr
    assert parsed["result_data"] == {"mean": 42.5, "n": 100}
    assert parsed["geojson_refs"] == ["ref:geojson-123"]
    assert parsed["created_files"] == ["report.csv", "plot.png"]
    assert parsed["artifacts"][0]["ref_id"] == "ref:export/pyexec_report_1.csv"

    # Huge stdout/stderr/result_data still respect hard MSG_MAX_BYTES cap
    huge = {
        **raw,
        "stdout": "S" * 5000,
        "stderr": "E" * 5000,
        "result_data": {"rows": [{"k": "v" * 200} for _ in range(50)]},
    }
    huge_slimmed = slim_tool_result(huge, json.dumps(huge, ensure_ascii=False), None)
    assert len(huge_slimmed.encode("utf-8")) <= MSG_MAX_BYTES
    huge_parsed = json.loads(huge_slimmed)
    assert huge_parsed.get("stdout_truncated") is True
    assert huge_parsed.get("stderr_truncated") is True

    # python_workspace read/list preservation
    ws_read = {
        "success": True,
        "ok": True,
        "action": "read",
        "path": "helper.py",
        "content": "def f():\n    return 123\n" * 10,
        "bytes": 190,
        "truncated": False,
        "summary": "Read helper.py (190 of 190 bytes).",
    }
    ws_slim = json.loads(slim_tool_result(ws_read, json.dumps(ws_read), None))
    assert ws_slim["action"] == "read"
    assert ws_slim["path"] == "helper.py"
    assert "def f():" in ws_slim["content"]


def test_slim_tool_result_sanitizes_nonfinite_floats_to_strict_json() -> None:
    nan_summary = {
        "summary": "Python 执行成功",
        "exit_code": 0,
        "timed_out": False,
        "result_data": {"nan": float("nan"), "inf": float("inf"), "ninf": float("-inf"), "ok": 1.5},
    }
    out_summary = slim_tool_result(nan_summary, "", None)
    assert "NaN" not in out_summary and "Infinity" not in out_summary
    parsed_summary = json.loads(out_summary, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    assert parsed_summary["result_data"] == {"nan": None, "inf": None, "ninf": None, "ok": 1.5}

    # Fast-path dict without summary containing non-finite floats must also emit strict JSON
    nan_fast = {"value": float("nan"), "nested": [float("inf"), 2.0]}
    out_fast = slim_tool_result(nan_fast, json.dumps(nan_fast), None)
    assert "NaN" not in out_fast and "Infinity" not in out_fast
    parsed_fast = json.loads(out_fast, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    assert parsed_fast == {"value": None, "nested": [None, 2.0]}
