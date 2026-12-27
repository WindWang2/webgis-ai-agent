/**
 * F363 回归：时间窗身份键必须覆盖**全部**决定 where 的成分。
 *
 * 此前 temporalFingerprint 只含 source_ref / content_revision / time_field /
 * frameId / time_representation —— 同 ref、同 revision、同帧 id 下只改
 * timezone / granularity / time_format_hint / 帧 start-end，地图按新 where
 * 过滤，而表格 / 图表以 key 为 memo 依赖不重算 → 同一界面两种时间窗。
 *
 * 契约：**key 不变 ⇒ where 不变**；where 的任一输入变化 ⇒ key 变化。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { commitMapSpecDocument } from '@/lib/mapspec/session-cursor';
import type { MapSpecTemporalConfig, TemporalFrame } from '@/lib/mapspec-compiler/types';
import { resetTemporalLiveState, setActiveController, TemporalPlaybackController, requestLiveFrame } from './live-frame';
import { temporalFingerprint, temporalWhereAst } from './filter';
import { temporalWindowForRef } from './linkage';

function temporal(overrides: Partial<MapSpecTemporalConfig> = {}): MapSpecTemporalConfig {
  return {
    schema_version: 'temporal_view.v1',
    enabled: true,
    layers: [{ layer_id: 'schools', source_ref: 'ref:schools' }],
    time_field: 'observed_at',
    time_semantics: 'event',
    // date_string + 合同时区：边界值随 timezone / granularity / 格式提示变化
    // —— 恰是修复前指纹遗漏的三项。
    time_representation: 'date_string',
    timezone: 'UTC',
    granularity: 'day',
    extent: ['2022-12-01T00:00:00Z', '2023-02-01T00:00:00Z'],
    frames: [
      {
        id: 'f-jan', label: 'Jan', start: '2022-12-31T16:30:00Z', end: '2023-01-31T16:30:00Z',
        feature_count: 3,
      },
    ],
    cursor_frame: 'f-jan',
    source_ref: 'ref:schools',
    content_revision: 7,
    ...overrides,
  } as MapSpecTemporalConfig;
}

const FRAME = temporal().frames[0];

function whereValues(config: MapSpecTemporalConfig, frame: TemporalFrame = FRAME): unknown[] {
  const ast = temporalWhereAst(config, frame) as { terms: Array<{ value: unknown }> };
  return ast.terms.map((t) => t.value);
}

beforeEach(() => {
  resetTemporalLiveState();
  setActiveController(new TemporalPlaybackController());
});

afterEach(() => {
  resetTemporalLiveState();
});

describe('F363 · temporalFingerprint 覆盖 where 的全部输入', () => {
  it('同输入同键（稳定性；消费端 memo 不抖动）', () => {
    const cfg = temporal();
    expect(temporalFingerprint(cfg, 'f-jan')).toBe(temporalFingerprint(cfg, 'f-jan'));
    expect(temporalFingerprint(cfg, 'f-jan', FRAME)).toBe(temporalFingerprint(cfg, 'f-jan'));
  });

  it('仅改 timezone → 键变化，且 where 边界确实不同', () => {
    const utc = temporal({ timezone: 'UTC' });
    const shanghai = temporal({ timezone: 'Asia/Shanghai' });
    expect(whereValues(utc)).toEqual(['2022-12-31', '2023-01-31']);
    expect(whereValues(shanghai)).toEqual(['2023-01-01', '2023-02-01']);
    expect(temporalFingerprint(utc, 'f-jan')).not.toBe(temporalFingerprint(shanghai, 'f-jan'));
  });

  it('仅改 granularity → 键变化，且 where 边界确实不同', () => {
    const day = temporal({ granularity: 'day' });
    const month = temporal({ granularity: 'month' });
    expect(whereValues(day)).toEqual(['2022-12-31', '2023-01-31']);
    expect(whereValues(month)).toEqual(['2022-12', '2023-01']);
    expect(temporalFingerprint(day, 'f-jan')).not.toBe(temporalFingerprint(month, 'f-jan'));
  });

  it('仅改 time_format_hint（iso_string）→ 键变化，且 where 边界确实不同', () => {
    const base = temporal({ time_representation: 'iso_string', granularity: 'day' });
    const zulu = { ...base, time_format_hint: '2023-01-01T00:00:00Z' } as MapSpecTemporalConfig;
    const offset = { ...base, time_format_hint: '2023-01-01T08:00:00+08:00' } as MapSpecTemporalConfig;
    expect(whereValues(zulu)).toEqual(['2022-12-31T16:30:00Z', '2023-01-31T16:30:00Z']);
    expect(whereValues(offset)).toEqual(['2023-01-01T00:30:00+08:00', '2023-02-01T00:30:00+08:00']);
    expect(temporalFingerprint(zulu, 'f-jan')).not.toBe(temporalFingerprint(offset, 'f-jan'));
  });

  it('同帧 id 仅改 start/end（committed 帧重划）→ 键变化', () => {
    const original = temporal();
    const redrawn = temporal({
      frames: [{ ...FRAME, start: '2022-12-31T20:00:00Z', end: '2023-01-31T20:00:00Z' }],
    });
    expect(temporalFingerprint(original, 'f-jan')).not.toBe(temporalFingerprint(redrawn, 'f-jan'));
  });

  it('显式 frame 参数优先于 committed 同 id 帧（live 帧起止入键）', () => {
    const cfg = temporal();
    const live = { ...FRAME, start: '2022-12-31T20:00:00Z', end: '2023-01-31T20:00:00Z' };
    expect(temporalFingerprint(cfg, 'f-jan', live)).not.toBe(temporalFingerprint(cfg, 'f-jan'));
    expect(temporalFingerprint(cfg, 'f-jan', FRAME)).toBe(temporalFingerprint(cfg, 'f-jan'));
  });
});

function firstBoundary(link: { where: unknown }): unknown {
  return (link.where as { terms: Array<{ value: unknown }> }).terms[0].value;
}

describe('F363 · temporalWindowForRef：key 随 where 同步变化', () => {
  it('committed 仅改 timezone（同 ref / revision / 帧 id）→ key 与 where 同时更新', () => {
    commitMapSpecDocument(
      { version: '1.8', layers: [], temporal: temporal({ timezone: 'UTC' }) }, 1);
    const before = temporalWindowForRef('ref:schools');
    expect(firstBoundary(before)).toBe('2022-12-31');

    commitMapSpecDocument(
      { version: '1.8', layers: [], temporal: temporal({ timezone: 'Asia/Shanghai' }) }, 2);
    const after = temporalWindowForRef('ref:schools');
    expect(after.key).not.toBe('');
    expect(after.key).not.toBe(before.key);
    expect(firstBoundary(after)).toBe('2023-01-01');
  });

  it('live 帧与 committed 同 id 但起止不同 → key 变化（播放中重划窗口不得沿用旧键）', () => {
    commitMapSpecDocument({ version: '1.8', layers: [], temporal: temporal() }, 1);
    const committed = temporalWindowForRef('ref:schools');
    expect(firstBoundary(committed)).toBe('2022-12-31');
    requestLiveFrame({ ...FRAME, start: '2022-12-20T16:30:00Z', end: '2023-01-20T16:30:00Z' });
    const live = temporalWindowForRef('ref:schools');
    expect(live.key).not.toBe(committed.key);
    expect(firstBoundary(live)).toBe('2022-12-20');
  });

  it('同帧重复读取键稳定（effect deps 不变 → 零重取）', () => {
    commitMapSpecDocument({ version: '1.8', layers: [], temporal: temporal() }, 1);
    expect(temporalWindowForRef('ref:schools').key).toBe(temporalWindowForRef('ref:schools').key);
  });
});
