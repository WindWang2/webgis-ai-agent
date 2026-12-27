'use client';

/**
 * 批量生产工作台（GOAL-20261130-05 WP4b，batch_production）。
 *
 * 四段式面板：① 模型选择 → ② 参数维度（显式清单 / 参数轴两种模式）→
 * ③ 预览 → 确认 → 提交 → ④ 运行监控。
 *
 * 纪律：
 * - **零写入预检**：plan 端点是纯规划（zero_write=true），textarea 的显式清单
 *   只在客户端 parse + 结构校验（parse-list.ts），绝不执行任何输入；
 * - **提交需确认**：submit 按钮在「预览成功 + 用户点确认」双条件满足前禁用；
 *   预览后任何表单改动都使预览与确认失效（签名比对，陈旧预览不可提交）；
 * - **预览绑定提交**（F358）：提交体携带预览的 fingerprint 与 package.version，
 *   服务端重算的计划若已漂移（模型包发新版 / 输入被替换）即 409 → 预览与确认
 *   一并作废，须重新预览确认（绝不「确认 A 执行 B」）；
 * - **有界轮询**：监控走 useBoundedPoll（3s），job 到终态即停（与
 *   model-builder 运行链同一配方）；取消 / child 重试共用任务中心语义。
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import { useHudStore } from '@/lib/store/useHudStore';
import { getAccessToken } from '@/lib/auth/tokenStore';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { useBoundedPoll } from '@/lib/hooks/use-cluster-poll';
import { cancelJob, isJobActive } from '@/lib/api/jobs';
import { ApiError } from '@/lib/api/transport';
import {
  planBatchRun,
  submitBatchRun,
  getBatchRun,
  retryBatchChild,
  type BatchRunRequest,
  type BatchRunDetailResponse,
  type BatchSubmitResponse,
  type BatchPlanResponse,
  type BatchExpandMode,
  type BatchFailurePolicy,
} from '@/lib/api/batch-runs';
import { parseChildList } from './parse-list';

export interface BatchRunPanelProps {
  ownerToken?: string | null;
  sessionId?: string | null;
}

/** ApiError.body 是 FastAPI detail；batch 错误形如 {code,message}。 */
function errorCode(err: unknown): string {
  if (err instanceof ApiError) {
    const body = err.body as { code?: unknown; message?: unknown } | undefined;
    if (body && typeof body === 'object') {
      if (typeof body.code === 'string' && body.code) return body.code;
      if (typeof body.message === 'string' && body.message) return body.message;
    }
    return String(err.status);
  }
  return err instanceof Error ? err.message : String(err);
}

/**
 * F358：服务端重算的计划与确认的预览不一致（预览到提交之间模型包发了新版 /
 * 同名输入被替换）—— 后端 409 + 这两个码。提交体带回预览的 fingerprint 与
 * package.version，服务端据此拒绝「确认 A 执行 B」；收到即作废预览与确认。
 */
const PLAN_BINDING_CODES = new Set(['PLAN_FINGERPRINT_MISMATCH', 'PACKAGE_VERSION_CHANGED']);

function isPlanBindingConflict(err: unknown): boolean {
  return err instanceof ApiError && err.status === 409 && PLAN_BINDING_CODES.has(errorCode(err));
}

/** 轴取值：纯数字串转 number（API 契约 values: Array<string|number>）。 */
function toAxisValue(raw: string): string | number {
  const trimmed = raw.trim();
  if (/^-?\d+(\.\d+)?$/.test(trimmed)) return Number(trimmed);
  return raw;
}

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, Math.round(value)));
}

/** data_demand.state → 文案键（值全字面量；调用点是变量键，键面由 catalog 保证）。 */
const DEMAND_STATE_KEY: Record<string, string> = {
  satisfied: 'plan.stateSatisfied',
  not_searched: 'plan.stateNotSearched',
  not_available: 'plan.stateNotAvailable',
  display_only: 'plan.stateDisplayOnly',
  unknown: 'plan.stateUnknown',
};

/** data_demand.state → 状态色 chip（satisfied 绿 / not_searched 琥珀 / 不可用 红）。 */
const DEMAND_STATE_CHIP: Record<string, string> = {
  satisfied: 'bg-status-success-soft text-status-success',
  not_searched: 'bg-status-warning-soft text-status-warning',
  not_available: 'bg-status-critical-soft text-status-critical',
};

/** child 状态 → 状态色 chip。 */
const CHILD_STATE_CHIP: Record<string, string> = {
  succeeded: 'bg-status-success-soft text-status-success',
  failed: 'bg-status-critical-soft text-status-critical',
  running: 'bg-status-info-soft text-status-info',
  queued: 'bg-status-info-soft text-status-info',
  pending: 'bg-status-info-soft text-status-info',
};

const chipClass = (mapping: Record<string, string>, status: string): string =>
  mapping[status] ?? 'bg-surface-sunken text-ink-muted';

const FIELD =
  'min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1 text-meta text-ink placeholder:text-ink-disabled';
const TOOLBTN =
  'rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1 text-meta text-ink hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50';
const PRIMARYBTN =
  'rounded-sm bg-status-accent px-2 py-1 text-meta font-medium text-ink-on-accent hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-50';

const MAX_PREVIEW_ROWS = 20;
const MAX_CONCURRENCY = 8;
const MAX_DEADLINE_S = 300;

export function BatchRunPanel({ ownerToken, sessionId }: BatchRunPanelProps) {
  const t = useT('batchRuns');
  const activeProjectId = useHudStore((s) => s.activeProjectId);

  /* ── ① 模型选择 ── */
  const [modelSlug, setModelSlug] = useState('');
  const [projectId, setProjectId] = useState(activeProjectId ?? '');

  /* ── ② 参数维度 ── */
  const [mode, setMode] = useState<'list' | 'axes'>('list');
  const [listText, setListText] = useState('');
  const [axes, setAxes] = useState<Array<{ name: string; valuesText: string }>>([
    { name: '', valuesText: '' },
  ]);
  const [expandMode, setExpandMode] = useState<BatchExpandMode>('cartesian');
  const [failurePolicy, setFailurePolicy] = useState<BatchFailurePolicy>('continue_independent');
  const [maxConcurrency, setMaxConcurrency] = useState(2);
  const [deadlineS, setDeadlineS] = useState(60);
  const [regionDisjoint, setRegionDisjoint] = useState(true);

  /* ── ③ 预览 → 确认 → 提交 ── */
  const [plan, setPlan] = useState<BatchPlanResponse | null>(null);
  const [planning, setPlanning] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitOut, setSubmitOut] = useState<BatchSubmitResponse | null>(null);
  /** F358：提交被服务端以「计划漂移」拒绝时的错误码（非空 = 预览已作废，须重新预览确认）。 */
  const [planStale, setPlanStale] = useState<string | null>(null);

  /* ── ④ 运行监控 ── */
  const [jobId, setJobId] = useState<string | null>(null);
  const [monitorActive, setMonitorActive] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [retryNote, setRetryNote] = useState<string | null>(null);

  const parsed = useMemo(() => parseChildList(listText), [listText]);
  const effectiveSessionId = (sessionId ?? '').trim();
  const parsedAxes = useMemo(
    () =>
      axes.map((axis) => ({
        name: axis.name.trim(),
        values: axis.valuesText
          .split(',')
          .map((v) => v.trim())
          .filter(Boolean)
          .map(toAxisValue),
      })),
    [axes],
  );
  const axesValid =
    parsedAxes.length > 0 && parsedAxes.every((a) => a.name !== '' && a.values.length > 0);

  const formValid =
    modelSlug.trim() !== '' &&
    projectId.trim() !== '' &&
    effectiveSessionId !== '' &&
    (mode === 'list'
      ? parsed.rows.length > 0 && parsed.errors.length === 0
      : axesValid);

  const buildRequest = (): BatchRunRequest => ({
    model_slug: modelSlug.trim(),
    project_id: projectId.trim(),
    source_session_id: effectiveSessionId,
    expand_mode: expandMode,
    failure_policy: failurePolicy,
    max_concurrency: clamp(maxConcurrency, 1, MAX_CONCURRENCY),
    deadline_per_child_s: clamp(deadlineS, 1, MAX_DEADLINE_S),
    region_disjoint: regionDisjoint,
    ...(mode === 'list'
      ? {
          children: parsed.rows.map((row) => ({
            key: row.key,
            param_values: row.paramValues,
            input_bindings: row.inputBindings,
            ...(row.labels ? { labels: row.labels } : {}),
          })),
        }
      : { axes: parsedAxes }),
  });

  // 表单签名：预览后任何改动都使 plan / 确认失效（陈旧预览不可提交）。
  const planSignature = JSON.stringify(buildRequest());
  const planRef = useRef<string | null>(null);
  const planValid = plan !== null && planSignature === planRef.current;
  const invalidPreview = plan
    ? plan.children_preview.filter((c) => c.status === 'invalid').length
    : 0;
  const planOk = plan !== null && planValid && plan.counts.children > 0 && invalidPreview === 0;
  const policyLabel = (p: BatchFailurePolicy) =>
    p === 'stop_on_fatal' ? t('plan.policyStop') : t('plan.policyContinue');

  const doPlan = async () => {
    setPlanning(true);
    setPlanError(null);
    setPlan(null);
    setConfirmed(false);
    setSubmitOut(null);
    setSubmitError(null);
    setPlanStale(null);
    try {
      const request = buildRequest();
      const out = await planBatchRun(request, { ownerToken });
      planRef.current = JSON.stringify(request);
      setPlan(out);
    } catch (err) {
      setPlanError(errorCode(err));
    } finally {
      setPlanning(false);
    }
  };

  const doSubmit = async () => {
    if (!planOk || !confirmed || !plan) return;
    // F306：登录会话不签发 owner_token，transport 会自动附带 Bearer；
    // 后端 /batch-runs/submit 强制要求已认证 user_id，匿名会话即使带
    // owner_token 也必返回 401 —— 本地明确提示需登录，不发必败请求。
    if (!getAccessToken()) {
      setSubmitError(t('submit.loginRequired'));
      return;
    }
    setSubmitting(true);
    setSubmitError(null);
    try {
      // F358：提交体绑定用户确认的那一份预览（planOk 已保证表单签名与预览一致）
      // —— 服务端重算的计划若与 fingerprint / package.version 不一致即 409，
      // 绝不「确认 A 执行 B」（预览后模型包发新版 / 同名输入被替换）。
      const out = await submitBatchRun(
        {
          ...buildRequest(),
          plan_fingerprint: plan.fingerprint,
          package_version: plan.package.version,
        },
        { ownerToken },
      );
      setSubmitOut(out);
      setDetail(null); // 新 job：上一份详情快照立即失效
      setJobId(out.job_id);
      setMonitorActive(true);
      setActionError(null);
      setRetryNote(null);
    } catch (err) {
      if (isPlanBindingConflict(err)) {
        // 计划已漂移：预览与确认一并作废（陈旧确认不可重试），用户须重新预览。
        planRef.current = null;
        setPlan(null);
        setConfirmed(false);
        setPlanStale(errorCode(err));
        return;
      }
      setSubmitError(errorCode(err));
    } finally {
      setSubmitting(false);
    }
  };

  const detailPoll = useBoundedPoll<BatchRunDetailResponse>({
    enabled: jobId !== null && monitorActive,
    resetKey: jobId ?? 'none',
    pollIntervalMs: 3000,
    fetcher: async (signal) => getBatchRun(jobId as string, { ownerToken, signal }),
  });
  // 快照拷贝（model-builder 运行链同款）：enabled 翻转时 useBoundedPoll 会
  // 清空 data（陈旧数据不留在新面板下），这里保住最后一份详情供终态渲染
  //（重试按钮 / 汇总表不能随停轮询一起消失）。
  const [detail, setDetail] = useState<BatchRunDetailResponse | null>(null);
  const pollData = detailPoll.data;
  useEffect(() => {
    if (pollData) setDetail(pollData);
  }, [pollData]);

  // job 到终态 → 停轮询（enabled 翻转即停止调度）。
  const detailJob = detail?.job ?? null;
  const jobActive = detailJob ? detailJob.active || isJobActive(detailJob.status) : true;
  useEffect(() => {
    if (detailJob && !jobActive && monitorActive) setMonitorActive(false);
  }, [detailJob, jobActive, monitorActive]);

  const doCancel = async () => {
    if (!jobId) return;
    setCancelling(true);
    setActionError(null);
    try {
      await cancelJob(jobId, { ownerToken });
      detailPoll.refresh();
    } catch (err) {
      setActionError(t('monitor.cancelFailed', { code: errorCode(err) }));
    } finally {
      setCancelling(false);
    }
  };

  const doRetryChild = async (childKey: string) => {
    if (!jobId) return;
    setActionError(null);
    setRetryNote(null);
    try {
      await retryBatchChild(jobId, childKey, { ownerToken });
      setRetryNote(t('monitor.retryQueued', { key: childKey }));
      detailPoll.refresh();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(t('monitor.stillActive'));
      } else {
        setActionError(t('monitor.retryFailed', { code: errorCode(err) }));
      }
    }
  };

  const summary = detail?.summary ?? null;
  const totals = summary ? Object.entries(summary.totals) : [];
  const totalsReason = summary
    ? summary.totals_reason === 'region_disjoint_false'
      ? t('summary.reasonRegionDisjoint')
      : summary.totals_reason === 'children_not_all_measured'
        ? t('summary.reasonChildrenNotMeasured')
        : summary.totals_reason
    : '';

  return (
    <section aria-label={t('title')} data-testid="batch-run-panel" className="space-y-3">
      <h3 className="text-body font-medium text-ink">{t('title')}</h3>

      {/* ① 模型选择 */}
      <fieldset className="rounded-sm border border-edge-subtle p-2">
        <legend className="px-1 text-caption text-ink-secondary">{t('model.sectionTitle')}</legend>
        <div className="grid gap-2">
          <label className="flex items-center gap-2 text-meta text-ink-secondary">
            <span className="w-24 shrink-0">{t('model.slugLabel')}</span>
            <input
              data-testid="batch-model-slug"
              value={modelSlug}
              onChange={(e) => setModelSlug(e.target.value)}
              placeholder={t('model.slugPlaceholder')}
              className={FIELD}
            />
          </label>
          <label className="flex items-center gap-2 text-meta text-ink-secondary">
            <span className="w-24 shrink-0">{t('model.projectIdLabel')}</span>
            <input
              data-testid="batch-project-id"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
              placeholder={t('model.projectIdPlaceholder')}
              className={FIELD}
            />
          </label>
        </div>
      </fieldset>

      {/* ② 参数维度 */}
      <fieldset className="rounded-sm border border-edge-subtle p-2">
        <legend className="px-1 text-caption text-ink-secondary">{t('params.sectionTitle')}</legend>
        <div role="radiogroup" aria-label={t('params.sectionTitle')} className="flex items-center gap-3">
          <label className="inline-flex items-center gap-1 text-meta text-ink">
            <input
              type="radio"
              name="batch-dim-mode"
              value="list"
              checked={mode === 'list'}
              onChange={() => setMode('list')}
            />
            {t('params.modeList')}
          </label>
          <label className="inline-flex items-center gap-1 text-meta text-ink">
            <input
              type="radio"
              name="batch-dim-mode"
              value="axes"
              checked={mode === 'axes'}
              onChange={() => setMode('axes')}
            />
            {t('params.modeAxes')}
          </label>
        </div>

        {mode === 'list' ? (
          <div className="mt-2 space-y-1">
            <label className="block text-meta text-ink-secondary" htmlFor="batch-child-list">
              {t('params.listLabel')}
              <span className="ml-2 text-caption text-ink-muted" data-testid="batch-list-rows">
                {t('params.listRows', { count: parsed.rows.length })}
              </span>
            </label>
            <textarea
              id="batch-child-list"
              data-testid="batch-child-list"
              rows={4}
              value={listText}
              onChange={(e) => setListText(e.target.value)}
              className="w-full rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1 font-mono text-meta text-ink placeholder:text-ink-disabled"
            />
            <p className="text-caption text-ink-muted">{t('params.listHelp')}</p>
            {parsed.errors.length > 0 && (
              <ul className="space-y-0.5" data-testid="batch-list-errors">
                {parsed.errors.slice(0, 5).map((e) => (
                  <li key={`err-${e.line}-${e.detail}`} className="text-caption text-status-critical">
                    {t('params.listParseError', { line: e.line, detail: e.detail })}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : (
          <div className="mt-2 space-y-1">
            {axes.map((axis, index) => (
              <div key={index} className="flex items-center gap-1.5">
                <input
                  data-testid={`batch-axis-name-${index}`}
                  value={axis.name}
                  onChange={(e) =>
                    setAxes((prev) =>
                      prev.map((a, i) => (i === index ? { ...a, name: e.target.value } : a)),
                    )
                  }
                  placeholder={t('params.axisName')}
                  aria-label={t('params.axisName')}
                  className="w-32 rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1 text-meta text-ink placeholder:text-ink-disabled"
                />
                <input
                  data-testid={`batch-axis-values-${index}`}
                  value={axis.valuesText}
                  onChange={(e) =>
                    setAxes((prev) =>
                      prev.map((a, i) => (i === index ? { ...a, valuesText: e.target.value } : a)),
                    )
                  }
                  placeholder={t('params.axisValues')}
                  aria-label={t('params.axisValues')}
                  className={FIELD}
                />
                <button
                  type="button"
                  data-testid={`batch-axis-remove-${index}`}
                  onClick={() => setAxes((prev) => prev.filter((_, i) => i !== index))}
                  disabled={axes.length <= 1}
                  className={TOOLBTN}
                >
                  {t('params.axisRemove')}
                </button>
              </div>
            ))}
            <button
              type="button"
              data-testid="batch-axis-add"
              onClick={() => setAxes((prev) => [...prev, { name: '', valuesText: '' }])}
              className={TOOLBTN}
            >
              {t('params.axisAdd')}
            </button>
            {!axesValid && (
              <p className="text-caption text-status-warning">{t('params.axisInvalid')}</p>
            )}
          </div>
        )}

        {/* 展开方式 / 预算 / 失败策略 / 区域互斥 */}
        <div className="mt-2 grid gap-2">
          <fieldset className="flex items-center gap-3">
            <legend className="sr-only">{t('params.expandMode')}</legend>
            <span className="text-meta text-ink-secondary">{t('params.expandMode')}</span>
            <label className="inline-flex items-center gap-1 text-meta text-ink">
              <input
                type="radio"
                name="batch-expand-mode"
                value="cartesian"
                checked={expandMode === 'cartesian'}
                onChange={() => setExpandMode('cartesian')}
              />
              {t('params.expandCartesian')}
            </label>
            <label className="inline-flex items-center gap-1 text-meta text-ink">
              <input
                type="radio"
                name="batch-expand-mode"
                value="zip"
                checked={expandMode === 'zip'}
                onChange={() => setExpandMode('zip')}
              />
              {t('params.expandZip')}
            </label>
          </fieldset>
          <div className="flex items-center gap-3">
            <label className="flex items-center gap-2 text-meta text-ink-secondary">
              <span className="shrink-0">{t('params.maxConcurrency')}</span>
              <input
                type="number"
                data-testid="batch-max-concurrency"
                min={1}
                max={MAX_CONCURRENCY}
                value={maxConcurrency}
                onChange={(e) => setMaxConcurrency(Number(e.target.value))}
                className="w-16 rounded-sm border border-edge-subtle bg-surface-raised px-1 py-1 text-meta text-ink"
              />
            </label>
            <label className="flex items-center gap-2 text-meta text-ink-secondary">
              <span className="shrink-0">{t('params.deadline')}</span>
              <input
                type="number"
                data-testid="batch-deadline"
                min={1}
                max={MAX_DEADLINE_S}
                value={deadlineS}
                onChange={(e) => setDeadlineS(Number(e.target.value))}
                className="w-16 rounded-sm border border-edge-subtle bg-surface-raised px-1 py-1 text-meta text-ink"
              />
            </label>
          </div>
          <fieldset className="flex items-center gap-3">
            <legend className="sr-only">{t('params.failurePolicy')}</legend>
            <span className="text-meta text-ink-secondary">{t('params.failurePolicy')}</span>
            <label className="inline-flex items-center gap-1 text-meta text-ink">
              <input
                type="radio"
                name="batch-failure-policy"
                value="continue_independent"
                checked={failurePolicy === 'continue_independent'}
                onChange={() => setFailurePolicy('continue_independent')}
              />
              {t('params.failureContinue')}
            </label>
            <label className="inline-flex items-center gap-1 text-meta text-ink">
              <input
                type="radio"
                name="batch-failure-policy"
                value="stop_on_fatal"
                checked={failurePolicy === 'stop_on_fatal'}
                onChange={() => setFailurePolicy('stop_on_fatal')}
              />
              {t('params.failureStop')}
            </label>
          </fieldset>
          <label className="inline-flex items-center gap-2 text-meta text-ink">
            <input
              type="checkbox"
              data-testid="batch-region-disjoint"
              checked={regionDisjoint}
              onChange={(e) => setRegionDisjoint(e.target.checked)}
            />
            {t('params.regionDisjoint')}
          </label>
        </div>
      </fieldset>

      {/* ③ 预览（零写入：仅规划） */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          data-testid="batch-preview-btn"
          onClick={() => void doPlan()}
          disabled={!formValid || planning}
          className={TOOLBTN}
        >
          {planning ? t('plan.planning') : t('plan.preview')}
        </button>
        {!formValid && <span className="text-caption text-ink-muted">{t('plan.needsForm')}</span>}
      </div>
      <p className="text-caption text-ink-muted">{t('plan.zeroWrite')}</p>
      {planError && (
        <InlineNotice variant="error">{t('plan.planFailed', { code: planError })}</InlineNotice>
      )}

      {plan !== null && planValid && (
        <div
          className="space-y-2 rounded-sm border border-edge-subtle bg-surface-raised p-2"
          data-testid="batch-plan-result"
        >
          <div className="flex items-center gap-2">
            <span
              className="rounded-pill bg-status-accent-soft px-2 py-0.5 text-caption font-medium text-status-accent"
              data-testid="batch-plan-counts"
            >
              {t('plan.planned', { count: plan.counts.children })}
            </span>
            {plan.counts.preview_truncated && (
              <span className="text-caption text-status-warning">{t('plan.truncated')}</span>
            )}
          </div>
          <p className="text-meta text-ink-secondary" data-testid="batch-budget">
            {t('plan.budget', {
              concurrency: plan.budget.max_concurrency,
              deadline: plan.budget.deadline_per_child_s,
              policy: policyLabel(plan.budget.failure_policy),
            })}
          </p>

          {plan.data_demand.length > 0 && (
            <div>
              <h4 className="text-caption font-medium text-ink-secondary">{t('plan.dataDemand')}</h4>
              <table className="mt-1 w-full border-collapse text-caption">
                <thead>
                  <tr className="text-left text-ink-muted">
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('plan.demandRole')}</th>
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('plan.demandNode')}</th>
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('plan.demandState')}</th>
                    <th scope="col" className="py-0.5 font-normal">{t('plan.demandChildren')}</th>
                  </tr>
                </thead>
                <tbody data-testid="batch-data-demand">
                  {plan.data_demand.map((d) => (
                    <tr key={`${d.role}-${d.node_id}`} className="border-t border-edge-subtle">
                      <td className="py-0.5 pr-2 text-ink">{d.role}</td>
                      <td className="py-0.5 pr-2 text-ink">{d.node_id}</td>
                      <td className="py-0.5 pr-2">
                        <span
                          className={`rounded-pill px-1.5 py-0.5 ${chipClass(DEMAND_STATE_CHIP, d.state)}`}
                          data-testid={`batch-demand-state-${d.role}`}
                        >
                          {DEMAND_STATE_KEY[d.state] ? t(DEMAND_STATE_KEY[d.state]) : d.state}
                        </span>
                      </td>
                      <td className="py-0.5 text-ink-secondary tabular-nums">
                        {t('plan.demandCoverage', {
                          satisfied: d.satisfied_children,
                          total: d.children_total,
                        })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {plan.warnings.length > 0 && (
            <div data-testid="batch-warnings">
              <h4 className="text-caption font-medium text-ink-secondary">{t('plan.warnings')}</h4>
              <ul className="mt-1 list-inside list-disc space-y-0.5">
                {plan.warnings.map((w, i) => (
                  <li key={`warn-${i}`} className="text-caption text-status-warning">{w}</li>
                ))}
              </ul>
            </div>
          )}

          <div>
            <h4 className="text-caption font-medium text-ink-secondary">
              {t('plan.previewTitle', {
                count: Math.min(MAX_PREVIEW_ROWS, plan.children_preview.length),
              })}
            </h4>
            <table className="mt-1 w-full border-collapse text-caption">
              <thead>
                <tr className="text-left text-ink-muted">
                  <th scope="col" className="py-0.5 pr-2 font-normal">{t('plan.previewKey')}</th>
                  <th scope="col" className="py-0.5 pr-2 font-normal">{t('plan.previewParams')}</th>
                  <th scope="col" className="py-0.5 font-normal">{t('plan.previewStatus')}</th>
                </tr>
              </thead>
              <tbody data-testid="batch-children-preview">
                {plan.children_preview.slice(0, MAX_PREVIEW_ROWS).map((c) => (
                  <tr key={c.key} className="border-t border-edge-subtle">
                    <td className="py-0.5 pr-2 font-mono text-ink">{c.key}</td>
                    <td
                      className="max-w-[10rem] truncate py-0.5 pr-2 text-ink-secondary"
                      title={JSON.stringify(c.param_values)}
                    >
                      {JSON.stringify(c.param_values)}
                      {c.param_errors.length > 0 && (
                        <span className="ml-1 text-status-critical" title={c.param_errors.join('; ')}>
                          {c.param_errors.length}
                        </span>
                      )}
                    </td>
                    <td className="py-0.5">
                      <span
                        className={`rounded-pill px-1.5 py-0.5 ${
                          c.status === 'planned'
                            ? chipClass(CHILD_STATE_CHIP, 'succeeded')
                            : chipClass(CHILD_STATE_CHIP, 'failed')
                        }`}
                      >
                        {c.status === 'planned' ? t('plan.previewPlanned') : t('plan.previewInvalid')}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="text-caption text-ink-muted" data-testid="batch-summary-plan-note">
            {t('plan.summaryPlanNote', {
              count: plan.summary_plan.fields.length,
              region: plan.summary_plan.region_disjoint ? t('plan.enabled') : t('plan.disabled'),
              sum: plan.summary_plan.cross_child_sum_allowed ? t('plan.enabled') : t('plan.disabled'),
            })}
          </p>
        </div>
      )}
      {plan !== null && planValid && invalidPreview > 0 && (
        <InlineNotice variant="warning">
          {t('plan.previewErrors', { count: invalidPreview })}
        </InlineNotice>
      )}

      {/* 确认 → 提交（双门：预览有效 + 用户显式确认） */}
      {planOk && !confirmed && (
        <div className="flex items-center gap-2">
          <button type="button" data-testid="batch-confirm-btn" onClick={() => setConfirmed(true)} className={PRIMARYBTN}>
            {t('submit.confirm')}
          </button>
          <span className="text-caption text-ink-muted">{t('submit.confirmHint')}</span>
        </div>
      )}
      {planOk && confirmed && (
        <span className="text-caption text-status-success">{t('submit.confirmed')}</span>
      )}
      <div className="flex items-center gap-2">
        <button
          type="button"
          data-testid="batch-submit-btn"
          onClick={() => void doSubmit()}
          disabled={!planOk || !confirmed || submitting || submitOut !== null}
          className={PRIMARYBTN}
        >
          {submitting ? t('submit.submitting') : t('submit.submit')}
        </button>
      </div>
      {planStale && (
        <div data-testid="batch-plan-stale">
          <InlineNotice variant="warning">{t('submit.planChanged', { code: planStale })}</InlineNotice>
        </div>
      )}
      {submitError && (
        <InlineNotice variant="error">{t('submit.submitFailed', { code: submitError })}</InlineNotice>
      )}
      {submitOut && (
        <div className="space-y-0.5" data-testid="batch-submit-result">
          <p className="text-meta text-ink">{t('submit.submitted', { jobId: submitOut.job_id })}</p>
          {submitOut.idempotent_reuse && (
            <p className="text-caption text-ink-muted">{t('submit.idempotent')}</p>
          )}
        </div>
      )}

      {/* ④ 运行监控 */}
      {jobId !== null && (
        <section
          aria-label={t('monitor.title')}
          data-testid="batch-monitor"
          className="space-y-2 rounded-sm border border-edge-subtle bg-surface-raised p-2"
        >
          <div className="flex items-center justify-between gap-2">
            <h4 className="text-body font-medium text-ink">{t('monitor.title')}</h4>
            {jobActive ? (
              <button
                type="button"
                data-testid="batch-cancel-btn"
                onClick={() => void doCancel()}
                disabled={cancelling}
                className={TOOLBTN}
              >
                {cancelling ? t('monitor.cancelling') : t('monitor.cancel')}
              </button>
            ) : (
              <span className="text-caption text-ink-muted">{t('monitor.terminal')}</span>
            )}
          </div>
          <p className="text-meta text-ink-secondary">{t('monitor.jobId', { jobId })}</p>
          {detailJob && (
            <p className="text-meta text-ink-secondary">{t('monitor.status', { status: detailJob.status })}</p>
          )}
          {detailPoll.loading && detail === null && <LoadingState label={t('monitor.loading')} />}
          {detailPoll.error && (
            <InlineNotice variant="error">{t('monitor.pollError', { detail: detailPoll.error })}</InlineNotice>
          )}

          {detail && (
            <>
              <div data-testid="batch-counts" className="text-meta text-ink">
                <span className="mr-2 text-caption font-medium text-ink-secondary">
                  {t('monitor.countsTitle')}
                </span>
                {t('monitor.counts', {
                  succeeded: detail.counts.succeeded,
                  failed: detail.counts.failed,
                  cancelled: detail.counts.cancelled,
                  skipped: detail.counts.skipped,
                  unknown: detail.counts.unknown,
                })}
                <span className="ml-2 text-caption text-ink-muted">
                  {t('monitor.childrenTotal', { total: detail.children_total })}
                </span>
              </div>

              <table className="w-full border-collapse text-caption">
                <thead>
                  <tr className="text-left text-ink-muted">
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('monitor.childKey')}</th>
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('monitor.childStatus')}</th>
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('monitor.childError')}</th>
                    <th scope="col" className="py-0.5 pr-2 font-normal">{t('monitor.childDuration')}</th>
                    <th scope="col" className="py-0.5 font-normal">
                      <span className="sr-only">{t('monitor.childRetry')}</span>
                    </th>
                  </tr>
                </thead>
                <tbody data-testid="batch-child-rows">
                  {detail.child_status.map((c) => (
                    <tr key={c.child_key} className="border-t border-edge-subtle">
                      <td className="py-0.5 pr-2 font-mono text-ink">{c.child_key}</td>
                      <td className="py-0.5 pr-2">
                        <span className={`rounded-pill px-1.5 py-0.5 ${chipClass(CHILD_STATE_CHIP, c.status)}`}>
                          {c.status}
                        </span>
                        {c.attempt > 1 && (
                          <span className="ml-1 text-ink-muted">
                            {t('monitor.childAttempt', { attempt: c.attempt })}
                          </span>
                        )}
                      </td>
                      <td className="py-0.5 pr-2 text-status-critical" title={c.error_code ?? undefined}>
                        {c.error_code ?? '—'}
                      </td>
                      <td className="py-0.5 pr-2 text-ink-secondary tabular-nums">
                        {c.duration_ms != null ? `${Math.round(c.duration_ms / 100) / 10}s` : '—'}
                      </td>
                      <td className="py-0.5">
                        {!jobActive && c.status === 'failed' && (
                          <button
                            type="button"
                            data-testid={`batch-child-retry-${c.child_key}`}
                            onClick={() => void doRetryChild(c.child_key)}
                            className="rounded-sm px-1.5 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
                          >
                            {t('monitor.childRetry')}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {retryNote && <InlineNotice variant="success">{retryNote}</InlineNotice>}
              {actionError && (
                <InlineNotice variant="error">{actionError}</InlineNotice>
              )}

              {summary && (
                <div className="space-y-1 border-t border-edge-subtle pt-2" data-testid="batch-summary">
                  <h4 className="text-caption font-medium text-ink-secondary">{t('summary.title')}</h4>
                  {totalsReason !== '' && (
                    <InlineNotice variant="warning">{totalsReason}</InlineNotice>
                  )}
                  <table className="w-full border-collapse text-caption">
                    <thead>
                      <tr className="text-left text-ink-muted">
                        <th scope="col" className="py-0.5 pr-2 font-normal">{t('summary.field')}</th>
                        <th scope="col" className="py-0.5 pr-2 font-normal">{t('summary.sum')}</th>
                        <th scope="col" className="py-0.5 pr-2 font-normal">{t('summary.unit')}</th>
                        <th scope="col" className="py-0.5 font-normal">{t('summary.childrenCounted')}</th>
                      </tr>
                    </thead>
                    <tbody data-testid="batch-totals">
                      {totals.map(([field, entry]) => (
                        <tr key={field} className="border-t border-edge-subtle">
                          <td className="py-0.5 pr-2 font-mono text-ink">{field}</td>
                          <td className="py-0.5 pr-2 text-ink tabular-nums">{entry.sum ?? '—'}</td>
                          <td className="py-0.5 pr-2 text-ink-secondary">{entry.unit}</td>
                          <td className="py-0.5 text-ink-secondary tabular-nums">{entry.children_counted}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {summary.denominator_note && (
                    <p className="text-caption text-ink-muted" data-testid="batch-denominator-note">
                      {t('summary.denominator', { note: summary.denominator_note })}
                    </p>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      )}
    </section>
  );
}

export default BatchRunPanel;
