/**
 * Journey 52 — 生成文件目录/生命周期/批量收取（GOAL-20261130-02）@smoke.
 *
 * 真实浏览器链（mock API，状态收敛在 JourneyWorld）：打开生成文件面板 →
 * 目录渲染（ready/生命周期 chip/大小）→ pending 条目不可下载 → 大文件
 * 单文件下载走票据（/files/download-ticket POST）→ 多选批量收取（
 * /files/batch-collection POST → 整包原生下载）。运行：mock 档
 * `pnpm exec playwright test --grep journey-52`。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

test.describe('journey-52 生成文件目录 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);

  test('mock：目录渲染 → 状态可见性 → 票据下载 → 批量收取', async ({ page }) => {
    const world = defaultWorld();
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '生成成都小学分布图并导出');
    // 等待会话视图就绪的具体 UI 条件（替代魔法等待，R1-C P3）。
    await expect(page.getByRole('button', { name: /生成的文件/ })).toBeVisible({ timeout: 15_000 });

    // 1) 打开生成文件面板。
    await page.getByRole('button', { name: /生成的文件/ }).click();
    await expect(page.getByRole('heading', { name: '生成的文件' })).toBeVisible({ timeout: 10_000 });

    // 2) 目录渲染：ready 条目带大小；pending 条目显式「生成中」且无下载按钮。
    await expect(page.getByText('journey-export.png')).toBeVisible();
    await expect(page.getByText(/MB/).first()).toBeVisible();
    await expect(page.getByText('big-delivery')).toBeVisible();
    await expect(page.getByText('生成中', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: /下载 big-delivery/ })).toHaveCount(0);

    // 3) 大文件（48MB > 32MiB 阈值）单文件下载 → 票据铸造 POST。
    const ticketRequest = page.waitForRequest(
      (req) => req.url().includes('/api/v1/files/download-ticket') && req.method() === 'POST',
      { timeout: 10_000 },
    );
    await page.getByRole('button', { name: /下载 city-71\.csv/ }).click();
    await (await ticketRequest).response();
    // 原生导航发起（票据兑换 URL 不经 fetch —— 无 /download 请求体，
    // 仅断言铸造成功且面板无下载失败告警；页脚 dev-tools alert 非面板面）。
    await expect(page.getByText(/无法下载/)).toHaveCount(0);

    // 4) 批量收取：勾选两个 ready 文件 → 打包 → 整包票据原生下载。
    await page.getByRole('checkbox', { name: /选择 journey-export\.png/ }).check();
    await page.getByRole('checkbox', { name: /选择 city-71\.csv/ }).check();
    const batchRequest = page.waitForRequest(
      (req) => req.url().includes('/api/v1/files/batch-collection') && req.method() === 'POST',
      { timeout: 10_000 },
    );
    await page.getByRole('button', { name: /打包下载 2 个文件/ }).click();
    const batch = await (await batchRequest).response();
    expect(batch, 'batch-collection must respond').not.toBeNull();
    expect(batch!.status()).toBe(200);
    await expect(page.getByRole('button', { name: /打包下载/ })).toHaveCount(0);

    // 5) GOAL-20261201-04：batch 组展开 → 成员/版本/诚实状态 → 成员级
    //    选择性收取与 ticket-only 成员下载（/files/detail + 票据通道）。
    const detailRequest = page.waitForRequest(
      (req) => req.url().includes('/api/v1/files/detail') && req.method() === 'GET',
      { timeout: 10_000 },
    );
    await page.getByRole('button', { name: '展开成员' }).click();
    await (await detailRequest).response();
    await expect(page.getByText('batch-child-raster.png')).toBeVisible();
    await expect(page.getByText('版本 r2')).toBeVisible();
    // 失败成员如实不可下载（无勾选框/无下载按钮）。
    await expect(page.getByText('failed-child.bin')).toBeVisible();
    await expect(page.getByRole('checkbox', { name: '选择 failed-child.bin' })).toHaveCount(0);

    // 成员级选择性收取：只勾选 raster 成员 → POST 携带成员 id。
    await page.getByRole('checkbox', { name: '选择 batch-child-raster.png' }).check();
    const memberBatchRequest = page.waitForRequest(
      (req) => req.url().includes('/api/v1/files/batch-collection') && req.method() === 'POST',
      { timeout: 10_000 },
    );
    await page.getByRole('button', { name: /打包下载 1 个文件/ }).click();
    const memberBatch = await (await memberBatchRequest).response();
    expect(memberBatch!.status()).toBe(200);

    // ticket-only 成员（无既有 URL）走铸票 → 原生导航。
    const memberTicket = page.waitForRequest(
      (req) => req.url().includes('/api/v1/files/download-ticket') && req.method() === 'POST',
      { timeout: 10_000 },
    );
    await page.getByRole('button', { name: '下载 batch-child-raster.png' }).click();
    const ticketPayload = JSON.parse((await memberTicket).postData() ?? '{}');
    expect(ticketPayload.file_id).toBe('batch:91:0');
    await expect(page.getByText(/无法下载/)).toHaveCount(0);
  });
});
