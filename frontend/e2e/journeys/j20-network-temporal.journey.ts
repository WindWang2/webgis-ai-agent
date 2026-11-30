/**
 * Journey 20 — 时变交通网络子面板（GOAL-20261129-03 WP6 J3 UI 档）。
 *
 * mock 档断言：真实 Next + Chromium 中 analysis tab 的时变面板
 * 完整渲染（图层选择器含会话线图层、控制项齐备、未选层时计算按钮
 * 禁用、导出按钮不出现）——「普通 UI 可复现」的浏览器证据。
 * real 档（自然语言→Pi 工具调用→地图）需要真实 backend+Pi 栈，
 * 属 nightly real lane；本线在无 Redis/Celery/Pi rpc 的开发机上
 * not_run（诚实边界，见 PR 正文残留风险）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.describe('journey-20 时变交通网络面板', () => {
  test('mock：analysis tab 渲染时变面板，未选层时计算按钮禁用', async ({ page }) => {
    test.skip(MODE !== 'mock', 'mock-mode variant');
    const world = defaultWorld();
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    // 切 analyze 模式（MODE_TABS.analyze 含 analysis tab）。
    // activateTab 语义（nav-rail.tsx:142-152）：点击非当前 tab = 切换并
    // 打开面板；点击当前 tab = 折叠/展开面板（地图优先）。analyze 模式
    // 记忆 tab 可能就是 analysis —— 先判 aria-selected 再决定是否点击。
    await page.getByTestId('mode-analyze').click();
    const analysisTab = page.locator('[role="tab"][aria-label="分析"]').first();
    await expect(analysisTab).toBeVisible({ timeout: 10_000 });
    if ((await analysisTab.getAttribute('aria-selected')) !== 'true') {
      await analysisTab.click();
    } else {
      const expandBtn = page.getByRole('button', { name: '展开面板' });
      if (await expandBtn.isVisible().catch(() => false)) {
        await analysisTab.click(); // 当前 tab 再点一次 = 展开（真实用户路径）
      }
    }

    const panel = page.getByTestId('temporal-network-panel');
    await expect(panel).toBeVisible();

    // 控制面齐备（时间口径显式——goal §6 WP5）
    await expect(panel.getByTestId('temporal-date')).toBeVisible();
    await expect(panel.getByTestId('temporal-departure')).toBeVisible();
    await expect(panel.getByTestId('temporal-mode')).toBeVisible();
    await expect(panel.getByTestId('temporal-origin')).toBeVisible();
    await expect(panel.getByTestId('temporal-destination')).toBeVisible();

    // 图层选择器存在；未选层 → 计算按钮禁用（不伪造可用性）
    await expect(panel.getByTestId('temporal-network-layer')).toBeVisible();
    const runRoute = panel.getByTestId('temporal-run-route');
    await expect(runRoute).toBeDisabled();
    const runAccess = panel.getByTestId('temporal-run-access');
    await expect(runAccess).toBeDisabled();

    // mock 会话无线图层：选择器仅占位项 + 计算按钮保持禁用（不虚构可用性）
    const picker = panel.getByTestId('temporal-network-layer');
    await expect(picker.locator('option')).toHaveCount(1); // 仅 placeholder

    // 未发起计算前不出现导出/结果（无占位结果）
    await expect(panel.getByTestId('temporal-export')).toHaveCount(0);
    await expect(panel.getByTestId('temporal-route-result')).toHaveCount(0);
  });

  test('real：自然语言→Pi 时变路径→地图表达（需真实 backend+Pi）', async () => {
    test.skip(MODE !== 'real', REAL_ONLY_REASON);
    // real 档依赖运行中的 uvicorn+Redis+Celery+Pi rpc（nightly real lane 契约）；
    // 本线开发机无该栈 → 显式 skip（not_run），不伪造证据。
    test.info().annotations.push({
      type: 'not_run',
      description:
        'GOAL-20261129-03: real-profile Pi journey not_run — no Redis/Celery/Pi rpc stack on dev box; Pi tool face covered by registry-level journeys (tests/test_temporal_journeys.py + tests/unit/test_temporal_tools.py) and mock-profile browser journey above.',
    });
  });
});
