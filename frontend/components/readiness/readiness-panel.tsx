'use client';

/**
 * ReadinessPanel —— 会话级数据就绪面板（GOAL-20261201-02 WP08）。
 *
 * 消费 POST /api/v1/dataset-readiness/preflight —— 与 Agent 工具
 * `inspect_dataset_readiness` 同一投影函数：verdict、reason codes、
 * typed alternatives、evidence tiers 与 Agent 看到的是同一份。
 *
 * 状态覆盖：无会话（empty）/ 加载（loading）/ 错误（error + retry）/
 * 有结果（含采样开关）；键盘可达（按钮 + checkbox + 焦点样式沿用
 * 共享 primitive）。unknown ≠ 通过 —— 面板文案明确披露。
 *
 * i18n 契约：所有 t('...') 字面量调用都在 useT('dataReadiness') 的同一
 * 作用域内（key-completeness 扫描器可静态解析）；子组件只接收已翻译
 * 字符串/闭包，不直接持有 t。
 */

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react';
import {
  fetchDatasetReadiness,
  type ReadinessGap,
  type ReadinessProjection,
  type ReadinessRefFact,
} from '@/lib/api/dataset-readiness';
import {
  getSessionIdentitySnapshot,
  subscribeSessionIdentity,
  type SessionIdentitySnapshot,
} from '@/lib/store/session-identity';
import { StatusBadge } from '@/components/shared/status-badge';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { EmptyState } from '@/components/shared/empty-state';
import { useT } from '@/lib/i18n/useT';

/** 投影 verdict → StatusBadge 状态 id（复用 common.status.* 文案槽）。 */
const VERDICT_BADGE: Record<string, string> = {
  ready: 'completed',
  gaps: 'partial',
  unknown: 'stale',
  blocked: 'failed',
};

interface RefLabels {
  statusLabel: string;
  crsMissing: string;
  featureCountLabel: string;
  fieldCountLabel: string;
  time: string;
  noTime: string;
  quality: string;
}

function RefCard({ fact, labels }: { fact: ReadinessRefFact; labels: RefLabels }) {
  return (
    <li className="rounded-sm border border-edge-subtle bg-surface-sunken p-2">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-mono text-micro text-ink" title={fact.ref}>
          {fact.alias || fact.ref}
        </span>
        <StatusBadge
          status={fact.read_status === 'ok' ? 'completed' : 'stale'}
          label={labels.statusLabel}
        />
      </div>
      <dl className="mt-1 grid grid-cols-2 gap-x-2 gap-y-0.5 text-micro text-ink-secondary">
        <div className="col-span-2 flex justify-between gap-2">
          <dt className="text-ink-muted">CRS</dt>
          <dd className="truncate font-mono">{fact.crs || labels.crsMissing}</dd>
        </div>
        {/* F420：行首是静态说明、行尾是数值 —— 要素数与字段数各占一行，不再把
            「N 字段」短语塞进要素数行（也不出现同一短语左右各一次）。 */}
        {typeof fact.feature_count === 'number' && (
          <div className="col-span-2 flex justify-between gap-2" data-testid="readiness-feature-count">
            <dt className="text-ink-muted">{labels.featureCountLabel}</dt>
            <dd className="font-mono">{fact.feature_count}</dd>
          </div>
        )}
        {typeof fact.field_count === 'number' && (
          <div className="col-span-2 flex justify-between gap-2" data-testid="readiness-field-count">
            <dt className="text-ink-muted">{labels.fieldCountLabel}</dt>
            <dd className="font-mono">{fact.field_count}</dd>
          </div>
        )}
        <div className="col-span-2 flex justify-between gap-2">
          <dt className="text-ink-muted">{fact.has_time_field ? labels.time : labels.noTime}</dt>
          <dd className="truncate font-mono">
            {fact.coverage?.start || fact.coverage?.end
              ? `${fact.coverage?.start || '?'} → ${fact.coverage?.end || '?'}`
              : '—'}
          </dd>
        </div>
        {fact.quality && (
          <div className="col-span-2 flex justify-between gap-2">
            <dt className="text-ink-muted">{labels.quality}</dt>
            <dd className="font-mono text-micro">{fact.quality.profile_digest.slice(0, 12)}…</dd>
          </div>
        )}
      </dl>
      {fact.reason_code && (
        <p className="mt-1 font-mono text-micro text-status-warn">{fact.reason_code}</p>
      )}
    </li>
  );
}

function GapCard({ gap, actionLabel }: { gap: ReadinessGap; actionLabel: string }) {
  return (
    <li className="rounded-sm border border-edge-subtle bg-surface-sunken p-2">
      <p className="font-mono text-micro text-status-warn">{gap.code}</p>
      {gap.detail && <p className="mt-0.5 text-micro text-ink-secondary">{gap.detail}</p>}
      {(gap.alternatives ?? []).length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {(gap.alternatives ?? []).map((alt, i) => (
            <li key={`${gap.code}-${i}`} className="text-micro text-ink-muted">
              <span className="text-ink-secondary">{actionLabel}:</span>{' '}
              <span className="font-mono">{alt.action}</span>
              {alt.needs ? ` — ${alt.needs}` : ''}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

export function ReadinessPanel() {
  const identity = useSyncExternalStore(
    subscribeSessionIdentity,
    getSessionIdentitySnapshot,
    getSessionIdentitySnapshot,
  );
  return <SessionReadiness key={JSON.stringify([identity.sessionId, identity.ownerToken])} {...identity} />;
}

function SessionReadiness({ sessionId, ownerToken }: SessionIdentitySnapshot) {
  const t = useT('dataReadiness');
  const [projection, setProjection] = useState<ReadinessProjection | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [includeSampling, setIncludeSampling] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const load = useCallback(
    async (sampling: boolean) => {
      if (!sessionId) {
        setProjection(null);
        setError(null);
        return;
      }
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const out = await fetchDatasetReadiness(
          { session_id: sessionId, include_sampling: sampling },
          { ownerToken, signal: controller.signal },
        );
        if (!controller.signal.aborted) setProjection(out);
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [sessionId, ownerToken],
  );

  useEffect(() => {
    void load(includeSampling);
    return () => abortRef.current?.abort();
  }, [load, includeSampling]);

  // ── 翻译投影（字面量键；供子组件消费已翻译文本）──────────────────────
  const readStatusLabel = (status: string): string => {
    switch (status) {
      case 'ok':
        return t('refs.readStatus.ok');
      case 'missing':
        return t('refs.readStatus.missing');
      case 'corrupt':
        return t('refs.readStatus.corrupt');
      case 'unsupported':
        return t('refs.readStatus.unsupported');
      case 'not_in_session':
        return t('refs.readStatus.not_in_session');
      default:
        return t('refs.readStatus.missing');
    }
  };
  const qualityGateLabel = (gate: string): string => {
    switch (gate) {
      case 'ready':
        return t('refs.qualityGate.ready');
      case 'degraded':
        return t('refs.qualityGate.degraded');
      case 'blocked':
        return t('refs.qualityGate.blocked');
      default:
        return t('refs.qualityGate.unknown');
    }
  };
  const verdictLabel = (verdict: string): string => {
    switch (verdict) {
      case 'ready':
        return t('verdict.ready');
      case 'gaps':
        return t('verdict.gaps');
      case 'blocked':
        return t('verdict.blocked');
      default:
        return t('verdict.unknown');
    }
  };
  const roleStatusLabel = (status: string): string => {
    switch (status) {
      case 'bound':
        return t('roles.status.bound');
      case 'bound_by_ref':
        return t('roles.status.bound_by_ref');
      case 'ambiguous':
        return t('roles.status.ambiguous');
      case 'stale':
        return t('roles.status.stale');
      case 'not_found':
        return t('roles.status.not_found');
      case 'not_authorized':
        return t('roles.status.not_authorized');
      case 'partial':
        return t('roles.status.partial');
      default:
        return t('roles.status.EVIDENCE_UNAVAILABLE');
    }
  };
  const verdictHint = (verdict: string): string => {
    switch (verdict) {
      case 'ready':
        return t('verdictHint.ready');
      case 'gaps':
        return t('verdictHint.gaps');
      case 'blocked':
        return t('verdictHint.blocked');
      default:
        return t('verdictHint.unknown');
    }
  };

  const gaps = projection?.preflight?.gaps ?? [];
  const refs = projection?.refs ?? [];

  return (
    <section
      aria-label={t('title')}
      className="space-y-2 rounded-md border border-edge-subtle bg-surface-overlay p-2"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h4 className="flex items-center gap-1 text-body font-semibold text-ink">
            <ShieldCheck size={14} aria-hidden className="text-agent-accent" />
            {t('title')}
          </h4>
          <p className="mt-0.5 text-micro text-ink-muted">{t('subtitle')}</p>
        </div>
        <button
          type="button"
          onClick={() => void load(includeSampling)}
          disabled={loading || !sessionId}
          className="flex shrink-0 items-center gap-1 rounded-sm bg-surface-sunken px-2 py-1 text-caption text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink disabled:opacity-50"
          aria-label={t('refresh')}
        >
          <RefreshCw size={12} aria-hidden />
          <span>{loading ? t('refreshing') : t('refresh')}</span>
        </button>
      </div>

      <label className="flex cursor-pointer items-center gap-1.5 text-caption text-ink-secondary">
        <input
          type="checkbox"
          checked={includeSampling}
          onChange={(e) => setIncludeSampling(e.target.checked)}
          className="rounded-sm border-edge-strong"
          style={{ accentColor: 'var(--agent-accent, #16a34a)' }}
        />
        <span>{t('sampling')}</span>
        <span className="text-micro text-ink-disabled">— {t('samplingHint')}</span>
      </label>

      {!sessionId ? (
        <EmptyState icon={ShieldAlert} title={t('empty.title')} description={t('empty.description')} />
      ) : error ? (
        <InlineNotice variant="error">
          {t('error.title')}: {error.slice(0, 160)}
          <button
            type="button"
            onClick={() => void load(includeSampling)}
            className="ml-2 underline underline-offset-2"
          >
            {t('error.retry')}
          </button>
        </InlineNotice>
      ) : loading && !projection ? (
        <LoadingState label={t('refreshing')} />
      ) : projection ? (
        <>
          <div className="flex items-center gap-2">
            <StatusBadge
              status={VERDICT_BADGE[projection.verdict] ?? 'stale'}
              label={verdictLabel(projection.verdict)}
            />
            <span className="text-micro text-ink-muted">
              {verdictHint(projection.verdict)}
            </span>
          </div>

          {refs.length > 0 && (
            <div>
              <p className="text-caption text-ink-muted">
                {t('refs.title', { count: refs.length })}
              </p>
              <ul className="mt-1 space-y-1">
                {refs.map((fact) => (
                  <RefCard
                    key={fact.ref}
                    fact={fact}
                    labels={{
                      statusLabel: readStatusLabel(fact.read_status),
                      crsMissing: t('refs.readStatus.missing'),
                      featureCountLabel: t('refs.featureCountLabel'),
                      fieldCountLabel: t('refs.fieldCountLabel'),
                      time: t('refs.time'),
                      noTime: t('refs.noTime'),
                      quality: fact.quality
                        ? t('refs.quality', {
                            gate: qualityGateLabel(fact.quality.gate),
                            count: fact.quality.issues_total,
                          })
                        : '',
                    }}
                  />
                ))}
              </ul>
            </div>
          )}

          {(projection.roles ?? []).length > 0 && (
            <div>
              <p className="text-caption text-ink-muted">
                {t('roles.title', { count: (projection.roles ?? []).length })}
              </p>
              <ul className="mt-1 space-y-0.5">
                {(projection.roles ?? []).map((role, i) => (
                  <li
                    key={`${String(role.role)}-${i}`}
                    className="flex items-center justify-between gap-2 rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1 text-micro"
                  >
                    <span className="truncate text-ink-secondary">
                      {String(role.role ?? '')}
                      {role.ref_id ? (
                        <span className="ml-1 font-mono text-ink-muted">
                          {String(role.ref_id).slice(0, 24)}
                        </span>
                      ) : null}
                    </span>
                    <span
                      className={
                        role.status === 'bound' || role.status === 'bound_by_ref'
                          ? 'text-status-success'
                          : role.status === 'stale' || role.status === 'partial'
                            ? 'text-status-warn'
                            : 'text-status-critical'
                      }
                    >
                      {roleStatusLabel(String(role.status ?? ''))}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div>
            <p className="text-caption text-ink-muted">
              {gaps.length > 0 ? t('gaps.title', { count: gaps.length }) : t('gaps.noGaps')}
            </p>
            {gaps.length > 0 && (
              <ul className="mt-1 space-y-1">
                {gaps.map((gap) => (
                  <GapCard
                    key={gap.code + (gap.refs?.join(',') ?? '')}
                    gap={gap}
                    actionLabel={t('gaps.action')}
                  />
                ))}
              </ul>
            )}
          </div>

          {projection.reason_codes.length > 0 && (
            <div>
              <p className="text-caption text-ink-muted">{t('reasonCodes')}</p>
              <p className="mt-0.5 flex flex-wrap gap-1">
                {projection.reason_codes.map((code) => (
                  <span
                    key={code}
                    className="rounded-sm border border-edge-subtle bg-surface-sunken px-1 py-0.5 font-mono text-micro text-ink-secondary"
                  >
                    {code}
                  </span>
                ))}
              </p>
            </div>
          )}

          <p className="border-t border-edge-subtle pt-1 text-micro text-ink-disabled">
            {t('evidence.tier')}: {t('evidence.descriptor')} · {t('evidence.preflight')} ·{' '}
            {projection.evidence_tiers.quality === 'bounded_sample'
              ? t('evidence.qualityRun')
              : t('evidence.qualityNotRun')}
          </p>
          <p className="text-micro text-ink-disabled">{t('footer')}</p>
        </>
      ) : null}
    </section>
  );
}
