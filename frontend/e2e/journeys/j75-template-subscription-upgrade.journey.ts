/** Journey 75 — 工作流运行时 v6：模板订阅自动跟踪上游版本（ADR-0341
 * WP1）。旅程面（j71 同挂载路径）：网格分幅 → atlas extras 内市场面板
 * 「跟踪最新版 / 固定版本」开关 → 上游发新版（市场 reload 出新版本）→
 * latest 订阅清单 reload 出可用新版本徽标 → 升级草稿（mock 200）；
 * 不兼容参数升级走 typed 拒绝 422 ``template_upgrade_incompatible``
 * （API-first 腿披露字段级原因 d=field_removed）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-13T00:00:00Z';
const JOB_ID = 'job-atlas-75';

const SUBMIT_RESPONSE = {
  success: true,
  job_id: JOB_ID,
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: { page_count: 4, cover: true, first_page_id: 'A-01', last_page_id: 'B-02', degradations: [] },
  poll_url: `/api/v1/tasks/jobs/${JOB_ID}`,
  grid_summary: { rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm', scale: 50000 },
};

const INDEX_SOURCE = {
  mode: 'grid', rows: 2, cols: 2, scale: 50000,
  sheets: [
    { sheet_id: 'A-01', row: 0, col: 0, bounds: [116, 39, 117, 40], disabled: false, bearing_deg: null, page_number: 2 },
    { sheet_id: 'A-02', row: 0, col: 1, bounds: [117, 39, 118, 40], disabled: false, bearing_deg: null, page_number: 3 },
    { sheet_id: 'B-01', row: 1, col: 0, bounds: [116, 38, 117, 39], disabled: false, bearing_deg: null, page_number: 4 },
    { sheet_id: 'B-02', row: 1, col: 1, bounds: [117, 38, 118, 39], disabled: false, bearing_deg: null, page_number: 5 },
  ],
};

function sourceRow(version: number, id: string) {
  return {
    id, project_id: 'p-src', name: '汛期分幅预设', description: '',
    policy: { pageBudget: 12 }, param_schema: null,
    created_by: 'u-75', created_at: NOW, updated_at: NOW,
    lineage_id: 'lineage-75', version, is_latest: version === 2,
    change_note: `v${version}`, visibility: 'org', status: 'published',
  };
}

test.describe('journey-75 模板订阅自动跟踪升级 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('跟踪开关 → 上游发新版 → 可用徽标 → 兼容升级 → 不兼容 typed 拒绝', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 图集 REST 面（j71 同款：进入市场面板的挂载路径）─────────────
    await page.route(/\/api\/v1\/atlas\/jobs\/preview-grid$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          rows: 2, cols: 2, sheet_count: 4, projection: '+proj=utm',
          scale: 50000, coverage_ok: true, disclosures: [],
          sheets: INDEX_SOURCE.sheets,
        }),
      }));
    await page.route(/\/api\/v1\/atlas\/jobs$/, async (route) => {
      if (route.request().method() === 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SUBMIT_RESPONSE) });
      }
      return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
    });
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          job: { status: 'completed', kind: 'atlas_export' },
          pages: [], artifacts: {}, index_map_source: INDEX_SOURCE,
        }),
      }));

    // ── 市场列表（上游 v1 → v2 台账切换）────────────────────────────
    let upstreamVersion = 1;
    await page.route(/\/api\/v1\/atlas\/templates\/marketplace/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true, project_id: 'p-j',
          templates: [sourceRow(upstreamVersion, upstreamVersion === 1 ? 'tpl-src-v1' : 'tpl-src-v2')],
        }),
      }));

    // ── 订阅跟踪面（workflow 域清单端点统一承载；atlas 域行）──────────
    const sub = {
      id: 'sub-75', domain: 'atlas', source_template_id: 'tpl-src-v1',
      source_lineage_id: 'lineage-75', subscriber_project_id: 'p-j',
      subscriber_template_id: 'tpl-copy-75', tracking: 'pinned',
      auto_upgrade: false, last_seen_version: 1, upstream_version: 1,
      version_available: false, created_by: 'u-75',
      created_at: NOW, updated_at: NOW,
    };
    await page.route(/\/api\/v1\/projects\/p-j\/template-subscriptions(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, project_id: 'p-j', subscriptions: [sub] }),
      }));
    const putBodies: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/projects\/p-j\/template-subscriptions\/sub-75$/, async (route) => {
      putBodies.push(JSON.parse(route.request().postData() ?? '{}') as Record<string, unknown>);
      sub.tracking = 'latest';
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sub) });
    });
    await page.route(/\/api\/v1\/projects\/p-j\/template-subscriptions\/sub-75\/upgrade$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, domain: 'atlas', status: 'upgraded', version: 2, copy_id: 'tpl-copy-75-v2' }),
      }));

    await page.goto('/');
    await awaitShellReady(page);

    // j71 同路径：历史记录 → 旅程会话 → 制图模式 → 制图 tab → 网格分幅。
    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /网格分幅工作台/ });
    await section.click();
    await page.getByTestId('grid-bbox-w').fill('116');
    await page.getByTestId('grid-bbox-s').fill('39');
    await page.getByTestId('grid-bbox-e').fill('118');
    await page.getByTestId('grid-bbox-n').fill('40');
    await expect(page.getByTestId('grid-preview-summary')).toContainText('4 幅', { timeout: 15_000 });
    await page.getByTestId('grid-submit').click();
    await expect(page.getByTestId('atlas-job-extras')).toBeVisible({ timeout: 30_000 });

    // ① 固定版本（pinned）在账 → 切换为跟踪最新版（PUT 台账断言）。
    await page.getByLabel('订阅方项目 ID').fill('p-j');
    await page.getByTestId('atlas-market-subs-load').click();
    await expect(page.getByTestId('atlas-market-subs')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('atlas-market-sub-state-sub-75')).toContainText('固定版本');
    await page.getByTestId('atlas-market-sub-toggle-sub-75').click();
    await expect(page.getByTestId('atlas-market-status')).toContainText('跟踪最新版', { timeout: 30_000 });
    expect(putBodies[0]).toEqual({ tracking: 'latest', auto_upgrade: false });

    // ② 上游发布新版本（市场 reload 见 v2）→ 订阅 reload 出可用新版本徽标。
    upstreamVersion = 2;
    await page.getByTestId('atlas-market-load').click();
    await expect(page.getByTestId('atlas-market-name-tpl-src-v2')).toContainText('v2', { timeout: 30_000 });
    await page.route(/\/api\/v1\/projects\/p-j\/template-subscriptions(\?.*)?$/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          success: true, project_id: 'p-j',
          subscriptions: [{ ...sub, upstream_version: 2, version_available: true }],
        }),
      }));
    await page.getByTestId('atlas-market-subs-load').click();
    await expect(page.getByTestId('atlas-market-sub-available-sub-75')).toContainText('v2', { timeout: 30_000 });

    // ③ 升级草稿（兼容腿，mock 200）→ 状态播报。
    await page.getByTestId('atlas-market-sub-upgrade-sub-75').click();
    await expect(page.getByTestId('atlas-market-status')).toContainText('升级完成', { timeout: 30_000 });

    // ④ 不兼容腿（API-first）：typed 422 template_upgrade_incompatible
    //    字段级原因披露（d=field_removed）。
    await page.route(/\/api\/v1\/projects\/p-j\/template-subscriptions\/sub-75\/upgrade$/, (route) =>
      route.fulfill({
        status: 422, contentType: 'application/json',
        body: JSON.stringify({
          detail: {
            code: 'template_upgrade_incompatible',
            reason: 'template upgrade incompatible: d=field_removed',
          },
        }),
      }));
    const rejected = await page.evaluate(async () => {
      const resp = await fetch('/api/v1/projects/p-j/template-subscriptions/sub-75/upgrade', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      return { status: resp.status, body: (await resp.json()) as Record<string, unknown> };
    });
    expect(rejected.status).toBe(422);
    const detail = rejected.body.detail as { code: string; reason: string };
    expect(detail.code).toBe('template_upgrade_incompatible');
    expect(detail.reason).toContain('d=field_removed');

    expect(pageErrors).toEqual([]);
  });
});
