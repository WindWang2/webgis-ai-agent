/**
 * 窗格 spec 解析（纯函数，GOAL-20261201-06 WP02/WP05）。
 *
 * 把「来源 spec + 窗格绑定 + 族过滤」解析为该窗格应渲染的 MapSpec 与有界
 * 证据，或 typed unavailable。零 IO、零副作用：ref 注入 / 异步来源拉取由
 * 宿主在解析之后进行（IO 边界与判定分离）。
 *
 * 纪律：
 * - 时相是审阅用**显示覆写**：经既有纯函数 `applyTemporalToSpec` 注入帧窗口
 *   过滤，不写 MapSpec、不发 mutation；
 * - 指定帧不存在（或该来源没有时态配置）→ `frame_unavailable`，绝不用最近
 *   帧冒充指定时刻；
 * - 族在该来源中不存在 → `layer_family_missing`（空图不冒充有效对比）；
 * - unavailable 同时给出「清空用」spec（同来源、零层零源），让 runtime 把上
 *   一有效绑定残留的层摘掉 —— 不留陈旧图层冒充当前绑定。
 */
import type { MapSpec, MapSpecSource, MapSpecTemporalConfig, TemporalFrame } from '@/lib/mapspec-compiler/types';
import { applyTemporalToSpec } from '@/lib/temporal-map/filter';
import { readTemporalView } from '@/lib/temporal-map/contract';
import type { PaneBinding, PaneSide, PaneSource } from './binding';

export const MAX_EVIDENCE_LAYERS = 24;
export const MAX_EVIDENCE_REFS = 8;

export type PaneUnavailableCode =
  | 'frame_unavailable'
  | 'layer_family_missing'
  | 'source_loading'
  | 'candidate_unavailable'
  | 'anchor_unavailable'
  | 'checkpoint_unavailable'
  | 'data_version_unavailable';

export interface PaneFrameEvidence {
  id: string;
  label?: string;
  start: string;
  end: string;
}

/** 窗格渲染事实的有界摘要（refs-only；供可比性披露与观测上行）。 */
export interface PaneEvidence {
  side: PaneSide;
  source: PaneSource;
  family: string | null;
  view_id: string | null;
  mapspec_revision: number | null;
  mapspec_fingerprint: string | null;
  /** 实际应用的时相帧；未应用时相过滤 = null。 */
  frame: PaneFrameEvidence | null;
  temporal_applied: boolean;
  layer_ids: string[];
  data_refs: Array<{ ref_id: string; content_revision?: number }>;
  data_refs_truncated: boolean;
  /** 该窗格颜色表达式的稳定摘要（分级/色带是否一致的本地证据）。 */
  classification_digest: string | null;
}

export type PaneResolution =
  | { status: 'ready'; spec: MapSpec; evidence: PaneEvidence }
  | {
      status: 'unavailable';
      code: PaneUnavailableCode;
      /** 文案参数（宿主按 code 取 i18n 键 `mapComparison.unavailable.<code>`）。 */
      params: Record<string, string | number>;
      spec: MapSpec;
      evidence: null;
    };

export interface ResolvePaneSpecInput {
  side: PaneSide;
  /** 显式绑定；缺席 = 旧 layer-only 对比的隐式「当前来源 + 跟随主图时相」。 */
  binding: PaneBinding | undefined;
  /** 族过滤（null = 该来源全部图层）。 */
  family: string | null;
  /** 来源 spec（current：composeLiveMapSpec 结果；external：候选/checkpoint spec）。 */
  base: MapSpec;
  /** 主图有效帧（live 帧 > spec cursor）—— linked 时相的跟随对象。 */
  mainFrame: TemporalFrame | null;
  mapspecRevision?: number | null;
  mapspecFingerprint?: string | null;
}

const COLOR_PAINT_KEYS = [
  'fill-color', 'circle-color', 'line-color', 'text-color', 'heatmap-color', 'raster-color-mixture',
  'fill-extrusion-color', 'icon-color',
] as const;

/** FNV-1a 32 位稳定摘要（本地一致性锚点；不与后端指纹交叉比较）。 */
function fnv1a(payload: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < payload.length; i += 1) {
    h ^= payload.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}

/** 颜色表达式摘要：按 (层 id, 颜色键) 排序后序列化 —— 与层顺序无关。 */
export function classificationDigestOf(layers: Array<{ id?: string; paint?: Record<string, unknown> }>): string | null {
  const parts: string[] = [];
  for (const layer of layers) {
    const paint = layer.paint;
    if (!paint) continue;
    for (const key of COLOR_PAINT_KEYS) {
      if (paint[key] !== undefined) parts.push(`${layer.id ?? ''}.${key}=${JSON.stringify(paint[key])}`);
    }
  }
  if (parts.length === 0) return null;
  parts.sort();
  return fnv1a(parts.join('|'));
}

function refOfSource(source: MapSpecSource | undefined): string | null {
  if (!source || typeof source !== 'object') return null;
  const s = source as unknown as Record<string, unknown>;
  const ref = s.ref_id ?? s.ref;
  return typeof ref === 'string' && ref ? ref : null;
}

/** 族过滤：`${family}__${sub}` 约定（与 map-panel 子层 id 约定、既有副图过滤同源）。 */
export function filterLayersByFamily<T extends { id?: string }>(layers: T[], family: string | null): T[] {
  if (!family) return layers;
  return layers.filter((l) => String(l.id || '').split('__')[0] === family);
}

function emptySpecOf(base: MapSpec): MapSpec {
  return { ...base, sources: {}, layers: [] } as MapSpec;
}

function frameEvidence(frame: TemporalFrame): PaneFrameEvidence {
  const out: PaneFrameEvidence = { id: frame.id, start: frame.start, end: frame.end };
  if (typeof frame.label === 'string') out.label = frame.label;
  return out;
}

/**
 * 解析时相：返回应用了帧窗口的 spec 与帧证据；指定帧不可得 → code。
 * - independent：帧必须存在于**本窗格来源 spec** 的帧序列；
 * - linked：跟随主图有效帧；主图帧 id 不在本来源帧序列时返回
 *   `frame_unavailable`，不用本来源 cursor/最近帧冒充联动成功；
 */
export function resolvePaneTemporal(
  base: MapSpec,
  time: PaneBinding['time'] | undefined,
  mainFrame: TemporalFrame | null,
): {
  spec: MapSpec;
  frame: PaneFrameEvidence | null;
  applied: boolean;
  code?: 'frame_unavailable';
  params?: Record<string, string | number>;
} {
  if (time && time.mode === 'independent') {
    const frameId = time.frame_id;
    const view = readTemporalView(base);
    if (!view) {
      return {
        spec: base, frame: null, applied: false, code: 'frame_unavailable',
        params: { frame_id: frameId, reason: 'no_temporal_config' },
      };
    }
    const frame = view.frames.find((f) => f.id === frameId);
    if (!frame) {
      return {
        spec: base, frame: null, applied: false, code: 'frame_unavailable',
        params: { frame_id: frameId, reason: 'frame_not_in_series' },
      };
    }
    return { spec: applyTemporalToSpec(base, view.config, frame), frame: frameEvidence(frame), applied: true };
  }
  const view = readTemporalView(base);
  if (!view) return { spec: base, frame: null, applied: false };
  const config: MapSpecTemporalConfig = view.config;
  if (mainFrame && !view.frames.some((f) => f.id === mainFrame.id)) {
    return {
      spec: base, frame: null, applied: false, code: 'frame_unavailable',
      params: { frame_id: mainFrame.id, reason: 'frame_not_in_series' },
    };
  }
  const followsMain = mainFrame && view.frames.some((f) => f.id === mainFrame.id) ? mainFrame : null;
  const spec = followsMain ? applyTemporalToSpec(base, config, followsMain) : applyTemporalToSpec(base, config);
  return { spec, frame: frameEvidence(followsMain ?? view.cursorFrame), applied: true };
}

/** 解析单个窗格。 */
export function resolvePaneSpec(input: ResolvePaneSpecInput): PaneResolution {
  const { base, family, binding, side } = input;
  const temporal = resolvePaneTemporal(base, binding?.time, input.mainFrame);
  if (temporal.code) {
    return {
      status: 'unavailable', code: temporal.code, params: temporal.params ?? {}, spec: emptySpecOf(base),
      evidence: null,
    };
  }
  const familyLayers = filterLayersByFamily(temporal.spec.layers || [], family);
  if (family && familyLayers.length === 0) {
    return {
      status: 'unavailable', code: 'layer_family_missing',
      params: { family },
      spec: emptySpecOf(base),
      evidence: null,
    };
  }
  // 只保留被引用的源（ref-only 且无消费者的源不进入窗格，避免多余解析/拉取）。
  const usedSources = new Set(familyLayers.map((l) => String(l.source || '')));
  const sources: Record<string, MapSpecSource> = {};
  const dataRefs: PaneEvidence['data_refs'] = [];
  let dataRefsTruncated = false;
  for (const [sid, source] of Object.entries(temporal.spec.sources || {})) {
    if (!usedSources.has(sid)) continue;
    sources[sid] = source;
    const ref = refOfSource(source);
    if (ref && !dataRefs.some((r) => r.ref_id === ref)) {
      if (dataRefs.length >= MAX_EVIDENCE_REFS) {
        dataRefsTruncated = true;
        continue;
      }
      const revision = (source as unknown as { content_revision?: unknown }).content_revision;
      dataRefs.push(
        typeof revision === 'number' && Number.isFinite(revision)
          ? { ref_id: ref, content_revision: revision }
          : { ref_id: ref },
      );
    }
  }
  const spec = { ...temporal.spec, sources, layers: familyLayers } as MapSpec;
  return {
    status: 'ready',
    spec,
    evidence: {
      side,
      source: binding?.source ?? { kind: 'current' },
      family,
      view_id: binding?.view_id ?? null,
      mapspec_revision: input.mapspecRevision ?? null,
      mapspec_fingerprint: input.mapspecFingerprint ?? null,
      frame: temporal.frame,
      temporal_applied: temporal.applied,
      layer_ids: familyLayers.map((l) => String(l.id ?? '')).slice(0, MAX_EVIDENCE_LAYERS),
      data_refs: dataRefs,
      data_refs_truncated: dataRefsTruncated,
      classification_digest: classificationDigestOf(familyLayers),
    },
  };
}

/** 清空用 spec（外部来源解析中/失败时摘掉残留层）。 */
export function emptyPaneSpec(base: MapSpec | null, fallbackVersion = '1.0'): MapSpec {
  if (base) return emptySpecOf(base);
  return { version: fallbackVersion, sources: {}, layers: [] } as unknown as MapSpec;
}
