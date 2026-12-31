/**
 * Journey 98 — #2569 活体 2×2 四帧渲染收敛冒烟（#qa25 组 B / ADR-0364）。
 *
 * 旅程面：四画幅（2×2）产品 → 网格 chip → 四瓦片可见 → 活帧真实 WebGL
 * 画布 → 激活第四幅（CAS + scope 徽标）→ 活帧实测 revision 徽标
 * （spec r{N}，无 materialization_incomplete typed 错误）→ 观察行不冒充
 * live（未挂载帧 not_observed，P6/A12）。warmup 快照受 A09 实例预算约束
 * （生产预算 2，与 j18 同口径），快照语义由单元测试覆盖。
 */
import { test, expect, type Page } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  sendChat,
  awaitShellReady,
} from '../helpers/bootstrap';
import { sse } from '../fixtures/sse';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

interface ObsRow {
  frame_id: string;
  mode: string;
}

async function readObservation(page: Page): Promise<{ rows: ObsRow[] }> {
  // 页面挂点是函数 window.__g25FrameObservation() → { rows, ... }
  // （frame-observation.ts；非属性）。
  return page.evaluate(() => {
    const w = window as unknown as {
      __g25FrameObservation?: () => { rows: ObsRow[] };
    };
    return w.__g25FrameObservation?.() ?? { rows: [] };
  });
}

/** 四画幅（2×2）产品 SSE 夹具——内联真实要素（q×4 × 区县×3）。 */
function frameGrid2x2Turn(opts: { sessionId?: string; revision?: number } = {}): string {
  const sessionId = opts.sessionId ?? 's-j98';
  const taskId = opts.taskId ?? 't-j98';
  const revision = opts.revision ?? 6;
  const quarters = ['q1', 'q2', 'q3', 'q4'];
  const feats = quarters.flatMap((q, qi) =>
    ['jinjiang', 'wuhou', 'gaoxin'].map((d, i) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [104.0 + i * 0.08, 30.6] },
      properties: { quarter: q, district: d, per_10k: 21 + i * 7 + qi },
    })),
  );
  const legendSpec = {
    type: 'graduated', field: 'per_10k', breaks: [20, 26, 32, 38],
    palette: 'Blues',
    palette_colors: ['#c6dbef', '#6baed6', '#2171b5'],
    labels: ['20 – 26', '26 – 32', '32 – 38'],
  };
  const frameSlot = (frameId: string, title: string, syncGroup: string) => ({
    frame_id: frameId, title, legend: 'shared', sync_group: syncGroup,
    data: {
      ref: 'ref:j98-quarters', layer_id: 'lyr-quarters', field: 'per_10k',
      content_revision: 5,
      where: { op: 'eq', field: 'quarter', value: title },
    },
  });
  const mapspec = {
    version: '2.0',
    sources: {
      'src-quarters': {
        type: 'geojson',
        content_revision: 5,
        inlineData: { type: 'FeatureCollection', features: feats },
      },
    },
    layers: [
      {
        id: 'lyr-quarters', source: 'src-quarters', type: 'circle',
        visible: true, legend_spec: legendSpec,
      },
    ],
    frame_product: {
      enabled: true,
      product_kind: 'time_series',
      grid: { columns: 2, title: '成都学位四季度对比' },
      active_frame: 'fp-q1',
      frames: quarters.map((q, i) => frameSlot(`fp-${q}`, q, i < 2 ? 'A' : 'B')),
    },
    layout: {
      frames: quarters.map((q) => ({ id: `fp-${q}`, title: q, enabled: true })),
    },
  };
  return [
    sse('session', { session_id: sessionId }),
    sse('task_start', { task_id: taskId, session_id: sessionId }),
    sse('token', { content: '四季度 2×2 画幅产品已生成。' }),
    sse('step_result', {
      task_id: taskId,
      step_id: 'sr-j98',
      tool: 'frame_product_bind',
      mutation_revision: revision,
      mapspec,
      result: { success: true, summary: 'frame product bound', mapspec, mutation_revision: revision },
    }),
    sse('task_complete', { task_id: taskId, mutation_revision: revision, mapspec }),
    'data: [DONE]\n\n',
  ].join('');
}

test.describe('journey-98 帧网格 2×2 收敛 @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test.setTimeout(300_000);

  test('四瓦片渲染 → 激活收敛 → 实测徽标一致（零物化错误）', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const world = defaultWorld();
    world.pushChat(frameGrid2x2Turn());
    await bootstrapMock(page, world);

    await page.goto('/');
    await awaitShellReady(page);
    const streamWait = page.waitForResponse(
      (r: Response) => /\/api\/v1\/chat\/stream$/.test(new URL(r.url()).pathname),
      { timeout: 30_000 },
    );
    await sendChat(page, '把成都学位按四个季度做成 2×2 画幅对比');
    await streamWait;

    // ① 2×2 网格打开（绑定期自动开启或 chip），四瓦片可见。
    const chip = page.getByTestId('frame-grid-open-chip');
    await expect(chip.or(page.getByTestId('frame-grid-root'))).toBeVisible({ timeout: 20_000 });
    if (await chip.isVisible()) await chip.click();
    const tiles = page.getByTestId('frame-grid-tile');
    await expect(tiles).toHaveCount(4, { timeout: 20_000 });
    for (const q of ['fp-q1', 'fp-q2', 'fp-q3', 'fp-q4']) {
      await expect(page.locator(`[data-frame-id="${q}"]`)).toBeVisible();
    }

    // ② 活帧渲染真实 WebGL 画布（#2569 症状 a 的直接反面证据）。
    const activeTile = page.locator('[data-frame-id="fp-q1"]');
    await expect(activeTile.locator('canvas.maplibregl-canvas')).toBeVisible({ timeout: 30_000 });

    // ②b 活帧 fp-q1 的实测徽标基线（reconcile 后回填：spec r{N} · data r5，
    //     data r5 = 夹具 content_revision）。N 为 store liveGeneration（提交
    //     代际计数），非 SSE 夹具的 mutation_revision——同一 committed spec
    //     下两活帧必须显示同一 N。
    const badgeOf = (frameId: string) =>
      page.locator(`[data-frame-id="${frameId}"]`).getByTestId('frame-grid-revision-badge');
    await expect
      .poll(async () => (await badgeOf('fp-q1').textContent()) ?? '', { timeout: 20_000 })
      .toMatch(/spec r(\d+) · data r5/);
    const q1Badge = (await badgeOf('fp-q1').textContent()) ?? '';
    const liveGen = Number(/spec r(\d+)/.exec(q1Badge)?.[1] ?? 0);
    expect(liveGen).toBeGreaterThanOrEqual(1);

    // ③ 未挂载帧不冒充 live（P6/A12）。
    await expect
      .poll(async () => {
        const obs = await readObservation(page);
        return obs.rows.find((r) => r.frame_id === 'fp-q4')?.mode ?? '';
      }, { timeout: 20_000 })
      .toBe('not_observed');

    // ④ 激活第四幅：CAS mutation + scope 徽标转移。
    await page.locator('[data-frame-id="fp-q4"]').getByTestId('frame-grid-activate').click();
    await expect(page.getByTestId('frame-grid-scope-chip')).toContainText('fp-q4', {
      timeout: 20_000,
    });
    await expect(
      page.locator('[data-frame-id="fp-q4"]').locator('canvas.maplibregl-canvas'),
    ).toBeVisible({ timeout: 30_000 });

    // ⑤ 实测 revision 徽标（#2569 症状 c 的反面证据）：新活帧 fp-q4 经
    //    reconcile 回填与 fp-q1 同一 spec 代际 + data r5（desired 回填会
    //    让徽标在 reconcile 前就显示，实测回填须在画布活后才出现），且无
    //    materialization typed 错误标记。
    await expect
      .poll(async () => (await badgeOf('fp-q4').textContent()) ?? '', { timeout: 20_000 })
      .toBe(q1Badge);
    await expect(page.locator('[data-frame-id="fp-q4"]')).not.toContainText('materialization');

    expect(pageErrors).toEqual([]);
  });
});
