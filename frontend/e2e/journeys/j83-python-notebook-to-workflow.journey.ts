/** Journey 83 — Python 工作台 v2：导出 .ipynb → 导入 → 单元格序列一致 →
 * 整条流另存为工作流 → 编辑器显示步骤与依赖边（ADR-0348 WP3/WP5/WP7）。
 *
 * 往返口径：导出捕获请求体（单元格流）→ 导入端点**回显同一序列** →
 * 编辑器 textarea 与导出体逐格一致（真往返）。另存为工作流经 store 桥
 * 打开编辑器，画布断言 2 节点 + 变量依赖边。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, openRailTab, sendChat } from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SID = 's-j83';
const NOW = '2026-12-17T00:00:00Z';

const workflowDetail = {
  id: 'wf-j83',
  project_id: 'p-j',
  name: 'Workbench flow',
  description: 'Compiled from python workbench cell flow.',
  version: 1,
  graph_spec: {
    steps: [
      {
        step_id: 'step_1', tool_name: 'execute_python',
        args_template: { code: 'df = load()' },
        input_bindings: {}, dependencies: [],
        output_names: ['stdout', 'artifacts'], capability: 'python_code_execution', description: '',
      },
      {
        step_id: 'step_2', tool_name: 'execute_python',
        args_template: { code: 'out = df.head()' },
        input_bindings: { df: 'step_1.output' }, dependencies: ['step_1'],
        output_names: ['stdout', 'artifacts'], capability: 'python_code_execution', description: '',
      },
    ],
    metadata: { compilation: { source: 'python_workbench_flow', draft: true } },
  },
  inputs_schema: { type: 'object' },
  created_from_session: SID,
  created_at: NOW,
  updated_at: NOW,
};

const runResult = (runId: string) => ({
  run_id: runId,
  session_id: SID,
  status: 'succeeded',
  ok: true,
  exit_code: 0,
  timed_out: false,
  duration_ms: 100,
  script: '<inline>',
  stdout: '',
  stderr: '',
  stdout_truncated: false,
  stderr_truncated: false,
  result_data: null,
  staged_inputs: [],
  created_files: [],
  modified_files: [],
  artifacts: [],
  geojson_refs: [],
  result_images: [],
  error_code: null,
  error_message: null,
  correction_hint: null,
  created_at: NOW,
  finished_at: NOW,
});

test.describe('journey-83 Notebook 往返与整条流另存 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('导出 .ipynb → 导入序列一致 → 另存为工作流 → 编辑器显示步骤与依赖边', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const exportBodies: Array<{ cells: Array<{ kind: string; code: string }> }> = [];
    const exportedNotebooks: Array<Record<string, unknown>> = [];

    // 先安装通用 api-stub，再注册本旅程专用路由（Playwright 后注册者优先；
    // 否则 /projects/.../workflows 会被通用空列表 stub 截胡）。
    const world = defaultWorld();
    world.pushChat(analysisTurn({ sessionId: 's-j83', taskId: 't-j83' }));
    await bootstrapMock(page, world);
    const importBodies: Array<{ notebook: unknown }> = [];
    const workflowBodies: Array<{ project_id: string; cells: Array<{ kind: string; code: string }> }> = [];

    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/notebook\/export$/, async (route) => {
      const body = JSON.parse(route.request().postData() ?? '{}') as { cells: Array<{ kind: string; code: string }> };
      exportBodies.push(body);
      // 合法 nbformat 4.5（source 行切分与后端 splitlines(keepends=True) 同口径：
      // 已有换行保留、不补尾换行 —— 往返字节一致的前提）。
      const sourceLines = (s: string) => s.match(/[^\n]*\n|[^\n]+$/g) ?? [];
      const notebook = {
        cells: body.cells.map((c) => c.kind === 'note'
          ? { cell_type: 'markdown', metadata: {}, source: sourceLines(c.code) }
          : { cell_type: 'code', execution_count: null, metadata: {}, outputs: [], source: sourceLines(c.code) }),
        metadata: { kernelspec: { name: 'python3', display_name: 'Python 3', language: 'python' } },
        nbformat: 4,
        nbformat_minor: 5,
      };
      exportedNotebooks.push(notebook);
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ notebook }) });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/notebook\/import$/, async (route) => {
      const body = JSON.parse(route.request().postData() ?? '{}') as { notebook: { cells: Array<{ cell_type: string; source: string[] }> } };
      importBodies.push(body);
      // 服务端真实映射口径：code → code；markdown → note；输出忽略。
      const cells = body.notebook.cells.map((c) => ({
        kind: c.cell_type === 'code' ? 'code' : 'note',
        code: (c.source ?? []).join(''),
      }));
      const noteCells = cells.filter((c) => c.kind === 'note').length;
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ cells, ignored_output_cells: 0, note_cells: noteCells, hints: [] }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workflow$/, async (route) => {
      const body = JSON.parse(route.request().postData() ?? '{}') as { project_id: string; cells: Array<{ kind: string; code: string }> };
      workflowBodies.push(body);
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          workflow_id: 'wf-j83', project_id: body.project_id, name: 'Workbench flow',
          fingerprint: 'f'.repeat(64),
          steps: [
            { step_id: 'step_1', dependencies: [], bound_variables: [] },
            { step_id: 'step_2', dependencies: ['step_1'], bound_variables: ['df'] },
          ],
          warnings: [],
        }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runResult('run-j83')) });
        return;
      }
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ session_id: SID, items: [], truncated: false }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workspace/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ session_id: SID, files: [], total_bytes: 0, truncated: false }),
      }));

    // 项目面：工作流列表 / 详情 / 修订（编辑器桥打开后加载）。
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j83\/revisions(\?|$)/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/runs\?/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows\/wf-j83$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workflowDetail) }));
    await page.route(/\/api\/v1\/projects\/p-j\/workflows(\?|$)/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          items: [{ id: 'wf-j83', project_id: 'p-j', name: 'Workbench flow', description: '', version: 1, step_count: 2, created_at: NOW, updated_at: NOW }],
          total: 1, limit: 20, offset: 0, has_more: false,
        }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    // 经真实对话链路建立会话（sessionId 由 SSE 交接落定 —— 工作台绑定当前会话）。
    await sendChat(page, '你好');

    // 先选定活动项目（另存为工作流需要 project_id —— save-flow 的 typed 前置）。
    await page.getByRole('tab', { name: '项目', exact: true }).click();
    await page.locator('select[id$="-project-select"]').selectOption({ label: '旅程项目 (active)' });
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();

    // 写两个 code 单元格（变量依赖：cell2 引用 cell1 的 df）。
    const editors = page.getByLabel('Python 代码', { exact: true });
    await editors.fill('df = load()');
    await page.getByTestId('pyexec-add-cell').click();
    await page.getByLabel('Python 代码', { exact: true }).nth(1).fill('out = df.head()');

    // ── 导出：请求体捕获当前流（2 code 单元）──
    await page.getByTestId('pyexec-export-notebook').click();
    await expect.poll(() => exportBodies.length).toBe(1);
    expect(exportBodies[0].cells).toEqual([
      { kind: 'code', code: 'df = load()' },
      { kind: 'code', code: 'out = df.head()' },
    ]);

    // ── 导入：把导出的 notebook 本体经文件选择器喂回 → 单元格序列逐格一致 ──
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      page.getByTestId('pyexec-import-notebook').click(),
    ]);
    await chooser.setFiles({
      name: 'pyexec-workbench.ipynb',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(exportedNotebooks[0])),
    });
    await expect.poll(() => importBodies.length).toBe(1);
    await expect(page.getByLabel('Python 代码', { exact: true })).toHaveCount(2);
    await expect(page.getByLabel('Python 代码', { exact: true }).nth(0)).toHaveValue('df = load()');
    await expect(page.getByLabel('Python 代码', { exact: true }).nth(1)).toHaveValue('out = df.head()');

    // ── 整条流另存为工作流：POST 携带 project_id + cells → store 桥打开编辑器 ──
    await page.getByTestId('pyexec-save-flow').click();
    await expect.poll(() => workflowBodies.length).toBe(1);
    expect(workflowBodies[0].project_id).toBe('p-j');
    expect(workflowBodies[0].cells).toHaveLength(2);


    // 编辑器画布：步骤节点 + 变量依赖边（from_session 口径投影）。
    await expect(page.getByTestId('workflow-editor-canvas')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('wf-node-step_1')).toBeVisible();
    await expect(page.getByTestId('wf-node-step_2')).toBeVisible();
    await expect(page.getByTestId('wf-edge-step_1-step_2')).toBeAttached();

    expect(pageErrors).toEqual([]);
    await page.screenshot({ path: '../docs/assets/adr-0348-j83-notebook-workflow.png', fullPage: false });
    console.log('J83_MOCK_MEASUREMENTS ' + JSON.stringify({
      exportedCells: exportBodies[0].cells.length,
      importedCells: importBodies.length,
      workflowSteps: 2,
    }));
  });
});
