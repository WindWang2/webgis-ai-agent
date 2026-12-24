import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useHudStore } from '@/lib/store/useHudStore';
import { getPendingPresentation } from '@/lib/mapspec/session-cursor';
import {
  currentTurn,
  nextTurn,
  noteAgentDisplayed,
  resetTurnFocusForTests,
  tagUserDisplayed,
} from './turn-focus';

/** 「地图随对话」契约：Agent 在新轮展示图层时，旧轮的可见分析图层收起
 * （HUD visible + pending presentation）；用户手动点开的层不与对抗。 */

vi.mock('@/lib/utils/logger', () => ({
  devOnly: { warn: vi.fn(), info: vi.fn(), error: vi.fn() },
}));

function addAnalysisLayer(id: string, visible: boolean, specLayerId?: string) {
  useHudStore.getState().addLayer({
    id,
    name: id,
    type: 'vector',
    visible,
    opacity: 1,
    group: 'analysis',
    source: { type: 'FeatureCollection', features: [] } as any,
    ...(specLayerId ? { _mapspecLayerId: specLayerId } : {}),
  } as any);
}

beforeEach(() => {
  resetTurnFocusForTests();
  useHudStore.getState().clearLayers();
});

describe('turn-focus', () => {
  it('新轮 agent 展示 → 旧轮可见分析层收起(含 pending presentation),同轮层保留', () => {
    addAnalysisLayer('L-old', true, 'spec-old');
    addAnalysisLayer('L-same-turn', true);
    noteAgentDisplayed('L-old');
    noteAgentDisplayed('L-same-turn');
    addAnalysisLayer('L-base', true, undefined);
    useHudStore.getState().updateLayer('L-base', { group: 'base' } as any);

    nextTurn(); // 用户发送新一轮消息
    addAnalysisLayer('L-new', true, 'spec-new');
    noteAgentDisplayed('L-new');

    const layers = useHudStore.getState().layers;
    const byId = Object.fromEntries(layers.map((l) => [l.id, l]));
    expect(byId['L-new'].visible).toBe(true);
    expect(byId['L-new']._displayTurn).toBe(currentTurn());
    // 旧轮层收起 + committed spec 层同步 pending presentation(#737 机制)
    expect(byId['L-old'].visible).toBe(false);
    expect(getPendingPresentation()['spec-old']).toEqual({ visible: false });
    // 同轮标记过的层不受收起影响
    expect(byId['L-same-turn'].visible).toBe(false); // 旧轮标记 → 收起 ✓
    // 非 analysis 组不动
    expect(byId['L-base'].visible).toBe(true);
  });

  it('同轮内 agent 多次展示互不收起', () => {
    nextTurn();
    addAnalysisLayer('A', true);
    noteAgentDisplayed('A');
    addAnalysisLayer('B', true);
    noteAgentDisplayed('B');
    const byId = Object.fromEntries(useHudStore.getState().layers.map((l) => [l.id, l]));
    expect(byId.A.visible).toBe(true);
    expect(byId.B.visible).toBe(true);
  });

  it('用户手动点开的层标记当前轮,本轮后续 agent 展示不收起', () => {
    nextTurn();
    addAnalysisLayer('user-shown', false);
    tagUserDisplayed('user-shown');
    addAnalysisLayer('agent-shown', true);
    noteAgentDisplayed('agent-shown');
    const byId = Object.fromEntries(useHudStore.getState().layers.map((l) => [l.id, l]));
    expect(byId['user-shown'].visible).toBe(true);
    expect(byId['agent-shown'].visible).toBe(true);
  });

  it('未标记的会话恢复层(无 _displayTurn)在新轮展示时让位', () => {
    addAnalysisLayer('restored', true);
    nextTurn();
    addAnalysisLayer('fresh', true);
    noteAgentDisplayed('fresh');
    const byId = Object.fromEntries(useHudStore.getState().layers.map((l) => [l.id, l]));
    expect(byId.restored.visible).toBe(false);
    expect(byId.fresh.visible).toBe(true);
  });

  it('已隐藏的旧轮层不受影响(sweep 只动可见层)', () => {
    nextTurn();
    addAnalysisLayer('hidden-old', false);
    noteAgentDisplayed('hidden-old'); // 标记但 hidden
    nextTurn();
    addAnalysisLayer('new', true);
    noteAgentDisplayed('new');
    const byId = Object.fromEntries(useHudStore.getState().layers.map((l) => [l.id, l]));
    expect(byId['hidden-old'].visible).toBe(false);
  });

  it('同轮 spec 提交镜像行(含挂载兄弟)不被停驻瀑布误杀 —— final20 open15/open01_polish 死锁复现', () => {
    nextTurn();
    // 生产序列：ref 挂载行先落(候选隐藏、untagged) → spec 提交落镜像行(带当轮 committedTurn)
    // → 同轮后续任一 agent 展示触发 parkStaleLayers
    addAnalysisLayer('ref:geojson-aaa', true, 'spec-grid');
    useHudStore.getState().updateLayer('ref:geojson-aaa', { _refId: 'ref:geojson-aaa' } as any);
    // 镜像行：id === spec id，带 _specCommittedTurn = 当前轮（SSE 路径已接线）
    useHudStore.getState().addLayer({
      id: 'spec-grid',
      name: 'spec-grid',
      type: 'vector',
      visible: true,
      opacity: 1,
      group: 'analysis',
      source: { type: 'FeatureCollection', features: [] } as any,
      _mapspecLayerId: 'spec-grid',
      _refId: 'ref:geojson-aaa',
      _specCommittedTurn: currentTurn(),
    } as any);

    // 同轮后续展示事件（标注/部件/后续层）触发停驻
    addAnalysisLayer('late-display', true);
    noteAgentDisplayed('late-display');

    const byId = Object.fromEntries(useHudStore.getState().layers.map((l) => [l.id, l]));
    // 挂载行（渲染载体）必须幸存——死锁修复的核心断言
    expect(byId['ref:geojson-aaa'].visible).toBe(true);
    // 镜像行按挂载映射选择卫生隐藏（恒空占位不渲染，可见反挤挂载映射）
    expect(byId['spec-grid'].visible).toBe(false);
    // 但绝不写 pending——pending visible:false 会写穿 compose 的 spec 层
    // 能见度，挂载一旦断链整层不可逆消失（open15/open01_polish 实证）
    expect(getPendingPresentation()['spec-grid']).toBeUndefined();
  });

});
