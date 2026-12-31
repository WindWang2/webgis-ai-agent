/**
 * Journey 103 — 9 权威覆盖矩阵：atlas manifest（stem 含点号）与时序动画
 * 成员投影（#qa25 组 D / ADR-0365）。
 *
 * 旅程面：生成文件面板目录可见 atlas:{job}:manifest（点号 stem 文件名）与
 * temporal:{job} 组行 → atlas 组展开 → manifest 成员行（role=metadata、
 * 版本、status）+ preview kinds 披露 → 旧端点与新目录同源（同一条目在
 * 两面都可见）。mock 档：world.generatedFiles + generatedFileDetails 覆写。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

const MANIFEST_FILENAME = 'atlas_j41_20261230.manifest.json';

function worldWithAuthorityRows() {
  const world = defaultWorld();
  world.generatedFiles = [
    {
      id: 'atlas:41', name: '成都会诊图册', format: 'pdf', source: 'atlas',
      created_at: 1_700_000_300, status: 'ready', size_bytes: null,
      media_type: 'application/pdf', progress: null, download_url: null,
    },
    {
      id: 'atlas:41:manifest', name: MANIFEST_FILENAME, format: 'json',
      source: 'atlas', created_at: 1_700_000_300, status: 'ready',
      size_bytes: 4096, media_type: 'application/json', progress: null,
      download_url: `/api/v1/export/download/${MANIFEST_FILENAME}`,
    },
    {
      id: 'temporal:9', name: 'temporal_9', format: '', source: 'temporal',
      created_at: 1_700_000_400, status: 'ready', size_bytes: null,
      media_type: null, progress: null, download_url: null,
    },
    {
      id: 'temporal:9:animation', name: 'temporal_media_j9_animation.png',
      format: 'apng', source: 'temporal', created_at: 1_700_000_400,
      status: 'ready', size_bytes: 2048, media_type: 'image/apng',
      progress: null,
      download_url: '/api/v1/export/download/temporal_media_j9_animation.png',
    },
  ];
  world.generatedFileDetails['atlas:41'] = {
    id: 'atlas:41', name: '成都会诊图册', format: 'pdf', source: 'atlas',
    media_type: 'application/pdf', created_at: 1_700_000_300,
    download_url: null,
    lifecycle: { status: 'ready', progress: null, progress_message: null, error_code: null },
    evidence: { attestation: 'producer_receipt', size_bytes: 2048, sha256: 'c'.repeat(64) },
    capabilities: { download: true, range_requests: true, native_ticket: true, preview: ['pdf'] },
    provenance: { kind: 'atlas', authority_id: '41', revision: 1, mapspec_revision: null },
    members: [
      { id: 'atlas:41:pdf', name: 'atlas_j41.pdf', role: 'data',
        size_bytes: 2048, sha256: 'd'.repeat(64), media_type: 'application/pdf',
        download_url: '/api/v1/export/download/atlas_j41.pdf',
        status: 'ready', error_code: null, alias_of: 'ref:export/atlas_j41.pdf' },
      { id: 'atlas:41:manifest', name: MANIFEST_FILENAME, role: 'metadata',
        size_bytes: 4096, sha256: 'e'.repeat(64), media_type: 'application/json',
        download_url: `/api/v1/export/download/${MANIFEST_FILENAME}`,
        status: 'ready', error_code: null, alias_of: null },
    ],
    versions: [],
  };
  return world;
}

test.describe('journey-103 权威覆盖矩阵 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test.setTimeout(240_000);

  test('atlas manifest（点号 stem）与 temporal 成员在目录/详情可见', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const oldEndpointBodies: string[] = [];
    await bootstrapMock(page, worldWithAuthorityRows());
    // 记录旧端点响应（面板仍调用旧端点这一事实的对照面；mock 档两端点
    // 同出 world 状态源，不证后端字节等价）。被动监听而非
    // route 拦截——route.fetch 会绕开 stub 直连真实后端（mock 档无后端）。
    page.on('response', async (res) => {
      if (/\/api\/v1\/chat\/sessions\/[^/]+\/generated-files/.test(res.url())) {
        try {
          oldEndpointBodies.push(await res.text());
        } catch {
          // 响应体在测试结束后不可读——跳过（断言用 poll 兜底）。
        }
      }
    });

    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '生成成都图册与时序动画');
    await page.getByRole('button', { name: /生成的文件/ }).click();
    await expect(page.getByRole('heading', { name: '生成的文件' })).toBeVisible({ timeout: 10_000 });

    // 1) atlas manifest（点号 stem）在目录可见且可下载。
    await expect(page.getByText(MANIFEST_FILENAME)).toBeVisible();
    await expect(page.getByRole('button', { name: new RegExp(`下载 ${MANIFEST_FILENAME}`) })).toBeVisible();

    // 2) temporal 动画成员行可见（apng 血缘投影）。
    await expect(page.getByText('temporal_media_j9_animation.png')).toBeVisible();

    // 3) atlas 组展开 → manifest 成员（metadata 角色/版本/状态）。目录按
    //    newest-first 排序，temporal:9 行在前——展开按钮需锚定 atlas 组行
    //    （否则 first() 会展开 temporal:9，其 detail 未播种 → 404）。
    const atlasRow = page.getByRole('listitem').filter({ hasText: '成都会诊图册' });
    await atlasRow.getByRole('button', { name: '展开成员' }).click();
    // detail 拉取与成员渲染由 expect 自动等待。成员断言锚定成员列表——
    // manifest 行与组行共享 groupId（atlas:41），两行都渲染成员列表，
    // 页面级 getByText 会 strict 歧义。
    const members = atlasRow.getByRole('list', { name: /的成员/ });
    await expect(members.getByText('atlas_j41.pdf')).toBeVisible({ timeout: 10_000 });
    await expect(members.getByText(MANIFEST_FILENAME)).toBeVisible();

    // 4) 旧端点仍被调用且含 manifest 条目（与 v2 目录同源；mock 档不证
            //    后端字节等价——后端投影等价由 closure 测试锁定）。
    await expect.poll(() => oldEndpointBodies.length).toBeGreaterThan(0);
    expect(oldEndpointBodies.some((b) => b.includes(MANIFEST_FILENAME))).toBe(true);

    expect(pageErrors).toEqual([]);
  });
});
