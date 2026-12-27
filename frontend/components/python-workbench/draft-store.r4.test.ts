/**
 * R4 评审 F190：工作台本地草稿 / 回放暂存 / 运行代码记忆 /
 * 会话模块缓存在登出与换号时清除；整页刷新（模块重载 + 重新登录）不清除。
 *
 * 直接驱动 tokenStore（setAuth / clearAuth）与 localStorage（jsdom 共享存储）。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { clearAuth, setAuth, type AuthUser } from '@/lib/auth/tokenStore';
import {
  clearAllWorkbenchDrafts,
  listDraftSessions,
  loadRestorableDrafts,
  loadWorkbenchDrafts,
  popStashedWorkbenchDrafts,
  recallRunCode,
  rememberRunCode,
  saveWorkbenchDrafts,
  stashWorkbenchDrafts,
  type WorkbenchDraftCell,
} from './draft-store';
import { clearWorkbenchCache, loadWorkbenchCache, saveWorkbenchCache } from './workbench-cache';

const SECRET = 'print("alice-private")';
const DRAFTS: WorkbenchDraftCell[] = [
  { id: 'c1', kind: 'code', code: SECRET, inputRefsText: '', timeoutS: null },
];
const TOKENS = { accessToken: 'access-1', refreshToken: 'refresh-1' };
const user = (id: string): AuthUser => ({ id, username: id });

/** 让「登出前」的全部本地面都有 A 的数据：草稿 / 回放暂存 / 运行代码记忆 / 模块缓存。 */
function seedAlicesLocalState(): void {
  saveWorkbenchDrafts('s1', DRAFTS);
  stashWorkbenchDrafts('s1', DRAFTS);
  rememberRunCode('s1', 'run-1', SECRET);
  saveWorkbenchCache('s1', {
    cells: [],
    results: {},
    activeRunId: 'run-1',
    workspaceFiles: [],
    history: { items: [], truncated: false },
  });
}

beforeEach(() => {
  clearAuth();
  clearAllWorkbenchDrafts();
  clearWorkbenchCache();
});

describe('登出 / 换号清除工作台本地数据（F190）', () => {
  it('登出 → 草稿、回放暂存、运行代码记忆、会话模块缓存全部清除', () => {
    setAuth(TOKENS, user('alice'));
    seedAlicesLocalState();
    // 登出前：未选会话也能恢复（即共享设备上后一账号看到的那条路径）
    expect(loadRestorableDrafts(null)).toEqual({ sessionId: 's1', cells: DRAFTS });

    clearAuth();

    expect(loadWorkbenchDrafts('s1')).toBeNull();
    expect(popStashedWorkbenchDrafts('s1')).toBeNull();
    expect(recallRunCode('s1', 'run-1')).toBeNull();
    expect(listDraftSessions()).toEqual([]);
    expect(loadWorkbenchCache('s1')).toBeUndefined();
  });

  it('不登出直接换成另一账号（A → B）同样清除 A 的本地数据', () => {
    setAuth(TOKENS, user('alice'));
    seedAlicesLocalState();

    setAuth({ accessToken: 'access-2', refreshToken: 'refresh-2' }, user('bob'));

    expect(loadWorkbenchDrafts('s1')).toBeNull();
    expect(recallRunCode('s1', 'run-1')).toBeNull();
    expect(loadWorkbenchCache('s1')).toBeUndefined();
  });

  it('同账号续期令牌（setAuth 同 user）不清除 —— 未保存的工作不能因刷新 token 丢失', () => {
    setAuth(TOKENS, user('alice'));
    seedAlicesLocalState();

    setAuth({ accessToken: 'access-2', refreshToken: 'refresh-2' }, user('alice'));

    expect(loadWorkbenchDrafts('s1')).toEqual(DRAFTS);
    expect(recallRunCode('s1', 'run-1')).toBe(SECRET);
    expect(loadWorkbenchCache('s1')).toBeDefined();
  });

  it('没有前序身份时的 clearAuth（匿名会话 / 刷新后尚未登录）不清除', () => {
    // 从未登录（匿名会话的工作台草稿）与登录前就写入的草稿都应跨登出动作存活
    saveWorkbenchDrafts('s1', DRAFTS);
    clearAuth();
    expect(loadWorkbenchDrafts('s1')).toEqual(DRAFTS);
  });

  it('清理钩子抛错不影响 auth 状态变更，也不影响其他清理钩子', async () => {
    const { onAuthIdentityLeft } = await import('@/lib/auth/tokenStore');
    const calls: string[] = [];
    const off1 = onAuthIdentityLeft(() => {
      calls.push('throws');
      throw new Error('boom');
    });
    const off2 = onAuthIdentityLeft(() => calls.push('after'));
    setAuth(TOKENS, user('alice'));
    seedAlicesLocalState();
    clearAuth();
    off1();
    off2();
    expect(calls).toEqual(['throws', 'after']);
    expect(loadWorkbenchDrafts('s1')).toBeNull();
  });
});

describe('整页刷新保留草稿（F190 回归面）', () => {
  it('模块重载（内存态 auth 回到未登录）后草稿仍在；刷新后重新登录不算「离开身份」，仍不清除', async () => {
    setAuth(TOKENS, user('alice'));
    saveWorkbenchDrafts('s1', DRAFTS);
    rememberRunCode('s1', 'run-1', SECRET);

    // 整页刷新 = 模块注册表重置：tokenStore 的内存态清零，localStorage 原样。
    vi.resetModules();
    const freshToken = await import('@/lib/auth/tokenStore');
    const freshDrafts = await import('./draft-store');
    expect(freshToken.getAccessToken()).toBeNull();

    // 刷新后：面板按 localStorage 恢复草稿与运行代码记忆
    expect(freshDrafts.loadRestorableDrafts(null)).toEqual({ sessionId: 's1', cells: DRAFTS });
    expect(freshDrafts.recallRunCode('s1', 'run-1')).toBe(SECRET);

    // 刷新后重新登录同一账号：不是登出，不得清
    freshToken.setAuth({ accessToken: 'a2', refreshToken: 'r2' }, user('alice'));
    expect(freshDrafts.loadWorkbenchDrafts('s1')).toEqual(DRAFTS);
    expect(freshDrafts.recallRunCode('s1', 'run-1')).toBe(SECRET);

    // 真正登出才清（新模块实例的钩子同样生效）
    freshToken.clearAuth();
    expect(freshDrafts.loadWorkbenchDrafts('s1')).toBeNull();
    expect(freshDrafts.recallRunCode('s1', 'run-1')).toBeNull();
  });
});
