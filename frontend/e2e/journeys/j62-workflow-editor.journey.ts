/** Journey 62 — 会话编译的工作流草稿 → 编辑器画布 → 保存（mock API）。 */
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

test.describe('journey-62 工作流编辑器 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('打开编辑器 → 画布渲染 ≥2 个节点 → 保存成功提示', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // 旅程档（installJourneyStubs 之后注册 → 后者优先级更高）：
    // 工作流列表 / 详情 / 修订 / 运行，全部 mock 档零后端。
    const savedBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j62\/revisions(\?|$)/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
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

    // 保存：PUT graph_spec（2 步）→ 成功提示。
    await page.getByTestId('workflow-editor-save').click();
    await expect(page.getByTestId('workflow-editor-status')).toContainText('已保存', { timeout: 30_000 });
    expect(savedBodies).toHaveLength(1);
    const steps = (savedBodies[0].graph_spec as { steps: unknown[] }).steps;
    expect(steps).toHaveLength(2);

    console.log('J62_MOCK_MEASUREMENTS ' + JSON.stringify({
      nodes: nodeCount,
      edges: edgeCount,
      savedPayloadSteps: steps.length,
      versionAfterSave: 2,
    }));
    expect(pageErrors).toEqual([]);
  });
});
