import { describe, expect, it } from 'vitest';
import type { MapSpec, MapSpecLayer } from '@/lib/mapspec-compiler/types';
import { labelOverlayLayers, LABEL_OVERLAY_SUFFIX } from './label-overlay';

function specLayer(overrides: Partial<MapSpecLayer> & { id: string }): MapSpecLayer {
  return {
    source: 'S',
    type: 'fill',
    layout: { visibility: 'none' },
    paint: { 'fill-color': '#ff0000', 'fill-opacity': 0.4, 'line-opacity': 0.8 },
    label: { field: 'label_text' },
    ...overrides,
  } as unknown as MapSpecLayer;
}

const MOUNT_VISIBLE = [{ id: 'ref:geojson-x', visible: true, _mapspecLayerId: 'L1' }];
const SOURCES = {
  S: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
  'ref:geojson-x': { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [{ type: 'Feature', properties: { label_text: '甲区：90 所' }, geometry: { type: 'Point', coordinates: [104, 30] } }] } },
} as MapSpec['sources'];

describe('labelOverlayLayers（视觉闭环 QA Case 2 缺口 G：镜像停靠不丢标注）', () => {
  it('被停靠 + 有可见挂载行 + 声明 label → 追加仅标注克隆层', () => {
    const out = labelOverlayLayers([specLayer({ id: 'L1' })], MOUNT_VISIBLE, SOURCES);
    expect(out.length).toBe(1);
    const clone = out[0];
    expect(clone.id).toBe(`L1${LABEL_OVERLAY_SUFFIX}`);
    expect(clone.layout?.visibility).toBe('visible');
    expect((clone as unknown as { label: { field: string } }).label.field).toBe('label_text');
    // 几何 alpha 按类型清零，标注通道不动；fill 层绝不写 fill-extrusion 键
    expect(clone.paint?.['fill-opacity']).toBe(0);
    expect(clone.paint?.['fill-extrusion-opacity']).toBeUndefined();
    expect(clone.paint?.['line-opacity']).toBe(0.8); // 非本类型词表的原样保留
    expect(clone.paint?.['fill-color']).toBe('#ff0000');
    // 源层不被修改
    expect(out[0]).not.toBeNull();
  });

  it('主层自己可见 → 不克隆（主层自己出标注）', () => {
    const out = labelOverlayLayers([specLayer({ id: 'L1', layout: { visibility: 'visible' } })], MOUNT_VISIBLE, SOURCES);
    expect(out).toEqual([]);
  });

  it('挂载行也隐藏（轮次聚焦真收起）→ 不克隆', () => {
    const out = labelOverlayLayers([specLayer({ id: 'L1' })], [{ id: 'ref:geojson-x', visible: false, _mapspecLayerId: 'L1' }], SOURCES);
    expect(out).toEqual([]);
  });

  it('无 label 声明 → 不克隆', () => {
    const layer = specLayer({ id: 'L1' });
    delete (layer as unknown as { label?: unknown }).label;
    expect(labelOverlayLayers([layer], MOUNT_VISIBLE, SOURCES)).toEqual([]);
  });

  it('ref-only（数据未到位）源 → 不克隆', () => {
    const sources = { 'ref:geojson-x': { type: 'geojson', ref_id: 'ref:geojson-pending' } } as MapSpec['sources'];
    expect(labelOverlayLayers([specLayer({ id: 'L1' })], MOUNT_VISIBLE, sources)).toEqual([]);
  });

  it('其他层的可见挂载行不会误触发本层克隆', () => {
    const out = labelOverlayLayers([specLayer({ id: 'L1' })], [{ id: 'ref:geojson-other', visible: true, _mapspecLayerId: 'OTHER' }], SOURCES);
    expect(out).toEqual([]);
  });
});

describe('composeLiveMapSpec 集成：覆盖层位于图层栈末尾', () => {
  it('被 pending 停靠的标注层在挂载行可见时以仅标注形态出栈', async () => {
    const { composeLiveMapSpec } = await import('./live-spec');
    const committed = {
      version: '1.0',
      sources: { S: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } } },
      layers: [specLayer({ id: 'L1' })],
    } as MapSpec;
    const hudRow = {
      id: 'ref:geojson-x',
      name: 'mount',
      type: 'vector',
      visible: true,
      opacity: 0.4,
      group: 'analysis',
      _mapspecLayerId: 'L1',
      _refId: 'ref:geojson-x',
      source: {
        type: 'FeatureCollection',
        features: [{
          type: 'Feature',
          properties: { label_text: '甲区：90 所' },
          geometry: { type: 'Polygon', coordinates: [[[104, 30], [104.1, 30], [104.1, 30.1], [104, 30.1], [104, 30]]] },
        }],
      },
    } as never;
    const result = composeLiveMapSpec(
      committed,
      { layers: [hudRow], processLayers: {}, activeFilters: {}, is3D: false },
      { L1: { visible: false } },
    );
    const ids = result.layers.map((l) => l.id);
    expect(ids[ids.length - 1]).toBe(`L1${LABEL_OVERLAY_SUFFIX}`);
    const overlay = result.layers[result.layers.length - 1];
    expect(overlay.layout?.visibility).toBe('visible');
    expect(overlay.paint?.['fill-opacity']).toBe(0);
    expect(overlay.source).toBe('ref:geojson-x');
  });
});

describe('composeLiveMapSpec 集成（真实场景）：committed 源 ref-only、数据由挂载行提供', () => {
  it('覆盖层按合并后的源判数据就绪（不再被 ref-only 误判吞掉）', async () => {
    const { composeLiveMapSpec } = await import('./live-spec');
    const committed = {
      version: '1.0',
      sources: { S: { type: 'geojson', ref_id: 'ref:geojson-x' } },
      layers: [specLayer({ id: 'L1' })],
    } as MapSpec;
    const hudRow = {
      id: 'ref:geojson-x',
      name: 'mount',
      type: 'vector',
      visible: true,
      opacity: 0.4,
      group: 'analysis',
      _mapspecLayerId: 'L1',
      _refId: 'ref:geojson-x',
      source: {
        type: 'FeatureCollection',
        features: [{
          type: 'Feature',
          properties: { label_text: '甲区：90 所' },
          geometry: { type: 'Polygon', coordinates: [[[104, 30], [104.1, 30], [104.1, 30.1], [104, 30.1], [104, 30]]] },
        }],
      },
    } as never;
    const result = composeLiveMapSpec(
      committed,
      { layers: [hudRow], processLayers: {}, activeFilters: {}, is3D: false },
      { L1: { visible: false } },
    );
    const ids = result.layers.map((l) => l.id);
    expect(ids).toContain(`L1${LABEL_OVERLAY_SUFFIX}`);
    const overlay = result.layers[result.layers.length - 1];
    expect(overlay.layout?.visibility).toBe('visible');
    expect(overlay.paint?.['fill-opacity']).toBe(0);
    expect(overlay.source).toBe('ref:geojson-x');
  });
});

describe('labelsOnlyClone 的逐类型词表（Case 2 r4：unknown property 复盘）', () => {
  it('line 层只清 line-opacity，不写 fill 系键', () => {
    const out = labelOverlayLayers([specLayer({ id: 'L1', type: 'line', paint: { 'line-color': '#00f' } })], MOUNT_VISIBLE, SOURCES);
    expect(out.length).toBe(1);
    expect(out[0].paint?.['line-opacity']).toBe(0);
    expect(out[0].paint?.['fill-opacity']).toBeUndefined();
    expect(out[0].paint?.['fill-extrusion-opacity']).toBeUndefined();
  });

  it('symbol 层不克隆（其本身就是标注）', () => {
    const out = labelOverlayLayers([specLayer({ id: 'L1', type: 'symbol' })], MOUNT_VISIBLE, SOURCES);
    expect(out).toEqual([]);
  });
});
