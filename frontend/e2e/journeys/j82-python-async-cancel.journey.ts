/** Journey 82 — Python 工作台 v2：异步运行 → 轮询到完成 → 取消另一次运行被
 * 立即中断 → 状态为 cancelled（ADR-0348 WP1/WP2/WP7）。
 *
 * 旅程面：异步开关打开 → POST /python/runs?mode=async 立即受理（run_id +
 * status=queued）→ 轮询 GET detail 到 succeeded → 再次异步提交 → 轮询中
 * 取消按钮可用 → cancel 端点命中 → 轮询到 cancelled 状态 chip。
 * mock 档：python_exec 端点全部 page.route 内联 fixtures。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, openRailTab, sendChat } from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SID = 's-j82';

function detailFor(status: string, stdout: string) {
  return {
    run_id: 'run-j82',
    session_id: SID,
    status,
    mode: 'async',
    script_label: '<inline>',
    code_sha256: 'c'.repeat(64),
    code_bytes: 24,
    input_refs: [],
    exit_code: status === 'succeeded' ? 0 : null,
    duration_ms: status === 'succeeded' ? 120 : null,
    stdout_summary: stdout,
    stderr_summary: null,
    stdout_truncated: false,
    stderr_truncated: false,
    error_code: status === 'cancelled' ? 'PYTHON_RUN_CANCELLED' : null,
    error_message: status === 'cancelled' ? 'cancelled by request; partial output retained' : null,
    correction_hint: null,
    created_at: '2026-12-17T00:00:00',
    finished_at: status === 'queued' || status === 'running' ? null : '2026-12-17T00:00:01',
  };
}

test.describe('journey-82 Python 异步运行与中断取消 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('异步运行 → 轮询到完成 → 取消另一次运行 → cancelled', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    let asyncPosts = 0;
    let run1Polls = 0;
    let run2Polls = 0;
    let cancelHit = false;
    const state = { first: 'running' as string, second: 'running' as string };

    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\?mode=async$/, async (route) => {
      asyncPosts += 1;
      const runId = asyncPosts === 1 ? 'run-j82' : 'run-j82-2';
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          run_id: runId, session_id: SID, status: 'queued', mode: 'async',
          queue_position: 0, created_at: '2026-12-17T00:00:00',
        }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        // 非异步 POST（不应发生 —— 旅程走异步开关）；诚实兜底。
        await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'busy' }) });
        return;
      }
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ session_id: SID, items: [], truncated: false }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82$/, async (route) => {
      run1Polls += 1;
      if (run1Polls >= 2) state.first = 'succeeded';
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor(state.first, state.first === 'succeeded' ? 'async-done-42\n' : '')),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82-2$/, async (route) => {
      run2Polls += 1;
      if (cancelHit) state.second = 'cancelled';
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ ...detailFor(state.second, 'partial:tick\n'), run_id: 'run-j82-2' }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82-2\/cancel$/, async (route) => {
      cancelHit = true;
      await route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          run_id: 'run-j82-2', status: 'cancelled', cancelled: true,
          message: '运行已中断，已产生的输出摘要已保留',
        }),
      });
    });
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82\/outputs$/, async (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ run_id: 'run-j82', session_id: SID, status: 'succeeded', artifacts: [], geojson_refs: [], created_files: [], modified_files: [] }),
      }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82-2\/outputs$/, async (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ run_id: 'run-j82-2', session_id: SID, status: 'cancelled', artifacts: [], geojson_refs: [], created_files: [], modified_files: [] }),
      }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82\/state$/, async (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          run_id: 'run-j82', session_id: SID, status: 'succeeded', available: true,
          variables: [{ name: 'total', type: 'int', bytes: 28 }],
          packages: [], declared_imports: [], missing_packages: [],
        }),
      }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-j82-2\/state$/, async (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          run_id: 'run-j82-2', session_id: SID, status: 'cancelled', available: false,
          variables: [], packages: [], declared_imports: [], missing_packages: [],
        }),
      }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workspace/, (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ session_id: SID, files: [], total_bytes: 0, truncated: false }),
      }));

    const world = defaultWorld();
    world.pushChat(analysisTurn({ sessionId: 's-j82', taskId: 't-j82' }));
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    await sendChat(page, '你好');
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();

    // ── 第一次异步运行：立即受理 → 轮询到完成 ──
    await page.getByTestId('pyexec-async-toggle').check();
    const editor = page.getByLabel('Python 代码', { exact: true });
    await editor.fill("print('async-done-42')");
    await page.getByTestId('pyexec-cell-run').click();

    await expect.poll(async () => asyncPosts).toBe(1);
    await expect(page.getByTestId('pyexec-stdout')).toContainText('async-done-42', { timeout: 30_000 });
    await expect(page.getByTestId('pyexec-state-var-row')).toContainText('total');

    // ── 第二次异步运行：轮询期间取消 → cancelled 状态 ──
    await editor.fill("while True:\n    print('tick', flush=True)");
    await page.getByTestId('pyexec-cell-run').click();
    await expect.poll(async () => asyncPosts).toBe(2);
    await expect.poll(async () => run2Polls).toBeGreaterThanOrEqual(1);

    // 轮询期间取消按钮可用（ADR-0348 WP1 语义）→ 点击 → 立即中断。
    await expect(page.getByTestId('pyexec-cancel-run')).toBeEnabled({ timeout: 15_000 });
    await page.getByTestId('pyexec-cancel-run').click();
    await expect.poll(() => cancelHit).toBe(true);
    await expect(page.getByTestId('pyexec-status-cancelled').first()).toBeVisible({ timeout: 30_000 });

    expect(asyncPosts).toBe(2);
    expect(cancelHit).toBe(true);
    expect(pageErrors).toEqual([]);

    await page.screenshot({ path: '../docs/assets/adr-0348-j82-async-cancel.png', fullPage: false });
    console.log('J82_MOCK_MEASUREMENTS ' + JSON.stringify({
      asyncPosts, run1Polls, run2Polls, cancelHit,
    }));
  });
});
