/** Journey 72 — 工作流运行时 v5：运行成本归集（成本面合计/时间序列）→
 * 预算阈值事件与预算进度 → 重导入幂等（同 bundle overwrite 两次导入
 * 第二次零新增、凭证不重建）（mock 档；ADR-0338）。
 *
 * 旅程面：指标面板内嵌 wf-cost-panel（WP5 成本列 / WP6 预算进度与
 * typed 事件）+ portable 导入端点的两次同载荷 POST 断言（WP7）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-12T00:00:00Z';

const workflowDetail = {
  id: 'wf-j72',
  project_id: 'p-j',
  name: '成本演示流',
  description: 'Cost/budget/reimport journey demo',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/demo.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: {},
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j72',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: 'wf-j72', project_id: 'p-j', name: '成本演示流',
  description: workflowDetail.description, version: 1, step_count: 1,
  created_at: NOW, updated_at: NOW,
};

function costsPayload(withBudget: boolean) {
  return {
    success: true,
    workflow_id: 'wf-j72',
    window_days: 30,
    cost_total_micro_usd: 5_000_000,
    cost_source: 'provider',
    runs_materialized: 2,
    series: [
      { at: '2026-12-12T01:00:00', cost_total_micro_usd: 2_000_000, cost_source: 'provider', cost_scope: 'run', tokens_total: 10 },
      { at: '2026-12-12T02:00:00', cost_total_micro_usd: 3_000_000, cost_source: 'provider', cost_scope: 'run', tokens_total: 15 },
    ],
    budgets: withBudget
      ? [{
          id: 'wbud-j72', scope: 'workflow', project_id: 'p-j', workflow_id: 'wf-j72',
          threshold_micro_usd: 10_000_000, usage_scope: 'workflow_runs', pause_scheduling: true, enabled: true,
          created_by: 'u-j72', created_at: NOW, updated_at: NOW,
        }]
      : [],
    threshold_events: withBudget
      ? [{
          id: 1, budget_id: 'wbud-j72', event: 'budget_threshold_exceeded',
          run_id: 'run-j72', cost_micro_usd: 12_000_000,
          threshold_micro_usd: 10_000_000, cost_source: 'provider',
          scope: 'workflow', created_at: NOW,
        }]
      : [],
  };
}

test.describe('journey-72 工作流成本/预算/重导入幂等 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('成本归集视图 → 预算创建与阈值事件 → 同 bundle 重导入幂等', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j72\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j72$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j72\/metrics(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          workflow_id: 'wf-j72', run_count: 2, success_rate: 1.0,
          p50_ms: 1200, p95_ms: 2400, reuse_hit_rate: null,
          failure_reasons: [], window_days: 30, bucket: null, series: [],
          cost_total_micro_usd: 5_000_000, cost_source: 'provider',
        }),
      }));

    // ── v5 成本面（有状态：创建预算后 budgets/events 出现）──────────
    let hasBudget = false;
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j72\/costs(\?.*)?$/, async (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(costsPayload(hasBudget)),
      }));
    const budgetBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/budgets$/, async (route) => {
      if (route.request().method() === 'POST') {
        budgetBodies.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>);
        hasBudget = true;
        return route.fulfill({
          status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, budget: costsPayload(true).budgets[0] }),
        });
      }
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', budgets: costsPayload(hasBudget).budgets }),
      });
    });

    // ── WP7 重导入幂等：同 bundle 两次 overwrite 导入（mock 台账断言）─
    const importCalls: Array<{ policy: string; body: Record<string, unknown> }> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/import$/, async (route) => {
      const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
      const callIndex = importCalls.length;
      importCalls.push({ policy: String(body.conflict_policy ?? ''), body });
      const first = callIndex === 0;
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          spec_version: 'workflow_bundle.v1',
          conflict_policy: 'overwrite',
          imported: [{ key: 'wf-1', id: 'wf-imp', name: '成本演示流', action: first ? 'created' : 'overwritten', existing_id: 'wf-imp' }],
          schedules: first
            ? { created: [{ key: 'wf-1', workflow_id: 'wf-imp' }], updated: [], skipped: [] }
            : { created: [], updated: [{ key: 'wf-1', workflow_id: 'wf-imp', schedule_id: 'ws-imp' }], skipped: [] },
          webhooks: first
            ? { created: [{ key: 'wf-1', workflow_id: 'wf-imp' }], updated: [], credentials: [{ key: 'wf-1', token: 'tok-1', secret: 'sec-1' }] }
            : { created: [], updated: [{ key: 'wf-1', workflow_id: 'wf-imp', hook_id: 'wh-imp' }], credentials: [] },
          fingerprints: [{ key: 'wf-1', match: true }],
        }),
      });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情 → 指标子标签（j68 同路径；CostPanel 内嵌于
    // 指标面板）。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /成本演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-cost-panel')).toBeVisible({ timeout: 30_000 });

    // ① 运行成本归集视图：合计（$5.0000 provider）+ 时间序列点数。
    await page.getByTestId('wf-cost-load').click();
    await expect(page.getByTestId('wf-cost-total')).toContainText('$5.0000', { timeout: 30_000 });
    await expect(page.getByTestId('wf-cost-total')).toContainText('provider');
    await expect(page.getByTestId('wf-cost-series')).toContainText('2');

    // ② 预算创建（opt-in 暂停）→ 进度条 50% → 阈值事件清单。
    await page.getByLabel('预算阈值（micro-USD）').fill('10000000');
    await page.getByTestId('wf-cost-pause-optin').check();
    await page.getByTestId('wf-cost-budget-create').click();
    await expect(page.getByTestId('wf-cost-budget')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-cost-progress')).toHaveAttribute('aria-valuenow', '50');
    await expect(page.getByTestId('wf-cost-events')).toContainText('$12.0000');
    expect(budgetBodies[0]).toEqual({
      scope: 'workflow',
      threshold_micro_usd: 10_000_000,
      workflow_id: 'wf-j72',
      pause_scheduling: true,
      usage_scope: 'workflow_runs',
    });

    // ③ 重导入幂等（API-first 腿）：同 bundle overwrite 连续两次导入 ——
    // 第二次零新增（schedules/webhooks created 为空、credentials 不重建）。
    const bundle = JSON.stringify({
      spec_version: 'workflow_bundle.v1',
      exported_at: NOW,
      source_project_id: 'p-src',
      workflows: [{ key: 'wf-1', name: '成本演示流', description: '', graph_spec: { steps: [] }, inputs_schema: null, is_template: false, graph_fingerprint: 'gf-j72' }],
      schedules: [{ workflow_key: 'wf-1', kind: 'cron', expr: '0 9 * * *', timezone: 'UTC', misfire: 'skip', inputs: {}, enabled: true }],
      webhooks: [{ workflow_key: 'wf-1', algo: 'hmac-sha256', enabled: true }],
    });
    const importResults = await page.evaluate(async (payload) => {
      const out: Array<Record<string, unknown>> = [];
      for (let i = 0; i < 2; i += 1) {
        const resp = await fetch('/api/v1/projects/p-j/workflows/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
        });
        out.push((await resp.json()) as Record<string, unknown>);
      }
      return out;
    }, JSON.stringify({ bundle: JSON.parse(bundle), conflict_policy: 'overwrite' }));
    expect(importResults.length).toBe(2);
    const first = importResults[0] as { schedules: { created: unknown[] }; webhooks: { created: unknown[]; credentials: unknown[] } };
    const second = importResults[1] as { schedules: { created: unknown[]; updated: unknown[] }; webhooks: { created: unknown[]; updated: unknown[]; credentials: unknown[] } };
    expect(first.schedules.created).toHaveLength(1);
    expect(first.webhooks.credentials).toHaveLength(1);
    // 第二次：零新增 + 凭证不重建（幂等语义 Oracle）。
    expect(second.schedules.created).toHaveLength(0);
    expect(second.schedules.updated).toHaveLength(1);
    expect(second.webhooks.created).toHaveLength(0);
    expect(second.webhooks.updated).toHaveLength(1);
    expect(second.webhooks.credentials).toHaveLength(0);
    // 本旅程的两次导入均为 overwrite（过滤本 bundle 的调用——其他 bootstrap
    // 流量可能也走 import 路由）。
    const wf1Calls = importCalls.filter(
      (c) => Array.isArray((c.body.bundle as { workflows?: unknown[] })?.workflows),
    );
    expect(wf1Calls.length).toBe(2);
    expect(wf1Calls.every((c) => c.policy === 'overwrite')).toBe(true);

    expect(pageErrors).toEqual([]);
  });
});
