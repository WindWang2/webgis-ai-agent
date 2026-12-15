/** Journey 80 — 色带与分级编辑器（ADR-0346 WP4/WP5）。旅程面：
 * 专题层样式面板 → 打开编辑器 → 选分位数 5 级 → 断点微调 → 实时预览
 * （validate/preview stub）→ 应用写回制图面板草稿（palette/breaks 可见）
 * → 保存为模板（templates stub 入账）。写回只改面板草稿——MapSpec 落
 * 库仍走面板单笔提交链（本旅程 mock 其 preview/commit 端点）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';
import { sse } from '../fixtures/sse';

const SESSION_ID = 's-j80';
const REVISION = 8;
const LAYER_ID = 'lyr-districts';

const MAPSPEC = {
  version: '2',
  sources: {
    'src-districts': {
      type: 'geojson',
      inlineData: {
        type: 'FeatureCollection',
        features: [
          { type: 'Feature', properties: { name: 'A 区', pop: 120 },
            geometry: { type: 'Point', coordinates: [104.06, 30.66] } },
          { type: 'Feature', properties: { name: 'B 区', pop: 340 },
            geometry: { type: 'Point', coordinates: [104.1, 30.7] } },
        ],
      },
    },
  },
  layers: [
    { id: LAYER_ID, name: '人口分级', source: 'src-districts', type: 'circle',
      visible: true,
      paint: { 'circle-radius': 8, 'circle-color': '#fd8d3c' },
      legend_spec: { type: 'graduated', field: 'pop', breaks: [0, 100, 200, 300, 400],
        palette: 'YlOrRd',
        palette_colors: ['#ffffcc', '#ffeda0', '#fd8d3c', '#f03b20', '#bd0026'] } },
  ],
  view: { center: [104.075, 30.68], zoom: 11, framed: true },
};

function rampTurn(): string {
  return [
    sse('session', { session_id: SESSION_ID }),
    sse('task_start', { task_id: 't-j80', session_id: SESSION_ID }),
    sse('token', { content: '已加载人口分级图层，可在图层面板编辑样式。' }),
    sse('step_result', {
      task_id: 't-j80', step_id: 'sr-j80', tool: 'create_thematic_map',
      mutation_revision: REVISION, mapspec: MAPSPEC,
      result: { success: true, status: 'ok', mapspec: MAPSPEC,
        mutation_revision: REVISION },
    }),
    sse('task_complete', { task_id: 't-j80', mutation_revision: REVISION, mapspec: MAPSPEC }),
    'data: [DONE]\n\n',
  ].join('');
}

const INSPECT = {
  layer_id: LAYER_ID,
  layer_type: 'circle',
  source: { source_id: 'src-districts', ref_id: 'ref:j80-districts',
    content_revision: 1, data_fingerprint: null, feature_count: 2 },
  current: {
    legend_spec: { type: 'graduated', field: 'pop', breaks: [0, 100, 200, 300, 400],
      palette: 'YlOrRd' },
    fingerprint: 'fp-j80-base',
    paint: null,
    authoring: null,
  },
  fields: [{ name: 'name', type: 'str' }, { name: 'pop', type: 'int' }],
  distribution: {
    numeric: {
      min: 0, max: 400, mean: 230, stddev: 110,
      histogram: { bin_edges: [0, 100, 200, 300, 400], counts: [1, 0, 1, 0] },
    },
  },
  revision: REVISION,
  shared_expression_scope: null,
  notes: [],
};

function previewReceipt(breaks: number[], palette: string) {
  return {
    layer_id: LAYER_ID, field: 'pop', mode: 'graduated_manual', committed: false,
    legend_spec: { type: 'graduated', field: 'pop', breaks, palette,
      palette_colors: ['#ffffcc', '#fd8d3c', '#bd0026'] },
    paint: null,
    class_table: breaks.slice(0, -1).map((b, i) => ({
      label: '', color: '#fd8d3c', min_value: b, max_value: breaks[i + 1],
    })),
    disclosures: [], requested_k: breaks.length - 1, actual_k: breaks.length - 1,
    stats_basis: 'full_source', distribution: INSPECT.distribution,
    current_fingerprint: 'fp-j80-base', candidate_fingerprint: 'fp-j80-cand',
    source_anchor: { ref_id: 'ref:j80-districts', content_revision: 1 },
    size_samples: [], revision: REVISION, can_undo: false,
  };
}

test.describe('journey-80 色带与分级编辑器 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('打开编辑器 → 分位数微调 → 预览 → 写回草稿 → 保存为模板', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    world.sessionDetail.session_id = SESSION_ID;
    world.chatScript.push(rampTurn());
    const mapState = world.mapState.map_state as unknown as Record<string, unknown>;
    mapState.mapspec = MAPSPEC;
    mapState._cartographic_mutation_revision = REVISION;
    mapState._current_cartographic_fingerprint = 'j80-mock-fingerprint';
    await bootstrapMock(page, world);

    // ── 编辑器服务端面 stub（classify/validate/preview/templates）────
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/catalog$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, catalog: { palettes: [
          { name: 'YlOrRd', kind: 'sequential', colorblind_safe: true, note_zh: '', colors: [] },
          { name: 'Blues', kind: 'sequential', colorblind_safe: true, note_zh: '', colors: [] },
          { name: 'RdBu', kind: 'diverging', colorblind_safe: true, note_zh: '', colors: [] },
        ] } }) }));
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/classify$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, result: {
          method: 'quantiles', k: 5, k_effective: 5,
          breaks: [0, 80, 160, 240, 320, 400],
          counts: [1, 0, 0, 0, 1], empty_classes: [1, 2, 3],
          finite_total: 2, out_of_range: 0,
          disclosures: ['empty_classes_present'],
        } }) }));
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/validate$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, validation: {
          valid: true, source: 'palette', palette: 'Blues', kind: 'sequential',
          colorblind_safe: true, class_count: 5,
          colors: ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'],
          interpolation: 'continuous', errors: [], warnings: [],
        } }) }));
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/preview$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, legend_spec: {}, colors: [],
          validation: { valid: true }, zero_mutation: true,
          preview: { compiled: false, zero_mutation: true,
            disclosures: ['candidate_mapspec_absent'] } }) }));
    const createdTemplates: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/cartography\/ramp-editor\/templates$/, async (route) => {
      if (route.request().method() === 'POST') {
        const body = route.request().postDataJSON() as Record<string, unknown>;
        const tpl = { id: `tpl-${createdTemplates.length + 1}`, name: body.name,
          method: body.method, class_count: Array.isArray(body.breaks) ? body.breaks.length - 1 : 0,
          palette_name: body.palette ?? null, custom_colors: null,
          breaks: body.breaks ?? [], created_by: 'u-j80',
          created_at: '2026-12-16T00:00:00', updated_at: '2026-12-16T00:00:00' };
        createdTemplates.push(tpl);
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, template: tpl }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, templates: createdTemplates }) });
    });

    // ── 面板链 stub：thematic inspect/preview/commit ─────────────────
    await page.route(
      new RegExp(`/api/v1/thematic-authoring/sessions/${SESSION_ID}/layers/${LAYER_ID}/inspect.*`),
      (route) => route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(INSPECT) }));
    await page.route(
      new RegExp(`/api/v1/thematic-authoring/sessions/${SESSION_ID}/layers/${LAYER_ID}/preview$`),
      (route) => {
        const body = route.request().postDataJSON() as { plan?: { breaks?: number[]; palette?: string } };
        const breaks = Array.isArray(body?.plan?.breaks) && body.plan.breaks.length >= 2
          ? body.plan.breaks
          : [0, 100, 200, 300, 400];
        const palette = String(body?.plan?.palette ?? 'Blues');
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(previewReceipt(breaks, palette)) });
      });
    let committedBreaks: number[] | null = null;
    let committedPalette: string | null = null;
    let committedMode = '';
    await page.route(
      new RegExp(`/api/v1/thematic-authoring/sessions/${SESSION_ID}/layers/${LAYER_ID}/commit$`),
      async (route) => {
        const body = route.request().postDataJSON() as { plan?: { breaks?: number[]; palette?: string; mode?: string } };
        committedBreaks = Array.isArray(body?.plan?.breaks) ? body.plan.breaks ?? null : null;
        committedPalette = String(body?.plan?.palette ?? '');
        committedMode = String(body?.plan?.mode ?? '');
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ ...previewReceipt(committedBreaks ?? [], committedPalette ?? ''),
            committed: true, revision: REVISION + 1, can_undo: true }) });
      });

    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载人口分级图层');

    // ── 图层钻入样式面板 → 专题工作台 → 色带编辑器 ───────────────────
    await page.getByRole('tab', { name: '图层' }).click();
    await page.getByRole('button', { name: /编辑图层样式 人口分级/ }).click();
    await page.getByRole('button', { name: /专题表达工作台/ }).click();
    await expect(page.getByTestId('thematic-open-ramp-editor')).toBeVisible({ timeout: 10_000 });
    await page.getByTestId('thematic-open-ramp-editor').click();
    await expect(page.getByTestId('ramp-editor-dialog')).toBeVisible();

    // 分位数 5 级：选方法 + 分级数 + 重算（classify stub）。
    await page.getByTestId('ramp-method-select').selectOption('quantiles');
    await page.getByTestId('ramp-k-input').fill('5');
    await page.getByTestId('ramp-recompute').click();
    await expect(page.getByTestId('ramp-class-counts')).toContainText('1 / 0 / 0 / 0 / 1',
      { timeout: 10_000 });

    // 微调：第二个断点 ArrowUp 步进（键盘可达）。
    const bp1 = page.getByTestId('ramp-break-1');
    await bp1.click();
    await bp1.press('ArrowUp');
    await expect(page.getByTestId('ramp-break-1')).not.toHaveValue('80');

    // 实时预览：validate stub 色带 + 校验通过。
    await expect(page.getByTestId('ramp-validation-ok')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('ramp-preview-swatch')).toBeVisible();

    // 切换色带 Blues（写回后面板 palette 应为 Blues）。
    await page.getByTestId('ramp-palette-select').selectOption('Blues');

    // 写回：应用 → 编辑器关闭 → 面板草稿变化（切手动模式 + 断点行）。
    await page.getByTestId('ramp-apply').click();
    await expect(page.getByTestId('ramp-editor-dialog')).toHaveCount(0);
    await expect(page.getByTestId('thematic-open-ramp-editor')).toBeVisible();

    // 面板单笔提交链（预览 → 应用 = commit stub 记录 palette/breaks）。
    await page.getByTestId('thematic-preview-btn').click();
    await page.getByTestId('thematic-commit-btn').click();
    await expect.poll(() => committedPalette, { timeout: 10_000 }).toBe('Blues');
    expect(committedMode).toBe('graduated_manual');
    expect(Array.isArray(committedBreaks)).toBe(true);
    expect((committedBreaks as unknown as number[] | null)?.length).toBeGreaterThanOrEqual(5);

    // 保存为模板（templates stub 入账）。
    await page.getByTestId('thematic-open-ramp-editor').click();
    await expect(page.getByTestId('ramp-editor-dialog')).toBeVisible();
    await page.getByTestId('ramp-template-name').fill('人口五级 Blues');
    await page.getByTestId('ramp-save-template').click();
    await expect(page.getByTestId('ramp-template-list')).toBeVisible({ timeout: 10_000 });
    expect(createdTemplates.length).toBe(1);
    expect(createdTemplates[0].name).toBe('人口五级 Blues');

    expect(pageErrors).toEqual([]);
  });
});
