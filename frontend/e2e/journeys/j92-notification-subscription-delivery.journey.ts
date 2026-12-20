/** Journey 92 — 通知出站订阅与投递（ADR-0356）。
 * 新建订阅并通过握手（明文密钥一次显示 + 已验证/已启用入行）→ 触发一次
 * 预算阈值事件（投递记录出现 success）→ 手动重投后记录新增一条。
 * mock 档：订阅/投递 API 全部为有状态旅程内联 stub。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-19T00:00:00Z';
const WF_ID = 'wf-j92';
const SUB_ID = 'wfns_j92';
const SECRET = 'j92-plaintext-secret-hex';

const workflowDetail = {
  id: WF_ID,
  project_id: 'p-j',
  name: '订阅投递演示流',
  description: 'Notification subscription/delivery journey demo',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/j92.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: {},
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j92',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: WF_ID, project_id: 'p-j', name: '订阅投递演示流',
  description: workflowDetail.description, version: 1, step_count: 1,
  created_at: NOW, updated_at: NOW,
};

function subscriptionRow(overrides: Record<string, unknown> = {}) {
  return {
    id: SUB_ID,
    project_id: 'p-j',
    workflow_id: null,
    channel: 'webhook',
    target_url: 'https://hooks.example.com/j92',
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
    notification_id: 'nt-j92-budget',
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

test.describe('journey-92 通知出站订阅与投递 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('新建订阅并通过握手 → 预算阈值事件投递成功 → 手动重投新增记录', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 工作流四件套（j89 同路径）─────────────────────────────────
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j92\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(new RegExp(`/api/v1/projects/p-j/workflows/${WF_ID}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }) }));

    // ── 指标/SLA/成本面最小 stub（面板同页共存的邻面）─────────────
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

    // ── 订阅面：有状态 CRUD stub。创建即握手通过（verified+enabled），
    //    明文密钥仅此 201 响应回吐一次。────────────────────────────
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

    // ── 投递面：预算阈值事件触发前为空；触发后一条 success；
    //    手动重投后新增一条 pending（最新在前）。─────────────────
    let eventFired = false;
    let redelivered = false;
    const deliveriesPayload = () => {
      const items = [];
      if (redelivered) items.push(deliveryRow('wfnd_j92_r2', 'pending', 0));
      if (eventFired) items.push(deliveryRow('wfnd_j92_r1', 'success', 1));
      return { success: true, items };
    };
    await page.route(new RegExp(`/api/v1/projects/p-j/notification-subscriptions/${SUB_ID}/deliveries(\\?.*)?$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(deliveriesPayload()) }));
    await page.route(/\/api\/v1\/projects\/p-j\/notification-deliveries\/wfnd_j92_r1\/redeliver$/, (route) => {
      redelivered = true;
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, delivery: deliveryRow('wfnd_j92_r1', 'pending', 0) }) });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情 → 指标 tab（通知面板段所在）。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /订阅投递演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-subscriptions-panel')).toBeVisible({ timeout: 30_000 });

    // ① 加载订阅 → 空态 → 新建（URL + 预算阈值类型）→ 握手通过。
    await page.getByTestId('wf-subscriptions-load').click();
    await expect(page.getByTestId('wf-subscriptions-empty')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('wf-subscription-url-input').fill('https://hooks.example.com/j92');
    await page.getByTestId('wf-subscription-type-budget_threshold_exceeded').check();
    await page.getByTestId('wf-subscription-create').click();

    // 握手通过：明文密钥一次显示 + 行内已验证/已启用。
    await expect(page.getByTestId('wf-subscription-secret')).toContainText(SECRET, { timeout: 30_000 });
    await expect(page.getByTestId('wf-subscription-secret')).toContainText('仅显示一次');
    const row = page.getByTestId(`wf-subscription-row-${SUB_ID}`);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId(`wf-subscription-state-${SUB_ID}`)).toContainText('已验证');
    await expect(page.getByTestId(`wf-subscription-enabled-${SUB_ID}`)).toContainText('已启用');
    expect(createBodies[0]).toMatchObject({
      channel: 'webhook',
      target_url: 'https://hooks.example.com/j92',
      event_types: ['budget_threshold_exceeded'],
    });

    // ② 触发一次预算阈值事件（mock 档：事件落库即扇出投递成功）。
    eventFired = true;
    await page.getByTestId(`wf-subscription-deliveries-${SUB_ID}`).click();
    const firstDelivery = page.getByTestId('wf-delivery-row-wfnd_j92_r1');
    await expect(firstDelivery).toBeVisible({ timeout: 30_000 });
    await expect(firstDelivery).toContainText('success');

    // ③ 手动重投 → 投递记录新增一条（pending 在前）。
    await page.getByTestId('wf-delivery-redeliver-wfnd_j92_r1').click();
    await expect(page.getByTestId('wf-delivery-row-wfnd_j92_r2')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-delivery-row-wfnd_j92_r2')).toContainText('pending');
    await expect(page.getByTestId('wf-delivery-row-wfnd_j92_r1')).toBeVisible();

    expect(pageErrors).toEqual([]);
  });
});
