/**
 * Goal Repair API client（G42）—— 完成卡补全面与后端共享同一契约。
 *
 * 端点：/api/v1/goal-repair/*（sessions/{sid}/preview | attempts）。
 * typed 错误（HTTP detail.code，如 SESSION_BUSY / NO_PROGRESS /
 * BUDGET_DENIED）保持原样上抛，面板按 code 解释并展示用户可行动的原因。
 */
import { apiFetch } from './transport';
import { getSessionIdentity } from '@/lib/store/session-identity';

/**
 * F232：匿名会话需要 X-Session-Token 才能通过会话所有权校验。调用方未显式
 * 提供时，从活动会话身份透传 ownerToken（显式传入 null/'' 仍按调用方意图）。
 */
function ownerTokenFor(ownerToken?: string | null): string | null | undefined {
  if (ownerToken !== undefined) return ownerToken;
  return getSessionIdentity().ownerToken;
}

export interface AttemptStartPayload {
  action_ids?: string[];
  acknowledged_losses?: string[];
}

/** 拉取补全预览（零副作用；404/409 等 typed 语义以 ApiError 上抛）。 */
export async function fetchGoalRepairPreview(
  sessionId: string,
  ownerToken?: string | null,
): Promise<unknown> {
  return apiFetch(`/api/v1/goal-repair/sessions/${encodeURIComponent(sessionId)}/preview`, {
    ownerToken: ownerTokenFor(ownerToken),
  });
}

/** 启动一次有界补全（幂等：活跃 attempt 复用；busy 以 409 SESSION_BUSY 上抛）。 */
export async function startGoalRepairAttempt(
  sessionId: string,
  payload: AttemptStartPayload = {},
  ownerToken?: string | null,
): Promise<unknown> {
  // body 传对象（transport.buildRequest 统一 JSON 序列化 + Content-Type）。
  return apiFetch(`/api/v1/goal-repair/sessions/${encodeURIComponent(sessionId)}/attempts`, {
    method: 'POST',
    ownerToken: ownerTokenFor(ownerToken),
    body: {
      ...(payload.action_ids ? { action_ids: payload.action_ids } : {}),
      ...(payload.acknowledged_losses?.length
        ? { acknowledged_losses: payload.acknowledged_losses }
        : {}),
    },
  });
}

/** 查询 attempt 状态（含 waiting_delivery / runner 丢失的惰性对账）。 */
export async function fetchGoalRepairAttempt(
  attemptId: string,
  ownerToken?: string | null,
): Promise<unknown> {
  return apiFetch(`/api/v1/goal-repair/attempts/${encodeURIComponent(attemptId)}`, {
    ownerToken: ownerTokenFor(ownerToken),
  });
}

/** 两阶段取消（幂等；已终态 = no-op 披露）。 */
export async function cancelGoalRepairAttempt(
  attemptId: string,
  ownerToken?: string | null,
): Promise<unknown> {
  return apiFetch(`/api/v1/goal-repair/attempts/${encodeURIComponent(attemptId)}/cancel`, {
    method: 'POST',
    ownerToken: ownerTokenFor(ownerToken),
  });
}
