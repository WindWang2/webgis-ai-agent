/** Journey 95 — Python 工作台 v4 可复现性链（ADR-0358）。
 * 两次同步运行（不同脚本指纹与产物）→ 运行历史选两次「对比」→ 并排视图
 * 显示脚本指纹不同与产物差异 → 「回放」第一次运行为只读草稿（载入原文 +
 * 回放横幅，不自动执行）→ **刷新页面** → localStorage 未保存草稿恢复
 * （「已恢复未保存的草稿」横幅 + 编辑器内容仍在；服务器历史仍是权威视图）。
 * mock 档：python_exec 全部端点为旅程内联确定性 stub；对比 stub 携带真实
 * 差异面（脚本指纹不同 + 产物增删），UI 不渲染即旅程失败。
 */
import { test, expect } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  awaitShellReady,
  authenticateShell,
  openRailTab,
  sendChat,
} from '../helpers/bootstrap';
import { sse } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SID = 's-j95';
const RUN_A = 'run-j95-a';
const RUN_B = 'run-j95-b';
const CODE_A = "print('j95 run A')";
const CODE_B = "print('j95 run B')";

const resultFor = (runId: string, sha: string, filename: string) => ({
  run_id: runId,
  session_id: SID,
  status: 'succeeded',
  mode: 'sync',
  ok: true,
  exit_code: 0,
  timed_out: false,
  duration_ms: 88,
  script: '<inline>',
  stdout: filename.replace('.geojson', '=3\n'),
  stderr: '',
  stdout_truncated: false,
  stderr_truncated: false,
  result_data: null,
  staged_inputs: [],
  created_files: [filename],
  modified_files: [],
  artifacts: [{
    workspace_path: filename,
    filename,
    ref_id: `ref:export/${filename}`,
    download_url: `/api/v1/export/download/${filename}`,
    media_type: 'application/geo+json; charset=utf-8',
    bytes: 256,
    geojson_ref: null,
  }],
  geojson_refs: [],
  result_images: [],
  error_code: null,
  error_message: null,
  correction_hint: null,
  created_at: '2026-12-21T00:00:00',
  finished_at: '2026-12-21T00:00:01',
});

const detailFor = (runId: string, sha: string, filename: string) => ({
  run_id: runId,
  session_id: SID,
  status: 'succeeded',
  mode: 'sync',
  script_label: '<inline>',
  code_sha256: sha,
  code_bytes: 42,
  input_refs: [],
  exit_code: 0,
  duration_ms: 88,
  stdout_summary: filename.replace('.geojson', '=3\n'),
  stderr_summary: '',
  stdout_truncated: false,
  stderr_truncated: false,
  error_code: null,
  error_message: null,
  correction_hint: null,
  result_data: null,
  result_images: [],
  staged_inputs: [],
  created_files: [filename],
  modified_files: [],
  created_at: '2026-12-21T00:00:00',
  finished_at: '2026-12-21T00:00:01',
});

const compareBody = {
  source_run_id: RUN_A,
  target_run_id: RUN_B,
  script: {
    same: false,
    source_sha256: 'a'.repeat(64),
    target_sha256: 'b'.repeat(64),
    source_bytes: 42,
    target_bytes: 42,
    source_label: '<inline>',
    target_label: '<inline>',
  },
  input_refs: { added: [], removed: [] },
  artifacts: { added: ['b-j95.geojson'], removed: ['a-j95.geojson'] },
  variables: { added: [], removed: [], type_changed: [] },
  packages: { added: [], removed: [], version_changed: [] },
  duration_ms: { source: 88, target: 96, delta: 8 },
  status: { source: 'succeeded', target: 'succeeded' },
};

// 回放 stub 镜像真后端的诚实口径：inline 运行代码不落库 → code_available
// =false + inline_unretained（不伪造原文）。工作台端经「本机草稿记忆」
// （运行成功时本地记住 run_id → 代码）带回原文，横幅披露来源。
const replayDraft = {
  source_run_id: RUN_A,
  session_id: SID,
  code: null,
  code_available: false,
  code_source: 'inline_unretained',
  script_path: null,
  input_refs: [],
  env_requirements: [],
  replay_of: RUN_A,
  source_status: 'succeeded',
  source_script_label: '<inline>',
  source_sha256: 'a'.repeat(64),
};

function bootstrapTurn(): string {
  return [
    sse('session', { session_id: SID }),
    sse('task_start', { task_id: 't-j95-bootstrap', session_id: SID }),
    sse('token', { content: '会话已建立，可以打开 Python 工作台。' }),
    sse('task_complete', { task_id: 't-j95-bootstrap' }),
    'data: [DONE]\n\n',
  ].join('');
}

test.describe('journey-95 对比 → 回放草稿 → 刷新恢复 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('两次运行 → 对比视图 → 回放草稿 → 刷新后草稿仍在', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    let syncPosts = 0;
    let compareGets = 0;
    let replayPosts = 0;
    const historyItems = () => {
      const items: Array<Record<string, unknown>> = [];
      if (syncPosts >= 1) items.push(detailFor(RUN_A, 'a'.repeat(64), 'a-j95.geojson'));
      if (syncPosts >= 2) items.push(detailFor(RUN_B, 'b'.repeat(64), 'b-j95.geojson'));
      return items;
    };

    // ── 同步 POST：第一次运行 A、第二次运行 B（不同指纹与产物）──
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      if (route.request().method() !== 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
          session_id: SID, items: historyItems(), truncated: false,
        }) });
      }
      syncPosts += 1;
      const body = syncPosts === 1
        ? resultFor(RUN_A, 'a'.repeat(64), 'a-j95.geojson')
        : resultFor(RUN_B, 'b'.repeat(64), 'b-j95.geojson');
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    });

    // ── 历史过滤 GET（带 query）──
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\?/, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SID, items: historyItems(), truncated: false,
      }) });
    });

    // ── detail / outputs（重开与状态面板用）──
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_A}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor(RUN_A, 'a'.repeat(64), 'a-j95.geojson')) }));
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_B}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor(RUN_B, 'b'.repeat(64), 'b-j95.geojson')) }));
    const outputsRoute = (route: { request: () => { method: () => string } }, runId: string, filename: string) => {
      if (route.request().method() !== 'GET') return route.fallback();
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: runId, session_id: SID, status: 'succeeded',
        artifacts: [{
          workspace_path: filename, filename, ref_id: `ref:export/${filename}`,
          download_url: `/api/v1/export/download/${filename}`,
          media_type: 'application/geo+json; charset=utf-8', bytes: 256, geojson_ref: null,
        }],
        geojson_refs: [], created_files: [filename], modified_files: [],
      }) });
    };
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_A}/outputs$`), (route) =>
      outputsRoute(route, RUN_A, 'a-j95.geojson'));
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_B}/outputs$`), (route) =>
      outputsRoute(route, RUN_B, 'b-j95.geojson'));

    // ── 对比（任意方向；真实差异面：指纹不同 + 产物增删）──
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/[^/]+\/compare\/[^/]+$/, (route) => {
      compareGets += 1;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(compareBody) });
    });

    // ── 回放（只读草稿：服务端诚实缺席 inline 原文；不建行不执行）──
    const replayUrls: string[] = [];
    await page.route(/\/python\/runs\/[^/]+\/replay$/, (route) => {
      replayPosts += 1;
      replayUrls.push(route.request().url());
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(replayDraft) });
    });

    // ── 依赖图预览 / 工作区（侧栏与工具栏用）──
    await page.route(/\/python\/workflow\/preview$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        nodes: [{ step_id: 'step_1', label: 'step 1', bound_variables: [], dependencies: [] }],
        edges: [], warnings: [],
      }) }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workspace/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SID,
        files: syncPosts >= 1 ? [{ path: 'a-j95.geojson', bytes: 256, modified_at: '2026-12-21T00:00:00' }] : [],
        total_bytes: syncPosts >= 1 ? 256 : 0, truncated: false,
      }) }));

    const world = defaultWorld();
    world.sessionDetail.session_id = SID;
    world.pushChat(bootstrapTurn());
    world.pushChat(bootstrapTurn());
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);

    await sendChat(page, '打开 Python 工作台做运行对比');
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();

    // ① 第一次运行（A）。
    await page.getByTestId('pyexec-cell-code').fill(CODE_A);
    await page.getByTestId('pyexec-cell-run').click();
    await expect(page.getByTestId('pyexec-stdout')).toContainText('a-j95=3', { timeout: 30_000 });
    await expect(page.getByTestId('pyexec-history-row').first()).toBeVisible({ timeout: 15_000 });

    // ② 第二次运行（B）。
    await page.getByTestId('pyexec-cell-code').fill(CODE_B);
    await page.getByTestId('pyexec-cell-run').click();
    await expect(page.getByTestId('pyexec-stdout')).toContainText('b-j95=3', { timeout: 30_000 });
    await expect.poll(async () => (await page.getByTestId('pyexec-history-row').count()), { timeout: 15_000 })
      .toBeGreaterThanOrEqual(2);
    expect(syncPosts).toBe(2);

    // ③ 选两次「对比」→ 并排视图：脚本指纹不同 + 产物差异。
    await page.getByTestId('pyexec-history-compare').nth(0).click();
    await page.getByTestId('pyexec-history-compare').nth(1).click();
    await expect(page.getByTestId('pyexec-compare-panel')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('pyexec-compare-script-same')).toContainText('脚本不同');
    await expect(page.getByTestId('pyexec-compare-sha-source')).not.toHaveText('');
    await expect(page.getByTestId('pyexec-compare-sha-target')).not.toHaveText('');
    await expect(page.getByTestId('pyexec-compare-artifacts')).toContainText('b-j95.geojson');
    await expect(page.getByTestId('pyexec-compare-artifacts')).toContainText('a-j95.geojson');
    expect(compareGets).toBe(1);

    // ④ 回放第一次运行为草稿：服务端诚实缺席（inline 不落库）→ 端经本机
    //    草稿记忆带回原文 + 回放横幅（不自动执行 —— 无第二次 POST /runs）。
    await page.locator('[data-testid="pyexec-history-replay-draft"][aria-label*="run-j95-a"]').click();
    await expect(page.getByTestId('pyexec-replay-banner')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('pyexec-hint')).toContainText('run-j95-a', { timeout: 15_000 });
    await expect.poll(async () => replayPosts, { timeout: 15_000 }).toBe(1);
    expect(replayUrls[0]).toContain(`/python/runs/${RUN_A}/replay`);
    expect(syncPosts).toBe(2); // 回放不自动执行
    await expect(page.getByTestId('pyexec-cell-code')).toHaveValue(CODE_A, { timeout: 15_000 });

    // ⑤ 刷新页面 → localStorage 未保存草稿恢复。mock 档刷新后面板会话不
    //    重建（j91 同款边界）—— 恢复决策按「恰一个会话有草稿」回退并在
    //    横幅披露来源会话（多会话时不猜）。
    await page.reload();
    // 刷新后 activeLeftTab 会从持久化状态恢复；不要无条件点击已选中的
    // Python tab——NavRail 对当前 tab 的语义是折叠面板，而不是激活。
    // 先等壳层设置入口出现并完成登录，再等 tab 恢复与面板开合状态。
    await expect(page.getByRole('button', { name: '设置', exact: true }))
      .toBeVisible({ timeout: 30_000 });
    await authenticateShell(page);
    const pyTab = page.locator('[role="tab"][aria-label*="Python 工作台"]').first();
    await expect(pyTab).toBeVisible({ timeout: 30_000 });
    if ((await pyTab.getAttribute('aria-selected')) !== 'true') {
      await pyTab.click();
    }
    await expect(pyTab).toHaveAttribute('aria-selected', 'true', { timeout: 30_000 });
    const panel = page.locator('#workspace-panel');
    if ((await panel.getAttribute('aria-hidden')) === 'true') {
      // 当前 tab 已选中：再点 tab 会折叠面板。展开必须走独立的展开按钮。
      await page.getByRole('button', { name: '展开面板', exact: true }).click();
    }
    await expect(panel).toHaveAttribute('aria-hidden', 'false', { timeout: 30_000 });
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('pyexec-drafts-restored')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('pyexec-drafts-restored')).toContainText('s-j95');
    await expect(page.getByTestId('pyexec-cell-code')).toHaveValue(CODE_A, { timeout: 15_000 });
    // 清除入口可用（本地草稿可被用户清掉）。
    await expect(page.getByTestId('pyexec-clear-drafts')).toBeVisible();

    expect(pageErrors).toEqual([]);
  });
});
