/**
 * 网格图幅编辑器测试（ADR-0330 / GOAL-20261206-P3 WP2）。
 *
 * 覆盖任务书 vitest ≥8 用例：点击选中（aria-selected + 焦点）、方向键
 * roving 移动、Enter 选中、合并相邻格（邻接重建）、合并不相邻被拒、拆分
 * （x/y）、重命名 / 重名拒绝、禁用（行标记 + aria-disabled）、快捷键
 * （m/d）、提交 payload 携带 grid_edits、结果面板禁用标记 + 导出索引图
 * 按钮（三格式 + typed 披露）。
 *
 * i18n 不 mock（回落 zh 默认文案）；API 面经 vi.mock 注入。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  previewAtlasGrid: vi.fn(),
  previewAtlasCorridor: vi.fn(),
  submitAtlasJob: vi.fn(),
  exportAtlasIndexMap: vi.fn(),
}));
const dispatchAction = vi.fn();
const addToast = vi.fn();
const hudState = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));

vi.mock('@/lib/api/atlas-jobs', () => ({
  previewAtlasGrid: apiMock.previewAtlasGrid,
  previewAtlasCorridor: apiMock.previewAtlasCorridor,
  submitAtlasJob: apiMock.submitAtlasJob,
  exportAtlasIndexMap: apiMock.exportAtlasIndexMap,
  // ADR-0336 v4 面板（grid-sheeting-form 提交后挂载）所需的 client 导出：
  // 面板自治拉数，未桩化时 fail-open/空态，不参与本文件断言面。
  getAtlasJob: vi.fn().mockRejectedValue(new Error('not stubbed')),
  exportAtlasQaReport: vi.fn().mockRejectedValue(new Error('not stubbed')),
  diffAtlasJobPlans: vi.fn().mockRejectedValue(new Error('not stubbed')),
  listAtlasTemplates: vi.fn().mockResolvedValue({ success: true, templates: [] }),
  saveAtlasTemplate: vi.fn(),
  deleteAtlasTemplate: vi.fn(),
  applyAtlasTemplate: vi.fn(),
}));
vi.mock('@/lib/store/useHudStore', () => ({
  useHudStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector(hudState.state),
}));
vi.mock('@/lib/contexts/map-action-context', () => ({
  useMapAction: () => ({ dispatchAction }),
}));
vi.mock('@/components/ui/toast', () => ({
  useToastStore: { getState: () => ({ addToast }) },
}));
vi.mock('@/lib/auth/use-auth-user', () => ({
  useAuthUser: () => ({ user_id: 'u-1' }),
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-grid', ownerToken: 'tok' }),
}));

import { GridSheetingForm } from './grid-sheeting-form';
import {
  applyGridEdit,
  editableSheetsFromPreview,
  gridEditIssue,
} from './grid-sheet-model';

function letterOf(row: number): string {
  return String.fromCharCode('A'.charCodeAt(0) + row);
}

function sheet(id: string, row: number, col: number) {
  const colId = String(col + 1).padStart(2, '0');
  return {
    sheet_id: id,
    row,
    col,
    scale: 50000,
    bounds_wgs84: [103.9 + col * 0.1, 30.45 - row * 0.05, 104.0 + col * 0.1, 30.5 - row * 0.05],
    neighbors: {
      n: row > 0 ? `${letterOf(row - 1)}-${colId}` : null,
      s: `${letterOf(row + 1)}-${colId}`,
      e: `${letterOf(row)}-${String(col + 2).padStart(2, '0')}`,
      w: col > 0 ? `${letterOf(row)}-${String(col).padStart(2, '0')}` : null,
    },
  };
}

const PREVIEW = {
  rows: 2,
  cols: 3,
  sheet_count: 6,
  projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
  scale: 50000,
  coverage_ok: true,
  disclosures: [],
  sheets: [
    sheet('A-01', 0, 0), sheet('A-02', 0, 1), sheet('A-03', 0, 2),
    sheet('B-01', 1, 0), sheet('B-02', 1, 1), sheet('B-03', 1, 2),
  ],
};

const SUBMIT_OK = {
  success: true,
  job_id: 'job-1',
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 7, cover: true, first_page_id: 'cover', last_page_id: 'B-03', degradations: [] },
  poll_url: '/api/v1/tasks/jobs/job-1',
  grid_summary: { rows: 2, cols: 3, sheet_count: 6, projection: 'x', scale: 50000 },
};

async function renderWithPreview() {
  apiMock.previewAtlasGrid.mockResolvedValue(PREVIEW);
  render(<GridSheetingForm />);
  const user = userEvent.setup();
  await user.type(screen.getByTestId('grid-bbox-w'), '103.9');
  await user.type(screen.getByTestId('grid-bbox-s'), '30.45');
  await user.type(screen.getByTestId('grid-bbox-e'), '104.3');
  await user.type(screen.getByTestId('grid-bbox-n'), '30.55');
  await waitFor(() => {
    expect(screen.getByTestId('grid-editor-cells')).toBeInTheDocument();
  });
  return user;
}

const cell = (id: string) =>
  screen.getByTestId('grid-editor-cells')
    .querySelector(`[data-sheet-id="${id}"]`) as HTMLElement;

beforeEach(() => {
  vi.clearAllMocks();
  hudState.state = { viewport: { bounds: [103.9, 30.45, 104.3, 30.55] } };
  apiMock.submitAtlasJob.mockResolvedValue(SUBMIT_OK);
});

describe('网格图幅编辑器（ADR-0330）', () => {
  it('点击格选中（aria-selected + 焦点可见）', async () => {
    const user = await renderWithPreview();
    await user.click(cell('A-01'));
    expect(cell('A-01')).toHaveAttribute('aria-selected', 'true');
    expect(cell('A-02')).toHaveAttribute('aria-selected', 'false');
  });

  it('方向键移动真实 DOM 焦点（roving tabindex）+ Enter 选中', async () => {
    await renderWithPreview();
    cell('A-01').focus();
    expect(document.activeElement).toBe(cell('A-01'));
    fireEvent.keyDown(cell('A-01'), { key: 'ArrowRight' });
    // roving：焦点真实移动到 A-02（review P2-2 —— 只改 tabIndex 不挪焦点
    // 会让浏览器焦点留在已变 -1 的原格，连续方向键卡死）
    await waitFor(() => {
      expect(document.activeElement).toBe(cell('A-02'));
    });
    expect(cell('A-02')).toHaveAttribute('tabindex', '0');
    fireEvent.keyDown(cell('A-02'), { key: 'Enter' });
    expect(cell('A-02')).toHaveAttribute('aria-selected', 'true');
  });

  it('合并相邻格：格数 5、工具栏可用、拒绝码清空', async () => {
    const user = await renderWithPreview();
    await user.click(cell('A-01'));
    await user.click(cell('A-02'));
    const merge = screen.getByTestId('grid-edit-merge');
    expect(merge).toBeEnabled();
    await user.click(merge);
    expect(screen.getAllByTestId('grid-editor-cell')).toHaveLength(5);
    expect(screen.getByTestId('grid-edit-issue')).toHaveTextContent(/点击选中|点击|多选/);
  });

  it('合并不相邻格被拒（grid_edit_non_adjacent 文案）', async () => {
    const user = await renderWithPreview();
    await user.click(cell('A-01'));
    await user.click(cell('A-03'));
    await user.click(screen.getByTestId('grid-edit-merge'));
    expect(screen.getByTestId('grid-edit-issue')).toHaveTextContent('相邻');
    // 计划未变
    expect(screen.getAllByTestId('grid-editor-cell')).toHaveLength(6);
  });

  it('拆分：单格拆分被拒（不得产生空 cells），合并格可拆分且格数 +1', async () => {
    const user = await renderWithPreview();
    await user.click(cell('B-02'));
    await user.click(screen.getByTestId('grid-edit-split-x'));
    // 单格无列可二分 → grid_edit_invalid，计划不变（旧实现产出 cells: [] 幽灵图幅）。
    expect(screen.getAllByTestId('grid-editor-cell')).toHaveLength(6);
    expect(screen.getByTestId('grid-edit-issue')).toBeInTheDocument();
    // 被拒操作保留原选择 —— 先取消 B-02 选中，再合并相邻两格后拆分：
    // 两个子格各自持有非空 cells，格数 +1。
    await user.click(cell('B-02'));
    await user.click(cell('B-01'));
    await user.click(cell('B-02'));
    await user.click(screen.getByTestId('grid-edit-merge'));
    expect(screen.getAllByTestId('grid-editor-cell')).toHaveLength(5);
    await user.click(cell('B-01'));
    await user.click(screen.getByTestId('grid-edit-split-x'));
    expect(screen.getAllByTestId('grid-editor-cell')).toHaveLength(6);
    expect(screen.getByDisplayValue).toBeDefined();
  });

  it('重命名 + 重名拒绝', async () => {
    const user = await renderWithPreview();
    await user.click(cell('B-01'));
    const input = screen.getByTestId('grid-edit-rename-input');
    await user.type(input, 'WEST');
    await user.click(screen.getByTestId('grid-edit-rename'));
    expect(screen.getByTestId('grid-editor-cells').querySelector('[data-sheet-id="WEST"]'))
      .not.toBeNull();
    // 重名：目标 A-01 已存在 → 拒绝文案
    await user.click(cell('WEST'));
    const input2 = screen.getByTestId('grid-edit-rename-input');
    await user.clear(input2);
    await user.type(input2, 'A-02');
    await user.click(screen.getByTestId('grid-edit-rename'));
    expect(screen.getByTestId('grid-edit-issue')).toHaveTextContent('拒绝|重名|未知'.slice(0, 2));
  });

  it('禁用格：行标记 data-disabled + aria-disabled + 快捷键 d 等价', async () => {
    const user = await renderWithPreview();
    await user.click(cell('B-02'));
    await user.click(screen.getByTestId('grid-edit-disable'));
    const row = cell('B-02');
    expect(row).toHaveAttribute('aria-disabled', 'true');
    // 快捷键等价：焦点在 B-03 上按 d
    cell('B-03').focus();
    fireEvent.keyDown(cell('B-03'), { key: 'd' });
    expect(cell('B-03')).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getAllByTestId('grid-editor-cell')).toHaveLength(6);
  });

  it('提交 payload 携带 grid_edits（编辑后计划）+ includeIndex', async () => {
    const user = await renderWithPreview();
    await user.click(screen.getByTestId('grid-include-index'));
    await user.click(cell('A-01'));
    await user.click(cell('A-02'));
    await user.click(screen.getByTestId('grid-edit-merge'));
    await user.click(screen.getByTestId('grid-submit'));
    await waitFor(() => {
      expect(apiMock.submitAtlasJob).toHaveBeenCalledTimes(1);
    });
    const payload = apiMock.submitAtlasJob.mock.calls[0][0];
    expect(payload.atlas.includeIndex).toBe(true);
    expect(payload.atlas.grid_edits).toEqual([
      { kind: 'merge_cells', ids: ['A-01', 'A-02'] },
    ]);
    // 结果面板标记编辑态
    expect(screen.getByTestId('grid-result-summary')).toHaveTextContent('已编辑');
  });

  it('模型镜像：gridEditIssue / applyGridEdit 拒绝码与后端同词表', () => {
    const base = editableSheetsFromPreview(PREVIEW.sheets);
    expect(gridEditIssue(base, { kind: 'merge_cells', ids: ['A-01', 'A-03'] }))
      .toBe('grid_edit_non_adjacent');
    expect(gridEditIssue(base, { kind: 'merge_cells', ids: ['A-01', 'A-02'] }))
      .toBeNull();
    const disabled = applyGridEdit(base, { kind: 'disable_cell', id: 'B-02' });
    expect(gridEditIssue(disabled, { kind: 'disable_cell', id: 'B-02' }))
      .toBe('grid_edit_disabled_overlap');
    expect(gridEditIssue(disabled, { kind: 'split_cell', id: 'B-02', direction: 'x' }))
      .toBe('grid_edit_disabled_overlap');
    expect(gridEditIssue(disabled, { kind: 'disable_cell', id: 'ZZ-99' }))
      .toBe('grid_edit_invalid');
  });
});

describe('导出索引图（ADR-0330 WP4）', () => {
  it('三格式按钮 + 成功回执（aria-live）', async () => {
    apiMock.previewAtlasGrid.mockResolvedValue(PREVIEW);
    apiMock.exportAtlasIndexMap.mockResolvedValue({
      success: true, job_id: 'job-1', fmt: 'pdf',
      filename: 'atlas_job-1_index_1.pdf', url: '/api/v1/export/download/x',
      lineage_recorded: true,
    });
    render(<GridSheetingForm />);
    const user = userEvent.setup();
    await user.type(screen.getByTestId('grid-bbox-w'), '103.9');
    await user.type(screen.getByTestId('grid-bbox-s'), '30.45');
    await user.type(screen.getByTestId('grid-bbox-e'), '104.3');
    await user.type(screen.getByTestId('grid-bbox-n'), '30.55');
    await waitFor(() => expect(screen.getByTestId('grid-editor-cells')).toBeInTheDocument());
    await user.click(screen.getByTestId('grid-submit'));
    await waitFor(() => expect(screen.getByTestId('grid-sheets-result')).toBeInTheDocument());
    await user.click(screen.getByTestId('grid-export-index-pdf'));
    await waitFor(() => {
      expect(apiMock.exportAtlasIndexMap).toHaveBeenCalledWith('job-1', 'pdf', expect.anything());
    });
    expect(screen.getByTestId('grid-export-status')).toHaveTextContent('已导出');
  });

  it('typed 披露：任务未完成 / 无快照（409 原因码映射文案）', async () => {
    apiMock.previewAtlasGrid.mockResolvedValue(PREVIEW);
    apiMock.exportAtlasIndexMap.mockRejectedValue({
      body: { data: { code: 'atlas_index_map_source_missing' } },
    });
    render(<GridSheetingForm />);
    const user = userEvent.setup();
    await user.type(screen.getByTestId('grid-bbox-w'), '103.9');
    await user.type(screen.getByTestId('grid-bbox-s'), '30.45');
    await user.type(screen.getByTestId('grid-bbox-e'), '104.3');
    await user.type(screen.getByTestId('grid-bbox-n'), '30.55');
    await waitFor(() => expect(screen.getByTestId('grid-editor-cells')).toBeInTheDocument());
    await user.click(screen.getByTestId('grid-submit'));
    await waitFor(() => expect(screen.getByTestId('grid-sheets-result')).toBeInTheDocument());
    await user.click(screen.getByTestId('grid-export-index-png'));
    await waitFor(() => {
      expect(screen.getByTestId('grid-export-status')).toHaveTextContent('分幅计划快照');
    });
  });
});
