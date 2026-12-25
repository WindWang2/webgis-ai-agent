/**
 * Goal Repair API — F232 匿名 ownerToken 透传测试。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiFetchMock = vi.fn();
vi.mock('./transport', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

import {
  cancelGoalRepairAttempt,
  fetchGoalRepairAttempt,
  fetchGoalRepairPreview,
  startGoalRepairAttempt,
} from './goal-repair';
import { setSessionIdentity } from '@/lib/store/session-identity';

beforeEach(() => {
  apiFetchMock.mockReset();
  apiFetchMock.mockResolvedValue({});
  setSessionIdentity(undefined, undefined);
});

describe('goal-repair API — ownerToken 透传', () => {
  it('未显式提供时从活动会话身份读取（匿名会话 X-Session-Token）', async () => {
    setSessionIdentity('sess-1', 'owner-tok');
    await fetchGoalRepairPreview('sess-1');
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/api/v1/goal-repair/sessions/sess-1/preview',
      { ownerToken: 'owner-tok' },
    );
    await startGoalRepairAttempt('sess-1', { action_ids: ['a'] });
    expect(apiFetchMock.mock.calls[1][1]).toMatchObject({
      method: 'POST',
      ownerToken: 'owner-tok',
    });
    await fetchGoalRepairAttempt('att-1');
    expect(apiFetchMock.mock.calls[2][1]).toEqual({ ownerToken: 'owner-tok' });
    await cancelGoalRepairAttempt('att-1');
    expect(apiFetchMock.mock.calls[3][1]).toEqual({ method: 'POST', ownerToken: 'owner-tok' });
  });

  it('显式 ownerToken 优先（null 表示不发送）', async () => {
    setSessionIdentity('sess-1', 'owner-tok');
    await fetchGoalRepairPreview('sess-1', 'explicit');
    expect(apiFetchMock.mock.calls[0][1]).toEqual({ ownerToken: 'explicit' });
    await fetchGoalRepairPreview('sess-1', null);
    expect(apiFetchMock.mock.calls[1][1]).toEqual({ ownerToken: null });
  });
});
