import { vi } from 'vitest';
import type { Mock } from 'vitest';

/**
 * Shared MapLibre mock factory (Harness–Map Interaction V3, design §6/§9).
 *
 * House style (runtime.test.ts): hand-roll a stub map that records the calls
 * the code under test makes, then assert on the call sequence. This module is
 * the shared version of the three hand-rolled stubs that used to live in
 * map-action-handler.test.tsx and the mapspec-runtime tests.
 *
 * The returned map:
 * - keeps mutable viewport state (getCenter/getZoom/getBearing/getPitch) so
 *   camera commands can report the *settled* viewport as `actual`;
 * - keeps source/layer bookkeeping (getSource/getLayer/getStyle, add/remove)
 *   so commands and helpers that read the style index behave like a real map;
 * - has a real event emitter (on/once/off) — unlike the old synchronous stubs,
 *   events fire only when the test calls `map._fire(event)`, giving tests full
 *   control over `moveend`/`render` timing (fake-timer friendly);
 * - logs every call on the map itself as `_calls` and keeps every method a
 *   vi.fn, so both `expect(map._calls.addSource)` and
 *   `expect(map.addSource).toHaveBeenCalledWith(...)` styles work.
 *
 * Completeness contract (issue #404): every MapLibre method the application
 * code touches (frontend/lib + frontend/components) must exist on this mock —
 * enforced by test/maplibre-mock-surface.test.ts, which statically scans the
 * sources for `map.<method>` accesses. Before that contract, a missing method
 * made any test walking such a path TypeError instead of asserting, so those
 * paths (style-loaded gating, rendered-feature queries, bounds/viewport
 * reading, canvas export, image bookkeeping, DPI management, controls and
 * terrain) were silently untested.
 *
 * Style mutations are stateful, not just logged:
 * - moveLayer actually reorders `_layers` (no beforeId → end of the array,
 *   which is the top of the z-order);
 * - setLayoutProperty/setPaintProperty write into the target layer def's
 *   layout/paint, and getLayoutProperty/getPaintProperty read them back — so
 *   render assertions can be written against the mock's style state.
 *
 * Underscore-prefixed helpers are test-only and not part of the MapLibre API:
 * - `_fire(event, payload?)` — dispatch to registered once/on listeners;
 * - `_setViewport(partial)` — mutate the camera state;
 * - `_calls` / `_sources` / `_layers` / `_images` / `_terrain` / `_controls` /
 *   `_viewport` — introspection.
 */

export interface MockMapViewport {
  center: [number, number];
  zoom: number;
  bearing: number;
  pitch: number;
}

export interface MockMapCallLog {
  flyTo: Array<Record<string, unknown>>;
  fitBounds: Array<{ bbox: [number, number, number, number]; options?: Record<string, unknown> }>;
  stop: number[];
  triggerRepaint: number[];
  addSource: Array<{ id: string; def: unknown }>;
  removeSource: string[];
  addLayer: Array<{ def: MockLayerDef; beforeId?: string | null }>;
  removeLayer: string[];
  moveLayer: Array<{ id: string; beforeId?: string | null }>;
  setFilter: Array<{ layerId: string; filter: unknown }>;
  setData: Array<{ id: string; data: unknown }>;
  addControl: Array<{ control: unknown; position?: string | null }>;
  setTerrain: Array<{ options: unknown }>;
  queryRenderedFeatures: Array<{ geometry: unknown; params?: unknown }>;
  setLayoutProperty: Array<{ layerId: string; name: string; value: unknown }>;
  setPaintProperty: Array<{ layerId: string; name: string; value: unknown }>;
  setStyle: Array<{ style: unknown; options?: Record<string, unknown> }>;
}

export interface MakeMockMaplibreMapOptions {
  center?: [number, number];
  zoom?: number;
  bearing?: number;
  pitch?: number;
  /** `isStyleLoaded()` result — default true: tests assume the base style is
   *  loaded synchronously unless they explicitly exercise the deferral path. */
  styleLoaded?: boolean;
  /** `queryRenderedFeatures()` results. Pass an array (fixed) or a zero-arg
   *  function (lazy — re-read on every call, e.g. a mutable test registry). */
  renderedFeatures?: unknown[] | (() => unknown[]);
  /** `project()` results — `{x, y}` pixel coords. Default `{x: 128, y: 128}`. */
  project?: (lngLat: [number, number]) => { x: number; y: number };
  /** `unproject()` results — [lng, lat]. Default identity on (x, y). */
  unproject?: (point: { x: number; y: number }) => [number, number];
  /** `getBounds()` corners as [west, south, east, north]. Default derives from
   *  center ± 0.1°, so the default viewport yields [116.3, 39.8, 116.5, 40.0]. */
  bounds?: [number, number, number, number];
}

/** Mock 内部存的高开放度对象（source/layer 定义、相机参数、事件载荷）。
 *  统一用「具名字段 + 未知值索引签名」的 type alias：比 `any` 严（读出的
 *  任意属性是 unknown，不得隐式当 any 用），又保留开放形状的诚实性。 */
export type MockOpenRecord = Record<string, unknown>;

export type MockSourceDef = {
  /** 工厂 addSource 后总是附带；测试直接写 `_sources` 时可省。 */
  setData?: (data: unknown) => void;
} & MockOpenRecord;

export type MockLayerDef = {
  id: string;
  filter?: unknown;
  layout?: MockOpenRecord;
  paint?: MockOpenRecord;
} & MockOpenRecord;

export type MockCameraOpts = {
  center?: [number, number];
  zoom?: number;
  bearing?: number;
  pitch?: number;
} & MockOpenRecord;

export type MockMapEventHandler = (...args: unknown[]) => void;

/** Minimal 2D-context stub (mirrors test/setup.ts) so drawing-heavy paths
 *  (exporter composition) can run without a real GL/2D context. */
const canvas2dContext: Record<string, unknown> = {
  drawImage: () => {},
  fillText: () => {},
  fillRect: () => {},
  createLinearGradient: () => ({ addColorStop: () => {} }),
  beginPath: () => {},
  moveTo: () => {},
  lineTo: () => {},
  closePath: () => {},
  fill: () => {},
  stroke: () => {},
  strokeRect: () => {},
  arc: () => {},
  arcTo: () => {},
  save: () => {},
  restore: () => {},
  translate: () => {},
  rotate: () => {},
  setLineDash: () => {},
  measureText: () => ({ width: 50 }),
  fillStyle: '',
  strokeStyle: '',
  lineWidth: 1,
  font: '',
  textAlign: 'left',
};

/** Canvas-like object returned by `getCanvas()`: real jsdom canvases cannot
 *  `toBlob`, so the mock hands back a self-contained fake with the surface the
 *  exporter actually uses (width/height, toBlob, toDataURL, getContext). */
function makeCanvasLike() {
  return {
    width: 800,
    height: 600,
    toBlob: (cb: (blob: Blob | null) => void) => {
      cb(new Blob(['mock-canvas'], { type: 'image/png' }));
    },
    toDataURL: () =>
      'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
    getContext: () => canvas2dContext,
  };
}

/** mock 地图的结构接口：既是工厂字面量的显式类型（消灭 `const map: any` 的
 *  循环推断退路），也是 `MockMaplibreMap` 的真实返回类型 —— 消费侧测试因此
 *  拿到精确的 `_calls`/`_layers` 形状与上下文类型。方法一律 `Mock<…>`：保留
 *  vi.fn 的 `.mock*` 断言/覆写面（此前 any 掩盖了这些用法），同时参数/返回
 *  受类型约束。`addImage` 等自引用返回在接口里合法。 */
export interface MockMaplibreMapShape {
  style: { _loaded: boolean };
  getCenter: Mock<() => { lng: number; lat: number }>;
  getZoom: Mock<() => number>;
  getBearing: Mock<() => number>;
  getPitch: Mock<() => number>;
  getStyle: Mock<() => { sources: Record<string, MockSourceDef>; layers: MockLayerDef[] }>;
  setProjection: Mock<(projection: unknown) => void>;
  getProjection: Mock<() => unknown>;
  setStyle: Mock<(style: unknown, options?: Record<string, unknown>) => void>;
  getSource: Mock<(id: string) => MockSourceDef | null>;
  getLayer: Mock<(id: string) => MockLayerDef | null>;
  addSource: Mock<(id: string, def: MockOpenRecord) => void>;
  removeSource: Mock<(id: string) => void>;
  addLayer: Mock<(def: MockLayerDef, beforeId?: string | null) => void>;
  removeLayer: Mock<(id: string) => void>;
  moveLayer: Mock<(id: string, beforeId?: string | null) => void>;
  setFilter: Mock<(layerId: string, filter: unknown) => void>;
  getFilter: Mock<(layerId: string) => unknown>;
  setLayoutProperty: Mock<(layerId: string, name: string, value: unknown) => void>;
  setPaintProperty: Mock<(layerId: string, name: string, value: unknown) => void>;
  getLayoutProperty: Mock<(layerId: string, name: string) => unknown>;
  getPaintProperty: Mock<(layerId: string, name: string) => unknown>;
  isStyleLoaded: Mock<() => boolean>;
  isSourceLoaded: Mock<(sourceId?: string) => boolean>;
  querySourceFeatures: Mock<(sourceId?: string) => unknown[]>;
  loaded: Mock<() => boolean>;
  getBounds: Mock<() => {
    getWest(): number;
    getSouth(): number;
    getEast(): number;
    getNorth(): number;
  }>;
  queryRenderedFeatures: Mock<(geometry: unknown, params?: unknown) => unknown[]>;
  project: Mock<(lngLat: [number, number]) => { x: number; y: number }>;
  unproject: Mock<(point: { x: number; y: number }) => { lng: number; lat: number }>;
  dragPan: {
    enable: Mock<() => void>;
    disable: Mock<() => void>;
    isEnabled: Mock<() => boolean>;
    isActive: Mock<() => boolean>;
  };
  scrollZoom: { isActive: Mock<() => boolean> };
  dragRotate: { isActive: Mock<() => boolean> };
  tapZoom: { isActive: Mock<() => boolean> };
  keyboard: { isActive: Mock<() => boolean> };
  touchZoomRotate: {
    isActive: Mock<() => boolean>;
    enable: Mock<() => void>;
    disable: Mock<() => void>;
    isEnabled: Mock<() => boolean>;
    enableRotation: Mock<() => void>;
    disableRotation: Mock<() => void>;
  };
  touchPitch: { enable: Mock<() => void>; disable: Mock<() => void> };
  boxZoom: { enable: Mock<() => void>; disable: Mock<() => void>; isEnabled: Mock<() => boolean> };
  getCanvas: Mock<() => ReturnType<typeof makeCanvasLike>>;
  getContainer: Mock<() => HTMLDivElement | null>;
  getCanvasContainer: Mock<() => HTMLDivElement | null>;
  queryTerrainElevation: Mock<() => null>;
  addImage: Mock<(id: string, image: unknown) => MockMaplibreMapShape>;
  hasImage: Mock<(id: string) => boolean>;
  removeImage: Mock<(id: string) => void>;
  getPixelRatio: Mock<() => number>;
  setPixelRatio: Mock<(ratio: number) => void>;
  addControl: Mock<(control: unknown, position?: string) => MockMaplibreMapShape>;
  setTerrain: Mock<(opts: { source: string; exaggeration?: number } | null) => MockMaplibreMapShape>;
  flyTo: Mock<(opts: MockCameraOpts) => void>;
  fitBounds: Mock<(bbox: [number, number, number, number], opts?: MockCameraOpts) => void>;
  jumpTo: Mock<(opts?: MockCameraOpts) => void>;
  easeTo: Mock<() => void>;
  zoomIn: Mock<(opts?: MockCameraOpts) => void>;
  zoomOut: Mock<(opts?: MockCameraOpts) => void>;
  zoomTo: Mock<(zoom: number, opts?: MockCameraOpts) => void>;
  resetNorthPitch: Mock<(opts?: MockCameraOpts) => void>;
  stop: Mock<() => void>;
  on: Mock<(event: string, handler: MockMapEventHandler) => MockMaplibreMapShape>;
  once: Mock<(event: string, handler: MockMapEventHandler) => MockMaplibreMapShape>;
  off: Mock<(event: string, handler?: MockMapEventHandler) => MockMaplibreMapShape>;
  triggerRepaint: Mock<() => void>;
  _calls: MockMapCallLog;
  _sources: Record<string, MockSourceDef>;
  _layers: MockLayerDef[];
  _images: Set<string>;
  readonly _terrain: { source: string; exaggeration?: number } | null;
  _controls: Array<{ control: unknown; position?: string }>;
  _viewport: MockMapViewport;
  _setViewport: Mock<(partial: Partial<MockMapViewport>) => void>;
  _fire: Mock<(event: string, payload?: unknown) => void>;
}

export function makeMockMaplibreMap(options: MakeMockMaplibreMapOptions = {}): MockMaplibreMapShape {
  const viewport: MockMapViewport = {
    center: options.center ?? [116.4, 39.9],
    zoom: options.zoom ?? 10,
    bearing: options.bearing ?? 0,
    pitch: options.pitch ?? 0,
  };

  const sources: Record<string, MockSourceDef> = {};
  const layers: MockLayerDef[] = [];
  const filters: Record<string, unknown> = {};
  const onceListeners = new Map<string, Set<MockMapEventHandler>>();
  const onListeners = new Map<string, Set<MockMapEventHandler>>();
  // ROUND-2: track whether a camera animation is in flight so stop() can model
  // MapLibre reality — stopping an in-flight animation fires moveend
  // SYNCHRONOUSLY (HandlerManager._stop → _afterEase → moveend). flyTo/fitBounds/
  // easeTo start an animation; jumpTo/moveend end it.
  let animating = false;

  // Issue #404 additions: style/rendering state that the previously-closed mock
  // surface never modeled (every one of these used to TypeError when reached).
  const bounds: [number, number, number, number] = options.bounds ?? [
    viewport.center[0] - 0.1,
    viewport.center[1] - 0.1,
    viewport.center[0] + 0.1,
    viewport.center[1] + 0.1,
  ];
  const styleLoaded = options.styleLoaded ?? true;
  const renderedFeatures = options.renderedFeatures ?? [];
  const projectResolver = options.project ?? (() => ({ x: 128, y: 128 }));
  const unprojectResolver = options.unproject ?? ((p: { x: number; y: number }) => [p.x, p.y] as [number, number]);
  let terrain: { source: string; exaggeration?: number } | null = null;
  let pixelRatio = 1;
  const images = new Set<string>();
  const controls: Array<{ control: unknown; position?: string }> = [];

  const calls: MockMapCallLog = {
    flyTo: [],
    fitBounds: [],
    stop: [],
    triggerRepaint: [],
    addSource: [],
    removeSource: [],
    addLayer: [],
    removeLayer: [],
    moveLayer: [],
    setFilter: [],
    setData: [],
    addControl: [],
    setTerrain: [],
    queryRenderedFeatures: [],
    setLayoutProperty: [],
    setPaintProperty: [],
    setStyle: [],
  };

  const emit = (event: string, payload?: unknown) => {
    if (event === 'moveend') animating = false;
    const once = onceListeners.get(event);
    if (once) {
      // once handlers are deleted as they fire (MapLibre semantics); Array.from
      // copies so handlers that re-register during emission are not visited twice.
      Array.from(once).forEach((handler) => {
        once.delete(handler);
        handler(payload);
      });
    }
    const on = onListeners.get(event);
    if (on) {
      Array.from(on).forEach((handler) => handler(payload));
    }
  };

  const map: MockMaplibreMapShape = {
    style: { _loaded: true },
    // ─── Viewport (mutable) ────────────────────────────────────────────────
    getCenter: vi.fn(() => ({ lng: viewport.center[0], lat: viewport.center[1] })),
    getZoom: vi.fn(() => viewport.zoom),
    getBearing: vi.fn(() => viewport.bearing),
    getPitch: vi.fn(() => viewport.pitch),

    // ─── Style bookkeeping ─────────────────────────────────────────────────
    getStyle: vi.fn(() => ({ sources, layers })),
    // Stateful: a real setStyle SWEEPS every source/layer (basemap switch /
    // watchdog self-heal paths re-mount business layers afterwards). The mock
    // mirrors that so post-setStyle assertions observe the emptied style.
    setStyle: vi.fn((style: unknown, options?: Record<string, unknown>) => {
      Object.keys(sources).forEach((k) => delete sources[k]);
      layers.length = 0;
      calls.setStyle.push({ style, options });
    }),
    setProjection: vi.fn(() => {}),
    getProjection: vi.fn(() => null),
    getSource: vi.fn((id: string) => sources[id] ?? null),
    getLayer: vi.fn((id: string) => layers.find((l) => l.id === id) ?? null),
    addSource: vi.fn((id: string, def: MockOpenRecord) => {
      sources[id] = {
        ...def,
        setData: vi.fn((data: unknown) => {
          calls.setData.push({ id, data });
        }),
      };
      calls.addSource.push({ id, def });
    }),
    removeSource: vi.fn((id: string) => {
      delete sources[id];
      calls.removeSource.push(id);
    }),
    addLayer: vi.fn((def: MockLayerDef, beforeId?: string | null) => {
      layers.push(def);
      calls.addLayer.push({ def, beforeId: beforeId ?? null });
    }),
    removeLayer: vi.fn((id: string) => {
      const i = layers.findIndex((l) => l.id === id);
      if (i >= 0) layers.splice(i, 1);
      calls.removeLayer.push(id);
    }),
    moveLayer: vi.fn((id: string, beforeId?: string | null) => {
      // Stateful: actually reorder `_layers` (before my previous no-op, z-order
      // assertions silently observed the stale order). No beforeId → end of the
      // array = top of the z-order; beforeId → immediately before that layer.
      const i = layers.findIndex((l) => l.id === id);
      if (i >= 0) {
        const [moved] = layers.splice(i, 1);
        if (beforeId !== undefined && beforeId !== null) {
          const j = layers.findIndex((l) => l.id === beforeId);
          layers.splice(j >= 0 ? j : layers.length, 0, moved);
        } else {
          layers.push(moved);
        }
      }
      calls.moveLayer.push({ id, beforeId: beforeId ?? null });
    }),
    // Issue #393: setFilter/getFilter bookkeeping — the mock stores the applied
    // filter per layer so commands can run their post-mutation verification
    // (a real MapLibre map records the expression; getFilter returns it).
    setFilter: vi.fn((layerId: string, filter: unknown) => {
      filters[layerId] = filter ?? null;
      calls.setFilter.push({ layerId, filter });
    }),
    getFilter: vi.fn((layerId: string) => filters[layerId] ?? null),
    setLayoutProperty: vi.fn((layerId: string, name: string, value: unknown) => {
      // Stateful: write into the target layer def so render assertions can read
      // the value back through getLayoutProperty/getStyle (MapLibre semantics).
      const layer = layers.find((l) => l.id === layerId);
      if (layer) {
        layer.layout = layer.layout ?? {};
        layer.layout[name] = value;
      }
      calls.setLayoutProperty.push({ layerId, name, value });
    }),
    setPaintProperty: vi.fn((layerId: string, name: string, value: unknown) => {
      const layer = layers.find((l) => l.id === layerId);
      if (layer) {
        layer.paint = layer.paint ?? {};
        layer.paint[name] = value;
      }
      calls.setPaintProperty.push({ layerId, name, value });
    }),
    getLayoutProperty: vi.fn((layerId: string, name: string) => {
      const layer = layers.find((l) => l.id === layerId);
      // null when unset (real MapLibre resolves style defaults; the mock keeps
      // the explicit-value contract only — enough for verification logic).
      return layer?.layout?.[name] ?? null;
    }),
    getPaintProperty: vi.fn((layerId: string, name: string) => {
      const layer = layers.find((l) => l.id === layerId);
      return layer?.paint?.[name] ?? null;
    }),

    // ─── Rendering / style-state surface (issue #404) ──────────────────────
    isStyleLoaded: vi.fn(() => styleLoaded),
    // V5 rendered-state telemetry：源加载完成判定（isSourceLoaded，MapLibre
    // 契约：源仍在加载/重载中 → false）。Mock 默认全就绪 —— 需要演练
    // pending/error 的测试按源覆写。
    isSourceLoaded: vi.fn((_sourceId?: string) => true),
    // V5 rendered-state telemetry：源内当前可查要素（矢量=全量，瓦片=视口
    // 内）。默认空集 —— 测试按需覆写。
    querySourceFeatures: vi.fn((_sourceId?: string) => [] as Array<unknown>),
    // P9 render observation：`loaded()` = 全部瓦片/渲染落定（MapLibre 契约）。
    // Mock 默认完全就绪（与 isStyleLoaded 默认 true 同理）—— settle 探测
    // 立即通过；需要演练渲染未落定的测试可 loaded.mockReturnValue(false)。
    loaded: vi.fn(() => true),
    getBounds: vi.fn(() => ({
      getWest: () => bounds[0],
      getSouth: () => bounds[1],
      getEast: () => bounds[2],
      getNorth: () => bounds[3],
    })),
    queryRenderedFeatures: vi.fn((geometry: unknown, params?: unknown) => {
      calls.queryRenderedFeatures.push({ geometry, params });
      // Configured features only — no spatial filtering (that is real MapLibre
      // territory; tests drive the result set explicitly).
      const features =
        typeof renderedFeatures === 'function' ? renderedFeatures() : renderedFeatures;
      return Array.isArray(features) ? features : [];
    }),
    // Standard MapLibre API: lng/lat → screen pixel {x, y}.
    project: vi.fn((lngLat: [number, number]) => projectResolver(lngLat)),
    // Runtime V4 brush：screen pixel → {lng, lat}（与 project 互逆；默认
    // 恒等映射 —— 测试按需覆写）。
    unproject: vi.fn((point: { x: number; y: number }) => {
      const r = unprojectResolver(point);
      return { lng: r[0], lat: r[1] };
    }),
    // Runtime V4 brush：框选模式接管画布拖拽（disable/enable 对）。
    // MapLibre 契约：dragPan/boxZoom 是 handler 对象（非函数）。
    dragPan: { enable: vi.fn(), disable: vi.fn(), isEnabled: vi.fn(() => true), isActive: vi.fn(() => false) },
    // Camera commands wait while any of these interaction handlers is active.
    scrollZoom: { isActive: vi.fn(() => false) },
    dragRotate: { isActive: vi.fn(() => false) },
    tapZoom: { isActive: vi.fn(() => false) },
    keyboard: { isActive: vi.fn(() => false) },
    // ADR-0144 P7：草图编辑期间的触控手势消歧（旋转/俯仰开关）
    touchZoomRotate: {
      isActive: vi.fn(() => false),
      enable: vi.fn(),
      disable: vi.fn(),
      isEnabled: vi.fn(() => true),
      enableRotation: vi.fn(),
      disableRotation: vi.fn(),
    },
    touchPitch: { enable: vi.fn(), disable: vi.fn() },
    boxZoom: { enable: vi.fn(), disable: vi.fn(), isEnabled: vi.fn(() => true) },
    getCanvas: vi.fn(() => makeCanvasLike()),
    getContainer: vi.fn(() => (typeof document !== 'undefined' ? document.createElement('div') : null)),
    // G3D02 v1.7：scene3d 调度消费（canvas 高度）；缺省 null = 「无地形」
    // 的诚实缺席（ground_clamp 披露降级，不虚构高程）。
    getCanvasContainer: vi.fn(() => (typeof document !== 'undefined' ? document.createElement('div') : null)),
    queryTerrainElevation: vi.fn(() => null),
    addImage: vi.fn((id: string, _image: unknown) => { images.add(id); return map; }),
    hasImage: vi.fn((id: string) => images.has(id)),
    removeImage: vi.fn((id: string) => {
      images.delete(id);
    }),
    getPixelRatio: vi.fn(() => pixelRatio),
    setPixelRatio: vi.fn((ratio: number) => {
      pixelRatio = ratio;
    }),
    addControl: vi.fn((control: unknown, position?: string) => {
      controls.push({ control, position });
      calls.addControl.push({ control, position: position ?? null });
      return map;
    }),
    setTerrain: vi.fn((opts: { source: string; exaggeration?: number } | null) => {
      terrain = opts ? { source: opts.source, exaggeration: opts.exaggeration } : null;
      calls.setTerrain.push({ options: opts });
      return map;
    }),

    // ─── Camera ────────────────────────────────────────────────────────────
    flyTo: vi.fn((opts: MockCameraOpts) => {
      calls.flyTo.push(opts);
      animating = true;
    }),
    fitBounds: vi.fn((bbox: [number, number, number, number], opts?: MockCameraOpts) => {
      calls.fitBounds.push({ bbox, options: opts });
      animating = true;
    }),
    jumpTo: vi.fn((opts: MockCameraOpts = {}) => {
      // Instant move — applies the target immediately and fires moveend
      // synchronously (real MapLibre jumpTo ends the camera state + moveend).
      if (Array.isArray(opts.center)) viewport.center = opts.center;
      if (opts.zoom !== undefined) viewport.zoom = opts.zoom;
      if (opts.bearing !== undefined) viewport.bearing = opts.bearing;
      if (opts.pitch !== undefined) viewport.pitch = opts.pitch;
      emit('moveend');
    }),
    easeTo: vi.fn(() => {
      animating = true;
    }),
    zoomIn: vi.fn((_opts?: MockCameraOpts) => {
      viewport.zoom += 1;
      animating = true;
    }),
    zoomOut: vi.fn((_opts?: MockCameraOpts) => {
      viewport.zoom = Math.max(0, viewport.zoom - 1);
      animating = true;
    }),
    zoomTo: vi.fn((zoom: number, _opts?: MockCameraOpts) => {
      viewport.zoom = zoom;
      animating = true;
    }),
    resetNorthPitch: vi.fn((_opts?: MockCameraOpts) => {
      viewport.bearing = 0;
      viewport.pitch = 0;
      animating = true;
    }),
    stop: vi.fn(() => {
      calls.stop.push(1);
      // Model MapLibre reality: stop() during an in-flight animation fires
      // moveend SYNCHRONOUSLY — the interrupt moveend a user grab produces
      // mid-flyTo (HandlerManager._stop(true) → _afterEase → moveend).
      if (animating) {
        animating = false;
        emit('moveend');
      }
    }),

    // ─── Events ────────────────────────────────────────────────────────────
    on: vi.fn((event: string, handler: MockMapEventHandler) => {
      if (!onListeners.has(event)) onListeners.set(event, new Set());
      onListeners.get(event)!.add(handler);
      return map;
    }),
    once: vi.fn((event: string, handler: MockMapEventHandler) => {
      if (!onceListeners.has(event)) onceListeners.set(event, new Set());
      onceListeners.get(event)!.add(handler);
      return map;
    }),
    off: vi.fn((event: string, handler?: MockMapEventHandler) => {
      if (handler) {
        onceListeners.get(event)?.delete(handler);
        onListeners.get(event)?.delete(handler);
      } else {
        onceListeners.delete(event);
        onListeners.delete(event);
      }
      return map;
    }),

    triggerRepaint: vi.fn(() => {
      calls.triggerRepaint.push(1);
    }),

    // ─── Test helpers (underscore-prefixed, not part of MapLibre's API) ───
    _calls: calls,
    _sources: sources,
    _layers: layers,
    _images: images,
    get _terrain() {
      return terrain;
    },
    _controls: controls,
    _viewport: viewport,
    _setViewport: vi.fn((partial: Partial<MockMapViewport>) => {
      if (partial.center) viewport.center = partial.center;
      if (partial.zoom !== undefined) viewport.zoom = partial.zoom;
      if (partial.bearing !== undefined) viewport.bearing = partial.bearing;
      if (partial.pitch !== undefined) viewport.pitch = partial.pitch;
    }),
    _fire: vi.fn(emit),
  };

  return map;
}

export type MockMaplibreMap = ReturnType<typeof makeMockMaplibreMap>;
