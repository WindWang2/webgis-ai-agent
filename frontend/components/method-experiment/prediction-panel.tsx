'use client';

/** Adopted interpolation trial → durable prediction raster product. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  asMethodExperimentError,
  methodExperimentApi,
} from '@/lib/api/method-experiment';
import { apiFetch } from '@/lib/api/transport';
import type {
  MexpAdoptionView,
  MexpPredictionGrid,
  MexpPredictionJobView,
  MexpPredictionPlanView,
  MexpPredictionComparisonView,
} from '@/lib/api/method-experiment';
import { useT } from '@/lib/i18n/useT';
import { commitMapSpecDocument } from '@/lib/mapspec/session-cursor';

interface Props {
  sessionId: string;
  ownerToken?: string | null;
  experimentId: string;
  adoption: MexpAdoptionView;
}

type ErrorView = { code: string; message: string };

const TERMINAL = new Set(['succeeded', 'completed', 'success', 'failed', 'cancelled', 'canceled']);

function parseBbox(value: string): [number, number, number, number] | null {
  const parts = value.split(',').map((part) => Number(part.trim()));
  if (parts.length !== 4 || !parts.every((part) => Number.isFinite(part))) return null;
  if (parts[2] <= parts[0] || parts[3] <= parts[1]) return null;
  return [parts[0], parts[1], parts[2], parts[3]];
}

export default function PredictionPanel({ sessionId, ownerToken, experimentId, adoption }: Props) {
  const t = useT('methodExperiment');
  const api = useMemo(
    () => methodExperimentApi.client(sessionId, ownerToken),
    [sessionId, ownerToken],
  );
  const [bbox, setBbox] = useState('');
  const [crs, setCrs] = useState('EPSG:4326');
  const [width, setWidth] = useState(128);
  const [height, setHeight] = useState(128);
  const [maxCells, setMaxCells] = useState(1_000_000);
  const [stretchMin, setStretchMin] = useState('');
  const [stretchMax, setStretchMax] = useState('');
  const [plan, setPlan] = useState<MexpPredictionPlanView | null>(null);
  const [uncertaintySupport, setUncertaintySupport] = useState<'variance' | 'unavailable'>('unavailable');
  const [planLimitations, setPlanLimitations] = useState<string[]>([]);
  const [job, setJob] = useState<MexpPredictionJobView | null>(null);
  const [compareRef, setCompareRef] = useState('');
  const [comparison, setComparison] = useState<MexpPredictionComparisonView | null>(null);
  const [comparing, setComparing] = useState(false);
  const [mapSyncFailures, setMapSyncFailures] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorView | null>(null);
  const pollSeq = useRef(0);
  const syncedJob = useRef('');

  const reset = useCallback(() => {
    pollSeq.current += 1;
    setPlan(null);
    setUncertaintySupport('unavailable');
    setPlanLimitations([]);
    setJob(null);
    setComparison(null);
    setCompareRef('');
    setMapSyncFailures(0);
    setError(null);
  }, []);

  useEffect(() => reset(), [experimentId, adoption.trial_id, reset]);

  const handlePlan = useCallback(async () => {
    const parsed = parseBbox(bbox);
    if (!parsed) {
      setError({ code: 'PREDICTION_INVALID_GRID', message: t('prediction.needBbox') });
      return;
    }
    const grid: MexpPredictionGrid = {
      bbox: parsed,
      crs: crs.trim(),
      width: Math.max(1, Math.floor(width)),
      height: Math.max(1, Math.floor(height)),
      max_cells: Math.max(1, Math.floor(maxCells)),
    };
    setBusy(true);
    setError(null);
    try {
      const response = await api.predictionPlan({
        experiment_id: experimentId,
        trial_id: adoption.trial_id,
        grid,
      });
      setPlan(response.plan);
      setUncertaintySupport(response.uncertainty_support);
      setPlanLimitations(response.limitations);
      setJob(null);
      setMapSyncFailures(0);
    } catch (err) {
      setPlan(null);
      setError(asMethodExperimentError(err));
    } finally {
      setBusy(false);
    }
  }, [api, adoption.trial_id, bbox, crs, experimentId, height, maxCells, t, width]);

  const handleExecute = useCallback(async () => {
    if (!plan) return;
    setBusy(true);
    setError(null);
    setMapSyncFailures(0);
    try {
      const min = stretchMin.trim() === '' ? null : Number(stretchMin);
      const max = stretchMax.trim() === '' ? null : Number(stretchMax);
      if ((min === null) !== (max === null) || (min !== null && max !== null && !(min < max))) {
        setError({ code: 'PREDICTION_JOB_INVALID_STRETCH', message: t('prediction.needStretch') });
        return;
      }
      const response = await api.predictionExecute({
        plan,
        commit_layer: true,
        colormap: 'viridis',
        stretch_min: min ?? undefined,
        stretch_max: max ?? undefined,
      });
      setJob(response.job);
    } catch (err) {
      setError(asMethodExperimentError(err));
    } finally {
      setBusy(false);
    }
  }, [api, plan, stretchMax, stretchMin, t]);

  const handleCancel = useCallback(async () => {
    if (!job) return;
    setBusy(true);
    setError(null);
    try {
      const response = await api.predictionCancel(job.job_id);
      setJob(response.job);
    } catch (err) {
      setError(asMethodExperimentError(err));
    } finally {
      setBusy(false);
    }
  }, [api, job]);

  const handleCompare = useCallback(async () => {
    const refA = job?.product?.prediction.ref;
    if (!refA || !compareRef.trim()) return;
    setComparing(true);
    setError(null);
    try {
      setComparison(await api.predictionCompare({
        ref_a: refA,
        ref_b: compareRef.trim(),
      }));
    } catch (err) {
      setComparison(null);
      setError(asMethodExperimentError(err));
    } finally {
      setComparing(false);
    }
  }, [api, compareRef, job?.product?.prediction.ref]);

  const jobId = job?.job_id;
  const jobStatus = job?.status;

  useEffect(() => {
    if (!jobId || !jobStatus || TERMINAL.has(jobStatus)) return;
    const seq = ++pollSeq.current;
    let stopped = false;
    const timer = window.setInterval(async () => {
      try {
        const response = await api.predictionStatus(jobId);
        if (stopped || seq !== pollSeq.current) return;
        setJob(response.job);
        if (TERMINAL.has(response.job.status)) window.clearInterval(timer);
      } catch (err) {
        if (stopped || seq !== pollSeq.current) return;
        setError(asMethodExperimentError(err));
        window.clearInterval(timer);
      }
    }, 1000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [api, jobId, jobStatus]);

  useEffect(() => {
    if (jobStatus !== 'completed' || !jobId || !job?.committed_layers || syncedJob.current === jobId) return;
    if (mapSyncFailures >= 3) return;
    let stopped = false;
    const timer = window.setTimeout(async () => {
      try {
        const state = await apiFetch<{
          mapspec?: Record<string, unknown>;
          _cartographic_mutation_revision?: number;
        }>(`/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-state`, { ownerToken });
        if (stopped) return;
        if (state.mapspec) {
          commitMapSpecDocument(
            state.mapspec as never,
            state._cartographic_mutation_revision,
          );
        }
        syncedJob.current = jobId;
      } catch (err) {
        if (stopped) return;
        setError(asMethodExperimentError(err));
        setMapSyncFailures((count) => count + 1);
      }
    }, 500);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [job?.committed_layers, jobId, jobStatus, mapSyncFailures, ownerToken, sessionId]);

  const product = job?.product ?? null;

  return (
    <section aria-label={t('prediction.section')} className="space-y-2" data-testid="mexp-prediction">
      <h3 className="text-xs font-medium">{t('prediction.section')}</h3>
      <p className="text-xs text-muted-foreground">{t('prediction.notice')}</p>
      <div className="grid grid-cols-2 gap-2">
        <label className="text-xs text-muted-foreground">
          {t('prediction.bbox')}
          <input
            type="text"
            value={bbox}
            onChange={(event) => setBbox(event.target.value)}
            placeholder="xmin,ymin,xmax,ymax"
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
            data-testid="mexp-prediction-bbox"
          />
        </label>
        <label className="text-xs text-muted-foreground">
          {t('prediction.crs')}
          <input
            type="text"
            value={crs}
            onChange={(event) => setCrs(event.target.value)}
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
            data-testid="mexp-prediction-crs"
          />
        </label>
        <label className="text-xs text-muted-foreground">
          {t('prediction.width')}
          <input
            type="number"
            min={1}
            value={width}
            onChange={(event) => setWidth(Number(event.target.value))}
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
            data-testid="mexp-prediction-width"
          />
        </label>
        <label className="text-xs text-muted-foreground">
          {t('prediction.height')}
          <input
            type="number"
            min={1}
            value={height}
            onChange={(event) => setHeight(Number(event.target.value))}
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
            data-testid="mexp-prediction-height"
          />
        </label>
      </div>
      <label className="block text-xs text-muted-foreground">
        {t('prediction.maxCells')}
        <input
          type="number"
          min={1}
          value={maxCells}
          onChange={(event) => setMaxCells(Number(event.target.value))}
          className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
          data-testid="mexp-prediction-max-cells"
        />
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label className="text-xs text-muted-foreground">
          {t('prediction.stretchMin')}
          <input
            type="number"
            value={stretchMin}
            onChange={(event) => setStretchMin(event.target.value)}
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
            data-testid="mexp-prediction-stretch-min"
          />
        </label>
        <label className="text-xs text-muted-foreground">
          {t('prediction.stretchMax')}
          <input
            type="number"
            value={stretchMax}
            onChange={(event) => setStretchMax(event.target.value)}
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1 text-xs"
            data-testid="mexp-prediction-stretch-max"
          />
        </label>
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => void handlePlan()}
          disabled={busy || !adoption.trial_id}
          className="rounded bg-primary px-2 py-1 text-xs text-primary-foreground disabled:opacity-50"
          data-testid="mexp-prediction-plan-btn"
        >
          {t('prediction.planBtn')}
        </button>
        <button
          type="button"
          onClick={() => void handleExecute()}
          disabled={busy || !plan || Boolean(job && !TERMINAL.has(job.status))}
          className="rounded bg-primary px-2 py-1 text-xs text-primary-foreground disabled:opacity-50"
          data-testid="mexp-prediction-execute-btn"
        >
          {t('prediction.executeBtn')}
        </button>
        {job && !TERMINAL.has(job.status) && (
          <button
            type="button"
            onClick={() => void handleCancel()}
            disabled={busy}
            className="rounded border border-border px-2 py-1 text-xs disabled:opacity-50"
            data-testid="mexp-prediction-cancel-btn"
          >
            {t('prediction.cancelBtn')}
          </button>
        )}
      </div>
      {error && (
        <div role="alert" className="rounded border border-destructive/40 bg-destructive/10 px-2 py-1 text-xs" data-testid="mexp-prediction-error">
          <span className="mr-1 font-mono text-destructive">{error.code}</span>
          <span>{error.message}</span>
        </div>
      )}
      {plan && (
        <div className="rounded border border-border bg-muted/40 px-3 py-2 text-xs" data-testid="mexp-prediction-plan">
          <p>{t('prediction.planLine', { method: plan.method, width: String(plan.grid.width), height: String(plan.grid.height) })}</p>
          <p className="font-mono text-muted-foreground">{plan.trial_fingerprint}</p>
          <p>{t('prediction.uncertainty', { support: uncertaintySupport })}</p>
          {planLimitations.length > 0 && (
            <ul className="list-disc pl-4 text-muted-foreground">
              {planLimitations.map((item, index) => <li key={index}>{item}</li>)}
            </ul>
          )}
        </div>
      )}
      {job && (
        <div className="rounded border border-border px-3 py-2 text-xs" data-testid="mexp-prediction-job">
          <p>{t('prediction.jobLine', { job: job.job_id, status: job.status })}</p>
          {job.error && <p className="font-mono text-destructive">{job.error}</p>}
        </div>
      )}
      {product && (
        <div className="space-y-1 rounded border border-primary/40 bg-primary/5 px-3 py-2 text-xs" data-testid="mexp-prediction-product">
          <p className="font-medium">{t('prediction.productTitle')}</p>
          <p className="font-mono">{product.prediction.ref}</p>
          <p>{t('prediction.bytes', { bytes: String(product.prediction.byte_size) })}</p>
          {product.validation ? (
            <p>{t('prediction.validationLine', {
              scheme: product.validation.scheme,
              folds: String(product.validation.folds),
              metrics: Object.entries(product.validation.metrics)
                .map(([key, value]) => `${key}=${String(value)}`).join(', ') || '—',
            })}</p>
          ) : (
            <p>{t('prediction.validationUnavailable')}</p>
          )}
          {product.variance && <p className="font-mono">{product.variance.ref}</p>}
          <p className="font-mono">{product.valid_domain.ref}</p>
          {product.residual_ref && <p className="font-mono">{product.residual_ref}</p>}
          {product.limitations.length > 0 && (
            <ul className="list-disc pl-4 text-muted-foreground">
              {product.limitations.map((item, index) => <li key={index}>{item}</li>)}
            </ul>
          )}
          <div className="mt-2 space-y-1 border-t border-border pt-2">
            <label className="block text-muted-foreground">
              {t('prediction.compareRef')}
              <input
                type="text"
                value={compareRef}
                onChange={(event) => setCompareRef(event.target.value)}
                className="mt-1 w-full rounded border border-border bg-background px-2 py-1 font-mono text-xs"
                data-testid="mexp-prediction-compare-ref"
              />
            </label>
            <button
              type="button"
              onClick={() => void handleCompare()}
              disabled={comparing || !compareRef.trim()}
              className="rounded border border-border px-2 py-1 text-xs disabled:opacity-50"
              data-testid="mexp-prediction-compare-btn"
            >
              {t('prediction.compareBtn')}
            </button>
          </div>
          {comparison && (
            <div className="mt-2 rounded border border-border bg-muted/40 px-2 py-1" data-testid="mexp-prediction-comparison">
              <p className="font-mono">{comparison.difference.ref}</p>
              <p>{t('prediction.compareSummary', {
                mae: String(comparison.summary.mae ?? '—'),
                rmse: String(comparison.summary.rmse ?? '—'),
                overlap: String(comparison.summary.valid_overlap ?? 0),
              })}</p>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
