/**
 * F359 回归：client_seq 按 (session, tab) 铸造且绝不回卷到服务端已记账水印之下。
 *
 * 服务端 ingest（app/services/gis_harness/interaction_ir/ingest.py）对
 * ``client_seq <= watermark`` 一律 ``stale_seq`` 丢弃。此前：(1) 切会话一律
 * resetClientSeq() → A→B→A 切回后 A 的新事件从 1 起、整批 ≤ 旧水印被丢；
 * (2) 存储不可用时每次返回 1 → 同批除首条外全是重复序号。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  createInteractionOutbox,
  getClientInstanceId,
  nextClientSeq,
  nextSessionClientSeq,
  noteAcknowledgedSeq,
  resetClientSeqStateForTests,
  type InteractionOutboxOptions,
} from './outbox';
import type { InteractionEventV1 } from './contract';

class FakeStorage {
  private map = new Map<string, string>();
  getItem(key: string): string | null {
    return this.map.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.map.set(key, value);
  }
}

afterEach(() => {
  resetClientSeqStateForTests();
  vi.restoreAllMocks();
});

describe('F359 · nextSessionClientSeq：按会话分区、切回不回卷', () => {
  it('A→B→A 切回后 A 的序号接着涨（而不是从 1 重新起算）', () => {
    const storage = new FakeStorage();
    expect(nextSessionClientSeq('sess-a', storage)).toBe(1);
    expect(nextSessionClientSeq('sess-a', storage)).toBe(2);
    expect(nextSessionClientSeq('sess-a', storage)).toBe(3);
    // 切到 B：B 是独立序空间，从 1 起。
    expect(nextSessionClientSeq('sess-b', storage)).toBe(1);
    // 切回 A：必须 > 3（服务端 A 的水印已是 3）。
    expect(nextSessionClientSeq('sess-a', storage)).toBe(4);
    expect(nextSessionClientSeq('sess-b', storage)).toBe(2);
  });

  it('存储键按会话分区（互不覆盖）', () => {
    const storage = new FakeStorage();
    nextSessionClientSeq('sess-a', storage);
    nextSessionClientSeq('sess-a', storage);
    nextSessionClientSeq('sess-b', storage);
    expect(storage.getItem('intir:client-seq:sess-a')).toBe('2');
    expect(storage.getItem('intir:client-seq:sess-b')).toBe('1');
  });
});

describe('F359 · 存储不可用时仍单调（不再每次返回 1）', () => {
  it('storage=null：同批 3 条事件序号 1,2,3', () => {
    expect(nextSessionClientSeq('sess-a', null)).toBe(1);
    expect(nextSessionClientSeq('sess-a', null)).toBe(2);
    expect(nextSessionClientSeq('sess-a', null)).toBe(3);
  });

  it('历史全局作用域（nextClientSeq）同样单调：修复前每次都返回 1', () => {
    expect(nextClientSeq(null)).toBe(1);
    expect(nextClientSeq(null)).toBe(2);
    expect(nextClientSeq(null)).toBe(3);
  });

  it('setItem 抛异常（配额/隐私模式）：以内存影子续算', () => {
    const storage = new FakeStorage();
    vi.spyOn(storage, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError');
    });
    expect(nextSessionClientSeq('sess-a', storage)).toBe(1);
    expect(nextSessionClientSeq('sess-a', storage)).toBe(2);
    expect(nextSessionClientSeq('sess-a', storage)).toBe(3);
  });

  it('getItem 抛异常：以内存影子 + acked 水印续算，不抛', () => {
    const storage = new FakeStorage();
    vi.spyOn(storage, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    vi.spyOn(storage, 'setItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    expect(() => nextSessionClientSeq('sess-a', storage)).not.toThrow();
    expect(nextSessionClientSeq('sess-a', storage)).toBe(2);
  });
});

describe('F359 · 服务端 acked 水印是序号下界（max(local+1, acked+1)）', () => {
  it('本地计数回卷（存储被清）后下一条仍 > acked 水印', () => {
    noteAcknowledgedSeq('sess-a', 7);
    // 全新存储 = 本地计数丢失（用户清站点数据 / 存储被逐出）。
    const storage = new FakeStorage();
    expect(nextSessionClientSeq('sess-a', storage)).toBe(8);
    // 同一存储实例继续铸造：内存影子接续（9），不会退回 8。
    expect(nextSessionClientSeq('sess-a', storage)).toBe(9);
    // 水印只升不降，且只作用于对应会话。
    noteAcknowledgedSeq('sess-a', 3);
    noteAcknowledgedSeq('sess-b', 5);
    expect(nextSessionClientSeq('sess-a', new FakeStorage())).toBe(8);
    expect(nextSessionClientSeq('sess-b', new FakeStorage())).toBe(6);
    expect(nextSessionClientSeq('sess-c', new FakeStorage())).toBe(1);
  });

  it('outbox 收到 watermarks 即同步到铸造面（ack 丢失重试后不回卷）', async () => {
    vi.useFakeTimers();
    try {
      const storage = new FakeStorage();
      const fetchCalls: Array<{ body: { events: InteractionEventV1[] } }> = [];
      const fetchImpl = vi.fn(async (_url: unknown, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body ?? '{}')) as { events: InteractionEventV1[] };
        fetchCalls.push({ body });
        const instance = getClientInstanceId(storage);
        return new Response(JSON.stringify({
          accepted: body.events.length, duplicates: 0, stale: 0, rejected: 0, acks: [],
          watermarks: { [instance]: 5 },
        }), { status: 200 });
      });
      const outbox = createInteractionOutbox({
        getSessionId: () => 'sess-ack',
        getOwnerToken: () => 'tok',
        debounceMs: 10,
        random: () => 0.5,
        fetchImpl: fetchImpl as unknown as typeof fetch,
        storage,
      });
      outbox.enqueue({
        schema_version: 'interaction_ir.v1', event_id: 'evt-1', actor: 'user',
        client_instance_id: getClientInstanceId(storage), client_seq: 5,
        kind: 'feature_selected', payload: { layer_id: 'roads' },
      });
      await vi.advanceTimersByTimeAsync(50);
      expect(fetchCalls).toHaveLength(1);
      expect(outbox.acknowledgedSeq()).toBe(5);
      // 服务端已记账到 5：下一条必须 ≥ 6（即便本地存储对不上）。
      expect(nextSessionClientSeq('sess-ack', new FakeStorage())).toBe(6);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('F359 · 契约：outbox 类型面保持向后兼容', () => {
  it('createInteractionOutbox 仍接受既有 options（storage / fetchImpl 缝）', () => {
    const options: InteractionOutboxOptions = {
      getSessionId: () => undefined,
      getOwnerToken: () => null,
      storage: null,
    };
    const outbox = createInteractionOutbox(options);
    expect(typeof outbox.enqueue).toBe('function');
    expect(outbox.acknowledgedSeq()).toBe(0);
    outbox.dispose();
  });
});
