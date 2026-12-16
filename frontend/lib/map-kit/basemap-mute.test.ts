import { describe, it, expect } from 'vitest';
import { makeMockMaplibreMap } from '../../test/__mocks__/maplibre-map';
import type { Map as MaplibreMap } from 'maplibre-gl';
import {
  BASEMAP_MUTE_LAYER_ID,
  BASEMAP_MUTE_MAX_OPACITY,
  applyBasemapMute,
  basemapMuteBeforeId,
  basemapMuteOpacity,
  noteBasemapStyleLoaded,
} from './basemap-mute';

/**
 * 底图压饱和（视觉闭环 QA Case 7）：应急态势图要「压低底图饱和度」。
 * 薄纱是真实图层 —— 位置契约：底图带之上、第一个非底图层之下；
 * 随画布导出；幂等；mute=0 移除。
 */
/** 这些函数按 MapLibre Map 取图；mock 只实现它们触达的成员（与其它用例同款转接）。 */
function asMap(map: ReturnType<typeof makeMockMaplibreMap>) {
  return map as unknown as MaplibreMap;
}

function addBasemap(map: ReturnType<typeof makeMockMaplibreMap>) {
  map.addSource('bm-raster', { type: 'raster', tiles: ['https://tiles.example/{z}/{x}/{y}.png'] });
  map.addLayer({ id: 'bg', type: 'background', paint: {} });
  map.addLayer({ id: 'bm-raster', type: 'raster', source: 'bm-raster' });
}

function addThematic(map: ReturnType<typeof makeMockMaplibreMap>) {
  map.addSource('spec-src', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  map.addLayer({ id: 'districts__fill', type: 'fill', source: 'spec-src' });
}

describe('noteBasemapStyleLoaded — 底图带快照', () => {
  it('瓦片源图层 + 无 source 的 background 算底图；GeoJSON 源不算', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    addThematic(map);
    const band = noteBasemapStyleLoaded(asMap(map));
    expect([...band].sort()).toEqual(['bg', 'bm-raster']);
  });

  it('style.load 时快照：随后重挂的专题层即使也用瓦片源也不进底图带', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    noteBasemapStyleLoaded(asMap(map));
    map.addSource('custom-tiles', { type: 'raster', tiles: ['https://x/{z}/{x}/{y}.png'] });
    map.addLayer({ id: 'custom-tiles', type: 'raster', source: 'custom-tiles' });
    expect(basemapMuteBeforeId(asMap(map))).toBe('custom-tiles');
  });

  it('没有快照时按源类型现场判定', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    addThematic(map);
    expect(basemapMuteBeforeId(asMap(map))).toBe('districts__fill');
  });
});

describe('applyBasemapMute — 薄纱', () => {
  it('薄纱插在第一个非底图层之前，透明度随 mute 线性', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    noteBasemapStyleLoaded(asMap(map));
    addThematic(map);
    applyBasemapMute(asMap(map), 0.5);
    expect(map._calls.addLayer.at(-1)?.beforeId).toBe('districts__fill');
    const veil = map._calls.addLayer.at(-1)?.def;
    expect(veil?.id).toBe(BASEMAP_MUTE_LAYER_ID);
    expect(veil?.type).toBe('background');
    expect(veil?.paint?.['background-opacity']).toBeCloseTo(BASEMAP_MUTE_MAX_OPACITY * 0.5, 10);
    expect(basemapMuteOpacity(asMap(map))).toBeCloseTo(BASEMAP_MUTE_MAX_OPACITY * 0.5, 10);
  });

  it('没有专题层时薄纱置顶（底图之上）；专题层随后落在其上', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    noteBasemapStyleLoaded(asMap(map));
    applyBasemapMute(asMap(map), 0.8);
    expect(map._calls.addLayer.at(-1)?.beforeId).toBeNull();
    addThematic(map);
    const order = map.getStyle().layers.map((l) => l.id);
    expect(order.indexOf(BASEMAP_MUTE_LAYER_ID)).toBeLessThan(order.indexOf('districts__fill'));
  });

  it('幂等：重复调用只更新透明度，不重复加层', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    noteBasemapStyleLoaded(asMap(map));
    applyBasemapMute(asMap(map), 0.3);
    applyBasemapMute(asMap(map), 0.9);
    expect(map.getStyle().layers.filter((l) => l.id === BASEMAP_MUTE_LAYER_ID)).toHaveLength(1);
    expect(basemapMuteOpacity(asMap(map))).toBeCloseTo(BASEMAP_MUTE_MAX_OPACITY * 0.9, 10);
  });

  it('越界 / 非数值的 mute 被钳到 [0,1]', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    applyBasemapMute(asMap(map), 7);
    expect(basemapMuteOpacity(asMap(map))).toBeCloseTo(BASEMAP_MUTE_MAX_OPACITY, 10);
    applyBasemapMute(asMap(map), Number.NaN);
    expect(map.getLayer(BASEMAP_MUTE_LAYER_ID)).toBeNull();
  });

  it('层序被 reconcile 打乱后（薄纱跑到专题层之上）再应用会挪回去', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    noteBasemapStyleLoaded(asMap(map));
    applyBasemapMute(asMap(map), 0.6);
    addThematic(map);
    // 模拟层序同步把薄纱抬到了顶
    map.moveLayer(BASEMAP_MUTE_LAYER_ID, null);
    expect(map.getStyle().layers.at(-1)?.id).toBe(BASEMAP_MUTE_LAYER_ID);
    applyBasemapMute(asMap(map), 0.6);
    const order = map.getStyle().layers.map((l) => l.id);
    expect(order.indexOf(BASEMAP_MUTE_LAYER_ID)).toBeLessThan(order.indexOf('districts__fill'));
    expect(order.indexOf(BASEMAP_MUTE_LAYER_ID)).toBeGreaterThan(order.indexOf('bm-raster'));
  });

  it('mute=0 移除薄纱（没有薄纱时也无害）', () => {
    const map = makeMockMaplibreMap();
    addBasemap(map);
    applyBasemapMute(asMap(map), 0);
    expect(map.getLayer(BASEMAP_MUTE_LAYER_ID)).toBeNull();
    applyBasemapMute(asMap(map), 0.5);
    applyBasemapMute(asMap(map), 0);
    expect(map.getLayer(BASEMAP_MUTE_LAYER_ID)).toBeNull();
  });
});
