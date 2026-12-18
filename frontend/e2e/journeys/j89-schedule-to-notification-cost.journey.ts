/** Journey 89 — 跨功能全链路三：从调度到通知。
 * 创建工作流调度 → 立即运行 → 指标入账 → 声明运行 SLA → 创建预算阈值并
 * 记录阈值事件 → 通知清单出现 typed 事件且逐条标记已读 → 运行成本视图
 * 从 0 更新为本次运行成本。mock 档：工作流/调度/SLA/通知/成本 API 全部
 * 为有状态旅程内联 stub。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-18T00:00:00Z';
const WF_ID = 'wf-j89';
const SCHEDULE_ID = 'wsched_j89';
const RUN_ID = 'run-j89';

const workflowDetail = {
  id: WF_ID,
  project_id: 'p-j',
  name: '调度通知演示流',
  description: 'Schedule/SLA/notification/cost journey demo',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/j89.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: {},
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j89',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: WF_ID, project_id: 'p-j', name: '调度通知演示流',
  description: workflowDetail.description, version: 1, step_count: 1,
  created_at: NOW, updated_at: NOW,
};

function runDetail(status: 'running' | 'completed') {
  return {
    id: RUN_ID, workflow_id: WF_ID, workflow_version: 1, project_id: 'p-j',
    status,
    input_bindings: {}, input_dataset_fingerprints: {},
    execution_trace: [
      { step_id: 'step_1', tool_name: 't_load', status: 'success', duration_seconds: 0.4 },
    ],
    outputs: {}, cost_perf_summary: { total_steps: 1, total_duration_seconds: 0.4 },
    completed_steps: status === 'completed' ? ['step_1'] : [],
    run_manifest: {
      graph_fingerprint: 'gf-j89',
      steps: [{ step_id: 'step_1', tool_name: 't_load', status: 'success', args: {} }],
      artifacts: [],
    },
    created_at: NOW,
  };
}

test.describe('journey-89 调度到通知跨功能链路 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('创建调度 → 立即运行 → SLA/预算阈值 → 通知已读 → 成本视图更新', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 工作流 / 修订 / 运行列表四件套（j64/j72/j76 同路径）─────────
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j89\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }) }));

    // ── 调度面（创建 → run-now 有状态）──────────────────────────────
    const createdSchedules: Array<Record<string, unknown>> = [];
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}/schedules$`), async (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ items: createdSchedules, total: createdSchedules.length }) });
      }
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        const schedule = {
          id: SCHEDULE_ID, workflow_id: WF_ID, project_id: 'p-j',
          kind: body.kind ?? 'cron', expr: body.expr ?? '0 2 * * *',
          timezone: body.timezone ?? 'UTC', misfire: body.misfire ?? 'skip',
          inputs_json: body.inputs ?? {}, enabled: true,
          next_run_at: '2026-12-19T02:00:00Z', last_run_at: null, last_run_id: null,
          created_by: 'u-j89', created_at: NOW,
        };
        createdSchedules.push(schedule);
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ schedule, run_id: null, run_error: null }) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    let runNowCount = 0;
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}/schedules/${SCHEDULE_ID}/run-now$`), async (route) => {
      runNowCount += 1;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        schedule: { ...createdSchedules[0], last_run_at: NOW, last_run_id: RUN_ID },
        run_id: RUN_ID, run_error: null,
      }) });
    });
    await page.route(new RegExp(`/api/v1/projects/p-j/runs/${RUN_ID}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runDetail('completed')) }));

    // ── 指标面：run-now 后 run_count 0→1，并携带 SLA 汇总加性键。────
    let slaCreated = false;
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}/metrics(\\?.*)?$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        workflow_id: WF_ID,
        run_count: runNowCount,
        success_rate: runNowCount > 0 ? 1.0 : null,
        p50_ms: runNowCount > 0 ? 400 : null,
        p95_ms: runNowCount > 0 ? 400 : null,
        reuse_hit_rate: null,
        failure_reasons: [], window_days: 30, bucket: 'day', series: [],
        cost_total_micro_usd: runNowCount > 0 ? 5_000_000 : 0,
        cost_source: runNowCount > 0 ? 'provider' : null,
        sla_compliance_rate: slaCreated ? 0.5 : null,
        sla_evaluated_runs: slaCreated ? runNowCount : 0,
        sla_count: slaCreated ? 1 : 0,
        sla_breach_reasons: slaCreated ? { max_duration_ms: 1 } : {},
      }) }));

    // ── SLA 面（创建后清单/达成率可读）─────────────────────────────
    const SLA = {
      id: 'wsla-j89', scope: 'workflow', project_id: 'p-j', workflow_id: WF_ID,
      max_duration_ms: 300_000, min_success_rate: null, max_queue_minutes: null,
      enabled: true, last_state: 'breached', last_evaluated_run_id: RUN_ID,
      last_evaluated_at: NOW, created_by: 'u-j89', created_at: NOW, updated_at: NOW,
    };
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/workflow-slas(\?.*)?$/, async (route) => {
      if (route.request().method() === 'POST') {
        slaCreated = true;
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, sla: SLA }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', slas: slaCreated ? [SLA] : [] }) });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/workflow-sla-compliance(\?.*)?$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        success: true, project_id: 'p-j', window_days: 30,
        sla_count: slaCreated ? 1 : 0, evaluated_runs: slaCreated ? runNowCount : 0,
        compliant_runs: slaCreated ? 0 : 0, rate: slaCreated ? 0.5 : null,
        breach_reasons: slaCreated ? { max_duration_ms: 1 } : {},
      }) }));

    // ── 成本/预算面：run-now 前 0；run-now 后 $5。创建预算后出现进度/事件。
    let hasBudget = false;
    const budget = {
      id: 'wbud-j89', scope: 'workflow', project_id: 'p-j', workflow_id: WF_ID,
      threshold_micro_usd: 10_000_000, usage_scope: 'workflow_runs', pause_scheduling: true, enabled: true,
      created_by: 'u-j89', created_at: NOW, updated_at: NOW,
    };
    const costsPayload = () => ({
      success: true,
      workflow_id: WF_ID,
      window_days: 30,
      cost_total_micro_usd: runNowCount > 0 ? 5_000_000 : 0,
      cost_source: runNowCount > 0 ? 'provider' : null,
      runs_materialized: runNowCount,
      series: runNowCount > 0
        ? [{ at: NOW, cost_total_micro_usd: 5_000_000, cost_source: 'provider', cost_scope: 'run', tokens_total: 25 }]
        : [],
      budgets: hasBudget ? [budget] : [],
      threshold_events: hasBudget
        ? [{ id: 1, budget_id: budget.id, event: 'budget_threshold_exceeded', run_id: RUN_ID,
             cost_micro_usd: 12_000_000, threshold_micro_usd: budget.threshold_micro_usd,
             cost_source: 'provider', scope: 'workflow', created_at: NOW }]
        : [],
    });
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}/costs(\\?.*)?$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(costsPayload()) }));
    const budgetBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/budgets$/, async (route) => {
      if (route.request().method() === 'POST') {
        budgetBodies.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>);
        hasBudget = true;
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, budget }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', budgets: hasBudget ? [budget] : [] }) });
    });

    // ── 通知面：SLA 违约 + 预算阈值两个 typed 事件；逐条已读后未读清空。
    const notifications = [
      { id: 'nt-j89-sla', project_id: 'p-j', type: 'sla_breached',
        payload: { sla_id: 'wsla-j89', violations: ['max_duration_ms'] },
        read_at: '', read_by: null, created_at: NOW },
      { id: 'nt-j89-budget', project_id: 'p-j', type: 'budget_threshold_exceeded',
        payload: { budget_id: 'wbud-j89', cost_micro_usd: 12_000_000, threshold_micro_usd: 10_000_000 },
        read_at: '', read_by: null, created_at: NOW },
    ];
    await page.route(/\/api\/v1\/projects\/p-j\/workflow-notifications(\?.*)?$/, async (route) => {
      const url = new URL(route.request().url());
      const unreadOnly = url.searchParams.get('unread_only') === 'true';
      const items = notifications.filter((n) => !unreadOnly || !n.read_at);
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', items, limit: 20, offset: 0 }) });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflow-notifications\/(nt-j89-sla|nt-j89-budget)\/read$/, async (route) => {
      const id = route.request().url().split('/').slice(-2, -1)[0];
      const row = notifications.find((n) => n.id === id);
      if (row) row.read_at = NOW;
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, notification: row }) });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情。先读一次成本基线（0），保证后续「更新」有对照。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /调度通知演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-cost-panel')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('wf-cost-load').click();
    await expect(page.getByTestId('wf-cost-total')).toContainText('$0.0000', { timeout: 30_000 });
    await expect(page.getByTestId('wf-cost-series')).toHaveCount(0);

    // ① 创建调度 → 立即运行。
    await page.getByTestId('wf-sm-tab-schedule').click();
    await expect(page.getByTestId('wf-sm-tab-schedule')).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('button', { name: '新建调度' }).click();
    await page.getByRole('textbox', { name: '表达式' }).fill('0 2 * * *');
    await page.getByRole('button', { name: '保存' }).click();
    const row = page.getByTestId('wf-schedule-row');
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row).toContainText('0 2 * * *');
    await page.getByRole('button', { name: new RegExp(`立即运行 ${SCHEDULE_ID}`) }).click();
    await expect(page.getByText(new RegExp(`已触发运行 ${RUN_ID}`))).toBeVisible({ timeout: 30_000 });
    expect(runNowCount).toBe(1);

    // ② 指标入账：run_count 0→1。
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-metric-runs')).toHaveText('1', { timeout: 30_000 });
    await expect(page.getByTestId('wf-metric-rate')).toContainText('100%');

    // ③ 声明 SLA：最大时长判据 → 状态违约披露 + 达成率环可读。
    await page.getByTestId('wf-sla-duration-input').fill('300000');
    await page.getByTestId('wf-sla-create').click();
    await expect(page.getByTestId('wf-sla-list')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-sla-state-wsla-j89')).toContainText('违约');
    await page.getByTestId('wf-sla-load').click();
    await expect(page.getByTestId('wf-sla-ring')).toHaveAttribute('aria-label', /50%/, { timeout: 30_000 });

    // ④ 创建预算阈值（opt-in 暂停）→ 阈值事件与进度入账。
    await page.getByLabel('预算阈值（micro-USD）').fill('10000000');
    await page.getByTestId('wf-cost-pause-optin').check();
    await page.getByTestId('wf-cost-budget-create').click();
    await expect(page.getByTestId('wf-cost-budget')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-cost-progress')).toHaveAttribute('aria-valuenow', '50');
    await expect(page.getByTestId('wf-cost-events')).toContainText('$12.0000');
    expect(budgetBodies[0]).toEqual({
      scope: 'workflow',
      threshold_micro_usd: 10_000_000,
      workflow_id: WF_ID,
      pause_scheduling: true,
      usage_scope: 'workflow_runs',
    });

    // ⑤ 通知清单出现 typed 事件，逐条标记已读，未读过滤清空。
    await page.getByTestId('wf-notifications-load').click();
    await expect(page.getByTestId('wf-notifications-list')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-notification-type-nt-j89-sla')).toContainText('SLA 违约');
    await expect(page.getByTestId('wf-notification-type-nt-j89-budget')).toContainText('预算超阈值');
    await page.getByTestId('wf-notification-read-nt-j89-sla').click();
    await expect(page.getByTestId('wf-notification-read-nt-j89-sla')).toHaveCount(0, { timeout: 30_000 });
    await page.getByTestId('wf-notification-read-nt-j89-budget').click();
    await expect(page.getByTestId('wf-notification-read-nt-j89-budget')).toHaveCount(0, { timeout: 30_000 });
    await page.getByTestId('wf-notifications-unread').check();
    await expect(page.getByTestId('wf-notifications-empty')).toBeVisible({ timeout: 30_000 });

    // ⑥ 运行成本视图更新：同一面板从 $0/无序列点 更新为 $5/1 点。
    await page.getByTestId('wf-cost-load').click();
    await expect(page.getByTestId('wf-cost-total')).toContainText('$5.0000', { timeout: 30_000 });
    await expect(page.getByTestId('wf-cost-total')).toContainText('provider');
    await expect(page.getByTestId('wf-cost-series')).toContainText('1');

    expect(createdSchedules.length).toBe(1);
    expect(pageErrors).toEqual([]);
  });
});
