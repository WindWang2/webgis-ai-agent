"""Adversarial & empirical regression tests for isolated Python execution."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from fastapi.responses import JSONResponse
import pytest

from app.core.config import settings
from app.services import export_storage
from app.services.llm_result_formatter import MSG_MAX_BYTES, slim_tool_result
from app.services.python_exec import (
    PythonExecLimits,
    list_files,
    read_text_file,
    run_python_in_session,
    workspace_snapshot,
)
from app.services.python_exec.staging import prune_staged_inputs
from app.services.python_exec.workspace import ensure_workspace
from app.services.session_data import session_data_manager


@pytest.fixture
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    receipts: OrderedDict[str, str] = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", receipts)
    return data_dir


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_uint32(0)
            if not k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _assert_strict_json(value: object) -> str:
    dumped = json.dumps(value, ensure_ascii=False, allow_nan=False)

    def _reject(token: str) -> None:
        raise ValueError(f"Non-standard JSON token emitted: {token!r}")

    json.loads(dumped, parse_constant=_reject)
    return dumped


@pytest.mark.asyncio
async def test_utf8_stdio_and_raw_non_utf8_bytes_under_isolated_mode(
    isolated_data_dir: Path,
) -> None:
    """Bug #1 regression: -I ignores PYTHONIOENCODING, so -X utf8 + reconfigure must hold."""
    sid = f"adv-utf8-{uuid.uuid4().hex[:8]}"
    code = """
import sys
sys.stdout.buffer.write(b"RAW_OUT_\\xff\\xfe\\x80\\x81_END\\n")
sys.stdout.buffer.flush()
sys.stderr.buffer.write(b"RAW_ERR_\\xff\\xc3\\x28_END\\n")
sys.stderr.buffer.flush()
print("中文输出 🚀📊🌍")
RESULT = {
    "stdout_enc": (sys.stdout.encoding or "").lower(),
    "stderr_enc": (sys.stderr.encoding or "").lower(),
}
"""
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, f"Expected ok=True, got err={outcome.error_message!r} stderr={outcome.stderr!r}"
    assert isinstance(outcome.result_data, dict)
    assert outcome.result_data["stdout_enc"] == "utf-8"
    assert outcome.result_data["stderr_enc"] == "utf-8"
    assert "中文输出 🚀📊🌍" in outcome.stdout
    assert "\ufffd" in outcome.stdout
    assert "\ufffd" in outcome.stderr
    _assert_strict_json(
        {
            "stdout": outcome.stdout,
            "stderr": outcome.stderr,
            "result_data": outcome.result_data,
        }
    )


@pytest.mark.asyncio
async def test_scientific_result_nat_na_and_strict_json(
    isolated_data_dir: Path,
) -> None:
    """Bug #2 regression: pd.NaT / pd.NA / NaN / Inf / geopandas serialize as strict JSON."""
    sid = f"adv-sci-{uuid.uuid4().hex[:8]}"
    code = """
from decimal import Decimal
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely.geometry as sg

df = pd.DataFrame({
    "ts": [pd.Timestamp("2025-01-01T12:00:00Z"), pd.NaT],
    "val": [1.5, float("nan")],
    "inf_val": [float("inf"), float("-inf")],
    "nullable_int": pd.Series([10, pd.NA], dtype="Int64"),
})
pt = sg.Point(116.4, 39.9)
gs = gpd.GeoSeries([pt], crs="EPSG:4326")
gdf = gpd.GeoDataFrame({"name": ["station"], "geometry": [pt]}, crs="EPSG:4326")

deep = float("nan")
for _ in range(10):
    deep = {"nested": deep}

RESULT = {
    "py_nan": float("nan"),
    "py_inf": float("inf"),
    "py_ninf": float("-inf"),
    "np_nan": np.nan,
    "np_int64": np.int64(42),
    "np_bool": np.bool_(True),
    "np_arr": np.array([1.0, np.nan, np.inf, -np.inf]),
    "dec_nan": Decimal("NaN"),
    "pd_nat": pd.NaT,
    "pd_na": pd.NA,
    "df": df,
    "ser": pd.Series([1.0, pd.NaT, np.nan], name="s1"),
    "shapely_pt": pt,
    "geoseries": gs,
    "gdf": gdf,
    "deep": deep,
}
"""
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, f"Expected ok=True, got err={outcome.error_message!r} stderr={outcome.stderr!r}"
    rd = outcome.result_data
    assert isinstance(rd, dict)
    assert rd["py_nan"] is None
    assert rd["py_inf"] is None
    assert rd["py_ninf"] is None
    assert rd["np_nan"] is None
    assert rd["np_int64"] == 42 and type(rd["np_int64"]) is int
    assert rd["np_bool"] is True
    assert rd["np_arr"] == [1.0, None, None, None]
    assert rd["dec_nan"] is None
    assert rd["pd_nat"] is None
    assert rd["pd_na"] is None
    assert rd["df"]["rows"][1]["ts"] is None
    assert rd["df"]["rows"][1]["val"] is None
    assert rd["df"]["rows"][1]["inf_val"] is None
    assert rd["df"]["rows"][1]["nullable_int"] is None

    _assert_strict_json(rd)
    resp = JSONResponse(content=rd)
    assert isinstance(resp.body, bytes)


def test_slim_tool_result_sanitizes_nonfinite_floats_to_strict_json() -> None:
    """Bug #3 regression: slim_tool_result must convert NaN/Inf to null and reject non-JSON tokens."""
    def _reject(token: str) -> None:
        raise AssertionError(f"Invalid JSON token emitted by slim_tool_result: {token!r}")

    raw_summary = {
        "success": True,
        "ok": True,
        "exit_code": 0,
        "timed_out": False,
        "summary": "ok",
        "stdout": "done",
        "stderr": "",
        "result_data": {
            "x": float("nan"),
            "y": float("inf"),
            "z": [1.0, float("-inf")],
        },
        "quality_evidence": {"r2": float("nan")},
    }
    slimmed_summary = slim_tool_result(raw_summary, "{}", None)
    assert len(slimmed_summary.encode("utf-8")) <= MSG_MAX_BYTES

    parsed_summary = json.loads(slimmed_summary, parse_constant=_reject)
    assert parsed_summary["result_data"]["x"] is None
    assert parsed_summary["result_data"]["y"] is None
    assert parsed_summary["result_data"]["z"] == [1.0, None]
    assert parsed_summary["quality_evidence"]["r2"] is None

    # Non-summary short dict containing non-finite float must also not bypass sanitization
    raw_plain = {"extra_metric": float("nan"), "limit": float("inf")}
    slimmed_plain = slim_tool_result(raw_plain, json.dumps(raw_plain), None)
    parsed_plain = json.loads(slimmed_plain, parse_constant=_reject)
    assert parsed_plain == {"extra_metric": None, "limit": None}


@pytest.mark.asyncio
async def test_orphaned_grandchild_holding_pipes_does_not_false_timeout_or_lock_workspace(
    isolated_data_dir: Path,
) -> None:
    """Bug #4 regression: parent exits 0 immediately after spawning child inheriting stdout/stderr."""
    sid = f"adv-orphan-{uuid.uuid4().hex[:8]}"
    ws = ensure_workspace(sid)
    code = """
import subprocess, sys
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
Path("grandchild.pid").write_text(str(child.pid), encoding="utf-8")
print("parent-exiting", flush=True)
"""
    started = time.monotonic()
    outcome = await run_python_in_session(sid, code=code, timeout_s=10)
    elapsed = time.monotonic() - started

    assert outcome.ok, f"Expected ok=True, got code={outcome.error_code} err={outcome.error_message}"
    assert outcome.timed_out is False
    assert outcome.exit_code == 0
    assert "parent-exiting" in outcome.stdout
    assert elapsed < 3.0, f"Parent exited immediately; run took too long ({elapsed:.2f}s)"

    grandchild_pid = int((ws / "grandchild.pid").read_text(encoding="utf-8").strip())
    # Give OS a tiny moment after job/tree kill to reap handle before asserting dead & unlocked.
    for _ in range(10):
        if not _is_pid_alive(grandchild_pid):
            break
        await asyncio.sleep(0.05)
    assert not _is_pid_alive(grandchild_pid), f"Grandchild pid={grandchild_pid} leaked alive!"

    # Workspace directory must not be locked by an orphaned grandchild holding cwd.
    shutil.rmtree(ws)
    assert not ws.exists()


@pytest.mark.asyncio
async def test_cancelled_execution_kills_process_tree_and_releases_lock(
    isolated_data_dir: Path,
) -> None:
    """Cancelling an in-flight run kills child/grandchild and leaves session lock usable."""
    sid = f"adv-cancel-{uuid.uuid4().hex[:8]}"
    ws = ensure_workspace(sid)
    code = """
import os, subprocess, sys, time
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
Path("pids.txt").write_text(f"{os.getpid()},{child.pid}", encoding="utf-8")
time.sleep(30)
"""
    task = asyncio.create_task(run_python_in_session(sid, code=code, timeout_s=30))
    pid_file = ws / "pids.txt"
    for _ in range(100):
        if pid_file.is_file() and "," in pid_file.read_text(encoding="utf-8"):
            break
        await asyncio.sleep(0.05)
    assert pid_file.is_file(), "Timed out waiting for child PID file"
    parent_pid_str, child_pid_str = pid_file.read_text(encoding="utf-8").strip().split(",", 1)
    parent_pid, child_pid = int(parent_pid_str), int(child_pid_str)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    for _ in range(20):
        if not _is_pid_alive(parent_pid) and not _is_pid_alive(child_pid):
            break
        await asyncio.sleep(0.05)
    assert not _is_pid_alive(parent_pid)
    assert not _is_pid_alive(child_pid)

    # Lock must be released cleanly so subsequent work succeeds immediately.
    follow_up = await run_python_in_session(sid, code="RESULT = {'recovered': True}")
    assert follow_up.ok
    assert follow_up.result_data == {"recovered": True}


@pytest.mark.asyncio
async def test_workspace_ntfs_junction_and_symlink_blocked(
    isolated_data_dir: Path,
    tmp_path: Path,
) -> None:
    """Reparse points / NTFS junctions / symlinks cannot leak files via list, read, snapshot, or artifacts."""
    sid = f"adv-link-{uuid.uuid4().hex[:8]}"
    ws = ensure_workspace(sid)
    outside = tmp_path / "outside_secret"
    outside.mkdir(parents=True, exist_ok=True)
    secret_file = outside / "secret.csv"
    secret_file.write_text("col\nsecret_val\n", encoding="utf-8")

    link_path = ws / "ext_link"
    created_link = False
    if sys.platform == "win32":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(outside)],
            capture_output=True,
            text=True,
        )
        created_link = proc.returncode == 0
    if not created_link:
        try:
            os.symlink(outside, link_path, target_is_directory=True)
            created_link = True
        except (OSError, NotImplementedError):
            pytest.skip("OS user lacks junction/symlink creation capability")

    listing = list_files(ws)
    assert listing.ok
    assert all("secret.csv" not in entry.path for entry in listing.files)

    snap = workspace_snapshot(ws)
    assert all("secret.csv" not in key for key in snap)

    read_res = read_text_file(ws, "ext_link/secret.csv")
    assert not read_res.ok
    assert read_res.error_code == "VALIDATION_ERROR"

    # Also ensure prune_staged_inputs unlinks an internal link without deleting external target!
    inputs_link = ws / "_inputs" / "evil_junction"
    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(inputs_link), str(outside)],
            check=True,
            capture_output=True,
        )
    else:
        os.symlink(outside, inputs_link, target_is_directory=True)

    pruned = prune_staged_inputs(ws)
    assert pruned >= 1
    assert secret_file.is_file(), "prune_staged_inputs must NOT delete external junction target contents!"


@pytest.mark.asyncio
async def test_same_session_concurrent_executions_serialized_cleanly(
    isolated_data_dir: Path,
) -> None:
    """Concurrent calls on the same session serialize cleanly without _inputs/manifest collisions."""
    sid = f"adv-same-sess-{uuid.uuid4().hex[:8]}"
    ref_a = await session_data_manager.store(sid, {"tag": "ALPHA", "n": 11}, prefix="data")
    ref_b = await session_data_manager.store(sid, {"tag": "BETA", "n": 22}, prefix="data")

    try:
        def _build_code(ref_id: str, out_name: str) -> str:
            return (
                "import json, time\n"
                "from pathlib import Path\n"
                "time.sleep(0.15)\n"
                "manifest = json.load(open('_inputs/manifest.json', encoding='utf-8'))['inputs']\n"
                f"assert {ref_id!r} in manifest, f'Missing ref in manifest: {{list(manifest)}}'\n"
                f"payload = json.load(open(manifest[{ref_id!r}]['relative_path'], encoding='utf-8'))\n"
                f"Path({out_name!r}).write_text(json.dumps(payload), encoding='utf-8')\n"
                "RESULT = {'tag': payload['tag'], 'n': payload['n'], 'manifest_keys': sorted(manifest)}\n"
            )

        res_a, res_b = await asyncio.gather(
            run_python_in_session(
                sid,
                code=_build_code(ref_a, "out_a.json"),
                input_refs=[ref_a],
            ),
            run_python_in_session(
                sid,
                code=_build_code(ref_b, "out_b.json"),
                input_refs=[ref_b],
            ),
        )
        assert res_a.ok, res_a.stderr or res_a.error_message
        assert res_b.ok, res_b.stderr or res_b.error_message
        assert res_a.result_data == {"tag": "ALPHA", "n": 11, "manifest_keys": [ref_a]}
        assert res_b.result_data == {"tag": "BETA", "n": 22, "manifest_keys": [ref_b]}
        assert {a.workspace_path for a in res_a.artifacts} >= {"out_a.json"}
        assert {a.workspace_path for a in res_b.artifacts} >= {"out_b.json"}
    finally:
        await session_data_manager.clear_session(sid)


@pytest.mark.asyncio
async def test_multirun_inputs_staging_does_not_brick_quota(
    isolated_data_dir: Path,
) -> None:
    """Staged _inputs/ files from Run 1 must not brick Run 2 under tight workspace quotas."""
    sid = f"adv-quota-inputs-{uuid.uuid4().hex[:8]}"
    ref_1 = await session_data_manager.store(sid, {"run": 1}, prefix="data")
    ref_2 = await session_data_manager.store(sid, {"run": 2}, prefix="data")
    tight_limits = PythonExecLimits(max_workspace_files=2, max_workspace_bytes=4096)

    try:
        # Run 1 stages 2 files inside _inputs/ (<slug>.json + manifest.json) == max_workspace_files (2)
        run1 = await run_python_in_session(
            sid,
            code="RESULT = {'run': 1}",
            input_refs=[ref_1],
            limits=tight_limits,
        )
        assert run1.ok, run1.error_message

        # Run 2 without input_refs prunes old _inputs/ and succeeds instead of bricking on quota.
        run2 = await run_python_in_session(
            sid,
            code="RESULT = {'run': 2}",
            limits=tight_limits,
        )
        assert run2.ok, run2.error_message
        assert run2.result_data == {"run": 2}

        # Run 3 staging a new ref also succeeds under the same 2-file limit.
        run3 = await run_python_in_session(
            sid,
            code=(
                "import json\n"
                "manifest = json.load(open('_inputs/manifest.json', encoding='utf-8'))['inputs']\n"
                f"data = json.load(open(manifest[{ref_2!r}]['relative_path'], encoding='utf-8'))\n"
                "RESULT = data\n"
            ),
            input_refs=[ref_2],
            limits=tight_limits,
        )
        assert run3.ok, run3.error_message
        assert run3.result_data == {"run": 2}
    finally:
        await session_data_manager.clear_session(sid)


def _outcome_text(outcome: object) -> str:
    parts = [
        getattr(outcome, "stdout", "") or "",
        getattr(outcome, "stderr", "") or "",
        getattr(outcome, "error_message", "") or "",
        str(getattr(outcome, "result_data", "")),
    ]
    return "\n".join(parts)


@pytest.mark.asyncio
async def test_sandbox_denies_open_outside_session_workspace(
    isolated_data_dir: Path,
) -> None:
    """User code must not read a sentinel that lives outside the session workspace."""
    secret = "SENTINEL_OUTSIDE_WORKSPACE_9f3a"
    outside = isolated_data_dir.parent / "outside_sentinel.txt"
    outside.write_text(secret, encoding="utf-8")
    sid = f"adv-open-out-{uuid.uuid4().hex[:8]}"
    code = (
        "error_type = None\n"
        "leaked = False\n"
        "try:\n"
        f"    with open({str(outside)!r}, encoding='utf-8') as handle:\n"
        "        leaked = handle.read() == "
        f"{secret!r}\n"
        "except Exception as exc:\n"
        "    error_type = type(exc).__name__\n"
        "RESULT = {'error_type': error_type, 'leaked': leaked}\n"
    )
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, outcome.stderr or outcome.error_message
    assert outcome.result_data == {"error_type": "PermissionError", "leaked": False}
    assert secret not in _outcome_text(outcome)


@pytest.mark.asyncio
async def test_sandbox_allows_read_inside_session_workspace(
    isolated_data_dir: Path,
) -> None:
    """A file written inside the session workspace remains readable."""
    sid = f"adv-open-in-{uuid.uuid4().hex[:8]}"
    ws = ensure_workspace(sid)
    inside_text = "INSIDE_WORKSPACE_OK_9f3a"
    (ws / "note.txt").write_text(inside_text, encoding="utf-8")
    outcome = await run_python_in_session(
        sid,
        code=(
            "with open('note.txt', encoding='utf-8') as handle:\n"
            "    RESULT = {'data': handle.read()}\n"
        ),
    )
    assert outcome.ok, outcome.stderr or outcome.error_message
    assert outcome.result_data == {"data": inside_text}


@pytest.mark.asyncio
async def test_sandbox_rlimit_hard_cap_cannot_be_raised_to_infinity(
    isolated_data_dir: Path,
) -> None:
    """User code must not restore an infinite hard AS or FSIZE limit."""
    if sys.platform == "win32":
        pytest.skip("POSIX rlimits are not enforced on Windows")
    sid = f"adv-rlimit-{uuid.uuid4().hex[:8]}"
    code = """
import resource
inf = resource.RLIM_INFINITY
out = {}
for name in ("RLIMIT_AS", "RLIMIT_FSIZE"):
    res = getattr(resource, name)
    err = None
    try:
        resource.setrlimit(res, (inf, inf))
    except (ValueError, OSError) as exc:
        err = type(exc).__name__
    _soft, hard = resource.getrlimit(res)
    out[name] = {"err": err, "hard": hard, "hard_infinite": hard == inf}
RESULT = out
"""
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, outcome.stderr or outcome.error_message
    assert isinstance(outcome.result_data, dict)
    for name in ("RLIMIT_AS", "RLIMIT_FSIZE"):
        slot = outcome.result_data[name]
        assert slot["hard_infinite"] is False
        assert slot["hard"] != -1


@pytest.mark.asyncio
async def test_sandbox_denies_socket_connect(isolated_data_dir: Path) -> None:
    """execute_python is network=False: socket connects are denied."""
    sid = f"adv-net-{uuid.uuid4().hex[:8]}"
    code = """
import socket
error_type = None
message = ""
try:
    socket.create_connection(("127.0.0.1", 9), timeout=1)
except Exception as exc:
    error_type = type(exc).__name__
    message = str(exc)
else:
    error_type = "connected"
RESULT = {"error_type": error_type, "message": message}
"""
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, outcome.stderr or outcome.error_message
    assert isinstance(outcome.result_data, dict)
    assert outcome.result_data["error_type"] == "PermissionError"
    assert "network" in str(outcome.result_data["message"])
