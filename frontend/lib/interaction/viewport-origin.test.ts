/**
 * GOAL-20261128-04：viewport_settled provenance/revision emitter 单测。
 * 与 emitters.test.ts 同款窥视缝（mock outbox enqueue 捕获事件形状）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  disposeInteractionBus,
  emitViewportSettled,
} from './bus';

interface CapturedEvent {
  kind: string;
  payload: Record<string, unknown>;
  viewport_seq?: number;
}

const captured: CapturedEvent[] = [];

vi.mock('@/lib/mapspec/session-cursor', () => ({
  getMapSpecSessionCursor: vi.fn(() => ({
    sessionId: 'sess-vh-1',
    ownerToken: 'tok',
    revision: 12,
    mapspecFingerprint: 'fp',
  })),
}));

vi.mock('./outbox', async (importOriginal) => {
  const orig = await importOriginal<typeof import('./outbox')>();
  return {
    ...orig,
    createInteractionOutbox: (options: unknown) => {
      const real = orig.createInteractionOutbox(options as never);
      return {
        ...real,
        enqueue: vi.fn((event: { kind: string; payload: Record<string, unknown>; viewport_seq?: number }) => {
          captured.push(event as CapturedEvent);
        }),
        dispose: real.dispose,
        flush: real.flush,
        flushKeepalive: real.flushKeepalive,
      };
    },
  };
});

beforeEach(() => {
  captured.length = 0;
});

afterEach(() => {
  disposeInteractionBus();
});

describe('viewport_settled origin / map_revision (GOAL-20261128-04)', () => {
  it('user 手势路径携带 origin=user + map_revision（会话游标同源）', () => {
    emitViewportSettled({
      center: [104.065, 30.659],
      zoom: 10,
      bounds: [103.85, 30.55, 104.25, 30.85],
      viewportSeq: 1,
      origin: 'user',
      mapRevision: 12,
    });
    expect(captured).toHaveLength(1);
    expect(captured[0].kind).toBe('viewport_settled');
    expect(captured[0].payload['origin']).toBe('user');
    expect(captured[0].payload['map_revision']).toBe(12);
  });

  it('restore 落定路径携带 origin=restore（导航不开新史代的 provenance 面）', () => {
    emitViewportSettled({
      center: [104.043, 30.642],
      zoom: 12,
      origin: 'restore',
      mapRevision: 12,
    });
    expect(captured[0].payload['origin']).toBe('restore');
  });

  it('agent 相机命令路径携带 origin=agent', () => {
    emitViewportSettled({ center: [104, 30], zoom: 8, origin: 'agent' });
    expect(captured[0].payload['origin']).toBe('agent');
  });

  it('缺省（旧调用方）不发 origin 键 —— 服务端缺席=user 兼容语义', () => {
    emitViewportSettled({ center: [104, 30], zoom: 8 });
    expect('origin' in captured[0].payload).toBe(false);
    expect('map_revision' in captured[0].payload).toBe(false);
  });

  it('非整数/负数 mapRevision 不进载荷（服务端有界域镜像）', () => {
    emitViewportSettled({ center: [104, 30], zoom: 8, origin: 'user', mapRevision: 1.5 });
    emitViewportSettled({ center: [104, 30], zoom: 8, origin: 'user', mapRevision: -3 });
    expect('map_revision' in captured[0].payload).toBe(false);
    expect('map_revision' in captured[1].payload).toBe(false);
  });
});
