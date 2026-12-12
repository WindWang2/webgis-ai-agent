'use client';

import { useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  listWorkflowNotifications,
  markWorkflowNotificationRead,
  type NotificationType,
  type WorkflowNotificationWire,
} from '@/lib/workflow/governance';
import { describeApiError } from '@/lib/api/transport';

/**
 * 项目通知清单（ADR-0341 WP5/WP6）：typed 通知（预算阈值 / SLA 违约
 * / SLA 恢复 / 模板新版本）分页清单 + 类型过滤 + 已读标记（键盘可达，
 * aria-live 播报）。载荷引用式（id/版本等证据指针）。
 */
export function NotificationList({ projectId }: { projectId: string }) {
  const t = useT('workflowSchedule');
  const [items, setItems] = useState<WorkflowNotificationWire[] | null>(null);
  const [filter, setFilter] = useState<'all' | NotificationType>('all');
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = async (nextFilter: 'all' | NotificationType = filter, nextUnread = unreadOnly) => {
    setBusy(true);
    setNote('');
    try {
      const resp = await listWorkflowNotifications(projectId, {
        type: nextFilter === 'all' ? null : nextFilter,
        unreadOnly: nextUnread,
        limit: 20,
      });
      setItems(resp.items);
    } catch (err) {
      setNote(describeApiError(err, t('notifications.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const markRead = async (id: string) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      await markWorkflowNotificationRead(projectId, id);
      await load();
    } catch (err) {
      setNote(describeApiError(err, t('notifications.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  // 静态键映射表（i18n 动态键棘轮 ADR-0330 WP6-2：本目录禁拼接）。
  const TYPE_KEYS: Record<NotificationType, string> = {
    budget_threshold_exceeded: 'notifications.type_budget_threshold_exceeded',
    sla_breached: 'notifications.type_sla_breached',
    sla_recovered: 'notifications.type_sla_recovered',
    template_version_available: 'notifications.type_template_version_available',
  };
  const typeOptions: Array<{ value: 'all' | NotificationType; label: string }> = [
    { value: 'all', label: t('notifications.filter_all') },
    { value: 'budget_threshold_exceeded', label: t(TYPE_KEYS.budget_threshold_exceeded) },
    { value: 'sla_breached', label: t(TYPE_KEYS.sla_breached) },
    { value: 'sla_recovered', label: t(TYPE_KEYS.sla_recovered) },
    { value: 'template_version_available', label: t(TYPE_KEYS.template_version_available) },
  ];

  return (
    <div className="space-y-1.5" data-testid="wf-notifications-panel">
      <div className="flex flex-wrap items-center gap-1.5">
        <p className="text-[13px] font-semibold text-[var(--theme-text-primary)]">
          {t('notifications.title')}
        </p>
        <select
          aria-label={t('notifications.filterAria')}
          data-testid="wf-notifications-filter"
          value={filter}
          onChange={(e) => {
            const next = e.target.value as 'all' | NotificationType;
            setFilter(next);
            void load(next);
          }}
          className="rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1 py-0.5 text-xs"
        >
          {typeOptions.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
        <label className="flex items-center gap-1 text-xs">
          <input
            type="checkbox"
            data-testid="wf-notifications-unread"
            checked={unreadOnly}
            onChange={(e) => {
              setUnreadOnly(e.target.checked);
              void load(filter, e.target.checked);
            }}
          />
          <span className="opacity-70">{t('notifications.unreadOnly')}</span>
        </label>
        <button
          type="button"
          data-testid="wf-notifications-load"
          disabled={busy}
          onClick={() => void load()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
        >
          {t('notifications.load')}
        </button>
      </div>

      {items && (
        items.length === 0 ? (
          <p className="text-[11px] opacity-60" data-testid="wf-notifications-empty">
            {t('notifications.empty')}
          </p>
        ) : (
          <ul aria-label={t('notifications.listAria')} className="space-y-0.5" data-testid="wf-notifications-list">
            {items.map((n) => (
              <li key={n.id} className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                <span className={n.read_at ? 'opacity-50' : 'opacity-90 font-semibold'}
                  data-testid={`wf-notification-type-${n.id}`}>
                  {t(TYPE_KEYS[n.type])}
                </span>
                <span className="opacity-70">
                  {describeNotification(n, t)}
                </span>
                {!n.read_at && (
                  <button
                    type="button"
                    data-testid={`wf-notification-read-${n.id}`}
                    disabled={busy}
                    onClick={() => void markRead(n.id)}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
                  >
                    {t('notifications.markRead')}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )
      )}

      <p aria-live="polite" data-testid="wf-notifications-note"
        className="text-xs opacity-70">
        {note || ''}
      </p>
    </div>
  );
}

/** 载荷摘要（引用式证据指针的诚实投影）。 */
function describeNotification(
  n: WorkflowNotificationWire,
  t: (key: string, params?: Record<string, string | number | boolean | Date>) => string,
): string {
  const p = n.payload ?? {};
  if (n.type === 'budget_threshold_exceeded') {
    return t('notifications.lineBudget', {
      cost: formatMicro(Number(p.cost_micro_usd)),
      threshold: formatMicro(Number(p.threshold_micro_usd)),
    });
  }
  if (n.type === 'sla_breached' || n.type === 'sla_recovered') {
    const violations = Array.isArray(p.violations) ? p.violations.join(',') : '';
    return t(n.type === 'sla_breached' ? 'notifications.lineSlaBreached' : 'notifications.lineSlaRecovered', {
      violations: violations || '—',
    });
  }
  if (n.type === 'template_version_available') {
    return t('notifications.lineVersion', { version: String(p.new_version ?? '—') });
  }
  return '';
}

function formatMicro(micro: number): string {
  if (!Number.isFinite(micro)) return '—';
  return `$${(micro / 1_000_000).toFixed(4)}`;
}

export default NotificationList;
