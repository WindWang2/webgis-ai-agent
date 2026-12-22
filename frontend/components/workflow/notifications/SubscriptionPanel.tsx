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
  type SubscriptionChannel,
} from '@/lib/workflow/governance';
import { describeApiError } from '@/lib/api/transport';
import { DeliveryHealthPanel } from './DeliveryHealthPanel';

/**
 * 通知出站订阅管理（ADR-0356 WP5）：订阅的创建（握手门控）/启停/删除/
 * 密钥轮换 + 投递历史（结果与原因码）+ 手动重投。
 *
 * 纪律：
 * - 明文密钥仅在创建/轮换响应出现一次——显示后即丢弃，绝不入列表态；
 * - 全控件原生键盘可达（input/select/checkbox/button），aria-live 播报结果；
 * - 渠道选择器（ADR-0361）：五渠道各按自身字段渲染——IM 渠道为官方主机
 *   URL + 可选加签密钥；email_digest 为收件人/摘要节奏（无 URL 语义）；
 *   渠道配置回显一律取掩码投影（sign_key_masked），任何接口不回显明文；
 * - i18n 静态键映射（ADR-0330 动态键棘轮：本目录禁拼接）。
 */

const CHANNEL_KEYS: Record<SubscriptionChannel, string> = {
  webhook: 'notifications.subscriptions.channel_webhook',
  dingtalk: 'notifications.subscriptions.channel_dingtalk',
  feishu: 'notifications.subscriptions.channel_feishu',
  wecom: 'notifications.subscriptions.channel_wecom',
  email_digest: 'notifications.subscriptions.channel_email_digest',
};
const ALL_CHANNELS: SubscriptionChannel[] = [
  'webhook', 'dingtalk', 'feishu', 'wecom', 'email_digest',
];
/** 需要「加签密钥」输入的 IM 渠道（官方机器人安全设置里的签名密钥）。 */
const SIGN_KEY_CHANNELS: SubscriptionChannel[] = ['dingtalk', 'feishu'];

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
  const [channelSel, setChannelSel] = useState<SubscriptionChannel>('webhook');
  const [signKeyInput, setSignKeyInput] = useState('');
  const [recipientsInput, setRecipientsInput] = useState('');
  const [cadenceSel, setCadenceSel] = useState<'daily' | 'weekly'>('daily');
  const [subjectPrefixInput, setSubjectPrefixInput] = useState('');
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
    if (busy) return;
    const isEmail = channelSel === 'email_digest';
    if (!isEmail && !urlInput.trim()) return;
    if (isEmail && !recipientsInput.trim()) return;
    setBusy(true);
    setNote('');
    setSecretRevealed(null);
    try {
      const body: Parameters<typeof createNotificationSubscription>[1] = {
        channel: channelSel,
        event_types: Array.from(typeSel),
        severities: Array.from(sevSel),
      };
      if (isEmail) {
        body.target_url = '';
        body.channel_config = {
          recipients: recipientsInput
            .split(/[,;，；]\s*/)
            .map((r) => r.trim())
            .filter(Boolean),
          cadence: cadenceSel,
          ...(subjectPrefixInput.trim()
            ? { subject_prefix: subjectPrefixInput.trim() }
            : {}),
        };
      } else {
        body.target_url = urlInput.trim();
        if (SIGN_KEY_CHANNELS.includes(channelSel) && signKeyInput.trim()) {
          body.channel_config = { sign_key: signKeyInput.trim() };
        }
      }
      const resp = await createNotificationSubscription(projectId, body);
      if (resp.secret) setSecretRevealed(resp.secret);
      setUrlInput('');
      setSignKeyInput('');
      setRecipientsInput('');
      setSubjectPrefixInput('');
      setCadenceSel('daily');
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
        {t('notifications.subscriptions.channelsNote')}
      </p>

      {/* 创建表单——原生控件键盘可达；渠道选择器按渠道渲染各自字段 */}
      <fieldset className="space-y-1 rounded-sm border border-[var(--theme-border)] p-1.5">
        <label className="flex items-center gap-1 text-[11px]">
          <span className="opacity-60">{t('notifications.subscriptions.channelLabel')}</span>
          <select
            aria-label={t('notifications.subscriptions.channelLabel')}
            data-testid="wf-subscription-channel-select"
            value={channelSel}
            onChange={(e) => setChannelSel(e.target.value as SubscriptionChannel)}
            className="rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1 py-0.5 text-[11px]"
          >
            {ALL_CHANNELS.map((ch) => (
              <option key={ch} value={ch}>{t(CHANNEL_KEYS[ch])}</option>
            ))}
          </select>
        </label>
        {channelSel !== 'email_digest' ? (
          <input
            type="url"
            aria-label={t('notifications.subscriptions.urlAria')}
            data-testid="wf-subscription-url-input"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            placeholder={t('notifications.subscriptions.urlPlaceholder')}
            className="w-full rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 font-mono text-[11px]"
          />
        ) : (
          <p className="text-[10px] opacity-60" data-testid="wf-subscription-email-url-note">
            {t('notifications.subscriptions.emailUrlNote')}
          </p>
        )}
        {SIGN_KEY_CHANNELS.includes(channelSel) && (
          <input
            type="password"
            aria-label={t('notifications.subscriptions.signKeyAria')}
            data-testid="wf-subscription-signkey-input"
            value={signKeyInput}
            onChange={(e) => setSignKeyInput(e.target.value)}
            placeholder={t('notifications.subscriptions.signKeyPlaceholder')}
            autoComplete="off"
            className="w-full rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 font-mono text-[11px]"
          />
        )}
        {channelSel === 'email_digest' && (
          <>
            <input
              type="text"
              aria-label={t('notifications.subscriptions.recipientsAria')}
              data-testid="wf-subscription-recipients-input"
              value={recipientsInput}
              onChange={(e) => setRecipientsInput(e.target.value)}
              placeholder={t('notifications.subscriptions.recipientsPlaceholder')}
              className="w-full rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 font-mono text-[11px]"
            />
            <label className="flex items-center gap-1 text-[11px]">
              <span className="opacity-60">{t('notifications.subscriptions.cadenceLabel')}</span>
              <select
                aria-label={t('notifications.subscriptions.cadenceLabel')}
                data-testid="wf-subscription-cadence-select"
                value={cadenceSel}
                onChange={(e) => setCadenceSel(e.target.value === 'weekly' ? 'weekly' : 'daily')}
                className="rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1 py-0.5 text-[11px]"
              >
                <option value="daily">{t('notifications.subscriptions.cadence_daily')}</option>
                <option value="weekly">{t('notifications.subscriptions.cadence_weekly')}</option>
              </select>
            </label>
            <input
              type="text"
              aria-label={t('notifications.subscriptions.subjectPrefixAria')}
              data-testid="wf-subscription-subjectprefix-input"
              value={subjectPrefixInput}
              onChange={(e) => setSubjectPrefixInput(e.target.value)}
              className="w-full rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 font-mono text-[11px]"
            />
          </>
        )}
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
          disabled={busy || (channelSel === 'email_digest'
            ? !recipientsInput.trim()
            : !urlInput.trim())}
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
                  <span
                    data-testid={`wf-subscription-channel-${s.id}`}
                    className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[10px] opacity-85"
                  >
                    {t(CHANNEL_KEYS[s.channel] ?? CHANNEL_KEYS.webhook)}
                  </span>
                  {s.channel === 'email_digest' && s.channel_config_masked && (
                    <span data-testid={`wf-subscription-config-${s.id}`} className="opacity-70">
                      {t('notifications.subscriptions.maskRecipients', {
                        count: (s.channel_config_masked.recipients ?? []).length,
                        cadence: s.channel_config_masked.cadence === 'weekly'
                          ? t('notifications.subscriptions.cadence_weekly')
                          : t('notifications.subscriptions.cadence_daily'),
                      })}
                    </span>
                  )}
                  {s.channel_config_masked?.sign_key_masked && (
                    <span data-testid={`wf-subscription-config-${s.id}`} className="opacity-70">
                      {t('notifications.subscriptions.maskSignKey', {
                        key: s.channel_config_masked.sign_key_masked,
                      })}
                    </span>
                  )}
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
