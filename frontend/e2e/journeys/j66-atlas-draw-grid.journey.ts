/** Journey 66 — 图集绘制分幅范围 + 标注覆写 + 预检（REST polygon_wgs84 /
 * label_overrides / preflight 的 UI 入口，ADR-0333）：地图绘制多边形 → 包络
 * 回填 → 带 polygon 预览 → 出版预检 6 项 → 提交 → 结果面板覆写标题随再提交
 * 入 payload（mock 档零后端）。 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const GRID_PREVIEW = {
  rows: 2,
  cols: 3,
  sheet_count: 4,
  projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
  scale: 50000,
  coverage_ok: true,
  disclosures: ['grid_cells_clipped'],
  sheets: [
    { sheet_id: 'A-01', row: 0, col: 0, scale: 50000,
      bounds_wgs84: [103.9, 30.45, 104.1, 30.5],
      neighbors: { n: null, s: 'B-01', e: 'A-02', w: null } },
    { sheet_id: 'A-02', row: 0, col: 1, scale: 50000,
      bounds_wgs84: [104.1, 30.45, 104.3, 30.5],
      neighbors: { n: null, s: 'B-02', e: null, w: 'A-01' } },
    { sheet_id: 'B-01', row: 1, col: 0, scale: 50000,
      bounds_wgs84: [103.9, 30.5, 104.1, 30.55],
      neighbors: { n: 'A-01', s: null, e: 'B-02', w: null } },
    { sheet_id: 'B-02', row: 1, col: 1, scale: 50000,
      bounds_wgs84: [104.1, 30.5, 104.3, 30.55],
      neighbors: { n: 'A-02', s: null, e: null, w: 'B-01' } },
  ],
};

const GRID_SUBMIT = {
  success: true,
  job_id: 'job-j66-draw',
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 5, cover: true, first_page_id: 'A-01', last_page_id: 'B-02', degradations: [] },
  poll_url: '/api/v1/tasks/jobs/job-j66-draw',
  grid_summary: {
    mode: 'grid', rows: 2, cols: 3, sheet_count: 4,
    projection: '+proj=utm +zone=48', scale: 50000,
  },
};

const PREFLIGHT_OK = {
  success: true,
  ok: true,
  checks: [
    { id: 'fonts_available', status: 'ok', detail: '系统 CJK 字体可用' },
    { id: 'page_budget_ok', status: 'ok', detail: '规划 5 页 ≤ 预算 20' },
    { id: 'dem_available', status: 'not_applicable', detail: '无晕渲层' },
    { id: 'index_page_request_valid', status: 'not_applicable', detail: '未请求索引页' },
    { id: 'sheeting_mutual_exclusion', status: 'ok', detail: '分幅请求单选' },
    { id: 'sheet_count_within_cap', status: 'ok', detail: '启用图幅 4 ≤ 帽 20' },
  ],
};

test.describe('journey-66 图集绘制分幅范围 + 覆写 + 预检 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('绘制多边形 → 带 polygon 预览 → 预检 → 提交 → 覆写标题随再提交入 payload', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    const previewBodies: Array<Record<string, unknown>> = [];
    const submitBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-grid$/, async (route) => {
      previewBodies.push(JSON.parse(route.request().postData() ?? '{}'));
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(GRID_PREVIEW),
      });
    });
    await page.route(/\/api\/v1\/atlas\/jobs\/preflight$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(PREFLIGHT_OK),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        submitBodies.push(JSON.parse(route.request().postData() ?? '{}'));
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify(GRID_SUBMIT),
        });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 会话（atlas 提交体需要 session_id）：历史抽屉选既有会话（j63 同款）。
    await page.getByRole('button', { name: '历史记录' }).click();
    const sessionRow = page.getByRole('button', { name: /^旅程会话/ });
    await expect(sessionRow).toBeVisible({ timeout: 15_000 });
    await sessionRow.click();

    const modeRadio = page.getByRole('radio', { name: '制图模式' });
    await expect(modeRadio).toBeVisible({ timeout: 15_000 });
    await modeRadio.click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();

    // ── 绘制多边形：开始 → 地图画布 3 点 → 完成回填 bbox ────────────────
    await page.getByTestId('atlas-draw-start').click();
    await expect(page.getByTestId('atlas-draw-start')).toHaveAttribute('aria-pressed', 'true');
    const canvas = page.locator('canvas').first();
    await expect(canvas).toBeVisible({ timeout: 20_000 });
    const box = await canvas.boundingBox();
    if (!box) throw new Error('map canvas has no bounding box');
    await page.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.6);
    await page.mouse.click(box.x + box.width * 0.6, box.y + box.height * 0.6);
    await page.mouse.click(box.x + box.width * 0.6, box.y + box.height * 0.8);
    await expect(page.getByTestId('atlas-draw-status')).toContainText('3', { timeout: 15_000 });
    await page.getByTestId('atlas-draw-finish').click();
    await expect(page.getByTestId('atlas-draw-status')).toContainText('闭合', { timeout: 15_000 });
    // 包络回填 bbox：四输入框全部变为非缺省值（坐标来自地图点击）。
    await expect(page.getByTestId('grid-bbox-w')).not.toHaveValue('');

    // 带 polygon_wgs84 的预览（防抖后）→ 裁剪披露 + 4 幅摘要。
    await expect
      .poll(() => previewBodies.some((b) => {
        const gs = b.grid_sheeting as Record<string, unknown> | undefined;
        return Array.isArray(gs?.polygon_wgs84) && (gs!.polygon_wgs84 as unknown[]).length >= 3;
      }), { timeout: 15_000 })
      .toBe(true);
    await expect(page.getByTestId('grid-preview-summary')).toContainText('4 幅', { timeout: 15_000 });

    // ── 出版预检：显式运行 → 6 项 checks 全通过 ───────────────────────
    await page.getByTestId('atlas-preflight-run').click();
    await expect(page.getByTestId('atlas-preflight-checks')).toBeVisible({ timeout: 15_000 });
    const checkRows = page.getByTestId('atlas-preflight-checks').locator('li');
    expect(await checkRows.count()).toBeGreaterThanOrEqual(6);

    // ── 提交 → 结果面板 → 覆写 A-01 标题 → 再提交 payload 带覆写 ──────
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('grid-sheets-result')).toBeVisible({ timeout: 30_000 });
    expect(submitBodies).toHaveLength(1);
    await page.getByTestId('grid-override-toggle-A-01').click();
    await page.getByLabel('A-01 标题').fill('锦江核心幅');
    await page.getByTestId('grid-submit').click();
    await expect(submitBodies.length).toBeGreaterThanOrEqual(2);
    const lastAtlas = submitBodies[submitBodies.length - 1].atlas as Record<string, unknown>;
    expect(lastAtlas.label_overrides).toMatchObject({
      'A-01': { title: '锦江核心幅' },
    });

    expect(pageErrors).toEqual([]);
  });
});
