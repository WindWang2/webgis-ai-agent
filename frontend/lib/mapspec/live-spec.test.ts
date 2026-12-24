import { describe, expect, it } from 'vitest';
import type { MapSpec } from '@/lib/mapspec-compiler/types';
import type { Layer } from '@/lib/types/layer';
import { composeLiveMapSpec, hasUsableHudRefPayload } from './live-spec';

function hudLayer(overrides: Partial<Layer> = {}): Layer {
  return {
    id: 'L1',
    name: 'Schools',
    type: 'vector',
    visible: true,
    opacity: 1,
    group: 'analysis',
    source: {
      type: 'FeatureCollection',
      features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [0, 0] } }],
    } as any,
    ...overrides,
  };
}

function committedSpec(): MapSpec {
  return {
    version: '1.0',
    sources: {
      L1: { type: 'geojson', url: 'ref:geojson-abc' },
    },
    layers: [
      {
        id: 'L1',
        source: 'L1',
        type: 'circle',
        layout: { visibility: 'visible' },
        paint: { 'circle-color': '#00f', opacity: 1 },
      },
    ],
  };
}

describe('composeLiveMapSpec', () => {
  it('keeps committed visibility when HUD hides a layer without a pending mutation', () => {
    const spec = composeLiveMapSpec(
      committedSpec(),
      { layers: [hudLayer({ visible: false })], processLayers: {}, activeFilters: {}, is3D: false },
      {},
    );
    expect(spec.layers[0].layout?.visibility).toBe('visible');
  });

  it('applies a pending visibility overlay onto the committed MapSpec', () => {
    const spec = composeLiveMapSpec(
      committedSpec(),
      { layers: [hudLayer({ visible: false })], processLayers: {}, activeFilters: {}, is3D: false },
      { L1: { visible: false } },
    );
    expect(spec.layers[0].layout?.visibility).toBe('none');
  });

  it('injects HUD source payloads so the live map can still render refs', () => {
    const spec = composeLiveMapSpec(
      committedSpec(),
      { layers: [hudLayer()], processLayers: {}, activeFilters: {}, is3D: false },
      {},
    );
    const source = spec.sources.L1 as { type: string; url?: string; inlineData?: { features?: unknown[] } };
    expect(source.inlineData?.features).toHaveLength(1);
    expect(source.url).toBeUndefined();
  });

  it('maps a HUD runtime id onto the committed source via _mapspecLayerId', () => {
    const spec = composeLiveMapSpec(
      committedSpec(),
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _mapspecLayerId: 'L1' })],
        processLayers: {},
        activeFilters: {},
        is3D: false,
      },
      {},
    );
    const source = spec.sources.L1 as { type: string; url?: string; inlineData?: { features?: unknown[] } };
    expect(source.inlineData?.features).toHaveLength(1);
    expect(source.url).toBeUndefined();
  });

  it('preserves HUD-only analysis layers alongside a committed MapSpec', () => {
    const spec = composeLiveMapSpec(
      committedSpec(),
      { layers: [hudLayer(), hudLayer({ id: 'HUD_ONLY' })], processLayers: {}, activeFilters: {}, is3D: false },
      {},
    );
    expect(spec.layers.map((layer) => layer.id)).toEqual(['L1', 'HUD_ONLY__point']);
    expect(spec.layers[0].layout?.visibility).toBe('visible');
    expect(spec.layers[1].layout?.visibility).toBe('visible');
  });

  it('shadows a custom- prefixed HUD layer whose committed layer id is the stripped id', () => {
    const committed: MapSpec = {
      version: '1.0',
      sources: { poi: { type: 'geojson', url: 'ref:geojson-poi' } },
      layers: [
        { id: 'poi', source: 'poi', type: 'circle', layout: { visibility: 'visible' } },
      ],
    };
    const spec = composeLiveMapSpec(
      committed,
      { layers: [hudLayer({ id: 'custom-poi' })], processLayers: {}, activeFilters: {}, is3D: false },
      {},
    );
    // custom- 前缀剥离后的别名与 committed 层同源 → 不得再渲染第二份。
    expect(spec.layers.map((layer) => layer.id)).toEqual(['poi']);
  });

  it('drops a pending-removed committed layer from the live spec', () => {
    const spec = composeLiveMapSpec(
      committedSpec(),
      { layers: [], processLayers: {}, activeFilters: {}, is3D: false },
      {},
      ['L1'],
    );
    expect(spec.layers).toEqual([]);
  });
});

describe('hasUsableHudRefPayload', () => {
  it('不把空 FeatureCollection 当成已解析 ref', () => {
    expect(hasUsableHudRefPayload(hudLayer({ source: { type: 'FeatureCollection', features: [] } }))).toBe(false);
    expect(hasUsableHudRefPayload(hudLayer())).toBe(true);
    // Layer['source'] 判别联合未收窄 tiles 模板形态（_tileUrl 是类型化通道）；
    // 运行时 shape 不变，仅类型断言与文件内既有 `as any` 同口径。
    expect(hasUsableHudRefPayload(hudLayer({ type: 'tile', source: { tiles: ['https://tiles.invalid/{z}/{x}/{y}.mvt'] } as unknown as Layer['source'] }))).toBe(true);
  });
});

describe('docked spec layer projection onto its ref mount', () => {
  it('keeps authoritative paint and representation on the visible mount, without a raw HUD duplicate', () => {
    const committed = committedSpec();
    committed.layers[0].layout = { visibility: 'none' };
    Object.assign(committed.layers[0], {
      representation: {
        windows: [
          { min_zoom: 0, max_zoom: 14, mode: 'point_cluster' },
          { min_zoom: 14, max_zoom: 24, mode: 'raw' },
        ],
      },
      label: { field: 'label_text', size: 18 },
    });
    committed.layers[0].paint = {
      color: '#440154',
      radius: { method: 'interpolate', field: 'nearby_count', stops: [[1, 16], [12, 576]] },
    } as any;
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _mapspecLayerId: 'L1' })],
        processLayers: {}, activeFilters: {}, is3D: false,
      },
      { L1: { visible: false } },
    );

    const mount = spec.layers.find((layer) => layer.id === 'ref:geojson-abc');
    expect(mount).toBeDefined();
    expect(mount?.source).toBe('ref:geojson-abc');
    expect(mount?.layout?.visibility).toBe('visible');
    expect(mount?.paint?.radius).toEqual(committed.layers[0].paint?.radius);
    expect((mount as any)?.representation?.windows?.[0]?.mode).toBe('point_cluster');
    expect((mount as any)?.label).toBeUndefined();
    // 原始 HUD 点层不再复制；标注仍由既有覆盖层单独承载。
    expect(spec.layers.some((layer) => layer.id === 'ref:geojson-abc__point')).toBe(false);
    const overlay = spec.layers.find((layer) => layer.id === 'L1__label_overlay');
    expect(overlay).toBeDefined();
    expect((overlay as any)?.label?.size).toBe(18);
  });
});

describe('visible mount without a pending mirror hide', () => {
  it('still projects the committed geometry onto the mount and parks the mirror', () => {
    const committed = committedSpec();
    // 镜像仍是 visible（某些 finalize/ref 路径 pending 尚未标 none）。
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _mapspecLayerId: 'L1' })],
        processLayers: {}, activeFilters: {}, is3D: false,
      },
      {},
    );
    const mirror = spec.layers.find((layer) => layer.id === 'L1');
    const mount = spec.layers.find((layer) => layer.id === 'ref:geojson-abc');
    expect(mirror?.layout?.visibility).toBe('none');
    expect(mount?.layout?.visibility).toBe('visible');
    expect(mount?.source).toBe('ref:geojson-abc');
    expect(spec.layers.some((layer) => layer.id === 'ref:geojson-abc__point')).toBe(false);
  });
});

describe('finalize-hidden mount rows', () => {
  it('does not resurrect intermediate analysis layers with expected_visible=false', () => {
    const committed = committedSpec();
    Object.assign(committed.layers[0], { cartographic_intent: { expected_visible: false } });
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _mapspecLayerId: 'L1', visible: true })],
        processLayers: {}, activeFilters: {}, is3D: false,
      },
      {},
    );
    expect(spec.layers.find((layer) => layer.id === 'L1')?.layout?.visibility).toBe('none');
    expect(spec.layers.some((layer) => layer.id === 'ref:geojson-abc')).toBe(false);
    expect(spec.layers.some((layer) => layer.id === 'ref:geojson-abc__point')).toBe(false);
  });
});

describe('multiple spec layers sharing one ref mount', () => {
  it('expands the ref group without duplicate layer ids or raw HUD geometry', () => {
    const committed = committedSpec();
    committed.sources.L1 = { type: 'geojson', ref_id: 'ref:geojson-abc' } as any;
    committed.layers.push({
      id: 'L2', source: 'L1', type: 'line',
      layout: { visibility: 'visible' }, paint: { color: '#ff0033', width: 6 },
    } as any);
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _refId: 'ref:geojson-abc', _mapspecLayerId: 'L1', visible: true })],
        processLayers: {}, activeFilters: {}, is3D: false,
      },
      {},
    );
    const mounted = spec.layers.filter((layer) => layer.source === 'ref:geojson-abc' && layer.layout?.visibility === 'visible');
    expect(mounted.map((layer) => layer.id)).toEqual(['ref:geojson-abc', 'ref:geojson-abc__spec_L2']);
    expect(new Set(mounted.map((layer) => layer.id)).size).toBe(2);
    expect(spec.layers.some((layer) => layer.id === 'ref:geojson-abc__point')).toBe(false);
  });
});

describe('six business and label layers on three ref mounts', () => {
  it('projects all six layers, including native symbol layers', () => {
    const committed = committedSpec();
    committed.sources.L1 = { type: 'geojson', ref_id: 'ref:geojson-abc' } as any;
    committed.layers = [
      { id: 'risk', source: 'L1', type: 'fill', layout: { visibility: 'visible' }, paint: { color: '#f00' } },
      { id: 'roads', source: 'L1', type: 'line', layout: { visibility: 'visible' }, paint: { color: '#f00' } },
      { id: 'shelters', source: 'L1', type: 'circle', layout: { visibility: 'visible' }, paint: { color: '#00a' } },
      { id: 'risk-labels', source: 'L1', type: 'symbol', layout: { visibility: 'visible', 'text-field': ['get', 'name'] }, paint: {} },
      { id: 'road-labels', source: 'L1', type: 'symbol', layout: { visibility: 'visible', 'text-field': ['get', 'name'] }, paint: {} },
      { id: 'shelter-labels', source: 'L1', type: 'symbol', layout: { visibility: 'visible', 'text-field': ['get', 'name'] }, paint: {} },
    ] as any;
    const spec = composeLiveMapSpec(
      committed,
      { layers: [hudLayer({ id: 'ref:geojson-abc', _refId: 'ref:geojson-abc', _mapspecLayerId: 'shelter-labels', visible: true })], processLayers: {}, activeFilters: {}, is3D: false },
      {},
    );
    const mounted = spec.layers.filter((layer) => layer.source === 'ref:geojson-abc' && layer.layout?.visibility === 'visible');
    expect(mounted).toHaveLength(6);
    expect(mounted.filter((layer) => layer.type === 'symbol')).toHaveLength(3);
  });
});

describe('placeholder panel mirror row (id === _mapspecLayerId, empty payload)', () => {
  it('is not a data host: the spec layer keeps its own ref-only source renderable', () => {
    const committed = committedSpec();
    committed.sources = { L1: { type: 'geojson', ref_id: 'ref:geojson-abc' } as any };
    // syncSpecLayersToStore 给 committed 层补的面板行：载荷是空占位，没有取数通道。
    const placeholder = {
      type: 'FeatureCollection',
      features: [],
      metadata: { ref_id: 'ref:geojson-abc' },
    } as any;
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'L1', _mapspecLayerId: 'L1', _refId: 'ref:geojson-abc', source: placeholder })],
        processLayers: {}, activeFilters: {}, is3D: false,
      },
      {},
    );
    const mirror = spec.layers.find((layer) => layer.id === 'L1');
    expect(mirror?.layout?.visibility).toBe('visible');
    expect(mirror?.source).toBe('L1');
    // committed 源保持 ref-only —— ref-source-resolver 才会拉取并注入。
    const source = spec.sources.L1 as { type: string; ref_id?: string; inlineData?: unknown };
    expect(source.ref_id).toBe('ref:geojson-abc');
    expect(source.inlineData).toBeUndefined();
    expect(spec.layers.filter((layer) => layer.source === 'L1')).toHaveLength(1);
  });

  it('mounts as usual once the mirror row carries a real payload', () => {
    const committed = committedSpec();
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'L1', _mapspecLayerId: 'L1', _refId: 'ref:geojson-abc' })],
        processLayers: {}, activeFilters: {}, is3D: false,
      },
      {},
    );
    const source = spec.sources.L1 as { inlineData?: { features?: unknown[] } };
    expect(source.inlineData?.features).toHaveLength(1);
  });
});

describe('bivariate 独处过滤的 compose 注入（qa-classic-gis Open-13）', () => {
  const bivariateLegend = {
    type: 'bivariate', matrix: 'BiPurpleOrange', n: 3,
    colors: Array.from({ length: 9 }, (_, i) => `#c0c0c${i}`),
    label_a: 'A', label_b: 'B', breaks_a: [1, 2, 3], breaks_b: [4, 5, 6],
    class_field: '__biv_class', field: '__biv_class',
  };
  function bivCommitted(): MapSpec {
    return {
      version: '1.0',
      sources: { 'result-x': { type: 'geojson', url: 'ref:geojson-biv' } },
      layers: [{
        id: 'result-x', source: 'result-x', type: 'fill',
        layout: { visibility: 'visible' },
        paint: { 'fill-color': '#888' },
        legend_spec: bivariateLegend,
      } as never],
    } as MapSpec;
  }
  function bivHudRow(): Layer {
    return hudLayer({
      id: 'result-x',
      _mapspecLayerId: 'result-x',
      _refId: 'ref:geojson-biv',
      legend_spec: bivariateLegend as never,
    } as never);
  }

  it('activeCategoryFilters 键集注入 committed 层 filter（in/__biv_class）', () => {
    const spec = composeLiveMapSpec(
      bivCommitted(),
      {
        layers: [bivHudRow()], processLayers: {}, activeFilters: {},
        activeCategoryFilters: { 'result-x': [6] }, is3D: false,
      },
      {},
    );
    const layer = spec.layers.find((l) => String(l.id).includes('result-x'));
    const filter = JSON.stringify((layer as { filter?: unknown })?.filter ?? null);
    expect(filter).toContain('__biv_class');
    expect(filter).toContain('6');
  });

  it('memo 不吞 activeCategoryFilters 翻转（solo→复位→solo 身份正确）', () => {
    const hud = {
      layers: [bivHudRow()], processLayers: {}, activeFilters: {}, is3D: false,
    } as const;
    const first = composeLiveMapSpec(bivCommitted(), { ...hud, activeCategoryFilters: { 'result-x': [6] } }, {});
    const reset = composeLiveMapSpec(bivCommitted(), { ...hud, activeCategoryFilters: {} }, {});
    const again = composeLiveMapSpec(bivCommitted(), { ...hud, activeCategoryFilters: { 'result-x': [2] } }, {});
    const f1 = JSON.stringify((first.layers[0] as { filter?: unknown })?.filter ?? null);
    const fReset = JSON.stringify((reset.layers[0] as { filter?: unknown })?.filter ?? null);
    const f2 = JSON.stringify((again.layers[0] as { filter?: unknown })?.filter ?? null);
    expect(f1).toContain('6');
    expect(fReset).not.toContain('__biv_class');
    expect(f2).toContain('2');
    expect(f2).not.toContain('"literal",[6]');
  });
});


describe('qa-rep5 Case-25: selection filter bake into mounted geometry layers', () => {
  it('bakes specId-keyed selectionFilters into the mounted fill layer filter', () => {
    const committed: MapSpec = {
      version: '1.0',
      sources: {
        'L1-src': { type: 'geojson', url: 'ref:geojson-abc' },
      },
      layers: [
        {
          id: 'L1',
          source: 'L1-src',
          type: 'fill',
          layout: { visibility: 'visible' },
          paint: { 'fill-color': '#00f', 'fill-opacity': 0.75 },
        },
      ],
    };
    const selExpr = ['in', ['to-string', ['get', 'NUTS_ID']], ['literal', ['IE06', 'LU00']]];
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _mapspecLayerId: 'L1' } as Partial<Layer>)],
        processLayers: {},
        activeFilters: {},
        selectionFilters: { L1: selExpr } as never,
        is3D: false,
      },
      {},
    );
    // 挂载投影层（id=挂载行 id）必须把选择表达式烘焙进 filter——
    // 修复前：filter 缺席，chart 刷选后地图纹丝不动
    const mounted = spec.layers.find((l) => l.id === 'ref:geojson-abc');
    expect(mounted).toBeTruthy();
    expect(mounted!.filter).toBeTruthy();
    expect(JSON.stringify(mounted!.filter)).toContain('NUTS_ID');
    expect(JSON.stringify(mounted!.filter)).toContain('IE06');
  });

  it('leaves mounted layers filterless when no selection is published', () => {
    const committed: MapSpec = {
      version: '1.0',
      sources: { 'L1-src': { type: 'geojson', url: 'ref:geojson-abc' } },
      layers: [
        { id: 'L1', source: 'L1-src', type: 'fill', layout: { visibility: 'visible' } },
      ],
    };
    const spec = composeLiveMapSpec(
      committed,
      {
        layers: [hudLayer({ id: 'ref:geojson-abc', _mapspecLayerId: 'L1' } as Partial<Layer>)],
        processLayers: {},
        activeFilters: {},
        selectionFilters: {} as never,
        is3D: false,
      },
      {},
    );
    const mounted = spec.layers.find((l) => l.id === 'ref:geojson-abc');
    expect(mounted).toBeTruthy();
    expect((mounted as { filter?: unknown }).filter).toBeFalsy();
  });
});
