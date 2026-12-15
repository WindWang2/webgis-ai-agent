/**
 * 底图压饱和（视觉闭环 QA Case 7）。
 *
 * 应急 / 预警态势图要「压低底图饱和度以突出关键要素」。MapLibre 的
 * `raster-saturation` 只对栅格底图生效；OpenFreeMap / Carto 这类矢量底图
 * 没有统一的去饱和通路。这里改用对两类底图一视同仁的做法：在底图之上、
 * 全部专题层之下铺一层中性灰白薄纱（background 图层）。薄纱是真实图层，
 * 所以随画布一起导出；对要素交互没有影响（background 不参与命中测试）。
 *
 * 位置契约：薄纱必须在「底图带」之上、第一个非底图层之下。底图带 =
 * style 加载完成那一刻的图层（瓦片源图层 + 无 source 的 background）——
 * 在 style.load 时快照，专题层随后重挂时自然落在薄纱之上。
 */
import type { Map as MaplibreMap, LayerSpecification, SourceSpecification } from 'maplibre-gl';

export const BASEMAP_MUTE_LAYER_ID = 'webgis-basemap-mute';
/** 中性偏暖的灰白：不引入色相，只降对比与饱和。 */
export const BASEMAP_MUTE_COLOR = '#f3f3f1';
/** mute=1 时的薄纱不透明度上限：留 38% 底图，地名与路网仍可读。 */
export const BASEMAP_MUTE_MAX_OPACITY = 0.62;

type StyleLike = {
  layers?: LayerSpecification[];
  sources?: Record<string, SourceSpecification | undefined>;
};

const basemapBands = new WeakMap<MaplibreMap, ReadonlySet<string>>();

function isBasemapLayer(layer: LayerSpecification, sources: Record<string, SourceSpecification | undefined>): boolean {
  if (layer.id === BASEMAP_MUTE_LAYER_ID) return false;
  if (layer.type === 'background' && !('source' in layer)) return true;
  const sourceId = 'source' in layer ? layer.source : undefined;
  if (typeof sourceId !== 'string') return false;
  const source = sources[sourceId];
  if (!source) return false;
  // 瓦片源 / 引用式源（style URL）；GeoJSON 等内联数据源不是底图。
  return source.type === 'raster' || source.type === 'vector' || source.type === 'raster-dem';
}

/** style 加载完成时调用：记下底图带，供薄纱定位。重复调用只覆盖快照。 */
export function noteBasemapStyleLoaded(map: MaplibreMap | null | undefined): ReadonlySet<string> {
  const empty: ReadonlySet<string> = new Set();
  if (!map || typeof map.getStyle !== 'function') return empty;
  let style: StyleLike | null | undefined;
  try {
    style = map.getStyle() as unknown as StyleLike;
  } catch {
    return empty;
  }
  const sources = style?.sources ?? {};
  const ids = new Set<string>((style?.layers ?? []).filter((l) => isBasemapLayer(l, sources)).map((l) => l.id));
  basemapBands.set(map, ids);
  return ids;
}

/** 薄纱应插在哪个图层之前：最底下的非底图层；没有专题层 → 置顶。 */
export function basemapMuteBeforeId(map: MaplibreMap): string | undefined {
  let style: StyleLike | null | undefined;
  try {
    style = map.getStyle() as unknown as StyleLike;
  } catch {
    return undefined;
  }
  const recorded = basemapBands.get(map);
  const sources = style?.sources ?? {};
  for (const layer of style?.layers ?? []) {
    if (layer.id === BASEMAP_MUTE_LAYER_ID) continue;
    const inBand = recorded ? recorded.has(layer.id) : isBasemapLayer(layer, sources);
    if (!inBand) return layer.id;
  }
  return undefined;
}

function clampMute(mute: number): number {
  return Number.isFinite(mute) ? Math.min(1, Math.max(0, mute)) : 0;
}

/**
 * 幂等应用：mute>0 → 薄纱存在、透明度正确、位置正确；mute=0 → 移除薄纱。
 * style 尚未加载完成（addLayer 会抛）时静默跳过，由下一次 style.load 后的
 * 重放补上。
 */
export function applyBasemapMute(map: MaplibreMap | null | undefined, mute: number): void {
  if (!map || typeof map.getLayer !== 'function' || typeof map.getStyle !== 'function') return;
  const level = clampMute(mute);
  const existing = map.getLayer(BASEMAP_MUTE_LAYER_ID);
  if (level <= 0) {
    if (existing && typeof map.removeLayer === 'function') map.removeLayer(BASEMAP_MUTE_LAYER_ID);
    return;
  }
  const opacity = BASEMAP_MUTE_MAX_OPACITY * level;
  try {
    if (!existing) {
      map.addLayer(
        { id: BASEMAP_MUTE_LAYER_ID, type: 'background', paint: { 'background-color': BASEMAP_MUTE_COLOR, 'background-opacity': opacity } },
        basemapMuteBeforeId(map),
      );
      return;
    }
    map.setPaintProperty(BASEMAP_MUTE_LAYER_ID, 'background-opacity', opacity);
    // 位置校验：专题层重挂 / 层序同步后，薄纱若跑到了某个非底图层之上就挪回去。
    const order = (map.getStyle().layers ?? []).map((l) => l.id);
    const veilAt = order.indexOf(BASEMAP_MUTE_LAYER_ID);
    const target = basemapMuteBeforeId(map);
    const targetAt = target === undefined ? order.length : order.indexOf(target);
    if (veilAt >= 0 && targetAt >= 0 && veilAt > targetAt) {
      map.moveLayer(BASEMAP_MUTE_LAYER_ID, target);
    }
  } catch {
    // style 正在重载：留待 style.load 后的重放（见 map-panel 的绑定）。
  }
}

export function basemapMuteOpacity(map: MaplibreMap | null | undefined): number {
  if (!map || !map.getLayer?.(BASEMAP_MUTE_LAYER_ID)) return 0;
  const value = map.getPaintProperty?.(BASEMAP_MUTE_LAYER_ID, 'background-opacity');
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}
