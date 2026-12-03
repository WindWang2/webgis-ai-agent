/**
 * §13 Live/Export Parity 矩阵 —— 目标要求的十维 parity 契约位：
 *
 *   component presence / placement / variant / binding / collapsed state /
 *   legend content / colorbar range / annotation text / inset extent /
 *   chart data
 *
 * 语义锚点：live（resolveMapComponents，MapSpecChrome 挂载语义）与
 * export（buildExportChrome，PNG/PDF/SVG 共用画布 chrome 链 —— SVG 为
 * 位图包装、PDF 为画布嵌入，因此画布 chrome 即三格式语义源）。
 * 一份综合 MapSpec 驱动，逐维断言两侧一致（确定性、无 map 实例）。
 */
import { describe, expect, it } from 'vitest';
import { resolveMapComponents } from '@/lib/map-components/resolve-components';
import catalog from '@/lib/map-components/component-catalog.generated.json';
import {
  buildExportChrome,
  VISUAL_TYPES,
  type BuildExportChromeOptions,
  type ExportDegradationCode,
} from '@/lib/map-kit/export-chrome';
import { CHROME_RENDERABLE_TYPES as LIVE_CHROME_TYPES } from '@/lib/map-components/chrome-types';


const LEGEND_SPECS = {
  'heat-1': {
    type: 'continuous',
    field: 'kernel 密度',
    min: 0.2,
    max: 48.5,
    palette_colors: ['#1e3a8a', '#ef4444'],
    unit: '人/km²',
  },
  'district-1': {
    type: 'graduated',
    field: '学校数',
    breaks: [0, 10, 20, 50],
    palette_colors: ['#edf8e9', '#bae4b3', '#74c476'],
  },
} as unknown as BuildExportChromeOptions['legendSpecsByLayer'];

const INLINE_CHART = {
  type: 'bar',
  title: '各区学校数量',
  data: [{ name: '锦江', value: 12 }, { name: '青羊', value: 9 }],
};

const COMPREHENSIVE_SPEC = {
  layout: {
    components: [
      { id: 'title', type: 'title', enabled: true, position: 'top-center',
        options: { text: '成都学校分布' } },
      { id: 'subtitle', type: 'subtitle', enabled: true, position: 'top-center',
        options: { text: '2025 年秋季学期' } },
      { id: 'cb-main', type: 'continuous_colorbar', enabled: true,
        position: 'bottom-right', options: { layerId: 'heat-1' } },
      { id: 'lg-dist', type: 'legend', enabled: true,
        position: 'bottom-left', options: { layerId: 'district-1' } },
      { id: 'border', type: 'map_border', enabled: true, variant: 'academic' },
      { id: 'inset-1', type: 'inset_map', enabled: true, position: 'top-right',
        options: { bbox: [97, 26, 108, 34], mainBbox: [103.9, 30.6, 104.2, 30.8],
                   label: '中国范围' } },
      { id: 'note-text', type: 'annotation', enabled: true, position: 'top-left',
        options: { variant: 'text', text: '数据来源：成都市教育局' } },
      { id: 'note-callout', type: 'annotation', enabled: true,
        options: { variant: 'callout', text: '汶川震中 M8.0', anchor: [103.4, 31.0] } },
      { id: 'chart-a', type: 'chart_panel', enabled: true,
        options: { chart: INLINE_CHART } },
      { id: 'chart-b', type: 'chart_panel', enabled: true,
        options: { chartRef: 'ref:chart-type-mix' },
        placement: { mode: 'floating', x: 400, y: 40, collapsed: true } },
      { id: 'stats', type: 'statistics_panel', enabled: true,
        options: { stats: { title: '统计', items: [{ label: '总数', value: 128 }] } },
        placement: { mode: 'floating', x: 20, y: 300, collapsed: true } },
    ],
  },
} as const;

function buildOpts(): BuildExportChromeOptions {
  return {
    spec: COMPREHENSIVE_SPEC as unknown as BuildExportChromeOptions['spec'],
    viewport: { width: 1200, height: 800 },
    legendSpecsByLayer: LEGEND_SPECS,
    loadChart: async (ref) =>
      ref === 'ref:chart-type-mix'
        ? ({ type: 'pie', title: '学校类别构成', data: [{ name: '小学', value: 64 }] } as never)
        : null,
  };
}

const CANVAS = { width: 1200, height: 800 };

describe('§13 live/export semantic parity（十维矩阵）', () => {
  it('① component presence：每个 enabled 可视组件都进入导出模型', async () => {
    const live = resolveMapComponents(COMPREHENSIVE_SPEC as never).filter((c) => c.enabled);
    const model = await buildExportChrome(buildOpts(), CANVAS);
    const exportIds = new Set<string>();
    if (model.title) exportIds.add(model.title.kind === 'title' ? 'title' : model.title.kind);
    if (model.subtitle) exportIds.add('subtitle');
    if (model.northArrow) exportIds.add('north_arrow');
    if (model.scaleBar) exportIds.add('scale_bar');
    if (model.attribution) exportIds.add('attribution');
    if (model.border) exportIds.add('map_border');
    for (const _el of model.legends) exportIds.add('legend');
    for (const _el of model.colorbars) exportIds.add('continuous_colorbar');
    for (const _el of model.insets) exportIds.add('inset_map');
    for (const el of model.panels) {
      if (el.kind === 'statistics') exportIds.add('statistics_panel');
      if (el.kind === 'chart') exportIds.add('chart_panel');
      if (el.kind === 'annotation') exportIds.add('annotation');
    }
    for (const c of live) {
      expect(exportIds.has(c.type), `export missing live component ${c.id} (${c.type})`).toBe(true);
    }
  });

  it('② placement：anchored 导出槽位 === live anchor；floating 盒 1:1 保持', async () => {
    const model = await buildExportChrome(buildOpts(), CANVAS);
    const liveById = new Map(
      resolveMapComponents(COMPREHENSIVE_SPEC as never)
        .filter((c) => c.enabled)
        .map((c) => [c.id, c]),
    );
    // anchored：inset top-right
    expect(model.insets[0].anchor).toBe(liveById.get('inset-1')!.anchor);
    // floating 1:1（viewport == canvas，无缩放；未越界 → 不夹取）
    const chartB = model.panels.find((p) => p.kind === 'chart' && p.rect);
    expect(chartB!.rect).toEqual({ x: 400, y: 40 });
    const stats = model.panels.find((p) => p.kind === 'statistics');
    expect(stats!.rect).toEqual({ x: 20, y: 300 });
  });

  it('③ variant：map_border academic 变体两侧一致', async () => {
    const model = await buildExportChrome(buildOpts(), CANVAS);
    expect(model.border!.variant).toBe('academic');
    const live = resolveMapComponents(COMPREHENSIVE_SPEC as never)
      .find((c) => c.id === 'border');
    expect(live!.variant).toBe('academic');
  });

  it('④ binding：图例/色条绑定各自图层的 legend_spec（引用一致）', async () => {
    const model = await buildExportChrome(buildOpts(), CANVAS);
    expect(model.colorbars).toHaveLength(1);
    expect(model.colorbars[0].legendSpec).toBe(LEGEND_SPECS['heat-1']);
    expect(model.legends).toHaveLength(1);
    expect(model.legends[0].legendSpec).toBe(LEGEND_SPECS['district-1']);
    const liveCb = resolveMapComponents(COMPREHENSIVE_SPEC as never)
      .find((c) => c.id === 'cb-main');
    expect(liveCb!.layerId).toBe('heat-1');
  });

  it('⑤ collapsed state：折叠的 chart/statistics 导出折叠标题条（不展开）', async () => {
    const model = await buildExportChrome(buildOpts(), CANVAS);
    const chartB = model.panels.find((p) => p.kind === 'chart' && p.rect);
    expect(chartB!.text).toBe('学校类别构成'); // collapsed → text 携带 ref 图表标题
    const chartA = model.panels.find((p) => p.kind === 'chart' && !p.rect);
    expect(chartA!.text).toBeUndefined(); // 未折叠 → 正常绘制
    const stats = model.panels.find((p) => p.kind === 'statistics');
    expect(stats!.text).toBe('统计');
  });

  it('⑥⑦ legend content / colorbar range：内容与量化范围同源', async () => {
    const model = await buildExportChrome(buildOpts(), CANVAS);
    const cbSpec = model.colorbars[0].legendSpec as { min: number; max: number; unit: string };
    expect(cbSpec.min).toBe(0.2);
    expect(cbSpec.max).toBe(48.5);
    expect(cbSpec.unit).toBe('人/km²');
    const lgSpec = model.legends[0].legendSpec as { breaks: number[] };
    expect(lgSpec.breaks).toEqual([0, 10, 20, 50]);
  });

  it('⑧⑨⑩ annotation text / inset extent / chart data 同链', async () => {
    const model = await buildExportChrome(buildOpts(), CANVAS);
    const annotations = model.panels.filter((p) => p.kind === 'annotation');
    const callout = annotations.find((p) => p.anchorCoordinate);
    expect(callout!.text).toBe('汶川震中 M8.0');
    expect(callout!.anchorCoordinate).toEqual([103.4, 31.0]);
    expect(annotations.some((p) => p.text === '数据来源：成都市教育局')).toBe(true);

    expect(model.insets[0].insetBbox).toEqual({ west: 97, south: 26, east: 108, north: 34 });
    expect(model.insets[0].insetMainBbox).toEqual({ west: 103.9, south: 30.6, east: 104.2, north: 30.8 });
    expect(model.insets[0].text).toBe('中国范围');

    const charts = model.panels.filter((p) => p.kind === 'chart');
    const inline = charts.find((p) => !p.rect);
    expect(inline!.chart!.data).toEqual(INLINE_CHART.data);
    const fromRef = charts.find((p) => p.rect);
    expect(fromRef!.chart!.type).toBe('pie'); // ref:chart-type-mix 经 loadChart 拉取
  });

  it('禁用组件不进导出模型（enabled parity）', async () => {
    const spec = {
      layout: { components: [
        { id: 'title', type: 'title', enabled: true, options: { text: 'T' } },
        { id: 'cb', type: 'continuous_colorbar', enabled: false, options: { layerId: 'heat-1' } },
      ] },
    };
    const model = await buildExportChrome(
      { ...(buildOpts()), spec: spec as never },
      CANVAS,
    );
    expect(model.colorbars).toHaveLength(0);
    expect(model.colorbar).toBeUndefined();
  });
});


/**
 * Wave 9（audit 06）：live/export 组件词表反向 parity 锁。
 * export 侧 VISUAL_TYPES 必须被 live 侧 CHROME_RENDERABLE_TYPES（map-panel
 * 的 MapSpecChrome 挂载判定）覆盖 —— 否则「导出画得出、live 画不出来」
 * （披露族/table_panel 曾缺行：disclosure-only spec 导出有 chrome、live 空白）。
 */
describe('Wave 9 · live ↔ export chrome vocabulary parity', () => {
  // Review R1（MAJOR-3）：live 词表从共享模块导入（单一来源，无手工镜像）。
  const { CHROME_RENDERABLE_TYPES } = { CHROME_RENDERABLE_TYPES: LIVE_CHROME_TYPES };

  it('VISUAL_TYPES ⊆ CHROME_RENDERABLE_TYPES（导出所画 live 必画）', () => {
    const missing: string[] = [];
    for (const type of VISUAL_TYPES) {
      if (!CHROME_RENDERABLE_TYPES.has(type)) missing.push(type);
    }
    expect(missing, `export 可渲染而 live 不挂 chrome：${missing.join(', ')}`).toEqual([]);
  });

  it('披露族与 table_panel 回归锁定（audit 06 缺口）', () => {
    for (const type of ['methodology_note', 'uncertainty_panel', 'decision_panel', 'table_panel']) {
      expect(VISUAL_TYPES.has(type)).toBe(true);
      expect(CHROME_RENDERABLE_TYPES.has(type)).toBe(true);
    }
  });
});

describe('Wave 9 · 显式降级诊断', () => {
  it('chartRef 拉取失败记录 chart_ref_unavailable（不再静默缺席）', async () => {
    const { buildExportChrome } = await import('./export-chrome');
    const spec = {
      layout: {
        components: [{
          id: 'chart-1', type: 'chart_panel', enabled: true,
          position: 'top-left',
          options: { chartRef: 'ref:chart/missing' },
        }],
      },
    };
    const model = await buildExportChrome(
      {
        spec,
        viewport: { width: 800, height: 600 },
        legendSpecsByLayer: {},
        loadChart: async () => null,
      } as BuildExportChromeOptions,
      { width: 800, height: 600 },
    );
    expect(model.panels.some((p) => p.kind === 'chart')).toBe(false);
    expect(model.degradations).toHaveLength(1);
    expect(model.degradations[0].code).toBe('chart_ref_unavailable');
    expect(model.degradations[0].componentId).toBe('chart-1');
  });

  it('无降级时 degradations 为空数组', async () => {
    const { buildExportChrome } = await import('./export-chrome');
    const model = await buildExportChrome(
      {
        spec: { layout: { components: [{ id: 't', type: 'title', enabled: true, position: 'top-center', options: { text: 'T' } }] } },
        viewport: { width: 800, height: 600 },
        legendSpecsByLayer: {},
      } as BuildExportChromeOptions,
      { width: 800, height: 600 },
    );
    expect(model.degradations).toEqual([]);
  });
});

describe('V5 · 渲染诊断词表对齐（ADR-0118 D1）', () => {
  // 唯一权威：app/lib/cartography/render_diagnostics.py，经目录导出。
  const authoritative = new Set(
    (catalog as unknown as { renderDiagnostics: { code: string }[] })
      .renderDiagnostics.map((d) => d.code),
  );

  it('前端 ExportDegradation 码必须是后端权威词表的子集', () => {
    // review-r1：label_suppressed_too_long 移除（无发射器死码），词表 19→18。
    expect(authoritative.size).toBeGreaterThanOrEqual(18);
    const frontendCodes: ExportDegradationCode[] = [
      'chart_ref_unavailable',
      'chart_kind_unsupported_export',
      'table_ref_unavailable',
      'component_skipped_invalid',
      'label_truncated',
      'legend_entries_truncated',
      'features_truncated',
      'export_timeout_partial',
      'vector_svg_fallback_raster',
      'basemap_omitted_vector_svg',
      'pdf_text_rasterized_cjk',
      'comparison_second_view_not_exported',
      'comparison_export_composed',
      'comparison_review_only_not_exported',
      'comparison_export_metadata',
      'cartogram_unsupported',
      'small_multiple_panel_skipped',
      'atlas_page_skipped',
      'atlas_page_limit_truncated',
      'terrain_3d_scale_caveat',
    ];
    for (const code of frontendCodes) {
      expect(authoritative.has(code), `code ${code} 不在后端权威词表`).toBe(true);
    }
  });
});

// ── W7（ADR-0118）：导出真相与 live 合成对齐 ────────────────────────────
import { vi } from 'vitest';
import { composeExportSpec } from './exporter';
import { drawChromeLegend, drawChromeColorbar } from './export-chrome';
import { legendEntries } from '@/components/map/map-components/legends';

/** 画布绘制捕获（drawChrome* 纯绘制函数的断言面）。 */
function makeDrawCtx() {
  const calls = { text: [] as string[], fills: [] as unknown[] };
  const ctx = {
    fillText: vi.fn((s: string) => calls.text.push(String(s))),
    measureText: vi.fn(() => ({ width: 40 })),
    fillRect: vi.fn(),
    strokeRect: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    closePath: vi.fn(),
    arcTo: vi.fn(),
    arc: vi.fn(),
    fill: vi.fn(),
    stroke: vi.fn(),
    save: vi.fn(),
    restore: vi.fn(),
    translate: vi.fn(),
    rotate: vi.fn(),
    createLinearGradient: vi.fn(() => ({ addColorStop: vi.fn() })),
    set fillStyle(v: unknown) { calls.fills.push(v); },
    get fillStyle() { return ''; },
    set font(_v: string) {},
    get font() { return ''; },
    set strokeStyle(_v: string) {},
    set lineWidth(_v: number) {},
    set textAlign(_v: string) {},
    set shadowColor(_v: string) {},
    set shadowBlur(_v: number) {},
  } as unknown as CanvasRenderingContext2D;
  const d = {
    ctx,
    darkMode: false,
    scalePx: (v: number) => v,
    targetW: 1200,
    targetH: 800,
    style: { fontFamily: 'sans-serif', accentColor: '#3182bd' },
  } as unknown as Parameters<typeof drawChromeLegend>[0];
  return { d, calls };
}

describe('W7 · 导出真相 parity（ADR-0118）', () => {
  it('① pending 合并：composeExportSpec 与 live composeLiveMapSpec 同源（可见性翻转/移除进导出）', async () => {
    const committed = {
      layout: { components: [] },
      sources: {},
      layers: [
        { id: 'lyr-a', type: 'fill', source: 'lyr-a', layout: { visibility: 'visible' }, paint: {} },
        { id: 'lyr-b', type: 'fill', source: 'lyr-b', layout: { visibility: 'visible' }, paint: {} },
      ],
    };
    const hud = { layers: [], processLayers: {}, activeFilters: {}, selectionFilters: {}, is3D: false };
    const plain = await composeExportSpec(committed as never, hud as never, {}, []);
    expect((plain as { layers?: unknown[] }).layers).toHaveLength(2);

    const merged = (await composeExportSpec(
      committed as never,
      hud as never,
      { 'lyr-a': { visible: false } },
      ['lyr-b'],
    )) as { layers?: Array<{ id: string; layout?: { visibility?: string } }> };
    expect(merged.layers?.find((l: { id: string }) => l.id === 'lyr-a')?.layout?.visibility).toBe('none');
    expect(merged.layers?.some((l: { id: string }) => l.id === 'lyr-b')).toBe(false);
  });

  it('② 图例标题 parity：导出画 legend.title（live 同源），缺失回退字段格式', async () => {
    const opts = buildOpts();
    opts.legendSpecsByLayer = {
      'district-1': {
        type: 'graduated',
        field: '学校数',
        breaks: [0, 10],
        palette_colors: ['#edf8e9'],
        title: '学校密度图例',
      } as never,
    };
    const model = await buildExportChrome(opts, CANVAS);
    expect((model.legends[0].legendSpec as { title?: string }).title).toBe('学校密度图例');

    const { d, calls } = makeDrawCtx();
    drawChromeLegend(d, model.legends[0], { marginX: 10 });
    expect(calls.text).toContain('学校密度图例');
    expect(calls.text.some((s) => s.startsWith('字段: '))).toBe(false);
  });

  it('②b 图例标题缺省回退「字段: xxx」（旧 spec 不回归）', () => {
    const { d, calls } = makeDrawCtx();
    drawChromeLegend(
      d,
      {
        kind: 'legend',
        anchor: 'bottom-left',
        legendSpec: {
          type: 'graduated',
          field: '学校数',
          breaks: [0, 10],
          palette_colors: ['#edf8e9'],
        },
      } as never,
      { marginX: 10 },
    );
    expect(calls.text).toContain('字段: 学校数');
  });

  it('③ 死词表发射：未知 chart kind 补发 chart_kind_unsupported_export', async () => {
    const spec = {
      layout: {
        components: [{
          id: 'chart-v', type: 'chart_panel', enabled: true, position: 'top-left',
          options: { chart: { type: 'violin', title: '分布', data: [{ name: 'a', value: 1 }] } },
        }],
      },
    };
    const model = await buildExportChrome(
      { spec, viewport: { width: 800, height: 600 }, legendSpecsByLayer: {} } as BuildExportChromeOptions,
      { width: 800, height: 600 },
    );
    expect(model.degradations).toContainEqual(
      expect.objectContaining({ code: 'chart_kind_unsupported_export', componentId: 'chart-v', detail: 'violin' }),
    );
  });

  it('③b 绑定缺失：legend 组件找不到 legend_spec 补发 component_skipped_invalid', async () => {
    const spec = {
      layout: {
        components: [{
          id: 'lg-x', type: 'legend', enabled: true, position: 'bottom-left',
          options: { layerId: 'missing-layer' },
        }],
      },
    };
    const model = await buildExportChrome(
      { spec, viewport: { width: 800, height: 600 }, legendSpecsByLayer: {} } as BuildExportChromeOptions,
      { width: 800, height: 600 },
    );
    expect(model.degradations).toContainEqual(
      expect.objectContaining({ code: 'component_skipped_invalid', componentId: 'lg-x' }),
    );
  });

  it('③c 图例条目 >8：live 仅示前 8 的差异以 legend_entries_truncated 披露', async () => {
    const categories = Array.from({ length: 10 }, (_, i) => ({ key: `k${i}`, color: '#888', label: `类${i}` }));
    const opts = buildOpts();
    opts.legendSpecsByLayer = {
      'district-1': { type: 'categorical', field: '类型', categories } as never,
    };
    const model = await buildExportChrome(opts, CANVAS);
    expect(model.degradations).toContainEqual(
      expect.objectContaining({ code: 'legend_entries_truncated', detail: '8' }),
    );
  });

  it('④ nodata parity：live legendEntries 与 export drawChromeLegend 同源渲染 nodata', () => {
    const spec = {
      type: 'graduated',
      field: '学校数',
      breaks: [0, 10],
      palette_colors: ['#edf8e9'],
      nodata: { color: '#e2e8f0', label: '缺失数据' },
    } as never;

    // live 侧（legends.tsx legendEntries）
    const entries = legendEntries(spec);
    expect(entries.at(-1)).toEqual({ color: '#e2e8f0', label: '缺失数据' });

    // export 侧（drawChromeLegend）
    const { d, calls } = makeDrawCtx();
    drawChromeLegend(
      d,
      { kind: 'legend', anchor: 'bottom-left', legendSpec: spec } as never,
      { marginX: 10 },
    );
    expect(calls.text).toContain('缺失数据');
  });

  it('④b nodata：export drawChromeColorbar 渲染 nodata 色块条目', () => {
    const { d, calls } = makeDrawCtx();
    drawChromeColorbar(
      d,
      {
        kind: 'colorbar',
        anchor: 'bottom-right',
        legendSpec: {
          type: 'continuous',
          field: '密度',
          min: 0,
          max: 10,
          palette_colors: ['#111', '#222'],
          nodata: { color: '#e2e8f0', label: '无数据' },
        },
      } as never,
      { marginX: 10 },
    );
    expect(calls.text).toContain('无数据');
  });
});
