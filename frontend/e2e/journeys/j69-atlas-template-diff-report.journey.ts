/** Journey 69 — 图集出版工作台 v4：保存模板 → 从模板生成计划草稿 →
 * 版本对比 → 导出 QA 报告 → 交互式索引图（mock 档；ADR-0336）。
 *
 * 旅程面：网格分幅工作台提交后的 v4 工具面板（atlas-template-panel /
 * atlas-job-extras-panel）——模板列表与参数化 apply（WP1）、计划 diff
 * （WP2）、QA 报告导出（WP3）、SVG 交互索引图点击图幅（WP4）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-10T00:00:00Z';
const JOB_ID = 'job-atlas-1';

const SUBMIT_RESPONSE = {
  success: true,
  job_id: JOB_ID,
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 6, cover: true, first_page_id: 'A-01', last_page_id: 'B-02', degradations: [] },
  poll_url: `/api/v1/tasks/jobs/${JOB_ID}`,
  grid_summary: { rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm', scale: 50000 },
};

const INDEX_SOURCE = {
  mode: 'grid',
  rows: 2,
  cols: 2,
  scale: 50000,
  sheets: [
    { sheet_id: 'A-01', row: 0, col: 0, bounds: [116, 39, 117, 40], disabled: false, bearing_deg: null, page_number: 2 },
    { sheet_id: 'A-02', row: 0, col: 1, bounds: [117, 39, 118, 40], disabled: false, bearing_deg: null, page_number: 3 },
    { sheet_id: 'B-01', row: 1, col: 0, bounds: [116, 38, 117, 39], disabled: true, bearing_deg: null, page_number: null },
    { sheet_id: 'B-02', row: 1, col: 1, bounds: [117, 38, 118, 39], disabled: false, bearing_deg: null, page_number: 5 },
  ],
};

const TEMPLATE = {
  id: 'tpl-j69',
  name: '汛期分幅',
  description: '',
  policy: { grid_sheeting: { bbox_wgs84: [116, 39, 118, 40] }, atlasTitle: '{{title}} 图册' },
  param_schema: {
    type: 'object',
    properties: { title: { type: 'string' } },
    required: ['title'],
  },
  created_by: 'u-j69',
  created_at: NOW,
  updated_at: NOW,
};

test.describe('journey-69 图集模板/对比/QA 报告 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('保存模板 → 从模板生成草稿 → 版本对比 → 导出 QA 报告 → 索引图点击', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 图集 REST 面（v4）─────────────────────────────────────────────
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-grid$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm',
          scale: 50000, coverage_ok: true, disclosures: [],
          sheets: INDEX_SOURCE.sheets,
        }),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SUBMIT_RESPONSE) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          job: { status: 'completed', kind: 'atlas_export' },
          pages: [], artifacts: {}, index_map_source: INDEX_SOURCE,
        }),
      }));
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/qa-report$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true, job_id: JOB_ID, fmt: 'json',
          filename: 'atlas_qa_report_1_1.json',
          url: '/api/v1/export/download/atlas_qa_report_1_1.json',
          qa_passed: true, preflight_ok: true, lineage_recorded: true,
        }),
      }));
    const diffRequests: string[] = [];
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/plan-diff`), (route) => {
      diffRequests.push(route.request().url());
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true,
          diff: {
            job_a_id: JOB_ID, job_b_id: 'job-atlas-0', same_session: true,
            sheets_added: ['C-01'], sheets_removed: ['B-01'],
            sheets_disabled_changed: [], page_number_changes: [],
            label_override_changes: [], qa_diff: { passed_a: true, passed_b: true },
            summary: {
              counts_sheets_added: 1, counts_sheets_removed: 1,
              counts_page_number_changed: 0, counts_overrides_changed: 0,
              overrides_added: 0, overrides_removed: 0,
              qa_passed_same: true, plan_fingerprint_same: false,
              sheet_set_source: 'index_map_source', unavailable_fields: [],
              identical: false,
            },
          },
        }),
      });
    });

    // ── 模板面 ────────────────────────────────────────────────────────
    await page.route(/\/api\/v1\/atlas\/templates$/, async (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify({ success: true, templates: [TEMPLATE] }),
        });
      }
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        return route.fulfill({
          status: 201, contentType: 'application/json',
          body: JSON.stringify({
            success: true,
            template: { ...TEMPLATE, id: 'tpl-j69-new', name: String(body.name ?? '') },
          }),
        });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(/\/api\/v1\/atlas\/templates\/tpl-j69\/apply$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true, template_id: 'tpl-j69',
          policy_resolved: TEMPLATE.policy,
          plan: { page_count: 9, cover: true, first_page_id: 'A-01', last_page_id: 'C-03', degradations: [] },
          grid_summary: null,
        }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    // 会话 → 制图模式 → 网格分幅工作台（j66 同路径）。
    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();

    // 填 bbox → 防抖预览 → 提交。
    await page.getByTestId('grid-bbox-w').fill('116');
    await page.getByTestId('grid-bbox-s').fill('39');
    await page.getByTestId('grid-bbox-e').fill('118');
    await page.getByTestId('grid-bbox-n').fill('40');
    await expect(page.getByTestId('grid-preview-summary')).toContainText('4 幅', { timeout: 15_000 });
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('grid-sheets-result')).toBeVisible({ timeout: 30_000 });

    // ① WP4 交互式索引图：详情快照渲染 + 点击图幅跳成员页（禁用格
    // aria-disabled 灰显；点击不触发行为由组件单测钉扎——Playwright 的
    // click 会等 enabled，aria-disabled 格不可点击）。
    const indexMap = page.getByTestId('atlas-index-map-svg');
    await expect(indexMap).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('atlas-index-cell-B-01')).toHaveAttribute('aria-disabled', 'true');
    await page.getByTestId('atlas-index-cell-A-01').click();
    await expect(page.getByTestId('atlas-index-opened')).toHaveText('A-01');

    // ② WP3 QA 报告导出（JSON）→ 完成文案。
    await page.getByTestId('atlas-qa-export-json').click();
    await expect(page.getByTestId('atlas-extras-status')).toContainText('QA 报告已导出', { timeout: 30_000 });

    // ③ WP2 版本对比：填 peer → 运行 → 差异计数渲染。
    await page.getByLabel(/对比目标/).fill('job-atlas-0');
    await page.getByTestId('atlas-plan-diff-run').click();
    const diffResult = page.getByTestId('atlas-plan-diff-result');
    await expect(diffResult).toBeVisible({ timeout: 30_000 });
    await expect(diffResult).toContainText('新增图幅：1');
    await expect(diffResult).toContainText('移除图幅：1');
    expect(diffRequests.length).toBe(1);

    // ④ WP1 模板：从模板生成计划草稿（参数化）→ 存当前配置为模板。
    await page.getByTestId('atlas-template-toggle').click();
    await expect(page.getByTestId('atlas-template-list')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('atlas-template-pick-tpl-j69').click();
    await page.getByLabel('汛期分幅 title').fill('汛期');
    await page.getByTestId('atlas-template-apply-run').click();
    await expect(page.getByTestId('atlas-template-status')).toContainText('9 页', { timeout: 30_000 });
    await page.getByLabel('模板名称').fill('当前分幅');
    await page.getByTestId('atlas-template-save').click();
    await expect(page.getByTestId('atlas-template-status')).toContainText('模板已保存', { timeout: 30_000 });

    expect(pageErrors).toEqual([]);
    console.log('J69_MOCK_MEASUREMENTS ' + JSON.stringify({
      diffRequests: diffRequests.length,
      indexMapCells: INDEX_SOURCE.sheets.length,
      qaExported: true,
      templateApplied: true,
      templateSaved: true,
    }));
  });
});
