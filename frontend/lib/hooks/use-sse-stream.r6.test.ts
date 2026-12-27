/**
 * F367（F05a#3）回归：steer/follow_up 附件回执只写回发起时的会话转录。
 *
 * `handleTurnMessage` 捕获 `sid` 后等待独立 REST 请求，回包却无条件
 * `setMessages` 追加附件回执——会话 A 运行中发送带附件指令后切到 B，A 的
 * 回执会出现在 B 的转录里（相邻路径均有 `sessionIdRef.current !== sid` 守卫）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useSSEStream } from './use-sse-stream';
import { useChatStore } from '@/lib/store/useChatStore';
import { useVisualAttachStore } from '@/lib/visual-context/attach-store';

const bridgeMock = vi.hoisted(() => ({
  send: vi.fn().mockResolvedValue(undefined),
  aiStatus: 'idle',
  onEventCallback: null as ((event: { event: string; data: Record<string, unknown> }) => void) | null,
}));
vi.mock('./useMapBridge', () => ({
  useMapBridge: (...args: unknown[]) => {
    bridgeMock.onEventCallback = args[2] as typeof bridgeMock.onEventCallback;
    return bridgeMock;
  },
}));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
  safeError: vi.fn(),
}));
vi.mock('@/lib/api/config', () => ({ API_BASE: 'http://localhost:8000' }));

const turnMock = vi.hoisted(() => ({ sendTurnMessage: vi.fn() }));
vi.mock('@/lib/api/chat', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/chat')>()),
  sendTurnMessage: turnMock.sendTurnMessage,
}));

const sessionIdRef: { current: string | undefined } = { current: 'sid-A' };
const sessionTokenRef: { current: string | null } = { current: null };

function renderStream() {
  return renderHook(() =>
    useSSEStream({
      sessionId: 'sid-A',
      setSessionId: vi.fn(),
      sessionIdRef,
      dispatchAction: vi.fn(),
      getMapSnapshot: vi.fn(() => null),
      userLocation: null,
      sessionTokenRef,
    }),
  );
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

function bMessage() {
  return { id: 'b-1', role: 'user', content: 'B 会话的消息', timestamp: 1 } as never;
}

beforeEach(() => {
  vi.clearAllMocks();
  sessionIdRef.current = 'sid-A';
  useChatStore.setState({ messages: [], streamingToken: '' });
  useVisualAttachStore.setState({ sessionId: null, drafts: [] });
});

afterEach(() => {
  useVisualAttachStore.setState({ sessionId: null, drafts: [] });
});

/** 启动一个 turn 并挂一张就绪的附图草稿（会话 A）。 */
async function armTurnWithDraft(result: { current: { handleTurnMessage: (text: string, mode: 'adjust' | 'queue') => Promise<boolean> } }) {
  act(() => {
    bridgeMock.onEventCallback?.({ event: 'task_start', data: { turn_id: 'turn-1' } });
  });
  useVisualAttachStore.getState().begin('sid-A');
  useVisualAttachStore.getState().addDraft({ evidenceId: 'ev-1', sourceType: 'map_viewport', label: '视口' });
  return result;
}

describe('F367 F05a#3 · handleTurnMessage 附件回执会话守卫', () => {
  it('A 的附件回执在切到 B 后返回：不追加到 B 的转录', async () => {
    const reply = deferred<{ accepted: boolean; attachments?: Array<{ evidence_id?: string; status?: string }> }>();
    turnMock.sendTurnMessage.mockReturnValue(reply.promise);
    const { result } = renderStream();
    armTurnWithDraft(result);

    let pending: Promise<boolean> = Promise.resolve(false);
    act(() => { pending = result.current.handleTurnMessage('看这里', 'adjust'); });
    await waitFor(() => expect(turnMock.sendTurnMessage).toHaveBeenCalledTimes(1));
    expect(turnMock.sendTurnMessage.mock.calls[0].slice(0, 3)).toEqual(['sid-A', 'turn-1', '看这里']);
    expect(turnMock.sendTurnMessage.mock.calls[0][5]).toEqual([{ evidence_id: 'ev-1' }]);

    // 切到会话 B（转录属于 B）。
    sessionIdRef.current = 'sid-B';
    act(() => { useChatStore.setState({ messages: [bMessage()] }); });

    let accepted = false;
    await act(async () => {
      reply.resolve({ accepted: true, attachments: [{ evidence_id: 'ev-1', status: 'sent' }] });
      accepted = await pending;
    });

    // 旧实现：无条件 setMessages → B 的转录多出 A 的附件回执。
    expect(accepted).toBe(true);
    const contents = useChatStore.getState().messages.map((m) => String(m.content));
    expect(contents).toEqual(['B 会话的消息']);
    expect(contents.some((c) => c.includes('📎'))).toBe(false);
  });

  it('同会话内回执照常追加到转录（既有行为不变）', async () => {
    turnMock.sendTurnMessage.mockResolvedValue({
      accepted: true,
      attachments: [{ evidence_id: 'ev-1', status: 'refused', reason: 'too large' }],
    });
    const { result } = renderStream();
    armTurnWithDraft(result);

    let accepted = false;
    await act(async () => { accepted = await result.current.handleTurnMessage('看这里', 'queue'); });

    expect(accepted).toBe(true);
    const contents = useChatStore.getState().messages.map((m) => String(m.content));
    expect(contents.some((c) => c.startsWith('📎') && c.includes('ev-1'))).toBe(true);
  });
});
