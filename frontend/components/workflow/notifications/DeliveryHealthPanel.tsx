'use client';

import { useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  fetchDeliveryHealth,
  type DeliveryHealthWire,
} from '@/lib/workflow/governance';
import { describeApiError } from '@/lib/api/transport';

/**
 * 投递健康区（ADR-0359 WP4）：每订阅最近窗口投递的成功率（原生 SVG
 * 条形，role=img + aria-label）、最近一次失败的原因码、滞留的
 * 「投递中」行数、下次重试时间。只读面——按需加载（不自动请求，
 * 与订阅清单的 load 按钮同款交互）；全原生控件键盘可达；
 * i18n 静态键映射（ADR-0330 动态键棘轮：本目录禁拼接）。
 */

function pct(rate: number | null | undefined): string {
  if (rate == null) return '—';
  return `${Math.round(rate * 100)}%`;
}

function HealthBar({ rate, label }: { rate: number | null; label: string }) {
  const width = rate == null ? 0 : Math.max(0, Math.min(1, rate)) * 100;
  return (
    <svg
      viewBox="0 0 100 8"
      width="80"
      height="8"
      role="img"
      aria-label={label}
      data-testid="wf-health-bar"
      className="shrink-0"
    >
      <rect x="0" y="0" width="100" height="8" rx="2" className="fill-[var(--theme-border)]" />
      <rect
        x="0"
        y="0"
        width={width}
        height="8"
        rx="2"
        className={rate != null && rate >= 0.999 ? 'fill-[var(--theme-success,#2f855a)]' : 'fill-[var(--theme-info,#2b6cb0)]'}
      />
    </svg>
  );
}

export function DeliveryHealthPanel({ projectId }: { projectId: string }) {
  const t = useT('workflowSchedule');
  const [items, setItems] = useState<DeliveryHealthWire[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = async () => {
    setBusy(true);
    setNote('');
    try {
      const resp = await fetchDeliveryHealth(projectId, { window: 20 });
      setItems(resp.items);
    } catch (err) {
      setNote(describeApiError(err, '健康请求失败'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-1.5 border-t border-[var(--theme-border)] pt-2" data-testid="wf-health-panel">
      <div className="flex flex-wrap items-center gap-1.5">
        <p className="text-[13px] font-semibold text-[var(--theme-text-primary)]">
          {t('notifications.health.title')}
        </p>
        <button
          type="button"
          data-testid="wf-health-load"
          disabled={busy}
          onClick={() => void load()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
        >
          {busy ? t('notifications.health.loading') : t('notifications.health.load')}
        </button>
      </div>

      <p className="text-[10px] opacity-60">{t('notifications.health.windowNote')}</p>

      {items && (
        items.length === 0 ? (
          <p className="text-[11px] opacity-60" data-testid="wf-health-empty">
            {t('notifications.health.empty')}
          </p>
        ) : (
          <ul aria-label={t('notifications.health.listAria')} className="space-y-1" data-testid="wf-health-list">
            {items.map((h) => (
              <li key={h.subscription_id} data-testid={`wf-health-row-${h.subscription_id}`}
                className="rounded-sm border border-[var(--theme-border)] px-1.5 py-1">
                <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                  <span
                    data-testid={`wf-health-channel-${h.subscription_id}`}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[10px] opacity-85"
                  >
                    {h.channel || 'webhook'}
                  </span>
                  <span className="opacity-85 break-all">{h.target_url}</span>
                  <HealthBar
                    rate={h.success_rate ?? null}
                    label={t('notifications.health.rateAria', { rate: pct(h.success_rate) })}
                  />
                  <span data-testid={`wf-health-rate-${h.subscription_id}`} className="opacity-85">
                    {h.success_rate == null
                      ? t('notifications.health.noDeliveries')
                      : `${t('notifications.health.successRate')} ${pct(h.success_rate)}`}
                  </span>
                  <span data-testid={`wf-health-failure-${h.subscription_id}`} className="opacity-70">
                    {h.last_failure_reason
                      ? `${t('notifications.health.lastFailure')} ${h.last_failure_reason}`
                      : t('notifications.health.noFailure')}
                  </span>
                  {h.stuck_delivering > 0 && (
                    <span
                      data-testid={`wf-health-stuck-${h.subscription_id}`}
                      className="rounded-pill border border-[var(--theme-warning,#b7791f)] px-1.5 py-0.5 text-[10px]"
                    >
                      {t('notifications.health.stuck', { count: h.stuck_delivering })}
                    </span>
                  )}
                  <span data-testid={`wf-health-retry-${h.subscription_id}`} className="opacity-70">
                    {h.next_retry_at
                      ? `${t('notifications.health.nextRetry')} ${h.next_retry_at}`
                      : t('notifications.health.noRetry')}
                  </span>
                </div>
              </li>
            ))}
          </ul>
        )
      )}

      <p aria-live="polite" data-testid="wf-health-note" className="text-xs opacity-70">
        {note || ''}
      </p>
    </div>
  );
}

export default DeliveryHealthPanel;
