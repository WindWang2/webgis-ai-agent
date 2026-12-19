'use client';

import { useCallback, useEffect, useState } from 'react';
import { Globe, RefreshCw } from 'lucide-react';
import type { PublicSourceHealth, PublicSourceStatus } from '@/lib/api/data-fabric';
import { dataFabricApi } from '@/lib/api/data-fabric';
import { describeApiError } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';

/**
 * 「公开数据源」区（ADR-0352 WP5）：只读观测面 —— 各公开 API provider 的
 * 健康事实（连续失败/退避/最近成功）与公开 API 会话缓存的命中率。
 *
 * 条形用**原生 SVG**（无图表依赖），``role="img"`` + ``<title>`` 提供无障碍
 * 名称、``tabIndex={0}`` 键盘可聚焦（与 eval-evidence 的 SVG 规则视觉同纪律）。
 * 零副作用：不探活、不清缓存、不改退避状态。
 */

const BAR_W = 120;
const BAR_H = 8;

function HitRateBar({ rate, label }: { rate: number | null; label: string }) {
  const pct = rate === null ? 0 : Math.round(rate * 100);
  return (
    <svg
      width={BAR_W}
      height={BAR_H}
      viewBox={`0 0 ${BAR_W} ${BAR_H}`}
      role="img"
      aria-label={label}
      tabIndex={0}
      data-testid="public-cache-hit-rate-bar"
      className="shrink-0"
    >
      <title>{`${label}: ${rate === null ? '—' : `${pct}%`}`}</title>
      <rect x={0} y={0} width={BAR_W} height={BAR_H} rx={2} className="fill-surface-sunken" />
      {rate !== null && (
        <rect
          x={0}
          y={0}
          width={Math.max((BAR_W * rate) | 0, rate > 0 ? 2 : 0)}
          height={BAR_H}
          rx={2}
          className="fill-status-success"
        />
      )}
    </svg>
  );
}

function ProviderRow({
  p,
  backoffLabel,
  lastOkLabel,
  neverLabel,
}: {
  p: PublicSourceHealth;
  backoffLabel: string;
  lastOkLabel: string;
  neverLabel: string;
}) {
  return (
    <div
      className="flex items-center justify-between gap-2 border-t border-edge-subtle py-1.5 text-caption"
      data-testid={`public-provider-${p.provider}`}
    >
      <span className="min-w-0 truncate font-mono text-ink-secondary">{p.provider}</span>
      <span className="flex shrink-0 items-center gap-2 text-ink-muted">
        {p.backoff ? (
          <span
            className="rounded-sm bg-status-warning-soft px-1 py-0.5 text-micro text-status-warning"
            data-testid="public-provider-backoff"
          >
            {backoffLabel}
          </span>
        ) : (
          <span className="text-status-success" data-testid="public-provider-ok">✓</span>
        )}
        {p.consecutive_errors > 0 && (
          <span data-testid="public-provider-errors">
            {p.consecutive_errors}
          </span>
        )}
        <span className="text-micro">
          {p.last_success_ts ? lastOkLabel : neverLabel}
        </span>
      </span>
    </div>
  );
}

export function PublicSourcesSection() {
  const t = useT();
  const [status, setStatus] = useState<PublicSourceStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setStatus(await dataFabricApi.getPublicSourceStatus());
    } catch (err) {
      setError(describeApiError(err, t('sidebar.ds.publicSourcesLoadFailed')));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  const cache = status?.cache;
  const hitRateLabel = t('sidebar.ds.publicCacheHitRateBar');

  return (
    <section
      className="mx-2 mb-2 rounded-md border border-edge-subtle bg-surface-overlay px-panel py-2"
      aria-label={t('sidebar.ds.publicSourcesTitle')}
      data-testid="public-sources-section"
    >
      <div className="flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-meta font-semibold text-ink">
          <Globe size={13} aria-hidden />
          <span>{t('sidebar.ds.publicSourcesTitle')}</span>
        </h3>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          aria-label={t('sidebar.ds.publicSourcesRefresh')}
          className="rounded-sm p-1 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink disabled:opacity-50"
        >
          <RefreshCw size={12} aria-hidden className={loading ? 'animate-spin' : ''} />
        </button>
      </div>

      {error && <p className="mt-1 text-caption text-status-error">{error}</p>}
      {loading && !status && (
        <p className="mt-1 text-caption text-ink-muted">{t('sidebar.ds.publicSourcesLoading')}</p>
      )}

      {status && (
        <>
          <div className="mt-1">
            {status.providers.map((p) => (
              <ProviderRow
                key={p.provider}
                p={p}
                backoffLabel={t('sidebar.ds.publicSourceBackoff')}
                lastOkLabel={t('sidebar.ds.publicSourceLastOk')}
                neverLabel={t('sidebar.ds.publicSourceNever')}
              />
            ))}
          </div>
          {cache && (
            <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-edge-subtle pt-2 text-caption text-ink-muted">
              <span data-testid="public-cache-hit-rate">
                {t('sidebar.ds.publicCacheHitRate')}:{' '}
                {cache.hit_rate === null ? '—' : `${Math.round(cache.hit_rate * 100)}%`}
                {' · '}
                {t('sidebar.ds.publicCacheEntries')}: {cache.entries}
              </span>
              <HitRateBar rate={cache.hit_rate} label={hitRateLabel} />
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default PublicSourcesSection;
