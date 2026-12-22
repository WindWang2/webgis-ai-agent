/** Journey 93 — 投递健康与按工作流匹配（ADR-0359）。
 * 新建订阅并通过握手（workflow 维度过滤）→ 预算阈值事件被按工作流匹配
 * 并投递成功 → 投递健康区显示成功率 → 模拟一次失败后出现下次重试时间
 * 与原因码。mock 档：订阅/投递/健康 API 全部为有状态旅程内联 stub。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-20T00:00:00Z';
const WF_ID = 'wf-j93';
const SUB_ID = 'wfns_j93';
const SECRET = 'j93-plaintext-secret-hex';

const workflowDetail = {
  id: WF_ID,
  project_id: 'p-j',
  name: '投递健康演示流',
  description: 'Delivery health journey demo',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/j93.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: {},
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j93',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: WF_ID, project_id: 'p-j', name: '投递健康演示流',
  description: workflowDetail.description, version: 1, step_count: 1,
  created_at: NOW, updated_at: NOW,
};

function subscriptionRow(overrides: Record<string, unknown> = {}) {
  return {
    id: SUB_ID,
    project_id: 'p-j',
    workflow_id: WF_ID, // workflow 维度过滤（ADR-0359 匹配纠错面）
    channel: 'webhook',
    target_url: 'https://hooks.example.com/j93',
    event_types: ['budget_threshold_exceeded'],
    severities: [],
    enabled: true,
    handshake_state: 'verified',
    handshake_attempted_at: NOW,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function deliveryRow(id: string, status: string, attemptCount: number, overrides: Record<string, unknown> = {}) {
  return {
    id,
    subscription_id: SUB_ID,
    notification_id: 'nt-j93-budget',
    status,
    attempt_count: attemptCount,
    last_reason_code: status === 'success' ? 'ok' : null,
    last_http_status: status === 'success' ? 200 : null,
    last_error: null,
    delivered_at: status === 'success' ? NOW : '',
    next_attempt_at: '',
    created_at: NOW,
    ...overrides,
  };
}

function healthRow(overrides: Record<string, unknown> = {}) {
  return {
    subscription_id: SUB_ID,
    target_url: 'https://hooks.example.com/j93',
    enabled: true,
    handshake_state: 'verified',
    window: 0,
    success_count: 0,
    success_rate: null,
    last_failure_reason: null,
    stuck_delivering: 0,
    next_retry_at: null,
    ...overrides,
  };
}

test.describe('journey-93 投递健康与按工作流匹配 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('订阅握手通过 → 预算事件按工作流匹配投递 → 健康区成功率 → 失败后重试时间与原因码', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 工作流四件套（j92 同路径）─────────────────────────────────
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j93\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }) }));

    // ── 指标/SLA/成本/通知面最小 stub ─────────────────────────────
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}/metrics(\\?.*)?$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        workflow_id: WF_ID, run_count: 0, success_rate: null, p50_ms: null, p95_ms: null,
        reuse_hit_rate: null, failure_reasons: [], window_days: 30, bucket: 'day', series: [],
        cost_total_micro_usd: 0, cost_source: null,
        sla_compliance_rate: null, sla_evaluated_runs: 0, sla_count: 0, sla_breach_reasons: {},
      }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/workflow-slas(\?.*)?$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', slas: [] }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/workflow-sla-compliance(\?.*)?$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        success: true, project_id: 'p-j', window_days: 30, sla_count: 0, evaluated_runs: 0,
        compliant_runs: 0, rate: null, breach_reasons: {},
      }) }));
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}/costs(\\?.*)?$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        success: true, workflow_id: WF_ID, window_days: 30, cost_total_micro_usd: 0,
        cost_source: null, runs_materialized: 0, series: [], budgets: [], threshold_events: [],
      }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflow-notifications(\?.*)?$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', items: [], limit: 20, offset: 0 }) }));

    // ── 订阅面：有状态 CRUD stub；创建即握手通过；请求体带 workflow 维度。
    let created = false;
    const createBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/notification-subscriptions$/, async (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ success: true, project_id: 'p-j', items: created ? [subscriptionRow()] : [] }) });
      }
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        createBodies.push(body);
        created = true;
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, subscription: subscriptionRow(), secret: SECRET }) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });

    // ── 投递面：事件触发前为空 → success 一条；失败模拟后一条 retrying。
    let eventFired = false;
    let failureSimulated = false;
    const deliveriesPayload = () => {
      const items = [];
      if (failureSimulated) items.push(deliveryRow('wfnd_j93_r2', 'retrying', 2, {
        last_reason_code: 'http_error', last_http_status: 500,
        next_attempt_at: '2026-12-20T00:02:00Z',
      }));
      if (eventFired) items.push(deliveryRow('wfnd_j93_r1', 'success', 1));
      return { success: true, items };
    };
    await page.route(new RegExp(`/api/v1/projects/p-j/notification-subscriptions/${SUB_ID}/deliveries(\\?.*)?$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(deliveriesPayload()) }));
    await page.route(/\/api\/v1\/projects\/p-j\/notification-deliveries\/wfnd_j93_r1\/redeliver$/, (route) => {
      failureSimulated = true;
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, delivery: deliveryRow('wfnd_j93_r2', 'pending', 0) }) });
    });

    // ── 健康面：阶段化（无投递 → 100% → 失败后 50% + 原因码 + 下次重试）。
    let healthStage: 'empty' | 'delivered' | 'failed' = 'empty';
    await page.route(/\/api\/v1\/projects\/p-j\/notification-deliveries\/health(\?.*)?$/, (route) => {
      const item =
        healthStage === 'empty' ? healthRow() :
        healthStage === 'delivered' ? healthRow({
          window: 1, success_count: 1, success_rate: 1,
        }) :
        healthRow({
          window: 2, success_count: 1, success_rate: 0.5,
          last_failure_reason: 'http_error',
          next_retry_at: '2026-12-20T00:02:00Z',
        });
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', window: 20, items: [item] }) });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情 → 指标 tab（通知面板段所在）。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /投递健康演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-subscriptions-panel')).toBeVisible({ timeout: 30_000 });

    // ① 新建订阅（握手通过；工作流维度过滤由订阅行声明——载荷补齐后可匹配）。
    await page.getByTestId('wf-subscriptions-load').click();
    await expect(page.getByTestId('wf-subscriptions-empty')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('wf-subscription-url-input').fill('https://hooks.example.com/j93');
    await page.getByTestId('wf-subscription-type-budget_threshold_exceeded').check();
    await page.getByTestId('wf-subscription-create').click();
    await expect(page.getByTestId('wf-subscription-secret')).toContainText(SECRET, { timeout: 30_000 });
    const row = page.getByTestId(`wf-subscription-row-${SUB_ID}`);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId(`wf-subscription-state-${SUB_ID}`)).toContainText('已验证');

    // ② 预算阈值事件按工作流匹配并投递成功。
    eventFired = true;
    healthStage = 'delivered';
    await page.getByTestId(`wf-subscription-deliveries-${SUB_ID}`).click();
    const firstDelivery = page.getByTestId('wf-delivery-row-wfnd_j93_r1');
    await expect(firstDelivery).toBeVisible({ timeout: 30_000 });
    await expect(firstDelivery).toContainText('success');

    // ③ 投递健康区：加载 → 成功率 100%。
    await page.getByTestId('wf-health-load').click();
    const rate = page.getByTestId(`wf-health-rate-${SUB_ID}`);
    await expect(rate).toBeVisible({ timeout: 30_000 });
    await expect(rate).toContainText('100%');
    await expect(page.getByTestId(`wf-health-failure-${SUB_ID}`)).toContainText('无失败记录');

    // ④ 模拟一次失败 → 记录 retrying + 原因码；健康区出现下次重试与原因码。
    failureSimulated = true;
    healthStage = 'failed';
    await page.getByTestId('wf-delivery-redeliver-wfnd_j93_r1').click();
    const retried = page.getByTestId('wf-delivery-row-wfnd_j93_r2');
    await expect(retried).toBeVisible({ timeout: 30_000 });
    await expect(retried).toContainText('retrying');

    await page.getByTestId('wf-health-load').click();
    await expect(page.getByTestId(`wf-health-rate-${SUB_ID}`)).toContainText('50%', { timeout: 30_000 });
    await expect(page.getByTestId(`wf-health-failure-${SUB_ID}`)).toContainText('http_error');
    await expect(page.getByTestId(`wf-health-retry-${SUB_ID}`)).toContainText('2026-12-20T00:02:00Z');

    expect(createBodies[0]).toMatchObject({
      channel: 'webhook',
      target_url: 'https://hooks.example.com/j93',
      event_types: ['budget_threshold_exceeded'],
    });
    expect(pageErrors).toEqual([]);
  });
});
