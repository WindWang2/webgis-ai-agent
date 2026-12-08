import { describe, it, expect, afterEach, vi } from 'vitest';
import { installStoryTokenResponder, openStoryTab, requestStoryOwnerToken } from './story-token-handoff';
import { setAuth, clearAuth } from '@/lib/auth/tokenStore';
import { setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';

/**
 * F-09: the Story tab gets the anonymous owner token from its opener via a
 * same-origin postMessage handshake (never via the URL).
 * #2389 F-FE-R3: the opener only answers Story tabs it opened via
 * openStoryTab (recorded child + per-tab handoff nonce + session binding).
 */
describe('story owner-token handoff (F-09 / #2389 R3)', () => {
  const origOpener = Object.getOwnPropertyDescriptor(window, 'opener');
  let uninstall: () => void = () => {};
  const origName = window.name;

  afterEach(() => {
    uninstall();
    uninstall = () => {};
    vi.restoreAllMocks();
    window.name = origName;
    clearAuth();
    setMapSpecSessionCursor(undefined);
    if (origOpener) Object.defineProperty(window, 'opener', origOpener);
  });

  interface FakeChild {
    postMessage: (reply: unknown, targetOrigin?: string) => void;
    name: string;
    closed: boolean;
    opener: unknown;
    top: unknown;
  }

  /** A fake Story tab as seen by the opener. */
  function makeChild(replies: unknown[] = []): FakeChild {
    const child: FakeChild = {
      postMessage: (reply: unknown) => replies.push(reply),
      name: '',
      closed: false,
      opener: window,
      top: null,
    };
    child.top = child;
    return child;
  }

  function openAsOpener(sessionId: string, child: FakeChild): void {
    vi.spyOn(window, 'open').mockReturnValue(child as unknown as Window);
    expect(openStoryTab(sessionId)).toBe(child);
  }

  function sendRequest(source: unknown, data: Record<string, unknown>, origin = window.location.origin): void {
    window.dispatchEvent(new MessageEvent('message', { data, origin, source: source as Window }));
  }

  function handoffOf(child: FakeChild): string {
    expect(child.name.startsWith('webgis-story-handoff:v1:')).toBe(true);
    return child.name.slice('webgis-story-handoff:v1:'.length).split(':')[0];
  }

  /** Story side: wire window.opener to a fake opener that routes into this same window. */
  function fakeOpener(): void {
    const opener = {
      postMessage: (data: unknown) => {
        window.dispatchEvent(
          new MessageEvent('message', {
            data,
            origin: window.location.origin,
            source: {
              postMessage: (reply: unknown) =>
                window.dispatchEvent(new MessageEvent('message', { data: reply, origin: window.location.origin, source: opener as unknown as Window })),
            } as unknown as Window,
          }),
        );
      },
    };
    Object.defineProperty(window, 'opener', { configurable: true, value: opener });
  }

  it('resolves null immediately without an opener', async () => {
    Object.defineProperty(window, 'opener', { configurable: true, value: null });
    await expect(requestStoryOwnerToken('s1', 50)).resolves.toBeNull();
  });

  it('openStoryTab binds a nonce into the child window.name (not the URL)', () => {
    const child = makeChild();
    const spy = vi.spyOn(window, 'open').mockReturnValue(child as unknown as Window);
    openStoryTab('s1');
    expect(spy).toHaveBeenCalledWith('/story?session_id=s1', '_blank');
    expect(handoffOf(child)).toMatch(/^[0-9a-f]{32}$/);
    const other = makeChild();
    openAsOpener('s1', other);
    expect(handoffOf(other)).not.toBe(handoffOf(child));
  });

  it('answers a recorded Story child that presents its handoff nonce', async () => {
    const replies: Array<Record<string, unknown>> = [];
    const child = makeChild(replies);
    openAsOpener('s1', child);
    uninstall = installStoryTokenResponder((sid) => (sid === 's1' ? 'owner-1' : null));
    sendRequest(child, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff: handoffOf(child) });
    expect(replies).toHaveLength(1);
    expect(replies[0]).toMatchObject({ type: 'webgis:story-owner-token:response', sessionId: 's1', nonce: 'n', token: 'owner-1' });
  });

  it('refuses an unrecorded same-origin source even with a valid nonce', () => {
    const replies: unknown[] = [];
    const child = makeChild();
    openAsOpener('s1', child);
    const stranger = makeChild(replies); // top-level, opener === window, but never opened via openStoryTab and nonce unknown
    uninstall = installStoryTokenResponder(() => 'secret');
    sendRequest(stranger, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff: handoffOf(child) });
    sendRequest(stranger, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n' });
    expect(replies).toEqual([]);
  });

  it('refuses a recorded child that omits or forges the handoff nonce', () => {
    const replies: unknown[] = [];
    const child = makeChild(replies);
    openAsOpener('s1', child);
    uninstall = installStoryTokenResponder(() => 'secret');
    sendRequest(child, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n' });
    sendRequest(child, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff: 'forged' });
    expect(replies).toEqual([]);
  });

  it('refuses a same-origin iframe inside the Story tab that replayed the nonce', () => {
    const replies: unknown[] = [];
    const child = makeChild();
    openAsOpener('s1', child);
    // Simulate opener reload: drop in-memory identities by re-importing is
    // not possible, so exercise the structural check with an iframe-like source
    // that is not in openedChildren.
    const iframe = makeChild(replies);
    iframe.top = child; // framed: top !== self
    uninstall = installStoryTokenResponder(() => 'secret');
    sendRequest(iframe, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff: handoffOf(child) });
    expect(replies).toEqual([]);
  });

  it('binds the child to the session it was opened for', () => {
    const replies: unknown[] = [];
    const child = makeChild(replies);
    openAsOpener('s1', child);
    uninstall = installStoryTokenResponder(() => 'secret');
    sendRequest(child, { type: 'webgis:story-owner-token:request', sessionId: 's2', nonce: 'n', handoff: handoffOf(child) });
    expect(replies).toEqual([]);
  });

  it('never returns the JWT to an unrecorded same-origin source', () => {
    const replies: unknown[] = [];
    setAuth({ accessToken: 'jwt-secret', refreshToken: null }, { id: 'u1', username: 'u1' });
    setMapSpecSessionCursor('s1');
    const stranger = makeChild(replies);
    uninstall = installStoryTokenResponder(() => 'secret');
    sendRequest(stranger, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n' });
    expect(replies).toEqual([]);
  });

  it('returns the JWT only to the recorded Story child for the current session', () => {
    const replies: Array<Record<string, unknown>> = [];
    setAuth({ accessToken: 'jwt-secret', refreshToken: null }, { id: 'u1', username: 'u1' });
    setMapSpecSessionCursor('s1');
    const child = makeChild(replies);
    openAsOpener('s1', child);
    uninstall = installStoryTokenResponder(() => null);
    sendRequest(child, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff: handoffOf(child) });
    expect(replies).toHaveLength(1);
    expect(replies[0].accessToken).toBe('jwt-secret');
  });

  it('the responder ignores cross-origin requests', () => {
    const replies: unknown[] = [];
    const child = makeChild(replies);
    openAsOpener('s1', child);
    uninstall = installStoryTokenResponder(() => 'secret');
    sendRequest(child, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff: handoffOf(child) }, 'https://evil.example');
    expect(replies).toEqual([]);
  });

  it('the binding lives on the child window itself (survives an opener reload)', () => {
    const replies: Array<Record<string, unknown>> = [];
    const child = makeChild();
    openAsOpener('s1', child);
    const handoff = handoffOf(child);
    // No in-memory registry exists: the opener only reads the binding from
    // `event.source.name`, so a reload of the opener changes nothing.
    const reloadedViewChild = makeChild(replies);
    reloadedViewChild.name = child.name;
    uninstall = installStoryTokenResponder((sid) => (sid === 's1' ? 'owner-1' : null));
    sendRequest(reloadedViewChild, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff });
    expect(reloadedViewChild).not.toBe(child);
    expect(replies).toHaveLength(1);
    expect(replies[0].token).toBe('owner-1');

    // ...but a window whose opener is NOT us is refused.
    const foreignReplies: unknown[] = [];
    const foreign = makeChild(foreignReplies);
    foreign.opener = null;
    sendRequest(foreign, { type: 'webgis:story-owner-token:request', sessionId: 's1', nonce: 'n', handoff });
    expect(foreignReplies).toEqual([]);
  });

  it('Story side: sends the handoff nonce from window.name and receives the token', async () => {
    const requests: Array<Record<string, unknown>> = [];
    uninstall = installStoryTokenResponder((sid) => (sid === 's1' ? 'owner-1' : null));
    // Opener side recorded this tab as its Story child.
    const child = makeChild();
    openAsOpener('s1', child);
    window.name = child.name;
    // Route the story request into the responder with `source` = recorded child.
    const opener = {
      postMessage: (data: unknown) => {
        requests.push(data as Record<string, unknown>);
        window.dispatchEvent(
          new MessageEvent('message', {
            data,
            origin: window.location.origin,
            source: Object.assign(child, {
              postMessage: (reply: unknown) =>
                window.dispatchEvent(new MessageEvent('message', { data: reply, origin: window.location.origin, source: opener as unknown as Window })),
            }) as unknown as Window,
          }),
        );
      },
    };
    Object.defineProperty(window, 'opener', { configurable: true, value: opener });
    await expect(requestStoryOwnerToken('s1', 500)).resolves.toBe('owner-1');
    expect(requests[0].handoff).toBe(handoffOf(child));
    await expect(requestStoryOwnerToken('other', 50)).resolves.toBeNull();
  });

  it('Story side: a tab not opened via openStoryTab (no nonce) gets nothing', async () => {
    uninstall = installStoryTokenResponder(() => 'owner-1');
    window.name = '';
    fakeOpener();
    await expect(requestStoryOwnerToken('s1', 50)).resolves.toBeNull();
  });

  it('times out to null when the opener never answers', async () => {
    Object.defineProperty(window, 'opener', { configurable: true, value: { postMessage: () => {} } });
    await expect(requestStoryOwnerToken('s1', 20)).resolves.toBeNull();
  });
});
