/** Journey 65 — 图集走廊分幅（strip map，REST corridor_sheeting 的 UI 入口，
 * ADR-0330）：切换走廊模式 → 填 bbox（中线 = 东西向中线）+ 走廊宽 → 预览
 * S-xxx 单排带状图幅 → 提交 durable job → 结果面板走廊摘要与图幅行
 * （mock 档零后端）。 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const CORRIDOR_PREVIEW = {
  rows: 1,
  cols: 5,
  sheet_count: 5,
  projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
  scale: 25000,
  coverage_ok: true,
  disclosures: [],
  sheets: Array.from({ length: 5 }, (_, i) => ({
    sheet_id: `S-${String(i + 1).padStart(3, '0')}`,
    row: 0,
    col: i,
    scale: 25000,
    bounds_wgs84: [103.95 + i * 0.04, 30.49, 103.99 + i * 0.04, 30.51],
    bearing_deg: 90.0 - i * 0.1,
    neighbors: {
      n: null,
      s: null,
      e: i < 4 ? `S-${String(i + 2).padStart(3, '0')}` : null,
      w: i > 0 ? `S-${String(i).padStart(3, '0')}` : null,
    },
  })),
};

const CORRIDOR_SUBMIT = {
  success: true,
  job_id: 'job-j65-corridor',
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: {
    page_count: 6,
    cover: true,
    first_page_id: 'cover',
    last_page_id: 'S-005',
    degradations: [],
  },
  poll_url: '/api/v1/tasks/jobs/job-j65-corridor',
  grid_summary: {
    mode: 'corridor',
    rows: 1,
    cols: 5,
    sheet_count: 5,
    projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
    scale: 25000,
    total_length_m: 19199.784,
  },
};

test.describe('journey-65 图集走廊分幅 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('走廊模式 → 填表 → 预览带状图幅 → 提交 → 结果面板走廊摘要', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // 旅程档（installJourneyStubs 之后注册 → 后者优先级更高）。
    const submitBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-corridor$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(CORRIDOR_PREVIEW),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        submitBodies.push(body);
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify(CORRIDOR_SUBMIT),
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

    // 制图排版 tab → 网格分幅工作台分区。
    const modeRadio = page.getByRole('radio', { name: '制图模式' });
    await expect(modeRadio).toBeVisible({ timeout: 15_000 });
    await modeRadio.click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();

    // 填表（网格态先选比例尺 —— 与 j63 同序，避免走廊重排期 selectOption
    // 的稳定性等待被 WebGL 长帧拖死）→ 切走廊模式 → 走廊宽 2000 m。
    await page.getByTestId('grid-bbox-w').fill('103.95');
    await page.getByTestId('grid-bbox-s').fill('30.45');
    await page.getByTestId('grid-bbox-e').fill('104.15');
    await page.getByTestId('grid-bbox-n').fill('30.55');
    await page.getByTestId('grid-scale-select').selectOption('25000');
    const corridorToggle = page.getByTestId('grid-corridor-toggle');
    await expect(corridorToggle).toBeVisible({ timeout: 15_000 });
    await corridorToggle.click();
    await expect(corridorToggle).toHaveAttribute('aria-pressed', 'true');
    const widthInput = page.getByTestId('grid-corridor-width');
    await expect(widthInput).toBeVisible({ timeout: 15_000 });
    await widthInput.fill('2000');

    // 预览（防抖 300ms）→ 单排带状 5 幅（S-001…S-005）。
    await expect(page.getByTestId('grid-preview-summary')).toContainText(
      '1 行 × 5 列', { timeout: 15_000 },
    );

    // 提交 → 请求体携带 corridor_sheeting（centerline = 东西向中线）。
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('grid-sheets-result')).toBeVisible({ timeout: 30_000 });
    expect(submitBodies).toHaveLength(1);
    const atlas = submitBodies[0].atlas as Record<string, unknown>;
    expect(atlas.corridor_sheeting).toMatchObject({
      centerline: [[103.95, 30.5], [104.15, 30.5]],
      width_m: 2000,
      target_scale: 25000,
    });
    expect(atlas.grid_sheeting).toBeUndefined();
    expect(atlas.includeIndex).toBe(false);

    // 结果面板：走廊模式摘要 + 里程 + S-xxx 图幅行（首幅邻接 e=S-002）。
    await expect(page.getByTestId('grid-result-summary')).toContainText('走廊分幅');
    await expect(page.getByTestId('grid-result-summary')).toContainText('5 幅');
    const sheetRows = page.getByTestId('grid-sheet-row');
    await expect(sheetRows.first()).toBeVisible({ timeout: 15_000 });
    expect(await sheetRows.count()).toBe(5);
    await expect(sheetRows.first()).toContainText('S-001');

    await page.screenshot({ path: '../docs/assets/adr-0330-corridor-journey.png', fullPage: false });

    expect(pageErrors).toEqual([]);
  });
});
