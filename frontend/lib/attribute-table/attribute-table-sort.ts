/**
 * attribute-table typed sort（WP2）—— inline 通道的本地类型化排序。
 *
 * 语义与后端 `feature_pages.sorted_permutation` 对齐（DECISIONS D3）：
 * - 值分桶 typed：number（有限数值）/ boolean / string（码点序）；
 * - 缺失（缺席、null、bool 判 number 列、NaN/±Inf、类型不符）恒最后 ——
 *   与方向无关（后端 missing 桶追加在末尾，reverse 只作用于 present 段）；
 * - 稳定排序：比较相等保持 FC 自然序（revision 内稳定 tie-break，cursor v2
 *   绑 order digest 同一纪律）。
 * ref 通道排序走服务端下推（`order` 参数），不经过本模块。
 */
import type { InlineRow } from './use-attribute-table-source';

export type SortDir = 1 | -1;

/** 后端 _sort_bucket 的前端镜像：值 → 可比值或 null（缺失）。 */
function sortKeyOf(value: unknown, type: 'number' | 'boolean' | 'string'): number | string | null {
  if (type === 'number') return typeof value === 'number' && Number.isFinite(value) ? value : null;
  if (type === 'boolean') return typeof value === 'boolean' ? (value ? 1 : 0) : null;
  return typeof value === 'string' && value.length > 0 ? value : null;
}

/**
 * 单值对比较：缺失恒最后（与 dir 无关）；present 段按 dir 翻转。
 * 返回值约定同 Array.sort comparator。
 */
export function typedCompareValues(
  a: unknown,
  b: unknown,
  type: 'number' | 'boolean' | 'string',
  dir: SortDir = 1,
): number {
  const ka = sortKeyOf(a, type);
  const kb = sortKeyOf(b, type);
  if (ka === null && kb === null) return 0;
  if (ka === null) return 1;
  if (kb === null) return -1;
  if (ka < kb) return -1 * dir;
  if (ka > kb) return 1 * dir;
  return 0;
}

/** inline 行集的单列类型化排序（稳定；不改变输入数组）。 */
export function sortInlineRows(
  rows: InlineRow[],
  column: string,
  type: 'number' | 'boolean' | 'string',
  dir: SortDir,
): InlineRow[] {
  const decorated = rows.map((row) => ({ row, key: sortKeyOf(row.props[column], type) }));
  decorated.sort((a, b) => {
    if (a.key === null && b.key === null) return 0;
    if (a.key === null) return 1;
    if (b.key === null) return -1;
    if (a.key < b.key) return -1 * dir;
    if (a.key > b.key) return 1 * dir;
    return 0; // 稳定：相等保持原序（Array.prototype.sort 稳定保证）
  });
  return decorated.map((d) => d.row);
}
