#!/usr/bin/env python3
"""Pi 上游版本哨兵（P6 / ADR-0319）：只读比较 + 隔离构建验证 + 四栏裁决草稿。

用法：
  python scripts/pi_upstream_sentinel.py --from v1.7.0 --to v1.7.0
  python scripts/pi_upstream_sentinel.py --from v1.7.0 --to main --output docs/PI_UPSTREAM_SENTINEL.md

约束（矩阵 §3 & §4.6）：
- **绝不**修改主仓库 ``vendor/pi`` 的工作树、gitlink 或 ``PI_MIN_VENDOR_TAG``；
- 所有构建与探针均在 ``TemporaryDirectory`` 隔离克隆中执行，通过 ``PI_VENDOR_DIR``
  指向隔离目录运行 ``scripts/pi_doctor.py`` 与两份契约测试；
- 任一验证步骤失败不中断脚本，如实记录状态、退出码与摘要；
- 对未发布 ``main`` 严格遵守矩阵 §3 第 6 条（无正式 release tag 前禁止升 pin）。
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import logging
logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

PROTOCOL_DOCS: tuple[str, ...] = (
    "packages/coding-agent/docs/json.md",
    "packages/coding-agent/docs/rpc.md",
    "packages/coding-agent/docs/rpc-commands.md",
    "packages/coding-agent/docs/rpc-extension-ui.md",
)

CORE_HOST_WATCH_PATHS: tuple[str, ...] = (
    "packages/coding-agent/src/modes/rpc",
    "packages/coding-agent/src/core/agent-session.ts",
    "packages/coding-agent/src/core/agent-session-runtime.ts",
    "packages/coding-agent/src/core/session-manager.ts",
    "packages/coding-agent/src/core/extensions/types.ts",
    "packages/coding-agent/package.json",
)


def _seed_model_data_cache(iso_root: Path, iso_vendor: Path, to_sha: str) -> str:
    """宿主 model-data 缓存 → 隔离仓（ADR-0326，goal P5 WP2；ADR-0366 来源绑定）。

    缓存是机器本地（gitignored），``git clone`` 天然不带 —— 不播种则隔离
    构建只能走在线路径，每次都要赌六个在线目录的可用性（radius TLS 抖动
    在矩阵 §4.6 与本哨兵实测中均已两次暴露）。ADR-0366 起缓存命名空间 =
    ``<agg16>-p<pin12>`` 复合键（SOURCE 来源指纹）：按**目标 pin**（非宿主
    gitlink）取复合键缓存复制；复合键缺席而遗留 ``<agg16>`` 条目带 SOURCE
    且其 pin 与目标 pin 一致时按同构复制（隔离构建脚本内完成迁移校验）。
    键同来源异一律 skip（诚实降级走在线路径），绝不跨 pin 供给。
    """
    import hashlib

    aggregator = iso_vendor / "packages/ai/src/models.generated.ts"
    if not aggregator.is_file():
        return "cache seed skipped: aggregator missing"
    agg16 = hashlib.sha256(aggregator.read_bytes()).hexdigest()[:16]
    pin12 = to_sha[:12]
    cache_root = REPO_ROOT / "vendor-build-cache" / "models"
    dst = iso_root / "vendor-build-cache" / "models" / f"{agg16}-p{pin12}"
    src = cache_root / f"{agg16}-p{pin12}"
    if not (src / "SHA256SUMS").is_file():
        legacy = cache_root / agg16
        legacy_note = ""
        if (legacy / "SHA256SUMS").is_file():
            src_pin = ""
            src_file = legacy / "SOURCE"
            if src_file.is_file():
                for line in src_file.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.startswith("pin="):
                        src_pin = line[4:].strip()
                        break
            if src_pin == to_sha:
                src = legacy
                legacy_note = " (legacy entry, provenance pin verified)"
            else:
                return (
                    f"cache seed skipped: provenance mismatch for key {agg16} "
                    f"(entry pin {src_pin[:12] or 'unknown/absent'} != target pin {pin12})"
                )
        else:
            return f"cache seed skipped: no host cache for key {agg16}-p{pin12}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(src, dst)
    except OSError as exc:  # review P2-4：播种失败如实降级（在线路径），不炸 run
        return f"cache seed failed ({type(exc).__name__}); fallback to online path"
    return f"cache seeded key {agg16}-p{pin12}{legacy_note}"


@dataclass
class DocDiffResult:
    path: str
    from_bytes: int | None
    to_bytes: int | None
    changed: bool
    status: str  # unchanged | modified | added | deleted | missing_both
    added_lines: int = 0
    removed_lines: int = 0
    diff_excerpt: str = ""


@dataclass
class StepOutcome:
    name: str
    ok: bool
    returncode: int
    duration_s: float
    summary: str
    skipped: bool = False
    stdout_tail: str = ""
    stderr_tail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _step_badge(step: StepOutcome) -> str:
    if step.skipped:
        return "SKIPPED"
    if step.extra.get("partial"):
        return "PARTIAL"
    return "PASS" if step.ok else "FAIL"


def _run(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> tuple[int, str, str, float]:
    t0 = time.monotonic()
    try:
        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return res.returncode, res.stdout, res.stderr, time.monotonic() - t0
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, f"timeout after {timeout}s\n{err}", time.monotonic() - t0
    except OSError as exc:
        return 127, "", str(exc), time.monotonic() - t0


def _git_bytes(vendor_dir: Path, rev: str, rel_path: str) -> bytes | None:
    try:
        res = subprocess.run(
            ["git", "-C", str(vendor_dir), "show", f"{rev}:{rel_path}"],
            capture_output=True,
            timeout=15.0,
        )
        if res.returncode != 0:
            return None
        return res.stdout
    except (OSError, subprocess.SubprocessError):
        return None


def _resolve_rev(vendor_dir: Path, ref: str) -> str:
    # ADR-0355 WP6：只有 ``main`` 这种上游主干 sentinel 入口以远端跟踪
    # 分支为准；本地 ``main`` 常常是构建/升级留下的陈旧 checkout，若
    # 先试本地分支会静默评估旧主干。正式版本 ref 保持原有本地/tag 优先
    # 语义（tag 是发布精确锚点，本波不扩大解析行为变化面）。
    candidates = (
        (f"origin/{ref}", ref, f"refs/tags/{ref}")
        if ref == "main"
        else (ref, f"origin/{ref}", f"refs/tags/{ref}")
    )
    for candidate in candidates:
        rc, out, _err, _ = _run(
            ["git", "-C", str(vendor_dir), "rev-parse", "--verify", f"{candidate}^{{commit}}"],
            cwd=REPO_ROOT,
            timeout=15.0,
        )
        if rc == 0 and out.strip():
            return out.strip()
    raise SystemExit(f"cannot resolve vendor revision {ref!r} in {vendor_dir}")


def _describe_rev(vendor_dir: Path, sha: str) -> tuple[str, list[str]]:
    rc, desc_out, _, _ = _run(
        ["git", "-C", str(vendor_dir), "describe", "--tags", "--exact-match", sha],
        cwd=REPO_ROOT,
        timeout=10.0,
    )
    tags = [line.strip() for line in desc_out.splitlines() if line.strip()] if rc == 0 else []
    rc2, long_desc, _, _ = _run(
        ["git", "-C", str(vendor_dir), "describe", "--tags", "--always", sha],
        cwd=REPO_ROOT,
        timeout=10.0,
    )
    describe = long_desc.strip() if rc2 == 0 and long_desc.strip() else sha[:12]
    return describe, tags


def _diff_protocol_docs(vendor_dir: Path, from_sha: str, to_sha: str) -> list[DocDiffResult]:
    results: list[DocDiffResult] = []
    for rel_path in PROTOCOL_DOCS:
        b_from = _git_bytes(vendor_dir, from_sha, rel_path)
        b_to = _git_bytes(vendor_dir, to_sha, rel_path)
        if b_from is None and b_to is None:
            results.append(DocDiffResult(rel_path, None, None, False, "missing_both"))
            continue
        if b_from is None:
            lines = b_to.decode("utf-8", "replace").splitlines()
            results.append(DocDiffResult(rel_path, None, len(b_to), True, "added", added_lines=len(lines)))
            continue
        if b_to is None:
            lines = b_from.decode("utf-8", "replace").splitlines()
            results.append(DocDiffResult(rel_path, len(b_from), None, True, "deleted", removed_lines=len(lines)))
            continue
        if b_from == b_to:
            results.append(DocDiffResult(rel_path, len(b_from), len(b_to), False, "unchanged"))
            continue
        from_lines = b_from.decode("utf-8", "replace").splitlines()
        to_lines = b_to.decode("utf-8", "replace").splitlines()
        diff_lines = list(
            difflib.unified_diff(
                from_lines,
                to_lines,
                fromfile=f"a/{rel_path}",
                tofile=f"b/{rel_path}",
                lineterm="",
            )
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        excerpt = "\n".join(diff_lines[:80])
        results.append(
            DocDiffResult(
                rel_path,
                len(b_from),
                len(b_to),
                True,
                "modified",
                added_lines=added,
                removed_lines=removed,
                diff_excerpt=excerpt,
            )
        )
    return results


def _bucket_for_path(path: str) -> str:
    if path in PROTOCOL_DOCS:
        return "protocol_docs"
    if path.startswith("packages/coding-agent/src/modes/rpc"):
        return "coding_agent_rpc"
    if path.startswith(("packages/coding-agent/src/core/", "packages/coding-agent/src/extensions/")):
        return "coding_agent_core_ext"
    if path.startswith("packages/coding-agent/"):
        return "coding_agent_other"
    if path.startswith(("packages/ai/", "packages/agent/", "packages/codemode/", "packages/schema/")):
        return "pi_ai_agent_codemode_schema"
    return "apps_and_other"


def _collect_git_diff_stats(vendor_dir: Path, from_sha: str, to_sha: str) -> dict[str, Any]:
    if from_sha == to_sha:
        return {
            "commits_ahead": 0,
            "total_files": 0,
            "buckets": {},
            "watch_files": {},
        }
    rc, count_out, _, _ = _run(
        ["git", "-C", str(vendor_dir), "rev-list", "--count", f"{from_sha}..{to_sha}"],
        cwd=REPO_ROOT,
        timeout=20.0,
    )
    commits_ahead = int(count_out.strip()) if rc == 0 and count_out.strip().isdigit() else -1

    rc2, numstat_out, _, _ = _run(
        ["git", "-C", str(vendor_dir), "diff", "--numstat", f"{from_sha}..{to_sha}"],
        cwd=REPO_ROOT,
        timeout=30.0,
    )
    buckets: dict[str, dict[str, int]] = {}
    total_files = 0
    if rc2 == 0:
        for line in numstat_out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) != 3:
                continue
            add_s, del_s, path = parts
            total_files += 1
            bucket = _bucket_for_path(path)
            entry = buckets.setdefault(bucket, {"files": 0, "added": 0, "deleted": 0})
            entry["files"] += 1
            if add_s.isdigit():
                entry["added"] += int(add_s)
            if del_s.isdigit():
                entry["deleted"] += int(del_s)

    watch_files: dict[str, dict[str, int]] = {}
    rc3, watch_out, _, _ = _run(
        [
            "git",
            "-C",
            str(vendor_dir),
            "diff",
            "--numstat",
            f"{from_sha}..{to_sha}",
            "--",
            *CORE_HOST_WATCH_PATHS,
        ],
        cwd=REPO_ROOT,
        timeout=20.0,
    )
    if rc3 == 0:
        for line in watch_out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) != 3:
                continue
            add_s, del_s, path = parts
            watch_files[path] = {
                "added": int(add_s) if add_s.isdigit() else 0,
                "deleted": int(del_s) if del_s.isdigit() else 0,
            }

    return {
        "commits_ahead": commits_ahead,
        "total_files": total_files,
        "buckets": buckets,
        "watch_files": watch_files,
    }


def _read_vendor_metadata(vendor_dir: Path, sha: str) -> dict[str, str]:
    raw_root = _git_bytes(vendor_dir, sha, "package.json")
    raw_coding = _git_bytes(vendor_dir, sha, "packages/coding-agent/package.json")
    meta: dict[str, str] = {"node_engine": "unknown", "coding_agent_version": "unknown", "typescript": "unknown"}
    if raw_root:
        try:
            root_pkg = json.loads(raw_root.decode("utf-8"))
            meta["node_engine"] = str((root_pkg.get("engines") or {}).get("node") or "unknown")
            meta["typescript"] = str((root_pkg.get("devDependencies") or {}).get("typescript") or "unknown")
        except ValueError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    if raw_coding:
        try:
            ca_pkg = json.loads(raw_coding.decode("utf-8"))
            meta["coding_agent_version"] = str(ca_pkg.get("version") or "unknown")
        except ValueError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    return meta


def _extract_doctor_json(stdout: str) -> dict[str, Any] | None:
    idx = stdout.find("{")
    if idx < 0:
        return None
    try:
        parsed, _ = json.JSONDecoder().raw_decode(stdout, idx)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _parse_pytest_summary(output: str) -> str:
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if any(tok in stripped for tok in ("passed", "failed", "skipped", "error")):
            return stripped.strip("= ")
    return "no summary line"


def _run_isolated_checks(
    vendor_dir: Path,
    to_sha: str,
    *,
    skip_build: bool,
    timeout_build: float,
    timeout_tests: float,
) -> tuple[StepOutcome, StepOutcome, StepOutcome]:
    if skip_build:
        skipped_build = StepOutcome(
            name="build-vendor-pi.sh",
            ok=False,
            skipped=True,
            returncode=-1,
            duration_s=0.0,
            summary="skipped (--skip-build)",
        )
        skipped_doc = StepOutcome(
            name="pi_doctor.py",
            ok=False,
            skipped=True,
            returncode=-1,
            duration_s=0.0,
            summary="skipped (--skip-build)",
        )
        skipped_ct = StepOutcome(
            name="contract_tests",
            ok=False,
            skipped=True,
            returncode=-1,
            duration_s=0.0,
            summary="skipped (--skip-build)",
        )
        return skipped_build, skipped_doc, skipped_ct

    with tempfile.TemporaryDirectory(prefix="pi-upstream-sentinel-") as td:
        iso_root = Path(td)
        iso_vendor = iso_root / "vendor" / "pi"
        iso_scripts = iso_root / "scripts"
        iso_vendor.parent.mkdir(parents=True, exist_ok=True)
        iso_scripts.mkdir(parents=True, exist_ok=True)
        build_script = iso_scripts / "build-vendor-pi.sh"
        shutil.copy2(REPO_ROOT / "scripts" / "build-vendor-pi.sh", build_script)
        build_script.chmod(0o755)

        rc_clone, _, err_clone, _ = _run(
            ["git", "clone", "--shared", "--no-checkout", str(vendor_dir), str(iso_vendor)],
            cwd=iso_root,
            timeout=60.0,
        )
        if rc_clone == 0:
            rc_co, _, err_co, _ = _run(
                ["git", "-C", str(iso_vendor), "checkout", "--detach", to_sha],
                cwd=iso_root,
                timeout=30.0,
            )
        else:
            rc_co, err_co = rc_clone, err_clone

        checkout_ok = (
            rc_clone == 0
            and rc_co == 0
            and (iso_vendor / "packages/coding-agent/package.json").is_file()
        )
        if not checkout_ok:
            build_outcome = StepOutcome(
                name="build-vendor-pi.sh",
                ok=False,
                returncode=rc_co if rc_co != 0 else 1,
                duration_s=0.0,
                summary=f"isolated checkout failed (rc={rc_co})",
                stderr_tail=err_co[-800:],
            )
            blocked_doc = StepOutcome(
                name="pi_doctor.py",
                ok=False,
                skipped=True,
                returncode=-1,
                duration_s=0.0,
                summary="blocked by isolated checkout failure",
            )
            blocked_ct = StepOutcome(
                name="contract_tests",
                ok=False,
                skipped=True,
                returncode=-1,
                duration_s=0.0,
                summary="blocked by isolated checkout failure",
            )
            return build_outcome, blocked_doc, blocked_ct

        # ADR-0326：播种必须在 to_sha checkout 之后（聚合器文件才存在），
        # 构建之前（缓存命中 → 离线通道，不赌在线目录可用性）。
        cache_seed_note = _seed_model_data_cache(iso_root, iso_vendor, to_sha)
        rc_b, out_b, err_b, dur_b = _run(
            ["bash", str(build_script)],
            cwd=iso_root,
            timeout=timeout_build,
        )
        bundle_ok = (iso_vendor / "packages/coding-agent/dist/bundle/rpc-entry.js").is_file()
        build_outcome = StepOutcome(
            name="build-vendor-pi.sh",
            ok=(rc_b == 0 and bundle_ok),
            returncode=rc_b,
            duration_s=round(dur_b, 2),
            summary=(
                f"{'PASS' if rc_b == 0 and bundle_ok else 'FAIL'} "
                f"(rc={rc_b}, bundle={'ready' if bundle_ok else 'missing'}, {cache_seed_note})"
            ),
            stdout_tail="\n".join(out_b.splitlines()[-20:]),
            stderr_tail="\n".join(err_b.splitlines()[-20:]),
        )

        iso_env = {**os.environ, "PI_VENDOR_DIR": str(iso_vendor)}
        rc_d, out_d, err_d, dur_d = _run(
            [sys.executable, str(REPO_ROOT / "scripts" / "pi_doctor.py"), "--json"],
            cwd=REPO_ROOT,
            env=iso_env,
            timeout=90.0,
        )
        doc_json = _extract_doctor_json(out_d)
        domains = (doc_json or {}).get("domains") or []
        domain_map = {d.get("domain"): d.get("status") for d in domains if isinstance(d, dict)}
        mode_info = (doc_json or {}).get("runtime_mode") or {}
        mode_str = mode_info.get("mode", "unknown") if isinstance(mode_info, dict) else "unknown"
        doc_summary = (
            ", ".join(f"{k}={v}" for k, v in domain_map.items()) + f" (mode={mode_str})"
            if domain_map
            else f"rc={rc_d}"
        )
        doctor_outcome = StepOutcome(
            name="pi_doctor.py",
            ok=(rc_d == 0),
            returncode=rc_d,
            duration_s=round(dur_d, 2),
            summary=doc_summary,
            stdout_tail="\n".join(out_d.splitlines()[-25:]),
            stderr_tail="\n".join(err_d.splitlines()[-15:]),
            extra={"domains": domains, "runtime_mode": (doc_json or {}).get("runtime_mode")},
        )

        rc_t, out_t, err_t, dur_t = _run(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/integration/test_pi_vendor_contract.py",
                "tests/integration/test_pi_schema_coercion_golden.py",
                "--no-cov",
                "-q",
                "-rs",
            ],
            cwd=REPO_ROOT,
            env=iso_env,
            timeout=timeout_tests,
        )
        combined_t = out_t + ("\n" + err_t if err_t else "")
        parsed_summary = _parse_pytest_summary(combined_t)
        # 若构建失败或契约用例出现 skipped，绝不伪造全量通过。
        has_skipped = "skipped" in parsed_summary.lower()
        has_passed = "passed" in parsed_summary.lower()
        live_ran = build_outcome.ok and rc_t == 0 and has_passed and not has_skipped
        partial = build_outcome.ok and rc_t == 0 and has_skipped
        contract_outcome = StepOutcome(
            name="contract_tests",
            ok=live_ran,
            returncode=rc_t,
            duration_s=round(dur_t, 2),
            summary=parsed_summary if build_outcome.ok else f"blocked by build failure ({parsed_summary})",
            stdout_tail="\n".join(out_t.splitlines()[-25:]),
            stderr_tail="\n".join(err_t.splitlines()[-15:]),
            extra={"live_verified": live_ran, "partial": partial},
        )
        return build_outcome, doctor_outcome, contract_outcome


def _superproject_pin_and_floor(vendor_dir: Path) -> tuple[str, str]:
    rc, ls_out, _, _ = _run(["git", "ls-tree", "HEAD", "vendor/pi"], cwd=REPO_ROOT, timeout=10.0)
    pin = "unknown"
    if rc == 0:
        m = re.search(r"\b([0-9a-f]{40})\b", ls_out)
        if m:
            pin = m.group(1)
    floor = "unknown"
    try:
        from app.services.chat.pi_compat import PI_MIN_VENDOR_TAG

        floor = PI_MIN_VENDOR_TAG
    except Exception:  # noqa: BLE001
        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    return pin, floor


def _render_markdown(
    *,
    from_ref: str,
    to_ref: str,
    from_sha: str,
    to_sha: str,
    to_describe: str,
    to_tags: list[str],
    pin_sha: str,
    pin_label: str,
    floor_tag: str,
    from_meta: dict[str, str],
    to_meta: dict[str, str],
    doc_diffs: list[DocDiffResult],
    git_stats: dict[str, Any],
    build_res: StepOutcome,
    doctor_res: StepOutcome,
    contract_res: StepOutcome,
) -> str:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    all_docs_zero_diff = all(not d.changed for d in doc_diffs)
    is_self_compare = from_sha == to_sha
    is_released_tag = bool(to_tags)

    lines: list[str] = [
        f"# Pi 上游版本哨兵报告：`{from_ref}` → `{to_ref}`",
        "",
        f"- **生成时间 (UTC)**：`{now_iso}`",
        f"- **`--from` 解析**：`{from_ref}` → `{from_sha}`",
        f"- **`--to` 解析**：`{to_ref}` → `{to_sha}`（describe=`{to_describe}`，release tags=`{', '.join(to_tags) if to_tags else '无（未发布 rev）'}`）",
        f"- **当前仓库 gitlink pin**：`{pin_sha}`（未修改）",
        f"- **当前协议 floor (`PI_MIN_VENDOR_TAG`)**：`{floor_tag}`（未修改）",
        f"- **元数据对照**：`coding-agent` `{from_meta['coding_agent_version']}` → `{to_meta['coding_agent_version']}`；`engines.node` `{from_meta['node_engine']}` → `{to_meta['node_engine']}`；`typescript` `{from_meta['typescript']}` → `{to_meta['typescript']}`",
        "",
        "## 1. 协议四文档逐字节 Diff",
        "",
        "| 文档 | from bytes | to bytes | 状态 | +行 | -行 | 变更总行数 |",
        "|---|---:|---:|---|---:|---:|---:|",
    ]
    for d in doc_diffs:
        fb = str(d.from_bytes) if d.from_bytes is not None else "—"
        tb = str(d.to_bytes) if d.to_bytes is not None else "—"
        total_chg = d.added_lines + d.removed_lines
        status_label = "0-byte diff (一致)" if not d.changed else f"**{d.status}**"
        lines.append(
            f"| `{d.path}` | {fb} | {tb} | {status_label} | {d.added_lines} | {d.removed_lines} | {total_chg} |"
        )
    lines.append("")
    if all_docs_zero_diff:
        lines.append("> **结论**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` **全零逐字节 diff**。")
    else:
        lines.append("> **注意**：协议文档存在逐字节差异，详见下方 excerpt：")
        for d in doc_diffs:
            if d.changed and d.diff_excerpt:
                lines.extend(["", f"### `{d.path}` diff excerpt", "", "```diff", d.diff_excerpt, "```"])

    lines.extend([
        "",
        "## 2. 上游变更域分布（防 compare 规模误判）",
        "",
        f"- **领先提交数**：`{git_stats['commits_ahead']}` commits；总变更文件数：`{git_stats['total_files']}`",
    ])
    if git_stats["buckets"]:
        lines.extend(["", "| 域 | 文件数 | +行 | -行 |", "|---|---:|---:|---:|"])
        for bucket, vals in sorted(git_stats["buckets"].items()):
            lines.append(f"| `{bucket}` | {vals['files']} | {vals['added']} | {vals['deleted']} |")
    if git_stats["watch_files"]:
        lines.extend(["", "关键宿主关注文件变更（`modes/rpc` / `agent-session*` / `extensions/types.ts`）：", ""])
        for wf, vals in sorted(git_stats["watch_files"].items()):
            lines.append(f"- `{wf}`: +{vals['added']} / -{vals['deleted']}")

    lines.extend([
        "",
        "## 3. 隔离目录构建 + `pi_doctor` + 两份契约测试",
        "",
        "| 步骤 | 结果 | 退出码 | 耗时(s) | 摘要 |",
        "|---|---|---:|---:|---|",
        f"| 隔离构建 (`build-vendor-pi.sh`) | {_step_badge(build_res)} | {'—' if build_res.skipped else build_res.returncode} | {build_res.duration_s} | {build_res.summary} |",
        f"| 诊断 (`pi_doctor.py --json`) | {_step_badge(doctor_res)} | {'—' if doctor_res.skipped else doctor_res.returncode} | {doctor_res.duration_s} | {doctor_res.summary} |",
        f"| 两份契约测试 (`vendor_contract` + `coercion_golden`) | {_step_badge(contract_res)} | {'—' if contract_res.skipped else contract_res.returncode} | {contract_res.duration_s} | {contract_res.summary} |",
    ])

    for step in (build_res, doctor_res, contract_res):
        if (not step.ok and not step.skipped) and (step.stderr_tail or step.stdout_tail):
            tail = (step.stderr_tail or step.stdout_tail)[-1200:]
            lines.extend(["", f"### {step.name} 失败摘要", "", "```text", tail, "```"])

    any_skipped = build_res.skipped or doctor_res.skipped or contract_res.skipped
    all_checks_passed = build_res.ok and doctor_res.ok and contract_res.ok and not any_skipped
    core_ext_files = git_stats["buckets"].get("coding_agent_core_ext", {}).get("files", 0)
    core_source_changed = bool(git_stats["watch_files"] or core_ext_files > 0)
    step5_checked = bool(all_docs_zero_diff and not core_source_changed)

    # ── 四栏裁决草稿 ──
    if all_docs_zero_diff:
        rpc_watch = [
            k for k in git_stats["watch_files"]
            if k.startswith("packages/coding-agent/src/modes/rpc")
        ]
        col_protocol = (
            "协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**全零逐字节 diff**"
            + ("；`modes/rpc` 源码亦无变更。" if not rpc_watch else f"；`modes/rpc` 源码变更：{', '.join(rpc_watch)}。")
        )
    else:
        changed_docs = [f"`{d.path}`(+{d.added_lines}/-{d.removed_lines})" for d in doc_diffs if d.changed]
        col_protocol = f"协议文档发生变更：{', '.join(changed_docs)}，须逐条复核 C1–C26 契约。"

    if is_self_compare:
        col_new = f"无（同版本自比对 `{from_ref} → {from_ref}` 基线核验）。"
        col_breaking = "无（同版本自比对）。"
        if any_skipped:
            col_policy = f"**未完成隔离验证**：存在 skipped 步骤（`--skip-build`），无法确认基线一致（pin=`{pin_sha[:9]}`，floor=`{floor_tag}`）。"
        elif all_checks_passed:
            col_policy = f"**基线一致**（pin=`{pin_sha[:9]}`，floor=`{floor_tag}`）。"
        else:
            col_policy = "**基线异常**：请检查隔离构建/诊断/契约失败详情。"
    else:
        core_hits = sorted(git_stats["watch_files"].keys())
        col_new = (
            f"上游 `{to_ref}` 领先 `{from_ref}` {git_stats['commits_ahead']} commits；"
            f"涉及宿主关注核心路径：{', '.join(f'`{p}`' for p in core_hits) if core_hits else '无'}；"
            "待正式 release notes 发布后再对照 C 项逐一甄别（当前均为未发布候选）。"
        )
        col_breaking = (
            f"`engines.node`={to_meta['node_engine']}，`typescript`={to_meta['typescript']}；"
            + (
                f"隔离构建状态：**{_step_badge(build_res)}**（{build_res.summary}）；"
            )
            + (
                "未触发协议四文档破坏性变化。"
                if all_docs_zero_diff
                else "协议四文档存在 diff，须逐条核对破坏性变化。"
            )
        )
        if not is_released_tag:
            col_policy = (
                f"**禁止升 pin（保持 `{pin_sha[:9]}` / `{pin_label}`，floor 保持 `{floor_tag}`）**："
                f"`{to_ref}`（`{to_sha[:9]}`）无正式 release tag，遵守矩阵 §3 第 6 条「未发布前不升 pin / 不消费未发布 API」。"
            )
        elif any_skipped:
            col_policy = f"**未完成隔离验证**：存在 skipped 步骤，暂缓进入评审（pin 保持 `{pin_sha[:9]}`）。"
        elif all_checks_passed:
            col_policy = f"`{to_ref}` 已带正式 tag 且隔离验证通过，可进入人工评审与矩阵更新流程（本脚本不自动改 pin）。"
        else:
            col_policy = f"**暂缓升 pin**：隔离构建/诊断/契约存在失败，修复复测前保持 `{pin_sha[:9]}`。"

    step5_note = (
        f"四文档 0-byte diff={all_docs_zero_diff}；`coding_agent_core_ext`={core_ext_files} files / `watch_files`={len(git_stats['watch_files'])}，均无源码变更"
        if step5_checked
        else f"四文档 0-byte diff={all_docs_zero_diff}；`coding_agent_core_ext` 有 {core_ext_files} 个文件变更（含 {len(git_stats['watch_files'])} 个关键宿主路径），待对照 C 项逐一复核"
    )

    lines.extend([
        "",
        "## 4. 四栏裁决草稿（矩阵 §4 口径）",
        "",
        "| 栏位 | 裁决草稿 |",
        "|---|---|",
        f"| **已消费协议** | {col_protocol} |",
        f"| **新能力** | {col_new} |",
        f"| **破坏性变化** | {col_breaking} |",
        f"| **项目策略** | {col_policy} |",
        "",
        "## 5. 矩阵 §3 升级评估六步勾选",
        "",
        f"- [{'x' if build_res.ok else ' '}] 1. 隔离目录 checkout `{to_ref}` (`{to_sha[:9]}`) → `bash scripts/build-vendor-pi.sh`（{build_res.summary}）",
        f"- [{'x' if doctor_res.ok else ' '}] 2. `python scripts/pi_doctor.py`（{doctor_res.summary}）",
        f"- [{'x' if contract_res.ok else ' '}] 3. `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py`（{contract_res.summary}）",
        "- [ ] 4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（未在哨兵默认路径执行；进入升级 PR 前补跑）",
        f"- [{'x' if step5_checked else ' '}] 5. 对照 C1–C26 协议文档与源码 diff 复核（{step5_note}）",
        f"- [{'x' if (is_self_compare and all_checks_passed) or (not is_self_compare and not is_released_tag) else ' '}] 6. 发布守卫：{'自比对基线已确认，pin/floor 未变' if (is_self_compare and all_checks_passed) else ('跳过隔离验证，自比对基线未确认' if is_self_compare else ('未发布 rev 禁止升 pin，已保持当前 pin 与 floor' if not is_released_tag else '已具正式 tag，待完整门禁后由升级 PR 决策'))}",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="from_ref", required=True, help="Baseline vendor tag/rev (e.g. v1.7.0)")
    parser.add_argument("--to", dest="to_ref", required=True, help="Target vendor tag/rev (e.g. v1.7.0 or main)")
    parser.add_argument("--output", type=Path, default=None, help="Optional path to write the Markdown report")
    parser.add_argument("--vendor-dir", type=Path, default=REPO_ROOT / "vendor" / "pi", help="Vendored Pi submodule dir")
    parser.add_argument("--skip-build", action="store_true", help="Skip isolated build/doctor/contract steps (diff only)")
    parser.add_argument("--timeout-build", type=float, default=600.0)
    parser.add_argument("--timeout-tests", type=float, default=600.0)
    args = parser.parse_args(argv)

    vendor_dir = args.vendor_dir.resolve()
    from_sha = _resolve_rev(vendor_dir, args.from_ref)
    to_sha = _resolve_rev(vendor_dir, args.to_ref)
    to_describe, to_tags = _describe_rev(vendor_dir, to_sha)
    pin_sha, floor_tag = _superproject_pin_and_floor(vendor_dir)
    # pin 的人类可读 tag 从 gitlink 实测派生（ADR-0344 WP6：硬编码文案会随
    # pin 上移漂移 —— SHA 为准，tag 为披露，不再写死版本号）。
    pin_describe, pin_tags = _describe_rev(vendor_dir, pin_sha)
    pin_label = pin_tags[0] if pin_tags else pin_describe

    doc_diffs = _diff_protocol_docs(vendor_dir, from_sha, to_sha)
    git_stats = _collect_git_diff_stats(vendor_dir, from_sha, to_sha)
    from_meta = _read_vendor_metadata(vendor_dir, from_sha)
    to_meta = _read_vendor_metadata(vendor_dir, to_sha)

    build_res, doctor_res, contract_res = _run_isolated_checks(
        vendor_dir,
        to_sha,
        skip_build=args.skip_build,
        timeout_build=args.timeout_build,
        timeout_tests=args.timeout_tests,
    )

    report = _render_markdown(
        from_ref=args.from_ref,
        to_ref=args.to_ref,
        from_sha=from_sha,
        to_sha=to_sha,
        to_describe=to_describe,
        to_tags=to_tags,
        pin_sha=pin_sha,
        pin_label=pin_label,
        floor_tag=floor_tag,
        from_meta=from_meta,
        to_meta=to_meta,
        doc_diffs=doc_diffs,
        git_stats=git_stats,
        build_res=build_res,
        doctor_res=doctor_res,
        contract_res=contract_res,
    )

    if args.output is not None:
        out_path = args.output if args.output.is_absolute() else (REPO_ROOT / args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")

    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
