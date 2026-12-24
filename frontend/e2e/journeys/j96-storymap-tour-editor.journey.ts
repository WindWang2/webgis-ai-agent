/**
 * Journey 96 — 导览编辑器冒烟（ADR-0360）：会话属主可视化编辑闭环。
 *
 * 打开编辑器 → 新增一站 → 把当前地图视角设为关键帧 → 上移一章 →
 * 保存（POST 载荷断言：新站在场、顺序对、关键帧级联自洽）→ GET 回读 →
 * 刷新重开故事页 → 回读与保存前一致（narrator 与编辑器同源）。
 *
 * mock 档：有状态 spec 路由 stub（POST 落账、GET 回 POST 体）；
 * registry 注册 1 行（本文件）。组件级逻辑由 vitest 覆盖（39+21+3 例）。
 */
import { test, expect, type Page } from 'playwright/test';
import {
  awaitShellReady,
  defaultWorld,
  getJourneyAuth,
  seedAuthUser,
} from '../helpers/bootstrap';
import { installJourneyStubs } from '../fixtures/api-stubs';
import { MODE } from '../helpers/mode';

const SESSION_ID = 's-j96';

/** 初始两站规格（属主既有资产；编辑前的状态）。 */
function tourSpec() {
  return {
    schema_version: '1.1',
    metadata: { title: '罗马一日', session_id: SESSION_ID },
    chapters: [
      { id: 'tour-1', title: '斗兽场', narrative: '公元 80 年落成，罗马地标。',
        arc_role: 'introduction', image: 'https://img.example/colosseo.jpg', image_alt: '斗兽场遗迹' },
      { id: 'tour-2', title: '万神殿', narrative: '哈德良重建，穹顶之光。',
        arc_role: 'focus_dissection' },
    ],
    camera_keyframes: [
      { chapter_id: 'tour-1', t: 0, center: [12.4922, 41.8902], zoom: 16.5, pitch: 55, bearing: 30 },
    ],
    linked_widgets: [] as unknown[],
  };
}

function storyWorld() {
  const world = defaultWorld();
  world.sessionDetail = {
    session_id: SESSION_ID,
    title: '导览编辑器旅程会话',
    messages: [
      { role: 'user', content: '围绕罗马做两站叙事导览', created_at: '2026-12-22T08:00:00Z' },
      { role: 'assistant', content: '## 罗马一日\n\n两站导览已编排。', created_at: '2026-12-22T08:01:00Z' },
    ],
  };
  return world;
}

/** j4/j94 同缝：历史抽屉恢复属主会话（生产 responder 收口到该会话）。 */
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
async function openStory(page: Page): Promise<Page> {
  await page.keyboard.press('ControlOrMeta+k');
  await page.getByTestId('command-palette-input').fill('在故事视图打开当前会话');
  const popup = page.waitForEvent('popup');
  await page.getByRole('option', { name: /在故事视图打开当前会话/ }).click();
  const story = await popup;
  expect(await story.opener()).toBe(page);
  return story;
}

test.describe('journey-96 导览编辑器冒烟 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(300_000);

  test('打开编辑器 → 新增一站 → 当前视角设为关键帧 → 上移一章 → 保存 → 刷新回读一致', async ({ page }, testInfo) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    await seedAuthUser(page);

    // 有状态 spec 路由：GET 回最近保存体（初始 = tourSpec）；POST 落账并回执。
    const state: { saved: Record<string, unknown> | null; posts: number } = { saved: null, posts: 0 };
    await page.context().route(new RegExp(`/api/v1/storymap/sessions/${SESSION_ID}/spec$`), async (route) => {
      const auth = getJourneyAuth(page);
      expect(auth).not.toBeNull();
      expect(route.request().headers().authorization).toBe(`Bearer ${auth!.accessToken}`);
      if (route.request().method() === 'POST') {
        state.saved = route.request().postDataJSON() as Record<string, unknown>;
        state.posts += 1;
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ saved: true, revision: 1 + state.posts, title: '罗马一日' }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(state.saved ?? tourSpec()) });
    });
    await installJourneyStubs(page.context(), storyWorld());

    await restoreWorkspace(page, SESSION_ID);
    const story = await openStory(page);
    story.on('pageerror', (err) => pageErrors.push(err));

    // 编排视图就绪（已保存资产优先语义）。
    await expect(story.locator('[data-story-narrator]')).toBeVisible({ timeout: 30_000 });
    await expect(story.getByText('斗兽场').first()).toBeVisible({ timeout: 30_000 });

    // 属主入口 → 编辑器抽屉。
    await expect(story.getByTestId('tour-editor-toggle')).toBeVisible({ timeout: 15_000 });
    await story.getByTestId('tour-editor-toggle').click();
    const drawer = story.getByTestId('tour-editor-drawer');
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId('tour-editor-chapter-list').locator('li')).toHaveCount(2);

    // 新增一站（自动选中；标题输入落到新章）。
    await drawer.getByTestId('tour-editor-add-chapter').click();
    await expect(drawer.getByTestId('tour-editor-chapter-list').locator('li')).toHaveCount(3);
    await expect(drawer.getByTestId('tour-editor-title-input')).toHaveValue('新站点');

    // 当前视角设为关键帧：章级捕获（新章无帧 → 新建 t=0 落点帧）。
    await drawer.getByTestId('tour-editor-capture-chapter').click();
    const kfList = drawer.getByTestId('tour-editor-kf-list');
    await expect(kfList.locator('li')).toHaveCount(1);
    const zoomValue = await drawer.getByTestId('tour-editor-kf-zoom-0').inputValue();
    expect(zoomValue).not.toBe('');
    await drawer.screenshot({ path: testInfo.outputPath('j96-editor-keyframes.png') });

    // 上移一章：把第二行（万神殿）上移到第一位。
    await drawer.locator('[data-tour-chapter="tour-2"]')
      .getByRole('button', { name: /上移章节 万神殿/ }).click();
    const orderedIds = await drawer.getByTestId('tour-editor-chapter-list')
      .locator('li').evaluateAll((els) => els.map((el) => el.getAttribute('data-tour-chapter')));
    expect(orderedIds).toHaveLength(3);
    expect(orderedIds[0]).toBe('tour-2');
    expect(orderedIds[1]).toBe('tour-1');

    // 保存：POST 落账 + GET 回读 → 脏徽标消失。
    await drawer.getByTestId('tour-editor-save').click();
    await expect(story.getByTestId('tour-editor-dirty-badge')).toBeHidden({ timeout: 30_000 });
    await drawer.screenshot({ path: testInfo.outputPath('j96-editor-after-save.png') });
    expect(state.posts).toBe(1);
    const posted = state.saved as {
      chapters: Array<{ id: string; title: string; duration_hint_s: number }>;
      camera_keyframes: Array<{ chapter_id: string; t: number; zoom: number }>;
      linked_widgets: Array<{ chapter_id: string }>;
    };
    expect(posted.chapters.map((c) => c.id)).toEqual(['tour-2', 'tour-1', posted.chapters[2].id]);
    expect(posted.chapters[2].title).toBe('新站点');
    expect(posted.chapters[2].duration_hint_s).toBeGreaterThanOrEqual(2);
    expect(posted.camera_keyframes.filter((k) => k.chapter_id === posted.chapters[2].id)).toHaveLength(1);
    expect(posted.camera_keyframes.filter((k) => k.chapter_id === 'tour-1')).toHaveLength(1);

    await drawer.getByTestId('tour-editor-close').click();
    await expect(drawer).toBeHidden();

    // 刷新重开：回读（GET 回 POST 体）与保存前一致。
    await story.close();
    await restoreWorkspace(page, SESSION_ID);
    const story2 = await openStory(page);
    story2.on('pageerror', (err) => pageErrors.push(err));
    await expect(story2.locator('[data-story-narrator]')).toBeVisible({ timeout: 30_000 });
    await expect(story2.getByText('新站点').first()).toBeVisible({ timeout: 30_000 });
    // 顺序也随保存落定：narrator 首章为上移后的万神殿（tour-2）。
    const firstChapterId = await story2.locator('[data-story-narrator] [data-story-chapter]')
      .first().getAttribute('data-story-chapter');
    expect(firstChapterId).toBe('tour-2');
    // 编辑器再开：三章齐备（回读态与保存前一致）。
    await story2.getByTestId('tour-editor-toggle').click();
    await expect(story2.getByTestId('tour-editor-chapter-list').locator('li')).toHaveCount(3);
    await expect(story2.getByTestId('tour-editor-dirty-badge')).toBeHidden();
    await story2.getByTestId('tour-editor-drawer').screenshot({
      path: testInfo.outputPath('j96-reload-readback.png'),
    });
    await story2.close();

    expect(pageErrors).toEqual([]);
  });
});
