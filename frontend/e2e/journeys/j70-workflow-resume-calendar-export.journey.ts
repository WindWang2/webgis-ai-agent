/** Journey 70 — 工作流运行时 v4：失败 run → run inspector「从此节点续跑」
 * （UI 入口）→ 调度日历预览 → 工作流包导出 JSON（mock 档；ADR-0336）。
 *
 * 旅程面：RecoveryActions 失败节点选择 + 两段确认（WP5 from_node UI 入口，
 * 无锚点「续跑」按钮语义不变的并存入口）+ 调度面板「日历」子标签
 * （WP7 preview + 人话行）+ 工作流包导出（WP8 端点——UI 不设导出按钮，
 * 本腿经页面 fetch 直驱 mock 路由并断言 bundle 形状与 secret 红线，
 * j68 resume 腿同款先例）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-10T00:00:00Z';

const workflowDetail = {
  id: 'wf-j70',
  project_id: 'p-j',
  name: '日历演示流',
  description: 'Resume/calendar/export journey demo',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/demo.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
      {
        step_id: 'step_2', tool_name: 't_process',
        args_template: {}, input_bindings: { src: 'step_1.output' },
        dependencies: ['step_1'],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: {},
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j70',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: 'wf-j70', project_id: 'p-j', name: '日历演示流',
  description: workflowDetail.description, version: 1, step_count: 2,
  created_at: NOW, updated_at: NOW,
};

function runDetail(status: 'failed' | 'completed', id = 'run-j70') {
  return {
    id, workflow_id: 'wf-j70', workflow_version: 1, project_id: 'p-j',
    status,
    parent_run_id: id === 'run-j70-c' ? 'run-j70' : null,
    resume_from_node: id === 'run-j70-c' ? 'step_2' : null,
    input_bindings: {}, input_dataset_fingerprints: {},
    execution_trace: [
      { step_id: 'step_1', tool_name: 't_load', status: 'success', duration_seconds: 0.2 },
    ],
    outputs: {}, cost_perf_summary: { total_steps: 2 },
    completed_steps: status === 'completed' ? ['step_1', 'step_2'] : ['step_1'],
    run_manifest: {
      graph_fingerprint: 'gf-j70',
      // WP5 UI 候选源：run_manifest.steps 的 failed 状态（failedStepsOf）。
      steps: [
        { step_id: 'step_1', tool_name: 't_load', status: 'success', args: {} },
        { step_id: 'step_2', tool_name: 't_process', status: 'failed', args: {} },
      ],
      artifacts: [],
    },
    error_message: status === 'failed' ? 'step_2 exploded' : null,
    created_at: NOW,
  };
}

const SCHEDULE = {
  id: 'wsched_j70', workflow_id: 'wf-j70', project_id: 'p-j',
  kind: 'cron', expr: '30 9 * * 1-5', timezone: 'Asia/Shanghai',
  misfire: 'skip', inputs_json: {}, enabled: true,
  next_run_at: '2026-12-11T01:30:00Z', last_run_at: null, last_run_id: null,
  created_by: 'alice', created_at: NOW,
};

test.describe('journey-70 工作流续跑 UI/日历/导出 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('失败 → 从此节点续跑（UI）→ 调度日历 → 导出包 JSON', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j70\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    // runs 列表：失败 run 在列（run inspector 入口）。
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          items: [{
            id: 'run-j70', workflow_id: 'wf-j70', workflow_version: 1,
            project_id: 'p-j', status: 'failed',
            error_message: 'step_2 exploded',
            completed_steps: ['step_1'],
            created_at: NOW,
          }],
          total: 1, limit: 20, offset: 0, has_more: false,
        }),
      }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j70$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));

    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-j70$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runDetail('failed')) }));

    // WP5 from_node 续跑（UI 驱动）：from_node 必须 = step_2。
    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-j70\/resume$/, async (route) => {
      const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
      if (body.from_node !== 'step_2') {
        return route.fulfill({
          status: 422, contentType: 'application/json',
          body: JSON.stringify({ data: { code: 'NODE_NOT_FOUND' } }),
        });
      }
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(runDetail('completed', 'run-j70-c')),
      });
    });

    // WP7 调度日历：调度列表 + preview。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j70\/schedules$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [SCHEDULE], total: 1 }),
      }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j70\/schedules\/wsched_j70\/preview(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          schedule_id: 'wsched_j70', kind: 'cron', expr: '30 9 * * 1-5',
          timezone: 'Asia/Shanghai', count: 3,
          items: [
            { slot: '2026-12-11T01:30:00', local: '2026-12-11T09:30:00+08:00' },
            { slot: '2026-12-14T01:30:00', local: '2026-12-14T09:30:00+08:00' },
            { slot: '2026-12-15T01:30:00', local: '2026-12-15T09:30:00+08:00' },
          ],
          describe: {
            kind: 'cron', minute: [30], hour: [9],
            day_of_month: Array.from({ length: 31 }, (_, i) => i + 1),
            month: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
            day_of_week: [1, 2, 3, 4, 5],
            minute_all: false, hour_all: false,
            day_of_month_all: true, month_all: true, day_of_week_all: false,
          },
        }),
      }));

    // WP8 工作流包导出：bundle 形状 + secret 红线（token/secret 摘要不出包）。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/export(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true,
          bundle: {
            spec_version: 'workflow_bundle.v1',
            exported_at: NOW,
            source_project_id: 'p-j',
            workflows: [
              {
                key: 'wf-1', name: '日历演示流', description: '',
                graph_spec: workflowDetail.graph_spec,
                inputs_schema: { type: 'object' },
                is_template: false,
                graph_fingerprint: 'gf-j70-exported',
              },
            ],
            schedules: [
              { workflow_key: 'wf-1', kind: 'cron', expr: '30 9 * * 1-5',
                timezone: 'Asia/Shanghai', misfire: 'skip', inputs: {}, enabled: true },
            ],
            webhooks: [
              { workflow_key: 'wf-1', algo: 'hmac-sha256', enabled: true },
            ],
          },
        }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /日历演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();

    // 打开失败 run（runs 列表 → run inspector）。
    const runRow = page.getByRole('button', { name: /run-j70/ });
    await expect(runRow).toBeVisible({ timeout: 30_000 });
    await runRow.click();

    // ① WP5 从此节点续跑（UI）：失败节点选择 + 两段确认 → 新 run 呈现。
    const fromNodeBox = page.getByTestId('wf-resume-from-node');
    await expect(fromNodeBox).toBeVisible({ timeout: 30_000 });
    await page.getByLabel('选择失败节点').selectOption('step_2');
    const confirm = page.getByTestId('wf-resume-from-node-confirm');
    await confirm.click(); // arm
    // arm 生效的确定性信号：aria-label 切到确认文案（含节点名，初始文案
    // 「从此节点续跑」不含）。
    await expect(confirm).toHaveAttribute('aria-label', /step_2/, { timeout: 5_000 });
    // ConfirmAction 的 250ms 双击保护窗原为时间基守卫（无 DOM 信号，曾以
    // 400ms 盲等豁免登记）；组件现暴露 data-confirm-guard-passed——arm
    // 后窗口未过为 false，窗口一过翻 true。确定性等待替代固定 sleep。
    await expect(confirm).toHaveAttribute('data-confirm-guard-passed', 'true', { timeout: 5_000 });
    // 点击前复核仍处确认态（review P3-3：病态慢下 3s 自动还原会让守卫
    // 属性翻回「未 arm = true」的二义值；aria-label 复核保证此刻语义仍是
    // confirm 而非重新 arm）。
    await expect(confirm).toHaveAttribute('aria-label', /step_2/, { timeout: 5_000 });
    await confirm.click(); // confirm（两段式）
    // withActionLock 跳转新 run（runDetail('completed', 'run-j70-c')）。
    await expect(page.getByText('run-j70-c').first()).toBeVisible({ timeout: 30_000 });

    // ② WP7 调度日历：进调度面板 → 切「日历」子标签 → 人话行 + 3 条预览时刻。
    // （续跑后 withActionLock 停在 run 视图；回工作流详情 → 调度 tab。）
    await page.getByRole('button', { name: '返回运行列表' }).click();
    await page.getByTestId('wf-sm-tab-schedule').click();
    await page.getByTestId('wf-schedule-tab-calendar').click();
    await expect(page.getByTestId('wf-schedule-calendar')).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('wf-calendar-schedule-select').selectOption('wsched_j70');
    const humanized = page.getByTestId('wf-calendar-humanized');
    await expect(humanized).toContainText('30 9 * * 1-5', { timeout: 30_000 });
    await expect(humanized).toContainText('Asia/Shanghai');
    const calendarRows = page.getByTestId('wf-calendar-row');
    await expect(calendarRows).toHaveCount(3);

    // ③ WP8 工作流包导出（端点腿；断言形状 + secret 红线）。
    const exportResult = await page.evaluate(async () => {
      const res = await fetch('/api/v1/projects/p-j/workflows/export');
      return { status: res.status, body: (await res.json()) as Record<string, unknown> };
    });
    expect(exportResult.status).toBe(200);
    const bundle = exportResult.body.bundle as Record<string, unknown>;
    expect(bundle.spec_version).toBe('workflow_bundle.v1');
    const blob = JSON.stringify(exportResult.body);
    expect(blob).not.toContain('deadbeefsecret'); // secret 摘要不出包（红线）

    expect(pageErrors).toEqual([]);
    console.log('J70_MOCK_MEASUREMENTS ' + JSON.stringify({
      resumeFromNode: 'step_2',
      calendarRows: 3,
      bundleVersion: bundle.spec_version,
      exportedWorkflows: (bundle.workflows as unknown[] | undefined)?.length ?? 0,
    }));
  });
});
