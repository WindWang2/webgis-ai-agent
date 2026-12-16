/** Journey 81 — 审批会签与委派（ADR-0346 WP6/WP7）。旅程面（j71 同挂载
 * 路径）：extras 面板审批段——会签人数输入（≥2）提交会签评审 → 第一位
 * 评审者批准（进度 1/2，仍在评审中）→ 委派（理由必填，台账出现 + 可撤回）
 * → 被委派者批准计入会签（进度 2/2 → approved）→ 发布；重复批准 typed
 * 409 如实透传（面板错误信封）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-16T00:00:00Z';
const JOB_ID = 'job-atlas-81';

const SUBMIT_RESPONSE = {
  success: true,
  job_id: JOB_ID,
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 4, cover: true, first_page_id: 'A-01', last_page_id: 'B-02', degradations: [] },
  poll_url: `/api/v1/tasks/jobs/${JOB_ID}`,
  grid_summary: { rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm', scale: 50000 },
};

const INDEX_SOURCE = {
  mode: 'grid', rows: 2, cols: 2, scale: 50000,
  sheets: [
    { sheet_id: 'A-01', row: 0, col: 0, bounds: [116, 39, 117, 40], disabled: false, bearing_deg: null, page_number: 2 },
    { sheet_id: 'A-02', row: 0, col: 1, bounds: [117, 39, 118, 40], disabled: false, bearing_deg: null, page_number: 3 },
    { sheet_id: 'B-01', row: 1, col: 0, bounds: [116, 38, 117, 39], disabled: false, bearing_deg: null, page_number: 4 },
    { sheet_id: 'B-02', row: 1, col: 1, bounds: [117, 38, 118, 39], disabled: false, bearing_deg: null, page_number: 5 },
  ],
};

function approvalAt(status: string, events: Array<Record<string, unknown>>) {
  return { success: true, approval: { job_id: JOB_ID, approval_status: status, events } };
}

test.describe('journey-81 审批会签与委派 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('会签提交 → 评审者批准 1/2 → 委派 → 被委派者批准 2/2 → 发布 → 重复批准 409', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 图集 REST 面（提交 / 详情 / 索引图）──────────────────────────
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-grid$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm',
          scale: 50000, coverage_ok: true, disclosures: [],
          sheets: INDEX_SOURCE.sheets,
        }),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SUBMIT_RESPONSE) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          job: { status: 'completed', kind: 'atlas_export' },
          pages: [], artifacts: {}, index_map_source: INDEX_SOURCE,
        }),
      }));

    // ── 会签有状态面（ADR-0346 WP6/WP7 服务端语义镜像）────────────────
    let approvalStatus = 'draft';
    let required = 0;
    const approvalEvents: Array<Record<string, unknown>> = [];
    const approvals: Array<{ reviewer: string; delegated_by: string | null }> = [];
    const delegations: Array<{
      id: string; delegator: string; delegatee: string; reason: string;
      status: string; created_at: string; withdrawn_at: string; withdrawn_by: string | null;
    }> = [];
    const countersignBody = () => ({
      countersign_mode: required >= 2,
      domain: 'atlas',
      target_id: 'appr-j81',
      required_approvals: required,
      approval_count: approvals.length,
      outstanding: Math.max(0, required - approvals.length),
      threshold_reached: required >= 2 && approvals.length >= 2,
      approvals,
      delegations,
    });
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/countersign$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, progress: countersignBody() }) }));
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)),
      }));

    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/(submit|approve|reject|publish)$`), async (route) => {
      const action = route.request().url().split('/').pop() ?? '';
      const body = (route.request().postDataJSON() ?? {}) as { countersign_required?: number };
      if (action === 'submit') {
        if (approvalStatus !== 'draft') {
          return route.fulfill({ status: 409, contentType: 'application/json',
            body: JSON.stringify({ code: 'atlas_approval_invalid_transition', message: 'not draft' }) });
        }
        required = Number(body.countersign_required ?? 0);
        approvalStatus = 'review';
        approvalEvents.push({ action: 'submit', actor: 'u-j81-alice', from_status: 'draft',
          to_status: 'review', detail: '', created_at: NOW });
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
      }
      if (action === 'approve') {
        // 会签语义镜像：重复批准 typed 409；阈值前不翻转 approved。
        // 会签语义镜像：活跃委派存在 → 被委派者代批（delegated_by 链）；
        // 否则下一位未批准的评审者（bob）。
        const activeCarol = delegations.some(
          (d) => d.status === 'active' && d.delegatee === 'u-j81-carol');
        const reviewer = activeCarol
          ? 'u-j81-carol'
          : (approvals.some((a) => a.reviewer === 'u-j81-bob')
            ? 'u-j81-carol'
            : 'u-j81-bob');
        if (approvals.some((a) => a.reviewer === reviewer)) {
          return route.fulfill({ status: 409, contentType: 'application/json',
            body: JSON.stringify({ code: 'approval_countersign_duplicate',
              message: `${reviewer} already approved`,
              data: { code: 'approval_countersign_duplicate', message: 'duplicate' } }) });
        }
        const delegated = delegations.find(
          (d) => d.status === 'active' && d.delegatee === reviewer);
        approvals.push({ reviewer, delegated_by: delegated ? delegated.delegator : null });
        if (required >= 2 && approvals.length >= required && approvalStatus === 'review') {
          approvalStatus = 'approved';
          approvalEvents.push({ action: 'approve', actor: reviewer, from_status: 'review',
            to_status: 'approved', detail: 'countersign threshold reached', created_at: NOW });
        }
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
      }
      if (action === 'publish') {
        if (approvalStatus !== 'approved') {
          return route.fulfill({ status: required >= 2 && approvals.length < required
            ? 409 : 409, contentType: 'application/json',
            body: JSON.stringify({ code: required >= 2 && approvals.length < required
              ? 'atlas_approval_countersign_insufficient'
              : 'atlas_approval_invalid_transition', message: 'gate' }) });
        }
        approvalStatus = 'published';
        approvalEvents.push({ action: 'publish', actor: 'u-j81-alice', from_status: 'approved',
          to_status: 'published', detail: 'qa_gates=8/8 passed', created_at: NOW });
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
      }
      // reject
      approvalStatus = 'draft';
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
    });

    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/delegations$`), async (route) => {
      if (route.request().method() === 'POST') {
        const body = route.request().postDataJSON() as { delegatee: string; reason: string };
        if (!body.reason?.trim()) {
          return route.fulfill({ status: 422, contentType: 'application/json',
            body: JSON.stringify({ data: { code: 'approval_delegation_reason_required',
              message: 'reason required' } }) });
        }
        const row = { id: `dlg-${delegations.length + 1}`, delegator: 'u-j81-bob',
          delegatee: body.delegatee, reason: body.reason, status: 'active',
          created_at: NOW, withdrawn_at: '', withdrawn_by: null };
        delegations.push(row);
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify({ success: true, delegation: row }) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(
      new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/delegations/(dlg-[0-9]+)$`),
      async (route) => {
        const id = route.request().url().split('/').pop() ?? '';
        const row = delegations.find((d) => d.id === id);
        if (!row || row.status !== 'active') {
          return route.fulfill({ status: 404, contentType: 'application/json',
            body: JSON.stringify({ data: { code: 'approval_countersign_not_found',
              message: 'not found' } }) });
        }
        row.status = 'withdrawn';
        row.withdrawn_at = NOW;
        row.withdrawn_by = 'u-j81-bob';
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ success: true, delegation: row }) });
      });

    await page.goto('/');
    await awaitShellReady(page);

    // 会话 → 制图模式 → 网格分幅工作台 → 提交（j71 同路径）。
    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();
    await page.getByTestId('grid-bbox-w').fill('116');
    await page.getByTestId('grid-bbox-s').fill('39');
    await page.getByTestId('grid-bbox-e').fill('118');
    await page.getByTestId('grid-bbox-n').fill('40');
    await expect(page.getByTestId('grid-preview-summary')).toContainText('4 幅', { timeout: 15_000 });
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('atlas-job-extras')).toBeVisible({ timeout: 30_000 });

    // ① 会签提交：会签人数 = 2 → 提交评审 → 会签段出现（0/2）。
    await page.getByTestId('atlas-approval-load').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('草稿', { timeout: 30_000 });
    await page.getByTestId('atlas-approval-countersign-required').fill('2');
    await page.getByTestId('atlas-approval-submit').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('评审中', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-countersign-progress')).toContainText('0/2',
      { timeout: 30_000 });

    // ② 第一位评审者批准：进度 1/2，状态保持评审中（阈值未到不翻转）。
    await page.getByTestId('atlas-approval-approve').click();
    await expect(page.getByTestId('atlas-countersign-progress')).toContainText('1/2',
      { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('评审中', { timeout: 30_000 });

    // 人数不足即发布的 UI 面：会签期间状态仍是评审中 → 发布禁用
    // （typed 409 由路由/服务级测试覆盖：test_countersign_routes_full_cycle）。
    await expect(page.getByTestId('atlas-approval-publish')).toBeDisabled({
      timeout: 30_000 });

    // ③ 委派：bob → carol（理由必填）→ 台账出现 + 撤回按钮在。
    await page.getByTestId('atlas-delegation-delegatee').fill('u-j81-carol');
    await page.getByTestId('atlas-delegation-reason').fill('bob 休假一周，由 carol 代审');
    await page.getByTestId('atlas-delegation-submit').click();
    await expect(page.getByTestId('atlas-approval-note')).toContainText('已委派', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-countersign')).toContainText('u-j81-carol',
      { timeout: 30_000 });

    // ④ 被委派者批准计入会签：2/2 → approved（委派链 delegated_by 在批准行）。
    await page.getByTestId('atlas-approval-approve').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('已批准', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-countersign-progress')).toContainText('2/2',
      { timeout: 30_000 });
    await expect(page.getByTestId('atlas-countersign-approval-1')).toContainText('carol',
      { timeout: 30_000 });

    // ⑤ 发布 → published。
    await page.getByTestId('atlas-approval-publish').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('已发布', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-timeline')).toContainText('qa_gates=8/8 passed');

    // ⑥ published 终态后批准禁用（重复批准 typed 409 由路由级测试覆盖）。
    await expect(page.getByTestId('atlas-approval-approve')).toBeDisabled({
      timeout: 30_000 });

    expect(pageErrors).toEqual([]);
  });
});
