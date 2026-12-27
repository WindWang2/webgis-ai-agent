'use client';

/**
 * DataDeliveryDialog — 数据成果交付对话框（G18 WP10）。
 *
 * 流程：源（调用方预绑定 ref/revision）→ 格式/范围/CRS/文件名 → 预览
 * （损失/阻断/完整性）→ 确认损失并提交（durable job）→ 轮询状态 → 回执
 * （行数/校验和/成员）+ 认证下载。取消复用统一任务中心 DELETE /tasks/jobs。
 *
 * 诚实性约定（与后端契约一致）：
 * - 范围标签只描述「当前快照」（行数 + 截断/采样披露），不宣称源全集；
 * - 阻断项（缺 CRS/格式不可用/选择截断）必须先解决才能提交；
 * - 损失确认逐项勾选（acknowledged_losses 覆盖全部 required codes）。
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { useDialogFocus } from '@/lib/hooks/use-dialog-focus';
import { useT } from '@/lib/i18n/useT';
import { useToastStore } from '@/components/ui/toast';
import { InlineNotice } from '@/components/shared/inline-notice';
import { downloadWithAuth } from '@/lib/api/authenticated-download';
import { cancelJob } from '@/lib/api/jobs';
import {
  DeliveryFormat,
  DeliveryJobView,
  DeliveryPreview,
  DeliveryScope,
  DeliverySourceRef,
  DeliverySpec,
  getDeliveryJob,
  listDeliveryJobs,
  previewDataDelivery,
  submitDataDelivery,
} from '@/lib/api/data-delivery';

export interface DataDeliveryDialogProps {
  open: boolean;
  onClose: () => void;
  /** 预绑定的交付源（调用方来自 artifact/dataset 上下文）。 */
  source: DeliverySourceRef | null;
  /** 源显示名（artifact 名 / 数据集名）。 */
  sourceLabel?: string;
  /** 项目归属（登记交付成果；历史列表过滤）。 */
  projectId?: string | null;
  /**
   * 预绑定的交付范围（GOAL-20261130-03 加性：属性表「导出所选/导出过滤
   * 结果」入口）。在场时 spec 固定携带该 scope（并披露范围）；缺省 = 既有
   * 全量行为，既有调用方不受影响。
   */
  presetScope?: DeliveryScope;
  /** 预绑定范围的人类可读说明（随 scope 披露）。 */
  presetScopeNote?: string;
}

const FORMAT_OPTIONS: { value: DeliveryFormat; labelKey: string }[] = [
  { value: 'geojson', labelKey: 'fmtGeojson' },
  { value: 'gpkg', labelKey: 'fmtGpkg' },
  { value: 'geoparquet', labelKey: 'fmtGeoparquet' },
  { value: 'csv', labelKey: 'fmtCsv' },
  { value: 'shapefile_zip', labelKey: 'fmtShp' },
  { value: 'flatgeobuf', labelKey: 'fmtFgb' },
];

const TERMINAL = new Set(['completed', 'failed', 'cancelled', 'stale']);

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function DataDeliveryDialog({
  open,
  onClose,
  source,
  sourceLabel,
  projectId,
  presetScope,
  presetScopeNote,
}: DataDeliveryDialogProps) {
  const t = useT('dataDelivery');
  const tCommon = useT('common');
  const addToast = useToastStore((s) => s.addToast);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus({ open, containerRef: dialogRef, onEscape: onClose });

  const [format, setFormat] = useState<DeliveryFormat>('geojson');
  const [filename, setFilename] = useState('delivery');
  const [targetCrs, setTargetCrs] = useState('');
  const [allowUnknownCrs, setAllowUnknownCrs] = useState(false);
  const [precision, setPrecision] = useState('');
  const [grouping, setGrouping] = useState<'single' | 'by_type'>('by_type');
  const [spreadsheetSafe, setSpreadsheetSafe] = useState(false);

  const [preview, setPreview] = useState<DeliveryPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [job, setJob] = useState<DeliveryJobView | null>(null);
  const [history, setHistory] = useState<DeliveryJobView[]>([]);
  /**
   * 预览代次守卫用 ref 而非 state（R2 #2187）：旧实现闭包捕获本次渲染的
   * state epoch，`myEpoch !== epoch + 1` 恒真/恒假失去守卫意义；ref 在闭包
   * 外可读最新值，过期响应才能真正被丢弃。
   */
  const epochRef = useRef(0);
  /** 提交后轮询的中止器：关闭/卸载/换源即 abort，pollJob 循环随之退出。 */
  const pollAbortRef = useRef<AbortController | null>(null);
  /**
   * F367（F04#6）：对话框「打开代次」。调用方常驻挂载本组件，关闭只是把
   * source 置空，重开复用同一实例——在飞的提交（submitDataDelivery）无法
   * 作废，其回包只在与发起时同一代次才可启动轮询与回执；否则旧源 A 的迟到
   * 响应会在新源 B 的界面显示 A 的任务状态与下载入口。任务确已提交到服务
   * 端，提交成功的 toast 仍照常提示（可去历史/任务中心查看）。
   */
  const openEpochRef = useRef(0);
  /** 源的稳定键：按值而非对象身份识别「换源」（调用方可能每次渲染传新对象）。 */
  const sourceKey = source
    ? [source.kind, source.session_id ?? '', source.ref ?? '', source.project_id ?? '',
      source.artifact_id ?? '', source.revision_no ?? '', source.table_ref ?? ''].join('|')
    : null;

  const spec: DeliverySpec | null = source
    ? {
        source,
        format,
        filename: filename || 'delivery',
        crs: {
          ...(targetCrs ? { target_crs: targetCrs } : {}),
          allow_unknown_source_crs: allowUnknownCrs,
          ...(precision ? { coordinate_precision: Number(precision) } : {}),
        },
        ...(format === 'shapefile_zip' ? { geometry_grouping: grouping } : {}),
        ...(format === 'csv' ? { spreadsheet_safe: spreadsheetSafe } : {}),
        // GOAL-20261130-03：预绑定范围（属性表所选/过滤结果）；缺省不携带 = 全量。
        ...(presetScope ? { scope: presetScope } : {}),
      }
    : null;

  const runPreview = useCallback(async () => {
    if (!spec) return;
    const myEpoch = ++epochRef.current;
    setPreviewing(true);
    setPreview(null);
    try {
      const p = await previewDataDelivery(spec);
      if (myEpoch !== epochRef.current) return; // 过期响应不覆盖
      setPreview(p);
    } catch (e) {
      if (myEpoch !== epochRef.current) return;
      const msg = e instanceof Error ? e.message : String(e);
      addToast(`${t('previewFailed')}: ${msg}`, 'error');
    } finally {
      if (myEpoch === epochRef.current) setPreviewing(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec?.source?.ref, spec?.source?.artifact_id, format, filename,
      targetCrs, allowUnknownCrs, precision, grouping, spreadsheetSafe]);

  const pollJob = useCallback(
    async (jobId: string, signal: AbortSignal) => {
      for (let i = 0; i < 600; i += 1) {
        if (signal.aborted) return null;
        try {
          const view = await getDeliveryJob(jobId);
          if (signal.aborted) return null;
          setJob(view);
          if (TERMINAL.has(view.status)) return view;
        } catch (e) {
          if (signal.aborted) return null;
          // 轮询失败不能静默：任务已提交到服务端，必须告知用户去历史/任务中心查看。
          const msg = e instanceof Error ? e.message : String(e);
          addToast(`${t('submitted')} · ${tCommon('operationFailed')}: ${msg}`, 'error');
          return null;
        }
        await new Promise((r) => setTimeout(r, 1200));
      }
      return null;
    },
    [addToast, t, tCommon],
  );

  const submit = useCallback(async () => {
    if (!spec || !preview) return;
    // F367（F04#6）：记住提交发起时的打开代次；回包只在同一代次内续作。
    const myEpoch = openEpochRef.current;
    setSubmitting(true);
    try {
      const res = await submitDataDelivery(
        spec, preview.required_acknowledgments, projectId ?? undefined);
      addToast(res.message || t('submitted'));
      // 提交期间关闭/换源：任务已在服务端，但不再进入当前（新源）对话框。
      if (myEpoch !== openEpochRef.current) return;
      // R2 #2187：新任务换新的中止器；旧轮询（若还挂着）立即作废。
      pollAbortRef.current?.abort();
      const controller = new AbortController();
      pollAbortRef.current = controller;
      const view = await pollJob(res.job_id, controller.signal);
      if (controller.signal.aborted) return;
      if (view?.status === 'completed') {
        addToast(t('done'), 'success');
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      addToast(`${t('submitFailed')}: ${msg}`, 'error');
    } finally {
      if (myEpoch === openEpochRef.current) setSubmitting(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec, preview, projectId]);

  // R2 #2187：对话框关闭/卸载/换源时中止在飞轮询（原循环最长 12 分钟无人收）。
  // F367（F04#6）：关闭或换源都进入新的打开代次——作废在飞轮询、重置提交态，
  // 并让在飞提交的回包因代次不匹配而不再写回。
  useEffect(() => {
    openEpochRef.current += 1;
    pollAbortRef.current?.abort();
    pollAbortRef.current = null;
    setSubmitting(false);
  }, [open, sourceKey]);

  useEffect(() => () => {
    pollAbortRef.current?.abort();
    pollAbortRef.current = null;
  }, []);

  useEffect(() => {
    if (!open || !source) return;
    let cancelled = false;
    listDeliveryJobs(projectId ?? undefined)
      .then((jobs) => {
        if (!cancelled) setHistory(jobs.slice(0, 10));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [open, source, projectId]);

  useEffect(() => {
    if (open && source) {
      setPreview(null);
      setJob(null);
    }
  }, [open, source]);

  // 格式/CRS/精度等任何影响 spec 的配置变更后，旧预览立即失效（并作废在飞
  // 响应）：否则 submit 会用新 spec 搭配旧预览的 required_acknowledgments，
  // 漏采阻断项与损失确认。
  useEffect(() => {
    epochRef.current += 1;
    setPreview(null);
    setPreviewing(false);
  }, [format, targetCrs, allowUnknownCrs, precision, grouping, spreadsheetSafe]);

  if (!open || !source) return null;

  const ackRequired = preview?.required_acknowledgments ?? [];
  const blocking = preview?.blocking_issues ?? [];
  const losses = preview?.losses ?? [];
  const receipt = job?.receipt ?? null;

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby="data-delivery-title"
      tabIndex={-1}
      className="fixed inset-0 z-[60] flex items-center justify-center bg-surface-scrim p-4"
      onKeyDownCapture={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation(); // 先于 Dock React bubble，只关交付对话框（R2-C）
          onClose();
        }
      }}
    >
      <div className="flex max-h-[85vh] w-full max-w-2xl flex-col space-y-4 overflow-y-auto rounded-md border border-edge-subtle bg-surface-overlay p-5 shadow-overlay">
        <div className="flex items-start justify-between">
          <div>
            <h2 id="data-delivery-title" className="text-body font-semibold text-ink">
              {t('title')}
            </h2>
            <p className="text-meta text-ink-secondary">
              {sourceLabel || source.ref || source.artifact_id}
              {source.revision_no ? ` · ${t('revision')} ${source.revision_no}` : ''}
            </p>
            {presetScope && (
              <p className="text-meta text-status-accent" data-testid="delivery-preset-scope-note">
                {presetScopeNote || t('presetScopeDefaultNote')}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-sm border border-edge-subtle px-3 py-1.5 text-meta text-ink-secondary transition-colors hover:bg-surface-hover"
          >
            {t('close')}
          </button>
        </div>

        {/* ── 配置 ─────────────────────────────────────────────── */}
        <div className="grid grid-cols-2 gap-3">
          <label className="space-y-1 text-meta text-ink-secondary">
            <span>{t('format')}</span>
            <select
              value={format}
              onChange={(e) => setFormat(e.target.value as DeliveryFormat)}
              className="w-full rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body text-ink"
            >
              {FORMAT_OPTIONS.map((f) => (
                <option key={f.value} value={f.value}>
                  {t(f.labelKey)}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-meta text-ink-secondary">
            <span>{t('filename')}</span>
            <input
              value={filename}
              onChange={(e) => setFilename(e.target.value)}
              maxLength={100}
              className="w-full rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body text-ink"
            />
          </label>
          <label className="space-y-1 text-meta text-ink-secondary">
            <span>{t('targetCrs')}</span>
            <input
              value={targetCrs}
              placeholder={t('crsPlaceholder')}
              onChange={(e) => setTargetCrs(e.target.value)}
              className="w-full rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body text-ink"
            />
          </label>
          {format === 'geojson' || format === 'csv' ? (
            <label className="space-y-1 text-meta text-ink-secondary">
              <span>{t('precision')}</span>
              <input
                value={precision}
                placeholder={t('precisionHint')}
                onChange={(e) => {
                  // 只接受非负整数：非数字进入 spec 会让 Number() 产 NaN，
                  // JSON 序列化为 null 后静默丢失 coordinate_precision。
                  const raw = e.target.value;
                  if (raw === '' || /^\d+$/.test(raw)) setPrecision(raw);
                }}
                inputMode="numeric"
                className="w-full rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body text-ink"
              />
            </label>
          ) : null}
          {format === 'shapefile_zip' ? (
            <label className="space-y-1 text-meta text-ink-secondary">
              <span>{t('geomGrouping')}</span>
              <select
                value={grouping}
                onChange={(e) => setGrouping(e.target.value as 'single' | 'by_type')}
                className="w-full rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1.5 text-body text-ink"
              >
                <option value="by_type">{t('groupByType')}</option>
                <option value="single">{t('groupSingle')}</option>
              </select>
            </label>
          ) : null}
          {format === 'csv' ? (
            <label className="flex items-center gap-2 text-meta text-ink-secondary">
              <input
                type="checkbox"
                checked={spreadsheetSafe}
                onChange={(e) => setSpreadsheetSafe(e.target.checked)}
              />
              {t('spreadsheetSafe')}
            </label>
          ) : null}
          <label className="flex items-center gap-2 text-meta text-ink-secondary">
            <input
              type="checkbox"
              checked={allowUnknownCrs}
              onChange={(e) => setAllowUnknownCrs(e.target.checked)}
            />
            {t('allowUnknownCrs')}
          </label>
        </div>

        <div className="flex gap-2">
          <button
            type="button"
            onClick={runPreview}
            disabled={previewing}
            className="rounded-sm border border-edge-subtle px-3 py-1.5 text-meta font-medium text-ink transition-colors hover:bg-surface-hover disabled:opacity-50"
          >
            {previewing ? t('previewing') : t('preview')}
          </button>
          {preview && blocking.length === 0 ? (
            <button
              type="button"
              onClick={submit}
              disabled={submitting || (job != null && !TERMINAL.has(job.status))}
              className="rounded-sm bg-status-accent px-3 py-1.5 text-meta font-medium text-ink-on-accent transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {submitting ? t('submitting') : t('submit')}
            </button>
          ) : null}
          {job && !TERMINAL.has(job.status) ? (
            <button
              type="button"
              onClick={async () => {
                try {
                  await cancelJob(job.job_id);
                  addToast(t('cancelSent'));
                } catch {
                  addToast(t('cancelFailed'), 'error');
                }
              }}
              className="rounded-sm border border-edge-subtle px-3 py-1.5 text-meta text-ink-secondary transition-colors hover:bg-surface-hover"
            >
              {t('cancel')}
            </button>
          ) : null}
        </div>

        {/* ── 预览 ─────────────────────────────────────────────── */}
        {preview ? (
          <div className="space-y-2 rounded-sm border border-edge-subtle p-3">
            <div className="text-meta text-ink-secondary">
              {t('sourceRows')}: <span className="text-ink">{preview.source.row_count}</span>
              {' · '}
              {preview.source.is_table ? t('tableSource') : t('vectorSource')}
              {' · '}
              CRS: <span className="text-ink">{preview.source.crs || t('crsUnknown')}</span>
              {preview.source.geometry && preview.source.geometry.types.length > 1
                ? ` · ${t('mixedGeometry')}` : ''}
              {preview.scope_note ? (
                <>
                  {' · '}
                  {preview.scope_note}
                </>
              ) : null}
            </div>
            {blocking.length > 0 ? (
              <InlineNotice variant="error">
                <div className="font-medium">{t('blockingTitle')}</div>
                <ul className="list-disc space-y-1 pl-4">
                  {blocking.slice(0, 8).map((b) => (
                    <li key={b.code}>{b.message}</li>
                  ))}
                </ul>
              </InlineNotice>
            ) : null}
            {losses.length > 0 ? (
              <div className="space-y-1">
                <div className="text-meta font-medium text-ink">{t('lossesTitle')}</div>
                <ul className="list-disc space-y-1 pl-4 text-meta text-ink-secondary">
                  {losses.slice(0, 12).map((l) => (
                    <li key={l.code}>
                      {l.message}
                      {l.requires_ack ? `（${t('ackRequired')}）` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="text-meta text-ink-secondary">{t('noLosses')}</div>
            )}
            {preview.field_name_map_applied &&
            Object.keys(preview.field_name_map_applied).length > 0 ? (
              <div className="text-meta text-ink-secondary">
                {t('fieldMap')}:{' '}
                {Object.entries(preview.field_name_map_applied)
                  .slice(0, 8)
                  .map(([k, v]) => `${k}→${v}`)
                  .join(', ')}
              </div>
            ) : null}
            {ackRequired.length > 0 ? (
              <InlineNotice variant="info">
                <div className="font-medium">{t('ackTitle')}</div>
                {t('ackBody')}
              </InlineNotice>
            ) : null}
          </div>
        ) : null}

        {/* ── 状态 / 回执 ─────────────────────────────────────── */}
        {job ? (
          <div className="space-y-2 rounded-sm border border-edge-subtle p-3">
            <div className="flex items-center justify-between">
              <div className="text-meta text-ink">
                {t('status')}: {job.status}
                {job.progress_message ? ` · ${job.progress_message}` : ''}
              </div>
              {job.status === 'completed' && job.download_url ? (
                <button
                  type="button"
                  onClick={() => {
                    downloadWithAuth(job.download_url ?? '', {
                      filename: receipt?.filename,
                    }).catch(() => addToast(t('downloadFailed'), 'error'));
                  }}
                  className="rounded-sm bg-status-accent px-3 py-1.5 text-meta font-medium text-ink-on-accent transition-opacity hover:opacity-90"
                >
                  {t('download')}
                </button>
              ) : null}
            </div>
            {job.error_code ? (
              <InlineNotice variant="error">
                <div className="font-medium">{job.error_code}</div>
                {job.error ?? ''}
              </InlineNotice>
            ) : null}
            {receipt ? (
              <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-meta">
                <div className="text-ink-secondary">
                  {t('rows')}
                  <dd className="text-ink">{receipt.row_count}</dd>
                </div>
                <div className="text-ink-secondary">
                  {t('bytes')}
                  <dd className="text-ink">{formatBytes(receipt.bytes_total)}</dd>
                </div>
                <div className="text-ink-secondary">
                  {t('sha256')}
                  <dd className="truncate font-mono text-ink" title={receipt.content_sha256 ?? ''}>
                    {(receipt.content_sha256 ?? '').slice(0, 16)}…
                  </dd>
                </div>
                <div className="text-ink-secondary">
                  {t('crsEvidence')}
                  <dd className="text-ink">
                    {receipt.crs.source ?? '?'} → {receipt.crs.target ?? '?'}
                    {receipt.crs.transformed ? ` (${t('transformed')})` : ''}
                  </dd>
                </div>
                {receipt.losses_applied.length > 0 ? (
                  <div className="col-span-2 text-ink-secondary">
                    {t('lossesApplied')}
                    <dd className="text-ink">{receipt.losses_applied.join(', ')}</dd>
                  </div>
                ) : null}
              </dl>
            ) : null}
          </div>
        ) : null}

        {/* ── 历史交付（server state 恢复）────────────────────── */}
        {history.length > 0 ? (
          <div className="space-y-1">
            <div className="text-meta font-medium text-ink">{t('history')}</div>
            <ul className="space-y-1">
              {history.slice(0, 6).map((h) => (
                <li key={h.job_id} className="flex items-center justify-between text-meta">
                  <span className="truncate text-ink-secondary">
                    {h.filename || h.format} · {h.status}
                    {h.receipt ? ` · ${h.receipt.row_count} ${t('rowsUnit')}` : ''}
                  </span>
                  <span className="flex gap-2">
                    <button
                      type="button"
                      className="text-ink underline-offset-2 hover:underline"
                      onClick={() => setJob(h)}
                    >
                      {t('view')}
                    </button>
                    {h.status === 'completed' && h.download_url ? (
                      <button
                        type="button"
                        className="text-ink underline-offset-2 hover:underline"
                        onClick={() => {
                          downloadWithAuth(h.download_url ?? '', {
                            filename: h.receipt?.filename,
                          }).catch(() => addToast(t('downloadFailed'), 'error'));
                        }}
                      >
                        {t('download')}
                      </button>
                    ) : null}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export default DataDeliveryDialog;
