/**
 * Journey 105 — 预览安全与保留语义：svg 恒仅下载（无内联渲染面）、
 * 损坏字节 typed 可见（#qa25 组 F / ADR-0365）。
 *
 * 旅程面：面板目录含 svg 条目（media_type=image/svg+xml）、损坏条目
 * （status=corrupt）与生成中条目 → svg 行仅有下载通道（面板零 img /
 * 内联 svg 渲染面——attachment 语义在 UI 侧的对应事实）；损坏条目呈
 * typed「文件损坏」且无下载按钮（corrupt ∉ DOWNLOADABLE_STATUSES 的
 * 前端面）；生成中条目「暂不可下载」。后端 attachment 头/损坏字节
 * typed 判定由 tests/test_generated_files_qa25_closure.py 契约锁定。
 * mock 档。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

function worldWithPreviewRows() {
  const world = defaultWorld();
  world.generatedFiles = [
    {
      id: 'ref:export/label-overlay.svg', name: 'label-overlay.svg', format: 'svg',
      source: 'export', created_at: 1_700_000_500, status: 'ready',
      size_bytes: 18_000, media_type: 'image/svg+xml', progress: null,
      download_url: '/api/v1/export/download/label-overlay.svg',
    },
    {
      id: 'ref:export/broken-report.pdf', name: 'broken-report.pdf', format: 'pdf',
      source: 'export', created_at: 1_700_000_600, status: 'corrupt',
      size_bytes: 2048, media_type: 'application/pdf', progress: null,
      download_url: '/api/v1/export/download/broken-report.pdf',
    },
    {
      id: 'delivery:72', name: 'big-delivery', format: 'gpkg',
      source: 'delivery', created_at: 1_700_000_200, status: 'pending',
      size_bytes: null, media_type: 'application/geopackage+sqlite3', progress: 40,
    },
  ];
  return world;
}

test.describe('journey-105 预览安全与保留语义 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test.setTimeout(240_000);

  test('svg 仅下载（零内联渲染面）；损坏/生成中条目 typed 可见', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    await bootstrapMock(page, worldWithPreviewRows());

    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '导出标注与报告');
    await page.getByRole('button', { name: /生成的文件/ }).click();
    const panel = page.getByRole('region', { name: '生成的文件' });
    await expect(panel).toBeVisible({ timeout: 10_000 });

    // 1) svg 行：**仅下载通道**（有区分力的事实，非恒真元素计数）——
    //    点击下载 → 经鉴权 fetch 取字节（Blob 路径，18KB < 32MiB）并以
    //    `URL.createObjectURL` 落 `<a download>`（字节不进页面 DOM）；页面
    //    **不**导航到 svg（零内联渲染面：svg 恒 attachment 在 UI 侧的对应
    //    事实是"字节经下载通道取走而页面未跳转/未渲染"）。后端
    //    attachment/nosniff/CSP 头由 test_f1 契约锁定。
    const svgRow = panel.getByRole('listitem').filter({ hasText: 'label-overlay.svg' });
    await expect(svgRow).toBeVisible();
    // 下载导航事件（若面板把 svg 当内联资源打开会触发 navigation）：全程
    // 必须为 0 次主框架导航——字节经 fetch 取走，页面不跳转。
    const navigations: string[] = [];
    page.on('framenavigated', (f) => { if (f === page.mainFrame()) navigations.push(f.url()); });
    const urlBefore = page.url();
    const svgFetch = page.waitForRequest(
      (req) => req.url().includes('/api/v1/export/download/label-overlay.svg') && req.method() === 'GET',
      { timeout: 15_000 },
    );
    await svgRow.getByRole('button', { name: /下载 label-overlay\.svg/ }).click();
    const svgResp = await svgFetch;
    expect(svgResp.url()).toContain('/api/v1/export/download/label-overlay.svg');
    // fetch 走鉴权头（Bearer/会话 token），不是裸 <img src>/导航——svg 字节
    // 不进页面渲染面。
    const auth = await svgResp.headerValue('authorization');
    expect(auth).toBeTruthy();
    expect(navigations).toEqual([]);
    expect(page.url()).toBe(urlBefore);

    // 2) 损坏条目：typed「文件损坏」标签可见，且无下载按钮（corrupt 不可
    //    下载——不静默当作 ready）。
    const corruptRow = panel.getByRole('listitem').filter({ hasText: 'broken-report.pdf' });
    await expect(corruptRow).toBeVisible();
    await expect(corruptRow.getByText('文件损坏')).toBeVisible();
    await expect(corruptRow.getByRole('button', { name: /下载 broken-report\.pdf/ })).toHaveCount(0);

    // 3) 生成中条目：「暂不可下载」如实披露，无下载按钮。
    const pendingRow = panel.getByRole('listitem').filter({ hasText: 'big-delivery' });
    await expect(pendingRow).toBeVisible();
    await expect(pendingRow.getByText('暂不可下载')).toBeVisible();
    await expect(pendingRow.getByRole('button', { name: /下载 big-delivery/ })).toHaveCount(0);

    expect(pageErrors).toEqual([]);
  });
});
