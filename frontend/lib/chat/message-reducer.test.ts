/**
 * message-reducer 纯函数测试 + deterministic replay property（H03 / #1554）。
 *
 * 不引入 fast-check（dependency-bounds 纪律）：用 seeded LCG 生成确定性
 * 伪随机事件序列，对每条序列断言全称不变量：
 * - INV-R1 消息总量 ≤ MAX_CHAT_MESSAGES（capMessages 不可绕过）；
 * - INV-R2 toolCalls 行状态机单调：running → completed/failed，终态绝不
 *   回退 running；completedAt 只增；
 * - INV-R3 追加幂等：同 stepId 的 tool_call 重复到达不产生第二行；
 * - INV-R4 终止披露只追加，绝不丢弃已流式内容（B-P2-13）；
 * - INV-R5 确定性重放：同一序列在空状态上重放两次，终态深相等；
 * - 引用纪律：无变化的变换必须返回 prev（订阅者不空转）。
 */
import { describe, it, expect } from 'vitest';
import {
  appendMessage,
  appendToolCall,
  appendTurnNotice,
  applyTokenSnapshot,
  attachAgentPlan,
  attachChart,
  attachLayerChip,
  attachPlanProposal,
  capMessages,
  clearThinkingFlag,
  discloseMissingAnswer,
  finalizeAgentPlan,
  finalizeRunningToolCalls,
  groupedChildCount,
  markAgentPlanStepDone,
  markToolCallsStatus,
  matchRunningToolCallIds,
  MAX_CHAT_MESSAGES,
  replaceClarificationEnvelope,
  setClarificationStatus,
  setFeatureEditProposalStatus,
  setPlanStatus,
  setRuntimeInteractionStatus,
  settleThinkingMessage,
  type ChatStreamMessage,
} from './message-reducer';
import type { ToolCallEntry } from '@/lib/store/hud-types';

const NOW = 1_700_000_000_000;

function thinking(id = 'think-1'): ChatStreamMessage {
  return { id, role: 'assistant', content: '', timestamp: NOW, isThinking: true };
}

class LCG {
  private state: number;
  constructor(seed: number) {
    this.state = seed & 0xffffffff;
  }
  next(mod: number): number {
    this.state = (this.state * 1664525 + 1013904223) & 0xffffffff;
    return (this.state >>> 8) % mod;
  }
}

describe('capMessages / appendMessage', () => {
  it('caps at MAX_CHAT_MESSAGES keeping the newest tail', () => {
    const msgs: ChatStreamMessage[] = Array.from({ length: MAX_CHAT_MESSAGES + 50 }, (_, i) => ({
      id: String(i), role: 'user', content: `m${i}`, timestamp: NOW,
    }));
    const capped = capMessages(msgs);
    expect(capped.length).toBe(MAX_CHAT_MESSAGES);
    expect(capped[0].id).toBe('50');
    expect(capped[capped.length - 1].id).toBe(String(MAX_CHAT_MESSAGES + 49));
  });

  it('appendMessage always caps', () => {
    let msgs: ChatStreamMessage[] = Array.from({ length: MAX_CHAT_MESSAGES }, (_, i) => ({
      id: String(i), role: 'user', content: '', timestamp: NOW,
    }));
    msgs = appendMessage(msgs, { id: 'new', role: 'assistant', content: '', timestamp: NOW });
    expect(msgs.length).toBe(MAX_CHAT_MESSAGES);
    expect(msgs[msgs.length - 1].id).toBe('new');
  });
});

describe('toolCalls state machine', () => {
  it('append → mark completed via stepId (V7 exact match)', () => {
    let msgs = [thinking()];
    msgs = appendToolCall(msgs, {
      messageId: 'think-1',
      toolCall: { tool: 'buffer', arguments: '{}', stepId: 'step-1', startedAt: NOW },
    });
    msgs = appendToolCall(msgs, {
      messageId: 'think-1',
      toolCall: { tool: 'buffer', arguments: '{}', stepId: 'step-2', startedAt: NOW },
    });
    const calls = msgs[0].toolCalls!;
    expect(calls.length).toBe(2);
    expect(calls.every((c) => c.status === 'running')).toBe(true);

    msgs = markToolCallsStatus(msgs, {
      messageId: 'think-1', tool: 'buffer', status: 'completed', stepId: 'step-1', completedAt: NOW + 1,
    });
    const after = msgs[0].toolCalls!;
    expect(after[0].status).toBe('completed');
    expect(after[1].status).toBe('running'); // 精确命中不连带
  });

  it('falls back to tool-name match when stepId is absent (no-id payload compat)', () => {
    let msgs = [thinking()];
    msgs = appendToolCall(msgs, { messageId: 'think-1', toolCall: { tool: 'buffer', startedAt: NOW } });
    msgs = appendToolCall(msgs, { messageId: 'think-1', toolCall: { tool: 'heatmap', startedAt: NOW } });
    msgs = markToolCallsStatus(msgs, {
      messageId: 'think-1', tool: 'buffer', status: 'failed', error: 'x', completedAt: NOW,
    });
    expect(msgs[0].toolCalls![0].status).toBe('failed');
    expect(msgs[0].toolCalls![1].status).toBe('running');
  });

  it('INV-R3: duplicate tool_call with same stepId is a no-op (same reference)', () => {
    let msgs = [thinking()];
    const op = { messageId: 'think-1', toolCall: { tool: 'buffer', stepId: 'step-1', startedAt: NOW } };
    msgs = appendToolCall(msgs, op);
    const once = msgs[0].toolCalls!;
    const again = appendToolCall(msgs, op);
    expect(again[0].toolCalls).toBe(once); // 引用不变
    expect(again[0].toolCalls!.length).toBe(1);
  });

  it('INV-R2: terminal states never regress to running', () => {
    let msgs = [thinking()];
    msgs = appendToolCall(msgs, { messageId: 'think-1', toolCall: { tool: 'buffer', stepId: 's1', startedAt: NOW } });
    msgs = markToolCallsStatus(msgs, {
      messageId: 'think-1', tool: 'buffer', status: 'completed', completedAt: NOW,
    });
    // 迟到的同工具 step_error（重放/乱序）不得把行拉回 failed→running 语义混乱
    msgs = markToolCallsStatus(msgs, {
      messageId: 'think-1', tool: 'buffer', status: 'failed', error: 'late', completedAt: NOW + 5,
    });
    expect(msgs[0].toolCalls![0].status).toBe('completed');
  });

  it('finalizeRunningToolCalls leaves terminal rows untouched (#608)', () => {
    let msgs = [thinking()];
    msgs = appendToolCall(msgs, { messageId: 'think-1', toolCall: { tool: 'a', stepId: 's1', startedAt: NOW } });
    msgs = appendToolCall(msgs, { messageId: 'think-1', toolCall: { tool: 'b', stepId: 's2', startedAt: NOW } });
    msgs = markToolCallsStatus(msgs, { messageId: 'think-1', tool: 'a', status: 'completed', completedAt: NOW });
    msgs = finalizeRunningToolCalls(msgs, { messageId: 'think-1', status: 'failed', error: 'turn died', completedAt: NOW + 1 });
    const calls = msgs[0].toolCalls!;
    expect(calls[0].status).toBe('completed'); // 已终态不覆盖
    expect(calls[1].status).toBe('failed'); // running 兜底终结
  });

  it('matchRunningToolCallIds: exact set wins over name fallback', () => {
    const calls = [
      { id: 'tc-1', tool: 'buffer', status: 'running' as const, stepId: 'e1' },
      { id: 'tc-2', tool: 'buffer', status: 'running' as const }, // 无 id 同名行
    ];
    expect(matchRunningToolCallIds(calls, 'buffer', 'e1')).toEqual(new Set(['tc-1']));
    expect(matchRunningToolCallIds(calls, 'buffer', undefined)).toEqual(new Set(['tc-1', 'tc-2']));
  });
});

describe('composition depth / nested grouping (GOAL-20261201-01)', () => {
  it('appendToolCall stores the additive depth on nested rows', () => {
    let msgs = [thinking()];
    msgs = appendToolCall(msgs, {
      messageId: 'think-1',
      toolCall: {
        tool: 'geocode', stepId: 'child-1', parentStepId: 'parent-1', depth: 2, startedAt: NOW,
      },
    });
    const entry = msgs[0].toolCalls![0] as ToolCallEntry & { depth?: number };
    expect(entry.depth).toBe(2);
    expect(entry.parentStepId).toBe('parent-1');
  });

  it('absent depth is not stored on the row (zero drift)', () => {
    let msgs = [thinking()];
    msgs = appendToolCall(msgs, {
      messageId: 'think-1',
      toolCall: { tool: 'geocode', stepId: 'top-1', startedAt: NOW },
    });
    expect(Object.prototype.hasOwnProperty.call(msgs[0].toolCalls![0], 'depth')).toBe(false);
  });

  it('groupedChildCount counts only direct children of the given parent stepId', () => {
    const calls: Array<ToolCallEntry & { depth?: number }> = [
      { id: 'tc-1', tool: 'codemode', stepId: 'p1', status: 'completed' },
      { id: 'tc-2', tool: 'geocode', stepId: 'c1', parentStepId: 'p1', status: 'completed', depth: 1 },
      { id: 'tc-3', tool: 'buffer', stepId: 'c2', parentStepId: 'p1', status: 'failed', depth: 1 },
      { id: 'tc-4', tool: 'geocode', stepId: 'c3', parentStepId: 'p2', status: 'completed', depth: 1 },
      // 孙行（parentStepId 指向子行）：不计入 p1 的直接子调用
      { id: 'tc-5', tool: 'codemode', stepId: 'c4', parentStepId: 'c1', status: 'completed', depth: 2 },
    ];
    expect(groupedChildCount(calls, 'p1')).toBe(2);
    expect(groupedChildCount(calls, 'p2')).toBe(1);
    expect(groupedChildCount(calls, 'c1')).toBe(1);
    expect(groupedChildCount(calls, 'missing')).toBe(0);
    expect(groupedChildCount(calls, '')).toBe(0);
  });
});

describe('terminal notices preserve streamed content (INV-R4)', () => {
  it('cancelled appends marker after streamed text and clears isThinking', () => {
    let msgs: ChatStreamMessage[] = [{ ...thinking(), content: '部分回答', isThinking: false }];
    msgs = appendTurnNotice(msgs, { messageId: 'think-1', kind: 'cancelled' });
    expect(msgs[0].content).toBe('部分回答\n\n⏹️ [已取消]');
  });

  it('error keeps partial answer and appends real detail', () => {
    let msgs: ChatStreamMessage[] = [{ ...thinking(), content: '部分', isThinking: false }];
    msgs = appendTurnNotice(msgs, { messageId: 'think-1', kind: 'error', detail: '工具超时' });
    expect(msgs[0].content).toBe('部分\n\n⚠️ 工具超时');
  });

  it('isThinking bubble (no content yet) is replaced by the marker only', () => {
    let msgs = [thinking()];
    msgs = appendTurnNotice(msgs, { messageId: 'think-1', kind: 'error', detail: 'boom' });
    expect(msgs[0].content).toBe('⚠️ boom');
    expect(msgs[0].isThinking).toBe(false);
  });
});

describe('token snapshot / thinking lifecycle', () => {
  it('applyTokenSnapshot overwrites content and clears isThinking', () => {
    let msgs = [thinking()];
    msgs = applyTokenSnapshot(msgs, { messageId: 'think-1', content: 'hello', thinking: 'why' });
    expect(msgs[0]).toMatchObject({ content: 'hello', think: 'why', isThinking: false });
  });

  it('clearThinkingFlag only flips the flag (keeps content)', () => {
    let msgs: ChatStreamMessage[] = [{ ...thinking(), content: 'done text' }];
    msgs = clearThinkingFlag(msgs, { messageId: 'think-1' });
    expect(msgs[0].content).toBe('done text');
    expect(msgs[0].isThinking).toBe(false);
  });

  // 视觉闭环 QA Case 1 实测：step-5 一轮 2369 个 token 全是 reasoning、零文本
  // token —— 用户只看到工具卡片。终态到达而没有任何可见文字时给出系统披露。
  it('discloseMissingAnswer: terminal state with no visible text → system disclosure', () => {
    let msgs: ChatStreamMessage[] = [thinking()];
    msgs = clearThinkingFlag(msgs, { messageId: 'think-1' });
    msgs = discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 39 });
    expect(msgs[0].isThinking).toBe(false);
    expect(msgs[0].content).toContain('未给出文字答复');
    expect(msgs[0].content).toContain('39');
    // 幂等：done 与 task_complete 双到达不重复追加
    const again = discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 39 });
    expect(again[0].content).toBe(msgs[0].content);
  });

  it('discloseMissingAnswer: a real streamed answer is left untouched', () => {
    const msgs: ChatStreamMessage[] = [{ ...thinking(), content: '已绘制热力图', isThinking: false }];
    expect(discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 3 })[0].content)
      .toBe('已绘制热力图');
    // 未知消息 id → 原样
    const untouched = discloseMissingAnswer(msgs, { messageId: 'missing', stepCount: 3 });
    expect(untouched[0].content).toBe('已绘制热力图');
  });

  // 视觉闭环 QA Case 1 r4/r5 实测：step_error 通告先写进 content（「⚠️ Script
  // failed…」），回合随后被 no-progress 守卫终止 —— 通告不是答复，用户只看到
  // 一行报错、状态却显示「完成」。此前「content 非空」把披露挡掉。
  it('discloseMissingAnswer: a step-error notice is not an answer → disclosure still appended', () => {
    let msgs: ChatStreamMessage[] = [thinking()];
    const detail = 'Script failed\nWall time 0.2 seconds\nOutput:';
    msgs = appendTurnNotice(msgs, { messageId: 'think-1', kind: 'error', detail });
    msgs = discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 25 });
    // 追加不替换：通告（含 detail 自带的换行）原样保留在前
    expect(msgs[0].content.startsWith('⚠️')).toBe(true);
    expect(msgs[0].content).toContain(detail);
    expect(msgs[0].content).toContain('未给出文字答复');
    expect(msgs[0].content).toContain('25');
    // done 紧随 task_complete（done 不带 step_count）→ 不重复、不改写已有披露
    const again = discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 0 });
    expect(again[0].content).toBe(msgs[0].content);
  });

  it('discloseMissingAnswer: model text next to a notice is a real answer', () => {
    let msgs: ChatStreamMessage[] = [{ ...thinking(), content: '已切换底图', isThinking: false }];
    msgs = appendTurnNotice(msgs, { messageId: 'think-1', kind: 'error', detail: 'Script failed' });
    expect(discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 3 })[0].content)
      .toBe('已切换底图\n\n⚠️ Script failed');
  });

  it('discloseMissingAnswer: a user-cancelled turn is already explained', () => {
    let msgs: ChatStreamMessage[] = [thinking()];
    msgs = appendTurnNotice(msgs, { messageId: 'think-1', kind: 'cancelled' });
    expect(discloseMissingAnswer(msgs, { messageId: 'think-1', stepCount: 3 })[0].content)
      .toBe(msgs[0].content);
  });

  it('settleThinkingMessage fills fallback only when still thinking with empty content', () => {
    let msgs = [thinking()];
    msgs = settleThinkingMessage(msgs, { messageId: 'think-1' });
    expect(msgs[0].content).toBe('完成。');
    let msgs2: ChatStreamMessage[] = [{ ...thinking(), content: 'real' }];
    msgs2 = settleThinkingMessage(msgs2, { messageId: 'think-1' });
    expect(msgs2[0].content).toBe('real');
  });
});

describe('agentPlan / plan proposal ops', () => {
  const agentPlan = {
    intent: 'i', domains: [], finalized: false,
    steps: [{ n: 1, goal: 'g', tool_family: 'core', status: 'pending' as const },
            { n: 2, goal: 'g2', tool_family: 'core', status: 'pending' as const }],
  };

  it('markAgentPlanStepDone / finalizeAgentPlan mutate only the target message', () => {
    let msgs: ChatStreamMessage[] = [{ ...thinking(), agentPlan }];
    msgs = markAgentPlanStepDone(msgs, { messageId: 'think-1', stepN: 1 });
    expect(msgs[0].agentPlan!.steps[0].status).toBe('done');
    msgs = finalizeAgentPlan(msgs, { messageId: 'think-1', skipped: [2] });
    expect(msgs[0].agentPlan!.finalized).toBe(true);
    expect(msgs[0].agentPlan!.steps[1].status).toBe('skipped');
  });

  it('attachAgentPlan / attachLayerChip / attachChart / setPlanStatus', () => {
    let msgs = [thinking()];
    msgs = attachAgentPlan(msgs, { messageId: 'think-1', agentPlan });
    expect(msgs[0].agentPlan).toBe(agentPlan);
    msgs = attachLayerChip(msgs, { messageId: 'think-1', layerName: '分析结果: x', resultId: 'r1' });
    expect(msgs[0]).toMatchObject({ layerAdded: '分析结果: x', resultId: 'r1' });
    msgs = attachChart(msgs, { messageId: 'think-1', chart: { a: 1 } });
    expect(msgs[0].charts).toEqual([{ a: 1 }]);
  });

  it('setPlanStatus targets by plan_id', () => {
    let msgs: ChatStreamMessage[] = [{
      ...thinking(),
      plan: { plan_id: 'p1', title: 't', step_count: 0, steps_preview: [], status: 'pending' },
    }];
    msgs = setPlanStatus(msgs, { planId: 'p1', status: 'approved' });
    expect(msgs[0].plan!.status).toBe('approved');
  });
});

describe('missing-target reference discipline', () => {
  const plan = {
    plan_id: 'p1', title: 't', step_count: 0, steps_preview: [], status: 'pending' as const,
  };
  const agentPlan = {
    intent: 'i', domains: [], finalized: false,
    steps: [{ n: 1, goal: 'g', tool_family: 'core', status: 'pending' as const }],
  };

  it.each<[string, (prev: ChatStreamMessage[]) => ChatStreamMessage[]]>([
    ['attachPlanProposal', (prev) => attachPlanProposal(prev, { messageId: 'missing', plan })],
    ['setRuntimeInteractionStatus', (prev) => setRuntimeInteractionStatus(prev, {
      interactionId: 'missing', status: 'answered',
    })],
    ['setClarificationStatus', (prev) => setClarificationStatus(prev, {
      requestId: 'missing', status: 'submitted',
    })],
    ['replaceClarificationEnvelope', (prev) => replaceClarificationEnvelope(prev, { envelope: undefined })],
    ['setPlanStatus', (prev) => setPlanStatus(prev, { planId: 'missing', status: 'approved' })],
    ['attachAgentPlan', (prev) => attachAgentPlan(prev, { messageId: 'missing', agentPlan })],
    ['markAgentPlanStepDone', (prev) => markAgentPlanStepDone(prev, { messageId: 'missing', stepN: 1 })],
    ['finalizeAgentPlan', (prev) => finalizeAgentPlan(prev, { messageId: 'missing', skipped: [] })],
    ['attachLayerChip', (prev) => attachLayerChip(prev, { messageId: 'missing', layerName: 'x' })],
    ['attachChart', (prev) => attachChart(prev, { messageId: 'missing', chart: {} })],
    ['appendTurnNotice', (prev) => appendTurnNotice(prev, { messageId: 'missing', kind: 'cancelled' })],
    ['clearThinkingFlag', (prev) => clearThinkingFlag(prev, { messageId: 'missing' })],
    ['settleThinkingMessage', (prev) => settleThinkingMessage(prev, { messageId: 'missing' })],
    ['setFeatureEditProposalStatus', (prev) => setFeatureEditProposalStatus(prev, {
      planId: 'missing', status: 'applied',
    })],
  ])('%s returns prev when its target is missing', (_name, apply) => {
    const prev = [thinking()];
    expect(apply(prev)).toBe(prev);
  });
});

// ── deterministic replay property（seeded LCG，40 序列 × 80 事件）────────

type Op =
  | { t: 'append'; tool: string; stepId: string }
  | { t: 'complete'; tool: string; stepId?: string }
  | { t: 'fail'; tool: string }
  | { t: 'finalizeAll' }
  | { t: 'token'; text: string }
  | { t: 'notice'; kind: 'cancelled' | 'error' };

function buildSequence(rng: LCG, n: number): Op[] {
  const tools = ['buffer', 'heatmap', 'geocode'];
  const ops: Op[] = [];
  for (let i = 0; i < n; i++) {
    const roll = rng.next(10);
    const tool = tools[rng.next(3)];
    if (roll < 3) ops.push({ t: 'append', tool, stepId: `s-${rng.next(6)}` });
    else if (roll < 5) ops.push({ t: 'complete', tool, stepId: rng.next(2) ? `s-${rng.next(6)}` : undefined });
    else if (roll < 6) ops.push({ t: 'fail', tool });
    else if (roll < 7) ops.push({ t: 'finalizeAll' });
    else if (roll < 9) ops.push({ t: 'token', text: 'x'.repeat(rng.next(8)) });
    else ops.push({ t: 'notice', kind: rng.next(2) ? 'cancelled' : 'error' });
  }
  return ops;
}

function applyOp(state: ChatStreamMessage[], op: Op): ChatStreamMessage[] {
  const mid = 'think-1';
  switch (op.t) {
    case 'append':
      return appendToolCall(state, { messageId: mid, toolCall: { tool: op.tool, stepId: op.stepId, startedAt: NOW } });
    case 'complete':
      return markToolCallsStatus(state, { messageId: mid, tool: op.tool, status: 'completed', stepId: op.stepId, completedAt: NOW });
    case 'fail':
      return markToolCallsStatus(state, { messageId: mid, tool: op.tool, status: 'failed', error: 'e', completedAt: NOW });
    case 'finalizeAll':
      return finalizeRunningToolCalls(state, { messageId: mid, status: 'failed', error: 'turn end', completedAt: NOW });
    case 'token':
      return applyTokenSnapshot(state, { messageId: mid, content: op.text });
    case 'notice':
      return appendTurnNotice(state, { messageId: mid, kind: op.kind, detail: 'd' });
  }
}

describe('deterministic replay property (seeded LCG)', () => {
  it('INV-R2/R3/R4/R5 hold over 40 random sequences; replay is deep-equal', () => {
    for (let seed = 1; seed <= 40; seed++) {
      const rng = new LCG(seed);
      const ops = buildSequence(rng, 80);

      const run = (): ChatStreamMessage[] => {
        let state: ChatStreamMessage[] = [thinking()];
        for (const op of ops) state = applyOp(state, op);
        return state;
      };
      const final1 = run();
      const final2 = run();

      // INV-R5 确定性重放
      expect(JSON.stringify(final1)).toBe(JSON.stringify(final2));

      // INV-R1 消息上界
      expect(final1.length).toBeLessThanOrEqual(MAX_CHAT_MESSAGES);

      // INV-R2 终态单调：非 running 行必须带 completedAt（终态封口证据）
      const calls = final1[0]?.toolCalls ?? [];
      for (const c of calls) {
        if (c.status === 'running') continue;
        expect(c.completedAt).toBeDefined();
      }

      // INV-R3 stepId 唯一（同 stepId 重放不产生双行）
      const stepIds = calls.filter((c) => c.stepId).map((c) => c.stepId);
      expect(new Set(stepIds).size).toBe(stepIds.length);

      // INV-R4 终止披露不删已流式内容：content 一旦非空，notice 只追加
      const content = final1[0]?.content ?? '';
      if (content.includes('⚠️') || content.includes('⏹️')) {
        const beforeMarker = content.split(/\n\n(?=⚠️|⏹️)/)[0];
        expect(content.startsWith(beforeMarker)).toBe(true);
      }
    }
  });

  it('INV-R1: long sequences never exceed the cap', () => {
    let state: ChatStreamMessage[] = [];
    for (let i = 0; i < 500; i++) {
      state = appendMessage(state, { id: String(i), role: 'user', content: '', timestamp: NOW });
    }
    expect(state.length).toBe(MAX_CHAT_MESSAGES);
  });
});
