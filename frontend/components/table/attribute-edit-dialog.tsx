'use client';

/**
 * AttributeEditDialog（GOAL-20261130-03 WP3）—— 表内属性编辑统一入口。
 *
 * 权威流（复用 G14/G32/G19，不新建写面）：
 * 1. 选字段 + 输入新值（typed 校验）→ G14 preview（零落盘，有界 diff）；
 * 2. 展示修改范围/影响行数/前后样例/校验 finding → **用户显式确认**；
 * 3. approve（服务端同事务：CAS/journal/盖章/广播）→ onCommitted（面板 reload）。
 *
 * 回退（服务端 typed 结果驱动，不自造权限）：
 * - 只读源（dataset_read_only_source 等）→ 「创建可编辑副本」（G14）或
 *   「起草提案」（G32，无批准权走生命周期）；
 * - 无稳定 id（positional）→ 编辑不可用披露（跨版本无法稳定寻址）。
 *
 * 字段计算（新增字段）不在此重写 —— 跳转既有「数据准备 → 字段计算」面板
 * （G19 preview fingerprint/单位/零分母门 全在其内）。
 */
import React, { useMemo, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { useDialogFocus } from '@/lib/hooks/use-dialog-focus';
import type { AttributeField } from '@/lib/attribute-table/types';
import {
  parseCellValue,
  previewTableCellEdit,
  commitTableCellEdit,
  proposeTableCellEdit,
  createEditableCopyForTable,
  editableFieldsOf,
} from '@/lib/attribute-table/edit-controller';
import type {
  FeatureEditPreviewSummary,
  FeatureEditDecisionResult,
  FeatureEditProvisionResult,
} from '@/lib/types/feature-edit';

export interface AttributeEditDialogProps {
  layerId: string;
  layerName: string;
  refId: string;
  /** 选中行稳定 id（G14 目标 wfids/natural ids）。 */
  wfids: string[];
  fields: Map<string, AttributeField>;
  sessionId: string;
  ownerToken: string | null;
  onClose: () => void;
  /** approve 成功（或副本/提案成功）后回调；参数 = 服务端回执的
   *  content_revision_after（面板据此锚定一次静默 reload，不复用 409 横幅
   *  路径 —— R1-B P3-3）。 */
  onCommitted: (revisionAfter?: number) => void;
  /** 跳转字段计算面板（G19 既有入口）。 */
  onOpenFieldCompute: () => void;
}

const SAMPLE_LIMIT = 5;

export function AttributeEditDialog(props: AttributeEditDialogProps) {
  const { layerName, refId, wfids, fields, sessionId, ownerToken, onClose, onCommitted, onOpenFieldCompute } = props;
  const t = useT('table');
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus({ open: true, containerRef: dialogRef, onEscape: onClose, initialFocusSelector: 'select' });
  const editable = useMemo(() => editableFieldsOf(fields), [fields]);
  const [fieldName, setFieldName] = useState<string>('');
  const [rawValue, setRawValue] = useState('');
  const [preview, setPreview] = useState<FeatureEditPreviewSummary | null>(null);
  const [decision, setDecision] = useState<FeatureEditDecisionResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fallback, setFallback] = useState<'readonly' | null>(null);
  const [busy, setBusy] = useState<'' | 'preview' | 'commit' | 'proposal' | 'copy'>('');
  /**
   * F367（F04#3）：预览请求代次 —— 修改字段/数值即递增并清空预览；迟到的
   * 旧预览（用户已改成另一份值）不得重新出现并获得批准（服务端 CAS 只校验
   * 数据 revision，识别不了 UI 输入代次）。
   */
  const previewGenRef = useRef(0);
  const invalidatePreview = () => {
    previewGenRef.current += 1;
    setPreview(null);
    setFallback(null);
    // 在飞的旧预览请求不再结算 busy（见 doPreview 的代次守卫）→ 此处复位。
    setBusy((b) => (b === 'preview' ? '' : b));
  };

  const field = editable.find((f) => f.name === fieldName) ?? null;
  const parsed = field ? parseCellValue(rawValue, field.type) : null;

  const doPreview = async () => {
    if (!field || !parsed?.ok) return;
    const gen = ++previewGenRef.current;
    setBusy('preview');
    setError(null);
    setDecision(null);
    try {
      const summary = await previewTableCellEdit({
        sessionId, ownerToken, refId, wfids,
        fields: { [field.name]: parsed.value },
      });
      // F367：输入已变（或已有更新的预览请求）→ 丢弃旧预览。
      if (gen !== previewGenRef.current) return;
      setPreview(summary);
      // 只读源：G14 typed finding → 提供回退动作（不自造权限判定）。
      const codes = (summary.validation ?? []).map((v) => v.code);
      if (codes.includes('dataset_read_only_source')) setFallback('readonly');
    } catch {
      if (gen !== previewGenRef.current) return;
      setError(t('edit.previewFailed'));
    } finally {
      if (gen === previewGenRef.current) setBusy('');
    }
  };

  const doCommit = async () => {
    if (!preview?.plan_id) return;
    setBusy('commit');
    setError(null);
    try {
      const result = await commitTableCellEdit({ sessionId, ownerToken, planId: preview.plan_id });
      setDecision(result);
      onCommitted(result.receipt?.content_revision_after);
    } catch {
      setError(t('edit.commitFailed'));
    } finally {
      setBusy('');
    }
  };

  const doProposal = async () => {
    if (!field || !parsed?.ok) return;
    setBusy('proposal');
    setError(null);
    try {
      await proposeTableCellEdit({
        refId, wfids,
        fields: { [field.name]: parsed.value },
        title: `${layerName} · ${field.name}`,
      });
      onCommitted();
      onClose();
    } catch {
      setError(t('edit.proposalFailed'));
    } finally {
      setBusy('');
    }
  };

  const doCopy = async () => {
    setBusy('copy');
    setError(null);
    try {
      const result: FeatureEditProvisionResult = await createEditableCopyForTable({ sessionId, ownerToken, refId });
      onCommitted();
      onClose();
      void result;
    } catch {
      setError(t('edit.copyFailed'));
    } finally {
      setBusy('');
    }
  };

  const inputCls = 'h-7 w-full rounded-xs border border-edge-subtle bg-surface-sunken px-1.5 text-micro text-ink focus:outline-none';
  const previewItems = preview?.preview ?? [];

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center bg-black/30"
      role="presentation"
      data-testid="attribute-edit-dialog"
      onKeyDownCapture={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation(); // 先于 Dock React onKeyDown 消费，只关最内层（R1-C P1）
          onClose();
        }
      }}
    >
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-label={t('edit.title')} className="w-96 max-w-[92%] rounded-sm border border-edge-subtle bg-surface-panel p-3 shadow-xl">
        <div className="flex items-center justify-between pb-1.5">
          <span className="text-micro font-medium text-ink">{t('edit.title', { layer: layerName })}</span>
          <button type="button" aria-label={t('edit.close')} onClick={onClose} className="rounded-xs p-0.5 text-ink-secondary hover:bg-surface-hover">
            <X size={12} aria-hidden />
          </button>
        </div>

        {wfids.length === 0 ? (
          <p className="py-2 text-micro text-ink-muted">{t('edit.needSelection')}</p>
        ) : (
          <>
            <div className="flex items-center gap-1 pb-1.5">
              <select aria-label={t('edit.fieldAria')} value={fieldName} onChange={(e) => { setFieldName(e.target.value); invalidatePreview(); }} className="h-7 min-w-0 flex-1 rounded-xs border border-edge-subtle bg-surface-panel px-1 text-micro text-ink">
                <option value="">{t('edit.fieldPh')}</option>
                {editable.map((f) => (
                  <option key={f.name} value={f.name}>{f.label ?? f.name}{f.unit ? ` [${f.unit}]` : ''}</option>
                ))}
              </select>
              {field ? (
                field.type === 'boolean' ? (
                  <select aria-label={t('edit.valueAria')} value={rawValue} onChange={(e) => { setRawValue(e.target.value); invalidatePreview(); }} className={inputCls}>
                    <option value="">{t('edit.valuePh')}</option>
                    <option value="true">{t('colMenu.boolTrue')}</option>
                    <option value="false">{t('colMenu.boolFalse')}</option>
                  </select>
                ) : (
                  <input
                    aria-label={t('edit.valueAria')}
                    className={inputCls}
                    value={rawValue}
                    inputMode={field.type === 'number' ? 'decimal' : undefined}
                    placeholder={field.nullable === false ? t('edit.requiredHint') : t('edit.valuePh')}
                    onChange={(e) => { setRawValue(e.target.value); invalidatePreview(); }}
                  />
                )
              ) : (
                <input aria-label={t('edit.valueAria')} className={inputCls} disabled value="" onChange={() => undefined} />
              )}
            </div>
            <p className="pb-1.5 text-[10px] leading-tight text-ink-muted">
              {t('edit.targetCount', { count: wfids.length })}
              {field ? ` · ${t(`edit.type_${field.type}`)}` : ''}
            </p>

            {parsed && !parsed.ok && (
              <p role="note" className="pb-1 text-micro text-status-danger">{t(`edit.invalid_${parsed.reason}`)}</p>
            )}

            {/* 预览（有界 diff）→ 显式确认 */}
            {preview && (
              <div className="mb-1.5 rounded-xs border border-edge-subtle bg-surface-subtle/50 p-1.5" data-testid="attribute-edit-preview">
                <p className="text-micro text-ink">
                  {t('edit.previewScope', {
                    targets: preview.n_targets ?? wfids.length,
                    committable: preview.committable ? t('edit.committable') : t('edit.notCommittable'),
                  })}
                </p>
                {previewItems.slice(0, SAMPLE_LIMIT).map((item) => {
                  const fieldDiff = item.fields?.[fieldName];
                  return (
                    <p key={item.wfid} className="text-[10px] leading-tight text-ink-secondary tabular-nums">
                      {item.wfid}: {String(fieldDiff?.before ?? '')} → {String(fieldDiff?.after ?? '')}
                    </p>
                  );
                })}
                {previewItems.length > SAMPLE_LIMIT && (
                  <p className="text-[10px] text-ink-muted">{t('edit.moreTargets', { count: previewItems.length - SAMPLE_LIMIT })}</p>
                )}
                {(preview.validation ?? []).length > 0 && (
                  <p role="note" className="text-[10px] text-status-danger">{t('edit.validationBlocked')}</p>
                )}
              </div>
            )}

            {decision && (
              <p role="status" className="pb-1 text-micro text-status-accent" data-testid="attribute-edit-decision">{t('edit.committed')}</p>
            )}
            {error && <p role="note" className="pb-1 text-micro text-status-danger">{error}</p>}

            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              {!preview && (
                <button type="button" disabled={!field || !parsed?.ok || busy !== ''} className="rounded-xs bg-status-accent-soft px-2 py-1 text-micro text-status-accent disabled:opacity-50" onClick={() => void doPreview()}>
                  {busy === 'preview' ? t('edit.previewing') : t('edit.preview')}
                </button>
              )}
              {preview && !decision && (
                <>
                  <button type="button" disabled={busy !== '' || !preview.committable} data-testid="attribute-edit-approve" className="rounded-xs bg-status-accent-soft px-2 py-1 text-micro text-status-accent disabled:opacity-50" onClick={() => void doCommit()}>
                    {busy === 'commit' ? t('edit.committing') : t('edit.approve')}
                  </button>
                  <button type="button" disabled={busy !== ''} className="rounded-xs px-2 py-1 text-micro text-ink-secondary hover:bg-surface-hover" onClick={() => { invalidatePreview(); }}>
                    {t('edit.cancel')}
                  </button>
                </>
              )}
              {fallback === 'readonly' && (
                <>
                  <button type="button" disabled={busy !== ''} className="rounded-xs border border-edge-subtle px-2 py-1 text-micro text-ink-secondary" onClick={() => void doProposal()}>
                    {t('edit.asProposal')}
                  </button>
                  <button type="button" disabled={busy !== ''} className="rounded-xs border border-edge-subtle px-2 py-1 text-micro text-ink-secondary" onClick={() => void doCopy()}>
                    {t('edit.asEditableCopy')}
                  </button>
                </>
              )}
              <button type="button" className="rounded-xs px-1.5 py-1 text-micro text-ink-secondary underline-offset-2 hover:underline" onClick={onOpenFieldCompute}>
                {t('edit.openFieldCompute')}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
