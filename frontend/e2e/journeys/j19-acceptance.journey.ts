/**
 * Journey — 成图验收（GOAL-20261128-03）：分层四态面板的真实浏览器旅程。
 *
 * REAL-ONLY：真实认证（loginViaApi）→ 真实后端
 * `GET /api/v1/chat/sessions/{sid}/cartography-acceptance` → 真实 UI
 * （项目资产 → 质量tab → AcceptancePanel）。与 Pi 工具
 * `webgis_map_acceptance_inspect` 同一服务面。
 *
 * 前置（runner 注入，缺失则显式 skip 并给出理由，绝不静默绿）：
 *   E2E_ACCEPTANCE_SESSION_ID  该 owner 拥有的活动会话（有已渲染地图）
 *
 * 断言的是「验收事实呈现」，不替代服务端证据链测试
 * （tests/cartography/test_acceptance_journeys.py + 端点回归）；
 * map 未渲染时面板必须如实显示 unknown，不得伪造 verified。
 */
import { test, expect } from 'playwright/test';
import { loginViaApi, awaitShellReady } from '../helpers/bootstrap';
import { API_ORIGIN, MODE, REAL_ONLY_REASON } from '../helpers/mode';

const SESSION_ID = process.env.E2E_ACCEPTANCE_SESSION_ID ?? '';

test.describe('journey 成图验收面板', () => {
  test('real：验收投影经真实后端驱动面板（owner-only + 分层四态）', async ({ page }) => {
    test.skip(MODE !== 'real', REAL_ONLY_REASON);
    test.skip(!SESSION_ID,
      'acceptance journey requires E2E_ACCEPTANCE_SESSION_ID');

    const token = await loginViaApi(page);
    const headers = { Authorization: `Bearer ${token}` };

    // 1) 服务端验收投影可读（owner-only 端点先经 API 断言，再进 UI）。
    const resp = await page.request.get(
      `${API_ORIGIN}/api/v1/chat/sessions/${encodeURIComponent(SESSION_ID)}/cartography-acceptance`,
      { headers },
    );
    expect(resp.ok(), `acceptance failed: ${resp.status()}`).toBeTruthy();
    const body = await resp.json();
    expect(body.report.schema_version).toBe('cartography_acceptance.v1');
    expect(body.report.summary).toHaveProperty('blocking');

    // 2) 真实 UI：shell → 项目资产 → 质量tab → AcceptancePanel。
    await page.goto('/');
    await awaitShellReady(page);
    // GOAL-20261129-04：shell 的 tab 文本渲染在 aria-hidden span 内，
    // hasText 匹配不到（随 shell 演进的旅程失配）—— 改用可访问名定位。
    // 面板的 sessionId = 工作台活动会话 —— 先经历史记录把活动会话对齐
    // E2E_ACCEPTANCE_SESSION_ID（nightly lane 同一路径，真实 UI 交互）。
    await page.getByRole('button', { name: '历史记录' }).click();
    const sessionItem = page.getByRole('button', { name: /chengdu-journey/ }).first();
    await expect(sessionItem).toBeVisible({ timeout: 15_000 });
    await sessionItem.click();
    await page.getByRole('tab', { name: '项目' }).click();
    // 项目上下文：资产区（含质量tab）在活动项目就绪后渲染。
    const projectSelect = page.getByRole('combobox', { name: '当前项目' });
    if (await projectSelect.count()) {
      const current = await projectSelect.inputValue().catch(() => '');
      if (!current) {
        await projectSelect.selectOption({ label: '成都小学验收旅程' });
      }
    }
    const qualityTab = page.getByRole('tab', { name: /质量|quality/i });
    await qualityTab.click({ timeout: 15_000 });

    // 3) 面板四态词表出现且与后端摘要一致（不互相替代 —— 数字来自
    // 同一投影）。
    const panel = page.locator('section[aria-label="成图验收"]');
    await expect(panel).toBeVisible({ timeout: 20_000 });
    const statusText = await panel.locator('[role="status"]').textContent();
    expect(statusText ?? '').toContain(`${body.report.summary.verified}/${body.report.summary.total}`);
    if (body.report.summary.blocking > 0) {
      await expect(panel.locator('text=阻塞').first()).toBeVisible();
    }
    // 无一键执行：修复事务区存在（GOAL-20261129-04），但 requires_user
    // 候选走两步批准（先「应用」武装，再「确认执行」）—— 未武装前
    // 不存在一键确认按钮，用户批准是结构门槛而非 UI 礼仪。
    const remediation = panel.locator('[data-testid="remediation-section"]');
    await expect(remediation).toBeVisible();
    expect(
      await remediation.locator('button', { hasText: /确认执行|confirm apply/i }).count(),
    ).toBe(0);
  });
});
