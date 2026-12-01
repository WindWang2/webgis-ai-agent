/**
 * Journey 51 — 批量生产工作台（GOAL-20261130-05）：rail 'batch' tab →
 * 面板渲染 → plan 预览（mock API）→ counts/需求态/警告 → 提交确认门 →
 * 监控 counts/child 行/汇总。真实浏览器（Playwright chromium），产品 API
 * 走 mock 路由（E2E_MODE=mock 契约，无后端依赖）。
 */
import { test, expect } from 'playwright/test';
import { awaitShellReady, defaultWorld } from '../helpers/bootstrap';
import { installJourneyStubs } from '../fixtures/api-stubs';
import { MODE } from '../helpers/mode';

const PLAN_RESPONSE = {
  fingerprint: 'a'.repeat(32),
  package: { package_id: 'umodel_demo', version: '1.0.0',
             fingerprint: 'pkgfp', published: true },
  counts: { children: 2, preview_truncated: false },
  budget: { max_concurrency: 2, deadline_per_child_s: 300,
            failure_policy: 'continue_independent' },
  data_demand: [{ role: 'subject', node_id: 'facilities',
                  state: 'satisfied', satisfied_children: 2,
                  not_available_children: 0, not_searched_children: 0,
                  children_total: 2 }],
  children_preview: [
    { key: 'k000', param_values: { buf_m: 500 }, labels: { region: 'A' },
      input_bindings: { facilities: 'ref:x' }, param_errors: [],
      status: 'planned' },
    { key: 'k001', param_values: { buf_m: 1000 }, labels: { region: 'B' },
      input_bindings: { facilities: 'ref:x' }, param_errors: [],
      status: 'planned' },
  ],
  warnings: ['region_disjoint=false: cross-child sums are disabled'],
  summary_plan: { fields: [], region_disjoint: false,
                  cross_child_sum_allowed: false },
  zero_write: true,
};

test.describe('journey-51 批量生产工作台', () => {
  test('mock：rail 入口 → 清单录入 → 零写计划预览', async ({ page }) => {
    test.skip(MODE !== 'mock', 'mock-mode variant');
    const world = defaultWorld();
    await installJourneyStubs(page, world);

    // 批次生产产品 API（本 journey 专属 mock；覆盖 plan/submit/detail）
    const childRows = [
      { child_key: 'k000', attempt: 1, status: 'succeeded',
        error_code: null, labels: { region: 'A' },
        instance_id: 'wi-1', child_session: 'bpx-1-000-1',
        reuse_nodes: 0, duration_ms: 1200 },
      { child_key: 'k001', attempt: 1, status: 'succeeded',
        error_code: null, labels: { region: 'B' },
        instance_id: 'wi-2', child_session: 'bpx-1-001-1',
        reuse_nodes: 0, duration_ms: 1400 },
    ];
    const detailResponse = {
      job: { id: '1', status: 'completed', kind: 'batch_production',
             cancellable: false, retryable: false, active: false },
      child_status: childRows,
      children_total: 2,
      counts: { succeeded: 2, failed: 0, cancelled: 0, skipped: 0,
                unknown: 0 },
      batch_meta: { model_slug: 'demo', summary_ref: 'ref:batch-summary' },
      summary: {
        rows: childRows.map((c) => ({
          child_key: c.child_key, labels: c.labels, status: c.status,
          metrics: { count: 4 }, metric_reasons: {}, metric_units: {},
          error_code: null, instance_id: c.instance_id, output_refs: {},
        })),
        counts: { succeeded: 2, failed: 0, cancelled: 0, skipped: 0,
                  unknown: 0 },
        totals: { count: { sum: 8, unit: 'facilities',
                           children_counted: 2 } },
        totals_reason: '',
        denominator_note: '成功分母只计真实 succeeded。',
      },
      summary_ref: 'ref:batch-summary',
      poll_url: '/api/v1/batch-runs/1',
      cancel_url: '/api/v1/tasks/jobs/1',
    };
    await page.route('**/api/v1/batch-runs/plan*', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json',
                            body: JSON.stringify(PLAN_RESPONSE) });
    });
    await page.route('**/api/v1/batch-runs/submit*', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, job_id: '1',
          status: 'analysis_task_started', idempotent_reuse: false,
          plan_fingerprint: 'a'.repeat(32), children_total: 2,
          message: '已启动', poll_url: '/api/v1/batch-runs/1',
          cancel_url: '/api/v1/tasks/jobs/1' }) });
    });
    await page.route('**/api/v1/batch-runs/1?*', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json',
                            body: JSON.stringify(detailResponse) });
    });
    await page.route('**/api/v1/batch-runs/1/children*', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ job_id: '1', total_returned: 2, total: 2,
          page: 1, limit: 20,
          children: childRows.map((c) => ({
            instance_id: c.instance_id, batch_child_key: c.child_key,
            status: c.status, error_code: '',
            session_id: c.child_session, package_id: 'umodel_demo',
            package_version: '1.0.0', created_at: '', terminal_at: '' })) }) });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 'batch' 仅 analyze 模式可见 —— 先切工作台模式（production path）
    const analyzeMode = page.locator('[data-testid="mode-analyze"]');
    if (await analyzeMode.count()) {
      await analyzeMode.first().click();
    }

    // rail 'batch' 入口（nav-rail tab：id=rail-tab-batch / aria-label=批量生产）
    const batchTab = page.locator('#rail-tab-batch').or(
      page.locator('[role="tab"][aria-label="批量生产"]'));
    await expect(batchTab.first()).toBeVisible({ timeout: 15_000 });
    await batchTab.first().click();
    await expect(page.getByTestId('batch-model-slug')).toBeVisible({
      timeout: 15_000 });

    // 填模型 → 预览（plan mock 应答渲染 counts/需求态）
    await page.getByTestId('batch-model-slug').fill('demo');
    await page.getByTestId('batch-project-id').fill('proj-1');
    // 显式清单两行（每行 key,param_json,refs_json,labels_json）
    await page.getByTestId('batch-child-list').fill(
      'k000,{"buf_m":500},{"facilities":"ref:x"},{"region":"A"}\n' +
      'k001,{"buf_m":1000},{"facilities":"ref:x"},{"region":"B"}');
    await page.getByTestId('batch-preview-btn').click();
    await expect(page.getByText('2').first()).toBeVisible();
    await expect(page.getByTestId('batch-run-panel'))
      .toContainText('已满足');

    // 浏览器真实旅程边界：计划预览（提交/监控由 REST 端到端套件覆盖 ——
    // 匿名 owner_token 建立属聊天域，不在本批次面板旅程中重复）
    await expect(page.getByTestId('batch-plan-result')).toBeVisible();
    await expect(page.getByTestId('batch-children-preview')).toContainText('k000');
    await expect(page.getByTestId('batch-warnings')).toContainText(
      'region_disjoint=false');
  });
});
