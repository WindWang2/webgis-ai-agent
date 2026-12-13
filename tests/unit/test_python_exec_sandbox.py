"""Unit tests for the isolated Python execution sandbox runtime (Milestone 1)."""
from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import database as core_database
from app.core.config import settings
from app.models.upload import UploadRecord
from app.services import artifact_registry, export_storage
from app.services.python_exec import (
    PythonExecLimits,
    WorkspaceError,
    compute_workspace_usage,
    delete_file,
    enforce_workspace_quota,
    ensure_workspace,
    list_files,
    read_text_file,
    resolve_workspace_path,
    run_python_in_session,
    stage_inputs,
    workspace_snapshot,
    write_text_file,
)
from app.services.session_data import session_data_manager
from app.services.session_data_protocol import UNAVAILABLE_REF_PREFIX


@pytest.fixture
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    return data_dir


@pytest.fixture
def isolated_upload_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sessionmaker:
    db_path = tmp_path / "uploads_test.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    UploadRecord.__table__.create(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine)
    monkeypatch.setattr(core_database, "SessionLocal", TestingSessionLocal)
    yield TestingSessionLocal
    engine.dispose()


def test_workspace_path_containment_blocks_traversal_and_absolute(
    isolated_data_dir: Path,
) -> None:
    ws = ensure_workspace("sess-path-001")
    assert ws.is_dir()
    assert (ws / "_inputs").is_dir()
    assert ws.is_relative_to(isolated_data_dir.resolve() / "python_workspaces")

    bad_paths = [
        "",
        "   ",
        ".",
        "../outside.py",
        "sub/../../outside.py",
        "/etc/passwd",
        "\\Windows\\System32\\drivers\\etc\\hosts",
        "C:\\temp\\evil.py",
        "D:relative_drive.py",
        "\\\\server\\share\\file.py",
        "bad\x00name.py",
        "_inputs/injected.json",
        "__pycache__/mod.pyc",
    ]
    for bad in bad_paths:
        with pytest.raises(WorkspaceError):
            resolve_workspace_path(ws, bad, allow_internal=False)

    valid = resolve_workspace_path(ws, "scripts/helper.py")
    assert valid == ws / "scripts" / "helper.py"


def test_workspace_symlink_escape_rejected(
    isolated_data_dir: Path,
    tmp_path: Path,
) -> None:
    import subprocess
    import sys

    ws = ensure_workspace("sess-symlink-001")
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("top-secret", encoding="utf-8")

    escape_link = ws / "escape_link"
    symlink_supported = True
    try:
        os.symlink(outside_dir, escape_link, target_is_directory=True)
    except (OSError, NotImplementedError):
        symlink_supported = False
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(escape_link), str(outside_dir)],
                check=True,
                capture_output=True,
            )
        else:
            pytest.skip("OS user lacks symlink privilege")

    with pytest.raises(WorkspaceError):
        resolve_workspace_path(ws, "escape_link/secret.txt", allow_internal=True)

    if symlink_supported:
        dangling_link = ws / "dangling_escape.txt"
        os.symlink(outside_dir / "nonexistent.txt", dangling_link)
        with pytest.raises(WorkspaceError):
            resolve_workspace_path(ws, "dangling_escape.txt", allow_internal=True)


def test_workspace_crud_and_quota(isolated_data_dir: Path) -> None:
    ws = ensure_workspace("sess-crud-001")
    limits = PythonExecLimits(max_workspace_files=2, max_workspace_bytes=120)

    w1 = write_text_file(ws, "a.py", "print('a')\n", limits=limits)
    assert w1.ok and w1.path == "a.py"

    w2 = write_text_file(ws, "sub/b.txt", "hello world", limits=limits)
    assert w2.ok and w2.path == "sub/b.txt"

    # Third file exceeds max_workspace_files=2
    w3 = write_text_file(ws, "c.txt", "x", limits=limits)
    assert not w3.ok
    assert w3.error_code == "WORKSPACE_QUOTA_EXCEEDED"

    # Oversized overwrite exceeds max_workspace_bytes=120
    w_big = write_text_file(ws, "a.py", "x" * 200, limits=limits)
    assert not w_big.ok
    assert w_big.error_code == "WORKSPACE_QUOTA_EXCEEDED"

    listing = list_files(ws)
    assert listing.ok
    assert [f.path for f in listing.files] == ["a.py", "sub/b.txt"]

    read_res = read_text_file(ws, "sub/b.txt", max_bytes=256)
    assert read_res.ok
    assert read_res.content == "hello world"
    assert not read_res.truncated

    # Writing/deleting inside _inputs/ is denied
    blocked_write = write_text_file(ws, "_inputs/hack.json", "{}")
    assert not blocked_write.ok
    blocked_del = delete_file(ws, "_inputs/hack.json")
    assert not blocked_del.ok

    deleted = delete_file(ws, "sub/b.txt")
    assert deleted.ok
    assert [f.path for f in list_files(ws).files] == ["a.py"]

    count, total_bytes = enforce_workspace_quota(ws, limits)
    assert count == 1
    assert total_bytes < 120


@pytest.mark.asyncio
async def test_subprocess_env_and_import_isolation(
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_vars = {
        "JWT_SECRET_KEY": "super-secret-jwt-value-for-test",
        "LLM_API_KEY": "sk-test-secret-api-key-1234567890",
        "OPENAI_API_KEY": "sk-proj-secret-openai-9999999999",
        "WEBGIS_BRIDGE_SECRET": "bridge-secret-value",
        "DATABASE_URL": "postgresql://admin:superpass@db.internal:5432/prod",
        "HTTP_PROXY": "http://proxy.internal:8080",
        "HTTPS_PROXY": "http://proxy.internal:8443",
    }
    for k, v in secret_vars.items():
        monkeypatch.setenv(k, v)

    ws = ensure_workspace("sess-env-001")
    # Put a .env inside workspace cwd; sandbox must still have WEBGIS_EXTENSION_WORKER=1
    (ws / ".env").write_text("SECRET_FROM_DOTENV=leak\n", encoding="utf-8")

    code = """
import json, os, sys
leaked = [k for k in [
    "JWT_SECRET_KEY", "LLM_API_KEY", "OPENAI_API_KEY",
    "WEBGIS_BRIDGE_SECRET", "DATABASE_URL", "HTTP_PROXY", "HTTPS_PROXY",
    "SECRET_FROM_DOTENV",
] if k in os.environ]
try:
    import app.core.config
    app_imported = True
except ModuleNotFoundError:
    app_imported = False

import numpy as np
RESULT = {
    "leaked": leaked,
    "worker_flag": os.environ.get("WEBGIS_EXTENSION_WORKER"),
    "no_usersite": os.environ.get("PYTHONNOUSERSITE"),
    "mpl_backend": os.environ.get("MPLBACKEND"),
    "cwd": os.getcwd(),
    "app_imported": app_imported,
    "numpy_mean": float(np.mean([1, 2, 3])),
    "home_inside_ws": os.path.realpath(os.environ["HOME"]).startswith(os.path.realpath(os.getcwd())),
}
"""
    outcome = await run_python_in_session("sess-env-001", code=code)
    assert outcome.ok, f"Expected ok=True, got stderr={outcome.stderr!r}, err={outcome.error_message!r}"
    assert isinstance(outcome.result_data, dict)
    assert outcome.result_data["leaked"] == []
    assert outcome.result_data["worker_flag"] == "1"
    assert outcome.result_data["no_usersite"] == "1"
    assert outcome.result_data["mpl_backend"] == "Agg"
    assert outcome.result_data["app_imported"] is False
    assert outcome.result_data["numpy_mean"] == pytest.approx(2.0)
    assert outcome.result_data["home_inside_ws"] is False


@pytest.mark.asyncio
async def test_multifile_import_args_and_result_capture(isolated_data_dir: Path) -> None:
    ws = ensure_workspace("sess-multi-001")
    write_text_file(
        ws,
        "helper.py",
        "def compute(x: int) -> int:\n    return x * x + 1\n",
    )

    code = """
import math, sys
import numpy as np
import pandas as pd
import helper

val = int(sys.argv[1])
df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
print(f"arg={val} flag={sys.argv[2]}")
RESULT = {
    "computed": helper.compute(val),
    "arr": np.array([10, 20]),
    "df": df,
    "nan_val": float("nan"),
}
"""
    outcome = await run_python_in_session(
        "sess-multi-001",
        code=code,
        save_as="main.py",
        args=["7", "--mode=fast"],
        timeout_s=60,
    )
    assert outcome.ok, outcome.stderr
    assert outcome.script == "main.py"
    assert "arg=7 flag=--mode=fast" in outcome.stdout
    assert isinstance(outcome.result_data, dict)
    assert outcome.result_data["computed"] == 50
    assert outcome.result_data["arr"] == [10, 20]
    assert outcome.result_data["nan_val"] is None
    assert outcome.result_data["df"]["shape"] == [2, 2]

    # Now re-run the saved script directly via script_path + _outputs/result.json fallback
    write_text_file(
        ws,
        "fallback_job.py",
        """
import json
from pathlib import Path
Path("_outputs").mkdir(exist_ok=True)
Path("_outputs/result.json").write_text(json.dumps({"from_file": True, "sum": 42}), encoding="utf-8")
""",
    )
    fallback_outcome = await run_python_in_session(
        "sess-multi-001",
        script_path="fallback_job.py",
        timeout_s=60,
    )
    assert fallback_outcome.ok, fallback_outcome.stderr
    assert fallback_outcome.result_data == {"from_file": True, "sum": 42}


@pytest.mark.asyncio
async def test_runtime_exception_returns_sanitized_error(isolated_data_dir: Path) -> None:
    outcome = await run_python_in_session(
        "sess-err-001",
        code="x = 1 / 0\n",
    )
    assert not outcome.ok
    assert outcome.exit_code != 0
    assert not outcome.timed_out
    assert outcome.error_code == "PYTHON_EXECUTION_ERROR"
    assert "ZeroDivisionError" in outcome.stderr
    assert "ZeroDivisionError" in (outcome.error_message or "")
    assert outcome.correction_hint


@pytest.mark.asyncio
async def test_timeout_kills_runaway_process_tree(isolated_data_dir: Path) -> None:
    started = time.monotonic()
    outcome = await run_python_in_session(
        "sess-timeout-001",
        code="""
import time
while True:
    time.sleep(0.2)
""",
        timeout_s=2,
    )
    elapsed = time.monotonic() - started
    assert not outcome.ok
    assert outcome.timed_out is True
    assert outcome.error_code == "PYTHON_TIMEOUT"
    assert elapsed < 10.0


@pytest.mark.asyncio
async def test_stdout_spam_is_bounded_without_hanging(isolated_data_dir: Path) -> None:
    limits = PythonExecLimits(max_stdout_bytes=4096, default_timeout_s=5)
    # Finite excess (64 KiB) succeeds with truncation
    finite_outcome = await run_python_in_session(
        "sess-spam-001",
        code="print('A' * 65536)\n",
        limits=limits,
    )
    assert finite_outcome.ok
    assert finite_outcome.stdout_truncated is True
    assert len(finite_outcome.stdout.encode("utf-8")) <= 4096

    # Infinite spam is killed quickly without OOM or waiting for full timeout
    started = time.monotonic()
    flood_outcome = await run_python_in_session(
        "sess-spam-002",
        code="while True:\n    print('SPAM_' * 512)\n",
        limits=limits,
        timeout_s=10,
    )
    elapsed = time.monotonic() - started
    assert not flood_outcome.ok
    assert flood_outcome.stdout_truncated is True
    assert len(flood_outcome.stdout.encode("utf-8")) <= 4096
    assert elapsed < 6.0


@pytest.mark.asyncio
async def test_staging_enforces_session_ownership_and_writes_manifest(
    isolated_data_dir: Path,
    isolated_upload_db: sessionmaker,
) -> None:
    owner_sid = "sess-stage-owner"
    other_sid = "sess-stage-other"

    geojson_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                "properties": {"name": "Beijing"},
            }
        ],
    }
    own_ref = await session_data_manager.store(owner_sid, geojson_fc, prefix="geojson")
    other_ref = await session_data_manager.store(other_sid, {"secret": 123}, prefix="data")

    # Create upload files & DB rows
    upload_dir = isolated_data_dir / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    own_csv = upload_dir / "own_points.csv"
    own_csv.write_text("id,val\n1,10\n2,20\n", encoding="utf-8")
    other_csv = upload_dir / "other_secret.csv"
    other_csv.write_text("id,secret\n1,999\n", encoding="utf-8")

    with isolated_upload_db() as db:
        own_rec = UploadRecord(
            filename="uploads/own_points.csv",
            original_name="points.csv",
            file_type="vector",
            format="csv",
            file_size=own_csv.stat().st_size,
            session_id=owner_sid,
        )
        other_rec = UploadRecord(
            filename="uploads/other_secret.csv",
            original_name="secret.csv",
            file_type="vector",
            format="csv",
            file_size=other_csv.stat().st_size,
            session_id=other_sid,
        )
        db.add_all([own_rec, other_rec])
        db.commit()
        own_upload_id = int(own_rec.id)
        other_upload_id = int(other_rec.id)

    # Cross-session session_data ref fails closed
    cross_ref_outcome = await run_python_in_session(
        owner_sid,
        code="print('should not run')\n",
        input_refs=[other_ref],
    )
    assert not cross_ref_outcome.ok
    assert cross_ref_outcome.error_code == "INPUT_REF_NOT_FOUND"

    # Unavailable sentinel ref fails closed
    ws = ensure_workspace(owner_sid)
    with pytest.raises(Exception) as exc_info:
        await stage_inputs(owner_sid, ws, [f"{UNAVAILABLE_REF_PREFIX}abc"], PythonExecLimits())
    assert "unavailable" in str(exc_info.value).lower()

    # Cross-session upload fails closed
    cross_upload_outcome = await run_python_in_session(
        owner_sid,
        code="print('should not run')\n",
        input_refs=[f"upload:{other_upload_id}"],
    )
    assert not cross_upload_outcome.ok
    assert cross_upload_outcome.error_code == "UPLOAD_NOT_FOUND"

    # Authorized refs & upload stage cleanly and are readable in subprocess
    ok_outcome = await run_python_in_session(
        owner_sid,
        code=f"""
import json, pandas as pd
manifest = json.load(open("_inputs/manifest.json", encoding="utf-8"))
fc = json.load(open(manifest["inputs"]["{own_ref}"]["relative_path"], encoding="utf-8"))
df = pd.read_csv(manifest["inputs"]["upload:{own_upload_id}"]["relative_path"])
RESULT = {{
    "feature_count": len(fc["features"]),
    "csv_sum": int(df["val"].sum()),
    "manifest_keys": sorted(manifest["inputs"].keys()),
}}
""",
        input_refs=[own_ref, f"upload:{own_upload_id}"],
    )
    assert ok_outcome.ok, ok_outcome.stderr
    assert len(ok_outcome.staged_inputs) == 2
    assert isinstance(ok_outcome.result_data, dict)
    assert ok_outcome.result_data["feature_count"] == 1
    assert ok_outcome.result_data["csv_sum"] == 30
    assert sorted(ok_outcome.result_data["manifest_keys"]) == sorted([own_ref, f"upload:{own_upload_id}"])


@pytest.mark.asyncio
async def test_artifacts_exported_registered_with_geojson_ref_and_preview_image(
    isolated_data_dir: Path,
) -> None:
    sid = "sess-artifacts-001"
    # Minimal 1x1 valid PNG bytes
    tiny_png_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

    code = f"""
import base64, json
from pathlib import Path

Path("summary.csv").write_text("city,score\\nBeijing,95\\nShanghai,92\\n", encoding="utf-8")
Path("report.json").write_text(json.dumps({{"avg": 93.5}}), encoding="utf-8")
Path("chart.png").write_bytes(base64.b64decode("{tiny_png_b64}"))
Path("points.geojson").write_text(
    json.dumps({{
        "type": "FeatureCollection",
        "features": [{{
            "type": "Feature",
            "geometry": {{"type": "Point", "coordinates": [116.4, 39.9]}},
            "properties": {{"city": "Beijing"}}
        }}]
    }}),
    encoding="utf-8",
)
RESULT = {{"done": True}}
"""
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, outcome.stderr
    assert set(outcome.created_files) == {"chart.png", "points.geojson", "report.json", "summary.csv"}
    assert len(outcome.artifacts) == 4

    by_ws_path = {a.workspace_path: a for a in outcome.artifacts}
    assert set(by_ws_path.keys()) == {"chart.png", "points.geojson", "report.json", "summary.csv"}

    for art in outcome.artifacts:
        assert art.ref_id.startswith("ref:export/pyexec_")
        assert "/api/v1/export/download/" in art.download_url
        exported_path = isolated_data_dir / "exports" / art.filename
        assert exported_path.is_file()
        assert export_storage.get_export_owner(art.filename) == f"session:{sid}"

        reg = await artifact_registry.get_artifact(sid, art.ref_id)
        assert reg is not None
        assert reg.artifact_type == "map_export"
        assert reg.producer_tool == "execute_python"

    assert len(outcome.geojson_refs) == 1
    gref = outcome.geojson_refs[0]
    assert gref.startswith("ref:geojson-")
    assert by_ws_path["points.geojson"].geojson_ref == gref
    stored_fc = await session_data_manager.get(sid, gref)
    assert isinstance(stored_fc, dict)
    assert stored_fc["type"] == "FeatureCollection"
    assert len(stored_fc["features"]) == 1

    assert len(outcome.result_images) == 1
    img = outcome.result_images[0]
    assert img["type"] == "image"
    assert img["mimeType"] == "image/png"
    assert base64.b64decode(img["data"]) == base64.b64decode(tiny_png_b64)


def test_junction_ignored_in_workspace_snapshot_usage_list_and_ensure(
    isolated_data_dir: Path,
    tmp_path: Path,
) -> None:
    ws = ensure_workspace("sess-junc-001")
    write_text_file(ws, "legit.txt", "ok")

    outside_dir = tmp_path / "outside_junc"
    outside_dir.mkdir()
    (outside_dir / "secret.csv").write_text("secret\n1\n", encoding="utf-8")

    link_path = ws / "linked_out"
    try:
        os.symlink(outside_dir, link_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(outside_dir)],
                check=True,
                capture_output=True,
            )
        else:
            pytest.skip("OS user lacks symlink privilege")

    snap = workspace_snapshot(ws)
    assert list(snap.keys()) == ["legit.txt"]

    listing = list_files(ws)
    assert [f.path for f in listing.files] == ["legit.txt"]

    count, total_bytes = compute_workspace_usage(ws)
    assert count == 1
    assert total_bytes == 2

    # External junction at _inputs must fail closed in ensure_workspace
    ws2 = ensure_workspace("sess-junc-002")
    inputs_dir = ws2 / "_inputs"
    inputs_dir.rmdir()
    try:
        os.symlink(outside_dir, inputs_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(inputs_dir), str(outside_dir)],
            check=True,
            capture_output=True,
        )
    with pytest.raises(WorkspaceError):
        ensure_workspace("sess-junc-002")


@pytest.mark.asyncio
async def test_same_session_concurrency_serializes_cleanly(
    isolated_data_dir: Path,
) -> None:
    sid = "sess-concurrent-001"
    # Both scripts read and increment counter.txt; serialization prevents lost updates or snapshot races.
    code_a = """
import time
from pathlib import Path
p = Path("counter.txt")
val = int(p.read_text(encoding="utf-8")) if p.exists() else 0
time.sleep(0.15)
p.write_text(str(val + 1), encoding="utf-8")
RESULT = {"step": "a", "new_val": val + 1}
"""
    code_b = """
from pathlib import Path
p = Path("counter.txt")
val = int(p.read_text(encoding="utf-8")) if p.exists() else 0
p.write_text(str(val + 10), encoding="utf-8")
RESULT = {"step": "b", "new_val": val + 10}
"""
    res_a, res_b = await asyncio.gather(
        run_python_in_session(sid, code=code_a, timeout_s=30),
        run_python_in_session(sid, code=code_b, timeout_s=30),
    )
    assert res_a.ok, res_a.stderr
    assert res_b.ok, res_b.stderr
    assert isinstance(res_a.result_data, dict)
    assert isinstance(res_b.result_data, dict)
    assert {res_a.result_data["new_val"], res_b.result_data["new_val"]} in ({1, 11}, {10, 11})


@pytest.mark.asyncio
async def test_multirun_inputs_pruned_without_bricking_quota(
    isolated_data_dir: Path,
) -> None:
    sid = "sess-prune-001"
    ref1 = await session_data_manager.store(sid, {"data": "A" * 600}, prefix="data")
    ref2 = await session_data_manager.store(sid, {"data": "B" * 600}, prefix="data")
    limits = PythonExecLimits(
        max_workspace_bytes=1600,
        max_workspace_files=8,
        default_timeout_s=30,
    )

    r1 = await run_python_in_session(
        sid,
        code="import json; RESULT = json.load(open('_inputs/manifest.json', encoding='utf-8'))['inputs']",
        input_refs=[ref1],
        limits=limits,
    )
    assert r1.ok, r1.error_message or r1.stderr

    # Second run with ref2 would fail quota if ref1 remained in _inputs/
    r2 = await run_python_in_session(
        sid,
        code="import json; RESULT = list(json.load(open('_inputs/manifest.json', encoding='utf-8'))['inputs'].keys())",
        input_refs=[ref2],
        limits=limits,
    )
    assert r2.ok, r2.error_message or r2.stderr
    assert r2.result_data == [ref2]


@pytest.mark.asyncio
async def test_utf8_stdio_nat_and_unpaired_surrogate_handled(
    isolated_data_dir: Path,
) -> None:
    code = """
import sys
import pandas as pd

print("地图分析 🌍✓")
RESULT = {
    "encoding": sys.stdout.encoding,
    "nat": pd.NaT,
    "na": pd.NA,
    "surrogate": "bad\\ud800char",
}
"""
    outcome = await run_python_in_session("sess-utf8-001", code=code, timeout_s=60)
    assert outcome.ok, outcome.error_message or outcome.stderr
    assert "地图分析 🌍✓" in outcome.stdout
    assert isinstance(outcome.result_data, dict)
    assert outcome.result_data["encoding"].lower().replace("-", "") == "utf8"
    assert outcome.result_data["nat"] is None
    assert outcome.result_data["na"] is None
    assert isinstance(outcome.result_data["surrogate"], str)


@pytest.mark.asyncio
async def test_orphaned_grandchild_holding_pipe_does_not_false_timeout(
    isolated_data_dir: Path,
) -> None:
    code = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
print("parent-finished", flush=True)
RESULT = {"parent_ok": True}
"""
    started = time.monotonic()
    outcome = await run_python_in_session("sess-orphan-001", code=code, timeout_s=10)
    elapsed = time.monotonic() - started
    assert outcome.ok, outcome.error_message or outcome.stderr
    assert not outcome.timed_out
    assert "parent-finished" in outcome.stdout
    assert outcome.result_data == {"parent_ok": True}
    assert elapsed < 5.0


@pytest.mark.asyncio
async def test_nonfinite_geojson_rejected_from_geojson_ref(
    isolated_data_dir: Path,
) -> None:
    code = """
from pathlib import Path
Path("bad.geojson").write_text(
    '{"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [NaN, 39.9]}, "properties": {}}]}',
    encoding="utf-8",
)
"""
    outcome = await run_python_in_session("sess-nan-geojson-001", code=code)
    assert outcome.ok, outcome.stderr
    assert outcome.geojson_refs == []
    assert len(outcome.artifacts) == 1
    assert outcome.artifacts[0].geojson_ref is None
