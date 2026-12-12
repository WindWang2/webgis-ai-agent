/**
 * 年鉴工作台组件测试（ADR-0340 WP7/WP9）。
 *
 * 覆盖：目录搜索与选中、查询表 + 空过滤 typed 错误透传、迷你 SVG 条形
 * 图（有界 12 + aria）、批量提交（payload 形状 + 计数）、QA 报告披露码
 * （failure/warning 分色）、审批四动作按状态启闭、发布/回滚按钮、无指标
 * 禁用。i18n 不 mock（zh catalog 裸渲染）；client 模块 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  getYearbookIndicators: vi.fn(),
  queryYearbook: vi.fn(),
  searchYearbookRegions: vi.fn(),
  submitYearbookBatch: vi.fn(),
  getYearbookBatch: vi.fn(),
  publishYearbookBatch: vi.fn(),
  getYearbookPublication: vi.fn(),
  rollbackYearbookPublication: vi.fn(),
  actAtlasApproval: vi.fn(),
  getAtlasApproval: vi.fn(),
}));

vi.mock('@/lib/api/yearbook', () => apiMock);
vi.mock('@/lib/api/atlas-jobs', () => ({
  actAtlasApproval: apiMock.actAtlasApproval,
  getAtlasApproval: apiMock.getAtlasApproval,
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-x', ownerToken: 'tok' }),
}));

import { YearbookWorkbench } from './yearbook-workbench';
import { YearbookMiniChart } from './yearbook-mini-chart';
import { YearbookBatchPanel } from './yearbook-batch-panel';

const CATALOG = {
  available: true,
  datasets: [
    {
      dataset: 'township',
      label: '乡镇卷',
      years: [2014, 2025],
      indicators: [{ name: '常住人口(人)', unit: '人', dataset: 'township' }],
    },
    {
      dataset: 'county_panel',
      label: '县域面板',
      years: [2000, 2024],
      indicators: [
        { name: '地区生产总值(亿元)', unit: '', dataset: 'county_panel' },
      ],
    },
  ],
  total: 2,
  q: '',
  note: '',
  error: '',
  correction_hint: '',
};

const QUERY_OK = {
  dataset: 'county_panel',
  count: 2,
  rows: [
    { adcode: '510101', county: '区甲', indicators: { '地区生产总值(亿元)': 120.5 } },
    { adcode: '510102', county: '区乙', indicators: { '地区生产总值(亿元)': 30.3 } },
  ],
  truncated: false,
  note: '',
};

const BATCH_DONE = {
  job: {
    job_id: '42', status: 'completed', task_type: 'yearbook_batch',
    display_name: '年鉴批量出图', progress: 100,
    created_at: '2026-12-12T00:00:00', completed_at: '2026-12-12T00:00:10',
  },
  result: {
    status: 'completed', template: 'share',
    maps: [
      {
        map_id: 'map-000', region: '成都市', indicator: '地区生产总值(亿元)',
        template: 'share', status: 'ok',
        artifact: 'yearbook-42-map-000.svg',
        download_url: '/api/v1/export/download/yearbook-42-map-000.svg',
        qa: { map_id: 'map-000', template: 'share', passed: true, issues: [] },
      },
      {
        map_id: 'map-001', region: '成都市', indicator: '常住人口(人)',
        template: 'share', status: 'ok',
        artifact: 'yearbook-42-map-001.svg',
        qa: {
          map_id: 'map-001', template: 'share', passed: false,
          issues: [
            { code: 'choropleth_zero_variance', severity: 'failure', detail: '全部值相等', map_id: 'map-001' },
            { code: 'choropleth_outlier_dominant', severity: 'warning', detail: 'max ≥ 10×median', map_id: 'map-001' },
          ],
        },
      },
    ],
    qa: { passed: true },
    yearbook_qa: {
      report_version: 'yearbook_qa_report.v1', passed: false,
      maps: [],
      summary: { total_maps: 2, passed_maps: 1, failure_issues: 1, warning_issues: 1 },
    },
    index: { artifact: 'yearbook-42-index.json', download_url: '/api/v1/export/download/yearbook-42-index.json', written: true },
  },
  approval: { approval_status: 'approved', events: [] },
  publications: [],
  poll_url: '/api/v1/tasks/jobs/42',
  cancel_url: '/api/v1/tasks/jobs/42/cancel',
};

const SUBMIT_OK = {
  success: true, job_id: '42', status: 'analysis_task_started',
  idempotent_reuse: false,
  plan: { map_count: 2, template: 'share', regions: 2, indicators: 1, year: 2020, region_level: 'city' },
  message: '', poll_url: '/api/v1/yearbook/batch/42',
};

beforeEach(() => {
  Object.values(apiMock).forEach((fn) => fn.mockReset());
  apiMock.getYearbookBatch.mockResolvedValue(BATCH_DONE);
  apiMock.submitYearbookBatch.mockResolvedValue(SUBMIT_OK);
});

describe('YearbookWorkbench', () => {
  it('目录搜索 → 指标选中 → 查询/出图共享选中态', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue(CATALOG);
    apiMock.queryYearbook.mockResolvedValue(QUERY_OK);
    const user = userEvent.setup();
    render(<YearbookWorkbench />);
    await user.click(screen.getByTestId('yearbook-catalog-search'));
    await waitFor(() => expect(apiMock.getYearbookIndicators).toHaveBeenCalledWith(''));
    const indicatorButton = screen.getAllByTestId('yearbook-indicator-county_panel')[0];
    await user.click(indicatorButton);
    expect(indicatorButton).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByTestId('yearbook-query-run'));
    await waitFor(() => expect(apiMock.queryYearbook).toHaveBeenCalled());
    expect(screen.getByTestId('yearbook-query-table')).toBeInTheDocument();
    expect(screen.getByTestId('yearbook-query-count')).toHaveTextContent('2 行');
  });

  it('查询 typed 400 错误如实透传（空过滤不放行）', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue(CATALOG);
    const err = Object.assign(new Error('bad'), {
      body: { detail: { code: 'yearbook_query_filter_required', message: 'region、name、year 至少提供一个' } },
    });
    apiMock.queryYearbook.mockRejectedValue(err);
    const user = userEvent.setup();
    render(<YearbookWorkbench />);
    await waitFor(() => {
      expect(screen.getAllByTestId('yearbook-indicator-county_panel')[0]).toBeInTheDocument();
    });
    await user.click(screen.getAllByTestId('yearbook-indicator-county_panel')[0]);
    await user.click(screen.getByTestId('yearbook-query-run'));
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/至少提供一个/);
    });
  });

  it('批量出图完成 → QA 报告披露码逐条呈现（failure/warning）', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue(CATALOG);
    const user = userEvent.setup();
    render(<YearbookWorkbench />);
    await waitFor(() => {
      expect(screen.getAllByTestId('yearbook-indicator-county_panel')[0]).toBeInTheDocument();
    });
    await user.click(screen.getAllByTestId('yearbook-indicator-county_panel')[0]);
    await user.click(screen.getByTestId('yearbook-template-share'));
    expect(screen.getByTestId('yearbook-template-share')).toHaveAttribute('aria-checked', 'true');
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    await waitFor(() => {
      expect(apiMock.submitYearbookBatch).toHaveBeenCalledWith(expect.objectContaining({
        regions: ['成都市'],
        indicators: ['地区生产总值(亿元)'],
        template: 'share',
        year: 2020,
        region_level: 'city',
      }));
    });
    await waitFor(() => {
      expect(screen.getByTestId('yearbook-qa-report')).toBeInTheDocument();
    });
    expect(screen.getByTestId('yearbook-qa-code-choropleth_zero_variance')).toBeInTheDocument();
    expect(screen.getByTestId('yearbook-qa-code-choropleth_outlier_dominant')).toBeInTheDocument();
    expect(screen.getByTestId('yearbook-qa-passed')).toHaveTextContent('未通过');
    expect(screen.getByTestId('yearbook-approval-status')).toHaveTextContent('已批准');
  });

  it('审批动作按状态启闭 + 发布/回滚（ADR-0338 流复用）', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue(CATALOG);
    // 有状态 mock：审批态与版本族随动作推进（与后端状态机同语义）。
    let approvalNow = 'approved';
    let pubsNow: Array<Record<string, unknown>> = [];
    apiMock.getYearbookBatch.mockImplementation(async () => ({
      ...BATCH_DONE,
      approval: { approval_status: approvalNow, events: [] },
      publications: pubsNow,
    }));
    apiMock.actAtlasApproval.mockImplementation(async (_jobId: string, action: string) => {
      if (action === 'publish') approvalNow = 'published';
      return { approval: { job_id: '42', approval_status: approvalNow, events: [] } };
    });
    apiMock.publishYearbookBatch.mockImplementation(async () => {
      pubsNow = [{ id: 'pub-1', version: 1, is_current: true, title: '', status: 'published', rollback_of: null, published_at: '' }];
      return { publication: { id: 'pub-1', version: 1, is_current: true, rollback_of: null } };
    });
    apiMock.rollbackYearbookPublication.mockImplementation(async () => {
      pubsNow = [{ id: 'pub-1', version: 1, is_current: false, title: '', status: 'published', rollback_of: null, published_at: '' },
                 { id: 'pub-3', version: 3, is_current: true, title: '', status: 'published', rollback_of: 'pub-1', published_at: '' }];
      return { publication: { id: 'pub-3', version: 3, is_current: true, rollback_of: 'pub-1' } };
    });
    const user = userEvent.setup();
    render(<YearbookWorkbench />);
    await waitFor(() => {
      expect(screen.getAllByTestId('yearbook-indicator-county_panel')[0]).toBeInTheDocument();
    });
    await user.click(screen.getAllByTestId('yearbook-indicator-county_panel')[0]);
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    // approved 态：submit/approve 禁用，approval-publish 可用。
    await waitFor(() => expect(screen.getByTestId('yearbook-approval-publish')).toBeEnabled());
    expect(screen.getByTestId('yearbook-approval-submit')).toBeDisabled();
    expect(screen.getByTestId('yearbook-approval-approve')).toBeDisabled();
    await user.click(screen.getByTestId('yearbook-approval-publish'));
    await waitFor(() => expect(apiMock.actAtlasApproval).toHaveBeenCalledWith('42', 'publish'));
    // 审批 published 后：面板发布按钮启用 → 发布 v1 → 回滚按钮在席。
    await waitFor(() => expect(screen.getByTestId('yearbook-publish')).toBeEnabled());
    await user.click(screen.getByTestId('yearbook-publish'));
    await waitFor(() => {
      expect(apiMock.publishYearbookBatch).toHaveBeenCalledWith('42', {});
    });
    await waitFor(() => {
      expect(screen.getByTestId('yearbook-rollback-1')).toBeEnabled();
    });
    await user.click(screen.getByTestId('yearbook-rollback-1'));
    await waitFor(() => {
      expect(apiMock.rollbackYearbookPublication).toHaveBeenCalledWith('pub-1', {});
    });
    expect(screen.getByTestId('yearbook-publications')).toHaveTextContent('v3');
  });

  it('无选中指标 → 出图禁用', () => {
    apiMock.getYearbookIndicators.mockResolvedValue(CATALOG);
    render(<YearbookWorkbench />);
    expect(screen.getByTestId('yearbook-batch-submit')).toBeDisabled();
  });
});

describe('YearbookMiniChart', () => {
  it('值降序 + 有界 12 条 + aria 摘要', () => {
    const points = Array.from({ length: 15 }, (_, i) => ({ name: `区${i}`, value: 15 - i }));
    render(<YearbookMiniChart points={points} title="指标" />);
    const svg = screen.getByTestId('yearbook-mini-chart');
    expect(svg).toHaveAttribute('role', 'img');
    expect(svg.querySelectorAll('rect')).toHaveLength(12);
    expect(svg.getAttribute('aria-label')).toContain('区0 15');
  });

  it('空/非法数值不渲染', () => {
    const { container } = render(
      <YearbookMiniChart points={[{ name: 'x', value: Number.NaN }]} title="t" />);
    expect(container.querySelector('svg')).toBeNull();
  });
});

describe('YearbookBatchPanel（裸渲染）', () => {
  it('无指标时出图禁用且模板三选一切换', async () => {
    const user = userEvent.setup();
    render(<YearbookBatchPanel indicator={null} />);
    expect(screen.getByTestId('yearbook-batch-submit')).toBeDisabled();
    await user.click(screen.getByTestId('yearbook-template-ranked'));
    expect(screen.getByTestId('yearbook-template-ranked')).toHaveAttribute('aria-checked', 'true');
  });

  it('出图失败 job → 状态行如实呈现（不假成功）', async () => {
    apiMock.getYearbookBatch.mockResolvedValue({
      ...BATCH_DONE,
      job: { ...BATCH_DONE.job, status: 'failed' },
      result: {
        ...BATCH_DONE.result!,
        maps: [{
          map_id: 'map-000', region: '成都市', indicator: '地区生产总值(亿元)',
          template: 'share', status: 'failed', artifact: null,
          error_code: 'yearbook_query_failed', error_detail: '年鉴库未生成',
        }],
        yearbook_qa: { ...BATCH_DONE.result!.yearbook_qa, passed: false },
      },
    });
    const user = userEvent.setup();
    render(<YearbookBatchPanel indicator="地区生产总值(亿元)" />);
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('yearbook-batch-status')).toHaveTextContent('失败');
    });
    expect(screen.getByTestId('yearbook-qa-report')).toHaveTextContent('yearbook_query_failed');
  });

  it('draft 态审批：只有提交可用；无审批事件时间线为空', async () => {
    apiMock.getYearbookBatch.mockResolvedValue({
      ...BATCH_DONE,
      approval: { approval_status: 'draft', events: [] },
    });
    const user = userEvent.setup();
    render(<YearbookBatchPanel indicator="地区生产总值(亿元)" />);
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    await waitFor(() => expect(screen.getByTestId('yearbook-approval')).toBeInTheDocument());
    expect(screen.getByTestId('yearbook-approval-submit')).toBeEnabled();
    expect(screen.getByTestId('yearbook-approval-approve')).toBeDisabled();
    expect(screen.getByTestId('yearbook-approval-publish')).toBeDisabled();
    expect(screen.getByTestId('yearbook-publish')).toBeDisabled();
    expect(screen.queryByTestId('yearbook-approval-timeline')).toBeNull();
  });

  it('审批加载 + 提交评审成功文案 + 事件时间线', async () => {
    apiMock.getYearbookBatch.mockResolvedValue({
      ...BATCH_DONE,
      approval: { approval_status: 'draft', events: [] },
    });
    apiMock.getAtlasApproval.mockResolvedValue({
      approval: {
        job_id: '42', approval_status: 'review',
        events: [{ action: 'submit', actor: 'u1', from_status: 'draft', to_status: 'review', detail: '', created_at: '2026-12-12T00:00:00' }],
      },
    });
    apiMock.actAtlasApproval.mockResolvedValue({
      approval: {
        job_id: '42', approval_status: 'review',
        events: [{ action: 'submit', actor: 'u1', from_status: 'draft', to_status: 'review', detail: '', created_at: '2026-12-12T00:00:00' }],
      },
    });
    const user = userEvent.setup();
    render(<YearbookBatchPanel indicator="地区生产总值(亿元)" />);
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    await waitFor(() => expect(screen.getByTestId('yearbook-approval-load')).toBeEnabled());
    await user.click(screen.getByTestId('yearbook-approval-load'));
    await waitFor(() => expect(screen.getByTestId('yearbook-approval-status')).toHaveTextContent('评审中'));
    await user.click(screen.getByTestId('yearbook-approval-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('yearbook-approval-timeline')).toHaveTextContent('draft→review');
    });
  });

  it('发布被拒（质量门）错误如实透传', async () => {
    apiMock.getYearbookBatch.mockResolvedValue({
      ...BATCH_DONE,
      approval: { approval_status: 'published', events: [] },
      publications: [{ id: 'pub-0', version: 1, is_current: true, title: '', status: 'published', rollback_of: null, published_at: '' }],
    });
    apiMock.publishYearbookBatch.mockRejectedValue(Object.assign(new Error('x'), {
      body: { detail: { code: 'yearbook_publish_qa_failed', message: '发布门禁未全通过' } },
    }));
    const user = userEvent.setup();
    render(<YearbookBatchPanel indicator="地区生产总值(亿元)" />);
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    await waitFor(() => expect(screen.getByTestId('yearbook-publish')).toBeEnabled());
    await user.click(screen.getByTestId('yearbook-publish'));
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/发布门禁未全通过/);
    });
  });

  it('回滚无上一版本 → 409 typed 拒绝透传', async () => {
    apiMock.getYearbookBatch.mockResolvedValue({
      ...BATCH_DONE,
      approval: { approval_status: 'published', events: [] },
      publications: [{ id: 'pub-1', version: 1, is_current: true, title: '', status: 'published', rollback_of: null, published_at: '' }],
    });
    apiMock.rollbackYearbookPublication.mockRejectedValue(Object.assign(new Error('x'), {
      body: { detail: { code: 'yearbook_rollback_no_previous', message: '首版不可回滚' } },
    }));
    const user = userEvent.setup();
    render(<YearbookBatchPanel indicator="地区生产总值(亿元)" />);
    await user.click(screen.getByTestId('yearbook-batch-submit'));
    await waitFor(() => expect(screen.getByTestId('yearbook-rollback-1')).toBeEnabled());
    await user.click(screen.getByTestId('yearbook-rollback-1'));
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/首版不可回滚/);
    });
  });
});
