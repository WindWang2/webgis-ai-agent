/**
 * Journey 31 — cube 活窗口工作台旅程（mock 档，GOAL-20261129-05）。
 *
 * 真实浏览器路径：数据湖「活窗口」子页签 → 输入 cube ref →
 * describe/open（视口/时相/变量/降采样 typed 客户端）→ 帧画布与诚实
 * 统计 → 跨时相比较回执 → 上图（既有 HeatmapRasterSource 通道）。
 *
 * mock 纪律：`/api/v1/cube-window/*` 由 route stub（合成 receipt ——
 * 与后端契约逐字段同形）；不启动真后端（real 档见
 * tests/integration/test_pi_cube_window_journey.py 的 Pi 真运行时旅程）。
 */
import { test, expect, type Response } from 'playwright/test';
import {
  bootstrapMock, defaultWorld, awaitShellReady, sendChat, openRailTab,
} from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';
import { sse } from '../fixtures/sse';

const SESSION = 's-j31';
const CUBE_REF = 'ref:cube/journeycube0001';

function describePayload() {
  return {
    success: true, ref: CUBE_REF, cube_schema_version: 2, labeled: true,
    dims: ['time', 'y', 'x'], shape: [3, 8, 8], crs: 'EPSG:4326',
    transform: [1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
    resolution: { x: 1, y: 1, units: 'cube CRS units' },
    bounds_cube_crs: [100, 42, 108, 50],
    bounds_wgs84: [100, 42, 108, 50],
    bbox_match: 'extent',
    chunks: { time: 1, y: 4, x: 4 },
    variables: {
      temp: { dims: ['time', 'y', 'x'], dtype: 'float32', nodata: -9999,
              units: 'K', units_declared: true },
    },
    time_labels: ['2024-01', '2024-02', '2024-03'],
    data_object_id: null,
    cache_policy: { max_bytes: 1, scope: 's' },
  };
}

function openPayload() {
  return {
    success: true, ref: CUBE_REF, cube_schema_version: 2, labeled: true,
    request: {
      bbox: [100, 42, 108, 50], bbox_crs: 'EPSG:4326',
      time_labels: ['2024-01'], time_index_range: null,
      variables: ['temp'], decimate: { method: 'nearest', out_size: 768 },
      max_cells: 1_000_000,
    },
    grid: {
      crs: 'EPSG:4326', bbox_cube_crs: [100, 42, 108, 50],
      bbox_request_crs: null, bbox_match: 'extent',
      transform: [1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
      shape: [1, 8, 8], source_shape: [8, 8],
      resolution: { x: 1, y: 1, units: 'cube CRS units' },
      decimated: null, times: ['2024-01'],
    },
    variables: { temp: { shape: [1, 8, 8], dtype: 'float32', nodata: -9999,
                         units: 'K', units_declared: true } },
    selection: { cells: 64, cells_returned: 64, touched_chunks: 4,
                 total_chunks: 4, chunk_bytes: 256, approx_bytes: 256 },
    warnings: [], cache: { hit: false, key: 'k' },
    data: { temp: [[[0, 1, 2, 3, 4, 5, 6, 7],
                    [10, 11, 12, 13, 14, 15, 16, 17],
                    [20, 21, 22, 23, 24, 25, 26, 27],
                    [30, 31, 32, 33, 34, 35, 36, 37],
                    [40, 41, 42, 43, 44, 45, 46, 47],
                    [50, 51, 52, 53, 54, 55, 56, 57],
                    [60, 61, 62, 63, 64, 65, 66, 67],
                    [70, 71, 72, 73, 74, 75, 76, 77]]] },
  };
}

function comparePayload() {
  return {
    success: true, ref: CUBE_REF, operation: 'difference',
    request: { time_a: '2024-01', time_b: '2024-02',
               bbox: [100, 42, 108, 50], bbox_crs: 'EPSG:4326',
               variables: ['temp'], max_cells: 1_000_000 },
    grid: { crs: 'EPSG:4326', bbox_cube_crs: [100, 42, 108, 50],
            bbox_match: 'extent', shape: [8, 8],
            resolution: { x: 1, y: 1, units: 'cube CRS units' },
            comparison_scale: 'source-native pixels (never display-resampled)' },
    variables: { temp: { valid_pixels: 64, total_pixels: 64, missing_rate: 0,
                         nodata_masked_pixels: 0, nan_pixels: 0,
                         units_declared: true, units: 'K',
                         unit_of_result: 'delta K' } },
    selection: { cells: 64, cells_returned: 64, touched_chunks: 4,
                 total_chunks: 4, chunk_bytes: 256, approx_bytes: 256 },
    warnings: [],
    data: { temp: [[100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100],
                   [100, 100, 100, 100, 100, 100, 100, 100]] },
  };
}

function warmupTurn(): string {
  return [
    sse('session', { session_id: SESSION }),
    sse('task_start', { task_id: 't-j31', session_id: SESSION }),
    sse('task_complete', { task_id: 't-j31' }),
  ].join('');
}

test.describe('journey-31 cube 活窗口工作台', () => {
  test('mock：describe → 开窗 → 帧画布 → 跨时相比较', async ({ page }) => {
    test.skip(MODE !== 'mock', 'mock-mode variant');

    // cube-window API stub（契约同形；逐路由）。
    const openCalls: string[] = [];
    await page.route('**/api/v1/cube-window/describe', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json',
                            body: JSON.stringify(describePayload()) });
    });
    await page.route('**/api/v1/cube-window/open', async (route) => {
      openCalls.push(route.request().postData() ?? '');
      await route.fulfill({ status: 200, contentType: 'application/json',
                            body: JSON.stringify(openPayload()) });
    });
    await page.route('**/api/v1/cube-window/compare', async (route) => {
      openCalls.push(route.request().postData() ?? '');
      await route.fulfill({ status: 200, contentType: 'application/json',
                            body: JSON.stringify(comparePayload()) });
    });

    const world = defaultWorld();
    world.pushChat(warmupTurn());
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    // 先发一轮对话建立会话身份（活窗口需要 session —— 面板对无会话
    // 诚实降级提示，不渲染引擎）。
    const streamWait = page.waitForResponse(
      (r: Response) => /\/api\/v1\/chat\/stream$/.test(new URL(r.url()).pathname),
      { timeout: 30_000 },
    );
    await sendChat(page, 'warmup');
    await streamWait;

    // 数据湖 rail tab → 活窗口子页签（GOAL-20261129-05 append 注册）。
    await openRailTab(page, '数据湖');
    await page.locator('#lakehouse-tab-live').click();
    const panel = page.locator('[data-testid="cube-live-window"]');
    await expect(panel).toBeVisible({ timeout: 15_000 });

    // 输入 cube ref → 打开活窗口。
    await page.getByLabel('Cube ref').fill(CUBE_REF);
    await page.getByRole('button', { name: '打开活窗口' }).click();

    // describe 摘要（CRS/分辨率/时相轴在场）。
    await expect(panel.getByText('EPSG:4326')).toBeVisible({ timeout: 15_000 });
    // 帧画布（jsdom 外真实浏览器 canvas）。
    const canvas = page.locator('[data-testid="live-frame-canvas"]');
    await expect(canvas).toBeVisible({ timeout: 15_000 });
    // open 请求真实发生（bbox + decimate 契约）。
    await expect.poll(() => openCalls.length, { timeout: 15_000 }).toBeGreaterThan(0);
    const firstOpen = JSON.parse(openCalls[0]);
    expect(firstOpen.bbox).toEqual([100, 42, 108, 50]);
    expect(firstOpen.decimate.method).toBe('nearest');

    // 时相滑条（3 步）。
    const slider = page.getByLabel('时相', { exact: true });
    await expect(slider).toBeVisible();
    await expect(slider).toHaveAttribute('aria-valuetext', '2024-01');

    // 跨时相比较：A/B + 执行 → 差值画布 + 诚实统计。
    await page.getByRole('button', { name: '比较' }).click();
    const result = page.locator('[data-testid="compare-result"]');
    await expect(result).toBeVisible({ timeout: 15_000 });
    await expect(result.locator('canvas')).toBeVisible();
    // 诚实统计行（语言无关：有效像元数 64 + 比较尺度披露）。
    await expect(result.getByText(/64/)).toBeVisible();
    await expect(result.getByText(/源像元分辨率|source-native/)).toBeVisible();
  });

  test('real：占位（real 档见 tests/integration/test_pi_cube_window_journey.py）', async () => {
    test.skip(MODE !== 'real', REAL_ONLY_REASON);
    // real 档的 cube 活窗口旅程由后端 Pi 真运行时旅程承载（stub LLM +
    // 真实 vendor/pi bridge）；浏览器 real 档接入 nightly 短语后启用。
    expect(true).toBe(true);
  });
});
