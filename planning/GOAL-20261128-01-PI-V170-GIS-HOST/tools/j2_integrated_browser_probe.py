"""One-off INTEGRATED J2 browser probe (not committed): real Chromium -> next dev
-> production uvicorn -> real vendored Pi -> scripted LLM stub (native tool
calls) -> real webgis_map_intent / query_local_poi / webgis_map_product dispatch
-> MapSpec -> layer + legend visible in the browser.

Reuses in-repo pieces only: the stub-journeys scripted LLM + synthetic local
geodata fixtures, the g37 driver's reduced stack assembly (sqlite +
USE_REDIS=false + next dev), and the j15 helpers. The temporary Playwright
journey file is written into frontend/e2e/journeys (untracked) and removed in
``finally``.

Scope (measured, identical on v1.6.1 and v1.7.0): the two scripted turns drive
webgis_map_intent -> query_local_poi -> webgis_map_product through real Pi;
the browser flies to Chengdu, lists the two result layers, renders the points
and shows the product shell (title / scale / north arrow / design candidates).
The script stops at product assembly (design scheme awaiting user choice), so
NO legend / thematic render is reached — the legend assertion below is
expected to FAIL at that stage on both pins; it is kept so the gap stays
visible rather than silently passing.

Usage (from the worktree root; needs frontend deps + Playwright chromium +
built vendor):

    GIS_MANIFEST_STRICT=0 .venv/bin/python -m pytest <this file> -q -s \
        --no-cov -p no:cacheprovider --rootdir=. -c /dev/null

``GIS_MANIFEST_STRICT=0`` only bypasses the integrated-master boot blocker
(unrelated tools with dangling capability ids).
"""
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path("/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128")
FRONTEND = REPO_ROOT / "frontend"

JOURNEY_NAME = "zztmpj2chengdu.probe.journey.ts"
_LOG = logging.getLogger("j2_integrated_browser_probe")
JOURNEY_SRC = r"""
import { test, expect } from 'playwright/test';
import type { Page, Response } from 'playwright/test';
import { loginViaApi, sendChat, awaitShellReady } from '../helpers/bootstrap';
import { expectMapReady } from '../helpers/assertions';
import { API_ORIGIN } from '../helpers/mode';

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

test('J2 probe: 成都小学分布 -> 专题图 -> 浏览器显示', async ({ page }) => {
  const token = await loginViaApi(page);
  await page.goto('/');
  await awaitShellReady(page);

  const first = streamDone(page);
  await sendChat(page, '成都小学分布');
  const body1 = await (await first).text();
  const sid = body1.match(/"session_id"\s*:\s*"([^"]+)"/)?.[1] ?? null;
  expect(sid).toBeTruthy();

  const second = streamDone(page);
  await sendChat(page, '把刚才查询的学校做成专题图');
  const body2 = await (await second).text();

  const blocks = (body: string, name: string) => body.split('\n\n')
    .filter((b) => b.startsWith('event: ' + name)).map((b) => b.slice(0, 600));
  const toolOf = (b: string) => (b.match(/"tool":\s*"([a-z_]+)"/) || [null, null])[1];
  console.log('PROBE_SSE1_EVENT_TYPES=' + JSON.stringify([...body1.matchAll(/^event:\s*(\S+)/gm)].map((m) => m[1])));
  console.log('PROBE_SSE2_EVENT_TYPES=' + JSON.stringify([...body2.matchAll(/^event:\s*(\S+)/gm)].map((m) => m[1])));
  console.log('PROBE_STEP_RESULTS=' + JSON.stringify([...blocks(body1, 'step_result'), ...blocks(body2, 'step_result')].map(toolOf)));
  console.log('PROBE_STEP_ERRORS=' + JSON.stringify([...blocks(body1, 'step_error'), ...blocks(body2, 'step_error')].map(toolOf)));
  expect(blocks(body1, 'step_error')).toEqual([]);
  expect(blocks(body2, 'step_error')).toEqual([]);

  // MapSpec revision: sample after a fixed settle (mutations land asynchronously).
  const samples: number[] = [];
  for (const waitMs of [0, 2000, 3000]) {
    if (waitMs) await page.waitForTimeout(waitMs);
    samples.push(await workbenchRevision(page, sid as string, token));
  }
  console.log('PROBE_REVISION_SAMPLES=' + JSON.stringify(samples));

  await expectMapReady(page);
  await page.locator('[role="tab"][aria-label*="图层"]').first().click();
  const layerBoxes = page.getByRole('checkbox');
  await expect(layerBoxes.first()).toBeVisible({ timeout: 20_000 });
  const layerNames = await layerBoxes.evaluateAll((els) => els.map((el) => {
    const e = el as HTMLElement;
    return e.getAttribute('aria-label') ?? e.closest('label')?.innerText?.slice(0, 80)
      ?? e.parentElement?.innerText?.slice(0, 80) ?? '';
  }));
  console.log('PROBE_LAYER_NAMES=' + JSON.stringify(layerNames));
  expect(layerNames.length).toBeGreaterThan(0);

  // Legend visible (j15 twin helper semantics, inlined).
  const chrome = page.locator('[data-testid="spec-chrome-legend"], [data-testid="spec-chrome-bivariate-legend"]');
  const thematic = page.locator('[data-testid="legend-unit"], [data-testid="cat-swatch"]');
  const named = page.getByRole('img', { name: /图例|legend/i });
  await expect.poll(async () => (await chrome.count()) + (await thematic.count()) + (await named.count()), { timeout: 20_000 }).toBeGreaterThan(0);
  console.log('PROBE_LEGEND_COUNTS=' + JSON.stringify([await chrome.count(), await thematic.count(), await named.count()]));
  console.log('PROBE_MAP_TITLE_COUNT=' + (await page.getByText('成都小学分布', { exact: true }).count()));

  await page.screenshot({ path: process.env.PROBE_SCREENSHOT ?? '/tmp/j2-probe.png', fullPage: false });
  expect(samples[samples.length - 1]).toBeGreaterThan(0);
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
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return False


def test_j2_integrated_browser(tmp_path):
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(message)s")
    from app.services.chat.pi_compat import pi_vendor_identity

    assert pi_vendor_identity().entry_built, "vendored Pi RPC entry not built"
    # The scripted stub, turn scripts and synthetic-geodata seeders live inside
    # the stub-journey DRIVER source (it runs as `python -c` in that test).
    # Load those definitions into a private namespace; its main() is not run.
    import tests.integration.test_pi_stub_llm_journeys as stub_journeys

    driver_ns = {"__name__": "j2_stub_journey_definitions"}
    saved_argv = sys.argv
    sys.argv = ["stub-journey-driver", str(REPO_ROOT), str(tmp_path / "unused_verdict.json")]
    try:
        exec(  # noqa: S102 — the repository's own test driver source
            compile(stub_journeys._DRIVER_SOURCE, "stub-journey-driver", "exec"), driver_ns
        )
    finally:
        sys.argv = saved_argv
    STUB_JS = driver_ns["STUB_JS"]
    TURN_SCRIPTS = driver_ns["TURN_SCRIPTS"]
    _seed_synthetic_admin_shp = driver_ns["_seed_synthetic_admin_shp"]
    _seed_synthetic_poi_zip = driver_ns["_seed_synthetic_poi_zip"]

    work = tmp_path
    geo_root = work / "local_geodata"
    _seed_synthetic_poi_zip(geo_root / "POI")
    _seed_synthetic_admin_shp(geo_root)

    stub_js = work / "journey_stub.mjs"
    stub_js.write_text(STUB_JS, encoding="utf-8")
    script_path = work / "journey_script.json"
    script_path.write_text(json.dumps(TURN_SCRIPTS, ensure_ascii=False), encoding="utf-8")
    stub_err = open(work / "stub_err.log", "w")  # noqa: SIM115 — closed in finally
    stub = subprocess.Popen(
        ["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=stub_err,
        env={**os.environ, "JOURNEY_SCRIPT": str(script_path),
             "JOURNEY_REC": str(work / "stub_rec.jsonl")},
    )
    stub_port = None
    journey_file = FRONTEND / "e2e" / "journeys" / JOURNEY_NAME
    assert not journey_file.exists()
    journey_file.write_text(JOURNEY_SRC, encoding="utf-8")
    children = []
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and stub_port is None:
            m = re.search(r"STUB_READY (\d+)", (work / "stub_err.log").read_text())
            if m:
                stub_port = int(m.group(1))
            time.sleep(0.1)
        assert stub_port, "scripted LLM stub did not announce readiness"

        db_path = work / "browser.db"
        api_port = _free_port()
        web_port = _free_port()
        admin_user, admin_pass = "j2admin", "j2-browser-pass-1"
        backend_env = {
            **{k: v for k, v in os.environ.items() if k != "REDIS_URL"},
            "DATABASE_URL": f"sqlite:///{db_path}",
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
        # (GCJ->WGS + GPKG); here the backend is a separate process, so run it
        # once with the backend's environment before the chat turns.
        ingest = subprocess.run(
            [sys.executable, "-c",
             "from app.services.local_poi import ingest_gd_poi; "
             "import json; _LOG.info(json.dumps(ingest_gd_poi(force=True), default=str)[:400])"],
            cwd=REPO_ROOT, env=backend_env, capture_output=True, text=True, timeout=300)
        _LOG.info(f"PROBE_POI_INGEST rc={ingest.returncode} out={ingest.stdout[-400:]!r} err={ingest.stderr[-500:]!r}")
        assert ingest.returncode == 0, "synthetic POI ingest failed"
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                       cwd=REPO_ROOT, env=backend_env, check=True, capture_output=True, timeout=300)
        subprocess.run([sys.executable, "manage.py", "create-admin", admin_user,
                        f"{admin_user}@example.com", "--password-stdin"],
                       cwd=REPO_ROOT, env=backend_env, check=True,
                       input=admin_pass, text=True, capture_output=True, timeout=120)
        backend = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(api_port), "--log-level", "warning"],
            cwd=REPO_ROOT, env=backend_env,
            stdout=open(work / "backend.log", "w"), stderr=subprocess.STDOUT)
        children.append(backend)
        frontend = subprocess.Popen(
            ["./node_modules/.bin/next", "dev", "--webpack", "-p", str(web_port), "-H", "127.0.0.1"],
            cwd=FRONTEND,
            env={**os.environ, "NEXT_TELEMETRY_DISABLED": "1",
                 "NEXT_PUBLIC_API_URL": f"http://127.0.0.1:{api_port}"},
            stdout=open(work / "frontend.log", "w"), stderr=subprocess.STDOUT)
        children.append(frontend)
        assert _wait_http(f"http://127.0.0.1:{api_port}/api/v1/health", 120), (
            f"backend not ready; tail: {(work / 'backend.log').read_text()[-1500:]}")
        assert _wait_http(f"http://127.0.0.1:{web_port}/", 180), "frontend dev server not ready"
        pw_env = {
            **os.environ,
            "E2E_MODE": "real",
            "E2E_API_URL": f"http://127.0.0.1:{api_port}",
            "E2E_BASE_URL": f"http://127.0.0.1:{web_port}",
            "E2E_USER": admin_user, "E2E_PASS": admin_pass,
            "PLAYWRIGHT_BASE_URL": f"http://127.0.0.1:{web_port}",
            "PROBE_SCREENSHOT": str(work / "j2-browser.png"),
            "CI": "1",
        }
        proc = subprocess.run(
            ["./node_modules/.bin/playwright", "test", f"e2e/journeys/{JOURNEY_NAME}",
             "--reporter=list", "--workers=1", "--timeout=180000"],
            cwd=FRONTEND, env=pw_env, capture_output=True, text=True, timeout=900)
        (work / "playwright.log").write_text(
            proc.stdout + "\n---- stderr ----\n" + proc.stderr, encoding="utf-8")
        _LOG.info("\n==== PLAYWRIGHT STDOUT (tail) ====")
        _LOG.info(proc.stdout[-3000:])
        _LOG.info("==== STUB REC (tool names per model request) ====")
        rec = work / "stub_rec.jsonl"
        if rec.exists():
            for line in rec.read_text(encoding="utf-8").splitlines()[:12]:
                _LOG.info(line[:400])
        _LOG.info("==== BACKEND LOG (turn evidence) ====")
        blog = (work / "backend.log").read_text(errors="replace")
        for pat in (r"dispatch cache miss[^;]*", r"tool_calls=\d+/open=\d+ ok=\d+ fail=\d+ caps=\d+",
                    r'"outcome":"[a-z_]+","failure_class":[a-z"]+', r"\[PiBridge\] stream_prompt[^\n]{0,120}",
                    r"map_product[^\n]{0,160}", r"finaliz[^\n]{0,160}"):
            hits = sorted(set(re.findall(pat, blog)))
            _LOG.info("%s -> %s", pat, hits[:6])
        assert proc.returncode == 0, f"playwright rc={proc.returncode}; log: {work / 'playwright.log'}"
        assert "1 passed" in proc.stdout, proc.stdout[-2000:]
    finally:
        for child in children:
            child.terminate()
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
        stub.terminate()
        try:
            stub.wait(timeout=8)
        except subprocess.TimeoutExpired:
            stub.kill()
        stub_err.close()
        journey_file.unlink(missing_ok=True)  # temporary, never committed
