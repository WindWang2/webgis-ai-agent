/**
 * R6 #2537 纯函数/编译器回归测试：
 * F417 scene3d URL 白名单、F419 跨反子午线最小经度弧（聚焦 + SVG 投影）、
 * F421 superseded 清空 steps、F422 带 stepId 终态事件不回退同名匹配、
 * F425 时间边界微秒精度不经 Date 截断。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  fetchBinary,
  fetchExternalGltfBuffer,
  fetchJson,
} from './map-kit/scene3d/resource';
import {
  calculateBBox,
  fitBounds,
  minimalLongitudeArc,
} from './map-kit/navigation';
import { compileMapSpecToSvg } from './mapspec-compiler/mapspec-to-svg';
import { applySessionPlanEvent, type SessionPlanViewState } from './session/session-plan-delta';
import {
  markToolCallsStatus,
  matchRunningToolCallIds,
} from './chat/message-reducer';
import { normalizeBoundaryValue } from './temporal-map/filter';
import type { ToolCallEntry } from '@/lib/store/hud-types';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('F417: scene3d fetch 路径强制 URL 白名单', () => {
  it('fetchJson / fetchBinary 对 http、file、data、协议相对地址 typed 拒绝且不发 fetch', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    for (const bad of [
      'http://evil.test/model.glb',
      'http://127.0.0.1:8000/internal',
      'file:///etc/passwd',
      'data:text/plain;base64,aGk=',
      '//evil.test/x.bin',
      'blob:https://assets.test/uuid',
    ]) {
      await expect(fetchJson(bad)).rejects.toMatchObject({ code: 'url_rejected' });
      await expect(fetchBinary(bad)).rejects.toMatchObject({ code: 'url_rejected' });
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('https 与同源相对路径仍正常进入 fetch', async () => {
    const fetchSpy = vi.fn(async () => new Response('{"ok":true}', {
      status: 200,
      headers: { 'content-type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchSpy);
    await expect(fetchJson('https://assets.test/a.json')).resolves.toEqual({ ok: true });
    await expect(fetchJson('/api/local.json')).resolves.toEqual({ ok: true });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('fetchExternalGltfBuffer 相对模型 URL resolve 并拒绝非白名单外部 buffer', async () => {
    const fetchSpy = vi.fn(async () => new Response(new Uint8Array([1, 2, 3]), { status: 200 }));
    vi.stubGlobal('fetch', fetchSpy);
    const ab = await fetchExternalGltfBuffer('https://assets.test/models/city.gltf', 'buffers/a.bin');
    expect(ab.byteLength).toBe(3);
    expect(fetchSpy.mock.calls[0][0]).toBe('https://assets.test/models/buffers/a.bin');

    for (const badUri of ['http://evil.test/b.bin', '//evil.test/b.bin', 'data:application/octet-stream;base64,AA==', 'file:///C:/b.bin']) {
      await expect(
        fetchExternalGltfBuffer('https://assets.test/models/city.gltf', badUri),
      ).rejects.toMatchObject({ code: 'url_rejected' });
    }
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });
});

describe('F419: 最小经度弧用于自动聚焦与 SVG 投影', () => {
  it('minimalLongitudeArc 区分跨日界线聚簇与普通宽域', () => {
    const cross = minimalLongitudeArc([179, -179]);
    expect(cross?.crossesAntimeridian).toBe(true);
    expect(cross?.west).toBe(179);
    expect(cross?.east).toBe(181); // 未展开东边界 = 179 + 2°

    const ordinary = minimalLongitudeArc([10, 50]);
    expect(ordinary?.crossesAntimeridian).toBe(false);
    expect([ordinary?.west, ordinary?.east]).toEqual([10, 50]);
  });

  it('calculateBBox + fitBounds 对跨 ±180° 点集聚焦窄弧（west > east → 展开 2°）', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        { type: 'Feature', geometry: { type: 'Point', coordinates: [179.2, 10] } },
        { type: 'Feature', geometry: { type: 'Point', coordinates: [-179.4, 12] } },
      ],
    };
    const bbox = calculateBBox(fc);
    expect(bbox).not.toBeNull();
    expect(bbox![0]).toBeGreaterThan(179);
    expect(bbox![2]).toBeLessThan(-179); // west > east（RFC 7946 跨线 bbox）

    const fitSpy = vi.fn();
    const mockMap = { fitBounds: fitSpy } as never;
    fitBounds(mockMap, bbox!, 0);
    const [arg] = fitSpy.mock.calls[0];
    expect(arg[0]).toBeCloseTo(179.2, 6);
    expect(arg[2]).toBeCloseTo(180.6, 6); // -179.4 + 360，跨度仅 1.4°
  });

  it('compileMapSpecToSvg 跨日界线要素按最小弧展开而非压缩拉伸到两端', () => {
    const mapspec = {
      version: '1.0',
      sources: {
        pts: {
          type: 'geojson',
          inlineData: {
            type: 'FeatureCollection',
            features: [
              { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [178.5, 0] } },
              { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [179.5, 0] } },
              { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [-179.5, 0] } },
            ],
          },
        },
      },
      layers: [{ id: 'pts', type: 'circle', source: 'pts' }],
    };
    const svg = compileMapSpecToSvg(mapspec as never, { targetDpi: 72, width: 800, height: 600, padding: 40 });
    const cxs = Array.from(svg.matchAll(/<circle\b[^>]*\bcx="([^"]+)"/g)).map((m) => Number(m[1]));
    expect(cxs).toHaveLength(3);
    const [x1785, x1795, xNeg1795] = cxs;
    // 最小弧为 [178.5, 180.5]（2°）：178.5 在左、179.5 在中、-179.5 在右。
    // 旧算法 [-179.5, 179.5]（359°）会把 178.5 与 179.5 都挤到最右端。
    expect(x1785).toBeLessThan(x1795);
    expect(x1795).toBeLessThan(xNeg1795);
    expect(x1795).toBeGreaterThan(300);
    expect(x1795).toBeLessThan(500);
  });
});

describe('F421: superseded 信封迁移同步清空 kernel steps', () => {
  it('旧 running 步骤不残留到新信封', () => {
    const state: SessionPlanViewState = {
      plan: {
        session_id: 's1',
        envelope_id: 'env-1',
        user_goal: '旧目标',
        query: '旧目标',
        plan_id: 'p1',
        recipe_id: null,
        progress: [{ capability: 'kriging', status: 'pending', bound_ref: '' }],
        steps: [{ id: 'step-1', goal: '旧步骤', capability: 'kriging', tool: 'kriging', status: 'running', depends_on: [], attempts: 1, ref: '', host: '', turn_id: 't1' }],
        replaced: false,
        superseded: false,
        updated_at: 1,
      } as unknown as SessionPlanViewState['plan'],
      supersede: null,
    };
    const next = applySessionPlanEvent(state, 'session_plan_superseded', {
      session_id: 's1',
      envelope_id: 'env-2',
      old_envelope_id: 'env-1',
      previous_query: '旧目标',
      query: '新目标',
    });
    expect(next.plan?.envelope_id).toBe('env-2');
    expect(next.plan?.progress).toEqual([]);
    expect(next.plan?.steps).toEqual([]);
  });
});

describe('F422: 携带 stepId 的终态事件找不到精确行时忽略，不误伤同名行', () => {
  it('matchRunningToolCallIds 仅在无 stepId 时按工具名回落', () => {
    const calls = [
      { id: 'tc-1', tool: 'buffer', status: 'running', stepId: 'B' },
      { id: 'tc-2', tool: 'buffer', status: 'running', stepId: 'C' },
    ] as ToolCallEntry[];
    expect(matchRunningToolCallIds(calls, 'buffer', 'A').size).toBe(0);
    expect(matchRunningToolCallIds(calls, 'buffer', 'B')).toEqual(new Set(['tc-1']));
    // 无 stepId 的旧载荷仍兼容工具名匹配
    expect(matchRunningToolCallIds(calls, 'buffer').size).toBe(2);

    const msgs = [{
      id: 'm1', role: 'assistant', content: '',
      toolCalls: calls,
    }] as never;
    const next = markToolCallsStatus(msgs as never, {
      messageId: 'm1',
      tool: 'buffer',
      status: 'failed',
      error: 'late error for A',
      stepId: 'A',
      completedAt: 123,
    }) as Array<{ toolCalls: ToolCallEntry[] }>;
    expect(next[0].toolCalls.every((c) => c.status === 'running')).toBe(true);
  });
});

describe('F425: iso_string 时间边界保留微秒（不经 JS Date 毫秒截断）', () => {
  it('六位小数 hint 保留第 4–6 位微秒', () => {
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00.123456Z', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.000000Z'),
    ).toBe('2023-01-01T00:00:00.123456Z');
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00.5Z', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.000000Z'),
    ).toBe('2023-01-01T00:00:00.500000Z');
  });

  it('小数位宽度与偏移形状逐位镜像后端 render_iso_like（地图过滤与聚合/分页同窗同界）', () => {
    // 后端权威输出（app/services/gis_harness/temporal_products/time_filter.py）：
    // frac_width 只由 hint 决定 —— 空 hint / 无小数位 hint → 不带小数位；最长 6 位。
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00.123456Z', 'iso_string', 'second'),
    ).toBe('2023-01-01T00:00:00Z');
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00.123456Z', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00Z'),
    ).toBe('2023-01-01T00:00:00Z');
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00.123456789Z', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.123456789Z'),
    ).toBe('2023-01-01T00:00:00.123456Z');
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00.123456Z', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.123Z'),
    ).toBe('2023-01-01T00:00:00.123Z');
    expect(
      normalizeBoundaryValue('2023-01-01T00:00:00Z', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.000000Z'),
    ).toBe('2023-01-01T00:00:00.000000Z');
    // offset 形状一致（含无冒号 ±HHMM）。
    expect(
      normalizeBoundaryValue('2023-01-01T08:00:00.123456+08:00', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.000000+08:00'),
    ).toBe('2023-01-01T08:00:00.123456+08:00');
    expect(
      normalizeBoundaryValue('2023-01-01T08:00:00.123456+08:00', 'iso_string', 'second', 'UTC', '2023-01-01T00:00:00.000000+0800'),
    ).toBe('2023-01-01T08:00:00.123456+0800');
  });

  it('temporalFilterExpression / temporalWhereAst 边界值与后端语义一致', async () => {
    const { temporalFilterExpression, temporalWhereAst } = await import('./temporal-map/filter');
    const cfg = {
      time_field: 'ts',
      time_representation: 'iso_string',
      granularity: 'second',
      timezone: 'UTC',
      time_format_hint: '2023-01-01T00:00:00.000000Z',
    } as never;
    const frame = {
      id: 'f1', label: 'f1',
      start: '2023-01-01T00:00:00.123456Z',
      end: '2023-01-01T00:00:01.654321Z',
    };
    expect(temporalFilterExpression(cfg, frame)).toEqual([
      'all', ['>=', ['get', 'ts'], '2023-01-01T00:00:00.123456Z'], ['<', ['get', 'ts'], '2023-01-01T00:00:01.654321Z'],
    ]);
    const ast = temporalWhereAst(cfg, frame) as { terms: Array<{ value: string }> };
    expect(ast.terms[0].value).toBe('2023-01-01T00:00:00.123456Z');
    expect(ast.terms[1].value).toBe('2023-01-01T00:00:01.654321Z');
  });
});
