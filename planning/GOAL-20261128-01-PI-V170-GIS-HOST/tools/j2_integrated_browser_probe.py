"""J2 integrated browser evidence probe — ARCHIVED EVIDENCE, not a maintained asset.

GOAL-20261128-01. Reproduces the J2 "成都小学分布" journey as ONE integrated
run (real browser, real backend, real vendored Pi, scripted native tool calls,
real dispatch), with a lighter stack than the nightly "Journeys real" job:
sqlite + ``USE_REDIS=false`` + ``next dev`` (the g37 pytest driver's assembly).
Everything reused is in-repo: the stub-journeys scripted LLM and synthetic
geodata fixtures, the real POI ingest, and the j15 helpers.

What it measures (identical on v1.6.1 ``ef4a1cfc`` and v1.7.0 ``fb0fe8235``):

- ``proven scope`` (expected to PASS): the two scripted turns drive
  ``webgis_map_intent -> query_local_poi -> webgis_map_product`` through real
  Pi with no step errors; MapSpec revision advances; the browser lists the
  result layers and shows the product shell (map title + design-candidate
  panel are asserted). Flying to Chengdu is timing-dependent and is logged,
  not asserted.
- ``legend gap`` (expected to FAIL, via an explicit ``pytest.xfail`` that is
  only taken when the run reaches the legend assertion): the script stops at
  product assembly (design scheme awaiting user choice), so no legend /
  thematic render appears within a bounded 20s wait. An earlier failure stays
  red; a rendered legend fails the test so the expectation gets removed —
  never silently green.

This probe does NOT close J2's "专题图 + 图例正确显示"; that stage belongs to
the product flow (cartography acceptance line).

Coupling and side effects (accepted for an evidence archive):

- It ``exec`` s the stub-journeys ``_DRIVER_SOURCE`` to reuse its functions.
  That source creates a ``pi-journey-*`` temp dir and mutates ``sys.path`` /
  a few ``os.environ`` keys at load time; its ``main()`` is not run.
- It writes a temporary Playwright journey under ``frontend/e2e/journeys/``
  (untracked) and removes it on teardown. Run one probe at a time.

Usage (from the worktree root; needs frontend deps
``pnpm install --frozen-lockfile``, Playwright chromium, the built vendor and
the project venv)::

    PI_JOURNEY_E2E=1 GIS_MANIFEST_STRICT=0 .venv/bin/python -m pytest \\
        planning/GOAL-20261128-01-PI-V170-GIS-HOST/tools/j2_integrated_browser_probe.py \\
        -q -rA --no-cov -p no:cacheprovider --rootdir=. -c /dev/null

``GIS_MANIFEST_STRICT=0`` only bypasses the integrated-master boot blocker
(unrelated tools with dangling capability ids). Set ``J2_PROBE_ARTIFACTS_DIR``
to keep the screenshots and ``readings.log``; set ``PI_VENDOR_DIR`` to run
another vendor build.
Not collected by a bare ``pytest`` (``testpaths = tests``).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND = REPO_ROOT / "frontend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_LOG = logging.getLogger("j2_integrated_browser_probe")

pytestmark = pytest.mark.skipif(
    os.getenv("PI_JOURNEY_E2E") != "1",
    reason="browser evidence probe is opt-in: set PI_JOURNEY_E2E=1 "
           "(explicit skip, never silent-green)",
)

#: Child-process snippet: stdout is the contract here, so ``print`` is correct.
_INGEST_CHILD = (
    "from app.services.local_poi import ingest_gd_poi; "
    "import json; print(json.dumps(ingest_gd_poi(force=True), default=str)[:400])"
)

JOURNEY_NAME = "zztmpj2chengdu.probe.journey.ts"
JOURNEY_SRC = r"""
import { test, expect } from 'playwright/test';
import type { Page, Response } from 'playwright/test';
import { loginViaApi, sendChat, awaitShellReady } from '../helpers/bootstrap';
import { expectMapReady } from '../helpers/assertions';
import { API_ORIGIN } from '../helpers/mode';

type Driven = { sid: string; token: string; rev: number };

const streamDone = (page: Page) => page.waitForResponse(
  (r: Response) => /\/api\/v1\/chat\/stream$/.test(new URL(r.url()).pathname) && r.status() === 200,
  { timeout: 120_000 });

async function workbenchRevision(page: Page, sessionId: string, token?: string): Promise<number> {
  const url = new URL(`/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/workbench/state?meta=1`, API_ORIGIN);
  return page.evaluate(async ({ href, accessToken }: { href: string; accessToken?: string }) => {
    const headers: Record<string, string> = {};
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
    const res = await fetch(href, { headers });
    if (!res.ok) throw new Error(`workbench/state failed: ${res.status} ${await res.text()}`);
    const data = (await res.json()) as { revision?: number };
    return Number(data.revision ?? 0);
  }, { href: url.href, accessToken: token });
}

// Map readings are LOGGED, not asserted: flying to the data extent is
// timing-dependent (review round 4: NEW 2/2, OLD 2/3 at capture time).
async function readMapStatus(page: Page): Promise<Record<string, string>> {
  const read = async (re: RegExp) => {
    try {
      return (await page.getByText(re).first().innerText({ timeout: 3000 })).replace(/\s+/g, ' ').slice(0, 120);
    } catch {
      return '';
    }
  };
  return {
    coords: await read(/LNG\s*[\d.]+\s*LAT\s*[\d.]+/),
    scale: await read(/1:[\d,]+/),
    layers: await read(/图层\s*\d+\s*\/\s*\d+/),
  };
}

// The scripted stub advances one step counter per message key per stub
// process. Both tests share one stub (module-scoped stack), so the second
// test uses alias prompts that carry the same scripts under other keys.
async function drive(page: Page, tag = ''): Promise<Driven> {
  const token = await loginViaApi(page);
  await page.goto('/');
  await awaitShellReady(page);

  const first = streamDone(page);
  await sendChat(page, '成都小学分布' + tag);
  const body1 = await (await first).text();
  const sid = body1.match(/"session_id"\s*:\s*"([^"]+)"/)?.[1] ?? '';
  const second = streamDone(page);
  await sendChat(page, '把刚才查询的学校做成专题图' + tag);
  const body2 = await (await second).text();

  const blocks = (body: string, name: string) => body.split('\n\n').filter((b) => b.startsWith('event: ' + name));
  const toolOf = (b: string) => (b.match(/"tool":\s*"([a-z_]+)"/) || [null, null])[1] as string;
  const stepResults = [...blocks(body1, 'step_result'), ...blocks(body2, 'step_result')].map(toolOf);
  const stepErrorTools = [...blocks(body1, 'step_error'), ...blocks(body2, 'step_error')].map(toolOf);
  console.log('PROBE_SSE1_EVENT_TYPES=' + JSON.stringify([...body1.matchAll(/^event:\s*(\S+)/gm)].map((m) => m[1])));
  console.log('PROBE_SSE2_EVENT_TYPES=' + JSON.stringify([...body2.matchAll(/^event:\s*(\S+)/gm)].map((m) => m[1])));
  console.log('PROBE_STEP_RESULTS=' + JSON.stringify(stepResults));
  console.log('PROBE_STEP_ERRORS=' + JSON.stringify(stepErrorTools));
  expect(sid).toBeTruthy();
  expect(stepErrorTools).toEqual([]);
  expect(stepResults).toEqual(['webgis_map_intent', 'query_local_poi', 'webgis_map_product']);

  // MapSpec revision: sample after a fixed settle (mutations land asynchronously).
  const samples: number[] = [];
  for (const waitMs of [0, 2000, 3000]) {
    if (waitMs) await page.waitForTimeout(waitMs);
    samples.push(await workbenchRevision(page, sid, token));
  }
  console.log('PROBE_REVISION_SAMPLES=' + JSON.stringify(samples));
  return { sid, token, rev: samples[samples.length - 1] };
}

const shotDir = process.env.PROBE_SCREENSHOT_DIR || '/tmp';

test('proven scope: 原生工具 -> MapSpec -> 结果图层与产品外壳显示', async ({ page }) => {
  const d = await drive(page);
  await expectMapReady(page);
  console.log('PROBE_MAP_STATUS=' + JSON.stringify(await readMapStatus(page)));
  console.log('PROBE_MAP_TITLE_COUNT=' + (await page.getByText('成都小学分布', { exact: true }).count()));
  // Product shell (review R5-P3-2 — the test name claims it, so assert it):
  // map title and the design-candidate panel heading are visible.
  await expect(page.getByText('成都小学分布', { exact: true }).first()).toBeVisible({ timeout: 20000 });
  await expect(page.getByText('设计方案候选', { exact: true }).first()).toBeVisible({ timeout: 20000 });
  await page.locator('[role="tab"][aria-label*="图层"]').first().click();
  const layerBoxes = page.getByRole('checkbox');
  await expect(layerBoxes.first()).toBeVisible({ timeout: 20_000 });
  const layerNames = await layerBoxes.evaluateAll((els) => els.map((el) => {
    const e = el as HTMLElement;
    return e.getAttribute('aria-label') ?? e.closest('label')?.innerText?.slice(0, 80)
      ?? e.parentElement?.innerText?.slice(0, 80) ?? '';
  }));
  console.log('PROBE_LAYER_NAMES=' + JSON.stringify(layerNames));
  await page.screenshot({ path: `${shotDir}/proven-scope.png`, fullPage: false });
  expect(d.rev).toBeGreaterThan(0);
});

test('legend gap: 专题图图例渲染', async ({ page }) => {
  await drive(page, '（图例）');
  await expectMapReady(page);
  console.log('PROBE_MAP_STATUS=' + JSON.stringify(await readMapStatus(page)));
  // Screenshot and readings first: the assertion below is designed to fail.
  await page.screenshot({ path: `${shotDir}/legend-gap.png`, fullPage: false });
  const chrome = page.locator('[data-testid="spec-chrome-legend"], [data-testid="spec-chrome-bivariate-legend"]');
  const thematic = page.locator('[data-testid="legend-unit"], [data-testid="cat-swatch"]');
  const named = page.getByRole('img', { name: /图例|legend/i });
  // Bounded wait (review R5-P3-1): an instant count could miss a legend that
  // renders a little later. Poll up to 20s; the verdict is about "not rendered
  // within 20s", and the verdict-time screenshot is kept too.
  const legendCounts = async () => [await chrome.count(), await thematic.count(), await named.count()];
  const deadline = Date.now() + 20000;
  let counts = await legendCounts();
  while (counts[0] + counts[1] + counts[2] === 0 && Date.now() < deadline) {
    await page.waitForTimeout(1000);
    counts = await legendCounts();
  }
  console.log('PROBE_LEGEND_COUNTS=' + JSON.stringify(counts));
  await page.screenshot({ path: `${shotDir}/legend-gap-verdict.png`, fullPage: false });
  expect(counts[0] + counts[1] + counts[2]).toBeGreaterThan(0);
});
"""


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_http(url: str, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 400:
                    return True
        except Exception:  # noqa: BLE001 — readiness polling
            time.sleep(0.5)
    return False


def _terminate(child: subprocess.Popen) -> None:
    child.terminate()
    try:
        child.wait(timeout=8)
    except subprocess.TimeoutExpired:
        child.kill()


def _log_vendor_identity() -> None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    _LOG.info(
        "PROBE_VENDOR_IDENTITY version=%s(%s) describe=%s head=%s dir_source=%s "
        "matches_expected_pin=%s entry_built=%s",
        ident.observed_version, ident.observed_version_source, ident.describe,
        (ident.head_commit or "")[:12], ident.vendor_dir_source,
        ident.matches_expected_pin, ident.entry_built,
    )
    if not ident.entry_built:
        pytest.skip("vendored Pi RPC entry not built — run scripts/build-vendor-pi.sh")


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    """Boot the reduced real stack once: LLM stub, ingest, DB + admin, backend, frontend."""
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(message)s")
    if shutil.which("node") is None:
        pytest.skip("needs node")

    # The scripted stub, turn scripts and synthetic-geodata seeders live inside
    # the stub-journey DRIVER source (that test runs it as `python -c`).
    # Load those definitions into a private namespace; its main() is not run.
    import tests.integration.test_pi_stub_llm_journeys as stub_journeys

    driver_ns = {"__name__": "j2_stub_journey_definitions"}
    saved_argv = sys.argv
    sys.argv = ["stub-journey-driver", str(REPO_ROOT), "<not-used>"]
    try:
        exec(  # noqa: S102 — the repository's own test driver source
            compile(stub_journeys._DRIVER_SOURCE, "stub-journey-driver", "exec"), driver_ns
        )
    finally:
        sys.argv = saved_argv

    work = tmp_path_factory.mktemp("j2_integrated_browser")
    screenshots = Path(os.environ.get("J2_PROBE_ARTIFACTS_DIR") or (work / "screenshots"))
    screenshots.mkdir(parents=True, exist_ok=True)
    # Readings (vendor identity, per-turn tool results, map status) are part of
    # the evidence: pytest captures stdout of passing tests, so also persist
    # every log line next to the screenshots.
    readings = logging.FileHandler(screenshots / "readings.log", mode="w", encoding="utf-8")
    readings.setFormatter(logging.Formatter("%(message)s"))
    _LOG.addHandler(readings)
    _LOG.setLevel(logging.INFO)
    try:
        _LOG.info("PROBE_ARTIFACTS dir=%s", work)
        _log_vendor_identity()  # after the handler: the pin under test is evidence too
    except BaseException:
        _LOG.removeHandler(readings)
        readings.close()
        raise

    geo_root = work / "local_geodata"
    driver_ns["_seed_synthetic_poi_zip"](geo_root / "POI")
    driver_ns["_seed_synthetic_admin_shp"](geo_root)

    stub_js = work / "journey_stub.mjs"
    stub_js.write_text(driver_ns["STUB_JS"], encoding="utf-8")
    script_path = work / "journey_script.json"
    turn_scripts = dict(driver_ns["TURN_SCRIPTS"])
    for original, alias in (("成都小学分布", "成都小学分布（图例）"),
                            ("把刚才查询的学校做成专题图", "把刚才查询的学校做成专题图（图例）")):
        turn_scripts[alias] = turn_scripts[original]
    script_path.write_text(json.dumps(turn_scripts, ensure_ascii=False), encoding="utf-8")
    stub_err_path = work / "stub_err.log"
    with open(stub_err_path, "w") as stub_err:
        stub = subprocess.Popen(
            ["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=stub_err,
            env={**os.environ, "JOURNEY_SCRIPT": str(script_path),
                 "JOURNEY_REC": str(work / "stub_rec.jsonl")},
        )
    children: list[subprocess.Popen] = []
    journey_file = FRONTEND / "e2e" / "journeys" / JOURNEY_NAME
    try:
        stub_port = None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and stub_port is None:
            m = re.search(r"STUB_READY (\d+)", stub_err_path.read_text())
            if m:
                stub_port = int(m.group(1))
            time.sleep(0.1)
        assert stub_port, "scripted LLM stub did not announce readiness"

        api_port = _free_port()
        web_port = _free_port()
        admin_user, admin_pass = "j2admin", "j2-browser-pass-1"
        backend_env = {
            **{k: v for k, v in os.environ.items() if k != "REDIS_URL"},
            "DATABASE_URL": f"sqlite:///{work / 'browser.db'}",
            "USE_REDIS": "false",
            "PI_AUTOSTART": "true",
            "LLM_BASE_URL": f"http://127.0.0.1:{stub_port}/v1",
            "LLM_API_KEY": "stub-journey-key",
            "LLM_MODEL": "stub-model",
            "LOCAL_GEODATA_DIR": str(geo_root),
            "WEBGIS_API_BASE": f"http://127.0.0.1:{api_port}",
            "API_PORT": str(api_port),
            "CORS_ORIGINS": json.dumps([
                f"http://127.0.0.1:{web_port}", f"http://localhost:{web_port}",
            ]),
        }
        # Same real ingest the stub-journey driver runs in-process after boot
        # (GCJ->WGS + GPKG); the backend is a separate process here.
        ingest = subprocess.run(
            [sys.executable, "-c", _INGEST_CHILD],
            cwd=REPO_ROOT, env=backend_env, capture_output=True, text=True, timeout=300,
        )
        _LOG.info("PROBE_POI_INGEST rc=%s out=%s", ingest.returncode, ingest.stdout.strip()[:300])
        assert ingest.returncode == 0, f"synthetic POI ingest failed: {ingest.stderr[-600:]}"
        for args, stdin in (
            ([sys.executable, "-m", "alembic", "upgrade", "head"], None),
            ([sys.executable, "manage.py", "create-admin", admin_user,
              f"{admin_user}@example.com", "--password-stdin"], admin_pass),
        ):
            subprocess.run(args, cwd=REPO_ROOT, env=backend_env, check=True,
                           input=stdin, text=True, capture_output=True, timeout=300)
        backend = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(api_port), "--log-level", "warning"],
            cwd=REPO_ROOT, env=backend_env,
            stdout=(work / "backend.log").open("w"), stderr=subprocess.STDOUT)
        children.append(backend)
        frontend = subprocess.Popen(
            ["./node_modules/.bin/next", "dev", "--webpack", "-p", str(web_port), "-H", "127.0.0.1"],
            cwd=FRONTEND,
            env={**os.environ, "NEXT_TELEMETRY_DISABLED": "1",
                 "NEXT_PUBLIC_API_URL": f"http://127.0.0.1:{api_port}"},
            stdout=(work / "frontend.log").open("w"), stderr=subprocess.STDOUT)
        children.append(frontend)
        backend_ready = _wait_http(f"http://127.0.0.1:{api_port}/api/v1/health", 120)
        assert backend_ready, f"backend not ready; tail: {(work / 'backend.log').read_text()[-1500:]}"
        assert _wait_http(f"http://127.0.0.1:{web_port}/", 180), "frontend dev server not ready"

        assert not journey_file.exists(), f"stale temp journey present: {journey_file}"
        journey_file.write_text(JOURNEY_SRC, encoding="utf-8")
        yield {
            "work": work,
            "pw_env": {
                **os.environ,
                "E2E_MODE": "real",
                "E2E_API_URL": f"http://127.0.0.1:{api_port}",
                "E2E_BASE_URL": f"http://127.0.0.1:{web_port}",
                "E2E_USER": admin_user, "E2E_PASS": admin_pass,
                "PLAYWRIGHT_BASE_URL": f"http://127.0.0.1:{web_port}",
                "PROBE_SCREENSHOT_DIR": str(screenshots),
                "CI": "1",
            },
        }
    finally:
        journey_file.unlink(missing_ok=True)  # temporary, never committed
        for child in reversed(children):
            _terminate(child)
        _terminate(stub)
        _LOG.removeHandler(readings)
        readings.close()


def _run_journey(stack: dict, grep: str) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["./node_modules/.bin/playwright", "test", f"e2e/journeys/{JOURNEY_NAME}",
         "--grep", grep, "--reporter=list", "--workers=1", "--timeout=180000"],
        cwd=FRONTEND, env=stack["pw_env"], capture_output=True, text=True, timeout=900)
    for line in proc.stdout.splitlines():
        if line.startswith(("PROBE_", "  ✓", "  ✘", "  -")):
            _LOG.info(line[:900])
    return proc


def test_j2_integrated_proven_scope(stack):
    """Native discovery -> real GIS tools -> MapSpec -> result layers + product shell."""
    proc = _run_journey(stack, "proven scope")
    assert proc.returncode == 0, f"playwright rc={proc.returncode}\n{proc.stdout[-2500:]}"
    assert "1 passed" in proc.stdout, proc.stdout[-2000:]


def test_j2_integrated_legend_gap(stack):
    """Fails by design until the scripted flow reaches the thematic render.

    Only a failure AT the legend assertion counts as the expected failure: if
    the run fails earlier (tool step error, revision, ...) that is a real
    failure and must stay red; if the legend renders, the gap is closed and
    this expectation must be removed.
    """
    proc = _run_journey(stack, "legend gap")
    assert "PROBE_LEGEND_COUNTS=" in proc.stdout, (
        "legend-gap run failed before reaching the legend assertion\n"
        f"{proc.stdout[-2500:]}"
    )
    if proc.returncode == 0:
        pytest.fail("legend rendered — the J2 gap is closed; drop this expected failure")
    pytest.xfail(
        "J2 gap (identical on v1.6.1 and v1.7.0): the scripted flow stops at "
        "product assembly, so no legend / thematic render is reached. Not a "
        "vendored-Pi concern; handed to the cartography acceptance line."
    )
