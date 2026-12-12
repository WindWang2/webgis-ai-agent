'use client';

import { useEffect, useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  diffAtlasJobPlans,
  exportAtlasQaReport,
  getAtlasJob,
  type AtlasIndexMapSourceWire,
  type AtlasQaReportFmt,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { AtlasIndexMapInteractive } from './index-map-interactive';
import { AtlasApprovalPanel } from './atlas-approval-panel';
import { AtlasMarketPanel } from './atlas-market-panel';
import { QaReportDiffView } from './qa-report-diff-view';

const QA_ERROR_KEYS: Record<string, string> = {
  ATLAS_JOB_NOT_COMPLETED: 'qaReport.errors.ATLAS_JOB_NOT_COMPLETED',
  atlas_qa_report_pdf_unavailable: 'qaReport.errors.atlas_qa_report_pdf_unavailable',
  atlas_qa_report_fmt_invalid: 'qaReport.errors.atlas_qa_report_fmt_invalid',
  atlas_owner_required: 'qaReport.errors.atlas_owner_required',
};

const DIFF_ERROR_KEYS: Record<string, string> = {
  atlas_plan_diff_same_job: 'diff.errors.atlas_plan_diff_same_job',
  ATLAS_JOB_NOT_COMPLETED: 'diff.errors.ATLAS_JOB_NOT_COMPLETED',
  atlas_owner_required: 'diff.errors.atlas_owner_required',
};

function backendErrorCode(err: unknown): string | null {
  if (err && typeof err === 'object' && 'body' in err) {
    const body = (err as { body?: { data?: unknown; detail?: unknown } }).body;
    const detail = body?.data ?? body?.detail;
    if (detail && typeof detail === 'object' && 'code' in detail) {
      const code = (detail as { code?: unknown }).code;
      if (typeof code === 'string') return code;
    }
  }
  return null;
}

interface DiffView {
  sheets_added: string[];
  sheets_removed: string[];
  sheets_disabled_changed: string[];
  counts_page_number_changed: number;
  counts_overrides_changed: number;
  qa_passed_same: boolean | null;
  sheet_set_source: string;
  identical: boolean;
}

/**
 * 图集 job v4 工具面板（ADR-0336 WP2/WP3/WP4）：交互式索引图 +
 * QA 报告导出（JSON/PDF，产物进 generated_files 血缘）+ 两版计划对比。
 *
 * job 详情仅在提交后可用（jobId 由分幅表单的提交响应传入）；详情拉取
 * fail-open（面板降级为空，不阻塞既有结果面板）。
 */
export function AtlasJobExtrasPanel({ jobId }: { jobId: string | null }) {
  const t = useT('atlasGrid');
  const peerInputId = useId();
  const statusId = useId();
  const [indexSource, setIndexSource] = useState<AtlasIndexMapSourceWire | null>(null);
  const [qaExporting, setQaExporting] = useState<AtlasQaReportFmt | null>(null);
  const [note, setNote] = useState('');
  const [peerJobId, setPeerJobId] = useState('');
  const [diffRunning, setDiffRunning] = useState(false);
  const [diff, setDiff] = useState<DiffView | null>(null);
  const [openedCell, setOpenedCell] = useState('');

  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    setIndexSource(null);
    const { ownerToken } = getSessionIdentity();
    getAtlasJob(jobId, { ownerToken })
      .then((detail) => {
        if (!cancelled) setIndexSource(detail.index_map_source ?? null);
      })
      .catch(() => {
        // fail-open：详情不可得（旧 job / 任务中心视图）→ 面板仅保留导出/对比
      });
    return () => {
      cancelled = true;
    };
  }, [jobId]);

  if (!jobId) return null;

  const runQaExport = async (fmt: AtlasQaReportFmt) => {
    if (qaExporting) return;
    const { ownerToken } = getSessionIdentity();
    setQaExporting(fmt);
    setNote('');
    try {
      await exportAtlasQaReport(jobId, fmt, { ownerToken });
      setNote(t('qaReport.done'));
    } catch (err) {
      const code = backendErrorCode(err);
      setNote(code && QA_ERROR_KEYS[code]
        ? t(QA_ERROR_KEYS[code] as Parameters<typeof t>[0])
        : describeApiError(err, t('qaReport.errors.fallback')));
    } finally {
      setQaExporting(null);
    }
  };

  const runDiff = async () => {
    if (diffRunning || !peerJobId.trim()) return;
    setDiffRunning(true);
    setDiff(null);
    setNote('');
    try {
      const resp = await diffAtlasJobPlans(jobId, peerJobId.trim());
      const d = resp.diff as Record<string, unknown>;
      const summary = (d.summary ?? {}) as Record<string, unknown>;
      setDiff({
        sheets_added: (d.sheets_added ?? []) as string[],
        sheets_removed: (d.sheets_removed ?? []) as string[],
        sheets_disabled_changed: (d.sheets_disabled_changed ?? []) as string[],
        counts_page_number_changed: Number(summary.counts_page_number_changed ?? 0),
        counts_overrides_changed: Number(summary.counts_overrides_changed ?? 0),
        qa_passed_same: (summary.qa_passed_same ?? null) as boolean | null,
        sheet_set_source: String(summary.sheet_set_source ?? 'unavailable'),
        identical: Boolean(summary.identical),
      });
    } catch (err) {
      const code = backendErrorCode(err);
      setNote(code && DIFF_ERROR_KEYS[code]
        ? t(DIFF_ERROR_KEYS[code] as Parameters<typeof t>[0])
        : describeApiError(err, t('diff.errors.fallback')));
    } finally {
      setDiffRunning(false);
    }
  };

  return (
    <div className="mt-3 space-y-2 rounded-md border border-edge-subtle bg-surface-sunken p-2.5" data-testid="atlas-job-extras">
      {indexSource && (
        <AtlasIndexMapInteractive
          source={indexSource}
          onOpenMember={(sheetId) => setOpenedCell(sheetId)}
        />
      )}
      {openedCell && (
        <p className="text-caption text-ink-muted" data-testid="atlas-index-opened">
          {openedCell}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-1.5" data-testid="atlas-qa-export">
        <span className="text-caption font-semibold text-ink">{t('qaReport.title')}</span>
        {(['json', 'pdf'] as const).map((fmt) => (
          <button
            key={fmt}
            type="button"
            data-testid={`atlas-qa-export-${fmt}`}
            disabled={qaExporting !== null}
            onClick={() => void runQaExport(fmt)}
            className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
          >
            {qaExporting === fmt
              ? t('qaReport.exporting')
              : fmt === 'json' ? t('qaReport.exportJson') : t('qaReport.exportPdf')}
          </button>
        ))}
        <p className="w-full text-caption text-ink-muted">{t('qaReport.note')}</p>
      </div>

      <div className="space-y-1.5 border-t border-edge-subtle pt-2" data-testid="atlas-plan-diff">
        <span className="text-caption font-semibold text-ink">{t('diff.title')}</span>
        <label className="flex items-center gap-1.5 text-caption" htmlFor={peerInputId}>
          <span className="w-24 shrink-0 text-ink-muted">{t('diff.peerLabel')}</span>
          <input
            id={peerInputId}
            type="text"
            value={peerJobId}
            onChange={(e) => setPeerJobId(e.target.value)}
            className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 font-mono text-caption text-ink"
          />
        </label>
        <button
          type="button"
          data-testid="atlas-plan-diff-run"
          disabled={diffRunning || !peerJobId.trim()}
          onClick={() => void runDiff()}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t('diff.run')}
        </button>
        {diff && (
          diff.identical ? (
            <p className="text-caption text-ink" data-testid="atlas-plan-diff-identical">
              {t('diff.identical')}
            </p>
          ) : (
            <ul className="space-y-0.5 text-caption text-ink-secondary" data-testid="atlas-plan-diff-result">
              <li>{t('diff.sheetsAdded', { count: diff.sheets_added.length })}</li>
              <li>{t('diff.sheetsRemoved', { count: diff.sheets_removed.length })}</li>
              <li>{t('diff.disabledChanged', { count: diff.sheets_disabled_changed.length })}</li>
              <li>{t('diff.pageNumberChanged', { count: diff.counts_page_number_changed })}</li>
              <li>{t('diff.overridesChanged', { count: diff.counts_overrides_changed })}</li>
              {diff.qa_passed_same === false && <li>{t('diff.qaChanged')}</li>}
              <li className="text-ink-muted">
                {diff.sheet_set_source === 'index_map_source'
                  ? t('diff.sourceSnapshot')
                  : t('diff.sourcePages')}
              </li>
            </ul>
          )
        )}
      </div>

      <p id={statusId} aria-live="polite" data-testid="atlas-extras-status"
        className="text-caption text-ink-muted">
        {note || ''}
      </p>

      {/* v5（ADR-0338）：审批状态机 + QA 报告对比 + 模板市场（additive）。 */}
      <AtlasApprovalPanel jobId={jobId} />
      <QaReportDiffView jobId={jobId} />
      <AtlasMarketPanel />
    </div>
  );
}
