/** Journey 91 — Python 工作台 v3 全链（ADR-0354）。
 * 环境声明单元格声明一个不可用的包 → 运行被拒绝并列出缺失项（结构化
 * env_check）→ 修正声明 → 异步运行 → 终态产物经确认表单（标题 + 必填
 * license）「出版」走既有出版链并在工作台披露结果 → 再次异步运行并在
 * **刷新页面**后轮询恢复到完成（sessionStorage 在途清单；不重复提交）。
 * mock 档：python_exec 全部端点为旅程内联确定性 stub；publish stub 镜像
 * 真后端的作者门（license 为空 → 422），UI 请求体不过门即旅程失败。
 */
import { test, expect } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  awaitShellReady,
  openRailTab,
  sendChat,
} from '../helpers/bootstrap';
import { sse } from '../fixtures/sse';
import { MODE } from '../helpers/mode';

const SID = 's-j91';
const RUN_PUBLISH = 'run-j91-publish';
const RUN_RESTORE = 'run-j91-restore';
const GEOJSON_REF = 'ref:geojson-j91';

const detailFor = (runId: string, status: string) => ({
  run_id: runId,
  session_id: SID,
  status,
  mode: 'async',
  script_label: '<inline>',
  code_sha256: 'd'.repeat(64),
  code_bytes: 42,
  input_refs: [],
  exit_code: status === 'succeeded' ? 0 : null,
  duration_ms: status === 'succeeded' ? 120 : null,
  stdout_summary: status === 'succeeded' ? 'features=3\n' : '',
  stderr_summary: '',
  stdout_truncated: false,
  stderr_truncated: false,
  error_code: null,
  error_message: null,
  correction_hint: null,
  result_data: null,
  result_images: [],
  staged_inputs: [],
  created_files: ['stations.geojson'],
  modified_files: [],
  created_at: '2026-12-19T00:00:00',
  finished_at: status === 'succeeded' ? '2026-12-19T00:00:01' : null,
});

const artifact = {
  workspace_path: 'stations.geojson',
  filename: 'stations.geojson',
  ref_id: 'ref:export/stations.geojson',
  download_url: '/api/v1/export/download/stations.geojson',
  media_type: 'application/geo+json; charset=utf-8',
  bytes: 512,
  geojson_ref: GEOJSON_REF,
};

function bootstrapTurn(): string {
  return [
    sse('session', { session_id: SID }),
    sse('task_start', { task_id: 't-j91-bootstrap', session_id: SID }),
    sse('token', { content: '会话已建立，可以打开 Python 工作台。' }),
    sse('task_complete', { task_id: 't-j91-bootstrap' }),
    'data: [DONE]\n\n',
  ].join('');
}

test.describe('journey-91 环境声明 → 异步 → 出版 → 刷新恢复 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('env 拒绝 → 修正 → 异步出版 → 第二次异步运行刷新后轮询恢复', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    let syncPosts = 0;
    let asyncPosts = 0;
    let publishPosts = 0;
    const publishBodies: Array<Record<string, unknown>> = [];
    let restorePolls = 0;
    let restoreTerminal = false;
    const asyncBodies: Array<Record<string, unknown>> = [];
    const historyItems = () => {
      const items: Array<Record<string, unknown>> = [];
      if (syncPosts >= 1) items.push(detailFor('run-env-reject', 'failed'));
      if (asyncPosts >= 1) items.push(detailFor(RUN_PUBLISH, 'succeeded'));
      if (asyncPosts >= 2) items.push(detailFor(RUN_RESTORE, restoreTerminal ? 'succeeded' : 'running'));
      return items;
    };

    // ── 同步 POST（无 query）：第一次被环境声明拒绝 ──
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs$/, async (route) => {
      if (route.request().method() !== 'POST') {
        // 无 query 的历史 GET（refreshSidebars 无过滤时）也披露真实台账。
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
          session_id: SID, items: historyItems(), truncated: false,
        }) });
      }
      syncPosts += 1;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: 'run-env-reject', session_id: SID, status: 'failed', mode: 'sync',
        ok: false, exit_code: -1, timed_out: false, duration_ms: 3,
        script: '<inline>', stdout: '', stderr: '',
        stdout_truncated: false, stderr_truncated: false,
        result_data: { env_check: { ok: false, missing: [
          { name: 'not-installable-pkg', declared: 'not-installable-pkg>=1.0', reason: 'missing', installed: null },
        ] } },
        env_check: { ok: false, missing: [
          { name: 'not-installable-pkg', declared: 'not-installable-pkg>=1.0', reason: 'missing', installed: null },
        ] },
        staged_inputs: [], created_files: [], modified_files: [], artifacts: [], geojson_refs: [],
        result_images: [],
        error_code: 'PYTHON_ENV_UNSATISFIED',
        error_message: 'Environment declaration not satisfied: not-installable-pkg>=1.0（未安装）',
        correction_hint: '环境声明单元格只检查不安装：请修正声明后重新运行。',
        created_at: '2026-12-19T00:00:00', finished_at: '2026-12-19T00:00:01',
      }) });
    });

    // ── 异步 POST：受理（请求体核对声明随行；两次受理 = 出版运行 + 恢复运行）──
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\?mode=async$/, async (route) => {
      asyncPosts += 1;
      asyncBodies.push(route.request().postDataJSON() as Record<string, unknown>);
      const runId = asyncPosts === 1 ? RUN_PUBLISH : RUN_RESTORE;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: runId, session_id: SID, status: 'queued', mode: 'async',
        queue_position: 0, created_at: '2026-12-19T00:00:00',
      }) });
    });

    // ── detail 轮询：出版运行两次即终态；恢复运行刷新后第 2 次 detail 起终态 ──
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_PUBLISH}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor(RUN_PUBLISH, 'succeeded')) }));
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_RESTORE}$`), async (route) => {
      restorePolls += 1;
      if (restorePolls >= 3) restoreTerminal = true;
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor(RUN_RESTORE, restoreTerminal ? 'succeeded' : 'running')) });
    });

    const outputsBody = (runId: string) => ({
      run_id: runId, session_id: SID, status: 'succeeded',
      artifacts: [artifact], geojson_refs: [GEOJSON_REF],
      created_files: ['stations.geojson'], modified_files: [],
    });
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_PUBLISH}/outputs$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(outputsBody(RUN_PUBLISH)) }));
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_RESTORE}/outputs$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(outputsBody(RUN_RESTORE)) }));

    // ── 出版（既有出版链受理面；durable 物化在 stub 之外）──
    // stub 镜像真后端的作者门：license 为空 → 422 license_unknown（与
    // publish.py 的 license_blocker_if_missing 同语义）—— UI 若不携带
    // 作者声明的 license，旅程在此失败，而不是被 stub 掩盖成成功。
    await page.route(new RegExp(`/api/v1/sessions/[^/]+/python/runs/${RUN_PUBLISH}/publish$`), async (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      expect(body.confirm).toBe(true);
      expect(body.ref_id).toBe('ref:export/stations.geojson');
      if (typeof body.license !== 'string' || body.license.trim().length === 0) {
        return route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({
          detail: { reason: 'license_unknown', message: '发布许可未声明（license 必填；版权不明不可发布）' },
        }) });
      }
      publishBodies.push(body);
      publishPosts += 1;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        run_id: RUN_PUBLISH, ref_id: body.ref_id, publication_id: 'pub-j91',
        product_id: 'prod-j91', version: 1, status: 'draft',
        title: 'stations.geojson', job: { job_id: 9001, status: 'submitted' },
      }) });
    });

    // 历史与工作区（侧栏刷新用；终态后披露产物文件）。
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/workspace/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SID,
        files: asyncPosts >= 1 ? [{ path: 'stations.geojson', bytes: 512, modified_at: '2026-12-19T00:00:00' }] : [],
        total_bytes: asyncPosts >= 1 ? 512 : 0, truncated: false,
      }) }));
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\/run-env-reject$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(detailFor('run-env-reject', 'failed')) }));

    const world = defaultWorld();
    world.sessionDetail.session_id = SID;
    // bootstrap turn 推两次：第二次供刷新页面后重建会话（stub 恒回同一 SID，
    // 工作台的会话态在 reload 后经新一轮 SSE 重建）。
    world.pushChat(bootstrapTurn());
    world.pushChat(bootstrapTurn());
    await bootstrapMock(page, world);
    // 历史过滤路由（refreshSidebars 带 status/since/until 查询参数）：
    // 匹配带 query 的 GET /runs —— playwright route 顺序后者优先，带查询
    // 的请求不会命中上面的无 query 精确正则（…/runs$ 锚定）。
    await page.route(/\/api\/v1\/sessions\/[^/]+\/python\/runs\?/, async (route) => {
      if (route.request().method() !== 'GET') {
        return route.fallback();
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SID, items: historyItems(), truncated: false,
      }) });
    });
    await page.goto('/');
    await awaitShellReady(page);

    await sendChat(page, '打开 Python 工作台跑一段环境检查');
    await openRailTab(page, 'Python 工作台');
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible();

    // ① 环境声明单元格在前（声明作用于其下方代码单元格），声明不可用包。
    await page.getByTestId('pyexec-add-env').click();
    await page.getByTestId('pyexec-env-cell-code').fill('not-installable-pkg>=1.0');
    await page.getByTestId('pyexec-add-cell').click();
    await page.getByLabel('Python 代码', { exact: true }).last().fill("print('features=3')");
    await page.getByTestId('pyexec-cell-run').last().click();

    // 运行被拒绝：结构化缺失清单 + fail-fast 提示（不安装任何包）。
    await expect(page.getByTestId('pyexec-env-check')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('pyexec-env-missing-row')).toContainText('not-installable-pkg>=1.0');
    await expect(page.getByTestId('pyexec-hint')).toBeVisible();
    expect(syncPosts).toBe(1);

    // ② 修正声明 → 异步运行（#1）→ 终态产物入库。
    await page.getByTestId('pyexec-env-cell-code').fill('pandas>=1.0');
    await page.getByTestId('pyexec-async-toggle').check();
    await page.getByTestId('pyexec-cell-run').last().click();
    await expect.poll(async () => asyncPosts, { timeout: 15_000 }).toBe(1);
    expect(asyncBodies[0]).toMatchObject({ env_requirements: ['pandas>=1.0'] });
    await expect(page.getByTestId('pyexec-stdout')).toContainText('features=3', { timeout: 30_000 });
    await expect(page.getByTestId('pyexec-workspace-row').first()).toContainText('stations.geojson', { timeout: 15_000 });
    await expect(page.getByTestId('pyexec-history-row').first()).toBeVisible();

    // ③ 产物「出版」：确认表单（标题 + 必填 license）→ 既有出版链受理 →
    //    工作台 hint 披露（pub id）。license 为空时确认按钮禁用（与后端
    //    作者门同口径：版权不明不可发布）。
    await page.getByTestId('pyexec-publish-artifact').click();
    const publishForm = page.getByTestId('pyexec-publish-form');
    await expect(publishForm).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('pyexec-publish-confirm')).toBeDisabled();
    expect(publishPosts).toBe(0); // 未确认前没有任何出版请求
    await page.getByTestId('pyexec-publish-license').fill('CC-BY-4.0');
    await page.getByTestId('pyexec-publish-confirm').click();
    await expect.poll(async () => publishPosts, { timeout: 15_000 }).toBe(1);
    expect(publishBodies[0]).toMatchObject({
      ref_id: 'ref:export/stations.geojson', confirm: true, license: 'CC-BY-4.0',
    });
    await expect(page.getByTestId('pyexec-hint')).toContainText('pub-j91', { timeout: 15_000 });
    await expect(publishForm).toBeHidden();

    // ④ 第二次异步运行 → 刷新页面 → 轮询从 sessionStorage 在途清单恢复
    //    （不重复提交；detail 继续到终态；不产生第二次受理）。
    await page.getByTestId('pyexec-cell-run').last().click();
    await expect.poll(async () => asyncPosts, { timeout: 15_000 }).toBe(2);
    expect(asyncBodies[1]).toMatchObject({ code: expect.stringContaining('features=3') });

    await page.reload();
    await awaitShellReady(page);
    // 刷新后水合竞态：tab 点击可能先于面板挂载 —— 可见性未达则补一次点击。
    const pyTab = page.locator('[role="tab"][aria-label*="Python 工作台"]').first();
    await expect(pyTab).toBeVisible({ timeout: 15_000 });
    await pyTab.click();
    await expect(page.getByTestId('pyexec-workbench')).toBeVisible({ timeout: 10_000 })
      .catch(async () => {
        await pyTab.click();
        await expect(page.getByTestId('pyexec-workbench')).toBeVisible({ timeout: 15_000 });
      });
    await expect.poll(async () => restorePolls, { timeout: 30_000 }).toBeGreaterThanOrEqual(3);
    expect(asyncPosts).toBe(2); // 刷新后不重复提交
    // 恢复轮询到终态的完成信号：sessionStorage 在途清单被清除。
    // （mock 档无会话持久化后端：刷新后侧栏依赖的会话不重建，历史行断言
    // 属 real 档行为 —— 恢复链路本身以 detail 轮询计数 + 清单清除为 oracle。）
    await expect.poll(async () => page.evaluate(
      () => window.sessionStorage.getItem('pyexec-inflight-runs'),
    ), { timeout: 15_000 }).toBeNull();

    expect(pageErrors).toEqual([]);
  });
});
