/** Journey 62 — 会话编译的工作流草稿 → 编辑器画布 → 条件保存 → 编辑器内运行
 * （run-inspector 出现 → 轮询到 completed；ADR-0324 P3-7）。 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-04T00:00:00Z';

const workflowDetail = {
  id: 'wf-j62',
  project_id: 'p-j',
  name: '学校缓冲草稿',
  description: 'Compiled from successful session trace (s-j1).',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 't_load',
        args_template: { path: '/data/schools.gpkg' },
        input_bindings: {}, dependencies: [],
        output_names: ['output'], capability: null, description: '',
      },
      {
        step_id: 'step_2', tool_name: 't_buffer',
        args_template: { distance: 500 },
        input_bindings: { geojson: 'step_1.output' },
        dependencies: ['step_1'],
        output_names: ['output'], capability: null, description: '',
      },
    ],
    metadata: { compilation: { source: 'session_trace', draft: true } },
  },
  inputs_schema: { type: 'object' },
  created_from_session: 's-j1',
  created_at: NOW,
  updated_at: NOW,
};

const workflowSummary = {
  id: 'wf-j62', project_id: 'p-j', name: '学校缓冲草稿',
  description: workflowDetail.description, version: 1, step_count: 2,
  created_at: NOW, updated_at: NOW,
};

function runDetail(status: 'running' | 'completed') {
  return {
    id: 'run-62', workflow_id: 'wf-j62', workflow_version: 1, project_id: 'p-j',
    status,
    input_bindings: {}, input_dataset_fingerprints: {},
    execution_trace: [
      { step_id: 'step_1', tool_name: 't_load', status: 'success', duration_seconds: 0.4 },
      { step_id: 'step_2', tool_name: 't_buffer', status: 'success', duration_seconds: 0.6 },
    ],
    outputs: {}, cost_perf_summary: { total_steps: 2, total_duration_seconds: 1 },
    completed_steps: status === 'completed' ? ['step_1', 'step_2'] : [],
    run_manifest: {
      graph_fingerprint: 'gf-j62',
      steps: [
        { step_id: 'step_1', tool_name: 't_load', status: 'success', args: {} },
        { step_id: 'step_2', tool_name: 't_buffer', status: 'success', args: {} },
      ],
      artifacts: [],
    },
    created_at: NOW,
  };
}

test.describe('journey-62 工作流编辑器 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('打开编辑器 → 画布渲染 ≥2 节点 → 条件保存 → 编辑器内运行到完成', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // 旅程档（installJourneyStubs 之后注册 → 后者优先级更高）：
    // 工作流列表 / 详情 / 修订 / 运行，全部 mock 档零后端。
    const savedBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62\/revisions(\?|$)/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    // P3-5：条件保存（base_revision → 新修订）。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62\/revisions$/, async (route) => {
      if (route.request().method() === 'POST') {
        const raw = route.request().postData() ?? '{}';
        const body = JSON.parse(raw) as Record<string, unknown>;
        savedBodies.push(body);
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify({ ...workflowDetail, ...body, version: 2, updated_at: NOW }),
        });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    // P3-7：编辑器内运行 —— run 创建 + 轮询（第一次 running → 之后 completed）。
    let runPolls = 0;
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62\/run$/, async (route) => {
      if (route.request().method() === 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runDetail('running')) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-62$/, async (route) => {
      runPolls += 1;
      const status = runPolls >= 2 ? 'completed' : 'running';
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runDetail(status)) });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62$/, async (route) => {
      if (route.request().method() === 'PUT') {
        const raw = route.request().postData() ?? '{}';
        const body = JSON.parse(raw) as Record<string, unknown>;
        savedBodies.push(body);
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify({ ...workflowDetail, ...body, version: 2, updated_at: NOW }),
        });
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 tab → 工作流列表 → 详情 → 编辑器。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    const workflowItem = page.getByRole('button', { name: /学校缓冲草稿/ });
    await expect(workflowItem).toBeVisible({ timeout: 30_000 });
    await workflowItem.click();
    const openEditor = page.getByTestId('workflow-open-editor');
    await expect(openEditor).toBeVisible({ timeout: 30_000 });
    await openEditor.click();

    // 画布：≥2 个节点 + ref 流依赖边。
    await expect(page.getByTestId('workflow-editor-canvas')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-node-step_1')).toBeVisible();
    await expect(page.getByTestId('wf-node-step_2')).toBeVisible();
    await expect(page.getByTestId('wf-edge-step_1-step_2')).toBeAttached();
    const nodeCount = await page.getByTestId(/^wf-node-/).count();
    const edgeCount = await page.locator('svg path[data-testid^="wf-edge-"]').count();
    expect(nodeCount).toBeGreaterThanOrEqual(2);

    // 条件保存：POST revisions 携带 base_revision（2 步）→ 成功提示。
    await page.getByTestId('workflow-editor-save').click();
    await expect(page.getByTestId('workflow-editor-status')).toContainText('已保存', { timeout: 30_000 });
    expect(savedBodies).toHaveLength(1);
    expect((savedBodies[0].base_revision as number)).toBe(1);
    const steps = (savedBodies[0].graph_spec as { steps: unknown[] }).steps;
    expect(steps).toHaveLength(2);

    // P3-7：编辑器内运行 → run-inspector 出现 → 轮询到 completed。
    await page.getByTestId('workflow-editor-run').click();
    await expect(page.getByTestId('workflow-editor-run-inspector')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('workflow-editor-run-inspector')).toContainText('已完成', { timeout: 30_000 });
    expect(runPolls).toBeGreaterThanOrEqual(2);

    console.log('J62_MOCK_MEASUREMENTS ' + JSON.stringify({
      nodes: nodeCount,
      edges: edgeCount,
      savedPayloadSteps: steps.length,
      baseRevision: savedBodies[0].base_revision,
      versionAfterSave: 2,
      runPolls,
    }));
    expect(pageErrors).toEqual([]);
  });

  test('运行对比视图（并排差异表）+ 模板库页签 —— 截图存档', async ({ page }) => {
    const world = defaultWorld();
    await bootstrapMock(page, world);

    const runA = {
      id: 'run-a1', workflow_id: 'wf-j62', workflow_version: 1, project_id: 'p-j',
      status: 'completed', input_bindings: {}, input_dataset_fingerprints: {},
      execution_trace: [], outputs: {}, cost_perf_summary: {}, completed_steps: [],
      created_at: NOW,
    };
    const runB = { ...runA, id: 'run-b2', status: 'failed', error_message: 'boom' };
    const stepDiff = {
      diff: {
        run_a_id: 'run-a1', run_b_id: 'run-b2', same_workflow: true,
        steps_added: ['step_3'], steps_removed: [], steps_reordered: [],
        step_changes: [{
          step_id: 'step_1', tool_a: 't_load', tool_b: 't_load',
          status_a: 'success', status_b: 'success',
          duration_ms_a: 400, duration_ms_b: 900, duration_delta_ms: 500,
          fingerprint_a: 'af-1', fingerprint_b: 'af-2',
          params_changed: ['path'], bindings_changed: [], unavailable: [],
        }],
        inputs_changed: [],
        summary: {
          counts_added: 1, counts_removed: 0, counts_reordered: 0, counts_changed: 1,
          counts_unchanged: 1, status_a: 'completed', status_b: 'failed',
          graph_fingerprint_same: true, run_fingerprint_same: false,
          unavailable_fields: [], identical: false,
        },
      },
    };
    const templates = {
      templates: [{
        id: 'wf-tpl', project_id: 'p-j', name: '缓冲模板', description: null, version: 1,
        step_count: 2, source_workflow_id: 'wf-j62', source_version: 1,
        ref_bindings: [], created_at: NOW,
      }],
    };
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62\/revisions(\?|$)/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [runA, runB], total: 2, limit: 20, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\/run-(a1|b2)$/, (route) => {
      const isA = route.request().url().endsWith('/runs/run-a1');
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(isA ? runA : runB),
      });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\?/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false }),
      }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflow-templates/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(templates) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62\/runs\/compare\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(stepDiff) }));

    await page.goto('/');
    await awaitShellReady(page);

    // 项目 → 工作流详情 → 打开 run-a1（run 视图 → run-inspector）。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    await page.getByRole('button', { name: /学校缓冲草稿/ }).click();
    const runItem = page.getByRole('button', { name: /run-a1/ }).first();
    await expect(runItem).toBeVisible({ timeout: 30_000 });
    await runItem.click();

    // 运行对比：入口按钮 → 选 peer → 表格渲染 + 差异行。
    const compareOpen = page.getByTestId('run-compare-open');
    await expect(compareOpen).toBeVisible({ timeout: 30_000 });
    await compareOpen.click();
    await page.getByTestId('run-compare-peer').selectOption('run-b2');
    await page.getByTestId('run-compare-fetch').click();
    const table = page.getByTestId('run-compare-table');
    await expect(table).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('run-compare-row-step_1')).toContainText('参数变化');
    await expect(page.getByTestId('run-compare-row-step_3')).toContainText('新增步骤');
    await page.screenshot({ path: '../docs/assets/adr-0324-run-compare.png', fullPage: false });

    // 模板库页签：run 视图 → 返回运行列表 → 返回项目 → 切模板库 → 画廊渲染。
    await page.getByRole('button', { name: '返回运行列表' }).click();
    await page.getByRole('button', { name: /← 返回项目/ }).click();
    const templatesTab = page.getByTestId('workflow-pane-templates');
    await expect(templatesTab).toBeVisible({ timeout: 30_000 });
    await templatesTab.click();
    await expect(page.getByTestId('template-gallery')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText('缓冲模板')).toBeVisible({ timeout: 30_000 });
    await page.screenshot({ path: '../docs/assets/adr-0324-template-gallery.png', fullPage: false });
  });
});
