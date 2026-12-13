#!/usr/bin/env python
"""模型目录漂移检查（ADR-0339 WP6；只报告，绝不升 pin）。

比较 `.build-manifest.json` 的 ``model_data_cache_key``（最近一次在线重建
实际采用的聚合器输出 sha256-16）与 pin 提交内 ``models.generated.ts`` 的
digest（基线键）。上游聚合器前进 → 两键不一致 = DRIFT → 只开 issue 报告；
升 pin 须按 PI_UPSTREAM_COMPAT_MATRIX §3 的六步证据链，本脚本不代做。

退出码契约（docs/PI_RUNTIME_CONTRACT.md §20.4）：
  0 = NO DRIFT（键一致）
  2 = DRIFT（键不一致 —— CI 侧继续开 issue，本退出码被工作流按
      ``PIPESTATUS[0]`` 消费，不视为步骤失败）
  3 = 无法判定（manifest 缺失/损坏、vendor/pi 子模块缺席或读取失败 ——
      工作流按非 0/2 退出码直接红）

用法：
    python scripts/model_catalog_drift_check.py                # 本地等价命令
    python scripts/model_catalog_drift_check.py \
        --manifest vendor/pi/.build-manifest.json \
        --baseline-key <sha256-16> \
        --github-output --body-file model-catalog-drift-body.md

``--github-output``（flag）把 ``drifted=true|false`` 追加到 ``$GITHUB_OUTPUT``；
也可 ``--github-output <path>`` 显式指定文件。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = REPO / "vendor" / "pi" / ".build-manifest.json"
PIN_MODEL_DATA = "packages/ai/src/models.generated.ts"
KEY_LENGTH = 16


def _sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:KEY_LENGTH]


def _read_manifest(path: Path) -> tuple[str | None, dict]:
    """读 manifest 的 model_data_cache_key 与元数据；缺失/损坏 → (None, {})。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, {}
    if not isinstance(payload, dict):
        return None, {}
    key = payload.get("model_data_cache_key")
    if not isinstance(key, str) or len(key) != KEY_LENGTH:
        return None, {}
    return key, payload


def _pin_baseline_key() -> str | None:
    """从 vendor/pi 子模块 pin 提交读 models.generated.ts 的 sha256-16。

    子模块未 init / 非 git 仓 / 路径缺席 → None（exit 3 —— 无法判定）。
    """
    vendor = REPO / "vendor" / "pi"
    if not (vendor / ".git").exists():
        return None
    try:
        raw = subprocess.run(
            ["git", "-C", str(vendor), "show", f"HEAD:{PIN_MODEL_DATA}"],
            capture_output=True, check=True, timeout=60,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    return _sha16(raw)


def _append_github_output(target: Path, drifted: bool) -> None:
    with target.open("a", encoding="utf-8") as fh:
        fh.write(f"drifted={'true' if drifted else 'false'}\n")


def _body(manifest_path: Path, baseline: str, current: str, meta: dict) -> str:
    return "\n".join([
        "## PI vendor 模型目录漂移（只报告）",
        "",
        f"- pin：`{meta.get('pin', 'unknown')}`（{meta.get('describe', 'unknown')}）",
        f"- 基线键（pin 提交 models.generated.ts sha256-16）：`{baseline}`",
        f"- 当前键（{manifest_path} model_data_cache_key，"
        f"mode={meta.get('model_data_mode', 'unknown')}）：`{current}`",
        "",
        "上游聚合器输出已与 pin 内目录不一致。**本 issue 只报告；升 pin 必须",
        "按 docs/PI_UPSTREAM_COMPAT_MATRIX.md §3 的六步证据链**，禁止由本",
        "工作流自动改写隔离 pin（ADR-0339 WP6 契约）。",
        "",
        "复核：`python scripts/model_catalog_drift_check.py`（exit 0/2/3）。",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST,
                        help="build manifest 路径（默认 vendor/pi/.build-manifest.json）")
    parser.add_argument("--baseline-key", default=None,
                        help="pin 提交聚合器 sha256-16（缺省由 vendor/pi 子模块现算）")
    parser.add_argument("--github-output", nargs="?", const="ENV", default=None,
                        metavar="PATH",
                        help="追加 drifted=true|false（flag 形态写 $GITHUB_OUTPUT）")
    parser.add_argument("--body-file", type=Path, default=None,
                        help="issue 正文 markdown 输出路径")
    args = parser.parse_args(argv)

    current, meta = _read_manifest(args.manifest)
    baseline = args.baseline_key or _pin_baseline_key()
    if current is None or baseline is None:
        print(
            f"[model-catalog-drift] INDETERMINATE (exit 3)："
            f"manifest 可读={current is not None}，"
            f"基线键可导出={baseline is not None}",
            file=sys.stderr,
        )
        return 3

    drifted = current != baseline
    if drifted:
        print(f"[model-catalog-drift] DRIFT：baseline={baseline} current={current}")
        if args.body_file is not None:
            args.body_file.write_text(
                _body(args.manifest, baseline, current, meta), encoding="utf-8")
    else:
        print(f"[model-catalog-drift] NO DRIFT（{baseline}）")

    if args.github_output is not None:
        if args.github_output == "ENV":
            env_value = os.environ.get("GITHUB_OUTPUT")
            if env_value:
                _append_github_output(Path(env_value), drifted)
            else:
                print("[model-catalog-drift] --github-output 但 GITHUB_OUTPUT 未设，跳过",
                      file=sys.stderr)
        else:
            _append_github_output(Path(args.github_output), drifted)
    return 2 if drifted else 0


if __name__ == "__main__":
    raise SystemExit(main())
