'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  diffAtlasQaReports,
  type AtlasQaDiffWire,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';

/**
 * QA 报告对比视图（ADR-0338 WP4）：两版图集 QA 报告的**并排** diff——
 * 门结果（field 配对 old→new）、预检（check id 配对）、图幅集合
 * （added/removed/page_number 变化）。「导出」= 当前 diff 投影下载为
 * JSON（客户端 Blob；结构化证据可归档）。
 */
export function QaReportDiffView({ jobId }: { jobId: string | null }) {
  const t = useT('atlasGrid');
  const peerInputId = useId();
  const statusId = useId();
  const [peerJobId, setPeerJobId] = useState('');
  const [diff, setDiff] = useState<AtlasQaDiffWire | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  if (!jobId) return null;

  const runDiff = async () => {
    if (busy || !peerJobId.trim()) return;
    const { ownerToken } = getSessionIdentity();
    setBusy(true);
    setDiff(null);
    setNote('');
    try {
      const resp = await diffAtlasQaReports(jobId, peerJobId.trim(), { ownerToken });
      setDiff(resp.diff);
      setNote(t('qaDiff.done'));
    } catch (err) {
      setNote(describeApiError(err, t('qaDiff.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const exportJson = () => {
    if (!diff) return;
    const blob = new Blob([JSON.stringify(diff, null, 2)], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `atlas-qa-report-diff-${jobId}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-1.5 border-t border-edge-subtle pt-2" data-testid="atlas-qa-diff">
      <p className="text-micro font-semibold text-ink">{t('qaDiff.title')}</p>
      <div className="flex flex-wrap items-center gap-1.5">
        <label className="flex items-center gap-1 text-caption" htmlFor={peerInputId}>
          <span className="text-ink-muted">{t('qaDiff.peerLabel')}</span>
          <input
            id={peerInputId}
            type="text"
            value={peerJobId}
            onChange={(e) => setPeerJobId(e.target.value)}
            className="w-44 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
            aria-label={t('qaDiff.peerLabel')}
          />
        </label>
        <button
          type="button"
          data-testid="atlas-qa-diff-run"
          disabled={busy || !peerJobId.trim()}
          onClick={() => void runDiff()}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
        >
          {t('qaDiff.run')}
        </button>
        {diff && (
          <button
            type="button"
            data-testid="atlas-qa-diff-export"
            onClick={exportJson}
            className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised"
          >
            {t('qaDiff.export')}
          </button>
        )}
      </div>

      {diff && (
        <div className="space-y-1.5" data-testid="atlas-qa-diff-body">
          <p className="text-micro text-ink-muted" data-testid="atlas-qa-diff-passed">
            {t('qaDiff.passedLine', {
              old: diff.passed_old == null ? '—' : String(diff.passed_old),
              new: diff.passed_new == null ? '—' : String(diff.passed_new),
            })}
          </p>
          {diff.gates_changed.length > 0 && (
            <div>
              <p className="text-micro font-semibold text-ink">{t('qaDiff.gatesTitle')}</p>
              <table className="w-full text-micro" data-testid="atlas-qa-diff-gates">
                <thead>
                  <tr className="text-left text-ink-muted">
                    <th scope="col" className="pr-2">{t('qaDiff.gateCol')}</th>
                    <th scope="col" className="pr-2">{t('qaDiff.oldCol')}</th>
                    <th scope="col">{t('qaDiff.newCol')}</th>
                  </tr>
                </thead>
                <tbody>
                  {diff.gates_changed.map((g) => (
                    <tr key={g.field} className="text-ink-secondary">
                      <td className="pr-2 font-mono">{g.field}</td>
                      <td className="pr-2">{g.value_old == null ? '—' : String(g.value_old)}</td>
                      <td>{g.value_new == null ? '—' : String(g.value_new)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {diff.preflight_status_changed.length > 0 && (
            <ul className="space-y-0.5 text-micro text-ink-secondary" data-testid="atlas-qa-diff-preflight">
              {diff.preflight_status_changed.map((c) => (
                <li key={c.check_id} className="font-mono">
                  {c.check_id}: {c.status_old ?? '—'} → {c.status_new ?? '—'}
                </li>
              ))}
            </ul>
          )}
          {(diff.pages_added.length > 0 || diff.pages_removed.length > 0
            || diff.page_number_changed.length > 0) && (
            <p className="text-micro text-ink-secondary" data-testid="atlas-qa-diff-pages">
              {t('qaDiff.pagesLine', {
                added: diff.pages_added.length,
                removed: diff.pages_removed.length,
                renumbered: diff.page_number_changed.length,
              })}
            </p>
          )}
        </div>
      )}

      <p id={statusId} aria-live="polite" data-testid="atlas-qa-diff-status"
        className="text-caption text-ink-muted">
        {note || ''}
      </p>
    </div>
  );
}
