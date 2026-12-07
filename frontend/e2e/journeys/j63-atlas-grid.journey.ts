/** Journey 63 — 图集网格分幅工作台（REST grid_sheeting 的 UI 入口，ADR-0327）：
 * 打开制图排版 → 展开网格分幅表单 → 填 bbox/比例尺 → 只读预览行列数 →
 * 提交 durable job → 结果面板出现 ≥4 个图幅（mock 档零后端）。 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const PREVIEW_RESPONSE = {
  rows: 2,
  cols: 3,
  sheet_count: 6,
  projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
  scale: 50000,
  coverage_ok: true,
  disclosures: [],
  sheets: Array.from({ length: 6 }, (_, i) => {
    const row = Math.floor(i / 3);
    const col = i % 3;
    const letter = String.fromCharCode('A'.charCodeAt(0) + row);
    const col2 = String(col + 1).padStart(2, '0');
    return {
      sheet_id: `${letter}-${col2}`,
      row,
      col,
      scale: 50000,
      bounds_wgs84: [103.9 + col * 0.2, 30.45 + row * 0.05, 104.1 + col * 0.2, 30.5 + row * 0.05],
      neighbors: {
        n: row > 0 ? `A-${col2}` : null,
        s: row < 1 ? `B-${col2}` : null,
        e: col < 2 ? `${letter}-${String(col + 2).padStart(2, '0')}` : null,
        w: col > 0 ? `${letter}-${String(col).padStart(2, '0')}` : null,
      },
    };
  }),
};

const SUBMIT_RESPONSE = {
  success: true,
  job_id: 'job-j63-grid',
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: {
    page_count: 7,
    cover: true,
    first_page_id: 'A-01',
    last_page_id: 'B-03',
    degradations: [],
  },
  poll_url: '/api/v1/tasks/jobs/job-j63-grid',
  grid_summary: {
    rows: 2,
    cols: 3,
    sheet_count: 6,
    projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
    scale: 50000,
  },
};

test.describe('journey-63 图集网格分幅工作台 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('打开图集面板 → 填表 → 预览行列数 → 提交 → 结果面板 ≥4 图幅', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // 旅程档（installJourneyStubs 之后注册 → 后者优先级更高）：
    // 网格分幅只读预览 + durable job 提交，全部 mock 档零后端。
    const submitBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-grid$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(PREVIEW_RESPONSE),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        submitBodies.push(body);
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify(SUBMIT_RESPONSE),
        });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 建立数据面会话（atlas job 提交体需要 session_id）：从历史记录抽屉
    // 选既有会话（stubs 列表恒有 s-j1「旅程会话」）—— selectSession 同步
    // 置 sessionId（审计 F38），j22 同款真实恢复路径。
    await page.getByRole('button', { name: '历史记录' }).click();
    // 锚定行按钮本体（删除按钮的名字是「删除会话 旅程会话」—— ^ 前缀锚定
    // 避开 strict 冲突，j22 同款）。
    const sessionRow = page.getByRole('button', { name: /^旅程会话/ });
    await expect(sessionRow).toBeVisible({ timeout: 15_000 });
    await sessionRow.click();

    // 制图排版（layout）tab：制图模式 → 制图 tab（j54 同款导航）。
    const modeRadio = page.getByRole('radio', { name: '制图模式' });
    await expect(modeRadio).toBeVisible({ timeout: 15_000 });
    await modeRadio.click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();

    // 展开网格分幅工作台分区（StudioSection 折叠标题）。
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();

    // 填表：bbox 四元 + 目标比例尺。
    await page.getByTestId('grid-bbox-w').fill('103.9');
    await page.getByTestId('grid-bbox-s').fill('30.45');
    await page.getByTestId('grid-bbox-e').fill('104.3');
    await page.getByTestId('grid-bbox-n').fill('30.55');
    await page.getByTestId('grid-scale-select').selectOption('50000');

    // 只读预览（防抖 300ms）→ 行列数与图幅数。
    await expect(page.getByTestId('grid-preview-summary')).toContainText(
      '2 行 × 3 列', { timeout: 15_000 },
    );
    await expect(page.getByTestId('grid-preview-summary')).toContainText('6 幅');

    // ADR-0330：交互式分幅编辑 → 提交编辑后的计划（grid_edits ops 序列）。
    // 选中 A-01 + A-02（同行相邻）→ 合并 → 格数 5。
    await page.getByTestId('grid-editor-cells')
      .locator('[data-sheet-id="A-01"]').click();
    await page.getByTestId('grid-editor-cells')
      .locator('[data-sheet-id="A-02"]').click();
    await page.getByTestId('grid-edit-merge').click();
    const editorCells = page.getByTestId('grid-editor-cells').locator('[data-sheet-id]');
    await expect(editorCells).toHaveCount(5, { timeout: 15_000 });
    // 禁用 B-02（不出成员页，结果面板标「已禁用」）。
    await page.getByTestId('grid-editor-cells')
      .locator('[data-sheet-id="B-02"]').click();
    await page.getByTestId('grid-edit-disable').click();
    await expect(page.getByTestId('grid-editor-cells')
      .locator('[data-sheet-id="B-02"]')).toHaveAttribute('aria-disabled', 'true');

    // 提交 durable job → 请求体携带 grid_sheeting + grid_edits 编辑序列。
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('grid-sheets-result')).toBeVisible({ timeout: 30_000 });
    expect(submitBodies).toHaveLength(1);
    const atlas = submitBodies[0].atlas as Record<string, unknown>;
    expect(atlas.grid_sheeting).toMatchObject({
      bbox_wgs84: [103.9, 30.45, 104.3, 30.55],
      target_scale: 50000,
    });
    expect(atlas.grid_edits).toEqual([
      { kind: 'merge_cells', ids: ['A-01', 'A-02'] },
      { kind: 'disable_cell', id: 'B-02' },
    ]);

    // 结果面板：编辑态图幅行（5 行；B-02 标已禁用、摘要带「已编辑」）。
    const sheetRows = page.getByTestId('grid-sheet-row');
    await expect(sheetRows.first()).toBeVisible({ timeout: 15_000 });
    expect(await sheetRows.count()).toBe(5);
    await expect(page.getByTestId('grid-sheets-result')
      .locator('[data-disabled="true"]').first()).toContainText('已禁用');
    await expect(page.getByTestId('grid-result-summary')).toContainText('已编辑');

    // 工作台证据截图（结果面板在场状态；ADR-0327）。
    await page.screenshot({ path: '../docs/assets/adr-0327-grid-workbench.png', fullPage: false });

    expect(pageErrors).toEqual([]);
  });
});
