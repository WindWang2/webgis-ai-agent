/** Journey 87 — 跨功能全链路一：从对话到发布。
 * 对话制图产物落层 → 宿主自动取景 ACK/运行时回执 → 评估证据看板（各级
 * 证据 + 一个未评估项）→ 同一图集作业进入评审并由两位评审者会签批准 →
 * 发布。mock 档：对话 SSE、eval-evidence、atlas/approval API 均为确定性
 * 旅程内联 stub；不断言像素。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';
import { sse } from '../fixtures/sse';

const SESSION_ID = 's-j87';
const REVISION = 7;
const NOW = '2026-12-18T00:00:00Z';
const JOB_ID = 'job-atlas-87';

const MAPSPEC = {
  version: '2',
  sources: { districts: { type: 'geojson', ref_id: 'ref:j87-districts', data: {
    type: 'FeatureCollection', features: [
      { type: 'Feature', properties: { name: '一区', value: 12 },
        geometry: { type: 'Point', coordinates: [104.04, 30.64] } },
      { type: 'Feature', properties: { name: '二区', value: 31 },
        geometry: { type: 'Point', coordinates: [104.18, 30.76] } },
    ],
  } } },
  layers: [{ id: 'district-product', name: '对话制图产物', source: 'districts', type: 'circle',
    visible: true,
    paint: { 'circle-radius': 8, 'circle-color': '#2563eb' },
    legend_spec: { type: 'graduated', field: 'value', breaks: [0, 10, 20, 30, 40],
      palette: 'Blues', palette_colors: ['#eff6ff', '#bfdbfe', '#60a5fa', '#1d4ed8'] } }],
  layout: { components: [{ id: 'legend-main', type: 'legend', enabled: true }] },
  view: { center: [104.1, 30.7], zoom: 10, framed: true },
};

const PRODUCT_RESULT = {
  success: true, status: 'finalized', mutation_revision: REVISION,
  layers: [{ layer_id: 'district-product', ref: 'ref:j87-districts' }],
  command: 'zoom_to_bbox', action_id: 'ma-j87',
  params: { bbox: [104.04, 30.64, 104.18, 30.76], padding: 60, auto_framing: true },
  auto_framing: { issued: true, command: 'zoom_to_bbox',
    bbox: [104.04, 30.64, 104.18, 30.76], padding: 60 },
};

function productTurn(): string {
  return [
    sse('session', { session_id: SESSION_ID }),
    sse('task_start', { task_id: 't-j87-product', session_id: SESSION_ID }),
    sse('step_result', { task_id: 't-j87-product', step_id: 'sr-j87-product', tool: 'webgis_map_product',
      mutation_revision: REVISION, mapspec: MAPSPEC, result: PRODUCT_RESULT }),
    sse('map_finalization', { session_id: SESSION_ID, status: 'complete',
      viewport_status: 'ok', result_bbox: [104.04, 30.64, 104.18, 30.76] }),
    sse('token', { content: '制图产物已落层，评估证据与发布材料已就绪。' }),
    sse('task_complete', { task_id: 't-j87-product', mutation_revision: REVISION, mapspec: MAPSPEC }),
    'data: [DONE]\n\n',
  ].join('');
}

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
    evidence_refs: status === 'pass' ? ['ref:j87-artifact'] : [],
    details: {},
  };
}

const evalEvidence = {
  schema_version: 'eval_evidence.v1',
  session_id: SESSION_ID,
  granularity: 'product',
  turn_id: 't-j87-product',
  levels: [
    level('execution_validity', 1, 'pass'),
    level('map_state_validity', 2, 'pass'),
    level('cartographic_structural_validity', 3, 'pass'),
    level('cartographic_quality', 4, 'fail'),
    level('goal_satisfaction', 5, 'not_evaluated', ['goal:atlas_publish:not_observed']),
  ],
  turns: [{
    turn_id: 't-j87-product', status: 'pass', steps_total: 1, steps_succeeded: 1,
    steps_failed: 0, steps_with_evidence: 1, missing: [], evidence_refs: ['ref:j87-artifact'],
  }],
  products: [{
    product_ref: 'fp-j87-current', status: 'failed', visual_slice_evaluated: true,
    normalization_cap_lifted: true, total_score: 76, total_score_max: 100, missing: [],
  }],
};

const visualEvidence = {
  schema_version: 'visual_rule_evidence.v1',
  session_id: SESSION_ID,
  product_ref: 'fp-j87-current',
  source: 'rule_visual_judge',
  status: 'evaluated',
  reason: 'visual_rules_determinate',
  score_20_max: 16,
  missing: [],
  visual_slice_evaluated: true,
  normalization_cap_lifted: true,
  checks: [
    { check_id: 'legend_presence', status: 'pass', metric: { legend_count: 1 }, threshold: { required: true }, detail: 'legend present', missing: [] },
    { check_id: 'scale_north_presence', status: 'fail', metric: { scale_bar_present: false, north_arrow_present: true }, threshold: { required: true }, detail: 'scale absent', missing: [] },
    { check_id: 'labels_within_frame', status: 'pass', metric: { out_of_frame_labels: 0 }, threshold: { required: true }, detail: 'labels ok', missing: [] },
  ],
};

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
    { sheet_id: 'A-01', row: 0, col: 0, bounds: [104.0, 30.6, 104.1, 30.7], disabled: false, bearing_deg: null, page_number: 2 },
    { sheet_id: 'A-02', row: 0, col: 1, bounds: [104.1, 30.6, 104.2, 30.7], disabled: false, bearing_deg: null, page_number: 3 },
    { sheet_id: 'B-01', row: 1, col: 0, bounds: [104.0, 30.5, 104.1, 30.6], disabled: false, bearing_deg: null, page_number: 4 },
    { sheet_id: 'B-02', row: 1, col: 1, bounds: [104.1, 30.5, 104.2, 30.6], disabled: false, bearing_deg: null, page_number: 5 },
  ],
};

function approvalAt(status: string, events: Array<Record<string, unknown>>) {
  return { success: true, approval: { job_id: JOB_ID, approval_status: status, events } };
}

test.describe('journey-87 对话到发布跨功能链路 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('对话产物落层 → 自动取景回执 → 评估证据 → 两位评审者会签批准 → 发布', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    world.sessionDetail.session_id = SESSION_ID;
    world.chatScript.push(productTurn());
    const mapState = world.mapState.map_state as unknown as Record<string, unknown>;
    mapState.mapspec = MAPSPEC;
    mapState._cartographic_mutation_revision = REVISION;
    mapState._current_cartographic_fingerprint = 'j87-fingerprint';
    await bootstrapMock(page, world);

    // 工作台 HUD 持久化是后台自治写路，不是本旅程断言面；必须确定性
    // 应答，避免未命中产品 API 时浏览器输出 retry/fetch 噪声被误读为翻转。
    await page.route(new RegExp(`/api/v1/chat/sessions/${SESSION_ID}/mapspec/mutations$`), async (route) => {
      const body = route.request().postDataJSON() as { intent?: string };
      if (!String(body.intent ?? '').startsWith('patch_workbench')) {
        return route.fulfill({ status: 500, contentType: 'application/json',
          body: JSON.stringify({ detail: 'unexpected non-workbench mutation in j87' }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ status: 'ok', mutation_revision: REVISION, mapspec: MAPSPEC }) });
    });

    // ── 自动取景 ACK 与运行时收口事实（j84 同契约）─────────────────
    const acks: Array<Record<string, unknown>> = [];
    await page.route(new RegExp(`/api/v1/chat/sessions/${SESSION_ID}/map-action-ack$`), async (route) => {
      const body = route.request().postDataJSON() as { acks?: Array<Record<string, unknown>> };
      acks.push(...(body.acks ?? []));
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ accepted: acks.length, duplicates: 0 }) });
    });
    await page.route(new RegExp(`/api/v1/chat/sessions/${SESSION_ID}/runtime$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SESSION_ID,
        continuation: { turn_closing: {
          turn_id: 't-j87-product', auto_framing_executed: true, closing_exempt_used: 0,
          expression_repair_triggered: false,
          auto_framing: { issued: true, executed: true, command: 'zoom_to_bbox',
            action_id: 'ma-j87', bbox: PRODUCT_RESULT.params.bbox,
            receipt: { status: 'succeeded' } },
        } },
      }) }));

    // ── 评估证据看板两个只读端点（j85 同契约）──────────────────────
    const evidenceRequests: string[] = [];
    await page.route(new RegExp(`/api/v1/sessions/${SESSION_ID}/eval-evidence$`), (route) => {
      evidenceRequests.push('ladder');
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(evalEvidence) });
    });
    await page.route(new RegExp(`/api/v1/sessions/${SESSION_ID}/eval-evidence/visual/current$`), (route) => {
      evidenceRequests.push('visual');
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(visualEvidence) });
    });

    // ── 图集提交 / 详情 / 索引图（j81 同挂载路径）──────────────────
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-grid$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm', scale: 50000,
        coverage_ok: true, disclosures: [], sheets: INDEX_SOURCE.sheets,
      }) }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SUBMIT_RESPONSE) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        job: { status: 'completed', kind: 'atlas_export' },
        pages: [], artifacts: {}, index_map_source: INDEX_SOURCE,
      }) }));

    // ── 两位评审者会签的有状态审批面（无委派，阈值 2）──────────────
    let approvalStatus = 'draft';
    let required = 0;
    const approvalEvents: Array<Record<string, unknown>> = [];
    const approvals: Array<{ reviewer: string; delegated_by: string | null; detail: string; created_at: string }> = [];
    const countersignBody = () => ({
      countersign_mode: required >= 2,
      domain: 'atlas',
      target_id: 'appr-j87',
      required_approvals: required,
      approval_count: approvals.length,
      outstanding: Math.max(0, required - approvals.length),
      threshold_reached: required >= 2 && approvals.length >= required,
      approvals,
      delegations: [],
    });
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/countersign$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, progress: countersignBody() }) }));
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) }));
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/(submit|approve|publish)$`), async (route) => {
      const action = route.request().url().split('/').pop() ?? '';
      const body = (route.request().postDataJSON() ?? {}) as { countersign_required?: number };
      if (action === 'submit') {
        required = Number(body.countersign_required ?? 0);
        approvalStatus = 'review';
        approvalEvents.push({ action: 'submit', actor: 'u-j87-author', from_status: 'draft',
          to_status: 'review', detail: 'countersign_required=2', created_at: NOW });
        return route.fulfill({ status: 201, contentType: 'application/json',
          body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
      }
      if (action === 'approve') {
        const reviewer = approvals.length === 0 ? 'u-j87-reviewer-a' : 'u-j87-reviewer-b';
        approvals.push({ reviewer, delegated_by: null, detail: 'approve', created_at: NOW });
        if (approvals.length >= required && required >= 2) {
          approvalStatus = 'approved';
          approvalEvents.push({ action: 'approve', actor: reviewer, from_status: 'review',
            to_status: 'approved', detail: 'countersign threshold reached', created_at: NOW });
        } else {
          approvalEvents.push({ action: 'approve', actor: reviewer, from_status: 'review',
            to_status: 'review', detail: 'countersign 1/2', created_at: NOW });
        }
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
      }
      if (approvalStatus !== 'approved') {
        return route.fulfill({ status: 409, contentType: 'application/json',
          body: JSON.stringify({ code: 'atlas_approval_countersign_insufficient', message: 'gate' }) });
      }
      approvalStatus = 'published';
      approvalEvents.push({ action: 'publish', actor: 'u-j87-author', from_status: 'approved',
        to_status: 'published', detail: 'qa_gates=8/8 passed', created_at: NOW });
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(approvalAt(approvalStatus, approvalEvents)) });
    });

    await page.goto('/');
    await awaitShellReady(page);

    // ① 对话制图产物落层：step_result 驱动命令桥，宿主自动取景 ACK。
    await sendChat(page, '把成都区县供需图做成可发布图集');
    await expect.poll(() => acks.find((ack) => ack.action_id === 'ma-j87')?.status,
      { timeout: 30_000 }).toBe('succeeded');
    const ack = acks.find((row) => row.action_id === 'ma-j87');
    expect(ack?.command).toBe('zoom_to_bbox');
    expect((ack?.requested as { bbox?: number[] })?.bbox).toEqual([104.04, 30.64, 104.18, 30.76]);
    const runtime = await page.evaluate(async (sessionId) => {
      const response = await fetch(`/api/v1/chat/sessions/${sessionId}/runtime`);
      return response.json();
    }, SESSION_ID) as { continuation?: { turn_closing?: { auto_framing_executed?: boolean;
      auto_framing?: { receipt?: { status?: string } } } } };
    expect(runtime.continuation?.turn_closing?.auto_framing?.receipt?.status).toBe('succeeded');
    expect(runtime.continuation?.turn_closing?.auto_framing_executed).toBe(true);

    // ② 评估证据看板：五个层级同屏，一个未评估项披露缺失原因。
    const toggle = page.getByTestId('eval-evidence-toggle');
    await expect(toggle).toBeVisible({ timeout: 30_000 });
    await toggle.click();
    await expect(page.getByTestId('eval-evidence-board')).toBeVisible({ timeout: 30_000 });
    await expect.poll(() => evidenceRequests.includes('ladder') && evidenceRequests.includes('visual')).toBe(true);
    await expect(page.getByTestId('eval-level-execution_validity')).toHaveAttribute('data-status', 'pass');
    await expect(page.getByTestId('eval-level-map_state_validity')).toHaveAttribute('data-status', 'pass');
    await expect(page.getByTestId('eval-level-cartographic_structural_validity')).toHaveAttribute('data-status', 'pass');
    await expect(page.getByTestId('eval-level-cartographic_quality')).toHaveAttribute('data-status', 'fail');
    const unevaluated = page.getByTestId('eval-level-goal_satisfaction');
    await expect(unevaluated).toHaveAttribute('data-status', 'not_evaluated');
    await expect(unevaluated).toContainText('goal:atlas_publish:not_observed');
    await expect(page.getByTestId('eval-product-summary')).toContainText('76/100');

    // ③ 同一产品进入图集链路：恢复会话 → 制图模式 → 网格分幅提交。
    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();
    await page.getByTestId('grid-bbox-w').fill('104.0');
    await page.getByTestId('grid-bbox-s').fill('30.5');
    await page.getByTestId('grid-bbox-e').fill('104.2');
    await page.getByTestId('grid-bbox-n').fill('30.7');
    await expect(page.getByTestId('grid-preview-summary')).toContainText('4 幅', { timeout: 15_000 });
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('atlas-job-extras')).toBeVisible({ timeout: 30_000 });

    // ④ 会签审批：两位不同评审者依次批准，2/2 后才可发布。
    await page.getByTestId('atlas-approval-load').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('草稿', { timeout: 30_000 });
    await page.getByTestId('atlas-approval-countersign-required').fill('2');
    await page.getByTestId('atlas-approval-submit').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('评审中', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-countersign-progress')).toContainText('0/2', { timeout: 30_000 });

    await page.getByTestId('atlas-approval-approve').click();
    await expect(page.getByTestId('atlas-countersign-progress')).toContainText('1/2', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('评审中', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-publish')).toBeDisabled({ timeout: 30_000 });

    await page.getByTestId('atlas-approval-approve').click();
    await expect(page.getByTestId('atlas-countersign-progress')).toContainText('2/2', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('已批准', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-countersign-approval-0')).toContainText('reviewer-a', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-countersign-approval-1')).toContainText('reviewer-b', { timeout: 30_000 });

    await page.getByTestId('atlas-approval-publish').click();
    await expect(page.getByTestId('atlas-approval-status')).toHaveText('已发布', { timeout: 30_000 });
    await expect(page.getByTestId('atlas-approval-timeline')).toContainText('qa_gates=8/8 passed');

    expect(approvals.map((row) => row.reviewer)).toEqual(['u-j87-reviewer-a', 'u-j87-reviewer-b']);
    expect(pageErrors).toEqual([]);
  });
});
