/**
 * 图集审批面板测试（ADR-0338 WP3）：动作按状态启闭（draft 只有提交、
 * review 可批/驳、approved 可发布）、时间线渲染、动作成功文案、
 * 无 jobId 不渲染。i18n 不 mock；client 模块 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  actAtlasApproval: vi.fn(),
  getAtlasApproval: vi.fn(),
}));

vi.mock('@/lib/api/atlas-jobs', () => ({
  actAtlasApproval: apiMock.actAtlasApproval,
  getAtlasApproval: apiMock.getAtlasApproval,
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-x', ownerToken: 'tok' }),
}));

import { AtlasApprovalPanel } from './atlas-approval-panel';

const APPROVAL_DRAFT = {
  job_id: 'job-1',
  approval_status: 'draft',
  events: [],
};
const APPROVAL_PUBLISHED = {
  job_id: 'job-1',
  approval_status: 'published',
  events: [
    { action: 'submit', actor: 'alice', from_status: 'draft', to_status: 'review', detail: '', created_at: '2026-12-12T00:00:00' },
    { action: 'approve', actor: 'bob', from_status: 'review', to_status: 'approved', detail: '', created_at: '2026-12-12T00:01:00' },
    { action: 'publish', actor: 'bob', from_status: 'approved', to_status: 'published', detail: 'qa_gates=8/8 passed', created_at: '2026-12-12T00:02:00' },
  ],
};

beforeEach(() => {
  apiMock.actAtlasApproval.mockReset();
  apiMock.getAtlasApproval.mockReset();
});

function renderPanel(jobId: string | null = 'job-1') {
  return render(<AtlasApprovalPanel jobId={jobId} />);
}

describe('AtlasApprovalPanel', () => {
  it('无 jobId 不渲染', () => {
    renderPanel(null);
    expect(screen.queryByTestId('atlas-approval-panel')).toBeNull();
  });

  it('draft 态：仅「提交评审」可用，其余禁用', () => {
    renderPanel();
    expect(screen.getByTestId('atlas-approval-submit')).toBeEnabled();
    expect(screen.getByTestId('atlas-approval-approve')).toBeDisabled();
    expect(screen.getByTestId('atlas-approval-reject')).toBeDisabled();
    expect(screen.getByTestId('atlas-approval-publish')).toBeDisabled();
  });

  it('加载后 published 态：全部动作禁用（终态），时间线可重放', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasApproval.mockResolvedValue({ success: true, approval: APPROVAL_PUBLISHED });
    renderPanel();
    await user.click(screen.getByTestId('atlas-approval-load'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-approval-status')).toHaveTextContent('已发布');
    });
    expect(screen.getByTestId('atlas-approval-timeline')).toHaveTextContent('批准');
    expect(screen.getByTestId('atlas-approval-timeline')).toHaveTextContent('qa_gates=8/8 passed');
    expect(screen.getByTestId('atlas-approval-submit')).toBeDisabled();
    expect(screen.getByTestId('atlas-approval-publish')).toBeDisabled();
  });

  it('review 态加载后可批准：动作携带成功文案', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasApproval.mockResolvedValue({
      success: true,
      approval: { ...APPROVAL_DRAFT, approval_status: 'review' },
    });
    apiMock.actAtlasApproval.mockResolvedValue({ success: true, approval: APPROVAL_PUBLISHED });
    renderPanel();
    await user.click(screen.getByTestId('atlas-approval-load'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-approval-approve')).toBeEnabled();
    });
    await user.click(screen.getByTestId('atlas-approval-approve'));
    await waitFor(() => {
      expect(apiMock.actAtlasApproval).toHaveBeenCalledWith('job-1', 'approve');
    });
    await waitFor(() => {
      expect(screen.getByTestId('atlas-approval-note')).toHaveTextContent('已批准');
    });
  });

  it('发布动作调用 publish 端点', async () => {
    const user = userEvent.setup();
    apiMock.getAtlasApproval.mockResolvedValue({
      success: true,
      approval: { ...APPROVAL_DRAFT, approval_status: 'approved' },
    });
    apiMock.actAtlasApproval.mockResolvedValue({ success: true, approval: APPROVAL_PUBLISHED });
    renderPanel();
    await user.click(screen.getByTestId('atlas-approval-load'));
    await user.click(screen.getByTestId('atlas-approval-publish'));
    await waitFor(() => {
      expect(apiMock.actAtlasApproval).toHaveBeenCalledWith('job-1', 'publish');
    });
    expect(screen.getByTestId('atlas-approval-note')).toHaveTextContent('已发布');
  });
});
