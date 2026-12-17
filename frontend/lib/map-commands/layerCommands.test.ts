import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { layerCommands } from './layerCommands';
import type { MapCommandContext } from './types';
import * as renderer from '@/lib/map-kit/renderer';
import { makeMockMaplibreMap } from '@/test/__mocks__/maplibre-map';
import { resolveLayerTargetsByRef } from './layerCommands';
import { commitMapSpecDocument, getPendingPresentation, resetLiveState } from '@/lib/mapspec/session-cursor';
import { useHudStore } from '@/lib/store/useHudStore';

// #462: keep the real layer-id registry exports (matchMapLayers reads them);
// only the style-mutating helpers are stubbed for call assertions.
vi.mock('@/lib/map-kit/renderer', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/map-kit/renderer')>()),
  updateLayerStyle: vi.fn(),
  addGeoJSONLayer: vi.fn(),
  removeLayer: vi.fn(),
}));

function context(layer: Record<string, unknown>, beforeVisible = false) {
  const updateLayer = vi.fn();
  const hud = { layers: [{ ...layer, visible: beforeVisible }], updateLayer };
  const ctx = {
    map: { getStyle: () => ({ layers: [{ id: `${layer.id}__point` }] }) },
    popAction: () => {},
    setDeferredPop: () => {},
    safePop: () => {},
    getHudState: () => hud,
    setSelectedBaseLayer: () => {},
    command: 'cartographic_runtime_repair',
    actionId: 'ma-carto-1',
    params: {
      mapspec_fingerprint: 'carto-sha256:current',
      observation_sequence: 4,
      repair_patches: [{
        layer_id: layer.id,
        mapspec_layer_id: 'result',
        before: { visible: false },
        desired: { visible: true },
        rules: ['RUNTIME_RESULT_VISIBILITY'],
      }],
    },
  } as unknown as MapCommandContext;
  return { ctx, updateLayer, hud };
}

describe('cartographic runtime repair command', () => {
  beforeEach(() => vi.clearAllMocks());

  it('applies an AUTO_SAFE presentation patch and stamps its action generation', () => {
    const { ctx, updateLayer } = context({
      id: 'runtime-result',
      _mapspecFingerprint: 'carto-sha256:current',
    });

    const result = layerCommands.cartographic_runtime_repair.run(ctx);

    expect(result).toEqual({
      status: 'succeeded',
      result: {
        confirmed: true,
        repair_action_id: 'ma-carto-1',
        observation_sequence: 4,
      },
    });
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      ctx.map,
      'runtime-result__point',
      expect.objectContaining({ visibility: 'visible' }),
    );
    expect(updateLayer).toHaveBeenCalledWith(
      'runtime-result',
      expect.objectContaining({
        visible: true,
        _mapspecFingerprint: 'carto-sha256:current',
        _mapspecRepairActionId: 'ma-carto-1',
      }),
    );
  });

  it('does not ACK a repair when no live MapLibre layer matched', () => {
    const { ctx, updateLayer } = context({
      id: 'runtime-result',
      _mapspecFingerprint: 'carto-sha256:current',
    });
    (ctx.map as any).getStyle = () => ({ layers: [] });

    const result = layerCommands.cartographic_runtime_repair.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'target_not_found' });
    expect(renderer.updateLayerStyle).not.toHaveBeenCalled();
    expect(updateLayer).not.toHaveBeenCalled();
  });

  it('does not overwrite a newer user change or stale MapSpec generation', () => {
    const { ctx, updateLayer, hud } = context({
      id: 'runtime-result',
      _mapspecFingerprint: 'carto-sha256:current',
    });
    hud.layers[0].visible = true;

    const result = layerCommands.cartographic_runtime_repair.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'superseded_by_user' });
    expect(renderer.updateLayerStyle).not.toHaveBeenCalled();
    expect(updateLayer).not.toHaveBeenCalled();
  });

  it('rejects a stale repair even when the user restored the old visible value', () => {
    const { ctx, updateLayer } = context({
      id: 'runtime-result',
      _mapspecFingerprint: 'carto-sha256:current',
      _intentGeneration: 8,
    });
    (ctx.params.repair_patches as any[])[0].before._intentGeneration = 7;

    const result = layerCommands.cartographic_runtime_repair.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'superseded_by_user' });
    expect(renderer.updateLayerStyle).not.toHaveBeenCalled();
    expect(updateLayer).not.toHaveBeenCalled();
  });

  it('validates every runtime target before mutating (a later missing layer must not leave a half-applied batch)', () => {
    const updateLayer = vi.fn();
    const hud = {
      layers: [
        { id: 'lay-a', visible: false, _mapspecFingerprint: 'carto-sha256:current' },
        { id: 'lay-b', visible: false, _mapspecFingerprint: 'carto-sha256:current' },
      ],
      updateLayer,
    };
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'lay-a__point', type: 'circle' });
    // lay-b 只存在于 HUD，运行时图层缺失（异步 reconcile 未落图）
    const ctx = {
      map,
      popAction: () => {},
      setDeferredPop: () => {},
      safePop: () => {},
      getHudState: () => hud,
      setSelectedBaseLayer: () => {},
      command: 'cartographic_runtime_repair',
      actionId: 'ma-carto-2',
      params: {
        mapspec_fingerprint: 'carto-sha256:current',
        observation_sequence: 5,
        repair_patches: [
          { layer_id: 'lay-a', before: { visible: false }, desired: { visible: true } },
          { layer_id: 'lay-b', before: { visible: false }, desired: { visible: true } },
        ],
      },
    } as unknown as MapCommandContext;

    const result = layerCommands.cartographic_runtime_repair.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'target_not_found' });
    expect(renderer.updateLayerStyle).not.toHaveBeenCalled();
    expect(updateLayer).not.toHaveBeenCalled();
  });
});

// ─── Issue #393: legacy imperative map commands must not silently no-op ───

function layerCtx(map: any, layers: any[] = []) {
  const updateLayer = vi.fn();
  const reorderLayers = vi.fn();
  const hud = { layers, updateLayer, reorderLayers };
  const ctx = {
    map,
    popAction: () => {},
    setDeferredPop: () => {},
    safePop: () => {},
    getHudState: () => hud,
    setSelectedBaseLayer: () => {},
    command: 'apply_layer_filter',
    params: {},
  } as unknown as MapCommandContext;
  return { ctx, updateLayer, reorderLayers, hud };
}

describe('apply_layer_filter (issue #393: dual-scheme + store sync + verification)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('applies the filter to every `${id}__*` MapSpec sublayer and writes it back to the store', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    map.addLayer({ id: 'result__line', type: 'line' });
    map.addLayer({ id: 'result__point', type: 'circle' });
    const { ctx, updateLayer } = layerCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', filter: ['==', ['get', 'type'], 'mall'] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.setFilter).toHaveBeenCalledWith('result__fill', ['==', ['get', 'type'], 'mall']);
    expect(map.setFilter).toHaveBeenCalledWith('result__line', ['==', ['get', 'type'], 'mall']);
    expect(map.setFilter).toHaveBeenCalledWith('result__point', ['==', ['get', 'type'], 'mall']);
    // store sync: the reconcile re-emits layer.filter, so a bare setFilter is
    // never rolled back by the next reconcile
    expect(updateLayer).toHaveBeenCalledWith('result', { filter: ['==', ['get', 'type'], 'mall'] });
  });

  it('still matches the legacy `custom-` scheme', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'custom-pop', type: 'fill' });
    map.addLayer({ id: 'custom-pop-outline', type: 'line' });
    const { ctx, updateLayer } = layerCtx(map);
    ctx.params = { layer_id: 'pop', filter: ['>', ['get', 'pop'], 1000] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.setFilter).toHaveBeenCalledWith('custom-pop', ['>', ['get', 'pop'], 1000]);
    expect(map.setFilter).toHaveBeenCalledWith('custom-pop-outline', ['>', ['get', 'pop'], 1000]);
    expect(updateLayer).toHaveBeenCalledWith('pop', { filter: ['>', ['get', 'pop'], 1000] });
  });

  it('#2144 H5: custom 前缀不吞并同名前缀的其他层（target pop 不碰 custom-poi-2）', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'custom-poi', type: 'circle' });
    // id 'poi-2' 的覆盖层：'-' 后缀 '2' 不在已知子层词表 → 不属于 'poi' 族。
    map.addLayer({ id: 'custom-poi-2', type: 'circle' });
    const { ctx } = layerCtx(map);
    ctx.params = { layer_id: 'poi', filter: ['>', ['get', 'v'], 1] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.setFilter).toHaveBeenCalledWith('custom-poi', ['>', ['get', 'v'], 1]);
    expect(map.setFilter).not.toHaveBeenCalledWith('custom-poi-2', expect.anything());
  });

  it('#2144 H6: ref 目标展开 —— filter 落到恢复会话图层的子层与 store 行', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'L1__fill', type: 'fill' });
    const { ctx, updateLayer } = layerCtx(map, [{ id: 'L1', _refId: 'ref:r' }]);
    ctx.params = { layer_id: 'ref:r', filter: ['==', ['get', 'k'], 1] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.setFilter).toHaveBeenCalledWith('L1__fill', ['==', ['get', 'k'], 1]);
    expect(updateLayer).toHaveBeenCalledWith('L1', { filter: ['==', ['get', 'k'], 1] });
  });

  it('parses string filters and clears the store filter when the expression is null', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx, updateLayer } = layerCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', filter: '["==", "density", 10]' };

    const result = layerCommands.apply_layer_filter.run(ctx);
    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.setFilter).toHaveBeenCalledWith('result__fill', ['==', 'density', 10]);

    // clearing: filter null → setFilter(null) + store cleared (null)
    ctx.params = { layer_id: 'result', filter: null };
    const cleared = layerCommands.apply_layer_filter.run(ctx);
    expect(cleared).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.setFilter).toHaveBeenLastCalledWith('result__fill', null);
    expect(updateLayer).toHaveBeenLastCalledWith('result', { filter: null });
  });

  it('fails target_not_found when neither scheme matches and the store has no layer', () => {
    const map = makeMockMaplibreMap();
    const { ctx, updateLayer } = layerCtx(map, []);
    ctx.params = { layer_id: 'ghost', filter: ['==', 'x', 1] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'target_not_found' });
    expect(map.setFilter).not.toHaveBeenCalled();
    expect(updateLayer).not.toHaveBeenCalled();
  });

  it('does not fake success when the filter never lands on the map (getFilter empty)', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    // setFilter records the call but the layer never reflects it (e.g. a raster
    // layer that rejects filters) — verification must not ack success.
    (map as any).getFilter = vi.fn(() => null);
    const { ctx, updateLayer } = layerCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', filter: ['==', ['get', 'type'], 'mall'] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    // store scheme matched → honest store_updated (non-converging), never confirmed
    expect(result).toEqual({ status: 'succeeded', result: { store_updated: true } });
    expect(updateLayer).not.toHaveBeenCalled();
  });

  it('fails mutation_failed when a custom-scheme layer rejects the filter', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'custom-pop', type: 'raster' });
    (map as any).getFilter = vi.fn(() => null);
    const { ctx } = layerCtx(map);
    ctx.params = { layer_id: 'pop', filter: ['==', 'x', 1] };

    const result = layerCommands.apply_layer_filter.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'mutation_failed' });
  });
});

describe('reorder_layer (issue #393: MapSpec `${id}__` layers reorder durably)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('reorders a MapSpec layer via the store array (runtime owns map z-order)', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'analysis-result__fill', type: 'fill' });
    map.addLayer({ id: 'analysis-result__point', type: 'circle' });
    map.addLayer({ id: 'other__fill', type: 'fill' });
    const { ctx, reorderLayers } = layerCtx(map, [
      { id: 'other' },
      { id: 'analysis-result' },
    ]);
    ctx.command = 'reorder_layer';
    ctx.params = { layer_id: 'analysis-result', position: 'top' };

    const result = layerCommands.reorder_layer.run(ctx);

    // not the legacy target_not_found — the MapSpec layer IS reorderable
    expect(result).toEqual({ status: 'succeeded', result: { store_updated: true } });
    // index 0 = topmost; the runtime reconcile re-applies map z-order from this
    expect(reorderLayers).toHaveBeenCalledWith([
      { id: 'analysis-result' },
      { id: 'other' },
    ]);
  });

  it('honors bottom / up / down and before(below before_id) semantics', () => {
    const mk = () => layerCtx(
      makeMockMaplibreMap(),
      [{ id: 'a' }, { id: 'b' }, { id: 'c' }],
    );

    let t = mk();
    t.ctx.command = 'reorder_layer';
    t.ctx.params = { layer_id: 'b', position: 'bottom' };
    layerCommands.reorder_layer.run(t.ctx);
    expect(t.reorderLayers).toHaveBeenCalledWith([{ id: 'a' }, { id: 'c' }, { id: 'b' }]);

    t = mk();
    t.ctx.params = { layer_id: 'c', position: 'up' };
    layerCommands.reorder_layer.run(t.ctx);
    expect(t.reorderLayers).toHaveBeenCalledWith([{ id: 'a' }, { id: 'c' }, { id: 'b' }]);

    t = mk();
    t.ctx.params = { layer_id: 'a', position: 'down' };
    layerCommands.reorder_layer.run(t.ctx);
    expect(t.reorderLayers).toHaveBeenCalledWith([{ id: 'b' }, { id: 'a' }, { id: 'c' }]);

    t = mk();
    t.ctx.params = { layer_id: 'a', position: 'before', before_id: 'c' };
    layerCommands.reorder_layer.run(t.ctx);
    expect(t.reorderLayers).toHaveBeenCalledWith([{ id: 'b' }, { id: 'c' }, { id: 'a' }]);
  });

  it('reorders store-only layers (reconcile has not mounted sublayers yet)', () => {
    const map = makeMockMaplibreMap(); // no map layers at all
    const { ctx, reorderLayers } = layerCtx(map, [{ id: 'a' }, { id: 'b' }]);
    ctx.command = 'reorder_layer';
    ctx.params = { layer_id: 'b', position: 'top' };

    const result = layerCommands.reorder_layer.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { store_updated: true } });
    expect(reorderLayers).toHaveBeenCalledWith([{ id: 'b' }, { id: 'a' }]);
  });

  it('fails target_not_found for before_id that does not exist', () => {
    const { ctx, reorderLayers } = layerCtx(makeMockMaplibreMap(), [{ id: 'a' }, { id: 'b' }]);
    ctx.command = 'reorder_layer';
    ctx.params = { layer_id: 'b', position: 'before', before_id: 'ghost' };

    const result = layerCommands.reorder_layer.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'target_not_found' });
    expect(reorderLayers).not.toHaveBeenCalled();
  });

  it('#2144 H6: reorder_layer 经 ref 展开定位 store 行（此前恒 target_not_found）', () => {
    const map = makeMockMaplibreMap();
    const { ctx, reorderLayers } = layerCtx(map, [{ id: 'L1' }, { id: 'L2', _refId: 'ref:r' }]);
    ctx.command = 'reorder_layer';
    ctx.params = { layer_id: 'ref:r', position: 'top' };

    const result = layerCommands.reorder_layer.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { store_updated: true } });
    expect(reorderLayers).toHaveBeenCalledTimes(1);
    const order = reorderLayers.mock.calls[0][0].map((l: { id: string }) => l.id);
    expect(order).toEqual(['L2', 'L1']);
  });

  it('still reorders legacy custom layers on the map (regression)', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'custom-other', type: 'fill' });
    map.addLayer({ id: 'custom-target', type: 'fill' });
    map.addLayer({ id: 'custom-target-outline', type: 'line' });
    const { ctx } = layerCtx(map);
    ctx.command = 'reorder_layer';
    ctx.params = { layer_id: 'target', position: 'top' };

    const result = layerCommands.reorder_layer.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(map.moveLayer).toHaveBeenCalledWith('custom-target', undefined);
    expect(map.moveLayer).toHaveBeenCalledWith('custom-target-outline', undefined);
  });

  // #1726 regression: on the map scheme the two directions were swapped. MapLibre
  // renders later array indices ON TOP and `moveLayer(id, before)` inserts `id`
  // immediately BENEATH `before` (no `before` → appended at the top), while the
  // store scheme's `up` means "towards index 0 = topmost". So on the map the group
  // must travel towards the END of the array: `up` walked DOWNWARDS (moving the
  // group lower) and `down` walked upwards, and when its `i + 1` anchor ran off
  // the end it passed `undefined` to moveLayer — which yanks the whole group to
  // the top layer.
  describe('custom stack z-order directions', () => {
    /** Style order == draw order: index 0 is the BOTTOM, last is on top. */
    function customStack(ids: string[]) {
      const map = makeMockMaplibreMap();
      for (const id of ids) map.addLayer({ id, type: 'fill' });
      const { ctx } = layerCtx(map); // no store rows → pure custom-scheme path
      return { map, ctx };
    }

    const orderOf = (map: { _layers: Array<{ id: string }> }): string[] =>
      map._layers.map((l) => l.id);

    it('up moves the group one slot towards the top', () => {
      const { map, ctx } = customStack([
        'custom-bottom',
        'custom-target',
        'custom-target-outline',
        'custom-top',
      ]);
      ctx.command = 'reorder_layer';
      ctx.params = { layer_id: 'target', position: 'up' };

      const result = layerCommands.reorder_layer.run(ctx);

      expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
      // inserted just above `custom-top` — i.e. one slot up, not down.
      expect(orderOf(map)).toEqual([
        'custom-bottom',
        'custom-top',
        'custom-target',
        'custom-target-outline',
      ]);
    });

    it('down moves the group one slot towards the bottom', () => {
      const { map, ctx } = customStack([
        'custom-bottom',
        'custom-target',
        'custom-target-outline',
        'custom-top',
      ]);
      ctx.command = 'reorder_layer';
      ctx.params = { layer_id: 'target', position: 'down' };

      const result = layerCommands.reorder_layer.run(ctx);

      expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
      // inserted immediately below `custom-bottom` — never yanked to the top.
      expect(orderOf(map)).toEqual([
        'custom-target',
        'custom-target-outline',
        'custom-bottom',
        'custom-top',
      ]);
      expect(map.moveLayer).not.toHaveBeenCalledWith('custom-target', undefined);
      expect(map.moveLayer).not.toHaveBeenCalledWith('custom-target-outline', undefined);
    });

    it('up at the top / down at the bottom keep the group in place (no anchor → top yank)', () => {
      const topCase = customStack([
        'custom-top',
        'custom-target',
        'custom-target-outline',
      ]);
      topCase.ctx.command = 'reorder_layer';
      topCase.ctx.params = { layer_id: 'target', position: 'up' };
      expect(layerCommands.reorder_layer.run(topCase.ctx)).toMatchObject({
        status: 'succeeded',
      });
      expect(topCase.map.moveLayer).not.toHaveBeenCalled();
      expect(orderOf(topCase.map)).toEqual([
        'custom-top',
        'custom-target',
        'custom-target-outline',
      ]);

      const bottomCase = customStack([
        'custom-target',
        'custom-target-outline',
        'custom-top',
      ]);
      bottomCase.ctx.command = 'reorder_layer';
      bottomCase.ctx.params = { layer_id: 'target', position: 'down' };
      expect(layerCommands.reorder_layer.run(bottomCase.ctx)).toMatchObject({
        status: 'succeeded',
      });
      expect(bottomCase.map.moveLayer).not.toHaveBeenCalled();
      expect(orderOf(bottomCase.map)).toEqual([
        'custom-target',
        'custom-target-outline',
        'custom-top',
      ]);
    });

    it('bottom when the group already spans the whole custom stack keeps it in place (no top yank)', () => {
      const { map, ctx } = customStack([
        'custom-target',
        'custom-target-outline',
      ]);
      ctx.command = 'reorder_layer';
      ctx.params = { layer_id: 'target', position: 'bottom' };

      const result = layerCommands.reorder_layer.run(ctx);

      expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
      // 组已在 custom 栈底部：终态成立，绝不能把省略锚点的 moveLayer 当置顶
      expect(map.moveLayer).not.toHaveBeenCalled();
      expect(orderOf(map)).toEqual([
        'custom-target',
        'custom-target-outline',
      ]);
    });
  });
});

// ─── #557: layer_style_update contract (params.style flat paint + categorical) ───

function styleCtx(map: any, layers: any[] = []) {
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
  return { ctx, updateLayer, hud };
}

describe('layer_style_update (#557 contract)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('#557 断点 5: forwards fillOpacity to the renderer and store (0.4 seed reaches paint)', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx, updateLayer } = styleCtx(map, [{ id: 'result', style: { color: '#3b82f6' } }]);
    ctx.params = {
      layer_id: 'result',
      style: { color: '#3b82f6', fill: '#3b82f6', fillOpacity: 0.4, strokeColor: '#1d4ed8', strokeWidth: 1.5 },
    };

    const result = layerCommands.layer_style_update.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      map,
      'result__fill',
      expect.objectContaining({ fillOpacity: 0.4, color: '#3b82f6' }),
    );
    expect(updateLayer).toHaveBeenCalledWith(
      'result',
      expect.objectContaining({
        style: expect.objectContaining({ fillOpacity: 0.4, strokeWidth: 1.5 }),
      }),
    );
  });

  it('#557 断点 1/3: categorical (field+colorMap, no style) applies a match paint and syncs the store', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx, updateLayer } = styleCtx(map, [{ id: 'result', style: {} }]);
    ctx.params = {
      layer_id: 'result',
      field: 'landuse',
      colorMap: { residential: '#fca5a5', commercial: '#93c5fd' },
      baseStyle: { fillOpacity: 0.75, strokeWidth: 0.5 },
    } as any;

    const result = layerCommands.layer_style_update.run(ctx);

    expect(result).toEqual({ status: 'succeeded', result: { confirmed: true } });
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      map,
      'result__fill',
      expect.objectContaining({
        categorical: expect.objectContaining({
          field: 'landuse',
          colorMap: { residential: '#fca5a5', commercial: '#93c5fd' },
          fillOpacity: 0.75,
        }),
      }),
    );
    expect(updateLayer).toHaveBeenCalledWith(
      'result',
      expect.objectContaining({
        style: expect.objectContaining({
          categorical: { field: 'landuse', colorMap: { residential: '#fca5a5', commercial: '#93c5fd' } },
          fillOpacity: 0.75,
        }),
      }),
    );
  });

  it('still rejects a style-less single emission (no field/colorMap) with invalid_params', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx } = styleCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result' };

    const result = layerCommands.layer_style_update.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'invalid_params' });
  });

  it('#557 断点 1: legacy top-level style_applied emission (no params.style) is rejected honestly', () => {
    // SSE 工具路径修复前：emitter 把 style_applied 放顶层，useMapBridge 落入 rest
    // → params.style 缺失 → invalid_params。此测试守住"样式必须经 params.style 到达"。
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx } = styleCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', style_applied: { color: '#3b82f6' } } as any;

    const result = layerCommands.layer_style_update.run(ctx);

    expect(result).toEqual({ status: 'failed', error: 'invalid_params' });
  });
});

describe('layer_style_update 落到整个 HUD 表示族（视觉闭环 QA Case 3）', () => {
  beforeEach(() => vi.clearAllMocks());

  // 双表示：spec 镜像行（被轮次聚焦停靠）+ 经 _mapspecLayerId 绑定它的 ref 挂载行（实际渲染）。
  const mirror = { id: 'result-top3', visible: false, group: 'analysis', style: { color: '#3b82f6' } };
  const mount = {
    id: 'ref:geojson-top3', visible: true, group: 'analysis',
    _refId: 'ref:geojson-top3', _mapspecLayerId: 'result-top3', style: { color: '#3b82f6' },
  };

  it('点名 spec 镜像行时，正在渲染的 ref 挂载行同步拿到样式', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result-top3', type: 'fill' });
    map.addLayer({ id: 'ref:geojson-top3__fill', type: 'fill' });
    map.addLayer({ id: 'ref:geojson-top3__outline', type: 'line' });
    const { ctx, updateLayer } = styleCtx(map, [mirror, mount]);
    ctx.params = {
      layer_id: 'result-top3',
      style: { color: '#ff3b00', strokeColor: '#ff3b00', strokeWidth: 4, fill: false },
    };

    const result = layerCommands.layer_style_update.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    const patched = new Map(updateLayer.mock.calls.map((c) => [c[0], c[1].style]));
    expect(patched.get('ref:geojson-top3')).toEqual(
      { color: '#ff3b00', strokeColor: '#ff3b00', strokeWidth: 4, fill: false },
    );
    expect(patched.get('result-top3')).toEqual(
      { color: '#ff3b00', strokeColor: '#ff3b00', strokeWidth: 4, fill: false },
    );
  });

  it('点名 ref 挂载行时，镜像行同样同步（两套表示的样式不再分叉）', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'ref:geojson-top3__outline', type: 'line' });
    const { ctx, updateLayer } = styleCtx(map, [mirror, mount]);
    ctx.params = { layer_id: 'ref:geojson-top3', style: { strokeColor: '#ff3b00', strokeWidth: 4 } };

    const result = layerCommands.layer_style_update.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    const patched = new Map(updateLayer.mock.calls.map((c) => [c[0], c[1].style]));
    expect(patched.get('ref:geojson-top3')).toEqual({ color: '#3b82f6', strokeColor: '#ff3b00', strokeWidth: 4 });
    expect(patched.get('result-top3')).toEqual({ color: '#3b82f6', strokeColor: '#ff3b00', strokeWidth: 4 });
  });
});

// ─── #609: layer_visibility_update null 语义 ───
// 后端 set_layer_status 的 Optional 参数未传时可能以 JSON null 到达（旧版
// layer_manager 直接序列化 None）。null 在 JS 里 `!== undefined` 为真、
// falsy 分支会把图层隐藏；且后验证读到 'none' 与"预期"一致 → 假收敛 confirmed。
// 修复后 null 一律视为"该属性未被请求"：跳过 mutation、跳过 store 写入、
// 跳过对该属性的读回比对。命令单测即 issue 要求的回归测试。

function visCtx(map: any, layers: any[] = []) {
  const updateLayer = vi.fn();
  const hud = { layers, updateLayer };
  const ctx = {
    map,
    popAction: () => {},
    setDeferredPop: () => {},
    safePop: () => {},
    getHudState: () => hud,
    setSelectedBaseLayer: () => {},
    command: 'layer_visibility_update',
    params: {},
  } as unknown as MapCommandContext;
  return { ctx, updateLayer, hud };
}

describe('layer_visibility_update (#609 null semantics)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('treats visible:null as "不修改该属性" — 只传 opacity 时图层不被隐藏、store 不写 null', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    map.addLayer({ id: 'result__line', type: 'line' });
    const { ctx, updateLayer } = visCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', visible: null, opacity: 0.5 } as any;

    const result = layerCommands.layer_visibility_update.run(ctx);

    // 事务契约：confirmed + target_ids（目标解析证据）
    expect(result).toEqual({
      status: 'succeeded',
      result: { confirmed: true, target_ids: ['result'] },
    });
    // 透明度照常应用；可见性必须是"未请求"（undefined），绝不能是 'none'
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      map,
      'result__fill',
      expect.objectContaining({ opacity: 0.5, visibility: undefined }),
    );
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      map,
      'result__line',
      expect.objectContaining({ opacity: 0.5, visibility: undefined }),
    );
    expect(renderer.updateLayerStyle).not.toHaveBeenCalledWith(
      map,
      expect.anything(),
      expect.objectContaining({ visibility: 'none' }),
    );
    // store 同步只写 opacity，visible:null 不得落进 store
    expect(updateLayer).toHaveBeenCalledWith('result', { opacity: 0.5 });
  });

  it('visible:null + opacity:null 整体视为无请求 — 不改 map、不写 store、ack 收敛', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx, updateLayer } = visCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', visible: null, opacity: null } as any;

    const result = layerCommands.layer_visibility_update.run(ctx);

    expect(result).toEqual({
      status: 'succeeded',
      result: { confirmed: true, target_ids: ['result'] },
    });
    // opacity 必须归一为 undefined：renderer 以 `opacity !== undefined` 判断，
    // 原样传 null 会走 setPaintProperty(prop, null) 重置为默认值。
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      map,
      'result__fill',
      expect.objectContaining({ visibility: undefined, opacity: undefined }),
    );
    expect(renderer.updateLayerStyle).not.toHaveBeenCalledWith(
      map,
      expect.anything(),
      expect.objectContaining({ opacity: null }),
    );
    expect(updateLayer).not.toHaveBeenCalled();
  });

  it('explicit visible:false 仍然隐藏图层并落 store（null 只跳过、不改语义）', () => {
    const map = makeMockMaplibreMap();
    map.addLayer({ id: 'result__fill', type: 'fill' });
    const { ctx, updateLayer } = visCtx(map, [{ id: 'result' }]);
    ctx.params = { layer_id: 'result', visible: false };

    // renderer.updateLayerStyle 在本测试被 mock——模拟真实 renderer 落盘可见性，
    // 让 FIX-B 后验证能读到迁移后的值（否则 honest ack 是 store_updated）。
    map.setLayoutProperty('result__fill', 'visibility', 'none');

    const result = layerCommands.layer_visibility_update.run(ctx);

    expect(result).toEqual({
      status: 'succeeded',
      result: { confirmed: true, target_ids: ['result'] },
    });
    expect(renderer.updateLayerStyle).toHaveBeenCalledWith(
      map,
      'result__fill',
      expect.objectContaining({ visibility: 'none' }),
    );
    expect(updateLayer).toHaveBeenCalledWith('result', { visible: false });
  });
});

// ─── 跨 id 体系目标解析：ref:geojson-* → 恢复会话的 result-*/product-* 层 ───
// 2026-08-26：set_layer_status/display_layer 解析出数据 ref 下发，但恢复后的
// store 层 id 是 MapSpec 层 id —— 命令全部 target_not_found，工具却已报
// success（假成功）。解析链：store id 直接命中 → _refId → committed spec
// 的 ref→source→layer。

describe('layer_visibility_update 跨 id 体系解析', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetLiveState();
  });

  function restoredCtx(refId: string) {
    // 模拟恢复后的 store：层 id = MapSpec 层 id，无 _refId（旧持久化形态）
    const layers = [
      { id: 'product-abc-heatmap', visible: true, opacity: 1, group: 'analysis', style: {} },
      { id: 'product-abc-points', visible: true, opacity: 1, group: 'analysis', style: {} },
    ];
    const updateLayer = vi.fn();
    const map = makeMockMaplibreMap();
    const hud = { layers, updateLayer };
    const ctx = {
      map,
      popAction: () => {},
      setDeferredPop: () => {},
      safePop: () => {},
      getHudState: () => hud,
      setSelectedBaseLayer: () => {},
      command: 'layer_visibility_update',
      params: { layer_id: refId, visible: false },
    } as unknown as MapCommandContext;
    return { ctx, updateLayer, layers };
  }

  it('ref 经 committed spec(ref→source→layer)解析到恢复层，同 ref 多层全部生效', () => {
    commitMapSpecDocument({
      version: '1.0',
      sources: {
        'webgis_map_product_layer_source': { type: 'geojson', ref_id: 'ref:geojson-xyz' },
        unrelated: { type: 'geojson', ref_id: 'ref:geojson-other' },
      },
      layers: [
        { id: 'product-abc-heatmap', source: 'webgis_map_product_layer_source', type: 'heatmap' },
        { id: 'product-abc-points', source: 'webgis_map_product_layer_source', type: 'circle' },
      ],
    } as any);
    const { ctx, updateLayer } = restoredCtx('ref:geojson-xyz');

    const result = layerCommands.layer_visibility_update.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    // 两层都被隐藏（store 更新 + #737 pending presentation）
    const ids = updateLayer.mock.calls.map((c) => c[0]);
    expect(ids).toContain('product-abc-heatmap');
    expect(ids).toContain('product-abc-points');
    expect(getPendingPresentation()['product-abc-heatmap']).toEqual({ visible: false });
    expect(getPendingPresentation()['product-abc-points']).toEqual({ visible: false });
  });

  it('store 层 _refId 命中（在飞会话 HUD 层形态）', () => {
    const layers = [{ id: 'ref:geojson-live', _refId: 'ref:geojson-live', visible: true }];
    const updateLayer = vi.fn();
    const map = makeMockMaplibreMap();
    const ctx = {
      map, popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers, updateLayer }),
      setSelectedBaseLayer: () => {},
      command: 'layer_visibility_update',
      params: { layer_id: 'ref:geojson-live', visible: false },
    } as unknown as MapCommandContext;
    expect((layerCommands.layer_visibility_update.run(ctx) as any).status).toBe('succeeded');
    expect(updateLayer).toHaveBeenCalledWith('ref:geojson-live', { visible: false });
  });

  it('完全未知的 ref 仍然 target_not_found', () => {
    commitMapSpecDocument({ version: '1.0', sources: {}, layers: [] } as any);
    const { ctx } = restoredCtx('ref:geojson-nope');
    const result = layerCommands.layer_visibility_update.run(ctx);
    expect(result).toEqual({ status: 'failed', error: 'target_not_found' });
  });

  it('resolveLayerTargetsByRef 三级解析链', () => {
    // 1. 直接命中
    expect(
      resolveLayerTargetsByRef('a1', () => ({ layers: [{ id: 'a1' }] }) as any),
    ).toEqual(['a1']);
    // 2. _refId 命中
    expect(
      resolveLayerTargetsByRef('ref:r', () => ({ layers: [{ id: 'L1', _refId: 'ref:r' }] }) as any),
    ).toEqual(['L1']);
    // 3. committed spec 命中 —— spec-only 层（无 store 行）也是合法目标：
    // product-* 直写层可能尚未镜像成 HUD 行，漏了它 ref 定向隐藏就漏网
    // （2026-08-25 会话回归：POI 点隐藏失败）。
    commitMapSpecDocument({
      version: '1.0',
      sources: { s1: { type: 'geojson', ref_id: 'ref:r2' } },
      layers: [{ id: 'spec-only', source: 's1', type: 'circle' }],
    } as any);
    expect(
      resolveLayerTargetsByRef('ref:r2', () => ({ layers: [] }) as any),
    ).toEqual(['spec-only']);
  });

  it('spec-only 层（无 store 行）的 ref 隐藏经 pending presentation 落到 spec 层', () => {
    commitMapSpecDocument({
      version: '1.0',
      sources: { s1: { type: 'geojson', ref_id: 'ref:poi' } },
      layers: [{ id: 'product-xyz-points', source: 's1', type: 'circle' }],
    } as any);
    const updateLayer = vi.fn();
    const map = makeMockMaplibreMap();
    const ctx = {
      map, popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers: [], updateLayer }),
      setSelectedBaseLayer: () => {},
      command: 'layer_visibility_update',
      params: { layer_id: 'ref:poi', visible: false },
    } as unknown as MapCommandContext;

    const result = layerCommands.layer_visibility_update.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    expect(getPendingPresentation()['product-xyz-points']).toEqual({ visible: false });
  });
});

// ─── finalize_display：分析收尾的显示管理钩子 ───

describe('finalize_display（最终展示集收口）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetLiveState();
  });

  function ctxWith(showIds: string[]) {
    // 混合场景:恢复层(mapspec id) + HUD 层(ref id) + base 组
    const layers = [
      { id: 'choropleth-1', visible: true, group: 'analysis' },
      { id: 'poi-points', visible: true, group: 'analysis', _refId: 'ref:geojson-poi' },
      { id: 'boundary', visible: true, group: 'analysis' },
      { id: 'basemap-x', visible: true, group: 'base' },
    ];
    const updateLayer = vi.fn();
    const map = makeMockMaplibreMap();
    const ctx = {
      map, popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers, updateLayer }),
      setSelectedBaseLayer: () => {},
      command: 'finalize_display',
      params: { show_layer_ids: showIds },
    } as unknown as MapCommandContext;
    return { ctx, updateLayer };
  }

  it('展示列出层、隐藏其余分析层、不动 base 组、pending presentation 同步', () => {
    commitMapSpecDocument({
      version: '1.0',
      sources: { src1: { type: 'geojson', ref_id: 'ref:geojson-choro' } },
      layers: [{ id: 'choropleth-1', source: 'src1', type: 'fill' }],
    } as any);
    const { ctx, updateLayer } = ctxWith(['ref:geojson-choro']);

    const result = layerCommands.finalize_display.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    // 证据契约：shown/hidden 计数保留；终态集合 + 验证状态显式化
    // （本例 map 无子层——store-owned → store_updated，诚实未收敛）
    expect(result.result.shown).toBe(1);
    expect(result.result.hidden).toBe(2);
    expect(result.result.visible_layer_ids).toEqual(['choropleth-1']);
    expect(result.result.hidden_layer_ids.sort()).toEqual(['boundary', 'poi-points']);
    expect(result.result.unresolved_layer_ids).toEqual([]);
    expect(result.result.confirmed).toBe(false);
    expect(result.result.store_updated).toBe(true);
    const showCalls = updateLayer.mock.calls.filter((c) => c[1]?.visible === true);
    const hideCalls = updateLayer.mock.calls.filter((c) => c[1]?.visible === false);
    expect(showCalls.map((c) => c[0])).toEqual(['choropleth-1']);
    expect(hideCalls.map((c) => c[0]).sort()).toEqual(['boundary', 'poi-points']);
    // base 组不受影响
    expect(updateLayer).not.toHaveBeenCalledWith('basemap-x', expect.anything());
    // committed spec 层的 pending presentation
    expect(getPendingPresentation()['choropleth-1']).toEqual({ visible: true });
    expect(getPendingPresentation()['poi-points']).toEqual({ visible: false });
  });

  it('空列表 / 全部无法解析 → 显式失败', () => {
    const { ctx } = ctxWith(['ref:geojson-nobody']);
    expect(layerCommands.finalize_display.run(ctx)).toEqual({ status: 'failed', error: 'target_not_found' });
    const empty = ctxWith([]);
    expect(layerCommands.finalize_display.run(empty.ctx)).toEqual({ status: 'failed', error: 'invalid_params' });
  });

  it('P3: 无法解析的 show id 进入 unresolved_layer_ids（不静默丢弃）', () => {
    commitMapSpecDocument({
      version: '1.0',
      sources: { src1: { type: 'geojson', ref_id: 'ref:geojson-choro' } },
      layers: [{ id: 'choropleth-1', source: 'src1', type: 'fill' }],
    } as any);
    const { ctx } = ctxWith(['ref:geojson-choro', 'ghost-show']);

    const result = layerCommands.finalize_display.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    expect(result.result.shown).toBe(1);
    // 解析为空的 id 不得消失：ack 必须让 agent 看到展示集不完整
    expect(result.result.unresolved_layer_ids).toEqual(['ghost-show']);
    expect(result.result.confirmed).toBe(false);
  });

  // 视觉闭环 QA Case 1 实测 r3：同一逻辑图层的 spec 镜像行被轮次聚焦停靠，
  // 由 ref 挂载行渲染。Agent 的 finalize_display 点名 spec 层 id —— 此前解析
  // 只命中镜像行：先「展示」不可见的镜像行，再把渲染中的挂载行当「其余分析
  // 层」隐藏；两行共享同一 pending presentation 键，后写的隐藏覆盖先写的展示
  // → 回执 shown=3 / confirmed=true 而地图全灭（图层 0/7）。
  it('spec 镜像行被停靠时，展示由其 ref 挂载行承接，挂载行不进收口集', () => {
    commitMapSpecDocument({
      version: '1.0',
      sources: { s1: { type: 'geojson', ref_id: 'ref:geojson-heat' } },
      layers: [{ id: 'heat-1', source: 's1', type: 'heatmap' }],
    } as any);
    const layers = [
      // 镜像行（id 即 spec 层 id）——已被停靠
      { id: 'heat-1', visible: false, group: 'analysis' },
      // 挂载行（实际渲染者），经 _mapspecLayerId 绑定同一 spec 层
      { id: 'ref:geojson-heat', visible: true, group: 'analysis', _refId: 'ref:geojson-heat', _mapspecLayerId: 'heat-1' },
      { id: 'poi-points', visible: true, group: 'analysis', _refId: 'ref:geojson-poi' },
      { id: 'basemap-x', visible: true, group: 'base' },
    ];
    const updateLayer = vi.fn();
    const map = makeMockMaplibreMap();
    const ctx = {
      map, popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers, updateLayer }),
      setSelectedBaseLayer: () => {},
      command: 'finalize_display',
      params: { show_layer_ids: ['heat-1'] },
    } as unknown as MapCommandContext;

    const result = layerCommands.finalize_display.run(ctx) as any;

    expect(result.status).toBe('succeeded');
    // 展示集落在实际渲染的挂载行上；挂载行不再被当作「其余分析层」
    expect(result.result.visible_layer_ids).toEqual(['ref:geojson-heat']);
    expect(result.result.hidden_layer_ids).toEqual(['poi-points']);
    const showCalls = updateLayer.mock.calls.filter((c) => c[1]?.visible === true).map((c) => c[0]);
    const hideCalls = updateLayer.mock.calls.filter((c) => c[1]?.visible === false).map((c) => c[0]);
    expect(showCalls).toEqual(['ref:geojson-heat']);
    expect(hideCalls).toEqual(['poi-points']);
    // 同一 pending presentation 键只留下「展示」——不再被挂载行的隐藏写回
    expect(getPendingPresentation()['heat-1']).toEqual({ visible: true });
  });

  it('镜像行自己在渲染（可见、或没有挂载行）时仍点名镜像行', () => {
    const visibleMirror = [
      { id: 'heat-1', visible: true, group: 'analysis' },
      { id: 'ref:geojson-heat', visible: false, group: 'analysis', _refId: 'ref:geojson-heat', _mapspecLayerId: 'heat-1' },
    ];
    const updateLayer = vi.fn();
    const map = makeMockMaplibreMap();
    const ctx = {
      map, popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers: visibleMirror, updateLayer }),
      setSelectedBaseLayer: () => {},
      command: 'finalize_display',
      params: { show_layer_ids: ['heat-1'] },
    } as unknown as MapCommandContext;
    const result = layerCommands.finalize_display.run(ctx) as any;
    expect(result.result.visible_layer_ids).toEqual(['heat-1']);
    // 挂载行本就不可见 → 不进收口集（收口只处理当前可见的分析层）
    expect(result.result.hidden_layer_ids).toEqual([]);
  });
});

describe('finalize_display 边界层豁免（context_role=boundary 常显）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetLiveState();
  });

  it('行政区边界层不被收口隐藏', () => {
    commitMapSpecDocument({
      version: '1.0',
      sources: {
        s: { type: 'geojson', ref_id: 'ref:geojson-final' },
        b: { type: 'geojson', ref_id: 'ref:geojson-boundary' },
      },
      layers: [
        { id: 'final-1', source: 's', type: 'circle' },
        { id: 'boundary-1', source: 'b', type: 'line', context_role: 'boundary' },
      ],
    } as any);
    const layers = [
      { id: 'final-1', visible: true, group: 'analysis' },
      { id: 'boundary-1', visible: true, group: 'analysis' },
      { id: 'poi', visible: true, group: 'analysis' },
    ];
    const updateLayer = vi.fn();
    const ctx = {
      map: makeMockMaplibreMap(),
      popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers, updateLayer }),
      setSelectedBaseLayer: () => {},
      command: 'finalize_display',
      params: { show_layer_ids: ['ref:geojson-final'] },
    } as unknown as MapCommandContext;
    // 只精确解析到 final-1（模拟 resolve 命中一层）：boundary 标记层与 poi 都不在展示集
    const result = layerCommands.finalize_display.run(ctx) as any;
    expect(result.status).toBe('succeeded');
    const hidden = updateLayer.mock.calls.filter((c) => c[1]?.visible === false).map((c) => c[0]);
    expect(hidden).toEqual(['poi']); // boundary-1 被豁免
  });
});

// ─── P3: add_* 后置验证 / finalize 混合失败归因 ───

describe('P3 regression: add_layer layer 验证 / add_raster_layer bbox / finalize 混合失败', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetLiveState();
  });

  afterEach(() => {
    useHudStore.setState({ lockedLayerIds: [] });
  });

  function ctxFor(
    map: any,
    params: Record<string, unknown>,
    layers: any[] = [],
  ): MapCommandContext {
    return {
      map, popAction: () => {}, setDeferredPop: () => {}, safePop: () => {},
      getHudState: () => ({ layers, updateLayer: vi.fn() }),
      setSelectedBaseLayer: () => {},
      command: 'x',
      params,
    } as unknown as MapCommandContext;
  }

  it('add_layer fails mutation_failed when only the source lands (layer swallowed)', () => {
    const map = makeMockMaplibreMap();
    // source 挂上、layer add 被吞（如 style swap 中）——旧实现只查 source。
    map.addLayer.mockImplementation(() => {});

    const result = layerCommands.add_layer.run(ctxFor(map, {
      layerId: 'ghost-layer',
      type: 'fill',
      geojson: { type: 'FeatureCollection', features: [] },
    }));

    expect(result).toEqual({ status: 'failed', error: 'mutation_failed' });
  });

  it('add_layer without geojson: ref-backed emission acks store_mounted, bare miss stays invalid_params', () => {
    const map = makeMockMaplibreMap();
    // MapSpec 授权缝的发射形状（webgis_layer_upsert / 组合工具 commands）：要素由
    // spec 镜像挂载，本命令只带 ref —— 旧实现在此恒报 invalid_params。
    expect(layerCommands.add_layer.run(ctxFor(map, {
      layerId: 'renewable-2000', result_ref: 'ref:geojson-abc', mapspec_fingerprint: 'carto-sha256:x',
    }))).toEqual({ status: 'succeeded', result: { store_mounted: true } });
    expect(layerCommands.add_layer.run(ctxFor(map, { layerId: 'bare' })))
      .toEqual({ status: 'failed', error: 'invalid_params' });
  });

  it('add_raster_layer rejects a malformed bbox as invalid_params (no undefined coordinates)', () => {
    const map = makeMockMaplibreMap();
    const base = { id: 'raster-bad', image: 'https://example.com/img.png' };

    expect(layerCommands.add_raster_layer.run(ctxFor(map, { ...base, bbox: [116, 39] })))
      .toEqual({ status: 'failed', error: 'invalid_params' });
    expect(layerCommands.add_raster_layer.run(ctxFor(map, { ...base, bbox: [116, 39, 117, 'x'] })))
      .toEqual({ status: 'failed', error: 'invalid_params' });
    expect(map._calls.addSource).toHaveLength(0);
  });

  it('finalize_display mixed lock conflict + target miss → layer_locked (not target_not_found)', () => {
    useHudStore.setState({ lockedLayerIds: ['locked-1'] });
    const map = makeMockMaplibreMap();
    // 已注册到 style 但 getLayer 读不到 —— 事务按 mutation_failed 归入 unresolved。
    map.addLayer({ id: 'custom-miss-1', type: 'fill' });
    const realGetLayer = map.getLayer;
    map.getLayer = vi.fn((id: string) => (id === 'custom-miss-1' ? null : realGetLayer(id)));

    const ctx = ctxFor(map, { show_layer_ids: ['locked-1', 'miss-1'] }, [
      { id: 'locked-1', visible: true, group: 'analysis' },
      { id: 'miss-1', visible: true, group: 'analysis' },
    ]);
    ctx.command = 'finalize_display';

    const result = layerCommands.finalize_display.run(ctx) as any;

    expect(result.status).toBe('failed');
    // R1-m4：锁冲突不得被报成 target_not_found（混合失败同样不得）
    expect(result.error).toBe('layer_locked');
    expect(result.result.locked_layer_ids).toEqual(['locked-1']);
    expect(result.result.unresolved_layer_ids).toEqual(['miss-1']);
  });
});
