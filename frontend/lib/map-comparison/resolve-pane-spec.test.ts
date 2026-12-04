/**
 * resolvePaneSpec 纯函数测试（GOAL-20261201-06 WP02/WP05）。
 *
 * 锁定：时相 linked/independent、帧不存在 → frame_unavailable（不用最近帧）、
 * 族过滤与源裁剪、证据有界（层 ≤24 / ref ≤8）、分级摘要与层顺序无关、
 * 不修改入参（纯函数）。
 */
import { describe, it, expect } from 'vitest';
import {
  classificationDigestOf,
  filterLayersByFamily,
  resolvePaneSpec,
  resolvePaneTemporal,
} from './resolve-pane-spec';
import type { MapSpec } from '@/lib/mapspec-compiler/types';
import { PANE_BINDING_SCHEMA, type PaneBinding } from './binding';

const FRAMES = [
  { id: 'f-2020', label: '2020', start: '2020-01-01T00:00:00Z', end: '2021-01-01T00:00:00Z' },
  { id: 'f-2025', label: '2025', start: '2025-01-01T00:00:00Z', end: '2026-01-01T00:00:00Z' },
];

function spec(overrides: Record<string, unknown> = {}): MapSpec {
  return {
    version: '1.0',
    sources: {
      A: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
      B: { type: 'geojson', ref_id: 'ref:schools', content_revision: 3 },
      C: { type: 'geojson', ref: 'ref:parks' },
    },
    layers: [
      { id: 'A__fill', source: 'A', type: 'fill', paint: { 'fill-color': '#088' } },
      { id: 'B__pts', source: 'B', type: 'circle', paint: { 'circle-color': ['step', ['get', 'n'], '#fee', 10, '#f66'] } },
      { id: 'B__labels', source: 'B', type: 'symbol' },
      { id: 'C__line', source: 'C', type: 'line' },
    ],
    temporal: {
      enabled: true,
      layers: [{ layer_id: 'B__pts' }, { layer_id: 'B__labels' }],
      time_field: 'year',
      time_semantics: 'event',
      time_representation: 'year_int',
      granularity: 'year',
      extent: ['2020-01-01T00:00:00Z', '2026-01-01T00:00:00Z'],
      frames: FRAMES,
      cursor_frame: 'f-2025',
      source_ref: 'ref:schools',
    },
    ...overrides,
  } as unknown as MapSpec;
}

function binding(time: PaneBinding['time'], source: PaneBinding['source'] = { kind: 'current' }): PaneBinding {
  return { schema_version: PANE_BINDING_SCHEMA, view_id: 'pv-0000000a', role: 'comparee', source, time };
}

describe('resolvePaneTemporal', () => {
  it('linked：无主图帧时用 spec cursor', () => {
    const out = resolvePaneTemporal(spec(), { mode: 'linked' }, null);
    expect(out.applied).toBe(true);
    expect(out.frame?.id).toBe('f-2025');
    const layer = (out.spec.layers as Array<{ id: string; filter?: unknown }>).find((l) => l.id === 'B__pts');
    expect(layer?.filter).toEqual(['all', ['>=', ['get', 'year'], 2025], ['<', ['get', 'year'], 2026]]);
    // 不在时态绑定里的层不被加过滤
    const other = (out.spec.layers as Array<{ id: string; filter?: unknown }>).find((l) => l.id === 'C__line');
    expect(other?.filter).toBeUndefined();
  });

  it('linked：主图 live 帧在帧序列中 → 跟随主图帧', () => {
    const out = resolvePaneTemporal(spec(), { mode: 'linked' }, FRAMES[0]);
    expect(out.frame?.id).toBe('f-2020');
  });

  it('linked：主图帧不在本来源序列 → frame_unavailable，不用 cursor 冒充', () => {
    const out = resolvePaneTemporal(spec(), { mode: 'linked' }, {
      id: 'f-2030', label: '2030', start: '2030-01-01T00:00:00Z', end: '2031-01-01T00:00:00Z',
    });
    expect(out.code).toBe('frame_unavailable');
    expect(out.params).toEqual({ frame_id: 'f-2030', reason: 'frame_not_in_series' });
    expect(out.spec.layers).toEqual(spec().layers);
  });

  it('independent：帧存在 → 用该帧；帧不存在 → frame_unavailable 且不加任何过滤', () => {
    const ok = resolvePaneTemporal(spec(), { mode: 'independent', frame_id: 'f-2020' }, null);
    expect(ok.frame?.id).toBe('f-2020');
    const bad = resolvePaneTemporal(spec(), { mode: 'independent', frame_id: 'f-1999' }, null);
    expect(bad.code).toBe('frame_unavailable');
    expect(bad.frame).toBeNull();
    expect(bad.applied).toBe(false);
    expect(bad.spec.layers).toEqual(spec().layers);
  });

  it('independent：来源没有时态配置 → frame_unavailable(no_temporal_config)', () => {
    const noTemporal = spec({ temporal: undefined });
    const out = resolvePaneTemporal(noTemporal, { mode: 'independent', frame_id: 'f-2020' }, null);
    expect(out.code).toBe('frame_unavailable');
    expect(out.params).toEqual({ frame_id: 'f-2020', reason: 'no_temporal_config' });
  });
});

describe('resolvePaneSpec', () => {
  it('族过滤 + 只保留被引用的源 + 证据 refs-only 有界', () => {
    const base = spec();
    const before = JSON.stringify(base);
    const out = resolvePaneSpec({
      side: 'right', binding: binding({ mode: 'linked' }), family: 'B', base, mainFrame: null,
      mapspecRevision: 7, mapspecFingerprint: 'abc',
    });
    expect(out.status).toBe('ready');
    if (out.status !== 'ready') return;
    expect(out.spec.layers.map((l: { id: string }) => l.id)).toEqual(['B__pts', 'B__labels']);
    expect(Object.keys(out.spec.sources)).toEqual(['B']);
    expect(out.evidence).toMatchObject({
      side: 'right',
      source: { kind: 'current' },
      family: 'B',
      view_id: 'pv-0000000a',
      mapspec_revision: 7,
      mapspec_fingerprint: 'abc',
      frame: { id: 'f-2025' },
      temporal_applied: true,
      layer_ids: ['B__pts', 'B__labels'],
      data_refs: [{ ref_id: 'ref:schools', content_revision: 3 }],
    });
    expect(out.evidence.classification_digest).toMatch(/^[0-9a-f]{8}$/);
    expect(JSON.stringify(base)).toBe(before); // 纯函数：入参不被修改
  });

  it('family=null → 该来源全部图层；ref 证据 ≤8、层 ≤24', () => {
    const layers = Array.from({ length: 40 }, (_, i) => ({ id: `L${i}__x`, source: `S${i}`, type: 'circle' }));
    const sources = Object.fromEntries(layers.map((l) => [l.source, { type: 'geojson', ref_id: `ref:r${l.source}` }]));
    const out = resolvePaneSpec({
      side: 'left', binding: undefined, family: null,
      base: spec({ layers, sources, temporal: undefined }), mainFrame: null,
    });
    expect(out.status).toBe('ready');
    if (out.status !== 'ready') return;
    expect(out.spec.layers).toHaveLength(40);
    expect(out.evidence.layer_ids).toHaveLength(24);
    expect(out.evidence.data_refs).toHaveLength(8);
  });

  it('族不存在 → layer_family_missing，并返回清空用 spec（零层零源）', () => {
    const out = resolvePaneSpec({
      side: 'right', binding: binding({ mode: 'linked' }), family: 'Z', base: spec(), mainFrame: null,
    });
    expect(out.status).toBe('unavailable');
    if (out.status !== 'ready') {
      expect(out.code).toBe('layer_family_missing');
      expect(out.params).toEqual({ family: 'Z' });
      expect(out.spec.layers).toEqual([]);
      expect(out.spec.sources).toEqual({});
    }
  });

  it('证据来源取自 binding（候选来源原样体现在证据里）', () => {
    const out = resolvePaneSpec({
      side: 'right',
      binding: binding({ mode: 'linked' }, { kind: 'candidate', candidate_id: 'scn-1' }),
      family: null, base: spec(), mainFrame: null,
    });
    expect(out.status).toBe('ready');
    if (out.status === 'ready') {
      expect(out.evidence.source).toEqual({ kind: 'candidate', candidate_id: 'scn-1' });
    }
  });
});

describe('classificationDigestOf / filterLayersByFamily', () => {
  it('分级摘要与层顺序无关、与颜色值相关', () => {
    const a = [
      { id: 'x', paint: { 'fill-color': '#088' } },
      { id: 'y', paint: { 'circle-color': '#f00' } },
    ];
    expect(classificationDigestOf(a)).toBe(classificationDigestOf([...a].reverse()));
    expect(classificationDigestOf(a)).not.toBe(classificationDigestOf([
      { id: 'x', paint: { 'fill-color': '#088' } },
      { id: 'y', paint: { 'circle-color': '#0f0' } },
    ]));
    expect(classificationDigestOf([{ id: 'z' }])).toBeNull();
  });

  it('族过滤按 `${family}__` 约定；null 原样返回', () => {
    const layers = [{ id: 'A__fill' }, { id: 'B__pts' }, { id: 'B' }, { id: 'AB__x' }];
    expect(filterLayersByFamily(layers, 'B').map((l) => l.id)).toEqual(['B__pts', 'B']);
    expect(filterLayersByFamily(layers, null)).toBe(layers);
  });
});
