import { expect, test } from 'playwright/test';
import { awaitShellReady, bootstrapMock, defaultWorld, sendChat } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const plan = {
  plan_id: 'sup-browser', state: 'ready', budget_status: 'within',
  budget_max_bytes: null, estimated_total_bytes: 0, budget_acknowledged: false,
  requirement_id: 'tdr-browser', job_id: '', job_attempt: 0, job_status: '', last_error: '',
  parent_plan_id: '', parent_receipt_ref: '', repair_depth: 0, repair_roles: [],
  steps: [{
    role: 'subject', action: 'use_bound', candidate_id: 'ref:browser', channel: 'local',
    source_ref: '', ads_request: {}, cost_estimate: { rows: 1, bytes: 0, latency_ms: 0 },
    alternatives: [], disclosures: [], numeric_stats_qualified: true, outcome: 'pending',
    receipt_ref: '', rows_written: null, user_choice: '', coverage_ratio: 1,
    coverage_verdict: 'full', accepted_gap: false, dedup_key: 'sup-browser:subject',
    step_fp: 'stepfp-browser', fetch_evidence: {},
  }],
};

test('mock browser：任务供给覆盖 → 计划 → 执行 → 分析回流', async ({ page }) => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  const world = defaultWorld();
  await bootstrapMock(page, world);
  await page.route('**/api/v1/task-data-supply/plans?**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true, plan_ids: [], storage_mode: 'memory' }) }));
  await page.route('**/api/v1/task-data-supply/coverage', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      success: true, requirement_id: 'tdr-browser', missing_obligations: [],
      coverage: { roles: [{ role: 'subject', unknown_reasons: [], combined_coverage_ratio: 1,
        combined_coverage_note: 'fixture', evaluations: [{ role: 'subject', candidate_id: 'ref:browser',
        verdict: 'full', spatial_ratio: 1, temporal_verdict: 'ok', gaps: [], disclosures: [],
        completeness: 'verified', fit_for_methods: { numeric_stats: true },
        numeric_stats_qualified: true, license_disclosed: true, candidate_key: 'cand-browser',
        ranking_factors: { channel: 'local', revision_known: true } }] }], method_notes: [] },
      discovery_meta: {},
    }) }));
  await page.route('**/api/v1/task-data-supply/plans', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true, plan, plan_diff: null, storage_mode: 'memory', discovery_meta: {} }) }));
  await page.route('**/api/v1/task-data-supply/plans/sup-browser/execute?**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      success: true, plan_id: plan.plan_id, plan_state: 'completed', results: [],
      plan: { ...plan, state: 'completed', steps: [{ ...plan.steps[0], outcome: 'completed', receipt_ref: 'ref:browser' }] },
    }) }));
  await page.route('**/api/v1/task-data-supply/plans/sup-browser/analysis-return?**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      success: true, return: { schema: 'task-supply-return-v1', plan_id: plan.plan_id,
        requirement_id: plan.requirement_id, parent_receipt_ref: 'ref:task-supply-return-browser',
        supply_ready: true, analysis_ready: true, partial_ready: false, roles: [],
        typed_gaps: [], workflow_bindings: [] },
    }) }));

  await page.goto('/');
  await awaitShellReady(page);
  await sendChat(page, '分析成都学校分布');
  await page.getByRole('tab', { name: /数据/ }).first().click();
  await page.locator('#data-subtab-supply').click();
  await expect(page.getByTestId('task-supply-panel')).toBeVisible();
  await page.getByTestId('tds-bbox').fill('104.0,30.0,105.0,31.0');
  await expect(page.getByTestId('tds-scope-preview')).toBeVisible();
  await page.getByTestId('tds-run-coverage').click();
  await expect(page.getByTestId('tds-candidate-evidence')).toContainText('verified');
  await page.getByTestId('tds-create-plan').click();
  await expect(page.getByTestId('tds-execute')).toBeEnabled();
  await page.getByTestId('tds-execute').click();
  await expect(page.getByTestId('tds-plan-state')).toContainText('已完成');
  await page.getByTestId('tds-analysis-return').click();
  await expect(page.getByTestId('tds-readiness')).toContainText('true');
});
