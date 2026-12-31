/**
 * Journey 97 — #2570 聚类专题 user-wins 产品通道冒烟（#qa25 组 A / ADR-0364）。
 *
 * 旅程面：聚类专题产品 spec（簇分色 + 聚类滑块组件，零 heatmap 层）→
 * 地图渲染 → 图层面无 product-*-heatmap → param_slider 组件在案（组件
 * 存活不变式）→ 设计候选浮层在案（产品组装期披露面）。后端判据由 pytest
 * 定向测试锁定（test_map_product_cluster_user_wins /
 * test_design_overlay_closure），本旅程证真实 UI 呈现。
 *
 * 夹具按 CategoricalLegendSpec 全形（含 categories）构造——后端 legend_spec
 * 为无类型 Dict，categories 缺席亦可上线，但 CategoricalLegend 直接解引用
 * 会让整图落入地图错误边界（见 PR「越界发现」）。
 */
import { test, expect } from 'playwright/test';
import {
  bootstrapMock,
  defaultWorld,
  sendChat,
  awaitShellReady,
} from '../helpers/bootstrap';
import { sse } from '../fixtures/sse';
import { MODE, REAL_ONLY_REASON } from '../helpers/mode';

test.use({ trace: 'off' });

/** 聚类专题产品 SSE 夹具：簇分色 + 滑块 + 候选浮层，无 heatmap 层。 */
function clusterProductTurn(opts: { sessionId?: string; taskId?: string; revision?: number } = {}): string {
  const sessionId = opts.sessionId ?? 's-j97';
  const taskId = opts.taskId ?? 't-j97';
  const revision = opts.revision ?? 5;
  const feats = Array.from({ length: 60 }, (_, i) => ({
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [104.0 + (i % 10) * 0.02, 30.6 + Math.floor(i / 10) * 0.02] },
    properties: { name: `poi-${i}`, cluster_id: i % 3 },
  }));
  const mapspec = {
    version: '2.0',
    sources: {
      'src-cluster': {
        type: 'geojson',
        content_revision: 2,
        inlineData: { type: 'FeatureCollection', features: feats },
      },
    },
    layers: [
      {
        id: 'lyr-cluster',
        source: 'src-cluster',
        type: 'circle',
        visible: true,
        paint: { 'circle-color': { method: 'identity', field: 'cluster_id' } },
        legend_spec: {
          type: 'categorical', field: 'cluster_id', title: '簇分色',
          categories: [
            { key: '0', label: '簇 0', color: '#1f77b4' },
            { key: '1', label: '簇 1', color: '#ff7f0e' },
            { key: '2', label: '簇 2', color: '#2ca02c' },
          ],
        },
        metadata: { algorithm: 'spatial_cluster' },
      },
    ],
    layout: {
      components: [
        { id: 'legend-cluster', type: 'categorical_legend', enabled: true },
        {
          id: 'slider-cluster-eps', type: 'param_slider', enabled: true,
          options: {
            paramKey: 'eps', tool: 'spatial_cluster', targetLayerId: 'lyr-cluster',
            label: 'DBSCAN 邻域半径', unit: 'm',
            min: 200, max: 2000, step: 100, value: 800,
            baseArgsJson: '{"method": "dbscan", "min_samples": 5}',
          },
        },
        {
          id: 'design-candidates', type: 'design_candidates', enabled: true,
          position: 'top-left', priority: 49,
          options: { design: { count: 2, selected: 'point_cluster', candidates: [
            { m: 'point_cluster', s: 'suitable' }, { m: 'visual_heatmap', s: 'rejected' },
          ] } },
        },
      ],
    },
  };
  return [
    sse('session', { session_id: sessionId }),
    sse('task_start', { task_id: taskId, session_id: sessionId }),
    sse('token', { content: 'DBSCAN 聚类专题已生成（零热图主表达）。' }),
    sse('step_result', {
      task_id: taskId,
      step_id: 'sr-j97',
      tool: 'webgis_map_product',
      mutation_revision: revision,
      mapspec,
      result: { success: true, summary: 'cluster product committed', mapspec, mutation_revision: revision },
    }),
    sse('task_complete', { task_id: taskId, mutation_revision: revision, mapspec }),
    'data: [DONE]\n\n',
  ].join('');
}

test.describe('journey-97 聚类专题 user-wins @smoke', () => {
  test.skip(MODE !== 'mock', REAL_ONLY_REASON);
  test.setTimeout(300_000);

  test('簇分色渲染（零 heatmap）→ 滑块在案 → 候选浮层在案', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const world = defaultWorld();
    world.pushChat(clusterProductTurn());
    await bootstrapMock(page, world);

    await page.goto('/');
    await awaitShellReady(page);
    const streamWait = page.waitForResponse(
      (r: Response) => /\/api\/v1\/chat\/stream$/.test(new URL(r.url()).pathname),
      { timeout: 30_000 },
    );
    await sendChat(page, '对成都 POI 做 DBSCAN 聚类并出专题图');
    await streamWait;

    // ① 主图画布渲染（聚类专题落图；地图错误边界未触发）。
    await expect(page.locator('canvas.maplibregl-canvas').first()).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText('地图暂不可用')).toHaveCount(0);

    // ② spec 事实面零 heatmap 层：UI 不出现密度热力图例（heatmap 主表达
    //    的 UI 面）；簇分色图例在案（categorical 图例真实渲染）。
    await expect(page.getByTestId('frame-grid-open-chip')).toHaveCount(0);
    await expect(page.locator('body')).not.toContainText('密度热力图');
    await expect(page.getByText('簇分色').first()).toBeVisible({ timeout: 20_000 });

    // ③ 组件存活：聚类重算滑块可见（case12 components=0 的反面证据）。
    const slider = page.locator('[data-testid$="param-slider"], [id*="slider-cluster-eps"], [data-component-id="slider-cluster-eps"]').first();
    await expect
      .poll(async () => (await slider.count()) > 0, { timeout: 20_000 })
      .toBe(true);

    // ④ 候选浮层在案（产品组装期披露面：候选行含被拒的 visual_heatmap，
    //    选中 point_cluster）。
    await expect(page.getByTestId('design-candidate-row')).toHaveCount(2, { timeout: 20_000 });
    await expect(page.getByTestId('design-candidate-row').filter({ hasText: 'point_cluster' })).toContainText('✓');
    await expect(page.getByTestId('design-candidate-row').filter({ hasText: 'visual_heatmap' })).toBeVisible();

    expect(pageErrors).toEqual([]);
  });
});
