/** Journey 68 — 工作流运行时 v3：创建调度 → 立即运行 → 历史台账出现 →
 * 失败续跑（from_node）→ 指标折线（mock 档；ADR-0334）。
 *
 * 旅程面：调度面板「调度/历史」子标签（WP3 台账）+ run-now 触发的
 * 失败 run 经 resume API 续跑（WP4 from_node 语义；UI 无 from_node
 * 入口——续跑腿经页面 fetch 直驱 mock 路由，血缘断言在响应体）+
 * 指标面板 run_count 折线（WP6 原生 SVG）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-08T00:00:00Z';

const workflowDetail = {
  id: 'wf-j68',
  project_id: 'p-j',
  name: '续跑演示流',
  description: 'Resume/history journey demo',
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
  created_from_session: 's-j68',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: 'wf-j68', project_id: 'p-j', name: '续跑演示流',
  description: workflowDetail.description, version: 1, step_count: 2,
  created_at: NOW, updated_at: NOW,
};

function runDetail(status: 'failed' | 'completed', id = 'run-j68') {
  return {
    id, workflow_id: 'wf-j68', workflow_version: 1, project_id: 'p-j',
    status,
    parent_run_id: id === 'run-j68-c' ? 'run-j68' : null,
    resume_from_node: id === 'run-j68-c' ? 'step_2' : null,
    input_bindings: {}, input_dataset_fingerprints: {},
    execution_trace: [
      { step_id: 'step_1', tool_name: 't_load', status: 'success', duration_seconds: 0.2 },
    ],
    outputs: {}, cost_perf_summary: { total_steps: 2 },
    completed_steps: status === 'completed' ? ['step_1', 'step_2'] : ['step_1'],
    run_manifest: {
      graph_fingerprint: 'gf-j68',
      steps: [{ step_id: 'step_1', tool_name: 't_load', status: 'success', args: {} }],
      artifacts: [],
    },
    error_message: status === 'failed' ? 'step_2 exploded' : null,
    created_at: NOW,
  };
}

test.describe('journey-68 工作流续跑与执行历史 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('创建调度 → 立即运行 → 历史台账 → from_node 续跑 → 指标折线', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j68\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j68$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));

    // 有状态：调度创建 + run-now（首跑失败，模拟可续跑面）。
    const createdSchedules: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j68\/schedules$/, async (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify({ items: createdSchedules, total: createdSchedules.length }),
        });
      }
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        const schedule = {
          id: 'wsched_j68', workflow_id: 'wf-j68', project_id: 'p-j',
          kind: body.kind ?? 'cron', expr: body.expr ?? '*/10 * * * *',
          timezone: body.timezone ?? 'UTC', misfire: body.misfire ?? 'skip',
          inputs_json: body.inputs ?? {}, enabled: true,
          next_run_at: '2026-12-08T00:10:00Z', last_run_at: null, last_run_id: null,
          created_by: 'alice', created_at: NOW,
        };
        createdSchedules.push(schedule);
        return route.fulfill({
          status: 201, contentType: 'application/json',
          body: JSON.stringify({ schedule, run_id: null, run_error: null }),
        });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });

    let runNowCount = 0;
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j68\/schedules\/wsched_j68\/run-now$/, async (route) => {
      runNowCount += 1;
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          schedule: { ...createdSchedules[0], last_run_at: NOW, last_run_id: 'run-j68' },
          run_id: 'run-j68', run_error: null,
        }),
      });
    });

    // WP3 历史台账（有状态）：run-now 后一行（failed），续跑后一行（triggered）。
    let resumed = false;
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j68\/schedules\/wsched_j68\/runs(\?.*)?$/, (route) => {
      const items = [
        ...(resumed ? [{
          id: 2, schedule_id: 'wsched_j68', slot: '2026-12-08T00:00:30',
          run_id: 'run-j68-c', status: 'triggered', triggered_at: NOW, error_code: null,
        }] : []),
        {
          id: 1, schedule_id: 'wsched_j68', slot: '2026-12-08T00:00:00',
          run_id: 'run-j68', status: 'failed', triggered_at: NOW, error_code: 'TRIGGER_FAILED',
        },
      ];
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items, total: items.length, limit: 10, offset: 0 }),
      });
    });

    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-j68$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runDetail('failed')) }));

    // WP4 from_node 续跑（页面 fetch 直驱；mock 档路由拦截无需鉴权头）。
    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-j68\/resume$/, async (route) => {
      const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
      if (body.from_node !== 'step_2') {
        return route.fulfill({
          status: 422, contentType: 'application/json',
          body: JSON.stringify({ data: { code: 'NODE_NOT_FOUND' } }),
        });
      }
      resumed = true;
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(runDetail('completed', 'run-j68-c')),
      });
    });

    // WP6 指标（含时间序列 series）。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j68\/metrics(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          workflow_id: 'wf-j68',
          run_count: runNowCount + (resumed ? 1 : 0),
          success_rate: resumed ? 0.5 : runNowCount > 0 ? 0 : null,
          p50_ms: runNowCount > 0 ? 200 : null,
          p95_ms: runNowCount > 0 ? 400 : null,
          reuse_hit_rate: null,
          failure_reasons: [],
          window_days: 30,
          bucket: 'day',
          series: [
            { bucket_start: '2026-12-06T00:00:00', run_count: 0, success_rate: null, p50_ms: null, p95_ms: null, reuse_hit_rate: null },
            { bucket_start: '2026-12-07T00:00:00', run_count: resumed ? 2 : 1, success_rate: resumed ? 0.5 : 0, p50_ms: 200, p95_ms: 400, reuse_hit_rate: null },
            { bucket_start: '2026-12-08T00:00:00', run_count: 0, success_rate: null, p50_ms: null, p95_ms: null, reuse_hit_rate: null },
          ],
        }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /续跑演示流/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();

    // ① 创建 cron 调度。
    const scheduleTab = page.getByTestId('wf-sm-tab-schedule');
    await expect(scheduleTab).toBeVisible({ timeout: 30_000 });
    await page.getByRole('button', { name: '新建调度' }).click();
    const exprInput = page.getByRole('textbox', { name: '表达式' });
    await exprInput.fill('*/10 * * * *');
    await page.getByRole('button', { name: '保存' }).click();
    const row = page.getByTestId('wf-schedule-row');
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row).toContainText('*/10 * * * *');

    // ② 立即运行（mock：首跑失败）→ 通知含 run id。
    await page.getByRole('button', { name: /立即运行 wsched_j68/ }).click();
    await expect(page.getByText(/已触发运行 run-j68/)).toBeVisible({ timeout: 30_000 });
    expect(runNowCount).toBe(1);

    // ③ 切「历史」子标签 → 台账行出现（slot + 失败徽标 + error_code）。
    await page.getByTestId('wf-schedule-tab-history').click();
    const historyRow = page.getByTestId('wf-history-row').first();
    await expect(historyRow).toBeVisible({ timeout: 30_000 });
    await expect(historyRow).toContainText('2026-12-08T00:00:00');
    await expect(page.getByText('TRIGGER_FAILED')).toBeVisible();

    // ④ from_node 续跑：血缘入账（parent_run_id）+ 子 run 记锚点。
    const resumeResult = await page.evaluate(async () => {
      const res = await fetch('/api/v1/projects/p-j/runs/run-j68/resume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ from_node: 'step_2' }),
      });
      return { status: res.status, body: (await res.json()) as Record<string, unknown> };
    });
    expect(resumeResult.status).toBe(200);
    expect(resumeResult.body.parent_run_id).toBe('run-j68');
    expect(resumeResult.body.resume_from_node).toBe('step_2');

    // ⑤ 切「指标」标签 → 运行数折线（原生 SVG polyline）。
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-metric-runs')).toHaveText('2', { timeout: 30_000 });
    await expect(page.getByTestId('wf-metrics-series-line')).toBeVisible({ timeout: 30_000 });
    const lineSvg = page.getByTestId('wf-metrics-series').locator('svg');
    await expect(lineSvg).toHaveAttribute('role', 'img');

    expect(pageErrors).toEqual([]);
    console.log('J68_MOCK_MEASUREMENTS ' + JSON.stringify({
      schedulesCreated: createdSchedules.length,
      runNowCount,
      resumed: resumed,
      historyRows: resumed ? 2 : 1,
      metricRunCount: runNowCount + (resumed ? 1 : 0),
    }));
  });
});
