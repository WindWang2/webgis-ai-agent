/** Journey 67 — 图集走廊多排带（宽度超单幅横向幅面自动排成多排，ADR-0333
 * WP2 的 UI 入口）：走廊模式 + 宽 5000 m（> 横向幅面 2850 m）→ 预览 2 排带
 * S-<排>-<序> → 提交 → 结果面板多排摘要与双排图幅行（mock 档零后端）。 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const COLS = 5;
const BAND_PREVIEW = {
  rows: 2,
  cols: COLS,
  sheet_count: 10,
  projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
  scale: 25000,
  coverage_ok: true,
  disclosures: ['corridor_multi_row'],
  sheets: [0, 1].flatMap((row) =>
    Array.from({ length: COLS }, (_, i) => ({
      sheet_id: `S-${row + 1}-${String(i + 1).padStart(3, '0')}`,
      row,
      col: i,
      scale: 25000,
      bounds_wgs84: [103.95 + i * 0.04, 30.49 + row * 0.02, 103.99 + i * 0.04, 30.51 + row * 0.02],
      bearing_deg: 90.0,
      neighbors: {
        n: row === 1 ? `S-1-${String(i + 1).padStart(3, '0')}` : null,
        s: row === 0 ? `S-2-${String(i + 1).padStart(3, '0')}` : null,
        e: i < COLS - 1 ? `S-${row + 1}-${String(i + 2).padStart(3, '0')}` : null,
        w: i > 0 ? `S-${row + 1}-${String(i).padStart(3, '0')}` : null,
      },
    }))),
};

const BAND_SUBMIT = {
  success: true,
  job_id: 'job-j67-band',
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 11, cover: true, first_page_id: 'S-1-001', last_page_id: 'S-2-005', degradations: [] },
  poll_url: '/api/v1/tasks/jobs/job-j67-band',
  grid_summary: {
    mode: 'corridor', rows: 2, cols: 5, sheet_count: 10,
    projection: '+proj=utm +zone=48', scale: 25000,
    total_length_m: 19199.784,
  },
};

test.describe('journey-67 图集走廊多排带 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('走廊宽超横向幅面 → 2 排带预览（排间邻接）→ 提交 → 结果面板双排行', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    const submitBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-corridor$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(BAND_PREVIEW),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        submitBodies.push(JSON.parse(route.request().postData() ?? '{}'));
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify(BAND_SUBMIT),
        });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });

    await page.goto('/');
    await awaitShellReady(page);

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

    // 填表 → 走廊模式 → 宽 5000 m（> 横向幅面 2850 m @ 1:25,000 A4 横）。
    await page.getByTestId('grid-bbox-w').fill('103.95');
    await page.getByTestId('grid-bbox-s').fill('30.45');
    await page.getByTestId('grid-bbox-e').fill('104.15');
    await page.getByTestId('grid-bbox-n').fill('30.55');
    await page.getByTestId('grid-scale-select').selectOption('25000');
    const corridorToggle = page.getByTestId('grid-corridor-toggle');
    await expect(corridorToggle).toBeVisible({ timeout: 15_000 });
    await corridorToggle.click();
    await expect(corridorToggle).toHaveAttribute('aria-pressed', 'true');
    await page.getByTestId('grid-corridor-width').fill('5000');

    // 预览（防抖 300ms）→ 2 排 × 每排 5 幅（S-1-001…S-2-005）。
    await expect(page.getByTestId('grid-preview-summary')).toContainText(
      '2 行 × 5 列', { timeout: 15_000 },
    );

    // 提交 → 请求体携带 corridor_sheeting（width 5000）。
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('grid-sheets-result')).toBeVisible({ timeout: 30_000 });
    expect(submitBodies).toHaveLength(1);
    const atlas = submitBodies[0].atlas as Record<string, unknown>;
    expect(atlas.corridor_sheeting).toMatchObject({
      width_m: 5000,
      target_scale: 25000,
    });

    // 结果面板：多排摘要（2 行 × 5 列 · 10 幅）+ 双排 id 行
    //（S-1-001 与 S-2-001 在册；首排首幅邻接 s=S-2-001 同里程排间邻接）。
    await expect(page.getByTestId('grid-result-summary')).toContainText('10 幅');
    const sheetRows = page.getByTestId('grid-sheet-row');
    await expect(sheetRows.first()).toBeVisible({ timeout: 15_000 });
    expect(await sheetRows.count()).toBe(10);
    await expect(sheetRows.first()).toContainText('S-1-001');
    await expect(sheetRows.first()).toContainText('S:S-2-001');
    await expect(page.getByTestId('grid-sheet-row').last()).toContainText('S-2-005');

    expect(pageErrors).toEqual([]);
  });
});
