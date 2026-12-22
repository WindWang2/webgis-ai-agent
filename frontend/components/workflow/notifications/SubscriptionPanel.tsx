'use client';

import { useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  createNotificationSubscription,
  deleteNotificationSubscription,
  listNotificationSubscriptions,
  listSubscriptionDeliveries,
  redeliverNotificationDelivery,
  updateNotificationSubscription,
  type NotificationDeliveryWire,
  type NotificationSubscriptionWire,
  type NotificationType,
  type Severity,
} from '@/lib/workflow/governance';
import { describeApiError } from '@/lib/api/transport';
import { DeliveryHealthPanel } from './DeliveryHealthPanel';

/**
 * 通知出站订阅管理（ADR-0356 WP5）：订阅的创建（握手门控）/启停/删除/
 * 密钥轮换 + 投递历史（结果与原因码）+ 手动重投。
 *
 * 纪律：
 * - 明文密钥仅在创建/轮换响应出现一次——显示后即丢弃，绝不入列表态；
 * - 全控件原生键盘可达（input/checkbox/button），aria-live 播报结果；
 * - email_digest 渠道未实现——如实说明（仓库无邮件发送基建）；
 * - i18n 静态键映射（ADR-0330 动态键棘轮：本目录禁拼接）。
 */

const TYPE_KEYS: Record<NotificationType, string> = {
  budget_threshold_exceeded: 'notifications.type_budget_threshold_exceeded',
  sla_breached: 'notifications.type_sla_breached',
  sla_recovered: 'notifications.type_sla_recovered',
  template_version_available: 'notifications.type_template_version_available',
};
const ALL_TYPES: NotificationType[] = [
  'budget_threshold_exceeded', 'sla_breached', 'sla_recovered', 'template_version_available',
];

const SEVERITY_KEYS: Record<Severity, string> = {
  info: 'notifications.subscriptions.severity_info',
  warning: 'notifications.subscriptions.severity_warning',
  critical: 'notifications.subscriptions.severity_critical',
};
const ALL_SEVERITIES: Severity[] = ['info', 'warning', 'critical'];

const STATE_KEYS: Record<string, string> = {
  verified: 'notifications.subscriptions.state_verified',
  pending: 'notifications.subscriptions.state_pending',
  failed: 'notifications.subscriptions.state_failed',
};

export function SubscriptionPanel({ projectId }: { projectId: string }) {
  const t = useT('workflowSchedule');
  const [items, setItems] = useState<NotificationSubscriptionWire[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [secretRevealed, setSecretRevealed] = useState<string | null>(null);
  const [urlInput, setUrlInput] = useState('');
  const [typeSel, setTypeSel] = useState<Set<NotificationType>>(new Set());
  const [sevSel, setSevSel] = useState<Set<Severity>>(new Set());
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [deliveries, setDeliveries] = useState<Record<string, NotificationDeliveryWire[]>>({});

  const fail = (err: unknown) => setNote(describeApiError(err, '订阅请求失败'));

  const load = async () => {
    setBusy(true);
    setNote('');
    try {
      const resp = await listNotificationSubscriptions(projectId);
      setItems(resp.items);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const toggleSet = <T,>(set: Set<T>, value: T): Set<T> => {
    const next = new Set(set);
    if (next.has(value)) {
      next.delete(value);
    } else {
      next.add(value);
    }
    return next;
  };

  const create = async () => {
    if (busy || !urlInput.trim()) return;
    setBusy(true);
    setNote('');
    setSecretRevealed(null);
    try {
      const resp = await createNotificationSubscription(projectId, {
        target_url: urlInput.trim(),
        event_types: Array.from(typeSel),
        severities: Array.from(sevSel),
      });
      if (resp.secret) setSecretRevealed(resp.secret);
      setUrlInput('');
      setTypeSel(new Set());
      setSevSel(new Set());
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const mutate = async (id: string, body: Parameters<typeof updateNotificationSubscription>[2]) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await updateNotificationSubscription(projectId, id, body);
      if (resp.secret) setSecretRevealed(resp.secret);
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      await deleteNotificationSubscription(projectId, id);
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const expandDeliveries = async (id: string) => {
    if (expandedId === id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(id);
    try {
      const resp = await listSubscriptionDeliveries(projectId, id, { limit: 20 });
      setDeliveries((prev) => ({ ...prev, [id]: resp.items }));
    } catch (err) {
      fail(err);
    }
  };

  const redeliver = async (deliveryId: string, subscriptionId: string) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      await redeliverNotificationDelivery(projectId, deliveryId);
      const resp = await listSubscriptionDeliveries(projectId, subscriptionId, { limit: 20 });
      setDeliveries((prev) => ({ ...prev, [subscriptionId]: resp.items }));
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-1.5 border-t border-[var(--theme-border)] pt-2" data-testid="wf-subscriptions-panel">
      <div className="flex flex-wrap items-center gap-1.5">
        <p className="text-[13px] font-semibold text-[var(--theme-text-primary)]">
          {t('notifications.subscriptions.title')}
        </p>
        <button
          type="button"
          data-testid="wf-subscriptions-load"
          disabled={busy}
          onClick={() => void load()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
        >
          {t('notifications.subscriptions.load')}
        </button>
      </div>

      <p className="text-[10px] opacity-60" data-testid="wf-subscriptions-email-note">
        {t('notifications.subscriptions.emailNote')}
      </p>

      {/* 创建表单——原生控件键盘可达 */}
      <fieldset className="space-y-1 rounded-sm border border-[var(--theme-border)] p-1.5">
        <input
          type="url"
          aria-label={t('notifications.subscriptions.urlAria')}
          data-testid="wf-subscription-url-input"
          value={urlInput}
          onChange={(e) => setUrlInput(e.target.value)}
          placeholder={t('notifications.subscriptions.urlPlaceholder')}
          className="w-full rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 font-mono text-[11px]"
        />
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] opacity-60">{t('notifications.subscriptions.typesLegend')}</span>
          {ALL_TYPES.map((nt) => (
            <label key={nt} className="flex items-center gap-0.5 text-[11px]">
              <input
                type="checkbox"
                data-testid={`wf-subscription-type-${nt}`}
                checked={typeSel.has(nt)}
                onChange={() => setTypeSel((prev) => toggleSet(prev, nt))}
              />
              <span className="opacity-80">{t(TYPE_KEYS[nt])}</span>
            </label>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] opacity-60">{t('notifications.subscriptions.severitiesLegend')}</span>
          {ALL_SEVERITIES.map((sv) => (
            <label key={sv} className="flex items-center gap-0.5 text-[11px]">
              <input
                type="checkbox"
                data-testid={`wf-subscription-severity-${sv}`}
                checked={sevSel.has(sv)}
                onChange={() => setSevSel((prev) => toggleSet(prev, sv))}
              />
              <span className="opacity-80">{t(SEVERITY_KEYS[sv])}</span>
            </label>
          ))}
        </div>
        <button
          type="button"
          data-testid="wf-subscription-create"
          disabled={busy || !urlInput.trim()}
          onClick={() => void create()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
        >
          {busy ? t('notifications.subscriptions.creating') : t('notifications.subscriptions.create')}
        </button>
      </fieldset>

      {secretRevealed && (
        <p
          className="rounded-sm border border-[var(--theme-warning,#b7791f)] bg-[var(--theme-surface-raised)] px-1.5 py-1 font-mono text-[11px] break-all"
          data-testid="wf-subscription-secret"
        >
          {t('notifications.subscriptions.secretOnce', { secret: secretRevealed })}
        </p>
      )}

      {items && (
        items.length === 0 ? (
          <p className="text-[11px] opacity-60" data-testid="wf-subscriptions-empty">
            {t('notifications.subscriptions.empty')}
          </p>
        ) : (
          <ul aria-label={t('notifications.subscriptions.listAria')} className="space-y-1" data-testid="wf-subscriptions-list">
            {items.map((s) => (
              <li key={s.id} data-testid={`wf-subscription-row-${s.id}`}
                className="rounded-sm border border-[var(--theme-border)] px-1.5 py-1">
                <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                  <span className="opacity-85 break-all">{s.target_url}</span>
                  <span data-testid={`wf-subscription-state-${s.id}`} className="opacity-70">
                    {t(STATE_KEYS[s.handshake_state] ?? STATE_KEYS.pending)}
                  </span>
                  <span data-testid={`wf-subscription-enabled-${s.id}`} className="opacity-70">
                    {s.enabled
                      ? t('notifications.subscriptions.enabledOn')
                      : t('notifications.subscriptions.enabledOff')}
                  </span>
                  <button
                    type="button"
                    data-testid={`wf-subscription-toggle-${s.id}`}
                    aria-label={t('notifications.subscriptions.toggleAria')}
                    disabled={busy}
                    onClick={() => void mutate(s.id, { enabled: !s.enabled })}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
                  >
                    {s.enabled
                      ? t('notifications.subscriptions.enabledOff')
                      : t('notifications.subscriptions.enabledOn')}
                  </button>
                  <button
                    type="button"
                    data-testid={`wf-subscription-rotate-${s.id}`}
                    aria-label={t('notifications.subscriptions.rotateAria')}
                    disabled={busy}
                    onClick={() => void mutate(s.id, { rotate_secret: true })}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
                  >
                    {t('notifications.subscriptions.rotate')}
                  </button>
                  <button
                    type="button"
                    data-testid={`wf-subscription-deliveries-${s.id}`}
                    aria-label={t('notifications.subscriptions.deliveriesAria')}
                    onClick={() => void expandDeliveries(s.id)}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] hover:bg-[var(--theme-surface-raised)]"
                  >
                    {t('notifications.subscriptions.deliveries')}
                  </button>
                  <button
                    type="button"
                    data-testid={`wf-subscription-delete-${s.id}`}
                    aria-label={t('notifications.subscriptions.deleteAria')}
                    disabled={busy}
                    onClick={() => void remove(s.id)}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] text-[var(--theme-danger,#c53030)] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
                  >
                    {t('notifications.subscriptions.delete')}
                  </button>
                </div>
                {expandedId === s.id && (
                  <ul className="mt-1 space-y-0.5 border-t border-[var(--theme-border)] pt-1" data-testid={`wf-deliveries-${s.id}`}>
                    {(deliveries[s.id] ?? []).length === 0 ? (
                      <li className="text-[10px] opacity-60">{t('notifications.subscriptions.deliveryEmpty')}</li>
                    ) : (
                      (deliveries[s.id] ?? []).map((d) => (
                        <li key={d.id} data-testid={`wf-delivery-row-${d.id}`}
                          className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] opacity-85">
                          <span>{d.status}</span>
                          <span className="opacity-70">{d.last_reason_code ?? '—'}</span>
                          <span className="opacity-70">×{d.attempt_count}</span>
                          <span className="opacity-50">{d.created_at}</span>
                          {(d.status === 'failed' || d.status === 'success' || d.status === 'delivering' || d.status === 'retrying') && (
                            <button
                              type="button"
                              data-testid={`wf-delivery-redeliver-${d.id}`}
                              aria-label={t('notifications.subscriptions.redeliverAria')}
                              disabled={busy}
                              onClick={() => void redeliver(d.id, s.id)}
                              className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[10px] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
                            >
                              {t('notifications.subscriptions.redeliver')}
                            </button>
                          )}
                        </li>
                      ))
                    )}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        )
      )}

      <p aria-live="polite" data-testid="wf-subscriptions-note" className="text-xs opacity-70">
        {note || ''}
      </p>

      {/* ADR-0359 WP4：投递健康区（只读、按需加载）。 */}
      <DeliveryHealthPanel projectId={projectId} />
    </div>
  );
}

export default SubscriptionPanel;
