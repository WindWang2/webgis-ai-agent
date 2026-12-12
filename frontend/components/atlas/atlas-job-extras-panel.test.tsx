/**
 * 图集 job v4 工具面板测试（ADR-0336 WP2/WP3/WP4）。
 *
 * 覆盖：详情拉取渲染交互索引图（有快照）/ 详情不可得 fail-open（仅导出与
 * 对比）/ QA 报告 JSON 导出成功与 409 typed 文案 / 计划对比成功渲染差异
 * 计数（identical 分支）与 typed 错误（自比 422 文案）。client 模块 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  getAtlasJob: vi.fn(),
  exportAtlasQaReport: vi.fn(),
  diffAtlasJobPlans: vi.fn(),
}));

vi.mock('@/lib/api/atlas-jobs', () => ({
  getAtlasJob: apiMock.getAtlasJob,
  exportAtlasQaReport: apiMock.exportAtlasQaReport,
  diffAtlasJobPlans: apiMock.diffAtlasJobPlans,
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-x', ownerToken: 'tok' }),
}));

import { AtlasJobExtrasPanel } from './atlas-job-extras-panel';

const INDEX_SOURCE = {
  mode: 'grid' as const,
  rows: 1,
  cols: 2,
  scale: 50000,
  sheets: [
    { sheet_id: 'A-01', row: 0, col: 0, bounds: [116, 39, 117, 40], disabled: false, page_number: 2 },
    { sheet_id: 'A-02', row: 0, col: 1, bounds: [117, 39, 118, 40], disabled: true, page_number: null },
  ],
};

const DETAIL = {
  job: { status: 'completed' },
  pages: [],
  artifacts: {},
  index_map_source: INDEX_SOURCE,
};

const DIFF_BODY = {
  success: true,
  diff: {
    sheets_added: ['S-3'],
    sheets_removed: ['S-2'],
    sheets_disabled_changed: [],
    label_override_changes: [{ sheet_id: 'S-1', changed_fields: ['title'] }],
    qa_diff: { passed_a: true, passed_b: false },
    summary: {
      counts_page_number_changed: 1,
      counts_overrides_changed: 1,
      qa_passed_same: false,
      sheet_set_source: 'index_map_source',
      identical: false,
    },
  },
};

beforeEach(() => {
  apiMock.getAtlasJob.mockReset();
  apiMock.exportAtlasQaReport.mockReset();
  apiMock.diffAtlasJobPlans.mockReset();
});

describe('AtlasJobExtrasPanel', () => {
  it('拉取详情渲染交互索引图（禁用格灰显）', async () => {
    apiMock.getAtlasJob.mockResolvedValue(DETAIL);
    render(<AtlasJobExtrasPanel jobId="job-1" />);
    await waitFor(() => {
      expect(apiMock.getAtlasJob).toHaveBeenCalledWith('job-1', { ownerToken: 'tok' });
    });
    expect(await screen.findByTestId('atlas-index-map-svg')).toBeInTheDocument();
    expect(screen.getByTestId('atlas-index-cell-A-02')).toHaveAttribute('data-disabled');
  });

  it('详情不可得 fail-open（面板保留导出与对比面）', async () => {
    apiMock.getAtlasJob.mockRejectedValue(new Error('network'));
    render(<AtlasJobExtrasPanel jobId="job-1" />);
    expect(await screen.findByTestId('atlas-qa-export')).toBeInTheDocument();
    expect(screen.queryByTestId('atlas-index-map-svg')).not.toBeInTheDocument();
  });

  it('QA 报告 JSON 导出成功回显完成文案', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasJob.mockResolvedValue(DETAIL);
    apiMock.exportAtlasQaReport.mockResolvedValue({
      success: true, job_id: 'job-1', fmt: 'json',
      filename: 'atlas_qa_report_1_1.json', url: '/api/v1/export/download/x',
      lineage_recorded: true,
    });
    render(<AtlasJobExtrasPanel jobId="job-1" />);
    await user.click(await screen.findByTestId('atlas-qa-export-json'));
    await waitFor(() => {
      expect(apiMock.exportAtlasQaReport).toHaveBeenCalledWith(
        'job-1', 'json', { ownerToken: 'tok' });
    });
    expect(await screen.findByTestId('atlas-extras-status')).toHaveTextContent('QA 报告已导出');
  });

  it('QA 报告未完成 409 → typed 文案', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasJob.mockResolvedValue(DETAIL);
    apiMock.exportAtlasQaReport.mockRejectedValue({
      body: { data: { code: 'ATLAS_JOB_NOT_COMPLETED' } },
    });
    render(<AtlasJobExtrasPanel jobId="job-1" />);
    await user.click(await screen.findByTestId('atlas-qa-export-pdf'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-extras-status')).toHaveTextContent('仅已完成任务可导出');
    });
  });

  it('计划对比成功渲染差异计数（QA 翻转行）', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasJob.mockResolvedValue(DETAIL);
    apiMock.diffAtlasJobPlans.mockResolvedValue(DIFF_BODY);
    render(<AtlasJobExtrasPanel jobId="job-1" />);
    const diffScope = within(screen.getByTestId('atlas-plan-diff'));
    await user.type(diffScope.getByRole('textbox'), 'job-0');
    await user.click(screen.getByTestId('atlas-plan-diff-run'));
    await waitFor(() => {
      expect(apiMock.diffAtlasJobPlans).toHaveBeenCalledWith('job-1', 'job-0');
    });
    const result = await screen.findByTestId('atlas-plan-diff-result');
    expect(result).toHaveTextContent('新增图幅：1');
    expect(result).toHaveTextContent('移除图幅：1');
    expect(result).toHaveTextContent('页码变化：1');
    expect(result).toHaveTextContent('QA 结果变化');
    expect(result).toHaveTextContent('计划快照');
  });

  it('identical 分支与自比 422 文案', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasJob.mockResolvedValue(DETAIL);
    apiMock.diffAtlasJobPlans.mockResolvedValue({
      success: true,
      diff: { summary: { identical: true } },
    });
    render(<AtlasJobExtrasPanel jobId="job-1" />);
    const diffScope2 = within(screen.getByTestId('atlas-plan-diff'));
    await user.type(diffScope2.getByRole('textbox'), 'job-1x');
    await user.click(screen.getByTestId('atlas-plan-diff-run'));
    expect(await screen.findByTestId('atlas-plan-diff-identical')).toHaveTextContent('完全一致');

    apiMock.diffAtlasJobPlans.mockRejectedValue({
      body: { data: { code: 'atlas_plan_diff_same_job' } },
    });
    await user.clear(diffScope2.getByRole('textbox'));
    await user.type(diffScope2.getByRole('textbox'), 'job-1');
    await user.click(screen.getByTestId('atlas-plan-diff-run'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-extras-status')).toHaveTextContent('不能与自身对比');
    });
  });
});
