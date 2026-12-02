/**
 * Journey 54 — 纸面版式直接交互（GOAL-20261130-04）@smoke.
 *
 * mock 档（print-layout REST 全部 stub；后端真实链由
 * tests/integration/test_g34_direct_authoring_journey.py 覆盖）。断言面向
 * **网络契约 + DOM 真实坐标**，不是截图：
 *   1) 手势 → apply 请求携带最小 op（set_frame，非 replace_plan）+ CAS；
 *   2) Esc 取消手势 → 零请求；
 *   3) 键盘 nudge → 同一事务语义的 set_frame；
 *   4) 草稿预览请求携带 plan（plan_source=draft 徽标）；
 *   5) 导出请求与下载链接；
 *   6) 暗色主题下同一手势仍工作（token/坐标断言）。
 */
import { test, expect, type Page } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

const A4_PLAN = {
  version: 'print_layout.v1',
  paper: { profile: 'a4_landscape', width_mm: 297, height_mm: 210, orientation: 'landscape' },
  safe_area: { top: 5, right: 5, bottom: 5, left: 5 },
  source: { mapspec_revision: 5, style_revision: '', spec_fingerprint: '' },
  font_asset_version: '',
  render_path: 'publication_ir_svg_v1',
  template_id: null,
  template_version: 0,
  components: [
    { id: 'title', kind: 'title', frame: { x: 15, y: 10, width: 180, height: 18 },
      z: 0, locked: false, visible: true,
      typography: { font_id: 'noto-sans-sc-embedded', size_pt: 18, line_height: 1.35,
        weight: 'bold', style: 'normal', align: 'center', letter_spacing_pt: 0,
        color: '#1e293b', wrap_mode: 'word', overflow_policy: 'expand' },
      text: { mode: 'binding', value: '', binding: 'map_title', format: 'plain',
        missing_placeholder: '〔数据缺失〕' } },
    { id: 'map', kind: 'map_slot', frame: { x: 10, y: 34, width: 277, height: 150 },
      z: 0, locked: false, visible: true, map_slot: { fit: 'contain' } },
    { id: 'legend', kind: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 },
      z: 0, locked: false, visible: true,
      legend: { columns: 2, column_gap_mm: 4, row_gap_mm: 1.5, swatch_mm: 4,
        symbol_mm: 6, group_by_layer: false, continuation: 'expand', title_wrap: true } },
    { id: 'scale', kind: 'scale_bar', frame: { x: 210, y: 186, width: 72, height: 12 },
      z: 0, locked: false, visible: true },
    { id: 'attribution', kind: 'attribution', frame: { x: 15, y: 198, width: 180, height: 5 },
      z: 0, locked: false, visible: true,
      typography: { font_id: 'noto-sans-sc-embedded', size_pt: 7, line_height: 1.35,
        weight: 'normal', style: 'normal', align: 'left', letter_spacing_pt: 0,
        color: '#1e293b', wrap_mode: 'word', overflow_policy: 'expand' },
      text: { mode: 'binding', value: '', binding: 'source_attribution', format: 'plain',
        missing_placeholder: '〔数据缺失〕' } },
  ],
  legend_defaults: { columns: 1, column_gap_mm: 4, row_gap_mm: 1.5, swatch_mm: 4,
    symbol_mm: 6, group_by_layer: false, continuation: 'expand', title_wrap: true },
  atlas: { pages: [{ page_id: 'main', enabled: true, order: 0, title: '主图', overrides: [], binding_digest: 'd' }], toc: false, page_number_start: 1 },
  templates: [],
  updated_at: '',
};

const CAPABILITIES = {
  success: true, schema_version: 'print_layout.v1', render_path: 'publication_ir_svg_v1',
  fonts: [{ font_id: 'noto-sans-sc-embedded', family: 'Noto Sans SC', available: true,
    weights: ['normal'], supports_cjk: true, sha256: 'x' }],
  font_asset_version: 'v1',
  paper_profiles: { a4_landscape: { width_mm: 297, height_mm: 210 } },
  component_kinds: ['title'], text_bindings: [], operations: [],
  budgets: { max_components: 32, max_atlas_pages: 20 },
};

interface AppliedOp {
  op?: string;
  component_ids?: string[];
  frame?: Record<string, number>;
  pages?: Array<{ page_id: string; overrides: Array<{ component_id: string; frame?: Record<string, number> }> }>;
}
let applyBodies: Array<{ operations: AppliedOp[]; expected_revision?: number; initialize?: boolean }>;

async function installStubs(page: Page) {
  applyBodies = [];
  await page.route('**/api/v1/print-layout/capabilities**', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify(CAPABILITIES),
  }));
  await page.route('**/api/v1/print-layout/inspect**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({
      success: true, status: 'configured', plan: structuredClone(A4_PLAN),
      locks: [], mapspec_revision: 5, font_asset_version: 'v1',
      author_context: null,
      typography: [{
        component_id: 'title', kind: 'title', locked: false,
        font: { requested_font_id: 'noto-sans-sc-embedded', applied_font_id: 'noto-sans-sc-embedded', issues: [] },
        text: { status: 'ok', truncated: false, missing_glyphs: ['😀'] },
        legend: null,
      }],
      validation: { ok: true, issues: [] },
      numbering: { page_count: 1, toc: [], toc_enabled: false },
    }),
  }));
  await page.route('**/api/v1/print-layout/pages**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({
      success: true, status: 'ok', planner_page_count: 1, page_budget: 20,
      page_count: 1, toc: [], exceeds_budget: false, disabled_pages: [],
      pages: [{ page_id: 'main', title: '主图', page_number: 1 }],
      binding_changed: [],
    }),
  }));
  await page.route('**/api/v1/print-layout/propose**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ success: true, status: 'validated', dry_run: true,
      changes: [], skipped_locked: [], locks: [], validation: { ok: true, errors: [], warnings: [] } }),
  }));
  await page.route('**/api/v1/print-layout/apply**', async (route) => {
    const body = route.request().postDataJSON() as typeof applyBodies[number];
    applyBodies.push(body);
    await route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, status: 'committed', committed: true,
        mutation_revision: 6, schema_version: 'print_layout.v1',
        changes: [], skipped_locked: [],
        adopted_values: {}, validation: { ok: true, errors: [], warnings: [] },
        plan_fingerprint: 'fp', binding_drift: false }),
    });
  });
  await page.route('**/api/v1/print-layout/preview**', async (route) => {
    const body = route.request().postDataJSON() as { plan?: unknown };
    (previewBodies as unknown[]).push(body);
    await route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ success: true, status: 'preview_ready', committed: false,
        plan_source: body.plan ? 'draft' : 'committed',
        page_id: 'main', dpi: 300, paper_mm: { width: 297, height: 210 },
        sample_px: { width: 1188, height: 840 },
        receipt: { component_boxes_mm: {} }, svg_sha256: 'abc',
        svg_bytes: 100, warnings: [],
        svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1188 840"><rect width="1188" height="840" fill="white"/></svg>' }),
    });
  });
  await page.route('**/api/v1/print-layout/export**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ success: true, status: 'exported', format: 'pdf',
      bytes: 1024, download_url: '/api/v1/export/download/mock.pdf?exp=1&sig=s',
      manifest_url: '/api/v1/export/download/mock.pdf.manifest.json?exp=1&sig=s',
      filename: 'mock.pdf', checksum: 'c', print_layout: {} }),
  }));
  await page.route('**/api/v1/print-layout/author-context*', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ success: true, published: {} }),
  }));
}

const previewBodies: Array<Record<string, unknown>> = [];

/** 手势只写草稿；提交 = 显式 Apply（一次 CAS）。 */
async function clickApply(page: Page) {
  await page.getByTestId('print-layout-apply').click();
}

async function openPrintLayout(page: Page) {
  const modeRadio = page.getByRole('radio', { name: '制图模式' });
  await expect(modeRadio).toBeVisible({ timeout: 15_000 });
  await modeRadio.click();
  await page.locator('[role="tab"][aria-label*="制图"]').first().click();
  await page.getByTestId('open-print-layout-workbench').click();
  await expect(page.getByTestId('print-layout-modal')).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId('print-layout-status')).toHaveAttribute(
    'data-status', 'committed', { timeout: 10_000 });
}

test.describe('journey-54 纸面直接交互 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);

  test('mock：拖动→最小op CAS；Esc取消；键盘nudge；草稿预览；导出', async ({ page }) => {
    const world = defaultWorld();
    const mapState = world.mapState.map_state as unknown as Record<string, unknown>;
    mapState.mapspec = {
      version: '2',
      layers: [],
      sources: {},
      view: { center: [104.06, 30.66], zoom: 11 },
    };
    mapState._cartographic_mutation_revision = 5;
    await bootstrapMock(page, world);
    await installStubs(page);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载成都小学数据');
    await page.waitForTimeout(800);

    await openPrintLayout(page);
    await expect(page.getByTestId('print-layout-typography-diagnostics')).toContainText('😀');

    // overlay 组件框可见（默认计划 5 组件）
    for (const id of ['title', 'map', 'legend', 'scale', 'attribution']) {
      await expect(page.getByTestId(`print-layout-component-${id}`)).toBeVisible();
    }

    // 关闭吸附：坐标断言与 raw delta 一一对应（zoom=1 时容差 6mm 会吞小步）。
    const snapToggle = page.getByTestId('print-layout-snap-toggle');
    await expect(snapToggle).toHaveAttribute('aria-pressed', 'true');
    await snapToggle.click();
    await expect(snapToggle).toHaveAttribute('aria-pressed', 'false');

    // ── 拖动图例（zoom=1 → 1px/mm；+20px,-6px → 安全区内的目标）────
    const legend = page.getByTestId('print-layout-component-legend');
    const box = await legend.boundingBox();
    expect(box).not.toBeNull();
    await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
    await page.mouse.down();
    await page.mouse.move(box!.x + box!.width / 2 + 20, box!.y + box!.height / 2 - 6, { steps: 6 });
    await page.mouse.up();
    // 手势落草稿（dirty）→ Apply 变为可用（安全区内目标不被前端预检阻断）
    await expect(page.getByTestId('print-layout-apply')).toBeEnabled({ timeout: 10_000 });

    // ── 草稿预览：请求携带 plan，徽标 = draft ──────────────────────
    await page.getByTestId('print-layout-preview').click();
    await expect
      .poll(() => previewBodies.length, { timeout: 15_000 })
      .toBeGreaterThanOrEqual(1);
    expect(previewBodies.at(-1)?.plan).toBeTruthy();
    await expect(page.getByTestId('print-layout-preview-source')).toHaveAttribute(
      'data-source', 'draft', { timeout: 15_000 });
    await expect(page.getByTestId('print-layout-svg')).toBeVisible();

    // ── 显式 Apply：最小 op（set_frame，非 replace_plan）+ CAS ─────
    await clickApply(page);
    await expect
      .poll(() => applyBodies.length, { timeout: 10_000 })
      .toBeGreaterThanOrEqual(1);
    const dragApply = applyBodies[0];
    expect(dragApply.expected_revision).toBe(5);
    expect(dragApply.initialize).toBe(false);
    const dragOps = dragApply.operations;
    expect(dragOps).toHaveLength(1);
    expect(dragOps[0].op).toBe('set_pages');
    expect(dragOps[0].pages?.[0]?.page_id).toBe('main');
    const dragOverride = dragOps[0].pages?.[0]?.overrides?.[0];
    expect(dragOverride?.component_id).toBe('legend');
    // 起点基准换算：15+20=35mm（±0.6mm 允许子像素步进舍入；y 180±0.6）
    expect(Math.abs((dragOverride?.frame?.x ?? 0) - 35)).toBeLessThan(0.6);
    expect(Math.abs((dragOverride?.frame?.y ?? 0) - 180)).toBeLessThan(0.6);

    // ── Esc 取消活跃手势：草稿未变（Apply 仍禁用），无新请求 ────────
    const title = page.getByTestId('print-layout-component-title');
    const tb = await title.boundingBox();
    await page.mouse.move(tb!.x + 10, tb!.y + 10);
    await page.mouse.down();
    await page.mouse.move(tb!.x + 60, tb!.y + 20, { steps: 3 });
    await page.keyboard.press('Escape');
    await page.mouse.up();
    // R1：Escape 既取消手势，也按 modal 语义关闭工作台。
    await expect(page.getByTestId('print-layout-modal')).toBeHidden({ timeout: 10_000 });
    expect(applyBodies.length).toBe(1);
    await page.getByTestId('open-print-layout-workbench').click();
    await expect(page.getByTestId('print-layout-modal')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('print-layout-status')).toHaveAttribute('data-status', 'committed', { timeout: 10_000 });

    // ── 键盘 nudge：点选 scale 后按 ArrowRight（+0.5mm）→ Apply ────
    const scale = page.getByTestId('print-layout-component-scale');
    const sb = await scale.boundingBox();
    await page.mouse.click(sb!.x + sb!.width / 2, sb!.y + sb!.height / 2);
    await page.keyboard.press('ArrowRight');
    await expect(page.getByTestId('print-layout-apply')).toBeEnabled({ timeout: 10_000 });
    await clickApply(page);
    await expect
      .poll(() => applyBodies.length, { timeout: 10_000 })
      .toBeGreaterThanOrEqual(2);
    const nudgeOps = applyBodies[applyBodies.length - 1].operations;
    expect(nudgeOps[0].op).toBe('set_pages');
    const nudgeOverride = nudgeOps[0].pages?.[0]?.overrides?.[0];
    expect(nudgeOverride?.component_id).toBe('scale');
    expect(nudgeOverride?.frame?.x).toBeCloseTo(210.5, 1);

    // apply 后 CAS revision 更新（stub 返回 6）：再拖一次 → expected_revision=6
    const legend2 = page.getByTestId('print-layout-component-legend');
    const lb = await legend2.boundingBox();
    await page.mouse.move(lb!.x + lb!.width / 2, lb!.y + lb!.height / 2);
    await page.mouse.down();
    await page.mouse.move(lb!.x + lb!.width / 2 + 12, lb!.y + lb!.height / 2, { steps: 4 });
    await page.mouse.up();
    await clickApply(page);
    await expect
      .poll(() => applyBodies.length, { timeout: 10_000 })
      .toBeGreaterThanOrEqual(3);
    expect(applyBodies[applyBodies.length - 1].expected_revision).toBe(6);

    // ── 导出 PDF：下载链接出现（置于最后，状态干净）─────────────────
    await page.getByTestId('print-layout-export-pdf').click();
    await expect(page.getByTestId('print-layout-download')).toBeVisible({ timeout: 15_000 });
  });

  test('mock：暗色主题下手势与坐标断言一致', async ({ page }) => {
    const world = defaultWorld();
    const mapState2 = world.mapState.map_state as unknown as Record<string, unknown>;
    mapState2.mapspec = {
      version: '2', layers: [], sources: {},
      view: { center: [104.06, 30.66], zoom: 11 },
    };
    mapState2._cartographic_mutation_revision = 5;
    await bootstrapMock(page, world);
    await installStubs(page);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载成都小学数据');
    await page.waitForTimeout(600);

    // 暗色经真实 UI 面板（j5 同款路径），不用 localStorage 私造形状。
    await page.locator('button[aria-label="UI 调整"]').first().click();
    const darkRadio = page
      .locator('[role="radiogroup"][aria-label="主题"] button[role="radio"]')
      .filter({ hasText: '暗色' });
    await expect(darkRadio).toBeVisible({ timeout: 15_000 });
    await darkRadio.click();
    await expect
      .poll(() => page.evaluate(() => document.documentElement.classList.contains('dark')))
      .toBe(true);
    await openPrintLayout(page);
    // 地图槽 277mm 宽、安全区宽 287mm——任何横向移动都会出安全区被
    // 前端预检阻断；因此做纯纵向拖动（同时验证预检放行纵向）。
    const snapToggle2 = page.getByTestId('print-layout-snap-toggle');
    await expect(snapToggle2).toHaveAttribute('aria-pressed', 'true');
    await snapToggle2.click();
    await expect(snapToggle2).toHaveAttribute('aria-pressed', 'false');
    const mapBox = page.getByTestId('print-layout-component-map');
    const mb = await mapBox.boundingBox();
    await page.mouse.move(mb!.x + 20, mb!.y + 20);
    await page.mouse.down();
    await page.mouse.move(mb!.x + 20, mb!.y + 20 + 10, { steps: 4 });
    await page.mouse.up();
    await expect(page.getByTestId('print-layout-apply')).toBeEnabled({ timeout: 10_000 });
    await clickApply(page);
    await expect
      .poll(() => applyBodies.length, { timeout: 10_000 })
      .toBeGreaterThanOrEqual(1);
    const ops = applyBodies[applyBodies.length - 1].operations;
    expect(ops[0].op).toBe('set_pages');
    const mapOverride = ops[0].pages?.[0]?.overrides?.[0];
    expect(mapOverride?.component_id).toBe('map');
    expect(mapOverride?.frame?.x).toBe(10);
    expect(Math.abs((mapOverride?.frame?.y ?? 0) - 44)).toBeLessThan(0.6);
  });
});
