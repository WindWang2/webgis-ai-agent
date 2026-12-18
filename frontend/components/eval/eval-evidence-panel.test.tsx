/**
 * EvalEvidencePanel contract tests: ladder honesty, rule-visual SVG access,
 * session reset, owner-token forwarding, and explicit error recovery.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { setSessionIdentity } from '@/lib/store/session-identity';
import type {
  EvalEvidenceResponse,
  VisualRuleEvidenceResponse,
} from '@/lib/api/eval-evidence';
import { EvalEvidencePanel } from './eval-evidence-panel';

const api = vi.hoisted(() => ({
  fetchEvalEvidence: vi.fn(),
  fetchVisualRuleEvidence: vi.fn(),
}));
vi.mock('@/lib/api/eval-evidence', () => api);

function level(
  key: string,
  levelNo: number,
  status: 'pass' | 'fail' | 'not_evaluated',
  missing: string[] = [],
) {
  return {
    key,
    level: levelNo,
    status,
    evaluated: status !== 'not_evaluated',
    reason: status === 'not_evaluated' ? 'evidence_absent' : 'evidence_present',
    missing,
    evidence_refs: status === 'pass' ? ['ref:artifact'] : [],
    details: {},
  };
}

const EVAL_RESPONSE: EvalEvidenceResponse = {
  schema_version: 'eval_evidence.v1',
  session_id: 'sess-eval',
  granularity: 'product',
  turn_id: null,
  levels: [
    level('execution_validity', 1, 'pass'),
    level('map_state_validity', 2, 'pass'),
    level('cartographic_structural_validity', 3, 'pass'),
    level('cartographic_quality', 4, 'fail'),
    level('goal_satisfaction', 5, 'not_evaluated', ['analysis:poi.query:row_absent']),
  ],
  turns: [{
    turn_id: 'turn-1',
    status: 'pass',
    steps_total: 1,
    steps_succeeded: 1,
    steps_failed: 0,
    steps_with_evidence: 1,
    missing: [],
    evidence_refs: ['ref:artifact'],
  }],
  products: [{
    product_ref: 'fp-current',
    status: 'passed',
    visual_slice_evaluated: true,
    normalization_cap_lifted: true,
    total_score: 92,
    total_score_max: 100,
    missing: [],
  }],
};

function check(
  checkId: string,
  status: 'pass' | 'fail' | 'not_evaluated',
) {
  return {
    check_id: checkId,
    status,
    metric: { value: status === 'pass' ? 1 : 0 },
    threshold: { required: 1 },
    detail: `${checkId} detail`,
    missing: status === 'not_evaluated' ? ['labels_or_controls'] : [],
  };
}

const VISUAL_RESPONSE: VisualRuleEvidenceResponse = {
  schema_version: 'visual_rule_evidence.v1',
  session_id: 'sess-eval',
  product_ref: 'fp-current',
  source: 'rule_visual_judge',
  status: 'evaluated',
  reason: 'visual_rules_determinate',
  score_20_max: 16,
  missing: [],
  visual_slice_evaluated: true,
  normalization_cap_lifted: true,
  checks: [
    check('legend_presence', 'pass'),
    check('scale_north_presence', 'fail'),
    check('labels_within_frame', 'pass'),
    {
      ...check('text_contrast', 'pass'),
      metric: {
        metric_kind: 'canvas_luminance_stddev_proxy',
        luminance_stddev: 8.2,
      },
    },
    check('layer_reference_coverage', 'pass'),
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  setSessionIdentity('sess-eval', 'owner-token-1');
  api.fetchEvalEvidence.mockResolvedValue(EVAL_RESPONSE);
  api.fetchVisualRuleEvidence.mockResolvedValue(VISUAL_RESPONSE);
});

describe('EvalEvidencePanel', () => {
  it('无会话时显示诚实空态且不请求证据接口', () => {
    render(<EvalEvidencePanel sessionId={null} />);
    expect(screen.getByTestId('eval-evidence-empty')).toBeInTheDocument();
    expect(api.fetchEvalEvidence).not.toHaveBeenCalled();
  });

  it('渲染五级证据阶梯与逐级状态', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const board = await screen.findByTestId('eval-evidence-board');
    expect(board).toBeInTheDocument();
    expect(screen.getByTestId('eval-level-execution_validity')).toHaveAttribute('data-status', 'pass');
    expect(screen.getByTestId('eval-level-map_state_validity')).toHaveAttribute('data-status', 'pass');
    expect(screen.getByTestId('eval-level-cartographic_structural_validity')).toHaveAttribute('data-status', 'pass');
    expect(screen.getByTestId('eval-level-cartographic_quality')).toHaveAttribute('data-status', 'fail');
    expect(screen.getByTestId('eval-level-goal_satisfaction')).toHaveAttribute('data-status', 'not_evaluated');
  });

  it('展示未评估项的缺失原因，不默认通过', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const l5 = await screen.findByTestId('eval-level-goal_satisfaction');
    expect(l5).toHaveTextContent('analysis:poi.query:row_absent');
    expect(l5).toHaveAttribute('data-status', 'not_evaluated');
  });

  it('原生 SVG 视觉评审逐项结果可键盘聚焦并含五项检查', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const svg = await screen.findByTestId('visual-rule-svg');
    expect(svg.tagName.toLowerCase()).toBe('svg');
    expect(svg).toHaveAttribute('tabindex', '0');
    expect(svg).toHaveAttribute('role', 'img');
    expect(screen.getByTestId('visual-rule-check-legend_presence')).toHaveAttribute('data-status', 'pass');
    expect(screen.getByTestId('visual-rule-check-scale_north_presence')).toHaveAttribute('data-status', 'fail');
    expect(screen.getByTestId('visual-rule-check-labels_within_frame')).toBeInTheDocument();
    expect(screen.getByTestId('visual-rule-check-text_contrast')).toBeInTheDocument();
    expect(screen.getByTestId('visual-rule-check-layer_reference_coverage')).toBeInTheDocument();
    (svg as HTMLElement).focus();
    expect(document.activeElement).toBe(svg);
  });

  it('披露视觉代理度量，不把它冒充逐文本 WCAG 采样', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const disclosure = await screen.findByTestId('visual-proxy-disclosure');
    expect(disclosure).toHaveTextContent('canvas_luminance_stddev_proxy');
    expect(disclosure).toHaveTextContent('不是逐文本 WCAG 采样');
  });

  it('披露归一上限解除与分数口径', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const product = await screen.findByTestId('eval-product-summary');
    expect(product).toHaveTextContent('92/100');
    expect(product).toHaveAttribute('data-cap', 'lifted');
  });

  it('视觉证据未解除上限时如实显示 80 分 cap', async () => {
    api.fetchEvalEvidence.mockResolvedValue({
      ...EVAL_RESPONSE,
      products: [{
        ...EVAL_RESPONSE.products[0],
        visual_slice_evaluated: false,
        normalization_cap_lifted: false,
        total_score: 72,
        total_score_max: 80,
      }],
    });
    api.fetchVisualRuleEvidence.mockResolvedValue({
      ...VISUAL_RESPONSE,
      status: 'not_evaluated',
      visual_slice_evaluated: false,
      normalization_cap_lifted: false,
    });
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const product = await screen.findByTestId('eval-product-summary');
    expect(product).toHaveTextContent('72/80');
    expect(product).toHaveAttribute('data-cap', 'held');
  });

  it('缺少当前代次总分证据时不冒充 cap 已保持', async () => {
    api.fetchEvalEvidence.mockResolvedValue({
      ...EVAL_RESPONSE,
      products: [{
        ...EVAL_RESPONSE.products[0],
        visual_slice_evaluated: true,
        normalization_cap_lifted: false,
        total_score: null,
        total_score_max: null,
      }],
    });
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const product = await screen.findByTestId('eval-product-summary');
    expect(product).toHaveTextContent('尚无总分证据');
    expect(product).toHaveTextContent('无法判定归一上限');
    expect(product).toHaveAttribute('data-cap', 'unknown');
  });

  it('加载失败显示错误并允许重试', async () => {
    api.fetchEvalEvidence.mockRejectedValueOnce(new Error('boom'));
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    expect(await screen.findByTestId('eval-evidence-error')).toBeInTheDocument();
    api.fetchEvalEvidence.mockResolvedValue(EVAL_RESPONSE);
    fireEvent.click(screen.getByTestId('eval-evidence-retry'));
    await waitFor(() => expect(api.fetchEvalEvidence).toHaveBeenCalledTimes(2));
    expect(await screen.findByTestId('eval-evidence-board')).toBeInTheDocument();
  });

  it('会话切换后重新加载且不残留旧会话证据', async () => {
    const { rerender } = render(<EvalEvidencePanel sessionId="sess-eval" />);
    expect(await screen.findByTestId('eval-evidence-board')).toBeInTheDocument();
    api.fetchEvalEvidence.mockResolvedValue({
      ...EVAL_RESPONSE,
      session_id: 'sess-other',
      levels: EVAL_RESPONSE.levels.map((row) => ({ ...row, status: 'not_evaluated' as const })),
    });
    rerender(<EvalEvidencePanel sessionId="sess-other" />);
    await waitFor(() => expect(screen.queryByTestId('eval-evidence-board')).not.toBeInTheDocument());
    await waitFor(() => expect(api.fetchEvalEvidence).toHaveBeenCalledTimes(2));
    expect(api.fetchEvalEvidence.mock.calls[1][0]).toBe('sess-other');
  });

  it('两个证据请求都携带匿名会话 ownerToken', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    await screen.findByTestId('eval-evidence-board');
    expect(api.fetchEvalEvidence).toHaveBeenCalledWith(
      'sess-eval',
      expect.objectContaining({ ownerToken: 'owner-token-1' }),
    );
    expect(api.fetchVisualRuleEvidence).toHaveBeenCalledWith(
      'sess-eval',
      'current',
      expect.objectContaining({ ownerToken: 'owner-token-1' }),
    );
  });

  it('折叠挂载时点击打开才请求并展示证据', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" defaultCollapsed />);
    expect(screen.getByTestId('eval-evidence-toggle')).toHaveAttribute('aria-expanded', 'false');
    expect(api.fetchEvalEvidence).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('eval-evidence-toggle'));
    expect(await screen.findByTestId('eval-evidence-board')).toBeInTheDocument();
    expect(screen.getByTestId('eval-evidence-toggle')).toHaveAttribute('aria-expanded', 'true');
    expect(api.fetchEvalEvidence).toHaveBeenCalledTimes(1);
  });

  it('回合摘要展示执行证据计数', async () => {
    render(<EvalEvidencePanel sessionId="sess-eval" />);
    const turns = await screen.findByTestId('eval-turn-summary');
    expect(turns).toHaveTextContent('turn-1');
    expect(turns).toHaveTextContent('1/1');
  });
});
