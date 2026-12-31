#!/usr/bin/env python
"""模型目录漂移检查（只报告；ADR-0339 WP6 / model-catalog-refresh.yml）。

被 ``.github/workflows/model-catalog-refresh.yml``（周一 03:17 UTC +
workflow_dispatch）调用：隔离 checkout 上 ``build-vendor-pi.sh
--refresh-models`` 在线刷新后，比较 ``vendor/pi/.build-manifest.json`` 的
``model_data_cache_key``（= 聚合器 ``packages/ai/src/models.generated.ts``
sha256-16，算法见 build-vendor-pi.sh）与 ``--baseline-key``（pin 提交的
聚合器 digest）。口径见 ``docs/PI_RUNTIME_CONTRACT.md`` §20.4 与
``docs/PI_UPSTREAM_COMPAT_MATRIX.md`` H20。

退出码：
    0  无漂移（键相等；ADR-0366 复合键还须来源 pin 与 manifest pin 一致）
    2  漂移（键不等，或复合键的 pin 段 / ``model_data_source_pin`` 与
        manifest pin 不一致 → workflow 据此继续开 issue，只报告）
    3  构建失效（manifest 缺失 / 不可解析 / 缺 ``model_data_cache_key``，
        或 ``--baseline-key`` 非 16 位十六进制 —— 无法判定，直接红）

只报告：不升 pin、不改 floor、不改写仓库内任何文件；唯一的输出面是
``--github-output``（向 ``$GITHUB_OUTPUT`` 追加 ``drifted=true|false`` 行）
与 ``--body-file``（issue 正文 markdown）。全程只读 vendor。

本地等价命令（无参可跑；manifest 回退默认路径，baseline-key 回退从
vendor/pi pin 提交自算，算法同 workflow 的 baseline 步骤）::

    python scripts/model_catalog_drift_check.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = REPO_ROOT / "vendor" / "pi" / ".build-manifest.json"
VENDOR_DIR = REPO_ROOT / "vendor" / "pi"
AGGREGATOR_PATH = "packages/ai/src/models.generated.ts"

_HEX16_RE = re.compile(r"^[0-9a-f]{16}$")
# ADR-0366 复合缓存键：<agg16>-p<pin12>（遗留纯 <agg16> 仍接受，只报告口径）。
_COMPOSITE_KEY_RE = re.compile(r"^([0-9a-f]{16})-p([0-9a-f]{12})$")

EXIT_OK = 0
EXIT_DRIFT = 2
EXIT_INVALID = 3


def _compute_baseline_key() -> Optional[str]:
    """从 vendor/pi pin 提交读取聚合器内容的 sha256-16（workflow baseline 步骤同款）。"""
    try:
        blob = subprocess.run(
            ["git", "-C", str(VENDOR_DIR), "show", f"HEAD:{AGGREGATOR_PATH}"],
            check=True,
            capture_output=True,
            timeout=30,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    return hashlib.sha256(blob).hexdigest()[:16]


def _load_cache_key(manifest_path: Path) -> Optional[dict]:
    """读 manifest 缓存键面；缺失/损坏 → None（调用方 exit 3）。

    返回 ``{"key": <原文>, "agg16": <聚合器段>, "pin12": <pin 段或 None>,
    "source_pin": <model_data_source_pin 或 None>}``。兼容 ADR-0326 遗留纯
    ``<agg16>`` 键（pin12=None）与 ADR-0366 复合键。
    """
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    key = data.get("model_data_cache_key")
    if not isinstance(key, str) or not key:
        return None
    source_pin = data.get("model_data_source_pin")
    if not isinstance(source_pin, str):
        source_pin = None
    composite = _COMPOSITE_KEY_RE.match(key)
    if composite:
        return {"key": key, "agg16": composite.group(1),
                "pin12": composite.group(2), "source_pin": source_pin}
    if _HEX16_RE.match(key):
        return {"key": key, "agg16": key, "pin12": None, "source_pin": source_pin}
    return None


def _write_github_output(enabled: bool, drifted: Optional[bool]) -> None:
    """--github-output：向 $GITHUB_OUTPUT 追加 drifted=<bool> 行（append 语义）。

    ``drifted=None``（构建失效、结果无法判定）不写 —— workflow 只在 exit 2
    时消费 ``drifted``，exit 3 直接红；未启用 flag 或写失败均不改变退出码。
    """
    if not enabled or drifted is None:
        return
    value = os.environ.get("GITHUB_OUTPUT")
    if not value:
        return
    try:
        with Path(value).open("a", encoding="utf-8") as f:
            f.write(f"drifted={'true' if drifted else 'false'}\n")
    except OSError as exc:
        # 写 output 失败不改变退出码，但要留痕（债务棘轮：静默 except 零容忍）。
        print(f"WARN: GITHUB_OUTPUT 写入失败: {exc}", file=sys.stderr)


def _read_manifest_pin(manifest_path: Path) -> Optional[str]:
    """读 manifest 的 ``pin`` 字段（body 披露用；失败诚实 unknown，不阻断）。"""
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        got = data.get("pin")
        if isinstance(got, str):
            return got
    return None


def _render_body(
    manifest_path: Path,
    cache_key: str,
    baseline_key: str,
    pin: Optional[str],
    reason: str = "",
) -> str:
    lines = [
        "## model catalog drift（只报告）",
        "",
        f"- manifest: `{manifest_path}`",
        f"- pin: `{pin or 'unknown'}`",
        f"- manifest `model_data_cache_key`: `{cache_key}`",
        f"- baseline（pin 提交聚合器 digest）: `{baseline_key}`",
    ]
    if reason:
        lines.append(f"- 判定原因: {reason}")
    lines += [
        "",
        "在线刷新后的聚合器 digest 与 pin 提交不一致 —— 上游 models.dev",
        "目录已漂移。本 issue 只报告：**绝不升 pin、不改 floor**；升级",
        "须按 PI_UPSTREAM_COMPAT_MATRIX §3 的六步证据流程评估。",
        "",
        f"baseline key 来源：`git -C vendor/pi show HEAD:{AGGREGATOR_PATH}`",
        "的 sha256 前 16 位（见 `scripts/build-vendor-pi.sh`；ADR-0366 起",
        "缓存键 = `<agg16>-p<pin12>` 复合键 + SOURCE 来源指纹）。",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="模型目录漂移检查（只报告；ADR-0339 WP6）",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help=f"构建 manifest 路径（默认 {DEFAULT_MANIFEST}）",
    )
    parser.add_argument(
        "--baseline-key",
        default=None,
        help="pin 提交聚合器 digest（sha256-16）；缺省时从 vendor/pi pin 自算",
    )
    parser.add_argument(
        "--github-output",
        action="store_true",
        help="向 $GITHUB_OUTPUT 追加 drifted=true|false（供 workflow gate 判定）",
    )
    parser.add_argument(
        "--body-file",
        type=Path,
        default=None,
        help="漂移时写出 issue 正文 markdown（无漂移时不写）",
    )
    args = parser.parse_args(argv)

    manifest_path = (
        args.manifest if args.manifest.is_absolute()
        else (Path.cwd() / args.manifest)
    ).resolve()
    cache_key = _load_cache_key(manifest_path)
    if cache_key is None:
        print(
            f"INVALID: manifest 不可判定（缺失/不可解析/缺 model_data_cache_key）: "
            f"{manifest_path}",
        )
        _write_github_output(args.github_output, None)
        return EXIT_INVALID

    baseline_key = args.baseline_key
    if baseline_key is None:
        baseline_key = _compute_baseline_key()
        if baseline_key is None:
            print("INVALID: 无法从 vendor/pi pin 自算 baseline key（submodule 未检出？）")
            _write_github_output(args.github_output, None)
            return EXIT_INVALID
    if not _HEX16_RE.match(baseline_key):
        print(f"INVALID: --baseline-key 须为 16 位十六进制，实际 {baseline_key!r}")
        _write_github_output(args.github_output, None)
        return EXIT_INVALID

    manifest_pin = _read_manifest_pin(manifest_path)
    # ADR-0366 来源绑定对账：复合键的 pin 段与 manifest pin、
    # model_data_source_pin 与 manifest pin 三方一致才判无漂移。
    if cache_key["pin12"] is not None:
        pin_segment_ok = (
            manifest_pin is not None and cache_key["pin12"] == manifest_pin[:12]
        )
        source_pin_ok = (
            cache_key["source_pin"] is None or (
                manifest_pin is not None
                and cache_key["source_pin"] == manifest_pin
            )
        )
        if not (pin_segment_ok and source_pin_ok):
            body = _render_body(
                manifest_path, cache_key["key"], baseline_key, manifest_pin,
                reason=(
                    "composite cache key provenance mismatch: "
                    f"key pin segment={cache_key['pin12']}, "
                    f"source_pin={cache_key['source_pin'] or 'absent'}, "
                    f"manifest pin={manifest_pin or 'unknown'}"
                ),
            )
            if args.body_file is not None:
                args.body_file.parent.mkdir(parents=True, exist_ok=True)
                args.body_file.write_text(body, encoding="utf-8")
            print(
                f"DRIFT: provenance mismatch — manifest pin={manifest_pin} "
                f"key={cache_key['key']} source_pin={cache_key['source_pin']} "
                "（只报告；升 pin 须六步证据）",
            )
            _write_github_output(args.github_output, True)
            return EXIT_DRIFT

    if cache_key["agg16"] == baseline_key:
        legacy_note = (
            "" if cache_key["pin12"] is not None
            else "（遗留纯聚合器键：ADR-0366 后新构建写入复合键 + SOURCE 指纹）"
        )
        print(f"NO DRIFT: model_data_cache_key == baseline == {cache_key['key']}{legacy_note}")
        _write_github_output(args.github_output, False)
        return EXIT_OK

    body = _render_body(manifest_path, cache_key["key"], baseline_key, manifest_pin)
    if args.body_file is not None:
        args.body_file.parent.mkdir(parents=True, exist_ok=True)
        args.body_file.write_text(body, encoding="utf-8")
    print(
        f"DRIFT: manifest model_data_cache_key={cache_key['key']} != "
        f"baseline={baseline_key}（只报告；升 pin 须六步证据）",
    )
    _write_github_output(args.github_output, True)
    return EXIT_DRIFT


if __name__ == "__main__":
    sys.exit(main())
