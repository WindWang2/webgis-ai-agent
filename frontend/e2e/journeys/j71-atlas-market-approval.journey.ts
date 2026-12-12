/** Journey 71 — 图集出版工作台 v5：发布模板到组织 → 市场可见（另一项目
 * 视角）→ 版本选择订阅 → 审批流（提交评审 → 批准 → 发布）→ QA 报告
 * 对比（并排 + 导出）（mock 档；ADR-0338）。
 *
 * 旅程面：extras 面板的 v5 三段（atlas-market-panel / atlas-approval-panel /
 * atlas-qa-diff）——市场两域列表（WP2）、版本族选择与订阅复制（WP1）、
 * 审批状态时间线与四动作（WP3）、QA diff 表格与 JSON 导出（WP4）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-12T00:00:00Z';
const JOB_ID = 'job-atlas-71';

const SUBMIT_RESPONSE = {
  success: true,
  job_id: JOB_ID,
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 4, cover: true, first_page_id: 'A-01', last_page_id: 'B-02', degradations: [] },
  poll_url: `/api/v1/tasks/jobs/${JOB_ID}`,
  grid_summary: { rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm', scale: 50000 },
};

const INDEX_SOURCE = {
  mode: 'grid', rows: 2, cols: 2, scale: 50000,
  sheets: [
    { sheet_id: 'A-01', row: 0, col: 0, bounds: [116, 39, 117, 40], disabled: false, bearing_deg: null, page_number: 2 },
    { sheet_id: 'A-02', row: 0, col: 1, bounds: [117, 39, 118, 40], disabled: false, bearing_deg: null, page_number: 3 },
    { sheet_id: 'B-01', row: 1, col: 0, bounds: [116, 38, 117, 39], disabled: false, bearing_deg: null, page_number: 4 },
    { sheet_id: 'B-02', row: 1, col: 1, bounds: [117, 38, 118, 39], disabled: false, bearing_deg: null, page_number: 5 },
  ],
};

const MARKET_TPL = {
  id: 'tpl-j71',
  name: '组织图册预设',
  description: '',
  policy: { pageBudget: 12 },
  param_schema: null,
  created_by: 'u-j71',
  created_at: NOW,
  updated_at: NOW,
  lineage_id: 'lineage-j71',
  version: 2,
  is_latest: true,
  change_note: 'v2',
  visibility: 'org',
  status: 'published',
  project_id: 'p-org',
};

function approvalAt(status: string, events: Array<Record<string, unknown>>) {
  return { success: true, approval: { job_id: JOB_ID, approval_status: status, events } };
}

test.describe('journey-71 图集市场/审批/QA 对比 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('发布到组织 → 另一项目订阅（版本选择）→ 提交评审 → 批准 → 发布 → QA 对比导出', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 图集 REST 面（提交 / 详情 / 索引图）──────────────────────────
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

    // ── 审批面（有状态：动作推进状态机）─────────────────────────────
    let approvalStatus = 'draft';
    const approvalEvents: Array<Record<string, unknown>> = [];
    const APPROVAL_ACTIONS: Record<string, { from: string; to: string; label: string }> = {
      submit: { from: 'draft', to: 'review', label: 'submit' },
      approve: { from: 'review', to: 'approved', label: 'approve' },
      reject: { from: 'review', to: 'draft', label: 'reject' },
      publish: { from: 'approved', to: 'published', label: 'publish' },
    };
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)),
      }));
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/(submit|approve|reject|publish)$`), async (route) => {
      const action = route.request().url().split('/').pop() ?? '';
      const spec = APPROVAL_ACTIONS[action];
      if (!spec || approvalStatus !== spec.from) {
        return route.fulfill({
          status: 409, contentType: 'application/json',
          body: JSON.stringify({ code: 'atlas_approval_invalid_transition', message: 'illegal transition' }),
        });
      }
      approvalStatus = spec.to;
      approvalEvents.push({
        action: spec.label, actor: 'u-j71', from_status: spec.from,
        to_status: spec.to, detail: action === 'publish' ? 'qa_gates=8/8 passed' : '',
        created_at: NOW,
      });
      return route.fulfill({
        status: action === 'submit' ? 201 : 200, contentType: 'application/json',
        body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)),
      });
    });

    // ── QA 报告对比 ──────────────────────────────────────────────────
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/qa-report-diff`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true,
          diff: {
            report_version_old: 'atlas_qa_report.v1', report_version_new: 'atlas_qa_report.v1',
            passed_old: true, passed_new: true,
            violations_added: [], violations_removed: [],
            gates_changed: [
              { field: 'ordering_ok', label: '页序一致性', value_old: true, value_new: true, applicable_old: true, applicable_new: true },
              { field: 'sheet_grid_complete', label: '分幅完备性', value_old: null, value_new: true, applicable_old: false, applicable_new: true },
            ],
            preflight_ok_old: true, preflight_ok_new: true,
            preflight_status_changed: [],
            pages_added: [{ page_id: 'D-01', page_number_new: 6 }],
            pages_removed: [], page_number_changed: [],
          },
        }),
      }));

    // ── 模板市场面 ───────────────────────────────────────────────────
    const templateRow = { ...MARKET_TPL };
    await page.route(/\/api\/v1\/atlas\/templates\/marketplace/, async (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-sub', templates: [templateRow] }),
      }));
    await page.route(new RegExp('/api/v1/atlas/templates/tpl-j71/versions$'), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true, lineage_id: 'lineage-j71',
          versions: [
            { ...MARKET_TPL, id: 'tpl-j71-v1', version: 1, is_latest: false },
            { ...MARKET_TPL, id: 'tpl-j71', version: 2, is_latest: true },
          ],
        }),
      }));
    const publishBodies: Array<Record<string, unknown>> = [];
    await page.route(new RegExp('/api/v1/atlas/templates/tpl-j71/publish$'), async (route) => {
      publishBodies.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>);
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, template: templateRow }),
      });
    });
    const subscribeBodies: Array<Record<string, unknown>> = [];
    await page.route(new RegExp('/api/v1/atlas/templates/tpl-j71/subscribe$'), async (route) => {
      subscribeBodies.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>);
      return route.fulfill({
        status: 201, contentType: 'application/json',
        body: JSON.stringify({
          success: true,
          template: { ...MARKET_TPL, id: 'tpl-j71-copy', version: 1, is_latest: true, visibility: 'private', status: 'draft' },
        }),
      });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 会话 → 制图模式 → 网格分幅工作台 → 提交（j69 同路径）。
    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();
    await page.getByTestId('grid-bbox-w').fill('116');
    await page.getByTestId('grid-bbox-s').fill('39');
    await page.getByTestId('grid-bbox-e').fill('118');
    await page.getByTestId('grid-bbox-n').fill('40');
    await expect(page.getByTestId('grid-preview-summary')).toContainText('4 幅', { timeout: 15_000 });
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('atlas-job-extras')).toBeVisible({ timeout: 30_000 });

    // ① 审批流：draft → submit(评审中) → approve(已批准) → publish(已发布)。
    await page.getByTestId('atlas-approval-load').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('草稿', { timeout: 30_000 });
    await page.getByTestId('atlas-approval-submit').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('评审中', { timeout: 30_000 });
    await page.getByTestId('atlas-approval-approve').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('已批准', { timeout: 30_000 });
    await page.getByTestId('atlas-approval-publish').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('已发布', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-timeline')).toContainText('qa_gates=8/8 passed');

    // ② QA 报告对比：peer → 运行 → 门结果表格 + 图幅集合行 → 导出点击。
    await page.getByLabel('对照 job ID').fill('job-atlas-70');
    await page.getByTestId('atlas-qa-diff-run').click();
    await expect(page.getByTestId('atlas-qa-diff-gates')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('atlas-qa-diff-gates')).toContainText('sheet_grid_complete');
    await expect(page.getByTestId('atlas-qa-diff-pages')).toContainText('+1');
    await page.getByTestId('atlas-qa-diff-export').click();

    // ③ 模板市场：发布到组织 → 市场加载 → 版本选择 → 订阅。
    await page.getByLabel('订阅方项目 ID').fill('p-sub');
    await page.getByTestId('atlas-market-load').click();
    await expect(page.getByTestId('atlas-market-list')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('atlas-market-publish-tpl-j71').click();
    await expect(page.getByTestId('atlas-market-status')).toContainText('已发布', { timeout: 30_000 });
    expect(publishBodies[0]).toEqual({ visibility: 'org' });
    await page.getByTestId('atlas-market-versions-tpl-j71').click();
    await page.getByTestId('atlas-market-version-pick-tpl-j71').selectOption('1');
    await page.getByTestId('atlas-market-subscribe-tpl-j71').click();
    await expect(page.getByTestId('atlas-market-status')).toContainText('已订阅', { timeout: 30_000 });
    expect(subscribeBodies[0]).toEqual({ target_project_id: 'p-sub', version: 1 });

    expect(pageErrors).toEqual([]);
  });
});
