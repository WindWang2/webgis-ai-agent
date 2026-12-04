'use client';

/**
 * 任务数据供给面板（GOAL-20261126-02 WP4）。
 *
 * 用户旅程：填写任务范围 → 评估覆盖（矩阵 + 缺口/披露）→ 生成供给计划
 * （替代方案显式列出）→ 选择替代方案 → 批准执行（产物 ref 回执）。
 * 只读覆盖预览不写当前制图地图；采用/执行走既有 revision/确认通道。
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  cancelSupplyPlan,
  compareTaskCoverage,
  createSupplyPlan,
  executeSupplyPlan,
  getSupplyPlan,
  listSupplyPlans,
  returnSupplyToAnalysis,
  type AnalysisReturn,
  type ExecuteResponse,
  type PlanDiff,
  type RoleCoverage,
  type SupplyPlan,
} from '@/lib/api/task-data-supply';
import { describeApiError } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';

const STATE_KEYS: Record<string, string> = {
  draft: 'taskSupply.stateDraft',
  requires_confirmation: 'taskSupply.stateNeedsConfirmation',
  ready: 'taskSupply.stateReady',
  executing: 'taskSupply.stateExecuting',
  completed: 'taskSupply.stateCompleted',
  partial: 'taskSupply.statePartial',
  cancelled: 'taskSupply.stateCancelled',
};

const ACTION_KEYS: Record<string, string> = {
  use_bound: 'taskSupply.actionUseBound',
  acquire: 'taskSupply.actionAcquire',
  derive: 'taskSupply.actionDerive',
  clarify: 'taskSupply.actionClarify',
  user_upload: 'taskSupply.actionUserUpload',
};

const VERDICT_KEYS: Record<string, string> = {
  full: 'taskSupply.verdictFull',
  partial: 'taskSupply.verdictPartial',
  declared_only: 'taskSupply.verdictDeclaredOnly',
  none: 'taskSupply.verdictNone',
  unknown: 'taskSupply.verdictUnknown',
};

const OUTCOME_KEYS: Record<string, string> = {
  completed: 'taskSupply.stateCompleted',
  partial: 'taskSupply.statePartial',
  cancelled: 'taskSupply.stateCancelled',
};

const ACTIVE_JOB_STATUSES = new Set(['pending', 'queued', 'running', 'cancelling']);

function verdictLabel(verdict: string, t: (k: string) => string): string {
  return t(VERDICT_KEYS[verdict] ?? 'taskSupply.verdictUnknown');
}

function stateLabel(state: string, t: (k: string) => string): string {
  if (state === 'failed') return t('status.failed');
  const key = STATE_KEYS[state];
  return key ? t(key) : state;
}

function actionLabel(action: string, t: (k: string) => string): string {
  const key = ACTION_KEYS[action];
  return key ? t(key) : action;
}

function outcomeLabel(outcome: string, t: (k: string) => string): string {
  if (outcome === 'pending' || outcome === 'failed') return t(`status.${outcome}`);
  const key = OUTCOME_KEYS[outcome];
  return key ? t(key) : outcome;
}

function executeFailureMessage(
  out: ExecuteResponse,
  tCommon: (k: string) => string,
): string {
  const failures = out.results.filter((result) => result.outcome === 'failed' || result.code);
  const details = failures.map((result) => {
    const reason = [result.code, result.error, result.persistence_error]
      .filter((value): value is string => Boolean(value))
      .join(': ') || result.outcome;
    return result.role && result.role !== '*' ? `${result.role}: ${reason}` : reason;
  });
  return `${tCommon('operationFailed')}${details.length ? `: ${details.join('; ')}` : ''}`;
}

function canCancelPlan(plan: SupplyPlan): boolean {
  return plan.state !== 'completed' && plan.state !== 'cancelled';
}

function isJobActive(plan: SupplyPlan): boolean {
  return ACTIVE_JOB_STATUSES.has(plan.job_status);
}

function ScopePreview({ bbox }: { bbox: number[] | null }) {
  const t = useT('taskSupply');
  if (!bbox) return null;
  const [minX, minY, maxX, maxY] = bbox;
  return (
    <div className="rounded-md border border-edge-subtle p-1.5" data-testid="tds-scope-preview">
      <p className="text-caption text-ink-secondary">{t('scopePreview')}</p>
      <svg viewBox="0 0 100 60" role="img" aria-label={t('scopePreview')} className="h-20 w-full">
        <rect x="8" y="8" width="84" height="44" rx="3" fill="none" stroke="currentColor" strokeWidth="1" />
        <rect x="18" y="16" width="64" height="28" fill="currentColor" opacity="0.12" />
        <text x="50" y="34" textAnchor="middle" fontSize="6" fill="currentColor">
          {minX.toFixed(3)}, {minY.toFixed(3)} → {maxX.toFixed(3)}, {maxY.toFixed(3)}
        </text>
      </svg>
    </div>
  );
}

interface TaskSupplyPanelProps {
  sessionId?: string | null;
  ownerToken?: string | null;
}

export function TaskSupplyPanel({ sessionId, ownerToken }: TaskSupplyPanelProps) {
  const t = useT('taskSupply');
  // useT() 无参 = 全键；这里的裸键（loading/refresh/cancel/status.cancelling）
  // 全部是 common 命名空间——限定 common 才能命中 catalog（否则运行时渲染
  // 键路径回落，key-completeness 门也因此报缺失）。
  const tCommon = useT('common');
  const translateRef = useRef({ t, tCommon });
  translateRef.current = { t, tCommon };
  const [place, setPlace] = useState('');
  const [bbox, setBbox] = useState('');
  const [timeRange, setTimeRange] = useState('');
  const [roles, setRoles] = useState('subject');
  const [budget, setBudget] = useState('0');
  const [coverageRoles, setCoverageRoles] = useState<RoleCoverage[]>([]);
  const [plan, setPlan] = useState<SupplyPlan | null>(null);
  const [planDiff, setPlanDiff] = useState<PlanDiff | null>(null);
  const [analysisReturn, setAnalysisReturn] = useState<AnalysisReturn | null>(null);
  const [bindWorkflow, setBindWorkflow] = useState(false);
  const [storageMode, setStorageMode] = useState<string | null>(null);
  const [pendingChoices, setPendingChoices] = useState<Record<string, string> | null>(null);
  const sessionEpochRef = useRef(0);
  const requestEpochRef = useRef(0);
  const [busy, setBusy] = useState<'restore' | 'coverage' | 'plan' | 'execute' | 'cancel' | 'repair' | 'return' | null>(null);
  const [error, setError] = useState('');

  const describeError = useCallback((err: unknown) => {
    const fallback = translateRef.current.t('errorPrefix');
    return `${fallback}: ${describeApiError(err, fallback)}`;
  }, []);

  const isCurrentRequest = useCallback(
    (request: number, epoch: number) =>
      request === requestEpochRef.current && epoch === sessionEpochRef.current,
    [],
  );

  const restoreLatestPlan = useCallback(async () => {
    if (!sessionId) return;
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('restore');
    try {
      const listed = await listSupplyPlans(sessionId, { ownerToken });
      if (!isCurrentRequest(request, epoch)) return;
      setStorageMode(listed.storage_mode);
      const latestPlanId = listed.plan_ids[listed.plan_ids.length - 1];
      if (!latestPlanId) {
        setPlan(null);
        return;
      }
      const out = await getSupplyPlan(latestPlanId, sessionId, { ownerToken });
      if (!isCurrentRequest(request, epoch)) return;
      setStorageMode(out.storage_mode);
      setPlan(out.plan);
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [describeError, isCurrentRequest, ownerToken, sessionId]);

  // 会话/归属切换：立即使旧请求失效，再恢复该会话最近计划。
  useEffect(() => {
    sessionEpochRef.current += 1;
    requestEpochRef.current += 1;
    setPendingChoices(null);
    setBusy(null);
    setPlan(null);
    setPlanDiff(null);
    setAnalysisReturn(null);
    setBindWorkflow(false);
    setStorageMode(null);
    setCoverageRoles([]);
    setError('');
    void restoreLatestPlan();
    return () => {
      requestEpochRef.current += 1;
    };
  }, [restoreLatestPlan]);

  const activePlanId = plan?.plan_id ?? '';
  const activeJobStatus = plan?.job_status ?? '';

  useEffect(() => {
    if (!sessionId || !activePlanId || !ACTIVE_JOB_STATUSES.has(activeJobStatus)) return;
    const controller = new AbortController();
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const poll = async () => {
      try {
        const out = await getSupplyPlan(activePlanId, sessionId, {
          ownerToken,
          signal: controller.signal,
        });
        if (disposed || controller.signal.aborted) return;
        setStorageMode(out.storage_mode);
        setPlan(out.plan);
        if (ACTIVE_JOB_STATUSES.has(out.plan.job_status)) timer = setTimeout(poll, 1000);
      } catch (err) {
        if (!disposed && !controller.signal.aborted) setError(describeError(err));
      }
    };
    timer = setTimeout(poll, 1000);
    return () => {
      disposed = true;
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [activeJobStatus, activePlanId, describeError, ownerToken, sessionId]);

  const _scope = useCallback(() => {
    const bboxList = bbox.trim()
      ? bbox.split(',').map((v) => Number(v.trim())).filter((v) => Number.isFinite(v))
      : null;
    const time = timeRange.includes(',')
      ? timeRange.split(',').map((v) => v.trim())
      : null;
    return {
      session_id: sessionId ?? '',
      place: place.trim(),
      bbox: bboxList && bboxList.length === 4 ? bboxList : null,
      time_range: time && time.length === 2 ? time : null,
      roles: roles.split(',').map((r) => r.trim()).filter(Boolean),
    };
  }, [bbox, place, roles, sessionId, timeRange]);

  const runCoverage = useCallback(async () => {
    if (!sessionId || busy !== null) return;
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('coverage');
    try {
      const out = await compareTaskCoverage(_scope(), { ownerToken });
      if (!isCurrentRequest(request, epoch)) return;
      setCoverageRoles(out.coverage?.roles ?? []);
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [_scope, busy, describeError, isCurrentRequest, ownerToken, sessionId]);

  const runPlan = useCallback(async () => {
    if (!sessionId || busy !== null) return;
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('plan');
    try {
      const budgetNum = Number(budget.trim() || '0');
      const out = await createSupplyPlan(
        {
          ..._scope(),
          budget_max_bytes: Number.isFinite(budgetNum) && budgetNum > 0 ? budgetNum : null,
          previous_plan_id: plan?.plan_id,
        },
        { ownerToken },
      );
      if (!isCurrentRequest(request, epoch)) return;
      setStorageMode(out.storage_mode);
      setPlan(out.plan);
      setPlanDiff(out.plan_diff ?? null);
      setAnalysisReturn(null);
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [_scope, budget, busy, describeError, isCurrentRequest, ownerToken, plan, sessionId]);

  const chooseAlternative = useCallback(
    async (role: string, kind: string) => {
      if (!plan || !sessionId || (busy !== null && busy !== 'plan')) return;
      const nextChoices = {
        ...Object.fromEntries(plan.steps.filter((step) => step.user_choice).map((step) => [step.role, step.user_choice])),
        ...pendingChoices,
        [role]: kind,
      };
      const request = ++requestEpochRef.current;
      const epoch = sessionEpochRef.current;
      setPendingChoices(nextChoices);
      setError('');
      setBusy('plan');
      try {
        const out = await createSupplyPlan(
          { ..._scope(), budget_max_bytes: plan.budget_max_bytes, choices: nextChoices },
          { ownerToken },
        );
        if (!isCurrentRequest(request, epoch)) return;
        setStorageMode(out.storage_mode);
        setPlan(out.plan);
        setPlanDiff(null);
        setAnalysisReturn(null);
      } catch (err) {
        if (isCurrentRequest(request, epoch)) setError(describeError(err));
      } finally {
        if (isCurrentRequest(request, epoch)) {
          setPendingChoices(null);
          setBusy(null);
        }
      }
    },
    [_scope, busy, describeError, isCurrentRequest, ownerToken, pendingChoices, plan, sessionId],
  );

  const runExecute = useCallback(async () => {
    if (!sessionId || !plan || busy !== null) return;
    if (isJobActive(plan)) return;
    if (plan.state === 'requires_confirmation') {
      // 选择即重建已覆盖该路径；防御性提示（不静默执行需确认的计划）
      setError(translateRef.current.t('executeBlocked'));
      return;
    }
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('execute');
    setAnalysisReturn(null);
    try {
      const out = await executeSupplyPlan(plan.plan_id, sessionId, true, [], { ownerToken });
      if (!isCurrentRequest(request, epoch)) return;
      setPlan({
        ...out.plan,
        job_id: out.job_id ?? out.plan.job_id,
        job_status: out.job_status ?? out.plan.job_status,
        job_attempt: out.job_attempt ?? out.plan.job_attempt,
      });
      if (!out.success) {
        setError(executeFailureMessage(out, translateRef.current.tCommon));
      }
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [busy, describeError, isCurrentRequest, ownerToken, plan, sessionId]);

  const runCancel = useCallback(async () => {
    if (!sessionId || !plan || busy !== null || !canCancelPlan(plan)) return;
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('cancel');
    try {
      const out = await cancelSupplyPlan(plan.plan_id, sessionId, { ownerToken });
      if (!isCurrentRequest(request, epoch)) return;
      if (!out.success) throw new Error(translateRef.current.tCommon('operationFailed'));
      if (out.plan) setPlan(out.plan);
      const refreshed = await getSupplyPlan(plan.plan_id, sessionId, { ownerToken });
      if (!isCurrentRequest(request, epoch)) return;
      setStorageMode(refreshed.storage_mode);
      setPlan(refreshed.plan);
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [busy, describeError, isCurrentRequest, ownerToken, plan, sessionId]);

  const runRepair = useCallback(async () => {
    if (!sessionId || !plan || busy !== null || plan.repair_depth >= 1) return;
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('repair');
    try {
      const out = await createSupplyPlan(
        {
          ..._scope(),
          budget_max_bytes: plan.budget_max_bytes,
          repair_of_plan_id: plan.plan_id,
        },
        { ownerToken },
      );
      if (!isCurrentRequest(request, epoch)) return;
      setStorageMode(out.storage_mode);
      setPlan(out.plan);
      setPlanDiff(out.plan_diff ?? null);
      setAnalysisReturn(null);
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [_scope, busy, describeError, isCurrentRequest, ownerToken, plan, sessionId]);

  const runAnalysisReturn = useCallback(async () => {
    if (!sessionId || !plan || busy !== null) return;
    const request = ++requestEpochRef.current;
    const epoch = sessionEpochRef.current;
    setError('');
    setBusy('return');
    try {
      const out = await returnSupplyToAnalysis(
        plan.plan_id,
        sessionId,
        bindWorkflow,
        { ownerToken },
      );
      if (!isCurrentRequest(request, epoch)) return;
      setAnalysisReturn(out.return);
    } catch (err) {
      if (isCurrentRequest(request, epoch)) setError(describeError(err));
    } finally {
      if (isCurrentRequest(request, epoch)) setBusy(null);
    }
  }, [bindWorkflow, busy, describeError, isCurrentRequest, ownerToken, plan, sessionId]);

  const hasScope = Boolean(place.trim() || bbox.trim());
  const scopeBbox = bbox.trim()
    ? bbox.split(',').map((value) => Number(value.trim()))
    : null;
  const validScopeBbox = scopeBbox?.length === 4 && scopeBbox.every(Number.isFinite)
    ? scopeBbox
    : null;

  return (
    <div
      className="flex h-full flex-col gap-2 overflow-y-auto p-2.5"
      data-testid="task-supply-panel"
      data-storage-mode={storageMode ?? undefined}
    >
      <div className="flex items-start gap-1.5">
        <p className="flex-1 text-caption text-ink-secondary">{t('hint')}</p>
        <button
          type="button"
          data-testid="tds-refresh"
          disabled={!sessionId || busy !== null}
          onClick={() => void restoreLatestPlan()}
          className="h-control-md rounded-md border border-edge-subtle bg-surface px-2 text-caption hover:bg-surface-hover disabled:opacity-50"
        >
          {busy === 'restore' ? tCommon('common.loading') : tCommon('common.refresh')}
        </button>
      </div>
      <div className="flex flex-col gap-1.5">
        <label className="text-caption text-ink-secondary" htmlFor="tds-place">{t('place')}</label>
        <input
          id="tds-place"
          data-testid="tds-place"
          value={place}
          onChange={(e) => setPlace(e.target.value)}
          placeholder={t('placePlaceholder')}
          className="h-control-md w-full rounded-md border border-edge-subtle bg-surface px-2 text-body"
        />
        <label className="text-caption text-ink-secondary" htmlFor="tds-bbox">{t('bbox')}</label>
        <input
          id="tds-bbox"
          data-testid="tds-bbox"
          value={bbox}
          onChange={(e) => setBbox(e.target.value)}
          placeholder={t('bboxPlaceholder')}
          className="h-control-md w-full rounded-md border border-edge-subtle bg-surface px-2 text-body"
        />
        <label className="text-caption text-ink-secondary" htmlFor="tds-time">{t('timeRange')}</label>
        <input
          id="tds-time"
          data-testid="tds-time"
          value={timeRange}
          onChange={(e) => setTimeRange(e.target.value)}
          placeholder={t('timePlaceholder')}
          className="h-control-md w-full rounded-md border border-edge-subtle bg-surface px-2 text-body"
        />
        <label className="text-caption text-ink-secondary" htmlFor="tds-roles">{t('roles')}</label>
        <input
          id="tds-roles"
          data-testid="tds-roles"
          value={roles}
          onChange={(e) => setRoles(e.target.value)}
          placeholder={t('rolesPlaceholder')}
          className="h-control-md w-full rounded-md border border-edge-subtle bg-surface px-2 text-body"
        />
        <label className="text-caption text-ink-secondary" htmlFor="tds-budget">{t('budget')}</label>
        <input
          id="tds-budget"
          data-testid="tds-budget"
          value={budget}
          onChange={(e) => setBudget(e.target.value)}
          inputMode="numeric"
          className="h-control-md w-full rounded-md border border-edge-subtle bg-surface px-2 text-body"
        />
      </div>
      <ScopePreview bbox={validScopeBbox} />
      <div className="flex gap-1.5">
        <button
          type="button"
          data-testid="tds-run-coverage"
          disabled={!hasScope || busy !== null || !sessionId}
          onClick={runCoverage}
          className="h-control-md flex-1 rounded-md border border-edge-subtle bg-surface text-body hover:bg-surface-hover disabled:opacity-50"
        >
          {busy === 'coverage' ? t('running') : t('runCoverage')}
        </button>
        <button
          type="button"
          data-testid="tds-create-plan"
          disabled={!hasScope || busy !== null || !sessionId}
          onClick={runPlan}
          className="h-control-md flex-1 rounded-md border border-edge-subtle bg-surface text-body hover:bg-surface-hover disabled:opacity-50"
        >
          {busy === 'plan' ? t('creating') : t('createPlan')}
        </button>
      </div>
      {error ? (
        <p className="text-caption text-status-critical" data-testid="tds-error" role="alert">{error}</p>
      ) : null}

      {coverageRoles.length > 0 ? (
        <section aria-label={t('coverageTitle')} className="flex flex-col gap-1.5">
          <h3 className="text-caption font-medium text-ink">{t('coverageTitle')}</h3>
          {coverageRoles.map((rc) => (
            <div key={rc.role} className="rounded-md border border-edge-subtle p-1.5">
              <p className="text-caption font-medium text-ink">{rc.role}</p>
              {rc.evaluations.length === 0 ? (
                <ul className="text-caption text-ink-secondary">
                  {(rc.unknown_reasons ?? []).map((u, i) => (
                    <li key={i}>{u}</li>
                  ))}
                </ul>
              ) : (
                rc.evaluations.map((ev) => (
                  <div key={ev.candidate_id} className="mt-1 flex flex-col gap-0.5 text-caption" data-testid="tds-eval-row">
                    <span className="text-ink">
                      {ev.candidate_id} — {verdictLabel(ev.verdict, tCommon)}
                    </span>
                    <span className="text-ink-secondary" data-testid="tds-candidate-evidence">
                      {t('spatialRatio')}: {ev.spatial_ratio == null ? '—' : `${Math.round(ev.spatial_ratio * 100)}%`}
                      {' · '}{t('temporal')}: {ev.temporal_verdict}
                      {' · '}{t('completeness')}: {ev.completeness}
                      {ev.ranking_factors?.channel ? ` · ${String(ev.ranking_factors.channel)}` : ''}
                      {ev.ranking_factors?.revision_known === false ? ` · ${t('revisionUnknown')}` : ''}
                    </span>
                    {(ev.gaps ?? []).map((g, i) => (
                      <span key={i} className="text-ink-secondary">
                        {g.dimension}: {g.detail}
                      </span>
                    ))}
                    {(ev.disclosures ?? []).map((d, i) => (
                      <span key={i} className="text-ink-secondary">{d}</span>
                    ))}
                  </div>
                ))
              )}
            </div>
          ))}
        </section>
      ) : null}

      {plan ? (
        <section aria-label={t('planTitle')} className="flex flex-col gap-1.5">
          <h3 className="text-caption font-medium text-ink">{t('planTitle')}</h3>
          <p className="text-caption text-ink-secondary" data-testid="tds-plan-state">
            {t('planState')}: {stateLabel(plan.state, tCommon)}
            {plan.budget_status === 'exceeded' ? ` — ${t('budgetExceeded')}` : ''}
          </p>
          {plan.job_status ? (
            <p className="text-caption text-ink-secondary" data-testid="tds-job-status">
              {t('jobStatus')}: {plan.job_status}
              {plan.job_attempt > 0 ? ` · ${t('jobAttempt')}: ${plan.job_attempt}` : ''}
            </p>
          ) : null}
          {plan.parent_plan_id ? (
            <p className="text-caption text-ink-secondary" data-testid="tds-parent-plan">
              {t('parentPlan')}: {plan.parent_plan_id}
              {plan.parent_receipt_ref ? ` · ${t('parentReceipt')}: ${plan.parent_receipt_ref}` : ''}
              {plan.repair_depth > 0 ? ` · ${t('repairDepth')}: ${plan.repair_depth}` : ''}
            </p>
          ) : null}
          {planDiff ? (
            <div className="rounded-md border border-edge-subtle p-1.5 text-caption text-ink-secondary" data-testid="tds-plan-diff">
              <p className="font-medium text-ink">{t('planDiff')}</p>
              <p>{t('reusableRoles')}: {planDiff.reusable_roles.join(', ') || '—'}</p>
              <p>{t('invalidatedRoles')}: {planDiff.invalidated_roles.join(', ') || '—'}</p>
              <p>{t('addedRoles')}: {planDiff.added_roles.join(', ') || '—'}</p>
              <p>{t('removedRoles')}: {planDiff.removed_roles.join(', ') || '—'}</p>
            </div>
          ) : null}
          {plan.last_error ? (
            <p className="text-caption text-status-critical" data-testid="tds-job-error">
              {plan.last_error}
            </p>
          ) : null}
          {plan.steps.map((s) => (
            <div key={s.role} className="rounded-md border border-edge-subtle p-1.5" data-testid="tds-step">
              <p className="text-caption font-medium text-ink">
                {s.role} — {actionLabel(s.action, tCommon)}
                {s.candidate_id ? ` (${s.candidate_id})` : ''}
              </p>
              {(s.disclosures ?? []).map((d, i) => (
                <p key={i} className="text-caption text-ink-secondary">{d}</p>
              ))}
              {s.outcome && s.outcome !== 'pending' ? (
                <p className="text-caption text-ink-secondary">
                  {t('stepOutcome')}: {outcomeLabel(s.outcome, tCommon)}
                  {s.receipt_ref ? ` · ${t('receipt')}: ${s.receipt_ref}` : ''}
                </p>
              ) : null}
              {(s.alternatives ?? []).length > 0 ? (
                <div className="mt-1 flex flex-col gap-1">
                  <span className="text-caption text-ink-secondary">{t('alternatives')}</span>
                  {s.alternatives.map((a) => (
                    <label key={a.kind} className="flex items-center gap-1 text-caption">
                      <input
                        type="radio"
                        name={`tds-choice-${s.role}`}
                        checked={(pendingChoices?.[s.role] ?? s.user_choice) === a.kind}
                        disabled={busy !== null && busy !== 'plan'}
                        onChange={() => chooseAlternative(s.role, a.kind)}
                      />
                      <span>{a.kind}: {a.note}</span>
                    </label>
                  ))}
                </div>
              ) : null}
            </div>
          ))}
          <div className="flex gap-1.5">
            <button
              type="button"
              data-testid="tds-execute"
              disabled={busy !== null || plan.state !== 'ready' || isJobActive(plan) || !sessionId}
              onClick={runExecute}
              className="h-control-md flex-1 rounded-md border border-edge-subtle bg-surface text-body hover:bg-surface-hover disabled:opacity-50"
            >
              {busy === 'execute' ? t('executing') : t('approveExecute')}
            </button>
            <button
              type="button"
              data-testid="tds-cancel"
              disabled={busy !== null || !canCancelPlan(plan) || !sessionId}
              onClick={() => void runCancel()}
              className="h-control-md rounded-md border border-edge-subtle bg-surface text-body hover:bg-surface-hover disabled:opacity-50"
            >
              {busy === 'cancel' ? tCommon('common.status.cancelling') : tCommon('common.cancel')}
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              data-testid="tds-repair"
              disabled={busy !== null || plan.state !== 'partial' || plan.repair_depth >= 1 || !sessionId}
              onClick={() => void runRepair()}
              className="h-control-md rounded-md border border-edge-subtle bg-surface px-2 text-caption hover:bg-surface-hover disabled:opacity-50"
            >
              {busy === 'repair' ? t('repairing') : t('repairPlan')}
            </button>
            <button
              type="button"
              data-testid="tds-analysis-return"
              disabled={busy !== null || !['completed', 'partial'].includes(plan.state) || !sessionId}
              onClick={() => void runAnalysisReturn()}
              className="h-control-md rounded-md border border-edge-subtle bg-surface px-2 text-caption hover:bg-surface-hover disabled:opacity-50"
            >
              {busy === 'return' ? t('returning') : t('returnToAnalysis')}
            </button>
            <label className="flex items-center gap-1 text-caption text-ink-secondary">
              <input
                type="checkbox"
                data-testid="tds-bind-workflow"
                checked={bindWorkflow}
                onChange={(event) => setBindWorkflow(event.target.checked)}
              />
              {t('bindWorkflow')}
            </label>
          </div>
          {analysisReturn ? (
            <div className="rounded-md border border-edge-subtle p-1.5" data-testid="tds-analysis-return">
              <p className="text-caption font-medium text-ink">{t('analysisReturn')}</p>
              <p className="text-caption text-ink-secondary" data-testid="tds-readiness">
                {t('supplyReady')}: {String(analysisReturn.supply_ready)}
                {' · '}{t('analysisReady')}: {String(analysisReturn.analysis_ready)}
                {' · '}{t('partialReady')}: {String(analysisReturn.partial_ready)}
              </p>
              <p className="text-caption text-ink-secondary">
                {t('parentReceipt')}: {analysisReturn.parent_receipt_ref}
              </p>
              {analysisReturn.typed_gaps.length ? (
                <ul className="text-caption text-status-critical" data-testid="tds-typed-gaps">
                  {analysisReturn.typed_gaps.map((gap, index) => (
                    <li key={`${gap.role}-${gap.code}-${index}`}>{gap.role}: {gap.code}</li>
                  ))}
                </ul>
              ) : (
                <p className="text-caption text-ink-secondary">{t('noTypedGaps')}</p>
              )}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
