/**
 * Journey 104 — 下载票据过期/字节身份变化：typed 409 → 一键重铸（#qa25
 * 组 E / ADR-0365）。
 *
 * 旅程面：面板下载 → 票据铸造 POST 返回 409（version mismatch）→ typed
 * 通知（ticketStale）+「重新获取」按钮 → 后端恢复 → 点击重铸 → 重新铸票
 * 成功、通知清除。TTL/签名域语义不变（重试 = 重新铸票）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

test.describe('journey-104 下载票据重铸 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test.setTimeout(240_000);

  test('票据 409 → typed 通知 → 一键重铸成功', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const world = defaultWorld();
    await bootstrapMock(page, world);
    // 旅程专属路由（后注册者优先；匹配串与 api-stubs 同约定 `(\?|$)`）：
    // 票据铸造先拒 409，重铸放行。选取 48MiB 的 city-71.csv——超过 32MiB
    // 原生阈值，面板下载走铸票分支（4MiB 的 journey-export.png 走 Blob
    // 路径，不铸票）。铸票 409 被 downloadWithTicketFallback 按 R1-A P1
    // 吞掉降级 Blob 路径，故 Blob 路径同样 409——面板 catch 才能按
    // ApiError 409 归类为票据过期（typed 通知），而非通用失败。
    let mintAttempts = 0;
    await page.route(/\/api\/v1\/files\/download-ticket(\?|$)/, async (route) => {
      mintAttempts += 1;
      if (mintAttempts === 1) {
        return route.fulfill({ status: 409, contentType: 'application/json',
          body: JSON.stringify({
            detail: { code: 'VERSION_MISMATCH', message: '字节身份已变化——票据锚过期' } }) });
      }
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ticket_url: '/api/v1/files/download?file_id=delivery%3A71&binding=u%3Atest&exp=9999999999&sig=stub',
          expires_at: 9999999999,
          filename: 'city-71.csv',
          size_bytes: 48 * 1024 * 1024,
          range_requests: true,
        }),
      });
    });
    await page.route(/\/api\/v1\/data-delivery\/jobs\/71\/download(\?|$)/, async (route) => {
      if (mintAttempts < 2) {
        return route.fulfill({ status: 409, contentType: 'application/json',
          body: JSON.stringify({
            detail: { code: 'VERSION_MISMATCH', message: '字节身份已变化——票据锚过期' } }) });
      }
      return route.fulfill({ status: 200, contentType: 'text/csv', body: 'STUB-CSV' });
    });

    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '生成成都小学分布图并导出');
    await page.getByRole('button', { name: /生成的文件/ }).click();
    await expect(page.getByRole('heading', { name: '生成的文件' })).toBeVisible({ timeout: 10_000 });

    // 首次下载：409 → typed 通知 + 重铸按钮（无 alert——非错误级）。
    await page.getByRole('button', { name: /下载 city-71\.csv/ }).click();
    const retry = page.getByTestId('files-retry-download');
    await expect(retry).toBeVisible({ timeout: 10_000 });
    await expect(retry).toContainText('重新获取');
    await expect(page.getByText(/票据已过期或文件已更新/)).toBeVisible();

    // 一键重铸：重新铸票成功，通知清除，无新增失败告警。
    await retry.click();
    await expect(retry).toHaveCount(0, { timeout: 10_000 });
    await expect(page.getByText(/无法下载/)).toHaveCount(0);
    expect(mintAttempts).toBe(2);

    expect(pageErrors).toEqual([]);
  });
});
