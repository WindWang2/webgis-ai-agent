import { devOnly } from '@/lib/utils/logger';
import { API_BASE } from '@/lib/api/config';
import type { GeoJSONSource, ImageSource, Map } from 'maplibre-gl';
import { ThematicStyleDef } from './types';
import { filterFeaturesByBounds, thinFeaturesForViewport } from '@/lib/utils/geo';
import type { FeatureCollectionLike as DiffFeatureCollection } from '@/lib/mapspec-runtime/source-diff';
import type { GeoJSONFeatureCollection } from '@/lib/types';
import { applySourcePatch } from '@/lib/data-plane/patch';
import type { GeoJsonSourcePatchTarget } from '@/lib/data-plane/patch';
import { LABEL_OVERLAY_SUFFIX } from '@/lib/mapspec/label-overlay';
import { computeFilterThinAsync, VIEWPORT_WORKER_MIN_FEATURES } from '@/lib/data-plane/async-viewport-compute';
import { useHudStore } from '@/lib/store/useHudStore';
// G3D01 D6：DEM 兜底源从硬编码 URL 收编为治理画像（terrarium 编码、
// display_only 资格、多源署名、许可链接齐全；air_gapped 拦截在 map-panel）。
import {
  ELEVATION_FALLBACK_ID,
  ELEVATION_SOURCE_PROFILES,
} from '@/lib/basemap-profiles.generated';
// AC-06 (ADR-0155)：符号律 —— 点径/线宽/热力半径/不透明度由 f(zoom, featureCount)
// 决定，替换本文件此前的硬编码常量（fill-opacity 0.8 / circle-radius 6 / 热力
// 半径常量 px）。显式用户意图（styleDef/options 显式给值）永远优先于符号律。
import {
  circleRadiusExpression,
  heatmapRadiusExpression,
  opacityForCount,
  recordSymbolLawEvidence,
} from './symbol-law';

/**
 * 审计 F31：缓存每个 source 上次 setData 的 data 引用。
 * 相同引用跳过 setData，避免每帧重新解析 GeoJSON（50k 要素层 ~100ms jank）。
 * 用 WeakMap 让 source 被 GC 时自动清理。
 */
const _lastGeoJsonData = new WeakMap<object, unknown>();

/**
 * DEM 兜底源治理画像（G3D01 D6）：url/encoding/attribution 单一来源。
 * 契约锁保证其在 ELEVATION_SOURCE_PROFILES 中（找不到 = 生成物损坏，
 * 宁可空串让地形源添加失败也不回退硬编码 URL）。
 */
const ELEVATION_FALLBACK = ELEVATION_SOURCE_PROFILES.find(
  (p) => p.sourceId === ELEVATION_FALLBACK_ID,
) ?? {
  url: '',
  encoding: 'terrarium' as const,
  attribution: '',
};

/**
 * 审计 F28：缓存每个 image source 上次用的 url。
 * 如果 url 相同，MapLibre 的 ImageSource 会用内部缓存不重新拉取 ->
 * 后端在同一 URL 覆盖文件时用户看到旧图。加 ?v=cacheBuster 强制刷新。
 * 用 WeakMap 让 source 被 GC 时自动清理。
 */
const _lastImageUrl = new WeakMap<object, string>();

/**
 * W7：视口内渲染预算 —— bbox 过滤后仍超预算的 source 做确定性网格抽稀
 * （与 MVT 通道阈值同 rationale：屏幕内 5k+ 要素的 setData 解析成本超过
 * 增量收益；放大后视口内数量自然下降，抽稀自动解除）。
 */
const VIEWPORT_RENDER_BUDGET = 5000;

/**
 * W7：陈旧视口应用取消 —— refresh 的重活在 idle 回调里执行；新一轮
 * refresh 使旧 token 失效，旧回调不再 setData（避免排队中的过时视口
 * 突变逐个落地，表现为缩放停止后地图"抖动回放"）。
 *
 * token 按 map 记账（WeakMap）：对比视图下对 map B 的 refresh 不得作废
 * map A 排队中的 apply —— 模块级单值会让 A 的内联源保留陈旧视口裁剪
 * 且无后续触发。
 */
const _viewportRefreshGeneration = new WeakMap<object, number>();

/**
 * Phase 8: viewport-driven feature culling for large inline GeoJSON sources.
 *
 * filterFeaturesByBounds (lib/utils/geo.ts) trims a big FeatureCollection to
 * the features intersecting the visible bounds BEFORE setData, so MapLibre
 * parses a fraction of the features on each viewport change. Design:
 *
 *  - addGeoJsonSource(..., { viewport }) filters on add/update; the ORIGINAL
 *    (unfiltered) data is kept in _rawDataBySource so a later viewport change
 *    can re-filter from scratch.
 *  - refreshGeoJsonSourcesByViewport() re-filters every registered inline
 *    source against the current bounds — call it from the map's debounced
 *    move handler (map-panel.tsx).
 *  - Filtered results are cached per source + exact viewport (floating-point
 *    equality is fine: the same map state yields the same bounds), so a
 *    stable viewport never re-runs setData (preserving the F31 fast path).
 *  - Small sources (< filterFeaturesByBounds' minFilter) pass through
 *    unchanged — same reference, same F31 skip.
 */
export type ViewportBBox = [number, number, number, number];

const _rawDataBySource = new WeakMap<object, unknown>();
const _filteredBySource = new WeakMap<object, { data: unknown; viewport: ViewportBBox; input: unknown }>();

function sameViewport(a: ViewportBBox, b: ViewportBBox): boolean {
  return a[0] === b[0] && a[1] === b[1] && a[2] === b[2] && a[3] === b[3];
}

/**
 * 视口过滤/抽稀管道（filterFeaturesByBounds / thinFeaturesForViewport）消费的
 * 宽松 FeatureCollection 形状。geo.ts 内部持有一个等价的私有定义且未导出 ——
 * 这里按结构等价声明，避免为此新开公共类型。
 */
interface ViewportFilterableFC {
  type: 'FeatureCollection';
  features: Array<{
    type: 'Feature';
    geometry?: { type: string; coordinates: unknown } | null;
    properties?: unknown;
  }>;
}

function isMvtSourceId(id: string): boolean {
  // #692：对齐权威定义（adapter.isVectorTileLayer / layer-data）——
  // 此前缺 feature_count > 阈值判定，而 _tileUrl 对每个 geojson_ref 图层都设，
  // 导致 1k-5k 要素的 mvt_capable 图层永不做视口剔除（#668 的双裁剪守卫
  // 过匹配，Phase 8 剔除对中等规模图层失效）。阈值与 adapter 的
  // VECTOR_TILE_THRESHOLD 同值（跨模块 import 会引入 map-kit → runtime
  // 依赖环，此处注释锁定同值契约）。
  try {
    const layers = useHudStore.getState?.()?.layers ?? [];
    const candidates = [id, id.replace(/^custom-/, '')];
    for (const cid of candidates) {
      const l = layers.find((x) => x.id === cid);
      if (!l?._tileUrl || !l?._descriptor?.mvt_capable) continue;
      const fc = Number(l._descriptor?.feature_count ?? 0);
      if (fc > 5000) return true;
      const src = l.source;
      const feats = src && typeof src === 'object' && 'features' in src
        ? src.features
        : undefined;
      if (Array.isArray(feats) && feats.length > 5000) return true;
    }
  } catch { /* ignore */ }
  return false;
}

function _filterForViewport(
  source: object | undefined,
  data: ViewportFilterableFC,
  viewport: ViewportBBox,
): ViewportFilterableFC {
  // Before addSource the source object doesn't exist yet — nothing to cache
  // against (WeakMap keys must be objects), and this only happens once per id.
  if (!source) return thinFeaturesForViewport(filterFeaturesByBounds(data, viewport), viewport, VIEWPORT_RENDER_BUDGET);
  const cached = _filteredBySource.get(source);
  // #1409: cache hit requires same viewport AND same input data identity.
  // Ignoring `data` served a stale FeatureCollection forever after update.
  if (cached && cached.input === data && sameViewport(cached.viewport, viewport)) {
    return cached.data as ViewportFilterableFC;
  }
  // W7：bbox 过滤后超预算 → 确定性网格抽稀（同输入同视口 ⇒ 同输出）。
  const effective = thinFeaturesForViewport(
    filterFeaturesByBounds(data, viewport),
    viewport,
    VIEWPORT_RENDER_BUDGET,
  );
  _filteredBySource.set(source, { data: effective, viewport: [...viewport], input: data });
  return effective;
}

/**
 * Safely adds or updates an image source.
 */
export function addImageSource(map: Map, id: string, url: string, coordinates: [[number, number], [number, number], [number, number], [number, number]]) {
  const resolvedUrl = url.startsWith('/api/') && API_BASE
    ? `${API_BASE.replace(/\/$/, '')}${url}`
    : url;
  const source = map.getSource(id) as ImageSource;
  if (source) {
    // v2(review R4-P1-2)：image 更新路径同样刷新账本（同 GeoJSON 理由）。
    recordCustomOverlaySource(id, { kind: 'image', url: resolvedUrl, coordinates });
    if (source.updateImage) {
      // 审计 F28：同 url 加 cache-buster，防 MapLibre 内部缓存命中显示旧图
      const lastUrl = _lastImageUrl.get(source);
      const effectiveUrl = lastUrl === resolvedUrl && !/^(?:data|blob):/i.test(resolvedUrl)
        ? `${resolvedUrl}${resolvedUrl.includes('?') ? '&' : '?'}_=${Date.now()}`
        : resolvedUrl;
      _lastImageUrl.set(source, resolvedUrl);  // 记录原始 url（不含 cache-buster）
      source.updateImage({ url: effectiveUrl, coordinates });
    }
  } else {
    map.addSource(id, {
      type: 'image',
      url: resolvedUrl,
      coordinates
    });
    const newSource = map.getSource(id);
    if (newSource) _lastImageUrl.set(newSource, resolvedUrl);
    recordCustomOverlaySource(id, { kind: 'image', url: resolvedUrl, coordinates });
  }
}

/**
 * Safely adds or updates a GeoJSON source.
 *
 * 审计 F31：如果 data 引用与上次相同，跳过 setData -- MapLibre 的 setData
 * 即使 data 引用相同也会触发全量重新解析。
 *
 * Phase 8: optional `viewport` bounds trim large inline FeatureCollections to
 * the visible area before setData (see module comment). The ORIGINAL data is
 * retained in _rawDataBySource for later re-filtering.
 */
const _registeredGeoJsonSourceIds = new Set<string>();
// V11 W3.5：diff 跳过的规模上界（超出则 diff 自身成本超过收益）。
const SOURCE_DIFF_MAX_FEATURES = 2000;

/** maplibre setData/addSource 接受的 GeoJSON 数据形态（宽松 FC 的落地目标）。 */
type GeoJsonSourceData = Parameters<GeoJSONSource['setData']>[0];

export function addGeoJsonSource(
  map: Map,
  id: string,
  data: GeoJSONFeatureCollection,
  options?: { viewport?: ViewportBBox; cluster?: { radius?: number; maxZoom?: number } },
) {
  const source = map.getSource(id) as GeoJSONSource;
  // #668: vector-tile sources are server-cropped per z/x/y — skip GeoJSON viewport double-crop
  const skipViewport = !!(options?.viewport && isMvtSourceId(id));
  const effective = options?.viewport && !skipViewport ? _filterForViewport(source, data, options.viewport) : data;
  if (source) {
    // 引用相同则跳过（最常见的优化 -- 大量 layer 重新渲染时）
    if (_lastGeoJsonData.get(source) === effective) return;
    // V11 W3.5（ADR-0163）：引用不同但**内容相同**（服务端重发/会话恢复/
    // 状态回放）也跳过；W3.5+（extreme-scale v2）：小 churn 且全员稳定 id
    // 时走 MapLibre v5 updateData 增量通道（added/updated/removed），其余
    // 回退整包 setData —— 决策与回退链都在 applySourcePatch（含 diff
    // 规模守卫），此处不重复实现。
    const prevData = _lastGeoJsonData.get(source) as { features?: unknown[] } | undefined;
    const effectiveRec = effective as { features?: unknown[] } | undefined;
    const diffEligible = !!Array.isArray(prevData?.features)
      && !!Array.isArray(effectiveRec?.features)
      && (prevData?.features.length ?? 0) <= SOURCE_DIFF_MAX_FEATURES
      && (effectiveRec?.features.length ?? 0) <= SOURCE_DIFF_MAX_FEATURES;
    if (diffEligible) {
      const applied = applySourcePatch(
        source as unknown as GeoJsonSourcePatchTarget,
        prevData as unknown as DiffFeatureCollection,
        effectiveRec as unknown as DiffFeatureCollection,
      );
      if (applied.op === 'unchanged') {
        _lastGeoJsonData.set(source, effective); // 引用升级为最新，内容不变
        _rawDataBySource.set(source, data);
        return;
      }
      // updateData：增量已应用；setData：applySourcePatch 内部已整包写入
      // —— 两条路径都只需同步记账后返回（review P3：不得二次 setData）。
      if (applied.op === 'updateData' || applied.op === 'setData') {
        _lastGeoJsonData.set(source, effective);
        _rawDataBySource.set(source, data);
        _registeredGeoJsonSourceIds.add(id);
        recordCustomOverlaySource(id, { kind: 'geojson', data });
        return;
      }
    }
    _lastGeoJsonData.set(source, effective);
    source.setData(effective as GeoJsonSourceData);
    _rawDataBySource.set(source, data);
    _registeredGeoJsonSourceIds.add(id);
    // v2(review R4-P1-2)：更新路径同步刷新挂载账本 —— 只记首挂数据会让
    // style 重载把覆盖层回退到最初的 GeoJSON。
    recordCustomOverlaySource(id, { kind: 'geojson', data });
  } else {
    // v1.6（方向 5）：表达计划的簇窗需要源级聚合 —— 创建期一次带上
    // cluster 配置（MapLibre 不支持对既有 source 原地改 cluster 选项）。
    // 与 setData 无交互：后续数据更新走上方 source.setData 路径，聚合
    // 配置随 source 存续。
    map.addSource(id, {
      type: 'geojson',
      // FeatureCollectionLike 的 geometry 是宽松 unknown，无法静态证明满足
      // maplibre 的严格 GeoJSON 树 —— 运行时就是调用方传入的同一对象。
      data: effective as GeoJsonSourceData,
      ...(options?.cluster
        ? {
            cluster: true,
            clusterRadius: options.cluster.radius ?? 60,
            clusterMaxZoom: options.cluster.maxZoom ?? 14,
          }
        : {}),
    });
    // 新 source 也记录引用，便于后续比较
    const newSource = map.getSource(id);
    if (newSource) {
      _lastGeoJsonData.set(newSource, effective);
      _rawDataBySource.set(newSource, data);
      _registeredGeoJsonSourceIds.add(id);
      if (options?.viewport) {
        _filteredBySource.set(newSource, { data: effective, viewport: [...options.viewport], input: data });
      }
    }
    // v2(#1078 FE1)：记录 raw data（重挂不走 viewport 裁剪 —— 首挂语义）。
    recordCustomOverlaySource(id, { kind: 'geojson', data });
  }
}

/**
 * Re-filter every registered inline GeoJSON source against the current
 * viewport bounds and setData the trimmed result. Sources added with a
 * viewport (large inline FeatureCollections) are re-filtered from their
 * ORIGINAL data; small sources and tile/url sources are skipped (no raw data
 * registered — and small collections pass through unchanged anyway).
 *
 * Direct Set lookup avoids cloning the entire MapLibre stylesheet on every
 * camera move frame.
 */
export function refreshGeoJsonSourcesByViewport(map: Map, viewport: ViewportBBox) {
  if (!map) return;
  // W7：新一代 token 使在途旧回调失效 —— 连续平移/缩放时排队中的过时
  // 视口应用被取消（最后稳定视口的 refresh 是唯一落地的写）。token 按
  // map 记账：别图 refresh 不作废本图排队中的 apply。
  const generation = (_viewportRefreshGeneration.get(map) ?? 0) + 1;
  _viewportRefreshGeneration.set(map, generation);
  const current = () => _viewportRefreshGeneration.get(map) ?? 0;
  const apply = () => {
    if (generation !== current()) return; // stale → cancelled
    // R1-m13：idle 回调推迟 ≤200ms 执行 —— 地图可能已卸载/样式已重建，
    // 全体访问有界包裹（与 boundedVisibilityRepair 同款防御口径）。
    try {
      _registeredGeoJsonSourceIds.forEach((id) => {
        if (generation !== current()) return; // 中途失效同样取消
        if (isMvtSourceId(id)) return; // #668: double-crop guard
        const source = map.getSource?.(id) as GeoJSONSource;
        if (!source) return;
        // 记账只发生在 GeoJSON source 上 —— 恢复 FC 形状安全。
        const raw = _rawDataBySource.get(source) as ViewportFilterableFC | undefined;
        if (raw === undefined) return; // tile/url source — nothing to trim
        // extreme-scale v2（M6）：raw ≥ 20k 的 source 视口重算 off-main-thread
        // （worker 不可用/超时/失败时模块内透明回退）。resolve null = 通道
        // 失败 → 本地同步兜底（与 master 行为等价，绝不丢裁剪）；stale 守卫
        // 沿用同代 token；小集合保持既有同步路径逐字节不变。
        const rawCount = raw.features?.length ?? 0;
        if (rawCount >= VIEWPORT_WORKER_MIN_FEATURES) {
          void computeFilterThinAsync(
            raw as Parameters<typeof computeFilterThinAsync>[0],
            viewport,
            VIEWPORT_RENDER_BUDGET,
          ).then((trimmed) => {
            if (generation !== current() || map.getSource(id) !== source) return; // stale source or viewport
            const effective = trimmed ?? _filterForViewport(source, raw, viewport); // 同步兜底
            if (_lastGeoJsonData.get(source) !== effective) {
              _lastGeoJsonData.set(source, effective);
              source.setData(effective as GeoJsonSourceData);
            }
          }).catch((error) => devOnly.warn('[viewport-filter] failed', error));
          return;
        }
        const effective = _filterForViewport(source, raw, viewport);
        if (_lastGeoJsonData.get(source) !== effective) {
          _lastGeoJsonData.set(source, effective);
          source.setData(effective as GeoJsonSourceData);
        }
      });
    } catch (err) {
      devOnly.warn('[renderer] viewport refresh apply failed (map disposed?):', err);
    }
  };
  // idle 回调（不可用环境回退 16ms timeout）：重计算不阻塞交互帧。
  const ric = (globalThis as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback;
  if (typeof ric === 'function') {
    ric(apply, { timeout: 200 });
  } else {
    setTimeout(apply, 16);
  }
}

export function unregisterGeoJsonSource(id: string) {
  _registeredGeoJsonSourceIds.delete(id);
  unregisterCustomOverlay(id);
}

/**
 * #462: per-map layer-id ORDER registry. MapLibre has no public cheap
 * layer-order accessor — `map.getStyle()` deep-clones every layer (paint/layout
 * expressions included), which is multi-millisecond at 50+ sublayers. Hot paths
 * (per-reconcile z-order sync, per-command layer matching) only need the id
 * sequence, so we maintain it ourselves:
 *
 *  - `getStyleLayerIds(map)` seeds from ONE cold getStyle() the first time a
 *    map is seen, then serves the registry (no cloning).
 *  - Every mutation site we own calls noteStyleLayerAdded/Removed alongside
 *    its maplibre add/remove (renderer helpers, MapSpecRuntime, annotation +
 *    selection stacks, layer commands). `clearStyleLayerIds` is called on a
 *    base-style swap (setStyle drops everything without passing through any
 *    removal site — MapSpecRuntime.invalidateStyle).
 *  - Consumers must tolerate stale ids defensively (guard with map.getLayer /
 *    try-catch), mirroring what they already do for ids the style may have
 *    dropped mid-flight.
 */
const _styleLayerIdOrder = new WeakMap<object, string[]>();

/** Record a layer id as added (appended to the top of the z-order). */
export function noteStyleLayerAdded(map: object | null | undefined, id: string): void {
  if (!map) return;
  const ids = _styleLayerIdOrder.get(map);
  if (ids) {
    if (!ids.includes(id)) ids.push(id);
    return;
  }
  // Map not seeded yet: leave the cold seed to getStyleLayerIds — appending to
  // an unknown baseline could reorder unknown layers.
}

/** Record a layer id as removed from the style. */
export function noteStyleLayerRemoved(map: object | null | undefined, id: string): void {
  if (!map) return;
  const ids = _styleLayerIdOrder.get(map);
  if (!ids) return;
  const i = ids.indexOf(id);
  if (i >= 0) ids.splice(i, 1);
}

/** Record a layer id as moved to the top (anchorless moveLayer). */
export function noteStyleLayerMovedToTop(map: object | null | undefined, id: string): void {
  if (!map) return;
  const ids = _styleLayerIdOrder.get(map);
  if (!ids) return;
  const i = ids.indexOf(id);
  if (i >= 0) {
    ids.splice(i, 1);
    ids.push(id);
  }
}

/**
 * AC-06 P5: record an anchored moveLayer(id, beforeId) — id is spliced to sit
 * directly BELOW beforeId in the registry (bottom→top order). beforeId=null
 * degenerates to noteStyleLayerMovedToTop.
 */
export function noteStyleLayerMovedBelow(
  map: object | null | undefined,
  id: string,
  beforeId: string | null,
): void {
  if (!map || beforeId === null) {
    noteStyleLayerMovedToTop(map, id);
    return;
  }
  const ids = _styleLayerIdOrder.get(map);
  if (!ids) return;
  const from = ids.indexOf(id);
  if (from < 0) return;
  const to = ids.indexOf(beforeId);
  if (to < 0) return; // beforeId not tracked — leave registry untouched (defensive)
  ids.splice(from, 1);
  ids.splice(ids.indexOf(beforeId), 0, id);
}

/** Drop the registry for a map whose style was wholesale replaced (setStyle). */
export function clearStyleLayerIds(map: object | null | undefined): void {
  if (!map) return;
  _styleLayerIdOrder.delete(map);
}

/**
 * The style's layer ids in z-order (bottom → top). Registry-backed; the first
 * call for a map pays ONE cold getStyle() clone to seed, everything after is
 * maintained by the note* hooks. Returns an empty list for maps without a
 * style accessor.
 */
export function getStyleLayerIds(map: Map | null | undefined): string[] {
  if (!map) return [];
  let ids = _styleLayerIdOrder.get(map);
  if (!ids) {
    ids = (map.getStyle?.()?.layers ?? []).map((l) => l.id);
    _styleLayerIdOrder.set(map, ids);
  }
  return ids;
}

/**
 * FE-P3-5: drop ALL registry entries (base-style reload wipes every source
 * without passing through removeSourceSafe). Reconcile re-registers the
 * sources it re-adds.
 */
export function unregisterAllGeoJsonSources() {
  _registeredGeoJsonSourceIds.clear();
}

export interface VectorLayerOptions {
  id: string;
  source: string;
  type: 'circle' | 'line' | 'fill' | 'raster';
  paint?: Record<string, unknown>;
  layout?: Record<string, unknown>;
  minzoom?: number;
  maxzoom?: number;
  filter?: unknown[];
}

/**
 * Adds a vector layer (circle, line, or fill) to the map.
 * Removes existing layer with the same ID if it exists.
 */
export function addVectorLayer(map: Map, options: VectorLayerOptions, beforeId?: string) {
  if (map.getLayer(options.id)) {
    map.removeLayer(options.id);
    noteStyleLayerRemoved(map, options.id);
  }

  map.addLayer({
    id: options.id,
    type: options.type,
    source: options.source,
    paint: options.paint || {},
    layout: options.layout || {},
    ...(options.minzoom !== undefined && { minzoom: options.minzoom }),
    ...(options.maxzoom !== undefined && { maxzoom: options.maxzoom }),
    ...(options.filter && { filter: options.filter }),
  } as any, beforeId);
  noteStyleLayerAdded(map, options.id);
  recordCustomOverlayLayer({
    id: options.id,
    type: options.type,
    source: options.source,
    paint: options.paint ? { ...options.paint } : undefined,
    layout: options.layout ? { ...options.layout } : undefined,
    filter: options.filter,
  });
}

/**
 * Adds a thematic layer (choropleth or lisa) to the map using data-driven styling.
 */
export function addThematicLayer(
  map: Map,
  id: string,
  data: GeoJSONFeatureCollection,
  styleDef: ThematicStyleDef,
  beforeId?: string,
) {
  const geomType = styleDef.geometry_type || 'Polygon';
  const layerType = geomType === 'Point' ? 'circle' : 'fill';

  // MapLibre 数据驱动 paint 值：字符串（常量色）或表达式数组（step/match）。
  let colorExpression: string | unknown[];

  if (styleDef.type === 'choropleth') {
    const breaks = styleDef.breaks || [];
    const colors = styleDef.colors || [];

    // Default fallback if colors is empty, though backend should provide it
    if (breaks.length > 0 && colors.length > 0) {
      const step: unknown[] = ['step', ['get', styleDef.field]];
      step.push(colors[0]); // Base color for values < first break

      // Step expression alternates: base_color, break1, color1, break2, color2...
      for (let i = 0; i < breaks.length; i++) {
        step.push(breaks[i]);
        step.push(colors[Math.min(i + 1, colors.length - 1)]);
      }
      colorExpression = step;
    } else {
      colorExpression = colors[0] || '#ccc';
    }
  } else if (styleDef.type === 'lisa' || styleDef.type === 'categorical') {
    const raw = styleDef.categories || [];
    const entries = Array.isArray(raw)
      ? raw.map((category: { key: string | number; color: string }) => [String(category.key), category.color])
      : Object.entries(raw);
    const colorsByKey = new globalThis.Map(entries.map(([key, color]) => [key, color]));
    if (colorsByKey.size === 0) {
      colorExpression = '#cccccc';
    } else {
      const match: unknown[] = ['match', ['to-string', ['get', styleDef.field]]];
      for (const [key, color] of colorsByKey) match.push(key, color);
      match.push('#cccccc');
      colorExpression = match;
    }
  } else {
    colorExpression = '#cccccc';
  }

  const paint: Record<string, unknown> = {};
  // AC-06：要素数符号律 —— 数量未知时 opacityForCount/circleRadiusExpression
  // 回落到出厂锚点（0.8/6），行为与旧常量一致。
  const featureCount = Array.isArray(data?.features) ? data.features.length : undefined;
  recordSymbolLawEvidence('law-applied', { keys: ['fill/circle opacity', 'circle radius'], featureCount }, id);
  const opacity = opacityForCount({ featureCount });
  if (layerType === 'fill') {
    paint['fill-color'] = colorExpression;
    paint['fill-opacity'] = opacity;
  } else {
    paint['circle-color'] = colorExpression;
    paint['circle-opacity'] = opacity;
    paint['circle-radius'] = circleRadiusExpression({ featureCount });
  }

  addVectorLayer(map, {
    id,
    type: layerType,
    source: id,
    paint
  }, beforeId);
}

/**
 * 停靠点位置是按 MapLibre 累积 shader 的实际密度域标定的：
 * val = weight × intensity × 0.39894 × exp(-4.5·d²)（高斯核，四边形铺 3σ），
 * 即 weight=1、intensity=1 的单个孤立点中心密度峰值只有 ≈0.4。
 * 旧停靠点 (0.2/0.4/…/1.0) 匀铺会让稀疏区整片停在首段蓝色（用户实测
 * "没有颜色分级"）；现在把中间色压到 0.12-0.45 段——单点中心落在绿段、
 * 3-5 点重叠到黄/橙、密集核 5+ 点冲到红段，任何缩放下都有多级渐变。
 * 位置表 [0, 0.12, 0.25, 0.45, 0.65, 0.85, 1] 与后端
 * app/tools/spatial.py _NATIVE_HEATMAP_COLORS（图例色）保持同源。
 */
const HEATMAP_STOP_POSITIONS = [0, 0.12, 0.25, 0.45, 0.65, 0.85, 1];

const HEATMAP_PALETTES = {
  classic: [
    'rgba(38,110,182,0)',
    'rgb(66,140,210)',
    'rgb(61,188,232)',
    'rgb(96,214,120)',
    'rgb(250,224,50)',
    'rgb(250,140,40)',
    'rgb(235,40,40)'
  ],
  magma: [
    'rgba(0,0,4,0)',
    'rgb(52,16,88)',
    'rgb(112,32,122)',
    'rgb(182,54,121)',
    'rgb(244,109,67)',
    'rgb(252,193,120)',
    'rgb(255,255,217)'
  ],
  viridis: [
    'rgba(68,1,84,0)',
    'rgb(72,40,120)',
    'rgb(59,92,157)',
    'rgb(35,148,139)',
    'rgb(122,203,98)',
    'rgb(253,213,60)',
    'rgb(255,255,220)'
  ],
  thermal: [
    'rgba(0,40,255,0)',
    'rgb(0,102,255)',
    'rgb(0,214,255)',
    'rgb(80,240,120)',
    'rgb(255,230,0)',
    'rgb(255,120,0)',
    'rgb(235,20,20)'
  ],
  blues: [
    'rgba(4,24,51,0)',
    'rgb(247,251,255)',
    'rgb(158,202,225)',
    'rgb(66,146,198)',
    'rgb(8,104,172)',
    'rgb(8,64,129)',
    'rgb(4,24,51)'
  ]
};

/** 命名调色板 → interpolate 停靠点序列 [pos, color, pos, color, ...]；未知键回落 classic。 */
function heatmapPaletteStops(palette: string | string[] | undefined): (number | string)[] {
  if (Array.isArray(palette)) {
    const colors = palette.length >= 2 ? palette : palette.length === 1 ? [palette[0], palette[0]] : HEATMAP_PALETTES.classic;
    return colors.flatMap((color, i, arr) => [
      arr.length > 1 ? i / (arr.length - 1) : 0,
      color,
    ]);
  }
  const colors = HEATMAP_PALETTES[palette as keyof typeof HEATMAP_PALETTES] ?? HEATMAP_PALETTES.classic;
  return HEATMAP_STOP_POSITIONS.flatMap((pos, i) => [pos, colors[i]]);
}

export interface HeatmapOptions {
  id: string;
  source: string;
  /** 命名键（classic/magma/viridis/thermal/blues，未知名回落 classic）或颜色数组。 */
  palette?: string | string[];
  /** 显式视觉热力半径（MapLibre 屏幕像素）—— 契约字段，直接 clamp [4,80]。 */
  radiusPx?: number;
  /** legacy 米制半径：经归一化规则消化（4-60 历史窗口直通 px，否则默认 30px）。 */
  radius?: number;
  /** MapLibre heatmap-weight：常量数或数据驱动表达式数组。 */
  weight?: number | unknown[];
  intensity?: number;
  opacity?: number;
  /** 要素数（已知时热力半径/密度自适应生效；未知回落出厂锚点）。 */
  featureCount?: number;
}

/**
 * 热力半径归一化（后端 app/lib/cartography/heatmap_contract.py 的前端镜像）：
 * 显式 radius_px 优先；legacy radius（米）在 4-60 历史窗口内延续像素直通，
 * 超窗回落默认 30px —— 米值绝不再被当作像素消费。
 */
export function resolveHeatmapRadiusPx(options: HeatmapOptions): number {
  // JSON null 不是显式数值：Number(null)===0 会把契约字段静默变成最小半径。
  const explicit = options.radiusPx == null ? Number.NaN : Number(options.radiusPx);
  if (Number.isFinite(explicit)) {
    return Math.max(4, Math.min(80, Math.floor(explicit)));
  }
  const legacy = Number(options.radius);
  if (Number.isFinite(legacy) && legacy >= 4 && legacy <= 60) {
    return Math.max(4, Math.min(80, Math.floor(legacy)));
  }
  return 30;
}

/**
 * Adds a native MapLibre heatmap layer.
 */
export function addNativeHeatmap(map: Map, options: HeatmapOptions) {
  if (map.getLayer(options.id)) {
    map.removeLayer(options.id);
    noteStyleLayerRemoved(map, options.id);
  }

  const palette = heatmapPaletteStops(options.palette);

  const radiusPx = resolveHeatmapRadiusPx(options);

  // 显式 intensity 原样透传；缺省时随 zoom 增益：高斯核在放大、点距拉开后
  // 重叠贡献变少，不补偿的话放大后整图退回低密度冷色（MapLibre 官方示例
  // 同样用 zoom-interpolate intensity 1→3）。
  const intensity = options.intensity ?? [
    'interpolate', ['linear'], ['zoom'],
    4, 0.8,
    10, 1.3,
    14, 2.2,
  ];

  const paint = {
    'heatmap-weight': options.weight ?? 1,
    'heatmap-intensity': intensity,
    'heatmap-color': [
      'interpolate',
      ['linear'],
      ['heatmap-density'],
      ...palette
    ],
    // AC-06：半径随 zoom 平滑展开、随密度收缩（旧实现是常量 px —— 放大后
    // 热团不展开）。契约锚点仍由 resolveHeatmapRadiusPx 归一（显式意图优先）。
    'heatmap-radius': heatmapRadiusExpression({
      baseRadiusPx: radiusPx,
      featureCount: options.featureCount,
    }),
    'heatmap-opacity': options.opacity ?? 1
  };
  recordSymbolLawEvidence('law-applied', { keys: ['heatmap-radius'], featureCount: options.featureCount }, options.id);

  map.addLayer({
    id: options.id,
    type: 'heatmap',
    source: options.source,
    paint: paint as any
  });
  noteStyleLayerAdded(map, options.id);
  // v3(Phase B)：native heatmap 的 layer 定义入运行时账本 —— 此前只有
  // source（经 addGeoJsonSource 缝）被记账，layer 缺失使 basemap 切换后
  // source 重挂而图层永久消失。custom- 前缀 guard 在账本入口。
  recordCustomOverlayLayer({
    id: options.id,
    type: 'heatmap',
    source: options.source,
    paint: paint as Record<string, unknown>,
  });
}

/**
 * Safely removes a layer stack and its corresponding source(s) and image texture(s).
 * Ensures all dependent layers are detached before sources are removed.
 * If prefix is true, removes all layers and sources matching or starting with the id.
 *
 * Returns `false` when any removal call threw (round-2 FIX-B: callers use this
 * to distinguish a real removal failure from a no-op, instead of the old silent
 * swallow). Layers/sources that are already gone are skipped, not counted as
 * failures — MapLibre throws on removeLayer/removeSource of a missing id.
 */
export function removeLayerStack(map: Map, id: string, prefix: boolean = false): boolean {
  // 地图已卸载时 getStyle 会抛（disposed 防御与 remove 调用同口径）—— 返回
  // ok=false，不让异常穿透。
  let style: ReturnType<typeof map.getStyle>;
  try {
    style = map.getStyle();
  } catch {
    return false;
  }
  const targetLayerIds = new Set<string>();
  const targetSourceIds = new Set<string>();

  if (prefix) {
    style?.layers?.forEach((l) => {
      if (l.id === id || l.id.startsWith(id + '__') || ('source' in l && typeof l.source === 'string' && l.source === id)) {
        targetLayerIds.add(l.id);
      }
    });
    if (style?.sources) {
      Object.keys(style.sources).forEach((sid) => {
        if (sid === id || sid.startsWith(id + '__')) {
          targetSourceIds.add(sid);
        }
      });
    }
    // Also include id directly in case style index doesn't list it
    targetLayerIds.add(id);
    targetSourceIds.add(id);
  } else {
    // Single layer/source mode: include id if present on map or style
    if (map.getLayer?.(id) || style?.layers?.some((l) => l.id === id)) {
      targetLayerIds.add(id);
    }
    if (map.getSource?.(id) || (style?.sources && id in style.sources)) {
      targetSourceIds.add(id);
    }
  }

  // Collect any layers referencing any of the target sources to ensure proper detachment
  style?.layers?.forEach((l) => {
    // background 图层在 LayerSpecification 联合里没有 source 键。
    const lSource = 'source' in l ? l.source : undefined;
    if (lSource && targetSourceIds.has(lSource)) {
      targetLayerIds.add(l.id);
    }
  });

  // A layer/source is "present" when the live map reports it OR the style index
  // lists it (they can disagree mid style swap). MapLibre throws on
  // removeLayer/removeSource of a missing id, so never attempt removals for ids
  // that are not known to exist — that also keeps `ok` meaningful (only real
  // removal failures flip it, never no-op attempts).
  const styleLayerIds = new Set((style?.layers ?? []).map((l) => l.id));
  const styleSourceIds = new Set(Object.keys(style?.sources ?? {}));

  // 1. Remove all dependent layers first to detach from sources
  let ok = true;
  targetLayerIds.forEach((lid) => {
    if (!map.getLayer?.(lid) && !styleLayerIds.has(lid)) return; // already gone
    try { map.removeLayer(lid); } catch { ok = false; }
    noteStyleLayerRemoved(map, lid);
  });

  // 2. Remove target sources and cleanup any registered image textures
  targetSourceIds.forEach((sid) => {
    _registeredGeoJsonSourceIds.delete(sid);
    if (!map.getSource?.(sid) && !styleSourceIds.has(sid)) return;
    try { map.removeSource(sid); } catch { ok = false; }
    if (typeof map.hasImage === 'function' && map.hasImage(sid)) {
      try { map.removeImage(sid); } catch { ok = false; }
    }
  });
  return ok;
}

export interface StyleUpdateOptions {
  visibility?: 'visible' | 'none';
  opacity?: number;
  /** #557 断点 5：模板 fillOpacity 直达 fill-opacity paint（此前被丢弃）。 */
  fillOpacity?: number;
  color?: string;
  strokeColor?: string;
  strokeWidth?: number;
  pointSize?: number;
  dashArray?: string;
  fill?: boolean;
  /** #557 断点 3：categorical 符号化 —— colorMap 生成 match 表达式。 */
  categorical?: {
    field: string;
    colorMap: Record<string, string>;
    fillOpacity?: number;
    strokeWidth?: number;
  };
  /** 目标渲染类型（fill / line / circle）：与层现类型不同时先按 retypeLayer 重建。 */
  renderType?: string;
}

const VECTOR_RENDER_TYPES: ReadonlySet<string> = new Set(['fill', 'line', 'circle']);

/**
 * 改变矢量图层的渲染类型（面层关闭填充改画边界等）。MapLibre 没有
 * setLayerType：按同 id / source / filter / layout 在原位置重建该层并带上
 * 新类型的初始 paint，source 与数据不动。层不存在、类型不受支持或类型未变
 * → false（调用方照常走 updateLayerStyle）。
 */
export function retypeLayer(map: Map, id: string, renderType: string, style: StyleUpdateOptions): boolean {
  const existing = map.getLayer(id) as { type?: string } | undefined;
  if (!existing || !VECTOR_RENDER_TYPES.has(renderType) || existing.type === renderType) return false;
  const layers = (map.getStyle()?.layers ?? []) as Array<Record<string, any>>;
  const index = layers.findIndex((l) => l.id === id);
  if (index < 0) return false;
  const def = layers[index];
  const beforeId = layers[index + 1]?.id;
  const color = style.strokeColor ?? style.color;
  const width = style.strokeWidth;
  const radius = style.pointSize;
  const paint: Record<string, unknown> = {};
  if (renderType === 'line') {
    if (color !== undefined) paint['line-color'] = color;
    if (width !== undefined) paint['line-width'] = width;
  } else if (renderType === 'circle') {
    if (color !== undefined) paint['circle-color'] = color;
    if (radius !== undefined) paint['circle-radius'] = radius;
  } else if (color !== undefined) {
    paint['fill-color'] = color;
  }
  map.removeLayer(id);
  noteStyleLayerRemoved(map, id);
  map.addLayer({
    id,
    type: renderType,
    source: def.source,
    ...(def['source-layer'] !== undefined && { 'source-layer': def['source-layer'] }),
    ...(def.filter !== undefined && { filter: def.filter }),
    layout: def.layout ?? {},
    ...(def.minzoom !== undefined && { minzoom: def.minzoom }),
    ...(def.maxzoom !== undefined && { maxzoom: def.maxzoom }),
    paint,
  } as any, beforeId);
  noteStyleLayerAdded(map, id);
  return true;
}

/**
 * Updates a layer's style properties.
 * Supports visibility, opacity, fillOpacity, color, strokeColor, strokeWidth,
 * pointSize, dashArray, fill, and categorical match-expression paints.
 */
export function updateLayerStyle(map: Map, id: string, style: StyleUpdateOptions) {
  if (!map.getLayer(id)) return;

  if (style.visibility) {
    map.setLayoutProperty(id, 'visibility', style.visibility);
    // ADR-0081：可见性变更同步统一账本 —— style reload 的定义重放恢复
    // 隐藏态，不再把命令层复活为可见。
    recordCustomOverlayVisibility(id, style.visibility !== 'none');
  }

  const layer = map.getLayer(id);
  if (!layer) return;

  // #557 断点 5：fillOpacity 单独键 → fill-opacity（fill 图层）。
  if (style.fillOpacity !== undefined && layer.type === 'fill') {
    map.setPaintProperty(id, 'fill-opacity', style.fillOpacity);
  }

  // #557 断点 3：categorical 分支 —— ['match', ['get', field], v1, c1, …, fallback]。
  if (style.categorical) {
    const { field, colorMap, fillOpacity: catFillOpacity } = style.categorical;
    if (field && colorMap) {
      const match: unknown[] = ['match', ['get', field]];
      for (const [key, color] of Object.entries(colorMap)) {
        match.push(key, color);
      }
      match.push('#cccccc');
      const colorProp =
        layer.type === 'fill' ? 'fill-color'
        : layer.type === 'circle' ? 'circle-color'
        : layer.type === 'line' ? 'line-color'
        : null;
      if (colorProp) {
        map.setPaintProperty(id, colorProp, match as never);
      }
    }
    if (catFillOpacity !== undefined && layer.type === 'fill') {
      map.setPaintProperty(id, 'fill-opacity', catFillOpacity);
    }
  }

  if (style.opacity !== undefined && style.opacity !== null && Number.isFinite(Number(style.opacity))) {
    let opacityProp = '';
    switch (layer.type) {
      case 'fill': opacityProp = 'fill-opacity'; break;
      case 'line': opacityProp = 'line-opacity'; break;
      case 'circle': opacityProp = 'circle-opacity'; break;
      case 'heatmap': opacityProp = 'heatmap-opacity'; break;
      case 'raster': opacityProp = 'raster-opacity'; break;
      case 'symbol': opacityProp = 'icon-opacity'; break;
    }
    if (opacityProp) {
      map.setPaintProperty(id, opacityProp as any, Number(style.opacity));
    }
  }

  if (style.color) {
    let colorProp = '';
    switch (layer.type) {
      case 'fill': colorProp = 'fill-color'; break;
      case 'line': colorProp = 'line-color'; break;
      case 'circle': colorProp = 'circle-color'; break;
    }
    if (colorProp) {
      map.setPaintProperty(id, colorProp as any, style.color);
    }
  }

  if (style.strokeColor) {
    if (layer.type === 'fill') {
      map.setPaintProperty(id, 'fill-outline-color', style.strokeColor);
    } else if (layer.type === 'circle') {
      map.setPaintProperty(id, 'circle-stroke-color', style.strokeColor);
    } else if (layer.type === 'line') {
      map.setPaintProperty(id, 'line-color', style.strokeColor);
    }
  }

  if (style.strokeWidth !== undefined) {
    if (layer.type === 'line') {
      map.setPaintProperty(id, 'line-width', style.strokeWidth);
    } else if (layer.type === 'circle') {
      map.setPaintProperty(id, 'circle-stroke-width', style.strokeWidth);
    }
  }

  if (style.pointSize !== undefined && layer.type === 'circle') {
    map.setPaintProperty(id, 'circle-radius', style.pointSize);
  }

  if (style.dashArray && layer.type === 'line') {
    // MapLibre line-dasharray 接受任意长度的 number 数组（odd-length 会被
    // 自动重复），所以类型用 number[] 而非 tuple —— 之前 tuple 阻止了
    // dashdot 的 4 段 pattern，导致 TS2322 + Docker 构建失败。
    const patterns: Record<string, number[]> = {
      dashed: [4, 2],
      dotted: [1, 2],
      dashdot: [4, 2, 1, 2],
    };
    const pattern = patterns[style.dashArray];
    if (pattern) {
      map.setPaintProperty(id, 'line-dasharray', pattern);
    }
  }
}

/**
 * Sets a filter on a specific layer.
 * filterExp should be a MapLibre filter expression.
 */
export function setLayerFilter(map: Map, layerId: string, filterExp: unknown[]) {
  if (map.getLayer(layerId)) {
    map.setFilter(layerId, filterExp as any);
  } else {
    throw new Error(`Layer '${layerId}' not found.`);
  }
}

// ─────────────────────────────────────────────────────────────
// M4 扩展：把 map-panel.tsx 内联的 MapLibre 调用收敛到 renderer
// ─────────────────────────────────────────────────────────────

/**
 * 添加（或忽略已存在的）瓦片栅格源。
 * 主要给底图/外部 tile 服务用，替代 map-panel 里手写的
 * `map.addSource({type:'raster', tiles:[url], tileSize:256})`。
 */
export function addRasterTileSource(map: Map, id: string, urls: string | string[], tileSize: number = 256) {
  if (map.getSource(id)) return;
  const tiles = Array.isArray(urls) ? urls : [urls];
  map.addSource(id, { type: 'raster', tiles, tileSize });
}

/**
 * Data Plane: MVT 矢量瓦片源。若同 id 已有非 vector 源（大图层从空
 * GeoJSON 升级为瓦片），先移除旧源及其依赖图层（reconcile 的 layer ops
 * 会按新 spec 重建）。
 */
export function addVectorTileSource(map: Map, id: string, tiles: string[], minzoom?: number, maxzoom?: number) {
  const existing = map.getSource(id);
  if (existing && existing.type === 'vector') return;
  if (existing) {
    const style = map.getStyle();
    for (const l of style?.layers ?? []) {
      // background 图层在 LayerSpecification 联合里没有 source 键。
      const lSource = 'source' in l ? l.source : undefined;
      if (lSource === id && map.getLayer(l.id)) {
        try { map.removeLayer(l.id); } catch { /* already gone */ }
        noteStyleLayerRemoved(map, l.id);
      }
    }
    try { map.removeSource(id); } catch { /* already gone */ }
  }
  // qa-rep5 致命修复：minzoom/maxzoom 缺席时必须省略键而非传 undefined ——
  // 显式 undefined 会覆写 VectorTileSource 构造默认（0/22），而 maplibre 默认
  // zoomLevelsToOverscale=4 使 SourceCache 计算 Math.max(undefined, …)=NaN，
  // coveringTiles 细分终止条件 it.zoom >= NaN 永假 → 4^n 无限下降同步爆堆。
  const spec: Record<string, unknown> = { type: 'vector', tiles };
  if (typeof minzoom === 'number' && Number.isFinite(minzoom)) spec.minzoom = minzoom;
  if (typeof maxzoom === 'number' && Number.isFinite(maxzoom)) spec.maxzoom = maxzoom;
  map.addSource(id, spec as any);
}

/**
 * 把一组前缀匹配的子图层一次性切换可见性。
 * 等价于：遍历 style.layers，凡 id.startsWith(prefix) 的就 setLayoutProperty。
 */
export function setLayerStackVisibility(map: Map, prefix: string, visible: boolean) {
  const value = visible ? 'visible' : 'none';
  // #462: id list from the maintained registry — no style deep-clone per toggle.
  for (const id of getStyleLayerIds(map)) {
    if (id.startsWith(prefix)) {
      try {
        map.setLayoutProperty(id, 'visibility', value);
        recordCustomOverlayVisibility(id, visible);
      } catch {
        /* layer 可能在迭代过程中被另一个 effect 移走，吃掉 */
      }
    }
  }
}

export interface ProcessLayerStyle {
  /** 主色 — 默认绿色 */
  color?: string;
  /** 多边形填充透明度 0~1，默认 0.08 */
  fillOpacity?: number;
}

/**
 * 添加"过程层"三件套（fill + dashed line + point），用来可视化中间步骤。
 * 每个 stepId 独立 source，前缀 `process-{stepId}-{fill|line|point}`。
 */
export function addProcessLayerStack(
  map: Map,
  stepId: string,
  geojson: GeoJSONFeatureCollection,
  style: ProcessLayerStyle = {},
) {
  const sourceId = `process-${stepId}`;
  const fillId = `process-${stepId}-fill`;
  const lineId = `process-${stepId}-line`;
  const pointId = `process-${stepId}-point`;
  // 以三层全在场为完成判据：addLayer 曾抛错（样式未就绪）时 source 已建、
  // 图层缺失，仅凭 getSource 早退会让重试永远跳过 → 过程层静默缺失。
  if (map.getSource(sourceId) && map.getLayer(fillId) && map.getLayer(lineId) && map.getLayer(pointId)) {
    return;
  }

  const color = style.color || '#16a34a';
  const fillOpacity = style.fillOpacity ?? 0.08;

  if (!map.getSource(sourceId)) {
    map.addSource(sourceId, { type: 'geojson', data: geojson as GeoJsonSourceData });
  }
  if (!map.getLayer(fillId)) {
    map.addLayer({
      id: fillId,
      type: 'fill',
      source: sourceId,
      paint: {
        'fill-color': color,
        'fill-opacity': fillOpacity,
        'fill-outline-color': 'rgba(22, 163, 74, 0.3)',
      },
    });
  }
  if (!map.getLayer(lineId)) {
    map.addLayer({
      id: lineId,
      type: 'line',
      source: sourceId,
      paint: {
        'line-color': color,
        'line-width': 1.5,
        'line-opacity': 0.4,
        'line-dasharray': [3, 3],
      },
    });
  }
  if (!map.getLayer(pointId)) {
    map.addLayer({
      id: pointId,
      type: 'circle',
      source: sourceId,
      filter: ['==', '$type', 'Point'],
      paint: {
        'circle-radius': 4,
        'circle-color': 'rgba(22, 163, 74, 0.3)',
        'circle-stroke-width': 1,
        'circle-stroke-color': color,
      },
    });
  }
  noteStyleLayerAdded(map, `process-${stepId}-fill`);
  noteStyleLayerAdded(map, `process-${stepId}-line`);
  noteStyleLayerAdded(map, `process-${stepId}-point`);
}

/**
 * 移除所有"孤儿"自定义图层及其 source 及 image texture：style 中以 prefix 开头 unsuccessfully matched knownIds 的。
 *
 * `extractBaseId` 把 layer.id 切回它所属的"逻辑层 id"（map-panel 用
 * `custom-{layerId}-{sub}` 形式，stripPrefix 后再去掉最后一段 `-sub`）。
 * 不传时默认 `id => id`。
 */
export function removeOrphanCustomLayers(
  map: Map,
  knownIds: Set<string>,
  prefix: string,
  extractBaseId: (idAfterPrefix: string) => string = (id) => id.includes('__') ? id.split('__')[0] : id.replace(/-(?:fill|line|point|label|clusters|cluster-count)$/, ''),
) {
  const style = map.getStyle();
  if (!style) return;

  const orphanSourceIds = new Set<string>();
  for (const sid of Object.keys(style.sources || {})) {
    if (sid.startsWith(prefix)) {
      const base = sid.slice(prefix.length);
      if (!knownIds.has(base)) {
        orphanSourceIds.add(sid);
      }
    }
  }

  // 先删 layer（layer 引用 source；先 source 后 layer 会报错）
  for (const l of style.layers || []) {
    // background 图层在 LayerSpecification 联合里没有 source 键。
    const lSource = 'source' in l ? l.source : undefined;
    if (l.id.startsWith(prefix)) {
      const base = extractBaseId(l.id.slice(prefix.length));
      if (!knownIds.has(base) || (lSource && orphanSourceIds.has(lSource))) {
        try { map.removeLayer(l.id); } catch { /* silent */ }
        noteStyleLayerRemoved(map, l.id);
      }
    } else if (lSource && orphanSourceIds.has(lSource)) {
      try { map.removeLayer(l.id); } catch { /* silent */ }
      noteStyleLayerRemoved(map, l.id);
    }
  }

  for (const sid of Array.from(orphanSourceIds)) {
    try { map.removeSource(sid); } catch { /* silent */ }
    if (map.hasImage?.(sid)) {
      try { map.removeImage(sid); } catch { /* silent */ }
    }
  }
}

export interface TerrainOptions {
  /** 等高线/DEM 瓦片 URL —— 缺省取治理画像 aws-terrarium-public（G3D01 D6） */
  url?: string;
  /**
   * DEM 高程编码（review P1-2）：'terrarium'（elev = R*256+G+B/256−32768）
   * 或 'mapbox'。默认随治理画像（terrarium）—— AWS elevation-tiles-prod 与
   * 本系统 terrain-tiles 端点都是 terrarium；此前缺省被 MapLibre 解释为
   * 'mapbox' → 0m 解码成 ~+829km 的伪地形。
   */
  encoding?: 'terrarium' | 'mapbox';
  /** 立体强度，>1 拔高，<1 压低 */
  exaggeration?: number;
  /** sourceId — 默认 'terrain-aws'。换源时记得传不同 id 否则会跟旧源冲突 */
  sourceId?: string;
  /** DEM 源最大 zoom（会话 DEM 端点按 LOD 提供 ≤14；外部源同样适用） */
  maxzoom?: number;
  /** DEM 源署名 —— 缺省取治理画像（导出面必须可见，数据诚信红线） */
  attribution?: string;
}

/**
 * 启用 3D 地形 —— 添加 raster-dem source 并调 setTerrain。
 * 幂等：source 已存在时直接复用，不重复 addSource。
 */
export function enable3DTerrain(map: Map, options: TerrainOptions = {}) {
  const sourceId = options.sourceId || 'terrain-aws';
  const usedFallbackUrl = !options.url;
  const url = options.url || ELEVATION_FALLBACK.url;
  const encoding = options.encoding
    || (ELEVATION_FALLBACK.encoding === 'mapbox' ? 'mapbox' : 'terrarium');
  if (!map.getSource(sourceId)) {
    map.addSource(sourceId, {
      type: 'raster-dem',
      tiles: [url],
      tileSize: 256,
      maxzoom: options.maxzoom ?? 14,
      encoding,
      // review R1 P2-1：仅当实际采用兜底 URL 时才携带兜底署名 —— 会话
      // DEM（用户上传/合成）套用 AWS/SRTM 署名是错误署名；调用方可用
      // options.attribution 提供源自身署名。
      attribution: usedFallbackUrl
        ? (options.attribution || ELEVATION_FALLBACK.attribution)
        : (options.attribution || ''),
    } as any);
  }
  map.setTerrain({ source: sourceId, exaggeration: options.exaggeration ?? 1.5 });
}

/** 关闭 3D 地形（保留 source 以便快速重启）。 */
export function disable3DTerrain(map: Map) {
  map.setTerrain(null);
}

/**
 * Z 顺序同步：按 orderedBaseIds 的顺序，把所有匹配前缀的子图层"按序 moveLayer"。
 *
 * MapLibre `moveLayer(id)` 无 beforeId 时把它移到栈顶。所以**反向迭代**
 * orderedBaseIds 即可让最后被 move 的（数组首）落在最顶。
 */
const SUBLAYER_RANK: Record<string, number> = {
  fill: 10,
  main: 15,
  raster: 20,
  extrusion: 25,
  heatgrid: 30,
  'native-heat': 35,
  line: 40,
  outline: 50,
  point: 60,
  // 簇圆与未聚类点同级；簇心计数必须在簇圆之上（此前两者同 rank，
  // 重排后 count 可能被 clusters 覆盖，QA Case 6 r3）。
  clusters: 60,
  label: 70,
  'cluster-count': 75,
};

/**
 * 已知子层 dash 后缀判别（H5/H5b/#2144：'-' 只在后缀属于子层词表时作
 * 分隔符 —— 否则 'custom-poi-2' / 'roads-major__line' 这类「名字里带
 * dash 的其他层」会被前缀族误收）。syncLayerZOrder 与
 * isCustomSchemeMatch 共用同一真相。
 */
export function isKnownSublayerSuffix(rest: string): boolean {
  return rest in SUBLAYER_RANK;
}

function sublayerRank(id: string): number {
  for (const [key, rank] of Object.entries(SUBLAYER_RANK)) {
    if (id.endsWith(`__${key}`) || id.endsWith(`-${key}`)) {
      return rank;
    }
  }
  return 50;
}

/**
 * Z 顺序同步：把所有匹配前缀的子图层按 orderedBaseIds 的顺序归位。
 *
 * AC-06 P5（最小移动集）：旧实现把每个子层无条件 moveLayer(id) 置顶
 * —— O(全部子层) 次 MapLibre 调用，即使顺序完全没变（#692 记账的
 * O(n·m) 热点）。新实现计算期望顺序与当前顺序的**最长递增子序列（LIS）**，
 * 已处于正确相对顺序的层原样保留，其余层按期望位置逐个锚定插入
 * —— moveLayer 调用次数 = |期望| − |LIS|，顺序不变时为 0。
 *
 * 期望栈序（顶→底）：orderedBaseIds 依序，每个 base 内部按子层 rank 降序
 * （与旧实现的最终栈序逐位等价 —— 语义不变，只是少了无谓移动）。
 */
export function syncLayerZOrder(map: Map, prefix: string, orderedBaseIds: string[]) {
  // #462: the id ORDER comes from the maintained registry — MapSpecRuntime
  // calls this after every layer-changing patch, and map.getStyle() would
  // deep-clone the whole style each time. Consumers guard with getLayer for
  // ids the style may have dropped since the last note.
  const layerIds = getStyleLayerIds(map);
  if (layerIds.length === 0) return;

  // 1) 期望顺序（顶→底）。liveIds 只保留当前在图上的层。
  const liveSet = new Set(layerIds);
  const desiredTopToBottom: string[] = [];
  for (const baseId of orderedBaseIds) {
    const fullPrefix = prefix ? `${prefix}${baseId}` : baseId;
    const sub = layerIds
      .filter((id) => {
        if (id === fullPrefix || id.startsWith(`${fullPrefix}__`)) return true;
        // H5b/#2144：'-' 只作**已知子层后缀**分隔（与 sublayerRank 同词表）
        // —— 否则 'roads' 族会把 'roads-major__line'（另一层 'roads-major'
        // 的子层）误收进来，期望序出现重复 id、锚定链错位。
        if (!id.startsWith(`${fullPrefix}-`)) return false;
        const rest = id.slice(fullPrefix.length + 1);
        return isKnownSublayerSuffix(rest);
      })
      .sort((a, b) => sublayerRank(b) - sublayerRank(a)); // rank 降序 = 顶在先
    desiredTopToBottom.push(...sub);
  }
  if (desiredTopToBottom.length === 0) return;

  // 2) 保留集：按期望顶→底序取当前位置（底→top 索引）。保留集合法 ⇔ 位置
  //    严格**递减**（期望越靠下的层当前索引越小）—— 取最长严格递减子序列。
  //    （renderer 以 `import type` 引入 MapLibre 的 Map —— 索引用普通对象。）
  const currentIndex: Record<string, number> = Object.create(null);
  layerIds.forEach((id, i) => {
    currentIndex[id] = i;
  });
  const positions = desiredTopToBottom.map((id) => currentIndex[id] ?? Number.MAX_SAFE_INTEGER);
  const keep = ldsMask(positions);

  // 3) 锚定插入：顶→底遍历，placed = 已归位的上一层。非保留层插到
  //    placed 之下（moveLayer(id, placed)）；首层无锚 → 置顶。
  let placed: string | null = null;
  for (let i = 0; i < desiredTopToBottom.length; i++) {
    const id = desiredTopToBottom[i];
    if (!liveSet.has(id) || !map.getLayer(id)) {
      continue; // registry 陈旧守卫（与旧实现一致：静默跳过）
    }
    if (keep[i]) {
      placed = id;
      continue;
    }
    const anchorValid = placed !== null && map.getLayer(placed);
    try {
      if (anchorValid) {
        map.moveLayer(id, placed as string);
      } else {
        map.moveLayer(id);
      }
      noteStyleLayerMovedBelow(map, id, anchorValid ? (placed as string) : null);
    } catch { /* silent */ }
    placed = id;
  }
}

/** 最长严格递减子序列的 0/1 掩码（O(n log n)；并列时取最早可保留者）。 */
function ldsMask(values: number[]): boolean[] {
  const n = values.length;
  const mask = new Array<boolean>(n).fill(false);
  if (n === 0) return mask;
  const tails: number[] = []; // tails[k] = 长度 k+1 的 LDS 末位最大值的下标
  const prev: number[] = new Array<number>(n).fill(-1);
  for (let i = 0; i < n; i++) {
    const v = values[i];
    // 在 tails 上二分：找第一个 values[tails[idx]] <= v 的位置（严格递减 ⇒
    // 追加到「末位仍大于 v」的最长链之后）。
    let lo = 0;
    let hi = tails.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (values[tails[mid]] > v) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0) prev[i] = tails[lo - 1];
    if (lo === tails.length) tails.push(i);
    else tails[lo] = i;
  }
  for (let i = tails.length > 0 ? tails[tails.length - 1] : -1; i >= 0; i = prev[i]) {
    mask[i] = true;
  }
  return mask;
}

/**
 * #461: z-band prefix of the imperative command overlays (`add_layer`,
 * `add_native_heatmap`, `create_thematic_map`, `add_heatmap_raster`,
 * `add_raster_layer` all mint `custom-*` ids — see layerCommands.ts /
 * heatmapCommands.ts).
 */
export const CUSTOM_OVERLAY_PREFIX = 'custom-';
// v2(Phase 5, #1078 FE1)：custom-* 挂载记账 —— setStyle 重载后重挂。
import {
  recordCustomOverlayLayer,
  recordCustomOverlaySource,
  recordCustomOverlayVisibility,
  unregisterCustomOverlay,
} from './custom-overlay-registry';

/**
 * #461 (sibling of #401): re-raise the imperative `custom-*` overlays above
 * the spec-derived layers after every layer-changing reconcile.
 *
 * syncLayerZOrder moves every MapSpec sublayer to the TOP of the stack on any
 * non-empty layer patch, burying the command-added overlays under
 * 0.3-opacity fills. #401 fixed that class of bug for the annotation stack
 * only — the custom band had no post-reconcile restoration. Because
 * useMapBridge dispatches imperative commands BEFORE the same step_result's
 * store layer mount, a command emitted alongside an auto-mount is buried by
 * that very reconcile; nothing ever lifted it again.
 *
 * Call after a reconcile settles (alongside the highlight/annotation raises).
 * Iteration in style order preserves the overlays' relative z among
 * themselves; moveLayer is guarded + wrapped so a layer that vanished
 * mid-reconcile is skipped silently.
 */
export function raiseCustomOverlayLayers(map: Map): void {
  // #462: id list from the maintained registry (runs after every reconcile —
  // no style deep-clone on the hot path). Snapshot before mutating: moveLayer
  // reorders the sequence being scanned.
  const customIds = getStyleLayerIds(map).filter((id) =>
    id.startsWith(CUSTOM_OVERLAY_PREFIX),
  );
  for (const id of customIds) {
    if (!map.getLayer(id)) continue;
    try {
      map.moveLayer(id);
      noteStyleLayerMovedToTop(map, id);
    } catch { /* silent */ }
  }
}

/**
 * 「仅标注覆盖层」置顶（视觉闭环 QA Case 2）。
 *
 * live-spec 把覆盖层排在合成 spec 的最末，但 Agent 挂载路径下几何由 HUD
 * 挂载行渲染，挂载行落在覆盖层之上：注记被半透明专题面和不透明的原始
 * 点层盖住 —— 文字发灰、被点压住。与 raiseCustomOverlayLayers 同一治理位：
 * 每次 reconcile 落定后先恢复到全部 spec / 挂载几何之上，再由调用方抬
 * 临时 UX 栈。按 style 序迭代保持覆盖层内部的相对 z（与 custom 带同法）。
 */
export function raiseLabelOverlayLayers(map: Map): void {
  const suffix = `${LABEL_OVERLAY_SUFFIX}-label`;
  const ids = getStyleLayerIds(map).filter((id) => id.includes(suffix));
  for (const id of ids) {
    if (!map.getLayer(id)) continue;
    try {
      map.moveLayer(id);
      noteStyleLayerMovedToTop(map, id);
    } catch { /* silent */ }
  }
}

// ── G3D02 v1.7：三维场景资产缝（scene3d 内核的 renderer 门面）──────────
// 语义同 enable3DTerrain 的命令式缝：map-panel 在 reconcile settle 后与
// scene 变更效应处调用；幂等差分（id + source revision 键控）。
// G3DV2-B M4：context lost/restored 与预算用量观察面。
export {
  syncSceneAssets,
  disposeSceneAssets,
  describeScene3dAssets,
  pickScene3d,
  scene3dContextLost,
  scene3dContextRestored,
  scene3dBudgetUsage,
  scene3dSetAssetPresentation,
  scene3dApplyLightingPreset,
} from './scene3d';
