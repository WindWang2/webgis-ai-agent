'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  createWorkflowSla,
  deleteWorkflowSla,
  getWorkflowSlaCompliance,
  listWorkflowSlas,
  type SlaWire,
} from '@/lib/workflow/governance';
import { describeApiError } from '@/lib/api/transport';

/**
 * 运行 SLA 面板（ADR-0341 WP4/WP6）：SLA 声明清单（状态机位如实披露）
 * + 达成率原生 SVG 环（role=img + aria-label；无样本诚实降级）+ 内联
 * 创建（project/workflow 作用域 × 三项判据，键盘可达）。
 */
export function SlaPanel({
  projectId,
  workflowId,
}: {
  projectId: string;
  workflowId: string;
}) {
  const t = useT('workflowSchedule');
  const statusId = useId();
  const [slas, setSlas] = useState<SlaWire[] | null>(null);
  const [compliance, setCompliance] = useState<{ rate: number | null; evaluated: number; breaches: Record<string, number> } | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [maxDuration, setMaxDuration] = useState('');
  const [minRate, setMinRate] = useState('');
  const [maxQueue, setMaxQueue] = useState('');

  const load = async () => {
    setBusy(true);
    setNote('');
    try {
      const [list, comp] = await Promise.all([
        listWorkflowSlas(projectId, { workflowId }),
        getWorkflowSlaCompliance(projectId, { workflowId }),
      ]);
      setSlas(list.slas);
      setCompliance({
        rate: comp.rate,
        evaluated: comp.evaluated_runs,
        breaches: comp.breach_reasons ?? {},
      });
    } catch (err) {
      setNote(describeApiError(err, t('sla.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const create = async () => {
    if (busy) return;
    const durationMs = Number(maxDuration);
    const rate = Number(minRate);
    const queueMin = Number(maxQueue);
    const body: Parameters<typeof createWorkflowSla>[1] = { scope: 'workflow', workflow_id: workflowId };
    if (maxDuration !== '' && Number.isInteger(durationMs) && durationMs > 0) body.max_duration_ms = durationMs;
    if (minRate !== '' && rate > 0 && rate <= 1) body.min_success_rate = rate;
    if (maxQueue !== '' && Number.isInteger(queueMin) && queueMin > 0) body.max_queue_minutes = queueMin;
    if (body.max_duration_ms == null && body.min_success_rate == null && body.max_queue_minutes == null) return;
    setBusy(true);
    setNote('');
    try {
      await createWorkflowSla(projectId, body);
      setMaxDuration('');
      setMinRate('');
      setMaxQueue('');
      await load();
      setNote(t('sla.created'));
    } catch (err) {
      setNote(describeApiError(err, t('sla.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (slaId: string) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      await deleteWorkflowSla(projectId, slaId);
      await load();
    } catch (err) {
      setNote(describeApiError(err, t('sla.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  // 静态键映射表（i18n 动态键棘轮 ADR-0330 WP6-2：本目录禁拼接）。
  const REASON_KEYS: Record<string, string> = {
    max_duration_ms: 'sla.reason_max_duration_ms',
    min_success_rate: 'sla.reason_min_success_rate',
    max_queue_minutes: 'sla.reason_max_queue_minutes',
  };

  // 原生 SVG 环（达成率；无样本不渲染数字环——诚实降级）。
  const ratePct = compliance?.rate != null ? Math.round(compliance.rate * 100) : null;
  const ringRadius = 14;
  const circumference = 2 * Math.PI * ringRadius;
  const dash = ratePct != null ? (circumference * ratePct) / 100 : 0;

  return (
    <div className="space-y-1.5" data-testid="wf-sla-panel">
      <div className="flex flex-wrap items-center gap-1.5">
        <p className="text-[13px] font-semibold text-[var(--theme-text-primary)]">
          {t('sla.title')}
        </p>
        <button
          type="button"
          data-testid="wf-sla-load"
          disabled={busy}
          onClick={() => void load()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
        >
          {t('sla.load')}
        </button>
      </div>

      {compliance && (
        <div className="flex items-center gap-2 text-xs" data-testid="wf-sla-compliance">
          {ratePct != null ? (
            <svg
              width="36"
              height="36"
              viewBox="0 0 36 36"
              role="img"
              aria-label={t('sla.complianceAria', { rate: ratePct })}
              data-testid="wf-sla-ring"
            >
              <circle cx="18" cy="18" r={ringRadius} fill="none"
                stroke="var(--theme-surface-sunken)" strokeWidth="4" />
              <circle cx="18" cy="18" r={ringRadius} fill="none"
                stroke="var(--theme-accent)" strokeWidth="4"
                strokeDasharray={`${dash} ${circumference}`}
                strokeLinecap="round"
                transform="rotate(-90 18 18)" />
              <text x="18" y="21" textAnchor="middle" fontSize="9"
                fill="var(--theme-text-primary)">{ratePct}%</text>
            </svg>
          ) : (
            <span className="opacity-70">{t('sla.noSamples')}</span>
          )}
          <span className="opacity-70">
            {t('sla.evaluatedLine', { runs: compliance.evaluated })}
            {Object.keys(compliance.breaches).length > 0
              ? ` · ${Object.entries(compliance.breaches).map(([k, v]) => `${t(REASON_KEYS[k] ?? k)}×${v}`).join(', ')}`
              : ''}
          </span>
        </div>
      )}

      {slas && slas.length > 0 && (
        <ul aria-label={t('sla.listAria')} className="space-y-0.5" data-testid="wf-sla-list">
          {slas.map((sla) => (
            <li key={sla.id} className="flex items-center gap-1.5 font-mono text-[11px] opacity-80">
              <span data-testid={`wf-sla-state-${sla.id}`}>
                {sla.last_state === 'breached' ? t('sla.stateBreached')
                  : sla.last_state === 'ok' ? t('sla.stateOk')
                    : t('sla.stateUnevaluated')}
              </span>
              <span>
                {sla.max_duration_ms != null ? t('sla.durationLine', { ms: sla.max_duration_ms }) : ''}
                {sla.min_success_rate != null ? ` · ${t('sla.rateLine', { rate: Math.round(sla.min_success_rate * 100) })}` : ''}
                {sla.max_queue_minutes != null ? ` · ${t('sla.queueLine', { minutes: sla.max_queue_minutes })}` : ''}
              </span>
              <button
                type="button"
                data-testid={`wf-sla-delete-${sla.id}`}
                disabled={busy}
                onClick={() => void remove(sla.id)}
                className="rounded-pill border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] hover:bg-[var(--theme-surface-raised)] disabled:opacity-40"
              >
                {t('sla.delete')}
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-1.5">
        <input
          type="number"
          min={1}
          value={maxDuration}
          onChange={(e) => setMaxDuration(e.target.value)}
          placeholder={t('sla.durationPlaceholder')}
          aria-label={t('sla.durationPlaceholder')}
          data-testid="wf-sla-duration-input"
          className="w-28 rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 text-xs"
        />
        <input
          type="number"
          min={1}
          max={100}
          value={minRate}
          onChange={(e) => setMinRate(e.target.value)}
          placeholder={t('sla.ratePlaceholder')}
          aria-label={t('sla.ratePlaceholder')}
          data-testid="wf-sla-rate-input"
          className="w-16 rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 text-xs"
        />
        <input
          type="number"
          min={1}
          value={maxQueue}
          onChange={(e) => setMaxQueue(e.target.value)}
          placeholder={t('sla.queuePlaceholder')}
          aria-label={t('sla.queuePlaceholder')}
          data-testid="wf-sla-queue-input"
          className="w-16 rounded-sm border border-[var(--theme-border)] bg-[var(--theme-surface-raised)] px-1.5 py-0.5 text-xs"
        />
        <button
          type="button"
          data-testid="wf-sla-create"
          disabled={busy || (maxDuration === '' && minRate === '' && maxQueue === '')}
          onClick={() => void create()}
          className="rounded-md border border-[var(--theme-border)] px-2 py-0.5 text-xs font-medium hover:bg-[var(--theme-surface-raised)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t('sla.create')}
        </button>
      </div>

      <p id={statusId} aria-live="polite" data-testid="wf-sla-note"
        className="text-xs opacity-70">
        {note || ''}
      </p>
    </div>
  );
}

export default SlaPanel;
