/** Journey 64 — 工作流定时调度：创建调度 → 立即运行 → 指标更新
 * （mock 档；ADR-0331）。
 *
 * 旅程面：工作流详情的「调度 / 指标」标签组——新建 cron 调度（前端
 * 即时校验 → 保存）→ 行内「立即运行」拿到 run id → 切「指标」标签
 * 看到运行数从 0 → 1（mock 有状态计数）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-06T00:00:00Z';

const workflowDetail = {
  id: 'wf-j64',
  project_id: 'p-j',
  name: '夜间批处理',
  description: 'Scheduled workflow demo',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/nightly.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: {},
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j64',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: 'wf-j64', project_id: 'p-j', name: '夜间批处理',
  description: workflowDetail.description, version: 1, step_count: 1,
  created_at: NOW, updated_at: NOW,
};

function runDetail(status: 'running' | 'completed') {
  return {
    id: 'run-j64', workflow_id: 'wf-j64', workflow_version: 1, project_id: 'p-j',
    status,
    input_bindings: {}, input_dataset_fingerprints: {},
    execution_trace: [
      { step_id: 'step_1', tool_name: 't_load', status: 'success', duration_seconds: 0.3 },
    ],
    outputs: {}, cost_perf_summary: { total_steps: 1, total_duration_seconds: 0.3 },
    completed_steps: status === 'completed' ? ['step_1'] : [],
    run_manifest: {
      graph_fingerprint: 'gf-j64',
      steps: [{ step_id: 'step_1', tool_name: 't_load', status: 'success', args: {} }],
      artifacts: [],
    },
    created_at: NOW,
  };
}

test.describe('journey-64 工作流调度与指标 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('创建调度 → 立即运行 → 指标更新（run_count 0 → 1）', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // 旅程档：工作流 / 修订 / 运行列表（与 j62 同款零后端 mock）。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j64\/revisions/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j64$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));

    // 调度面（有状态）：POST 创建后 GET 返回该行。
    const createdSchedules: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j64\/schedules$/, async (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify({ items: createdSchedules, total: createdSchedules.length }),
        });
      }
      if (route.request().method() === 'POST') {
        const body = JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>;
        const schedule = {
          id: 'wsched_j64', workflow_id: 'wf-j64', project_id: 'p-j',
          kind: body.kind ?? 'cron', expr: body.expr ?? '0 2 * * *',
          timezone: body.timezone ?? 'UTC', misfire: body.misfire ?? 'skip',
          inputs_json: body.inputs ?? {}, enabled: true,
          next_run_at: '2026-12-07T02:00:00Z', last_run_at: null, last_run_id: null,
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

    // run-now（有状态）→ 触发 run-j64。
    let runNowCount = 0;
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j64\/schedules\/wsched_j64\/run-now$/, async (route) => {
      runNowCount += 1;
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          schedule: {
            ...createdSchedules[0], last_run_at: NOW, last_run_id: 'run-j64',
          },
          run_id: 'run-j64', run_error: null,
        }),
      });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-j64$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runDetail('completed')) }));

    // 指标面（有状态）：run-now 之前 run_count=0，之后 1。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j64\/metrics(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          workflow_id: 'wf-j64',
          run_count: runNowCount,
          success_rate: runNowCount > 0 ? 1.0 : null,
          p50_ms: runNowCount > 0 ? 300 : null,
          p95_ms: runNowCount > 0 ? 300 : null,
          reuse_hit_rate: null,
          failure_reasons: [],
          window_days: 30,
        }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流详情。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /夜间批处理/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();

    // 「调度」标签默认激活 → 新建 cron 调度。
    const scheduleTab = page.getByTestId('wf-sm-tab-schedule');
    await expect(scheduleTab).toBeVisible({ timeout: 30_000 });
    await expect(scheduleTab).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('button', { name: '新建调度' }).click();
    const exprInput = page.getByRole('textbox', { name: '表达式' });
    await exprInput.fill('0 2 * * *');
    await page.getByRole('button', { name: '保存' }).click();
    const row = page.getByTestId('wf-schedule-row');
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row).toContainText('0 2 * * *');
    await expect(row).toContainText('下次运行');

    // 立即运行 → 通知含 run id。
    await page.getByRole('button', { name: /立即运行 wsched_j64/ }).click();
    await expect(page.getByText(/已触发运行 run-j64/)).toBeVisible({ timeout: 30_000 });
    expect(runNowCount).toBe(1);

    // 切「指标」标签 → 运行数 1（键盘也可达：ArrowRight 同效，这里点选）。
    await page.getByTestId('wf-sm-tab-metrics').click();
    await expect(page.getByTestId('wf-metric-runs')).toHaveText('1', { timeout: 30_000 });
    await expect(page.getByTestId('wf-metric-rate')).toContainText('100%');

    expect(pageErrors).toEqual([]);
    console.log('J64_MOCK_MEASUREMENTS ' + JSON.stringify({
      schedulesCreated: createdSchedules.length,
      runNowCount,
      metricRunCount: runNowCount,
    }));
  });
});
