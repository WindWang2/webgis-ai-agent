/**
 * Chat 流消息纯 reducer（H03 / #1554）。
 *
 * use-sse-stream 的消息变换此前全部内联在 onEvent 的 if/else 链里的
 * setMessages 闭包中（hook 1362 行的主要体量）。本模块把**消息数组的
 * 全部变换**抽为纯函数：`(prev, args) => next`，无 store/window/随机
 * 访问，时间戳一律由调用方传入 —— 可做 deterministic replay 测试
 * （乱序/重复/终态后迟到事件喂入，断言不变量）。
 *
 * 纪律：
 * - 每个函数在目标消息不存在或无变化时原样返回 `prev`（保持引用恒定，
 *   React/zustand 订阅者不空转）；
 * - 追加类变换内置 capMessages 上界（FE-P3-2，≤200 条）；
 * - 终态不回退：toolCalls 行一旦终态，后续同 id 事件不得改回 running。
 */
import type { ToolCallEntry, PlanProposalPayload } from '@/lib/store/hud-types';
import { t } from '@/lib/i18n/t';
import type { AgentPlanState } from '@/lib/types/agent-plan';
import type { ClarificationCardState, ClarificationStatus } from '@/lib/types/clarification';
import { sanitizeAnswerText } from '@/lib/chat/answer-text';

export interface ChatStreamMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date | number | null;
  isThinking?: boolean;
  think?: string;
  charts?: unknown[];
  toolCalls?: ToolCallEntry[];
  plan?: PlanProposalPayload;
  agentPlan?: AgentPlanState;
  layerAdded?: string;
  resultId?: string;
  /** 方向 3：requirement IR blocking 澄清卡片（SSE clarification 事件挂载）。 */
  clarification?: ClarificationCardState;
  /** G29：Pi 原生运行中交互卡片（SSE pi_interaction 事件挂载；当前 run 阻塞中）。 */
  runtimeInteractions?: import('@/lib/types/runtime-interaction').RuntimeInteractionCardState[];
  /** G28：任务完成语义卡（task_complete.goal_satisfaction 挂载）。 */
  goalSatisfaction?: import('@/lib/types/goal-satisfaction').GoalSatisfactionView;
  /** /goal 03：要素编辑提案卡状态（EditProposalCard 渲染）。 */
  featureEditProposal?: import('@/lib/types/feature-edit').FeatureEditProposalState;
  /** G36（ADR-0291）：用户消息的视觉附件（乐观 chips + receipt 状态回填 +
   * 会话恢复；thumbUrl 仅本地预览，恢复态走受权缩略图端点）。 */
  attachments?: VisualAttachmentView[];
  /** G43（ADR-0295）：本轮上下文装配回执摘要（SSE turn_context_receipt
   * 事件回填 + 会话恢复；完整回执按 session+turn 拉取）。 */
  turnContextReceipt?: import('@/lib/api/turnContext').TurnContextReceiptSummary;
  [key: string]: unknown;
}

/** G36：用户消息附件的视图状态（receipt 事件回填 status/reason）。 */
export interface VisualAttachmentView {
  evidence_id: string;
  source_type: string;
  label?: string;
  thumbUrl?: string;
  mapspec_revision?: number | null;
  viewport_hash?: string;
  /** pending | sent | refused（attachment_receipt 事件回填）。 */
  status?: 'pending' | 'sent' | 'refused';
  reason?: string;
}

export type ToolCallStatus = 'completed' | 'failed';

/** FE-P3-2: 消息总量上界（与 results registry 的有界哲学一致）。 */
export const MAX_CHAT_MESSAGES = 200;

export function capMessages(messages: ChatStreamMessage[]): ChatStreamMessage[] {
  if (messages.length <= MAX_CHAT_MESSAGES) return messages;
  return messages.slice(messages.length - MAX_CHAT_MESSAGES);
}

/** 追加一条消息（唯一入口，强制 capMessages）。 */
export function appendMessage(
  prev: ChatStreamMessage[],
  msg: ChatStreamMessage,
): ChatStreamMessage[] {
  return capMessages([...prev, msg]);
}

function findIndexById(prev: ChatStreamMessage[], messageId: string): number {
  if (!messageId) return -1;
  return prev.findIndex((m) => m.id === messageId);
}

/** map 变换未命中任何目标时保持数组引用恒定。 */
function mapMessages(
  prev: ChatStreamMessage[],
  update: (message: ChatStreamMessage, index: number) => ChatStreamMessage,
): ChatStreamMessage[] {
  let changed = false;
  const next = prev.map((message, index) => {
    const updated = update(message, index);
    if (updated !== message) changed = true;
    return updated;
  });
  return changed ? next : prev;
}

/**
 * TokenBatcher flush 快照应用：覆盖目标消息的 content/think，翻转
 * isThinking。目标不存在（会话已切换等）时原样返回。
 */
export function applyTokenSnapshot(
  prev: ChatStreamMessage[],
  args: { messageId: string; content: string; thinking?: string },
): ChatStreamMessage[] {
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  const target = prev[idx];
  const updated = [...prev];
  updated[idx] = {
    ...target,
    // 模型偶尔把工具调用协议标记（</tool_call_…> 等）当正文吐出 ——
    // 入消息存储前先过通用清洗（见 answer-text），气泡不显示协议产物。
    content: sanitizeAnswerText(args.content),
    think: args.thinking || target.think,
    isThinking: false,
  };
  return updated;
}

export interface NewToolCall {
  tool: string;
  arguments?: string;
  stepId?: string;
  /** ADR-0288：嵌套调用的父 step_id（渲染为子行；顶层缺席）。 */
  parentStepId?: string;
  /** 组合嵌套深度（仅嵌套调用载荷携带；1 = 第一层，2 = 更深）。 */
  depth?: number;
  startedAt: number;
}

/**
 * 追加一条 running 工具行。幂等：载荷带 stepId 且该 stepId 已有行时
 * 跳过 —— 断线重连/重放（seenEventIds 之外的语义重复）不会产生双行。
 */
export function appendToolCall(
  prev: ChatStreamMessage[],
  args: { messageId: string; toolCall: NewToolCall },
): ChatStreamMessage[] {
  const { tool, arguments: toolArgs, stepId, parentStepId, depth, startedAt } = args.toolCall;
  if (!tool) return prev;
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  const existing = prev[idx].toolCalls ?? [];
  if (stepId && existing.some((c) => c.stepId === stepId)) return prev;
  // depth 为组合嵌套的 additive 字段（顶层行缺席）—— 只在数字在场时落库。
  const entry: ToolCallEntry = {
    id: `tc-${existing.length + 1}`,
    tool,
    arguments: typeof toolArgs === 'string' ? toolArgs : undefined,
    status: 'running' as const,
    startedAt,
    ...(stepId ? { stepId } : {}),
    ...(parentStepId ? { parentStepId } : {}),
    ...(typeof depth === 'number' ? { depth } : {}),
  };
  const next: ToolCallEntry[] = [...existing, entry];
  const copy = [...prev];
  copy[idx] = { ...prev[idx], toolCalls: next };
  return copy;
}

/**
 * GOAL-20261201-01：统计挂靠在指定父 stepId 下的直接子调用数（父行
 * 「N 个子调用」徽标）。parentStepId 为空或无匹配时返回 0。
 */
export function groupedChildCount(calls: ToolCallEntry[], parentStepId: string): number {
  if (!parentStepId) return 0;
  let count = 0;
  for (const call of calls) {
    if (call.parentStepId === parentStepId) count += 1;
  }
  return count;
}

/**
 * V7（review MAJOR-3）匹配纪律（F422 收口）：
 * - stepId 在场：先用精确 stepId 命中集；无精确命中时，只回落匹配**自身未带
 *   stepId** 的同工具 legacy 行（无法按 id 排除的旧行），**绝不**匹配携带其它
 *   stepId 的同名运行中行（迟到/缺失行 A 的终态事件不得误杀正在运行的 B）。
 * - stepId 缺席：按工具名匹配 running 行（兼容无 id 载荷）。
 * 只匹配 running 行（终态不回退）。
 */
export function matchRunningToolCallIds(
  calls: ToolCallEntry[],
  tool: string,
  stepId?: string,
): Set<string> {
  const running = calls.filter((c) => c.status === 'running');
  let matched: ToolCallEntry[];
  if (stepId) {
    const exact = running.filter((c) => c.stepId === stepId);
    matched = exact.length > 0
      ? exact
      : running.filter((c) => c.tool === tool && !c.stepId);
  } else {
    matched = running.filter((c) => c.tool === tool);
  }
  return new Set(matched.map((c) => c.id));
}

/** 终态迁移（step_result=completed / step_error·step_cancelled=failed）。 */
export function markToolCallsStatus(
  prev: ChatStreamMessage[],
  args: {
    messageId: string;
    tool: string;
    status: ToolCallStatus;
    error?: string;
    stepId?: string;
    extra?: Partial<ToolCallEntry>;
    completedAt: number;
  },
): ChatStreamMessage[] {
  const { messageId, tool, status, error, stepId, extra, completedAt } = args;
  if (!tool) return prev;
  const idx = findIndexById(prev, messageId);
  if (idx === -1) return prev;
  const calls = prev[idx].toolCalls;
  if (!calls || calls.length === 0) return prev;
  const matchedIds = matchRunningToolCallIds(calls, tool, stepId);
  if (matchedIds.size === 0) return prev;
  let changed = false;
  const next = calls.map((c) => {
    if (!matchedIds.has(c.id)) return c;
    changed = true;
    return {
      ...c,
      status,
      ...(status === 'failed' && error ? { error } : {}),
      ...(extra ?? {}),
      completedAt,
    };
  });
  if (!changed) return prev;
  const copy = [...prev];
  copy[idx] = { ...prev[idx], toolCalls: next };
  return copy;
}

/**
 * #608: 流级兜底 —— turn 死亡/收尾时仍未收到终态的 running 行一次性
 * 终结，spinner 不再永久旋转。已终态的行绝不覆盖。
 */
export function finalizeRunningToolCalls(
  prev: ChatStreamMessage[],
  args: { messageId: string; status: ToolCallStatus; error?: string; completedAt: number },
): ChatStreamMessage[] {
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  const calls = prev[idx].toolCalls;
  if (!calls || calls.length === 0) return prev;
  if (!calls.some((c) => c.status === 'running')) return prev;
  const next = calls.map((c) =>
    c.status === 'running'
      ? {
          ...c,
          status: args.status,
          ...(args.status === 'failed' && args.error ? { error: args.error } : {}),
          completedAt: args.completedAt,
        }
      : c,
  );
  const copy = [...prev];
  copy[idx] = { ...prev[idx], toolCalls: next };
  return copy;
}

/** Plan Mode：propose_plan 结果摘要挂到当前消息（PlanProposalCard 渲染）。 */
export function attachPlanProposal(
  prev: ChatStreamMessage[],
  args: { messageId: string; plan: PlanProposalPayload },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) => (m.id === args.messageId ? { ...m, plan: args.plan } : m));
}

/**
 * 方向 3：clarification envelope 挂到当前助手消息（ClarificationCard 渲染）。
 *
 * 幂等：同一 request_id 已挂载（重连重放/seen-id 之外的语义重复）时原样
 * 返回；新 envelope（context 变化）覆盖旧卡片（旧 request_id 的答案已被
 * 服务端 CAS 拒绝路径保护，前端覆盖只影响展示）。
 */
export function attachClarification(
  prev: ChatStreamMessage[],
  args: { messageId: string; clarification: ClarificationCardState },
): ChatStreamMessage[] {
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  const existing = prev[idx].clarification;
  if (existing && existing.envelope.request_id === args.clarification.envelope.request_id
    && existing.status === args.clarification.status) {
    return prev;
  }
  const copy = [...prev];
  copy[idx] = { ...prev[idx], clarification: args.clarification };
  return copy;
}

/**
 * G28（A24）：task_complete.goal_satisfaction 挂到本轮助手消息
 * （GoalSatisfactionCard 渲染 —— 「计算完成、地图等待显示」≠「任务失败」）。
 *
 * 覆盖语义：终态载荷每轮一份，新 verdict 直接覆盖旧卡（同 messageId）；
 * 解析为 null 的载荷不挂载（零漂移）。
 */
export function attachGoalSatisfaction(
  prev: ChatStreamMessage[],
  args: { messageId: string; goal: import('@/lib/types/goal-satisfaction').GoalSatisfactionView },
): ChatStreamMessage[] {
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  const copy = [...prev];
  copy[idx] = { ...prev[idx], goalSatisfaction: args.goal };
  return copy;
}

/** G29：挂载/更新运行中交互卡（同消息可并存多条 —— 按 interactionId 去重）。 */
export function upsertRuntimeInteraction(
  prev: ChatStreamMessage[],
  args: { messageId: string; card: import('@/lib/types/runtime-interaction').RuntimeInteractionCardState },
): ChatStreamMessage[] {
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  const existing = prev[idx].runtimeInteractions ?? [];
  const at = existing.findIndex((c) => c.interactionId === args.card.interactionId);
  const next = at === -1
    ? [...existing, args.card]
    : existing.map((c, i) => (i === at ? { ...c, ...args.card } : c));
  const copy = [...prev];
  copy[idx] = { ...prev[idx], runtimeInteractions: next };
  return copy;
}

/** G29：交互卡状态迁移（submitting/answered/终态/error）。 */
export function setRuntimeInteractionStatus(
  prev: ChatStreamMessage[],
  args: {
    interactionId: string;
    status: import('@/lib/types/runtime-interaction').RuntimeInteractionStatus;
    errorCode?: string;
    answerDisplay?: string;
    answerKind?: string;
    resolveEvidence?: string;
  },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) => {
    if (!m.runtimeInteractions?.some((c) => c.interactionId === args.interactionId)) return m;
    return {
      ...m,
      runtimeInteractions: m.runtimeInteractions.map((c) =>
        c.interactionId === args.interactionId
          ? {
              ...c,
              status: args.status,
              ...(args.errorCode ? { errorCode: args.errorCode } : {}),
              ...(args.answerDisplay ? { answerDisplay: args.answerDisplay } : {}),
              ...(args.answerKind ? { answerKind: args.answerKind } : {}),
              ...(args.resolveEvidence ? { resolveEvidence: args.resolveEvidence } : {}),
            }
          : c,
      ),
    };
  });
}

/** 卡片状态迁移（提交中/已提交/过期/出错）与提交回显。 */
export function setClarificationStatus(
  prev: ChatStreamMessage[],
  args: {
    requestId: string;
    status: ClarificationStatus;
    errorCode?: string;
    submittedAnswers?: Record<string, string>;
  },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) =>
    m.clarification?.envelope.request_id === args.requestId
      ? {
          ...m,
          clarification: {
            ...m.clarification,
            status: args.status,
            ...(args.errorCode ? { errorCode: args.errorCode } : {}),
            ...(args.submittedAnswers ? { submittedAnswers: args.submittedAnswers } : {}),
          },
        }
      : m,
  );
}

/**
 * stale/409 后按服务端 pending 真相重置卡片：
 * - envelope 存在：**恰好一张** live 卡片——同 request_id 的卡片复位
 *   open（精确匹配优先）；否则替换第一张非 submitted 卡片；其余非
 *   submitted 卡片一律转 stale（杜绝两张同 request open 卡同时可提交）；
 * - envelope 缺席（204）：残余 open/submitting/error 卡片转 stale
 *   （无可答对象，锁定展示不误导）。
 */
export function replaceClarificationEnvelope(
  prev: ChatStreamMessage[],
  args: { envelope: import('@/lib/types/clarification').ClarificationEnvelope | undefined },
): ChatStreamMessage[] {
  if (!args.envelope) {
    return mapMessages(prev, (m) =>
      m.clarification &&
      m.clarification.status !== 'submitted' &&
      m.clarification.status !== 'stale'
        ? { ...m, clarification: { ...m.clarification, status: 'stale' as const } }
        : m,
    );
  }
  const card: import('@/lib/types/clarification').ClarificationCardState = {
    envelope: args.envelope,
    status: 'open',
  };
  const requestId = args.envelope.request_id;
  // 第一遍：非 submitted 的卡片里找精确 request_id 匹配，否则取第一张。
  const candidates = prev
    .map((m, i) => ({ m, i }))
    .filter(({ m }) => m.clarification && m.clarification.status !== 'submitted');
  const exact = candidates.find(
    ({ m }) => m.clarification!.envelope.request_id === requestId,
  );
  const target = exact ?? candidates[0];
  if (!target) {
    // 没有任何既有卡片（恢复早期）：挂到最后一条助手消息。
    for (let i = prev.length - 1; i >= 0; i--) {
      if (prev[i].role === 'assistant') {
        const copy = [...prev];
        copy[i] = { ...copy[i], clarification: card };
        return copy;
      }
    }
    return prev;
  }
  return mapMessages(prev, (m, i) => {
    if (i === target.i) return { ...m, clarification: card };
    if (m.clarification && m.clarification.status !== 'submitted'
      && m.clarification.status !== 'stale') {
      return { ...m, clarification: { ...m.clarification, status: 'stale' as const } };
    }
    return m;
  });
}

/** 会话恢复：pending envelope → 合成助手消息挂卡（历史 transcript 只有纯文本）。 */
export function attachRestoredClarification(
  prev: ChatStreamMessage[],
  args: { envelope: import('@/lib/types/clarification').ClarificationEnvelope; now: number },
): ChatStreamMessage[] {
  if (prev.some((m) => m.clarification?.envelope.request_id === args.envelope.request_id)) {
    return prev;
  }
  return capMessages([
    ...prev,
    {
      id: `clarification-${args.envelope.request_id}`,
      role: 'assistant',
      content: '',
      timestamp: args.now,
      clarification: {
        envelope: args.envelope,
        status: 'open',
      } satisfies import('@/lib/types/clarification').ClarificationCardState,
    },
  ]);
}

/** 乐观 plan 状态迁移（handlePlanAction）与失败回滚共用。 */
export function setPlanStatus(
  prev: ChatStreamMessage[],
  args: { planId: string; status: PlanProposalPayload['status'] },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) =>
    m.plan?.plan_id === args.planId
      ? { ...m, plan: { ...m.plan, status: args.status } }
      : m,
  );
}

/** plan_ready：agentPlan 挂载（#615 恢复计划带 done 状态）。 */
export function attachAgentPlan(
  prev: ChatStreamMessage[],
  args: { messageId: string; agentPlan: AgentPlanState },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) => (m.id === args.messageId ? { ...m, agentPlan: args.agentPlan } : m));
}

/** plan_step_done：步骤打勾。 */
export function markAgentPlanStepDone(
  prev: ChatStreamMessage[],
  args: { messageId: string; stepN: number },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) => {
    if (m.id !== args.messageId || !m.agentPlan) return m;
    return {
      ...m,
      agentPlan: {
        ...m.agentPlan,
        steps: m.agentPlan.steps.map((s) =>
          s.n === args.stepN ? { ...s, status: 'done' as const } : s,
        ),
      },
    };
  });
}

/** plan_finalized：finalized 置位 + skipped 步骤标 skipped。 */
export function finalizeAgentPlan(
  prev: ChatStreamMessage[],
  args: { messageId: string; skipped: number[] },
): ChatStreamMessage[] {
  const skipped = new Set(args.skipped);
  return mapMessages(prev, (m) => {
    if (m.id !== args.messageId || !m.agentPlan) return m;
    return {
      ...m,
      agentPlan: {
        ...m.agentPlan,
        finalized: true,
        steps: m.agentPlan.steps.map((s) =>
          skipped.has(s.n) ? { ...s, status: 'skipped' as const } : s,
        ),
      },
    };
  });
}

/** step_result 挂载的图层 chip + Result Workbench 深链 id。 */
export function attachLayerChip(
  prev: ChatStreamMessage[],
  args: { messageId: string; layerName: string; resultId?: string },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) =>
    m.id === args.messageId
      ? { ...m, layerAdded: args.layerName, resultId: args.resultId }
      : m,
  );
}

/** FE-P3-2: 有界 per-message chart 历史（≤20）。 */
export function attachChart(
  prev: ChatStreamMessage[],
  args: { messageId: string; chart: unknown; maxCharts?: number },
): ChatStreamMessage[] {
  const max = args.maxCharts ?? 20;
  return mapMessages(prev, (m) =>
    m.id === args.messageId
      ? { ...m, charts: [...((m.charts as unknown[]) ?? []).slice(-(max - 1)), args.chart] }
      : m,
  );
}

/**
 * turn 级终止披露（task_cancelled / error / task_error）：保留已流式
 * 内容（B-P2-13），追加标记而不是整条替换。
 */
export function appendTurnNotice(
  prev: ChatStreamMessage[],
  args: { messageId: string; kind: 'cancelled' | 'error'; detail?: string },
): ChatStreamMessage[] {
  const marker = args.kind === 'cancelled'
    ? t('chat.turnCancelled')
    : t('chat.turnFailed', { detail: args.detail ?? t('chat.turnFailedDefault') });
  return mapMessages(prev, (m) => {
    if (m.id !== args.messageId) return m;
    const existing = m.content && !m.isThinking ? m.content : '';
    return {
      ...m,
      content: existing ? `${existing}\n\n${marker}` : marker,
      isThinking: false,
    };
  });
}

/** done/task_complete：翻转 isThinking（#518 终态即翻，不等连接关闭）。 */
export function clearThinkingFlag(
  prev: ChatStreamMessage[],
  args: { messageId: string },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) =>
    m.id === args.messageId && m.isThinking ? { ...m, isThinking: false } : m,
  );
}

/** 系统通告段的段首标记（appendTurnNotice 写进 content 的那两种，取自 i18n 模板）。 */
function turnNoticeMarkers(): { failed: string; cancelled: string } {
  return {
    failed: t('chat.turnFailed', { detail: '' }).trim(),
    cancelled: t('chat.turnCancelled').trim(),
  };
}

/**
 * 消息里是否有模型自己的文字。系统通告（appendTurnNotice）与模型文字同住
 * content：通告段 = 以通告标记开头、到空行为止的段落（通告 detail 自带的
 * 单个换行仍属同一段）。去掉通告段后不剩任何段落 = 模型零文字。
 */
function hasModelText(content: string, markers: { failed: string; cancelled: string }): boolean {
  return content
    .split(/\n\s*\n/)
    .some((paragraph) => {
      const text = paragraph.trim();
      if (!text) return false;
      return ![markers.failed, markers.cancelled].some((marker) => marker && text.startsWith(marker));
    });
}

/**
 * done/task_complete：终态到达而消息没有模型的文字（模型只调了工具、
 * 零文本 token）→ 追加系统披露（与 appendTurnNotice 同款「追加不替换」，
 * 明示是系统说明而非模型输出）。
 *
 * 「没有文字」按段落判定而非按 content 是否为空：step_error / task_error
 * 通告先一步写进 content（视觉闭环 QA Case 1 实测：回合被 no-progress 守卫
 * 终止，用户只看到一行「⚠️ Script failed…」、状态却是「完成」），此前通告
 * 的存在把披露挡掉。有模型文字 / 已披露 / 用户主动取消 → 原样不动。
 */
export function discloseMissingAnswer(
  prev: ChatStreamMessage[],
  args: { messageId: string; stepCount?: number },
): ChatStreamMessage[] {
  const marker = t('chat.turnNoAnswer', { steps: String(args.stepCount ?? 0) });
  // 幂等键取模板里不随 steps 变化的段首（done 与 task_complete 双到达时
  // step_count 可能不同，逐字比对整条披露会漏判）。
  const markerHead = t('chat.turnNoAnswer', { steps: '{steps}' }).split('{steps}')[0];
  const markers = turnNoticeMarkers();
  return mapMessages(prev, (m) => {
    if (m.id !== args.messageId) return m;
    const content = (m.content ?? '').trim();
    if (content.includes(markerHead)) return m;
    if (markers.cancelled && content.includes(markers.cancelled)) return m;
    if (hasModelText(content, markers)) return m;
    return {
      ...m,
      content: content ? `${content}\n\n${marker}` : marker,
      isThinking: false,
    };
  });
}

/**
 * handleSend 收尾兜底（连接正常关闭但终态事件未翻转时）：
 * isThinking 仍在才补「完成。」。
 */
export function settleThinkingMessage(
  prev: ChatStreamMessage[],
  args: { messageId: string; fallbackText?: string },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) =>
    m.id === args.messageId && m.isThinking
      ? { ...m, isThinking: false, content: m.content || args.fallbackText || t('chat.turnComplete') }
      : m,
  );
}


/** /goal 03：要素编辑提案挂到当前助手消息（EditProposalCard 渲染）。 */
export function attachFeatureEditProposal(
  prev: ChatStreamMessage[],
  args: { messageId: string; proposal: import('@/lib/types/feature-edit').FeatureEditProposalState },
): ChatStreamMessage[] {
  const idx = findIndexById(prev, args.messageId);
  if (idx === -1) return prev;
  // 幂等：同 plan_id 已挂载（SSE 重放）原样返回
  const existing = prev[idx].featureEditProposal;
  if (existing && existing.plan_id === args.proposal.plan_id) return prev;
  const copy = [...prev];
  copy[idx] = { ...prev[idx], featureEditProposal: args.proposal };
  return copy;
}

/** /goal 03：提案卡状态迁移（approving/applied/rejected/stale/conflicted/expired/error）。 */
export function setFeatureEditProposalStatus(
  prev: ChatStreamMessage[],
  args: {
    planId: string;
    status: import('@/lib/types/feature-edit').FeatureEditProposalStatus;
    error?: string;
    receipt?: import('@/lib/types/feature-edit').FeatureEditProposalState['receipt'];
  },
): ChatStreamMessage[] {
  return mapMessages(prev, (m) => {
    const p = m.featureEditProposal;
    if (!p || p.plan_id !== args.planId) return m;
    return {
      ...m,
      featureEditProposal: { ...p, status: args.status, error: args.error, receipt: args.receipt ?? p.receipt },
    };
  });
}

/** G43（ADR-0295）：把 turn_context_receipt 回执挂到 user 消息。
 *
 * - 挂载点按 turn_id 定位：已带本 turn 回执的消息是唯一挂载点（升级不
 *   迁移）；无挂载点时挂最后一条**尚未携带任何回执**的 user 消息；
 * - 状态单调（与后端状态机一致）：迟到的弱事件（如重复投递的
 *   assembled）不降级已确证的强状态（submitted/not_sent/unknown）；
 * - 找不到挂载点（乱序/纯 assistant 流）原样返回，不伪造。
 */
const TURN_RECEIPT_STATUS_RANK: Record<string, number> = {
  assembled: 1,
  not_sent: 2,
  unknown: 2,
  submitted: 3,
};

export function attachTurnContextReceipt(
  prev: ChatStreamMessage[],
  args: {
    turnId: string;
    receipt: import('@/lib/api/turnContext').TurnContextReceiptSummary;
  },
): ChatStreamMessage[] {
  const mountIdx = prev.findIndex(
    (m) => m.role === 'user' && m.turnContextReceipt?.turn_id === args.turnId,
  );
  if (mountIdx >= 0) {
    const existing = prev[mountIdx].turnContextReceipt;
    // review P3：与后端状态机一致 —— 只接受**严格更强**的状态转移
    //（同 rank 迟到事件如 unknown-after-not_sent 不改写）。
    if (existing
        && (TURN_RECEIPT_STATUS_RANK[existing.status] ?? 0)
           >= (TURN_RECEIPT_STATUS_RANK[args.receipt.status] ?? 0)) {
      return prev;
    }
    const next = [...prev];
    next[mountIdx] = { ...prev[mountIdx], turnContextReceipt: args.receipt };
    return next;
  }
  // review P3：无挂载点时只挂**最后一条**尚无回执的 user 消息 —— 事件
  // 正常在消息为最新时到达；abort/重试竞态下的迟到事件宁可丢弃也不
  // 误挂到更早/后续消息（误归因比缺席更糟）。
  for (let i = prev.length - 1; i >= 0; i--) {
    const m = prev[i];
    if (m.role !== 'user') continue;
    if (m.turnContextReceipt) return prev;
    const next = [...prev];
    next[i] = { ...m, turnContextReceipt: args.receipt };
    return next;
  }
  return prev;
}
