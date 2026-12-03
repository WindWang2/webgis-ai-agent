/**
 * TaskSupplyPanel 组件测试（GOAL-20261126-02 WP4）。
 *
 * 覆盖：表单填写 → 覆盖评估（矩阵行渲染 + 缺口/披露可见）→ 生成计划
 * （requires_confirmation 状态 + 替代方案单选）→ 选择替代方案后批准执行 →
 * 持久回执/失败可见；挂载与刷新恢复最近计划、取消后刷新、stale session
 * 与重叠请求代次隔离、busy/disabled 状态。
 *
 * 与 raster-sampling-panel.test.tsx 同款：API/useT mock（键直回确定性
 * translator；i18n 键完整性由 key-completeness 测试锁）。
 */
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TaskSupplyPanel } from './task-supply-panel';

const mockCompare = vi.fn();
const mockCreatePlan = vi.fn();
const mockExecute = vi.fn();
const mockGetPlan = vi.fn();
const mockListPlans = vi.fn();
const mockCancelPlan = vi.fn();
const mockReturnToAnalysis = vi.fn();

vi.mock('@/lib/api/task-data-supply', () => ({
  compareTaskCoverage: (...a: unknown[]) => mockCompare(...a),
  createSupplyPlan: (...a: unknown[]) => mockCreatePlan(...a),
  executeSupplyPlan: (...a: unknown[]) => mockExecute(...a),
  getSupplyPlan: (...a: unknown[]) => mockGetPlan(...a),
  listSupplyPlans: (...a: unknown[]) => mockListPlans(...a),
  cancelSupplyPlan: (...a: unknown[]) => mockCancelPlan(...a),
  returnSupplyToAnalysis: (...a: unknown[]) => mockReturnToAnalysis(...a),
}));

vi.mock('@/lib/api/transport', () => ({
  describeApiError: (err: unknown, fallback: string) =>
    `${fallback}: ${(err as Error)?.message ?? 'unknown'}`,
}));

vi.mock('@/lib/i18n/useT', () => ({
  useT: () => (key: string) => key,
}));

function makeCoverage() {
  return {
    success: true,
    requirement_id: 'tdr-x',
    missing_obligations: [],
    coverage: {
      roles: [
        {
          role: 'subject',
          evaluations: [
            {
              role: 'subject',
              candidate_id: 'ref:poi',
              verdict: 'declared_only',
              spatial_ratio: null,
              temporal_verdict: 'ok',
              gaps: [{ dimension: 'spatial', detail: '仅元数据 bbox 相交' }],
              disclosures: ['实际覆盖未核验，不得当作全覆盖'],
              completeness: 'unknown',
              fit_for_methods: { numeric_stats: true },
              numeric_stats_qualified: true,
              license_disclosed: false,
            },
          ],
          unknown_reasons: [],
        },
      ],
      method_notes: [],
    },
    discovery_meta: {},
  };
}

async function renderPanel(sessionId = 'sess-1') {
  const view = render(<TaskSupplyPanel sessionId={sessionId} />);
  await waitFor(() => expect(screen.getByTestId('tds-refresh')).toBeEnabled());
  return view;
}

function makePlan(state = 'requires_confirmation') {
  return {
    plan_id: 'sup-abc',
    state,
    budget_status: 'within',
    budget_max_bytes: null,
    estimated_total_bytes: 2000000,
    budget_acknowledged: false,
    requirement_id: 'tdr-x',
    job_id: '',
    job_attempt: 0,
    job_status: '',
    last_error: '',
    parent_plan_id: '',
    parent_receipt_ref: '',
    repair_depth: 0,
    repair_roles: [],
    steps: [
      {
        role: 'subject',
        action: 'acquire',
        candidate_id: 'ref:poi',
        channel: 'local',
        ads_request: {},
        cost_estimate: { rows: 5000, bytes: 2000000, latency_ms: 1500 },
        alternatives: [
          { kind: 'keep_gap', note: '保留缺口继续' },
          { kind: 'shrink_scope', note: '缩小研究区' },
        ],
        disclosures: [],
        numeric_stats_qualified: true,
        outcome: 'pending',
        receipt_ref: '',
        rows_written: null,
        user_choice: '',
        coverage_ratio: null,
        coverage_verdict: 'declared_only',
        accepted_gap: false,
        dedup_key: 'sup-abc:subject',
        step_fp: 'stepfp-1',
        fetch_evidence: {},
      },
    ],
  };
}

describe('TaskSupplyPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockListPlans.mockResolvedValue({
      success: true,
      plan_ids: [],
      storage_mode: 'memory',
    });
  });

  it('renders form and disables run without session', () => {
    render(<TaskSupplyPanel sessionId={null} />);
    expect(screen.getByTestId('tds-place')).toBeTruthy();
    expect(
      (screen.getByTestId('tds-run-coverage') as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it('runs coverage and renders matrix rows with gaps and disclosures', async () => {
    mockCompare.mockResolvedValue(makeCoverage());
    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-bbox'), {
      target: { value: '104.0,30.0,105.0,31.0' },
    });
    fireEvent.click(screen.getByTestId('tds-run-coverage'));
    await waitFor(() =>
      expect(screen.getAllByTestId('tds-eval-row').length).toBeGreaterThan(0),
    );
    const body = document.body.textContent ?? '';
    expect(body).toContain('ref:poi');
    expect(body).toContain('taskSupply.verdictDeclaredOnly');
    expect(body).toContain('仅元数据 bbox 相交');
    expect(screen.getByTestId('tds-scope-preview')).toBeTruthy();
    expect(screen.getByTestId('tds-candidate-evidence')).toHaveTextContent('temporal');
    // 请求携带会话与角色
    const arg = mockCompare.mock.calls[0][0];
    expect(arg.session_id).toBe('sess-1');
    expect(arg.roles).toEqual(['subject']);
    expect(arg.bbox).toEqual([104.0, 30.0, 105.0, 31.0]);
  });

  it('shows plan alternatives and blocks execution while requires_confirmation', async () => {
    mockCreatePlan.mockResolvedValue({ success: true, plan: makePlan(), discovery_meta: {} });
    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-bbox'), {
      target: { value: '104.0,30.0,105.0,31.0' },
    });
    fireEvent.click(screen.getByTestId('tds-create-plan'));
    await waitFor(() => expect(screen.getByTestId('tds-step')).toBeTruthy());
    expect(document.body.textContent).toContain(
      'taskSupply.stateNeedsConfirmation');
    // 执行被禁用（needs confirmation）
    expect(
      (screen.getByTestId('tds-execute') as HTMLButtonElement).disabled,
    ).toBe(true);
    // 选择 keep_gap 替代方案
    const radios = document.querySelectorAll<HTMLInputElement>(
      'input[name="tds-choice-subject"]',
    );
    fireEvent.click(radios[0]);
    // 选择即触发带 choices 的重建；execute 在重建前仍禁用
    expect(mockExecute).not.toHaveBeenCalled();
  });

  it('rebuilds plan with choices then executes approved once ready', async () => {
    const readyPlan = makePlan('ready');
    readyPlan.steps[0].user_choice = 'keep_gap';
    mockCreatePlan
      .mockResolvedValueOnce({ success: true, plan: makePlan(), discovery_meta: {} })
      .mockResolvedValueOnce({ success: true, plan: readyPlan, discovery_meta: {} });
    mockExecute.mockResolvedValue({
      success: true,
      plan_id: 'sup-abc2',
      plan_state: 'completed',
      results: [{ role: 'subject', outcome: 'completed', receipt_ref: 'ref:fabric-parquet/x' }],
      plan: {
        ...readyPlan,
        state: 'completed',
        steps: [
          { ...readyPlan.steps[0], outcome: 'completed', receipt_ref: 'ref:fabric-parquet/x' },
        ],
      },
    });
    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-bbox'), {
      target: { value: '104.0,30.0,105.0,31.0' },
    });
    fireEvent.click(screen.getByTestId('tds-create-plan'));
    await waitFor(() => expect(screen.getByTestId('tds-step')).toBeTruthy());
    const radios = document.querySelectorAll<HTMLInputElement>(
      'input[name="tds-choice-subject"]',
    );
    fireEvent.click(radios[0]); // keep_gap → 选择即重建（第二次 createPlan）
    await waitFor(() => expect(mockCreatePlan).toHaveBeenCalledTimes(2));
    const exec = screen.getByTestId('tds-execute') as HTMLButtonElement;
    await waitFor(() => expect(exec.disabled).toBe(false));
    fireEvent.click(exec);
    await waitFor(() => expect(mockExecute).toHaveBeenCalledTimes(1));
    // 显式 approved=true
    expect(mockExecute.mock.calls[0][2]).toBe(true);
    await waitFor(() =>
      expect(document.body.textContent).toContain('ref:fabric-parquet/x'),
    );
  });

  it('surfaces typed error from coverage request', async () => {
    mockCompare.mockRejectedValue(new Error('boom'));
    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-bbox'), {
      target: { value: '104.0,30.0,105.0,31.0' },
    });
    fireEvent.click(screen.getByTestId('tds-run-coverage'));
    await waitFor(() => expect(screen.getByTestId('tds-error')).toBeTruthy());
  });

  it('polls an active durable job and reconciles the final receipt', async () => {
    const ready = makePlan('ready');
    ready.steps[0].user_choice = 'keep_gap';
    mockCreatePlan.mockResolvedValue({
      success: true,
      plan: ready,
      storage_mode: 'session_store',
      discovery_meta: {},
    });
    const queued = {
      ...ready,
      job_id: '42',
      job_attempt: 1,
      job_status: 'queued',
    };
    mockExecute.mockResolvedValue({
      success: true,
      plan_id: ready.plan_id,
      plan_state: 'ready',
      job_id: '42',
      job_status: 'queued',
      job_attempt: 1,
      results: [],
      plan: queued,
    });
    const completed = {
      ...queued,
      state: 'completed',
      job_status: 'completed',
      steps: [{
        ...ready.steps[0],
        outcome: 'completed',
        receipt_ref: 'ref:polled-receipt',
      }],
    };
    mockGetPlan.mockResolvedValue({
      success: true,
      plan: completed,
      storage_mode: 'session_store',
    });

    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-place'), { target: { value: '成都' } });
    fireEvent.click(screen.getByTestId('tds-create-plan'));
    await screen.findAllByTestId('tds-step');
    const execute = screen.getByTestId('tds-execute') as HTMLButtonElement;
    await waitFor(() => expect(execute.disabled).toBe(false));
    fireEvent.click(execute);

    await waitFor(() =>
      expect(screen.getByTestId('tds-job-status')).toHaveTextContent('queued'),
    );
    expect(screen.getByTestId('tds-execute')).toBeDisabled();
    await waitFor(() =>
      expect(screen.getByTestId('tds-plan-state')).toHaveTextContent('taskSupply.stateCompleted'),
      { timeout: 3000 },
    );
    expect(document.body.textContent).toContain('ref:polled-receipt');
  });

  it('keeps the budget and pending choices across overlapping replans, restoring confirmed choices on failure', async () => {
    const initial = makePlan();
    initial.steps[0].user_choice = 'keep_gap';
    initial.steps.push({ ...initial.steps[0], role: 'population', user_choice: '' });
    const plan = { ...initial, budget_max_bytes: 8000 };
    let resolveFirst!: (value: unknown) => void;
    mockCreatePlan
      .mockResolvedValueOnce({ plan })
      .mockReturnValueOnce(new Promise((resolve) => { resolveFirst = resolve; }))
      .mockRejectedValueOnce(new Error('replan failed'));

    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-place'), { target: { value: '成都' } });
    fireEvent.click(screen.getByTestId('tds-create-plan'));
    await screen.findAllByTestId('tds-step');
    const choices = (role: string) => document.querySelectorAll<HTMLInputElement>(`input[name="tds-choice-${role}"]`);
    fireEvent.click(choices('subject')[1]);
    fireEvent.click(choices('population')[0]);
    expect(mockCreatePlan.mock.lastCall?.[0]).toMatchObject({
      budget_max_bytes: 8000,
      choices: { subject: 'shrink_scope', population: 'keep_gap' },
    });
    await screen.findByTestId('tds-error');
    expect(choices('subject')[0]).toBeChecked();
    expect(choices('population')[0]).not.toBeChecked();

    await act(async () => resolveFirst({ plan: { ...plan, state: 'ready' } }));
    expect(screen.getByTestId('tds-execute')).toBeDisabled();
  });

  it('restores the latest session plan on mount and refreshes it on demand', async () => {
    const latest = makePlan('completed');
    latest.plan_id = 'sup-latest';
    latest.steps[0].outcome = 'completed';
    latest.steps[0].receipt_ref = 'ref:latest-receipt';
    mockListPlans.mockResolvedValueOnce({
      success: true,
      plan_ids: ['sup-older', 'sup-latest'],
      storage_mode: 'session_store',
    });
    mockGetPlan.mockResolvedValueOnce({
      success: true,
      plan: latest,
      storage_mode: 'session_store',
    });

    await renderPanel();

    expect(mockListPlans).toHaveBeenCalledWith('sess-1', { ownerToken: undefined });
    expect(mockGetPlan).toHaveBeenCalledWith('sup-latest', 'sess-1', { ownerToken: undefined });
    expect(screen.getByTestId('task-supply-panel')).toHaveAttribute('data-storage-mode', 'session_store');
    expect(screen.getByTestId('tds-plan-state')).toHaveTextContent('taskSupply.stateCompleted');
    expect(document.body.textContent).toContain('ref:latest-receipt');

    const refreshed = {
      ...latest,
      state: 'partial',
      steps: [{ ...latest.steps[0], outcome: 'partial' }],
    };
    mockListPlans.mockResolvedValueOnce({
      success: true,
      plan_ids: ['sup-latest'],
      storage_mode: 'session_store',
    });
    mockGetPlan.mockResolvedValueOnce({
      success: true,
      plan: refreshed,
      storage_mode: 'session_store',
    });
    fireEvent.click(screen.getByTestId('tds-refresh'));

    await waitFor(() => expect(mockListPlans).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.getByTestId('tds-plan-state')).toHaveTextContent('taskSupply.statePartial'),
    );
  });

  it('cancels, refreshes status, and preserves completed/partial receipts', async () => {
    const plan = makePlan('partial');
    plan.steps[0].outcome = 'completed';
    plan.steps[0].receipt_ref = 'ref:completed-receipt';
    plan.steps.push({
      ...plan.steps[0],
      role: 'boundary',
      outcome: 'partial',
      receipt_ref: 'ref:partial-receipt',
      dedup_key: 'sup-abc:boundary',
    });
    const cancelled = {
      ...plan,
      state: 'cancelled',
      steps: [
        ...plan.steps,
        {
          ...plan.steps[0],
          role: 'population',
          outcome: 'cancelled',
          receipt_ref: '',
          dedup_key: 'sup-abc:population',
        },
      ],
    };
    mockListPlans.mockResolvedValueOnce({
      success: true,
      plan_ids: [plan.plan_id],
      storage_mode: 'session_store',
    });
    mockGetPlan
      .mockResolvedValueOnce({ success: true, plan, storage_mode: 'session_store' })
      .mockResolvedValueOnce({ success: true, plan: cancelled, storage_mode: 'session_store' });
    mockCancelPlan.mockResolvedValue({ success: true, plan: cancelled });

    await renderPanel();
    fireEvent.click(screen.getByTestId('tds-cancel'));

    await waitFor(() =>
      expect(mockCancelPlan).toHaveBeenCalledWith(plan.plan_id, 'sess-1', { ownerToken: undefined }),
    );
    await waitFor(() =>
      expect(screen.getByTestId('tds-plan-state')).toHaveTextContent('taskSupply.stateCancelled'),
    );
    expect(mockGetPlan).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain('ref:completed-receipt');
    expect(document.body.textContent).toContain('ref:partial-receipt');
    expect(screen.getByTestId('tds-execute')).toBeDisabled();
    expect(screen.getByTestId('tds-cancel')).toBeDisabled();
  });

  it('surfaces execute success=false with the durable failure and retained receipt', async () => {
    const ready = makePlan('ready');
    ready.steps[0].user_choice = 'keep_gap';
    ready.steps.push({
      ...ready.steps[0],
      role: 'boundary',
      outcome: 'completed',
      receipt_ref: 'ref:kept-receipt',
      dedup_key: 'sup-abc:boundary',
    });
    mockCreatePlan.mockResolvedValue({
      success: true,
      plan: ready,
      storage_mode: 'memory',
      discovery_meta: {},
    });
    let resolveExecute!: (value: unknown) => void;
    mockExecute.mockReturnValue(new Promise((resolve) => { resolveExecute = resolve; }));

    await renderPanel();
    fireEvent.change(screen.getByTestId('tds-place'), { target: { value: '成都' } });
    fireEvent.click(screen.getByTestId('tds-create-plan'));
    await screen.findAllByTestId('tds-step');
    await waitFor(() => expect(screen.getByTestId('tds-execute')).toBeEnabled());
    fireEvent.click(screen.getByTestId('tds-execute'));
    expect(screen.getByTestId('tds-execute')).toBeDisabled();
    expect(screen.getByTestId('tds-cancel')).toBeDisabled();
    expect(screen.getByTestId('tds-refresh')).toBeDisabled();

    const failedPlan = {
      ...ready,
      state: 'partial',
      steps: [
        {
          ...ready.steps[0],
          outcome: 'failed',
          disclosures: ['fixture materialization failed'],
        },
        ready.steps[1],
      ],
    };
    await act(async () => resolveExecute({
      success: false,
      plan_id: ready.plan_id,
      plan_state: 'partial',
      results: [{
        role: 'subject',
        outcome: 'failed',
        code: 'TASK_SUPPLY_MATERIALIZATION_FAILED',
        error: 'fixture materialization failed',
      }],
      plan: failedPlan,
    }));

    const error = await screen.findByTestId('tds-error');
    expect(error).toHaveTextContent('operationFailed');
    expect(error).toHaveTextContent('TASK_SUPPLY_MATERIALIZATION_FAILED');
    expect(error).toHaveTextContent('fixture materialization failed');
    expect(screen.getByTestId('tds-plan-state')).toHaveTextContent('taskSupply.statePartial');
    expect(document.body.textContent).toContain('ref:kept-receipt');
  });

  it('ignores a stale session list response after switching sessions', async () => {
    let resolveOldList!: (value: unknown) => void;
    mockListPlans.mockImplementation((sessionId: string) => {
      if (sessionId === 'sess-old') {
        return new Promise((resolve) => { resolveOldList = resolve; });
      }
      return Promise.resolve({
        success: true,
        plan_ids: ['sup-new'],
        storage_mode: 'memory',
      });
    });
    mockGetPlan.mockImplementation((planId: string, sessionId: string) => Promise.resolve({
      success: true,
      plan: {
        ...makePlan('completed'),
        plan_id: planId,
        steps: [{
          ...makePlan().steps[0],
          outcome: 'completed',
          receipt_ref: `ref:${sessionId}`,
        }],
      },
      storage_mode: 'memory',
    }));

    const { rerender } = render(<TaskSupplyPanel sessionId="sess-old" />);
    await waitFor(() =>
      expect(mockListPlans).toHaveBeenCalledWith('sess-old', { ownerToken: undefined }),
    );
    rerender(<TaskSupplyPanel sessionId="sess-new" />);
    await waitFor(() => expect(document.body.textContent).toContain('ref:sess-new'));

    await act(async () => resolveOldList({
      success: true,
      plan_ids: ['sup-old'],
      storage_mode: 'memory',
    }));

    expect(mockGetPlan).not.toHaveBeenCalledWith('sup-old', 'sess-old', { ownerToken: undefined });
    expect(document.body.textContent).not.toContain('ref:sess-old');
  });

  it('shows plan diff and parent lineage after bounded repair', async () => {
    const parent = makePlan('partial');
    parent.steps[0].outcome = 'failed';
    const repaired = {
      ...makePlan('ready'),
      plan_id: 'sup-repaired',
      parent_plan_id: parent.plan_id,
      parent_receipt_ref: 'ref:task-supply-return-parent',
      repair_depth: 1,
      repair_roles: ['subject'],
    };
    mockListPlans.mockResolvedValueOnce({
      success: true,
      plan_ids: [parent.plan_id],
      storage_mode: 'session_store',
    });
    mockGetPlan.mockResolvedValueOnce({
      success: true,
      plan: parent,
      storage_mode: 'session_store',
    });
    mockCreatePlan.mockResolvedValueOnce({
      success: true,
      plan: repaired,
      plan_diff: {
        requirement_changed: false,
        budget_changed: false,
        reusable_roles: [],
        invalidated_roles: ['subject'],
        added_roles: [],
        removed_roles: [],
      },
      storage_mode: 'session_store',
      discovery_meta: {},
    });

    await renderPanel();
    fireEvent.click(screen.getByTestId('tds-repair'));

    await waitFor(() => expect(mockCreatePlan).toHaveBeenCalledTimes(1));
    expect(mockCreatePlan.mock.calls[0][0]).toMatchObject({
      repair_of_plan_id: parent.plan_id,
    });
    expect(await screen.findByTestId('tds-parent-plan')).toHaveTextContent(parent.plan_id);
    expect(screen.getByTestId('tds-plan-diff')).toHaveTextContent('subject');
  });

  it('returns readiness and typed gaps to analysis without hiding partial truth', async () => {
    const plan = makePlan('partial');
    plan.steps[0].outcome = 'partial';
    plan.steps[0].receipt_ref = 'ref:partial';
    mockListPlans.mockResolvedValueOnce({
      success: true,
      plan_ids: [plan.plan_id],
      storage_mode: 'session_store',
    });
    mockGetPlan.mockResolvedValueOnce({
      success: true,
      plan,
      storage_mode: 'session_store',
    });
    mockReturnToAnalysis.mockResolvedValueOnce({
      success: true,
      return: {
        schema: 'task-supply-return-v1',
        plan_id: plan.plan_id,
        requirement_id: plan.requirement_id,
        parent_receipt_ref: 'ref:task-supply-return-partial',
        supply_ready: false,
        analysis_ready: false,
        partial_ready: true,
        roles: [],
        typed_gaps: [{ role: 'subject', code: 'SUPPLY_GAP_PARTIAL' }],
        workflow_bindings: [],
      },
    });

    await renderPanel();
    fireEvent.click(screen.getByTestId('tds-bind-workflow'));
    fireEvent.click(screen.getByTestId('tds-analysis-return'));

    await waitFor(() => expect(mockReturnToAnalysis).toHaveBeenCalledTimes(1));
    expect(mockReturnToAnalysis.mock.calls[0].slice(0, 3)).toEqual([
      plan.plan_id,
      'sess-1',
      true,
    ]);
    expect(await screen.findByTestId('tds-readiness')).toHaveTextContent('false');
    expect(screen.getByTestId('tds-typed-gaps')).toHaveTextContent('SUPPLY_GAP_PARTIAL');
  });
});
