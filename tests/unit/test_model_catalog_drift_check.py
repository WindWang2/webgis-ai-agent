"""``scripts/model_catalog_drift_check.py`` 退出码契约（ADR-0339 WP6）。

工作流 model-catalog-refresh.yml 按 ``PIPESTATUS[0]`` 消费退出码：
0 = 无漂移、2 = 漂移（继续开 issue，不算步骤失败）、3 = 无法判定（直接红）。
脚本只报告、绝不升 pin —— 这里用临时 manifest 钉住四个出口的形状。
"""

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "model_catalog_drift_check.py"


@pytest.fixture(scope="module")
def main():
    spec = importlib.util.spec_from_file_location("model_catalog_drift_check", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.main


def _manifest(tmp_path, key="a" * 16):
    path = tmp_path / ".build-manifest.json"
    path.write_text(json.dumps({
        "model_data_cache_key": key, "pin": "abc1234",
        "describe": "v1.8.0-14-gabc1234", "model_data_mode": "online",
    }), encoding="utf-8")
    return path


def test_no_drift_exits_zero(main, tmp_path, capsys):
    rc = main(["--manifest", str(_manifest(tmp_path)), "--baseline-key", "a" * 16])
    assert rc == 0
    assert "NO DRIFT" in capsys.readouterr().out


def test_drift_exits_two_and_reports_only(main, tmp_path, capsys):
    body = tmp_path / "body.md"
    output = tmp_path / "github-output"
    rc = main([
        "--manifest", str(_manifest(tmp_path, key="b" * 16)),
        "--baseline-key", "a" * 16,
        "--github-output", str(output), "--body-file", str(body),
    ])
    assert rc == 2
    assert "DRIFT" in capsys.readouterr().out
    assert output.read_text(encoding="utf-8") == "drifted=true\n"
    text = body.read_text(encoding="utf-8")
    # 正文如实列出两键，并声明只报告、升 pin 走六步证据链。
    assert "`" + "a" * 16 + "`" in text and "`" + "b" * 16 + "`" in text
    assert "只报告" in text and "六步证据链" in text


def test_matching_keys_do_not_flag_drift_in_github_output(main, tmp_path):
    output = tmp_path / "github-output"
    rc = main([
        "--manifest", str(_manifest(tmp_path)), "--baseline-key", "a" * 16,
        "--github-output", str(output),
    ])
    assert rc == 0
    assert output.read_text(encoding="utf-8") == "drifted=false\n"


@pytest.mark.parametrize(
    "payload",
    [
        None,                                   # manifest 缺失
        "{not json",                             # 损坏
        json.dumps(["not", "an", "object"]),     # 顶层非对象
        json.dumps({"model_data_cache_key": "short"}),      # 键长不符
        json.dumps({"other": "field"}),          # 键缺席
    ],
)
def test_unreadable_manifest_is_indeterminate(main, tmp_path, payload, capsys):
    path = tmp_path / ".build-manifest.json"
    if payload is not None:
        path.write_text(payload, encoding="utf-8")
    output = tmp_path / "github-output"
    rc = main([
        "--manifest", str(path), "--baseline-key", "a" * 16,
        "--github-output", str(output), "--body-file", str(tmp_path / "b.md"),
    ])
    assert rc == 3
    assert "INDETERMINATE" in capsys.readouterr().err
    # 无法判定：既不写 drifted 标志，也不产 issue 正文。
    assert not output.exists() and not (tmp_path / "b.md").exists()


def test_missing_baseline_key_without_submodule_is_indeterminate(
    main, tmp_path, monkeypatch, capsys,
):
    # vendor/pi 子模块缺席 → 基线键导不出 → exit 3（绝不拿空基线判「无漂移」）。
    monkeypatch.setattr(Path, "exists", lambda self: False)
    rc = main(["--manifest", str(_manifest(tmp_path))])
    assert rc == 3


def test_drift_script_is_tracked_not_swallowed_by_scripts_ignore():
    """/scripts/* 整目录忽略、逐个白名单放行 —— #2412 的漂移检查脚本就是这样
    被吞掉未入库的：本地磁盘有文件，adr_waterfall / preflight 照样绿，只有
    干净检出（CI）才暴露工作流引用了一个不存在的脚本。"""
    import subprocess

    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "scripts/model_catalog_drift_check.py"],
        cwd=REPO, capture_output=True, text=True, check=False)
    assert tracked.returncode == 0, (
        "scripts/model_catalog_drift_check.py 未被 git 跟踪："
        "需在 .gitignore 加 !/scripts/model_catalog_drift_check.py 白名单")
    workflow = (REPO / ".github" / "workflows" / "model-catalog-refresh.yml").read_text(
        encoding="utf-8")
    assert "python scripts/model_catalog_drift_check.py" in workflow
