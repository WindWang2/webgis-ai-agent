/**
 * F367（F01#2）回归：草图升格（promote-sketch）回包的会话守卫。
 *
 * 升格是写操作，无法用 abort 作废：会话 A 发起的请求在用户切到 B 并绘制
 * 新草图后才返回时，此前会无条件 resetSketchStore()、清脏标记并把编辑目标
 * 指向 A 的图层——B 尚未保存的草图被清空。同一会话内、请求在飞期间新绘制
 * 的要素同理不应被清掉。
 */
import { describe, expect, it, beforeEach, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useHudStore } from '@/lib/store/useHudStore';
import { getSketchState, replaceSketchFeatures, resetSketchStore } from '@/lib/edit/sketch-store';
import { SketchEditor } from './sketch-editor';

const ident = vi.hoisted(() => ({
  sessionId: 'sess-A' as string | undefined,
  ownerToken: null as string | null,
}));
const promoteMock = vi.hoisted(() => vi.fn());

vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: ident.sessionId, ownerToken: ident.ownerToken }),
}));
vi.mock('@/lib/api/feature-edit', () => ({
  promoteSketchDataset: promoteMock,
}));

const mapRef = { current: null } as unknown as React.RefObject<never>;

function point(id: string) {
  return { id, type: 'Feature' as const, geometry: { type: 'Point' as const, coordinates: [0, 0] as [number, number] }, properties: { kind: 'sketch_point' } };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const PROMOTED = { ok: true, ref_id: 'ref-A', layer_id: 'layer-A', name: '草图 2026-12-28', feature_count: 1 };

/** 会话切换（use-workspace-session 的顺序：清工具态/草图 → 新会话绘制）。 */
function switchToSessionB() {
  ident.sessionId = 'sess-B';
  act(() => {
    resetSketchStore();
    useHudStore.getState().clearToolState();
    useHudStore.getState().setSketchDirty(true);
    replaceSketchFeatures([point('b1')]);
  });
}

beforeEach(() => {
  cleanup();
  resetSketchStore();
  useHudStore.getState().clearToolState();
  ident.sessionId = 'sess-A';
  promoteMock.mockReset();
});

describe('F367 F01#2 · SketchEditor 升格回包会话守卫', () => {
  it('A 的升格在切到 B 并绘制后返回：不清空 B 的草图、不清脏标记、编辑目标不指向 A', async () => {
    const pending = deferred<typeof PROMOTED>();
    promoteMock.mockReturnValue(pending.promise);
    act(() => {
      useHudStore.getState().setSketchDirty(true);
      replaceSketchFeatures([point('a1')]);
    });
    render(<SketchEditor mapRef={mapRef} />);
    fireEvent.click(screen.getByTestId('sketch-save-dataset'));
    await waitFor(() => expect(promoteMock).toHaveBeenCalledTimes(1));
    expect(promoteMock.mock.calls[0][0]).toBe('sess-A');

    switchToSessionB();
    expect(getSketchState().features.map((f) => f.id)).toEqual(['b1']);

    await act(async () => { pending.resolve(PROMOTED); });

    // 旧实现：无条件 resetSketchStore()/setSketchDirty(false)/setEditTarget(A 的图层)。
    expect(getSketchState().features.map((f) => f.id)).toEqual(['b1']);
    expect(useHudStore.getState().sketchDirty).toBe(true);
    expect(useHudStore.getState().editTarget).toBeNull();
    expect(screen.queryByTestId('sketch-save-error')).toBeNull();
    // 保存按钮不再卡在「升格中」：B 可以保存自己的草图。
    expect((screen.getByTestId('sketch-save-dataset') as HTMLButtonElement).disabled).toBe(false);
  });

  it('同一会话、请求在飞期间新绘制的要素保留且仍为未保存', async () => {
    const pending = deferred<typeof PROMOTED>();
    promoteMock.mockReturnValue(pending.promise);
    act(() => {
      useHudStore.getState().setSketchDirty(true);
      replaceSketchFeatures([point('a1')]);
    });
    render(<SketchEditor mapRef={mapRef} />);
    fireEvent.click(screen.getByTestId('sketch-save-dataset'));
    await waitFor(() => expect(promoteMock).toHaveBeenCalledTimes(1));

    act(() => { replaceSketchFeatures([point('a1'), point('a2')]); });
    await act(async () => { pending.resolve(PROMOTED); });

    // 旧实现：resetSketchStore() 连 a2 一起清掉并清除未保存标记。
    expect(getSketchState().features.map((f) => f.id)).toEqual(['a2']);
    expect(useHudStore.getState().sketchDirty).toBe(true);
    expect(useHudStore.getState().editTarget).toEqual({ layerId: 'layer-A', refId: 'ref-A' });
  });

  it('同代次正常路径：提交的要素移除、脏标记清除、成为编辑目标', async () => {
    promoteMock.mockResolvedValue(PROMOTED);
    act(() => {
      useHudStore.getState().setSketchDirty(true);
      replaceSketchFeatures([point('a1')]);
    });
    render(<SketchEditor mapRef={mapRef} />);
    fireEvent.click(screen.getByTestId('sketch-save-dataset'));
    await waitFor(() => expect(getSketchState().features).toHaveLength(0));
    expect(useHudStore.getState().sketchDirty).toBe(false);
    expect(useHudStore.getState().editTarget).toEqual({ layerId: 'layer-A', refId: 'ref-A' });
    expect(screen.queryByTestId('sketch-save-bar')).toBeNull();
  });

  it('旧会话的失败回包不显示到新会话的保存条上', async () => {
    const pending = deferred<typeof PROMOTED>();
    promoteMock.mockReturnValue(pending.promise);
    act(() => {
      useHudStore.getState().setSketchDirty(true);
      replaceSketchFeatures([point('a1')]);
    });
    render(<SketchEditor mapRef={mapRef} />);
    fireEvent.click(screen.getByTestId('sketch-save-dataset'));
    await waitFor(() => expect(promoteMock).toHaveBeenCalledTimes(1));

    switchToSessionB();
    await act(async () => { pending.reject(new Error('boom')); });

    expect(screen.queryByTestId('sketch-save-error')).toBeNull();
    expect(getSketchState().features.map((f) => f.id)).toEqual(['b1']);
  });
});
