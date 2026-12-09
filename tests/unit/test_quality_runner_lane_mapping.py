"""#1216 类回归：quality_runner changed-lane 映射键必须真实匹配。

#1216（audit3 D-5）：`"/".join(parts[:3])` 对两段键（app/tools、app/services、
app/api、app/core）永不匹配 —— 映射键存在但永不命中，主应用面改动在 changed
lane 静默失去测试映射。本测试通过 monkeypatch subprocess.run 伪造 git diff，
对 scripts/quality_runner.py 的真实映射函数断言每个键都能命中其目标目录下的
代表文件（键漂移/匹配逻辑退化即红）。

注意：不 import app 包（quality_runner 是 scripts/ 独立脚本），用 importlib
按路径加载；不改 scripts/quality_runner.py 本身。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
QR_PATH = REPO / "scripts" / "quality_runner.py"


def _load_qr() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("quality_runner_under_test", QR_PATH)
    mod = importlib.util.module_from_spec(spec)
    # 脚本按 __main__ 之外的方式加载不应执行 main()
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def qr(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    mod = _load_qr()
    # 让 (REPO / mapped).is_dir() 走真实仓库 —— tests/unit 等目录存在。
    return mod


def _patch_git(monkeypatch: pytest.MonkeyPatch, files: list[str]) -> None:
    def fake_run(args, **kwargs):  # noqa: ANN001, ANN003
        out = types.SimpleNamespace()
        out.stdout = "\n".join(files) + ("\n" if files else "")
        out.returncode = 0
        return out

    monkeypatch.setattr("subprocess.run", fake_run)


# #1216 原始 bug 的沉默失效面：这四个前缀的文件当年一个都映射不上。
@pytest.mark.parametrize(
    "changed,mapped",
    [
        ("app/core/auth.py", "tests"),
        ("app/services/session_data.py", "tests/unit"),
        ("app/api/routes/chat.py", "tests"),
        ("app/tools/registry.py", "tests/unit/tools"),
        # 特异性降序：lib/gis 与 lib/quality 必须先于（不存在的）app/lib 命中
        ("app/lib/gis/geometry.py", "tests/unit/gis"),
        ("app/lib/quality/runner_support.py", "tests/quality"),
    ],
)
def test_two_segment_keys_match_own_files(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch, changed: str, mapped: str
) -> None:
    _patch_git(monkeypatch, [changed])
    targets = qr._changed_py_targets()
    assert mapped in targets, f"{changed} 必须映射到 {mapped}（#1216 类静默失效）"


def test_tests_changes_run_verbatim(qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_git(monkeypatch, ["tests/unit/workflow_runtime/test_driver_x.py"])
    targets = qr._changed_py_targets()
    assert "tests/unit/workflow_runtime/test_driver_x.py" in targets


def test_base_lane_always_runs_and_is_deduped(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_git(monkeypatch, ["app/core/auth.py", "app/api/routes/chat.py"])
    targets = qr._changed_py_targets()
    assert targets[:2] == ["tests/quality/", "tests/unit/tools/"]  # 红线恒跑
    assert len(targets) == len(set(targets))


def test_targets_bounded_at_40(qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_git(monkeypatch, [f"app/core/m{i}.py" for i in range(60)] + ["README.md"])
    targets = qr._changed_py_targets()
    assert len(targets) <= 40


def test_unmapped_paths_yield_base_only(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_git(monkeypatch, ["docs/x.md", "frontend/app/page.tsx"])
    targets = qr._changed_py_targets()
    assert targets == ["tests/quality/", "tests/unit/tools/"]


def test_git_failure_is_disclosed_not_silent(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """git 失败（如 origin/master 缺失）时不得静默退化成 base-only。"""

    def fake_run(args, **kwargs):  # noqa: ANN001, ANN003
        out = types.SimpleNamespace()
        out.stdout = ""
        out.stderr = "fatal: bad revision 'origin/master...HEAD'"
        out.returncode = 128
        return out

    monkeypatch.setattr("subprocess.run", fake_run)
    targets = qr._changed_py_targets()
    assert targets == ["tests/quality/", "tests/unit/tools/"]
    err = capsys.readouterr().err
    assert "WARN" in err and "origin/master...HEAD" in err


def test_truncation_beyond_40_is_disclosed(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """超过 40 目标被截断时必须披露，不得静默丢弃受影响测试映射。"""
    files = [f"tests/integration/case_{i:02d}.py" for i in range(60)]
    _patch_git(monkeypatch, files)
    targets = qr._changed_py_targets()
    assert len(targets) == 40
    err = capsys.readouterr().err
    assert "截断" in err and "超过上界 40" in err
    assert "tests/integration/case_" in err


def test_non_pytest_step_hangs_are_bounded(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无 subprocess 超时的非 pytest 步骤挂起即永久卡死。"""
    monkeypatch.setattr(qr, "NON_PYTEST_STEP_TIMEOUT_S", 0.3)
    monkeypatch.setitem(qr.LANES, "timeout_probe", {
        "title": "timeout probe",
        "commands": [[sys.executable, "-c", "import time; time.sleep(5)"]],
    })
    started = time.monotonic()
    report = qr._run_lane("timeout_probe", False)
    assert time.monotonic() - started < 4
    assert report["ok"] is False
    step = report["steps"][0]
    assert step["exit"] == 124
    assert "TIMEOUT" in step["tail"]


def test_full_local_failure_report_lists_only_executed_lanes(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """full-local 首车道失败后 break：lanes_run 不得再列未执行的车道。"""
    ran: list[str] = []

    def fake_run_lane(lane: str, retry_failed: bool) -> dict:
        ran.append(lane)
        ok = lane != qr.FULL_ORDER[0]
        return {"lane": lane, "title": lane, "ok": ok,
                "flake_recovered": 0,
                "steps": [{"command": "pytest", "exit": 0 if ok else 1,
                           "elapsed_s": 0.0, "tail": ""}]}

    monkeypatch.setattr(qr, "_run_lane", fake_run_lane)
    monkeypatch.setattr(qr, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(qr.sys, "argv", ["quality_runner.py", "full-local"])
    monkeypatch.setenv("QUALITY_ORDER_SEED", "0")

    assert qr.main() == 1
    payload = json.loads(
        (tmp_path / "runner-report.json").read_text(encoding="utf-8"))
    assert payload["lanes_run"] == ran
    assert ran == [qr.FULL_ORDER[0]], "首车道失败后应停止执行（行为不变）"
    assert payload["lanes_run"] != qr.FULL_ORDER


def test_comma_separated_lanes_run_in_one_report(
    qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """release readiness 需要 quick+backend 同时出现在同一 runner 报告。"""
    ran: list[str] = []

    def fake_run_lane(lane: str, retry_failed: bool) -> dict:
        ran.append(lane)
        return {"lane": lane, "title": lane, "ok": True,
                "flake_recovered": 0,
                "steps": [{"command": "pytest", "exit": 0,
                           "elapsed_s": 0.0, "tail": ""}]}

    monkeypatch.setattr(qr, "_run_lane", fake_run_lane)
    monkeypatch.setattr(qr, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(qr.sys, "argv", ["quality_runner.py", "quick,backend"])

    assert qr.main() == 0
    assert ran == ["quick", "backend"]
    payload = json.loads(
        (tmp_path / "runner-report.json").read_text(encoding="utf-8"))
    assert payload["lanes_run"] == ["quick", "backend"]
    assert [lane["lane"] for lane in payload["lanes"]] == ["quick", "backend"]
