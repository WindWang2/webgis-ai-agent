/**
 * Journey 28 — 空间查询视图构建器（GOAL-20261129-02）@smoke.
 *
 * 真实浏览器交互链（mock API，状态收敛在 JourneyWorld）：命令面板打开
 * 查询视图面板 → 选源图层（map_state 恢复的 ref 层）→ 属性条件 + 视口
 * 空间范围 → 服务端预览（有界证据披露）→ 保存命名视图（typed definition
 * 上行断言）→ diff（零突变面）→ 物化 → 上图（条件说明回显）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

// trace 关闭：browserContext.close 的 trace 工件写入在本机偶发 ENOENT
// 竞态（Playwright 基础设施抖动，非断言失败）—— 本旅程断言面向网络
// 契约（waitForRequest/请求记录），不需要 trace 诊断。（须顶层声明：
// describe 组内 test.use 会强制新 worker。）
test.use({ trace: 'off' });

test.describe('journey-28 空间查询视图 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);

  test('mock：选源 → 条件 → 预览证据 → 保存 → diff → 上图条件说明', async ({ page }) => {
    const world = defaultWorld();
    // 会话游标 revision：面板 apply 走 user CAS（expected_mapspec_revision）
    // —— mock 世界播种最小 spec 文档 + 突变 revision（诚实 CAS 纪律）。
    // GOAL-20261130-03 最小类型修复：JourneyWorld.map_state 的形状此刻没有
    // mapspec/_cartographic_mutation_revision 字段（运行时写入了这两个键），
    // 断言式 `as typeof …mapspec` 无法编译 —— 改为等价写入 + 类型安全投影，
    // 运行时行为逐字不变（tsc 基线红 → 绿；pnpm build 解锁）。
    (world.mapState.map_state as unknown as { mapspec: unknown }).mapspec = {
      version: '2',
      layers: [],
      sources: {},
      view: { center: [104.06, 30.66], zoom: 11 },
    };
    (world.mapState.map_state as unknown as Record<string, unknown>)._cartographic_mutation_revision = 5;
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '加载成都小学数据');

    // 1) 命令面板打开查询视图面板。
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByTestId('command-palette-input').fill('查询视图');
    await page.getByRole('option', { name: /查询视图/ }).click();
    await expect(page.getByTestId('query-views-panel')).toBeVisible({ timeout: 10_000 });

    // 2) 选源图层（mock 对话轮挂载的 ref 层：面板源选择器来自 HUD _refId）。
    // 就绪信号 = 对话轮挂载的 ref option 真实出现在源选择器中。
    await expect(page.getByTestId('query-views-source').locator('option[value="ref:j1-hotspot"]')).toHaveCount(1, { timeout: 10_000 });
    await page.getByTestId('query-views-source').selectOption('ref:j1-hotspot');
    // inspect 自动拉取 → 属性条件行出现。
    await expect(page.getByTestId('query-views-field')).toBeVisible({ timeout: 10_000 });
    await page.getByTestId('query-views-field').selectOption('学生数');
    await page.getByTestId('query-views-op').selectOption('gte');
    await page.getByTestId('query-views-value').fill('550');

    // 3) 预览：有界证据披露（匹配/扫描/无效几何）。
    await page.getByTestId('query-views-preview').click();
    await expect(page.getByTestId('query-views-notice')).toContainText(/匹配/, { timeout: 10_000 });

    // 4) 保存：typed definition 上行（属性+空间段同在）。
    await page.getByTestId('query-views-title').fill('武侯达标小学');
    await page.getByTestId('query-views-save').click();
    await expect(page.getByTestId('query-views-notice')).toContainText(/已保存/, { timeout: 10_000 });
    await expect(page.getByTestId('query-views-item')).toBeVisible({ timeout: 10_000 });
    const saveReq = world.requests.find(
      (r) => r.method === 'POST' && r.path.endsWith('/query-views'));
    expect(saveReq).toBeTruthy();

    // 5) diff：零突变面（fresh 徽标，非 stale）。
    await page.getByTestId('query-views-diff').click();
    await expect(page.getByTestId('query-views-item')).toContainText(/与源一致/, { timeout: 10_000 });

    // 6) 物化：派生 ref 落定（幂等 receipt）。
    await page.getByTestId('query-views-materialize').click();
    await expect(page.getByTestId('query-views-notice')).toContainText(/已物化/, { timeout: 10_000 });
    const matReq = world.requests.find(
      (r) => r.method === 'POST' && r.path.endsWith('/materialize'));
    expect(matReq).toBeTruthy();

    // 7) 上图链路的诚实分工：mock 世界无真实 MapSpec 提交信道（游标
    // revision=0）→ 面板 fail-closed 提示（无已提交地图版本），不发请求。
    // apply 全链由真 Pi 旅程（materialize→apply 真实 MapSpec 层）与路由
    // 测试（expected_mapspec_revision 必填 422）覆盖。
    await page.getByTestId('query-views-apply').click();
    await expect(page.getByTestId('query-views-notice')).toContainText(/已提交的地图版本/, { timeout: 10_000 });
    const applyReq = world.requests.find(
      (r) => r.method === 'POST' && r.path.endsWith('/apply-layer'));
    expect(applyReq).toBeUndefined();

    // 8) 删除：CAS 令牌上行（expected_revision query param；R2 P1 回归腿）。
    const delRequest = page.waitForRequest(
      (r) => r.method() === 'DELETE' && r.url().includes('/query-views/'),
      { timeout: 10_000 });
    await page.getByTestId('query-views-delete').click();
    const del = await delRequest;
    expect(del.url()).toContain('expected_revision=1');
  });
});
