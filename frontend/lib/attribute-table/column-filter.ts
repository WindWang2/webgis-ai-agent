/**
 * attribute-table typed column filter（WP1）—— 列筛选 → 服务端 where AST。
 *
 * 纪律（对齐 `app/services/feature_pages.py` where allowlist 与预算）：
 * - 封闭操作符词表（eq/ne/in/between/gte/gt/lte/lt/contains/startswith）；
 * - 数值算子只接受有限数值 —— NaN/Infinity typed 拒绝（绝不序列化为 0）；
 * - 字符串值非空、长度有界（服务端 64 字符标量门 + 2048B JSON 门留余量）；
 * - `in` 值去重、≤64（FILTER_MAX_VALUES）；
 * - date 语义 = 定宽 ISO 字符串 between（后端字典序约定，UI 明示格式）；
 * - 任何无效输入返回 undefined（调用方不发送该筛选），绝不静默修正。
 */
import type { AttributeField } from './types';

/** 服务端单值标量上限（feature_pages FILTER_FIELD/MAX_VALUES 同族余量）。 */
const MAX_FIELD_LEN = 64;
const MAX_STR_VALUE = 256;
const MAX_IN_VALUES = 64;

export type ColumnFilterOp =
  | 'eq'
  | 'ne'
  | 'between'
  | 'gte'
  | 'gt'
  | 'lte'
  | 'lt'
  | 'in'
  | 'contains'
  | 'startswith';

export interface ColumnCondition {
  field: string;
  op: ColumnFilterOp;
  /** eq/ne 的布尔/数值/文本标量；gte/gt/lte/lt 的数值。 */
  value?: number | boolean | string;
  /** between 的数值双边。 */
  gte?: number;
  lte?: number;
  /** contains/startswith 的文本（op 专属字段：非法组合不可表示）。 */
  text?: string;
  /** in 的离散值（文本/数值标量，统一字符串化）。 */
  values?: Array<string | number>;
  /** date between 的定宽 ISO 双边（YYYY-MM-DD / YYYY-MM-DDTHH:MM(:SS)?）。 */
  dateFrom?: string;
  dateTo?: string;
}

export type ColumnFilterAst =
  | { field: string; op: 'eq' | 'ne'; value: string | number | boolean | null }
  | { field: string; op: 'in'; values: Array<string | number> }
  | { field: string; op: 'between'; gte: number | string; lte: number | string }
  | { field: string; op: 'gte' | 'gt' | 'lte' | 'lt'; value: number }
  | { field: string; op: 'contains' | 'startswith'; value: string }
  | { op: 'and' | 'or'; terms: ColumnFilterAst[] };

function validField(field: string): boolean {
  return (
    typeof field === 'string'
    && field.length >= 1
    && field.length <= MAX_FIELD_LEN
    && !/[\u0000-\u001f\u007f]/.test(field)
  );
}

function finiteOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function validText(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const s = v.trim().length ? v : null;
  return s && s.length <= MAX_STR_VALUE ? s : null;
}

/** 定宽 ISO 校验（date：YYYY-MM-DD；datetime：YYYY-MM-DDTHH:MM(:SS)?）。 */
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const ISO_DATETIME = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?$/;

function isoOrNull(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const s = v.trim();
  return ISO_DATE.test(s) || ISO_DATETIME.test(s) ? s : null;
}

function buildLeaf(cond: ColumnCondition): ColumnFilterAst | null {
  if (!validField(cond.field)) return null;
  switch (cond.op) {
    case 'eq':
    case 'ne': {
      if (typeof cond.value === 'boolean') return { field: cond.field, op: cond.op, value: cond.value };
      const n = finiteOrNull(cond.value);
      if (n !== null) return { field: cond.field, op: cond.op, value: n };
      const s = validText(cond.value);
      return s ? { field: cond.field, op: cond.op, value: s } : null;
    }
    case 'between': {
      // date 语义优先（ISO 字符串字典序区间 —— 后端定宽约定）。
      if (cond.dateFrom != null || cond.dateTo != null) {
        const from = isoOrNull(cond.dateFrom);
        const to = isoOrNull(cond.dateTo);
        if (!from || !to) return null;
        return { field: cond.field, op: 'between', gte: from, lte: to };
      }
      const g = finiteOrNull(cond.gte);
      const l = finiteOrNull(cond.lte);
      if (g === null || l === null || g > l) return null;
      return { field: cond.field, op: 'between', gte: g, lte: l };
    }
    case 'gte':
    case 'gt':
    case 'lte':
    case 'lt': {
      const n = finiteOrNull(cond.value);
      return n !== null ? { field: cond.field, op: cond.op, value: n } : null;
    }
    case 'contains':
    case 'startswith': {
      const s = validText(cond.text);
      return s ? { field: cond.field, op: cond.op, value: s } : null;
    }
    case 'in': {
      const raw = Array.isArray(cond.values) ? cond.values : [];
      const values = Array.from(
        new Set(raw.map((v) => (typeof v === 'number' && Number.isFinite(v) ? v : typeof v === 'string' && v.length && v.length <= MAX_STR_VALUE ? v : null)).filter((v): v is string | number => v !== null)),
      );
      if (!values.length || values.length > MAX_IN_VALUES) return null;
      return { field: cond.field, op: 'in', values };
    }
    default:
      return null;
  }
}

/**
 * 列条件组 → where AST JSON 串。多条件平面 and；单条件不加壳；
 * 任一条件无效 → undefined（typed 拒绝，不发送半成品筛选）。
 */
export function buildColumnFilter(conditions: ColumnCondition[]): string | undefined {
  const terms: ColumnFilterAst[] = [];
  for (const cond of conditions) {
    const leaf = buildLeaf(cond);
    if (!leaf) return undefined; // 无效条件：整体拒绝（调用方回显校验错误）
    terms.push(leaf);
  }
  if (!terms.length) return undefined;
  return terms.length === 1 ? JSON.stringify(terms[0]) : JSON.stringify({ op: 'and', terms } satisfies ColumnFilterAst);
}

/** 平面 and 合成：展平嵌套 and 项；单项直通；全空 → undefined。 */
export function composeAndWhere(
  parts: Array<ColumnFilterAst | undefined | null>,
): ColumnFilterAst | undefined {
  const terms: ColumnFilterAst[] = [];
  for (const part of parts) {
    if (!part) continue;
    if (part.op === 'and' && Array.isArray(part.terms)) terms.push(...part.terms);
    else terms.push(part);
  }
  if (!terms.length) return undefined;
  if (terms.length === 1) return terms[0];
  return { op: 'and', terms };
}

/** 当前条件组是否全部合法（UI 实时校验提示用）。 */
export function validateConditions(conditions: ColumnCondition[]): boolean {
  return conditions.every((c) => buildLeaf(c) !== null);
}

/** 条件是否携带实际约束（空值输入不算约束）。 */
export function conditionHasConstraint(cond: ColumnCondition): boolean {
  return buildLeaf(cond) !== null;
}

/** 字段筛选语义 → 条件初值（列菜单打开时）。 */
export function emptyConditionFor(field: AttributeField): ColumnCondition {
  const kind = field.filterKind ?? (field.type === 'number' ? 'number' : field.type === 'boolean' ? 'boolean' : 'text');
  if (kind === 'number') return { field: field.name, op: 'between' };
  if (kind === 'boolean') return { field: field.name, op: 'eq' };
  if (kind === 'date') return { field: field.name, op: 'between', dateFrom: '', dateTo: '' };
  return { field: field.name, op: 'contains', text: '' };
}
