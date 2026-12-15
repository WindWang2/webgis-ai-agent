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
