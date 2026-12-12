/**
 * QA 报告对比视图测试（ADR-0338 WP4）：diff 渲染（门结果表格 / 预检 /
 * 图幅集合行）/ peer 缺席时按钮禁用 / 导出 JSON（Blob 下载）/ 失败回退。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  diffAtlasQaReports: vi.fn(),
}));

vi.mock('@/lib/api/atlas-jobs', () => ({
  diffAtlasQaReports: apiMock.diffAtlasQaReports,
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-x', ownerToken: 'tok' }),
}));

import { QaReportDiffView } from './qa-report-diff-view';

const DIFF = {
  report_version_old: 'atlas_qa_report.v1',
  report_version_new: 'atlas_qa_report.v1',
  passed_old: true,
  passed_new: false,
  violations_added: ['atlas_page_missing'],
  violations_removed: [],
  gates_changed: [
    { field: 'ordering_ok', label: '页序一致性', value_old: true, value_new: false, applicable_old: true, applicable_new: true },
  ],
  preflight_ok_old: true,
  preflight_ok_new: false,
  preflight_unavailable_old: '',
  preflight_unavailable_new: '',
  preflight_status_changed: [
    { check_id: 'fonts_available', status_old: 'ok', status_new: 'failed' },
  ],
  pages_added: [{ page_id: 'D', page_number_new: 4 }],
  pages_removed: [{ page_id: 'C', page_number_old: 3 }],
  page_number_changed: [{ page_id: 'B', page_number_old: 2, page_number_new: 5 }],
};

beforeEach(() => {
  apiMock.diffAtlasQaReports.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('QaReportDiffView', () => {
  it('无 jobId 不渲染', () => {
    render(<QaReportDiffView jobId={null} />);
    expect(screen.queryByTestId('atlas-qa-diff')).toBeNull();
  });

  it('peer 缺席时对比按钮禁用；输入后可用', async () => {
    const user = userEvent.setup();
    render(<QaReportDiffView jobId="job-1" />);
    expect(screen.getByTestId('atlas-qa-diff-run')).toBeDisabled();
    await user.type(screen.getByLabelText('对照 job ID'), 'job-2');
    expect(screen.getByTestId('atlas-qa-diff-run')).toBeEnabled();
  });

  it('diff 渲染：门结果表格 + 预检 + 图幅集合行 + passed 行', async () => {
    const user = userEvent.setup();
    apiMock.diffAtlasQaReports.mockResolvedValue({ success: true, diff: DIFF });
    render(<QaReportDiffView jobId="job-1" />);
    await user.type(screen.getByLabelText('对照 job ID'), 'job-2');
    await user.click(screen.getByTestId('atlas-qa-diff-run'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-qa-diff-gates')).toBeInTheDocument();
    });
    expect(screen.getByTestId('atlas-qa-diff-gates')).toHaveTextContent('ordering_ok');
    expect(screen.getByTestId('atlas-qa-diff-preflight')).toHaveTextContent('fonts_available');
    expect(screen.getByTestId('atlas-qa-diff-pages')).toHaveTextContent('+1');
    expect(screen.getByTestId('atlas-qa-diff-passed')).toHaveTextContent('true');
    expect(screen.getByTestId('atlas-qa-diff-export')).toBeEnabled();
  });

  it('导出：生成 JSON Blob 下载（atlas-qa-report-diff-{job}.json）', async () => {
    const user = userEvent.setup();
    const clickSpy = vi.fn();
    const revokeSpy = vi.fn();
    const createObjectURLSpy = vi.fn(() => 'blob:mock');
    URL.createObjectURL = createObjectURLSpy as typeof URL.createObjectURL;
    URL.revokeObjectURL = revokeSpy as typeof URL.revokeObjectURL;
    const anchorSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(clickSpy);
    apiMock.diffAtlasQaReports.mockResolvedValue({ success: true, diff: DIFF });
    render(<QaReportDiffView jobId="job-1" />);
    await user.type(screen.getByLabelText('对照 job ID'), 'job-2');
    await user.click(screen.getByTestId('atlas-qa-diff-run'));
    await user.click(screen.getByTestId('atlas-qa-diff-export'));
    expect(createObjectURLSpy).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();
    expect(revokeSpy).toHaveBeenCalledWith('blob:mock');
    anchorSpy.mockRestore();
  });

  it('失败回退文案', async () => {
    const user = userEvent.setup();
    apiMock.diffAtlasQaReports.mockRejectedValue(new Error('boom'));
    render(<QaReportDiffView jobId="job-1" />);
    await user.type(screen.getByLabelText('对照 job ID'), 'job-2');
    await user.click(screen.getByTestId('atlas-qa-diff-run'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-qa-diff-status')).toHaveTextContent('boom');
    });
  });
});
