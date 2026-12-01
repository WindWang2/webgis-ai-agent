'use client';

/**
 * Pi 能力代际卡（GOAL-20261130-01 WP5，admin 只读投影）。
 *
 * 数据源：GET /api/v1/metrics/digest 的 ``pi_capability_epoch`` 段 ——
 * 后端 pi_capability_epoch 的有界投影（闭词表状态 + 指纹前缀 + 变更历史）。
 * 本组件是**只读消费方**：不轮询控制、不回写、不含任何鉴权/路径信息；
 * 后端缺席时诚实空态（绝不伪造 up_to_date）。
 */
import { RefreshCcw } from 'lucide-react';
import { StatusBadge } from '@/components/shared/status-badge';
import {
  OpsCard,
  MetricTile,
  ChannelStateBadge,
  formatTime,
  type OpsChannelState,
} from './ops-shared';
import { useT } from '@/lib/i18n/useT';
import type {
  PiCapabilityEpochDigest,
  PiCapabilityEpochState,
} from '@/lib/api/system-health';

const STATE_TONE: Record<PiCapabilityEpochState, 'success' | 'warning' | 'error' | 'unknown'> = {
  up_to_date: 'success',
  stale: 'warning',
  pending: 'warning',
  blocked: 'warning',
  unknown: 'unknown',
  unavailable: 'error',
};

export function PiCapabilityEpochCard({
  digest,
  status,
  channel,
}: {
  digest: PiCapabilityEpochDigest | null;
  status: { lastFetchedAt: string | null; consecutiveErrors: number; paused: boolean };
  channel: OpsChannelState;
}) {
  const t = useT('ops');
  const pool = digest?.pool;
  const workers = pool?.workers ?? [];
  const transitions = (digest?.recent_transitions ?? []).slice(0, 5);
  return (
    <OpsCard
      title={t('piCapabilityEpoch')}
      sub={t('apiV1MetricsDigestPiCapabilityEpoch')}
      actions={<ChannelStateBadge channel={channel} />}
      testId="ops-pi-capability-epoch"
    >
      {digest && pool ? (
        <div className="flex flex-col gap-2">
          <div className="grid grid-cols-2 gap-1.5">
            <MetricTile
              labelKey="piEpochWorkers"
              value={String(pool.worker_count)}
              hint={pool.hot_recycle_enabled ? undefined : t('piEpochHotRecycleOff')}
            />
            <MetricTile
              labelKey="piEpochAnchoredRefresh"
              value={pool.anchored_refresh_enabled ? t('piEpochEnabled') : t('piEpochDisabled')}
              tone={pool.anchored_refresh_enabled ? 'success' : 'warning'}
            />
          </div>
          {workers.length > 0 ? (
            <ul className="flex flex-col gap-1" aria-label={t('piEpochWorkers')}>
              {workers.map((w) => (
                <li
                  key={w.worker}
                  className="flex items-center justify-between gap-2 rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1"
                  data-testid={`pi-epoch-worker-${w.worker}`}
                >
                  <span className="text-micro text-ink-secondary">
                    {t('piEpochWorker')} #{w.worker}
                    {w.turn_in_flight ? ` · ${t('piEpochTurnInFlight')}` : ''}
                  </span>
                  <span className="flex items-center gap-1.5">
                    <span className="text-micro text-ink-muted" title={t('piEpochSurface')}>
                      {t('piEpochSurface')}
                    </span>
                    <StatusBadge
                      status={STATE_TONE[w.surface.state] ?? 'unknown'}
                      label={w.surface.state}
                    />
                    <span className="text-micro text-ink-muted" title={t('piEpochConfig')}>
                      {t('piEpochConfig')}
                    </span>
                    <StatusBadge
                      status={STATE_TONE[w.config.state] ?? 'unknown'}
                      label={w.config.state}
                    />
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-2 py-1 text-center text-micro text-ink-muted" role="status">
              {t('piEpochNoWorkers')}
            </p>
          )}
          {transitions.length > 0 && (
            <ul className="flex flex-col gap-0.5" aria-label={t('piEpochTransitions')}>
              {transitions.map((tr, i) => (
                <li key={`${tr.at_unix}-${i}`} className="flex items-center gap-1.5 text-micro text-ink-muted">
                  <RefreshCcw size={10} aria-hidden />
                  <span className="tabular-nums">{formatTime(new Date(tr.at_unix * 1000).toISOString())}</span>
                  <span className="truncate" title={tr.reason}>{tr.reason}</span>
                  {(tr.added.length > 0 || tr.removed.length > 0 || tr.changed.length > 0) && (
                    <span className="truncate">
                      +{tr.added.length} −{tr.removed.length} ~{tr.changed.length}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <p className="px-2 py-3 text-center text-meta text-ink-muted" role="status">
          {channel === 'admin-required'
            ? t('requiresAdminPermission')
            : channel === 'error'
              ? t('piEpochDigestUnavailable')
              : t('probing')}
        </p>
      )}
      <p className="mt-1 text-micro text-ink-muted">{status.lastFetchedAt ? formatTime(status.lastFetchedAt) : ''}</p>
    </OpsCard>
  );
}
