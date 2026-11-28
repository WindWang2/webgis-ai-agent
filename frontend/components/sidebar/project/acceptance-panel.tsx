'use client';

/**
 * AcceptancePanel — 证据绑定的成图验收面板（GOAL-20261128-03 WP5）。
 *
 * 只读消费 `/chat/sessions/{sid}/cartography-acceptance`（与 Pi 工具
 * `webgis_map_acceptance_inspect` 同一服务面）。展示当前 revision 的
 * 分层四态（内容/版面/格式 × verified/blocking/degraded/unknown）、
 * 证据来源与过期提示；不新增第二验收真相，不提供写路径 —— 修复入口
 * 引导到既有 visual repair / 导出回执通道。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, CircleDashed, HelpCircle, RefreshCw, ShieldAlert } from 'lucide-react';

import { EmptyState } from '@/components/shared/empty-state';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { useT } from '@/lib/i18n/useT';
import {
  fetchAcceptance,
  type AcceptanceInspection,
  type AcceptanceItem,
  type AcceptanceLayerClass,
  type AcceptanceStatus,
} from '@/lib/api/cartography-acceptance';
import { isAbortError, parseApiErrorDetail } from '@/lib/workflow/recovery';

interface AcceptancePanelProps {
  sessionId?: string | null;
}

const STATUS_ICON: Record<AcceptanceStatus, typeof CheckCircle2> = {
  verified: CheckCircle2,
  blocking: ShieldAlert,
  degraded: AlertTriangle,
  unknown: CircleDashed,
};

const STATUS_CLASS: Record<AcceptanceStatus, string> = {
  verified: 'text-emerald-600 dark:text-emerald-400',
  blocking: 'text-red-600 dark:text-red-400',
  degraded: 'text-amber-600 dark:text-amber-400',
  unknown: 'text-neutral-500 dark:text-neutral-400',
};

export function AcceptancePanel({ sessionId }: AcceptancePanelProps) {
  const t = useT('acceptance');
  const [data, setData] = useState<AcceptanceInspection | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!sessionId) {
      setData(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    fetchAcceptance(sessionId)
      .then((body) => {
        if (!controller.signal.aborted) setData(body);
      })
      .catch((err: unknown) => {
        if (isAbortError(err) || controller.signal.aborted) return;
        setError(parseApiErrorDetail(err, t('error')));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [sessionId, tick]);

  const onRecheck = useCallback(() => setTick((v) => v + 1), []);

  const grouped = useMemo(() => {
    const byLayer: Record<AcceptanceLayerClass, AcceptanceItem[]> = {
      content: [],
      layout: [],
      format: [],
    };
    for (const item of data?.report.items ?? []) {
      (byLayer[item.layer] ??= []).push(item);
    }
    return byLayer;
  }, [data]);

  if (!sessionId) return null;

  if (loading && !data) {
    return <LoadingState label={t('loading')} />;
  }

  if (error) {
    return (
      <InlineNotice variant="error">
        <span>{t('error')}: {error}</span>
        <button
          type="button"
          className="ml-2 underline underline-offset-2"
          onClick={onRecheck}
        >
          {t('retry')}
        </button>
      </InlineNotice>
    );
  }

  if (!data || !data.report.items.length) {
    return <EmptyState icon={CircleDashed} title={t('empty')} />;
  }

  const summary = data.report.summary;

  return (
    <section aria-label={t('title')} className="space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold tracking-tight text-ink">
          {t('title')}
        </h3>
        <button
          type="button"
          className="inline-flex items-center gap-1 text-xs text-ink-secondary hover:text-ink"
          onClick={onRecheck}
          disabled={loading}
        >
          <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden />
          {t('retry')}
        </button>
      </div>
      <p className="text-xs text-ink-secondary">{t('description')}</p>

      {data.report.stale ? (
        <InlineNotice variant="warning">{t('summary.reportStale')}</InlineNotice>
      ) : null}

      <div className="flex flex-wrap gap-2 text-xs" role="status">
        <span className={STATUS_CLASS.verified}>
          <CheckCircle2 className="mr-1 inline size-3.5" aria-hidden />
          {t('summary.passing', { verified: summary.verified, total: summary.total })}
        </span>
        {summary.blocking > 0 ? (
          <span className={STATUS_CLASS.blocking}>
            <ShieldAlert className="mr-1 inline size-3.5" aria-hidden />
            {t('summary.blockingCount', { count: summary.blocking })}
          </span>
        ) : null}
        {summary.unknown > 0 ? (
          <span className={STATUS_CLASS.unknown}>
            <HelpCircle className="mr-1 inline size-3.5" aria-hidden />
            {t('summary.unknownCount', { count: summary.unknown })}
          </span>
        ) : null}
        {summary.stale > 0 && !data.report.stale ? (
          <span className={STATUS_CLASS.unknown}>{t('stale')}: {summary.stale}</span>
        ) : null}
      </div>

      {(['content', 'layout', 'format'] as AcceptanceLayerClass[]).map((layerClass) => {
        const items = grouped[layerClass];
        if (!items?.length) return null;
        return (
          <div key={layerClass} className="space-y-1">
            <h4 className="text-xs font-medium uppercase tracking-wide text-ink-secondary">
              {t(`layers.${layerClass}`)}
            </h4>
            <ul className="space-y-1">
              {items.map((item) => {
                const Icon = STATUS_ICON[item.status] ?? CircleDashed;
                const label = item.scope.layer_id
                  ? item.scope.layer_id
                  : item.scope.component_id
                    ? t(`layers.${item.layer}`) + ': ' + item.scope.component_id
                    : item.scope.format
                      ? t(`formats.${item.scope.format}`)
                      : item.id;
                return (
                  <li
                    key={item.id}
                    className="flex items-start gap-2 rounded-md px-2 py-1 text-xs"
                    title={item.stale ? t('staleTooltip') : item.observed || undefined}
                  >
                    <Icon className={`mt-0.5 size-3.5 shrink-0 ${STATUS_CLASS[item.status] ?? ''}`} aria-hidden />
                    <span className="min-w-0 flex-1">
                      <span className="font-medium text-ink">{label}</span>
                      <span className={`ml-1.5 ${STATUS_CLASS[item.status] ?? ''}`}>
                        {t(`status.${item.status}`)}
                      </span>
                      {item.stale ? (
                        <span className="ml-1 text-neutral-500">· <span data-stale>{t('stale')}</span></span>
                      ) : null}
                      {item.reason_code ? (
                        <span className="ml-1 text-ink-secondary">({item.reason_code})</span>
                      ) : null}
                      {item.observed ? (
                        <span className="block truncate text-ink-secondary" title={item.observed}>
                          {item.observed}
                        </span>
                      ) : null}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </section>
  );
}
