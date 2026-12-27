/**
 * F366 回归：标注提交失败不得留撤销项；撤销按提交前真实值逐字段恢复。
 *
 * 旧实现先 recordCommand 再提交且吞掉失败 —— 一次 400/409/断网后撤销栈里
 * 留着一条"未生效"的命令，用户随后的撤销会把该要素既有的文字/固定位置/
 * 隐藏状态按 reset(all) 全部清空。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { LabelEditor } from './label-editor';
import { useHudStore } from '@/lib/store/useHudStore';

type LabelAuthoringOp = {
  featureId: string;
  op: 'set' | 'reset';
  set?: Record<string, unknown>;
  scope?: 'position' | 'text' | 'visibility' | 'all';
};
type RecordedCommand = { label: string; undo: () => void; redo: () => void };

const commitLabelAuthoring = vi.fn(async (_layerId: string, _ops: LabelAuthoringOp[]) => {});
const recorded: RecordedCommand[] = [];
vi.mock('@/lib/mapspec/user-mutation', () => ({
  commitLabelAuthoring: (...args: [string, LabelAuthoringOp[]]) => commitLabelAuthoring(...args),
}));
const committedSpecMock = vi.hoisted(() => ({
  doc: {
    layers: [{
      id: 'schools',
      label: {
        field: 'name', size: 12,
        authoring: { overrides: [{ featureId: 's1', pinned: true, offset: { dx: 1, dy: 2 } }] },
      },
    }],
  } as { layers: Array<{ id: string; label?: { field?: string; size?: number; authoring?: { overrides?: Array<Record<string, unknown>> } } }> },
}));
vi.mock('@/lib/mapspec/session-cursor', () => ({
  getCommittedMapSpec: () => committedSpecMock.doc,
}));
vi.mock('@/lib/workbench/undo', () => ({
  recordCommand: (cmd: RecordedCommand) => {
    recorded.push(cmd);
    return `cmd-${recorded.length}`;
  },
}));

function makeMapRef(featureId = 's1') {
  const handlers = new Map<string, Set<(...a: never[]) => void>>();
  const map: Record<string, unknown> = {
    getStyle: () => ({ layers: [{ id: 'schools-label' }, { id: 'schools-label-pinned' }] }),
    queryRenderedFeatures: (_pt: unknown, opts: { layers?: string[] }) => {
      if ((opts?.layers ?? []).includes('schools-label')) {
        return [{ layer: { id: 'schools-label' }, id: featureId, properties: { name: '第一小学' } }];
      }
      return [];
    },
    on: (ev: string, arg2: unknown, maybeHandler?: (...a: never[]) => void) => {
      const h = (maybeHandler ?? arg2) as (...a: never[]) => void;
      if (typeof h !== 'function') return;
      const s = handlers.get(ev) ?? new Set();
      s.add(h);
      handlers.set(ev, s);
    },
    off: (ev: string, arg2: unknown, maybeHandler?: (...a: never[]) => void) => {
      const h = (maybeHandler ?? arg2) as (...a: never[]) => void;
      if (typeof h === 'function') handlers.get(ev)?.delete(h);
    },
  };
  return { map, handlers, ref: { current: map } as never };
}

async function selectTarget(featureId = 's1') {
  const { ref, handlers } = makeMapRef(featureId);
  act(() => useHudStore.getState().setActiveMapTool('edit_labels'));
  render(<LabelEditor mapRef={ref} />);
  const down = Array.from(handlers.get('mousedown') ?? [])[0] as never as (e: unknown) => void;
  act(() => down({ point: { x: 10, y: 10 }, lngLat: { lng: 116, lat: 39 } }));
  await screen.findByTestId('label-editor-hide');
  return { ref, handlers };
}

describe('F366 · LabelEditor 撤销栈只在服务端生效后入栈', () => {
  beforeEach(() => {
    commitLabelAuthoring.mockReset();
    commitLabelAuthoring.mockResolvedValue(undefined);
    recorded.length = 0;
    useHudStore.getState().setActiveMapTool(null);
    committedSpecMock.doc.layers[0].label!.authoring!.overrides = [
      { featureId: 's1', text: '市重点一小', pinned: true, offset: { dx: 1, dy: 2 } },
    ];
  });

  it('提交失败（400/409/网络）→ 不入撤销栈', async () => {
    await selectTarget();
    commitLabelAuthoring.mockRejectedValueOnce(new Error('400 invalid_text_empty'));
    await act(async () => {
      fireEvent.click(screen.getByTestId('label-editor-hide'));
    });
    expect(commitLabelAuthoring).toHaveBeenCalledTimes(1);
    expect(recorded).toHaveLength(0);
  });

  it('提交成功 → 入栈一条；撤销按提交前真实值逐字段回写，而不是 reset(all)', async () => {
    await selectTarget();
    await act(async () => {
      fireEvent.click(screen.getByTestId('label-editor-hide'));
    });
    expect(recorded).toHaveLength(1);
    commitLabelAuthoring.mockClear();
    await act(async () => {
      recorded[0].undo();
    });
    const [layerId, ops] = commitLabelAuthoring.mock.calls[0] as [string, LabelAuthoringOp[]];
    expect(layerId).toBe('schools');
    // 只回写被改动的字段（hidden → 旧值缺席 = 清除）；文字/固定位置原样保留。
    expect(ops).toEqual([{ featureId: 's1', op: 'set', set: { hidden: null } }]);
    expect(ops.some((op) => op.op === 'reset')).toBe(false);
  });

  it('撤销「恢复自动位置」= 回写提交前的 pinned/offset，不清文字', async () => {
    await selectTarget();
    await act(async () => {
      fireEvent.click(screen.getByTestId('label-editor-reset-position'));
    });
    expect(commitLabelAuthoring).toHaveBeenLastCalledWith('schools', [
      { featureId: 's1', op: 'reset', scope: 'position' },
    ]);
    commitLabelAuthoring.mockClear();
    await act(async () => {
      recorded[0].undo();
    });
    const [, ops] = commitLabelAuthoring.mock.calls[0] as [string, LabelAuthoringOp[]];
    expect(ops).toEqual([{
      featureId: 's1', op: 'set', set: { pinned: true, offset: { dx: 1, dy: 2 } },
    }]);
  });

  it('撤销「改标注文字」= 回写旧文字；既有 pin/offset 不受影响', async () => {
    await selectTarget();
    const input = screen.getByTestId('label-editor-text-input');
    await act(async () => {
      fireEvent.change(input, { target: { value: '新名字' } });
      fireEvent.keyDown(input, { key: 'Enter' });
    });
    expect(commitLabelAuthoring).toHaveBeenLastCalledWith('schools', [
      { featureId: 's1', op: 'set', set: { text: '新名字' } },
    ]);
    commitLabelAuthoring.mockClear();
    await act(async () => {
      recorded[0].undo();
    });
    const [, ops] = commitLabelAuthoring.mock.calls[0] as [string, LabelAuthoringOp[]];
    expect(ops).toEqual([{ featureId: 's1', op: 'set', set: { text: '市重点一小' } }]);
  });

  it('提交前无既有覆写：撤销 set = 清除本次写入的字段（显式 null）', async () => {
    await selectTarget('s2');
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '固定位置' }));
    });
    commitLabelAuthoring.mockClear();
    await act(async () => {
      recorded[0].undo();
    });
    const [, ops] = commitLabelAuthoring.mock.calls[0] as [string, LabelAuthoringOp[]];
    expect(ops).toEqual([{ featureId: 's2', op: 'set', set: { pinned: null, callout: null } }]);
  });

  it('提交前无既有覆写的 reset 没有可恢复内容 → 不入撤销栈', async () => {
    await selectTarget('s2');
    await act(async () => {
      fireEvent.click(screen.getByTestId('label-editor-reset-text'));
    });
    expect(commitLabelAuthoring).toHaveBeenCalledTimes(1);
    expect(recorded).toHaveLength(0);
  });

  it('失败后再成功：撤销栈只含成功的那一笔（失败的不占位）', async () => {
    await selectTarget();
    commitLabelAuthoring.mockRejectedValueOnce(new Error('409 superseded'));
    await act(async () => {
      fireEvent.click(screen.getByTestId('label-editor-hide'));
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId('label-editor-reset-text'));
    });
    expect(commitLabelAuthoring).toHaveBeenCalledTimes(2);
    expect(recorded).toHaveLength(1);
    commitLabelAuthoring.mockClear();
    await act(async () => {
      recorded[0].undo();
    });
    const [, ops] = commitLabelAuthoring.mock.calls[0] as [string, LabelAuthoringOp[]];
    expect(ops).toEqual([{ featureId: 's1', op: 'set', set: { text: '市重点一小' } }]);
  });
});
