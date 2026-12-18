import type { Layer } from "@/lib/types/layer";
import {
  getCommittedMapSpec,
  getMapSpecSessionCursor,
  getPendingPresentation,
  getPendingRemoved,
} from "@/lib/mapspec/session-cursor";
import { hasUsableHudRefPayload } from "@/lib/mapspec/live-spec";

/**
 * 只读地图探针（浏览器驱动 QA 用；dev-only，`window.__mapErrors` 同款纪律）。
 *
 * 应用外壳刻意不暴露 MapLibre 实例（生产零暴露）。视觉闭环 QA 需要两件
 * 像素/DOM 无法证明的事实：
 *  1. 经纬度 → 页面像素：对已加载要素做**真实鼠标点击**（不盲点画布）；
 *  2. "到底画了什么"：相机 + 样式图层栈 + HUD 图层的有界快照。
 * 刻意不提供任何 setter —— 测试必须像用户一样走真实 UI（点击、对话）。
 * 调用方以 `process.env.NODE_ENV !== "development"` 早退，生产构建死码消除。
 */

/** 探针依赖的最小地图面（结构类型，便于用假地图做单测）。 */
export interface QaProbeMap {
  project(lngLat: [number, number]): { x: number; y: number };
  getCenter(): { lng: number; lat: number };
  getZoom(): number;
  getBearing(): number;
  getPitch(): number;
  loaded(): boolean | void;
  isStyleLoaded(): boolean | void;
  getStyle(): {
    layers?: ReadonlyArray<QaProbeStyleLayer>;
    sources?: Record<string, { type?: string } | undefined>;
  } | undefined;
  getCanvas(): { getBoundingClientRect(): DOMRect } | undefined;
  getSource?(id: string): { type?: string; data?: unknown } | undefined;
  querySourceFeatures?(sourceId: string): Array<{ properties?: Record<string, unknown> }>;
}

export interface QaProbeStyleLayer {
  id: string;
  type?: string;
  source?: string;
  layout?: { visibility?: unknown } & Record<string, unknown>;
  paint?: Record<string, unknown>;
  /** zoom 门（representation/visibility 折算而来；缺省 = 无门）。 */
  minzoom?: number;
  maxzoom?: number;
}

/** 有界性：快照绝不随图层数无界增长（对齐 `__mapErrors` 的 ring 纪律）。 */
const MAX_LAYERS = 400;
const MAX_HUD_LAYERS = 100;
const MAX_PAINT_KEYS = 8;
const MAX_TEXT = 200;
const PROBE_KEY = "__webgisQa";

export type QaProjection =
  | { ok: true; x: number; y: number }
  | { ok: false; reason: "non_finite_lng_lat" | "non_finite_projection" };

export interface QaMapProbe {
  /** 经纬度 → 页面像素（可直接喂给 Playwright `mouse.click`）。 */
  project(lng: number, lat: number): QaProjection;
  /** 相机 + 样式图层栈 + HUD 图层的有界只读快照。 */
  snapshot(): ReturnType<typeof snapshotMap>;
  /** MapSpec 合成面的只读诊断：committed/pending/挂载行载荷是否可用。 */
  specDebug(): ReturnType<typeof specDebug>;
  /** 指定 source 的只读数据摘要（geojson `.data` 内联要素）。 */
  sourceDebug(sourceId: string): ReturnType<typeof sourceDebug>;
}

function round(value: number): number {
  return Math.round(value * 1e6) / 1e6;
}

function clipText(value: string): string {
  return value.length > MAX_TEXT ? `${value.slice(0, MAX_TEXT)}…` : value;
}

/** paint 值压成可序列化短值：字面量原样，表达式（数组/对象）截断 JSON。 */
export function summarizePaintValue(value: unknown): unknown {
  if (value === null || value === undefined) return null;
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return value;
  }
  try {
    return clipText(JSON.stringify(value));
  } catch {
    return "[unserializable]";
  }
}

export function summarizePaint(
  paint?: Record<string, unknown>,
): Record<string, unknown> | undefined {
  if (!paint) return undefined;
  const out: Record<string, unknown> = {};
  for (const key of Object.keys(paint).slice(0, MAX_PAINT_KEYS)) {
    out[key] = summarizePaintValue(paint[key]);
  }
  return out;
}

/**
 * 经纬度 → 页面像素。MapLibre `project` 相对地图容器左上角，需叠加画布的
 * 页面偏移（侧栏/顶栏存在时容器不在 (0,0)）。
 */
export function projectToPage(
  map: QaProbeMap,
  lng: number,
  lat: number,
): QaProjection {
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) {
    return { ok: false, reason: "non_finite_lng_lat" };
  }
  const point = map.project([lng, lat]);
  if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) {
    return { ok: false, reason: "non_finite_projection" };
  }
  const rect = map.getCanvas()?.getBoundingClientRect();
  const offsetX = rect ? rect.left : 0;
  const offsetY = rect ? rect.top : 0;
  return {
    ok: true,
    x: round(point.x + offsetX),
    y: round(point.y + offsetY),
  };
}

/** 相机 + 样式图层栈（自底向上的真实叠放序）+ HUD 图层的有界快照。 */
export function snapshotMap(map: QaProbeMap, hudLayers: ReadonlyArray<Layer>) {
  const center = map.getCenter();
  const style = map.getStyle();
  const rect = map.getCanvas()?.getBoundingClientRect();
  const styleLayers = style?.layers ?? [];
  const sources = style?.sources ?? {};
  return {
    camera: {
      center: [round(center.lng), round(center.lat)],
      zoom: round(map.getZoom()),
      bearing: round(map.getBearing()),
      pitch: round(map.getPitch()),
    },
    // maplibre 的 loaded/isStyleLoaded 在部分版本返回 void，统一归一为布尔。
    loaded: map.loaded() === true,
    styleLoaded: map.isStyleLoaded() === true,
    canvas: rect
      ? {
          x: Math.round(rect.left),
          y: Math.round(rect.top),
          width: Math.round(rect.width ?? 0),
          height: Math.round(rect.height ?? 0),
        }
      : null,
    styleLayerCount: styleLayers.length,
    layers: styleLayers.slice(0, MAX_LAYERS).map((layer) => ({
      id: layer.id,
      type: layer.type ?? null,
      source: layer.source ?? null,
      visibility: layer.layout?.visibility || "visible",
      ...(layer.minzoom !== undefined ? { minzoom: layer.minzoom } : {}),
      ...(layer.maxzoom !== undefined ? { maxzoom: layer.maxzoom } : {}),
      paint: summarizePaint(layer.paint),
      // symbol 层补充 layout 摘要（field/size/offset/anchor/collision/filter）——
      // 标注不出字或压住要素时，paint 摘要无法区分表达式、偏移与碰撞问题。
      ...(layer.type === "symbol" ? {
        labelLayout: {
          textField: summarizePaintValue(layer.layout?.["text-field"]),
          textSize: summarizePaintValue(layer.layout?.["text-size"]),
          textOffset: summarizePaintValue(layer.layout?.["text-offset"]),
          textAnchor: summarizePaintValue(layer.layout?.["text-anchor"]),
          textAllowOverlap: summarizePaintValue(layer.layout?.["text-allow-overlap"]),
          filter: summarizePaintValue((layer as unknown as { filter?: unknown }).filter),
        },
      } : {}),
    })),
    sources: Object.fromEntries(
      Object.entries(sources).map(([id, source]) => [id, source?.type ?? null]),
    ),
    hudLayerCount: hudLayers.length,
    hud: hudLayers.slice(0, MAX_HUD_LAYERS).map((layer) => ({
      id: layer.id,
      name: layer.name,
      type: layer.type,
      visible: layer.visible,
      opacity: layer.opacity,
      refId: layer._refId ?? null,
      specLayerId: layer._mapspecLayerId ?? null,
      displayTurn: layer._displayTurn ?? null,
    })),
  };
}

/** MapSpec 合成面诊断（只读）：回答「为什么业务图层不在 style 里」。 */
export function specDebug(hudLayers: ReadonlyArray<Layer>, runtime?: unknown) {
  const committed = getCommittedMapSpec();
  const rt = runtime as {
    appliedSpec?: { layers?: unknown[] } | null;
    lastError?: string | null;
    disposed?: boolean;
    styleEpoch?: number;
  } | null | undefined;
  return {
    cursor: getMapSpecSessionCursor(),
    runtime: rt ? {
      appliedLayerCount: rt.appliedSpec?.layers?.length ?? 0,
      appliedSpecNull: rt.appliedSpec === null,
      lastError: rt.lastError ?? null,
      disposed: rt.disposed === true,
      styleEpoch: rt.styleEpoch ?? null,
    } : null,
    committedLayerCount: committed?.layers?.length ?? 0,
    committedLayers: (committed?.layers ?? []).slice(0, MAX_LAYERS).map((l) => ({
      id: l.id,
      type: l.type,
      visibility: (l.layout as { visibility?: string } | undefined)?.visibility ?? null,
      hasLabel: !!(l as unknown as { label?: { field?: string } }).label?.field,
      legendType: (l as unknown as { legend_spec?: { type?: string } }).legend_spec?.type ?? null,
    })),
    pending: getPendingPresentation(),
    pendingRemoved: getPendingRemoved(),
    committedSources: Object.entries(committed?.sources ?? {}).slice(0, 40).map(([id, src]) => {
      const source = src as { ref_id?: string; inlineData?: { features?: Array<{ properties?: Record<string, unknown> }> } };
      const features = source.inlineData?.features ?? [];
      return {
        id,
        refId: source.ref_id ?? null,
        inlineFeatureCount: features.length,
        labelTextSamples: features.slice(0, 2).map((f) => f?.properties?.label_text ?? null),
      };
    }),
    hud: hudLayers.slice(0, MAX_HUD_LAYERS).map((layer) => ({
      id: layer.id,
      visible: layer.visible,
      specLayerId: layer._mapspecLayerId ?? null,
      refId: layer._refId ?? null,
      usablePayload: hasUsableHudRefPayload(layer as never),
      style: layer.style && typeof layer.style === "object"
        ? Object.fromEntries(Object.entries(layer.style as Record<string, unknown>).slice(0, 10).map(([k, v]) => [k, summarizePaintValue(v)]))
        : null,
      sourceKeys: layer.source && typeof layer.source === "object" ? Object.keys(layer.source as object).slice(0, 8) : [],
      featureCount: (() => {
        const src = layer.source as { features?: unknown[]; inlineData?: { features?: unknown[] } } | undefined;
        return src?.features?.length ?? src?.inlineData?.features?.length ?? 0;
      })(),
    })),
  };
}

/** geojson source 的只读数据摘要：回答「标注的文本在不在源里」。
 *  优先 `querySourceFeatures`（瓦片里真实的要素，`.data` 可能是 Promise/
 *  URL/占位空 FC）；不可用时回落 `.data.features`。 */
export function sourceDebug(map: QaProbeMap, sourceId: string) {
  const source = map.getSource?.(sourceId);
  let features: Array<{ properties?: Record<string, unknown> }> = [];
  let channel = "none";
  if (typeof map.querySourceFeatures === "function") {
    try {
      features = map.querySourceFeatures(sourceId).slice(0, 50);
      channel = "querySourceFeatures";
    } catch { /* 源未就绪时按空处理 */ }
  }
  if (features.length === 0) {
    const data = source?.data as { features?: Array<{ properties?: Record<string, unknown> }> } | undefined;
    features = (data?.features ?? []).slice(0, 50);
    channel = "source.data";
  }
  return {
    sourceId,
    type: source?.type ?? null,
    channel,
    featureCount: features.length,
    labelTextSamples: features.slice(0, 3).map((f) => f?.properties?.label_text ?? null),
    propertyKeys: features.length ? Object.keys(features[0]?.properties ?? {}).slice(0, 24) : [],
  };
}

/** 挂载只读探针；返回卸载函数（组件卸载时必须调用，避免陈旧地图泄漏）。 */
export function installQaMapProbe(
  map: QaProbeMap,
  getHudLayers: () => ReadonlyArray<Layer>,
  getRuntime?: () => unknown,
): () => void {
  const probe: QaMapProbe = Object.freeze({
    project: (lng: number, lat: number) => projectToPage(map, lng, lat),
    snapshot: () => snapshotMap(map, getHudLayers()),
    specDebug: () => specDebug(getHudLayers(), getRuntime?.()),
    sourceDebug: (sourceId: string) => sourceDebug(map, sourceId),
  });
  (window as unknown as Record<string, unknown>)[PROBE_KEY] = probe;
  return () => {
    delete (window as unknown as Record<string, unknown>)[PROBE_KEY];
  };
}
