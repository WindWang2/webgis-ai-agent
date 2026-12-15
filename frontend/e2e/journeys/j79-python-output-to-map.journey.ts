/** Journey 79 — Python 产物上图：GeoJSON 产物 → 加入图层 → 用于制图生成
 * 制图草稿（ADR-0345 WP7 / WP2 / WP5）。
 *
 * 旅程面：运行产出 stations.geojson（带 geojson_ref）→「加入图层」走
 * 既有图层挂载入口（图层面板可见该图层）→「用于制图」挂图层草稿并打开
 * 既有制图面板（export_layout）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, openRailTab, sendChat } from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { expectLayerListed } from '../helpers/assertions';
import { MODE } from '../helpers/mode';

const SID = 's-j79';

const FC = {
  type: 'FeatureCollection',
  features: [
    { type: 'Feature', properties: { name: 'school-1' },
      geometry: { type: 'Point', coordinates: [104.04, 30.65] } },
    { type: 'Feature', properties: { name: 'school-2' },
      geometry: { type: 'Point', coordinates: [104.05, 30.66] } },
  ],
};

const runResult = {
  run_id: 'run-j79-1',
  session_id: SID,
  status: 'succeeded',
  ok: true,
  exit_code: 0,
  timed_out: false,
  duration_ms: 90,
  script: '<inline>',
  stdout: 'features=2\n',
  stderr: '',
  stdout_truncated: false,
  stderr_truncated: false,
  result_data: null,
  staged_inputs: [],
  created_files: ['stations.geojson'],
  modified_files: [],
  artifacts: [
    {
      workspace_path: 'stations.geojson',
      filename: 'stations.geojson',
      ref_id: 'ref:export/stations.geojson',
      download_url: '/api/v1/export/download/stations.geojson',
      media_type: 'application/geo+json; charset=utf-8',
      bytes: 512,
      geojson_ref: 'ref:geojson-j79',
    },
  ],
  geojson_refs: ['ref:geojson-j79'],
  result_images: [],
  error_code: null,
  error_message: null,
  correction_hint: null,
  created_at: '2026-12-16T00:00:00',
  finished_at: '2026-12-16T00:00:01',
};

const historyItem = {
  run_id: 'run-j79-1',
  session_id: SID,
  status: 'succeeded',
  script_label: '<inline>',
  code_sha256: 'b'.repeat(64),
  code_bytes: 12,
  input_refs: [],
  exit_code: 0,
  duration_ms: 90,
  stdout_summary: 'features=2\n',
  stderr_summary: null,
  stdout_truncated: false,
  stderr_truncated: false,
  error_code: null,
  error_message: null,
  correction_hint: null,
  created_at: '2026-12-16T00:00:00',
  finished_at: '2026-12-16T00:00:01',
};

test.describe('journey-79 Python 产物上图 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('GeoJSON 产物 → 加入图层 → 用于制图打开制图面板', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      if (route.request().method() === 'POST') {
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
          files: [{ path: 'stations.geojson', bytes: 512, modified_at: '2026-12-16T00:00:00' }],
          total_bytes: 512, truncated: false,
        }),
      }));
    // 图层引用式 source：地图运行时会按 ref_id 拉取会话数据（mock 档放宽）
    await page.route(/\/api\/v1\/layers\/data\/ref:geojson-j79/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(FC) }));

    const world = defaultWorld();
    world.pushChat(analysisTurn({ sessionId: 's-j79', taskId: 't-j79' }));
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    // 先经真实对话链路建立会话（sessionId 由 SSE 交接落定）。
    await sendChat(page, '你好');
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();

    const editor = page.getByLabel('Python 代码', { exact: true });
    await editor.fill("import json\njson.dump({}, open('stations.geojson', 'w'))");
    await page.getByTestId('pyexec-cell-run').first().click();

    // 产物行出现且带上图入口
    const row = page.getByTestId('pyexec-artifact-row');
    await expect(row).toContainText('stations.geojson', { timeout: 15_000 });

    // 「加入图层」→ 既有图层面板可见该图层
    await page.getByTestId('pyexec-add-to-map').click();
    await expectLayerListed(page, 'stations.geojson');

    // 「用于制图」→ 挂图层草稿 + 打开既有制图面板（export_layout）
    await openRailTab(page, 'Python 工作台');
    await page.getByTestId('pyexec-use-for-cartography').click();
    // 制图面板（MapStudioTab）可到达：打印工作台入口存在即面板已挂载
    await expect(page.getByTestId('open-print-layout-workbench')).toBeVisible({ timeout: 20_000 });
    expect(pageErrors).toEqual([]);
  });
});
