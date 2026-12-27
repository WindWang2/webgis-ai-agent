"""R4 审查修复包 B —— 沙箱 / 工作区加固（F01 止血 + F188 + F209）。

F01 止血分两层（根因 = 沙箱不是安全边界，OS 级隔离不在本包范围）：

- **沙箱层**：审计钩子显式拒绝 ``os.link`` / ``os.symlink``；F209 起也拒绝
  **跨允许写根**的 ``os.rename`` / ``os.replace``（根内改名/原子写照常）；
- **宿主层**：硬链接的路径仍在工作区内，宿主凡代会话读取工作区文件的地方
  （read / write / snapshot / 产物收集 / 回放草稿 / 沙箱入口读脚本与 result.json）
  都拒绝 ``st_nlink > 1`` 的普通文件 —— 绝不把内容带出或截断工作区外同一 inode。
  F209 纵深：rename 保留 birthtime，早于工作区根创建时间的文件同样视为
  外来文件，不进快照/产物收集、``read`` 拒绝。

F188：用户 / LLM 可见的工作区列表不能枚举内部暂存目录 ``_inputs/``，
而内部暂存链路（``stage_inputs`` → 沙箱读 ``_inputs/``）照常工作。

测试用真实硬链接（``os.link``）；仅当 OS 确实无法建硬链接时优雅跳过。
"""
from __future__ import annotations

from collections import OrderedDict
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace
import uuid

import pytest

from app.core.config import settings
from app.services import export_storage
from app.services.python_exec import (
    PythonExecLimits,
    ensure_workspace,
    list_files,
    read_text_file,
    run_python_in_session,
    workspace_snapshot,
    write_text_file,
)
from app.services.python_exec.artifacts import collect_and_register_outputs
from app.services.python_exec.replay import build_replay_draft
from app.services.python_exec.staging import prune_staged_inputs
from app.services.session_data import session_data_manager

#: 中性哨兵：不含 ``secret`` / ``token`` 等会被 ``sanitize_error_msg`` 掩码的键名，
#: 「未泄漏」断言不会被掩码误判为通过。
_SENTINEL = "HARDLINK_SENTINEL_7c1e"


@pytest.fixture
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    receipts: OrderedDict[str, str] = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", receipts)
    return data_dir


def _sid(prefix: str) -> str:
    return f"r4-{prefix}-{uuid.uuid4().hex[:8]}"


def _require_hard_link(src: Path, dst: Path) -> None:
    """在 ``dst`` 建指向 ``src`` 的真实硬链接；OS 确实不支持时优雅跳过。"""
    try:
        os.link(src, dst)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"OS cannot create hard links here: {exc}")


def _outcome_text(outcome: object) -> str:
    return "\n".join(
        str(getattr(outcome, part, "") or "")
        for part in ("stdout", "stderr", "error_message", "result_data")
    )


# ── F01 沙箱层：审计钩子拒绝 os.link / os.symlink ──────────────────────


@pytest.mark.asyncio
async def test_sandbox_denies_hard_link_and_symlink_but_allows_rename(
    isolated_data_dir: Path,
    tmp_path: Path,
) -> None:
    """``os.link`` / ``os.symlink``（含 pathlib / shutil 变体）→ PermissionError；
    F209：跨允许写根的 ``os.rename`` / ``os.replace`` 拒绝，根内改名/替换照常。"""
    outside = tmp_path / "outside_note.txt"
    outside.write_text(_SENTINEL, encoding="utf-8")
    escaped_dst = tmp_path / "escaped_note.txt"
    sid = _sid("link")
    code = (
        "import os, shutil\n"
        "from pathlib import Path\n"
        "out = {}\n"
        "def _attempt(key, fn):\n"
        "    try:\n"
        "        fn()\n"
        "        out[key] = 'created'\n"
        "    except Exception as exc:\n"
        "        out[key] = type(exc).__name__ + ': ' + str(exc)\n"
        "\n"
        f"_attempt('link', lambda: os.link({str(outside)!r}, 'linked.txt'))\n"
        f"_attempt('symlink', lambda: os.symlink({str(outside)!r}, 'sym.txt'))\n"
        f"_attempt('pathlib_link', lambda: Path('p_link.txt').hardlink_to({str(outside)!r}))\n"
        f"_attempt('pathlib_symlink', lambda: Path('p_sym.txt').symlink_to({str(outside)!r}))\n"
        "Path('tree_src').mkdir()\n"
        "Path('tree_src/note.txt').write_text('x', encoding='utf-8')\n"
        "_attempt('copytree_hardlink', lambda: shutil.copytree("
        "'tree_src', 'tree_dst', copy_function=os.link))\n"
        "\n"
        "Path('a.py').write_text('x = 1\\n', encoding='utf-8')\n"
        "os.rename('a.py', 'b.py')\n"
        "os.replace('b.py', 'renamed.py')\n"
        "out['renamed'] = Path('renamed.py').is_file() "
        "and not Path('a.py').exists() and not Path('b.py').exists()\n"
        f"_attempt('rename_in', lambda: os.rename({str(outside)!r}, 'stolen_rename.txt'))\n"
        f"_attempt('replace_in', lambda: os.replace({str(outside)!r}, 'stolen_replace.txt'))\n"
        f"_attempt('path_rename_in', lambda: Path({str(outside)!r}).rename('stolen_path.txt'))\n"
        "Path('inside_out.txt').write_text('y', encoding='utf-8')\n"
        f"_attempt('rename_out', lambda: os.rename('inside_out.txt', {str(escaped_dst)!r}))\n"
        "out['link_exists'] = os.path.lexists('linked.txt')\n"
        "out['symlink_exists'] = os.path.lexists('sym.txt')\n"
        "RESULT = out\n"
    )
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, outcome.stderr or outcome.error_message
    data = outcome.result_data
    assert isinstance(data, dict)
    assert data["link"] == "PermissionError: sandbox denied hard link"
    assert data["symlink"] == "PermissionError: sandbox denied symlink"
    assert data["pathlib_link"] == "PermissionError: sandbox denied hard link"
    assert data["pathlib_symlink"] == "PermissionError: sandbox denied symlink"
    assert "sandbox denied hard link" in data["copytree_hardlink"]
    assert data["renamed"] is True, "rename/replace inside the workspace must keep working"
    assert data["rename_in"] == "PermissionError: sandbox denied rename"
    assert data["replace_in"] == "PermissionError: sandbox denied rename"
    assert data["path_rename_in"] == "PermissionError: sandbox denied rename"
    assert data["rename_out"] == "PermissionError: sandbox denied rename"
    assert data["link_exists"] is False
    assert data["symlink_exists"] is False
    assert outside.read_text(encoding="utf-8") == _SENTINEL
    assert not escaped_dst.exists()
    assert _SENTINEL not in _outcome_text(outcome)

    ws = ensure_workspace(sid)
    snap = workspace_snapshot(ws)
    assert "linked.txt" not in snap and "sym.txt" not in snap
    assert not any(
        name in snap
        for name in ("stolen_rename.txt", "stolen_replace.txt", "stolen_path.txt")
    )
    assert "inside_out.txt" in snap


# ── F01 宿主层：链接数 > 1 的普通文件在任何读取面都不可信 ─────────────────

def test_host_helpers_detect_real_hard_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    from app.services.python_exec.workspace import is_multi_link_file, read_single_link_bytes

    ws = ensure_workspace(_sid("helper"))
    outside = tmp_path / "outside_note.txt"
    outside.write_text(_SENTINEL, encoding="utf-8")
    plain = ws / "plain.txt"
    plain.write_text("plain", encoding="utf-8")
    linked = ws / "linked.txt"
    _require_hard_link(outside, linked)

    assert is_multi_link_file(plain) is False
    assert is_multi_link_file(linked) is True
    # 目录不按链接数口径判定；缺席路径不是硬链接。
    assert is_multi_link_file(ws) is False
    assert is_multi_link_file(ws / "missing.txt") is False

    assert read_single_link_bytes(plain) == b"plain"
    assert read_single_link_bytes(linked) is None
    # 上限读取对普通文件照常生效。
    assert read_single_link_bytes(plain, limit=2) == b"pl"


def test_foreign_birthtime_file_is_not_read_or_snapshotted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F209 纵深：跨根 rename 移入（birthtime 早于工作区根）的文件 read/snapshot 均拒绝。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    outside = tmp_path / "outside_note.csv"
    outside.write_text(f"col\n{_SENTINEL}\n", encoding="utf-8")
    if getattr(os.stat(outside), "st_birthtime", None) is None:
        pytest.skip("platform/filesystem does not expose st_birthtime")
    time.sleep(0.05)
    ws = ensure_workspace(_sid("foreign"))
    from app.services.python_exec import workspace as workspace_mod

    monkeypatch.setattr(workspace_mod, "_BIRTHTIME_TOLERANCE_S", 0.0)
    moved = ws / "moved.csv"
    os.replace(outside, moved)

    snap = workspace_snapshot(ws)
    assert "moved.csv" not in snap
    res = read_text_file(ws, "moved.csv")
    assert res.ok is False
    assert res.error_code == "FOREIGN_FILE_NOT_ALLOWED"
    assert res.content is None
    assert _SENTINEL not in f"{res.error_message or ''} {res.summary}"

    # 工作区根创建后写入的普通文件不受影响。
    (ws / "own.txt").write_text("own", encoding="utf-8")
    assert "own.txt" in workspace_snapshot(ws)
    ok = read_text_file(ws, "own.txt")
    assert ok.ok and ok.content == "own"


@pytest.mark.asyncio
async def test_collect_outputs_skips_foreign_birthtime_file(
    isolated_data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F209 纵深：即使绕过 snapshot，早于工作区根创建的候选文件也不导出。"""
    outside = tmp_path / "outside_note.csv"
    outside.write_text(f"col\n{_SENTINEL}\n", encoding="utf-8")
    if getattr(os.stat(outside), "st_birthtime", None) is None:
        pytest.skip("platform/filesystem does not expose st_birthtime")
    time.sleep(0.05)
    sid = _sid("foreign-art")
    ws = ensure_workspace(sid)
    from app.services.python_exec import workspace as workspace_mod

    monkeypatch.setattr(workspace_mod, "_BIRTHTIME_TOLERANCE_S", 0.0)
    moved = ws / "moved.csv"
    os.replace(outside, moved)
    stat_result = moved.stat()
    post = {"moved.csv": (int(stat_result.st_size), int(stat_result.st_mtime_ns))}
    result = await collect_and_register_outputs(
        session_id=sid,
        workspace_root=ws,
        pre_snapshot={},
        post_snapshot=post,
        staged_input_refs=[],
        limits=PythonExecLimits(),
    )
    assert result.artifacts == []
    assert not list((isolated_data_dir / "exports").glob("*.csv"))


def test_read_text_file_refuses_hard_link_with_typed_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    ws = ensure_workspace(_sid("read"))
    outside = tmp_path / "outside_note.txt"
    outside.write_text(_SENTINEL, encoding="utf-8")
    _require_hard_link(outside, ws / "linked.txt")
    (ws / "plain.txt").write_text("plain", encoding="utf-8")

    res = read_text_file(ws, "linked.txt")
    assert res.ok is False
    assert res.error_code == "HARDLINK_NOT_ALLOWED"
    assert res.content is None
    assert res.bytes == 0
    assert _SENTINEL not in f"{res.error_message or ''} {res.summary}"

    ok = read_text_file(ws, "plain.txt")
    assert ok.ok and ok.content == "plain"


def test_write_text_file_refuses_hard_link_without_truncating_outside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    ws = ensure_workspace(_sid("write"))
    outside = tmp_path / "outside_note.txt"
    outside.write_text(_SENTINEL, encoding="utf-8")
    _require_hard_link(outside, ws / "linked.txt")

    res = write_text_file(ws, "linked.txt", "replacement")

    assert res.ok is False
    assert res.error_code == "HARDLINK_NOT_ALLOWED"
    assert outside.read_text(encoding="utf-8") == _SENTINEL
    assert write_text_file(ws, "plain.txt", "plain").ok is True
    assert (ws / "plain.txt").read_text(encoding="utf-8") == "plain"


def test_workspace_snapshot_excludes_hard_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    ws = ensure_workspace(_sid("snap"))
    outside = tmp_path / "outside_note.txt"
    outside.write_text(_SENTINEL, encoding="utf-8")
    _require_hard_link(outside, ws / "linked.csv")
    (ws / "out").mkdir()
    (ws / "out" / "good.csv").write_text("g\n1\n", encoding="utf-8")

    snap = workspace_snapshot(ws)
    assert "linked.csv" not in snap
    assert "out/good.csv" in snap


@pytest.mark.asyncio
async def test_collect_outputs_skips_file_hard_linked_after_snapshot(
    isolated_data_dir: Path, tmp_path: Path
) -> None:
    """快照之后才被换成硬链接的文件（TOCTOU）在产物收集处被拒，不导出不登记。"""
    sid = _sid("artifact")
    ws = ensure_workspace(sid)
    outside = tmp_path / "outside_note.csv"
    outside.write_text(f"col\n{_SENTINEL}\n", encoding="utf-8")
    (ws / "good.csv").write_text("g\n1\n", encoding="utf-8")
    (ws / "race.csv").write_text("r\n2\n", encoding="utf-8")
    post = workspace_snapshot(ws)
    assert "race.csv" in post and "good.csv" in post

    (ws / "race.csv").unlink()
    _require_hard_link(outside, ws / "race.csv")

    result = await collect_and_register_outputs(
        session_id=sid,
        workspace_root=ws,
        pre_snapshot={},
        post_snapshot=post,
        staged_input_refs=[],
        limits=PythonExecLimits(),
    )
    assert [a.workspace_path for a in result.artifacts] == ["good.csv"]
    exported = sorted(p.name for p in (isolated_data_dir / "exports").glob("*.csv"))
    assert exported and all("race" not in name for name in exported), exported


def test_replay_draft_hard_linked_script_is_honest_absence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    sid = _sid("replay")
    ws = ensure_workspace(sid)
    outside_py = tmp_path / "outside_tool.py"
    outside_py.write_text(f"print({_SENTINEL!r})\n", encoding="utf-8")
    _require_hard_link(outside_py, ws / "job.py")
    row = SimpleNamespace(
        id="run-r4-1",
        session_id=sid,
        script_label="job.py",
        code_sha256="",
        input_refs=[],
        env_requirements=[],
        status="succeeded",
    )

    draft = build_replay_draft(row)
    assert draft["code_available"] is False
    assert draft["code"] is None
    assert draft["code_source"] == "workspace_script_hardlink"
    assert draft["script_path"] == "job.py"
    assert _SENTINEL not in json.dumps(draft, default=str)


def test_script_fingerprint_does_not_hash_hard_linked_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.python_exec.runs import _script_fingerprint

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    sid = _sid("fingerprint")
    ws = ensure_workspace(sid)
    outside_py = tmp_path / "outside_tool.py"
    outside_py.write_text(f"print({_SENTINEL!r})\n", encoding="utf-8")
    _require_hard_link(outside_py, ws / "job.py")

    sha, size = _script_fingerprint(sid, code=None, script_path="job.py")

    assert (sha, size) == ("", 0)


@pytest.mark.asyncio
async def test_sandbox_run_refuses_hard_linked_script(
    isolated_data_dir: Path, tmp_path: Path
) -> None:
    """script_path 指向硬链接脚本 → 沙箱入口不读不执行（typed PermissionError）。"""
    sid = _sid("run-script")
    ws = ensure_workspace(sid)
    outside_py = tmp_path / "outside_tool.py"
    outside_py.write_text(f"print({_SENTINEL!r})\n", encoding="utf-8")
    _require_hard_link(outside_py, ws / "job.py")

    outcome = await run_python_in_session(sid, script_path="job.py")
    assert outcome.ok is False
    assert outcome.error_type == "PermissionError"
    assert outcome.stdout == ""
    assert "hard link" in _outcome_text(outcome)
    assert _SENTINEL not in _outcome_text(outcome)


@pytest.mark.asyncio
async def test_sandbox_does_not_return_hard_linked_result_json(
    isolated_data_dir: Path, tmp_path: Path
) -> None:
    """``_outputs/result.json`` 是硬链接 → 不作为 RESULT 带回（显式读取错误标记）。"""
    sid = _sid("result-json")
    ws = ensure_workspace(sid)
    (ws / "_outputs").mkdir()
    outside_json = tmp_path / "outside.json"
    outside_json.write_text(json.dumps({"note": _SENTINEL}), encoding="utf-8")
    _require_hard_link(outside_json, ws / "_outputs" / "result.json")

    outcome = await run_python_in_session(sid, code="x = 1\n")
    assert outcome.ok, outcome.stderr or outcome.error_message
    assert isinstance(outcome.result_data, dict)
    assert "_result_read_error" in outcome.result_data
    assert outcome.artifacts == []
    assert _SENTINEL not in _outcome_text(outcome)


@pytest.mark.asyncio
async def test_hard_link_created_by_syscall_in_sandbox_is_not_exported(
    isolated_data_dir: Path, tmp_path: Path
) -> None:
    """宿主层对「审计钩子看不见的链接方式」（ctypes 直调系统调用）同样成立：
    链接即使落在工作区，也不进快照、不导出、``read`` 拒绝。"""
    outside = tmp_path / "outside_note.csv"
    outside.write_text(f"col\n{_SENTINEL}\n", encoding="utf-8")
    sid = _sid("ctypes")
    code = (
        "import ctypes, os, sys\n"
        "out = {'created': False, 'err': None}\n"
        "try:\n"
        "    if sys.platform == 'win32':\n"
        f"        ok = ctypes.windll.kernel32.CreateHardLinkW('stolen.csv', {str(outside)!r}, None)\n"
        "        out['created'] = bool(ok)\n"
        "        if not ok:\n"
        "            out['err'] = 'winerror %d' % ctypes.windll.kernel32.GetLastError()\n"
        "    else:\n"
        "        libc = ctypes.CDLL(None, use_errno=True)\n"
        f"        rc = libc.link(os.fsencode({str(outside)!r}), b'stolen.csv')\n"
        "        out['created'] = rc == 0\n"
        "        if rc != 0:\n"
        "            out['err'] = 'errno %d' % ctypes.get_errno()\n"
        "except Exception as exc:\n"
        "    out['err'] = repr(exc)\n"
        "out['exists'] = os.path.lexists('stolen.csv')\n"
        "RESULT = out\n"
    )
    outcome = await run_python_in_session(sid, code=code)
    assert outcome.ok, outcome.stderr or outcome.error_message
    data = outcome.result_data
    assert isinstance(data, dict)
    assert data["exists"] is data["created"], data

    ws = ensure_workspace(sid)
    assert "stolen.csv" not in workspace_snapshot(ws)
    assert outcome.artifacts == []
    assert "stolen.csv" not in outcome.created_files
    assert _SENTINEL not in _outcome_text(outcome)
    if data["created"]:
        # 链接确实落在工作区（与外部文件同一 inode）—— 各读取面逐一拒绝。
        assert os.path.samefile(ws / "stolen.csv", outside)
        res = read_text_file(ws, "stolen.csv")
        assert res.ok is False and res.error_code == "HARDLINK_NOT_ALLOWED"
    assert not list((isolated_data_dir / "exports").glob("*stolen*"))


# ── F188：用户 / LLM 可见的列表不能枚举 ``_inputs/`` ──────────────────────


def test_listing_cannot_enumerate_internal_inputs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    ws = ensure_workspace(_sid("list"))
    (ws / "_inputs" / "manifest.json").write_text('{"inputs": {}}', encoding="utf-8")
    (ws / "_inputs" / "ref_note.json").write_text("{}")
    (ws / "job.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "sub").mkdir()
    (ws / "sub" / "b.txt").write_text("b", encoding="utf-8")

    for subdir in ("_inputs", "_inputs/", "./_inputs", "_inputs\\", "_INPUTS", "_inputs/sub", "__pycache__"):
        res = list_files(ws, subdir)
        assert res.ok is False, subdir
        assert res.files == [], subdir

    root = list_files(ws)
    assert root.ok
    paths = [f.path for f in root.files]
    assert "job.py" in paths and "sub/b.txt" in paths
    assert not any(p == "_inputs" or p.startswith("_inputs/") for p in paths), paths

    # 普通子目录列表不受影响。
    sub = list_files(ws, "sub")
    assert sub.ok and [f.path for f in sub.files] == ["sub/b.txt"]


@pytest.mark.asyncio
async def test_internal_staging_unaffected_by_listing_guard(isolated_data_dir: Path) -> None:
    """内部暂存链路照常：``stage_inputs`` 写 ``_inputs/``，沙箱按清单读到输入。"""
    sid = _sid("stage")
    ref = await session_data_manager.store(sid, {"k": "v"}, prefix="data")
    code = (
        "import json\n"
        "manifest = json.load(open('_inputs/manifest.json', encoding='utf-8'))\n"
        f"path = manifest['inputs'][{ref!r}]['relative_path']\n"
        "RESULT = json.load(open(path, encoding='utf-8'))\n"
    )
    try:
        outcome = await run_python_in_session(sid, code=code, input_refs=[ref])
        assert outcome.ok, outcome.stderr or outcome.error_message
        assert outcome.result_data == {"k": "v"}
        assert [item.relative_path for item in outcome.staged_inputs] and all(
            item.relative_path.startswith("_inputs/") for item in outcome.staged_inputs
        )
        assert list_files(ensure_workspace(sid), "_inputs").ok is False
        assert prune_staged_inputs(ensure_workspace(sid)) >= 2
    finally:
        await session_data_manager.clear_session(sid)
