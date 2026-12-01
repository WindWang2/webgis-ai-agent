'use client';

/**
 * AttributeFieldDetail（GOAL-20261130-03 WP4）—— 字段详情/统计抽屉。
 *
 * 权威复用（不建第二统计引擎）：
 * - schema：descriptor field_schema（store 时全量单趟）/ inline 客户端推导
 *   （同语义）+ G44 合同增强（label/unit/enum/nullable/contractType）；
 * - 频次：`fetchLayerAggregate`（服务端 groupBy 分组计数，有界 maxGroups，
 *   scanned/isComplete/truncated 如实披露）—— 仅 ref 通道；
 * - 数值 mean/std/unique 等深剖面不在本抽屉重算 —— 指向既有数据质量报告
 *   入口（诚实披露能力边界）。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { useDialogFocus } from '@/lib/hooks/use-dialog-focus';
import { fetchLayerAggregate, type LayerAggregate } from '@/lib/data-plane/paged-features';
import { cellText } from './attribute-table-cells';
import type { AttributeField } from '@/lib/attribute-table/types';

export interface AttributeFieldDetailProps {
  field: AttributeField;
  /** ref 通道参数（inline 通道只显示本地 schema 统计）。 */
  refId?: string;
  /** 表格锚定的 source revision（统计必须与 schema 同版）。 */
  revision?: number;
  sessionId?: string;
  ownerToken?: string | null;
  onClose: () => void;
}

const MAX_GROUPS = 16;

export function AttributeFieldDetail({ field, refId, revision, sessionId, ownerToken, onClose }: AttributeFieldDetailProps) {
  const t = useT('table');
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus({ open: true, containerRef: dialogRef, onEscape: onClose });
  const [agg, setAgg] = useState<LayerAggregate | null>(null);
  const [aggError, setAggError] = useState<string | null>(null);
  const kind = field.filterKind ?? (field.type === 'number' ? 'number' : field.type === 'boolean' ? 'boolean' : 'text');
  const wantAgg = !!refId && !!sessionId && kind !== 'date';

  useEffect(() => {
    if (!wantAgg || !refId || !sessionId) return;
    const controller = new AbortController();
    let alive = true;
    void (async () => {
      try {
        const a = await fetchLayerAggregate({
          sessionId, refId, groupBy: field.name,
          agg: field.type === 'number' ? 'mean' : 'count',
          aggField: field.type === 'number' ? field.name : undefined,
          maxGroups: MAX_GROUPS,
          revision,
          ownerToken,
          signal: controller.signal,
        });
        if (alive && !controller.signal.aborted) setAgg(a);
      } catch {
        if (alive && !controller.signal.aborted) setAggError('aggregate');
      }
    })();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [wantAgg, refId, revision, sessionId, ownerToken, field.name, field.type]);

  const nullRate = useMemo(() => {
    if (field.nullCount == null || !field.rowCountScanned) return null;
    return `${((field.nullCount / field.rowCountScanned) * 100).toFixed(1)}%`;
  }, [field.nullCount, field.rowCountScanned]);

  const statsRows = useMemo(() => {
    const rows: Array<[string, string]> = [];
    rows.push([t('detail.type'), t(`edit.type_${field.type}`) + (field.contractType && field.contractType !== field.type ? ` (${field.contractType})` : '')]);
    if (field.label) rows.push([t('detail.label'), field.label]);
    if (field.unit) rows.push([t('detail.unit'), field.unit]);
    rows.push([t('detail.nullCount'), field.nullCount != null ? `${field.nullCount}${nullRate ? ` (${nullRate})` : ''}` : t('detail.unknown')]);
    if (field.nullable !== undefined) rows.push([t('detail.nullable'), field.nullable ? t('detail.yes') : t('detail.no')]);
    if (field.type === 'number') {
      rows.push([t('detail.min'), field.min != null ? String(field.min) : t('detail.unknown')]);
      rows.push([t('detail.max'), field.max != null ? String(field.max) : t('detail.unknown')]);
    }
    if (field.enum?.length) rows.push([t('detail.domain'), field.enum.slice(0, 12).map((v) => String(v)).join(', ')]);
    if (field.samples?.length) rows.push([t('detail.samples'), field.samples.map((v) => cellText(v)).join(' | ')]);
    return rows;
  }, [field, nullRate, t]);

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center bg-black/30"
      role="presentation"
      data-testid="attribute-field-detail"
      onKeyDownCapture={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-label={t('detail.title', { field: field.label ?? field.name })} className="w-96 max-w-[92%] rounded-sm border border-edge-subtle bg-surface-panel p-3 shadow-xl">
        <div className="flex items-center justify-between pb-1.5">
          <span className="text-micro font-medium text-ink">{t('detail.title', { field: field.label ?? field.name })}</span>
          <button type="button" aria-label={t('edit.close')} onClick={onClose} className="rounded-xs p-0.5 text-ink-secondary hover:bg-surface-hover">
            <X size={12} aria-hidden />
          </button>
        </div>

        {/* schema 统计（descriptor 权威 / inline 推导） */}
        <table className="w-full text-micro" data-testid="attribute-field-schema">
          <tbody>
            {statsRows.map(([k, v]) => (
              <tr key={k}>
                <td className="py-0.5 pr-2 align-top text-ink-muted">{k}</td>
                <td className="py-0.5 text-ink tabular-nums">{v}</td>
              </tr>
            ))}
          </tbody>
        </table>

        {/* 服务端频次（ref 通道） */}
        {wantAgg && (
          <div className="mt-2 border-t border-edge-subtle pt-1.5" data-testid="attribute-field-agg">
            {aggError ? (
              <p role="note" className="text-micro text-status-danger">{t('detail.aggFailed')}</p>
            ) : !agg ? (
              <p role="status" className="text-micro text-ink-muted">{t('detail.aggLoading')}</p>
            ) : (
              <>
                <p className="pb-1 text-micro text-ink">{t('detail.topValues', { count: MAX_GROUPS })}</p>
                <ul className="max-h-32 overflow-y-auto">
                  {agg.rows.slice(0, MAX_GROUPS).map((row) => (
                    <li key={String(row.key)} className="flex items-center justify-between text-[10px] tabular-nums text-ink-secondary">
                      <span className="min-w-0 truncate">{row.key === null ? t('detail.nullKey') : cellText(row.key)}</span>
                      <span>{field.type === 'number' && row.mean != null ? `≈${row.mean.toPrecision(4)}` : row.count}</span>
                    </li>
                  ))}
                  {agg.groupCount > agg.rows.length && (
                    <li className="text-[10px] text-ink-muted">{t('detail.moreGroups', { count: agg.groupCount - agg.rows.length })}</li>
                  )}
                </ul>
                <p className="pt-1 text-[10px] leading-tight text-ink-muted">
                  {agg.isComplete ? t('detail.scanComplete', { scanned: agg.scanned }) : t('detail.scanPartial', { scanned: agg.scanned })}
                  {agg.nullKeyCount > 0 ? ` · ${t('detail.nullKeys', { count: agg.nullKeyCount })}` : ''}
                </p>
              </>
            )}
          </div>
        )}

        <p className="mt-2 border-t border-edge-subtle pt-1.5 text-[10px] leading-tight text-ink-muted">
          {t('detail.deepStatsHint')}
        </p>
      </div>
    </div>
  );
}
