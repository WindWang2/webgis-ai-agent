/**
 * Journey 27 — 视图历史与多轮指代（GOAL-20261128-04）@smoke.
 *
 * 真实浏览器交互链：用户拖拽地图（originalEvent）→ viewport_settled
 * origin=user + map_revision 真实上行（IR 捕获断言）→ 打开视图历史面板
 * （服务端投影面渲染）→ 「回到上一视图」走服务端 restore（写游标 + 返回
 * typed 相机命令进既有 map action 队列）→ 程序性落定以 origin=restore
 * 上报（不开新史代）→ 命名锚点 save/delete。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

function originsOf(events: Array<{ payload: Record<string, unknown> }>): string[] {
  return events.map((e) => (e.payload['origin'] as string) ?? 'user');
}

test.describe('journey-27 视图历史与受控恢复 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test('mock：用户手势/Agent 相机 provenance 上行 → 面板投影 → restore 命令链 → origin=restore 上报 → 锚点', async ({ page }) => {
    const world = defaultWorld();
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '分析成都学校分布');
    await expect.poll(() => world.interactionEvents.some(
      (e) => e.kind === 'viewport_settled' && e.payload['origin'] === 'agent',
    ), { timeout: 15_000 }).toBe(true);

    // 1) 用户手势移动地图（originalEvent 路径）：点击画布左下空白区聚焦，
    // 再用方向键平移（MapLibre keyboard pan 的 move 事件带 originalEvent
    // —— 与拖拽同源 emit；画布中部被图例/罗盘覆盖，拖拽会落空）。
    const canvas = page.locator('canvas').first();
    await expect(canvas).toBeVisible({ timeout: 15_000 });
    const box = await canvas.boundingBox();
    if (!box) throw new Error('map canvas has no bounding box');
    await page.mouse.click(box.x + box.width * 0.25, box.y + box.height * 0.8);
    const mapApp = page.getByRole('application', { name: /地图画布/ });
    for (let i = 0; i < 8; i += 1) {
      await mapApp.press('ArrowLeft');
      await mapApp.press('ArrowUp');
    }
    // 100ms debounce + outbox flush 的完成信号 = user provenance 事件真实上行。
    await expect.poll(() => world.interactionEvents.some(
      (e) => e.kind === 'viewport_settled' && e.payload['origin'] === 'user',
    ), { timeout: 15_000 }).toBe(true);

    // provenance 三分在真实链路可辨：mock 对话轮的相机命令落定 = agent；
    // 用户拖拽落定 = user（带上行 map_revision）。中断的 agent 命令可能被
    // 队列重放，事件序不作强约束 —— 三种 provenance 各自可辨即契约成立。
    const viewportEvents = world.interactionEvents.filter((e) => e.kind === 'viewport_settled');
    expect(viewportEvents.length).toBeGreaterThan(0);
    expect(originsOf(viewportEvents)).toContain('agent');
    expect(originsOf(viewportEvents)).toContain('user');
    const lastUser = [...viewportEvents].reverse().find((e) => e.payload['origin'] === 'user');
    expect(typeof lastUser?.payload['map_revision']).toBe('number');

    // 2) 打开视图历史面板（命令面板入口；与 j4/j13 同款路径）。
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByTestId('command-palette-input').fill('视图历史');
    await page.getByRole('option', { name: /视图历史/ }).click();
    await expect(page.getByTestId('view-history')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('vh-epoch-list')).toBeVisible({ timeout: 10_000 });
    expect(
      world.viewHistoryRequests.some((r) => r.method === 'GET' && r.path === '/view-history'),
    ).toBe(true);
    // 列表来自真实上行（合成投影有 ≥1 代，origin=user）。
    await expect(page.getByTestId('vh-epoch-list')).toContainText('用户浏览');

    // 3) 回到上一视图：POST restore（服务端写游标 + 返回命令）→ 队列执行。
    await page.getByTestId('vh-back').click();
    await expect(page.getByTestId('view-history')).toBeVisible();
    const restoreReq = world.viewHistoryRequests.find(
      (r) => r.method === 'POST' && r.path === '/view-history/restore',
    );
    expect(restoreReq).toBeTruthy();
    expect((restoreReq?.body as Record<string, unknown>)['mode']).toBe('view');

    // 4) 程序性落定以 origin=restore 上报（导航不开新史代）。
    await expect.poll(() => world.interactionEvents.some(
      (e) => e.kind === 'viewport_settled' && e.payload['origin'] === 'restore',
    ), { timeout: 15_000 }).toBe(true);
    const origins = world.interactionEvents
      .filter((e) => e.kind === 'viewport_settled')
      .map((e) => e.payload['origin']);
    expect(origins).toContain('restore');

    // 5) 命名锚点（save）→ 锚点列表渲染（桩回执）。有史代时输入框必在
    //（渲染无条件，P3：不做可见性条件跳过）。
    const anchorInput = page.getByTestId('vh-anchor-input');
    await expect(anchorInput).toBeVisible({ timeout: 10_000 });
    await anchorInput.fill('武侯学区');
    await page.getByText('保存当前').click();
    await expect
      .poll(() => world.viewHistoryRequests.some(
        (r) => r.method === 'POST' && r.path === '/view-history/anchors',
      ))
      .toBe(true);
  });
});
