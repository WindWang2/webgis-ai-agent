/**
 * 网格分幅结果面板测试（GOAL-20261205-P3 WP3）。
 *
 * 覆盖：摘要行（rows×cols/图幅数/比例尺）、页码偏移（封面 +1；索引页按
 * page_count 余量推导）、四向邻接重建（行列封闭规则镜像）、无 grid 摘要
 * 时不渲染。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GridSheetsResult } from './grid-sheets-result';
import type { AtlasJobSubmitResponse } from '@/lib/api/atlas-jobs';

function response(overrides?: Partial<AtlasJobSubmitResponse>): AtlasJobSubmitResponse {
  return {
    success: true,
    job_id: 'job-grid-9',
    status: 'submitted',
    idempotent_reuse: true,
    message: '',
    plan: {
      page_count: 8, // 封面 + 索引 + 6 图幅
      cover: true,
      first_page_id: 'A-01',
      last_page_id: 'B-03',
      degradations: [],
    },
    poll_url: '/api/v1/tasks/jobs/job-grid-9',
    grid_summary: { rows: 2, cols: 3, sheet_count: 6, projection: '+proj=utm', scale: 25000 },
    ...overrides,
  };
}

describe('GridSheetsResult', () => {
  it('渲染摘要与逐幅页码（封面 + 索引页偏移）', () => {
    render(<GridSheetsResult response={response()} />);
    expect(screen.getByTestId('grid-result-summary')).toHaveTextContent('2 行 × 3 列');
    expect(screen.getByTestId('grid-result-summary')).toHaveTextContent('6 幅');
    expect(screen.getByTestId('grid-result-summary')).toHaveTextContent('1:25000');
    const rows = screen.getAllByTestId('grid-sheet-row');
    expect(rows).toHaveLength(6);
    // 封面(1) + 索引(1) → 成员页从第 3 页起
    expect(rows[0]).toHaveTextContent('第 3 页');
    expect(rows[5]).toHaveTextContent('第 8 页');
    expect(screen.getByTestId('grid-sheets-result')).toHaveTextContent('幂等复用');
  });

  it('邻接按行列封闭规则重建（西北角无 N/W；东南角无 S/E）', () => {
    render(<GridSheetsResult response={response()} />);
    const rows = screen.getAllByTestId('grid-sheet-row');
    // A-01（row 0, col 0）：南接 B-01、东接 A-02、无北/西
    expect(rows[0]).toHaveTextContent('S:B-01');
    expect(rows[0]).toHaveTextContent('E:A-02');
    expect(rows[0].textContent).not.toContain('N:');
    expect(rows[0].textContent).not.toContain('W:');
    // B-03（row 1, col 2）：北接 A-03、西接 B-02、无南/东
    expect(rows[5]).toHaveTextContent('N:A-03');
    expect(rows[5]).toHaveTextContent('W:B-02');
    expect(rows[5].textContent).not.toContain('S:');
    expect(rows[5].textContent).not.toContain('E:');
  });

  it('无 grid 摘要（非网格提交）不渲染', () => {
    const resp = response({ grid_summary: null });
    render(<GridSheetsResult response={resp} />);
    expect(screen.queryByTestId('grid-sheets-result')).not.toBeInTheDocument();
  });

  // ── ADR-0333：frame 级标注覆写 UI ──────────────────────────────────
  it('覆写编辑器：展开输入并回调（onOverrideChange）；缺回调时不渲染入口', async () => {
    const onChange = vi.fn();
    render(
      <GridSheetsResult
        response={response()}
        labelOverrides={{ 'A-01': { title: '锦江区' } }}
        onOverrideChange={onChange}
      />,
    );
    // 缺省折叠；有覆写的行徽章高亮（文本相同，取首行锚定）
    const toggle = screen.getByTestId('grid-override-toggle-A-01');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByLabelText('A-01 标题')).toBeNull();
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const titleInput = screen.getByLabelText('A-01 标题');
    expect(titleInput).toHaveValue('锦江区');
    await userEvent.type(screen.getByLabelText('A-01 副标题'), '修订版');
    expect(onChange).toHaveBeenCalledWith('A-01', 'subtitle', '修');
  });

  it('缺 onOverrideChange 回调时不渲染覆写入口（既有消费者零变化）', () => {
    render(<GridSheetsResult response={response()} />);
    expect(screen.queryByTestId('grid-override-toggle-A-01')).toBeNull();
  });
});
