/**
 * typed adapters 决策表测试（H03 / #1554）。
 *
 * adapters 是 `(payload, ctx) => Decision` 纯函数；本文件钉死每个 adapter
 * 的决策边界 —— 特别是跨会话守卫、幂等门、阈值分流与错误分类透传。
 */
import { describe, it, expect } from 'vitest';
import {
  compiledSpecLayerFor,
  compiledSpecStyle,
  errorEventDecision,
  mapFinalizationDecision,
  planReadyDecision,
  stepResultDecision,
  tokenDecision,
  VECTOR_TILE_THRESHOLD,
} from './adapters';

const NOW = 1_700_000_000_000;
const baseCtx = {
  sessionId: 's-1',
  accentColor: '#123456',
  now: NOW,
  labelFor: (tool: string, name?: string) => `label:${tool}:${name ?? ''}`,
};

describe('tokenDecision', () => {
  it('routes token and content, rejects structural events', () => {
    expect(tokenDecision({ event: 'token', data: { content: 'a', is_reasoning: true } }))
      .toEqual({ chunk: 'a', isReasoning: true });
    expect(tokenDecision({ event: 'content', data: { content: '' } }))
      .toEqual({ chunk: '', isReasoning: false });
    // reasoning type 别名（Pi content 事件带 type: reasoning）
    expect(tokenDecision({ event: 'content', data: { content: 'x', type: 'reasoning' } }))
      .toEqual({ chunk: 'x', isReasoning: true });
    expect(tokenDecision({ event: 'step_result', data: { content: 'x' } })).toBeNull();
    expect(tokenDecision({ event: 'done', data: {} })).toBeNull();
  });
});

describe('planReadyDecision', () => {
  it('maps done→status and defaults domains/tool_family', () => {
    const d = planReadyDecision({
      intent: '分析',
      steps: [
        { n: 1, goal: 'g1', tool_family: 'gis', done: true },
        { n: 2, goal: 'g2' },
      ],
    })!;
    expect(d.intent).toBe('分析');
    expect(d.domains).toEqual([]);
    expect(d.steps[0]).toMatchObject({ n: 1, status: 'done', tool_family: 'gis' });
    expect(d.steps[1]).toMatchObject({ n: 2, status: 'pending', tool_family: 'core' });
    expect(d.finalized).toBe(false);
  });

  it('survives malformed payloads (null decision, no throw)', () => {
    expect(planReadyDecision(null as never)).toBeNull();
    // steps 非数组 → map 抛出 → 捕获为 null（不炸事件链）
    expect(planReadyDecision({ steps: 'not-a-list', intent: 1 } as never)).toBeNull();
  });
});

describe('mapFinalizationDecision', () => {
  const noticeOf = (pRaw: unknown) => {
    const p = (pRaw ?? {}) as Record<string, unknown>;
    return p.status === 'needs_repair' ? `需要修复: ${p.status}` : null;
  };

  it('drops cross-session events (INV-2)', () => {
    const d = mapFinalizationDecision(
      { session_id: 'other', status: 'needs_repair', result_bbox: [1, 2, 3, 4] },
      { sessionId: 's-1', lastNotice: null },
      noticeOf,
    );
    expect(d).toEqual({ command: null, notice: null, nextLastNotice: null });
  });

  it('bbox-gated command; no bbox → no command (review D-6 idempotence)', () => {
    const d1 = mapFinalizationDecision(
      { session_id: 's-1', status: 'complete', result_bbox: [1, 2, 3, 4] },
      { sessionId: 's-1', lastNotice: null },
      noticeOf,
    );
    expect(d1.command).toEqual({
      command: 'MAP_FINALIZATION',
      params: { status: 'complete', bbox: [1, 2, 3, 4] },
    });
    const d2 = mapFinalizationDecision(
      { session_id: 's-1', status: 'complete' },
      { sessionId: 's-1', lastNotice: null },
      noticeOf,
    );
    expect(d2.command).toBeNull();
  });

  it('notice dedupe: same state+session only once; status change re-notifies (review H-6)', () => {
    const payload = { session_id: 's-1', status: 'needs_repair', result_bbox: [1, 2, 3, 4] };
    const first = mapFinalizationDecision(payload, { sessionId: 's-1', lastNotice: null }, noticeOf);
    expect(first.notice?.text).toContain('需要修复');
    // 同态重复 → 静默，去重状态原样透传（不变）
    const dup = mapFinalizationDecision(
      payload,
      { sessionId: 's-1', lastNotice: first.nextLastNotice },
      noticeOf,
    );
    expect(dup.notice).toBeNull();
    expect(dup.nextLastNotice).toBe(first.nextLastNotice);
    // 状态变化 → 重新评估披露（failed 不在 noticeOf 词表 → 无新披露，
    // 去重状态保持不变）
    const changed = mapFinalizationDecision(
      { ...payload, status: 'failed' },
      { sessionId: 's-1', lastNotice: first.nextLastNotice },
      noticeOf,
    );
    expect(changed.notice).toBeNull();
    expect(changed.nextLastNotice).toBe(first.nextLastNotice);
  });
});

describe('errorEventDecision', () => {
  it('step_error: tool status with stepId, no stream-level finalize', () => {
    const d = errorEventDecision({
      event: 'step_error',
      data: { tool: 'buffer', error: '几何无效', step_id: 's3', error_class: 'tool_error' },
    });
    expect(d).toMatchObject({
      toolStatus: { tool: 'buffer', error: '几何无效', stepId: 's3' },
      resetPendingToolArgs: false,
      finalizeAllRunning: false,
      detail: '几何无效',
    });
  });

  it('stream-level error: resets pending args + finalizes all running', () => {
    for (const name of ['error', 'task_error'] as const) {
      const d = errorEventDecision({ event: name, data: {} });
      expect(d.resetPendingToolArgs).toBe(true);
      expect(d.finalizeAllRunning).toBe(true);
      expect(d.toolStatus).toBeNull();
      expect(d.detail).toBe('请求失败，请重试。');
    }
  });

  it('detail fallbacks per event kind (B-P2-13 keeps real detail when present)', () => {
    expect(errorEventDecision({ event: 'step_error', data: { tool: 't' } }).detail).toBe('工具执行失败。');
    expect(errorEventDecision({ event: 'task_error', data: { error: '预算耗尽' } }).detail).toBe('预算耗尽');
  });
});

describe('stepResultDecision', () => {
  it('workbench capture + tool status with hasGeojson extra', () => {
    const d = stepResultDecision({
      tool: 'buffer',
      step_id: 's1',
      geojson_ref: 'ref:g1',
      ref_descriptor: { ref_id: 'ref:g1', mvt_capable: false, feature_count: 10 },
      result: { success: true, legend_spec: { stops: [] } },
    } as never, baseCtx);
    expect(d.workbenchCapture).toBeDefined();
    expect(d.toolStatus?.tool).toBe('buffer');
    expect(d.toolStatus?.stepId).toBe('s1');
    expect(d.toolStatus?.extra).toMatchObject({ hasGeojson: true, layerId: 'ref:g1' });
  });

  it('propose_plan → planProposal with defaults', () => {
    const d = stepResultDecision({
      tool: 'propose_plan',
      result: { success: true, plan_id: 'p1', title: 'T' },
    } as never, baseCtx);
    expect(d.planProposal).toMatchObject({
      plan_id: 'p1', title: 'T', step_count: 0,
      destructive_steps: [], steps_preview: [], status: 'pending',
    });
    expect(d.layerMount).toBeNull();
  });

  it('explorer_task passthrough (#518)', () => {
    const d = stepResultDecision({
      tool: 'deep_explore',
      result: { type: 'explorer_task', task_id: 'ex-9' },
    } as never, baseCtx);
    expect(d.explorerTaskId).toBe('ex-9');
  });

  it('layer mount: label via injected i18n, mvt tile url, runtime patch fields', () => {
    const d = stepResultDecision({
      tool: 'search_poi',
      name: '小学',
      geojson_ref: 'ref:poi',
      ref_descriptor: { ref_id: 'ref:poi', mvt_capable: true, feature_count: 10 },
      result: {
        success: true,
        runtime_patch: { visible: true, opacity: 0.7, layer_id: 'l1', mapspec_fingerprint: 'mf' },
        layer_meta: { title: 'POI 学校' },
      },
    } as never, baseCtx);
    const mount = d.layerMount!;
    expect(mount.layerId).toBe('ref:poi');
    expect(mount.addLayerArg).toMatchObject({
      name: 'label:search_poi:小学',
      type: 'vector',
      visible: true,
      opacity: 0.7,
      _refId: 'ref:poi',
      _mapspecLayerId: 'l1',
      _mapspecFingerprint: 'mf',
    });
    expect((mount.addLayerArg as Record<string, unknown>)._tileUrl).toContain('ref%3Apoi');
    expect(mount.updateLayerArg).toMatchObject({ id: 'ref:poi' });
    expect(mount.agentDisplayed).toBe(true);
    expect(mount.cartographyTitle).toBe('POI 学校');
    expect(mount.shouldFetchFullFC).toBe(true); // 10 ≤ 阈值 → 内联 GeoJSON
    expect(d.chip?.layerName).toBe('label:search_poi:小学');
  });

  it('fetch decision: large tile-capable layers skip full FC; small/undescriptor fetch', () => {
    const mk = (descriptor: Record<string, unknown> | undefined) =>
      stepResultDecision({
        tool: 'buffer', geojson_ref: 'ref:x', ref_descriptor: descriptor,
        result: { success: true },
      } as never, baseCtx).layerMount!.shouldFetchFullFC;
    expect(mk({ mvt_capable: true, feature_count: VECTOR_TILE_THRESHOLD + 1 })).toBe(false);
    expect(mk({ mvt_capable: true, feature_count: VECTOR_TILE_THRESHOLD })).toBe(true);
    expect(mk({ mvt_capable: false, feature_count: 1_000_000 })).toBe(true);
    expect(mk(undefined)).toBe(true);
  });

  it('image results without geojson_ref get distinct layer ids in the same millisecond', () => {
    const mk = (stepId: string) => stepResultDecision({
      tool: 'heatmap_data',
      step_id: stepId,
      result: { image: 'blob:x' },
    } as never, baseCtx);
    const first = mk('step-1');
    const second = mk('step-2');

    expect(first.layerMount!.layerId).not.toBe(second.layerMount!.layerId);
    expect(first.layerMount!.addLayerArg.id).toBe(first.layerMount!.layerId);
    expect(second.layerMount!.addLayerArg.id).toBe(second.layerMount!.layerId);
    expect(mk('step-1').layerMount!.layerId).toBe(first.layerMount!.layerId);
  });

  it('image result mounts as heatmap; chart passthrough', () => {
    const d = stepResultDecision({
      tool: 'heatmap_data',
      result: { image: 'blob:x', chart: { series: [] } },
    } as never, baseCtx);
    expect(d.layerMount!.addLayerArg).toMatchObject({ type: 'heatmap' });
    expect(d.chart).toEqual({ series: [] });
  });
});

// 视觉闭环 QA Case 1 实测形态：工具经 codemode 嵌套调用时 step_result 是
// **已编译**结果（is_compiled + mapspec + runtime_patch），不携带
// command / metadata 提示。此前热力结果因此被挂成 vector 画成点、行政区
// 边界（MapSpec "line"）被补成半透明填充 —— 权威呈现是 MapSpec 层。
describe('stepResultDecision — compiled result projects the bound MapSpec layer', () => {
  const adminLayer = { id: 'result-b-2', type: 'line', source: 's0', paint: { color: '#2563eb', width: 3 } };
  const poiLayer = { id: 'result-p-1', type: 'circle', source: 's1', paint: { color: '#3b82f6', radius: 5 } };
  const heatLayer = {
    id: 'result-h-1', type: 'heatmap', source: 's2',
    paint: { 'heatmap-weight': 1, 'heatmap-opacity': 0.9 },
    provenance: { result_ref: 'ref:heat' },
  };
  const mapspec = { version: '1.0', sources: {}, layers: [adminLayer, poiLayer, heatLayer] };

  it('compiled heatmap result mounts as heatmap (no command/metadata hint needed)', () => {
    const d = stepResultDecision({
      tool: 'heatmap_data',
      geojson_ref: 'ref:heat',
      ref_descriptor: { ref_id: 'ref:heat', mvt_capable: true, feature_count: 982 },
      result: {
        success: true,
        is_compiled: true,
        runtime_patch: {
          visible: true, opacity: 1, layer_id: 'result-h-1', style: { radius_px: 28 },
          legend_spec: { type: 'continuous', min: 0, max: 1, palette_colors: ['#341058', '#ffffd9'] },
        },
        mapspec,
      },
    } as never, baseCtx);
    const mount = d.layerMount!;
    expect(mount.layerId).toBe('ref:heat');
    expect(mount.addLayerArg).toMatchObject({ type: 'heatmap', _mapspecLayerId: 'result-h-1' });
    expect(mount.addLayerArg.style).toEqual({ radius_px: 28 });
    expect(mount.updateLayerArg?.arg).toMatchObject({ style: { radius_px: 28 } });
  });

  it('compiled line layer stays outline-only: no fill, stroke width/colour from the spec', () => {
    const d = stepResultDecision({
      tool: 'get_local_admin_boundary',
      geojson_ref: 'ref:admin',
      result: {
        success: true,
        runtime_patch: { visible: true, layer_id: 'result-b-2', style: { color: '#2563eb' } },
        mapspec,
      },
    } as never, baseCtx);
    expect(d.layerMount!.addLayerArg).toMatchObject({
      type: 'vector',
      style: { color: '#2563eb', fill: false, strokeWidth: 3, strokeColor: '#2563eb' },
    });
  });

  it('compiled circle layer takes its radius from the spec', () => {
    const d = stepResultDecision({
      tool: 'query_local_poi',
      geojson_ref: 'ref:poi',
      result: {
        success: true,
        runtime_patch: { visible: true, layer_id: 'result-p-1', style: { color: '#3b82f6' } },
        mapspec,
      },
    } as never, baseCtx);
    expect(d.layerMount!.addLayerArg).toMatchObject({
      type: 'vector',
      style: { color: '#3b82f6', pointSize: 5 },
    });
    expect(d.layerMount!.addLayerArg.style).not.toHaveProperty('fill');
  });

  it('uncompiled results keep the legacy shape (no fill/stroke keys invented)', () => {
    const d = stepResultDecision({
      tool: 'buffer',
      geojson_ref: 'ref:g',
      result: { success: true, runtime_patch: { visible: true, layer_id: 'l1' } },
    } as never, baseCtx);
    expect(d.layerMount!.addLayerArg.type).toBe('vector');
    expect(d.layerMount!.addLayerArg.style).toEqual({ color: baseCtx.accentColor });
  });

  it('compiledSpecLayerFor binds THIS result, never the first layer of the shared mapspec', () => {
    expect(compiledSpecLayerFor({ mapspec }, 'result-p-1', 'ref:other')).toEqual(poiLayer);
    // 无 layer_id（旧补丁）→ 按 provenance.result_ref 回退
    expect(compiledSpecLayerFor({ mapspec }, undefined, 'ref:heat')).toEqual(heatLayer);
    // 都对不上 / 非编译结果 → null（调用方回落历史行为）
    expect(compiledSpecLayerFor({ mapspec }, 'result-missing', 'ref:other')).toBeNull();
    expect(compiledSpecLayerFor({ success: true }, 'result-p-1', 'ref:poi')).toBeNull();
    expect(compiledSpecLayerFor(null, 'x', 'y')).toBeNull();
  });

  it('compiledSpecStyle is a no-op for types it does not own', () => {
    expect(compiledSpecStyle(null, { width: 3 })).toEqual({});
    expect(compiledSpecStyle('fill', { color: '#fff' })).toEqual({});
    expect(compiledSpecStyle('circle', { radius: Number.NaN })).toEqual({});
    expect(compiledSpecStyle('line', { width: '3' })).toEqual({ fill: false });
  });
});
