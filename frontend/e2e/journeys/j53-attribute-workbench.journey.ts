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
import { test, expect, type Page, type Request as PWRequest, type Route } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat, loginViaApi } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON, API_ORIGIN } from '../helpers/mode';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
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
    // 计数文本先于布局稳定：等真实内容高度达到 400×28，避免 scrollTop 被旧布局钳制。
    await expect.poll(() => page.getByTestId('attribute-virtual-spacer').evaluate((el) =>
      el.getBoundingClientRect().height), { timeout: 15_000 }).toBe(400 * 28);
    await expect.poll(() => page.getByRole('table').evaluate((el) => el.scrollHeight),
      { timeout: 15_000 }).toBeGreaterThanOrEqual(400 * 28);
    await page.getByRole('table').evaluate((el) => { el.scrollTop = 250 * 28; });
    await expect(page.getByTestId('attribute-row-250')).toBeVisible({ timeout: 15_000 });

    // 窄屏（移动宽度）面板仍可用：计数可见；滚回顶部后窗口行可见
    //（虚拟化语义：窗口外行为不存在，不伪造）。
    await page.setViewportSize({ width: 390, height: 720 });
    await expect(page.getByTestId('attribute-row-count')).toBeVisible();
    await page.getByRole('table').evaluate((el) => { el.scrollTop = 0; });
    await expect(page.getByTestId('attribute-row-0')).toBeVisible({ timeout: 10_000 });
  });
});

/* ── real 档（nightly/本地真实栈）：真实 FastAPI + SQLite + 真实分页服务 ──
 * 手算 oracle：students = ((i*37)%90)*10（i∈[0,6000)）—— 37 与 90 互素，
 * 6000 = 66×90 + 60：每完整 90 行区间各残差恰一次 → {30..60} 残差 31 个/段。
 * 排序/匹配期望值由测试侧独立按同一公式重算（与服务端实现互为 oracle）。 */
const REAL_TOTAL = 6000;
function realStudents(i: number): number { return ((i * 37) % 90) * 10; }
function realName(i: number): string { return `school-${i}`; }
/** composer 空闲 —— busy 时发送按钮被停止按钮替换；可见即空闲。 */
async function waitComposerIdle(page: Page): Promise<void> {
  await expect(page.locator('button[aria-label="发送消息"]')).toBeVisible({ timeout: 120_000 });
}

function expectedMatchCount(lo: number, hi: number): number {
  let n = 0;
  for (let i = 0; i < REAL_TOTAL; i += 1) {
    const v = realStudents(i);
    if (v >= lo && v <= hi) n += 1;
  }
  return n;
}

test.describe('journey-53 属性表 real 档（真实后端）', () => {
  test.skip(MODE !== 'real', REAL_ONLY_REASON);

  /** 真实栈播种：登录 → warmup turn（建立会话）→ DB 读回会话 id（只读旁路；
   *  SSE 流是长驻连接，响应体无法在旅程内收敛）→ API 上传 6k（register_ref=
   *  true，真实 V3 摄入管线 → 会话 ref）。 */
  function latestConversationId(): string {
    // worker cwd 不确定 —— 用环境锚定（运行命令注入 J53_REPO_ROOT；
    // 缺省按标准 worktree 布局回溯）。
    const repoRoot = process.env.J53_REPO_ROOT
      ?? path.resolve(process.cwd(), 'webgis-attribute-workbench-20261130T181419Z');
    const out = execFileSync(
      path.join(repoRoot, '.venv/bin/python'),
      ['-c', "import sqlite3;d=sqlite3.connect('data/webgis.db');print(d.execute('select id from conversations order by created_at desc limit 1').fetchone()[0])"],
      { cwd: repoRoot, encoding: 'utf8' },
    ).trim();
    return out;
  }

  async function seedRealRef(page: Page): Promise<{ sid: string; bearer: string; refId: string }> {
    const bearer = await loginViaApi(page);
    await page.goto('/');
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await awaitShellReady(page);
    // warmup turn：建立真实会话（stub LLM 全脚本化；无工具）。
    // turn 之间等发送按钮恢复可用（首轮含 RAG 模型加载 ~10s；busy 态点发送无效）。
    const readConversationId = (): string => {
      try {
        return latestConversationId();
      } catch {
        return '';
      }
    };
    for (let attempt = 0; attempt < 3; attempt += 1) {
      await sendChat(page, attempt === 0 ? '建立会话' : `建立会话 ${attempt}`);
      await waitComposerIdle(page);
      let settledSid = '';
      try {
        await expect.poll(() => {
          settledSid = readConversationId();
          return settledSid;
        }, {
          timeout: 10_000,
          intervals: [250, 500, 1_000, 2_000],
        }).not.toBe('');
      } catch {
        // SSE 完成与 SQLite 读回之间仍可能有提交尾延迟；失败时进入下一次有界重试。
      }
      if (settledSid) break;
    }
    const sid = latestConversationId();
    expect(sid, 'no conversation created by warmup turn').toBeTruthy();

    const upload = await page.request.post(`${API_ORIGIN}/api/v1/upload?session_id=${encodeURIComponent(sid)}`, {
      headers: { Authorization: `Bearer ${bearer}` },
      multipart: {
        files: {
          name: 'chengdu-schools-6k.geojson',
          mimeType: 'application/geo+json',
          buffer: Buffer.from(JSON.stringify({
            type: 'FeatureCollection',
            features: Array.from({ length: REAL_TOTAL }, (_, i) => ({
              type: 'Feature',
              properties: { name: realName(i), students: realStudents(i), kind: i % 2 ? '小学' : '中学' },
              geometry: { type: 'Point', coordinates: [104.04 + (i % 40) * 0.005, 30.65 + Math.floor(i / 40) * 0.005] },
            })),
          }), 'utf8'),
        },
        session_id: sid,
        crs: 'EPSG:4326',
        register_ref: 'true',
        dedup: 'false',
      },
    });
    expect(upload.ok(), `upload failed: ${upload.status()} ${await upload.text()}`).toBeTruthy();
    const uploaded = (await upload.json()) as { session_ref?: string };
    const refId = uploaded.session_ref ?? '';
    expect(refId).toBeTruthy();
    return { sid, bearer, refId };
  }

  test('real：上传 6k（真实摄入）→ chat 工具挂载 → 权威分页 + typed 排序（手算 oracle）+ typed 筛选=独立重算', async ({ page }) => {
    test.setTimeout(300_000);
    await seedRealRef(page);

    // chat turn：stub 工具以真实上传 ref 调 hotspot（真实工具链执行真实数据）。
    // 完成信号 = 图层树出现挂载行（SSE 流长驻，旅程以 UI 落定信号收敛）。
    await waitComposerIdle(page);
    await sendChat(page, 'J53 属性表 加载');
    await page.locator('[role="tab"][aria-label*="图层"]').first().click();
    await expect(page.locator('[data-testid^="layer-row-"]').first()).toBeVisible({ timeout: 240_000 });

    // 图层树打开停靠属性表（结果层 ref → MVT/ref 通道 → 真实 /features）
    await page.locator('[role="tab"][aria-label*="图层"]').first().click();
    const row = page.locator('[data-testid^="layer-row-"]').first();
    await expect(row).toBeVisible({ timeout: 30_000 });
    await row.getByRole('button', { name: /更多操作/ }).click();
    await page.locator('[data-testid^="layer-more-"]').first().getByRole('button', { name: /属性表/ }).click();
    await expect(page.getByTestId('attribute-table-panel')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('attribute-table-panel')).toHaveAttribute('data-channel', 'ref');

    // 权威总数（descriptor）
    await expect(page.getByTestId('attribute-row-count')).toContainText('6,000', { timeout: 30_000 });

    // typed 排序 asc（服务端 order 下推）→ 首行 = 全局最小 students 行（手算 oracle）
    let minI = 0;
    for (let i = 1; i < REAL_TOTAL; i += 1) if (realStudents(i) < realStudents(minI)) minI = i;
    await page.getByRole('columnheader', { name: /students/ }).click();
    await expect(page.getByTestId('attribute-row-0')).toContainText(realName(minI), { timeout: 30_000 });

    // typed 筛选 between 300–600 → 匹配数 = 测试侧独立重算（服务端 where 求值互为 oracle）
    const expected = expectedMatchCount(300, 600);
    await page.getByTestId('attribute-col-menu-btn-students').click();
    await page.getByLabel('下限').fill('300');
    await page.getByLabel('上限').fill('600');
    await page.getByText('应用', { exact: true }).click();
    await expect(page.getByTestId('attribute-row-count')).toContainText(`匹配 ${expected}`, { timeout: 30_000 });
  });

  test('real：对抗 —— descriptor 权威 schema + 服务端排序首行=手算 oracle + 错误 revision → 409 + 畸形 where → 400', async ({ page }) => {
    test.setTimeout(300_000);
    const seeded = await seedRealRef(page);
    const base = `${API_ORIGIN}/api/v1`;

    // chat turn 挂载（真实工具链执行真实 6k 上传数据），dock 表读取时页面
    // 自己的请求携带 SSE 签发的鉴权头 —— 捕获之（replay 给对抗面）。
    const captured: { descriptor?: Record<string, unknown>; token?: string; sid?: string; orderedFirst?: unknown } = {};
    const onReq = (r: PWRequest): void => {
      if (r.url().includes('/layers/descriptor/')) captured.token = r.headers()['x-session-token'];
      if (r.url().includes('/features?')) {
        captured.token = r.headers()['x-session-token'] ?? captured.token;
        const u = new URL(r.url());
        captured.sid = u.searchParams.get('session_id') ?? captured.sid;
      }
    };
    page.on('request', onReq);

    // chat turn：stub 工具以真实上传 ref 调 hotspot（真实工具链执行真实数据）。
    await waitComposerIdle(page);
    await sendChat(page, 'J53 属性表 加载');
    await page.locator('[role="tab"][aria-label*="图层"]').first().click();
    await expect(page.locator('[data-testid^="layer-row-"]').first()).toBeVisible({ timeout: 240_000 });

    // 打开停靠属性表 → 页面自身发起 descriptor/features（真实鉴权）
    const row = page.locator('[data-testid^="layer-row-"]').first();
    await row.getByRole('button', { name: /更多操作/ }).click();
    await page.locator('[data-testid^="layer-more-"]').first().getByRole('button', { name: /属性表/ }).click();
    await expect(page.getByTestId('attribute-table-panel')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('attribute-row-count')).toContainText('6,000', { timeout: 30_000 });
    page.off('request', onReq);
    expect(captured.token, 'expected a captured x-session-token from page requests').toBeTruthy();
    expect(captured.sid).toBeTruthy();
    
    // 权威 descriptor（页面上下文 replay 真实鉴权头）：schema/计数/revision
    const descResp = await page.request.get(`${base}/layers/descriptor/${encodeURIComponent(seeded.refId)}?session_id=${encodeURIComponent(captured.sid ?? seeded.sid)}`, { headers: { 'X-Session-Token': captured.token! } });
    expect(descResp.status()).toBe(200);
    const desc = (await descResp.json()) as { feature_count?: number; field_schema?: Record<string, { type?: string }>; content_revision?: number };
    expect(desc.feature_count).toBe(REAL_TOTAL);
    expect(desc.field_schema?.students?.type).toBe('number');
    expect(desc.content_revision ?? 0).toBeGreaterThan(0);

    // 服务端排序真实生效：order=students 首要素 = 手算最小值行
    let minI = 0;
    for (let i = 1; i < REAL_TOTAL; i += 1) if (realStudents(i) < realStudents(minI)) minI = i;
    const sorted = await page.request.get(`${base}/layers/data/${encodeURIComponent(seeded.refId)}/features?session_id=${encodeURIComponent(captured.sid ?? seeded.sid)}&limit=3&order=students`, { headers: { 'X-Session-Token': captured.token! } });
    expect(sorted.status()).toBe(200);
    const sortedJson = (await sorted.json()) as { features?: Array<{ properties?: Record<string, unknown> }> };
    captured.orderedFirst = sortedJson.features?.[0]?.properties?.name;
    expect(captured.orderedFirst).toBe(realName(minI));

    // 错误 revision guard → 409 revision_conflict（typed）
    const conflict = await page.request.get(`${base}/layers/data/${encodeURIComponent(seeded.refId)}/features?session_id=${encodeURIComponent(captured.sid ?? seeded.sid)}&limit=5&v=99999`, { headers: { 'X-Session-Token': captured.token! } });
    expect(conflict.status()).toBe(409);
    const conflictBody = (await conflict.json()) as { detail?: { error?: string; current_revision?: number } };
    expect(conflictBody.detail?.error).toBe('revision_conflict');
    expect(conflictBody.detail?.current_revision).toBe(desc.content_revision);

    // 畸形 where AST → 400（服务端 allowlist 真实校验）
    const badWhere = await page.request.get(`${base}/layers/data/${encodeURIComponent(seeded.refId)}/features?session_id=${encodeURIComponent(captured.sid ?? seeded.sid)}&limit=5&where=${encodeURIComponent('{"op":"$where"}')}`, { headers: { 'X-Session-Token': captured.token! } });
    expect(badWhere.status()).toBe(400);
  });
});
