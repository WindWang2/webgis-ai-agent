/**
 * Journey 61 — real MapLibre comparison UI stress (GOAL-20261201-06 WP11).
 *
 * MOCK LANE, explicitly: product APIs/SSE are deterministic fixtures; the app
 * shell, controls, React state, MapLibre instances and WebGL canvases are real.
 * No production store/component is imported or poked by this journey.
 *
 * Entry is the existing layers compare picker (not a synthetic button). The
 * stress leg performs 32 complete open/close cycles, plus swap, all sync locks,
 * swipe keyboard/pointer, side-by-side, camera input, resize and a bounded
 * post-input quiescence check. A second leg covers dark/light and 390px layout.
 */
import { test, expect, type Page } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { sse } from '../fixtures/sse';
import { MODE } from '../helpers/mode';
import {
  installComparisonProbe,
  measureComparison,
  buildStressReport,
  type ComparisonCycleTiming,
  type ComparisonSnapshot,
  type ComparisonStressReport,
} from '../helpers/comparison-stress';

const SESSION_ID = 's-j61';
const REVISION = 7;
const CYCLES = 32;

const mapspec = {
  version: '2',
  sources: {
    'src-schools': {
      type: 'geojson',
      inlineData: {
        type: 'FeatureCollection',
        features: [
          { type: 'Feature', properties: { name: '甲小' }, geometry: { type: 'Point', coordinates: [104.06, 30.66] } },
          { type: 'Feature', properties: { name: '乙小' }, geometry: { type: 'Point', coordinates: [104.09, 30.69] } },
        ],
      },
    },
    'src-hospitals': {
      type: 'geojson',
      inlineData: {
        type: 'FeatureCollection',
        features: [
          { type: 'Feature', properties: { name: '市一院' }, geometry: { type: 'Point', coordinates: [104.07, 30.67] } },
          { type: 'Feature', properties: { name: '市二院' }, geometry: { type: 'Point', coordinates: [104.1, 30.7] } },
        ],
      },
    },
  },
  layers: [
    { id: 'schools', name: '学校点位', source: 'src-schools', type: 'circle', visible: true,
      paint: { 'circle-radius': 7, 'circle-color': '#2563eb' } },
    { id: 'hospitals', name: '医院点位', source: 'src-hospitals', type: 'circle', visible: true,
      paint: { 'circle-radius': 7, 'circle-color': '#dc2626' } },
  ],
  view: { center: [104.075, 30.68], zoom: 11, framed: true },
};

function comparisonTurn(): string {
  return [
    sse('session', { session_id: SESSION_ID }),
    sse('task_start', { task_id: 't-j61', session_id: SESSION_ID }),
    sse('token', { content: '已加载学校与医院点位，可在图层面板选择对比显示。' }),
    sse('step_result', {
      task_id: 't-j61', step_id: 'sr-j61', tool: 'webgis_map_product',
      mutation_revision: REVISION, mapspec,
      result: { success: true, status: 'ok', mapspec, mutation_revision: REVISION },
    }),
    sse('task_complete', { task_id: 't-j61', mutation_revision: REVISION, mapspec }),
    'data: [DONE]\n\n',
  ].join('');
}

interface MockCounters {
  sceneReads: number;
  sceneSyncs: number;
  sceneCloses: number;
  sceneBodies: Array<Record<string, unknown>>;
}

/**
 * 确定性静息窗（ADR-0146：旅程自有确定性等待）：scene-sync 计数跨连续
 * 探测（间隔 500ms）不再增长才算收敛，替代原 600/800/700ms 固定盲等
 * ——收敛即等待、有界超时（15s）暴露真实未收敛，而不是撞运气。
 */
async function expectSceneSyncsSettled(counters: MockCounters): Promise<number> {
  let last = -1;
  let stableProbes = 0;
  await expect.poll(async () => {
    const now = counters.sceneSyncs;
    stableProbes = now === last ? stableProbes + 1 : 0;
    last = now;
    return stableProbes;
  }, { timeout: 15_000, intervals: [500] }).toBeGreaterThanOrEqual(2);
  return last;
}

async function seedComparison(page: Page): Promise<MockCounters> {
  const world = defaultWorld();
  world.sessionDetail.session_id = SESSION_ID;
  world.chatScript.push(comparisonTurn());
  const mapState = world.mapState.map_state as unknown as Record<string, unknown>;
  mapState.mapspec = mapspec;
  mapState._cartographic_mutation_revision = REVISION;
  mapState._current_cartographic_fingerprint = 'j61-mock-fingerprint';
  await bootstrapMock(page, world);
  await page.route('**/api/v1/chat/sessions/*/workbench/state**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ session_id: SESSION_ID, revision: REVISION }),
  }));

  // Explicitly labeled mock scene API: contract-shaped responses, no backend.
  const counters: MockCounters = { sceneReads: 0, sceneSyncs: 0, sceneCloses: 0, sceneBodies: [] };
  await page.route(/\/api\/v1\/chat\/sessions\/[^/]+\/map-comparison\/scenes(\?|$)/, (route) => {
    counters.sceneReads += 1;
    return route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ schema_version: 'map_comparison.scene.v1', scenes: [] }),
    });
  });
  await page.route(/\/api\/v1\/chat\/sessions\/[^/]+\/map-comparison\/scene(\?|$)/, async (route) => {
    const request = route.request();
    if (request.method() === 'DELETE') {
      counters.sceneCloses += 1;
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ schema_version: 'map_comparison.scene.v1', closed: true }),
      });
      return;
    }
    const body = request.postDataJSON() as Record<string, unknown>;
    counters.sceneSyncs += 1;
    counters.sceneBodies.push(body);
    await route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({
        schema_version: 'map_comparison.scene.v1',
        scene: {
          scene_id: 'mock-scene-j61', version: counters.sceneSyncs,
          ...body, origin: 'user',
        },
        verifications: [],
      }),
    });
  });

  await installComparisonProbe(page);
  await page.goto('/');
  await awaitShellReady(page);
  const stream = page.waitForResponse((response) =>
    /\/api\/v1\/chat\/stream$/.test(new URL(response.url()).pathname));
  await sendChat(page, '加载学校和医院点位');
  expect((await stream).status()).toBe(200);
  await expectLayerRow(page, '学校点位');
  await expectLayerRow(page, '医院点位');
  await expect(page.locator('canvas.maplibregl-canvas').first()).toBeVisible({ timeout: 30_000 });
  return counters;
}

async function expectLayerRow(page: Page, name: string): Promise<void> {
  const tab = page.locator('[role="tab"][aria-label*="图层"]').first();
  if ((await tab.getAttribute('aria-selected')) !== 'true') await tab.click();
  await expect(page.getByRole('checkbox', { name: `选择 ${name}` })).toBeVisible({ timeout: 20_000 });
}

async function ensureLayersTab(page: Page): Promise<void> {
  const tab = page.locator('[role="tab"][aria-label*="图层"]').first();
  await expect(tab).toBeVisible();
  if ((await tab.getAttribute('aria-selected')) !== 'true') await tab.click();
}

async function enterViaPicker(page: Page): Promise<void> {
  await ensureLayersTab(page);
  const more = page.getByTestId('layer-more-schools');
  if (!(await more.isVisible())) {
    await page.getByRole('button', { name: '更多操作 学校点位', exact: true }).click();
  }
  await expect(more).toBeVisible();
  const picker = page.getByRole('combobox', { name: '对比显示 学校点位', exact: true });
  await expect(picker).toBeEnabled();
  await picker.selectOption('hospitals');  await expect(page.getByTestId('comparison-overlay')).toBeVisible();
}

async function expectTwoRealMaps(page: Page): Promise<void> {
  await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(2, { timeout: 30_000 });
  await expect(page.getByTestId('comparison-secondary-map').locator('canvas.maplibregl-canvas'))
    .toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId('comparison-pane-status-right')).toHaveAttribute('data-status', 'ready', {
    timeout: 30_000,
  });
  await expect.poll(() => page.evaluate(() => {
    const canvases = Array.from(document.querySelectorAll('canvas.maplibregl-canvas'));
    return canvases.filter((node) => {
      const canvas = node as HTMLCanvasElement;
      const gl = canvas.getContext('webgl2') ?? canvas.getContext('webgl');
      return !!gl && !gl.isContextLost() && canvas.width > 0 && canvas.height > 0;
    }).length;
  }), { timeout: 20_000 }).toBe(2);
}

async function closeComparison(page: Page): Promise<void> {
  await page.getByRole('button', { name: '退出对比', exact: true }).click();
  await expect(page.getByTestId('comparison-overlay')).toBeHidden({ timeout: 20_000 });
  await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(1, { timeout: 20_000 });
}

async function assertAccessibleControls(page: Page): Promise<void> {
  await expect(page.getByRole('button', { name: '滑动', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('button', { name: '双面板', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('button', { name: '交换左右', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '对齐视图', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '定位到共同范围', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '退出对比', exact: true })).toBeVisible();
  for (const name of ['平移', '缩放', '旋转', '倾角', '时相']) {
    await expect(page.getByRole('button', { name: `视图联动 · ${name}`, exact: true })).toBeVisible();
  }
  const slider = page.getByRole('slider', { name: /对比分割线/ });
  await expect(slider).toHaveAttribute('aria-valuemin', '0');
  await expect(slider).toHaveAttribute('aria-valuemax', '1');
  await expect(slider).toHaveAttribute('aria-orientation', 'horizontal');
}

async function applyTheme(page: Page, theme: '暗色' | '亮色'): Promise<void> {
  await page.locator('button[aria-label="UI 调整"]').first().click();
  const radio = page.locator('[role="radiogroup"][aria-label="主题"] button[role="radio"]')
    .filter({ hasText: theme });
  await expect(radio).toBeVisible();
  await radio.click();
  await expect.poll(() => page.evaluate(() => document.documentElement.classList.contains('dark')))
    .toBe(theme === '暗色');
  await page.locator('[role="dialog"]').getByRole('button', { name: '关闭', exact: true }).click();
}

function recordMeasurements(report: ComparisonStressReport, counters: MockCounters): void {
  // Machine-readable stdout is the evidence artifact; no planning files are written.
  console.log(`J61_MOCK_MEASUREMENTS ${JSON.stringify({
    report,
    counters: {
      sceneReads: counters.sceneReads,
      sceneSyncs: counters.sceneSyncs,
      sceneCloses: counters.sceneCloses,
    },
    notes: {
      mode: 'mock APIs + real browser/MapLibre/WebGL',
      listenerMetric: 'live DOM EventTarget listeners only; private MapLibre Evented listeners not observable',
      cameraMetric: 'bounded resource/scene-request quiescence after real keyboard camera input; no private move counter',
    },
  })}`);
}

test.describe('journey-61 real MapLibre comparison (MOCK API lane)', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant: product APIs are explicitly stubbed');

  test('mock：真实双画布交互 + 32 次开关压力 + 有界资源/请求', async ({ page }) => {
    test.setTimeout(240_000);
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    const counters = await seedComparison(page);
    await enterViaPicker(page);
    await expectTwoRealMaps(page);
    await assertAccessibleControls(page);

    const controls = page.getByTestId('comparison-controls');
    await expect(controls).toContainText('学校点位');
    await expect(controls).toContainText('医院点位');
    const beforeSwap = await controls.textContent();
    await page.getByRole('button', { name: '交换左右', exact: true }).click();
    await expect.poll(() => controls.textContent()).not.toBe(beforeSwap);
    await expect(page.getByTestId('comparison-pane-status-right')).toHaveAttribute('data-status', 'ready');

    // All five locks are real aria-pressed state toggles, restored afterwards.
    for (const key of ['pan', 'zoom', 'bearing', 'pitch', 'time']) {
      const toggle = page.getByTestId(`comparison-sync-${key}`);
      const original = await toggle.getAttribute('aria-pressed');
      await toggle.click();
      await expect(toggle).toHaveAttribute('aria-pressed', original === 'true' ? 'false' : 'true');
      await toggle.click();
      await expect(toggle).toHaveAttribute('aria-pressed', original!);
    }

    const slider = page.getByRole('slider', { name: /对比分割线/ });
    await slider.focus();
    await slider.press('ArrowRight');
    await expect(slider).toHaveAttribute('aria-valuenow', '0.52');
    await slider.press('Home');
    await expect(slider).toHaveAttribute('aria-valuenow', '0');
    await slider.press('End');
    await expect(slider).toHaveAttribute('aria-valuenow', '1');
    // End/Home place the handle centered on a viewport edge; use the visible
    // inner half of the handle at Home for the real pointer-drag path.
    await slider.press('Home');
    await expect(slider).toHaveAttribute('aria-valuenow', '0');
    const sliderBox = await slider.boundingBox();
    const overlayBox = await page.getByTestId('comparison-overlay').boundingBox();
    expect(sliderBox).not.toBeNull();
    expect(overlayBox).not.toBeNull();
    await page.mouse.move(sliderBox!.x + sliderBox!.width - 2, sliderBox!.y + sliderBox!.height / 2);
    await page.mouse.down();
    await page.mouse.move(overlayBox!.x + overlayBox!.width * 0.4, sliderBox!.y + sliderBox!.height / 2, { steps: 5 });
    await page.mouse.up();
    await expect.poll(async () => Number(await slider.getAttribute('aria-valuenow'))).toBeCloseTo(0.4, 1);

    await page.getByRole('button', { name: '双面板', exact: true }).click();
    await expect(page.getByRole('button', { name: '双面板', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(slider).toBeHidden();
    await expectTwoRealMaps(page);
    const primaryBox = await page.locator('canvas.maplibregl-canvas').first().boundingBox();
    const secondaryBox = await page.getByTestId('comparison-secondary-map').locator('canvas.maplibregl-canvas').boundingBox();
    expect(primaryBox).not.toBeNull();
    expect(secondaryBox).not.toBeNull();
    expect(secondaryBox!.x).toBeGreaterThan(primaryBox!.x + primaryBox!.width - 3);
    expect(Math.abs(primaryBox!.width - secondaryBox!.width)).toBeLessThan(4);

    // Real keyboard input into the primary MapLibre map. We cannot read its
    // private Evented move counter, so prove bounded scene requests/resources
    // across two quiescence windows instead of claiming a private event count.
    const mapApp = page.getByRole('application', { name: /地图画布/ });
    for (let i = 0; i < 6; i += 1) await mapApp.press(i % 2 === 0 ? 'ArrowRight' : 'ArrowUp');
    await expect.poll(() => counters.sceneSyncs, { timeout: 10_000 }).toBeGreaterThan(0);
    // 两个确定性静息窗（原 600ms/800ms 盲等）：连续探测无新增 scene-sync
    // 才算收敛，再取快照证明输入停止后有界。
    const settledApi = await expectSceneSyncsSettled(counters);
    const settledResources = await measureComparison(page, settledApi);
    await expectSceneSyncsSettled(counters);
    const later = await measureComparison(page, counters.sceneSyncs);
    expect(counters.sceneSyncs).toBe(settledApi);
    expect(later.resources - settledResources.resources).toBeLessThanOrEqual(8);

    await page.setViewportSize({ width: 1100, height: 760 });
    await expectTwoRealMaps(page);
    await page.getByRole('button', { name: '滑动', exact: true }).click();
    await expect(slider).toBeVisible();
    await closeComparison(page);

    // Warm up one-time shell/map and first-comparison initialization paths
    // before the steady-state baseline. The 32 measured cycles must return to
    // this closed-state resource budget, not pay first-ever setup again.
    for (let warmup = 0; warmup < 2; warmup += 1) {
      await enterViaPicker(page);
      await expectTwoRealMaps(page);
      await closeComparison(page);
    }
    const baseline = await measureComparison(page, counters.sceneSyncs);
    const timings: ComparisonCycleTiming[] = [];
    const openSnapshots: ComparisonSnapshot[] = [];
    const closedSnapshots: ComparisonSnapshot[] = [];
    let firstOpen: ComparisonSnapshot | undefined;
    let finalOpen: ComparisonSnapshot | undefined;
    let firstClosed: ComparisonSnapshot | undefined;

    for (let cycle = 1; cycle <= CYCLES; cycle += 1) {
      const started = performance.now();
      await enterViaPicker(page);
      const opened = performance.now();
      await expectTwoRealMaps(page);
      const snapshot = await measureComparison(page, counters.sceneSyncs);
      firstOpen ??= snapshot;
      finalOpen = snapshot;
      openSnapshots.push(snapshot);

      // Every fourth cycle repeats mode/swap/resize; all cycles close fully.
      if (cycle % 4 === 0) {
        await page.getByRole('button', { name: '双面板', exact: true }).click();
        await page.getByRole('button', { name: '交换左右', exact: true }).click();
        await page.setViewportSize({ width: cycle % 8 === 0 ? 980 : 1280, height: 760 });
        await expectTwoRealMaps(page);
        await page.getByRole('button', { name: '滑动', exact: true }).click();
      }
      const closeStarted = performance.now();
      await closeComparison(page);
      const closed = performance.now();
      const closedSnapshot = await measureComparison(page, counters.sceneSyncs);
      firstClosed ??= closedSnapshot;
      closedSnapshots.push(closedSnapshot);
      timings.push({
        cycle,
        openMs: opened - started,
        closeMs: closed - closeStarted,
        totalMs: closed - started,
      });
    }

    // 拆卸静息窗（原 700ms 盲等）：轮询直到 attached 监听回落到闭态预算
    // （baseline+2）内——确定性收敛；真实泄漏以 poll 超时暴露，不靠固定
    // 窗口撞运气。
    let afterClose: ComparisonSnapshot = baseline;
    await expect.poll(async () => {
      afterClose = await measureComparison(page, counters.sceneSyncs);
      return afterClose.attachedDomListeners;
    }, { timeout: 15_000, intervals: [250, 500, 1_000] })
      .toBeLessThanOrEqual(baseline.attachedDomListeners + 2);
    const report = buildStressReport({
      cycles: timings, baseline, firstOpen: firstOpen!, finalOpen: finalOpen!,
      afterClose, openSnapshots, closedSnapshots,
    });
    recordMeasurements(report, counters);
    console.log(`J61_CLOSED_LISTENER_SERIES ${JSON.stringify(closedSnapshots.map((snapshot) => snapshot.domListeners))}`);

    expect(CYCLES).toBeGreaterThanOrEqual(30);
    expect(counters.sceneCloses).toBeGreaterThanOrEqual(CYCLES);
    expect(pageErrors).toEqual([]);
    expect(report.maxOpen.canvases).toBe(2);
    expect(report.maxOpen.mapLibreCanvases).toBe(2);
    expect(report.maxOpen.comparisonOverlays).toBe(1);
    expect(report.maxClosed.canvases).toBe(1);
    expect(report.maxClosed.comparisonOverlays).toBe(0);
    expect(report.afterClose.lostDrawingContexts).toBe(0);
    expect(report.maxOpen.lostDrawingContexts).toBe(0);
    // Dependency residue is measured, not hidden: MapLibre's once-only
    // webglcontextcreationerror and React's non-delegated select:invalid stay
    // registered on detached nodes. Live attached listeners must return to the
    // baseline; cumulative third-party registrations have a separate log.
    expect(firstClosed).toBeDefined();
    expect(report.afterClose.attachedDomListeners).toBeLessThanOrEqual(report.baseline.attachedDomListeners + 2);
    expect(report.maxClosed.attachedDomListeners).toBeLessThanOrEqual(report.baseline.attachedDomListeners + 2);
    const closedListenerGrowth = report.afterClose.domListeners - firstClosed!.domListeners;
    expect(closedListenerGrowth).toBeLessThanOrEqual(CYCLES * 2);
    expect(report.afterClose.listenerKinds['select:invalid:bubble']).toBeLessThanOrEqual(
      firstClosed!.listenerKinds['select:invalid:bubble'] + CYCLES,
    );
    expect(report.afterClose.listenerKinds['canvas:webglcontextcreationerror:bubble']).toBeLessThanOrEqual(
      (firstClosed!.listenerKinds['canvas:webglcontextcreationerror:bubble'] ?? 0) + CYCLES,
    );
    const addedKinds = Object.keys(report.afterClose.listenerKinds)
      .filter((kind) => (report.afterClose.listenerKinds[kind] ?? 0) > (firstClosed!.listenerKinds[kind] ?? 0))
      .map((kind) => ({ kind, added: report.afterClose.listenerKinds[kind] - (firstClosed!.listenerKinds[kind] ?? 0) }));
    expect(addedKinds.every(({ kind }) =>
      kind === 'select:invalid:bubble' || kind === 'canvas:webglcontextcreationerror:bubble')).toBe(true);
    console.log(`J61_LISTENER_GROWTH ${JSON.stringify({
      closedListenerGrowth,
      attachedClosedDelta: report.afterClose.attachedDomListeners - report.baseline.attachedDomListeners,
      baselineToFinal: report.afterClose.domListeners - report.baseline.domListeners,
      addedKinds,
    })}`);
    expect(report.afterClose.domNodes).toBeLessThanOrEqual(report.baseline.domNodes + 20);
    expect(report.afterClose.apiRequests).toBeLessThanOrEqual(report.finalOpen.apiRequests);
    // A repeated sync loop would create unbounded PUTs across 32 cycles.
    expect(report.apiRequestDelta).toBeLessThanOrEqual(CYCLES * 3);
    expect(report.open.p95Ms).toBeLessThan(20_000);
    expect(report.close.p95Ms).toBeLessThan(20_000);
    expect(report.finalOpen.domNodes).toBeLessThan(report.baseline.domNodes + 1_500);
    expect(report.finalOpen.domListeners).toBeLessThan(report.baseline.domListeners + 300);
  });

  test('probe control：裸 canvas/select 生命周期不注册 invalid/context 监听', async ({ page }) => {
    await installComparisonProbe(page);
    await page.route('http://j61-control.test/', (route) => route.fulfill({
      status: 200, contentType: 'text/html', body: '<!doctype html><title>j61 probe control</title>',
    }));
    await page.goto('http://j61-control.test/');
    await page.evaluate(() => {
      for (let i = 0; i < 32; i += 1) {
        const canvas = document.createElement('canvas');
        const select = document.createElement('select');
        document.body.append(canvas, select);
        canvas.getContext('webgl2');
        canvas.remove();
        select.remove();
      }
    });
    const snapshot = await measureComparison(page, 0);
    expect(snapshot.canvases).toBe(0);
    expect(snapshot.domListeners).toBe(0);
    expect(snapshot.attachedDomListeners).toBe(0);
    expect(snapshot.listenerKinds['select:invalid:bubble'] ?? 0).toBe(0);
    expect(snapshot.listenerKinds['canvas:webglcontextcreationerror:bubble'] ?? 0).toBe(0);
    console.log(`J61_PROBE_CONTROL ${JSON.stringify(snapshot)}`);
  });

  test('mock：暗/浅主题 + 390px 窄屏仍可访问双图与控制条', async ({ page }) => {
    test.setTimeout(150_000);
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    const counters = await seedComparison(page);
    await enterViaPicker(page);
    await expectTwoRealMaps(page);

    for (const theme of ['暗色', '亮色'] as const) {
      await applyTheme(page, theme);
      await expectTwoRealMaps(page);
      await assertAccessibleControls(page);
    }

    await page.setViewportSize({ width: 390, height: 844 });
    await expectTwoRealMaps(page);
    // The selected layers rail degrades into a bottom sheet at this width;
    // dismiss that sheet before driving the comparison control strip.
    const layerSheet = page.getByRole('dialog', { name: '图层', exact: true });
    if (await layerSheet.isVisible()) {
      await layerSheet.getByRole('button', { name: '收起面板', exact: true }).click();
      await expect(layerSheet).toBeHidden();
    }
    const controlsBox = await page.getByTestId('comparison-controls').boundingBox();
    expect(controlsBox).not.toBeNull();
    expect(controlsBox!.width).toBeLessThanOrEqual(390);
    expect(controlsBox!.x).toBeGreaterThanOrEqual(0);
    await expect(page.getByTestId('comparison-controls')).toHaveCSS('overflow-x', 'auto');
    await expect(page.getByRole('button', { name: '退出对比', exact: true })).toBeVisible();

    // The horizontally scrollable control strip keeps off-screen controls
    // keyboard/pointer reachable rather than clipping them out of the DOM.
    await page.getByRole('button', { name: '交换左右', exact: true }).click();
    await expect(page.getByTestId('comparison-pane-status-right')).toHaveAttribute('data-status', 'ready');
    await page.getByRole('button', { name: '双面板', exact: true }).click();
    await expectTwoRealMaps(page);
    const secondary = await page.getByTestId('comparison-secondary-map').locator('canvas.maplibregl-canvas').boundingBox();
    expect(secondary!.width).toBeGreaterThan(100);
    expect(secondary!.height).toBeGreaterThan(100);
    const narrow = await measureComparison(page, counters.sceneSyncs);
    expect(narrow.documentWidth).toBeLessThanOrEqual(narrow.viewportWidth + 1);
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('comparison-overlay')).toBeHidden();
    await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(1);
    expect(pageErrors).toEqual([]);
    console.log(`J61_MOCK_NARROW_MEASUREMENTS ${JSON.stringify({ viewport: [390, 844], themeCycle: ['dark', 'light'], snapshot: narrow })}`);
  });
});
