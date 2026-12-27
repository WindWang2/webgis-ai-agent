/**
 * F358 回归：提交体绑定用户确认的那一份预览（confirm A execute A）。
 *
 * 此前 doSubmit 只发 buildRequest()（不带预览指纹 / 解析版本），服务端
 * /submit 重新 build_plan —— 预览到提交之间模型包发新版 / 同名输入被替换，
 * 重算结果直接执行（确认 A 执行 B）。
 *
 * 契约：
 * - submit 请求体携带 plan.fingerprint 与 plan.package.version；
 * - 服务端 409（PLAN_FINGERPRINT_MISMATCH / PACKAGE_VERSION_CHANGED）→ 预览与
 *   确认一并作废（陈旧确认不可重试），提示用户重新预览。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { clearAuth, setAuth } from '@/lib/auth/tokenStore';
import { BatchRunPanel } from './batch-run-panel';
import type { BatchPlanResponse } from '@/lib/api/batch-runs';

let calls: Array<{ method: string; path: string; body: Record<string, unknown> }> = [];
let routes: Array<{ method: string; path: string; status: number; body: unknown }> = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
    if (body) calls.push({ method, path: url.pathname, body });
    const route = routes.find((r) => r.method === method && url.pathname === r.path);
    if (!route) {
      // 未登记路由（如监控轮询）按 404 回包 —— 不让测试因轮询噪声中断。
      return new Response(JSON.stringify({ detail: 'not found' }), {
        status: 404, headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify(route.body), {
      status: route.status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

const T = (key: string, params?: Record<string, string | number>) =>
  defaultTranslator(`batchRuns.${key}`, params);

const VALID_LIST = [
  'spring,{"threshold":0.3},{"ndvi":"ref:ndvi_a"},{"season":"spring"}',
  'autumn,{"threshold":0.5},{"ndvi":"ref:ndvi_b"},{"season":"autumn"}',
].join('\n');

const PLAN_FINGERPRINT = 'f3a9c1d2b5e74086a1c3d9e2f6b84021';
const PLAN_VERSION = '1.0.0';

const planFixture: BatchPlanResponse = {
  fingerprint: PLAN_FINGERPRINT,
  package: { package_id: 'pkg-1', version: PLAN_VERSION, fingerprint: 'b'.repeat(32), published: true },
  counts: { children: 2, preview_truncated: false },
  budget: { max_concurrency: 2, deadline_per_child_s: 60, failure_policy: 'continue_independent' },
  data_demand: [],
  children_preview: [
    { key: 'spring', param_values: { threshold: 0.3 }, labels: { season: 'spring' }, input_bindings: { ndvi: 'ref:ndvi_a' }, param_errors: [], status: 'planned' },
    { key: 'autumn', param_values: { threshold: 0.5 }, labels: { season: 'autumn' }, input_bindings: { ndvi: 'ref:ndvi_b' }, param_errors: [], status: 'planned' },
  ],
  warnings: [],
  summary_plan: { fields: [], region_disjoint: true, cross_child_sum_allowed: true },
  zero_write: true,
};

function planRoutes(): Array<{ method: string; path: string; status: number; body: unknown }> {
  return [
    { method: 'POST', path: '/api/v1/batch-runs/plan', status: 200, body: planFixture },
  ];
}

async function fillFormAndConfirm() {
  render(<BatchRunPanel ownerToken="tok" sessionId="sess-a" />);
  fireEvent.change(screen.getByTestId('batch-model-slug'), { target: { value: 'ndvi_stats' } });
  fireEvent.change(screen.getByTestId('batch-project-id'), { target: { value: 'proj-1' } });
  fireEvent.change(screen.getByTestId('batch-child-list'), { target: { value: VALID_LIST } });
  fireEvent.click(screen.getByTestId('batch-preview-btn'));
  await waitFor(() => expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument());
  fireEvent.click(screen.getByTestId('batch-confirm-btn'));
  await waitFor(() => expect(screen.getByTestId('batch-submit-btn')).toBeEnabled());
}

beforeEach(() => {
  setAuth(
    { accessToken: 'jwt-f358-token', refreshToken: null },
    { id: 'user-f358', username: 'tester', role: 'user' },
  );
  calls = [];
  routes = planRoutes();
  stubFetch();
});

afterEach(() => {
  clearAuth();
  vi.unstubAllGlobals();
});

describe('BatchRunPanel — F358 预览绑定提交', () => {
  it('submit 请求体携带预览的 plan_fingerprint 与 package_version', async () => {
    routes = [
      ...planRoutes(),
      {
        method: 'POST', path: '/api/v1/batch-runs/submit', status: 200,
        body: {
          success: true, job_id: 'job-f358', status: 'queued', idempotent_reuse: false,
          plan_fingerprint: PLAN_FINGERPRINT, children_total: 2, message: 'ok',
          poll_url: '/api/v1/batch-runs/job-f358', cancel_url: '/api/v1/tasks/jobs/job-f358',
        },
      },
    ];
    await fillFormAndConfirm();
    fireEvent.click(screen.getByTestId('batch-submit-btn'));
    await waitFor(() => expect(screen.getByTestId('batch-submit-result')).toBeInTheDocument());

    const submit = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/submit');
    expect(submit).toBeDefined();
    expect(submit?.body['plan_fingerprint']).toBe(PLAN_FINGERPRINT);
    expect(submit?.body['package_version']).toBe(PLAN_VERSION);
    // plan 请求不携带绑定字段（绑定只属于 submit）。
    const plan = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/batch-runs/plan');
    expect(plan?.body['plan_fingerprint']).toBeUndefined();
    expect(plan?.body['package_version']).toBeUndefined();
  });

  it.each([
    ['PLAN_FINGERPRINT_MISMATCH'],
    ['PACKAGE_VERSION_CHANGED'],
  ])('服务端 409 %s → 预览与确认作废、提交禁用、提示重新预览', async (code) => {
    routes = [
      ...planRoutes(),
      {
        method: 'POST', path: '/api/v1/batch-runs/submit', status: 409,
        body: { code, message: 'plan changed since preview' },
      },
    ];
    await fillFormAndConfirm();
    fireEvent.click(screen.getByTestId('batch-submit-btn'));

    await waitFor(() => expect(screen.getByTestId('batch-plan-stale')).toBeInTheDocument());
    expect(screen.getByTestId('batch-plan-stale')).toHaveTextContent(
      T('submit.planChanged', { code }),
    );
    // 陈旧预览与确认一并作废：计划区消失、提交按钮禁用、没有 job 被建立。
    expect(screen.queryByTestId('batch-plan-result')).not.toBeInTheDocument();
    expect(screen.getByTestId('batch-submit-btn')).toBeDisabled();
    expect(screen.queryByTestId('batch-submit-result')).not.toBeInTheDocument();
    expect(screen.queryByTestId('batch-monitor')).not.toBeInTheDocument();
    // 预览按钮仍可用：用户重新预览即可恢复。
    expect(screen.getByTestId('batch-preview-btn')).toBeEnabled();
  });

  it('非绑定类的 409（如 batch_still_active）走通用错误，不作废预览', async () => {
    routes = [
      ...planRoutes(),
      {
        method: 'POST', path: '/api/v1/batch-runs/submit', status: 409,
        body: { code: 'batch_still_active', message: 'parent still running' },
      },
    ];
    await fillFormAndConfirm();
    fireEvent.click(screen.getByTestId('batch-submit-btn'));

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(
      T('submit.submitFailed', { code: 'batch_still_active' }),
    ));
    expect(screen.queryByTestId('batch-plan-stale')).not.toBeInTheDocument();
    expect(screen.getByTestId('batch-plan-result')).toBeInTheDocument();
  });
});
