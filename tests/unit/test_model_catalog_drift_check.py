"""scripts/model_catalog_drift_check.py 的夹具自测（ADR-0339 WP6）。

三份夹具 manifest 分别覆盖三个退出码（0 无漂移 / 2 漂移 / 3 构建失效），
并断言 ``--github-output`` 与 ``--body-file`` 两个输出面的内容。全程只读
tmp_path 夹具：不访问网络、不依赖 vendor/pi 检出。CLI 子进程口径与
tests/unit/test_debt_ratchet.py 同款；GITHUB_OUTPUT 断言同
tests/test_ci_journey_smoke_diff_contract.py（append 行格式）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "model_catalog_drift_check.py"

BASELINE_KEY = "3f775249b6724b8b"
DRIFTED_KEY = "843110b7616ae3bb"


def _run(
    tmp_path: Path,
    manifest: Path | None,
    baseline_key: str | None,
    *,
    github_output: bool = True,
    body_file: bool = True,
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"}
    out_file = tmp_path / "github_output.txt"
    out_file.write_text("", encoding="utf-8")
    body_path = tmp_path / "drift-body.md"
    if github_output:
        env["GITHUB_OUTPUT"] = str(out_file)
    argv = [sys.executable, str(SCRIPT)]
    if manifest is not None:
        argv += ["--manifest", str(manifest)]
    if baseline_key is not None:
        argv += ["--baseline-key", baseline_key]
    if body_file:
        argv += ["--body-file", str(body_path)]
    if github_output:
        argv += ["--github-output"]
    completed = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    completed.github_output = out_file  # type: ignore[attr-defined]
    completed.body_path = body_path  # type: ignore[attr-defined]
    return completed


def _write_manifest(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / ".build-manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _manifest_payload(cache_key: str) -> dict:
    return {
        "pin": "867444aa64f64a5dd69efe74a620530fa5fd37ea",
        "describe": "v1.8.0",
        "model_data_mode": "cache",
        "model_data_cache_key": cache_key,
        "built_at": "2026-12-10T13:15:22Z",
    }


def test_exit0_no_drift(tmp_path):
    """键相等 → exit 0，GITHUB_OUTPUT 追加 drifted=false，不写 body。"""
    manifest = _write_manifest(tmp_path, _manifest_payload(BASELINE_KEY))
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 0, done.stderr
    assert "NO DRIFT" in done.stdout
    assert done.github_output.read_text(encoding="utf-8").splitlines() == [
        "drifted=false",
    ]
    assert not done.body_path.exists()


def test_exit2_drift_writes_body_and_output(tmp_path):
    """键不等 → exit 2，drifted=true，body 写入两侧键与只报告口径。"""
    manifest = _write_manifest(tmp_path, _manifest_payload(DRIFTED_KEY))
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 2, done.stderr
    assert "DRIFT" in done.stdout
    assert done.github_output.read_text(encoding="utf-8").splitlines() == [
        "drifted=true",
    ]
    body = done.body_path.read_text(encoding="utf-8")
    assert BASELINE_KEY in body and DRIFTED_KEY in body
    assert "只报告" in body
    assert "绝不升 pin" in body


def test_exit3_unparsable_manifest(tmp_path):
    """manifest 不可解析 → exit 3（构建失效），不写 GITHUB_OUTPUT 行。"""
    manifest = tmp_path / ".build-manifest.json"
    manifest.write_text("{not json", encoding="utf-8")
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 3, done.stderr
    assert "INVALID" in done.stdout
    assert done.github_output.read_text(encoding="utf-8") == ""


def test_exit3_manifest_missing_cache_key(tmp_path):
    """manifest 缺 model_data_cache_key 字段 → exit 3。"""
    manifest = _write_manifest(tmp_path, {"pin": "867444aa64f64a5dd69efe74a620530fa5fd37ea"})
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 3, done.stderr


def test_exit3_malformed_baseline_key(tmp_path):
    """--baseline-key 非 16 位十六进制 → exit 3（无法判定）。"""
    manifest = _write_manifest(tmp_path, _manifest_payload(BASELINE_KEY))
    done = _run(tmp_path, manifest, "not-hex")
    assert done.returncode == 3, done.stderr


def test_no_github_output_flag_touches_nothing(tmp_path):
    """未启用 --github-output 时不消费环境变量；无漂移不落 body。"""
    manifest = _write_manifest(tmp_path, _manifest_payload(BASELINE_KEY))
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"}
    out_file = tmp_path / "untouched.txt"
    out_file.write_text("keep", encoding="utf-8")
    argv = [
        sys.executable, str(SCRIPT),
        "--manifest", str(manifest),
        "--baseline-key", BASELINE_KEY,
    ]
    done = subprocess.run(
        argv, capture_output=True, text=True, timeout=60, env=env, check=False,
    )
    assert done.returncode == 0, done.stderr
    assert out_file.read_text(encoding="utf-8") == "keep"


def test_drift_script_is_tracked_not_swallowed_by_scripts_ignore():
    """/scripts/* 整目录忽略、逐个白名单放行 —— #2412 的漂移检查脚本就是这样
    被吞掉未入库的：本地磁盘有文件，adr_waterfall / preflight 照样绿，只有
    干净检出（CI）才暴露工作流引用了一个不存在的脚本。"""
    import subprocess

    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "scripts/model_catalog_drift_check.py"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert tracked.returncode == 0, (
        "scripts/model_catalog_drift_check.py 未被 git 跟踪："
        "需在 .gitignore 加 !/scripts/model_catalog_drift_check.py 白名单")
    workflow = (REPO_ROOT / ".github" / "workflows" / "model-catalog-refresh.yml").read_text(
        encoding="utf-8")
    assert "python scripts/model_catalog_drift_check.py" in workflow


# ── ADR-0366：复合缓存键与来源 pin 绑定对账 ─────────────────────────────────


def _manifest_payload_composite(cache_key: str, *, source_pin: str | None = None) -> dict:
    payload = _manifest_payload(cache_key)
    if source_pin is not None:
        payload["model_data_source_pin"] = source_pin
    return payload


def test_exit0_composite_key_with_matching_pin(tmp_path):
    """复合键 <agg16>-p<pin12> 且 pin 段/source_pin 与 manifest pin 一致 → exit 0。"""
    manifest_pin = "867444aa64f64a5dd69efe74a620530fa5fd37ea"
    key = f"{BASELINE_KEY}-p{manifest_pin[:12]}"
    manifest = _write_manifest(
        tmp_path, _manifest_payload_composite(key, source_pin=manifest_pin))
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert "NO DRIFT" in done.stdout
    assert done.github_output.read_text(encoding="utf-8") == "drifted=false\n"


def test_exit2_composite_key_pin_segment_mismatch(tmp_path):
    """复合键 pin 段 ≠ manifest pin → 来源失配 drift（exit 2）。"""
    manifest_pin = "867444aa64f64a5dd69efe74a620530fa5fd37ea"
    other_pin12 = "0" * 12
    key = f"{BASELINE_KEY}-p{other_pin12}"
    manifest = _write_manifest(
        tmp_path, _manifest_payload_composite(key, source_pin=manifest_pin))
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 2
    assert "provenance mismatch" in done.stdout
    assert done.github_output.read_text(encoding="utf-8") == "drifted=true\n"


def test_exit2_composite_key_source_pin_mismatch(tmp_path):
    """model_data_source_pin ≠ manifest pin → 来源失配 drift（exit 2）。"""
    manifest_pin = "867444aa64f64a5dd69efe74a620530fa5fd37ea"
    key = f"{BASELINE_KEY}-p{manifest_pin[:12]}"
    manifest = _write_manifest(
        tmp_path, _manifest_payload_composite(key, source_pin="1" * 40))
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 2
    assert "provenance mismatch" in done.stdout


def test_exit0_legacy_key_still_accepted_with_note(tmp_path):
    """遗留纯聚合器键（无 pin 段）→ 仍 exit 0，但注明复合键口径。"""
    manifest = _write_manifest(tmp_path, _manifest_payload(BASELINE_KEY))
    done = _run(tmp_path, manifest, BASELINE_KEY)
    assert done.returncode == 0, done.stderr
    assert "NO DRIFT" in done.stdout
    assert "遗留纯聚合器键" in done.stdout
