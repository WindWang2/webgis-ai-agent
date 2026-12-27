'use client';

/**
 * AcceptancePanel — 证据绑定的成图验收面板（GOAL-20261128-03 WP5 +
 * GOAL-20261129-04 WP5 可操作化）。
 *
 * 只读消费 `/chat/sessions/{sid}/cartography-acceptance`（与 Pi 工具
 * `webgis_map_acceptance_inspect` 同一服务面）。展示当前 revision 的
 * 分层四态（内容/版面/格式 × verified/blocking/degraded/unknown）、
 * 证据来源与过期提示；修复事务区（GOAL-20261129-04）：验收 finding →
 * 修复候选（plan）→ before/after 预览 → 用户批准应用 / 否决 → 重检。
 * requires_user 候选必须两步确认（先「应用」再「确认执行」），绝不
 * 默认同意；预览零持久修改；应用结果如实显示部分状态并引导重检验收。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, CircleDashed, HelpCircle, RefreshCw, ShieldAlert, Wrench } from 'lucide-react';

import { EmptyState } from '@/components/shared/empty-state';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { useT } from '@/lib/i18n/useT';
import type { TranslateFn } from '@/lib/i18n/translator';
import {
  applyRemediation,
  fetchAcceptance,
  planRemediation,
  previewRemediation,
  rejectRemediation,
  type AcceptanceInspection,
  type AcceptanceItem,
  type AcceptanceLayerClass,
  type AcceptanceStatus,
  type RemediationApplyReceipt,
  type RemediationCandidate,
  type RemediationPlan,
  type RemediationPreview,
} from '@/lib/api/cartography-acceptance';
import { isAbortError, parseApiErrorDetail } from '@/lib/workflow/recovery';

interface AcceptancePanelProps {
  sessionId?: string | null;
  ownerToken?: string | null;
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

type PreviewMap = Record<string, RemediationPreview['previews'][number] | null>;

function RemediationSection({
  sessionId,
  ownerToken,
  baseRevision,
  onRecheck,
  t,
}: {
  sessionId: string;
  ownerToken?: string | null;
  baseRevision: number;
  onRecheck: () => void;
  t: TranslateFn;
}) {
  const [plan, setPlan] = useState<RemediationPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [previews, setPreviews] = useState<PreviewMap>({});
  const [armed, setArmed] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<RemediationApplyReceipt | null>(null);
  const [applyError, setApplyError] = useState<string | null>(null);

  const onPlan = useCallback(async () => {
    setBusy(true);
    setPlanError(null);
    setReceipt(null);
    setArmed(null);
    setPreviews({});
    try {
      setPlan(await planRemediation(sessionId, [], ownerToken));
    } catch (err: unknown) {
      setPlanError(parseApiErrorDetail(err, t('remediation.failed')));
    } finally {
      setBusy(false);
    }
  }, [sessionId, ownerToken, t]);

  const onPreview = useCallback(async (candidateId: string) => {
    if (!plan) return;
    setBusy(true);
    try {
      const body = await previewRemediation(sessionId, plan.plan_id, [candidateId], ownerToken);
      setPreviews((prev) => ({
        ...prev,
        [candidateId]: body.previews.find((p) => p.candidate_id === candidateId) ?? null,
      }));
    } catch (err: unknown) {
      setApplyError(parseApiErrorDetail(err, t('remediation.failed')));
    } finally {
      setBusy(false);
    }
  }, [plan, sessionId, ownerToken, t]);

  const onApply = useCallback(async (candidate: RemediationCandidate, approved: boolean) => {
    if (!plan) return;
    setBusy(true);
    setApplyError(null);
    try {
      const body = await applyRemediation(sessionId, plan.plan_id, {
        approved,
        candidateIds: [candidate.candidate_id],
        expectedRevision: plan.base_revision,
        ownerToken,
      });
      setReceipt(body);
      setArmed(null);
    } catch (err: unknown) {
      setApplyError(parseApiErrorDetail(err, t('remediation.failed')));
    } finally {
      setBusy(false);
    }
  }, [plan, sessionId, ownerToken, t]);

  const onReject = useCallback(async () => {
    if (!plan) return;
    setBusy(true);
    try {
      await rejectRemediation(sessionId, plan.plan_id, '', ownerToken);
      setPlan(null);
      setReceipt(null);
    } catch (err: unknown) {
      setApplyError(parseApiErrorDetail(err, t('remediation.failed')));
    } finally {
      setBusy(false);
    }
  }, [plan, sessionId, ownerToken, t]);

  if (baseRevision <= 0) return null;

  return (
    <div className="space-y-2 rounded-md border border-neutral-200 p-2 dark:border-neutral-800" data-testid="remediation-section">
      <div className="flex items-center justify-between">
        <h4 className="flex items-center gap-1 text-xs font-medium text-ink">
          <Wrench className="size-3.5" aria-hidden />
          {t('remediation.title')}
        </h4>
        <button
          type="button"
          className="text-xs text-ink-secondary underline underline-offset-2 hover:text-ink"
          onClick={onPlan}
          disabled={busy}
        >
          {plan ? t('remediation.replan') : t('remediation.plan')}
        </button>
      </div>

      {planError ? <InlineNotice variant="error">{planError}</InlineNotice> : null}
      {applyError ? <InlineNotice variant="error">{applyError}</InlineNotice> : null}

      {!plan && !planError ? (
        <p className="text-xs text-ink-secondary">{t('remediation.hint')}</p>
      ) : null}

      {plan && plan.candidates.length === 0 ? (
        <p className="text-xs text-ink-secondary">{t('remediation.empty')}</p>
      ) : null}

      {plan ? (
        <ul className="space-y-1">
          {plan.candidates.map((candidate) => {
            const preview = previews[candidate.candidate_id];
            return (
              <li
                key={candidate.candidate_id}
                className="space-y-1 rounded-md bg-neutral-50 px-2 py-1.5 text-xs dark:bg-neutral-900"
                data-testid={`remediation-candidate:${candidate.candidate_id}`}
              >
                <div className="flex flex-wrap items-center gap-1">
                  <span className="font-medium text-ink">
                    {t(`remediation.kind.${candidate.kind}`)}
                  </span>
                  <span className="text-ink-secondary">
                    ({candidate.finding_id})
                  </span>
                  {candidate.requires_user ? (
                    <span className="rounded bg-amber-100 px-1 text-amber-800 dark:bg-amber-900 dark:text-amber-200">
                      {t('remediation.requiresUser')}
                    </span>
                  ) : (
                    <span className="rounded bg-emerald-100 px-1 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200">
                      {t('remediation.autoSafe')}
                    </span>
                  )}
                  {candidate.previously_rejected ? (
                    <span className="rounded bg-neutral-200 px-1 text-neutral-700 dark:bg-neutral-800 dark:text-neutral-300">
                      {t('remediation.previouslyRejected')}
                    </span>
                  ) : null}
                </div>
                <p className="text-ink-secondary">{candidate.rationale}</p>
                {preview ? (
                  <p className="text-ink-secondary" data-testid="remediation-preview">
                    {preview.before
                      ? `${t('remediation.before')}: ${JSON.stringify(preview.before)}`
                      : t('remediation.beforeNone')}
                    {' → '}
                    {preview.after
                      ? `${t('remediation.after')}: ${JSON.stringify(preview.after)}`
                      : t('remediation.afterNone')}
                  </p>
                ) : null}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    className="text-ink-secondary underline underline-offset-2 hover:text-ink"
                    onClick={() => void onPreview(candidate.candidate_id)}
                    disabled={busy}
                  >
                    {t('remediation.preview')}
                  </button>
                  {armed === candidate.candidate_id ? (
                    <span className="flex items-center gap-1">
                      <button
                        type="button"
                        className="rounded bg-red-600 px-2 py-0.5 text-white hover:bg-red-700"
                        onClick={() => void onApply(candidate, true)}
                        disabled={busy}
                        data-testid={`remediation-confirm:${candidate.candidate_id}`}
                      >
                        {t('remediation.confirmApply')}
                      </button>
                      <button
                        type="button"
                        className="text-ink-secondary underline underline-offset-2"
                        onClick={() => setArmed(null)}
                        disabled={busy}
                      >
                        {t('remediation.cancel')}
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="text-ink underline underline-offset-2 hover:text-ink"
                      onClick={() =>
                        candidate.requires_user
                          ? setArmed(candidate.candidate_id)
                          : void onApply(candidate, false)}
                      disabled={busy}
                      data-testid={`remediation-apply:${candidate.candidate_id}`}
                    >
                      {candidate.requires_user
                        ? t('remediation.apply')
                        : t('remediation.applySafe')}
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}

      {plan && plan.candidates.length > 0 ? (
        <button
          type="button"
          className="text-xs text-ink-secondary underline underline-offset-2 hover:text-ink"
          onClick={() => void onReject()}
          disabled={busy}
        >
          {t('remediation.reject')}
        </button>
      ) : null}

      {receipt ? (
        <InlineNotice variant={receipt.applied.length > 0 ? 'info' : 'warning'}>
          <span data-testid="remediation-receipt">
            {receipt.applied.length > 0
              ? t('remediation.applied', { count: receipt.applied.length })
              : t('remediation.noneApplied')}
            {receipt.partial ? ` · ${t('remediation.partial')}` : ''}
            {receipt.refused.length > 0
              ? ` · ${t('remediation.refused', { count: receipt.refused.length })}`
              : ''}
            {' · '}
          </span>
          <button
            type="button"
            className="underline underline-offset-2"
            onClick={onRecheck}
            disabled={busy}
          >
            {t('remediation.recheck')}
          </button>
        </InlineNotice>
      ) : null}
    </div>
  );
}

export function AcceptancePanel({ sessionId, ownerToken }: AcceptancePanelProps) {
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
    fetchAcceptance(sessionId, '', ownerToken)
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
    // t 仅在错误分支使用（translatorFor 按语言缓存，但 locale 热加载会换
    // 身份 —— 纳入依赖会让拉取双跑）；依赖省略为仓内既有惯例（同
    // topology-workbench-panel）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, ownerToken, tick]);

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

      {sessionId ? (
        <RemediationSection
          sessionId={sessionId}
          ownerToken={ownerToken}
          baseRevision={data.report.mapspec_revision}
          onRecheck={onRecheck}
          t={t}
        />
      ) : null}
    </section>
  );
}
