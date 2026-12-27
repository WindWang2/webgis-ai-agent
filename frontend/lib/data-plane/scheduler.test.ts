import { describe, it, expect, vi } from 'vitest';

import { DataPlaneScheduler } from '@/lib/data-plane/scheduler';
import type { RefFetchDeps, RefFetchRequest } from '@/lib/data-plane/scheduler';

/**
 * DataPlaneScheduler 契约（extreme-scale v2）：
 * - 并发上限 + 优先级出队（同优先级 FIFO，无饥饿：队列必然排空）；
 * - 单飞去重（同 session+ref 并发请求共享一次 fetch）；
 * - 缓存命中不触发网络；ETag 条件请求 → 304 命中缓存；
 * - 取消：会话/单 ref 两条路径；取消后迟到的 fetch 完成绝不落账
 *   （onFulfilled 不调用，stale-write 防护是调度器的硬保证）；
 * - 失败不缓存、不重试（重试语义归 transport）。
 */

function fc(n = 1) {
  return {
    type: 'FeatureCollection' as const,
    features: Array.from({ length: n }, (_, i) => ({
      type: 'Feature' as const,
      id: i,
      geometry: { type: 'Point' as const, coordinates: [116, 39] },
      properties: {},
    })),
  };
}

interface Harness {
  scheduler: DataPlaneScheduler;
  inflight: Set<string>;
  resolveAll: () => void;
  fetchCalls: Array<{ refId: string; etag?: string; signal: AbortSignal }>;
}

function makeHarness(opts?: {
  concurrency?: number;
  impl?: RefFetchDeps['fetchImpl'];
}): Harness {
  const inflight = new Set<string>();
  const fetchCalls: Harness['fetchCalls'] = [];
  let resolvers: Array<() => void> = [];
  const scheduler = new DataPlaneScheduler({
    concurrency: opts?.concurrency ?? 2,
    fetchImpl: opts?.impl ?? ((req, signal) => {
      fetchCalls.push({ refId: req.refId, etag: req.etag, signal });
      inflight.add(req.refId);
      return new Promise((resolve) => {
        resolvers.push(() => {
          inflight.delete(req.refId);
          resolve({ fc: fc(2), etag: `W/"${req.refId}-1"` });
        });
      });
    }),
  });
  return {
    scheduler,
    inflight,
    fetchCalls,
    resolveAll: () => {
      const r = resolvers;
      resolvers = [];
      r.forEach((fn) => fn());
    },
  };
}

function req(over: Partial<RefFetchRequest> = {}): RefFetchRequest {
  return { sessionId: 's1', refId: 'ref:a', ...over };
}

describe('DataPlaneScheduler — basic fulfillment', () => {
  it('resolves with fc + etag and writes cache; second request hits cache without network', async () => {
    const h = makeHarness();
    const first = h.scheduler.request(req());
    h.resolveAll();
    const r1 = await first;
    expect(r1.status).toBe('fulfilled');
    expect(r1.fc?.features).toHaveLength(2);
    expect(r1.etag).toBe('W/"ref:a-1"');

    const r2 = await h.scheduler.request(req());
    expect(r2.status).toBe('fulfilled');
    expect(r2.fromCache).toBe(true);
    expect(h.scheduler.stats().fetchOk).toBe(1);
    expect(h.scheduler.stats().cacheHits).toBe(1);
  });

  it('onFulfilled fires exactly once with (refId, fc, etag)', async () => {
    const onFulfilled = vi.fn();
    const h = makeHarness();
    h.scheduler.setOnFulfilled(onFulfilled);
    const p = h.scheduler.request(req());
    h.resolveAll();
    await p;
    expect(onFulfilled).toHaveBeenCalledTimes(1);
    expect(onFulfilled).toHaveBeenCalledWith('ref:a', expect.anything(), 'W/"ref:a-1"');
  });
});

describe('DataPlaneScheduler — single flight & concurrency', () => {
  it('concurrent duplicate requests share ONE fetch (dedup)', async () => {
    const h = makeHarness();
    const p1 = h.scheduler.request(req());
    const p2 = h.scheduler.request(req());
    h.resolveAll();
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1.fc).toBe(r2.fc);
    expect(h.scheduler.stats().deduped).toBe(1);
    expect(h.fetchCalls).toHaveLength(1);
  });

  it('dedup holds while the duplicate is still QUEUED (concurrency saturated)', async () => {
    // review P2：去重若只查 inflight，槽位饱和时同 key 第二请求会排队成
    // 第二次网络拉取（restore 50 层 × concurrency 3 的真实形态）。
    const h = makeHarness({ concurrency: 1 });
    const _p1 = h.scheduler.request(req({ refId: 'ref:busy' })); // 在飞占槽
    const p2 = h.scheduler.request(req({ refId: 'ref:queued' })); // 排队
    const p3 = h.scheduler.request(req({ refId: 'ref:queued' })); // 同 key，排队期到达
    h.resolveAll(); // ref:busy 完成 → 微任务里 ref:queued 起飞
    await Promise.resolve();
    await Promise.resolve();
    h.resolveAll(); // ref:queued 完成（其 resolver 在微任务中才注册）
    const [r2, r3] = await Promise.all([p2, p3]);
    expect(r3.fc).toBe(r2!.fc);
    const queuedFetches = h.fetchCalls.filter((c) => c.refId === 'ref:queued');
    expect(queuedFetches).toHaveLength(1); // 单飞：恰一次网络
    expect(h.scheduler.stats().deduped).toBeGreaterThanOrEqual(1);
  });

  it('sync-throwing fetchImpl settles as failure (no wedged inflight, slot freed)', async () => {
    // review P2：RefFetchImpl 契约不保证 async —— 同步抛错若不结算，
    // inflight/pending 永久楔死、并发槽泄漏、同 key 后续请求全部挂起。
    let attempts = 0;
    const scheduler = new DataPlaneScheduler({
      concurrency: 1,
      fetchImpl: (r: RefFetchRequest, signal: AbortSignal) => {
        void r;
        void signal;
        attempts += 1;
        if (attempts === 1) {
          throw new Error('sync boom'); // 同步抛错（非 async 函数路径）
        }
        return Promise.resolve({ fc: fc(1), etag: 'W/"ok"' });
      },
    });
    const r1 = await scheduler.request(req());
    expect(r1.status).toBe('failed');
    expect((r1.error as Error).message).toBe('sync boom');
    expect(scheduler.pendingCount()).toBe(0); // 槽已释放，账已清
    const r2 = await scheduler.request(req()); // 同 key 可重试，不再挂起
    expect(r2.status).toBe('fulfilled');
    expect(attempts).toBe(2);
  });

  it('stale cache entry WITHOUT etag is refetched (never served stale forever)', async () => {
    // review P2：对不发 ETag 的后端/剥 ETag 的代理，stale 条目若永远
    // cache-hit，数据无限过期 —— 必须回退全量拉取。
    let nowMs = 1_000_000;
    const impl = vi.fn(async () => ({ fc: fc(5) })); // 无 etag
    const scheduler = new DataPlaneScheduler({
      concurrency: 1,
      fetchImpl: impl,
      freshTtlMs: 1_000,
      now: () => nowMs,
    });
    await scheduler.request(req());
    expect(impl).toHaveBeenCalledTimes(1);
    nowMs += 2_000; // 越过新鲜窗
    const r2 = await scheduler.request(req());
    expect(r2.fromCache).toBeUndefined();
    expect(impl).toHaveBeenCalledTimes(2); // stale 无 etag → 全量重拉
  });

  it('respects concurrency cap: third request waits for a slot', async () => {
    const h = makeHarness({ concurrency: 2 });
    h.scheduler.request(req({ refId: 'ref:1' }));
    h.scheduler.request(req({ refId: 'ref:2' }));
    const p3 = h.scheduler.request(req({ refId: 'ref:3' }));
    await Promise.resolve();
    expect(h.inflight.size).toBe(2);
    h.resolveAll(); // frees 1&2, 3 starts
    await Promise.resolve();
    await Promise.resolve();
    expect(h.inflight.size).toBe(1);
    expect(h.inflight.has('ref:3')).toBe(true);
    h.resolveAll();
    await p3;
    expect(h.fetchCalls).toHaveLength(3);
  });

  it('higher priority dequeues first (slot occupied by a gate request)', async () => {
    const order: string[] = [];
    let release!: () => void;
    const gate = new Promise<{ fc: ReturnType<typeof fc>; etag: string }>((r) => {
      release = () => r({ fc: fc(1), etag: 'gate' });
    });
    const scheduler = new DataPlaneScheduler({
      concurrency: 1,
      fetchImpl: (r) => {
        if (r.refId === 'ref:gate') return gate;
        order.push(r.refId);
        return Promise.resolve({ fc: fc(1), etag: 'e' });
      },
    });
    scheduler.request(req({ refId: 'ref:gate' })); // 占住唯一并发槽
    scheduler.request(req({ refId: 'ref:low', priority: 0 }));
    scheduler.request(req({ refId: 'ref:high', priority: 999 }));
    release(); // 槽释放 → 队列按优先级出队
    await scheduler.whenIdle();
    expect(order).toEqual(['ref:high', 'ref:low']);
  });

  it('setPriority bumps a queued request', async () => {
    const order: string[] = [];
    let release!: () => void;
    const gate = new Promise<{ fc: ReturnType<typeof fc>; etag: string }>((r) => {
      release = () => r({ fc: fc(1), etag: 'gate' });
    });
    const scheduler = new DataPlaneScheduler({
      concurrency: 1,
      fetchImpl: (r) => {
        if (r.refId === 'ref:gate') return gate;
        order.push(r.refId);
        return Promise.resolve({ fc: fc(1) });
      },
    });
    scheduler.request(req({ refId: 'ref:gate' }));
    scheduler.request(req({ refId: 'ref:a', priority: 10 }));
    scheduler.request(req({ refId: 'ref:b', priority: 5 }));
    scheduler.setPriority('ref:b', 's1', 50);
    release();
    await scheduler.whenIdle();
    expect(order).toEqual(['ref:b', 'ref:a']);
  });
});

describe('DataPlaneScheduler — ETag / 304', () => {
  it('revalidates with If-None-Match etag; 304 resolves from cache', async () => {
    const impl = vi.fn(async (r: RefFetchRequest) =>
      r.etag ? 'not-modified' as const : { fc: fc(3), etag: 'W/"v1"' },
    );
    const h = makeHarness({ impl });
    const r1 = await h.scheduler.request(req());
    expect(r1.status).toBe('fulfilled');
    const r2 = await h.scheduler.request(req({ revalidate: true }));
    expect(r2.status).toBe('not-modified');
    expect(r2.fromCache).toBe(true);
    expect(r2.fc?.features).toHaveLength(3); // cache 的旧数据继续服务
    expect(impl).toHaveBeenLastCalledWith(expect.objectContaining({ etag: 'W/"v1"' }), expect.anything());
    expect(h.scheduler.stats().etag304).toBe(1);
  });

  it('200 after revalidation refreshes cache and reports fulfilled', async () => {
    let n = 0;
    const impl = vi.fn(async () => ({ fc: fc(++n), etag: `W/"v${n}"` }));
    const h = makeHarness({ impl });
    await h.scheduler.request(req());
    const r2 = await h.scheduler.request(req({ revalidate: true }));
    expect(r2.status).toBe('fulfilled');
    expect(r2.etag).toBe('W/"v2"');
    expect(h.scheduler.cachePeek('s1::ref:a')?.fc.features).toHaveLength(2);
  });

  it('no cached entry → etag never sent even with revalidate', async () => {
    const impl = vi.fn(async () => ({ fc: fc(1), etag: 'W/"v1"' }));
    const h = makeHarness({ impl });
    await h.scheduler.request(req({ revalidate: true }));
    expect(h.fetchCalls[0]?.etag).toBeUndefined();
  });

  it('fresh-TTL entry serves from cache without conditional round trip', async () => {
    const impl = vi.fn(async () => ({ fc: fc(2), etag: 'W/"v1"' }));
    const h = makeHarness({ impl });
    const r1 = await h.scheduler.request(req());
    expect(r1.status).toBe('fulfilled');
    const r2 = await h.scheduler.request(req()); // TTL 内 → 直接缓存服务
    expect(r2.fromCache).toBe(true);
    expect(impl).toHaveBeenCalledTimes(1);
  });
});

describe('DataPlaneScheduler — cancellation & stale protection', () => {
  it('cancelSession drops queued + aborts in-flight, both reported cancelled', async () => {
    const h = makeHarness({ concurrency: 1 });
    const p1 = h.scheduler.request(req({ refId: 'ref:1' })); // 在飞
    const p2 = h.scheduler.request(req({ refId: 'ref:2' })); // 排队
    const cancelled = h.scheduler.cancelSession('s1');
    expect(cancelled).toBe(2);
    const r2 = await p2; // 排队条目立即结算
    expect(r2.status).toBe('cancelled');
    h.resolveAll(); // ref:1 迟到完成
    const r1 = await p1;
    expect(r1.status).toBe('cancelled');
    expect(h.scheduler.stats().cancelled).toBe(2);
  });

  it('cancelled in-flight request NEVER calls onFulfilled (stale-write hard guard)', async () => {
    const onFulfilled = vi.fn();
    const h = makeHarness({ concurrency: 1 });
    h.scheduler.setOnFulfilled(onFulfilled);
    const p = h.scheduler.request(req({ refId: 'ref:stale' }));
    h.scheduler.cancelSession('s1');
    h.resolveAll();
    await p;
    expect(onFulfilled).not.toHaveBeenCalled();
  });

  it('fetch rejects after cancel → result cancelled (not failed), no throw', async () => {
    const scheduler = new DataPlaneScheduler({
      concurrency: 1,
      fetchImpl: (_r, signal) => new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
      }),
    });
    const p = scheduler.request(req());
    scheduler.cancelSession('s1');
    const r = await p;
    expect(r.status).toBe('cancelled');
    expect(scheduler.stats().fetchFailed).toBe(0);
  });

  it('cancelRef cancels just that ref', async () => {
    const h = makeHarness({ concurrency: 1 });
    const p1 = h.scheduler.request(req({ refId: 'ref:x' }));
    const p2 = h.scheduler.request(req({ refId: 'ref:y' }));
    expect(h.scheduler.cancelRef('ref:x', 's1')).toBe(1);
    h.resolveAll(); // x 迟到完成（结算为 cancelled）→ 槽释放，y 起飞
    expect(await p1).toMatchObject({ status: 'cancelled' });
    h.resolveAll(); // y 完成
    expect(await p2).toMatchObject({ status: 'fulfilled' });
  });

  it('pre-aborted signal is accounted as cancelled (counter + event), no fetch', async () => {
    // 会话切换竞态：signal 在 request 前已中止的早退路径也必须入账，
    // 否则取消计数系统性少报（与其它取消路径同一证据纪律）。
    const events: Array<{ kind: string; reason?: string }> = [];
    const fetchImpl = vi.fn(async () => ({ fc: fc(1) }));
    const scheduler = new DataPlaneScheduler({
      fetchImpl,
      onEvent: (kind, detail) => events.push({ kind, reason: detail?.reason }),
    });
    const controller = new AbortController();
    controller.abort();
    const r = await scheduler.request(req({ signal: controller.signal }));
    expect(r.status).toBe('cancelled');
    expect(scheduler.stats().cancelled).toBe(1);
    expect(events).toEqual([{ kind: 'cancelled', reason: 'pre-aborted' }]);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('session-scoped: cancelSession(other) leaves s1 untouched', async () => {
    const h = makeHarness({ concurrency: 1 });
    const p = h.scheduler.request(req({ sessionId: 's2', refId: 'ref:s2' }));
    h.scheduler.cancelSession('s1');
    h.resolveAll();
    expect((await p).status).toBe('fulfilled');
  });
});

describe('DataPlaneScheduler — failure semantics', () => {
  it('fetch failure → status failed with error; nothing cached; retry allowed', async () => {
    let attempts = 0;
    const scheduler = new DataPlaneScheduler({
      concurrency: 1,
      fetchImpl: async () => {
        attempts += 1;
        if (attempts === 1) throw new Error('boom');
        return { fc: fc(1), etag: 'W/"ok"' };
      },
    });
    const r1 = await scheduler.request(req());
    expect(r1.status).toBe('failed');
    expect((r1.error as Error).message).toBe('boom');
    expect(scheduler.cachePeek('s1::ref:a')).toBeUndefined();
    const r2 = await scheduler.request(req());
    expect(r2.status).toBe('fulfilled');
    expect(attempts).toBe(2);
  });
});

describe('DataPlaneScheduler — pinning (visibility-aware cache)', () => {
  it('pin keeps entry through eviction pressure; unpin releases it', async () => {
    const h = makeHarness();
    await (async () => {
      const p = h.scheduler.request(req({ refId: 'ref:pin' }));
      h.resolveAll();
      await p;
    })();
    h.scheduler.pinRef('s1::ref:pin', true);
    expect(h.scheduler.cachePeek('s1::ref:pin')).toBeDefined();
    h.scheduler.pinRef('s1::ref:pin', false);
    expect(h.scheduler.cachePeek('s1::ref:pin')).toBeDefined(); // 仍在：未到预算
  });
});

// ── #1745（6）：调用方 AbortSignal 监听器的生命周期 ──────────────────────
//
// request 注册在调用方 signal 上的监听器此前只在 cancelItem 里移除 ——
// fulfilled / not-modified / failed 的落地路径从不移除：长生命周期 signal
// （会话级/组件级）上监听器与已结算的 QueueItem 单向累积。

function fakeSignal() {
  const listeners = new Set<(ev?: unknown) => void>();
  return {
    aborted: false,
    addEventListener: vi.fn((_type: string, fn: (ev?: unknown) => void) => {
      listeners.add(fn);
    }),
    removeEventListener: vi.fn((_type: string, fn: (ev?: unknown) => void) => {
      listeners.delete(fn);
    }),
    fire: () => {
      for (const fn of [...listeners]) fn();
    },
    size: () => listeners.size,
  };
}

describe('DataPlaneScheduler — external signal listener lifecycle (#1745 6)', () => {
  it('fulfilled request removes its abort listener', async () => {
    const h = makeHarness();
    const signal = fakeSignal();
    const p = h.scheduler.request(req({ signal: signal as unknown as AbortSignal }));
    expect(signal.addEventListener).toHaveBeenCalledTimes(1);
    h.resolveAll();
    expect((await p).status).toBe('fulfilled');
    expect(signal.removeEventListener).toHaveBeenCalledTimes(1);
    expect(signal.size()).toBe(0);
  });

  it('failed request removes its abort listener', async () => {
    const h = makeHarness({ impl: async () => { throw new Error('boom'); } });
    const signal = fakeSignal();
    const r = await h.scheduler.request(req({ signal: signal as unknown as AbortSignal }));
    expect(r.status).toBe('failed');
    expect(signal.removeEventListener).toHaveBeenCalledTimes(1);
    expect(signal.size()).toBe(0);
  });

  it('cancelled (queued) request removes its abort listener', async () => {
    const h = makeHarness({ concurrency: 1 });
    const gate = h.scheduler.request(req({ refId: 'ref:gate' }));
    const signal = fakeSignal();
    const queued = h.scheduler.request(req({ refId: 'ref:queued', signal: signal as unknown as AbortSignal }));
    expect(h.scheduler.cancelRef('ref:queued')).toBe(1);
    expect((await queued).status).toBe('cancelled');
    expect(signal.size()).toBe(0);
    h.resolveAll();
    await gate;
  });

  it('many sequential requests on one long-lived signal leave zero listeners', async () => {
    const h = makeHarness();
    const signal = fakeSignal();
    for (let i = 0; i < 12; i++) {
      const p = h.scheduler.request(req({ refId: `ref:r${i}`, signal: signal as unknown as AbortSignal }));
      h.resolveAll();
      expect((await p).status).toBe('fulfilled');
    }
    expect(signal.size()).toBe(0);
    // 监听器仍可用：后续 abort 语义没被提前摘除破坏（幂等卸除不误伤）。
    const last = h.scheduler.request(req({ refId: 'ref:last', signal: signal as unknown as AbortSignal }));
    expect(signal.size()).toBe(1);
    signal.fire();
    // 取消后让在飞 fetch 落地（harness 只看 resolveAll）→ cancelled 结算。
    h.resolveAll();
    expect((await last).status).toBe('cancelled');
    expect(signal.size()).toBe(0);
  });
});


it('one deduplicated caller aborting does not cancel the other (#1848 S7b4-005)', async () => {
  const h = makeHarness();
  const firstController = new AbortController();
  const secondController = new AbortController();
  const first = h.scheduler.request(req({ signal: firstController.signal }));
  const second = h.scheduler.request(req({ signal: secondController.signal }));
  firstController.abort();
  expect((await first).status).toBe('cancelled');
  expect(h.fetchCalls[0].signal.aborted).toBe(false);
  h.resolveAll();
  expect((await second).status).toBe('fulfilled');
  expect(h.fetchCalls).toHaveLength(1);
});

describe('DataPlaneScheduler — F231/F275 settle by item identity', () => {
  it('旧请求的结算不得取消/提前结算同 key 的新请求（onFulfilled 重入 revalidate）', async () => {
    const fetchCalls: string[] = [];
    let resolveSecond: ((v: { fc: ReturnType<typeof fc>; etag: string }) => void) | null = null;
    let reentrant: Promise<import('@/lib/data-plane/scheduler').RefFetchResult> | null = null;
    const scheduler = new DataPlaneScheduler({
      concurrency: 2,
      fetchImpl: (r) => {
        fetchCalls.push(r.refId);
        if (fetchCalls.length === 1) {
          return Promise.resolve({ fc: fc(1), etag: 'W/"first"' });
        }
        return new Promise((resolve) => {
          resolveSecond = resolve;
        });
      },
    });
    scheduler.setOnFulfilled(() => {
      if (fetchCalls.length === 1 && reentrant == null) {
        reentrant = scheduler.request(req({ revalidate: true }));
      }
    });
    const first = await scheduler.request(req());
    expect(first.status).toBe('fulfilled');
    expect(first.etag).toBe('W/"first"');
    expect(fetchCalls).toHaveLength(2);
    // 新请求仍在飞：旧请求结算不能清掉它的 pending/inflight 槽位。
    expect(scheduler.pendingCount()).toBe(1);
    resolveSecond!({ fc: fc(3), etag: 'W/"second"' });
    const second = await reentrant!;
    expect(second.status).toBe('fulfilled');
    expect(second.etag).toBe('W/"second"');
    expect(second.fc?.features).toHaveLength(3);
    expect(scheduler.pendingCount()).toBe(0);
    expect(scheduler.stats().fetchOk).toBe(2);
  });

  it('取消在飞请求后同 key 新请求重试：旧请求迟到结算不吞新请求', async () => {
    const resolvers: Array<(v: { fc: ReturnType<typeof fc>; etag: string }) => void> = [];
    const fetchCalls: string[] = [];
    const scheduler = new DataPlaneScheduler({
      concurrency: 2,
      fetchImpl: (r) => {
        fetchCalls.push(r.refId);
        return new Promise((resolve) => resolvers.push(resolve));
      },
    });
    const ac = new AbortController();
    const first = scheduler.request(req({ signal: ac.signal }));
    ac.abort();
    expect((await first).status).toBe('cancelled');
    // 旧请求仍在飞（transport 尚未落地）；同 key 新请求挂靠等待重试。
    const second = scheduler.request(req());
    resolvers[0]({ fc: fc(1), etag: 'W/"old"' });
    await new Promise((r) => setTimeout(r, 0));
    expect(fetchCalls).toHaveLength(2);
    resolvers[1]({ fc: fc(2), etag: 'W/"new"' });
    const r2 = await second;
    expect(r2.status).toBe('fulfilled');
    expect(r2.etag).toBe('W/"new"');
  });
});
