/**
 * Journey 94 — P3 收口（ADR-0357）三段冒烟：本波三个新增交互面的
 * 端到端可走通证明（组件级逻辑由各自 vitest 覆盖，此处只验真浏览器链）。
 *
 * ① StoryMap 受控导览（主链）：打开故事页 → 导览站点逐站切换 → 章节配图
 *    出现 → 导览规格可读回（GET /storymap/sessions/{id}/spec 命中且驱动
 *    编排视图；既有已保存资产优先语义，j4 未覆盖此通道）。
 * ② 剖面 ↔ 地图光标联动（WP3）：生成剖面（SSE 提交 MapSpec）→ 悬停 →
 *    地图脉冲光标出现 → 最高/爬升统计行在场。
 * ③ 分类图例点击过滤（WP4）：点击类别行 → 行级 aria-pressed 翻转 →
 *    再点恢复全量。
 *
 * mock 档：SSE 夹具 + 有状态路由 stub；registry 注册 1 行（本文件）。
 */
import { test, expect, type Page } from 'playwright/test';
import {
  awaitShellReady,
  bootstrapMock,
  defaultWorld,
  getJourneyAuth,
  seedAuthUser,
  sendChat,
} from '../helpers/bootstrap';
import { installJourneyStubs } from '../fixtures/api-stubs';
import { sse } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SESSION_ID = 's-j94';

/** 1×1 透明 PNG（章节配图 stub：外部公开图源不在旅程里打真网）。 */
const PX_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
);

/** 罗马三站导览规格（与 tests/unit/test_storymap_tour_read_api.py 同素材）。 */
function tourSpec() {
  return {
    schema_version: '1.1',
    metadata: { title: '罗马一日', session_id: SESSION_ID },
    chapters: [
      { id: 'tour-1', title: '斗兽场', narrative: '公元 80 年落成，罗马地标。',
        arc_role: 'introduction', image: 'https://img.example/colosseo.jpg', image_alt: '斗兽场遗迹' },
      { id: 'tour-2', title: '万神殿', narrative: '哈德良重建，穹顶之光。',
        arc_role: 'focus_dissection', image: 'https://img.example/pantheon.jpg', image_alt: '万神殿' },
      { id: 'tour-3', title: '许愿池', narrative: '特雷维喷泉，一枚硬币一个愿望。',
        arc_role: 'recommendation', image: 'https://img.example/trevi.jpg', image_alt: '许愿池' },
    ],
    camera_keyframes: [
      { chapter_id: 'tour-1', t: 0, center: [12.4922, 41.8902], zoom: 16.5, pitch: 55, bearing: 30 },
      { chapter_id: 'tour-2', t: 0, center: [12.4768, 41.8986], zoom: 17, pitch: 50, bearing: -20 },
      { chapter_id: 'tour-3', t: 0, center: [12.4833, 41.9009], zoom: 18, pitch: 60, bearing: 0 },
    ],
  };
}

function storyWorld() {
  const world = defaultWorld();
  world.sessionDetail = {
    session_id: SESSION_ID,
    title: '罗马导览旅程会话',
    messages: [
      { role: 'user', content: '围绕罗马做三站叙事导览', created_at: '2026-12-20T08:00:00Z' },
      { role: 'assistant', content: '## 罗马一日\n\n三站导览已编排。', created_at: '2026-12-20T08:01:00Z' },
    ],
  };
  return world;
}

/** j4 同款：历史抽屉恢复属主会话（生产 responder 收口到该会话）。 */
async function restoreWorkspace(page: Page, sessionId: string): Promise<void> {
  await page.goto('/');
  await awaitShellReady(page);
  const listing = page.waitForResponse((response) =>
    response.request().method() === 'GET' && new URL(response.url()).pathname === '/api/v1/chat/sessions');
  await page.getByRole('button', { name: '历史记录', exact: true }).click();
  const response = await listing;
  expect(response.status()).toBe(200);
  const { sessions } = await response.json() as { sessions: Array<{ id: string; title: string }> };
  const index = sessions.findIndex((session) => session.id === sessionId);
  expect(index, 'the seeded owner session must be listed').toBeGreaterThanOrEqual(0);
  const drawer = page.locator('[role="dialog"][aria-labelledby="history-drawer-title"]');
  const rows = drawer.getByRole('listitem');
  await expect(rows).toHaveCount(sessions.length);
  await rows.nth(index).getByRole('button').first().click();
  await expect(drawer).not.toBeVisible();
}

/** j4 同款：真实 UI popup 打开 /story（真实 WindowProxy 交接 owner token）。 */
async function openStory(page: Page, _sessionId: string): Promise<Page> {
  await page.keyboard.press('ControlOrMeta+k');
  await page.getByTestId('command-palette-input').fill('在故事视图打开当前会话');
  const popup = page.waitForEvent('popup');
  await page.getByRole('option', { name: /在故事视图打开当前会话/ }).click();
  const story = await popup;
  expect(await story.opener()).toBe(page);
  return story;
}

test.describe('journey-94 P3 收口三段冒烟 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(300_000);

  test('导览：打开故事页 → 站点逐站切换 → 配图出现 → 导览规格可读回', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = storyWorld();
    await seedAuthUser(page);
    // context 级 stub：popup 的首次请求就位（导览规格读取 + 公开图源）。
    let specReads = 0;
    await page.context().route(new RegExp(`/api/v1/storymap/sessions/${SESSION_ID}/spec$`), async (route) => {
      specReads += 1;
      expect(route.request().headers().authorization).toBe(`Bearer ${getJourneyAuth(page)!.accessToken}`);
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(tourSpec()) });
    });
    await page.context().route('**/img.example/**', (route) =>
      route.fulfill({ status: 200, contentType: 'image/png', body: PX_PNG }));
    await installJourneyStubs(page.context(), world);
    await restoreWorkspace(page, SESSION_ID);
    const story = await openStory(page, SESSION_ID);
    story.on('pageerror', (err) => pageErrors.push(err));

    // 导览规格可读回：已保存资产优先（GET spec 200），编排视图启用。
    const specResponse = await story.waitForResponse((response) =>
      response.request().method() === 'GET' &&
      new URL(response.url()).pathname === `/api/v1/storymap/sessions/${SESSION_ID}/spec`);
    expect(specResponse.status()).toBe(200);
    expect(specReads).toBeGreaterThanOrEqual(1);
    await expect(story.locator('[data-story-narrator]')).toBeVisible({ timeout: 30_000 });

    // 三站齐备 + 章节配图出现（每站一枚真实 <img>）。
    for (const title of ['斗兽场', '万神殿', '许愿池']) {
      await expect(story.getByText(title).first()).toBeVisible({ timeout: 30_000 });
    }
    const images = story.locator('img[data-story-image]');
    await expect(images).toHaveCount(3, { timeout: 30_000 });
    await expect(images.first()).toBeVisible();
    await expect(images.first()).toHaveAttribute('src', /colosseo/);
    await expect(images.first()).toHaveAttribute('alt', '斗兽场遗迹');

    // 导览站点逐站切换：scrubber 步进 → 活跃章节随站点切换。
    const scrubber = story.getByTestId('story-scrubber-range');
    await expect(scrubber).toBeVisible({ timeout: 30_000 });
    await scrubber.fill('1');
    await expect(story.locator('[data-story-chapter="tour-2"][data-story-active="true"]'))
      .toBeVisible({ timeout: 30_000 });
    await scrubber.fill('2');
    await expect(story.locator('[data-story-chapter="tour-3"][data-story-active="true"]'))
      .toBeVisible({ timeout: 30_000 });
    await scrubber.fill('0');
    await expect(story.locator('[data-story-chapter="tour-1"][data-story-active="true"]'))
      .toBeVisible({ timeout: 30_000 });

    await story.close();
    expect(pageErrors).toEqual([]);
  });

  test('剖面联动：生成剖面 → 悬停 → 地图光标同步 → 统计行出现', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    // 富士山剖面（inline points 带 lon/lat 穿透）：最高 1100m / 爬升 750m。
    const points = [
      { distance_m: 0, elevation_m: 500, lon: 138.7, lat: 35.3 },
      { distance_m: 1000, elevation_m: 800, lon: 138.71, lat: 35.31 },
      { distance_m: 2000, elevation_m: 650, lon: 138.72, lat: 35.32 },
      { distance_m: 3000, elevation_m: 1100, lon: 138.73, lat: 35.33 },
    ];
    const profileSpec = {
      version: '1.1',
      sources: { 'src-profile': { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } } },
      layers: [{ id: 'ly-profile', source: 'src-profile', type: 'circle', visible: true }],
      layout: { components: [
        { id: 'elevation-profile-1', type: 'elevation_profile', enabled: true,
          options: { points, title: '富士山剖面' } },
      ] },
    };
    world.pushChat([
      sse('session', { session_id: 's-j94b' }),
      sse('task_start', { task_id: 't-j94b', session_id: 's-j94b' }),
      sse('token', { content: '剖面已生成。' }),
      sse('step_result', {
        task_id: 't-j94b', step_id: 'sr-j94b', tool: 'terrain_profile',
        mutation_revision: 2, mapspec: profileSpec,
        result: { success: true, summary: '剖面已上图。', mapspec: profileSpec, mutation_revision: 2 },
      }),
      sse('task_complete', { task_id: 't-j94b', mutation_revision: 2, mapspec: profileSpec }),
      'data: [DONE]\n\n',
    ].join(''));
    await bootstrapMockPage(page, world);
    await sendChat(page, '生成富士山剖面');

    // 统计行出现（最高/爬升）。
    const stats = page.getByTestId('elevation-profile-stats');
    await expect(stats).toBeVisible({ timeout: 30_000 });
    await expect(stats).toContainText('1100');
    await expect(stats).toContainText('750');

    // 悬停 → 地图光标同步：图表上真实 mousemove → 脉冲光标 Marker 渲染。
    const chart = page.getByTestId('elevation-profile-chart');
    await expect(chart).toBeVisible({ timeout: 30_000 });
    const wrapper = chart.locator('.recharts-wrapper');
    await expect(wrapper).toBeVisible({ timeout: 30_000 });
    const box = await wrapper.boundingBox();
    expect(box).not.toBeNull();
    const b = box as { x: number; y: number; width: number; height: number };
    // 悬停到剖面中段：wrapper.hover 保证事件真的落在图表上（可点性检查），
    // 两次落点覆盖数据点邻域 → recharts 命中最近点（带 lon/lat）→
    // store 写入 → 地图脉冲光标渲染。
    await wrapper.hover({ position: { x: b.width * 0.35, y: b.height * 0.5 } });
    await wrapper.hover({ position: { x: b.width * 0.5, y: b.height * 0.45 } });
    await expect(page.getByTestId('profile-cursor-marker')).toBeVisible({ timeout: 15_000 });
    expect(pageErrors).toEqual([]);
  });

  test('图例过滤：点击类别行 → aria-pressed 翻转 → 再点恢复全量', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    const legendSpec = {
      type: 'categorical', field: 'cluster',
      categories: [
        { key: 'HH', color: '#b2182b', label: 'High-High' },
        { key: 'LL', color: '#2166ac', label: 'Low-Low' },
        { key: 'NS', color: '#cccccc', label: 'Not Significant' },
      ],
    };
    const legendSpecLayer = {
      version: '1.1',
      sources: { 'src-lisa': { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } } },
      layers: [{ id: 'ly-lisa', source: 'src-lisa', type: 'circle', visible: true, legend_spec: legendSpec }],
      // 无 spec 图例族组件 → HUD 图例栈（LegendStack→CategoricalLegend）渲染，
      // 类别行才是可点 button（hasSpecLegend 时让位给非交互 chrome 图例）。
      layout: { components: [] },
    };
    world.pushChat([
      sse('session', { session_id: 's-j94c' }),
      sse('task_start', { task_id: 't-j94c', session_id: 's-j94c' }),
      sse('token', { content: 'LISA 聚类已上图。' }),
      sse('step_result', {
        task_id: 't-j94c', step_id: 'sr-j94c', tool: 'lisa_analysis',
        mutation_revision: 2, mapspec: legendSpecLayer,
        result: { success: true, summary: 'LISA 已上图。', mapspec: legendSpecLayer, mutation_revision: 2 },
      }),
      sse('task_complete', { task_id: 't-j94c', mutation_revision: 2, mapspec: legendSpecLayer }),
      'data: [DONE]\n\n',
    ].join(''));
    await bootstrapMockPage(page, world);
    await sendChat(page, '把 LISA 聚类结果铺到地图上');

    const row = page.getByRole('button', { name: /High-High/ }).first();
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row).toHaveAttribute('aria-pressed', 'true');
    await row.click();
    await expect(row).toHaveAttribute('aria-pressed', 'false', { timeout: 15_000 });
    await row.click();
    await expect(row).toHaveAttribute('aria-pressed', 'true', { timeout: 15_000 });
    expect(pageErrors).toEqual([]);
  });
});

/** bootstrapMock + workbench revision stub（j15 同缝：SSE 提交后 rev>0）。 */
async function bootstrapMockPage(page: Page, world: ReturnType<typeof defaultWorld>): Promise<void> {
  await bootstrapMock(page, world);
  await page.route('**/api/v1/chat/sessions/*/workbench/state**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify({ session_id: 's-j94', revision: 2 }) }));
  await page.goto('/');
  await awaitShellReady(page);
}
