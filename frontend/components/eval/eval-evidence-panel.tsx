'use client';

/**
 * EvalEvidencePanel — read-only evaluation evidence board (ADR-0350).
 *
 * The panel renders persisted pass/fail/not-evaluated evidence exactly as
 * returned by the API. Missing evidence is visually distinct and always keeps
 * its machine-readable missing reason; it is never presented as a pass.
 */
import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import {
  CheckCircle2,
  CircleDashed,
  RefreshCw,
  XCircle,
} from 'lucide-react';

import {
  fetchEvalEvidence,
  fetchVisualRuleEvidence,
  type EvalEvidenceProduct,
  type EvalEvidenceResponse,
  type EvalEvidenceStatus,
  type VisualRuleCheck,
  type VisualRuleEvidenceResponse,
} from '@/lib/api/eval-evidence';
import { isApiError } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';
import {
  getSessionIdentitySnapshot,
  subscribeSessionIdentity,
} from '@/lib/store/session-identity';

interface EvalEvidencePanelProps {
  sessionId?: string | null;
  /** Embedded surfaces may start collapsed so the read-only board is opt-in. */
  defaultCollapsed?: boolean;
}

const STATUS_ICON: Record<EvalEvidenceStatus, typeof CheckCircle2> = {
  pass: CheckCircle2,
  fail: XCircle,
  not_evaluated: CircleDashed,
};

const STATUS_CLASS: Record<EvalEvidenceStatus, string> = {
  pass: 'text-emerald-600 dark:text-emerald-400',
  fail: 'text-red-600 dark:text-red-400',
  not_evaluated: 'text-neutral-500 dark:text-neutral-400',
};

const STATUS_SVG_CLASS: Record<EvalEvidenceStatus, string> = {
  pass: 'fill-emerald-500',
  fail: 'fill-red-500',
  not_evaluated: 'fill-neutral-400',
};




function StatusBadge({ status }: { status: EvalEvidenceStatus }) {
  const t = useT('evalEvidence');
  const Icon = STATUS_ICON[status];
  const label = status === 'pass'
    ? t('status.pass')
    : status === 'fail'
      ? t('status.fail')
      : t('status.not_evaluated');
  return (
    <span className={`inline-flex items-center gap-1 text-micro font-medium ${STATUS_CLASS[status]}`}>
      <Icon size={12} aria-hidden />
      {label}
    </span>
  );
}

function VisualRuleSvg({ checks }: { checks: VisualRuleCheck[] }) {
  const t = useT('evalEvidence');
  const checkLabel = (checkId: string): string => {
    switch (checkId) {
      case 'legend_presence':
        return t('visual.checks.legend_presence');
      case 'scale_north_presence':
        return t('visual.checks.scale_north_presence');
      case 'labels_within_frame':
        return t('visual.checks.labels_within_frame');
      case 'text_contrast':
        return t('visual.checks.text_contrast');
      case 'layer_reference_coverage':
        return t('visual.checks.layer_reference_coverage');
      default:
        return checkId;
    }
  };
  const checkStatusLabel = (status: EvalEvidenceStatus): string => (
    status === 'pass'
      ? t('status.pass')
      : status === 'fail'
        ? t('status.fail')
        : t('status.not_evaluated')
  );
  const rowHeight = 21;
  const height = 14 + checks.length * rowHeight;
  const titleId = 'visual-rule-svg-title';
  const descId = 'visual-rule-svg-desc';
  return (
    <svg
      data-testid="visual-rule-svg"
      role="img"
      tabIndex={0}
      aria-labelledby={`${titleId} ${descId}`}
      viewBox={`0 0 340 ${height}`}
      className="mt-1 w-full max-w-[340px] rounded-sm border border-edge-subtle bg-surface-sunken text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-status-accent"
    >
      <title id={titleId}>{t('visual.svgTitle')}</title>
      <desc id={descId}>{t('visual.svgDescription')}</desc>
      {checks.map((check, index) => {
        const y = 9 + index * rowHeight;
        return (
          <g
            key={check.check_id}
            data-testid={`visual-rule-check-${check.check_id}`}
            data-status={check.status}
            transform={`translate(0 ${y})`}
          >
            <title>{check.detail}</title>
            <circle cx="10" cy="5" r="4.5" className={STATUS_SVG_CLASS[check.status]} aria-hidden />
            <text x="22" y="9" fill="currentColor" fontSize="10">
              {checkLabel(check.check_id)}
            </text>
            <text x="330" y="9" fill="currentColor" fontSize="9" textAnchor="end" opacity="0.86">
              {checkStatusLabel(check.status)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function EvalEvidencePanel({ sessionId, defaultCollapsed = false }: EvalEvidencePanelProps) {
  const t = useT('evalEvidence');
  const identity = useSyncExternalStore(
    subscribeSessionIdentity,
    getSessionIdentitySnapshot,
    getSessionIdentitySnapshot,
  );
  const [evidence, setEvidence] = useState<EvalEvidenceResponse | null>(null);
  const [visual, setVisual] = useState<VisualRuleEvidenceResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [reloadIndex, setReloadIndex] = useState(0);
  const [open, setOpen] = useState(!defaultCollapsed);
  const ownerToken = identity.sessionId === sessionId ? identity.ownerToken ?? null : null;
  const proxyMetricKinds = visual
    ? Array.from(new Set(
      visual.checks
        .map((check) => check.metric.metric_kind)
        .filter((value): value is string => typeof value === 'string' && value.includes('_proxy')),
    ))
    : [];
  const capState = (product: EvalEvidenceProduct): 'lifted' | 'unknown' | 'held' => {
    if (product.normalization_cap_lifted) return 'lifted';
    if (product.total_score === null) return 'unknown';
    return 'held';
  };
  const capLabel = (product: EvalEvidenceProduct): string => {
    const state = capState(product);
    if (state === 'lifted') return t('product.capLifted');
    if (state === 'unknown') return t('product.capUnknown');
    return t('product.capHeld');
  };
  const levelLabel = (key: string): string => {
    switch (key) {
      case 'execution_validity':
        return t('levels.execution_validity');
      case 'map_state_validity':
        return t('levels.map_state_validity');
      case 'cartographic_structural_validity':
        return t('levels.cartographic_structural_validity');
      case 'cartographic_quality':
        return t('levels.cartographic_quality');
      case 'goal_satisfaction':
        return t('levels.goal_satisfaction');
      default:
        return key;
    }
  };

  useEffect(() => {
    if (!sessionId) {
      setEvidence(null);
      setVisual(null);
      setError(false);
      setLoading(false);
      return undefined;
    }
    if (!open) {
      setLoading(false);
      return undefined;
    }
    const controller = new AbortController();
    let cancelled = false;
    // Session switches must not leave the prior session's evidence visible while
    // the new owner-scoped read is in flight.
    setEvidence(null);
    setVisual(null);
    setLoading(true);
    setError(false);
    const load = async (): Promise<void> => {
      try {
        const visualRequest = fetchVisualRuleEvidence(sessionId, 'current', {
          signal: controller.signal,
          ownerToken,
        }).catch((err: unknown) => {
          if (isApiError(err) && err.status === 404) return null;
          throw err;
        });
        const [nextEvidence, nextVisual] = await Promise.all([
          fetchEvalEvidence(sessionId, {
            signal: controller.signal,
            ownerToken,
          }),
          visualRequest,
        ]);
        if (cancelled) return;
        setEvidence(nextEvidence);
        setVisual(nextVisual);
      } catch (err: unknown) {
        if (cancelled || (err instanceof DOMException && err.name === 'AbortError')) return;
        if (!cancelled) {
          setEvidence(null);
          setVisual(null);
          setError(true);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [sessionId, ownerToken, reloadIndex, open]);

  const retry = useCallback(() => {
    setReloadIndex((value) => value + 1);
  }, []);
  const toggleOpen = useCallback(() => {
    setOpen((value) => !value);
  }, []);

  if (!sessionId) {
    return (
      <div className="rounded-md border border-edge-subtle bg-surface-raised p-2 text-micro text-ink-muted" data-testid="eval-evidence-empty">
        {t('emptySession')}
      </div>
    );
  }

  return (
    <section className="space-y-2 rounded-md border border-edge-subtle bg-surface-raised p-2" aria-labelledby="eval-evidence-title">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h3 id="eval-evidence-title" className="text-caption font-semibold text-ink">
            {t('title')}
          </h3>
          {open ? <p className="mt-0.5 text-micro text-ink-muted">{t('description')}</p> : null}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            data-testid="eval-evidence-toggle"
            aria-expanded={open}
            onClick={toggleOpen}
            className="rounded-sm border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-sunken"
          >
            {open ? t('collapse') : t('open')}
          </button>
          {open ? (
            <button
              type="button"
              data-testid="eval-evidence-retry"
              onClick={retry}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-sm border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-sunken disabled:opacity-60"
            >
              <RefreshCw size={11} aria-hidden className={loading ? 'animate-spin' : undefined} />
              {t('refresh')}
            </button>
          ) : null}
        </div>
      </div>

      {open && loading ? <p className="text-micro text-ink-muted">{t('loading')}</p> : null}
      {open && error ? (
        <p className="rounded-sm border border-red-200 bg-red-50 px-2 py-1 text-micro text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300" data-testid="eval-evidence-error">
          {t('loadError')}
        </p>
      ) : null}

      {open && evidence ? (
        <div data-testid="eval-evidence-board" className="space-y-2">
          <ol className="space-y-1" data-testid="eval-evidence-ladder">
            {evidence.levels.map((row) => (
              <li
                key={row.key}
                data-testid={`eval-level-${row.key}`}
                data-status={row.status}
                className="rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-micro font-medium text-ink">
                    L{row.level} · {levelLabel(row.key)}
                  </span>
                  <StatusBadge status={row.status} />
                </div>
                {row.missing.length > 0 ? (
                  <p className="mt-1 break-all font-mono text-[10px] text-ink-muted">
                    {t('missingLabel')}: {row.missing.join(', ')}
                  </p>
                ) : null}
              </li>
            ))}
          </ol>

          {evidence.products[0] ? (
            <div
              className="rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1.5"
              data-testid="eval-product-summary"
              data-cap={capState(evidence.products[0])}
            >
              <p className="text-micro font-medium text-ink">{t('product.title')}</p>
              <p className="mt-0.5 text-micro text-ink-secondary">
                {evidence.products[0].total_score !== null && evidence.products[0].total_score_max !== null
                  ? t('product.score', {
                    score: evidence.products[0].total_score,
                    max: evidence.products[0].total_score_max,
                  })
                  : t('product.noScore')}
              </p>
              <p className="mt-0.5 text-micro text-ink-muted">
                {capLabel(evidence.products[0])}
              </p>
            </div>
          ) : null}

          <div className="rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1.5">
            <p className="text-micro font-medium text-ink">{t('visual.title')}</p>
            <p className="mt-0.5 text-micro text-ink-muted">{t('visual.ruleSource')}</p>
            {visual && visual.checks.length > 0 ? (
              <>
                <VisualRuleSvg checks={visual.checks} />
                {visual.score_20_max !== null ? (
                  <p className="mt-1 text-micro text-ink-secondary">
                    {t('visual.score', { score: visual.score_20_max })}
                  </p>
                ) : null}
                {proxyMetricKinds.length > 0 ? (
                  <p className="mt-1 text-micro text-ink-muted" data-testid="visual-proxy-disclosure">
                    {t('visual.proxyDisclosure', { metrics: proxyMetricKinds.join(', ') })}
                  </p>
                ) : null}
              </>
            ) : (
              <p className="mt-1 text-micro text-ink-muted" data-testid="visual-rule-empty">
                {t('visual.empty')}
              </p>
            )}
          </div>

          <div className="rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1.5" data-testid="eval-turn-summary">
            <p className="text-micro font-medium text-ink">{t('turns.title')}</p>
            {evidence.turns.length > 0 ? (
              <ul className="mt-1 space-y-0.5">
                {evidence.turns.map((turn) => (
                  <li key={turn.turn_id} className="flex items-center justify-between gap-2 text-micro text-ink-secondary">
                    <span className="font-mono">{turn.turn_id}</span>
                    <span>
                      {t('turns.steps', { succeeded: turn.steps_succeeded, total: turn.steps_total })}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-micro text-ink-muted">{t('turns.empty')}</p>
            )}
          </div>
        </div>
      ) : null}
    </section>
  );
}
