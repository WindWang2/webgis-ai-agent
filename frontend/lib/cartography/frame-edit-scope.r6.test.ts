/**
 * F367（F06a#1）回归：画幅 override 修改在响应后复核会话。
 *
 * 此前只在排队后与 GET 后检查会话；POST 成功回包与 409 回灌都无条件
 * `setMapSpecRevision` / `commitMapSpecDocument`。用户在会话 A 发起修改后
 * 切到 revision 更低的会话 B，A 的迟到响应会把 A 的 spec/revision 灌进 B
 * 的游标，后续基于污染 spec 的编辑可能把 A 的 frames 整表写入 B。
 */
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';

import { commitLayerOverrideForFrame } from '@/lib/cartography/frame-edit-scope';
import {
  commitMapSpecDocument,
  getCommittedMapSpec,
  getMapSpecSessionCursor,
  resetLiveState,
  setMapSpecSessionCursor,
} from '@/lib/mapspec/session-cursor';
import type { MapSpec } from '@/lib/mapspec-compiler/types';

function specWithTitle(sessionId: string): MapSpec {
  return {
    view: { center: [104, 30], zoom: 9 },
    sources: {},
    layers: [{ id: 'layer-0', type: 'circle', source: 's0' }],
    layout: {
      frames: [
        { id: 'fp-1', title: `${sessionId}-2020`, enabled: true },
        { id: 'fp-2', title: `${sessionId}-2022`, enabled: true },
      ],
    },
  } as unknown as MapSpec;
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

/** 只放行 mutations POST（可延迟）；其它请求 404。 */
function stubFetch(reply: () => Promise<Response>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).includes('/mapspec/mutations')) return reply();
    return new Response('{}', { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** 等到 POST 真正发出（排队后的会话检查已通过，才模拟切换会话）。 */
async function posted(fetchMock: ReturnType<typeof vi.fn>) {
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
}

const PATCH = { layerId: 'layer-0', override: { opacity: 0.5 } };

beforeEach(() => {
  resetLiveState();
  setMapSpecSessionCursor('s-A', 12, 'tok');
  commitMapSpecDocument(specWithTitle('A') as never, 12);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('F367 F06a#1 · commitLayerOverrideForFrame 响应后会话复核', () => {
  it('POST 迟到成功：用户已切到低 revision 的会话 B → 不把 A 的 spec/revision 写进 B 游标', async () => {
    const reply = deferred<Response>();
    const fetchMock = stubFetch(() => reply.promise);

    const pending = commitLayerOverrideForFrame('fp-2', PATCH);
    await posted(fetchMock);
    // 切到会话 B（revision 更低）。
    setMapSpecSessionCursor('s-B', 5, 'tok-b');
    commitMapSpecDocument(specWithTitle('B') as never, 5);

    const specA2 = specWithTitle('A2');
    reply.resolve(new Response(JSON.stringify({ status: 'ok', mutation_revision: 13, mapspec: specA2 }), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    }));
    const out = await pending;

    // 旧实现：setMapSpecRevision(13) + commitMapSpecDocument(A 的 spec) → B 的游标被污染。
    expect(out).toBe('routed');
    expect(getMapSpecSessionCursor()).toEqual({ sessionId: 's-B', revision: 5, ownerToken: 'tok-b' });
    expect((getCommittedMapSpec() as unknown as { layout: { frames: Array<{ title: string }> } }).layout.frames[0].title).toBe('B-2020');
  });

  it('409 回灌迟到：同样只写回发起时的会话', async () => {
    const reply = deferred<Response>();
    const fetchMock = stubFetch(() => reply.promise);

    const pending = commitLayerOverrideForFrame('fp-2', PATCH);
    await posted(fetchMock);
    setMapSpecSessionCursor('s-B', 5, 'tok-b');
    commitMapSpecDocument(specWithTitle('B') as never, 5);

    reply.resolve(new Response(JSON.stringify({ detail: { status: 'superseded', mutation_revision: 14, mapspec: specWithTitle('A3') } }), {
      status: 409, headers: { 'Content-Type': 'application/json' },
    }));
    const out = await pending;

    expect(out).toBe('superseded');
    expect(getMapSpecSessionCursor()).toEqual({ sessionId: 's-B', revision: 5, ownerToken: 'tok-b' });
    expect((getCommittedMapSpec() as unknown as { layout: { frames: Array<{ title: string }> } }).layout.frames[0].title).toBe('B-2020');
  });

  it('同会话内成功/409：照常推进游标并回灌 spec（既有行为不变）', async () => {
    const specA2 = specWithTitle('A2');
    stubFetch(() => Promise.resolve(new Response(JSON.stringify({ status: 'ok', mutation_revision: 13, mapspec: specA2 }), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    })));
    await expect(commitLayerOverrideForFrame('fp-2', PATCH)).resolves.toBe('routed');
    expect(getMapSpecSessionCursor().revision).toBe(13);
    expect((getCommittedMapSpec() as unknown as { layout: { frames: Array<{ title: string }> } }).layout.frames[0].title).toBe('A2-2020');

    const specA3 = specWithTitle('A3');
    stubFetch(() => Promise.resolve(new Response(JSON.stringify({ detail: { status: 'superseded', mutation_revision: 14, mapspec: specA3 } }), {
      status: 409, headers: { 'Content-Type': 'application/json' },
    })));
    await expect(commitLayerOverrideForFrame('fp-2', PATCH)).resolves.toBe('superseded');
    expect(getMapSpecSessionCursor().revision).toBe(14);
    expect((getCommittedMapSpec() as unknown as { layout: { frames: Array<{ title: string }> } }).layout.frames[0].title).toBe('A3-2020');
  });
});
