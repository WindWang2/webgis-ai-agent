/**
 * F367（F05b#3）回归：退出隔离的恢复循环按隔离代次停止。
 *
 * 退出 A 的恢复循环在 await 处暂停时，用户开始隔离 B：clearIsolate 已把
 * 目标置空，旧循环恢复后只检查「锁定 + 当前可见性」，会把 B 刚隐藏的层
 * 重新显示，破坏新隔离。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useHudStore } from '@/lib/store/useHudStore';
import type { Layer } from '@/lib/types/layer';

vi.mock('@/lib/mapspec/user-mutation', () => ({
  toggleLayerAndCommit: vi.fn(async (id: string) => {
    // 与真实实现同构：乐观翻转 store 可见性（CAS/网络在真实通道内）。
    const layer = useHudStore.getState().layers.find((l) => l.id === id);
    if (!layer) return;
    useHudStore.getState().toggleLayer(id);
  }),
  setLayerOpacityAndCommit: vi.fn(async () => {}),
  commitLayerStyleAndCommit: vi.fn(async () => {}),
  removeLayerAndCommit: vi.fn(async () => {}),
  reorderLayersAndCommit: vi.fn(async () => {}),
}));
vi.mock('@/lib/chat/turn-focus', () => ({ tagUserDisplayed: vi.fn() }));
vi.mock('@/lib/store/layer-data', () => ({ ensureLayerData: vi.fn(async () => ({})) }));
vi.mock('@/lib/mapspec/ref-source-resolver', () => ({
  clearRefSourceFailed: vi.fn(),
  getRefSourceState: vi.fn(() => 'unresolved'),
}));
vi.mock('@/components/ui/toast', () => ({
  useToastStore: { getState: () => ({ addToast: vi.fn() }) },
}));

import { isolateLayerAndCommit, clearIsolateAndCommit } from './layer-ops';
import { toggleLayerAndCommit } from '@/lib/mapspec/user-mutation';

function mkLayer(id: string): Layer {
  return { id, name: id, type: 'vector', visible: true, opacity: 1 } as Layer;
}

function seed(layers: Layer[]): void {
  useHudStore.getState().setLayers(layers);
}

const visible = (id: string) => useHudStore.getState().layers.find((l) => l.id === id)?.visible;

describe('F367 F05b#3 · 退出隔离恢复循环的代次守卫', () => {
  beforeEach(() => {
    useHudStore.getState().resetLayerGroups();
    useHudStore.getState().clearIsolate();
    seed([mkLayer('a'), mkLayer('b'), mkLayer('c'), mkLayer('d')]);
    vi.clearAllMocks();
  });

  it('恢复循环暂停期间用户隔离了刚恢复的 b：旧循环不得把 b 刚隐藏/尚未恢复的层重新显示', async () => {
    await isolateLayerAndCommit('a');
    expect(useHudStore.getState().isolatedFrom).toEqual({ b: true, c: true, d: true });
    expect([visible('b'), visible('c'), visible('d')]).toEqual([false, false, false]);

    // 退出隔离：恢复 b 的 toggle 很慢（乐观翻转后卡在 CAS）。
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    vi.mocked(toggleLayerAndCommit).mockImplementationOnce(async (id: string) => {
      useHudStore.getState().toggleLayer(id);
      await gate;
    });
    const exiting = clearIsolateAndCommit();
    expect(visible('b')).toBe(true); // b 已翻回可见，循环停在 await
    expect(useHudStore.getState().isolatedLayerId).toBeNull();

    // 用户此刻隔离 b（当前可见）：快照 {a}，隐藏 a。
    await isolateLayerAndCommit('b');
    expect(useHudStore.getState().isolatedLayerId).toBe('b');
    expect([visible('a'), visible('b'), visible('c'), visible('d')]).toEqual([false, true, false, false]);

    release();
    await exiting;

    // 旧实现：循环继续 → 恢复 c、d（b 的隔离被破坏：它们本应保持隐藏）。
    expect([visible('a'), visible('b'), visible('c'), visible('d')]).toEqual([false, true, false, false]);
    expect(useHudStore.getState().isolatedLayerId).toBe('b');
    expect(useHudStore.getState().isolatedFrom).toEqual({ a: true });
  });

  it('无并发新隔离时恢复循环照常完成（既有行为不变）', async () => {
    await isolateLayerAndCommit('a');
    await clearIsolateAndCommit();
    expect([visible('a'), visible('b'), visible('c'), visible('d')]).toEqual([true, true, true, true]);
    expect(useHudStore.getState().isolatedLayerId).toBeNull();
  });

  it('切换隔离目标（内部先退出）仍完整恢复后再进入新隔离', async () => {
    await isolateLayerAndCommit('a');
    await isolateLayerAndCommit('d');
    const s = useHudStore.getState();
    expect(s.isolatedLayerId).toBe('d');
    expect(s.isolatedFrom).toEqual({ a: true, b: true, c: true });
    expect([visible('a'), visible('b'), visible('c'), visible('d')]).toEqual([false, false, false, true]);
  });
});
