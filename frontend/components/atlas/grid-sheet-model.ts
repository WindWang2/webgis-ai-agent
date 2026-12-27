/**
 * 网格分幅纯模型镜像（ADR-0327 / GOAL-20261205-P3 WP2）。
 *
 * 图幅 id（行字母 + 两位列号，西北起行优先）与四向邻接（行列封闭规则）是
 * 后端 `atlas_batch.grid_sheeting` 的确定性纯规则 —— 此处 1:1 镜像用于提交
 * 结果面板（rows/cols → 逐幅 id/邻接重建），几何本身一律以后端预览 /
 * `grid_summary` 回执为权威（前端不复制投影数学，见 ADR-0327 预览口径）。
 */
import type { AtlasGridEditOp, AtlasGridSheet } from '@/lib/api/atlas-jobs';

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

// ── 计划编辑镜像（ADR-0330 WP2；纯函数，与后端 edit_grid_plan 同不变量）──
//
// 编辑器以「单元格集合」承载图幅几何（每个单元 = 初始网格一格）：合并 =
// 集合并集恰为实心矩形（Σ格数 == 包络格数），拆分 = 矩形中轴二分，禁用 =
// 保留几何不出页。服务端 plan_grid_sheets + grid_edits 重放是唯一权威 ——
// 本镜像只服务 UI 即时反馈（同一拒绝码词表），提交载荷携带 ops 序列。

/** 可编辑图幅（UI 态；cells = 占据的初始网格单元）。 */
export interface EditableSheet {
  sheet_id: string;
  disabled: boolean;
  cells: Array<{ row: number; col: number }>;
}

/** UI 编辑操作（与 AtlasGridEditOp 同词表；提交载荷直接投影）。 */
export type GridEditOp = AtlasGridEditOp;

export function editableSheetsFromPreview(
  sheets: ReadonlyArray<{ sheet_id: string; row: number; col: number; disabled?: boolean }>,
): EditableSheet[] {
  return sheets.map((s) => ({
    sheet_id: s.sheet_id,
    disabled: s.disabled === true,
    cells: [{ row: s.row, col: s.col }],
  }));
}

/** 编辑后计划的栅格行界（行号区间；供 CSS grid 行数与排序）。 */
export function editableGridExtent(sheets: ReadonlyArray<EditableSheet>): {
  minRow: number; maxRow: number; minCol: number; maxCol: number;
} {
  const rows = sheets.flatMap((s) => s.cells.map((c) => c.row));
  const cols = sheets.flatMap((s) => s.cells.map((c) => c.col));
  return {
    minRow: Math.min(...rows),
    maxRow: Math.max(...rows),
    minCol: Math.min(...cols),
    maxCol: Math.max(...cols),
  };
}

/** 编辑拒绝码（与后端 edit_grid_plan 同词表；null = 允许）。 */
export type GridEditIssueCode =
  | 'grid_edit_invalid'
  | 'grid_edit_non_adjacent'
  | 'grid_edit_disabled_overlap'
  | null;

const keyOf = (r: number, c: number): string => `${r}:${c}`;

function cellsRect(cells: ReadonlyArray<{ row: number; col: number }>): {
  minRow: number; maxRow: number; minCol: number; maxCol: number;
} {
  const rows = cells.map((c) => c.row);
  const cols = cells.map((c) => c.col);
  return {
    minRow: Math.min(...rows), maxRow: Math.max(...rows),
    minCol: Math.min(...cols), maxCol: Math.max(...cols),
  };
}

/** 校验编辑操作（不改动状态）；返回拒绝码或 null。 */
export function gridEditIssue(
  sheets: ReadonlyArray<EditableSheet>, op: GridEditOp,
): GridEditIssueCode {
  const byId = new Map(sheets.map((s) => [s.sheet_id, s]));
  const requireEnabled = (id: string): EditableSheet | null => {
    const s = byId.get(id);
    if (!s) return null;
    if (s.disabled) return null;
    return s;
  };
  if (op.kind === 'merge_cells') {
    const ids = op.ids ?? [];
    if (ids.length < 2 || new Set(ids).size !== ids.length) return 'grid_edit_invalid';
    const members: EditableSheet[] = [];
    for (const id of ids) {
      const s = requireEnabled(id);
      if (!s) return byId.has(id) ? 'grid_edit_disabled_overlap' : 'grid_edit_invalid';
      members.push(s);
    }
    const allCells = members.flatMap((m) => m.cells);
    const rect = cellsRect(allCells);
    const area = (rect.maxRow - rect.minRow + 1) * (rect.maxCol - rect.minCol + 1);
    if (allCells.length !== area) return 'grid_edit_non_adjacent';
    return null;
  }
  if (op.kind === 'split_cell') {
    if (!op.id || (op.direction !== 'x' && op.direction !== 'y')) {
      return 'grid_edit_invalid';
    }
    const target = requireEnabled(op.id);
    if (!target) return byId.has(op.id) ? 'grid_edit_disabled_overlap' : 'grid_edit_invalid';
    // 单行/单列（含单格）在该方向二分会产生空半边 —— 与后端同词表拒绝
    // （F290：旧实现产出 cells: [] 的幽灵图幅）。
    const rect = cellsRect(target.cells);
    if (op.direction === 'x' ? rect.minCol === rect.maxCol : rect.minRow === rect.maxRow) {
      return 'grid_edit_invalid';
    }
    return null;
  }
  if (op.kind === 'rename_sheet') {
    if (!op.id || !op.new_id || op.new_id.length < 2 || op.new_id.length > 16) {
      return 'grid_edit_invalid';
    }
    const target = requireEnabled(op.id);
    if (!target) return byId.has(op.id) ? 'grid_edit_disabled_overlap' : 'grid_edit_invalid';
    if (op.new_id !== op.id && byId.has(op.new_id)) return 'grid_edit_invalid';
    return null;
  }
  // disable_cell
  if (!op.id) return 'grid_edit_invalid';
  const target = requireEnabled(op.id);
  if (!target) return byId.has(op.id) ? 'grid_edit_disabled_overlap' : 'grid_edit_invalid';
  const enabledCount = sheets.filter((s) => !s.disabled).length;
  if (enabledCount - 1 < 1) return 'grid_edit_invalid';
  return null;
}

/** 应用编辑（先校验；拒绝码非 null 时原样返回 —— 调用方先问 gridEditIssue）。 */
export function applyGridEdit(
  sheets: ReadonlyArray<EditableSheet>, op: GridEditOp,
): EditableSheet[] {
  if (gridEditIssue(sheets, op) !== null) return [...sheets];
  const byId = new Map(sheets.map((s) => [s.sheet_id, s]));
  if (op.kind === 'merge_cells') {
    const ids = op.ids ?? [];
    const members = ids.map((id) => byId.get(id)).filter((s): s is EditableSheet => !!s);
    const anchor = [...members].sort((a, b) => {
      const ra = cellsRect(a.cells);
      const rb = cellsRect(b.cells);
      return ra.minRow - rb.minRow || ra.minCol - rb.minCol;
    })[0];
    const mergedCells = members.flatMap((m) => m.cells);
    const kept = sheets.filter((s) => !ids.includes(s.sheet_id));
    const merged: EditableSheet = {
      sheet_id: anchor.sheet_id,
      disabled: false,
      cells: mergedCells,
    };
    return [...kept, merged];
  }
  if (op.kind === 'split_cell') {
    const target = byId.get(op.id ?? '');
    if (!target) return [...sheets];
    const rect = cellsRect(target.cells);
    const isX = op.direction === 'x';
    const midRow = Math.floor((rect.minRow + rect.maxRow) / 2);
    const midCol = Math.floor((rect.minCol + rect.maxCol) / 2);
    const firstCells: typeof target.cells = [];
    const secondCells: typeof target.cells = [];
    for (const c of target.cells) {
      const goSecond = isX ? c.col > midCol : c.row > midRow;
      (goSecond ? secondCells : firstCells).push(c);
    }
    const base = target.sheet_id.slice(0, 12);
    const taken = new Set(sheets.map((s) => s.sheet_id));
    let secondId = `${base}-2`;
    let n = 2;
    while (taken.has(secondId) && n < 98) {
      n += 1;
      secondId = `${base}-${n}`;
    }
    const kept = sheets.filter((s) => s.sheet_id !== target.sheet_id);
    return [
      ...kept,
      { sheet_id: target.sheet_id, disabled: false, cells: firstCells },
      { sheet_id: secondId.slice(0, 16), disabled: false, cells: secondCells },
    ];
  }
  if (op.kind === 'rename_sheet') {
    const target = byId.get(op.id ?? '');
    if (!target || !op.new_id) return [...sheets];
    const kept = sheets.filter((s) => s.sheet_id !== op.id);
    return [...kept, { ...target, sheet_id: op.new_id }];
  }
  // disable_cell
  const target = byId.get(op.id ?? '');
  if (!target) return [...sheets];
  return sheets.map((s) => (
    s.sheet_id === target.sheet_id ? { ...s, disabled: true } : s
  ));
}

/** 编辑后邻接（单元接触语义；与后端几何邻接同构 —— 正接触即为邻）。 */
export function editableNeighbors(
  sheets: ReadonlyArray<EditableSheet>,
): Map<string, AtlasGridSheet['neighbors']> {
  const cellOwner = new Map<string, string>();
  sheets.forEach((s) => {
    if (s.disabled) return;
    s.cells.forEach((c) => cellOwner.set(keyOf(c.row, c.col), s.sheet_id));
  });
  const out = new Map<string, AtlasGridSheet['neighbors']>();
  sheets.forEach((s) => {
    out.set(s.sheet_id, { n: null, s: null, e: null, w: null });
  });
  sheets.forEach((s) => {
    if (s.disabled) return;
    const mine = out.get(s.sheet_id)!;
    s.cells.forEach((c) => {
      const nId = cellOwner.get(keyOf(c.row - 1, c.col));
      const sId = cellOwner.get(keyOf(c.row + 1, c.col));
      const eId = cellOwner.get(keyOf(c.row, c.col + 1));
      const wId = cellOwner.get(keyOf(c.row, c.col - 1));
      if (nId && nId !== s.sheet_id) mine.n = mine.n ?? nId;
      if (sId && sId !== s.sheet_id) mine.s = mine.s ?? sId;
      if (eId && eId !== s.sheet_id) mine.e = mine.e ?? eId;
      if (wId && wId !== s.sheet_id) mine.w = mine.w ?? wId;
    });
  });
  return out;
}
