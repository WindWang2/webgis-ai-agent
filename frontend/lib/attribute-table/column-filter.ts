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
  | { op: 'and'; terms: ColumnFilterAst[] }
  | { op: 'or'; terms: ColumnFilterAst[] };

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
        if (from > to) return null; // 倒置区间 typed 拒绝（与数值路径一致，R1-B P3-7）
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

/** 平面 and 合成 —— 委托 where 域属主原语（lib/temporal-map/linkage），不建平行实现。 */
export { composeWhereAnd as composeAndWhere } from '@/lib/temporal-map/linkage';

/* ─── inline 层本地显示求值（与服务端 evaluate_where 同语义的封闭子集）──────
 * inline FeatureCollection 不经服务端推送，列条件在客户端对内存行求值。
 * 求值对象就是 buildLeaf 产出的同一 AST（wire 形状），不是平行表示 ——
 * 语义漂移面收敛在一处。缺席/非有限/类型不符一律不命中（后端同纪律：
 * 值分桶 typed，bool/NaN/容器/缺席永不进入数值/文本比较）。 */

function rowNumber(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function evaluateLeaf(row: Record<string, unknown>, leaf: ColumnFilterAst): boolean {
  if (leaf.op === 'and' || leaf.op === 'or') {
    const results = leaf.terms.map((t) => evaluateLeaf(row, t));
    return leaf.op === 'and' ? results.every(Boolean) : results.some(Boolean);
  }
  const value = row[leaf.field];
  switch (leaf.op) {
    case 'eq':
    case 'ne': {
      let equal: boolean;
      if (typeof leaf.value === 'boolean') equal = typeof value === 'boolean' && value === leaf.value;
      else if (typeof leaf.value === 'number') {
        const n = rowNumber(value);
        equal = n !== null && n === leaf.value;
      } else equal = typeof value === 'string' && value === leaf.value;
      return leaf.op === 'eq' ? equal : !equal;
    }
    case 'between': {
      if (typeof leaf.gte === 'number' && typeof leaf.lte === 'number') {
        const n = rowNumber(value);
        return n !== null && n >= leaf.gte && n <= leaf.lte;
      }
      // 定宽 ISO 字符串字典序（后端日期窗口约定）；缺席/非字符串不命中。
      if (typeof value !== 'string') return false;
      return value >= (leaf.gte as string) && value <= (leaf.lte as string);
    }
    case 'gte':
    case 'gt':
    case 'lte':
    case 'lt': {
      const n = rowNumber(value);
      if (n === null) return false;
      if (leaf.op === 'gte') return n >= leaf.value;
      if (leaf.op === 'gt') return n > leaf.value;
      if (leaf.op === 'lte') return n <= leaf.value;
      return n < leaf.value;
    }
    case 'contains': {
      // 服务端 evaluate_where 只对字符串值命中 —— 数值/布尔不 String() 强转（R1-B P3-6 语义对齐）。
      if (typeof value !== 'string') return false;
      return value.toLowerCase().includes(leaf.value.toLowerCase());
    }
    case 'startswith': {
      if (typeof value !== 'string') return false;
      return value.toLowerCase().startsWith(leaf.value.toLowerCase());
    }
    case 'in': {
      if (typeof value === 'boolean' || value == null) return false;
      if (typeof value === 'number' && !Number.isFinite(value)) return false;
      return (leaf.values as Array<string | number>).some((v) => v === value);
    }
    default:
      return false;
  }
}

/**
 * inline 行集的本地列条件求值。任一条件无效 → null（typed 拒绝，调用方
 * 不应用半成品筛选）；空条件 → 原行集（同一数组引用）。
 * `pick` 缺省为恒等（裸属性行）；行对象封装（如 InlineRow.props）经 pick 取值。
 */
export function evaluateColumnConditions<T>(
  rows: T[],
  conditions: ColumnCondition[],
  pick: (row: T) => Record<string, unknown> = identityPick,
): T[] | null {
  const leaves: ColumnFilterAst[] = [];
  for (const cond of conditions) {
    const leaf = buildLeaf(cond);
    if (!leaf) return null;
    leaves.push(leaf);
  }
  if (!leaves.length) return rows;
  return rows.filter((row) => {
    const record = pick(row);
    return leaves.every((leaf) => evaluateLeaf(record, leaf));
  });
}

function identityPick<T>(row: T): Record<string, unknown> {
  return (typeof row === 'object' && row !== null ? row : {}) as Record<string, unknown>;
}

/* ─── 服务端预算镜像（feature_pages：TERMS=16 / JSON_BYTES=2048 / in≤64）────
 * R1-B P2-1：逐叶校验不设防聚合面 —— 40 列各一条件（+搜索 or 项）展平后
 * 超过服务端 16 terms 门 → 每次 fetch 400、重试死循环。合成处必须按服务端
 * 同一预算拒绝，超限由 UI 显式披露（绝不静默截断/嵌套规避）。 */
export const FILTER_MAX_TERMS = 16;
export const FILTER_MAX_JSON_BYTES = 2048;

export function countFilterLeaves(ast: ColumnFilterAst): number {
  if (ast.op === 'and' || ast.op === 'or') return ast.terms.reduce((n, t) => n + countFilterLeaves(t), 0);
  return 1;
}

/** 与服务端同一预算的合成面校验（叶数 + 序列化字节）。 */
export function filterAstWithinBudget(ast: ColumnFilterAst): boolean {
  if (countFilterLeaves(ast) > FILTER_MAX_TERMS) return false;
  return new TextEncoder().encode(JSON.stringify(ast)).length <= FILTER_MAX_JSON_BYTES;
}

/**
 * 列条件组 → where AST JSON 串。多条件平面 and；单条件不加壳；
 * 任一条件无效或合成面超服务端预算（terms/字节）→ undefined。
 */
export function buildColumnFilter(conditions: ColumnCondition[]): string | undefined {
  const terms: ColumnFilterAst[] = [];
  for (const cond of conditions) {
    const leaf = buildLeaf(cond);
    if (!leaf) return undefined; // 无效条件：整体拒绝（调用方回显校验错误）
    terms.push(leaf);
  }
  if (!terms.length) return undefined;
  const ast: ColumnFilterAst = terms.length === 1 ? terms[0] : { op: 'and', terms };
  return filterAstWithinBudget(ast) ? JSON.stringify(ast) : undefined;
}
