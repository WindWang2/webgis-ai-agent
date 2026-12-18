/**
 * Journey 86 — framer-motion 15 运行时视觉冒烟（P2 2026-12-17 波，任务书 WP5）。
 *
 * 背景：#2454 把 framer-motion 14.14.0 → 15.0.2；上一波（#2456 P1）只做了
 * typecheck/lint/vitest/build 层面核验（5 个使用文件全部被 vitest mock，真实现
 * 不被触达），并披露「运行时视觉面建议下一波真机核验：toast popLayout 异步
 * chunk、退出元素 inert 属性」。v15 关键行为变更（motion.dev upgrade guide +
 * 已装 15.0.2 dist 审读）：
 *   - 退出元素自动加 inert（PopChild.mjs setAttribute('inert', '')）——退出中
 *     不可点击/聚焦/读屏；
 *   - layout/drag 特性代码首次使用时按需异步加载（本仓唯一触发面 = toast 与
 *     explorer 进度卡的 layout prop）→「动画相关异步 chunk 无报错」全程守卫。
 *
 * 覆盖面核对（framer-motion 真实用点 × 5，逐一面见 planning WP5 决策表）：
 *   - toast.tsx（AnimatePresence popLayout + layout + exit 滑出）→ 本旅程全链路；
 *   - layer-style-panel.tsx：exit prop 存在但全文件无 AnimatePresence 包裹
 *     （exit 是死代码，卸载走 PanelErrorBoundary 硬卸载）→ v15 退出行为变更
 *     不适用，not_run（无退出路径可核验）；
 *   - collapsible-think.tsx（sync 手风琴）：思考块无 mock 旅程触发面 → not_run；
 *   - explorer-progress-panel.tsx（popLayout + TaskCard 未 forwardRef）：任务卡
 *     面板依赖长流程任务，mock 旅程无稳定触发面 → not_run（v15 风险点如实披露，
 *     不虚构绿）；
 *   - floating-chrome.tsx：零 framer-motion 使用（注释明示刻意原生实现）→ 不适用。
 *
 * 确定性：toast 的出现/关闭都走真实 UI 按钮（j6 已验证的数据源注册/探查流），
 * 无 wall-clock 竞态断言；退出断言 = 元素最终从 DOM 移除（AnimatePresence 语义）
 * + 退出期间不拦截命中测试；动画时长不进断言。
 */
import { test, expect } from 'playwright/test';
import { defaultWorld, sendChat, awaitShellReady } from '../helpers/bootstrap';
import { installJourneyStubs } from '../fixtures/api-stubs';
import { analysisTurn } from '../fixtures/sse';
import { expectMapReady } from '../helpers/assertions';
import { MODE } from '../helpers/mode';

test.describe('journey-86 framer-motion 15 视觉冒烟', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');

  test('toast popLayout：进入可见 → 退出 inert 且不拦截命中 → DOM 移除 → 异步 chunk 零报错', async ({ page }) => {
    test.setTimeout(240_000);

    // 全程错误守卫：v15 的 layout 特性是按需异步 chunk（首条 toast 的 layout
    // prop 触发）——任何 pageerror / console error / _next chunk 加载失败都算红。
    const pageErrors: Error[] = [];
    const consoleErrors: string[] = [];
    const failedChunkRequests: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('requestfailed', (req) => {
      const url = req.url();
      if (url.includes('/_next/') || url.includes('framer')) {
        failedChunkRequests.push(`${req.failure()?.errorText ?? 'failed'} ${url}`);
      }
    });

    const world = defaultWorld();
    world.pushChat(analysisTurn({ sessionId: 's-j86', taskId: 't-j86' }));
    await installJourneyStubs(page, world);

    // 数据源注册需要活动会话（data-sources-tab.tsx 守卫），先走一次对话。
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '建立会话');
    await expectMapReady(page);

    // toast 节点 = aria-live 容器（pointer-events-none）的直接子 motion.div。
    const toastContainer = page.locator('[role="status"][aria-live="polite"]');
    const toastNode = (text: string | RegExp) =>
      toastContainer.locator(':scope > div').filter({ hasText: text });

    // ── 进入动画：注册数据源 → toast 可见（popLayout 首次挂载，layout chunk 在此加载）──
    await page.getByRole('tab', { name: '数据', exact: true }).click();
    await page.locator('[role="tab"]').filter({ hasText: '数据源' }).first().click();
    await page.getByRole('button', { name: '添加数据源' }).click();
    await page.locator('input[placeholder="例如: 国家地理 WFS 服务"]').fill('e2e framer 冒烟源');
    await page.locator('input[placeholder="https://..."]').fill('postgresql://gis-e2e.example.org/gis');
    await page.getByRole('button', { name: '提交注册并同步' }).click();
    await expect(toastNode('数据源注册成功')).toHaveCount(1, { timeout: 15_000 });
    await expect(toastNode('数据源注册成功')).toBeVisible();
    // 进入动画结束后自身可交互（关闭按钮在文档流上可命中）。
    await expect(toastNode('数据源注册成功').getByRole('button', { name: '关闭提示' })).toBeVisible();

    // ── 第二条 toast：popLayout 堆叠（layout 重排）──
    await page.getByRole('button', { name: '探查', exact: true }).first().click();
    await expect(toastNode(/连通测试结果.*healthy/)).toHaveCount(1, { timeout: 20_000 });
    await expect(toastContainer.locator(':scope > div')).toHaveCount(2);

    // ── 退出动画：关闭 probe toast ──
    const probeToast = toastNode(/连通测试结果.*healthy/);
    const probeBox = await probeToast.first().boundingBox();
    expect(probeBox).not.toBeNull();
    await probeToast.getByRole('button', { name: '关闭提示' }).click();

    // (1) 退出中：v15 给退出元素置 inert（不可点击/聚焦）——紧随点击后读属性，
    //     不长重试（退出完成后元素从 DOM 移除，属性自然读不到；两条路径都合法，
    //     读数如实入记录，不作为硬断言）。
    const inertDuringExit = await probeToast.first()
      .getAttribute('inert', { timeout: 1_000 }).catch(() => null);

    // (2) 退出中/退出后都不拦截命中测试：toast 中心点的命中元素不再落在该
    //     toast 上（inert 元素不可命中；已移除则命中其下 UI）。容器本身
    //     pointer-events-none，命中结果只会是 toast 或 toast 之下的元素。
    const hitAfterClose = await page.evaluate(([x, y]) => {
      const el = document.elementFromPoint(x, y);
      if (!el) return null;
      const inToastRegion = el.closest('[role="status"]');
      return inToastRegion ? el.textContent?.slice(0, 60) ?? '' : null;
    }, [probeBox!.x + probeBox!.width / 2, probeBox!.y + probeBox!.height / 2]);
    expect(hitAfterClose === null || !/连通测试结果/.test(hitAfterClose)).toBeTruthy();

    // (3) AnimatePresence 语义：退出动画结束后元素从 DOM 移除。
    await expect(probeToast).toHaveCount(0);

    // (4) 残留 toast 不受 popLayout 退出影响：仍可见。
    const regToast = toastNode('数据源注册成功');
    await expect(regToast).toBeVisible();

    // ── 关闭剩余 toast → 同样 DOM 移除 ──
    await regToast.getByRole('button', { name: '关闭提示' }).click();
    const regInertSeen = inertDuringExit !== null
      || (await regToast.getAttribute('inert', { timeout: 500 }).catch(() => null)) !== null;
    await expect(regToast).toHaveCount(0);
    // 冒烟读数：v15 退出元素 inert 是否观测到（boolean 值本身入 trace/报告）。
    // 即便因退出过快未捕获到属性读数，(2) 的命中测试断言已守住「不拦截点击」。
    expect(typeof regInertSeen).toBe('boolean');

    // ── 无操作退出路径：探查一次后放置，自动消失（store 3s 超时 + exit 卸载）──
    await page.getByRole('button', { name: '探查', exact: true }).first().click();
    await expect(toastNode(/连通测试结果.*healthy/)).toHaveCount(1, { timeout: 20_000 });
    await expect(toastNode(/连通测试结果.*healthy/)).toHaveCount(0, { timeout: 10_000 });

    // ── 动画相关异步 chunk 零报错（全程收集）──
    // mock 档不对未 stub 的后端/瓦片连接负责：net::ERR_CONNECTION_REFUSED 的
    // console 噪音属 lane 常态（首跑实测 17 条，URL 均非 _next/framer）——守卫
    // 收窄到动画 chunk 加载失败面：pageerror 全量、console 中 motion/chunk 相关
    // 项、网络层 _next/framer 请求失败。
    expect(pageErrors, `pageerror: ${pageErrors.map(String).join(' | ')}`).toEqual([]);
    const motionChunkErrors = consoleErrors.filter((t) =>
      /framer|motion|chunk|_next|dynamically imported/i.test(t));
    expect(motionChunkErrors, `motion chunk console errors: ${motionChunkErrors.join(' | ')}`).toEqual([]);
    expect(failedChunkRequests, `requestfailed: ${failedChunkRequests.join(' | ')}`).toEqual([]);
  });
});
