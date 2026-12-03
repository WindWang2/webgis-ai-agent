/**
 * Comparison 场景加性状态测试（GOAL-20261201-06 WP02）。
 *
 * 锁定：旧 layer-only 对比零变化；pane binding 的身份/交换/维度/时相/活动
 * 窗格；非法输入 fail-closed（状态对象不变）；退出清空场景字段。
 */
import { describe, it, expect } from 'vitest';
import { createStore } from 'zustand/vanilla';
import { createWorkbenchSlice } from './workbenchSlice';
import {
  PANE_BINDING_SCHEMA,
  mintViewId,
  type PaneBinding,
} from '@/lib/map-comparison/binding';
import type { HudState } from '../hud-types';

type Store = { getState: () => HudState };

function makeStore(): Store {
  const store = createStore<any>()((...args) => ({
    ...createWorkbenchSlice(args[0] as any, args[1] as any, args[2] as any),
  }));
  return store as unknown as Store;
}

function candidate(id: string, role: PaneBinding['role'] = 'comparee'): PaneBinding {
  return {
    schema_version: PANE_BINDING_SCHEMA,
    view_id: mintViewId(),
    role,
    source: { kind: 'candidate', candidate_id: id },
    time: { mode: 'linked' },
  };
}

describe('comparison scene · 向后兼容', () => {
  it('旧 layer-only enter/update 的状态形状不变（无 panes / 无 scene 字段）', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: 'b' });
    const { comparison } = store.getState();
    expect(comparison).toEqual({
      active: true, kind: 'swipe', primaryLayerId: 'a', secondaryLayerId: 'b',
      syncPan: true, syncZoom: true, position: 0.5,
    });
  });

  it('未激活时场景动作全部 no-op 并返回 false', () => {
    const store = makeStore();
    const before = store.getState().comparison;
    expect(store.getState().bindComparisonPane('right', candidate('scn-1'))).toBe(false);
    expect(store.getState().swapComparisonPanes()).toBe(false);
    expect(store.getState().setComparisonTime('right', { mode: 'independent', frame_id: 'f' })).toBe(false);
    expect(store.getState().comparison).toBe(before);
  });
});

describe('comparison scene · 绑定与身份', () => {
  it('bindComparisonPane 写入 pane 并保留该侧族 id', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'schools', secondaryLayerId: 'parks' });
    const binding = candidate('scn-1');
    expect(store.getState().bindComparisonPane('right', binding)).toBe(true);
    const s = store.getState().comparison;
    expect(s.panes?.right).toEqual(binding);
    expect(s.secondaryLayerId).toBe('parks');
    expect(s.panes?.left).toBeUndefined();
  });

  it('非法 binding → false 且状态对象不变（fail-closed）', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: 'b' });
    const before = store.getState().comparison;
    expect(store.getState().bindComparisonPane('right', { bogus: true } as unknown as PaneBinding)).toBe(false);
    expect(store.getState().comparison).toBe(before);
  });

  it('同一 pane 重复绑定同一来源 → 幂等（状态对象不变）', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: null });
    const binding = candidate('scn-1');
    store.getState().bindComparisonPane('right', binding);
    const before = store.getState().comparison;
    store.getState().bindComparisonPane('right', binding);
    expect(store.getState().comparison).toBe(before);
  });

  it('swap：panes 与族 id 交换、activePane 跟随视觉位置翻转、view_id/role 随 binding', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'schools', secondaryLayerId: 'parks', kind: 'side-by-side' });
    const cand = candidate('scn-1');
    store.getState().bindComparisonPane('right', cand);
    store.getState().setComparisonActivePane('right');
    const leftId = store.getState().comparison.panes?.left?.view_id;

    expect(store.getState().swapComparisonPanes()).toBe(true);
    const s = store.getState().comparison;
    // 交换前左 pane 无显式绑定；交换后右 pane 同样无显式绑定，左 pane 是候选
    expect(s.panes?.left).toEqual(cand);
    expect(s.panes?.right).toBeUndefined();
    expect(leftId).toBeUndefined();
    expect(s.primaryLayerId).toBe('parks');
    expect(s.secondaryLayerId).toBe('schools');
    // 用户选中的是「候选这个视图」而非「右边」→ 交换后活动窗格跟随到左侧
    expect(s.activePane).toBe('left');
    expect(s.panes?.left?.role).toBe('comparee');
  });

  it('两次交换回到原状', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: 'b' });
    const l = candidate('scn-L', 'baseline');
    const r = candidate('scn-R', 'comparee');
    store.getState().bindComparisonPane('left', l);
    store.getState().bindComparisonPane('right', r);
    const before = store.getState().comparison;
    store.getState().swapComparisonPanes();
    store.getState().swapComparisonPanes();
    const after = store.getState().comparison;
    expect(after.panes).toEqual(before.panes);
    expect(after.primaryLayerId).toBe(before.primaryLayerId);
    expect(after.secondaryLayerId).toBe(before.secondaryLayerId);
  });
});

describe('comparison scene · 同步维度与时相', () => {
  it('setComparisonSync：pan/zoom 镜像到旧字段，bearing/pitch/time 独立', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: 'b' });
    store.getState().setComparisonSync({ pan: false, zoom: false, bearing: false, pitch: false, time: false });
    const s = store.getState().comparison;
    expect(s.syncPan).toBe(false);
    expect(s.syncZoom).toBe(false);
    expect(s.syncBearing).toBe(false);
    expect(s.syncPitch).toBe(false);
    expect(s.syncTime).toBe(false);
  });

  it('setComparisonTime：合法写入；非法时相 → false 不变', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: null });
    store.getState().bindComparisonPane('right', candidate('scn-1'));
    expect(store.getState().setComparisonTime('right', { mode: 'independent', frame_id: 'f-2025' })).toBe(true);
    expect(store.getState().comparison.panes?.right?.time).toEqual({ mode: 'independent', frame_id: 'f-2025' });
    const before = store.getState().comparison;
    expect(store.getState().setComparisonTime('right', { mode: 'independent' } as never)).toBe(false);
    expect(store.getState().setComparisonTime('left', { mode: 'linked' })).toBe(false); // 左 pane 无显式绑定
    expect(store.getState().comparison).toBe(before);
  });

  it('setComparisonActivePane 记录用户选中的窗格（可清除）', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: 'b' });
    store.getState().setComparisonActivePane('right');
    expect(store.getState().comparison.activePane).toBe('right');
    store.getState().setComparisonActivePane(null);
    expect(store.getState().comparison.activePane).toBeNull();
  });
});

describe('comparison scene · Agent/恢复整场景应用', () => {
  it('applyComparisonScene 原子写入 panes/族/同步/活动窗格/版本与来源，并激活对比', () => {
    const store = makeStore();
    const ok = store.getState().applyComparisonScene({
      kind: 'side-by-side',
      primaryLayerId: null,
      secondaryLayerId: 'schools',
      panes: { left: candidate('scn-A', 'baseline'), right: candidate('scn-B') },
      sync: { pan: true, zoom: true, bearing: false, pitch: true, time: false },
      activePane: 'right',
      sceneId: 'cmp-77',
      sceneVersion: 4,
    }, 'agent');
    expect(ok).toBe(true);
    expect(store.getState().comparison).toMatchObject({
      active: true,
      kind: 'side-by-side',
      primaryLayerId: null,
      secondaryLayerId: 'schools',
      syncPan: true,
      syncZoom: true,
      syncBearing: false,
      syncPitch: true,
      syncTime: false,
      activePane: 'right',
      sceneId: 'cmp-77',
      sceneVersion: 4,
      sceneOrigin: 'agent',
    });
    expect(store.getState().comparison.panes?.left?.source).toEqual({ kind: 'candidate', candidate_id: 'scn-A' });
  });

  it('本地用户变更保留最近服务端版本供下一次 CAS，不清零 base_version', () => {
    const store = makeStore();
    store.getState().applyComparisonScene({
      kind: 'side-by-side',
      primaryLayerId: 'a',
      secondaryLayerId: 'b',
      panes: { left: candidate('scn-A', 'baseline'), right: candidate('scn-B') },
      sceneId: 'cmp-77',
      sceneVersion: 4,
    }, 'agent');
    expect(store.getState().setComparisonSync({ bearing: false })).toBeUndefined();
    expect(store.getState().comparison.sceneVersion).toBe(4);
    expect(store.getState().comparison.sceneOrigin).toBe('user');
  });

  it('非法 scene（pane 非法 / kind 非法）→ false 且状态不变', () => {
    const store = makeStore();
    const before = store.getState().comparison;
    expect(store.getState().applyComparisonScene({
      kind: 'side-by-side', panes: { left: { bad: 1 } as unknown as PaneBinding },
    }, 'agent')).toBe(false);
    expect(store.getState().applyComparisonScene({
      kind: 'hologram', panes: {},
    } as never, 'agent')).toBe(false);
    expect(store.getState().comparison).toBe(before);
  });

  it('enterComparison 的 patch 携带非法 pane → 丢弃非法项，其余照常', () => {
    const store = makeStore();
    store.getState().enterComparison({
      primaryLayerId: 'a',
      secondaryLayerId: null,
      panes: { right: { nope: 1 } as unknown as PaneBinding },
    });
    const s = store.getState().comparison;
    expect(s.active).toBe(true);
    expect(s.panes).toBeUndefined();
  });
});

describe('comparison scene · 退出', () => {
  it('exitComparison 清空 panes/维度/活动窗格/场景版本（分割位置保留）', () => {
    const store = makeStore();
    store.getState().enterComparison({ primaryLayerId: 'a', secondaryLayerId: null, kind: 'side-by-side' });
    store.getState().bindComparisonPane('right', candidate('scn-1'));
    store.getState().setComparisonSync({ bearing: false });
    store.getState().setComparisonActivePane('right');
    store.getState().updateComparison({ position: 0.3 });
    store.getState().exitComparison();
    expect(store.getState().comparison).toEqual({
      active: false, kind: 'swipe', primaryLayerId: null, secondaryLayerId: null,
      syncPan: true, syncZoom: true, position: 0.3,
    });
  });
});
