import { describe, expect, it } from 'vitest';
import { focusCommitsUserView } from './focus-origin';

describe('focusCommitsUserView', () => {
  it('a user-clicked focus commits the viewport as user intent', () => {
    expect(focusCommitsUserView('user')).toBe(true);
  });

  // 视觉闭环 QA Case 1 实测：Agent 图层挂载后的自动取景也走用户通道提交
  // set_view，与服务端同一批 step 结果的 layer_upsert 做 CAS 竞争 → 409。
  it("an agent-driven framing only moves the camera (no set_view mutation)", () => {
    expect(focusCommitsUserView('agent')).toBe(false);
  });

  it('a missing origin keeps the pre-existing behaviour (treated as user)', () => {
    expect(focusCommitsUserView(null)).toBe(true);
    expect(focusCommitsUserView(undefined)).toBe(true);
  });
});
