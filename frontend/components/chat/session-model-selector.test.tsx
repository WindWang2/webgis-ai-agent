import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SessionModelSelector } from './session-model-selector';
import { apiFetch } from '@/lib/api/transport';

vi.mock('@/lib/api/transport', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api/transport')>(),
  apiFetch: vi.fn(),
}));

const fetchMock = vi.mocked(apiFetch);

function modelView() {
  return {
    catalog_generation: 'gen-test',
    catalog: [],
    preference: {
      mode: 'inherit', model_id: null, thinking_level: null,
      session_token_cap: null, revision: 1,
    },
    target: { ok: true, reason_code: null, reason_detail: null, model_id: 'step-5' },
    last_turn: {
      turn_id: 'turn-1', status: 'completed', mode: 'inherit',
      requested_model: 'step-5', effective_model: 'step-5',
      thinking_requested: null, thinking_effective: null,
      response_model: 'step-5', created_at: null,
    },
    pending_next_turn: false,
    thinking_controllable: false,
  };
}

function usageView(total: number) {
  return {
    totals: { input: total, output: 0, cacheRead: 0, cacheWrite: 0, total },
    turns_recorded: total > 0 ? 1 : 0,
    turns_incomplete: 0,
    cost_total_micro_usd: null,
    cost_source: 'unknown',
    coverage: { included: [], not_included: [] },
  };
}

async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe('SessionModelSelector usage convergence', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    let usageCalls = 0;
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/usage')) {
        usageCalls += 1;
        // 1=挂载、2=turn 结束瞬时：异步账本尚未落完；3+：延迟复核可见。
        return usageView(usageCalls >= 3 ? 123 : 0) as never;
      }
      return modelView() as never;
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('refetches usage after turn end until the asynchronous ledger becomes visible, within a bounded budget', async () => {
    const view = render(
      <SessionModelSelector sessionId="sess-usage" ownerToken="owner" turnActive />,
    );
    expect(await screen.findByText('累计 0 tokens')).toBeVisible();

    vi.useFakeTimers();
    view.rerender(
      <SessionModelSelector sessionId="sess-usage" ownerToken="owner" turnActive={false} />,
    );
    await flushMicrotasks();
    expect(screen.getByText('累计 0 tokens')).toBeVisible();

    await act(async () => {
      vi.advanceTimersByTime(749);
      await Promise.resolve();
    });
    expect(screen.getByText('累计 0 tokens')).toBeVisible();

    await act(async () => {
      vi.advanceTimersByTime(1);
      await Promise.resolve();
    });
    await flushMicrotasks();
    expect(screen.getByText('累计 123 tokens')).toBeVisible();

    const usageCallsAfterFirstRetry = fetchMock.mock.calls.filter(([input]) =>
      String(input).endsWith('/usage')).length;
    await act(async () => {
      vi.advanceTimersByTime(10_000);
      await Promise.resolve();
    });
    const usageCallsFinal = fetchMock.mock.calls.filter(([input]) =>
      String(input).endsWith('/usage')).length;
    expect(usageCallsFinal).toBeLessThanOrEqual(usageCallsAfterFirstRetry + 1);
  });
});
