/**
 * 视图历史面板测试（GOAL-20261128-04 WP4）。
 *
 * 覆盖：列表渲染（origin/rev/degraded 徽标）、回到上一视图经服务端 restore
 * 且命令带 view_origin=restore 进 map action 队列、锚点保存/删除、按历史
 * 范围分析经 chat 桥、空态与错误态诚实呈现。i18n 走 zh-CN 词典真实值。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ViewHistoryPanel } from './view-history-panel';
import { useViewHistoryPanelStore } from '@/lib/hooks/use-view-history-panel';
import { useChatSendBridge } from '@/lib/hooks/use-chat-send-bridge';

const dispatchAction = vi.fn();

vi.mock('@/lib/contexts/map-action-context', () => ({
  useMapAction: () => ({ dispatchAction }),
}));

vi.mock('@/lib/mapspec/session-cursor', () => ({
  getMapSpecSessionCursor: vi.fn(() => ({
    sessionId: 'sess-vhp-1',
    ownerToken: 'tok',
    revision: 9,
  })),
}));

const fetchViewHistory = vi.fn();
const restoreView = vi.fn();
const saveViewAnchor = vi.fn();
const deleteViewAnchor = vi.fn();
const previewViewRestore = vi.fn();

vi.mock('@/lib/api/view-history', () => ({
  fetchViewHistory: (...args: unknown[]) => fetchViewHistory(...args),
  restoreView: (...args: unknown[]) => restoreView(...args),
  saveViewAnchor: (...args: unknown[]) => saveViewAnchor(...args),
  deleteViewAnchor: (...args: unknown[]) => deleteViewAnchor(...args),
  previewViewRestore: (...args: unknown[]) => previewViewRestore(...args),
}));

vi.mock('@/lib/interaction/projection-invalidations', () => ({
  subscribeSituationInvalidation: vi.fn(() => vi.fn()),
}));

function makeHistory(overrides: Record<string, unknown> = {}) {
  return {
    schema_version: 'view_history.v1',
    session_id: 'sess-vhp-1',
    epochs: [
      {
        epoch_seq: 5,
        origin: 'user',
        camera: { center: [104.083, 30.664], zoom: 13 },
        bounds: [104.02, 30.58, 104.18, 30.75],
        crosses_antimeridian: false,
        map_revision: 9,
        selection_epoch_seq: 4,
        camera_quality: 'ok',
      },
      {
        epoch_seq: 3,
        origin: 'agent',
        camera: { center: [104.043, 30.642], zoom: 12 },
        bounds: [103.95, 30.55, 104.08, 30.72],
        crosses_antimeridian: false,
        map_revision: 7,
        selection_epoch_seq: null,
        camera_quality: 'degraded',
      },
    ],
    anchors: [
      {
        anchor_id: 'vwa-abc123',
        label: '武侯学区',
        note: '',
        epoch_seq: 3,
        origin: 'user',
        camera: { center: [104.043, 30.642], zoom: 12 },
        bounds: null,
        crosses_antimeridian: false,
        map_revision: 7,
        camera_quality: 'ok',
        created_at_seq: 3,
      },
    ],
    cursor: { epoch_seq: 3, base_seq: 5 },
    disclosures: {
      evicted: 1,
      skipped_malformed: 0,
      restore_settlements: 2,
      corrupt_anchor_entries: [],
      max_epochs: 8,
      max_anchors: 12,
    },
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  useViewHistoryPanelStore.getState().closePanel();
  fetchViewHistory.mockResolvedValue(makeHistory());
  restoreView.mockResolvedValue({
    schema_version: 'view_history.v1',
    epoch_seq: 3,
    mode: 'view',
    command: {
      command: 'set_map_view',
      params: { center: [104.043, 30.642], zoom: 12, bounds: [103.95, 30.55, 104.08, 30.72] },
      view_origin: 'restore',
    },
    cursor_epoch_seq: 3,
  });
  saveViewAnchor.mockResolvedValue({
    schema_version: 'view_history.v1',
    saved: true,
    anchor: { anchor_id: 'vwa-new', label: '新锚点', note: '', epoch_seq: 5, map_revision: 9 },
  });
  deleteViewAnchor.mockResolvedValue({ deleted: true, anchor_id: 'vwa-abc123' });
});

describe('ViewHistoryPanel', () => {
  it('渲染视图史列表（origin/版本/降级徽标）与淘汰披露', async () => {
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() => expect(screen.getByTestId('vh-epoch-list')).toBeInTheDocument());
    expect(screen.getByTestId('vh-epoch-5')).toHaveTextContent('#5');
    expect(screen.getByTestId('vh-epoch-5')).toHaveTextContent('用户浏览');
    expect(screen.getByTestId('vh-epoch-3')).toHaveTextContent('Agent 定位');
    expect(screen.getByTestId('vh-epoch-3')).toHaveTextContent('粗略范围');
    expect(screen.getByTestId('vh-epoch-5')).toHaveTextContent('r9');
    expect(screen.getByText(/更早 1 个视图已超出有界历史/)).toBeInTheDocument();
    // 锚点区在场
    expect(screen.getByTestId('vh-anchor-list')).toHaveTextContent('武侯学区');
  });

  it('回到上一视图：服务端 restore + 命令带 view_origin=restore 进队列', async () => {
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() => expect(screen.getByTestId('vh-back')).toBeEnabled());
    fireEvent.click(screen.getByTestId('vh-back'));
    await waitFor(() => expect(dispatchAction).toHaveBeenCalledTimes(1));
    expect(restoreView).toHaveBeenCalledWith(
      'sess-vhp-1',
      { view_ref: 'previous', mode: 'view' },
      'tok',
    );
    const payload = dispatchAction.mock.calls[0][0];
    expect(payload.command).toBe('set_map_view');
    expect(payload.params.view_origin).toBe('restore');
    expect(payload.params.center).toEqual([104.043, 30.642]);
  });

  it('锚点保存（带名称）与删除', async () => {
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() => expect(screen.getByTestId('vh-anchor-input')).toBeInTheDocument());
    fireEvent.change(screen.getByTestId('vh-anchor-input'), { target: { value: '新锚点' } });
    fireEvent.click(screen.getByText('保存当前'));
    await waitFor(() => expect(saveViewAnchor).toHaveBeenCalledTimes(1));
    expect(saveViewAnchor.mock.calls[0][1]).toMatchObject({ label: '新锚点', view_ref: '5' });
    const deleteBtn = screen.getByRole('button', { name: '删除锚点 武侯学区' });
    fireEvent.click(deleteBtn);
    await waitFor(() => expect(deleteViewAnchor).toHaveBeenCalledWith('sess-vhp-1', 'vwa-abc123', 'tok'));
  });

  it('按历史范围分析：结构化消息经 chat 桥发送', async () => {
    const send = vi.fn();
    useChatSendBridge.getState().registerSend(send);
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() => expect(screen.getByTestId('vh-epoch-5')).toBeInTheDocument());
    fireEvent.click(screen.getAllByText('按此范围分析')[0]);
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send.mock.calls[0][0]).toContain('#5');
    expect(send.mock.calls[0][0]).toContain('webgis_view_scope');
    useChatSendBridge.getState().registerSend(null);
  });

  it('对话链路未注册时诚实报错（不假装已发送）', async () => {
    useChatSendBridge.getState().registerSend(null);
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() => expect(screen.getByTestId('vh-epoch-5')).toBeInTheDocument());
    fireEvent.click(screen.getAllByText('按此范围分析')[0]);
    // 桥未注册 → 面板保持打开（成功路径会 closePanel）且无崩溃。
    expect(screen.getByTestId('view-history')).toBeInTheDocument();
    expect(useChatSendBridge.getState().send).toBeNull();
  });

  it('空会话错误态如实呈现（不装作有历史）', async () => {
    fetchViewHistory.mockRejectedValue(new Error('no session'));
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() => expect(screen.getByText('no session')).toBeInTheDocument());
    expect(screen.queryByTestId('vh-epoch-list')).not.toBeInTheDocument();
  });

  it('空历史空态（未浏览过地图）', async () => {
    fetchViewHistory.mockResolvedValue(makeHistory({ epochs: [], anchors: [], cursor: null }));
    render(<ViewHistoryPanel />);
    act(() => useViewHistoryPanelStore.getState().openPanel());
    await waitFor(() =>
      expect(screen.getByText(/暂无视图历史/)).toBeInTheDocument());
    expect(screen.getByTestId('vh-back')).toBeDisabled();
  });
});
