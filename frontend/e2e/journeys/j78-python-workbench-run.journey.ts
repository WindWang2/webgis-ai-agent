/** Journey 78 — Python 执行工作台：写单元格 → 运行 → 表格输出 → 产物入库
 * （ADR-0345 WP7）。
 *
 * 旅程面：rail 打开 Python 工作台 → 编辑器输入代码（Ctrl+Enter 触发）→
 * POST /python/runs（请求体断言）→ stdout + 结构化表格渲染 → 产物行带
 * 下载短时引用 → 工作区文件树与运行历史刷新（挂载即拉取）。
 * mock 档：python_exec 端点全部 page.route 内联 fixtures。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, openRailTab, sendChat } from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SID = 's-j78';

const runResult = {
  run_id: 'run-j78-1',
  session_id: SID,
  status: 'succeeded',
  ok: true,
  exit_code: 0,
  timed_out: false,
  duration_ms: 120,
  script: '<inline>',
  stdout: 'total=42\n',
  stderr: '',
  stdout_truncated: false,
  stderr_truncated: false,
  result_data: [
    { name: 'chengdu-01', score: 90 },
    { name: 'chengdu-02', score: 85 },
  ],
  staged_inputs: [],
  created_files: ['result.csv'],
  modified_files: [],
  artifacts: [
    {
      workspace_path: 'result.csv',
      filename: 'pyexec_result.csv',
      ref_id: 'ref:export/pyexec_result.csv',
      download_url: '/api/v1/export/download/pyexec_result.csv',
      media_type: 'text/csv; charset=utf-8',
      bytes: 64,
      geojson_ref: null,
    },
  ],
  geojson_refs: [],
  result_images: [],
  error_code: null,
  error_message: null,
  correction_hint: null,
  created_at: '2026-12-16T00:00:00',
  finished_at: '2026-12-16T00:00:01',
};

const historyItem = {
  run_id: 'run-j78-1',
  session_id: SID,
  status: 'succeeded',
  script_label: '<inline>',
  code_sha256: 'a'.repeat(64),
  code_bytes: 16,
  input_refs: [],
  exit_code: 0,
  duration_ms: 120,
  stdout_summary: 'total=42\n',
  stderr_summary: null,
  stdout_truncated: false,
  stderr_truncated: false,
  error_code: null,
  error_message: null,
  correction_hint: null,
  created_at: '2026-12-16T00:00:00',
  finished_at: '2026-12-16T00:00:01',
};

test.describe('journey-78 Python 工作台运行 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('写单元格 → Ctrl+Enter 运行 → 表格输出 → 产物入库', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const runBodies: unknown[] = [];
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        runBodies.push(req.postDataJSON());
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(runResult) });
        return;
      }
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ session_id: SID, items: [historyItem], truncated: false }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workspace/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          session_id: SID,
          files: [{ path: 'result.csv', bytes: 64, modified_at: '2026-12-16T00:00:00' }],
          total_bytes: 64, truncated: false,
        }),
      }));

    const world = defaultWorld();
    world.pushChat(analysisTurn({ sessionId: 's-j78', taskId: 't-j78' }));
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    // 先经真实对话链路建立会话（sessionId 由 SSE 交接落定 —— 工作台运行
    // 绑定当前会话，与产品语义一致）。
    await sendChat(page, '你好');
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();

    // 编辑器输入代码 + Ctrl+Enter 运行（键盘可达路径）
    const editor = page.getByLabel('Python 代码', { exact: true });
    await editor.fill("import pandas as pd\nprint('total=42')");
    await editor.press('Control+Enter');

    // 运行请求体：code + 空 input_refs（无输入引用）
    await expect.poll(async () => runBodies.length).toBeGreaterThan(0);
    expect(runBodies[0]).toMatchObject({ code: expect.stringContaining('total=42') });

    // stdout 渲染
    await expect(page.getByTestId('pyexec-stdout')).toContainText('total=42', { timeout: 15_000 });
    // 结构化表格输出（result_data 记录数组 → 表格）
    const table = page.getByTestId('pyexec-result-table');
    await expect(table).toContainText('chengdu-01');
    await expect(table).toContainText('90');
    // 产物入库：产物行 + 下载短时引用
    const row = page.getByTestId('pyexec-artifact-row');
    await expect(row).toContainText('pyexec_result.csv');
    await expect(page.getByTestId('pyexec-artifact-download')).toHaveAttribute(
      'href', '/api/v1/export/download/pyexec_result.csv');
    // 工作区文件树已刷新（产物入工作区）
    await expect(page.getByTestId('pyexec-workspace-row').first()).toContainText('result.csv');
    // 运行历史在账
    await expect(page.getByTestId('pyexec-history-row').first()).toBeVisible();
    // 无白屏（pageerror 收集）
    expect(pageErrors).toEqual([]);
  });
});
