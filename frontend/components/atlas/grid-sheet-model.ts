/**
 * 网格分幅纯模型镜像（ADR-0327 / GOAL-20261205-P3 WP2）。
 *
 * 图幅 id（行字母 + 两位列号，西北起行优先）与四向邻接（行列封闭规则）是
 * 后端 `atlas_batch.grid_sheeting` 的确定性纯规则 —— 此处 1:1 镜像用于提交
 * 结果面板（rows/cols → 逐幅 id/邻接重建），几何本身一律以后端预览 /
 * `grid_summary` 回执为权威（前端不复制投影数学，见 ADR-0327 预览口径）。
 */
import type { AtlasGridSheet } from '@/lib/api/atlas-jobs';

/** 图幅 id：行字母（A..）+ 两位列号（01..），西北角起行优先（与后端 `_sheet_id` 同规则）。 */
export function gridSheetId(row: number, col: number): string {
  const letter = String.fromCharCode('A'.charCodeAt(0) + row);
  return `${letter}-${String(col + 1).padStart(2, '0')}`;
}

/** 四向邻接（按行列索引的封闭规则；与后端 `expected_neighbors` 同规则）。 */
export function gridSheetNeighbors(
  row: number, col: number, rows: number, cols: number,
): AtlasGridSheet['neighbors'] {
  return {
    n: row > 0 ? gridSheetId(row - 1, col) : null,
    s: row + 1 < rows ? gridSheetId(row + 1, col) : null,
    e: col + 1 < cols ? gridSheetId(row, col + 1) : null,
    w: col > 0 ? gridSheetId(row, col - 1) : null,
  };
}

/** rows×cols → 行优先图幅清单（id / row / col / 邻接；几何回执面字段）。 */
export function rebuildGridSheets(rows: number, cols: number): Array<{
  sheet_id: string;
  row: number;
  col: number;
  neighbors: AtlasGridSheet['neighbors'];
}> {
  const sheets: Array<{
    sheet_id: string;
    row: number;
    col: number;
    neighbors: AtlasGridSheet['neighbors'];
  }> = [];
  for (let row = 0; row < rows; row += 1) {
    for (let col = 0; col < cols; col += 1) {
      sheets.push({
        sheet_id: gridSheetId(row, col),
        row,
        col,
        neighbors: gridSheetNeighbors(row, col, rows, cols),
      });
    }
  }
  return sheets;
}

/**
 * 图幅页码：成员页序 = (封面?1:0) + (索引页?1:0) + 行优先序号。
 * 索引页在场判定：page_count − (封面?1:0) − sheet_count ≥ 1（后端 plan
 * 摘要只给 page_count / cover；网格成员页 = sheet_count，余量只能是索引页）。
 */
export function gridSheetPageNumber(
  index: number,
  opts: { cover: boolean; pageCount: number; sheetCount: number },
): number {
  const coverOffset = opts.cover ? 1 : 0;
  const indexCount = opts.pageCount - coverOffset - opts.sheetCount;
  const indexOffset = indexCount >= 1 ? 1 : 0;
  return coverOffset + indexOffset + index + 1;
}

/** bbox 客户端即时校验（码序镜像后端 `_validate_extent`：值域先行，
 * W≥E 才是跨线码，S≥N/跨度归 extent；投影数学仍归后端）。 */
export type GridBboxIssueCode =
  | 'grid_crosses_antimeridian'
  | 'grid_polar_unsupported'
  | 'grid_extent_invalid'
  | null;

export function gridBboxIssue(
  w: number, s: number, e: number, n: number,
): GridBboxIssueCode {
  if (!Number.isFinite(w) || !Number.isFinite(s) || !Number.isFinite(e) || !Number.isFinite(n)) {
    return 'grid_extent_invalid';
  }
  // ① 值域越界（经度 ±180 / 纬度 ±90；先于极区与区间判定，同后端）
  if (!(-180 <= w && e <= 180) || !(-90 <= s && n <= 90)) {
    return 'grid_extent_invalid';
  }
  // ② W≥E = 跨 180° 经线（或非法经度区间）
  if (w >= e) return 'grid_crosses_antimeridian';
  // ③ 经度跨度 ≥180°（TM 反经线折叠域）
  if (e - w >= 180) return 'grid_extent_invalid';
  // ④ 纬度区间为空
  if (s >= n) return 'grid_extent_invalid';
  // ⑤ 极区（值域内的 |lat|>85；>90 已被 ① 拦为 extent）
  if (Math.abs(s) > 85 || Math.abs(n) > 85) return 'grid_polar_unsupported';
  return null;
}
