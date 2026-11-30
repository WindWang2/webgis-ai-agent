/**
 * Journey 53 — 专业属性表工作台（GOAL-20261130-03）@smoke。
 *
 * mock 档真实浏览器链：图层树打开停靠属性表（ref 通道）→ 权威分页行 +
 * descriptor 字段 schema 计数披露 → typed 排序下推（order 参数契约）→
 * typed 列筛选下推（where AST 契约）→ 服务端选择集 handle（选择全部过滤
 * 结果 → where-scope）→ 保存查询视图（typed definition 上行）→ 409 冲突
 * 横幅与 revision 采纳 → 100k 行虚拟化（DOM 有界 + 翻页 + 窄屏）。
 *
 * 服务端语义在 stub 中按后端契约镜像（order/where/revision guard）；
 * 排序/筛选语义的权威验证在 backend pytest（test_layer_query_v2_http）与
 * vitest（attribute-table 模块）—— 本旅程保护的是 **UI 编排与网络契约**。
 */
import { test, expect, type Page, type Route } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';
import { overrideRefRoutes, openAttributeTable, makeFeature, refUrlPattern, pagedResponse, descriptorResponse, type DatasetSpec } from '../helpers/attribute-stubs';

test.use({ trace: 'off' });

/* ── stub 侧确定性数据集与分页语义（镜像 feature_pages 契约）────────────── */

test.describe('journey-53 属性表工作台 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);

  test('mock：分页 + schema 计数 + typed 排序/筛选下推 + 选择 handle + 保存视图 @smoke', async ({ page }) => {
    const world = defaultWorld();
    (world.mapState.map_state as unknown as { mapspec: unknown }).mapspec = {
      version: '2', layers: [], sources: {}, view: { center: [104.06, 30.66], zoom: 11 },
    };
    (world.mapState.map_state as unknown as Record<string, unknown>)._cartographic_mutation_revision = 5;
    await bootstrapMock(page, world);
    const spec: DatasetSpec = { ref: 'ref:j1-hotspot', total: 120, revision: 3 };
    const override = await overrideRefRoutes(page, spec);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载成都小学数据');
    await page.waitForTimeout(1200);

    await openAttributeTable(page);

    // 权威计数披露（descriptor 精确 120）
    await expect(page.getByTestId('attribute-row-count')).toContainText('120', { timeout: 10_000 });
    // 单页 200 ≥ 120 → 全量页（isComplete），无「加载下一页」
    await expect(page.getByTestId('attribute-row-0')).toBeVisible();

    // typed 排序下推：students 升序 → 请求带 order=students
    const [orderReq] = await Promise.all([
      page.waitForRequest((r) => /\/features/.test(r.url()) && new URL(r.url()).searchParams.get('order') === 'students'),
      page.getByRole('columnheader', { name: /students/ }).click(),
    ]);
    expect(orderReq).toBeTruthy();

    // typed 列筛选下推：between 300–600 → where AST
    await page.getByTestId('attribute-col-menu-btn-students').click();
    await page.getByLabel('下限').fill('300');
    await page.getByLabel('上限').fill('600');
    const [whereReq] = await Promise.all([
      page.waitForRequest((r) => {
        const w = new URL(r.url()).searchParams.get('where');
        if (!w) return false;
        const ast = JSON.parse(w) as { op?: string; gte?: number; lte?: number };
        return ast.op === 'between' && ast.gte === 300 && ast.lte === 600;
      }),
      page.getByText('应用', { exact: true }).click(),
    ]);
    expect(whereReq).toBeTruthy();
    // 筛选激活徽标（列头滤斗图标）+ 匹配数披露
    await expect(page.getByTestId('attribute-row-count')).toContainText('匹配', { timeout: 10_000 });

    // 服务端选择集：选择全部过滤结果 → POST selection（where scope）
    await page.route(refUrlPattern(spec.ref, 'selectionQ'), async (route: Route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ handle: 'sel-j53-1', count: 30, count_exact: true, revision: 3, scope: {}, ttl_seconds: 900 }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          features: [makeFeature(7), makeFeature(9)],
          pagination: { next_cursor: null, has_more: false, limit: 50, returned: 2, scanned: 2, truncated: false, is_complete: true },
          selection: { count: 30, count_exact: true },
          revision: 3,
          reason_codes: [],
        }),
      });
    });
    const [selReq] = await Promise.all([
      page.waitForRequest((r) => /\/selection\?/.test(r.url()) && r.method() === 'POST'),
      page.getByTestId('attribute-select-all-filtered').click(),
    ]);
    const selBody = selReq.postDataJSON() as { kind?: string };
    expect(selBody.kind).toBe('where');
    // handle 发布（G24 语义：样本 ids + 服务端权威计数）
    await expect(page.getByTestId('attribute-action-notice')).toContainText('30', { timeout: 10_000 });
    await expect(page.getByTestId('attribute-selection-view-toggle')).toBeVisible({ timeout: 10_000 });

    // 保存查询视图（typed definition 上行）
    const [qvReq] = await Promise.all([
      page.waitForRequest((r) => /\/query-views(\?|$)/.test(r.url()) && r.method() === 'POST'),
      page.getByTestId('attribute-save-as-view').click(),
    ]);
    const def = JSON.parse((qvReq.postDataJSON() as { definition: string }).definition) as { source_ref?: string; where?: unknown };
    expect(def.source_ref).toBe('ref:j1-hotspot');
    expect(def.where).toBeDefined();
    // 覆写 query-views POST 应答（默认 stub 未覆盖该 route 时返回 200 形状）
    expect(override.requests.length).toBeGreaterThan(0);
  });

  test('mock：409 冲突横幅 → 采纳 current_revision 重载', async ({ page }) => {
    const world = defaultWorld();
    (world.mapState.map_state as unknown as { mapspec: unknown }).mapspec = {
      version: '2', layers: [], sources: {}, view: { center: [104.06, 30.66], zoom: 11 },
    };
    (world.mapState.map_state as unknown as Record<string, unknown>)._cartographic_mutation_revision = 5;
    await bootstrapMock(page, world);
    const spec: DatasetSpec = { ref: 'ref:j1-hotspot', total: 120, revision: 3 };
    // 语义 stub：无排序的初始读（StrictMode 双发均为无 order）一律放行；
    // 排序触发的重取带旧 v → 409 current=8；显式 v=8（冲突采纳）放行。
    await page.route(refUrlPattern(spec.ref, 'features'), async (route: Route) => {
      const url = new URL(route.request().url());
      const v = url.searchParams.get('v');
      if (v === '8') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(pagedResponse({ ...spec, revision: 8 }, url)),
        });
        return;
      }
      if (url.searchParams.get('order')) {
        await route.fulfill({
          status: 409,
          contentType: 'application/json',
          body: JSON.stringify({ detail: { error: 'revision_conflict', current_revision: 8 } }),
        });
        return;
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(pagedResponse(spec, url)) });
    });
    await page.route(refUrlPattern(spec.ref, 'descriptor'), async (route: Route) => {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(descriptorResponse(spec)) });
    });
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载成都小学数据');
    await page.waitForTimeout(1200);
    await openAttributeTable(page);
    await expect(page.getByTestId('attribute-row-0')).toBeVisible({ timeout: 10_000 });

    // 触发重取（排序）→ 409（v=3 vs current 8）→ 横幅 → 重载（带 v=8）成功
    await page.getByRole('columnheader', { name: /students/ }).click();
    await expect(page.getByTestId('attribute-error-banner')).toBeVisible({ timeout: 10_000 });
    await page.getByTestId('attribute-error-banner').getByText('重新加载').click();
    await expect(page.getByTestId('attribute-error-banner')).toBeHidden({ timeout: 10_000 });
    await expect(page.getByTestId('attribute-row-0')).toBeVisible();
  });

  test('mock：100k 行虚拟化 + 翻页 + 窄屏可用', async ({ page }) => {
    const world = defaultWorld();
    (world.mapState.map_state as unknown as { mapspec: unknown }).mapspec = {
      version: '2', layers: [], sources: {}, view: { center: [104.06, 30.66], zoom: 11 },
    };
    (world.mapState.map_state as unknown as Record<string, unknown>)._cartographic_mutation_revision = 5;
    await bootstrapMock(page, world);
    const spec: DatasetSpec = { ref: 'ref:j1-hotspot', total: 100_000, revision: 3 };
    await overrideRefRoutes(page, spec);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载成都小学数据');
    await page.waitForTimeout(1200);
    await openAttributeTable(page);

    // 总数诚实披露 100,000；DOM 行窗口有界（虚拟化）
    await expect(page.getByTestId('attribute-row-count')).toContainText('100,000', { timeout: 15_000 });
    const domRows = await page.locator('[role="row"][tabindex]').count();
    expect(domRows).toBeGreaterThan(0);
    expect(domRows).toBeLessThan(120);

    // 翻页（200/页游标）：加载下一页 → 累计 400 行；虚拟窗口需滚动才渲染
    // 第 250 行（虚拟化的正确行为 —— DOM 恒为窗口）。
    await page.getByTestId('attribute-load-more').click();
    await expect(page.getByTestId('attribute-row-count')).toContainText('显示 400', { timeout: 15_000 });
    await page.getByRole('grid').evaluate((el) => { el.scrollTop = 250 * 28; });
    await page.waitForTimeout(1500);
    await expect(page.getByTestId('attribute-row-250')).toBeVisible({ timeout: 15_000 });

    // 窄屏（移动宽度）面板仍可用：计数可见；滚回顶部后窗口行可见
    //（虚拟化语义：窗口外行为不存在，不伪造）。
    await page.setViewportSize({ width: 390, height: 720 });
    await expect(page.getByTestId('attribute-row-count')).toBeVisible();
    await page.getByRole('grid').evaluate((el) => { el.scrollTop = 0; });
    await expect(page.getByTestId('attribute-row-0')).toBeVisible({ timeout: 10_000 });
  });
});
