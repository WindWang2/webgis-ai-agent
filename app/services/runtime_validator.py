"""Headless Runtime Validator & Eval Evidence Collector.

Drives the TS/Playwright validator over the compiler's static output via a Node
subprocess (same pattern as `mapspec_store.compile_mapspec_cli` invoking the
compiler CLI). The browser work — MapLibre load/idle waits, console/page/network
error capture, canvas decode + blank-detection, control overflow/collision —
lives in `frontend/lib/mapspec-compiler/runtime-validate.ts` (Seam C). This
module owns the Python side: invoke it, parse its JSON report, compute the
5-dimension eval score, and persist report.json.
"""
import asyncio
import errno
import ipaddress
import json
import logging
import os
import signal
import subprocess
import time
import weakref
from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlparse

from app.services.mapspec_store import mapspec_store, PROJECT_ROOT

logger = logging.getLogger(__name__)

# How long to let Chromium run before giving up. Browser-driven validation is
# far slower than a static check, so this is deliberately generous.
RUNTIME_TIMEOUT_S = 90.0

# CP-14：headless Chromium 是重型资源——全局并发上限 + 同会话串行（同一会话
# 的 compiled/runtime 目录与 report.json 是共享路径，并发运行会互相覆盖证据）。
MAX_CONCURRENT_RUNTIME_VALIDATIONS = 2
_LOOP_GUARDS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[str, Any]]" = (
    weakref.WeakKeyDictionary()
)
_RUNTIME_URL_KEYS = frozenset({"url", "tiles", "href", "sprite", "glyphs", "endpoint"})
_BLOCKED_RUNTIME_HOSTS = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal"})


def _is_disallowed_runtime_url(url: str) -> bool:
  """Return True for absolute http(s) URLs that target local/private networks.

  This is a cheap pre-flight guard; the Playwright validator also installs a
  deny-by-default route that only allows the local static server and pinned
  MapLibre assets. DNS names are still resolved by the browser route, which
  aborts every non-allowlisted destination before any network I/O.
  """
  try:
    parsed = urlparse(url)
  except ValueError:
    return True
  if parsed.scheme not in ("http", "https"):
    return False
  host = (parsed.hostname or "").strip().lower().strip("[]")
  if not host:
    return True
  if host in _BLOCKED_RUNTIME_HOSTS or host.endswith(".local") or host.endswith(".internal"):
    return True
  try:
    ip = ipaddress.ip_address(host)
  except ValueError:
    return False
  return bool(
      ip.is_private
      or ip.is_loopback
      or ip.is_link_local
      or ip.is_reserved
      or ip.is_multicast
      or ip.is_unspecified
  )


def _find_disallowed_runtime_url(value: Any, *, key: str | None = None) -> str | None:
  if isinstance(value, dict):
    for k, v in value.items():
      found = _find_disallowed_runtime_url(v, key=str(k).lower())
      if found:
        return found
    return None
  if isinstance(value, list):
    for item in value:
      found = _find_disallowed_runtime_url(item, key=key)
      if found:
        return found
    return None
  if key in _RUNTIME_URL_KEYS and isinstance(value, str):
    candidate = value.strip()
    if candidate.startswith(("http://", "https://")) and _is_disallowed_runtime_url(candidate):
      return candidate
  return None


def _loop_guards() -> Dict[str, Any]:
  """当前事件循环的守卫表（全局信号量 + 会话锁表）。

  asyncio 原语不可跨 loop 复用 —— 按 loop 隔离，loop 消亡随
  WeakKeyDictionary 自动回收。
  """
  loop = asyncio.get_running_loop()
  guards = _LOOP_GUARDS.get(loop)
  if guards is None:
    guards = {
        "sem": asyncio.Semaphore(MAX_CONCURRENT_RUNTIME_VALIDATIONS),
        "locks": {},
    }
    _LOOP_GUARDS[loop] = guards
  return guards


def _runtime_guards(session_id: str) -> "tuple[asyncio.Semaphore, asyncio.Lock]":
  """按事件循环隔离的 (全局信号量, 会话锁)。

  锁表条目带引用计数（``_enter_session_guard`` / ``_exit_session_guard``
  配对增减）：归零即淘汰 —— 与 ``_SessionWaveGate`` 同纪律，会话表有界于
  活跃会话数，不随历史会话数单调增长。
  """
  locks = _loop_guards()["locks"]
  entry = locks.get(session_id)
  if entry is None:
    entry = {"lock": asyncio.Lock(), "holders": 0}
    locks[session_id] = entry
  return _loop_guards()["sem"], entry["lock"]


def _enter_session_guard(session_id: str) -> None:
  """会话锁持有期开始（引用计数 +1；缺席建档）。"""
  locks = _loop_guards()["locks"]
  entry = locks.get(session_id)
  if entry is None:
    _runtime_guards(session_id)
    entry = locks[session_id]
  entry["holders"] += 1


def _exit_session_guard(session_id: str) -> None:
  """会话锁持有期结束（引用计数 -1；归零即淘汰，锁表不随历史会话增长）。"""
  locks = _loop_guards()["locks"]
  entry = locks.get(session_id)
  if entry is None:
    return
  entry["holders"] -= 1
  if entry["holders"] <= 0:
    locks.pop(session_id, None)


async def _acquire_runtime_file_lock(session_id: str) -> int:
  """跨 event loop/进程串行化同一会话的共享编译与证据目录。"""
  session_dir = await asyncio.to_thread(mapspec_store.get_session_dir, session_id)
  fd = os.open(session_dir / ".runtime-validate.lock", os.O_CREAT | os.O_RDWR, 0o600)
  try:
    while True:
      try:
        if os.name == "nt":
          import msvcrt
          # Windows allows a byte-range lock past EOF on an empty sidecar.
          os.lseek(fd, 0, os.SEEK_SET)
          msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
          import fcntl
          fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
      except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EAGAIN):
          raise
        await asyncio.sleep(0.05)
  except BaseException:
    os.close(fd)
    raise


# Path to the Seam C Node script, mirroring how compile_mapspec_cli resolves cli.ts.
RUNTIME_VALIDATE_SCRIPT = (
    PROJECT_ROOT / "frontend" / "lib" / "mapspec-compiler" / "runtime-validate.ts"
)


def _float_or_default(value: Any, default: float) -> float:
  try:
    return float(value)
  except (TypeError, ValueError):
    return default


def compute_eval_scores(report: Dict[str, Any], mapspec: Dict[str, Any]) -> Dict[str, Any]:
  """
  Compute the deterministic 80-point core score plus the visual-review slice.

  The deferred 20-point visual slice is authoritative only when the
  deterministic ``rule_visual_judge`` slice is actually evaluated. Rendered
  canvas/layout heuristics remain useful diagnostics, but they no longer lift
  the 80% normalization cap by themselves.
  """
  # Browser health now reflects the *actual* headless run, not a hardcoded True.
  map_loaded = bool(report.get("mapLoaded"))
  map_idle = bool(report.get("mapIdle"))
  no_errors = (
      len(report.get("pageErrors", [])) == 0
      and len(report.get("consoleErrors", [])) == 0
      and len(report.get("failedRequests", [])) == 0
      and report.get("fatalError") is None
  )
  browser_ok = map_loaded and map_idle and no_errors

  has_layers = len(mapspec.get("layers", [])) > 0
  has_sources = len(mapspec.get("sources", {})) > 0

  spatial_data_score = 25.0 if (has_sources and has_layers) else 10.0
  task_completion_score = 20.0 if (has_layers and browser_ok) else 10.0
  browser_runtime_score = 15.0 if browser_ok else 5.0
  # Traceability: rewarded when a full evidence trail (report + screenshot) exists.
  traceability_score = 10.0 if report.get("_evidenceComplete") else 6.0
  # Efficiency: penalise fatal failures (the run cost something for no result).
  efficiency_score = 10.0 if report.get("fatalError") is None else 4.0

  total_score_80 = round(
      spatial_data_score
      + task_completion_score
      + browser_runtime_score
      + traceability_score
      + efficiency_score,
      2,
  )

  # ── Rendered-image heuristic proxies (diagnostic only, not score authority) ──
  canvas_stats = report.get("canvas") or {}
  ctrl_stats = report.get("controls") or {}

  lum_stddev = _float_or_default(canvas_stats.get("luminanceStdDev", 0.0), 0.0)
  dominant_ratio = _float_or_default(canvas_stats.get("dominantRatio", 1.0), 1.0)
  if lum_stddev >= 15.0 and dominant_ratio < 0.90:
      visual_contrast_score = 8.0
  elif lum_stddev >= 5.0:
      visual_contrast_score = round(min(8.0, 8.0 * (lum_stddev / 15.0)), 2)
  else:
      visual_contrast_score = 2.0

  overflow_count = len(ctrl_stats.get("overflow", []))
  collision_count = len(ctrl_stats.get("collisions", []))
  total_issues = overflow_count + collision_count
  label_collision_score = max(0.0, round(6.0 - (total_issues * 2.0), 2))

  transparent_ratio = _float_or_default(canvas_stats.get("transparentRatio", 1.0), 1.0)
  if transparent_ratio < 0.80 and not canvas_stats.get("blank", False):
      layout_balance_score = 6.0
  else:
      layout_balance_score = 3.0

  # ── Rule-based visual-review slice (ADR-0350; deterministic evidence) ──
  from app.lib.harness.visual_evaluator.rules import evaluate_visual_rules

  visual_evaluation = evaluate_visual_rules({
      "mapspec": mapspec,
      "runtime_report": report,
  })
  visual_slice_evaluated = visual_evaluation.status == "evaluated"
  cartographic_quality_score = (
      visual_evaluation.score_20_max if visual_slice_evaluated else 0.0
  )
  normalization_cap_lifted = visual_slice_evaluated
  total_score = round(
      total_score_80 + cartographic_quality_score
      if normalization_cap_lifted else total_score_80,
      2,
  )
  total_score_max = 100.0 if normalization_cap_lifted else 80.0
  failed_checks = [
      check.check_id for check in visual_evaluation.checks
      if check.status == "fail"
  ]

  return {
      "spatial_data_score": spatial_data_score,
      "task_completion_score": task_completion_score,
      "browser_runtime_score": browser_runtime_score,
      "traceability_score": traceability_score,
      "efficiency_score": efficiency_score,
      "total_score_80_max": total_score_80,
      "cartographic_quality_score": cartographic_quality_score,
      # Legacy key retained as a score alias; consumers should prefer
      # total_score / total_score_max which state the active normalization cap.
      "total_score_100_max": total_score,
      "total_score": total_score,
      "total_score_max": total_score_max,
      "visual_slice_evaluated": visual_slice_evaluated,
      "normalization_cap_lifted": normalization_cap_lifted,
      "cartographic_quality_status": (
          "rule_visual_judge" if visual_slice_evaluated else "not_evaluated"
      ),
      "cartographic_quality_evidence_class": (
          "deterministic" if visual_slice_evaluated else "none"
      ),
      "visual_rule_evaluation": {
          "status": visual_evaluation.status,
          "reason": visual_evaluation.reason,
          "score_20_max": visual_evaluation.score_20_max,
          "failed_checks": failed_checks,
          "missing": list(visual_evaluation.missing),
          "checks": [check.to_dict() for check in visual_evaluation.checks],
      },
      # These scores are useful rendered-image/layout proxies, not a proof of
      # aesthetic or goal satisfaction and not an LLM/vision quality oracle.
      "heuristic_visual_proxy_status": "diagnostic_only",
      "visual_judge_details": {
          "visual_contrast_score": visual_contrast_score,
          "label_collision_score": label_collision_score,
          "layout_balance_score": layout_balance_score,
          "scoring_authority": "diagnostic_only",
      },
  }


class RuntimeValidator:
  """Headless Runtime Validator & Eval Evidence Collector."""

  async def validate_runtime(self, session_id: str, probes_path: Path | str | None = None) -> Dict[str, Any]:
    sem, lock = _runtime_guards(session_id)
    _enter_session_guard(session_id)
    file_lock_fd = None
    try:
      async with lock:
        async with sem:
          file_lock_fd = await _acquire_runtime_file_lock(session_id)
          # CP-14 取消穿透：await 方被 cancel 时两层 async with 会立即归还
          # 锁/信号量，但真正干活的 worker 线程（subprocess npx tsx，见
          # _run_headless_validator）不可取消 —— 同会话第二次 validate 会与
          # 孤儿 Chromium 并发覆写同一 runtime 证据目录（report.json /
          # map.png / trace.zip），全局 2 并发上限也被孤儿击穿。把线程执行
          # 包在取消屏蔽里并等孤儿真正收尾才释放：取消语义不变，最多延迟到
          # 子进程结束（≤ RUNTIME_TIMEOUT_S 有界）。
          inner = asyncio.ensure_future(
              self._validate_runtime_unlocked(session_id, probes_path)
          )
          try:
              return await asyncio.shield(inner)
          except asyncio.CancelledError:
              while not inner.done():
                  try:
                      await asyncio.shield(inner)
                  except asyncio.CancelledError:
                      continue  # 等待本身也被取消：继续等孤儿收尾
                  except Exception as e:  # noqa: BLE001 — 孤儿失败不再久等
                      logger.info(
                          "[RuntimeValidate] orphaned run failed after cancel: %s", e
                      )
                      break
              raise
    finally:
      try:
        if file_lock_fd is not None:
          os.close(file_lock_fd)
      finally:
        _exit_session_guard(session_id)

  async def _validate_runtime_unlocked(
      self, session_id: str, probes_path: Path | str | None = None
  ) -> Dict[str, Any]:
    mapspec = await mapspec_store.get_mapspec(session_id)
    if not mapspec:
      return {"success": False, "message": "MapSpec not found for session"}
    disallowed_url = _find_disallowed_runtime_url(mapspec)
    if disallowed_url:
      host = urlparse(disallowed_url).hostname or "unknown"
      return {
          "success": False,
          "message": f"MapSpec contains disallowed runtime URL host '{host}'",
          "error": "disallowed_runtime_url",
      }
    from app.lib.cartography.quality_loop import review_cartography
    from app.lib.cartography.grammar_propagation import grammar_auditor_for_mapspec
    # F10：层携带 grammar 决策工件 → 只读对账（缺失 → None，不评不阻断）。
    cartographic_review = review_cartography(
        mapspec, grammar_decision=grammar_auditor_for_mapspec(mapspec),
    ).to_dict()

    # 1. Recompile MapSpec to static output (index.html + style.json).
    # 1a. Live-session raster rewrite (before compile, before 1b): mapspec-level
    # ``ref:raster/<id>`` → ``__ORIGIN__/raster/<id>.png``. This is the
    # session-aware rewrite (compiler stays session-agnostic, ADR-0011). When a
    # rewrite is needed we stage a temporary mapspec file and compile that
    # instead of the canonical ``mapspec.json``, so the persistent MapSpec
    # retains the opaque cursor.
    from app.services.runtime_asset_assembly import (
        copy_session_raster_assets,
        rewrite_mapspec_raster_refs,
    )

    rewritten_mapspec, rewritten_count = rewrite_mapspec_raster_refs(mapspec)
    needs_rewrite = rewritten_count > 0
    if needs_rewrite:
        # Use the rewritten mapspec for compilation — compile_via_cli reads a
        # file path, so stage it beside the canonical file. Write atomically
        # via a temp + replace to avoid readers seeing a partial file.
        from app.services.mapspec.coordinator import compile_via_cli

        session_dir = mapspec_store.get_session_dir(session_id)
        out_dir_pre = session_dir / "compiled"
        # Staging file is ephemeral; compiled output is what matters.
        staging_path = session_dir / ".mapspec.runtime.json"

        # Use the store's atomic json writer to keep durability contract.
        from app.services.mapspec.store import _atomic_write_json_sync

        # #734: the staging write json.dumps the FULL spec (indent=2) —
        # offload it like the store does so a large inline spec cannot stall
        # every concurrent SSE stream sharing the loop.
        await asyncio.to_thread(_atomic_write_json_sync, staging_path, rewritten_mapspec)
        try:
            comp_res = await compile_via_cli(staging_path, out_dir_pre)
        finally:
            try:
                await asyncio.to_thread(staging_path.unlink, missing_ok=True)
            except Exception:
                pass
    else:
        comp_res = await mapspec_store.compile_mapspec_cli(session_id)
    if not comp_res.get("success"):
      return {
          "success": False,
          "message": "Compilation failed; cannot run runtime validation",
          "compile_report": comp_res.get("report"),
      }
    out_dir = Path(comp_res["out_dir"])
    runtime_dir = out_dir.parent / "runtime"
    await asyncio.to_thread(runtime_dir.mkdir, parents=True, exist_ok=True)

    # 1a-continued: copy live-session raster PNGs into dist/raster/ so the
    # headless static server (serving dist/) can resolve __ORIGIN__/raster/*.png.
    # Runs after compile, before headless, ahead of the 1b fixture-asset block.
    # Copy failure is non-fatal here: a missing PNG surfaces as a 404 /
    # failedRequests in the headless report, which is the honest signal.
    try:
        session_dir_for_raster = mapspec_store.get_session_dir(session_id)
        # Use rewritten mapspec for id extraction so both cursor and
        # already-rewritten forms are recognised.
        source_mapspec = rewritten_mapspec if needs_rewrite else mapspec
        await asyncio.to_thread(copy_session_raster_assets, session_dir_for_raster, out_dir, source_mapspec)
    except Exception as e:  # noqa: BLE001 - copy failure should not block validation
        logger.warning("raster asset copy failed for %s: %s", session_id, e)

    # 1b. Fixture asset assembly (MVT + raster): if the probes file's
    # directory contains points.geojson, encode z0..z2 tiles into
    # dist/tiles/; if it contains raster.json, render raster/<name>.png
    # into dist/raster/. This runs between compile and validate so
    # __ORIGIN__/... URLs resolve. Fail-loud by design: an encoder or
    # renderer regression must turn the scenario red with the real
    # traceback, not a misleading 404.
    if probes_path is not None:
        probe_parent = Path(probes_path).parent
        if await asyncio.to_thread((probe_parent / "points.geojson").is_file):
            from app.services.runtime_asset_assembly import assemble_mvt_assets

            await asyncio.to_thread(assemble_mvt_assets, probe_parent, out_dir)
        if await asyncio.to_thread((probe_parent / "raster.json").is_file):
            from app.services.runtime_asset_assembly import assemble_raster_assets

            await asyncio.to_thread(assemble_raster_assets, probe_parent, out_dir)

    # 2. Drive the headless Playwright validator over the compiled output.
    # The subprocess can run up to RUNTIME_TIMEOUT_S (90s) — offload to a
    # thread so Chromium startup doesn't freeze every SSE stream / request
    # on the event loop.
    report = await asyncio.to_thread(self._run_headless_validator, out_dir, runtime_dir, probes_path)

    # 3. Enrich + compute the 5-dimension eval score.
    report["timestamp"] = time.time()
    report["stats"] = comp_res.get("report", {}).get("stats", {})
    report["_evidenceComplete"] = await asyncio.to_thread(self._evidence_complete, runtime_dir)
    scores = compute_eval_scores(report, mapspec)
    report["eval_scores"] = scores

    # 4. Persist the report alongside the screenshot/trace.
    from app.services.mapspec.store import _atomic_write_json_sync
    await asyncio.to_thread(_atomic_write_json_sync, runtime_dir / "report.json", report)

    # valid = the browser contract held AND the canvas is not blank AND all probes pass.
    # The canvas-blank signal is a *risk* flag: a legitimate minimal map can trip
    # it, so a 'valid=False' here still merits human cartographic review.
    probe_failed = any(not r.get("pass", True) for r in report.get("probeResults") or [])
    valid = (
        report.get("mapLoaded")
        and report.get("mapIdle")
        and report.get("fatalError") is None
        and len(report.get("pageErrors", [])) == 0
        and len(report.get("consoleErrors", [])) == 0
        and len(report.get("failedRequests", [])) == 0
        and not (report.get("canvas") or {}).get("blank", True)
        and not probe_failed
    )

    return {
        "valid": valid,
        "score": scores["total_score"],
        "report": report,
        "eval_scores": scores,
        "runtime_dir": str(runtime_dir),
        "mapspec_fingerprint": cartographic_review["final_fingerprint"],
        "cartographic_review": cartographic_review,
        "visual_evidence": {
            "evidence_class": "heuristic",
            "status": "evaluated" if report.get("canvas") else "not_evaluated",
            "source": "headless_canvas_and_layout_proxies",
            "score": scores["cartographic_quality_score"],
        },
        "summary": (
            f"Runtime validation {'passed' if valid else 'failed'} "
            f"(score: {scores['total_score']}/{scores['total_score_max']})"
        ),
    }

  def _run_headless_validator(
      self, input_dir: Path, out_dir: Path, probes_path: Path | str | None = None
  ) -> Dict[str, Any]:
    """Invoke the Node Playwright validator and parse its JSON report.

    The script always prints one JSON object to stdout and exits 0 on pass / 1
    on failure. We treat a non-zero exit as a failed validation (not a crash):
    the report itself carries the reason via `fatalError` / error arrays.
    """
    if not RUNTIME_VALIDATE_SCRIPT.exists():
      logger.error("Runtime validator script missing: %s", RUNTIME_VALIDATE_SCRIPT)
      return {
          "mapLoaded": False,
          "mapIdle": False,
          "consoleErrors": [],
          "pageErrors": [f"validator script missing: {RUNTIME_VALIDATE_SCRIPT}"],
          "failedRequests": [],
          "canvas": None,
          "controls": {"overflow": [], "collisions": []},
          "fatalError": f"validator script missing: {RUNTIME_VALIDATE_SCRIPT}",
      }

    cmd = [
        "npx",
        "tsx",
        str(RUNTIME_VALIDATE_SCRIPT),
        "--input-dir",
        str(input_dir),
        "--out-dir",
        str(out_dir),
        "--timeout",
        "45000",
    ]
    if probes_path is not None:
      cmd.extend(["--probes", str(probes_path)])
    try:
      proc = subprocess.Popen(
          cmd,
          cwd=str(PROJECT_ROOT / "frontend"),
          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
          start_new_session=True,
      )
      try:
        stdout, stderr = proc.communicate(timeout=RUNTIME_TIMEOUT_S)
      except subprocess.TimeoutExpired:
        if hasattr(os, "killpg"):
          os.killpg(proc.pid, signal.SIGKILL)
        else:
          proc.kill()
        proc.communicate()
        raise
      # The script writes the report to stdout regardless of exit code.
      if stdout.strip():
        return json.loads(stdout)
      # No stdout → the script itself failed to start (e.g. missing chromium).
      return {
          "mapLoaded": False,
          "mapIdle": False,
          "consoleErrors": [],
          "pageErrors": [],
          "failedRequests": [],
          "canvas": None,
          "controls": {"overflow": [], "collisions": []},
          "fatalError": (
              stderr.strip()
              or f"validator exited {proc.returncode} with no output"
          ),
      }
    except subprocess.TimeoutExpired:
      return {
          "mapLoaded": False,
          "mapIdle": False,
          "consoleErrors": [],
          "pageErrors": [],
          "failedRequests": [],
          "canvas": None,
          "controls": {"overflow": [], "collisions": []},
          "fatalError": f"validator exceeded {RUNTIME_TIMEOUT_S}s timeout",
      }
    except Exception as e:  # noqa: BLE001 - surface any failure in the report
      logger.exception("Runtime validator subprocess failed")
      return {
          "mapLoaded": False,
          "mapIdle": False,
          "consoleErrors": [],
          "pageErrors": [str(e)],
          "failedRequests": [],
          "canvas": None,
          "controls": {"overflow": [], "collisions": []},
          "fatalError": str(e),
      }

  @staticmethod
  def _evidence_complete(runtime_dir: Path) -> bool:
    """Check screenshot and trace before atomically persisting their report."""
    return (
        (runtime_dir / "map.png").exists()
        and (runtime_dir / "trace.zip").exists()
    )


runtime_validator = RuntimeValidator()
