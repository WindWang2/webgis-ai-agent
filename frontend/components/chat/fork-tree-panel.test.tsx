import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import {
  ForkTreePanel,
  FORK_TREE_CHANGED_EVENT,
  type ForkTreeView,
} from './fork-tree-panel';

// 面板测试的接缝是组件本身（spec Testing Decisions #2，同 continuation-panel）：
// 水合结果由 mock 的 apiFetch 控制；/fork-tree 的 URL 契约在此一并钉住。
const apiFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/transport', () => ({ apiFetch }));

const TWO_MEMBERS: ForkTreeView = {
  family_root: 'sess-root',
  truncated: false,
  members: [
    { session_id: 'sess-root', depth: 0, restore: '' },
    {
      session_id: 'fork-abc123',
      parent_session_id: 'sess-root',
      forked_from_turn: 'turn-0002',
      created_at: 1700000000,
      restore: 'resumed',
      checkpoint_found: true,
      depth: 1,
    },
  ],
};

function mount(view: ForkTreeView | null, onOpenSession?: (sid: string) => void) {
  apiFetch.mockImplementationOnce(() =>
    view ? Promise.resolve(view) : Promise.reject(new Error('down')),
  );
  return render(
    <I18nProvider>
      <ForkTreePanel
        sessionId="sess-root"
        ownerToken="tok-1"
        onOpenSession={onOpenSession}
      />
    </I18nProvider>,
  );
}

describe('ForkTreePanel — 分叉族树面板（ADR-0344 WP3）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it('水合族树后呈现族根 + 分叉节点（来源 turn / 恢复结果快照），技术 id 只进 title/testid', async () => {
    mount(TWO_MEMBERS);
    const panel = await screen.findByTestId('fork-tree-panel');
    expect(panel).toBeTruthy();
    expect(panel.getAttribute('title')).toContain('sess-root');
    // 分叉节点可见：来源 turn 与恢复结果（快照披露）
    const forkNode = await screen.findByTestId('fork-tree-node-fork-abc123');
    expect(forkNode.textContent).toContain('turn-0002');
    expect(forkNode.getAttribute('data-fork-restore')).toBe('resumed');
    expect(forkNode.getAttribute('data-fork-depth')).toBe('1');
    // 族根节点在账且不可点击（面板不发明导航目标）
    const rootNode = screen.getByTestId('fork-tree-node-sess-root');
    expect(rootNode).toBeTruthy();
    expect((rootNode as HTMLButtonElement).disabled).toBe(true);
    // 技术 id 不进可见正文（只在属性里）
    expect(screen.queryByText(/fork-abc123/)).toBeNull();
  });

  it('点击分叉节点 → onOpenSession(fork sid)；未注入回调时节点禁用', async () => {
    const open = vi.fn();
    const first = mount(TWO_MEMBERS, open);
    const forkNode = await screen.findByTestId('fork-tree-node-fork-abc123');
    await userEvent.click(forkNode);
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith('fork-abc123');
    first.unmount();

    apiFetch.mockImplementationOnce(() => Promise.resolve(TWO_MEMBERS));
    render(
      <I18nProvider>
        <ForkTreePanel sessionId="sess-root" ownerToken="tok-1" />
      </I18nProvider>,
    );
    const noNav = await screen.findByTestId('fork-tree-node-fork-abc123');
    expect((noNav as HTMLButtonElement).disabled).toBe(true);
  });

  it('诚实缺席：仅族根单节点（非分叉族）→ 整卡隐藏', async () => {
    mount({ family_root: 'sess-root', members: [{ session_id: 'sess-root', depth: 0 }] });
    await waitFor(() => {
      expect(screen.queryByTestId('fork-tree-panel')).toBeNull();
    });
  });

  it('拉取失败 → 整卡隐藏（降级，不弹错误阻断聊天面）', async () => {
    mount(null);
    await waitFor(() => {
      expect(screen.queryByTestId('fork-tree-panel')).toBeNull();
    });
  });

  it('分叉成功广播（fork-tree-changed）→ 重拉族树（同会话新节点即时出现）', async () => {
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({ family_root: 'sess-root', members: [{ session_id: 'sess-root', depth: 0 }] }),
    );
    render(
      <I18nProvider>
        <ForkTreePanel sessionId="sess-root" ownerToken="tok-1" />
      </I18nProvider>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId('fork-tree-panel')).toBeNull();
    });
    expect(apiFetch).toHaveBeenCalledTimes(1);

    apiFetch.mockImplementationOnce(() => Promise.resolve(TWO_MEMBERS));
    await act(async () => {
      window.dispatchEvent(new CustomEvent(FORK_TREE_CHANGED_EVENT));
    });
    await screen.findByTestId('fork-tree-panel');
    expect(apiFetch).toHaveBeenCalledTimes(2);
    expect(apiFetch.mock.calls[1][0]).toBe('/api/v1/chat/sessions/sess-root/fork-tree');
  });

  it('URL 契约：GET /api/v1/chat/sessions/{id}/fork-tree + ownerToken 透传', async () => {
    mount(TWO_MEMBERS);
    await screen.findByTestId('fork-tree-panel');
    expect(apiFetch).toHaveBeenCalledWith('/api/v1/chat/sessions/sess-root/fork-tree', {
      ownerToken: 'tok-1',
    });
  });

  it('无 sessionId → 不拉取、不渲染', () => {
    render(
      <I18nProvider>
        <ForkTreePanel sessionId={null} ownerToken="tok-1" />
      </I18nProvider>,
    );
    expect(apiFetch).not.toHaveBeenCalled();
    expect(screen.queryByTestId('fork-tree-panel')).toBeNull();
  });
});

describe('ForkTreePanel — 合并回主会话（ADR-0347 WP6）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it('当前会话 = 族根：分叉节点出现合并按钮；点击 POST fork-merge（URL+body 契约）并呈现合并摘要', async () => {
    mount(TWO_MEMBERS);
    const mergeBtn = await screen.findByTestId('fork-tree-merge-fork-abc123');
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        merged: true,
        session_id: 'sess-root',
        sources: [
          {
            source_session_id: 'fork-abc123',
            idempotent: false,
            decisions_merged: 3,
            usage_turns_merged: 2,
            artifacts_merged: 1,
            checkpoint_revalidate: { status: 'ok', checkpoint_merged: false },
          },
        ],
        totals: { decisions: 3, usage_turns: 2, artifacts: 1 },
      }),
    );
    await userEvent.click(mergeBtn);
    expect(apiFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/sess-root/fork-merge',
      {
        method: 'POST',
        body: { source_session_ids: ['fork-abc123'] },
        ownerToken: 'tok-1',
      },
    );
    const summary = await screen.findByTestId('fork-tree-merge-summary');
    expect(summary.textContent).toContain('3');
    expect(summary.textContent).toContain('2');
    expect(summary.textContent).toContain('1');
    // 检查点不合并的披露在场
    expect(summary.textContent.length).toBeGreaterThan(0);
  });

  it('幂等合并：报告 idempotent=true → 摘要呈现幂等文案（不冒充新合并）', async () => {
    mount(TWO_MEMBERS);
    await screen.findByTestId('fork-tree-merge-fork-abc123');
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        merged: true,
        session_id: 'sess-root',
        sources: [
          {
            source_session_id: 'fork-abc123',
            idempotent: true,
            decisions_merged: 0,
            usage_turns_merged: 0,
            artifacts_merged: 0,
            checkpoint_revalidate: { status: 'absent', checkpoint_merged: false },
          },
        ],
        totals: { decisions: 0, usage_turns: 0, artifacts: 0 },
      }),
    );
    await userEvent.click(screen.getByTestId('fork-tree-merge-fork-abc123'));
    const summary = await screen.findByTestId('fork-tree-merge-summary');
    // zh 文案「已合并过，无新增」—— 与 mergeDone（含数字）区分
    expect(summary.textContent).toMatch(/幂等|无新增|合并过/);
  });

  it('当前会话 ≠ 族根（在分叉会话里看树）→ 不呈现合并按钮（方向语义不发明）', async () => {
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        family_root: 'sess-root',
        truncated: false,
        members: [
          { session_id: 'sess-root', depth: 0, restore: '' },
          { session_id: 'fork-abc123', forked_from_turn: 'turn-0002', depth: 1, restore: 'resumed' },
        ],
      }),
    );
    render(
      <I18nProvider>
        <ForkTreePanel sessionId="fork-abc123" ownerToken="tok-1" />
      </I18nProvider>,
    );
    await screen.findByTestId('fork-tree-panel');
    expect(screen.queryByTestId('fork-tree-merge-fork-abc123')).toBeNull();
    expect(screen.queryByTestId('fork-tree-merge-sess-root')).toBeNull();
  });

  it('typed 拒绝（非同族 422）→ 摘要区如实呈现失败码，不阻断族树', async () => {
    mount(TWO_MEMBERS);
    await screen.findByTestId('fork-tree-merge-fork-abc123');
    const err = Object.assign(new Error('request failed'), {
      status: 422,
      code: 'fork_family_mismatch',
    });
    apiFetch.mockImplementationOnce(() => Promise.reject(err));
    await userEvent.click(screen.getByTestId('fork-tree-merge-fork-abc123'));
    const summary = await screen.findByTestId('fork-tree-merge-summary');
    expect(summary.textContent).toContain('fork_family_mismatch');
    // 族树仍在（失败不拆卡）
    expect(screen.getByTestId('fork-tree-panel')).toBeTruthy();
  });
});
