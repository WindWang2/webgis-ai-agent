/** set_comparison 命令执行体测试（GOAL-20261201-06 WP08）。 */
import { describe, expect, it } from 'vitest';
import { comparisonCommands, isValidComparisonParams } from './comparisonCommands';
import { useHudStore } from '@/lib/store/useHudStore';
import { resetLiveState } from '@/lib/mapspec/session-cursor';

const LEFT = {
  binding: {
    schema_version: 'map_comparison.pane_binding.v1',
    view_id: 'pv-0000000a', role: 'baseline',
    source: { kind: 'current' }, time: { mode: 'linked' },
  },
  family: 'schools',
};
const RIGHT = {
  binding: {
    schema_version: 'map_comparison.pane_binding.v1',
    view_id: 'pv-0000000b', role: 'comparee',
    source: { kind: 'candidate', candidate_id: 'scn-1' }, time: { mode: 'linked' },
  },
  family: 'schools',
};
const SYNC = { pan: true, zoom: true, bearing: false, pitch: true, time: true };

function params(overrides: Record<string, unknown> = {}) {
  return {
    active: true, kind: 'side-by-side', left: LEFT, right: RIGHT,
    sync: SYNC, active_pane: 'right', scene_id: 'mcs-1', scene_version: 3,
    ...overrides,
  };
}

function context(value: unknown) {
  return { params: value, getHudState: () => useHudStore.getState() } as never;
}

describe('isValidComparisonParams', () => {
  it('接受完整场景与关闭命令', () => {
    expect(isValidComparisonParams(params())).toBe(true);
    expect(isValidComparisonParams({ active: false })).toBe(true);
  });
  it.each([
    null, {}, { active: 'yes' }, params({ kind: 'hologram' }),
    params({ left: null, right: null }), params({ sync: { pan: true } }),
    params({ left: { ...LEFT, binding: { ...LEFT.binding, view_id: 'left' } } }),
    params({ left: { ...LEFT, binding: { ...LEFT.binding, source: { kind: 'candidate' } } } }),
    params({ active_pane: 'middle' }),
  ])('拒绝非法场景 %#', (value) => expect(isValidComparisonParams(value)).toBe(false));
});

describe('set_comparison run', () => {
  it('应用同一 ComparisonState；结果明确 render observation pending', () => {
    resetLiveState();
    const result = comparisonCommands.set_comparison.run(context(params()));
    expect(result).toMatchObject({ status: 'succeeded' });
    expect(useHudStore.getState().comparison).toMatchObject({
      active: true, kind: 'side-by-side', primaryLayerId: 'schools', secondaryLayerId: 'schools',
      syncBearing: false, activePane: 'right', sceneId: 'mcs-1', sceneVersion: 3, sceneOrigin: 'agent',
    });
    expect(useHudStore.getState().comparison.panes?.right?.source).toEqual({ kind: 'candidate', candidate_id: 'scn-1' });
    expect((result as { result: { note: string } }).result.note).toContain('render observation pending');
  });

  it('关闭命令走 exitComparison，不触碰其他状态', () => {
    useHudStore.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: 'b' });
    expect(comparisonCommands.set_comparison.run(context({ active: false }))).toEqual({
      status: 'succeeded', result: { active: false },
    });
    expect(useHudStore.getState().comparison.active).toBe(false);
  });

  it('重复 view_id → failed 且状态不变', () => {
    const before = useHudStore.getState().comparison;
    const duplicate = params({ right: { ...RIGHT, binding: { ...RIGHT.binding, view_id: LEFT.binding.view_id } } });
    expect(comparisonCommands.set_comparison.run(context(duplicate))).toEqual({
      status: 'failed', error: 'duplicate_view_id',
    });
    expect(useHudStore.getState().comparison).toBe(before);
  });

  it('非法 params → failed', () => {
    expect(comparisonCommands.set_comparison.run(context({ active: true }))).toEqual({
      status: 'failed', error: 'invalid_comparison_params',
    });
  });
});
