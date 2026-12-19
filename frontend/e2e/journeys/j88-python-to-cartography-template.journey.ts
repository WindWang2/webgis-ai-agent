/** Journey 88 — 跨功能全链路二：从代码到制图。
 * Python 工作台异步运行一段代码 → 轮询到完成（表格结果 + GeoJSON 产物
 * 入库）→ GeoJSON 加入图层 → 以同一 GeoJSON ref 生成可编辑专题层 →
 * 色带与分级编辑器选分位数 5 级 → 面板单笔提交链写回 MapSpec → 保存为
 * 制图样式模板。mock 档：python_exec、图层 ref、SSE、ramp/thematic API
 * 全部为旅程内联确定性 stub。
 */
import { test, expect } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  awaitShellReady,
  openRailTab,
  sendChat,
} from '../helpers/bootstrap';
import { sse } from '../fixtures/sse';
import { expectLayerListed } from '../helpers/assertions';
import { MODE } from '../helpers/mode';

const SID = 's-j88';
const RUN_ID = 'run-j88';
const GEOJSON_REF = 'ref:geojson-j88';
const LAYER_ID = 'lyr-j88-stations';
const REVISION = 9;

const FC = {
  type: 'FeatureCollection',
  features: [
    { type: 'Feature', properties: { name: 'school-1', score: 42 },
      geometry: { type: 'Point', coordinates: [104.04, 30.65] } },
    { type: 'Feature', properties: { name: 'school-2', score: 87 },
      geometry: { type: 'Point', coordinates: [104.08, 30.69] } },
    { type: 'Feature', properties: { name: 'school-3', score: 65 },
      geometry: { type: 'Point', coordinates: [104.12, 30.72] } },
  ],
};

const MAPSPEC = {
  version: '2',
  sources: {
    'src-j88-stations': {
      type: 'geojson',
      ref_id: GEOJSON_REF,
      inlineData: FC,
    },
  },
  layers: [
    { id: LAYER_ID, name: '站点评分分级', source: 'src-j88-stations', type: 'circle',
      visible: true,
      paint: { 'circle-radius': 8, 'circle-color': '#fd8d3c' },
      legend_spec: { type: 'graduated', field: 'score', breaks: [0, 25, 50, 75, 100],
        palette: 'YlOrRd',
        palette_colors: ['#ffffcc', '#ffeda0', '#fd8d3c', '#f03b20', '#bd0026'] } },
  ],
  view: { center: [104.08, 30.69], zoom: 11, framed: true },
};

function bootstrapTurn(): string {
  return [
    sse('session', { session_id: SID }),
    sse('task_start', { task_id: 't-j88-bootstrap', session_id: SID }),
    sse('token', { content: '会话已建立，可以打开 Python 工作台。' }),
    sse('task_complete', { task_id: 't-j88-bootstrap' }),
    'data: [DONE]\n\n',
  ].join('');
}

function detailFor(status: string) {
  return {
    run_id: RUN_ID,
    session_id: SID,
    status,
    mode: 'async',
    script_label: '<inline>',
    code_sha256: 'd'.repeat(64),
    code_bytes: 42,
    input_refs: [],
    exit_code: status === 'succeeded' ? 0 : null,
    duration_ms: status === 'succeeded' ? 140 : null,
    stdout_summary: status === 'succeeded' ? 'features=3\n' : '',
    stderr_summary: null,
    stdout_truncated: false,
    stderr_truncated: false,
    result_data: status === 'succeeded'
      ? [
          { name: 'school-1', score: 42 },
          { name: 'school-2', score: 87 },
          { name: 'school-3', score: 65 },
        ]
      : null,
    error_code: null,
    error_message: null,
    correction_hint: null,
    created_at: '2026-12-18T00:00:00',
    finished_at: status === 'succeeded' ? '2026-12-18T00:00:01' : null,
  };
}

const artifact = {
  workspace_path: 'stations.geojson',
  filename: 'stations.geojson',
  ref_id: 'ref:export/stations.geojson',
  download_url: '/api/v1/export/download/stations.geojson',
  media_type: 'application/geo+json; charset=utf-8',
  bytes: 512,
  geojson_ref: GEOJSON_REF,
};

const historyItem = {
  ...detailFor('succeeded'),
  result_data: undefined,
};

function cartographicTurn(): string {
  return [
    sse('session', { session_id: SID }),
    sse('task_start', { task_id: 't-j88-cartography', session_id: SID }),
    sse('token', { content: '已把 Python GeoJSON 产物组织为可编辑的专题图层。' }),
    sse('step_result', {
      task_id: 't-j88-cartography', step_id: 'sr-j88-cartography', tool: 'create_thematic_map',
      mutation_revision: REVISION, mapspec: MAPSPEC,
      result: { success: true, status: 'ok', mapspec: MAPSPEC, mutation_revision: REVISION },
    }),
    sse('task_complete', { task_id: 't-j88-cartography', mutation_revision: REVISION, mapspec: MAPSPEC }),
    'data: [DONE]\n\n',
  ].join('');
}

const INSPECT = {
  layer_id: LAYER_ID,
  layer_type: 'circle',
  source: { source_id: 'src-j88-stations', ref_id: GEOJSON_REF,
    content_revision: 1, data_fingerprint: null, feature_count: 3 },
  current: {
    legend_spec: { type: 'graduated', field: 'score', breaks: [0, 25, 50, 75, 100],
      palette: 'YlOrRd' },
    fingerprint: 'fp-j88-base',
    paint: null,
    authoring: null,
  },
  fields: [{ name: 'name', type: 'str' }, { name: 'score', type: 'int' }],
  distribution: {
    numeric: {
      min: 0, max: 100, mean: 64.7, stddev: 18.4,
      histogram: { bin_edges: [0, 25, 50, 75, 100], counts: [0, 1, 1, 1] },
    },
  },
  revision: REVISION,
  shared_expression_scope: null,
  notes: [],
};

function previewReceipt(breaks: number[], palette: string) {
  return {
    layer_id: LAYER_ID, field: 'score', mode: 'graduated_manual', committed: false,
    legend_spec: { type: 'graduated', field: 'score', breaks, palette,
      palette_colors: ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'] },
    paint: null,
    class_table: breaks.slice(0, -1).map((b, i) => ({
      index: i, label: '', color: '#6baed6', range: [b, breaks[i + 1]],
    })),
    disclosures: [], requested_k: breaks.length - 1, actual_k: breaks.length - 1,
    stats_basis: 'full_source', distribution: INSPECT.distribution,
    current_fingerprint: 'fp-j88-base', candidate_fingerprint: 'fp-j88-cand',
    source_anchor: { ref_id: GEOJSON_REF, content_revision: 1 },
    size_samples: [], revision: REVISION, can_undo: false,
  };
}

test.describe('journey-88 代码到制图跨功能链路 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('异步运行 → 产物入库/上图 → 分位数 5 级写回 MapSpec → 保存样式模板', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    let asyncPosts = 0;
    let detailPolls = 0;
    let terminal = false;
    const runBodies: Array<Record<string, unknown>> = [];

    // ── Python 工作台 v2 异步面（ADR-0348）─────────────────────────
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\?mode=async$/, async (route) => {
      asyncPosts += 1;
      runBodies.push(route.request().postDataJSON() as Record<string, unknown>);
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: RUN_ID, session_id: SID, status: 'queued', mode: 'async',
        queue_position: 0, created_at: '2026-12-18T00:00:00',
      }) });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'sync disabled in j88' }) });
        return;
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SID, items: terminal ? [historyItem] : [], truncated: false,
      }) });
    });
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_ID}$`), async (route) => {
      detailPolls += 1;
      if (detailPolls >= 2) terminal = true;
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor(terminal ? 'succeeded' : 'running')) });
    });
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_ID}/outputs$`), async (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: RUN_ID, session_id: SID, status: 'succeeded',
        artifacts: [artifact], geojson_refs: [GEOJSON_REF],
        created_files: ['stations.geojson'], modified_files: [],
      }) }));
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_ID}/state$`), async (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: RUN_ID, session_id: SID, status: 'succeeded', available: true,
        variables: [{ name: 'stations', type: 'GeoDataFrame', bytes: 512, length: 3 }],
        packages: [{ name: 'geopandas', version: '1.2.1' }], declared_imports: ['geopandas'], missing_packages: [],
      }) }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workspace/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SID,
        files: terminal ? [{ path: 'stations.geojson', bytes: 512, modified_at: '2026-12-18T00:00:00' }] : [],
        total_bytes: terminal ? 512 : 0, truncated: false,
      }) }));
    // ── 色带编辑器服务端面（classify/validate/preview/templates）────
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/catalog$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true, catalog: { palettes: [
        { name: 'YlOrRd', kind: 'sequential', colorblind_safe: true, note_zh: '', colors: [] },
        { name: 'Blues', kind: 'sequential', colorblind_safe: true, note_zh: '', colors: [] },
      ] } }) }));
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/classify$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true, result: {
        method: 'quantiles', k: 5, k_effective: 5,
        breaks: [0, 20, 40, 60, 80, 100], counts: [1, 1, 1, 0, 0], empty_classes: [3, 4],
        finite_total: 3, out_of_range: 0, disclosures: ['empty_classes_present'],
      } }) }));
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/validate$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true, validation: {
        valid: true, source: 'palette', palette: 'Blues', kind: 'sequential', colorblind_safe: true,
        class_count: 5,
        colors: ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'],
        interpolation: 'continuous', errors: [], warnings: [],
      } }) }));
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/preview$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true,
        legend_spec: {}, colors: [], validation: { valid: true }, zero_mutation: true,
        preview: { compiled: false, zero_mutation: true, disclosures: ['candidate_mapspec_absent'] } }) }));
    const createdTemplates: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/templates$/, async (route) => {
      if (route.request().method() === 'POST') {
        const body = route.request().postDataJSON() as Record<string, unknown>;
        const tpl = { id: `tpl-j88-${createdTemplates.length + 1}`, name: body.name,
          method: body.method, class_count: Array.isArray(body.breaks) ? body.breaks.length - 1 : 0,
          palette_name: body.palette ?? null, custom_colors: null,
          breaks: body.breaks ?? [], created_by: 'u-j88',
          created_at: '2026-12-18T00:00:00', updated_at: '2026-12-18T00:00:00' };
        createdTemplates.push(tpl);
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, template: tpl }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, templates: createdTemplates }) });
    });

    // ── thematic inspect/preview/commit 单笔提交链（写回 MapSpec 的服务端口径）。
    await page.route(
      new RegExp(`/api/v1/thematic-authoring/sessions/${SID}/layers/${LAYER_ID}/inspect.*`),
      (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(INSPECT) }));
    await page.route(
      new RegExp(`/api/v1/thematic-authoring/sessions/${SID}/layers/${LAYER_ID}/preview$`),
      (route) => {
        const body = route.request().postDataJSON() as { plan?: { breaks?: number[]; palette?: string } };
        const breaks = Array.isArray(body?.plan?.breaks) && body.plan.breaks.length >= 2
          ? body.plan.breaks
          : [0, 25, 50, 75, 100];
        const palette = String(body?.plan?.palette ?? 'Blues');
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(previewReceipt(breaks, palette)) });
      });
    let committedBreaks: number[] | null = null;
    let committedPalette: string | null = null;
    let committedMode = '';
    await page.route(
      new RegExp(`/api/v1/thematic-authoring/sessions/${SID}/layers/${LAYER_ID}/commit$`),
      async (route) => {
        const body = route.request().postDataJSON() as { plan?: { breaks?: number[]; palette?: string; mode?: string } };
        committedBreaks = Array.isArray(body?.plan?.breaks) ? body.plan.breaks ?? null : null;
        committedPalette = String(body?.plan?.palette ?? '');
        committedMode = String(body?.plan?.mode ?? '');
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ ...previewReceipt(committedBreaks ?? [], committedPalette ?? ''),
            committed: true, revision: REVISION + 1, can_undo: true }) });
      });

    const world = defaultWorld();
    world.layerData[GEOJSON_REF] = FC;
    world.sessionDetail.session_id = SID;
    world.pushChat(bootstrapTurn());
    world.chatScript.push(cartographicTurn());
    const mapState = world.mapState.map_state as unknown as Record<string, unknown>;
    mapState.mapspec = MAPSPEC;
    mapState._cartographic_mutation_revision = REVISION;
    mapState._current_cartographic_fingerprint = 'j88-mock-fingerprint';
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    // ① 对话建立会话后打开 Python 工作台，异步运行立即受理并轮询到完成。
    await sendChat(page, '准备用 Python 处理学校点位');
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();
    await page.getByTestId('pyexec-async-toggle').check();
    const editor = page.getByLabel('Python 代码', { exact: true });
    await editor.fill("print('features=3')");
    await page.getByTestId('pyexec-cell-run').click();
    await expect.poll(async () => asyncPosts).toBe(1);
    expect(runBodies[0]).toMatchObject({ code: expect.stringContaining('features=3') });
    await expect(page.getByTestId('pyexec-stdout')).toContainText('features=3', { timeout: 30_000 });

    // 表格结果 + GeoJSON 产物入库（产物行/下载引用/工作区/历史同屏可查）。
    await expect(page.getByTestId('pyexec-result-table')).toContainText('school-2', { timeout: 15_000 });
    await expect(page.getByTestId('pyexec-result-table')).toContainText('87');
    const artifactRow = page.getByTestId('pyexec-artifact-row');
    await expect(artifactRow).toContainText('stations.geojson', { timeout: 15_000 });
    await expect(page.getByTestId('pyexec-artifact-download')).toHaveAttribute(
      'href', '/api/v1/export/download/stations.geojson');
    await expect(page.getByTestId('pyexec-workspace-row').first()).toContainText('stations.geojson');
    await expect(page.getByTestId('pyexec-history-row').first()).toBeVisible();

    // ② GeoJSON 加入图层（同一 ref 是后续专题层的数据源）。
    await page.getByTestId('pyexec-add-to-map').click();
    await expectLayerListed(page, 'stations.geojson');
    await expect.poll(() => world.requests.some((row) => row.method === 'GET'
      && row.path === '/api/v1/layers/data/ref%3Ageojson-j88'), { timeout: 10_000 }).toBe(true);

    // ③ 同一 GeoJSON ref 进入制图表达：对话生成可编辑专题层。
    // composer 只在「对话」上下文面板挂载；先回到该 rail tab（用户同样如此
    // 从图层/工作台回到对话），而不是绕过 UI 直接注入会话状态。
    await page.getByRole('tab', { name: '对话' }).click();
    await sendChat(page, '把 stations.geojson 按 score 做成分级专题图');
    const layerTab = page.locator('[role="tab"][aria-label*="图层"]').first();
    if ((await layerTab.getAttribute('aria-selected')) !== 'true') await layerTab.click();
    await page.getByRole('button', { name: /编辑图层样式 stations\.geojson/ }).click();
    await page.getByRole('button', { name: /专题表达工作台/ }).click();
    await expect(page.getByTestId('thematic-open-ramp-editor')).toBeVisible({ timeout: 10_000 });
    await page.getByTestId('thematic-open-ramp-editor').click();
    await expect(page.getByTestId('ramp-editor-dialog')).toBeVisible();

    // ④ 分位数 5 级 + 断点键盘微调 + Blues 预览，应用回面板草稿。
    await page.getByTestId('ramp-method-select').selectOption('quantiles');
    await page.getByTestId('ramp-k-input').fill('5');
    await page.getByTestId('ramp-recompute').click();
    await expect(page.getByTestId('ramp-class-counts')).toContainText('1 / 1 / 1 / 0 / 0', { timeout: 10_000 });
    const bp1 = page.getByTestId('ramp-break-1');
    await bp1.click();
    await bp1.press('ArrowUp');
    await expect(page.getByTestId('ramp-break-1')).not.toHaveValue('20');
    await expect(page.getByTestId('ramp-validation-ok')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('ramp-preview-swatch')).toBeVisible();
    await page.getByTestId('ramp-palette-select').selectOption('Blues');
    await page.getByTestId('ramp-apply').click();
    await expect(page.getByTestId('ramp-editor-dialog')).toHaveCount(0);

    // ⑤ 面板预览/提交链把分级计划写回 MapSpec（commit stub 捕获 oracle）。
    await page.getByTestId('thematic-preview-btn').click();
    await page.getByTestId('thematic-commit-btn').click();
    await expect.poll(() => committedPalette, { timeout: 10_000 }).toBe('Blues');
    expect(committedMode).toBe('graduated_manual');
    expect(committedBreaks?.length).toBe(6);

    // ⑥ 保存为制图样式模板（服务端模板台账入帐）。
    await page.getByTestId('thematic-open-ramp-editor').click();
    await expect(page.getByTestId('ramp-editor-dialog')).toBeVisible();
    await page.getByTestId('ramp-template-name').fill('站点评分分位数五级');
    await page.getByTestId('ramp-save-template').click();
    await expect(page.getByTestId('ramp-template-list')).toBeVisible({ timeout: 10_000 });
    expect(createdTemplates.length).toBe(1);
    expect(createdTemplates[0]).toMatchObject({
      name: '站点评分分位数五级', method: 'quantiles', class_count: 5, palette_name: 'Blues',
    });

    expect(detailPolls).toBeGreaterThanOrEqual(2);
    expect(pageErrors).toEqual([]);
  });
});
