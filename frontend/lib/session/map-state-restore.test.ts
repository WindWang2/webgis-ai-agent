import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useHudStore } from '@/lib/store/useHudStore';
import { useToastStore } from '@/components/ui/toast';
import { ApiError } from '@/lib/api/transport';
import { devOnly } from '@/lib/utils/logger';
import { getCommittedMapSpec, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import {
  currentTurn,
  nextTurn,
  noteAgentDisplayed,
  resetTurnFocusForTests,
} from '@/lib/chat/turn-focus';
import {
  getLatestRenderWork,
  resetRenderWorkStore,
} from '@/lib/render-protocol/render-work';
import {
  buildLayerFromRestored,
  restoreSessionMapLayers,
  selectCameraToRestore,
  selectLayersToRestore,
  syncSpecLayersToStore,
} from './map-state-restore';

vi.mock('@/lib/api/config', () => ({ API_BASE: 'http://localhost:8000' }));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
  safeError: vi.fn(),
}));

const fetchMock = vi.fn();

beforeEach(() => {
    resetRenderWorkStore();
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockReset();
  useHudStore.getState().clearLayers();
  useHudStore.setState({ baseLayer: 'Carto 深色' });
  useToastStore.setState({ toasts: [] });
  setMapSpecSessionCursor(undefined, 0, null);
  vi.mocked(devOnly.error).mockClear();
});

describe('selectLayersToRestore', () => {
  it('prefers the current-generation cartographic observation', () => {
    const state = {
      _current_cartographic_fingerprint: 'carto-sha256:new',
      _cartographic_observation: {
        mapspec_fingerprint: 'carto-sha256:new',
        layers: [{ id: 'obs' }],
      },
      layers: [{ id: 'legacy' }],
    };
    expect(selectLayersToRestore(state as any).map((l: any) => l.id)).toEqual(['obs']);
  });

  it('falls back to persisted layers when the observation is stale or absent', () => {
    const stale = {
      _current_cartographic_fingerprint: 'carto-sha256:new',
      _cartographic_observation: {
        mapspec_fingerprint: 'carto-sha256:old',
        layers: [{ id: 'obs' }],
      },
      layers: [{ id: 'legacy' }],
    };
    expect(selectLayersToRestore(stale as any).map((l: any) => l.id)).toEqual(['legacy']);
    expect(selectLayersToRestore({ layers: [{ id: 'legacy' }] } as any).map((l: any) => l.id)).toEqual(['legacy']);
  });
});

describe('selectCameraToRestore', () => {
  it('returns MapSpec.view only when it was explicit framing', () => {
    expect(selectCameraToRestore({
      viewport: { center: [1, 2], zoom: 8 },
      mapspec: { view: { center: [114.3, 30.5], zoom: 10, framed: true } },
    })).toEqual({ center: [114.3, 30.5], zoom: 10, bearing: undefined, pitch: undefined });
  });

  it('ignores viewport hints and unframed suggested views', () => {
    expect(selectCameraToRestore({
      viewport: { center: [1, 2], zoom: 8 },
      mapspec: { view: { center: [0, 0], zoom: 2 } },
    })).toBeNull();
    expect(selectCameraToRestore({
      viewport: { center: [1, 2], zoom: 8 },
    })).toBeNull();
  });
});

describe('buildLayerFromRestored', () => {
  it('maps runtime_store_id, ref tile url and mapspec metadata', () => {
    const layer = buildLayerFromRestored(
      {
        id: 'mapspec-layer',
        _refId: 'ref:geojson-1',
        runtime_store_id: 'ref:geojson-1',
        name: '分析结果',
        type: 'vector',
        visible: true,
        opacity: 0.8,
        projection_fingerprint: 'proj-fp',
        intent_generation: 3,
      },
      'sid-1',
      'carto-fp',
    );
    expect(layer.id).toBe('ref:geojson-1');
    expect(layer.name).toBe('分析结果');
    expect(layer.type).toBe('vector');
    expect(layer.opacity).toBe(0.8);
    expect(layer._tileUrl).toBe(
      'http://localhost:8000/api/v1/layers/data/ref%3Ageojson-1/tiles/{z}/{x}/{y}.mvt?session_id=sid-1'
    );
    expect(layer._mapspecFingerprint).toBe('carto-fp');
    expect(layer._mapspecLayerId).toBe('mapspec-layer');
    expect(layer._mapspecProjectionFingerprint).toBe('proj-fp');
    expect(layer._intentGeneration).toBe(3);
  });

  it('lets committed MapSpec visibility and opacity override restored HUD chrome', () => {
    const layer = buildLayerFromRestored(
      {
        id: 'L1',
        name: 'Schools',
        type: 'vector',
        visible: true,
        opacity: 1,
      },
      'sid-1',
      'carto-fp',
      {
        layers: [
          {
            id: 'L1',
            layout: { visibility: 'none' },
            paint: { opacity: 0.4, 'circle-opacity': 0.4 },
          },
        ],
      },
    );
    expect(layer.visible).toBe(false);
    expect(layer.opacity).toBe(0.4);
  });

  it('treats raster_image + raster_bbox as a heatmap with the raster source', () => {
    const layer = buildLayerFromRestored(
      {
        id: 'raster-1',
        name: 'Raster',
        type: 'vector',
        visible: true,
        opacity: 1,
        raster_image: 'data:image/png;base64,xxx',
        raster_bbox: [100, 20, 101, 21],
      },
      'sid-1',
    );
    expect(layer.type).toBe('heatmap');
    expect(layer.source).toEqual({ image: 'data:image/png;base64,xxx', bbox: [100, 20, 101, 21] });
  });
});

describe('syncSpecLayersToStore（product-* 直写图层镜像）', () => {
  const productSpec = {
    version: '1.0',
    sources: {
      'webgis_map_product_layer_source': { type: 'geojson', ref_id: 'ref:geojson-poi' },
    },
    layers: [
      {
        id: 'product-930-points',
        source: 'webgis_map_product_layer_source',
        type: 'circle',
        provenance: { algorithm: 'webgis_map_product' },
        name: '点位分布图',
      },
    ],
  };

  it('给无 store 行的 spec 层补 HUD 行（名称/ref 身份/瓦片端点）', () => {
    syncSpecLayersToStore(productSpec as any, 'sid-1');
    const rows = useHudStore.getState().layers;
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      id: 'product-930-points',
      name: '点位分布图',
      _mapspecLayerId: 'product-930-points',
      _refId: 'ref:geojson-poi',
      visible: true,
    });
    expect(rows[0]._tileUrl).toContain('/tiles/{z}/{x}/{y}.mvt?session_id=sid-1');
  });

  it('Agent 轮内新落 committed 层的镜像行记下落图轮次，无挂载行时不随同轮展示收起', () => {
    resetTurnFocusForTests();
    // 旧轮层：上一轮落下的 committed 层（第 1 轮）。
    nextTurn();
    syncSpecLayersToStore({
      version: '1.0',
      sources: { s2: { type: 'geojson', ref_id: 'ref:old' } },
      layers: [{ id: 'stale-b', source: 's2', type: 'circle', name: '旧轮层' }],
    } as any, 'sid-1', { committedTurn: currentTurn() });
    // 本轮：新落 committed 层（第 2 轮）——flow 产品这类只走镜像行、没有挂载行。
    nextTurn();
    syncSpecLayersToStore({
      version: '1.0',
      sources: {
        s1: { type: 'geojson', ref_id: 'ref:edges' },
        s2: { type: 'geojson', ref_id: 'ref:old' },
      },
      layers: [
        { id: 'flow-a-edges', source: 's1', type: 'line', name: '流向' },
        { id: 'stale-b', source: 's2', type: 'circle', name: '旧轮层' },
      ],
    } as any, 'sid-1', { committedTurn: currentTurn() });
    const marked = useHudStore.getState().layers;
    expect(marked.find((l) => l.id === 'flow-a-edges')?._specCommittedTurn).toBe(currentTurn());
    // 既有行不被重标（仍是第 1 轮）；_displayTurn 不受影响。
    expect(marked.find((l) => l.id === 'stale-b')?._specCommittedTurn).toBe(1);
    expect(marked.find((l) => l.id === 'flow-a-edges')?._displayTurn).toBeUndefined();
    // 同轮稍后展示别的图层：旧轮层让位，本轮无挂载行的镜像层保持可见。
    noteAgentDisplayed('stale-b');
    const after = useHudStore.getState().layers;
    expect(after.find((l) => l.id === 'flow-a-edges')?.visible).toBe(true);
  });

  it('同轮镜像行另有可用挂载行时仍被收起（镜像与挂载同时可见 = 画两遍）', () => {
    resetTurnFocusForTests();
    nextTurn();
    // step_result 的 mapspec 先到：镜像行先落（本轮回合标记）。
    syncSpecLayersToStore({
      version: '1.0',
      sources: { s1: { type: 'geojson', ref_id: 'ref:geojson-thematic' } },
      layers: [{ id: 'result-thematic', source: 's1', type: 'circle', name: '专题层' }],
    } as any, 'sid-1', { committedTurn: currentTurn() });
    // SSE addLayer 随后建了带载荷的 ref 挂载行并绑定同一 spec 层。
    useHudStore.getState().addLayer({
      id: 'ref:geojson-thematic',
      name: '专题层',
      type: 'vector',
      visible: true,
      opacity: 1,
      group: 'analysis',
      source: { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [0, 0] } }] } as any,
      _refId: 'ref:geojson-thematic',
      _mapspecLayerId: 'result-thematic',
    } as any);
    noteAgentDisplayed('ref:geojson-thematic');
    const rows = useHudStore.getState().layers;
    expect(rows.find((l) => l.id === 'ref:geojson-thematic')?.visible).toBe(true);
    expect(rows.find((l) => l.id === 'result-thematic')?.visible).toBe(false);
  });

  it('挂载行尚未拉回载荷（空占位）时，镜像行同样被收起', () => {
    resetTurnFocusForTests();
    nextTurn();
    syncSpecLayersToStore({
      version: '1.0',
      sources: { s1: { type: 'geojson', ref_id: 'ref:geojson-thematic' } },
      layers: [{ id: 'result-thematic', source: 's1', type: 'circle', name: '专题层' }],
    } as any, 'sid-1', { committedTurn: currentTurn() });
    useHudStore.getState().addLayer({
      id: 'ref:geojson-thematic',
      name: '专题层',
      type: 'vector',
      visible: true,
      opacity: 1,
      group: 'analysis',
      source: { type: 'FeatureCollection', features: [], metadata: { ref_id: 'ref:geojson-thematic' } } as any,
      _refId: 'ref:geojson-thematic',
      _mapspecLayerId: 'result-thematic',
    } as any);
    noteAgentDisplayed('ref:geojson-thematic');
    expect(useHudStore.getState().layers.find((l) => l.id === 'result-thematic')?.visible).toBe(false);
  });

  it('会话恢复路径不标轮次：镜像行保持无标记（视为第 0 轮）', () => {
    syncSpecLayersToStore(productSpec as any, 'sid-1');
    const row = useHudStore.getState().layers[0];
    expect(row._specCommittedTurn).toBeUndefined();
    expect(row._displayTurn).toBeUndefined();
  });

  it('无 spec 名时按 命名链 兜底（legend 标题 → 算法语义名）', () => {
    syncSpecLayersToStore({
      version: '1.0',
      sources: { s1: { type: 'geojson', ref_id: 'ref:r' } },
      layers: [
        { id: 'product-x-points', source: 's1', type: 'circle', provenance: { algorithm: 'webgis_map_product' } },
        { id: 'result-1', source: 's1', type: 'circle', provenance: { algorithm: 'query_local_poi' } },
      ],
    } as any, 'sid-1');
    const names = useHudStore.getState().layers.map((l) => l.name);
    expect(names).toContain('地图产品图层');
    expect(names).toContain('分析结果: query_local_poi');
  });

  it('layout.visibility=none 的 spec 层镜像为隐藏行', () => {
    syncSpecLayersToStore({
      version: '1.0',
      sources: {},
      layers: [{ id: 'hidden-one', type: 'circle', layout: { visibility: 'none' } }],
    } as any, 'sid-1');
    expect(useHudStore.getState().layers[0].visible).toBe(false);
  });

  it('幂等：按 id 与 _mapspecLayerId 双重去重，重复提交零新增', () => {
    syncSpecLayersToStore(productSpec as any, 'sid-1');
    syncSpecLayersToStore(productSpec as any, 'sid-1');
    expect(useHudStore.getState().layers).toHaveLength(1);

    // 已有行 id 不同但 _mapspecLayerId 相同（恢复层形态）也不重复镜像
    useHudStore.getState().clearLayers();
    useHudStore.getState().addLayer({
      id: 'ref:geojson-poi',
      name: 'POI',
      _mapspecLayerId: 'product-930-points',
    } as any);
    syncSpecLayersToStore(productSpec as any, 'sid-1');
    expect(useHudStore.getState().layers).toHaveLength(1);
  });

  // V7（审计 §1-C）：SSE 挂载行（无 runtime_patch → 无 _mapspecLayerId）与
  // committed spec 镜像同 ref —— 此前按 id 去重产出两行，地图渲两份且
  // 任一眼睛开关只遮住一份。回填绑定后单行单图。
  it('V7 §1-C: 同 ref 的未绑定 SSE 行回填 _mapspecLayerId，不新增镜像行', () => {
    useHudStore.getState().clearLayers();
    useHudStore.getState().addLayer({
      id: 'ref:geojson-poi',
      name: '搜索结果: 小学',
      type: 'vector',
      visible: true,
      opacity: 1,
      group: 'analysis',
      source: { type: 'FeatureCollection', features: [] },
      _refId: 'ref:geojson-poi',
    } as any);
    syncSpecLayersToStore(productSpec as any, 'sid-1');
    const rows = useHudStore.getState().layers;
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      id: 'ref:geojson-poi',
      name: '搜索结果: 小学',
      _mapspecLayerId: 'product-930-points',
      _refId: 'ref:geojson-poi',
    });
  });

  // V7：已绑定 spec 的行不参与 ref 去重 —— spec 内 `id__variant` 同 ref
  // 变体层各自成行（否则变体被合并进基行，丢失符号化差异）。
  it('V7: 已绑定行不参与 ref 去重，__variant 同 ref 变体层不受影响', () => {
    useHudStore.getState().clearLayers();
    useHudStore.getState().addLayer({
      id: 'product-930-points',
      name: '点位分布图',
      type: 'vector',
      visible: true,
      opacity: 1,
      group: 'analysis',
      source: { type: 'FeatureCollection', features: [] },
      _refId: 'ref:geojson-poi',
      _mapspecLayerId: 'product-930-points',
    } as any);
    syncSpecLayersToStore({
      version: '1.0',
      sources: {
        webgis_map_product_layer_source: { type: 'geojson', ref_id: 'ref:geojson-poi' },
      },
      layers: [
        { id: 'product-930-points', source: 'webgis_map_product_layer_source', type: 'circle', name: '点位分布图' },
        { id: 'product-930-points__labels', source: 'webgis_map_product_layer_source', type: 'symbol', name: '标注' },
      ],
    } as any, 'sid-1');
    const ids = useHudStore.getState().layers.map((r) => r.id).sort();
    expect(ids).toEqual(['product-930-points', 'product-930-points__labels']);
  });
});

describe('restoreSessionMapLayers', () => {
  it('ingests the render_work envelope carried by map-state (ADR-0225)', async () => {
    await restoreSessionMapLayers(
      {
        layers: [],
        render_work: {
          schema_version: 'render_work.v1',
          work_id: 'rw-4-feedface9',
          session_id: 'sid-restore',
          mapspec_revision: 4,
          mapspec_fingerprint: 'fp-r',
          observation_target_seq: 2,
          data_dependencies: [],
          layer_work: [],
          component_work: [],
          invalidation: { data_changed: [], layers_added: [], layers_removed: [], components_changed: [] },
          required_capabilities: [],
          diagnostics: [],
          work_fingerprint: 'wf-r',
        },
      },
      { sessionId: 'sid-restore' }
    );
    expect(getLatestRenderWork('sid-restore')?.work_id).toBe('rw-4-feedface9');
    // 恢复载荷携带他 session 的信封 → 拒收（INV-2 会话隔离）。
    expect(getLatestRenderWork('sid-other')).toBeNull();
  });

  it('adds restored layers to the store and fetches ref data for non-MVT layers', async () => {
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 200,
      statusText: 'OK',
      text: () => Promise.resolve(JSON.stringify({ type: 'FeatureCollection', features: [] })),
    });

    await restoreSessionMapLayers(
      {
        layers: [
          {
            id: 'L1',
            name: 'A',
            type: 'vector',
            visible: true,
            opacity: 1,
            _refId: 'ref:abc',
            source: { type: 'FeatureCollection', features: [] },
          },
        ],
      },
      { sessionId: 'sid-1' }
    );

    expect(useHudStore.getState().layers).toHaveLength(1);
    expect(useHudStore.getState().layers[0]._refId).toBe('ref:abc');
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/layers/data/ref%3Aabc?session_id=sid-1'),
      expect.anything()
    );
  });

  it('skips the ref data fetch for MVT-capable large layers (tiles serve them)', async () => {
    await restoreSessionMapLayers(
      {
        layers: [
          {
            id: 'L1',
            name: 'A',
            type: 'vector',
            visible: true,
            opacity: 1,
            _refId: 'ref:big',
            _descriptor: { ref_id: 'ref:big', mvt_capable: true, feature_count: 9000, point_count: 0, geometry_types: [], bbox: null, estimated_bytes: 0, content_hash: null, raster_capable: false },
            source: { type: 'FeatureCollection', features: [] },
          },
        ],
      },
      { sessionId: 'sid-1' }
    );

    expect(useHudStore.getState().layers).toHaveLength(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('stores restored MapSpec as the committed live document', async () => {
    const mapspec = {
      version: '1.0',
      sources: { keep: { type: 'geojson' } },
      layers: [{ id: 'keep', source: 'keep', type: 'circle' }],
    };
    await restoreSessionMapLayers(
      {
        layers: [{ id: 'keep', name: 'Keep', type: 'vector', visible: true, opacity: 1 }],
        mapspec,
      },
      { sessionId: 'sid-1' },
    );
    expect(getCommittedMapSpec()).toEqual(mapspec);
  });

  it('does not resurrect layers missing from committed MapSpec', async () => {
    await restoreSessionMapLayers(
      {
        layers: [
          { id: 'gone', name: 'Gone', type: 'vector', visible: true, opacity: 1 },
          { id: 'keep', name: 'Keep', type: 'vector', visible: true, opacity: 1 },
        ],
        mapspec: { layers: [{ id: 'keep', type: 'circle' }] },
      },
      { sessionId: 'sid-1' },
    );
    expect(useHudStore.getState().layers.map((layer) => layer.id)).toEqual(['keep']);
  });

  it('logs ApiError and toasts when ref data fetch fails, without dropping the layer', async () => {
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 404,
      statusText: 'Not Found',
      text: () => Promise.resolve(JSON.stringify({ detail: 'layer gone' })),
    });

    await restoreSessionMapLayers(
      {
        layers: [
          {
            id: 'L1',
            name: '学校分布',
            type: 'vector',
            visible: true,
            opacity: 1,
            _refId: 'ref:missing',
            source: { type: 'FeatureCollection', features: [] },
          },
        ],
      },
      { sessionId: 'sid-1' }
    );

    await vi.waitFor(() => {
      expect(devOnly.error).toHaveBeenCalledWith('[LayerFetch]', expect.any(ApiError));
    });
    expect(useHudStore.getState().layers).toHaveLength(1);
    expect(useHudStore.getState().layers[0]._refId).toBe('ref:missing');
    const toast = useToastStore.getState().toasts.find((t) => t.type === 'error');
    expect(toast?.message).toContain('学校分布');
    expect(toast?.message).toMatch(/加载失败/);
  });
});

describe('#1078(G-9) syncSpecLayersToStore prunes removed mirror rows', () => {
  it('spec 层消失后镜像行被修剪；非镜像命令层与 pending 压制行保留', async () => {
    const { syncSpecLayersToStore } = await import('@/lib/session/map-state-restore');
    useHudStore.getState().clearLayers();
    // 初始：spec 有 ly-a/ly-b；面板行含两镜像 + 一个用户命令层 + 一个 pending 压制行
    const spec = {
      layers: [
        { id: 'ly-a', type: 'circle', source: 's1' },
        { id: 'ly-b', type: 'circle', source: 's2' },
        { id: 'ly-pending', type: 'circle', source: 's3' },
      ],
      sources: {},
    };
    syncSpecLayersToStore(spec, 'sess-1');
    useHudStore.getState().addLayer({
      id: 'user-command-layer', name: '命令层', type: 'vector', visible: true, opacity: 1,
    } as any);
    const { markPendingRemoved } = await import('@/lib/mapspec/session-cursor');
    markPendingRemoved('ly-pending');
    // 后端改写层集：ly-a 被移除、ly-pending 也被移除（但面板侧 pending 压制）
    const spec2 = {
      layers: [{ id: 'ly-b', type: 'circle', source: 's2' }],
      sources: {},
    };
    syncSpecLayersToStore(spec2, 'sess-1');
    const ids = useHudStore.getState().layers.map((l: any) => l.id);
    expect(ids).toContain('ly-b');
    expect(ids).not.toContain('ly-a');
    // pending 压制行保留（用户删除优先语义，由下次收敛处理）
    expect(ids).toContain('ly-pending');
    // 用户命令层（无 _mapspecLayerId）永不修剪
    expect(ids).toContain('user-command-layer');
  });

  it('空层集同样触发修剪（全部层被移除）', async () => {
    const { syncSpecLayersToStore } = await import('@/lib/session/map-state-restore');
    useHudStore.getState().clearLayers();
    syncSpecLayersToStore({
      layers: [{ id: 'ly-x', type: 'circle', source: 's' }], sources: {},
    }, 'sess-2');
    expect(useHudStore.getState().layers.some((l: any) => l.id === 'ly-x')).toBe(true);
    syncSpecLayersToStore({ layers: [], sources: {} }, 'sess-2');
    expect(
      useHudStore.getState().layers.filter((l: any) => l._mapspecLayerId === 'ly-x'),
    ).toHaveLength(0);
  });

  it('B1（workbench-v4）：同一事件既 add 又 remove 时，新镜像行不被旧快照修剪吞掉', async () => {
    const { syncSpecLayersToStore } = await import('@/lib/session/map-state-restore');
    useHudStore.getState().clearLayers();
    // 第一轮：spec 只有 ly-old，镜像成行。
    syncSpecLayersToStore({
      layers: [{ id: 'ly-old', type: 'circle', source: 's' }], sources: {},
    }, 'sess-b1');
    expect(useHudStore.getState().layers.map((l: any) => l.id)).toContain('ly-old');
    // 第二轮：spec 换成 ly-new（add）且不再含 ly-old（remove）——同一事件。
    syncSpecLayersToStore({
      layers: [{ id: 'ly-new', type: 'circle', source: 's' }], sources: {},
    }, 'sess-b1');
    const ids = useHudStore.getState().layers.map((l: any) => l.id);
    // 修复前：keepRows 基于第二轮 add 前的快照（不含刚镜像的 ly-new）→
    // setLayers 把 ly-new 一并抹掉，直到下一个事件才自愈。
    expect(ids).toContain('ly-new');
    expect(ids).not.toContain('ly-old');
  });
});
