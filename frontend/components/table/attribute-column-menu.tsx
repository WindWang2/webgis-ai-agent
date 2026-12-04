'use client';

/**
 * AttributeColumnMenu（GOAL-20261130-03 WP2）—— 列头 typed 操作菜单。
 *
 * 操作符词表由字段筛选语义决定（`filterOpsForField`，与服务端 where
 * allowlist 子集对齐）；应用前经 `buildColumnFilter` typed 校验 —— 无效
 * 输入禁用应用按钮（绝不发送半成品 where）。排序指令经 onSort 交面板统一
 * 裁决（ref 通道服务端下推 / inline 通道本地 typed 排序）。
 */
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ArrowDown, ArrowUp, X } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { filterOpsForField } from '@/lib/attribute-table/field-schema';
import { buildColumnFilter, type ColumnCondition, type ColumnFilterOp } from '@/lib/attribute-table/column-filter';
import type { AttributeField } from '@/lib/attribute-table/types';
import { getTabbableIn, trapTabKey } from '@/lib/utils/focus';

interface ColumnMenuProps {
  anchor: HTMLButtonElement | null;
  field: AttributeField;
  /** 该列当前生效条件（无则 null）。 */
  active: ColumnCondition | null;
  onApply: (cond: ColumnCondition) => void;
  onClear: () => void;
  /** 'asc'|'desc'=排序指令；null=取消该列排序。 */
  onSort: (dir: 'asc' | 'desc' | null) => void;
  /** 字段详情抽屉（WP4；可选 —— 测试/简化场景可缺省）。 */
  onShowDetail?: () => void;
  onClose: () => void;
}

function hasDraftInput(cond: ColumnCondition): boolean {
  if (cond.op === 'between') {
    return cond.dateFrom !== undefined
      ? !!(cond.dateFrom || cond.dateTo)
      : cond.gte !== undefined || cond.lte !== undefined;
  }
  if (cond.op === 'in') return !!cond.values?.length;
  return (cond.value !== undefined && cond.value !== '') || (cond.text !== undefined && cond.text !== '');
}

function conditionValid(cond: ColumnCondition): boolean {
  return buildColumnFilter([cond]) !== undefined;
}

function blankInputs(op: ColumnFilterOp): Partial<ColumnCondition> {
  switch (op) {
    case 'between':
      return { gte: undefined, lte: undefined };
    case 'in':
      return { values: [] };
    default:
      return { value: undefined, text: undefined };
  }
}

export function AttributeColumnMenu({ anchor, field, active, onApply, onClear, onSort, onShowDetail, onClose }: ColumnMenuProps) {
  const t = useT('table');
  const ops = useMemo(() => filterOpsForField(field), [field]);
  const [op, setOp] = useState<ColumnFilterOp>((active?.op as ColumnFilterOp) ?? ops[0]);
  const [draft, setDraft] = useState<ColumnCondition>(
    () => active ?? ({ field: field.name, op: ops[0], ...blankInputs(ops[0]) }),
  );

  const ref = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    if (!anchor || !ref.current) return;
    const r = anchor.getBoundingClientRect();
    const menu = ref.current.getBoundingClientRect();
    const left = Math.max(4, Math.min(r.right - menu.width, window.innerWidth - menu.width - 4));
    const below = r.bottom + 4;
    const top = below + menu.height <= window.innerHeight - 4
      ? below
      : Math.max(4, r.top - menu.height - 4);
    setPos({ left, top });
  }, [anchor]);
  useEffect(() => {
    if (!pos || !ref.current) return;
    const first = getTabbableIn(ref.current)[0];
    first?.focus();
    return () => anchor?.focus(); // Portal 关闭后焦点归还触发按钮（R2-C）
  }, [pos, anchor]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation(); // 不让 Escape 冒泡到 Dock 折叠整个面板（R1-C P1）
        onClose();
      }
    };
    const onClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('mousedown', onClick);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('mousedown', onClick);
    };
  }, [onClose]);

  const switchOp = (next: ColumnFilterOp) => {
    setOp(next);
    setDraft({ field: field.name, op: next, ...blankInputs(next) });
  };

  const valid = conditionValid(draft);
  const dirty = hasDraftInput(draft);

  const numOrUndefined = (v: string): number | undefined => {
    if (!v.trim()) return undefined;
    const n = Number(v);
    return Number.isFinite(n) ? n : undefined;
  };

  const inputCls = 'h-6 w-full rounded-xs border border-edge-subtle bg-surface-sunken px-1.5 text-micro text-ink focus:outline-none';
  const labelKey = (o: ColumnFilterOp): string =>
    ({ between: 'colMenu.opBetween', eq: 'colMenu.opEq', gte: 'colMenu.opGte', lte: 'colMenu.opLte', in: 'colMenu.opIn', contains: 'colMenu.opContains', startswith: 'colMenu.opStartswith', ne: 'colMenu.opEq', gt: 'colMenu.opGte', lt: 'colMenu.opLte' } as Record<ColumnFilterOp, string>)[o];

  const isDateBetween = op === 'between' && field.filterKind === 'date';

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div
      ref={ref}
      role="dialog"
      aria-label={t('colMenu.open', { column: field.label ?? field.name })}
      data-testid={`attribute-col-menu-${field.name}`}
      onKeyDown={(e) => { if (e.key === 'Tab') trapTabKey(e.nativeEvent, ref.current); }}
      className="fixed z-[70] w-60 rounded-xs border border-edge-subtle bg-surface-panel p-2 shadow-lg"
      style={{ left: pos?.left ?? -9999, top: pos?.top ?? -9999 }}
    >
      {/* 排序 */}
      <div className="flex items-center gap-1 pb-1.5" title={t('colMenu.sortSemanticsTitle')}>
        <button
          type="button"
          className="flex items-center gap-0.5 rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover"
          onClick={() => { onSort('asc'); onClose(); }}
        >
          <ArrowUp size={11} aria-hidden /> {t('colMenu.sortAsc')}
        </button>
        <button
          type="button"
          className="flex items-center gap-0.5 rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover"
          onClick={() => { onSort('desc'); onClose(); }}
        >
          <ArrowDown size={11} aria-hidden /> {t('colMenu.sortDesc')}
        </button>
        <button
          type="button"
          className="flex items-center gap-0.5 rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover"
          onClick={() => { onSort(null); onClose(); }}
        >
          <X size={11} aria-hidden /> {t('colMenu.sortNone')}
        </button>
        {onShowDetail && (
          <button
            type="button"
            data-testid={`attribute-col-detail-${field.name}`}
            className="ml-auto rounded-xs px-1.5 py-0.5 text-micro text-status-accent hover:bg-surface-hover"
            onClick={() => { onShowDetail(); onClose(); }}
          >
            {t('colMenu.detail')}
          </button>
        )}
      </div>

      {/* 筛选（typed 操作符） */}
      <div className="flex flex-col gap-1 border-t border-edge-subtle pt-1.5">
        <select
          aria-label={t('colMenu.open', { column: field.name })}
          value={op}
          onChange={(e) => switchOp(e.target.value as ColumnFilterOp)}
          className="h-6 rounded-xs border border-edge-subtle bg-surface-panel px-1 text-micro text-ink"
        >
          {ops.map((o) => (
            <option key={o} value={o}>{t(labelKey(o))}</option>
          ))}
        </select>

        {isDateBetween ? (
          <div className="flex flex-col gap-1">
            <input className={inputCls} type="text" placeholder={t('colMenu.dateFromPh')} aria-label={t('colMenu.dateFromPh')} value={draft.dateFrom ?? ''} onChange={(e) => setDraft({ ...draft, dateFrom: e.target.value })} />
            <input className={inputCls} type="text" placeholder={t('colMenu.dateToPh')} aria-label={t('colMenu.dateToPh')} value={draft.dateTo ?? ''} onChange={(e) => setDraft({ ...draft, dateTo: e.target.value })} />
            <span className="text-[10px] leading-tight text-ink-muted">{t('colMenu.dateHint')}</span>
          </div>
        ) : op === 'between' ? (
          <div className="flex items-center gap-1">
            <input className={inputCls} type="text" inputMode="decimal" placeholder={t('colMenu.gtePh')} aria-label={t('colMenu.gtePh')} value={draft.gte ?? ''} onChange={(e) => setDraft({ ...draft, gte: numOrUndefined(e.target.value) })} />
            <span aria-hidden className="text-micro text-ink-muted">–</span>
            <input className={inputCls} type="text" inputMode="decimal" placeholder={t('colMenu.ltePh')} aria-label={t('colMenu.ltePh')} value={draft.lte ?? ''} onChange={(e) => setDraft({ ...draft, lte: numOrUndefined(e.target.value) })} />
          </div>
        ) : op === 'eq' && field.type === 'boolean' ? (
          <select
            className={inputCls}
            aria-label={t('colMenu.opEq')}
            value={draft.value === true ? 'true' : draft.value === false ? 'false' : ''}
            onChange={(e) => setDraft({ ...draft, value: e.target.value === 'true' ? true : e.target.value === 'false' ? false : undefined })}
          >
            <option value="">{t('colMenu.valuePh')}</option>
            <option value="true">{t('colMenu.boolTrue')}</option>
            <option value="false">{t('colMenu.boolFalse')}</option>
          </select>
        ) : op === 'in' ? (
          <input
            className={inputCls}
            type="text"
            placeholder={t('colMenu.valuesPh')}
            aria-label={t('colMenu.valuesPh')}
            value={(draft.values ?? []).join(', ')}
            onChange={(e) => setDraft({ ...draft, values: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
          />
        ) : (
          <input
            className={inputCls}
            type="text"
            inputMode={field.type === 'number' ? 'decimal' : undefined}
            placeholder={t('colMenu.valuePh')}
            aria-label={t(labelKey(op))}
            value={op === 'contains' || op === 'startswith' ? (draft.text ?? '') : String(draft.value ?? '')}
            onChange={(e) => {
              const v = e.target.value;
              if (op === 'contains' || op === 'startswith') setDraft({ ...draft, text: v });
              else if (field.type === 'number') setDraft({ ...draft, value: numOrUndefined(v) });
              else setDraft({ ...draft, value: v });
            }}
          />
        )}

        <div className="flex items-center justify-between gap-1 pt-0.5">
          {active ? (
            <button
              type="button"
              className="rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover"
              onClick={() => { onClear(); onClose(); }}
            >
              {t('colMenu.clear')}
            </button>
          ) : <span />}
          <button
            type="button"
            disabled={!valid || !dirty}
            title={valid ? undefined : t('colMenu.invalid')}
            className="rounded-xs bg-status-accent-soft px-2 py-0.5 text-micro text-status-accent disabled:cursor-not-allowed disabled:opacity-50"
            onClick={() => { if (valid && dirty) { onApply(draft); onClose(); } }}
          >
            {t('colMenu.apply')}
          </button>
        </div>
        {!valid && dirty && (
          <span role="note" className="text-[10px] leading-tight text-status-danger">{t('colMenu.invalid')}</span>
        )}
      </div>
    </div>,
    document.body,
  );
}
