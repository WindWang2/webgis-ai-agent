/**
 * Journey 101 — 回合预算耗尽 typed 进展（ADR-0366 组 B）：空响应禁令的 UI 契约。
 *
 * 重 execute_python 链把 300s 回合预算烧完后，后端回 typed 预算耗尽
 * task_error（error_class=turn_timeout + tool_progress 明细 + 可操作提示），
 * 绝不是 generic「模型返回了空响应」。mock 档：world.chatScript 脚本化 SSE
 * （task_error + done），断言流契约与错误气泡 UI 双面。
 *
 * registry 注册 1 行（本文件，插在 j93 行之前）；修复前行为对照 =
 * planning/GOAL-20261230-P-PI-V112-INTEGRATION/b1-repro-before.log。
 */
import { test, expect, type Page } from 'playwright/test';
import {
  awaitShellReady,
  defaultWorld,
  seedAuthUser,
} from '../helpers/bootstrap';
import { installJourneyStubs } from '../fixtures/api-stubs';
import { sse } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SESSION_ID = 's-j101';

/** j23 同缝：捕获下一次 chat 流响应（SSE 契约断言面）。 */
function streamResponse(page: Page, timeout = 60_000): Promise<Response> {
  return page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      new URL(response.url()).pathname === '/api/v1/chat/stream',
    { timeout },
  );
}

/** 预算耗尽 typed 回合：typed 错误 + 工具进展明细（组 B 契约形状）。 */
function budgetExhaustedTurn(): string {
  return [
    sse('session', { session_id: SESSION_ID }),
    sse('task_start', { task_id: 't-j101', session_id: SESSION_ID }),
    sse('task_error', {
      task_id: SESSION_ID,
      session_id: SESSION_ID,
      turn_id: 'turn-j101',
      error:
        '回合预算耗尽：本轮已执行 3 个工具调用（在途 1 个）但模型未产出可见正文。' +
        '请缩小任务范围或拆分为多轮后重试；已执行进展见 tool_progress 字段。',
      error_class: 'turn_timeout',
      budget_s: 300,
      tool_progress: {
        executed_count: 3,
        executed: [
          { tool: 'execute_python', tool_call_id: 'c1', duration_ms: 41200 },
          { tool: 'execute_python', tool_call_id: 'c2', duration_ms: 63500 },
          { tool: 'webgis_execute', tool_call_id: 'c3', duration_ms: 9800 },
        ],
        open: [{ tool: 'execute_python', tool_call_id: 'c4', running_ms: 71000 }],
        executed_total_ms: 114500,
        elapsed_ms: 300400,
      },
    }),
    sse('done', { session_id: SESSION_ID }),
    'data: [DONE]\n\n',
  ].join('');
}

test('j101: 预算耗尽回合回 typed 进展而非空响应', async ({ page }) => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  await seedAuthUser(page);
  const world = defaultWorld();
  world.sessionDetail = {
    session_id: SESSION_ID,
    title: '预算耗尽进展旅程会话',
    messages: [
      { role: 'user', content: '跑一遍全城可达性批量计算', created_at: '2026-12-30T08:00:00Z' },
    ],
  };
  world.chatScript = [budgetExhaustedTurn()];
  await installJourneyStubs(page.context(), world);

  await page.goto('/');
  await awaitShellReady(page);
  // 打开既有会话（历史抽屉属主恢复，j4/j94/j96 同缝）。
  const listing = page.waitForResponse(
    (r) => r.request().method() === 'GET' && new URL(r.url()).pathname === '/api/v1/chat/sessions',
  );
  await page.getByRole('button', { name: '历史记录', exact: true }).click();
  const listed = await listing;
  expect(listed.status()).toBe(200);
  const drawer = page.locator('[role="dialog"][aria-labelledby="history-drawer-title"]');
  await drawer.getByRole('listitem').first().getByRole('button').first().click();
  await expect(drawer).not.toBeVisible();

  const stream = streamResponse(page);
  await page.getByRole('textbox').last().fill('继续跑剩余网格');
  await page.getByRole('textbox').last().press('Enter');
  const response = await stream;
  expect(response.status()).toBe(200);
  // text/event-stream 无 charset 时 response.text() 可能按 latin1 解码 ——
  // 显式按 UTF-8 解缓冲区（线上字节本身是 UTF-8）。
  const body = (await response.body()).toString('utf-8');
  // 流契约：typed 预算耗尽 + 工具进展（ASCII 字段）；generic 空响应的
  // error_class 必须缺席（DOM 断言补中文文案面）。
  expect(body).toContain('turn_timeout');
  expect(body).toContain('tool_progress');
  expect(body).toContain('execute_python');
  expect(body).toContain('"budget_s":300');
  expect(body).toContain('"executed_count":3');
  expect(body).not.toContain('empty_result');
  // UI 可见失败（错误回合通知携带同一文案）。
  await expect
    .poll(() => page.locator('[data-chat-message-index]').last().innerText(), {
      timeout: 15_000,
    })
    .toMatch(/预算耗尽/);
});
