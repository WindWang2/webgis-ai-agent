/**
 * Journey 102 — 决策辅助与自愈观测面板（ADR-0366 组 C）：pi-observability
 * 新三块的 UI 契约。
 *
 * stub GET /sessions/{id}/pi-observability 回决策辅助触发观测（原因码）、
 * 直呼面计数（vendor directCallError 应答不经宿主遥测的诚实口径）、catalog
 * 自愈计数；打开属主会话后面板卡应渲染三行且数字与 stub 一致。
 *
 * registry 注册 1 行（本文件，插在 j92 行之前）。
 */
import { test, expect } from 'playwright/test';
import {
  awaitShellReady,
  defaultWorld,
  seedAuthUser,
} from '../helpers/bootstrap';
import { installJourneyStubs } from '../fixtures/api-stubs';
import { MODE } from '../helpers/mode';

const SESSION_ID = 's-j102';

function observabilityStub() {
  return {
    session_id: SESSION_ID,
    provider_health: {},
    strict_fallback: { available: true, fallbacks_observed: 0 },
    provider_switch: { available: true, session_count: 0, total: 0 },
    usage_summary: { available: true, totals: {}, cost_total_micro_usd: 1234, cost_source: 'estimated', turns_recorded: 2 },
    cache_hit_rate: { state: 'unknown', rate: null },
    continuation_checkpoint: { available: false, status: 'absent' },
    tool_budget: { available: false, reason: 'measurement_unavailable' },
    decision_assist: {
      available: true,
      totals: {
        total: 19,
        applied: 1,
        by_status: { rejected: 17, accepted: 2 },
        by_reason: { not_applicable: 15, accepted: 2, low_confidence: 1, unknown_choice: 1 },
        latency_p50_ms: 0,
        latency_p95_ms: 30,
      },
      session_observations: 2,
      session_tokens_total: 14,
    },
    direct_call_surface: {
      available: true,
      counters: { proxy_wrapped: 41, direct_surface: 7, invalid_tool_name: 2, composition_rejected: 1 },
    },
    catalog_selfheal: {
      available: true,
      counters: { catalog_heal_triggered: 2, catalog_heal_respawned: 1, catalog_heal_failed: 0, catalog_heal_cooldown_skipped: 1 },
      session_audit_events: [
        { kind: 'catalog_heal_worker_missing', turn_id: 'turn-j102', detail: { model: 'webgis-default' } },
      ],
    },
  };
}

test('j102: 观测面板渲染决策触发、直呼面与自愈计数', async ({ page }) => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  await seedAuthUser(page);
  const world = defaultWorld();
  world.sessionDetail = {
    session_id: SESSION_ID,
    title: '观测面板旅程会话',
    messages: [
      { role: 'user', content: '分析这批网格数据', created_at: '2026-12-30T09:00:00Z' },
      { role: 'assistant', content: '分析完成。', created_at: '2026-12-30T09:01:00Z' },
    ],
  };
  await installJourneyStubs(page.context(), world);
  await page.route(
    /\/api\/v1\/chat\/sessions\/s-j102\/pi-observability(\?|$)/,
    (route) => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify(observabilityStub()) }),
  );

  await page.goto('/');
  await awaitShellReady(page);
  const listing = page.waitForResponse(
    (r) => r.request().method() === 'GET' && new URL(r.url()).pathname === '/api/v1/chat/sessions',
  );
  await page.getByRole('button', { name: '历史记录', exact: true }).click();
  const listed = await listing;
  expect(listed.status()).toBe(200);
  const drawer = page.locator('[role="dialog"][aria-labelledby="history-drawer-title"]');
  await drawer.getByRole('listitem').first().getByRole('button').first().click();
  await expect(drawer).not.toBeVisible();

  // 面板卡折叠态 → 先展开（真实 button，aria-expanded），再断言三行观测。
  const toggle = page.getByRole('button', { name: /Pi 运行时/ }).first();
  await expect(toggle).toBeVisible();
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') {
    await toggle.click();
  }
  const runtime = page.locator('[data-testid="pi-observability-runtime"]');
  await expect(runtime).toBeVisible();
  await expect(runtime).toContainText('决策辅助：共 19 次（采纳 1）');
  await expect(runtime).toContainText('not_applicable×15');
  await expect(runtime).toContainText('代理包装 41');
  await expect(runtime).toContainText('catalog 自愈：触发 2');
});
