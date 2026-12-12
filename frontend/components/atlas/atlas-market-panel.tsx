'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  createAtlasTemplateVersion,
  deprecateAtlasTemplate,
  listAtlasMarketplace,
  listAtlasTemplateVersions,
  publishAtlasTemplate,
  subscribeAtlasTemplate,
  type AtlasTemplateV5Wire,
} from '@/lib/api/atlas-jobs';
import {
  listTemplateSubscriptions,
  updateTemplateSubscription,
  upgradeTemplateSubscription,
  type TemplateSubscriptionWire,
} from '@/lib/workflow/governance';
import { describeApiError } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';

/** 共享可见域词表（ADR-0338 WP2；与后端 VISIBILITIES 闭合一致）。 */
const VISIBILITIES = ['project', 'org'] as const;

/** 可见域 → i18n 键（静态映射表；i18n 动态键棘轮 ADR-0336 WP10 同款纪律）。 */
const VISIBILITY_KEYS: Record<string, 'market.visibility_project' | 'market.visibility_org' | 'market.visibility_private'> = {
  project: 'market.visibility_project',
  org: 'market.visibility_org',
  private: 'market.visibility_private',
};

/**
 * 图集模板市场面板（ADR-0338 WP1/WP2）：三段式——
 * ① 我的模板发布/弃用/建版本（版本化）；② 市场列表（订阅方项目视角，
 * project/org 两域并集）+ 版本选择；③ 订阅（复制为私有新族 v1）。
 * 全部动作键盘可达（原生 button/select），状态 aria-live 播报。
 */
export function AtlasMarketPanel() {
  const t = useT('atlasGrid');
  const projectInputId = useId();
  const statusId = useId();
  const [projectId, setProjectId] = useState('');
  const [market, setMarket] = useState<AtlasTemplateV5Wire[]>([]);
  const [versions, setVersions] = useState<Record<string, AtlasTemplateV5Wire[]>>({});
  const [pickedVersion, setPickedVersion] = useState<Record<string, number>>({});
  const [visibility, setVisibility] = useState<string>('org');
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const [subscriptions, setSubscriptions] = useState<TemplateSubscriptionWire[]>([]);

  const loadMarket = async () => {
    const pid = projectId.trim();
    if (!pid) return;
    const { ownerToken } = getSessionIdentity();
    setBusy('market');
    setNote('');
    try {
      const resp = await listAtlasMarketplace(pid, { ownerToken });
      setMarket(resp.templates);
      if (resp.templates.length === 0) setNote(t('market.empty'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const loadVersions = async (templateId: string) => {
    const { ownerToken } = getSessionIdentity();
    try {
      const resp = await listAtlasTemplateVersions(templateId, { ownerToken });
      setVersions((prev) => ({ ...prev, [templateId]: resp.versions }));
    } catch {
      // fail-open：版本清单不可得 → 订阅缺省最新版
    }
  };

  const publish = async (templateId: string) => {
    if (busy) return;
    setBusy(`publish-${templateId}`);
    setNote('');
    try {
      await publishAtlasTemplate(templateId, { visibility });
      setNote(t('market.publishedNote'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const deprecate = async (templateId: string) => {
    if (busy) return;
    setBusy(`deprecate-${templateId}`);
    setNote('');
    try {
      await deprecateAtlasTemplate(templateId);
      setNote(t('market.deprecatedNote'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const newVersion = async (templateId: string) => {
    if (busy) return;
    const base = (versions[templateId] ?? []).at(-1);
    const source = base ?? null;
    if (!source) return;
    setBusy(`version-${templateId}`);
    setNote('');
    try {
      await createAtlasTemplateVersion(templateId, {
        policy: source.policy,
        change_note: t('market.versionFrom', { version: source.version ?? 1 }),
      });
      await loadVersions(templateId);
      setNote(t('market.versionedNote'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const subscribe = async (templateId: string) => {
    const pid = projectId.trim();
    if (busy || !pid) return;
    setBusy(`subscribe-${templateId}`);
    setNote('');
    try {
      const version = pickedVersion[templateId];
      await subscribeAtlasTemplate(templateId, {
        target_project_id: pid,
        ...(version ? { version } : {}),
      });
      setNote(t('market.subscribedNote'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  // ── ADR-0341 WP1/WP6：订阅跟踪（latest/pinned × opt-in 自动升级）──
  const loadSubscriptions = async () => {
    const pid = projectId.trim();
    if (!pid) return;
    setBusy('subs');
    setNote('');
    try {
      const resp = await listTemplateSubscriptions(pid, { domain: 'atlas' });
      setSubscriptions(resp.subscriptions);
      if (resp.subscriptions.length === 0) setNote(t('market.trackingEmpty'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const toggleTracking = async (sub: TemplateSubscriptionWire) => {
    if (busy) return;
    setBusy(`tracking-${sub.id}`);
    setNote('');
    try {
      const next = sub.tracking === 'latest' ? 'pinned' : 'latest';
      const updated = await updateTemplateSubscription(projectId.trim(), sub.id, {
        tracking: next,
        ...(next === 'latest' ? { auto_upgrade: sub.auto_upgrade } : {}),
      });
      setSubscriptions((prev) => prev.map((r) => (r.id === sub.id ? { ...r, ...updated } : r)));
      setNote(next === 'latest' ? t('market.trackingLatestNote') : t('market.trackingPinnedNote'));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const toggleAutoUpgrade = async (sub: TemplateSubscriptionWire) => {
    if (busy) return;
    setBusy(`auto-${sub.id}`);
    setNote('');
    try {
      const updated = await updateTemplateSubscription(projectId.trim(), sub.id, {
        auto_upgrade: !sub.auto_upgrade,
      });
      setSubscriptions((prev) => prev.map((r) => (r.id === sub.id ? { ...r, ...updated } : r)));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  const upgrade = async (sub: TemplateSubscriptionWire) => {
    if (busy) return;
    setBusy(`upgrade-${sub.id}`);
    setNote('');
    try {
      const result = await upgradeTemplateSubscription(projectId.trim(), sub.id);
      await loadSubscriptions();
      // 先重载后播报（loadSubscriptions 会清 note）。
      setNote(t('market.upgradedNote', { version: result.version ?? '' }));
    } catch (err) {
      setNote(describeApiError(err, t('market.errors.fallback')));
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="space-y-2 border-t border-edge-subtle pt-2" data-testid="atlas-market-panel">
      <p className="text-micro font-semibold text-ink">{t('market.title')}</p>

      <div className="flex flex-wrap items-center gap-1.5">
        <label className="flex items-center gap-1 text-caption" htmlFor={projectInputId}>
          <span className="text-ink-muted">{t('market.projectLabel')}</span>
          <input
            id={projectInputId}
            type="text"
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
            className="w-44 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
            aria-label={t('market.projectLabel')}
          />
        </label>
        <label className="flex items-center gap-1 text-caption">
          <span className="text-ink-muted">{t('market.visibilityLabel')}</span>
          <select
            value={visibility}
            onChange={(e) => setVisibility(e.target.value)}
            className="rounded-sm border border-edge-subtle bg-surface-raised px-1 py-0.5 text-caption text-ink"
            aria-label={t('market.visibilityLabel')}
          >
            {VISIBILITIES.map((v) => (
              <option key={v} value={v}>{t(VISIBILITY_KEYS[v])}</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          data-testid="atlas-market-load"
          disabled={busy === 'market' || !projectId.trim()}
          onClick={() => void loadMarket()}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
        >
          {t('market.load')}
        </button>
      </div>

      {market.length > 0 && (
        <ul aria-label={t('market.listAria')} className="space-y-1" data-testid="atlas-market-list">
          {market.map((tpl) => {
            const rows = versions[tpl.id];
            const picked = pickedVersion[tpl.id];
            return (
              <li
                key={tpl.id}
                className="space-y-1 rounded-sm bg-surface-overlay px-2 py-1.5 text-caption text-ink-secondary"
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="min-w-0 flex-1 truncate font-medium text-ink" data-testid={`atlas-market-name-${tpl.id}`}>
                    {tpl.name}
                    <span className="ml-1 font-mono text-micro text-ink-muted">
                      v{tpl.version ?? '?'} · {t(VISIBILITY_KEYS[tpl.visibility || 'private'] ?? VISIBILITY_KEYS.private)}
                    </span>
                  </span>
                  <button
                    type="button"
                    data-testid={`atlas-market-versions-${tpl.id}`}
                    onClick={() => void loadVersions(tpl.id)}
                    className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised"
                  >
                    {t('market.versions')}
                  </button>
                  <button
                    type="button"
                    data-testid={`atlas-market-publish-${tpl.id}`}
                    disabled={Boolean(busy)}
                    onClick={() => void publish(tpl.id)}
                    className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
                  >
                    {t('market.publish')}
                  </button>
                  <button
                    type="button"
                    data-testid={`atlas-market-deprecate-${tpl.id}`}
                    disabled={Boolean(busy)}
                    onClick={() => void deprecate(tpl.id)}
                    className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
                  >
                    {t('market.deprecate')}
                  </button>
                  <button
                    type="button"
                    data-testid={`atlas-market-subscribe-${tpl.id}`}
                    disabled={Boolean(busy) || !projectId.trim()}
                    onClick={() => void subscribe(tpl.id)}
                    className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink hover:bg-surface-raised disabled:opacity-40"
                  >
                    {t('market.subscribe')}
                  </button>
                </div>
                {rows && rows.length > 0 && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-micro text-ink-muted">{t('market.versionPickLabel')}</span>
                    <select
                      value={picked ?? ''}
                      onChange={(e) => setPickedVersion((prev) => {
                        const next = { ...prev };
                        if (e.target.value) next[tpl.id] = Number(e.target.value);
                        else delete next[tpl.id];
                        return next;
                      })}
                      aria-label={t('market.versionPickLabel')}
                      data-testid={`atlas-market-version-pick-${tpl.id}`}
                      className="rounded-sm border border-edge-subtle bg-surface-raised px-1 py-0.5 text-micro text-ink"
                    >
                      <option value="">{t('market.versionLatest')}</option>
                      {rows.map((row) => (
                        <option key={row.id} value={row.version ?? ''}>
                          v{row.version}{row.is_latest ? ' ·' : ''}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      data-testid={`atlas-market-new-version-${tpl.id}`}
                      disabled={Boolean(busy)}
                      onClick={() => void newVersion(tpl.id)}
                      className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
                    >
                      {t('market.newVersion')}
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {/* ADR-0341 WP1/WP6：跟踪 / 固定 开关 + 可用新版本提示 + 升级 */}
      <div className="space-y-1 border-t border-edge-subtle pt-1.5">
        <div className="flex items-center gap-1.5">
          <p className="text-micro font-semibold text-ink">{t('market.trackingTitle')}</p>
          <button
            type="button"
            data-testid="atlas-market-subs-load"
            disabled={Boolean(busy) || !projectId.trim()}
            onClick={() => void loadSubscriptions()}
            className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
          >
            {t('market.load')}
          </button>
        </div>
        {subscriptions.length > 0 && (
          <ul aria-label={t('market.trackingListAria')} className="space-y-1" data-testid="atlas-market-subs">
            {subscriptions.map((sub) => (
              <li key={sub.id} className="flex flex-wrap items-center gap-1.5 rounded-sm bg-surface-overlay px-2 py-1 text-micro text-ink-secondary">
                <span className="font-mono" data-testid={`atlas-market-sub-state-${sub.id}`}>
                  {sub.tracking === 'latest' ? t('market.trackingLatest') : t('market.trackingPinned')}
                  {sub.auto_upgrade ? ` · ${t('market.trackingAuto')}` : ''}
                </span>
                {sub.version_available && (
                  <span className="rounded-pill bg-[var(--theme-accent)] px-1.5 py-0.5 font-medium text-[var(--theme-bg)]"
                    data-testid={`atlas-market-sub-available-${sub.id}`}>
                    {t('market.newVersionBadge', { version: sub.upstream_version ?? '' })}
                  </span>
                )}
                <button
                  type="button"
                  data-testid={`atlas-market-sub-toggle-${sub.id}`}
                  disabled={Boolean(busy)}
                  onClick={() => void toggleTracking(sub)}
                  className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink hover:bg-surface-raised disabled:opacity-40"
                >
                  {sub.tracking === 'latest' ? t('market.trackingToPinned') : t('market.trackingToLatest')}
                </button>
                <button
                  type="button"
                  data-testid={`atlas-market-sub-auto-${sub.id}`}
                  disabled={Boolean(busy)}
                  onClick={() => void toggleAutoUpgrade(sub)}
                  className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
                >
                  {sub.auto_upgrade ? t('market.trackingAutoOff') : t('market.trackingAutoOn')}
                </button>
                {sub.version_available && (
                  <button
                    type="button"
                    data-testid={`atlas-market-sub-upgrade-${sub.id}`}
                    disabled={Boolean(busy)}
                    onClick={() => void upgrade(sub)}
                    className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink hover:bg-surface-raised disabled:opacity-40"
                  >
                    {t('market.upgrade')}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      <p id={statusId} aria-live="polite" data-testid="atlas-market-status"
        className="text-caption text-ink-muted">
        {note || ''}
      </p>
    </div>
  );
}
