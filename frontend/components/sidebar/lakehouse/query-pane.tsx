'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Clock, History, Star } from 'lucide-react';
import { lakehouseApi } from '@/lib/api/lakehouse';
import type {
  CubeBuildResult,
  CubeWindowResult,
  LabeledWindowResult,
  VectorScanResult,
} from '@/lib/api/lakehouse';
import { useHudStore } from '@/lib/store/useHudStore';
import { useToastStore } from '@/components/ui/toast';
import { useLakehouseHistory, type LakehouseQueryRecord } from '@/lib/hooks/use-lakehouse-history';
import { EmptyState } from '@/components/shared/empty-state';
import { QueryForm, EMPTY_FORM, buildRequest, type QueryFormValue } from './query-forms';
import { QueryResults } from './query-results';
import { useT } from '@/lib/i18n/useT';

export interface QueryPaneProps {
  sessionId: string;
  ownerToken?: string | null;
  /** 目录「查询」动线：catalog 条目 object_id（尝试经 manifest payload 解析 ref）。 */
  objectIdHint?: string | null;
  onHintConsumed?: () => void;
}

/**
 * 查询页编排（P4）：表单 → schema 预校验 → 执行 → 历史/收藏 → 结果
 * （统计 + 直方图）→ 上图（window/labeled 帧 → HeatmapRasterSource 通道；
 * scan → GeoJSON 直挂 ≤5000 要素契约）/ 时序播放器入口。
 */
export function QueryPane({ sessionId, ownerToken, objectIdHint, onHintConsumed }: QueryPaneProps) {
  const t = useT('lakehouse');
  const [form, setForm] = useState<QueryFormValue>(EMPTY_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);

  const [windowResult, setWindowResult] = useState<CubeWindowResult | null>(null);
  const [labeledResult, setLabeledResult] = useState<LabeledWindowResult | null>(null);
  const [scanResult, setScanResult] = useState<VectorScanResult | null>(null);
  const [buildResult, setBuildResult] = useState<CubeBuildResult | null>(null);
  const [labeledRequestBbox, setLabeledRequestBbox] = useState<[number, number, number, number] | null>(null);
  const [timelineSource, setTimelineSource] = useState<CubeWindowResult | null>(null);

  const addLayer = useHudStore((s) => s.addLayer);
  const addToast = useToastStore((s) => s.addToast);
  const { history, favorites, record, toggleFavorite, isFavorite } = useLakehouseHistory();

  const hintConsumedRef = useRef(onHintConsumed);
  hintConsumedRef.current = onHintConsumed;
  const reqRef = useRef<{ controller: AbortController | null }>({ controller: null });
  // 卸载中止在途查询（tab 切换即卸载 —— ContextPanel 语义）。
  useEffect(() => () => reqRef.current?.controller?.abort(), []);

  // 目录动线：object_id → manifest payload.ref 解析（解析不出诚实提示）。
  useEffect(() => {
    if (!objectIdHint) return;
    let cancelled = false;
    setHint(t('query.hint.resolvingRef'));
    lakehouseApi
      .getObject(objectIdHint, sessionId, { ownerToken })
      .then((res) => {
        if (cancelled) return;
        const ref = res.manifest?.payload?.ref;
        if (typeof ref === 'string' && ref) {
          setForm((f) => ({ ...f, ref }));
          setHint(t('query.hint.refResolved', { ref }));
        } else {
          setHint(t('query.hint.manifestNoRef'));
        }
      })
      .catch(() => {
        if (!cancelled) setHint(t('query.hint.resolveFailed'));
      })
      .finally(() => {
        if (!cancelled) hintConsumedRef.current?.();
      });
    return () => {
      cancelled = true;
    };
  }, [objectIdHint, sessionId, ownerToken, t]);

  const execute = useCallback(async () => {
    setFormError(null);
    const built = buildRequest(form, sessionId);
    if (built.error || !built.request) {
      setFormError(built.error ?? t('query.error.formValidation'));
      return;
    }
    const req = built.request;
    const controller = new AbortController();
    reqRef.current.controller?.abort();
    reqRef.current.controller = controller;
    setSubmitting(true);
    try {
      if (req.kind === 'window') {
        const res = await lakehouseApi.readCubeWindow(
          req.payload as unknown as Parameters<typeof lakehouseApi.readCubeWindow>[0],
          { ownerToken, signal: controller.signal },
        );
        setWindowResult(res);
        setLabeledResult(null);
        setScanResult(null);
        setBuildResult(null);
      } else if (req.kind === 'labeled') {
        const res = await lakehouseApi.readLabeledWindow(
          req.payload as unknown as Parameters<typeof lakehouseApi.readLabeledWindow>[0],
          { ownerToken, signal: controller.signal },
        );
        setLabeledResult(res);
        setWindowResult(null);
        setScanResult(null);
        setBuildResult(null);
        setLabeledRequestBbox((req.payload.bbox as [number, number, number, number]) ?? null);
      } else if (req.kind === 'scan') {
        const res = await lakehouseApi.scanVector(
          req.payload as unknown as Parameters<typeof lakehouseApi.scanVector>[0],
          { ownerToken, signal: controller.signal },
        );
        setScanResult(res);
        setWindowResult(null);
        setLabeledResult(null);
        setBuildResult(null);
      } else if (req.kind === 'revise') {
        const res = await lakehouseApi.reviseCube(
          req.payload as unknown as Parameters<typeof lakehouseApi.reviseCube>[0],
          { ownerToken, signal: controller.signal },
        );
        setBuildResult(res);
        setWindowResult(null);
        setLabeledResult(null);
        setScanResult(null);
      } else {
        const res = await lakehouseApi.buildRsCube(
          req.payload as unknown as Parameters<typeof lakehouseApi.buildRsCube>[0],
          { ownerToken, signal: controller.signal },
        );
        setBuildResult(res);
        setWindowResult(null);
        setLabeledResult(null);
        setScanResult(null);
      }
      record({ kind: req.kind, ref: req.ref, label: req.label, request: req.payload });
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') return;
      addToast(e instanceof Error ? e.message : t('query.error.queryFailed'), 'error');
    } finally {
      setSubmitting(false);
    }
  }, [form, sessionId, ownerToken, record, addToast, t]);

  const mountFrame = useCallback(
    (frame: { grid: number[][]; bbox: [number, number, number, number] | null; title: string; nodata: number | null }) => {
      if (!frame.bbox) {
        addToast(t('query.error.missingTransform'), 'error');
        return;
      }
      // raster-canvas 的 dataURL 需要 canvas 2d；不可用时诚实报错不静默。
      import('@/lib/map-kit/raster-canvas')
        .then(({ gridToRasterSource }) => {
          const source = gridToRasterSource(frame.grid, frame.bbox as [number, number, number, number], {
            nodata: frame.nodata,
          });
          if (!source) {
            addToast(t('query.error.rasterUnavailable'), 'error');
            return;
          }
          addLayer({
            id: `lakehouse-frame-${Date.now()}`,
            name: t('query.layerName', { title: frame.title }),
            type: 'heatmap',
            visible: true,
            opacity: 0.85,
            group: 'analysis',
            source,
            provenance: { result_ref: 'lakehouse-query' },
          });
          addToast(t('query.toast.frameMounted'), 'success');
        })
        .catch(() => addToast(t('query.error.renderModule'), 'error'));
    },
    [addLayer, addToast, t],
  );

  const mountVector = useCallback(
    (fc: VectorScanResult, title: string) => {
      addLayer({
        id: `lakehouse-scan-${Date.now()}`,
        name: t('query.layerName', { title }),
        type: 'vector',
        visible: true,
        opacity: 1,
        group: 'analysis',
        source: fc as unknown as Parameters<typeof addLayer>[0]['source'],
        provenance: { result_ref: 'lakehouse-scan' },
      });
      addToast(t('query.toast.vectorMounted'), 'success');
    },
    [addLayer, addToast, t],
  );

  const replayRecord = useCallback(
    (rec: LakehouseQueryRecord) => {
      setForm((f) => {
        const base = { ...f, ref: rec.ref };
        const p = (rec.request && typeof rec.request === 'object' ? rec.request : {}) as Record<string, unknown>;
        const asRecord = (v: unknown): Record<string, unknown> =>
          v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
        const tags = (v: unknown) => (Array.isArray(v) ? v.map(String).join(', ') : '');
        const arrayText = (v: unknown) => (Array.isArray(v) ? v.map(String).join(', ') : '');
        if (rec.kind === 'window') {
          const w = p as { time?: [number, number]; y?: [number, number]; x?: [number, number] };
          return { ...base, mode: 'window', window: {
            time: w.time ? w.time.join(', ') : '',
            y: w.y ? w.y.join(', ') : '',
            x: w.x ? w.x.join(', ') : '',
          } };
        }
        if (rec.kind === 'labeled') {
          const slices = asRecord(p.index_slices);
          return { ...base, mode: 'labeled', labeled: {
            ...f.labeled,
            time: tags(p.time),
            band: tags(p.band),
            polarization: tags(p.polarization),
            vertical: tags(p.vertical),
            model: tags(p.model),
            scenario: tags(p.scenario),
            bbox: arrayText(p.bbox),
            indexSlices: Object.entries(slices)
              .map(([dim, range]) => `${dim}: ${arrayText(range)}`)
              .join('; '),
            maxCells: typeof p.max_cells === 'number' ? p.max_cells : f.labeled.maxCells,
          } };
        }
        if (rec.kind === 'scan') {
          const ref = typeof p.ref === 'string' ? p.ref : rec.ref;
          return { ...base, ref, mode: 'scan', scan: {
            ref,
            bbox: arrayText(p.bbox),
            columns: tags(p.columns),
            maxRows: typeof p.max_rows === 'number' ? p.max_rows : f.scan.maxRows,
          } };
        }
        if (rec.kind === 'revise') {
          const update = asRecord(Array.isArray(p.updates) ? p.updates[0] : null);
          return { ...base, mode: 'revise', revise: {
            ...f.revise,
            title: typeof p.title === 'string' ? p.title : f.revise.title,
            band: typeof update.band === 'string' ? update.band : '',
            timeIndex: typeof update.time_index === 'number' ? update.time_index : 0,
            source: typeof update.source === 'string' ? update.source : '',
          } };
        }
        const source = asRecord(Array.isArray(p.sources) ? p.sources[0] : null);
        const ref = typeof source.source === 'string' ? source.source : rec.ref;
        return { ...base, ref, mode: 'rs', rs: {
          ...f.rs,
          title: typeof p.title === 'string' ? p.title : f.rs.title,
          time: typeof source.time === 'string' ? source.time : '',
          source: ref,
          role: typeof source.role === 'string' ? source.role : f.rs.role,
          band: typeof source.band === 'string' ? source.band : '',
          polarization: typeof source.polarization === 'string' ? source.polarization : '',
        } };
      });
    },
    [],
  );

  const hasResult = windowResult || labeledResult || scanResult || buildResult;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <QueryForm
        value={form}
        onChange={setForm}
        onSubmit={() => void execute()}
        submitting={submitting}
        error={formError}
        hint={hint}
      />
      {hasResult ? (
        <QueryResults
          windowResult={windowResult}
          labeledResult={labeledResult}
          scanResult={scanResult}
          buildResult={buildResult}
          onMountToMap={mountFrame}
          onOpenTimeline={setTimelineSource}
          onMountVector={mountVector}
          labeledRequestBbox={labeledRequestBbox}
        />
      ) : (
        <EmptyState
          icon={History}
          title={t('kon4fkr')}
          description={t('k103902n')}
        />
      )}
      {timelineSource && (
        <TimelineDialog result={timelineSource} onClose={() => setTimelineSource(null)} />
      )}
      {/* 历史 / 收藏 */}
      <div className="shrink-0 border-t border-edge-subtle px-panel py-1.5" data-testid="lakehouse-query-history">
        <div className="flex items-center gap-2 text-caption text-ink-secondary">
          <Clock size={12} aria-hidden />
          <span>{t('p0P1', { p0: history.length, p1: favorites.length })}</span>
          {history.length > 0 && (
            <button
              type="button"
              onClick={() => replayRecord(history[0])}
              className="ml-auto rounded-sm bg-surface-sunken px-1.5 py-0.5 text-micro transition-colors hover:bg-surface-hover"
              data-testid="lakehouse-replay-latest"
            >
              {t('kmny5a4')}</button>
          )}
        </div>
        {history.slice(0, 3).map((rec) => (
          <div key={rec.id} className="flex items-center gap-1 py-0.5 text-micro text-ink-muted">
            <button
              type="button"
              onClick={() => replayRecord(rec)}
              className="min-w-0 flex-1 truncate text-left hover:text-ink"
              title={t('query.replay.title', { label: rec.label })}
            >
              [{rec.kind}] {rec.label}
            </button>
            <button
              type="button"
              aria-label={isFavorite(rec) ? t('query.unfavorite') : t('query.favorite')}
              onClick={() => toggleFavorite(rec)}
              className={isFavorite(rec) ? 'text-status-warning' : 'text-ink-muted hover:text-ink'}
            >
              <Star size={11} aria-hidden fill={isFavorite(rec) ? 'currentColor' : 'none'} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

/** 时序播放器对话框（P7 组件在本文件的挂载点；实现见 timeline-player.tsx）。 */
function TimelineDialog({ result, onClose }: { result: CubeWindowResult; onClose: () => void }) {
  const t = useT('lakehouse');
  const [Player, setPlayer] = useState<React.ComponentType<{ result: CubeWindowResult; onClose: () => void }> | null>(null);
  useEffect(() => {
    import('./timeline-player')
      .then((m) => setPlayer(() => m.TimelinePlayer))
      .catch(() => setPlayer(null));
  }, []);
  return (
    // 键盘关闭路径（P2 2026-12-03 jsx-a11y 恢复）：焦点在弹层内（如播放
    // 器控件）时，Escape 经冒泡到达内层 handler → onClose；外层 handler
    // 兜底聚焦态之外的罕见路径。此前弹层全链无键盘关闭。
    <div
      role="dialog"
      aria-label={t('ktl4ozc')}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onClick={onClose}
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
      }}
    >
      <div
        className="max-h-[80vh] w-full max-w-lg overflow-auto rounded-md border border-edge-subtle bg-surface-panel p-3 shadow-overlay"
        onClick={(e) => e.stopPropagation()}
        // Escape 转发关闭（真实键盘路径）；其余键与 onClick 对称阻断冒泡，
        // 防止非 Escape 按键漏回弹层误触关闭。
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            onClose();
          } else {
            e.stopPropagation();
          }
        }}
      >
        {Player ? (
          <Player result={result} onClose={onClose} />
        ) : (
          <EmptyState icon={History} title={t('kg1ewpv')} description={t('knalylh')} />
        )}
      </div>
    </div>
  );
}
