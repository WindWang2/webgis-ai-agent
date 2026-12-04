/**
 * attribute-table cells（WP2）—— 单元格文本化（有界）。
 *
 * null → 空串（空即空，不显示 "null" 假数据）；对象/数组 → 形状指示符；
 * 标量 String() 截断到 MAX_CELL_CHARS —— 与 V7 同纪律：不逐值 JSON.stringify。
 */
export const MAX_CELL_CHARS = 120;

export function cellText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : '';
  if (typeof value === 'object') return Array.isArray(value) ? '[…]' : '{…}';
  const s = String(value);
  return s.length > MAX_CELL_CHARS ? `${s.slice(0, MAX_CELL_CHARS)}…` : s;
}
