'use client';

import { useId } from 'react';
import { useT } from '@/lib/i18n/useT';
import type { AtlasJobSubmitResponse } from '@/lib/api/atlas-jobs';
import { rebuildGridSheets, gridSheetPageNumber } from './grid-sheet-model';

/**
 * 网格分幅提交结果面板（ADR-0327）。
 *
 * 列出图幅（id / 页码 / 四向邻接）+ 生效计划摘要，并链接任务中心（逐页
 * 状态与 PDF/manifest 产物在 job 完成后于任务中心可见 —— 提交响应只有
 * 计划摘要，无产物 URL，诚实链接而非伪造产物入口）。
 */
export function GridSheetsResult({ response }: { response: AtlasJobSubmitResponse }) {
  const t = useT('atlasGrid');
  const listId = useId();
  const summary = response.grid_summary;
  if (!summary) return null;

  const sheets = rebuildGridSheets(summary.rows, summary.cols);
  const pageCount = response.plan?.page_count ?? 0;
  const cover = response.plan?.cover ?? false;

  return (
    <div className="mt-3 space-y-2 rounded-md border border-edge-subtle bg-surface-sunken p-2.5" data-testid="grid-sheets-result">
      <div className="text-meta font-semibold text-ink" data-testid="grid-result-summary">
        {t('result.summary', {
          rows: summary.rows,
          cols: summary.cols,
          count: summary.sheet_count,
          scale: summary.scale,
        })}
      </div>
      <p className="text-caption text-ink-muted">
        {t('result.jobLine', { jobId: response.job_id, pages: pageCount })}
        {response.idempotent_reuse ? ` · ${t('result.reused')}` : ''}
      </p>
      <ul
        id={listId}
        aria-label={t('result.listAria')}
        className="max-h-56 space-y-1 overflow-y-auto"
      >
        {sheets.map((sheet, i) => {
          const page = gridSheetPageNumber(i, {
            cover,
            pageCount,
            sheetCount: summary.sheet_count,
          });
          const neighborText = [
            sheet.neighbors.n ? `N:${sheet.neighbors.n}` : null,
            sheet.neighbors.s ? `S:${sheet.neighbors.s}` : null,
            sheet.neighbors.e ? `E:${sheet.neighbors.e}` : null,
            sheet.neighbors.w ? `W:${sheet.neighbors.w}` : null,
          ].filter(Boolean).join(' · ') || t('result.noNeighbors');
          return (
            <li
              key={sheet.sheet_id}
              data-testid="grid-sheet-row"
              className="flex items-center justify-between gap-2 rounded-sm bg-surface-overlay px-2 py-1 text-caption text-ink-secondary"
            >
              <span className="font-mono font-semibold text-ink">{sheet.sheet_id}</span>
              <span>{t('result.pageNumber', { page })}</span>
              <span className="truncate font-mono text-ink-muted" title={neighborText}>
                {neighborText}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="text-caption text-ink-muted">{t('result.progressNote')}</p>
    </div>
  );
}
