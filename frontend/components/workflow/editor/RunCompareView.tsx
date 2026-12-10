'use client';
/**
 * RunCompareView — step-level run diff beside the run-inspector (ADR-0324).
 *
 * Entry is the「对比另一次运行」button; picking a peer run and fetching
 * renders a side-by-side two-column diff table (`role="table"` + caption +
 * `th scope`, keyboard reachable — native table semantics, no color-only
 * signals: every diff row carries a textual change-kind list and a
 * `data-diff` marker). Data flows through `lib/workflow/compare.ts`
 * (fetch + pure row projection); the component holds only selection state.
 */
import { useId, useState } from 'react';

import { InlineNotice } from '@/components/shared/inline-notice';
import { StatusBadge } from '@/components/shared/status-badge';
import { useT } from '@/lib/i18n/useT';
import {
  fetchRunDiff,
  formatDurationMs,
  runDiffRows,
  shortFingerprint,
  type RunDiffWire,
} from '@/lib/workflow/compare';
import type { WorkflowRunSummary } from '@/lib/api/project';

export interface RunCompareViewProps {
  projectId: string;
  workflowId: string;
  currentRunId: string;
  runs: WorkflowRunSummary[];
}

/**
 * 变化维度 → 静态 i18n 键（ADR-0336 WP10：替代 ``t(`compare.kind.${kind}`)``
 * 模板串拼接 —— kinds 是 changeKindsOf 的封闭词表（status/duration/
 * fingerprint/params/bindings/tool ↔ catalog compare.kind.* 一一对应），
 * 静态映射让 key-completeness 扫描器可静态验证全部键；词表外回退原文。
 */
const CHANGE_KIND_LABELS: Record<string, string> = {
  status: 'compare.kind.status',
  duration: 'compare.kind.duration',
  fingerprint: 'compare.kind.fingerprint',
  params: 'compare.kind.params',
  bindings: 'compare.kind.bindings',
  tool: 'compare.kind.tool',
} as const;

export function RunCompareView({ projectId, workflowId, currentRunId, runs }: RunCompareViewProps) {
  const t = useT('workflowEditor');
  const uid = useId();
  const [open, setOpen] = useState(false);
  const [peerId, setPeerId] = useState('');
  const [diff, setDiff] = useState<RunDiffWire | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const peers = runs.filter((r) => r.id !== currentRunId);

  async function handleFetch() {
    if (!peerId || peerId === currentRunId || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await fetchRunDiff(projectId, workflowId, currentRunId, peerId);
      setDiff(next);
    } catch {
      setError(t('compare.error'));
      setDiff(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby={`${uid}-heading`} data-testid="run-compare" className="space-y-2">
      <h3
        id={`${uid}-heading`}
        className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]"
      >
        {t('compare.title')}
      </h3>
      {!open ? (
        <button
          type="button"
          data-testid="run-compare-open"
          onClick={() => setOpen(true)}
          className="w-full rounded-sm border border-[var(--theme-border)] px-2 py-1 text-[11px] text-[var(--theme-text-secondary)] hover:bg-[var(--theme-bg-hover)]"
        >
          {t('compare.entry')}
        </button>
      ) : (
        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            <label className="sr-only" htmlFor={`${uid}-peer`}>
              {t('compare.pick')}
            </label>
            <select
              id={`${uid}-peer`}
              value={peerId}
              onChange={(e) => {
                setPeerId(e.target.value);
                setDiff(null);
                setError(null);
              }}
              data-testid="run-compare-peer"
              className="min-w-0 flex-1 rounded border px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
              style={{
                backgroundColor: 'var(--theme-bg-input)',
                borderColor: 'var(--theme-border)',
                color: 'var(--theme-text-primary)',
              }}
            >
              <option value="">{t('compare.pick')}</option>
              {peers.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id.slice(0, 10)} · {r.status}
                </option>
              ))}
            </select>
            <button
              type="button"
              data-testid="run-compare-fetch"
              onClick={() => {
                void handleFetch();
              }}
              disabled={!peerId || busy}
              className="rounded-sm border border-[var(--theme-border)] px-2 py-1 text-[11px] text-[var(--theme-text-secondary)] hover:bg-[var(--theme-bg-hover)] disabled:opacity-60"
            >
              {t('compare.fetch')}
            </button>
            <button
              type="button"
              aria-label={t('compare.close')}
              onClick={() => {
                setOpen(false);
                setDiff(null);
                setError(null);
              }}
              className="text-[11px] text-[var(--theme-text-muted)] hover:underline"
            >
              ✕
            </button>
          </div>

          {busy && <p className="text-[11px] text-[var(--theme-text-muted)]">{t('compare.loading')}</p>}
          {error && <InlineNotice variant="error">{error}</InlineNotice>}

          {diff && (
            <table
              role="table"
              data-testid="run-compare-table"
              className="w-full border-collapse text-left text-[10px]"
            >
              <caption className="sr-only">{t('compare.caption')}</caption>
              <thead>
                <tr>
                  <th scope="col" className="border-b border-[var(--theme-border)] px-1.5 py-1 font-semibold text-[var(--theme-text-muted)]">
                    {t('compare.col.step')}
                  </th>
                  <th scope="col" className="border-b border-[var(--theme-border)] px-1.5 py-1 font-semibold text-[var(--theme-text-muted)]">
                    {t('compare.col.runA')}
                  </th>
                  <th scope="col" className="border-b border-[var(--theme-border)] px-1.5 py-1 font-semibold text-[var(--theme-text-muted)]">
                    {t('compare.col.runB')}
                  </th>
                  <th scope="col" className="border-b border-[var(--theme-border)] px-1.5 py-1 font-semibold text-[var(--theme-text-muted)]">
                    {t('compare.col.change')}
                  </th>
                </tr>
              </thead>
              <tbody>
                {runDiffRows(diff).map((row) => (
                  <tr
                    key={`${row.kind}-${row.stepId}`}
                    data-testid={`run-compare-row-${row.stepId}`}
                    data-diff={row.kind !== 'added' && row.kind !== 'removed' ? 'true' : row.kind}
                    className={row.kinds.length > 0 ? 'bg-[var(--theme-bg-hover)]' : undefined}
                  >
                    <th scope="row" className="px-1.5 py-1 font-mono font-normal text-[var(--theme-text-primary)]">
                      {row.stepId}
                    </th>
                    <td className="px-1.5 py-1 text-[var(--theme-text-secondary)]">
                      {row.kind === 'added' ? (
                        '—'
                      ) : (
                        <div className="space-y-0.5">
                          {row.statusA && <StatusBadge status={row.statusA} />}
                          <div>{formatDurationMs(row.durationA)}</div>
                          <div className="font-mono text-[var(--theme-text-muted)]">{shortFingerprint(row.fingerprintA)}</div>
                        </div>
                      )}
                    </td>
                    <td className="px-1.5 py-1 text-[var(--theme-text-secondary)]">
                      {row.kind === 'removed' ? (
                        '—'
                      ) : (
                        <div className="space-y-0.5">
                          {row.statusB && <StatusBadge status={row.statusB} />}
                          <div>{formatDurationMs(row.durationB)}</div>
                          <div className="font-mono text-[var(--theme-text-muted)]">{shortFingerprint(row.fingerprintB)}</div>
                        </div>
                      )}
                    </td>
                    <td className="px-1.5 py-1 text-[var(--theme-text-secondary)]">
                      {row.kind === 'added' && t('compare.added')}
                      {row.kind === 'removed' && t('compare.removed')}
                      {row.kind === 'changed' && (
                        <div className="space-y-0.5">
                          {row.kinds.map((kind) => (
                            <span key={kind} className="block" data-kind={kind}>
                              {CHANGE_KIND_LABELS[kind] ? t(CHANGE_KIND_LABELS[kind] as Parameters<typeof t>[0]) : kind}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
                {diff.summary.identical && diff.steps_added.length === 0 && diff.steps_removed.length === 0 && (
                  <tr>
                    <td colSpan={4} className="px-1.5 py-2 text-[var(--theme-text-muted)]">
                      {t('compare.unchanged')}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}

          {diff && diff.steps_reordered.length > 0 && (
            <p className="text-[10px] text-[var(--theme-text-muted)]">
              {t('compare.reordered', { count: diff.steps_reordered.length })}
            </p>
          )}
          {!diff && !busy && !error && (
            <p className="text-[11px] text-[var(--theme-text-muted)]">{t('compare.empty')}</p>
          )}
        </div>
      )}
    </section>
  );
}

export default RunCompareView;
