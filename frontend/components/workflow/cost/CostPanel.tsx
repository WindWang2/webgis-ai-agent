'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  createWorkflowBudget,
  formatMicroUsd,
  getWorkflowCosts,
  updateWorkflowBudget,
  type WorkflowCostsWire,
} from '@/lib/workflow/costs';
import { describeApiError } from '@/lib/api/transport';

/**
 * 工作流成本面板（ADR-0338 WP5/WP6）：运行成本合计与时间序列 +
 * 预算进度（阈值 / 已用 / 暂停位）+ 阈值事件清单。预算创建/启停
 * 为内联动作（键盘可达）；无物化样本 → 「—」诚实降级。
 */
export function CostPanel({
  projectId,
  workflowId,
}: {
  projectId: string;
  workflowId: string;
}) {
  const t = useT('workflowSchedule');
  const thresholdInputId = useId();
  const statusId = useId();
  const [data, setData] = useState<WorkflowCostsWire | null>(null);
  const [busy, setBusy] = useState(false);
  const [threshold, setThreshold] = useState('');
  const [pause, setPause] = useState(false);
  const [usageScope, setUsageScope] = useState<'workflow_runs' | 'chat_sessions' | 'all'>('workflow_runs');
  // ADR-0341 WP2：口径切换——chat_sessions/all 仅项目级预算承载。
  const projectBasis = usageScope !== 'workflow_runs';
  const [note, setNote] = useState('');

  const load = async () => {
    setBusy(true);
    setNote('');
    try {
      const resp = await getWorkflowCosts(projectId, workflowId);
      setData(resp);
    } catch (err) {
      setNote(describeApiError(err, t('costs.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const createBudget = async () => {
    const micro = Number(threshold);
    if (busy || !Number.isInteger(micro) || micro <= 0) return;
    setBusy(true);
    setNote('');
    try {
      // ADR-0341 WP2：口径切换 —— chat_sessions/all 仅项目级预算承载
      // （聊天用量无 workflow 归属面）；workflow_runs 保持 workflow 作用域。
      const projectBasis = usageScope !== 'workflow_runs';
      await createWorkflowBudget(projectId, {
        scope: projectBasis ? 'project' : 'workflow',
        threshold_micro_usd: micro,
        workflow_id: projectBasis ? null : workflowId,
        pause_scheduling: projectBasis ? false : pause,
        usage_scope: usageScope,
      });
      setThreshold('');
      await load();
      setNote(t('costs.budgetCreated'));
    } catch (err) {
      setNote(describeApiError(err, t('costs.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const toggleBudget = async (budgetId: string, enabled: boolean) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      await updateWorkflowBudget(projectId, budgetId, { enabled: !enabled });
      await load();
    } catch (err) {
      setNote(describeApiError(err, t('costs.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  // F232：按 usageScope 选择预算 —— workflow_runs 看 workflow 作用域，
  // chat_sessions/all 只由项目级预算承载（否则切换口径后项目预算不可见）。
  const budget = data?.budgets.find((b) => b.scope === (projectBasis ? 'project' : 'workflow')) ?? null;
  const used = data?.cost_total_micro_usd ?? null;
  const ratio = budget && used != null && budget.threshold_micro_usd > 0
    ? Math.min(1, used / budget.threshold_micro_usd)
    : null;

  return (
    <div className="space-y-1.5" data-testid="wf-cost-panel">
      <div className="flex flex-wrap items-center gap-1.5">
        <p className="text-[13px] font-semibold text-[var(--theme-text-primary)]">
          {t('costs.title')}
        </p>
        <button
          type="button"
          data-testid="wf-cost-load"
          disabled={busy}
          onClick={() => void load()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
        >
          {t('costs.load')}
        </button>
      </div>

      {data && (
        <div className="space-y-1 text-xs" data-testid="wf-cost-body">
          <p data-testid="wf-cost-total">
            {t('costs.totalLine', {
              total: formatMicroUsd(used),
              source: data.cost_source ?? '—',
            })}
          </p>
          {budget && (
            <div data-testid="wf-cost-budget">
              <p>
                {t('costs.budgetLine', {
                  used: formatMicroUsd(used),
                  threshold: formatMicroUsd(budget.threshold_micro_usd),
                })}
                {budget.pause_scheduling ? ` · ${t('costs.pauseOn')}` : ''}
                {!budget.enabled ? ` · ${t('costs.disabled')}` : ''}
              </p>
              {ratio != null && (
                <div
                  role="progressbar"
                  aria-valuenow={Math.round(ratio * 100)}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-label={t('costs.progressAria')}
                  data-testid="wf-cost-progress"
                  className="h-1.5 w-full overflow-hidden rounded-pill bg-[var(--theme-surface-sunken)]"
                >
                  <div
                    className="h-full bg-[var(--theme-accent)]"
                    style={{ width: `${Math.round(ratio * 100)}%` }}
                  />
                </div>
              )}
              {budget.enabled && (
                <button
                  type="button"
                  data-testid={`wf-cost-budget-disable-${budget.id}`}
                  disabled={busy}
                  onClick={() => void toggleBudget(budget.id, budget.enabled)}
                  className="mt-1 rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
                >
                  {t('costs.disableBudget')}
                </button>
              )}
            </div>
          )}
          {data.threshold_events.length > 0 && (
            <ul aria-label={t('costs.eventsAria')} className="space-y-0.5"
              data-testid="wf-cost-events">
              {data.threshold_events.map((ev) => (
                <li key={ev.id} className="font-mono text-[11px] opacity-80">
                  {t('costs.eventLine', {
                    cost: formatMicroUsd(ev.cost_micro_usd),
                    threshold: formatMicroUsd(ev.threshold_micro_usd),
                    scope: ev.scope ?? '—',
                  })}
                </li>
              ))}
            </ul>
          )}
          {data.series.length > 0 && (
            <p className="font-mono text-[11px] opacity-70" data-testid="wf-cost-series">
              {t('costs.seriesLine', { points: data.series.length })}
            </p>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-1.5">
        <label className="flex items-center gap-1 text-xs" htmlFor={thresholdInputId}>
          <span className="opacity-70">{t('costs.thresholdLabel')}</span>
          <input
            id={thresholdInputId}
            type="number"
            min={1}
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            className="w-28 rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 text-xs"
            aria-label={t('costs.thresholdLabel')}
          />
        </label>
        <label className="flex items-center gap-1 text-xs">
          <input
            type="checkbox"
            checked={projectBasis ? false : pause}
            disabled={projectBasis}
            onChange={(e) => setPause(e.target.checked)}
            data-testid="wf-cost-pause-optin"
            aria-disabled={projectBasis}
          />
          <span className="opacity-70">
            {projectBasis ? t('costs.pauseNABasis') : t('costs.pauseOptin')}
          </span>
        </label>
        <select
          aria-label={t('costs.usageScopeAria')}
          data-testid="wf-cost-usage-scope"
          value={usageScope}
          onChange={(e) => setUsageScope(e.target.value as 'workflow_runs' | 'chat_sessions' | 'all')}
          className="rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1 py-0.5 text-xs"
        >
          <option value="workflow_runs">{t('costs.usageScope_workflow_runs')}</option>
          <option value="chat_sessions">{t('costs.usageScope_chat_sessions')}</option>
          <option value="all">{t('costs.usageScope_all')}</option>
        </select>
        <button
          type="button"
          data-testid="wf-cost-budget-create"
          disabled={busy || !Number.isInteger(Number(threshold)) || Number(threshold) <= 0}
          onClick={() => void createBudget()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t('costs.createBudget')}
        </button>
      </div>

      <p id={statusId} aria-live="polite" data-testid="wf-cost-note"
        className="text-xs opacity-70">
        {note || ''}
      </p>
    </div>
  );
}
