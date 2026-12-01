/**
 * Journey 51 — Pi 能力代际运维卡（real 档专用）。
 *
 * 真实浏览器 → 真实 FastAPI digest → 真实 Pi worker 池投影：
 *  1) 管理员登录，轮询真实 /metrics/digest 直到 Pi worker 池可观测；
 *  2) 键盘打开设置 → 系统 → 集群健康，代际卡显示与后端一致的 worker 状态；
 *  3) 卡面不渲染指纹/内部字段；
 *  4) 暗色主题 + 390px 窄屏下卡片仍可读（语义 token / 响应式布局）。
 *
 * mock 档不提供真实 Pi worker 池，整条仅 real 档（诚实 skip）。
 */
import { test, expect } from 'playwright/test';
import { loginViaApi, awaitShellReady } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON, API_ORIGIN } from '../helpers/mode';

interface EpochDigest {
  pi_capability_epoch?: {
    pool: {
      worker_count: number;
      workers: Array<{
        worker: number;
        alive: boolean;
        surface: { spawned: string; current: string; state: string };
        config: { spawned: string; current: string; state: string };
      }>;
    };
  };
}

test.describe('journey-51 Pi 能力代际运维卡', () => {
  test('real：digest 对账→键盘导航→暗色/窄屏可读', async ({ page }) => {
    test.skip(MODE !== 'real', REAL_ONLY_REASON);
    const token = await loginViaApi(page);
    const authHeaders = { Authorization: `Bearer ${token}` };
    await page.goto('/');
    await awaitShellReady(page);

    // 服务端真值：真实 Pi worker 池（nightly PI_AUTOSTART=true）。
    let digest: EpochDigest | null = null;
    await expect
      .poll(
        async () => {
          const res = await page.request.get(
            new URL('/api/v1/metrics/digest', API_ORIGIN).href,
            { headers: authHeaders },
          );
          if (!res.ok()) return 0;
          digest = (await res.json()) as EpochDigest;
          return digest.pi_capability_epoch?.pool.worker_count ?? 0;
        },
        { timeout: 30_000 },
      )
      .toBeGreaterThan(0);

    const pool = digest!.pi_capability_epoch!.pool;
    expect(pool.workers.length).toBeGreaterThan(0);

    // 键盘走生产导航路径（Settings → System → Cluster health）。
    const settingsButton = page.getByRole('button', { name: '设置', exact: true });
    await settingsButton.focus();
    await settingsButton.press('Enter');
    const systemTab = page.locator('#settings-tab-system');
    await expect(systemTab).toBeVisible();
    await systemTab.focus();
    await systemTab.press('Enter');
    const healthTab = page.getByTestId('settings-tab-cluster-health');
    await expect(healthTab).toBeVisible();
    await healthTab.focus();
    await healthTab.press('Enter');

    const card = page.getByTestId('ops-pi-capability-epoch');
    await expect(card).toBeVisible();
    for (const worker of pool.workers) {
      const row = page.getByTestId(`pi-epoch-worker-${worker.worker}`);
      await expect(row).toBeVisible();
      await expect(row).toContainText(worker.surface.state);
      await expect(row).toContainText(worker.config.state);
      // 指纹/内部代际值不出用户面
      if (worker.surface.spawned.length >= 8) {
        await expect(row).not.toContainText(worker.surface.spawned);
      }
    }

    // 暗色主题仍使用语义 token，卡片与状态保持可读。
    await page.locator('button[aria-label="UI 调整"]').first().click();
    const darkRadio = page
      .locator('[role="radiogroup"][aria-label="主题"] button[role="radio"]')
      .filter({ hasText: '暗色' });
    await expect(darkRadio).toBeVisible();
    await darkRadio.click();
    await page.locator('[role="dialog"]').getByRole('button', { name: '关闭' }).click();
    await expect
      .poll(() => page.evaluate(() => document.documentElement.classList.contains('dark')))
      .toBe(true);
    await expect(card).toBeVisible();

    // 窄屏：设置面板内的运维卡不丢失 worker 状态。
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(card).toBeVisible();
    await expect(page.getByTestId('pi-epoch-worker-0')).toBeVisible();
  });
});
