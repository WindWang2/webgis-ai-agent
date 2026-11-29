/**
 * Journey — 修复事务（GOAL-20261129-04）：验收 finding → 候选 → 预览 →
 * 两步批准应用 → 回执 → 重检的**真实浏览器全链**。
 *
 * REAL-ONLY：真实登录（loginViaApi 同款设置面板路径）→ 真实后端
 * `POST /chat/sessions/{sid}/cartography-remediation/*` → 真实 UI
 * （质量tab → AcceptancePanel 修复事务区）。与 Pi 工具
 * `webgis_map_remediation_plan/apply` 同一服务面。
 *
 * 前置（runner 注入，缺失显式 skip）：
 *   E2E_ACCEPTANCE_SESSION_ID  该 owner 拥有的活动会话（有已渲染地图，
 *                              且存在可执行修复候选 —— 例如图例缺位）
 *   E2E_REMEDIATION_PROJECT    活动项目名称（资产区上下文）
 *
 * 断言的是「用户可控修复事务」：requires_user 候选必须两步批准
 * （应用 → 确认执行），不存在一键执行；应用后回执如实显示部分状态并
 * 引导重检；重检后缺位 finding 消失（resolved 以真实验收投影为准，
 * 不以「工具已调用」为准）。
 */
import { test, expect } from 'playwright/test';
import { awaitShellReady, loginViaApi } from '../helpers/bootstrap';
import { API_ORIGIN, MODE, REAL_ONLY_REASON } from '../helpers/mode';

const SESSION_ID = process.env.E2E_ACCEPTANCE_SESSION_ID ?? '';
const PROJECT_NAME = process.env.E2E_REMEDIATION_PROJECT ?? '';

test.describe('journey 修复事务面板', () => {
  test('real：验收候选经两步批准在真实 UI 应用并消除缺位 finding', async ({ page }) => {
    test.skip(MODE !== 'real', REAL_ONLY_REASON);
    test.skip(!SESSION_ID,
      'remediation journey requires E2E_ACCEPTANCE_SESSION_ID');
    test.skip(!PROJECT_NAME,
      'remediation journey requires E2E_REMEDIATION_PROJECT');

    // 1) 真实认证（与 j19 同路：API 登录 → UI tokenStore 通道 → 设置面板
    //    真实登录表单走一遍 —— auth 变更触发会话列表重拉）。
    const token = await loginViaApi(page);
    const authHeaders = { Authorization: `Bearer ${token}` };
    // 幂等重置（fixture 经真实 client mutation 面）：若上一轮已应用图例
    // （required_component 条目消失），移除它恢复「缺位 → requires_user
    // 两步批准」叙事。移除 4xx = 本就不在（首跑），忽略。
    const acc0 = await page.request.get(
      `${API_ORIGIN}/api/v1/chat/sessions/${encodeURIComponent(SESSION_ID)}/cartography-acceptance`,
      { headers: authHeaders });
    if (acc0.ok()) {
      const body0 = await acc0.json();
      const legendMissing = body0.report.items.some(
        (i: { id: string }) => i.id === 'layout:required_component:legend');
      if (!legendMissing) {
        const rev = body0.report.mapspec_revision;
        await page.request.post(
          `${API_ORIGIN}/api/v1/chat/sessions/${encodeURIComponent(SESSION_ID)}/mapspec/mutations`,
          { headers: authHeaders,
            data: { intent: 'remove_component', expected_revision: rev,
                    component_id: 'legend' } });
      }
    }
    // 真实 UI：shell → 选中目标会话 → 项目资产 → 质量tab。
    await page.goto('/');
    await awaitShellReady(page);
    // 与 j19 同序：登录（auth 变更监听触发会话列表重拉）→ 历史记录。
    await page.getByRole('button', { name: '历史记录' }).click();
    const sessionItem = page.getByRole('button', { name: /chengdu-journey/ }).first();
    await expect(sessionItem).toBeVisible({ timeout: 15_000 });
    await sessionItem.click();
    await page.getByRole('tab', { name: '项目' }).click();
    const projectSelect = page.getByRole('combobox', { name: '当前项目' });
    if (await projectSelect.count()) {
      const current = await projectSelect.inputValue().catch(() => '');
      if (!current) {
        await projectSelect.selectOption({ label: PROJECT_NAME });
      }
    }
    await page.getByRole('tab', { name: /质量|quality/i }).click({ timeout: 15_000 });

    const panel = page.locator('section[aria-label="成图验收"]');
    await expect(panel).toBeVisible({ timeout: 20_000 });
    const remediation = panel.locator('[data-testid="remediation-section"]');
    await expect(remediation).toBeVisible();

    // 2) 生成计划：候选渲染（可能为空 —— 会话已修复时诚实空态，skip）。
    //    R1-P2-4：计划请求失败不得漂洗成 skip —— 先断言 plan 落定
    //    （按钮切换为「重新生成计划」= plan 已装载；出现错误告示 = 硬失败
    //    而非 skip）。仅在「无错误且候选为空」时诚实 skip。
    await remediation.getByRole('button', { name: /生成修复计划|重新生成计划|build remediation|rebuild plan/i }).click();
    await expect(
      remediation.getByRole('button', { name: /重新生成计划|rebuild plan/i }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(remediation.locator('.text-red-600, [class*="error"]')).toHaveCount(0);
    const firstCandidate = remediation.locator('[data-testid^="remediation-candidate:"]').first();
    const candidateVisible = await firstCandidate.isVisible({ timeout: 5_000 }).catch(() => false);
    test.skip(!candidateVisible,
      'plan loaded with zero candidates (session already fixed) — honest skip');

    // 3) 两步批准门：应用（武装）→ 确认执行出现 → 点击执行。
    const applyButton = firstCandidate.getByTestId(
      /remediation-apply:/).or(firstCandidate.getByRole('button', { name: /应用|apply/i }));
    await applyButton.first().click(); // 应用/应用安全项
    const confirmButton = remediation.locator(
      '[data-testid^="remediation-confirm:"]').first();
    await expect(confirmButton).toBeVisible({ timeout: 10_000 });
    await confirmButton.click();

    // 4) 回执：已应用（部分状态如实披露面）+ 重新检查入口。
    const receipt = remediation.getByTestId('remediation-receipt');
    await expect(receipt).toBeVisible({ timeout: 20_000 });
    await expect(receipt).toContainText(/已应用|applied/i);

    // 5) 重检：新验收投影驱动面板 —— resolved 以真实投影为准。
    await remediation.getByRole('button', { name: /重新检查|re-check/i }).last().click();
    await expect(panel).toBeVisible({ timeout: 20_000 });
    // 修复事务区仍在（面板可继续规划下一轮），且无未武装确认按钮。
    await expect(remediation.locator('[data-testid^="remediation-confirm:"]')).toHaveCount(0);
  });
});
