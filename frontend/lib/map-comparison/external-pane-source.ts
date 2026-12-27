/**
 * 外部窗格来源缓存（GOAL-20261201-06 WP06）。
 *
 * 模块级有界缓存（与 ref-source-resolver 同模式）：只存服务端 refs-only 预览和
 * 已解析的小型 GeoJSON；不存 Map 实例 / canvas / 凭据。键含 sessionId + 来源身份，
 * 会话切换整体失效；迟到响应由 epoch + AbortController + 键身份三重守卫丢弃。
 *
 * 硬上限：8 个来源 / 每来源 8 个 ref / 单 ref 20k 要素（超出 typed
 * ``ref_too_large``，绝不把大层整包拉进 Zustand/LLM）。MVT/raster tile 源不在此
 * 解析（由 MapLibre 按需读取）。
 */
import { apiFetch } from '@/lib/api/transport';
import {
  candidateRefUrl,
  fetchAnchorBinding,
  fetchCandidatePreview,
  fetchCheckpointSpec,
  type CandidatePreviewView,
} from '@/lib/api/map-comparison';
import type { MapSpec, MapSpecSource } from '@/lib/mapspec-compiler/types';
import type { PaneSource } from './binding';

export type ExternalPaneStatus = 'idle' | 'loading' | 'ready' | 'unavailable';
export type ExternalPaneCode =
  | 'candidate_not_found'
  | 'candidate_ownership_invalid'
  | 'candidate_state_unavailable'
  | 'candidate_preview_too_large'
  | 'anchor_unavailable'
  | 'checkpoint_unavailable'
  | 'ref_too_large'
  | 'ref_not_referenced'
  | 'ref_unavailable'
  | 'ref_id_invalid'
  | 'data_version_unavailable'
  | 'source_unavailable';

export interface ExternalPaneState {
  status: ExternalPaneStatus;
  code?: ExternalPaneCode;
  spec: MapSpec | null;
  candidate: CandidatePreviewView['candidate'] | null;
  impact: CandidatePreviewView['impact'] | null;
  staleReasons: string[];
  revision: number | null;
  fingerprint: string | null;
  reviewOnly: boolean;
  error?: string;
}

const EMPTY: ExternalPaneState = {
  status: 'idle', spec: null, candidate: null, impact: null,
  staleReasons: [], revision: null, fingerprint: null, reviewOnly: true,
};

const MAX_SOURCES = 8;
const MAX_REFS_PER_SOURCE = 8;
export const MAX_PANE_REF_FEATURES = 20_000;

interface CacheEntry {
  state: ExternalPaneState;
  controller: AbortController;
  epoch: number;
}

let epoch = 0;
let seq = 0;
const cache = new Map<string, CacheEntry>();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

export function subscribeExternalPanes(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function resetExternalPaneCache(): void {
  epoch += 1;
  for (const entry of cache.values()) entry.controller.abort();
  cache.clear();
  emit();
}

function sourceKey(source: PaneSource): string {
  if (source.kind === 'candidate') return `candidate:${source.candidate_id}`;
  if (source.kind === 'history_anchor') return `anchor:${source.anchor_id}`;
  if (source.kind === 'checkpoint') return `checkpoint:${source.map_revision}`;
  return 'current';
}

function cacheKey(sessionId: string, source: PaneSource, ownerToken?: string | null): string {
  // F424：缓存键必须含凭证身份 —— 匿名会话先无 token 挂载拿到 404/unavailable
  // 后，owner token 随后到达时会落入新键重新拉取，不会永久复用失败缓存。
  const tokenPart = ownerToken ? `tok:${ownerToken.length}:${ownerToken}` : 'anon';
  return `${sessionId}|${tokenPart}|${sourceKey(source)}`;
}

function setEntry(key: string, state: ExternalPaneState, controller: AbortController, entryEpoch: number): void {
  cache.delete(key);
  cache.set(key, { state, controller, epoch: entryEpoch });
  // Hard cap includes in-flight entries. Evicted requests are aborted explicitly;
  // their late responses are rejected by the epoch/controller identity guards.
  while (cache.size > MAX_SOURCES) {
    const oldest = cache.keys().next().value as string | undefined;
    if (!oldest) break;
    const previous = cache.get(oldest);
    previous?.controller.abort();
    cache.delete(oldest);
  }
  emit();
}

function isRefOnly(source: MapSpecSource | undefined): source is MapSpecSource & { ref_id?: string; ref?: string } {
  if (!source || typeof source !== 'object') return false;
  const s = source as unknown as Record<string, unknown>;
  if (s.type !== 'geojson') return false;
  if (s.inlineData != null || s.url != null || s.dataPath != null) return false;
  if (Array.isArray(s.tiles) && s.tiles.length > 0) return false;
  return typeof s.ref_id === 'string' || typeof s.ref === 'string';
}

function errorCodeOf(error: unknown): ExternalPaneCode {
  const typed = error as { status?: number; body?: { detail?: { error?: unknown } | unknown } } | null;
  const detail = typed?.body?.detail;
  const code = detail && typeof detail === 'object' && 'error' in detail
    ? (detail as { error?: unknown }).error
    : undefined;
  if (code === 'ref_not_referenced' || code === 'ref_unavailable' || code === 'ref_id_invalid') return code;
  if (code === 'candidate_not_found' || code === 'candidate_ownership_invalid' || code === 'candidate_state_unavailable') return code;
  if (code === 'data_version_unavailable') return code;
  const status = typed?.status;
  if (status === 404) return 'candidate_not_found';
  if (status === 403) return 'candidate_ownership_invalid';
  if (status === 409) return 'candidate_preview_too_large';
  return 'source_unavailable';
}

async function resolveInlineRefs(
  spec: MapSpec,
  load: (ref: string) => Promise<{ type?: string; features?: unknown[] }>,
  signal: AbortSignal,
): Promise<MapSpec> {
  const used = new Set((spec.layers || []).map((layer) => String(layer.source || '')));
  const refs: string[] = [];
  for (const [sid, source] of Object.entries(spec.sources || {})) {
    if (!used.has(sid) || !isRefOnly(source)) continue;
    const ref = source.ref_id ?? source.ref;
    if (ref && !refs.includes(ref)) refs.push(ref);
  }
  if (refs.length > MAX_REFS_PER_SOURCE) {
    throw Object.assign(new Error('pane_ref_budget_exceeded'), {
      paneState: { ...EMPTY, status: 'unavailable', code: 'ref_too_large' } satisfies ExternalPaneState,
    });
  }
  if (refs.length === 0) return spec;
  const sources: Record<string, MapSpecSource> = { ...(spec.sources || {}) };
  for (const ref of refs) {
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
    const data = await load(ref);
    if (!data || !Array.isArray(data.features)) {
      throw Object.assign(new Error('pane_ref_invalid'), {
        paneState: { ...EMPTY, status: 'unavailable', code: 'ref_unavailable' } satisfies ExternalPaneState,
      });
    }
    if (data.features.length > MAX_PANE_REF_FEATURES) {
      throw Object.assign(new Error('pane_ref_too_large'), {
        paneState: { ...EMPTY, status: 'unavailable', code: 'ref_too_large' } satisfies ExternalPaneState,
      });
    }
    for (const [sid, source] of Object.entries(sources)) {
      if (!used.has(sid) || !isRefOnly(source)) continue;
      if ((source.ref_id ?? source.ref) === ref) {
        sources[sid] = { ...source, inlineData: data } as unknown as MapSpecSource;
      }
    }
  }
  return { ...spec, sources };
}

async function resolveCandidateRefs(
  sessionId: string,
  candidateId: string,
  preview: CandidatePreviewView,
  ownerToken: string | null,
  signal: AbortSignal,
): Promise<MapSpec> {
  if (!preview.spec || !preview.available) return preview.spec as MapSpec;
  try {
    return await resolveInlineRefs(preview.spec, async (ref) => apiFetch(
      candidateRefUrl(sessionId, candidateId, ref),
      { ownerToken, signal, timeoutMs: 120_000, label: 'Candidate pane ref error', cache: 'reload' },
    ), signal);
  } catch (error) {
    if (signal.aborted) throw error;
    if ((error as { paneState?: ExternalPaneState } | null)?.paneState) throw error;
    const notFound = (error as { status?: number } | null)?.status === 404;
    const code = errorCodeOf(error);
    throw Object.assign(new Error('candidate_ref_unavailable'), {
      paneState: {
        ...EMPTY,
        status: 'unavailable',
        code: notFound && code === 'candidate_not_found' ? 'ref_unavailable' : code,
        candidate: preview.candidate,
        impact: preview.impact ?? null,
        staleReasons: preview.stale_reasons ?? [],
        revision: preview.branch?.revision ?? null,
        fingerprint: preview.branch?.fingerprint ?? null,
        reviewOnly: true,
      } satisfies ExternalPaneState,
    });
  }
}

async function resolveParentRefs(
  sessionId: string,
  spec: MapSpec,
  ownerToken: string | null,
  signal: AbortSignal,
): Promise<MapSpec> {
  return resolveInlineRefs(spec, async (ref) => apiFetch(
    `/api/v1/layers/data/${encodeURIComponent(ref)}?session_id=${encodeURIComponent(sessionId)}`,
    { ownerToken, signal, timeoutMs: 120_000, label: 'History pane ref error', cache: 'reload' },
  ), signal);
}

/** 读取外部来源（无 source / current → idle）。重复请求同一键复用同一 Promise/状态。 */
export function ensureExternalPane(
  sessionId: string | null | undefined,
  source: PaneSource | undefined,
  ownerToken: string | null,
): ExternalPaneState {
  if (!sessionId || !source || source.kind === 'current') return EMPTY;
  const key = cacheKey(sessionId, source, ownerToken);
  const existing = cache.get(key);
  if (existing && existing.epoch === epoch) return existing.state;

  const controller = new AbortController();
  const entryEpoch = epoch;
  const requestSeq = ++seq;
  const loading: ExternalPaneState = { ...EMPTY, status: 'loading' };
  setEntry(key, loading, controller, entryEpoch);
  void (async () => {
    try {
      if (source.kind === 'history_anchor') {
        const projected = await fetchAnchorBinding(sessionId, source.anchor_id, {
          ownerToken, signal: controller.signal,
        });
        if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
        if (projected.data_versions?.pinned === false) {
          setEntry(key, {
            ...EMPTY,
            status: 'unavailable',
            code: 'data_version_unavailable',
            revision: projected.anchor?.map_revision ?? null,
            reviewOnly: true,
          }, controller, entryEpoch);
          return;
        }
        if (!projected.available || !projected.spec || !projected.checkpoint?.available) {
          setEntry(key, {
            ...EMPTY,
            status: 'unavailable',
            code: projected.checkpoint?.available === false ? 'checkpoint_unavailable' : 'anchor_unavailable',
            revision: projected.anchor?.map_revision ?? null,
            reviewOnly: true,
          }, controller, entryEpoch);
          return;
        }
        const spec = await resolveParentRefs(sessionId, projected.spec, ownerToken, controller.signal);
        if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
        setEntry(key, {
          status: 'ready', spec, candidate: null, impact: null, staleReasons: [],
          revision: projected.anchor?.map_revision ?? null, fingerprint: null, reviewOnly: true,
        }, controller, entryEpoch);
        return;
      }
      if (source.kind === 'checkpoint') {
        const projected = await fetchCheckpointSpec(sessionId, source.map_revision, {
          ownerToken, signal: controller.signal,
        });
        if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
        if (!projected.available || !projected.spec) {
          setEntry(key, {
            ...EMPTY, status: 'unavailable', code: 'checkpoint_unavailable',
            revision: projected.revision, reviewOnly: true,
          }, controller, entryEpoch);
          return;
        }
        const spec = await resolveParentRefs(sessionId, projected.spec, ownerToken, controller.signal);
        if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
        setEntry(key, {
          status: 'ready', spec, candidate: null, impact: null, staleReasons: [],
          revision: projected.revision, fingerprint: null, reviewOnly: true,
        }, controller, entryEpoch);
        return;
      }
      const preview = await fetchCandidatePreview(sessionId, source.candidate_id, {
        ownerToken, signal: controller.signal,
      });
      if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
      if (!preview.available || !preview.spec || preview.code !== 'ok') {
        setEntry(key, {
          ...EMPTY,
          status: 'unavailable',
          code: preview.code === 'candidate_preview_too_large' ? 'candidate_preview_too_large' : 'candidate_state_unavailable',
          candidate: preview.candidate,
          impact: preview.impact ?? null,
          staleReasons: preview.stale_reasons ?? [],
          revision: preview.branch?.revision ?? null,
          fingerprint: preview.branch?.fingerprint ?? null,
          reviewOnly: true,
        }, controller, entryEpoch);
        return;
      }
      const spec = await resolveCandidateRefs(sessionId, source.candidate_id, preview, ownerToken, controller.signal);
      if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
      setEntry(key, {
        status: 'ready',
        spec,
        candidate: preview.candidate,
        impact: preview.impact ?? null,
        staleReasons: preview.stale_reasons ?? [],
        revision: preview.branch?.revision ?? null,
        fingerprint: preview.branch?.fingerprint ?? null,
        reviewOnly: preview.review_only || !preview.export_allowed,
      }, controller, entryEpoch);
    } catch (error) {
      if (controller.signal.aborted || entryEpoch !== epoch || cache.get(key)?.controller !== controller) return;
      const paneState = (error as { paneState?: ExternalPaneState } | null)?.paneState;
      setEntry(key, paneState ?? {
        ...EMPTY,
        status: 'unavailable',
        code: errorCodeOf(error),
        error: error instanceof Error ? error.message.slice(0, 160) : 'source_unavailable',
      }, controller, entryEpoch);
    } finally {
      // seq 仅用于诊断：保证请求身份不被后续同键请求复用。
      void requestSeq;
    }
  })();
  return loading;
}

export function getExternalPane(
  sessionId: string | null | undefined,
  source: PaneSource | undefined,
  ownerToken?: string | null,
): ExternalPaneState {
  if (!sessionId || !source || source.kind === 'current') return EMPTY;
  if (ownerToken !== undefined) {
    return cache.get(cacheKey(sessionId, source, ownerToken))?.state ?? EMPTY;
  }
  // F424：未显式传 ownerToken 的旧调用方兼容 —— 在同 session+source 键中取最新
  // 一项（cache 上限 MAX_SOURCES=8，遍历成本可忽略）。传了 token（含 null）的
  // 调用方严格按凭证键读取，不会串用无 token 的失败缓存。
  const prefix = `${sessionId}|`;
  const suffix = `|${sourceKey(source)}`;
  let latest: ExternalPaneState | undefined;
  for (const [k, entry] of cache) {
    if (k.startsWith(prefix) && k.endsWith(suffix)) latest = entry.state;
  }
  return latest ?? EMPTY;
}

export function externalPaneCacheSize(): number {
  return cache.size;
}
