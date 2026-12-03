/**
 * Session identity holder — deliberately dependency-free.
 *
 * Holds the (sessionId, ownerToken) pair for the ACTIVE data-plane session.
 * Kept in a leaf module (no imports) so store slices can read the SEC-08
 * owner token without importing layer-data.ts (which depends on useHudStore
 * and would create a store → store cycle, #1109).
 */

const listeners = new Set<() => void>();
export function subscribeSessionIdentity(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

let _currentSessionId: string | undefined;
let _currentOwnerToken: string | null | undefined;

export interface SessionIdentitySnapshot {
  sessionId: string | undefined;
  ownerToken: string | null | undefined;
}

// useSyncExternalStore 要求快照在未变化时引用稳定（否则每次渲染都判定
// 变更 → 无限循环）。快照对象只在 setSessionIdentity 真变化时重建；
// 既有 getSessionIdentity() 仍返回新对象，语义不变（GOAL-20261201-02）。
let _snapshot: SessionIdentitySnapshot = {
  sessionId: undefined,
  ownerToken: undefined,
};

export function setSessionIdentity(
  sessionId: string | undefined,
  ownerToken: string | null | undefined
): void {
  if (_currentSessionId === sessionId && _currentOwnerToken === ownerToken) return;
  _currentSessionId = sessionId;
  _currentOwnerToken = ownerToken;
  _snapshot = { sessionId, ownerToken };
  listeners.forEach((listener) => listener());
}

export function getSessionIdentity(): SessionIdentitySnapshot {
  return { sessionId: _currentSessionId, ownerToken: _currentOwnerToken };
}

/** 稳定引用快照（useSyncExternalStore 专用；未变化时引用不变）。 */
export function getSessionIdentitySnapshot(): SessionIdentitySnapshot {
  return _snapshot;
}
