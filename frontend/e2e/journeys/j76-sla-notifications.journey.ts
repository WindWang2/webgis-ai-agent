/** Journey 76 — 工作流运行时 v6：运行 SLA 监控与通知（ADR-0341
 * WP4/WP5）。旅程面：指标面板内嵌 wf-sla-panel（创建 SLA → 达成率环）
 * + wf-notifications-panel（sla_breached 通知 → 已读标记 → 未读清空；
 * sla_recovered typed 通知在账）。API-first 腿：SLA 达成率端点 +
 * 预算口径切换 payload（WP2 usage_scope）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-13T00:00:00Z';

const workflowDetail = {
  id: 'wf-j76',
  project_id: 'p-j',
  name: 'SLA 演示流',
  description: 'SLA/notification journey demo',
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
  created_from_session: 's-j76',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: 'wf-j76', project_id: 'p-j', name: 'SLA 演示流',
  description: workflowDetail.description, version: 1, step_count: 1,
  created_at: NOW, updated_at: NOW,
};

test.describe('journey-76 运行 SLA 与通知 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('创建 SLA → 达成率 → sla_breached 通知 → 已读 → recovered 在账', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j76\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j76$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j76\/metrics(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          workflow_id: 'wf-j76', run_count: 4, success_rate: 0.75,
          p50_ms: 1200, p95_ms: 2400, reuse_hit_rate: null,
          failure_reasons: [], window_days: 30, bucket: 'day', series: [],
          cost_total_micro_usd: null, cost_source: null,
          // v6 additive：SLA 达成率（4 终态 run 全判据通过）。
          sla_compliance_rate: 1.0, sla_evaluated_runs: 4, sla_count: 1,
          sla_breach_reasons: {},
        }),
      }));

    // SLA 面（有状态：创建后清单在账；达成率端点 100%）。
    let slaCreated = false;
    const SLA = {
      id: 'wsla-j76', scope: 'workflow', project_id: 'p-j', workflow_id: 'wf-j76',
      max_duration_ms: 600_000, min_success_rate: null, max_queue_minutes: null,
      enabled: true, last_state: 'breached', last_evaluated_run_id: 'run-j76-3',
      last_evaluated_at: NOW, created_by: 'u-j76',
      created_at: NOW, updated_at: NOW,
    };
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/workflow-slas(\?.*)?$/, async (route) => {
      if (route.request().method() === 'POST') {
        slaCreated = true;
        return route.fulfill({
          status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, sla: SLA }),
        });
      }
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', slas: slaCreated ? [SLA] : [] }),
      });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/workflow-sla-compliance(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true, project_id: 'p-j', window_days: 30,
          sla_count: slaCreated ? 1 : 0, evaluated_runs: slaCreated ? 4 : 0,
          compliant_runs: slaCreated ? 4 : 0, rate: slaCreated ? 1.0 : null,
          breach_reasons: {},
        }),
      }));

    // 通知面（有状态：sla_breached 未读 → 已读后未读清空；recovered 在账）。
    let read = false;
    const notifications = [
      { id: 'nt-1', project_id: 'p-j', type: 'sla_breached', payload: { sla_id: 'wsla-j76', violations: ['max_duration_ms'] }, read_at: '', read_by: null, created_at: NOW },
      { id: 'nt-2', project_id: 'p-j', type: 'sla_recovered', payload: { sla_id: 'wsla-j76', violations: [] }, read_at: '', read_by: null, created_at: NOW },
    ];
    await page.route(/\/api\/v1\/projects\/p-j\/workflow-notifications(\?.*)?$/, async (route) => {
      const url = route.request().url();
      const unreadOnly = url.includes('unread_only=true');
      const items = notifications.filter(() => (unreadOnly && read ? false : true));
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', items, limit: 20, offset: 0 }),
      });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflow-notifications\/nt-1\/read$/, async (route) => {
      read = true;
      notifications[0].read_at = NOW;
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, notification: notifications[0] }),
      });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情 → 指标子标签（j72 同路径；SLA/通知面板内嵌）。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /SLA 演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-sla-panel')).toBeVisible({ timeout: 30_000 });

    // ① 创建 SLA（最大时长判据）→ 清单行 + 状态违约披露。
    await page.getByTestId('wf-sla-duration-input').fill('600000');
    await page.getByTestId('wf-sla-create').click();
    await expect(page.getByTestId('wf-sla-list')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-sla-state-wsla-j76')).toContainText('违约');

    // ② 达成率环（100%）。
    await page.getByTestId('wf-sla-load').click();
    await expect(page.getByTestId('wf-sla-ring')).toHaveAttribute('aria-label', /100%/, { timeout: 30_000 });

    // ③ 通知清单：sla_breached 未读行 + recovered 在账 → 标记已读 → 未读过滤清空。
    await expect(page.getByTestId('wf-notifications-panel')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('wf-notifications-load').click();
    await expect(page.getByTestId('wf-notifications-list')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-notification-type-nt-1')).toContainText('SLA 违约');
    await expect(page.getByTestId('wf-notification-type-nt-2')).toContainText('SLA 恢复');
    await page.getByTestId('wf-notification-read-nt-1').click();
    await expect(page.getByTestId('wf-notifications-list')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('wf-notifications-unread').check();
    await expect(page.getByTestId('wf-notifications-empty')).toBeVisible({ timeout: 30_000 });

    // ④ API-first 腿：统一预算口径切换 payload（WP2 usage_scope；
    //    chat_sessions 口径 = 项目级预算承载）。
    const budgetBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/budgets$/, async (route) => {
      if (route.request().method() === 'POST') {
        budgetBodies.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>);
        return route.fulfill({
          status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, budget: { id: 'wbud-j76' } }),
        });
      }
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', budgets: [] }),
      });
    });
    await page.getByTestId('wf-cost-usage-scope').selectOption('chat_sessions');
    await page.getByLabel('预算阈值（micro-USD）').fill('16000000');
    await page.getByTestId('wf-cost-budget-create').click();
    await expect(page.getByTestId('wf-cost-note')).toContainText('预算已创建', { timeout: 30_000 });
    expect(budgetBodies[0]).toEqual({
      scope: 'project',
      threshold_micro_usd: 16_000_000,
      workflow_id: null,
      pause_scheduling: false,
      usage_scope: 'chat_sessions',
    });

    expect(pageErrors).toEqual([]);
  });
});
