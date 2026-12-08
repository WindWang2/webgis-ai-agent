'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  exportAtlasIndexMap,
  type AtlasIndexMapFmt,
  type AtlasJobSubmitResponse,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';
import {
  editableNeighbors,
  editableSheetsFromPreview,
  rebuildGridSheets,
  type EditableSheet,
} from './grid-sheet-model';

/** 覆写条目形状（ADR-0333；与后端 AtlasPolicy.label_overrides 值同形）。 */
export type LabelOverrideEntry = { title?: string; subtitle?: string; note?: string };
export type LabelOverrideMap = Record<string, LabelOverrideEntry>;

/** 导出索引图按钮的格式面（ADR-0330 WP4；三格式经 publication_export 链）。 */
const EXPORT_FMTS: ReadonlyArray<{ fmt: AtlasIndexMapFmt; labelKey: string; testId: string }> = [
  { fmt: 'png', labelKey: 'export.png', testId: 'grid-export-index-png' },
  { fmt: 'svg', labelKey: 'export.svg', testId: 'grid-export-index-svg' },
  { fmt: 'pdf', labelKey: 'export.pdf', testId: 'grid-export-index-pdf' },
];

/** 覆写字段 → i18n 键（静态映射；不使用动态键拼接，i18n 棘轮友好）。 */
const OVERRIDE_FIELD_KEYS: Record<'title' | 'subtitle' | 'note', string> = {
  title: 'result.override_title',
  subtitle: 'result.override_subtitle',
  note: 'result.override_note',
};

/** 后端原因码 → i18n 文案键（静态映射；编辑器表单同款惯例）。 */
const EXPORT_ERROR_KEYS: Record<string, string> = {
  atlas_index_map_source_missing: 'errors.atlas_index_map_source_missing',
  atlas_index_map_fmt_invalid: 'errors.atlas_index_map_fmt_invalid',
  atlas_owner_required: 'errors.atlas_owner_required',
  atlas_index_map_rasterizer_missing: 'errors.atlas_index_map_rasterizer_missing',
  atlas_index_map_rasterize_failed: 'errors.atlas_index_map_rasterize_failed',
  atlas_index_map_rasterize_timeout: 'errors.atlas_index_map_rasterize_timeout',
};

function exportErrorCode(err: unknown): string | null {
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

/**
 * 网格分幅提交结果面板（ADR-0327 / ADR-0330）。
 *
 * 列出图幅（id / 页码 / 四向邻接；编辑后计划携带编辑态 —— 禁用格灰显 +
 * 「已禁用」标注）+ 生效计划摘要 + 独立索引图导出（三格式；job 完成后
 * 可用 —— 渲染自 result_summary 计划快照）+ 任务中心链接（逐页状态与
 * PDF/manifest 产物在 job 完成后于任务中心可见 —— 提交响应只有计划
 * 摘要，无产物 URL，诚实链接而非伪造产物入口）。
 */
export function GridSheetsResult({
  response,
  editedSheets,
  previewSheets,
  labelOverrides,
  onOverrideChange,
}: {
  response: AtlasJobSubmitResponse;
  /** 编辑后的计划（编辑器在场时传入 —— 提交响应不回显编辑态）。 */
  editedSheets?: EditableSheet[] | null;
  /** 预览图幅（权威 id 序列：走廊为 S-xxx —— 摘要行列重建是网格惯例）。 */
  previewSheets?: ReadonlyArray<{ sheet_id: string; row: number; col: number; disabled?: boolean }> | null;
  /** frame 级标注覆写（ADR-0333；可选 —— 缺席 = 无覆写 UI，既有消费者零变化）。 */
  labelOverrides?: LabelOverrideMap | null;
  /** 覆写变更回调（拥有提交 payload 的仍是 form —— 单一真相）。 */
  onOverrideChange?: (sheetId: string, field: keyof LabelOverrideEntry, value: string) => void;
}) {
  const t = useT('atlasGrid');
  const listId = useId();
  const statusId = useId();
  const [exporting, setExporting] = useState<AtlasIndexMapFmt | null>(null);
  const [exportNote, setExportNote] = useState('');
  const [overrideOpenId, setOverrideOpenId] = useState<string | null>(null);
  const summary = response.grid_summary;
  if (!summary) return null;

  const sheets = editedSheets && editedSheets.length > 0
    ? editedSheets
    : previewSheets && previewSheets.length > 0
      ? // 预览图幅 = 权威 id 序列（走廊 S-xxx / 网格 A-01…；含禁用格）
        editableSheetsFromPreview(previewSheets)
      : // 兜底：按摘要行列确定性重建（网格惯例；无预览态）
        editableSheetsFromPreview(rebuildGridSheets(summary.rows, summary.cols));
  const neighborMap = editableNeighbors(sheets);
  const pageCount = response.plan?.page_count ?? 0;
  const cover = response.plan?.cover ?? false;
  const hasEdits = Boolean(editedSheets && editedSheets.length > 0);

  const runExport = async (fmt: AtlasIndexMapFmt) => {
    if (exporting) return;
    const { ownerToken } = getSessionIdentity();
    setExporting(fmt);
    setExportNote('');
    try {
      const resp = await exportAtlasIndexMap(response.job_id, fmt, { ownerToken });
      setExportNote(t('export.done', { fmt: resp.fmt.toUpperCase() }));
    } catch (err) {
      const code = exportErrorCode(err);
      setExportNote(code && EXPORT_ERROR_KEYS[code]
        ? t(EXPORT_ERROR_KEYS[code])
        : describeApiError(err, t('errors.fallback')));
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="mt-3 space-y-2 rounded-md border border-edge-subtle bg-surface-sunken p-2.5" data-testid="grid-sheets-result">
      <div className="text-meta font-semibold text-ink" data-testid="grid-result-summary">
        {t('result.summary', {
          rows: summary.rows,
          cols: summary.cols,
          count: summary.sheet_count,
          scale: summary.scale,
        })}
        {summary.mode === 'corridor' ? ` · ${t('result.corridorMode')}` : ''}
        {hasEdits ? ` · ${t('result.edited')}` : ''}
      </div>
      {summary.mode === 'corridor' && Number.isFinite(summary.total_length_m) && (
        <p className="text-caption text-ink-muted">
          {t('result.corridorLength', { km: (summary.total_length_m ?? 0) / 1000 })}
        </p>
      )}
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
          const page = gridPageNumber(sheet, i, { cover, pageCount, sheetCount: summary.sheet_count });
          const nb = neighborMap.get(sheet.sheet_id);
          const neighborText = [
            nb?.n ? `N:${nb.n}` : null,
            nb?.s ? `S:${nb.s}` : null,
            nb?.e ? `E:${nb.e}` : null,
            nb?.w ? `W:${nb.w}` : null,
          ].filter(Boolean).join(' · ') || t('result.noNeighbors');
          const override = labelOverrides?.[sheet.sheet_id];
          const overrideActive = Boolean(
            override && (override.title || override.subtitle || override.note));
          const editingThis = overrideOpenId === sheet.sheet_id;
          return (
            <li
              key={sheet.sheet_id}
              data-testid="grid-sheet-row"
              data-disabled={sheet.disabled || undefined}
              className={`flex flex-col rounded-sm px-2 py-1 text-caption ${
                sheet.disabled
                  ? 'bg-surface-overlay text-ink-muted'
                  : 'bg-surface-overlay text-ink-secondary'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className={`font-mono font-semibold ${sheet.disabled ? 'line-through' : 'text-ink'}`}>
                  {sheet.sheet_id}
                </span>
                {sheet.disabled ? (
                  <span data-testid="grid-sheet-disabled">{t('result.disabled')}</span>
                ) : (
                  <span>{t('result.pageNumber', { page })}</span>
                )}
                <span className="truncate font-mono text-ink-muted" title={neighborText}>
                  {neighborText}
                </span>
              </div>
              {onOverrideChange ? (
                <div className="mt-1">
                  <button
                    type="button"
                    data-testid={`grid-override-toggle-${sheet.sheet_id}`}
                    aria-expanded={editingThis}
                    onClick={() => setOverrideOpenId(editingThis ? null : sheet.sheet_id)}
                    className={`rounded-pill border px-1.5 py-0.5 text-micro font-medium ${
                      overrideActive
                        ? 'border-status-accent-border bg-status-accent-soft text-status-accent'
                        : 'border-edge-subtle text-ink-muted hover:bg-surface-raised'
                    }`}
                  >
                    {t('result.overrideToggle', { count: overrideActive ? 1 : 0 })}
                  </button>
                  {editingThis && !sheet.disabled ? (
                    <div className="mt-1.5 flex flex-col gap-1" data-testid={`grid-override-editor-${sheet.sheet_id}`}>
                      {([
                        ['title', 80],
                        ['subtitle', 120],
                        ['note', 200],
                      ] as const).map(([field, maxLen]) => (
                        <label key={field} className="flex items-center gap-1.5">
                          <span className="w-14 shrink-0 text-micro text-ink-muted">
                            {t(OVERRIDE_FIELD_KEYS[field] as Parameters<typeof t>[0])}
                          </span>
                          <input
                            type="text"
                            maxLength={maxLen}
                            value={override?.[field] ?? ''}
                            onChange={(e) => onOverrideChange?.(sheet.sheet_id, field, e.target.value)}
                            className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
                            aria-label={`${sheet.sheet_id} ${t(OVERRIDE_FIELD_KEYS[field] as Parameters<typeof t>[0])}`}
                          />
                        </label>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap items-center gap-1.5" data-testid="grid-export-index">
        {EXPORT_FMTS.map(({ fmt, labelKey, testId }) => (
          <button
            key={fmt}
            type="button"
            data-testid={testId}
            aria-label={t('export.aria', { fmt: labelKey })}
            disabled={exporting !== null}
            onClick={() => void runExport(fmt)}
            className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
          >
            {exporting === fmt ? t('export.working') : t(labelKey)}
          </button>
        ))}
        <p id={statusId} aria-live="polite" data-testid="grid-export-status"
          className="w-full text-caption text-ink-muted">
          {exportNote || t('export.note')}
        </p>
      </div>
      <p className="text-caption text-ink-muted">{t('result.progressNote')}</p>
    </div>
  );
}

/** 页码：无编辑态沿既有偏移口径；编辑态（后端为权威）在此不重复推导 ——
 * 结果面板编辑行如实省略页码由提交响应 plan 反映。 */
function gridPageNumber(
  sheet: EditableSheet,
  index: number,
  opts: { cover: boolean; pageCount: number; sheetCount: number },
): number {
  const coverOffset = opts.cover ? 1 : 0;
  const indexCount = opts.pageCount - coverOffset - opts.sheetCount;
  const indexOffset = indexCount >= 1 ? 1 : 0;
  return coverOffset + indexOffset + index + 1;
}
