/**
 * Journey 99 — spec→style 物化对账与 popup 交互（#qa25 组 C / ADR-0364）。
 *
 * 旅程面：正常 spec → 主图渲染 → 帧网格内注入一个 addLayer 必失败的坏层
 * → 活帧以 typed
 * `materialization_incomplete`（missing_layers 披露）出现在瓦片与观察行，
 * 而非静默收敛（物化对账的浏览器证据面）。悬停弹窗的浏览器级面不在本
 * 旅程（见 ② 注记）。mock 档。
 *
 * 零固定 sleep：悬停与物化均以 DOM/观察行信号门控（no-fixed-sleep 棘轮）。
 */
import { test, expect, type Page } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  sendChat,
  awaitShellReady,
} from '../helpers/bootstrap';
import { mapspecCommitTurn, sse } from '../fixtures/sse';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

interface ObsRow {
  frame_id: string;
  mode: string;
  source_error: string | null;
}

async function readObservation(page: Page): Promise<{ rows: ObsRow[] }> {
  return page.evaluate(() => {
    const w = window as unknown as {
      __g25FrameObservation?: () => { rows: ObsRow[] };
    };
    return w.__g25FrameObservation?.() ?? { rows: [] };
  });
}

/** 单帧产品（含一个 addLayer 必失败的坏类型层）。 */
function badLayerFrameTurn(): string {
  const mapspec = {
    version: '2.0',
    sources: {
      'src-good': {
        type: 'geojson',
        content_revision: 3,
        inlineData: {
          type: 'FeatureCollection',
          features: [
            { type: 'Feature', geometry: { type: 'Point', coordinates: [104.06, 30.67] },
              properties: { name: 'jinjiang', v: 1 } },
            { type: 'Feature', geometry: { type: 'Point', coordinates: [104.12, 30.68] },
              properties: { name: 'wuhou', v: 2 } },
          ],
        },
      },
      'src-bad': {
        type: 'geojson', content_revision: 3,
        inlineData: { type: 'FeatureCollection', features: [] },
      },
    },
    layers: [
      { id: 'ly-good', source: 'src-good', type: 'circle', visible: true },
      { id: 'ly-bad', source: 'src-bad', type: 'definitely-not-a-type', visible: true },
    ],
    frame_product: {
      enabled: true,
      product_kind: 'comparison',
      grid: { columns: 1, title: '物化对账' },
      active_frame: 'fp-main',
      frames: [{
        frame_id: 'fp-main', title: '主画幅', legend: 'none', sync_group: 'A',
        data: { ref: 'ref:j99-good', layer_id: 'ly-good', field: 'v', content_revision: 3 },
      }],
    },
    layout: { frames: [{ id: 'fp-main', title: '主画幅', enabled: true }] },
  };
  return [
    sse('session', { session_id: 's-j99' }),
    sse('task_start', { task_id: 't-j99', session_id: 's-j99' }),
    sse('token', { content: '画幅产品已生成（含一个坏类型层）。' }),
    sse('step_result', {
      task_id: 't-j99', step_id: 'sr-j99', tool: 'frame_product_bind',
      mutation_revision: 5, mapspec,
      result: { success: true, summary: 'frame product bound', mapspec, mutation_revision: 5 },
    }),
    sse('task_complete', { task_id: 't-j99', mutation_revision: 5, mapspec }),
    'data: [DONE]\n\n',
  ].join('');
}

test.describe('journey-99 物化对账与 popup @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test.setTimeout(300_000);

  test('地图渲染 → 坏层 typed 可见（不静默）', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    // ── 阶段 A：正常 spec → 主图渲染 + 悬停弹窗 ─────────────────────
    const world = defaultWorld();
    world.pushChat(mapspecCommitTurn({
      sessionId: 's-j99', taskId: 't-j99a', revision: 4,
      layerName: '能源结构（case07）',
    }));
    await bootstrapMock(page, world);

    await page.goto('/');
    await awaitShellReady(page);
    let streamWait = page.waitForResponse(
      (r: Response) => /\/api\/v1\/chat\/stream$/.test(new URL(r.url()).pathname),
      { timeout: 30_000 },
    );
    await sendChat(page, '把能源结构画到地图上');
    await streamWait;

    // ① 主图画布渲染（committed spec 全层物化；地图错误边界未触发）。
    await expect(page.locator('canvas.maplibregl-canvas').first()).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText('地图暂不可用')).toHaveCount(0);

    // ② 悬停弹窗：浏览器级面在本旅程不断言——仓库无既有旅程在浏览器级
    //    驱动过 HoverTooltipOverlay（j94 的 popup 是 window.open），且
    //    flat-id spec 层经 syncInteractiveIds 后 interactiveIds 为空（见
    //    PR「越界发现」，map-panel/interactive-ids 非本 PR 所有权）。popup
    //    的 Oracle 由单元测试 hover-tooltip-overlay.test.tsx（3 例）承担。

    // ── 阶段 B：帧网格 + 坏层 → materialization_incomplete typed 披露 ──
    // 后注册者优先：第二问返回含坏类型层的单帧产品。
    await page.route(/\/api\/v1\/chat\/stream(\?|$)/, async (route) => {
      await route.fulfill({ status: 200, contentType: 'text/event-stream', body: badLayerFrameTurn() });
    });
    streamWait = page.waitForResponse(
      (r: Response) => /\/api\/v1\/chat\/stream$/.test(new URL(r.url()).pathname),
      { timeout: 30_000 },
    );
    await sendChat(page, '做成画幅对比');
    await streamWait;

    const chip = page.getByTestId('frame-grid-open-chip');
    await expect(chip.or(page.getByTestId('frame-grid-root'))).toBeVisible({ timeout: 20_000 });
    if (await chip.isVisible()) await chip.click();

    // ③ 坏层 typed 可见：活帧瓦片显示 materialization_incomplete（期望层
    //    ≠ 已应用层——addLayer 对未知 type 抛错，不进 applied spec），
    //    观察行 source_error 披露 missing_layers=ly-bad。不以「已收敛」
    //    面貌出现：瓦片不显示 live_ok 徽标。
    const tile = page.locator('[data-frame-id="fp-main"]');
    await expect(tile.getByTestId('frame-grid-error')).toBeVisible({ timeout: 30_000 });
    await expect(tile.getByTestId('frame-grid-error')).toContainText('materialization_incomplete');
    await expect
      .poll(async () => {
        const obs = await readObservation(page);
        return obs.rows.find((r) => r.frame_id === 'fp-main')?.source_error ?? '';
      }, { timeout: 20_000 })
      .toContain('missing_layers=ly-bad');
    await expect(tile).not.toContainText('live_ok');

    expect(pageErrors).toEqual([]);
  });
});
