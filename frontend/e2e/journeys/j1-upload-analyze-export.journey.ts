/**
 * Journey 1 — 上传→分析→出图→导出 (@smoke).
 *
 * The product's main path: get data in, ask for analysis in chat, see the
 * layer mount on the map, compose the map product, export a PNG that really
 * lands on disk.
 *
 * Upload leg (#1555 closed): the dataset-upload UI entry is real now —
 * DatasetManager's attach form (source_type=upload) drives a file picker →
 * lib/api/upload.ts uploadFile (POST /api/v1/upload multipart) → attach with
 * the returned session_ref. The journey drives that real UI path with
 * setInputFiles; there is no page.evaluate API call anywhere in this file
 * (API bypass is forbidden — #1555).
 */
import { test, expect } from 'playwright/test';
import type { Page } from 'playwright/test';
import { bootstrapMock, defaultWorld, loginViaApi, sendChat, awaitShellReady, openRailTab } from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import {
  expectMapReady,
  expectLayerListed,
  expectResultsArrived,
  expectExportLanded,
} from '../helpers/assertions';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

// 2026-12-08 两态口径（ADR-0333 WP6；v2 BASELINE 修复单落地）：上传腿的
// 可见性等待分档。环境依据：POST /api/v1/upload 的解析在 run_in_executor
// 的 geopandas 冷 import + 真实 IO 上（app/api/routes/upload.py 「常常需要
// 数秒」段），real 车道冷 runner + 全量旅程并发下 P99 超过 15s（nightly
// j1 22.3s 超时的 upload 腿；静态取证 c8b93d7b4 vs fdb208fb4 无 upload/
// dataset 链路代码变更 → 环境型，非回归）。mock 同路径 <1s。显式常量
// 而非 retries 掩盖（ADR-0146 retries=0 不动）。
const UPLOAD_DONE_TIMEOUT_MS = MODE === 'real' ? 45_000 : 15_000;

/**
 * 通过真实 UI 上传一个数据文件：项目面板 → 数据集 → 挂载表单（upload 档）。
 * 全程用户交互（rail tab / 按钮 / select / 文件选择器），不触碰任何 API。
 */
async function uploadViaProjectUi(page: Page): Promise<void> {
  await openRailTab(page, '项目');
  // A fresh real database has no selected project. Create the workspace by
  // the same UI path in both modes instead of relying on a mock-only seed.
  await page.getByRole('button', { name: '新建项目', exact: true }).click();
  await page.getByLabel('项目名称', { exact: true }).fill('J1 上传分析项目');
  await page.getByRole('button', { name: '创建项目', exact: true }).click();
  // On a repeated run an older project may already be selected. The form
  // closes only after creation succeeds and the new project is selected.
  await expect(page.getByLabel('项目名称', { exact: true })).toBeHidden();
  await expect(page.getByLabel('当前项目')).not.toHaveValue('');
  await page.getByRole('button', { name: '挂载数据集' }).first().click();
  // 来源类型 → upload 档（真实 select 交互，不用 store 注入）。
  await page.getByLabel('来源类型').selectOption('upload');
  // 真实文件选择器 → uploadFile（POST /api/v1/upload multipart）→ ref 就绪。
  await page
    .getByLabel('选择数据文件…')
    .setInputFiles({
      name: 'chengdu-schools.geojson',
      mimeType: 'application/geo+json',
      buffer: Buffer.from(JSON.stringify({
        type: 'FeatureCollection',
        features: Array.from({ length: 12 }, (_, i) => ({
          type: 'Feature',
          properties: { name: `school-${i}`, value: (i * 7) % 23 },
          geometry: { type: 'Point', coordinates: [104.04 + (i % 4) * 0.01, 30.65 + Math.floor(i / 4) * 0.01] },
        })),
      }), 'utf8'),
    });
  await expect(
    page.getByTestId('dataset-upload-done'),
  ).toBeVisible({ timeout: UPLOAD_DONE_TIMEOUT_MS });
  await page.getByRole('button', { name: '确认挂载' }).click();
  await expect(page.getByText(/已挂载数据集/)).toBeVisible({
    timeout: UPLOAD_DONE_TIMEOUT_MS,
  });
  // 回对话面板：后续 chat leg 的 composer 只在对话视图存在。
  await openRailTab(page, '对话');
}

test.describe('journey-1 分析出图导出 @smoke', () => {
  test('mock：UI 上传 + 对话分析 → 图层挂载 → 制图发布 → PNG 导出落盘', async ({ page }) => {
    test.skip(MODE !== 'mock', 'mock-mode variant');
    const world = defaultWorld();
    world.projects = [];
    world.pushChat(analysisTurn({ sessionId: 's-j1', taskId: 't-j1' }));
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    // ── 上传 leg：真实 UI（项目面板挂载表单）→ POST /upload + attach ────────
    await uploadViaProjectUi(page);
    expect(world.requests.some((r) => r.path === '/api/v1/projects' && r.method === 'POST')).toBe(true);
    expect(world.requests.some((r) => r.path === '/api/v1/upload' && r.method === 'POST')).toBe(true);
    expect(
      world.requests.some(
        (r) => /\/api\/v1\/projects\/[^/]+\/datasets$/.test(r.path) && r.method === 'POST',
      ),
    ).toBe(true);

    // ── 分析 leg：chat 指令 → SSE 回放 → 结果注册 ───────────────────────────
    await sendChat(page, '对上传的数据做热点分析');
    await expectResultsArrived(page);

    // ── 图层挂载：分析结果自动成层（大数据 ref 走 MVT 瓦片数据面）───────────
    await expectLayerListed(page, /热点|hotspot/i);
    await expectMapReady(page);
    // descriptor.feature_count(8421) > VECTOR_TILE_THRESHOLD(5000) → 生产 MVT
    // 路径启用：地图应真实请求 /layers/data/{ref}/tiles/{z}/{x}/{y}.mvt。
    await expect
      .poll(() =>
        world.requests.some((r) => /\/api\/v1\/layers\/data\/.+\.mvt$/.test(r.path)),
      )
      .toBe(true);

    // ── 出图 + 导出 leg：工作台切 compose 模式 → 制图 tab → 发布并导出 PNG ──
    // （制图 tab 仅在 compose 模式出现在 nav-rail：MODE_TABS 过滤。）
    const modeRadio = page.getByRole('radio', { name: '制图模式' });
    await expect(modeRadio).toBeVisible({ timeout: 15_000 });
    await modeRadio.click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const exportButton = page.getByRole('button', { name: /发布并导出/ }).first();
    await expect(exportButton).toBeEnabled({ timeout: 15_000 });
    // Subscribe before the click: a fast export can finish during click().
    const [payload] = await Promise.all([expectExportLanded(page), exportButton.click()]);
    expect(payload.filename).toMatch(/\.png$/);
  });

  test('real：UI 上传 + 对话分析 → 图层挂载 → 制图发布 → PNG 导出落盘', async ({ page }) => {
    test.skip(MODE !== 'real', REAL_ONLY_REASON);
    // 两态口径（见 UPLOAD_DONE_TIMEOUT_MS）：real 上传腿 2×45s + 出图/导出
    // 腿超出默认 60s 预算 —— 显式放宽单测预算（非 retries 掩盖）。
    test.setTimeout(150_000);
    // Real stack: the nightly lane provisions admin credentials (E2E_USER/
    // E2E_PASS) and runs a deterministic LLM stub behind LLM_BASE_URL, so the
    // turn contract holds without LLM randomness. Export requires login.
    // Upload leg drives the same real UI entry against the real
    // POST /api/v1/upload endpoint (authed via loginViaApi).
    await loginViaApi(page);
    await page.goto('/');
    await awaitShellReady(page);
    await uploadViaProjectUi(page);
    await sendChat(page, '对上传的数据做热点分析');
    await expectResultsArrived(page);
    await expectLayerListed(page, /热点|hotspot/i);
    await expectMapReady(page);
    const modeRadio = page.getByRole('radio', { name: '制图模式' });
    await expect(modeRadio).toBeVisible({ timeout: 15_000 });
    await modeRadio.click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const exportButton = page.getByRole('button', { name: /发布并导出/ }).first();
    await expect(exportButton).toBeEnabled({ timeout: 15_000 });
    const [payload] = await Promise.all([expectExportLanded(page), exportButton.click()]);
    expect(payload.filename).toMatch(/\.png$/);
  });
});
