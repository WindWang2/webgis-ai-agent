import { afterEach, describe, expect, it, vi } from 'vitest';
import { layerCommands } from './layerCommands';
import type { MapCommandContext } from './types';
import * as renderer from '@/lib/map-kit/renderer';
import { makeMockMaplibreMap } from '@/test/__mocks__/maplibre-map';
import { commitMapSpecDocument, resetLiveState } from '@/lib/mapspec/session-cursor';

// 保持真实 renderer（retypeLayer / matchMapLayers 都是真实现）；只有属性级
// 更新被打桩，便于断言「重建之后再走属性更新」的调用序列。
vi.mock('@/lib/map-kit/renderer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/map-kit/renderer')>()),
  updateLayerStyle: vi.fn(),
}));

function styleCtx(map: any, layers: any[]) {
  const updateLayer = vi.fn();
  const hud = { layers, updateLayer };
  const ctx = {
    map,
    popAction: () => {},
    setDeferredPop: () => {},
    safePop: () => {},
    getHudState: () => hud,
    setSelectedBaseLayer: () => {},
    command: 'layer_style_update',
    params: {},
  } as unknown as MapCommandContext;
  return { ctx, updateLayer };
}

describe('retypeLayer', () => {
  it('按同 id / source / filter / 位置把面层重建为线层，并带上线类型的初始 paint', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'basemap-labels', type: 'symbol', source: 'base' });
    map.addLayer({
      id: 'top3', type: 'fill', source: 'districts', filter: ['==', ['get', 'rank'], 1],
      layout: { visibility: 'visible' }, paint: { 'fill-color': '#3b82f6' },
    });
    map.addLayer({ id: 'choro', type: 'fill', source: 'districts' });

    const done = renderer.retypeLayer(map as any, 'top3', 'line', { strokeColor: '#ff2d55', strokeWidth: 5 });

    expect(done).toBe(true);
    // 共享 mock 的 addLayer 不重排（只 push）—— 位置意图以锚点参数断言：
    // 重建层插回原后继之前，而不是浮到最顶。
    const added = map._calls.addLayer.at(-1) as { def: any; beforeId?: string | null };
    expect(added.beforeId).toBe('choro');
    expect(map._calls.removeLayer).toEqual(['top3']);
    const rebuilt = added.def;
    expect(rebuilt.type).toBe('line');
    expect(rebuilt.source).toBe('districts');
    expect(rebuilt.filter).toEqual(['==', ['get', 'rank'], 1]);
    expect(rebuilt.layout).toEqual({ visibility: 'visible' });
    expect(rebuilt.paint).toEqual({ 'line-color': '#ff2d55', 'line-width': 5 });
    // 原层定义不再以面类型存在。
    expect(map.getLayer('choro')).not.toBeNull();
    expect(map.getStyle().layers.filter((l: any) => l.id === 'top3')).toHaveLength(1);
  });

  it('线色缺省回退到 color；圆层半径取 pointSize', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'pts', type: 'line', source: 's' });
    renderer.retypeLayer(map as any, 'pts', 'circle', { color: '#00ff00', pointSize: 9 });
    expect(map.getStyle().layers[0].paint).toEqual({ 'circle-color': '#00ff00', 'circle-radius': 9 });
  });

  it('层不存在 / 类型不受支持 / 类型未变 → false 且不动地图', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'poly', type: 'fill', source: 's', paint: { 'fill-color': '#abc' } });
    expect(renderer.retypeLayer(map as any, 'missing', 'line', {})).toBe(false);
    expect(renderer.retypeLayer(map as any, 'poly', 'hexbin', {})).toBe(false);
    expect(renderer.retypeLayer(map as any, 'poly', 'fill', { color: '#fff' })).toBe(false);
    expect(map._calls.removeLayer).toEqual([]);
    expect(map._calls.addLayer).toHaveLength(1);
    expect(map.getStyle().layers[0].paint).toEqual({ 'fill-color': '#abc' });
  });
});

describe('layer_style_update 识别 renderType（面层改画边界）', () => {
  afterEach(() => resetLiveState());

  const mount = { id: 'ref:geojson-top3', visible: true, style: { color: '#3b82f6' } };
  const outline = {
    color: '#ff2d55', strokeColor: '#ff2d55', strokeWidth: 5,
    pointSize: 0, dashArray: '', fill: false, renderType: 'line',
  };

  it('命中的面层先重建成线层（位置不变），随后的属性更新落在新层上', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'choro', type: 'fill', source: 'choro-src' });
    map.addLayer({ id: 'ref:geojson-top3', type: 'fill', source: 'ref:geojson-top3', paint: { 'fill-color': '#3b82f6' } });
    map.addLayer({ id: 'labels', type: 'symbol', source: 'labels-src' });
    const { ctx } = styleCtx(map, [mount]);
    ctx.params = { layer_id: 'ref:geojson-top3', style: outline };

    const result = layerCommands.layer_style_update.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    expect(result.result.confirmed).toBe(true);
    // 重建锚定在原后继（labels）之前 —— 位置意图见 addLayer 的 beforeId。
    expect((map._calls.addLayer.at(-1) as any).beforeId).toBe('labels');
    expect(map.getLayer('ref:geojson-top3')?.type).toBe('line');
    expect(map.getLayer('ref:geojson-top3')?.paint).toEqual({ 'line-color': '#ff2d55', 'line-width': 5 });
    // 重建之后再走属性级更新（dash / 后续颜色等）。
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(map, 'ref:geojson-top3', expect.objectContaining({ strokeWidth: 5 }));
  });

  it('类型未变时不重建（不走 remove/add），只做属性更新', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'ref:geojson-top3', type: 'line', source: 'ref:geojson-top3' });
    const { ctx } = styleCtx(map, [mount]);
    ctx.params = { layer_id: 'ref:geojson-top3', style: { ...outline, renderType: 'line' } };

    const result = layerCommands.layer_style_update.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    expect(map._calls.addLayer).toHaveLength(1);
    expect(map._calls.removeLayer).toEqual([]);
  });

  it('HUD 行照常拿到样式（fill:false 让重投影也保持只画边界）', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'ref:geojson-top3', type: 'fill', source: 'ref:geojson-top3' });
    const { ctx, updateLayer } = styleCtx(map, [{ ...mount, style: {} }]);
    ctx.params = { layer_id: 'ref:geojson-top3', style: outline };

    layerCommands.layer_style_update.run(ctx);

    expect(updateLayer).toHaveBeenCalledWith('ref:geojson-top3', {
      style: {
        color: '#ff2d55', strokeColor: '#ff2d55', strokeWidth: 5,
        pointSize: 0, dashArray: '', fill: false,
      },
    });
  });
});

describe('layer_style_update 的持久回执（#1077 例外）', () => {
  afterEach(() => resetLiveState());

  function specBackedCtx() {
    commitMapSpecDocument({
      version: '1.0',
      sources: { src: { type: 'geojson', ref_id: 'ref:geojson-top3' } },
      layers: [{ id: 'result-top3', source: 'src', type: 'fill' }],
    } as any);
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result-top3', type: 'fill', source: 'result-top3-source' });
    const built = styleCtx(map, [{ id: 'result-top3', style: {} }]);
    built.ctx.params = { layer_id: 'result-top3', style: { color: '#ff2d55' } };
    return built;
  }

  it('未声明 durable：规范承载层仍回 store_updated 上限（既有语义不变）', () => {
    const { ctx } = specBackedCtx();
    const result = layerCommands.layer_style_update.run(ctx) as any;
    expect(result).toEqual({
      status: 'succeeded',
      result: expect.objectContaining({ store_updated: true, durable: false }),
    });
  });

  it('声明 durable：规范与运行时一致，回 confirmed 而不是「随后会回滚」', () => {
    const { ctx } = specBackedCtx();
    (ctx.params as any).durable = true;
    const result = layerCommands.layer_style_update.run(ctx) as any;
    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true, durable: true } });
  });
});
