#!/usr/bin/env python3
"""pi_doctor — vendored Pi runtime diagnostics (ADR-0282 / goal-pi-native-host-vnext).

One command answers: *can this checkout actually run the bundled Pi bridge, and
if not, why?* Reports, per domain, PASS / WARN / FAIL with concrete remediation.

Checks (fail-open = WARN only; fail-closed = FAIL exit code):
  1. vendor      submodule pin vs superproject gitlink, describe/tag, protocol
                 floor (>= v1.5.0)                      → WARN on drift
                 + WP1 版本握手：`node rpc-entry --version` 产物自报版本，
                 三方对账（runtime vs describe vs gitlink）→ WARN on 漂移
                 （checkout 升级 / 产物旧构建 = 忘 rebuild 的真实漂移）
  2. build       dist/bundle rpc-entry presence (+ node engine >= 22.19)
                 → FAIL when missing (Pi cannot start; bridge silently falls
                 back to ChatEngine — the #400 failure mode this tool kills)
  3. extension   app/extensions/webgis-tools/index.mjs parses (node --check)
                 and registers tools against a minimal dump
                 → FAIL (GIS host without its extension is a coding agent)
  4. surface     native-tools dump shape: v2/v3, execute proxy, native names,
                 fingerprint presence on v3                → FAIL on malformed
  5. rpc         live handshake: spawn the real rpc-entry (get_state), send a
                 scripted prompt against a local stub LLM, verify the event
                 vocabulary and agent_settled termination, then abort
                 → FAIL on protocol drift (skipped when --offline)
  6. env         spawn env contract (bridge secret resolvable, entry args
                 flags present in the built vendor)        → WARN
  7. continuation restore_continuation seam + host_fork_unwired residual
                 (#2390 M1)                                → PASS with facts

Usage:
  python scripts/pi_doctor.py            # all checks incl. live RPC probe
  python scripts/pi_doctor.py --offline  # skip the subprocess probe
  python scripts/pi_doctor.py --json     # machine-readable report

Exit codes: 0 = all pass (WARN allowed); 1 = at least one FAIL.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import logging
logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.tools.registry import ToolRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

EXTENSION_PATH = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "index.mjs"

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"


@dataclass
class Report:
    domain: str
    status: str
    detail: str
    remediation: str = ""
    facts: dict = field(default_factory=dict)


def _run(cmd: list[str], cwd: Path | None = None, timeout: float = 20.0) -> tuple[int, str]:
    try:
        res = subprocess.run(
            cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout
        )
        return res.returncode, (res.stdout + res.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)


def _live_registry() -> ToolRegistry | None:
    """A real ToolRegistry when importable in this checkout (None otherwise)."""
    try:
        from app.tools import init_tools
        from app.tools.registry import ToolRegistry

        registry = ToolRegistry()
        init_tools(registry)
        return registry
    except Exception:  # noqa: BLE001 — heavy deps may be absent
        return None


# ── 1. vendor identity ──────────────────────────────────────────────────────

def check_vendor() -> Report:
    from app.services.chat.pi_compat import (
        GITLINK_MODE,
        attach_runtime_version,
        parse_vendor_version,
        vendor_capabilities,
        PI_MIN_VENDOR_TAG,
        pi_capability_snapshot,
        pi_vendor_identity,
    )

    ident = attach_runtime_version(pi_vendor_identity())
    # R1-P3-5：复用 identity 已探明的版本事实（identity 内部已 spawn 探针），
    # 不对同一入口重复 spawn。
    caps = pi_capability_snapshot(
        ident.entry_path,
        observed_version=ident.observed_version,
        version_source=ident.observed_version_source,
    )
    facts = {
        "head": ident.head_commit,
        "describe": ident.describe,
        "expected_pin": ident.expected_pin,
        "entry": ident.entry_kind,
        "node": ident.node_version,
        "runtime_version": ident.runtime_version,
        "runtime_version_source": ident.runtime_version_source,
        "capabilities": vendor_capabilities(ident.runtime_version),
        "tree_mode": ident.tree_mode,
        "vendor_dir_source": ident.vendor_dir_source,
        "observed_version": ident.observed_version,
        "observed_version_source": ident.observed_version_source,
        "manifest_state": ident.manifest_state,
        "manifest_pin": ident.manifest_pin,
        "capabilities_supported": len(caps.supported_names()),
        "capabilities_total": len(caps.supported_names()) + len(caps.unsupported_names()),
    }
    # ADR-0288（W08）：期望配置代（不可逆短指纹）—— 与 /config/llm 的
    # expected_generation 及 worker spawn 锚定的生效代同一口径，可对账
    # 「配置已更新但 worker 未换代」的中间态。缺席 = 解析失败（不计 FAIL）。
    try:
        from app.services.chat.model_config import config_generation

        facts["expected_config_generation"] = config_generation() or None
    except Exception:  # noqa: BLE001 — 观测面缺席不阻断诊断
        facts["expected_config_generation"] = None
    # ADR-0301 D2：非 gitlink 树形态（#2169 symlink 回归类）必须 FAIL——
    # 此前该形态让 pin 判定静默降级 unknown，同类回归会漏网。
    if ident.vendor_tree_not_gitlink:
        return Report(
            "vendor", FAIL,
            f"vendor/pi tree entry is mode {ident.tree_mode}, not a gitlink "
            f"({GITLINK_MODE}): fresh clones / CI / Docker cannot build; pin "
            f"verification silently degraded (symlink regression class)",
            "git rm --cached vendor/pi && git update-index --add "
            "--cacheinfo 160000,<pin>,vendor/pi && git submodule update --init vendor/pi",
            facts,
        )
    # 三方对账：runtime probe（构建产物自报）vs describe（checkout 所在 tag）
    # vs expected pin（superproject gitlink）。pin 漂移由下方既有 WARN 表达
    # （describe≠pin 时 probe-vs-describe 的结论已无意义）；此处补的是
    # probe-vs-describe：「checkout 已升级、产物还是旧构建（忘 rebuild）」
    # —— wire 行为由产物决定，describe 说哪个 tag 都不算数。
    runtime = ident.runtime_version
    probe_drift = False
    if runtime is not None and ident.describe:
        rt = parse_vendor_version(runtime)
        de = parse_vendor_version(ident.describe)
        probe_drift = rt is not None and de is not None and rt != de
    if ident.manifest_state == "pin_mismatch":
        return Report(
            "vendor", FAIL,
            f"build manifest pin ({ident.manifest_pin}) != submodule checkout "
            f"({ident.head_commit}): rebuild before trusting this runtime",
            "bash scripts/build-vendor-pi.sh --reinstall", facts,
        )
    if ident.meets_floor is False:
        return Report(
            "vendor", FAIL,
            f"Pi {ident.describe} is below the bridge protocol floor {PI_MIN_VENDOR_TAG}",
            "upgrade the submodule pin together with the bridge contract tests", facts,
        )
    if ident.matches_expected_pin is False:
        message = (
            f"working tree ({ident.head_commit}) drifted off recorded gitlink "
            f"({ident.expected_pin})"
        )
        if probe_drift:
            message += (
                f"; built entry self-reports {runtime} while checkout describe "
                f"is {ident.describe} (stale build?)"
            )
        return Report(
            "vendor", WARN,
            message,
            "git -C vendor/pi checkout <recorded-pin> && bash scripts/build-vendor-pi.sh",
            facts,
        )
    if probe_drift:
        return Report(
            "vendor", WARN,
            f"built entry self-reports {runtime} but checkout describe is "
            f"{ident.describe} — stale build (submodule moved without rebuild?)",
            "bash scripts/build-vendor-pi.sh", facts,
        )
    if ident.entry_built and runtime is None:
        return Report(
            "vendor", WARN,
            "runtime version probe unavailable for a built entry — cannot "
            "attest which version the artifact was built from",
            "node <rpc-entry> --version；check build logs / PATH", facts,
        )
    if ident.head_commit is None and ident.manifest_state in ("absent", "unparsed"):
        return Report(
            "vendor", WARN,
            "no git metadata and no usable build manifest (deployed image?); "
            "identity limited to filesystem facts",
            "", facts,
        )
    if ident.head_commit is None:
        # R1-P2-3：gitless 镜像的清单 pin 未记录（build-arg 缺席 → "unknown"）
        # 时不得给 PASS 措辞——清单在场但 pin 证据缺失，降为 WARN 如实披露。
        if ident.manifest_pin in (None, "", "unknown"):
            return Report(
                "vendor", WARN,
                "no git metadata (image) and build manifest pin unrecorded "
                f"(got {ident.manifest_pin or 'empty'}); pin evidence limited "
                "to filesystem facts — pass PI_VENDOR_PIN at image build",
                "build with production.yml (auto-resolves gitlink SHA) or "
                "--build-arg PI_VENDOR_PIN=<gitlink-sha>", facts,
            )
        return Report(
            "vendor", PASS,
            f"manifest pin ok ({ident.manifest_pin}); no git metadata (image); "
            f"floor {PI_MIN_VENDOR_TAG}", "", facts,
        )
    return Report(
        "vendor", PASS,
        f"pin ok ({ident.describe or ident.head_commit}); floor {PI_MIN_VENDOR_TAG}; "
        f"version {ident.observed_version or '?'} ({ident.observed_version_source}); "
        f"manifest {ident.manifest_state}; capabilities "
        f"{facts['capabilities_supported']}/{facts['capabilities_total']}", "", facts,
    )


# ── 2. build artifacts ─────────────────────────────────────────────────────

def check_build() -> Report:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    if not ident.entry_built:
        return Report(
            "build", FAIL,
            "no built rpc-entry (neither dist/bundle nor dist) — the bridge will "
            "silently fall back to ChatEngine (#400)",
            "bash scripts/build-vendor-pi.sh",
        )
    node_min = (22, 19, 0)
    if ident.node_version:
        m = re.match(r"v(\d+)\.(\d+)\.(\d+)", ident.node_version)
        got = tuple(int(x) for x in m.groups()) if m else (0, 0, 0)
        if got < node_min:
            return Report(
                "build", FAIL,
                f"node {ident.node_version} < engines floor v22.19.0",
                "install node >= 22.19 (vendor/pi engines field)", {"entry": ident.entry_kind},
            )
    entry = ident.entry_kind or "?"
    # ADR-0301 D3：构建清单对账。entry_drift/absent/unparsed 都是 WARN 级
    # （上游 esbuild 产物非字节级可复现、旧构建/镜像可能没有清单），
    # 只有 pin 对不上才升级 FAIL（vendor 检已覆盖）。
    manifest_note = f"; manifest {ident.manifest_state}"
    manifest_detail = f"rpc entry ready ({entry}); node {ident.node_version or 'unknown'}{manifest_note}"
    if ident.manifest_state in ("absent", "unparsed") and ident.head_commit is not None:
        return Report(
            "build", WARN, manifest_detail + " — rebuild to (re)generate the manifest",
            "bash scripts/build-vendor-pi.sh",
            facts={"entry": ident.entry_kind, "entry_path": ident.entry_path},
        )
    return Report(
        "build", PASS, manifest_detail,
        facts={"entry": ident.entry_kind, "entry_path": ident.entry_path},
    )


# ── 3. extension ───────────────────────────────────────────────────────────

def check_extension() -> Report:
    if not EXTENSION_PATH.is_file():
        return Report("extension", FAIL, f"{EXTENSION_PATH} missing", "restore the file")
    if shutil.which("node") is None:
        return Report("extension", SKIP, "node not on PATH", "install node to enable check")

    # Load-time contract: registering against a mock pi must not throw and must
    # NOT call setActiveTools during load (v1.5.0 two-phase loading).
    dump = {
        "version": 3,
        "tools": [{
            "name": "webgis_map_intent", "label": "l", "description": "d",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        }],
        "default_active": ["webgis_map_intent"],
        "execute_proxy": "webgis_execute",
    }
    # dump 落在 TemporaryDirectory 内（复核修正：不再向 /tmp 泄漏）。
    with tempfile.TemporaryDirectory(prefix="pi-doctor-ext-") as ext_tmp:
        dump_path = str(Path(ext_tmp) / "native-tools.json")
        Path(dump_path).write_text(json.dumps(dump), encoding="utf-8")
        script = (
            f"import webgisExt from {json.dumps(EXTENSION_PATH.as_uri())};\n"
            f"process.env.WEBGIS_NATIVE_TOOLS_PATH = {json.dumps(dump_path)};\n"
            "let loadActiveCalls = 0; let registered = 0; const constrained = [];\n"
            "const pi = { registerTool: (reg) => { registered += 1;"
            " if (reg && reg.constrainedSampling) constrained.push(reg.name); },"
            " setActiveTools: () => { loadActiveCalls += 1; }, on: () => {} };\n"
            "webgisExt(pi);\n"
            "process.stderr.write(JSON.stringify({ loadActiveCalls, registered, constrained }));\n"
        )
        rc, out = _run(["node", "--input-type=module", "--eval", script])
    if rc != 0:
        return Report("extension", FAIL, f"extension load failed: {out[:400]}", "")
    try:
        payload = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return Report("extension", FAIL, f"unexpected load output: {out[:200]}", "")
    if payload.get("loadActiveCalls", 0) != 0:
        return Report(
            "extension", FAIL,
            "setActiveTools called during extension load (vendor >=0.99 forbids "
            "actions while loading)",
            "defer the default projection to session_start",
        )
    if payload.get("registered", 0) < 2:  # dump tool + webgis_execute
        return Report("extension", FAIL, "no tools registered (dump unreadable?)", "")
    # ADR-0325：真实注册通道的 constrainedSampling 观测（本域 dump 只有 1 个
    # 工具，观测值是 opt-in 机制活性证明；全量统计住 surface 域）。
    constrained = payload.get("constrained")
    constrained_note = (
        f"; constrained_sampling={len(constrained)}" if isinstance(constrained, list) else ""
    )
    return Report(
        "extension", PASS,
        f"loads clean; registers {payload['registered']} tools{constrained_note}",
    )


def _collect_constrained_names(surface: dict) -> list[str] | None:
    """真实注册通道的全量 opt-in 观测（ADR-0325 WP3）：生产 dump → node
    --eval 加载真扩展 → 收集 registerTool 实际声明 constrainedSampling 的
    工具名。这是「启用数」的唯一诚实来源 —— Python 重放投影逻辑只会复读
    manifest（回归不可见），文件级 grep 只证明字符串在场。

    node 缺席 / 加载失败 → None（调用方回退文件级探针，不产假数）。
    """
    if shutil.which("node") is None:
        return None
    script_head = (
        f"import webgisExt from {json.dumps(EXTENSION_PATH.as_uri())};\n"
        "process.env.WEBGIS_NATIVE_TOOLS_PATH = process.env.DOCTOR_DUMP_PATH;\n"
        "const constrained = []; let registered = 0;\n"
        "const pi = { registerTool: (reg) => { registered += 1;"
        " if (reg && reg.constrainedSampling) constrained.push(reg.name); },"
        " setActiveTools: () => {}, on: () => {} };\n"
        "webgisExt(pi);\n"
        "process.stderr.write(JSON.stringify({ registered, constrained }));\n"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="pi-doctor-strict-") as strict_tmp:
            dump_path = Path(strict_tmp) / "native-tools.json"
            dump_path.write_text(json.dumps(surface), encoding="utf-8")
            env = {**os.environ, "DOCTOR_DUMP_PATH": str(dump_path)}
            res = subprocess.run(
                ["node", "--input-type=module", "--eval", script_head],
                env=env, capture_output=True, text=True, timeout=60,
            )
        if res.returncode != 0:
            return None
        payload = json.loads((res.stdout + res.stderr).strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    names = payload.get("constrained")
    if not isinstance(names, list):
        return None
    return [n for n in names if isinstance(n, str)]


# ── 4. native surface dump ─────────────────────────────────────────────────

def check_surface() -> Report:
    from app.services.chat.pi_native_surface import (
        EXECUTE_PROXY_NAME,
        NATIVE_TOOL_NAMES,
        pi_surface_for_spawn,
    )

    registry = _live_registry()
    if registry is None:
        return Report("surface", SKIP, "ToolRegistry unavailable in this environment", "")
    try:
        surface = pi_surface_for_spawn(registry)
    except Exception as exc:  # noqa: BLE001 — registry unavailable in this env
        return Report("surface", SKIP, f"ToolRegistry unavailable here: {exc}", "")
    tools = surface.get("tools") if isinstance(surface, dict) else None
    if not isinstance(tools, list) or not tools:
        return Report("surface", FAIL, "spawn surface has no tools", "")
    names = {t.get("name") for t in tools if isinstance(t, dict)}
    missing_native = sorted(set(NATIVE_TOOL_NAMES) - names)
    if missing_native:
        return Report(
            "surface", FAIL,
            f"native tools missing from dump: {missing_native}",
            "check ToolRegistry initialization / tier gating",
        )
    v3 = surface.get("abi")
    fp_count = sum(1 for t in tools if isinstance(t, dict) and t.get("spec", {}).get("fingerprint"))
    if v3 is not None and fp_count == 0:
        return Report("surface", FAIL, "v3 dump carries no fingerprints (stale-surface gate blind)", "")
    # ADR-0288（dump v4）：注册面（direct+deferred）与声明面（default_active）
    # 是两个可观测集合 —— deferred 计数 = tool_search 可发现的长尾候选规模。
    exposure_counts = {"direct": 0, "deferred": 0}
    for t in tools:
        if isinstance(t, dict) and t.get("exposure") in exposure_counts:
            exposure_counts[t["exposure"]] += 1
    if surface.get("version", 0) >= 4 and exposure_counts["deferred"] == 0:
        return Report(
            "surface", FAIL,
            "v4 dump declares no deferred tools — tool_search would find nothing",
            "check pi_surface_for_spawn exposure projection",
        )
    # goal P4 WP2/WP3（ADR-0325）：strict 卫生观测 + 逐工具 opt-in 统计。
    # strict_ratio = 完整上游拒绝谓词全净工具数 / 已注册数（谓词与
    # test_pi_native_surface 前门闸共享同一实现 pi_strict_hygiene，防漂移）；
    # 扫描失败不阻塞域判定（诊断恒可产出）。
    facts: dict = {}
    scan = None
    eligible_count = None
    strict_note = "strict_ratio=unavailable"
    try:
        from app.services.chat.pi_strict_hygiene import (
            scan_surface_strict,
            strict_upload_eligibility,
        )

        scan = scan_surface_strict([t for t in tools if isinstance(t, dict)])
        strict_note = (
            f"strict_ratio={scan['clean']}/{scan['total']} "
            f"({scan['strict_ratio'] * 100:.1f}%)"
        )
        facts["strict_ratio"] = round(scan["strict_ratio"], 4)
        facts["strict_clean"] = scan["clean"]
        facts["strict_total"] = scan["total"]
        # ADR-0332 WP2：变换安全 opt-in 资格（clean ∧ 无裸 object 节点）。
        eligibility = strict_upload_eligibility([t for t in tools if isinstance(t, dict)])
        eligible_count = len(eligibility["eligible"])
        facts["strict_upload_eligible"] = eligible_count
        facts["strict_upload_optout_transform_unsafe"] = len(
            eligibility["optout_transform_unsafe"]
        )
        strict_note += (
            f"; strict_upload_eligible={eligible_count} "
            f"optout_transform_unsafe={facts['strict_upload_optout_transform_unsafe']}"
        )
    except Exception as exc:  # noqa: BLE001
        strict_note = f"strict_ratio=unavailable ({type(exc).__name__})"

    # constrained_sampling 逐工具统计：启用数来自真实注册通道（真扩展 × 真
    # manifest × 本域生产 dump）；node 不可用/加载失败 → 文件级探针回退
    # （只证明声明在场，ratio 如实标 unavailable，不产假 100%）。
    # ADR-0332 WP2：ratio 分母 = 变换安全资格集（strict_upload eligible，
    # clean ∧ 无裸 object 节点）—— 扩展 opt-in 名单自该口径收窄后，分母
    # 若仍用 clean 全集会把「安全的名单收窄」误报为漂移。漂移检测语义
    # 不变：启用数 ≠ 资格数 = manifest/注册面漂移 → WARN。
    status = PASS
    remediation = ""
    enabled_names = _collect_constrained_names(surface)
    if enabled_names is not None:
        enabled = len(enabled_names)
        denominator = eligible_count if eligible_count is not None else None
        facts["constrained_sampling_enabled"] = enabled > 0
        facts["constrained_sampling_names_count"] = enabled
        if denominator is not None:
            facts["constrained_sampling_ratio"] = (enabled / denominator) if denominator else None
            ratio_note = (
                f"constrained_sampling_ratio={enabled}/{denominator} "
                f"({(enabled / denominator * 100) if denominator else 0:.1f}%)"
            )
            if enabled != denominator:
                # 启用数 ≠ 变换安全资格数 = manifest 与 live 谓词/注册面漂移
                # （哪个方向都一样：名单漏了新工具 / 谓词收紧后 manifest 未
                # 再生成）。goal 口径：<100% → WARN（不 FAIL，诊断不阻塞）。
                status = WARN
                remediation = (
                    "manifest drifted from the live strict surface — rerun "
                    "python -m app.services.chat.pi_strict_hygiene "
                    "--dump-manifest app/extensions/webgis-tools/"
                    "strict-tool-manifest.json"
                )
        else:
            ratio_note = "constrained_sampling_ratio=unavailable"
        constrained_note = (
            f"constrained_sampling_enabled={str(enabled > 0).lower()}; {ratio_note}"
        )
    else:
        # 回退通道：文件级探针（语义：声明出现即视为已启用）。
        constrained = _probe_constrained_sampling(EXTENSION_PATH)
        facts["constrained_sampling_enabled"] = constrained
        constrained_note = (
            f"constrained_sampling_enabled={str(constrained).lower()}; "
            "constrained_sampling_ratio=unavailable"
        )
    # GOAL-20261205-P4 WP3（ADR-0328）+ ADR-0332 WP2：provider 层 strict
    # 上送可观测。strict_fallbacks_observed 读 strict_compat 进程台账
    # （direct/vendor 两通道 400 单次回落事件数）—— 先于 node/provider
    # 检查读取：台账进程内必可读，与 node 缺席无关（不产假 0）。
    # provider_strict_upload 报能力表缺省开关状态（ADR-0332：未设 env =
    # 按能力表缺省，声明支持的家族 → enabled；PI_PROVIDER_STRICT_TOOLS=0
    # → disabled kill-switch；node 缺席或 provider 配置缺失 →
    # unavailable，不产假值）。
    provider_strict_note = "provider_strict_upload=unavailable"
    facts.setdefault("provider_strict_upload", "unavailable")
    try:
        from app.services.chat.model_runtime.strict_compat import (
            strict_fallbacks_observed,
        )

        facts["strict_fallbacks_observed"] = strict_fallbacks_observed()
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        facts["strict_fallbacks_observed"] = 0
    try:
        if shutil.which("node") is None:
            provider_strict_note = "provider_strict_upload=unavailable (node absent)"
        else:
            from app.services.chat.model_config import resolve_llm_config
            from app.services.chat.model_runtime.strict_compat import (
                strict_upload_enabled,
            )

            _cfg = resolve_llm_config()
            has_provider = bool(
                str(getattr(_cfg, "base_url", "") or "")
                and str(getattr(_cfg, "model", "") or "")
            )
            if not has_provider:
                provider_strict_note = (
                    "provider_strict_upload=unavailable (no provider config)"
                )
            elif strict_upload_enabled():
                facts["provider_strict_upload"] = "enabled"
                provider_strict_note = "provider_strict_upload=enabled"
            else:
                facts["provider_strict_upload"] = "disabled"
                provider_strict_note = "provider_strict_upload=disabled"
    except Exception as exc:  # noqa: BLE001 — 诊断恒可产出，不产假值
        provider_strict_note = f"provider_strict_upload=unavailable ({type(exc).__name__})"
    # ADR-0335 WP7：回落信号精化观测 —— strict_upload_eligible_ratio（资格
    # 占比）与 fallback_signal_precision（分类命中 / 总 400；pi_doctor 是
    # 独立进程，无线上 stderr 观测数据 → 诚实 unavailable，不产假 0；
    # 线上数值由 strict_compat.fallback_signal_stats 进程台账承载）。
    try:
        if scan is not None and scan.get("total") and eligible_count is not None:
            facts["strict_upload_eligible_ratio"] = round(
                eligible_count / scan["total"], 4)
            strict_note += (
                f"; strict_upload_eligible_ratio="
                f"{facts['strict_upload_eligible_ratio']:.3f}"
            )
        else:
            # review P1-1：scan 成功而 strict_upload_eligibility（同一 try 内
            # 先后执行）抛错时 eligible_count=None —— 诚实 unavailable，
            # 绝不把诊断回归伪装成 0.000（不产假 0 纪律）。
            facts.setdefault("strict_upload_eligible_ratio", "unavailable")
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        facts.setdefault("strict_upload_eligible_ratio", "unavailable")
    try:
        from app.services.chat.model_runtime.strict_compat import (
            fallback_signal_stats,
        )

        precision = fallback_signal_stats().get("precision")
        if precision is not None:
            facts["fallback_signal_precision"] = round(precision, 4)
            facts["fallback_signal_sample_source"] = "live"
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        precision = None
    # ADR-0337 WP2：线上台账为空（doctor 独立进程恒空）→ chaos 语料实测
    # 填充（五类 ×3 例经宿主单源分类器的混淆矩阵；sample_source=chaos 显式
    # 披露，不与线上样本混装、不产假值——实测失败如实 unavailable）。
    if facts.get("fallback_signal_sample_source") != "live":
        try:
            from app.services.chat.model_runtime.fallback_signal_corpus import (
                measure_fallback_signal_precision,
            )

            measured = measure_fallback_signal_precision()
            if measured.get("precision") is not None:
                facts["fallback_signal_precision"] = round(
                    measured["precision"], 4)
                facts["fallback_signal_sample_source"] = "chaos"
                facts["fallback_signal_chaos"] = {
                    "hits": measured["hits"], "total": measured["total"],
                    "per_category": measured["per_category"],
                }
                precision_note = (
                    "fallback_signal_precision="
                    f"{facts['fallback_signal_precision']} (chaos "
                    f"{measured['hits']}/{measured['total']};"
                    " sample_source=chaos)"
                )
            else:
                facts.setdefault("fallback_signal_precision", "unavailable")
                precision_note = (
                    f"fallback_signal_precision="
                    f"{facts.get('fallback_signal_precision', 'unavailable')}"
                )
        except Exception:  # noqa: BLE001 — 实测失败诚实 unavailable
            facts.setdefault("fallback_signal_precision", "unavailable")
            precision_note = (
                f"fallback_signal_precision="
                f"{facts.get('fallback_signal_precision', 'unavailable')}"
            )
    else:
        precision_note = (
            f"fallback_signal_precision={facts['fallback_signal_precision']} "
            "(sample_source=live)"
        )
    # ADR-0339 WP3：prompt cache 命中率（用量台账 DB 全量口径，与面板/端点
    # 同源；分母 0 = unknown，不写假值）。doctor 独立进程读 DB —— 连接失败
    # 如实 unavailable，不产 0 冒充。
    try:
        import asyncio

        from sqlalchemy import func, select

        from app.core.database import async_db_session
        from app.models.db_model import ChatTurnRuntime

        async def _cache_totals() -> tuple[int, int, int]:
            async with async_db_session() as db:
                row = (
                    await db.execute(
                        select(
                            func.coalesce(
                                func.sum(ChatTurnRuntime.tokens_input), 0),
                            func.coalesce(
                                func.sum(ChatTurnRuntime.tokens_cache_read), 0),
                            func.count(ChatTurnRuntime.id),
                        )
                    )
                ).one()
                return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)

        input_t, cache_t, turns = asyncio.run(_cache_totals())
        facts["cache_hit_rate_turns"] = turns
        if turns <= 0 or input_t + cache_t <= 0:
            facts["cache_hit_rate"] = "unknown"
            cache_note = (
                f"cache_hit_rate=unknown (turns={turns}; denominator=0"
                " — no fake values)"
            )
        else:
            rate = cache_t / (input_t + cache_t)
            facts["cache_hit_rate"] = round(rate, 6)
            facts["cache_hit_rate_sample"] = {
                "input": input_t, "cache_read": cache_t,
            }
            cache_note = (
                f"cache_hit_rate={rate:.4f} "
                f"({cache_t}/{input_t + cache_t} tokens; turns={turns})"
            )
    except Exception as exc:  # noqa: BLE001 — 诊断恒可产出
        facts["cache_hit_rate"] = "unavailable"
        cache_note = f"cache_hit_rate=unavailable ({type(exc).__name__})"
    # ADR-0339 WP2：provider_switch_count —— decision_log JSONL 跨进程扫描
    # （进程台账在 doctor 进程恒 0，持久 JSONL 才是事实源；解析失败 = 0 假
    # 值风险由防御性解析规避，读不了文件才 0）。
    facts["provider_switch_count"] = _count_provider_switch_events()
    switch_note = f"provider_switch_count={facts['provider_switch_count']} (decision_log)"
    # ADR-0342 WP8：provider_switch_attributed_ratio —— 同源 JSONL 的归属
    # 统计（三桶口径；无事件 → unavailable，不写假 0/假 1）。
    attribution = _provider_switch_attribution()
    facts["provider_switch_attributed_ratio"] = (
        attribution["ratio"] if attribution["ratio"] is not None
        else "unavailable"
    )
    facts["provider_switch_attribution"] = attribution
    if attribution["ratio"] is not None:
        switch_note += (
            f"; provider_switch_attributed_ratio={attribution['ratio']} "
            f"(attributed={attribution['attributed']}/"
            f"{attribution['attributed'] + attribution['unattributed']}, "
            f"by_design={attribution['unattributed_by_design']})"
        )
    else:
        switch_note += "; provider_switch_attributed_ratio=unavailable"
    # ADR-0347 WP3：两道 schema 预算的占用/余量/被挤出名单（单一测量源
    # pi_surface_budget_report；--json facts 可直接被前端读取）。观测查询
    # = canonical 单域代表（structural gate 同源）。报告面不设 FAIL/WARN
    # 闸 —— 余量治理由保留带按构造保证（RESERVE=0 的回滚态如实披露）。
    budget_note = "budget=unavailable"
    try:
        from app.services.chat.pi_surface_budget_report import (
            CANONICAL_QUERY,
            dynamic_surface_budget_report,
            tier2_budget_report,
        )
        from app.services.tool_catalog import ToolCatalog

        budget_catalog = ToolCatalog(registry)
        t2 = tier2_budget_report(
            budget_catalog, CANONICAL_QUERY,
            session_id="pi-doctor", turn_id="t-doctor-budget")
        dyn = dynamic_surface_budget_report(
            CANONICAL_QUERY, session_id="pi-doctor",
            turn_id="t-doctor-budget", registry=registry)
        if t2.get("available"):
            facts["tier2_budget_chars"] = t2["budget_chars"]
            facts["tier2_used_chars"] = t2["used_chars"]
            facts["tier2_headroom_chars"] = t2["headroom_chars"]
            facts["tier2_reserve_chars"] = _tier2_reserve_disclosure()
            facts["tier2_evicted"] = t2["evicted"][:16]
            facts["tier2_packed_count"] = t2["packed_count"]
            facts["tier2_evicted_count"] = t2["evicted_count"]
        if dyn.get("available"):
            facts["surface_budget_chars"] = dyn["budget_chars"]
            facts["surface_used_chars"] = dyn["used_chars"]
            facts["surface_headroom_chars"] = dyn["headroom_chars"]
            facts["surface_reserve_chars"] = _surface_reserve_disclosure()
            facts["surface_dropped"] = dyn["dropped"][:16]
            facts["surface_active_count"] = dyn["active_count"]
            facts["surface_dropped_count"] = dyn["dropped_count"]
        # ADR-0351 WP5：探测样本数单列（本 doctor 进程的动态面预算
        # 测量走隔离会话；不进生产 last-wins 投影，也不伪装成 0）。
        try:
            from app.services.chat.pi_surface_metrics import snapshot as _psm_snapshot

            facts["budget_probe_samples"] = int(
                _psm_snapshot().get("probe_surface_samples") or 0)
        except Exception:  # noqa: BLE001 — 诊断恒可产出
            facts["budget_probe_samples"] = "unavailable"
        if t2.get("available") and dyn.get("available"):
            budget_note = (
                f"tier2_budget={t2['used_chars']}/{t2['budget_chars']} "
                f"(headroom={t2['headroom_chars']}, "
                f"evicted={t2['evicted_count']}); "
                f"surface_budget={dyn['used_chars']}/{dyn['budget_chars']} "
                f"(headroom={dyn['headroom_chars']}, "
                f"dropped={dyn['dropped_count']}); "
                f"probe_samples={facts['budget_probe_samples']}"
            )
        else:
            facts["budget"] = "unavailable"
    except Exception as exc:  # noqa: BLE001 — 诊断恒可产出，不产假值
        facts["budget"] = f"unavailable ({type(exc).__name__})"
    return Report(
        "surface", status,
        f"{len(tools)} tools; native 7/7; proxy={EXECUTE_PROXY_NAME}; "
        f"abi={'v3' if v3 else 'v2'}; fingerprints={fp_count}; "
        f"exposure direct={exposure_counts['direct']} "
        f"deferred={exposure_counts['deferred']}; {strict_note}; "
        f"{constrained_note}; {provider_strict_note}; "
        f"strict_fallbacks_observed={facts.get('strict_fallbacks_observed', 0)}; "
        f"{precision_note}; {cache_note}; {switch_note}; {budget_note}",
        remediation,
        facts,
    )


def _tier2_reserve_disclosure() -> int:
    """tier-2 保留带配置值（char；诊断披露，不重算预算）。"""
    try:
        from app.services.tool_catalog import _tier2_headroom_reserve_chars

        return int(_tier2_headroom_reserve_chars())
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        return 0


def _surface_reserve_disclosure() -> int:
    """动态面保留带配置值（char；诊断披露）。"""
    try:
        from app.services.chat.pi_native_surface import (
            _surface_headroom_reserve_chars,
        )

        return int(_surface_headroom_reserve_chars())
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        return 0


def _count_provider_switch_events() -> int:
    """decision_log JSONL 的 provider_switched 事件计数（防御性解析）。

    行级双闸：快速子串预筛（无匹配行零解析开销）+ 逐行 JSON 解析确认
    （recovery_action=provider_switched 或 tool_args.provider_switch 在场）。
    任何读失败 → 0（诊断恒可产出；与 strict_fallbacks_observed 同口径）。
    """
    try:
        from app.services.chat.decision_log import _LOG_PATH

        if not _LOG_PATH.exists():
            return 0
        count = 0
        with _LOG_PATH.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"provider_switch"' not in line \
                        and "provider_switched" not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                if record.get("recovery_action") == "provider_switched" or (
                    isinstance(record.get("tool_args"), dict)
                    and "provider_switch" in record["tool_args"]
                ):
                    count += 1
        return count
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        return 0


def _provider_switch_attribution() -> dict:
    """decision_log JSONL 的 provider_switched 归属统计（ADR-0342 WP8）。

    与 routing.provider_switch_stats 三桶同口径（跨进程面）：
    - ``attributed``：session_id 非空的事件；
    - ``unattributed_by_design``：direction=failback（进程级恢复事实，
      设计性不归属）；
    - ``unattributed``：其余无归属事件（通道未覆盖）；
    - ``ratio`` = attributed / (attributed + unattributed)（分母不含
      设计性不归属；0 事件 → None，不写假值）。
    """
    attributed = unattributed = by_design = 0
    try:
        from app.services.chat.decision_log import _LOG_PATH

        if _LOG_PATH.exists():
            with _LOG_PATH.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"provider_switch"' not in line \
                            and "provider_switched" not in line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(record, dict):
                        continue
                    is_switch = (
                        record.get("recovery_action") == "provider_switched"
                        or (isinstance(record.get("tool_args"), dict)
                            and "provider_switch" in record["tool_args"])
                    )
                    if not is_switch:
                        continue
                    payload = {}
                    if isinstance(record.get("tool_args"), dict):
                        payload = record["tool_args"].get("provider_switch") \
                            or {}
                    direction = str(payload.get("direction") or "")
                    session_id = str(record.get("session_id") or "")
                    if direction == "failback":
                        by_design += 1
                    elif session_id:
                        attributed += 1
                    else:
                        unattributed += 1
    except Exception:  # noqa: BLE001 — 诊断恒可产出
        return {"total": 0, "attributed": 0, "unattributed": 0,
                "unattributed_by_design": 0, "ratio": None}
    denom = attributed + unattributed
    return {
        "total": attributed + unattributed + by_design,
        "attributed": attributed,
        "unattributed": unattributed,
        "unattributed_by_design": by_design,
        "ratio": round(attributed / denom, 4) if denom else None,
    }


def _probe_constrained_sampling(extension_path: Path) -> bool:
    """文件级回退探针：读扩展源码探测 constrainedSampling 声明（缺失/读不了
    → False）。ADR-0325 起主通道是真实注册观测（_collect_constrained_names，
    启用数 + ratio）；node 不可用/加载失败时才落到这里 —— grep 只能证明
    「声明在场」，证明不了投影逻辑真的生效（详见 ADR-0325）。"""
    try:
        return "constrainedSampling" in extension_path.read_text(encoding="utf-8")
    except OSError:
        return False


# ── 5. live RPC probe ──────────────────────────────────────────────────────

_STUB_LLM_JS = r"""
// minimal OpenAI-compatible stub: tool call once, then final text
import http from 'node:http';
const port = Number(process.env.DOCTOR_STUB_PORT || 0);
const calls = { n: 0 };
const srv = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', () => {
    calls.n += 1;
    const parsed = JSON.parse(body || '{}');
    const msgs = parsed.messages || [];
    const last = msgs[msgs.length - 1];
    const wantsTool = !(last && last.role === 'tool');
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = `c${calls.n}`;
    if (wantsTool) {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_d', type: 'function',
          function: { name: 'webgis_map_intent', arguments: '{"query":"doctor"}' } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content: 'doctor ok' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(port, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
"""

_PROBE_JS = r"""
// drive the real rpc-entry: handshake -> scripted turn -> settled -> abort
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const entry = process.argv[2];
const extPath = process.argv[3];
const dumpPath = process.argv[4];
const stubPort = process.argv[5] || '18790';

const agentDir = mkdtempSync(join(tmpdir(), 'pi-doctor-'));
writeFileSync(join(agentDir, 'models.json'), JSON.stringify({
  providers: { webgis: {
    baseUrl: `http://127.0.0.1:${stubPort}/v1`,
    api: 'openai-completions', apiKey: '$DOCTOR_KEY',
    compat: { supportsDeveloperRole: false, supportsReasoningEffort: false },
    models: [{ id: 'stub-model', name: 'stub-model', reasoning: false }],
  } },
}));
writeFileSync(join(agentDir, 'settings.json'), JSON.stringify({
  defaultProvider: 'webgis', defaultModel: 'stub-model' }));

const child = spawn('node', [entry, '--mode', 'rpc', '--no-session',
  '--no-builtin-tools', '--extension', extPath], {
  env: { ...process.env, PI_CODING_AGENT_DIR: agentDir,
    PI_SESSION_DIR: join(agentDir, 'sessions'), PI_OFFLINE: '1',
    PI_SKIP_VERSION_CHECK: '1', WEBGIS_NATIVE_TOOLS_PATH: dumpPath,
    WEBGIS_API_BASE: 'http://127.0.0.1:1',  // unreachable on purpose: no bridge here
    WEBGIS_BRIDGE_SECRET: 'doctor-secret', DOCTOR_KEY: 'k' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
let out = ''; let err = '';
child.stdout.setEncoding('utf8'); child.stdout.on('data', (d) => (out += d));
child.stderr.setEncoding('utf8'); child.stderr.on('data', (d) => (err += d));
const send = (o) => child.stdin.write(JSON.stringify(o) + '\n');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await sleep(1200);
send({ id: '1', type: 'get_state' });
await sleep(300);
send({ id: '2', type: 'prompt', sessionId: 'doctor',
  message: 'doctor probe\n\n[WEBGIS_TURN_CONTEXT:doctor.turn-1]' });
const deadline = Date.now() + 25000;
while (Date.now() < deadline) {
  await sleep(150);
  if (out.includes('agent_settled')) break;
}
await sleep(300);
send({ id: '3', type: 'abort' });
await sleep(400);
child.kill('SIGKILL');

const lines = out.split('\n').filter(Boolean).map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
const types = lines.filter((l) => l.type && !l.id).map((l) => l.type);
const responses = lines.filter((l) => l.type === 'response');
const result = {
  handshake: responses.some((r) => r.command === 'get_state' && r.success),
  promptAccepted: responses.some((r) => r.command === 'prompt' && r.success),
  sawToolcallEnd: types.includes('message_update') && out.includes('toolcall_end'),
  sawToolExecution: types.includes('tool_execution_start') && types.includes('tool_execution_end'),
  settled: out.includes('"agent_settled"'),
  abortedFlag: out.includes('"agent_settled","aborted":true') || out.includes('"agent_settled", "aborted": true') || /"type":"agent_settled","aborted":true/.test(out),
  eventVocabulary: [...new Set(types)],
  stderrHead: err.split('\n').slice(0, 3).join(' | ').slice(0, 300),
};
process.stderr.write(JSON.stringify(result));
"""


#: C25 探针预算（秒）：阻塞式 readline 只能靠子进程出声/退出返回，预算须
#: 覆盖 node 冷启动 + ~10MiB bundle 加载 + 服务初始化（既有 stub boot 死线
#: 10s）。取 15s 留余量 —— 重载/冷缓存机上把"慢"误判成"C25 消费破损"是假 FAIL。
_MODELS_JSON_PROBE_BUDGET_S = 15.0


def _probe_models_json_warning(entry: str, extension: Path, td_path: Path) -> tuple[bool, str, list[str]]:
    """C25（ADR-0307）：坏 models.json → stderr typed 警告可见性探针。

    在临时 agent dir 写入 schema 无效的 models.json（contextWindow 字符串，
    上游 #12523 的复现形状），启动 rpc-entry（无需 stub LLM——诊断在启动
    时机落 stderr，先于任何 prompt），有界收集 stderr 后强退。返回
    (ok, detail, 有界警告行)。
    """
    agent_dir = td_path / "diag-broken-models-json"
    agent_dir.mkdir()
    (agent_dir / "models.json").write_text(json.dumps({
        "providers": {"webgis": {
            "baseUrl": "http://127.0.0.1:9/v1",  # 不可达即可：诊断与 provider 无关
            "api": "openai-completions", "apiKey": "$NO_KEY",
            "models": [{"id": "m", "name": "m", "reasoning": False,
                        "contextWindow": "32000"}],
        }},
    }), encoding="utf-8")
    env = {
        **os.environ,
        "PI_CODING_AGENT_DIR": str(agent_dir),
        "PI_SESSION_DIR": str(agent_dir / "sessions"),
        "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1",
    }
    proc = subprocess.Popen(
        ["node", str(entry), "--mode", "rpc", "--no-session",
         "--no-builtin-tools", "--extension", str(extension)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        env=env,
    )
    # Watchdog：阻塞式 readline 只能靠子进程出声/退出返回 —— 子进程静默
    # 挂起时由 watchdog 强杀触发 EOF，保证 doctor 本身不被探针吊死。
    watchdog = threading.Timer(_MODELS_JSON_PROBE_BUDGET_S, proc.kill)
    watchdog.start()
    try:
        deadline = time.monotonic() + _MODELS_JSON_PROBE_BUDGET_S
        lines: list[str] = []
        while time.monotonic() < deadline:
            raw = proc.stderr.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").strip()
            if text:
                lines.append(text[:200])
            if any("models.json error" in ln for ln in lines):
                break
    finally:
        watchdog.cancel()
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    warning_lines = [ln for ln in lines if "models.json error" in ln]
    if warning_lines:
        return True, "warning visible on stderr", warning_lines[:3]
    return False, f"no models.json warning in {len(lines)} stderr lines", lines[:3]


def check_rpc() -> Report:
    from app.services.chat.pi_compat import pi_vendor_identity
    from app.services.chat.pi_native_surface import pi_surface_for_spawn

    if shutil.which("node") is None:
        return Report("rpc", SKIP, "node not on PATH", "")
    ident = pi_vendor_identity()
    if not ident.entry_built:
        return Report("rpc", SKIP, "rpc entry not built (see build check)", "bash scripts/build-vendor-pi.sh")
    registry = _live_registry()
    if registry is None:
        return Report("rpc", SKIP, "ToolRegistry unavailable in this environment", "")
    surface = pi_surface_for_spawn(registry)

    with tempfile.TemporaryDirectory(prefix="pi-doctor-") as td:
        td_path = Path(td)
        dump_path = td_path / "native-tools.json"
        dump_path.write_text(json.dumps(surface), encoding="utf-8")
        stub_js = td_path / "stub_llm.mjs"
        stub_js.write_text(_STUB_LLM_JS, encoding="utf-8")
        probe_js = td_path / "probe.mjs"
        probe_js.write_text(_PROBE_JS, encoding="utf-8")

        stub_err_file = td_path / "doctor_stub_err.log"
        with open(stub_err_file, "w") as fh:
            stub = subprocess.Popen(
                ["node", str(stub_js)],
                stdout=subprocess.DEVNULL, stderr=fh,
                env={**os.environ, "DOCTOR_STUB_PORT": "0"},
            )
        try:
            deadline = time.monotonic() + 10
            stub_port = None
            while time.monotonic() < deadline:
                m = re.search(r"STUB_READY (\d+)", stub_err_file.read_text())
                if m:
                    stub_port = m.group(1)
                    break
                time.sleep(0.1)
            assert stub_port, "doctor stub LLM failed to boot"
            time.sleep(0.6)
            rc, out = _run([
                "node", str(probe_js), str(ident.entry_path), str(EXTENSION_PATH),
                str(dump_path), stub_port,
            ], timeout=45.0)
        finally:
            stub.terminate()
        if rc != 0:
            return Report("rpc", FAIL, f"probe crashed: {out[:400]}", "")
        try:
            payload = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return Report("rpc", FAIL, f"unreadable probe output: {out[:200]}", "")
        problems = []
        if not payload.get("handshake"):
            problems.append("get_state handshake failed")
        if not payload.get("promptAccepted"):
            problems.append("prompt not accepted")
        if not payload.get("sawToolExecution"):
            problems.append("no tool_execution_* events (surface/extension broken?)")
        if not payload.get("settled"):
            problems.append("agent_settled never arrived (termination contract broken)")
        if problems:
            return Report(
                "rpc", FAIL, "; ".join(problems),
                "vendor protocol drifted — compare against tests/integration/test_pi_vendor_contract.py",
                payload,
            )

        # C25（ADR-0307，v1.7.0 #12523）：models.json 诊断可见性探针。
        # Feature-gated：仅当能力快照判定本 pin 支持（>=v1.7.0）才断言；
        # 旧 pin 自然跳过（无锚点行为 = 旧态，不算 FAIL）。
        diag_facts: dict = {}
        try:
            from app.services.chat.pi_compat import (
                PiCapability,
                capabilities_for_version,
            )

            caps = capabilities_for_version(
                ident.observed_version, ident.observed_version_source,
            )
            if caps.has(PiCapability.MODELS_JSON_DIAGNOSTICS):
                diag_ok, diag_detail, models_json_lines = _probe_models_json_warning(
                    ident.entry_path, EXTENSION_PATH, td_path,
                )
                diag_facts["modelsJsonWarning"] = diag_ok
                diag_facts["modelsJsonStderr"] = models_json_lines
                if not diag_ok:
                    problems.append(
                        "models.json typed warning not visible on stderr "
                        f"({diag_detail}); C25 consumption broken — on a heavily "
                        "loaded machine re-run once before concluding"
                    )
            else:
                diag_facts["modelsJsonWarning"] = "skipped_by_capability"
        except Exception as exc:  # noqa: BLE001 — 诊断探针失败要显式 FAIL，不静默
            problems.append(f"models.json diagnostics probe error: {exc}")

        if problems:
            return Report(
                "rpc", FAIL, "; ".join(problems),
                "vendor protocol drifted — compare against tests/integration/test_pi_vendor_contract.py",
                {**payload, **diag_facts},
            )
        return Report(
            "rpc", PASS,
            f"handshake/turn/settled ok; events: {','.join(payload['eventVocabulary'][:10])}",
            facts={
                "events": payload["eventVocabulary"],
                "stderr": payload.get("stderrHead", ""),
                **diag_facts,
            },
        )


# ── 6. env contract ────────────────────────────────────────────────────────

def check_env() -> Report:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    notes = []
    secret_ok = False
    try:
        from app.core.bridge_secret import get_bridge_secret
        secret_ok = bool(get_bridge_secret())
    except Exception as exc:  # noqa: BLE001
        notes.append(f"bridge secret unavailable: {exc}")
    if not secret_ok:
        notes.append("bridge secret empty/unresolvable — extension callbacks will 401")
    if ident.entry_kind == "dist":
        notes.append("using non-bundle dist entry: workspace node_modules must stay installed")
    if notes:
        return Report("env", WARN, "; ".join(notes), "")
    return Report("env", PASS, "bridge secret resolvable; entry self-contained")



# ── 6b. continuation restore residual (#2390 M1) ───────────────────────────

def check_continuation_restore() -> Report:
    """Restore seam + portable export/import probe（ADR-0337 WP3/WP7）.

    ADR-0337 起宿主恢复入口已接线（工具动作 / runtime ``?restore=1`` /
    ContinuationPanel）—— ``restore_seam=supported`` 是接线事实 +
    ``restore_continuation`` 可调用的合取；wired=True 但入口清单缺失或
    函数缺席 → FAIL/WARN（探针漂移），wired=False（接线回退）→ WARN。
    """
    try:
        from app.services.chat.continuation_checkpoint import (
            continuation_restore_residuals,
            restore_continuation,
        )
    except Exception as exc:  # noqa: BLE001
        return Report(
            "continuation", WARN,
            f"continuation restore probe unavailable: {exc}",
            "",
        )
    snap = continuation_restore_residuals()
    facts = dict(snap)
    wired = snap.get("host_fork_entry_wired") is True
    entries = snap.get("host_fork_entries")
    if not callable(restore_continuation):
        facts["restore_seam"] = "unavailable"
        return Report(
            "continuation", FAIL,
            "restore_continuation missing",
            "restore app/services/chat/continuation_checkpoint.py",
            facts=facts,
        )
    if not wired:
        facts["restore_seam"] = "unavailable"
        return Report(
            "continuation", WARN,
            "restore seam present but host entries unwired (residual="
            f"{snap.get('host_fork_residual')!r})",
            "wire the tool action / runtime param / panel entry",
            facts=facts,
        )
    if not isinstance(entries, list) or not entries:
        facts["restore_seam"] = "unavailable"
        return Report(
            "continuation", WARN,
            "host_fork_entry reports wired=true without an entry manifest",
            "verify HOST_FORK_ENTRIES single source in continuation_checkpoint",
            facts=facts,
        )
    facts["restore_seam"] = "supported"
    # export_import_check（WP7）：portable_session 面的活体探针 —— 模块与
    # 双端点在场 → ok；缺席/形状漂移 → mismatch（诚实披露，不产假 ok）。
    try:
        from app.services.chat import portable_session

        eic = portable_session.export_import_probe()
        facts["export_import_check"] = eic.get("status", "mismatch")
        if eic.get("status") != "ok":
            return Report(
                "continuation", WARN,
                f"export/import probe mismatch: {eic.get('detail', '')}"[:200],
                "check app/services/chat/portable_session.py + session_model_views routes",
                facts=facts,
            )
    except ImportError:
        facts["export_import_check"] = "mismatch"
        return Report(
            "continuation", WARN,
            "portable_session module unavailable",
            "restore app/services/chat/portable_session.py",
            facts=facts,
        )
    except Exception as exc:  # noqa: BLE001 — 探针绝不崩 doctor
        facts["export_import_check"] = "mismatch"
        return Report(
            "continuation", WARN,
            f"export/import probe crashed: {type(exc).__name__}",
            "",
            facts=facts,
        )
    # ADR-0342 WP8：fork_seam —— 会话分叉产品化接缝（supported/unavailable）：
    # 服务层 fork/compare 函数 + fork 双路由在表 → supported；任一缺席 →
    # unavailable + WARN（探针漂移，诚实披露不产假 ok）。
    try:
        from app.services.chat.session_fork import (
            compare_fork_sessions,
            fork_session_from_turn,
        )
        from app.api.routes import session_model_views as _smv

        paths = [getattr(r, "path", "") for r in _smv.router.routes]
        checks = {
            "fork_service": callable(fork_session_from_turn),
            "fork_compare_service": callable(compare_fork_sessions),
            "fork_route": any(p.endswith("/fork") for p in paths),
            "fork_compare_route": any(
                p.endswith("/fork-compare") for p in paths),
        }
        if all(checks.values()):
            facts["fork_seam"] = "supported"
        else:
            facts["fork_seam"] = "unavailable"
            facts["fork_seam_checks"] = checks
            return Report(
                "continuation", WARN,
                "fork seam probe mismatch: "
                + ",".join(k for k, v in checks.items() if not v),
                "check app/services/chat/session_fork.py + session_model_views routes",
                facts=facts,
            )
    except ImportError as exc:
        facts["fork_seam"] = "unavailable"
        facts["fork_seam_checks"] = {"import": str(exc)[:80]}
        return Report(
            "continuation", WARN,
            f"session fork seam unavailable: {exc}",
            "restore app/services/chat/session_fork.py",
            facts=facts,
        )
    except Exception as exc:  # noqa: BLE001 — 探针绝不崩 doctor
        facts["fork_seam"] = "unavailable"
        return Report(
            "continuation", WARN,
            f"fork seam probe crashed: {type(exc).__name__}",
            "",
            facts=facts,
        )
    return Report(
        "continuation", PASS,
        "restore seam supported (entries: "
        f"{len(entries)}); export_import_check=ok; fork_seam=supported",
        "",
        facts=facts,
    )


CHECKS = [
    ("vendor", check_vendor),
    ("build", check_build),
    ("extension", check_extension),
    ("surface", check_surface),
    ("rpc", check_rpc),
    ("env", check_env),
    ("continuation", check_continuation_restore),
]


def _runtime_mode_block() -> tuple[str, str]:
    """PI-06（ADR-0286 D3）：与运行时同词表的判定（doctor 视角）。

    doctor 是进程外 CLI，无法观测后端桥进程活性 —— 以「本 checkout 能否
    承载真 Pi」的事实代理：PI_AUTOSTART 未关且 entry 已构建 → native 候选；
    否则 unavailable。分类逻辑与 /health 共用
    ``pi_compat.classify_runtime_mode`` 单一定义点（词表不漂移）。
    """
    from app.services.chat.pi_compat import classify_runtime_mode, pi_vendor_identity

    autostart = os.getenv("PI_AUTOSTART", "true").lower() not in {"0", "false", "no"}
    ident = pi_vendor_identity()
    return classify_runtime_mode(
        enabled=True,
        bridge_present=True,  # doctor 视角：宿主代码路径完整在场
        alive=autostart and ident.entry_built,
        entry_built=ident.entry_built,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true", help="skip the live RPC subprocess probe")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    reports: list[Report] = []
    for name, fn in CHECKS:
        if args.offline and name == "rpc":
            reports.append(Report(name, SKIP, "offline mode"))
            continue
        try:
            reports.append(fn())
        except ModuleNotFoundError as exc:
            # ADR-0301：fresh clone 未装依赖时 doctor 应给出可执行的指引，
            # 而不是 5 个 "check crashed" FAIL——环境不完整不是运行时不健康。
            reports.append(Report(
                name, SKIP,
                f"project dependencies missing ({exc.name}); "
                "install the locked environment first",
                "uv pip install -c requirements.lock -r requirements-dev.txt",
            ))
        except Exception as exc:  # noqa: BLE001 — doctor must always finish
            reports.append(Report(name, FAIL, f"check crashed: {exc}"))

    try:
        mode, reason = _runtime_mode_block()
    except Exception:  # noqa: BLE001 — 汇总面绝不阻断；原因码有界（词表）
        mode, reason = "unavailable", "probe_failed"

    if args.json:
        print(json.dumps(
            {
                "runtime_mode": {"mode": mode, "reason": reason},
                "domains": [
                    {"domain": r.domain, "status": r.status, "detail": r.detail,
                     "remediation": r.remediation, "facts": r.facts} for r in reports
                ],
            },
            ensure_ascii=False, indent=2))
    else:
        for r in reports:
            mark = {"PASS": "✔", "WARN": "△", "FAIL": "✘", "SKIP": "–"}[r.status]
            print(f"{mark} {r.domain:<10} {r.status}  {r.detail}")
            if r.remediation:
                print(f"             fix: {r.remediation}")
        print()
        suffix = f" (reason: {reason})" if reason else ""
        print(f"runtime mode: {mode}{suffix} — vocabulary shared with /health.agent_runtime_mode")

    failed = [r for r in reports if r.status == FAIL]
    if failed:
        print(f"pi_doctor: {len(failed)} FAIL — Pi bridge cannot be trusted in this checkout")
        return 1
    print("pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
