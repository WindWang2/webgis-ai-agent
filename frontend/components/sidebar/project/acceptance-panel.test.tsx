/**
 * AcceptancePanel 组件测试（GOAL-20261128-03 WP5，vitest + testing-library）。
 *
 * UI 行为证据：分层四态渲染、过期提示、重检、空态/错误态。API client
 * 被替换为确定性返回值 —— 服务端真实证据链由
 * tests/unit/gis_harness/test_cartography_acceptance_endpoint.py 与
 * tests/cartography/test_acceptance_projection.py 覆盖。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { AcceptancePanel } from './acceptance-panel';

const api = vi.hoisted(() => ({ fetchAcceptance: vi.fn() }));
vi.mock('@/lib/api/cartography-acceptance', () => api);
vi.mock('@/lib/i18n/useT', () => ({
  useT: () => (key: string, params?: Record<string, unknown>) => {
    let out = key;
    for (const [k, v] of Object.entries(params ?? {})) {
      out = out.replace(`{{${k}}}`, String(v));
    }
    return out;
  },
}));
vi.mock('@/lib/workflow/recovery', () => ({
  isAbortError: (e: unknown) => Boolean(e && typeof e === 'object'
    && (e as { name?: string }).name === 'AbortError'),
  parseApiErrorDetail: () => 'network down',
}));

const INSPECTION = {
  report: {
    schema_version: 'cartography_acceptance.v1',
    session_id: 'sess-1',
    mapspec_revision: 3,
    mapspec_fingerprint: 'fp',
    frame_id: '',
    stale: false,
    summary: {
      total: 4, verified: 2, blocking: 1, degraded: 0, unknown: 1, stale: 1,
      report_stale: false,
    },
    generated_from: {},
    items: [
      {
        id: 'content:layer_visible:L1', check: 'content_layer_visible',
        layer: 'content', scope: { layer_id: 'L1' }, status: 'verified',
        evidence_class: 'structural', evidence: [], stale: false,
        repairability: 'none', severity: 'info', observed: 'observed visible',
      },
      {
        id: 'content:data_present:L2', check: 'content_data_present',
        layer: 'content', scope: { layer_id: 'L2' }, status: 'blocking',
        evidence_class: 'deterministic', evidence: [],
        reason_code: 'empty_layer_data', stale: false,
        repairability: 'none', severity: 'error',
        observed: 'inline FeatureCollection has zero features',
      },
      {
        id: 'layout:component:legend-1', check: 'layout_component_present',
        layer: 'layout', scope: { component_id: 'legend-1' },
        status: 'unknown', evidence_class: 'deterministic', evidence: [],
        stale: true, stale_reason: 'component_changed_since_evidence',
        repairability: 'proposal_required', severity: 'info',
      },
      {
        id: 'format:vector_svg:default', check: 'format_deliverable_vector_svg',
        layer: 'format', scope: { format: 'vector_svg' }, status: 'unknown',
        evidence_class: 'deterministic', evidence: [], stale: false,
        repairability: 'none', severity: 'info',
      },
    ],
  },
  format_support: [],
  work_id: 'rw-3-x',
  work_fingerprint: 'fp',
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe('AcceptancePanel', () => {
  it('无 sessionId 不渲染', () => {
    const { container } = render(<AcceptancePanel sessionId={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('分层四态渲染：内容阻塞项 + 图例 + 状态词表', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByText('title')).toBeInTheDocument();
    });
    expect(screen.getByText('L1')).toBeInTheDocument();
    expect(screen.getByText('L2')).toBeInTheDocument();
    expect(screen.getByText('status.blocking')).toBeInTheDocument();
    expect(screen.getByText('(empty_layer_data)')).toBeInTheDocument();
    // 跨格式条目显示格式词表（vector_svg ≠ browser_svg —— 互不冒充）。
    expect(screen.getByText('formats.vector_svg')).toBeInTheDocument();
    // 摘要 pass 计数。
    expect(screen.getByText('summary.passing')).toBeInTheDocument();
  });

  it('条目 stale 显示过期提示（title tooltip + 行内标记）', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    render(<AcceptancePanel sessionId="sess-1" />);
    const staleItem = await screen.findByTitle(
      'staleTooltip');
    expect(staleItem).toBeInTheDocument();
    expect(screen.getAllByText('stale').length).toBeGreaterThan(0);
  });

  it('报告整体 stale 时显示全局过期告示', async () => {
    api.fetchAcceptance.mockResolvedValue({
      ...INSPECTION,
      report: {
        ...INSPECTION.report,
        stale: true,
        stale_reason: 'apply_ack_identity_mismatch',
        summary: { ...INSPECTION.report.summary, report_stale: true },
      },
    });
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByText('summary.reportStale')).toBeInTheDocument();
    });
  });

  it('重检按钮重新拉取（重新检查语义）', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(api.fetchAcceptance).toHaveBeenCalledTimes(1);
    });
    fireEvent.click(screen.getByRole('button', { name: 'retry' }));
    await waitFor(() => {
      expect(api.fetchAcceptance).toHaveBeenCalledTimes(2);
    });
  });

  it('空 items → 空态文案', async () => {
    api.fetchAcceptance.mockResolvedValue({
      ...INSPECTION,
      report: { ...INSPECTION.report, items: [] },
    });
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByText('empty')).toBeInTheDocument();
    });
  });

  it('请求失败 → 错误态 + 重试入口', async () => {
    api.fetchAcceptance.mockRejectedValue(new Error('boom'));
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByText(
        (_, el) => el?.textContent === 'error: network down',
      )).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'retry' })).toBeInTheDocument();
  });
});
