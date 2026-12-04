/**
 * 外部窗格来源缓存测试（GOAL-20261201-06 WP06）。
 *
 * 锁定：有界缓存 / 同键复用 / 会话切换迟到响应丢弃 / 候选 ref 只解析被引用源 /
 * 超 20k 要素 typed 拒绝 / 失败不伪装 ready。HTTP 边界 mock，判定逻辑真实运行。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock('@/lib/api/transport', () => ({ apiFetch: api.fetch }));

import {
  ensureExternalPane,
  getExternalPane,
  resetExternalPaneCache,
  externalPaneCacheSize,
  MAX_PANE_REF_FEATURES,
} from './external-pane-source';
import type { PaneSource } from './binding';

const CANDIDATE: PaneSource = { kind: 'candidate', candidate_id: 'scn-1' };

function preview(overrides: Record<string, unknown> = {}) {
  return {
    schema_version: 'map_comparison.candidate_preview.v1',
    session_id: 'sess-1',
    candidate: { candidate_id: 'scn-1', state: 'comparable', stale_reasons: [] },
    zero_mutation: true,
    publishable: false,
    export_allowed: false,
    review_only: true,
    available: true,
    code: 'ok',
    spec: {
      version: '1.0',
      sources: {
        schools: { type: 'geojson', ref_id: 'ref:schools' },
        unused: { type: 'geojson', ref_id: 'ref:unused' },
      },
      layers: [{ id: 'schools__pts', source: 'schools', type: 'circle' }],
    },
    branch: { revision: 4, fingerprint: 'abcd', spec_bytes: 100 },
    impact: { level: 'current', reasons: [] },
    stale_reasons: [],
    ...overrides,
  };
}

async function flush(): Promise<void> {
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
  await new Promise<void>((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
  resetExternalPaneCache();
  api.fetch.mockReset();
});

describe('ensureExternalPane · candidate', () => {
  it('ready：只解析被图层引用的 ref，未引用源不请求', async () => {
    api.fetch
      .mockResolvedValueOnce(preview())
      .mockResolvedValueOnce({ type: 'FeatureCollection', features: [{ type: 'Feature', geometry: null, properties: {} }] });
    const first = ensureExternalPane('sess-1', CANDIDATE, 'token');
    expect(first.status).toBe('loading');
    await flush();
    const state = getExternalPane('sess-1', CANDIDATE);
    expect(state.status).toBe('ready');
    expect(state.reviewOnly).toBe(true);
    expect(state.revision).toBe(4);
    expect(state.spec?.sources.schools).toMatchObject({ inlineData: { type: 'FeatureCollection' } });
    expect(state.spec?.sources.unused).toMatchObject({ ref_id: 'ref:unused' });
    expect(api.fetch).toHaveBeenCalledTimes(2);
    expect(api.fetch.mock.calls[1][0]).toContain('/candidates/scn-1/refs/ref%3Aschools');
    expect(api.fetch.mock.calls[1][1]).toMatchObject({ ownerToken: 'token' });
  });

  it('同键重复 ensure 不重复请求（缓存身份复用）', async () => {
    api.fetch.mockResolvedValueOnce(preview({
      spec: { version: '1.0', sources: {}, layers: [] },
    }));
    ensureExternalPane('sess-1', CANDIDATE, null);
    ensureExternalPane('sess-1', CANDIDATE, null);
    await flush();
    expect(api.fetch).toHaveBeenCalledTimes(1);
    expect(getExternalPane('sess-1', CANDIDATE).status).toBe('ready');
  });

  it('不同 session 同 candidate_id 不共享缓存', async () => {
    api.fetch.mockResolvedValue(preview({ spec: { version: '1.0', sources: {}, layers: [] } }));
    ensureExternalPane('sess-1', CANDIDATE, null);
    ensureExternalPane('sess-2', CANDIDATE, null);
    await flush();
    expect(api.fetch).toHaveBeenCalledTimes(2);
    expect(externalPaneCacheSize()).toBe(2);
  });

  it('reset 后旧请求迟到完成不得回填新缓存', async () => {
    let resolveOld!: (value: unknown) => void;
    api.fetch.mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    ensureExternalPane('sess-1', CANDIDATE, null);
    resetExternalPaneCache();
    resolveOld(preview({ spec: { version: '1.0', sources: {}, layers: [] } }));
    await flush();
    expect(getExternalPane('sess-1', CANDIDATE).status).toBe('idle');
    expect(externalPaneCacheSize()).toBe(0);
  });

  it('候选不存在 → unavailable，不造空 spec 成功', async () => {
    api.fetch.mockRejectedValueOnce({ status: 404 });
    ensureExternalPane('sess-1', CANDIDATE, null);
    await flush();
    expect(getExternalPane('sess-1', CANDIDATE)).toMatchObject({
      status: 'unavailable', code: 'candidate_not_found', spec: null,
    });
  });

  it('preview too large → typed unavailable（不拉 ref）', async () => {
    api.fetch.mockResolvedValueOnce(preview({ available: true, code: 'candidate_preview_too_large', spec: null }));
    ensureExternalPane('sess-1', CANDIDATE, null);
    await flush();
    expect(getExternalPane('sess-1', CANDIDATE)).toMatchObject({
      status: 'unavailable', code: 'candidate_preview_too_large',
    });
    expect(api.fetch).toHaveBeenCalledTimes(1);
  });

  it('ref 超 20k 要素 → typed ref_too_large，不把载荷写入缓存', async () => {
    api.fetch
      .mockResolvedValueOnce(preview())
      .mockResolvedValueOnce({ type: 'FeatureCollection', features: Array.from({ length: MAX_PANE_REF_FEATURES + 1 }, () => ({})) });
    ensureExternalPane('sess-1', CANDIDATE, null);
    await flush();
    const state = getExternalPane('sess-1', CANDIDATE);
    expect(state).toMatchObject({ status: 'unavailable', code: 'ref_too_large', spec: null });
  });

  it('ref 404 → typed ref_unavailable（不泄露分支内其他 ref）', async () => {
    api.fetch.mockResolvedValueOnce(preview()).mockRejectedValueOnce({ status: 404 });
    ensureExternalPane('sess-1', CANDIDATE, null);
    await flush();
    expect(getExternalPane('sess-1', CANDIDATE)).toMatchObject({
      status: 'unavailable', code: 'ref_unavailable', spec: null,
    });
  });

  it('缓存容量 ≤8（含在途条目，超限显式 abort）', async () => {
    api.fetch.mockResolvedValue(preview({ spec: { version: '1.0', sources: {}, layers: [] } }));
    for (let i = 0; i < 12; i += 1) {
      ensureExternalPane('sess-1', { kind: 'candidate', candidate_id: `scn-${i}` }, null);
      await flush();
    }
    expect(externalPaneCacheSize()).toBe(8);
  });

  it('单窗格引用 ref 数 >8 → typed ref_too_large，不静默留未解析源', async () => {
    const sources: Record<string, unknown> = {};
    const layers: Array<Record<string, unknown>> = [];
    for (let i = 0; i < 9; i += 1) {
      sources[`s${i}`] = { type: 'geojson', ref_id: `ref:r${i}` };
      layers.push({ id: `s${i}__pts`, source: `s${i}`, type: 'circle' });
    }
    api.fetch.mockResolvedValueOnce(preview({ spec: { version: '1.0', sources, layers } }));
    ensureExternalPane('sess-1', CANDIDATE, null);
    await flush();
    expect(getExternalPane('sess-1', CANDIDATE)).toMatchObject({
      status: 'unavailable', code: 'ref_too_large', spec: null,
    });
    expect(api.fetch).toHaveBeenCalledTimes(1);
  });

  it('current / 无 session → idle 且不发请求', () => {
    expect(ensureExternalPane('sess-1', { kind: 'current' }, null).status).toBe('idle');
    expect(ensureExternalPane(null, CANDIDATE, null).status).toBe('idle');
    expect(api.fetch).not.toHaveBeenCalled();
  });

  it('history anchor：checkpoint 不可读 → typed checkpoint_unavailable', async () => {
    api.fetch.mockResolvedValueOnce({
      schema_version: 'map_comparison.anchor_binding.v1', available: true, code: 'ok',
      anchor: { anchor_id: 'vwa-1', map_revision: 2 },
      checkpoint: { available: false, code: 'content_checkpoint_unavailable' }, spec: null,
    });
    ensureExternalPane('sess-1', { kind: 'history_anchor', anchor_id: 'vwa-1' }, null);
    await flush();
    expect(getExternalPane('sess-1', { kind: 'history_anchor', anchor_id: 'vwa-1' })).toMatchObject({
      status: 'unavailable', code: 'checkpoint_unavailable', reviewOnly: true,
    });
  });

  it('history anchor：保存时数据 pin 漂移 → data_version_unavailable', async () => {
    api.fetch.mockResolvedValueOnce({
      schema_version: 'map_comparison.anchor_binding.v1', available: true, code: 'ok',
      anchor: { anchor_id: 'vwa-1', map_revision: 2, data_revisions: { 'ref:schools': 3 } },
      checkpoint: { available: true, code: 'ok' },
      spec: { version: '1.0', sources: {}, layers: [] },
      data_versions: { pinned: false, drifted: ['ref:schools'], missing: [] },
    });
    ensureExternalPane('sess-1', { kind: 'history_anchor', anchor_id: 'vwa-1' }, null);
    await flush();
    expect(getExternalPane('sess-1', { kind: 'history_anchor', anchor_id: 'vwa-1' })).toMatchObject({
      status: 'unavailable', code: 'data_version_unavailable', reviewOnly: true,
    });
  });

  it('checkpoint：可读 spec 的 ref 经父会话数据面解析；未采纳历史恒 reviewOnly', async () => {
    api.fetch
      .mockResolvedValueOnce({
        schema_version: 'map_comparison.checkpoint_spec.v1', available: true, code: 'ok', revision: 2,
        spec: {
          version: '1.0', sources: { schools: { type: 'geojson', ref_id: 'ref:schools' } },
          layers: [{ id: 'schools__pts', source: 'schools', type: 'circle' }],
        },
      })
      .mockResolvedValueOnce({ type: 'FeatureCollection', features: [] });
    const source: PaneSource = { kind: 'checkpoint', map_revision: 2 };
    ensureExternalPane('sess-1', source, 'token');
    await flush();
    const state = getExternalPane('sess-1', source);
    expect(state).toMatchObject({ status: 'ready', revision: 2, reviewOnly: true });
    expect(state.spec?.sources.schools).toMatchObject({ inlineData: { type: 'FeatureCollection' } });
    expect(api.fetch.mock.calls[1][0]).toContain('/api/v1/layers/data/ref%3Aschools?session_id=sess-1');
  });
});
