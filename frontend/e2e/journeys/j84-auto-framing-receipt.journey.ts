/** Journey 84 — 宿主自动取景与收口回执（ADR-0349 WP6，mock 档）。
 * 产品落层 → step_result 携带 zoom_to_bbox → 地图命令桥接执行 → ACK 回传；
 * 会话运行时视图可读 turn_closing.auto_framing.receipt。结构断言，不比对像素。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady, sendChat } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';
import { sse } from '../fixtures/sse';

const SESSION_ID = 's-j84';
const REVISION = 5;
const MAPSPEC = {
  version: '2',
  sources: { flows: { type: 'geojson', ref_id: 'ref:flows', data: {
    type: 'FeatureCollection', features: [
      { type: 'Feature', properties: { value: 10 },
        geometry: { type: 'LineString', coordinates: [[104.0, 30.6], [104.2, 30.8]] } },
    ],
  } } },
  layers: [{ id: 'flow-edges', name: 'OD 流向', source: 'flows', type: 'line',
    paint: { 'line-color': '#2563eb', 'line-width': 3 } }],
  view: { center: [103.9, 30.6], zoom: 8, framed: true },
};
const RESULT = {
  success: true, status: 'finalized', mutation_revision: REVISION,
  layers: [{ layer_id: 'flow-edges', ref: 'ref:flows' }],
  command: 'zoom_to_bbox', action_id: 'ma-j84',
  params: { bbox: [104.0, 30.6, 104.2, 30.8], padding: 60, auto_framing: true },
  auto_framing: { issued: true, command: 'zoom_to_bbox',
    bbox: [104.0, 30.6, 104.2, 30.8], padding: 60 },
};

function framingTurn(): string {
  return [
    sse('session', { session_id: SESSION_ID }),
    sse('task_start', { task_id: 't-j84', session_id: SESSION_ID }),
    sse('step_result', { task_id: 't-j84', step_id: 'sr-j84', tool: 'webgis_map_product',
      mutation_revision: REVISION, mapspec: MAPSPEC, result: RESULT }),
    sse('map_finalization', { task_id: SESSION_ID, status: 'complete',
      viewport_status: 'repairable', result_bbox: [104.0, 30.6, 104.2, 30.8] }),
    sse('token', { content: '已生成 OD 流向图并自动对准产品范围。' }),
    sse('task_complete', { task_id: 't-j84', mutation_revision: REVISION, mapspec: MAPSPEC }),
    'data: [DONE]\n\n',
  ].join('');
}

test.describe('journey-84 宿主自动取景 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(180_000);

  test('产品落层 → 自动对准 → ACK 与收口事实可见', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    world.sessionDetail.session_id = SESSION_ID;
    world.chatScript.push(framingTurn());
    const mapState = world.mapState.map_state as unknown as Record<string, unknown>;
    mapState.mapspec = MAPSPEC;
    mapState._cartographic_mutation_revision = REVISION;
    mapState._current_cartographic_fingerprint = 'j84-fingerprint';
    const acks: Array<Record<string, unknown>> = [];
    await page.route(/\/api\/v1\/chat\/sessions\/s-j84\/map-action-ack$/, async (route) => {
      const body = route.request().postDataJSON() as { acks?: Array<Record<string, unknown>> };
      acks.push(...(body.acks ?? []));
      await route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ accepted: acks.length, duplicates: 0 }) });
    });
    await page.route(/\/api\/v1\/chat\/sessions\/s-j84\/runtime$/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        session_id: SESSION_ID,
        continuation: { turn_closing: {
          turn_id: 't-j84', auto_framing_executed: true, closing_exempt_used: 0,
          expression_repair_triggered: false,
          auto_framing: { issued: true, executed: true, command: 'zoom_to_bbox',
            action_id: 'ma-j84', bbox: RESULT.params.bbox,
            receipt: { status: 'succeeded' } },
        } },
      }) }));
    await bootstrapMock(page, world);
    await page.goto('/');
    await awaitShellReady(page);
    await sendChat(page, '成都 OD 流向');

    await expect.poll(() => acks.find((ack) => ack.action_id === 'ma-j84')?.status,
      { timeout: 30_000 }).toBe('succeeded');
    const ack = acks.find((row) => row.action_id === 'ma-j84');
    expect(ack?.command).toBe('zoom_to_bbox');
    expect((ack?.requested as { bbox?: number[] })?.bbox).toEqual([104.0, 30.6, 104.2, 30.8]);

    const runtime = await page.evaluate(async (sessionId) => {
      const response = await fetch(`/api/v1/chat/sessions/${sessionId}/runtime`);
      return response.json();
    }, SESSION_ID) as {
      continuation?: { turn_closing?: { auto_framing_executed?: boolean;
        auto_framing?: { receipt?: { status?: string } } } };
    };
    expect(runtime.continuation?.turn_closing?.auto_framing?.receipt?.status).toBe('succeeded');
    expect(runtime.continuation?.turn_closing?.auto_framing_executed).toBe(true);
    expect(pageErrors).toEqual([]);
  });
});
