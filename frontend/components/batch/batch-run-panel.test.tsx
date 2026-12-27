/**
 * BatchRunPanel 面板集成测试（GOAL-20261130-05 WP4b 验收面）。
 *
 * fetch 注入 fixtures：表单渲染 / plan 流（请求体断言 + 预览渲染）/ 提交
 * 双门（确认前禁用）/ 监控（计数 + child 行 + 取消 + 终态重试 + 汇总）。
 * 文案按 defaultTranslator 解析（照 model-builder-tab.test.tsx 模式 —— 不写死中文）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { clearAuth, setAuth } from '@/lib/auth/tokenStore';
import { BatchRunPanel } from './batch-run-panel';
import type { BatchRunDetailResponse, BatchPlanResponse } from '@/lib/api/batch-runs';

/* ── fetch stub：按 (method, path) 路由，可记录调用与请求体 ── */
let calls: Array<{ method: string; path: string; body: unknown }> = [];
let routes: Array<{ method: string; path: string; status: number; body: unknown }> = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: url.pathname, body });
    const route = routes.find((r) => r.method === method && url.pathname === r.path);
    if (!route) throw new Error(`no route: ${method} ${url.pathname}`);
    return new Response(JSON.stringify(route.body), {
      status: route.status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

// 带 ICU 占位符的键必须传参（同 model-builder-tab.test.tsx 的 T() 配方）。
const T = (key: string, params?: Record<string, string | number>) =>
  defaultTranslator(`batchRuns.${key}`, params);

const VALID_LIST = [
  'spring,{"threshold":0.3},{"ndvi":"ref:ndvi_a"},{"season":"spring"}',
  'autumn,{"threshold":0.5},{"ndvi":"ref:ndvi_b"},{"season":"autumn"}',
].join('\n');

const planFixture: BatchPlanResponse = {
  fingerprint: 'a'.repeat(32),
  package: { package_id: 'pkg-1', version: '1.0.0', fingerprint: 'b'.repeat(32), published: true },
  counts: { children: 2, preview_truncated: false },
  budget: { max_concurrency: 2, deadline_per_child_s: 60, failure_policy: 'continue_independent' },
  data_demand: [
    { role: 'raster', node_id: 'ndvi_in', state: 'satisfied', satisfied_children: 2, not_available_children: 0, not_searched_children: 0, children_total: 2 },
    { role: 'vector', node_id: 'aoi_in', state: 'not_searched', satisfied_children: 0, not_available_children: 0, not_searched_children: 2, children_total: 2 },
    { role: 'table', node_id: 'lut_in', state: 'not_available', satisfied_children: 0, not_available_children: 1, not_searched_children: 0, children_total: 2 },
  ],
  children_preview: [
    { key: 'spring', param_values: { threshold: 0.3 }, labels: { season: 'spring' }, input_bindings: { ndvi: 'ref:ndvi_a' }, param_errors: [], status: 'planned' },
    { key: 'autumn', param_values: { threshold: 0.5 }, labels: { season: 'autumn' }, input_bindings: { ndvi: 'ref:ndvi_b' }, param_errors: [], status: 'planned' },
  ],
  warnings: ['ndvi_in 分辨率不一致'],
  summary_plan: {
    fields: [{ node_id: 'stats_out', field: 'total_area', unit: 'km2' }],
    region_disjoint: true,
    cross_child_sum_allowed: true,
  },
  zero_write: true,
};

const jobBase = {
  id: 'job-batch-1',
  kind: 'batch_production',
  name: 'batch run',
  progress: null,
  message: null,
  cancellable: true,
  retryable: false,
  attempt: 1,
  session_id: 'sess-a',
  project_id: 'proj-1',
  agent_task_id: null,
  agent_step_id: null,
  background_job_ids: [],
  error: null,
  result_ref: null,
  step_count: 0,
  created_at: '2026-11-30T00:00:00Z',
  started_at: '2026-11-30T00:00:01Z',
  finished_at: null,
  cancel_requested_at: null,
};

function detailFixture(overrides: Partial<BatchRunDetailResponse> = {}): BatchRunDetailResponse {
  return {
    job: { ...jobBase, status: 'running', active: true } as BatchRunDetailResponse['job'],
    child_status: [
      { child_key: 'spring', attempt: 1, status: 'succeeded', error_code: null, labels: { season: 'spring' }, instance_id: 'wi-1', child_session: 'cs-1', output_refs: ['ref:out1'], duration_ms: 4200 },
      { child_key: 'autumn', attempt: 1, status: 'failed', error_code: 'PARAM_INVALID', labels: { season: 'autumn' }, instance_id: null, child_session: null, output_refs: [], duration_ms: 800 },
    ],
    children_total: 2,
    counts: { succeeded: 1, failed: 1, cancelled: 0, skipped: 0, unknown: 0 },
    batch_meta: {},
    summary: null,
    summary_ref: null,
    poll_url: '/api/v1/batch-runs/job-batch-1',
    cancel_url: '/api/v1/tasks/jobs/job-batch-1',
    ...overrides,
  };
}

function planRoutes() {
  return [
    { method: 'POST', path: '/api/v1/batch-runs/plan', status: 200, body: planFixture },
  ];
}

async function fillFormAndPlan(list = VALID_LIST) {
  fireEvent.change(screen.getByTestId('batch-model-slug'), { target: { value: 'ndvi_stats' } });
  fireEvent.change(screen.getByTestId('batch-project-id'), { target: { value: 'proj-1' } });
  fireEvent.change(screen.getByTestId('batch-child-list'), { target: { value: list } });
  fireEvent.click(screen.getByTestId('batch-preview-btn'));
  await waitFor(() =>
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/plan')).toBe(true),
  );
}

beforeEach(() => {
  // F306：批量 submit 后端合同要求已认证用户；既有用例默认以登录用户运行，
  // 匿名场景在专门用例里 clearAuth()。
  setAuth(
    { accessToken: 'jwt-default-test-token', refreshToken: null },
    { id: 'user-default', username: 'tester', role: 'user' },
  );
  calls = [];
  routes = planRoutes();
  stubFetch();
});

afterEach(() => {
  clearAuth();
  vi.unstubAllGlobals();
});

describe('BatchRunPanel — 表单', () => {
  it('渲染模型/项目输入；表单未填时预览与提交禁用', () => {
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    expect(screen.getByTestId('batch-model-slug')).toBeInTheDocument();
    expect(screen.getByTestId('batch-project-id')).toBeInTheDocument();
    expect(screen.getByTestId('batch-preview-btn')).toBeDisabled();
    expect(screen.getByTestId('batch-submit-btn')).toBeDisabled();
  });

  it('显式清单解析报行错误且阻止预览', () => {
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    fireEvent.change(screen.getByTestId('batch-model-slug'), { target: { value: 'ndvi_stats' } });
    fireEvent.change(screen.getByTestId('batch-project-id'), { target: { value: 'proj-1' } });
    fireEvent.change(screen.getByTestId('batch-child-list'), { target: { value: 'badline' } });
    expect(screen.getByTestId('batch-list-errors')).toHaveTextContent(
      T('params.listParseError', { line: 1, detail: 'expected key,param_json,refs_json[,labels_json]' }),
    );
    expect(screen.getByTestId('batch-preview-btn')).toBeDisabled();
  });

  it('缺少会话 ID 时即使其他字段完整也禁用预览，不发送空 source_session_id', () => {
    render(<BatchRunPanel ownerToken="tok" />);
    fireEvent.change(screen.getByTestId('batch-model-slug'), { target: { value: 'ndvi_stats' } });
    fireEvent.change(screen.getByTestId('batch-project-id'), { target: { value: 'proj-1' } });
    fireEvent.change(screen.getByTestId('batch-child-list'), { target: { value: VALID_LIST } });
    expect(screen.getByTestId('batch-preview-btn')).toBeDisabled();
  });
});

describe('BatchRunPanel — plan 流（零写入预检）', () => {
  it('POST plan 且请求体携带解析后的 children；渲染计数/预算/数据需求/警告/预览表', async () => {
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    await fillFormAndPlan();

    await waitFor(() => expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument());
    const planCall = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/plan');
    expect(planCall?.body).toMatchObject({
      model_slug: 'ndvi_stats',
      project_id: 'proj-1',
      source_session_id: 'sess-a',
      expand_mode: 'cartesian',
      failure_policy: 'continue_independent',
      max_concurrency: 2,
      deadline_per_child_s: 60,
      region_disjoint: true,
      children: [
        { key: 'spring', param_values: { threshold: 0.3 }, input_bindings: { ndvi: 'ref:ndvi_a' }, labels: { season: 'spring' } },
        { key: 'autumn', param_values: { threshold: 0.5 }, input_bindings: { ndvi: 'ref:ndvi_b' }, labels: { season: 'autumn' } },
      ],
    });

    expect(screen.getByTestId('batch-plan-counts')).toHaveTextContent(T('plan.planned', { count: 2 }));
    expect(screen.getByTestId('batch-budget')).toHaveTextContent(
      T('plan.budget', { concurrency: 2, deadline: 60, policy: T('plan.policyContinue') }),
    );
    // 数据需求状态 chips：已满足 / 未检索 / 不可用 同屏。
    expect(screen.getByTestId('batch-demand-state-raster')).toHaveTextContent(T('plan.stateSatisfied'));
    expect(screen.getByTestId('batch-demand-state-raster')).toHaveClass('bg-status-success-soft');
    expect(screen.getByTestId('batch-demand-state-vector')).toHaveTextContent(T('plan.stateNotSearched'));
    expect(screen.getByTestId('batch-demand-state-vector')).toHaveClass('bg-status-warning-soft');
    expect(screen.getByTestId('batch-demand-state-table')).toHaveTextContent(T('plan.stateNotAvailable'));
    expect(screen.getByTestId('batch-demand-state-table')).toHaveClass('bg-status-critical-soft');
    // 警告列表 / child 预览行 / 汇总计划注记。
    expect(screen.getByTestId('batch-warnings')).toHaveTextContent('ndvi_in');
    expect(screen.getByTestId('batch-children-preview').querySelectorAll('tr')).toHaveLength(2);
    expect(screen.getByTestId('batch-summary-plan-note')).toHaveTextContent(
      T('plan.summaryPlanNote', { count: 1, region: T('plan.enabled'), sum: T('plan.enabled') }),
    );
  });

  it('轴模式：请求体携带 axes', async () => {
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    fireEvent.change(screen.getByTestId('batch-model-slug'), { target: { value: 'ndvi_stats' } });
    fireEvent.change(screen.getByTestId('batch-project-id'), { target: { value: 'proj-1' } });
    fireEvent.click(screen.getByRole('radio', { name: T('params.modeAxes') }));
    fireEvent.change(screen.getByTestId('batch-axis-name-0'), { target: { value: 'threshold' } });
    fireEvent.change(screen.getByTestId('batch-axis-values-0'), { target: { value: '0.3, 0.5' } });
    fireEvent.click(screen.getByTestId('batch-preview-btn'));

    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/plan')).toBe(true),
    );
    const planCall = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/plan');
    expect(planCall?.body).toMatchObject({
      axes: [{ name: 'threshold', values: [0.3, 0.5] }],
    });
  });
});

describe('BatchRunPanel — 提交双门', () => {
  it('预览成功后提交仍禁用；确认后可提交；提交展示 job_id', async () => {
    routes = [
      ...planRoutes(),
      { method: 'POST', path: '/api/v1/batch-runs/submit', status: 200, body: { success: true, job_id: 'job-batch-1', status: 'queued', idempotent_reuse: false, plan_fingerprint: 'a'.repeat(32), children_total: 2, message: 'ok', poll_url: '/api/v1/batch-runs/job-batch-1', cancel_url: '/api/v1/tasks/jobs/job-batch-1' } },
      { method: 'GET', path: '/api/v1/batch-runs/job-batch-1', status: 200, body: detailFixture() },
    ];
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    await fillFormAndPlan();

    await waitFor(() => expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument());
    // 双门：未确认前提交禁用。
    expect(screen.getByTestId('batch-submit-btn')).toBeDisabled();
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    expect(screen.getByTestId('batch-submit-btn')).toBeEnabled();

    fireEvent.click(screen.getByTestId('batch-submit-btn'));
    await waitFor(() => expect(screen.getByTestId('batch-submit-result')).toBeInTheDocument());
    expect(screen.getByTestId('batch-submit-result')).toHaveTextContent(
      T('submit.submitted', { jobId: 'job-batch-1' }),
    );
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/submit')).toBe(true);
    // 提交后监控立即首拉详情。
    expect(calls.some((c) => c.method === 'GET' && c.path === '/api/v1/batch-runs/job-batch-1')).toBe(true);
  });

  it('预览后修改表单 → 预览与确认失效（提交禁用）', async () => {
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    await fillFormAndPlan();
    await waitFor(() => expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    expect(screen.getByTestId('batch-submit-btn')).toBeEnabled();

    // 任意表单改动使陈旧预览不可提交。
    fireEvent.change(screen.getByTestId('batch-model-slug'), { target: { value: 'other_model' } });
    expect(screen.queryByTestId('batch-plan-result')).not.toBeInTheDocument();
    expect(screen.getByTestId('batch-submit-btn')).toBeDisabled();
  });

  // F306 (#2525)：登录用户不签发 owner_token，后端 submit 走 Bearer 认证。
  it('登录用户无 ownerToken 时走 Bearer 正常提交（不再被前端 ownerRequired 拦截）', async () => {
    setAuth(
      { accessToken: 'jwt-login-token-f306', refreshToken: null },
      { id: 'user-1', username: 'alice', role: 'user' },
    );
    routes = [
      ...planRoutes(),
      { method: 'POST', path: '/api/v1/batch-runs/submit', status: 200, body: { success: true, job_id: 'job-batch-1', status: 'queued', idempotent_reuse: false, plan_fingerprint: 'a'.repeat(32), children_total: 2, message: 'ok', poll_url: '/api/v1/batch-runs/job-batch-1', cancel_url: '/api/v1/tasks/jobs/job-batch-1' } },
      { method: 'GET', path: '/api/v1/batch-runs/job-batch-1', status: 200, body: detailFixture() },
    ];
    render(<BatchRunPanel sessionId="sess-a" />);
    await fillFormAndPlan();
    await waitFor(() => expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    fireEvent.click(screen.getByTestId('batch-submit-btn'));

    await waitFor(() => expect(screen.getByTestId('batch-submit-result')).toBeInTheDocument());
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/submit')).toBe(true);

    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    const submitCall = fetchMock.mock.calls.find((args) =>
      String(args[0]).includes('/api/v1/batch-runs/submit'),
    );
    const headers = (submitCall?.[1]?.headers ?? {}) as Record<string, string>;
    expect(headers['Authorization']).toBe('Bearer jwt-login-token-f306');
  });

  // F306 (#2525)：后端 submit 强制 user_id（匿名 owner_token 也 401），本地明确提示登录。
  it('未登录匿名会话即使有 ownerToken 也不发必败 submit，明确提示需登录', async () => {
    clearAuth();
    render(<BatchRunPanel ownerToken="anon-owner-tok" sessionId="sess-a" />);
    await fillFormAndPlan();
    await waitFor(() => expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    expect(screen.getByTestId('batch-submit-btn')).toBeEnabled();
    fireEvent.click(screen.getByTestId('batch-submit-btn'));

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(T('submit.loginRequired')));
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/submit')).toBe(false);
    expect(screen.queryByTestId('batch-submit-result')).not.toBeInTheDocument();
  });
});

describe('BatchRunPanel — 运行监控', () => {
  function monitorRoutes(detail: BatchRunDetailResponse) {
    return [
      ...planRoutes(),
      { method: 'POST', path: '/api/v1/batch-runs/submit', status: 200, body: { success: true, job_id: 'job-batch-1', status: detail.job.status, idempotent_reuse: false, plan_fingerprint: 'a'.repeat(32), children_total: 2, message: 'ok', poll_url: '/api/v1/batch-runs/job-batch-1', cancel_url: '/api/v1/tasks/jobs/job-batch-1' } },
      { method: 'GET', path: '/api/v1/batch-runs/job-batch-1', status: 200, body: detail },
    ];
  }

  it('渲染计数 chips、child 行（失败行带错误码）与取消按钮', async () => {
    routes = monitorRoutes(detailFixture());
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    await fillFormAndPlan();
    await waitFor(() => expect(screen.getByTestId('batch-confirm-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    fireEvent.click(screen.getByTestId('batch-submit-btn'));

    await waitFor(() => expect(screen.getByTestId('batch-counts')).toBeInTheDocument());
    expect(screen.getByTestId('batch-counts')).toHaveTextContent(
      T('monitor.counts', { succeeded: 1, failed: 1, cancelled: 0, skipped: 0, unknown: 0 }),
    );
    const rows = screen.getByTestId('batch-child-rows').querySelectorAll('tr');
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveTextContent('PARAM_INVALID');
    // 活跃 job：取消按钮在场；重试按钮不可见（父 job 未终态）。
    expect(screen.getByTestId('batch-cancel-btn')).toBeInTheDocument();
    expect(screen.queryByTestId('batch-child-retry-autumn')).not.toBeInTheDocument();

    // 取消 → DELETE /api/v1/tasks/jobs/{job_id}（幂等任务中心端点）。
    routes = [...routes.slice(0, 2), { method: 'GET', path: '/api/v1/batch-runs/job-batch-1', status: 200, body: detailFixture({ job: { ...jobBase, status: 'cancelling', active: true } as BatchRunDetailResponse['job'] }) }];
    fireEvent.click(screen.getByTestId('batch-cancel-btn'));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/tasks/jobs/job-batch-1')).toBe(true),
    );
  });

  it('终态 + summary：totals 表、totals_reason 横幅、口径说明；失败 child 可重试', async () => {
    const detail = detailFixture({
      job: { ...jobBase, status: 'completed', active: false, finished_at: '2026-11-30T00:05:00Z' } as BatchRunDetailResponse['job'],
      counts: { succeeded: 1, failed: 1, cancelled: 0, skipped: 0, unknown: 0 },
      summary: {
        rows: [],
        counts: { succeeded: 1, failed: 1, cancelled: 0, skipped: 0, unknown: 0 },
        totals: {
          total_area: { sum: 128.5, unit: 'km2', children_counted: 1, by_child: { spring: 128.5 } },
        },
        totals_reason: 'region_disjoint_false',
        denominator_note: 'only measured children counted',
      },
    });
    routes = [
      ...monitorRoutes(detail),
      { method: 'POST', path: '/api/v1/batch-runs/job-batch-1/children/autumn/retry', status: 200, body: { success: true, job_id: 'job-batch-1', child_key: 'autumn', status: 'queued', message: 'ok', poll_url: '/api/v1/batch-runs/job-batch-1' } },
    ];
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    await fillFormAndPlan();
    await waitFor(() => expect(screen.getByTestId('batch-confirm-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    fireEvent.click(screen.getByTestId('batch-submit-btn'));

    await waitFor(() => expect(screen.getByTestId('batch-totals')).toBeInTheDocument());
    // 终态：取消按钮退场；失败 child 行出现重试按钮。
    expect(screen.queryByTestId('batch-cancel-btn')).not.toBeInTheDocument();
    const retryBtn = screen.getByTestId('batch-child-retry-autumn');
    expect(retryBtn).toBeInTheDocument();

    // 汇总：totals 行（字段/合计/单位/计入 child 数）+ 原因横幅 + 口径说明。
    const totalsRows = screen.getByTestId('batch-totals').querySelectorAll('tr');
    expect(totalsRows).toHaveLength(1);
    expect(totalsRows[0]).toHaveTextContent('total_area');
    expect(totalsRows[0]).toHaveTextContent('128.5');
    expect(totalsRows[0]).toHaveTextContent('km2');
    expect(totalsRows[0]).toHaveTextContent('1');
    expect(screen.getByTestId('batch-summary')).toHaveTextContent(T('summary.reasonRegionDisjoint'));
    expect(screen.getByTestId('batch-denominator-note')).toHaveTextContent(
      T('summary.denominator', { note: 'only measured children counted' }),
    );

    // child 重试 → POST retry；成功回执展示。
    fireEvent.click(retryBtn);
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/job-batch-1/children/autumn/retry'),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.getByText(T('monitor.retryQueued', { key: 'autumn' }))).toBeInTheDocument());
  });

  it('活跃父 job 下重试 409 → 显示 stillActive 提示（竞态回执）', async () => {
    // 父 job 详情先终态（可重试），随后翻转活跃 —— 模拟重试窗口竞态。
    const detail = detailFixture({
      job: { ...jobBase, status: 'failed', active: false, finished_at: '2026-11-30T00:05:00Z' } as BatchRunDetailResponse['job'],
    });
    routes = [
      ...monitorRoutes(detail),
      { method: 'POST', path: '/api/v1/batch-runs/job-batch-1/children/autumn/retry', status: 409, body: { detail: { code: 'batch_still_active', message: 'parent active' } } },
    ];
    render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
    await fillFormAndPlan();
    await waitFor(() => expect(screen.getByTestId('batch-confirm-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('batch-confirm-btn'));
    fireEvent.click(screen.getByTestId('batch-submit-btn'));
    await waitFor(() => expect(screen.getByTestId('batch-child-retry-autumn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('batch-child-retry-autumn'));
    await waitFor(() => expect(screen.getByText(T('monitor.stillActive'))).toBeInTheDocument());
  });
});
