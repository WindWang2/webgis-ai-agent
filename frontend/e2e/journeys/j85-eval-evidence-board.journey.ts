/**
 * Journey 85 — 评估证据看板（ADR-0350）。
 *
 * 旅程面：真实对话链路建立会话 → 评估证据看板在会话面板出现 → 五级阶梯
 * 同时呈现 pass/fail/not_evaluated，未评估项披露机器可读缺失原因 → 原生
 * SVG 规则视觉评审五项检查在场且键盘可聚焦 → 100/80 分归一状态不编造。
 * mock 档：两个只读 eval-evidence 端点均由旅程内联契约回放。
 */
import { test, expect } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  sendChat,
  awaitShellReady,
} from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SID = 's-j85';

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

function check(
  checkId: string,
  status: 'pass' | 'fail' | 'not_evaluated',
  metric: Record<string, unknown>,
) {
  return {
    check_id: checkId,
    status,
    metric,
    threshold: { required: true },
    detail: `${checkId} detail`,
    missing: status === 'not_evaluated' ? ['rendered_pixels'] : [],
  };
}

const evalEvidence = {
  schema_version: 'eval_evidence.v1',
  session_id: SID,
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
    turn_id: 'turn-j85-1',
    status: 'pass',
    steps_total: 1,
    steps_succeeded: 1,
    steps_failed: 0,
    steps_with_evidence: 1,
    missing: [],
    evidence_refs: ['ref:artifact'],
  }],
  products: [{
    product_ref: 'fp-j85-current',
    status: 'failed',
    visual_slice_evaluated: true,
    normalization_cap_lifted: true,
    total_score: 76,
    total_score_max: 100,
    missing: [],
  }],
};

const visualEvidence = {
  schema_version: 'visual_rule_evidence.v1',
  session_id: SID,
  product_ref: 'fp-j85-current',
  source: 'rule_visual_judge',
  status: 'evaluated',
  reason: 'visual_rules_determinate',
  score_20_max: 16,
  missing: [],
  visual_slice_evaluated: true,
  normalization_cap_lifted: true,
  checks: [
    check('legend_presence', 'pass', { legend_count: 1 }),
    check('scale_north_presence', 'fail', { scale_bar_present: false, north_arrow_present: true }),
    check('labels_within_frame', 'pass', { out_of_frame_labels: 0 }),
    check('text_contrast', 'pass', { min_contrast_ratio: 4.8 }),
    check('layer_reference_coverage', 'pass', { covering_data_layers: 0 }),
  ],
};

test.describe('journey-85 评估证据看板 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('打开看板 → 五级证据 + 未评估缺失原因 + SVG 视觉逐项结果', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const evidenceRequests: string[] = [];
    await page.route(new RegExp(`/api/v1/sessions/${SID}/eval-evidence$`), (route) => {
      evidenceRequests.push('ladder');
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(evalEvidence),
      });
    });
    await page.route(new RegExp(`/api/v1/sessions/${SID}/eval-evidence/visual/current$`), (route) => {
      evidenceRequests.push('visual');
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(visualEvidence),
      });
    });

    const world = defaultWorld();
    world.pushChat(analysisTurn({
      sessionId: SID,
      taskId: 't-j85',
      summary: '制图评估证据已生成。',
    }));
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '查看这张地图的评估证据');

    const toggle = page.getByTestId('eval-evidence-toggle');
    await expect(toggle).toBeVisible({ timeout: 30_000 });
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await toggle.click();
    const board = page.getByTestId('eval-evidence-board');
    await expect(board).toBeVisible({ timeout: 30_000 });
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect.poll(() => evidenceRequests.includes('ladder') && evidenceRequests.includes('visual')).toBe(true);

    await expect(page.getByTestId('eval-level-execution_validity')).toHaveAttribute('data-status', 'pass');
    await expect(page.getByTestId('eval-level-cartographic_quality')).toHaveAttribute('data-status', 'fail');
    const l5 = page.getByTestId('eval-level-goal_satisfaction');
    await expect(l5).toHaveAttribute('data-status', 'not_evaluated');
    await expect(l5).toContainText('analysis:poi.query:row_absent');

    const product = page.getByTestId('eval-product-summary');
    await expect(product).toHaveAttribute('data-cap', 'lifted');
    await expect(product).toContainText('76/100');

    const svg = page.getByTestId('visual-rule-svg');
    await expect(svg).toBeVisible();
    await expect(svg).toHaveAttribute('role', 'img');
    await expect(svg).toHaveAttribute('tabindex', '0');
    await expect(page.getByTestId('visual-rule-check-legend_presence')).toHaveAttribute('data-status', 'pass');
    await expect(page.getByTestId('visual-rule-check-scale_north_presence')).toHaveAttribute('data-status', 'fail');
    await expect(page.getByTestId('visual-rule-check-layer_reference_coverage')).toHaveAttribute('data-status', 'pass');
    await svg.focus();
    await expect(svg).toBeFocused();

    await board.screenshot({ path: '../docs/assets/adr-0350-eval-evidence-board.png' });
    expect(pageErrors).toEqual([]);
  });
});
