/** Journey 77 — Pi 会话分叉族 v2（ADR-0344 WP7）。旅程面：会话内
 * ContinuationPanel（检查点定位 turn-2）→ 从第 2 个 turn 分叉 → 恢复
 * 结果 resumed 披露 → 分叉族树面板显示 2 个节点（分叉成功广播即时重拉）
 * → 点击分叉节点经宿主 selectSession 链路进入分叉会话。mock 档：fork /
 * fork-tree / runtime 三面均为旅程内有状态路由（分叉动作前族树只有族根
 * —— 非分叉族整卡隐藏的诚实缺席语义一并钉住）。
 */
import { test, expect } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  sendChat,
  awaitShellReady,
} from '../helpers/bootstrap';
import { analysisTurn } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const FORK_SID = 'fork-j77a';

test.describe('journey-77 会话分叉族树 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('3 turn 会话 → 从第 2 个 turn 分叉（resumed）→ 族树 2 节点 → 跳转分叉会话', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    world.pushChat(analysisTurn({
      sessionId: 's-j1', taskId: 't-j77',
      summary: '三个 turn 的会话已就绪（检查点定位于第 2 个 turn）。',
    }));
    await bootstrapMock(page, world);

    // ── 分叉族 mock 面（有状态：分叉动作前族树只有族根）─────────────────
    let forked = false;
    const forkDetailRequests: number[] = [];
    // runtime continuation：检查点定位 turn-j77-2（分叉动作事实源；面板
    // 从同一视图的 turn_id 派生 forkTurn —— 宿主不传 forkTurnId 的生产路径）。
    await page.route(/\/api\/v1\/chat\/sessions\/[^/]+\/runtime(\?.*)?$/, (route) => {
      if (!forked) {
        return route.fulfill({
          status: 200, contentType: 'application/json',
          body: JSON.stringify({
            continuation: {
              available: true,
              checkpoint_id: 'cc-j77-c2', fingerprint: 'fp-j77', sequence: 2,
              turn_id: 'turn-j77-2',
              task_position: {
                completed: [{ step_id: 's1', goal: 'turn-1 完成' }],
                pending: [],
              },
            },
          }),
        });
      }
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ continuation: { available: false } }),
      });
    });
    await page.route(/\/api\/v1\/chat\/sessions\/s-j1\/fork$/, (route) => {
      forked = true;
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          forked: true, idempotent: false,
          session_id: FORK_SID, source_session_id: 's-j1',
          turn_id: 'turn-j77-2',
          continuation: {
            restore: 'resumed', checkpoint_found: true,
            checkpoint_id: 'cc-j77-fork-c1',
            restore_vocabulary: ['resumed', 'requires_replan', 'absent', 'blocked'],
            alias_inherited: false,
          },
          usage_baseline: {
            inherited: false, cost_not_inherited: true,
            source_at_fork: { available: false },
          },
        }),
      });
    });
    await page.route(/\/api\/v1\/chat\/sessions\/[^/]+\/fork-tree$/, (route) => {
      const members = [
        {
          session_id: 's-j1', parent_session_id: '', forked_from_turn: '',
          created_at: null, restore: '', checkpoint_found: false, depth: 0,
        },
        ...(forked
          ? [{
              session_id: FORK_SID, parent_session_id: 's-j1',
              forked_from_turn: 'turn-j77-2', created_at: 1700000000,
              restore: 'resumed', checkpoint_found: true, depth: 1,
            }]
          : []),
      ];
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ family_root: 's-j1', members, truncated: false }),
      });
    });
    // 分叉会话详情（跳转后 selectSession 拉取；计数证明「进入了分叉会话」）。
    await page.route(new RegExp(`/api/v1/chat/sessions/${FORK_SID}$`), (route) => {
      forkDetailRequests.push(1);
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(world.sessionDetail),
      });
    });

    await page.goto('/');
    await awaitShellReady(page);
    // 首屏即对话面板（j17 同款：active tab 再点击会收起面板）。
    await sendChat(page, '准备一个有三个 turn 的会话');

    // ① 检查点面板在账（continuation available + turn-2）→ 分叉按钮可见。
    const forkBtn = page.getByTestId('continuation-fork');
    await expect(forkBtn).toBeVisible({ timeout: 30_000 });

    // ② 从第 2 个 turn 分叉 → 恢复结果 resumed 披露（新会话 id + 词表值）。
    await forkBtn.click();
    await expect(page.getByTestId('continuation-fork-result')).toContainText(
      FORK_SID, { timeout: 30_000 },
    );
    await expect(page.getByTestId('continuation-fork-result')).toContainText('resumed');

    // ③ 分叉族树面板显示 2 个节点（族根 + 分叉成员；分叉成功广播即时重拉）。
    await expect(page.getByTestId('fork-tree-panel')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('fork-tree-node-fork-j77a')).toBeVisible();
    await expect(page.getByTestId('fork-tree-node-s-j1')).toBeVisible();

    // ④ 点击分叉节点 → 进入分叉会话（宿主 selectSession：详情拉取在账）。
    await page.getByTestId('fork-tree-node-fork-j77a').click();
    await expect
      .poll(() => forkDetailRequests.length, { timeout: 30_000 })
      .toBeGreaterThan(0);

    expect(pageErrors).toEqual([]);
  });
});
