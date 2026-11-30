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

const api = vi.hoisted(() => ({
  fetchAcceptance: vi.fn(),
  planRemediation: vi.fn(),
  previewRemediation: vi.fn(),
  applyRemediation: vi.fn(),
  rejectRemediation: vi.fn(),
}));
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

/* ══ GOAL-20261129-04 WP5：修复事务操作区（两步批准门 + 预览 + 回执）══ */

const PLAN = {
  schema_version: 'cartography_remediation.v1',
  plan_id: 'remed-abc-3',
  session_id: 'sess-1',
  base_revision: 3,
  report_stale: false,
  plan_fingerprint: 'remed-sha256:x',
  candidates: [
    {
      candidate_id: 'cand:layout:required_component:legend',
      finding_id: 'layout:required_component:legend',
      finding_check: 'layout_required_component_present',
      finding_status: 'blocking',
      severity: 'error',
      kind: 'component_upsert',
      capability_ref: 'mutation:patch_component',
      executable: true,
      requires_user: true,
      evidence: { grade: 'deterministic', stale: false },
      scope: { component_id: 'legend' },
      params: { component_type: 'legend' },
      impact: '新增图例组件',
      risk: '版面变化用户可见',
      expected_invariant: '既有组件零修改',
      rationale: 'legend_spec 在场而无启用图例 —— 组件 upsert 通道。',
      previously_rejected: true,
      rejected_by_plan_id: 'remed-old-2',
    },
    {
      candidate_id: 'cand:format:vector_pdf:default',
      finding_id: 'format:vector_pdf:default',
      finding_check: 'format_deliverable_vector_pdf',
      finding_status: 'degraded',
      severity: 'warning',
      kind: 'export_then_verify',
      capability_ref: 'export:webgis_map_export+acceptance:verify_artifact_bytes',
      executable: true,
      requires_user: false,
      evidence: { grade: 'structural', stale: false },
      scope: { format: 'vector_pdf' },
      params: { format: 'vector_pdf' },
      impact: '导出并复测',
      risk: '低',
      expected_invariant: 'MapSpec 零修改',
      rationale: '回执在场但产物未实测。',
    },
  ],
  skipped: [],
  summary: { finding_total: 4, candidate_total: 2, executable: 2, requires_user: 1, skipped: 0, omitted: 0 },
};

describe('AcceptancePanel remediation section', () => {
  it('渲染操作区提示（无计划时）', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByTestId('remediation-section')).toBeInTheDocument();
    });
    expect(screen.getByText('remediation.hint')).toBeInTheDocument();
  });

  it('计划候选渲染：requires_user 徽标 + 曾被否决标记', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    api.planRemediation.mockResolvedValue(PLAN);
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByTestId('remediation-section')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'remediation.plan' }));
    await waitFor(() => {
      expect(screen.getByText('remediation.kind.component_upsert')).toBeInTheDocument();
    });
    expect(screen.getByText('remediation.requiresUser')).toBeInTheDocument();
    expect(screen.getByText('remediation.previouslyRejected')).toBeInTheDocument();
    // 未武装前无一键确认按钮（两步批准门）。
    expect(
      screen.queryByTestId('remediation-confirm:cand:layout:required_component:legend'),
    ).not.toBeInTheDocument();
  });

  it('requires_user 两步批准：先武装再确认，approved=true 上行', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    api.planRemediation.mockResolvedValue(PLAN);
    api.applyRemediation.mockResolvedValue({
      session_id: 'sess-1', plan_id: 'remed-abc-3',
      applied: [{ candidate_id: 'cand:layout:required_component:legend' }],
      refused: [], partial: false, mutation_revision: 4, reverify: 'visual_repair',
    });
    render(<AcceptancePanel sessionId="sess-1" />);
    await waitFor(() => {
      expect(screen.getByTestId('remediation-section')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'remediation.plan' }));
    const applyBtn = await screen.findByTestId(
      'remediation-apply:cand:layout:required_component:legend');
    fireEvent.click(applyBtn);
    const confirmBtn = await screen.findByTestId(
      'remediation-confirm:cand:layout:required_component:legend');
    fireEvent.click(confirmBtn);
    await waitFor(() => {
      expect(api.applyRemediation).toHaveBeenCalledWith(
        'sess-1', 'remed-abc-3',
        expect.objectContaining({ approved: true }),
      );
    });
    const receiptEl = await screen.findByTestId('remediation-receipt');
    expect(receiptEl.textContent).toContain('remediation.applied');
  });

  it('安全项一键应用（approved=false）+ 预览投影', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    api.previewRemediation.mockResolvedValue({
      session_id: 'sess-1', plan_id: 'remed-abc-3', base_revision: 3,
      previews: [{
        candidate_id: 'cand:format:vector_pdf:default',
        kind: 'export_then_verify',
        before: null,
        after: { action: 'export_reverify', format: 'vector_pdf' },
      }],
      refusals: [],
    });
    api.applyRemediation.mockResolvedValue({
      session_id: 'sess-1', plan_id: 'remed-abc-3',
      applied: [{ candidate_id: 'cand:format:vector_pdf:default' }],
      refused: [], partial: false, mutation_revision: 3, reverify: '',
    });
    render(<AcceptancePanel sessionId="sess-1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'remediation.plan' }));
    const applySafe = await screen.findByTestId(
      'remediation-apply:cand:format:vector_pdf:default');
    fireEvent.click(applySafe);
    await waitFor(() => {
      expect(api.applyRemediation).toHaveBeenCalledWith(
        'sess-1', 'remed-abc-3',
        expect.objectContaining({ approved: false }),
      );
    });
  });

  it('计划为空 → 空态文案（不虚构候选）', async () => {
    api.fetchAcceptance.mockResolvedValue(INSPECTION);
    api.planRemediation.mockResolvedValue({
      ...PLAN, candidates: [], summary: { ...PLAN.summary, candidate_total: 0 },
    });
    render(<AcceptancePanel sessionId="sess-1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'remediation.plan' }));
    await waitFor(() => {
      expect(screen.getByText('remediation.empty')).toBeInTheDocument();
    });
  });
});
