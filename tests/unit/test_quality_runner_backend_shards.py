"""backend 车道分片模式（GOAL-20261222-P1）单元测试。

覆盖 scripts/quality_runner.py 新增的三块：
1. aggregate_backend_shards —— 纯函数聚合判定（fail-closed：单片失败、缺片、
   重复、超时、工件缺失、覆盖率门未运行/不达标 → 任一命中即车道失败）；
2. parse_junit_summary —— junitxml 计数解析（缺失/损坏 → None）；
3. 分片开关分发（--backend-sharded / QUALITY_BACKEND_SHARDED）与串行车道
   口径守护（--timeout=180 与 75% 下限不被静默改回）。

注意：不 import app 包（quality_runner 是 scripts/ 独立脚本），用 importlib
按路径加载；分片模式的行为测试全部用 monkeypatch/临时文件，不起真 pytest。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
QR_PATH = REPO / "scripts" / "quality_runner.py"
BTS_PATH = REPO / "scripts" / "backend_test_shards.py"


def _load_qr() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(
        "quality_runner_shard_under_test", QR_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def qr() -> types.ModuleType:
    return _load_qr()


def _shard(shard: int, *, exit: int = 0, timeout: bool = False,
           junit: dict | None | object = None) -> dict:
    """构造分片结果；junit 缺省 = 可解析的全绿计数（10 passed）。"""
    if junit is None:
        junit = {"tests": 10, "failures": 0, "errors": 0, "skipped": 0,
                 "passed": 10}
    return {"shard": shard, "exit": exit, "timeout": timeout,
            "junit_summary": junit, "outcome":
                "success" if exit == 0 and not timeout else "failed",
            "record_exit": 0, "modules": 3, "elapsed_s": 1.0,
            "input_fingerprint": "fp", "pre_run_input_fingerprint": "fp"}


def _cov(*, ok: bool = True, total: float = 78.5, exit: int = 0) -> dict:
    return {"ok": ok, "exit": exit, "total": total, "floor": 75,
            "command": "combine", "elapsed_s": 1.0, "tail": ""}


# ---------------------------------------------------------------------------
# aggregate_backend_shards：纯函数判定
# ---------------------------------------------------------------------------
def test_all_shards_pass_and_coverage_gate_passes(qr: types.ModuleType) -> None:
    """六片全通过且覆盖率下限通过 → 车道通过（唯一通过路径）。"""
    result = qr.aggregate_backend_shards(
        [_shard(n) for n in range(1, 7)], _cov())
    assert result["ok"] is True
    assert result["reasons"] == []
    assert result["totals"]["passed"] == 60


def test_single_shard_failure_fails_lane(qr: types.ModuleType) -> None:
    """单片失败即车道失败（即使其余五片全绿、覆盖率达标）。"""
    results = [_shard(n) for n in range(1, 7)]
    results[2]["exit"] = 1
    results[2]["junit_summary"] = {"tests": 10, "failures": 1, "errors": 0,
                                   "skipped": 0, "passed": 9}
    result = qr.aggregate_backend_shards(results, _cov())
    assert result["ok"] is False
    assert any("分片 3 失败" in r for r in result["reasons"])
    assert result["totals"]["failures"] == 1


def test_missing_shard_fails_lane(qr: types.ModuleType) -> None:
    """缺片即车道失败（只登记五片）。"""
    results = [_shard(n) for n in range(1, 6)]
    result = qr.aggregate_backend_shards(results, _cov())
    assert result["ok"] is False
    assert any("缺片" in r and "6" in r for r in result["reasons"])
    # 覆盖率门证据此时不可信：缺片 ⇒ combine 不应执行 ⇒ fail-closed
    assert any("覆盖率门" in r for r in result["reasons"])


def test_empty_shard_results_fail_closed(qr: types.ModuleType) -> None:
    """空分片列表（如全部清单生成失败）→ 车道失败且缺片 1-6 全披露。"""
    result = qr.aggregate_backend_shards([], None)
    assert result["ok"] is False
    assert any("缺片" in r for r in result["reasons"])
    assert any("覆盖率门未运行" in r for r in result["reasons"])


def test_shard_timeout_fails_lane(qr: types.ModuleType) -> None:
    """单片超时（exit=124, timeout=True）即车道失败，原因可辨识。"""
    results = [_shard(n) for n in range(1, 7)]
    results[4]["exit"] = 124
    results[4]["timeout"] = True
    results[4]["junit_summary"] = None  # 超时终止 → junit 通常未写完
    result = qr.aggregate_backend_shards(results, _cov())
    assert result["ok"] is False
    assert any("分片 5 超时" in r for r in result["reasons"])
    # 超时片不计入重复的"工件缺失"原因（超时本身已披露）
    assert not any("分片 5 junit" in r for r in result["reasons"])


def test_missing_junit_artifact_fails_lane(qr: types.ModuleType) -> None:
    """工件缺失即车道失败：exit=0 但 junit 不可解析 → 计数不可得。"""
    results = [_shard(n) for n in range(1, 7)]
    results[0]["junit_summary"] = None
    result = qr.aggregate_backend_shards(results, _cov())
    assert result["ok"] is False
    assert any("分片 1 junit 工件缺失" in r for r in result["reasons"])


def test_missing_input_fingerprint_fails_lane(qr: types.ModuleType) -> None:
    """分片输入指纹缺失/漂移时，即使测试与覆盖率都绿也必须 fail-closed。"""
    results = [_shard(n) for n in range(1, 7)]
    results[2]["input_fingerprint"] = None
    result = qr.aggregate_backend_shards(results, _cov())
    assert result["ok"] is False
    assert any("分片 3 输入指纹" in reason for reason in result["reasons"])


def test_coverage_gate_not_run_fails_closed(qr: types.ModuleType) -> None:
    """覆盖率门未运行（coverage=None）即车道失败——不得因分片全绿放行。"""
    result = qr.aggregate_backend_shards(
        [_shard(n) for n in range(1, 7)], None)
    assert result["ok"] is False
    assert any("覆盖率门未运行" in r for r in result["reasons"])


def test_coverage_below_floor_fails_lane(qr: types.ModuleType) -> None:
    """覆盖率不足即失败：combine 达标闸放行失败（ok=False）→ 车道失败。"""
    result = qr.aggregate_backend_shards(
        [_shard(n) for n in range(1, 7)], _cov(ok=False, total=74.9, exit=1))
    assert result["ok"] is False
    assert any("覆盖率下限未通过" in r and "74.9" in r for r in result["reasons"])


def test_coverage_floor_is_configurable(qr: types.ModuleType) -> None:
    """下限作为参数参与原因渲染（默认 75；可传更高下限复核）。"""
    results = [_shard(n) for n in range(1, 7)]
    result = qr.aggregate_backend_shards(
        results, _cov(ok=False, total=78.5, exit=1), coverage_floor=80)
    assert result["ok"] is False
    assert any("≥80" in r for r in result["reasons"])


def test_duplicate_shard_registration_detected(qr: types.ModuleType) -> None:
    """重复登记（分片 3 两次、缺分片 6）→ 重复与缺片同时披露。"""
    results = [_shard(n) for n in range(1, 6)] + [_shard(3)]
    result = qr.aggregate_backend_shards(results, None)
    assert result["ok"] is False
    assert any("分片 3 重复登记" in r for r in result["reasons"])
    assert any("缺片" in r and "6" in r for r in result["reasons"])


def test_totals_sum_across_shards(qr: types.ModuleType) -> None:
    """totals 为各片 junit 计数之和（passed/failed/errors/skipped）。"""
    results = [_shard(n) for n in range(1, 7)]
    results[1]["junit_summary"] = {"tests": 8, "failures": 2, "errors": 1,
                                   "skipped": 1, "passed": 4}
    results[3]["junit_summary"] = None  # 工件缺失片不计入
    result = qr.aggregate_backend_shards(results, None)
    assert result["totals"]["passed"] == 44  # 10+4+10+0+10+10
    assert result["totals"]["failures"] == 2
    assert result["totals"]["errors"] == 1
    assert result["totals"]["skipped"] == 1


def test_reasons_imply_not_ok_invariant(qr: types.ModuleType) -> None:
    """不变量：reasons 非空 ⇔ ok=False（fail-closed 判定的一致性）。"""
    ok_result = qr.aggregate_backend_shards(
        [_shard(n) for n in range(1, 7)], _cov())
    assert (ok_result["reasons"] == []) is (ok_result["ok"] is True)
    bad_result = qr.aggregate_backend_shards(
        [_shard(n) for n in range(1, 7)], _cov(ok=False, total=10.0, exit=1))
    assert (bad_result["reasons"] != []) is (bad_result["ok"] is False)


def test_render_md_discloses_unrun_coverage(qr: types.ModuleType) -> None:
    """失败分片的 Markdown 报告不得把未运行的覆盖率门渲染成 None%。"""
    lane = {
        "lane": "backend", "title": "backend", "ok": False,
        "steps": [], "mode": "sharded", "coverage": None,
        "aggregate": {"totals": {"passed": 1}, "reasons": ["分片 1 失败"]},
    }
    md = qr._render_md({"lanes_run": ["backend"], "all_ok": False,
                        "total_s": 1.0, "lanes": [lane]})
    assert "总覆盖率 未运行" in md
    assert "None%" not in md


# ---------------------------------------------------------------------------
# parse_junit_summary：junitxml 计数解析
# ---------------------------------------------------------------------------
def test_parse_junit_missing_file_returns_none(qr: types.ModuleType,
                                               tmp_path: Path) -> None:
    assert qr.parse_junit_summary(tmp_path / "no-such.xml") is None


def test_parse_junit_malformed_returns_none(qr: types.ModuleType,
                                            tmp_path: Path) -> None:
    bad = tmp_path / "junit.xml"
    bad.write_text("<testsuites><testsuite>", encoding="utf-8")
    assert qr.parse_junit_summary(bad) is None


def test_parse_junit_single_suite_counts(qr: types.ModuleType,
                                         tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite name="pytest" tests="10" failures="2" errors="1" '
        'skipped="3" time="1.0"/>', encoding="utf-8")
    summary = qr.parse_junit_summary(junit)
    assert summary == {"tests": 10, "failures": 2, "errors": 1, "skipped": 3,
                       "passed": 4}


def test_parse_junit_testsuites_wrapper_sums_suites(qr: types.ModuleType,
                                                    tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuites><testsuite tests="5" failures="0" errors="0" skipped="1"/>'
        '<testsuite tests="7" failures="1" errors="0" skipped="0"/></testsuites>',
        encoding="utf-8")
    summary = qr.parse_junit_summary(junit)
    assert summary == {"tests": 12, "failures": 1, "errors": 0, "skipped": 1,
                       "passed": 10}


# ---------------------------------------------------------------------------
# 分片开关分发与串行车道口径守护
# ---------------------------------------------------------------------------
def test_sharded_env_dispatches_to_sharded_runner(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """QUALITY_BACKEND_SHARDED=1 时 backend 车道走分片实现；其余车道不受影响。"""
    sentinel = {"lane": "backend", "ok": True, "steps": [], "mode": "sharded"}
    calls: list[tuple] = []

    def fake_sharded(retry_failed: bool) -> dict:
        calls.append(("backend", retry_failed))
        return sentinel

    monkeypatch.setattr(qr, "_run_backend_sharded", fake_sharded)
    monkeypatch.setenv("QUALITY_BACKEND_SHARDED", "1")
    assert qr._run_lane("backend", False) is sentinel
    assert calls == [("backend", False)]

    # 非 backend 车道即使开关打开也走串行路径
    monkeypatch.setitem(qr.LANES, "quality", {
        "title": "probe",
        "commands": [[sys.executable, "-c", "import sys; sys.exit(0)"]],
    })
    serial = qr._run_lane("quality", False)
    assert serial["ok"] is True
    assert "shards" not in serial


def test_serial_backend_lane_default_unchanged(qr: types.ModuleType,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """无开关时 backend 走串行车道（行为不变）；LANES["backend"] 源码口径守护：
    --timeout=180（与分片口径一致）+ 75% 下限 + marker 过滤不被静默改回。"""
    monkeypatch.delenv("QUALITY_BACKEND_SHARDED", raising=False)
    monkeypatch.setitem(qr.LANES, "backend", {
        "title": "probe",
        "commands": [[sys.executable, "-c", "import sys; sys.exit(0)"]],
    })
    report = qr._run_lane("backend", False)
    assert report["ok"] is True
    assert "shards" not in report

    src = QR_PATH.read_text(encoding="utf-8")
    lane_block = src.split('"backend": {')[1].split('"frontend": {')[0]
    assert '"--timeout=180", "--timeout-method=thread"' in lane_block, \
        "backend 车道单测超时必须是 180 秒（与分片口径一致）"
    assert '"--timeout=120"' not in lane_block, \
        "backend 车道不得残留 120 秒超时"
    assert '"--cov-fail-under=75"' in lane_block
    assert qr.BACKEND_SHARD_MARKERS == \
        "not perf and not cartography and not real_services"


def test_cli_flag_sets_sharded_env(qr: types.ModuleType,
                                   monkeypatch: pytest.MonkeyPatch,
                                   tmp_path: Path) -> None:
    """--backend-sharded 旗标置 QUALITY_BACKEND_SHARDED=1；未给旗标时不置。"""
    ran: list[tuple] = []

    def fake_run_lane(lane: str, retry_failed: bool) -> dict:
        ran.append((lane, retry_failed))
        return {"lane": lane, "title": lane, "ok": True, "flake_recovered": 0,
                "steps": [{"command": "pytest", "exit": 0, "elapsed_s": 0.0,
                           "tail": ""}]}

    monkeypatch.setattr(qr, "_run_lane", fake_run_lane)
    monkeypatch.setattr(qr, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(qr.sys, "argv",
                        ["quality_runner.py", "backend", "--backend-sharded"])
    monkeypatch.setenv("QUALITY_BACKEND_SHARDED", "")  # 注册 teardown 恢复
    assert qr.main() == 0
    assert ran == [("backend", False)]
    assert os.environ["QUALITY_BACKEND_SHARDED"] == "1"

    monkeypatch.delenv("QUALITY_BACKEND_SHARDED")
    monkeypatch.setattr(qr.sys, "argv", ["quality_runner.py", "quick"])
    assert qr.main() == 0
    assert "QUALITY_BACKEND_SHARDED" not in os.environ


def test_sharded_run_rejects_between_shard_input_drift(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """两片之间编辑输入时，后续片不得继续跑或混入 PASS 报告。"""
    report_dir = tmp_path / "report"
    monkeypatch.setattr(qr, "REPORT_DIR", report_dir)
    monkeypatch.setattr(qr, "_git_head_commit", lambda: "commit-a")
    monkeypatch.setattr(qr, "backend_resume_requested", lambda: False)
    monkeypatch.setattr(qr, "backend_rerun_shards", lambda: set())
    monkeypatch.delenv("PYTHONHASHSEED", raising=False)
    fingerprint_calls = {"count": 0}

    def drifting_fingerprint() -> str:
        fingerprint_calls["count"] += 1
        return "fp0" if fingerprint_calls["count"] <= 3 else "fp1"

    monkeypatch.setattr(qr, "_shard_input_fingerprint", drifting_fingerprint)
    pytest_calls: list[list[str]] = []

    def fake_step(cmd: list, cwd: Path, timeout_s: float,
                  env: dict | None = None) -> dict:
        if any(str(part).endswith("backend_test_shards.py") for part in cmd):
            output = Path(cmd[cmd.index("--output") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text("tests/unit/test_x.py\n", encoding="utf-8")
        elif "pytest" in cmd:
            pytest_calls.append(cmd)
            junit = Path(next(part.split("=", 1)[1] for part in cmd
                              if part.startswith("--junitxml=")))
            junit.write_text(
                '<testsuite tests="1" failures="0" errors="0" skipped="0"/>',
                encoding="utf-8")
            assert env is not None
            assert env["PYTHONHASHSEED"] == "0"
            Path(env["COVERAGE_FILE"]).write_bytes(b"coverage")
        return {"command": " ".join(cmd), "exit": 0, "timeout": False,
                "elapsed_s": 0.1, "tail": "ok"}

    monkeypatch.setattr(qr, "_run_subprocess_step", fake_step)
    report = qr._run_backend_sharded(False)
    assert report["ok"] is False
    assert len(pytest_calls) == 1
    assert os.environ["PYTHONHASHSEED"] == "0"
    assert any("分片 2 输入指纹" in reason for reason in report["aggregate"]["reasons"])


def test_deterministic_hash_seed_preserves_explicit_numeric_seed(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONHASHSEED", "random")
    assert qr._ensure_deterministic_hash_seed() == "0"
    monkeypatch.setenv("PYTHONHASHSEED", "123")
    assert qr._ensure_deterministic_hash_seed() == "123"


def test_shard_count_matches_backend_test_shards(qr: types.ModuleType) -> None:
    """跨脚本不变量：quality_runner 的分片数与 backend_test_shards 恒等。"""
    spec = importlib.util.spec_from_file_location(
        "backend_test_shards_under_test", BTS_PATH)
    bts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bts)
    assert qr.BACKEND_SHARD_COUNT == bts.SHARD_COUNT


# ---------------------------------------------------------------------------
# 断点恢复：状态读写 + 工件核验
# ---------------------------------------------------------------------------
def test_shard_state_roundtrip_and_identity_guard(
        qr: types.ModuleType, tmp_path: Path) -> None:
    """状态文件原子写读；commit/run_id 不匹配时不得复用。"""
    path = tmp_path / qr.BACKEND_SHARD_STATE_FILE
    results = [_shard(1), _shard(2, exit=1)]
    qr._save_shard_state(path, "commit-a", "run-a", results)
    loaded = qr._load_shard_state(path, "commit-a", "run-a")
    assert set(loaded) == {1, 2}
    assert loaded[2]["exit"] == 1
    assert qr._load_shard_state(path, "commit-b", "run-a") == {}
    assert qr._load_shard_state(path, "commit-a", "run-b") == {}


def _write_resumable_artifacts(qr: types.ModuleType, tmp_path: Path,
                               result: dict, *, corrupt_digest: bool = False,
                               corrupt_junit: bool = False) -> tuple[Path, Path]:
    report_dir = tmp_path / "report"
    shards_dir = report_dir / qr.BACKEND_SHARDS_DIRNAME
    shard_dir = shards_dir / f"backend-coverage-{result['shard']}"
    shard_dir.mkdir(parents=True)
    data = shard_dir / ".coverage"
    data.write_bytes(b"coverage-data")
    manifest = {
        "shard": result["shard"], "commit": "commit-a", "run_id": "run-a",
        "test_outcome": "success" if result["exit"] == 0 else "failed",
        "run_attempt": 1,
        "data_sha256": "0" * 64 if corrupt_digest else qr._sha256_file(data),
    }
    (shard_dir / "coverage-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    junit = report_dir / f"junit-shard-{result['shard']}.xml"
    junit.write_text(
        '<testsuite tests="10" failures="0" errors="0" skipped="0"/>'
        if not corrupt_junit else
        '<testsuite tests="99" failures="0" errors="0" skipped="0"/>',
        encoding="utf-8")
    return shards_dir, report_dir


def test_resumable_shard_accepts_verified_artifacts(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    result = _shard(1)
    result.update({"manifest_sha256": "manifest", "input_fingerprint": "fp",
                   "pre_run_input_fingerprint": "fp"})
    shards_dir, report_dir = _write_resumable_artifacts(qr, tmp_path, result)
    monkeypatch.setattr(qr, "REPORT_DIR", report_dir)
    assert qr._resumable_shard(1, result, shards_dir, "commit-a", "run-a",
                               "manifest", "fp")


def test_resumable_shard_rejects_digest_or_junit_drift(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    result = _shard(1)
    result.update({"manifest_sha256": "manifest", "input_fingerprint": "fp",
                   "pre_run_input_fingerprint": "fp"})
    shards_dir, report_dir = _write_resumable_artifacts(
        qr, tmp_path, result, corrupt_digest=True)
    monkeypatch.setattr(qr, "REPORT_DIR", report_dir)
    assert not qr._resumable_shard(1, result, shards_dir, "commit-a", "run-a",
                                   "manifest", "fp")

    shards_dir, report_dir = _write_resumable_artifacts(
        qr, tmp_path / "junit-drift", result, corrupt_junit=True)
    monkeypatch.setattr(qr, "REPORT_DIR", report_dir)
    assert not qr._resumable_shard(1, result, shards_dir, "commit-a", "run-a",
                                   "manifest", "fp")


def test_resumable_shard_rejects_manifest_or_input_drift(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """清单或相关源码编辑后，旧工件不得被复用。"""
    result = _shard(1)
    result.update({"manifest_sha256": "old-manifest", "input_fingerprint": "old-fp",
                   "pre_run_input_fingerprint": "old-fp"})
    shards_dir, report_dir = _write_resumable_artifacts(qr, tmp_path, result)
    monkeypatch.setattr(qr, "REPORT_DIR", report_dir)
    assert not qr._resumable_shard(1, result, shards_dir, "commit-a", "run-a",
                                   "old-manifest", "new-fp")
    assert not qr._resumable_shard(1, result, shards_dir, "commit-a", "run-a",
                                   "new-manifest", "old-fp")


def test_shard_input_fingerprint_tracks_global_input_edits(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """测试、app、共享支持、基线与执行脚本编辑都会改变全局指纹。"""
    repo = tmp_path / "repo"
    test_file = repo / "tests" / "unit" / "test_sample.py"
    helper_file = repo / "tests" / "unit" / "helpers.py"
    baseline_file = repo / "tests" / "fixtures" / "baseline.json"
    app_file = repo / "app" / "services" / "sample.py"
    unrelated_file = repo / "app" / "services" / "unrelated.py"
    for path in (test_file, helper_file, baseline_file, app_file, unrelated_file):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("value = 1\n", encoding="utf-8")
    (repo / "scripts").mkdir()
    (repo / "scripts" / "quality_runner.py").write_text(
        "value = 1\n", encoding="utf-8")
    monkeypatch.setattr(qr, "REPO", repo)

    original = qr._shard_input_fingerprint()
    test_file.write_text("value = 2\n", encoding="utf-8")
    after_test_edit = qr._shard_input_fingerprint()
    test_file.write_text("value = 1\n", encoding="utf-8")
    app_file.write_text("value = 2\n", encoding="utf-8")
    after_app_edit = qr._shard_input_fingerprint()
    unrelated_file.write_text("value = 2\n", encoding="utf-8")
    after_unrelated_edit = qr._shard_input_fingerprint()
    helper_file.write_text("value = 2\n", encoding="utf-8")
    after_helper_edit = qr._shard_input_fingerprint()
    helper_file.write_text("value = 1\n", encoding="utf-8")
    baseline_file.write_text("value = 2\n", encoding="utf-8")
    after_baseline_edit = qr._shard_input_fingerprint()
    baseline_file.write_text("value = 1\n", encoding="utf-8")
    (repo / "scripts" / "quality_runner.py").write_text(
        "value = 2\n", encoding="utf-8")
    after_runner_edit = qr._shard_input_fingerprint()

    assert after_test_edit != original
    assert after_app_edit not in {original, after_test_edit}
    assert after_unrelated_edit != after_app_edit
    assert after_helper_edit != after_app_edit
    assert after_baseline_edit != after_app_edit
    assert after_runner_edit != after_app_edit


def test_shard_input_fingerprint_covers_repository_roots_and_dotfiles(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """deploy/config/examples/vendor/planning、vendored dist 与 dotfile 都是输入。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(qr, "REPO", repo)
    original = qr._shard_input_fingerprint()
    for relative in ("deploy/service.yml", "config/settings.py", "examples/demo.py",
                     "vendor/library.py", "vendor/pkg/dist/validator.py",
                     "planning/GOAL/BASELINE.md", ".env.example", ".dockerignore",
                     ".python-version", ".gitignore", ".github/dependabot.yml"):
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("input\n", encoding="utf-8")
        assert qr._shard_input_fingerprint() != original
        original = qr._shard_input_fingerprint()

    runtime_file = repo / "tmp" / "runtime.txt"
    runtime_file.parent.mkdir()
    runtime_file.write_text("runtime\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() == original
    for runtime_relative in ("data/runtime.bin", "logs/runtime.log"):
        path = repo / runtime_relative
        path.parent.mkdir()
        path.write_text("runtime\n", encoding="utf-8")
        assert qr._shard_input_fingerprint() == original

    evidence_file = repo / "planning" / "GOAL" / "evidence" / "run.log"
    evidence_file.parent.mkdir(parents=True)
    evidence_file.write_text("evidence\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() == original
    evidence_md = repo / "planning" / "GOAL" / "evidence" / "note.md"
    evidence_md.write_text("evidence markdown\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() != original
    evidence_md.unlink()
    assert qr._shard_input_fingerprint() == original

    executable = repo / "scripts" / "tool.sh"
    executable.parent.mkdir()
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o644)
    before_mode = qr._shard_input_fingerprint()
    executable.chmod(0o755)
    assert qr._shard_input_fingerprint() != before_mode


def test_shard_input_fingerprint_tracks_git_index_and_execution_identity(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """index 模式/跟踪状态、PYTEST_ADDOPTS 与解释器版本都参与恢复身份。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    script = repo / "tool.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o644)
    qr.subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    qr.subprocess.run(["git", "add", "tool.sh"], cwd=repo, check=True)
    monkeypatch.setattr(qr, "REPO", repo)

    original = qr._shard_input_fingerprint()
    qr.subprocess.run(["git", "update-index", "--chmod=+x", "tool.sh"],
                      cwd=repo, check=True)
    after_index_mode = qr._shard_input_fingerprint()
    assert after_index_mode != original
    qr.subprocess.run(["git", "rm", "--cached", "-f", "tool.sh"],
                      cwd=repo, check=True)
    assert qr._shard_input_fingerprint() != after_index_mode

    before_controls = qr._shard_input_fingerprint()
    monkeypatch.setenv("QUALITY_BACKEND_RESUME", "1")
    monkeypatch.setenv("QUALITY_BACKEND_RERUN_SHARDS", "2,4")
    assert qr._shard_input_fingerprint() == before_controls
    for key in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_PROJECT_DIR",
                "ZCODE_PROJECT_DIR", "ZCODE_PROCESS_LABEL", "XDG_SESSION_PATH",
                "SESSION_MANAGER"):
        monkeypatch.setenv(key, "session-specific")
        assert qr._shard_input_fingerprint() == before_controls
        monkeypatch.delenv(key)
    for key in ("DATA_DIR", "PI_JOURNEY_E2E", "REQUIRE_BROWSER",
                "ZCODE_PARITY_GENERATE", "ZCODE_PARITY_CASES"):
        monkeypatch.setenv(key, "changed")
        assert qr._shard_input_fingerprint() != before_controls
        monkeypatch.delenv(key)

    monkeypatch.setenv("PYTEST_ADDOPTS", "-k smoke")
    assert qr._shard_input_fingerprint() != after_index_mode
    monkeypatch.setattr(qr.sys, "version", qr.sys.version + " test-runtime")
    assert qr._shard_input_fingerprint() != after_index_mode


def test_shard_input_fingerprint_fails_closed_on_identity_errors(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """git index 或依赖元数据不可读时，指纹必须抛错而不是伪造有效身份。"""
    import importlib.metadata

    repo = tmp_path / "repo"
    repo.mkdir()
    qr.subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.setattr(qr, "REPO", repo)

    def fail_git(*args, **kwargs):
        raise qr.subprocess.CalledProcessError(1, args[0])

    with monkeypatch.context() as patch:
        patch.setattr(qr.subprocess, "run", fail_git)
        with pytest.raises(qr.subprocess.CalledProcessError):
            qr._shard_input_fingerprint()

    def fail_metadata():
        raise RuntimeError("metadata unavailable")

    monkeypatch.setattr(importlib.metadata, "distributions", fail_metadata)
    with pytest.raises(RuntimeError, match="metadata unavailable"):
        qr._shard_input_fingerprint()


def test_shard_input_fingerprint_tracks_cross_shard_and_dynamic_scans(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """跨片 test import 与 app/migration/workflow/docs/frontend 动态扫描均失效。"""
    repo = tmp_path / "repo"
    test_file = repo / "tests" / "test_sample.py"
    other_test_file = repo / "tests" / "other" / "test_other.py"
    relative_test_file = repo / "tests" / "test_relative.py"
    dynamic_test_file = repo / "tests" / "dynamic" / "test_mod.py"
    files = {
        test_file: (
            "from tests.other.test_other import VALUE\n"
            "from .test_relative import RELATIVE\n"
            'DYNAMIC = "tests.dynamic.test_mod"\n'
            'SCAN = "app"\nMIGRATIONS = "migrations"\n'
            'WORKFLOWS = ".github/workflows"\nDOCS = "docs"\n'
            'FRONTEND = "frontend"\nVALUE = 1\n'
        ),
        other_test_file: "VALUE = 1\n",
        relative_test_file: "RELATIVE = 1\n",
        dynamic_test_file: "VALUE = 1\n",
        repo / "app" / "existing.py": "value = 1\n",
        repo / "migrations" / "001.sql": "select 1;\n",
        repo / ".github" / "workflows" / "test.yml": "name: test\n",
        repo / "docs" / "readme.md": "docs\n",
        repo / "frontend" / "package.json": "{}\n",
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(qr, "REPO", repo)

    original = qr._shard_input_fingerprint()
    other_test_file.write_text("VALUE = 2\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() != original
    other_test_file.write_text("VALUE = 1\n", encoding="utf-8")
    relative_test_file.write_text("RELATIVE = 2\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() != original
    relative_test_file.write_text("RELATIVE = 1\n", encoding="utf-8")
    dynamic_test_file.write_text("VALUE = 2\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() != original
    dynamic_test_file.write_text("VALUE = 1\n", encoding="utf-8")

    test_file.write_text(test_file.read_text(encoding="utf-8") + 'SCAN_TESTS = "tests"\n',
                         encoding="utf-8")
    with_test_scan = qr._shard_input_fingerprint()
    unrelated_test = repo / "tests" / "unrelated" / "test_unrelated.py"
    unrelated_test.parent.mkdir(parents=True)
    unrelated_test.write_text("VALUE = 1\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() != with_test_scan
    unrelated_test.unlink()

    new_app = repo / "app" / "new.py"
    new_app.write_text("value = 1\n", encoding="utf-8")
    assert qr._shard_input_fingerprint() != with_test_scan
    new_app.unlink()

    for path in (repo / "migrations" / "001.sql",
                 repo / ".github" / "workflows" / "test.yml",
                 repo / "docs" / "readme.md",
                 repo / "frontend" / "package.json"):
        before = path.read_text(encoding="utf-8")
        path.write_text(before + "# edited\n", encoding="utf-8")
        assert qr._shard_input_fingerprint() != with_test_scan
        path.write_text(before, encoding="utf-8")


def test_subprocess_timeout_kills_process_group(
        qr: types.ModuleType, tmp_path: Path) -> None:
    """兜底超时返回 exit=124/timeout=True，且不遗留子进程。"""
    started = tmp_path / "child-started.txt"
    survived = tmp_path / "child-survived.txt"
    child_code = (
        "import pathlib, time; time.sleep(1.0); "
        f"pathlib.Path({str(survived)!r}).write_text('survived')"
    )
    code = (
        "import pathlib, subprocess, sys, time; "
        f"pathlib.Path({str(started)!r}).write_text('started'); "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "time.sleep(30)"
    )
    step = qr._run_subprocess_step(
        [sys.executable, "-c", code], cwd=tmp_path, timeout_s=0.5)
    assert step["exit"] == 124
    assert step["timeout"] is True
    assert "TIMEOUT" in step["tail"]
    assert started.exists()
    time.sleep(1.5)
    assert not survived.exists(), "timeout must kill the whole process group"


def test_subprocess_keyboard_interrupt_kills_process_group(
        qr: types.ModuleType, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    """Ctrl-C 中断也必须回收整个子进程组，不能污染恢复轮。"""
    started = tmp_path / "child-started.txt"
    survived = tmp_path / "child-survived.txt"
    child_code = (
        "import pathlib, time; time.sleep(1.0); "
        f"pathlib.Path({str(survived)!r}).write_text('survived')"
    )
    code = (
        "import pathlib, subprocess, sys, time; "
        f"pathlib.Path({str(started)!r}).write_text('started'); "
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "time.sleep(30)"
    )
    real_popen = qr.subprocess.Popen

    def interrupting_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        deadline = time.monotonic() + 5
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert started.exists(), "child process did not start before interrupt"
        real_communicate = proc.communicate
        calls = {"count": 0}

        def communicate(*comm_args, **comm_kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise KeyboardInterrupt
            return real_communicate(*comm_args, **comm_kwargs)

        proc.communicate = communicate
        return proc

    monkeypatch.setattr(qr.subprocess, "Popen", interrupting_popen)
    with pytest.raises(KeyboardInterrupt):
        qr._run_subprocess_step([sys.executable, "-c", code], cwd=tmp_path,
                                timeout_s=10)
    assert started.exists()
    time.sleep(1.5)
    assert not survived.exists(), "interrupt must kill the whole process group"
