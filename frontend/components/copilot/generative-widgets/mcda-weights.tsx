'use client';

/**
 * McdaWeightsWidget — 多因子选址权重滑块推演器（qa-classic-gis Open-15）。
 *
 * 契约：payload 声明 factors[{name,label,weight}] + top_n + 可选 layer_ref；
 * 网格层要素属性携带各因子归一化子分（sub_<name>）与排除旗标——本组件
 * 用与后端 suitability_overlay 同一权重归一线性公式在客户端零往返重算
 * composite，经 updateLayer 内联写回层数据源（throttled），并重算 Top-N
 * 候选写入候选标记层。实时推演不经 LLM/后端往返（线性合成是后端明示契约）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { WidgetSpec } from '@/lib/copilot/affordance';
import { useHudStore } from '@/lib/store/useHudStore';
import { apiFetch } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { useT } from '@/lib/i18n/useT';

interface FactorSpec {
  name: string;
  label?: string;
  weight: number;
  effect?: string;
}

interface McdaPayload {
  layer_ref?: string;
  marker_layer_id?: string;
  factors?: FactorSpec[];
  top_n?: number;
  separation_deg?: number;
}

type FeatureProps = Record<string, unknown>;
interface GridFeature {
  type: string;
  geometry?: { type?: string; coordinates?: unknown };
  properties?: FeatureProps;
}
interface GridFC {
  type: string;
  features: GridFeature[];
  [key: string]: unknown;
}

function num(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : 0;
}

/** 与后端 suitability_overlay 同一公式：权重归一 × 100；排除格 null。 */
export function recomputeComposite(
  properties: FeatureProps,
  factors: FactorSpec[],
  weights: Record<string, number>,
): number | null {
  if (properties.excluded === true) return null;
  let wsum = 0;
  let acc = 0;
  for (const f of factors) {
    const w = weights[f.name] ?? f.weight ?? 0;
    if (w <= 0) continue;
    wsum += w;
    acc += w * num(properties[`sub_${f.name}`]);
  }
  if (wsum <= 0) return 0;
  return Math.round((acc / wsum) * 10000) / 100;
}

function centroidOf(ft: GridFeature): [number, number] | null {
  const coords = ft.geometry?.coordinates;
  if (!coords) return null;
  const xs: number[] = [];
  const ys: number[] = [];
  const walk = (c: unknown): void => {
    if (!Array.isArray(c)) return;
    if (c.length >= 2 && typeof c[0] === 'number' && typeof c[1] === 'number') {
      xs.push(c[0]); ys.push(c[1]);
      return;
    }
    for (const cc of c) walk(cc);
  };
  walk(coords);
  if (!xs.length) return null;
  return [xs.reduce((a, b) => a + b, 0) / xs.length, ys.reduce((a, b) => a + b, 0) / ys.length];
}

export interface Candidate {
  cell_id: unknown;
  lon: number;
  lat: number;
  composite: number;
  rank: number;
  excluded: boolean;
}

/** 客户端 Top-N 重算：降序 + 排除格跳过 + 最小间距压制（与后端同语义）。 */
export function extractTopCandidates(
  features: GridFeature[],
  factors: FactorSpec[],
  weights: Record<string, number>,
  topN: number,
  separationDeg: number,
): Candidate[] {
  const scored: Array<{ ft: GridFeature; comp: number; cen: [number, number] }> = [];
  for (const ft of features) {
    const props = ft.properties ?? {};
    if (props.excluded === true) continue;
    const comp = recomputeComposite(props, factors, weights);
    if (comp === null) continue;
    const cen = centroidOf(ft);
    if (!cen) continue;
    scored.push({ ft, comp, cen });
  }
  scored.sort((a, b) => b.comp - a.comp);
  const picks: Candidate[] = [];
  for (const s of scored) {
    if (picks.length >= topN) break;
    const near = picks.some((p) => Math.abs(p.lon - s.cen[0]) < separationDeg && Math.abs(p.lat - s.cen[1]) < separationDeg);
    if (near) continue;
    picks.push({
      cell_id: s.ft.properties?.cell_id,
      lon: s.cen[0],
      lat: s.cen[1],
      composite: s.comp,
      rank: picks.length + 1,
      excluded: false,
    });
  }
  return picks;
}

/** 网格层要素重写：composite 按当前权重重算（排除格保持 null）。 */
export function rewriteComposites(
  fc: GridFC,
  factors: FactorSpec[],
  weights: Record<string, number>,
): GridFC {
  return {
    ...fc,
    features: fc.features.map((ft) => {
      const props = ft.properties ?? {};
      return {
        ...ft,
        properties: { ...props, composite: recomputeComposite(props, factors, weights) },
      };
    }),
  };
}

export function McdaWeightsWidget({
  spec,
}: {
  spec: WidgetSpec;
  onReply?: (value: unknown) => void;
}) {
  const t = useT('copilot');
  const payload = spec.payload as unknown as McdaPayload;
  const factors = useMemo(() => payload.factors ?? [], [payload.factors]);
  const topN = payload.top_n ?? 3;
  const sepDeg = payload.separation_deg ?? 0.005;
  const [weights, setWeights] = useState<Record<string, number>>(() => {
    const init: Record<string, number> = {};
    for (const f of factors) init[f.name] = f.weight ?? 1;
    return init;
  });
  const [baseData, setBaseData] = useState<GridFC | null>(null);
  const [fetchState, setFetchState] = useState<'idle' | 'loading' | 'error' | 'ready'>('idle');
  const updateLayer = useHudStore((s) => s.updateLayer);
  const layers = useHudStore((s) => s.layers);
  const throttleRef = useRef<number>(0);

  // 网格层定位：layer_ref 优先，否则携带 mcda 子分属性的首个层（_refId 数据通道）
  const targetLayer = useMemo(() => {
    if (payload.layer_ref) {
      const hit = layers.find((l) => l.id === payload.layer_ref
        || l.id.includes(payload.layer_ref ?? '∅')
        || (l._refId && l._refId.includes(payload.layer_ref ?? '∅')));
      if (hit) return hit;
    }
    return layers.find((l) => {
      const src = l.source as GridFC | undefined;
      const f0 = src?.features?.[0]?.properties;
      return f0 && Object.keys(f0).some((k) => k.startsWith('sub_'));
    }) ?? layers.find((l) => l.name.includes('适宜') || l.name.toLowerCase().includes('suitability'));
  }, [layers, payload.layer_ref]);

  // 基线数据：优先层内联 source；否则经 ref 数据端点拉取一次
  useEffect(() => {
    if (!targetLayer || baseData) return;
    const src = targetLayer.source as GridFC | string | undefined;
    if (src && typeof src === 'object' && Array.isArray((src as GridFC).features)) {
      setBaseData(src as GridFC);
      setFetchState('ready');
      return;
    }
    const refId = targetLayer._refId
      ?? (typeof src === 'string' && src.includes('ref:') ? src.match(/ref%3A[^/&]+|ref:[^/&]+/)?.[0] : null)
      ?? (targetLayer.provenance?.result_ref as string | undefined);
    if (!refId) {
      setFetchState('error');
      return;
    }
    const normalized = refId.startsWith('ref:') ? refId : `ref:${refId}`;
    setFetchState('loading');
    let cancelled = false;
    const { sessionId, ownerToken } = getSessionIdentity();
    apiFetch(
      `/api/v1/layers/data/${encodeURIComponent(normalized)}?session_id=${encodeURIComponent(sessionId ?? '')}`,
      { ownerToken: ownerToken ?? undefined, label: 'MCDA grid data error' },
    )
      .then((fc) => {
        if (cancelled) return;
        if (fc && Array.isArray((fc as GridFC).features)) {
          setBaseData(fc as GridFC);
          setFetchState('ready');
        } else {
          setFetchState('error');
        }
      })
      .catch(() => { if (!cancelled) setFetchState('error'); });
    return () => { cancelled = true; };
  }, [targetLayer, baseData]);

  const applyWeights = useCallback((next: Record<string, number>) => {
    if (!targetLayer || !baseData) return;
    const rewritten = rewriteComposites(baseData, factors, next);
    // 网格层写回（内联 FC——adapter inlineData 通道反应式重渲染）
    updateLayer(targetLayer.id, { source: rewritten } as never, { source: 'user' });
    // Top-N 标记层重算写回（若存在标记层）
    if (payload.marker_layer_id) {
      const cands = extractTopCandidates(baseData.features, factors, next, topN, sepDeg);
      const markerFc: GridFC = {
        type: 'FeatureCollection',
        features: cands.map((c) => ({
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [c.lon, c.lat] },
          properties: { rank: c.rank, composite: c.composite, label: `#${c.rank}` },
        })),
      };
      const marker = layers.find((l) => l.id === payload.marker_layer_id || l.id.includes(payload.marker_layer_id ?? '∅'));
      if (marker) updateLayer(marker.id, { source: markerFc } as never, { source: 'user' });
    }
  }, [targetLayer, baseData, factors, topN, sepDeg, payload.marker_layer_id, layers, updateLayer]);

  // 基线就绪即按当前权重铺一遍（初始渲染与后续拖动同路径）
  useEffect(() => {
    if (fetchState === 'ready') applyWeights(weights);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetchState, baseData, targetLayer?.id]);

  // 拖动期 throttled 写回（150ms——滑块跟手且重渲染有界）
  useEffect(() => {
    if (fetchState !== 'ready') return;
    const now = Date.now();
    const elapsed = now - throttleRef.current;
    if (elapsed >= 150) {
      throttleRef.current = now;
      applyWeights(weights);
      return;
    }
    const timer = setTimeout(() => {
      throttleRef.current = Date.now();
      applyWeights(weights);
    }, 150 - elapsed);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [weights, fetchState]);

  if (!factors.length) return null;
  return (
    <div data-testid="mcda-weights-body" className="flex flex-col gap-2">
      {factors.map((f) => (
        <label key={f.name} className="flex items-center gap-2 text-xs">
          <span className="w-20 truncate" title={f.name}>{f.label || f.name}</span>
          <input
            type="range"
            min={0}
            max={10}
            step={0.5}
            value={weights[f.name] ?? f.weight ?? 1}
            data-testid={`mcda-weight-${f.name}`}
            aria-label={`weight-${f.name}`}
            className="flex-1"
            onChange={(e) => {
              const v = Number(e.target.value);
              setWeights((prev) => ({ ...prev, [f.name]: v }));
            }}
          />
          <span data-testid={`mcda-weight-value-${f.name}`} className="w-6 text-right tabular-nums">
            {(weights[f.name] ?? f.weight ?? 1).toFixed(1)}
          </span>
        </label>
      ))}
      {fetchState === 'loading' && <div className="text-xs text-muted" data-testid="mcda-loading">{t('mcdaLoading')}</div>}
      {fetchState === 'error' && <div className="text-xs text-muted" data-testid="mcda-error">{t('mcdaError')}</div>}
      {!targetLayer && fetchState !== 'loading' && (
        <div className="text-xs text-muted" data-testid="mcda-no-layer">{t('mcdaNoLayer')}</div>
      )}
    </div>
  );
}
