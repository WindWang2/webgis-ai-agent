'use client';
import { resolveFeatureId as resolveCanonicalFeatureId } from '@/lib/layers/feature-id';
import { t as msg } from '@/lib/i18n/t';

import { useState, useCallback, useRef, useEffect } from 'react';
import type { StepResultPayload } from '@/lib/api/chat';
import { useMapBridge } from './useMapBridge';
import { useHudStore } from '@/lib/store/useHudStore';
import { useChatStore, type ChatMessage } from '@/lib/store/useChatStore';
import { useVisualAttachStore } from '@/lib/visual-context/attach-store';
import { markRefSourceFailed } from '@/lib/mapspec/ref-source-resolver';
import { TILE_PROVIDERS } from '@/lib/providers';
import { requestRefFC } from '@/lib/data-plane/ref-service';
import type { GeoJSONFeatureCollection } from '@/lib/types';
import type { SSEEvent } from '@/lib/api/chat';
import type { SelectedFeatureInfo } from '@/lib/store/hud-types';
import { reportLayerFetchFailure, syncSpecLayersToStore } from '@/lib/session/map-state-restore';
import { commitMapSpecDocument, getMapSpecSessionCursor, setMapSpecRevision, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { ingestRenderWork } from '@/lib/render-protocol/render-work';
import { currentTurn, nextTurn, noteAgentDisplayed } from '@/lib/chat/turn-focus';
import { attachGoalSatisfaction } from '@/lib/chat/message-reducer';
import { parseGoalSatisfaction } from '@/lib/types/goal-satisfaction';
import { flushInteractionBus } from '@/lib/interaction/bus';
import { subscribeTurnEpoch } from '@/lib/map/turn-epoch';
import { getSelection } from '@/lib/selection/selection-store';
import { useToastStore } from '@/components/ui/toast';
import type { MapActionPayload } from '@/lib/types';
import { createMessageIdGenerator } from './use-message-id';
import { TokenBatcher } from './token-batcher';
import { IncrementalThinkParser, parseThink } from './incremental-think';
import { streamExplorerProgress } from '@/lib/api/explorer';
import { getAccessToken, getRefreshToken } from '@/lib/auth/tokenStore';
import type { ExplorerStage, ExplorerStatus } from '@/lib/types/explorer';
import { t } from '@/lib/i18n/t';


import { devOnly } from "@/lib/utils/logger";
import { finalizationUserNotice } from "@/lib/map-product/finalizer";
import { parseAgentRuntime, type AgentRuntime } from "@/lib/agent-runtime";
import { configureAffordanceChannel, extractMountedWidget } from "@/lib/copilot/affordance";
import { parseModelStatus, useModelRuntimeStore } from "@/lib/store/useModelRuntimeStore";

// H03 / #1554：消息数组变换的纯 reducer 与事件域 typed adapters。
// 本 hook 只保留 transport 编排（TokenBatcher 生命周期、fetch 派发、
// store 写入、守卫顺序），消息变换与事件决策全部下沉。
import {
  appendMessage,
  appendToolCall,
  applyTokenSnapshot,
  attachChart,
  attachClarification, upsertRuntimeInteraction, setRuntimeInteractionStatus,
  attachLayerChip,
  attachPlanProposal,
  attachFeatureEditProposal,
  setFeatureEditProposalStatus,
  attachAgentPlan,
  clearThinkingFlag,
  finalizeAgentPlan,
  finalizeRunningToolCalls,
  markAgentPlanStepDone,
  markToolCallsStatus,
  appendTurnNotice,
  discloseMissingAnswer,
  settleThinkingMessage,
  setClarificationStatus,
  setPlanStatus,
  replaceClarificationEnvelope,
  attachTurnContextReceipt,
  type ChatStreamMessage,
} from '@/lib/chat/message-reducer';
import {
  clarificationDecision,
  runtimeInteractionCard,
  runtimeInteractionUpdate,
  runtimeUiFire,
  errorEventDecision,
  mapFinalizationDecision,
  planReadyDecision,
  stepResultDecision,
  tokenDecision,
} from '@/lib/chat/adapters';
import {
  getPendingClarification,
  submitClarificationAnswer,
  submitRuntimeInteractionAnswer,
  sendTurnMessage,
  fetchRuntimeInteractions,
} from '@/lib/api/chat';
import { decideFeatureEditPlan, redoFeatureEdit, undoFeatureEdit } from '@/lib/api/feature-edit';
import { featureEditCommand } from '@/lib/workbench/undo';
import { observeAgentSpecEvent } from '@/lib/workbench/agent-commit-undo';
import { buildMvtTileUrl } from '@/lib/map-kit/tile-url';
import { ApiError } from '@/lib/api/transport';

// #742: stable identity — an inline options object churned send/bridge/
// handleSend identities at token-batch frequency.
const RECONNECT_OPTS = { maxAttempts: 2, baseDelayMs: 500 } as const;

/* ─── FE-4: selection/focus → agent snapshot helpers (design §7) ───
 * The selection snapshot sent inside map_state must stay bounded: the PARENT
 * layer id (never the `${layerId}__${sub}` sublayer id), a stable feature
 * identity, ≤5 scalar key properties, and a bbox when the caller computed
 * one. Raw feature payloads / geometry never enter the prompt path.
 */

// Sublayer separator emitted by the MapSpec runtime (`${layerId}__${sub}`,
// mirrors SUBLAYER_SEP in lib/mapspec-runtime/adapter).
const SUBLAYER_SEP = '__';

// Label-ish property keys surfaced first when bounding selected-feature props
// (mirrors the backend format_selected_feature preference order).
const FEATURE_LABEL_KEYS = ['name', 'title', 'label', 'id', 'OBJECTID'];

// Id-like property keys used as feature identity before falling back to a hash.

const MAX_SNAPSHOT_PROPS = 5;
const MAX_PROP_VALUE_LEN = 60;

// FIX-3-5: feature identity must stay bounded — a raw multi-KB property (e.g.
// a WKT string) must never ride the prompt path. Truncation keeps the id
// stable (same feature → same prefix), which is all the backend correlation
// needs; the content-hash fallback below is already ≤10 chars.
const MAX_FEATURE_ID_LEN = 64;

function truncateFeatureId(v: string): string {
  return v.length > MAX_FEATURE_ID_LEN ? v.slice(0, MAX_FEATURE_ID_LEN) : v;
}

/**
 * Resolve the parent project-layer id from a possibly-sublayer id via
 * longest-prefix match against the project's layer ids (`__`-boundary aware,
 * so `poi_schools__fill` attributes to `poi_schools`, never `poi`). Falls back
 * to stripping the trailing `__sub` suffix when the parent is gone (layer
 * removed after the click); already-parent ids pass through unchanged.
 */
export function resolveParentLayerId(
  layerId: string,
  projectLayerIds: readonly string[],
): string {
  if (!layerId) return layerId;
  let best: string | null = null;
  for (const id of projectLayerIds) {
    if (!id) continue;
    if (layerId === id) return id; // already a parent id
    if (layerId.startsWith(id + SUBLAYER_SEP) && (!best || id.length > best.length)) {
      best = id;
    }
  }
  if (best) return best;
  const sep = layerId.lastIndexOf(SUBLAYER_SEP);
  return sep > 0 ? layerId.slice(0, sep) : layerId;
}

/** djb2 → 8 hex chars; stable identity for features without an id property. */
function shortContentHash(input: string): string {
  let h = 5381;
  for (let i = 0; i < input.length; i++) {
    h = ((h << 5) + h + input.charCodeAt(i)) | 0;
  }
  return `h-${(h >>> 0).toString(16).padStart(8, '0')}`;
}

/**
 * Bound a raw properties dict to ≤5 scalar entries: label-ish keys first,
 * then insertion order; strings truncated; objects/arrays (e.g. a `geometry`
 * dump) dropped so no raw feature payload reaches the prompt path.
 */
function boundedKeyProperties(
  properties: Record<string, unknown> | undefined,
): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  if (!properties || typeof properties !== 'object') return out;
  const put = (k: string) => {
    if (Object.keys(out).length >= MAX_SNAPSHOT_PROPS || k in out) return;
    const v = properties[k];
    if (v === null || v === undefined) return;
    if (typeof v === 'string') {
      out[k] = v.length > MAX_PROP_VALUE_LEN ? `${v.slice(0, MAX_PROP_VALUE_LEN - 1)}…` : v;
    } else if (typeof v === 'number' || typeof v === 'boolean') {
      out[k] = v;
    }
  };
  for (const k of FEATURE_LABEL_KEYS) put(k);
  for (const k of Object.keys(properties)) put(k);
  return out;
}

/** Feature identity: explicit featureId → id-like property → content hash. */
function resolveFeatureId(
  sel: SelectedFeatureInfo,
  props: Record<string, string | number | boolean>,
): string | number {
  if (typeof sel.featureId === 'string' && sel.featureId) return truncateFeatureId(sel.featureId);
  if (typeof sel.featureId === 'number') return sel.featureId;
  const resolved = resolveCanonicalFeatureId(props);
  if (resolved !== null) return resolved;
  return shortContentHash(JSON.stringify({ p: props, pt: sel.point }));
}

function validBBox(bbox: unknown): [number, number, number, number] | null {
  return Array.isArray(bbox) &&
    bbox.length === 4 &&
    bbox.every((n) => typeof n === 'number' && Number.isFinite(n))
    ? (bbox as [number, number, number, number])
    : null;
}

/**
 * Build the bounded selected_feature snapshot for map_state. Output shape is
 * the contract consumed by the backend `build_map_state_summary`; every field
 * is small and scalar-only (missing data → null, omitted downstream silently).
 */
export function buildSelectedFeatureSnapshot(
  sel: SelectedFeatureInfo,
  projectLayerIds: readonly string[],
) {
  const properties = boundedKeyProperties(sel.properties);
  return {
    layer_id: resolveParentLayerId(sel.layerId, projectLayerIds),
    layer_name: sel.layerName ?? null,
    ref_id: sel.refId ?? null,
    feature_id: resolveFeatureId(sel, properties),
    point: sel.point,
    bbox: validBBox(sel.bbox),
    properties,
    selected_at: sel.selectedAt,
    // #668: honest approximation flag — LLM must not treat tile geometry as source truth
    // Wire canonical is snake_case only; internal SelectedFeatureInfo stays camelCase (store convention)
    is_approximate: sel.isApproximate === true ? true : undefined,
  };
}

// ADR-0081 披露去噪（review H-6）：同一会话内**同状态**的相同 finalization
// 通知只 toast 一次 —— 卡在 needs_repair 的会话每个触发点都会重发披露；
// 状态变化（needs_repair → failed 等）仍会再次提醒（终审 F2：纯文本匹配
// 会永久吞掉回归信号）。
// H03：去重状态改为 hook 持有的 ref 注入 mapFinalizationDecision（adapter
// 保持纯决策；原模块级单例在多 hook 实例（测试）间串扰）。
interface FinalizationNotice {
  sessionId: string;
  status: string;
  notice: string;
}

function extractEventSessionId(data: unknown): string | undefined {
  if (typeof data === 'object' && data !== null && typeof (data as Record<string, unknown>).session_id === 'string') {
    return (data as Record<string, unknown>).session_id as string;
  }
  return undefined;
}

// stage → 进行时状态（geocode/validate 需去 e，不能裸拼 +ing）
const EXPLORER_ACTIVE_STATUS: Record<string, ExplorerStatus> = {
  discover: 'discovering',
  fetch: 'fetching',
  parse: 'parsing',
  geocode: 'geocoding',
  validate: 'validating',
};

/**
 * #518: 将一条 explorer_progress 事件（后端 orchestrator.stream_progress
 * 的 ExplorerPerceptionEvent 形状：task_id / stage / status / context）应用到
 * explorerTasks store。聊天流 handler 与独立 /explorer/stream/{task_id}
 * 消费者共用同一归一化逻辑，保证两条到达路径产生一致的 UI 状态。
 */
export function applyExplorerProgressToStore(
  data: Record<string, unknown> | undefined | null,
): void {
  if (!data || typeof data !== 'object') return;
  const taskId = data.task_id as string;
  if (typeof taskId !== 'string' || !taskId) return;
  const rawStage = typeof data.stage === 'string' ? data.stage : 'pending';
  const stage = (rawStage === 'pending' ? 'discover' : rawStage) as ExplorerStage;
  const status = data.status as string;
  const context = (data.context as Record<string, unknown>) || {};
  const nextStatus: ExplorerStatus =
    status === 'completed'
      ? 'completed'
      : status === 'failed'
        ? 'failed'
        : status === 'decision_point'
          ? 'decision_required'
          : rawStage === 'pending'
            ? 'idle'
            : (EXPLORER_ACTIVE_STATUS[rawStage] ?? 'idle');
  const progress = (context?.progress as number) || 0;
  const store = useHudStore.getState();
  if (!store.explorerTasks.some((tk) => tk.taskId === taskId)) {
    store.addExplorerTask({
      taskId,
      status: nextStatus,
      stage,
      progress,
      query:
        (typeof context.query === 'string' && context.query) ||
        t('chat.deepExploreTask', { id: taskId.slice(0, 8) }),
      startedAt: Date.now(),
      updatedAt: Date.now(),
    });
  } else {
    store.updateExplorerTask(taskId, {
      stage,
      status: nextStatus,
      progress,
    });
  }
}

/** #1554：options 对象签名（10 位置参数 → 具名字段）。 */
export interface UseSSEStreamOptions {
  sessionId: string | undefined;
  setSessionId: (sid: string) => void;
  sessionIdRef: React.MutableRefObject<string | undefined>;
  dispatchAction: (act: MapActionPayload) => void;
  getMapSnapshot: () => any;
  userLocation: { lng: number; lat: number; accuracy?: number } | null;
  sessionTokenRef: React.MutableRefObject<string | null>;
  rememberSessionToken?: (sessionId: string, token: string) => void;
  getSessionToken?: (sessionId: string) => string | null;
  /**
   * #1048: session_plan_* 增量的出口。三个事件名在本 hook 的既有分发链中
   * 识别（plan_* 分支保持不动），载荷原样转交；信封关联与状态应用在
   * useSessionPlan（page.tsx 接线）。可选项：既有调用方与测试不受影响。
   * 必须传稳定引用（useSessionPlan 返回的 applySessionPlanEvent），
   * 否则 onEvent 身份抖动会打断在飞流。
   */
  onSessionPlanEvent?: (eventName: string, data: Record<string, unknown>) => void;
}

export function useSSEStream(options: UseSSEStreamOptions) {
  const {
    sessionId,
    setSessionId,
    sessionIdRef,
    dispatchAction,
    getMapSnapshot,
    userLocation,
    sessionTokenRef,
    rememberSessionToken,
    getSessionToken,
    onSessionPlanEvent,
  } = options;

  // H03 / #1554：useChatStore 是消息的**单一 owner**（此前 hook useState
  // 为 owner、streaming-chat-host 每次 render 后 useEffect 镜像写 store，
  // store 读者拿到滞后副本，page.tsx 还会双写）。本 hook 直接读写 store。
  const messages = useChatStore((s) => s.messages) as ChatStreamMessage[];
  const setMessages = useCallback(
    (updater: ChatStreamMessage[] | ((prev: ChatStreamMessage[]) => ChatStreamMessage[])) => {
      useChatStore.getState().setMessages(
        updater as ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[]),
      );
    },
    [],
  );

  const [agentRuntime, setAgentRuntime] = useState<AgentRuntime | null>(null);
  // G29：当前在飞 turn 的 id（task_start 载荷；done/终态清除）—— 追加指令
  // （steer/follow_up）的目标。
  const activeTurnIdRef = useRef<string | null>(null);

  const thinkingMsgIdRef = useRef<string>('');
  // FE-P3-3 / #608：终态迁移与兜底 —— 变换经纯 reducer，写入单一 store。
  const markToolCallStatus = useCallback(
    (tool: string, status: 'completed' | 'failed', error?: string, extra?: Partial<import('@/lib/store/hud-types').ToolCallEntry>, stepId?: string): void => {
      useChatStore.getState().setMessages((prev) =>
        markToolCallsStatus(prev as ChatStreamMessage[], {
          messageId: thinkingMsgIdRef.current,
          tool, status, error, stepId, extra, completedAt: Date.now(),
        }) as unknown as ChatMessage[],
      );
    },
    [],
  );
  const finalizeToolCalls = useCallback(
    (status: 'completed' | 'failed', error?: string): void => {
      useChatStore.getState().setMessages((prev) =>
        finalizeRunningToolCalls(prev as ChatStreamMessage[], {
          messageId: thinkingMsgIdRef.current,
          status, error, completedAt: Date.now(),
        }) as unknown as ChatMessage[],
      );
    },
    [],
  );
  const msgIdGen = useRef(createMessageIdGenerator());
  const layerFetchAbortRef = useRef<AbortController | null>(null);
  // #518: 独立 /explorer/stream/{task_id} 消费者。deep_explore 返回的探索
  // 任务在后台跑数分钟，聊天 SSE 在 done 后即关闭——进度必须经独立流推送。
  // 会话切换/卸载时 abort 全部在飞流；同一 task_id 只开一条流。
  const explorerAbortRef = useRef<AbortController | null>(null);
  const explorerStreamsRef = useRef<Set<string>>(new Set());

  // D-F7 / F-FE-4: incremental think-block tracking. The batcher still
  // delivers full snapshots per flush, but instead of re-parsing the whole
  // accumulated content each time (O(n²) over a turn) the parser scans only
  // the delta since the last flush and carries the <think>/</think> state.
  // reset() is called per turn, alongside the batcher's.
  const thinkParserRef = useRef<IncrementalThinkParser | null>(null);
  if (thinkParserRef.current === null) {
    thinkParserRef.current = new IncrementalThinkParser();
  }

  // Transport goal §21 / F-FE-1 / D-F8: coalesce token chunks into at most one
  // store write per animation frame instead of one per token. The batcher owns
  // the accumulated content/reasoning (snapshot semantics) and fires onFlush on
  // rAF; onFlush applies the snapshot via the pure reducer. Created once;
  // reset() is called per turn.
  const tokenBatcherRef = useRef<TokenBatcher | null>(null);
  if (tokenBatcherRef.current === null) {
    const hasRaf =
      typeof window !== "undefined" &&
      typeof window.requestAnimationFrame === "function";
    const schedule = hasRaf
      ? (cb: () => void) => window.requestAnimationFrame(cb)
      : (cb: () => void) => window.setTimeout(() => cb(), 16) as unknown as number;
    const cancel = hasRaf
      ? (id: number) => window.cancelAnimationFrame(id)
      : (id: number) => window.clearTimeout(id);
    tokenBatcherRef.current = new TokenBatcher({ schedule, cancel }, (snapshot) => {
      const thinkingId = thinkingMsgIdRef.current;
      if (!thinkingId) return;
      const parser = thinkParserRef.current;
      parser?.append(snapshot.content.slice(parser.consumedLength));
      const parsed = parser?.getResult() ?? parseThink(snapshot.content);
      useChatStore.getState().setMessages((prev) =>
        applyTokenSnapshot(prev as ChatStreamMessage[], {
          messageId: thinkingId,
          content: parsed.content,
          thinking: parsed.thinking || snapshot.reasoning,
        }) as unknown as ChatMessage[],
      );
    });
  }

  const rotateLayerFetches = useCallback(() => {
    layerFetchAbortRef.current?.abort();
    layerFetchAbortRef.current = new AbortController();
  }, []);

  useEffect(() => subscribeTurnEpoch(rotateLayerFetches), [rotateLayerFetches]);

  const sendingRef = useRef(false);
  const sendGenerationRef = useRef(0);
  const loadingGuardRef = useRef(false);

  // Reset abort controller on session change to cancel in-flight layer fetches.
  // undefined → assigned is the server binding the currently live stream
  // (useMapBridge 同款豁免), not a session switch — aborting there kills the
  // fetches started before the bind.
  const prevSessionIdRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    const prev = prevSessionIdRef.current;
    const sessionChanged = prev !== undefined && prev !== sessionId;
    prevSessionIdRef.current = sessionId;
    if (sessionChanged) {
      // The old transport may take arbitrarily long to observe its abort.
      // Its send lock/continuation must not block or settle the next session.
      sendGenerationRef.current += 1;
      sendingRef.current = false;
      loadingGuardRef.current = false;
      layerFetchAbortRef.current?.abort();
      explorerAbortRef.current?.abort();
      explorerStreamsRef.current.clear();
    }
    if (!layerFetchAbortRef.current || layerFetchAbortRef.current.signal.aborted) {
      layerFetchAbortRef.current = new AbortController();
    }
    if (!explorerAbortRef.current || explorerAbortRef.current.signal.aborted) {
      explorerAbortRef.current = new AbortController();
    }
  }, [sessionId]);

  // Unmount: abort both in-flight channels (explorer streams belong to the
  // session; layer fetches must not resolve into a torn-down workbench).
  useEffect(
    () => () => {
      layerFetchAbortRef.current?.abort();
      explorerAbortRef.current?.abort();
    },
    [],
  );

  // #518: 深度探索任务在后台跑数分钟，聊天 SSE 连接在 done 后关闭，进度
  // 必须经独立 /explorer/stream/{task_id}（owner-verified）推送到同一个
  // explorerTasks store。deep_explore 返回 explorer_task 结果时启动。
  // 匿名会话无 Bearer → 独立流端点 401 不可达，其进度由后端 post-turn
  // 聊天流桥接（bridge_session_explorer_progress）推送；此处跳过独立流，
  // 避免 401 噪音 —— 聊天流 handler 与独立流消费者共用同一归一化逻辑。
  const startExplorerProgressStream = useCallback((taskId: string) => {
    if (explorerStreamsRef.current.has(taskId)) return;
    // 已登录会话（有 access 或 refresh token）走 owner-verified 独立流；
    // 匿名（两者皆无）依赖聊天流桥接。
    if (!getAccessToken() && !getRefreshToken()) return;
    explorerStreamsRef.current.add(taskId);
    const signal = explorerAbortRef.current?.signal;
    // V7（审计 §6-M）：有限重连 —— 此前非 abort 失败只 warn，任务卡「进行中」
    // 直到终态（槽位只在 completed/failed 释放）。最多重试 2 次（指数退避
    // 1s/2s）；终态释放槽位的语义不变，重试不复活已终态的任务流。
    (async () => {
      const MAX_ATTEMPTS = 3;
      for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt += 1) {
        try {
          let sawTerminal = false;
          for await (const ev of streamExplorerProgress(taskId, signal)) {
            if (ev.event === 'explorer_progress' && ev.data && typeof ev.data === 'object') {
              applyExplorerProgressToStore(ev.data as Record<string, unknown>);
              // 终态后释放 per-task 槽位：未来可重开流（断线恢复），且不再去重拦截。
              const status = (ev.data as Record<string, unknown>).status;
              if (status === 'completed' || status === 'failed') {
                sawTerminal = true;
                explorerStreamsRef.current.delete(taskId);
              }
            }
          }
          // 服务端正常收尾但未发终态（连接被对端关闭）：等同断线，走重试判定。
          if (sawTerminal) return;
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          devOnly.warn(`[useSSEStream] explorer progress stream attempt ${attempt} failed:`, err);
        }
        if (signal?.aborted) return;
        // 重试前预留：槽位仍持有 → 同 taskId 不会并发重开。
        if (attempt < MAX_ATTEMPTS) await new Promise((r) => setTimeout(r, 1000 * attempt));
      }
      // 次数耗尽仍无终态：释放槽位并如实记日志（不再无限占位）。
      explorerStreamsRef.current.delete(taskId);
      devOnly.warn('[useSSEStream] explorer progress stream gave up after retries:', taskId);
    })();
  }, []);

  // ADR-0081 finalization 披露去重状态（adapter ctx 注入）。
  const lastFinalizationNoticeRef = useRef<FinalizationNotice | null>(null);

  // /goal 03：编辑提交后的受影响数据层增量刷新 —— 按 ref 找 HUD 层、以
  // 新 content_revision 走数据面（单飞/ETag；MVT 层走服务端 epoch 失效），
  // 不 restyle、不动 user-wins 显隐。
  const refreshDatasetLayer = useCallback((sid: string, refId: string, revision: number) => {
    try {
      const hud = useHudStore.getState();
      const layer = (hud.layers as Array<{ id: string; _refId?: string }>).find(
        (l) => l._refId === refId,
      );
      if (!layer) return;
      void requestRefFC({
        sessionId: sid,
        refId,
        dataRevision: revision,
        ownerToken: sessionTokenRef.current || undefined,
        urgency: 'interactive',
        reasonCode: 'feature-edit:applied',
        // 会话切换中止纪律（test_layer_fetch_abort 契约：数据面取数必须
        // 挂 layerFetchAbortRef 的 signal）。
        signal: layerFetchAbortRef.current?.signal,
      }).then((res) => {
        if (!res.fc) return;
        const cur = useHudStore.getState();
        const row = (cur.layers as unknown as Array<Record<string, unknown> & { id: string; _refId?: string }>).find(
          (l) => l._refId === refId,
        );
        if (!row) return;
        const descriptor = (row._descriptor as Record<string, unknown> | undefined) ?? {};
        const featureCount = descriptor.feature_count as number | undefined;
        const isMvt =
          featureCount !== undefined && featureCount > 5000
          && descriptor.mvt_capable === true
          && typeof (row as { _tileUrl?: unknown })._tileUrl === 'string';
        if (isMvt) {
          // R1 P2-8 + R2 P2-1：MVT 层不内联 GeoJSON —— descriptor revision
          // 与 _tileUrl（v= 缓存键）必须一起重建，否则组合 spec 零变化、
          // reconciler 不重加 source，地图持续显示旧瓦片。
          cur.updateLayer(row.id, {
            _tileUrl: buildMvtTileUrl(refId, sid, revision),
            _descriptor: { ...descriptor, content_revision: revision } as unknown as never,
          } as never, { source: 'server' });
        } else {
          cur.updateLayer(row.id, {
            source: res.fc as unknown as never,
            _descriptor: { ...descriptor, content_revision: revision } as unknown as never,
          }, { source: 'server' });
        }
      }).catch((err) => {
        // 调度器结算 promise 本不 reject；此 catch 是 then 体内 store 写入
        // 意外异常的兜底，防 unhandled rejection（对照 add-layer 链路）。
        devOnly.warn('[DatasetRefresh] failed to refresh layer data:', err);
      });
    } catch {
      // 刷新失败：SSE mapspec 盖章镜像会随后收敛（content_revision 管线）
    }
  }, [sessionTokenRef]);

  const onEvent = useCallback(
    (event: SSEEvent) => {
      const data = event.data as any;

      // INV-2: An event from another session must never mutate the active session or flip session state.
      const eventSid = extractEventSessionId(data);
      if (eventSid && sessionIdRef.current && eventSid !== sessionIdRef.current) {
        devOnly.warn('[useSSEStream] ignored cross-session SSE event:', eventSid);
        return;
      }

      if (['done', 'task_complete', 'task_cancelled', 'error', 'task_error'].includes(event.event)) {
        sendingRef.current = false;
        loadingGuardRef.current = false;
      }

      // Session ID assignment (first response binds the initially undefined session)
      if (eventSid && !sessionIdRef.current) {
        setSessionId(eventSid);
        sessionIdRef.current = eventSid;
        // F-03: task_start carries both session_id and owner_token — bind
        // the cursor with the token from this very event when present.
        const bindToken =
          typeof data?.owner_token === 'string' && data.owner_token
            ? data.owner_token
            : sessionTokenRef.current;
        setMapSpecSessionCursor(eventSid, 0, bindToken);
      }
      const incomingRevision = data?.mutation_revision ?? data?.result?.mutation_revision;
      // PR-D：推进前的游标 revision —— Agent 提交撤销段的起点。
      const priorRevision = getMapSpecSessionCursor().revision;
      if (typeof incomingRevision === 'number' && sessionIdRef.current) {
        setMapSpecRevision(incomingRevision);
      }
      const incomingMapSpec = data?.mapspec ?? data?.result?.mapspec;
      let agentSpecAccepted = false;
      if (incomingMapSpec) {
        // 携带 revision 提交：迟到的旧代次 SSE 事件（HTTP 响应已推进游标）
        // 不再把 committed spec 拉回旧代（ST-P3-1）。
        const accepted = commitMapSpecDocument(
          incomingMapSpec,
          typeof incomingRevision === 'number' ? incomingRevision : undefined,
        );
        // R2-N1（review-fix-rereview-20261108）：旧代次拒绝的 stale spec 同样
        // 不得镜像/修剪 HUD 行 —— 否则它剪掉新 mutation 刚添加的镜像行 /
        // 复活已删层，面板漂移直到下一 spec 事件自愈。
        if (accepted) {
          // product-* 等后端直写图层只落 MapSpec 不走 addLayer 路径——镜像
          // 成 HUD 行，图层面板可见、ref 定向显隐可解析（幂等，见注释）。
          syncSpecLayersToStore(incomingMapSpec, sessionIdRef.current, {
            committedTurn: currentTurn(),
          });
          agentSpecAccepted = true;
        }
      }
      // PR-D：Agent 回合的每份新 committed spec 入撤销栈（按 revision 成段）。
      if (typeof incomingRevision === 'number') {
        observeAgentSpecEvent({
          sessionId: sessionIdRef.current,
          priorRevision,
          incomingRevision,
          specAccepted: agentSpecAccepted,
        });
      }
      // ADR-0225（Goal 03）：执行信封收纳（render_work.v1；防御式解析 +
      // 代次门在 store 内 —— 形状非法/旧代/跨会话一律拒收，不影响主链）。
      ingestRenderWork(
        data?.render_work ?? data?.result?.render_work,
        sessionIdRef.current,
      );

      // SEC-08：服务端在新建匿名会话时签发 owner_token（随 task_start / session 事件下发）。
      // 前端持有后在后续请求的 X-Session-Token 头里回传。认证会话不携带该字段。
      if (event.event === 'task_start') {
        const runtime = parseAgentRuntime(
          typeof data === 'object' && data !== null
            ? (data as Record<string, unknown>).agent_runtime
            : undefined,
        );
        if (runtime) setAgentRuntime(runtime);
        const turnId = (data as Record<string, unknown> | null)?.turn_id;
        if (typeof turnId === 'string' && turnId) activeTurnIdRef.current = turnId;
      }

      if (data?.owner_token && typeof data.owner_token === 'string') {
        const ownerSessionId = data.session_id ?? sessionIdRef.current;
        if (typeof ownerSessionId === 'string' && ownerSessionId) {
          rememberSessionToken?.(ownerSessionId, data.owner_token);
        } else {
          sessionTokenRef.current = data.owner_token;
        }
      }

      const thinkingId = thinkingMsgIdRef.current;

      const token = tokenDecision(event);
      if (!token) {
        // Apply any pending batched tokens before a non-token event (status
        // change, layer add, plan, error) so the final streamed text lands
        // first. No-op when nothing is pending.
        tokenBatcherRef.current?.flush();
      }
      if (token) {
        tokenBatcherRef.current?.push(token.chunk, token.isReasoning);
      } else if (event.event === 'tool_call') {
        // Result Workbench: stash the tool-call args so the matching step_result
        // can show truthful input evidence + parameters (best-effort, keyed by
        // tool name within the turn).
        if (data.name && typeof data.arguments === 'string') {
          useHudStore.getState().captureToolCallArgs(data.name, data.arguments);
        }
        // FE-P3-3: populate the thinking message's ToolCallChain（reducer
        // appendToolCall：同 stepId 幂等 —— 重放不产生双行）。
        const toolName = typeof data.name === 'string' ? data.name : '';
        if (toolName) {
          setMessages((prev) => appendToolCall(prev, {
            messageId: thinkingId,
            toolCall: {
              tool: toolName,
              arguments: typeof data.arguments === 'string' ? data.arguments : undefined,
              stepId: typeof data.step_id === 'string' ? data.step_id : undefined,
              startedAt: Date.now(),
            },
          }));
        }
      } else if (event.event === 'step_start') {
        // ADR-0288（W06）：嵌套调用（codemode 脚本内 GIS 调用）只产生
        // step_start/step_result（无 tool_call —— 非模型直发）。带
        // parent_tool_call_id 的 step_start 为父工具行挂一条子行；顶层
        // step_start 忽略（行由 tool_call 事件创建，避免双行）。
        const parentStepId = typeof data?.parent_tool_call_id === 'string'
          ? data.parent_tool_call_id
          : undefined;
        const toolName = typeof data?.tool === 'string' ? data.tool : '';
        if (parentStepId && toolName) {
          setMessages((prev) => appendToolCall(prev, {
            messageId: thinkingId,
            toolCall: {
              tool: toolName,
              stepId: typeof data.step_id === 'string' ? data.step_id : undefined,
              parentStepId,
              depth: typeof data?.depth === 'number' ? data.depth : undefined,
              startedAt: Date.now(),
            },
          }));
        }
      } else if (event.event === "step_result") {
        // #1009: 分支内收窄到 step_result 最小契约（字段漂移由 tsc 捕获）
        const payload = event.data as StepResultPayload;
        const decision = stepResultDecision(payload, {
          sessionId: sessionIdRef.current,
          accentColor: useHudStore.getState().accentColor,
          now: Date.now(),
          labelFor: (toolName, name) =>
            toolName === 'search_poi'
              ? t('chat.searchResult', { name: name || 'POI' })
              : toolName === 'heatmap_data'
                ? t('chat.heatmapAnalysis')
                : t('chat.analysisResult', { tool: toolName ?? 'unknown' }),
        });
        // Result Workbench: normalize + record（在图层处理前，保证无图层
        // 挂载也可检视）；返回 id 供 chip 深链。
        const workbenchResultId = useHudStore.getState().captureStepResult(
          decision.workbenchCapture as never,
        );
        if (decision.toolStatus) {
          markToolCallStatus(
            decision.toolStatus.tool,
            'completed',
            undefined,
            decision.toolStatus.extra,
            decision.toolStatus.stepId,
          );
        }
        if (decision.planProposal) {
          setMessages((prev) => attachPlanProposal(prev, {
            messageId: thinkingId,
            plan: decision.planProposal!,
          }));
        }
        if (decision.featureEditProposal) {
          setMessages((prev) => attachFeatureEditProposal(prev, {
            messageId: thinkingId,
            proposal: decision.featureEditProposal!,
          }));
        }
        if (decision.featureEditCommit) {
          const commitInfo = decision.featureEditCommit;
          // R1 P1-3：Agent 自动提交（policy 放行的 safe 属性面）后数据刷新 +
          // 对应提案卡推进 applied（此前仅 REST approve 通道刷新地图）。
          if (commitInfo.ref_id && commitInfo.content_revision_after) {
            refreshDatasetLayer(sessionIdRef.current ?? '', commitInfo.ref_id, commitInfo.content_revision_after);
          }
          if (commitInfo.plan_id) {
            setMessages((prev) =>
              setFeatureEditProposalStatus(prev, {
                planId: commitInfo.plan_id,
                status: 'applied',
                receipt: {
                  entry_seq: (commitInfo.receipt?.entry_seq as number | undefined) ?? undefined,
                  content_revision_after: commitInfo.content_revision_after,
                },
              }));
          }
        }
        if (decision.explorerTaskId) {
          startExplorerProgressStream(decision.explorerTaskId);
        }
        if (decision.layerMount) {
          const mount = decision.layerMount;
          useHudStore.getState().addLayer(mount.addLayerArg as never);
          // A GIS result is often auto-mounted hidden before the agent authors
          // its final MapSpec.  In that case addLayer is intentionally a no-op;
          // update the existing ref layer with the reviewed presentation and
          // generation instead of creating a duplicate layer（命名不得回退）。
          if (mount.updateLayerArg) {
            const { id, arg } = mount.updateLayerArg as { id: string; arg: Record<string, unknown> };
            useHudStore.getState().updateLayer(id, arg as never, { source: 'server' });
          }
          // 「地图随对话」：runtime_patch 声明 visible → 标记当前轮。
          if (mount.agentDisplayed) {
            noteAgentDisplayed(mount.layerId);
          }
          if (mount.cartographyTitle) {
            useHudStore.getState().setCartographyTitle(mount.cartographyTitle);
          }
          if (mount.shouldFetchFullFC && payload.geojson_ref) {
            const sid = sessionIdRef.current;
            const fetchRef = payload.geojson_ref;
            const layerName = (mount.addLayerArg as { name?: string }).name ?? fetchRef;
            // SEC-08：匿名会话的图层引用数据受 owner_token 保护。
            const token0 = sessionTokenRef.current;
            // extreme-scale v2：统一数据面调度器（单飞/预算/ETag/取消）。
            // 会话切换的 abort 仍走 layerFetchAbortRef 信号；取消后的迟到
            // 完成由调度器 stale 闸 + session 守卫双层防护。
            requestRefFC({
              sessionId: sid ?? '',
              refId: fetchRef,
              // F13：数据身份 revision 进缓存键（与 MVT tile URL 的
              // v=<content_revision> 同源；#1112 同 ref 覆盖不串数据）。
              dataRevision: payload.ref_descriptor?.content_revision,
              ownerToken: token0,
              urgency: 'interactive',
              reasonCode: 'sse:add-layer',
              signal: layerFetchAbortRef.current?.signal,
            })
              .then((res) => {
                if (res.status === 'cancelled') return; // 预期控制流（会话切换/卸载）
                if (res.status === 'failed' || !res.fc) {
                  reportLayerFetchFailure(
                    '[LiveLayerFetch] Failed to fetch geojson_ref:',
                    layerName,
                    res.error,
                  );
                  // Workspace V2：失败回执进 resolver 墓碑（TTL 有界）—— 否则
                  // HUD 挂载路径的死 ref 只留空占位 FC，状态词表会永远显示
                  // 「加载中」而不是「已过期」。
                  try {
                    markRefSourceFailed(fetchRef);
                  } catch {
                    /* 墓碑是增值投影，失败不阻断 */
                  }
                  return;
                }
                const geojson = res.fc;
                if (geojson && (geojson.type === 'FeatureCollection' || geojson.features)) {
                  // #1385 F03：会话切换后不得把 A 的 FC 写入 B 并飞到 A 范围。
                  if (sessionIdRef.current !== sid) return;
                  // Guard: only write if the layer still exists with this ref (not removed and re-added with different data)
                  const current = useHudStore.getState().layers.find((l) => l.id === fetchRef);
                  if (current && current._refId === fetchRef) {
                    useHudStore.getState().updateLayer(fetchRef, { source: geojson as unknown as GeoJSONFeatureCollection });
                    // Store-mounted add_layer never reaches the handler flyTo.
                    // Frame the fetched features so POIs are not a 1px spec
                    // on the default China view. source='agent'：这是 Agent
                    // 图层挂载后的自动取景，地图面板只动相机、不以用户通道
                    // 提交 set_view（服务端 desired view 由 Agent 的 MapSpec 携带）。
                    useHudStore.getState().focusLayer(fetchRef, { source: 'agent' });
                  }
                }
              })
              .catch((err) => {
                // 调度器结算 promise 本不 reject；此 catch 是 then 体内意外异常
                // （toast/store 写入）的兜底，防 unhandled rejection —— 与
                // map-state-restore.ts restoreSessionMapLayers 同姿势。
                reportLayerFetchFailure(
                  '[LiveLayerFetch] Failed to fetch geojson_ref:',
                  layerName,
                  err,
                );
              });
          }
          setMessages((prev) => attachLayerChip(prev, {
            messageId: thinkingId,
            layerName: (mount.addLayerArg as { name?: string }).name ?? '',
            resultId: workbenchResultId,
          }));
        }
        if (decision.chart) {
          setMessages((prev) => attachChart(prev, {
            messageId: thinkingId,
            chart: decision.chart,
          }));
        }
      } else if (event.event === 'plan_ready') {
        const agentPlan = planReadyDecision(data);
        if (agentPlan) {
          setMessages((prev) => attachAgentPlan(prev, { messageId: thinkingId, agentPlan }));
        } else {
          devOnly.warn('[plan_ready] parse failed');
        }
      } else if (event.event === 'plan_step_done') {
        setMessages((prev) => markAgentPlanStepDone(prev, {
          messageId: thinkingId,
          stepN: data.step_n,
        }));
      } else if (event.event === 'plan_finalized') {
        setMessages((prev) => finalizeAgentPlan(prev, {
          messageId: thinkingId,
          skipped: data.skipped ?? [],
        }));
      } else if (
        event.event === 'session_plan_updated' ||
        event.event === 'session_plan_progress' ||
        event.event === 'session_plan_superseded' ||
        event.event === 'session_plan_step'
      ) {
        // #1048 + ADR-0180: SessionPlan 实时增量（Pi/legacy 双 host，与上方
        // plan_* 是两个计划概念，ADR-0076）。载荷是冻结的线上投影
        // （session_plan.py / harness_kernel 构造），本 hook 只在既有分发链
        // 里识别事件名并原样转交；信封关联与状态应用在 useSessionPlan。
        // 跨会话事件已被本函数顶部的 INV-2 守卫丢弃。
        onSessionPlanEvent?.(event.event, data as Record<string, unknown>);
      } else if (event.event === 'map_finalization') {
        // ADR-0081：后端 Completion Runtime 的完成态披露。决策经
        // mapFinalizationAdapter（跨会话守卫/bbox 幂等门/去重），本层只执行。
        const decision = mapFinalizationDecision(
          data,
          {
            sessionId: sessionIdRef.current,
            lastNotice: lastFinalizationNoticeRef.current,
          },
          (p) => finalizationUserNotice(p as unknown as Parameters<typeof finalizationUserNotice>[0]),
        );
        if (decision.command) {
          dispatchAction(decision.command);
        }
        if (decision.notice) {
          lastFinalizationNoticeRef.current = decision.nextLastNotice;
          try {
            useToastStore.getState().addToast(decision.notice.text, 'warning');
          } catch {
            devOnly.warn('[MapFinalization]', decision.notice.text);
          }
        }
      } else if (event.event === 'step_cancelled') {
        // B-P2: 步骤被抢占取消时后端下发 step_cancelled。把对应 running 的
        // tool-call 行标记为已取消（复用 failed 形态），否则该行会一直停在
        // running 直到流结束。R2F-2: 取消的调用不会发 step_result —— 丢弃
        // 其排队 args，重试的 step_result 与重试的 args 配对。
        const tool = data.tool;
        if (typeof tool === 'string' && tool) {
          const stepId = typeof data.step_id === 'string' ? data.step_id : undefined;
          useHudStore.getState().discardPendingToolArgs(tool);
          markToolCallStatus(tool, 'failed', '已取消', undefined, stepId);
        }
      } else if (event.event === 'task_cancelled') {
        // #466: 抢占取消的 task 不再发 step_result/step_cancelled —— 清空
        // turn-scoped pending args + 兜底终结全部 running 行。
        rotateLayerFetches();
        useHudStore.getState().resetPendingToolArgs();
        finalizeToolCalls('failed', '已取消');
        setMessages((prev) => appendTurnNotice(prev, {
          messageId: thinkingId,
          kind: 'cancelled',
        }));
      } else if (
        event.event === 'error' ||
        event.event === 'step_error' ||
        event.event === 'task_error'
      ) {
        // B-P2-13: 保留已流式内容，只追加真实错误 detail（R2F-2/#466/#608
        // 语义经 errorEventAdapter 决策）。
        const decision = errorEventDecision(event);
        if (decision.toolStatus) {
          useHudStore.getState().discardPendingToolArgs(decision.toolStatus.tool);
          markToolCallStatus(
            decision.toolStatus.tool,
            'failed',
            decision.toolStatus.error,
            undefined,
            decision.toolStatus.stepId,
          );
        } else if (decision.resetPendingToolArgs) {
          useHudStore.getState().resetPendingToolArgs();
        }
        if (decision.finalizeAllRunning) {
          finalizeToolCalls('failed', decision.detail);
        }
        setMessages((prev) => appendTurnNotice(prev, {
          messageId: thinkingId,
          kind: 'error',
          detail: decision.detail,
        }));
      } else if (event.event === 'done' || event.event === 'task_complete') {
        // #518: isThinking 必须在终态事件到达时翻转（连接仍可保持打开推送
        // explorer 进度）。#608: 残留 running 行兜底终结，spinner 不永转。
        activeTurnIdRef.current = null; // G29：turn 终态 → 追加指令目标失效
        finalizeToolCalls('failed', '未收到执行结果');
        if (thinkingId) {
          setMessages((prev) => clearThinkingFlag(prev, { messageId: thinkingId }));
          // 终态兜底：模型只调工具、零文本 token → 至少给出一条系统说明
          // （已有文字则原样不动；幂等 —— done 与 task_complete 双到达不重复）。
          const stepCount = Number((data as { step_count?: unknown } | null)?.step_count ?? 0);
          setMessages((prev) => discloseMissingAnswer(prev, {
            messageId: thinkingId,
            stepCount: Number.isFinite(stepCount) ? stepCount : 0,
          }));
        }
        // G28（A24）：task_complete.goal_satisfaction → GoalSatisfactionCard。
        // 与 SSE/最终文本消费同一持久化裁决（bounded_payload 投影）；载荷
        // 缺席/解析非法 → 不挂载（零漂移）。跨会话已被 INV-2 顶部守卫拦截。
        const goal = parseGoalSatisfaction(data);
        if (goal && thinkingId) {
          setMessages((prev) => attachGoalSatisfaction(prev, {
            messageId: thinkingId,
            goal,
          }));
        }
      } else if (event.event === 'tool_result') {
        // Legacy engine emits tool_result after step_result; Pi path may omit
        // it. Mark a still-running matching row completed if step_result
        // never arrived. Already-terminal rows are left untouched.
        const name = typeof data?.name === 'string' ? data.name : '';
        if (name) markToolCallStatus(name, 'completed');
      } else if (event.event === 'resume_gap') {
        // Replay buffer evicted the head of the turn (#398). Non-blocking:
        // keep the stream going and tell the user some events were skipped.
        useToastStore.getState().addToast(
          '对话回放被截断，部分中间事件未能重放。',
          'warning',
        );
      } else if (event.event === 'explorer_progress') {
        // #518: 归一化逻辑抽到 applyExplorerProgressToStore（与独立
        // /explorer/stream/{task_id} 消费者共用），聊天流与独立流一致。
        applyExplorerProgressToStore(data as Record<string, unknown>);
      } else if (event.event === 'ui_action') {
        // ADR-0194：生成式微 UI 挂载（mount_widget）。extractMountedWidget
        // 是 mount 前最后一道校验（isWidgetSpecSafe），不合规静默丢弃。
        const widget = extractMountedWidget(data);
        if (widget) {
          useHudStore.getState().pushCopilotWidget(widget);
        }
      } else if (event.event === 'clarification') {
        // 方向 3（ADR-0222）：requirement IR blocking 澄清 envelope 挂到
        // 本轮助手消息。载荷校验在 clarificationDecision（缺 request_id/
        // questions 越界 → 丢弃，不渲染半张卡）。跨会话守卫（INV-2 同款）：
        // 迟到的旧会话事件不挂到新会话的消息流。
        const payloadSid =
          typeof (data as Record<string, unknown> | null)?.session_id === 'string'
            ? ((data as Record<string, unknown>).session_id as string)
            : '';
        if (payloadSid && payloadSid !== sessionIdRef.current) return;
        const clarification = clarificationDecision(data);
        if (clarification && thinkingId) {
          setMessages((prev) => attachClarification(prev, {
            messageId: thinkingId,
            clarification,
          }));
        }
      } else if (event.event === 'model_status') {
        // G37：本 turn 模型应用回执（requested/effective/思考档/失败原
        // 因）—— 会话级实时旁证；权威事实在服务端回执，组件经 store 订阅。
        const modelStatus = parseModelStatus(data);
        if (modelStatus && modelStatus.session_id === sessionIdRef.current) {
          useModelRuntimeStore.getState().observe(modelStatus);
        }
      } else if (event.event === 'pi_interaction') {
        // G29：原生运行中交互卡片挂到本轮助手消息（当前 run 阻塞等待）。
        // 跨会话守卫与 clarification 同款；载荷校验在 runtimeInteractionCard。
        const payloadSid =
          typeof (data as Record<string, unknown> | null)?.session_id === 'string'
            ? ((data as Record<string, unknown>).session_id as string)
            : '';
        if (payloadSid && payloadSid !== sessionIdRef.current) return;
        const card = runtimeInteractionCard(data);
        if (card && thinkingId) {
          setMessages((prev) => upsertRuntimeInteraction(prev, {
            messageId: thinkingId,
            card,
          }));
        }
      } else if (event.event === 'pi_interaction_update') {
        // G29：卡片状态更新（回答已接纳/续接观察/取消/过期/失效）。可能
        // 迟到于消息切换 —— 全列扫描按 interactionId 命中。跨会话守卫与
        // pi_interaction 同款（review P3-9：不对称是脆弱面）。
        const updateSid =
          typeof (data as Record<string, unknown> | null)?.session_id === 'string'
            ? ((data as Record<string, unknown>).session_id as string)
            : '';
        if (updateSid && updateSid !== sessionIdRef.current) return;
        const update = runtimeInteractionUpdate(data);
        if (update) {
          const statusMap: Record<string, import('@/lib/types/runtime-interaction').RuntimeInteractionStatus> = {
            answer_written: 'answered',
            resolved: 'resolved',
            cancelled: 'cancelled',
            timed_out: 'timed_out',
            invalidated: 'invalidated',
          };
          const next = statusMap[update.state];
          if (next) {
            setMessages((prev) => setRuntimeInteractionStatus(prev, {
              interactionId: update.interactionId,
              status: next,
              answerDisplay: update.answerDisplay,
              answerKind: update.answerKind,
              resolveEvidence: update.evidence,
            }));
          }
        }
      } else if (event.event === 'pi_ui') {
        // G29：fire-and-forget 只读投影 —— notify 以有界 content 行披露，
        // 不要求回答、不渲染 HTML；status/widget/title/建议仅记录状态。
        const fire = runtimeUiFire(data);
        if (fire?.kind === 'notify' && fire.message) {
          const tag = fire.notifyType === 'error' ? '⚠' : fire.notifyType === 'warning' ? '⚠' : 'ℹ';
          setMessages((prev) => appendMessage(prev, {
            id: `pi-ui-notify-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
            role: 'assistant',
            content: `${tag} ${fire.message}`,
            timestamp: Date.now(),
          } as import('@/lib/chat/message-reducer').ChatStreamMessage));
        }
      } else if (event.event === 'pi_turn_message') {
        // G29：运行中追加指令的真实 disposition（接纳 ≠ 已消费）。跨会话
        // 守卫同款（review P3-9）；文案走 i18n（review P3-7）。
        const payload = (data ?? {}) as Record<string, unknown>;
        const steerSid = typeof payload.session_id === 'string' ? payload.session_id : '';
        if (steerSid && steerSid !== sessionIdRef.current) return;
        const modeLabel = payload.mode === 'queue'
          ? msg('chat.interaction.steerQueued')
          : msg('chat.interaction.steerSent');
        const disposition = payload.disposition
          ? ` (${typeof payload.disposition === 'string' ? payload.disposition : JSON.stringify(payload.disposition).slice(0, 80)})`
          : '';
        setMessages((prev) => appendMessage(prev, {
          id: `pi-steer-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          role: 'assistant',
          content: `${modeLabel}${disposition}`,
          timestamp: Date.now(),
        } as import('@/lib/chat/message-reducer').ChatStreamMessage));
      } else if (event.event === 'attachment_receipt') {
        // G36（ADR-0291）：逐附件送模回执 —— 回填最后一条带附件的用户消息
        // （sent/refused + reason；跨会话守卫同款）。
        const payload = (data ?? {}) as Record<string, unknown>;
        const receiptSid = typeof payload.session_id === 'string' ? payload.session_id : '';
        if (receiptSid && receiptSid !== sessionIdRef.current) return;
        const attachment = payload.attachment as Record<string, unknown> | undefined;
        if (!attachment || typeof attachment.evidence_id !== 'string') return;
        const evidenceId = attachment.evidence_id;
        const status = attachment.status === 'sent' ? 'sent' : 'refused';
        const reason = typeof attachment.reason === 'string' ? attachment.reason.slice(0, 80) : undefined;
        setMessages((prev) => {
          for (let i = prev.length - 1; i >= 0; i--) {
            const m = prev[i];
            const atts = m.attachments;
            if (m.role === 'user' && Array.isArray(atts)
                && atts.some((a) => a.evidence_id === evidenceId)) {
              const next = [...prev];
              next[i] = {
                ...m,
                attachments: atts.map((a) =>
                  a.evidence_id === evidenceId ? { ...a, status, reason } : a),
              };
              return next;
            }
          }
          return prev;
        });
      } else if (event.event === 'turn_context_receipt') {
        // G43（ADR-0295）：本轮上下文装配回执 —— 挂到最后一条 user 消息
        //（按 turn_id 幂等；跨会话守卫同款）。摘要有界：digest/计数/状态，
        // 完整源清单在面板展开时按 session+turn 拉取。
        const payload = (data ?? {}) as Record<string, unknown>;
        const receiptSid = typeof payload.session_id === 'string' ? payload.session_id : '';
        if (receiptSid && receiptSid !== sessionIdRef.current) return;
        const turnId = typeof payload.turn_id === 'string' ? payload.turn_id : '';
        if (!turnId) return;
        const counts = (payload.counts ?? {}) as Record<string, unknown>;
        const summary: import('@/lib/api/turnContext').TurnContextReceiptSummary = {
          session_id: receiptSid,
          turn_id: turnId,
          receipt_id: typeof payload.receipt_id === 'number' ? payload.receipt_id : null,
          digest: typeof payload.digest === 'string' ? payload.digest : null,
          status: typeof payload.status === 'string' ? payload.status : 'unknown',
          disposition: typeof payload.disposition === 'string' ? payload.disposition : null,
          turn_outcome: typeof payload.turn_outcome === 'string' ? payload.turn_outcome : null,
          policy_version: typeof payload.policy_version === 'number' ? payload.policy_version : 0,
          mode: typeof payload.mode === 'string' ? payload.mode : 'typed',
          counts: {
            included: typeof counts.included === 'number' ? counts.included : undefined,
            omitted: typeof counts.omitted === 'number' ? counts.omitted : undefined,
            truncated: typeof counts.truncated === 'number' ? counts.truncated : undefined,
            sources_total: typeof counts.sources_total === 'number' ? counts.sources_total : undefined,
          },
          persisted: payload.persisted !== false,
        };
        setMessages((prev) =>
          attachTurnContextReceipt(prev, { turnId, receipt: summary }));
      }
    },
    [setSessionId, sessionIdRef, sessionTokenRef, rememberSessionToken, dispatchAction, markToolCallStatus, finalizeToolCalls, setMessages, startExplorerProgressStream, onSessionPlanEvent, refreshDatasetLayer, rotateLayerFetches]
  );

  // DUP-1: bounded auto-reconnect for the chat stream. Opt-in by explicit
  // config; the backend treats a re-POST carrying Last-Event-ID as a read-only
  // resume (replays missed events, never re-executes the turn), and replayed
  // events are deduped by id in useMapBridge. 2 attempts, 500ms→1s backoff.
  // ADR-0194：画布可供性上报通道注册（会话 id / 匿名 owner_token 由会话
  // 持有方提供；未注册时 reportAffordance 退化为仅 stage）。
  useEffect(() => {
    configureAffordanceChannel({
      getSessionId: () => sessionIdRef.current ?? null,
      getOwnerToken: () =>
        getSessionToken?.(sessionIdRef.current ?? '') ?? sessionTokenRef.current,
    });
  }, [sessionIdRef, sessionTokenRef, getSessionToken]);

  const bridge = useMapBridge(sessionId, dispatchAction, onEvent, sessionTokenRef, RECONNECT_OPTS, getSessionToken);
  const isLoading = bridge.aiStatus === 'thinking' || bridge.aiStatus === 'acting';

  const handlePlanAction = useCallback((planId: string, action: 'approve' | 'revise' | 'reject') => {
    const nextStatus = action === 'approve' ? 'approved' : action === 'revise' ? 'revising' : 'rejected';
    setMessages((prev) => setPlanStatus(prev, { planId, status: nextStatus }));
    const text =
      action === 'approve'
        ? `执行计划 ${planId}`
        : action === 'revise'
        ? `修改计划 ${planId}（说说哪里需要调整）`
        : `取消计划 ${planId}`;
    setTimeout(() => {
      // #468: the optimistic status above is only honest once the follow-up
      // send actually went through. A failed send (network death, exhausted
      // stream) left the card locked forever with the plan unexecuted — roll
      // it back to pending so the buttons are actionable again (the stream
      // error itself is surfaced separately by the bridge/chat error UI).
      const sent = handleSendRef.current?.(text);
      if (!sent || typeof sent.then !== 'function') return;
      const revert = () => {
        setMessages((prev) => setPlanStatus(prev, { planId, status: 'pending' }));
      };
      sent.then((ok) => {
        if (!ok) revert();
      }).catch(revert);
    }, 0);
  }, [setMessages]);

  /**
   * 方向 3（ADR-0222）：重取服务端 pending envelope 并按真相重置卡片。
   * 返回是否成功（fail-open：失败保留现状，调用方决定兜底态）。
   */
  const refreshPendingClarification = useCallback(async (): Promise<boolean> => {
    const sid = sessionIdRef.current;
    if (!sid) return false;
    try {
      const env = await getPendingClarification(sid, sessionTokenRef.current || undefined);
      if (sessionIdRef.current !== sid) return false;
      setMessages((prev) => replaceClarificationEnvelope(prev, { envelope: env }));
      return true;
    } catch {
      return false;
    }
  }, [setMessages, sessionIdRef, sessionTokenRef]);

  const handleClarificationSubmit = useCallback(
    (
      state: import('@/lib/types/clarification').ClarificationCardState,
      answers: { context_key: string; value: string }[],
      waiveKeys: string[],
    ) => {
      const sid = sessionIdRef.current;
      const env = state.envelope;
      if (!sid) return;
      setMessages((prev) =>
        setClarificationStatus(prev, { requestId: env.request_id, status: 'submitting' }),
      );
      submitClarificationAnswer(
        sid,
        env.request_id,
        env.requirement_revision,
        answers,
        waiveKeys,
        sessionTokenRef.current || undefined,
      )
        .then(async (result) => {
          if (sessionIdRef.current !== sid) return;
          if (!result.resolved_all) {
            // 部分作答（review P1-2）：仍有 blocking 未决——不锁定卡片、
            // 不自动续行；以服务端 pending 真相换入下一问（后端已解除
            // 兄弟问题的发射抑制，下一 turn 也会再发）。刷新失败 → 卡片
            // 转 error（可重试；重提交旧答案得 duplicate → resolved_all，
            // 不死锁在 submitting，review N3）。
            const refreshed = await refreshPendingClarification();
            if (sessionIdRef.current !== sid) return;
            if (!refreshed) {
              setMessages((prev) =>
                setClarificationStatus(prev, {
                  requestId: env.request_id, status: 'error',
                }));
            }
            return;
          }
          const byKey = new Map(env.questions.map((q) => [q.context_key, q]));
          const submittedAnswers: Record<string, string> = {};
          for (const a of answers) submittedAnswers[a.context_key] = a.value;
          for (const k of waiveKeys) {
            const q = byKey.get(k);
            submittedAnswers[k] = q?.default_value ?? '';
          }
          setMessages((prev) =>
            setClarificationStatus(prev, {
              requestId: env.request_id,
              status: 'submitted',
              submittedAnswers,
            }),
          );
          // 续行：与 plan 审批同模式（#468 同款失败不回滚——答案已在服务端
          // 落地，续行失败只是没继续跑，用户重发即可，卡片不应退回 open）。
          setTimeout(() => {
            if (sessionIdRef.current === sid) void handleSendRef.current?.(t('chat.clarify.continue'));
          }, 0);
        })
        .catch((err: unknown) => {
          if (sessionIdRef.current !== sid) return;
          if (err instanceof ApiError && (err.status === 409 || err.status === 404)) {
            void refreshPendingClarification();
            return;
          }
          setMessages((prev) =>
            setClarificationStatus(prev, { requestId: env.request_id, status: 'error' }),
          );
        });
    },
    [setMessages, refreshPendingClarification, sessionIdRef, sessionTokenRef],
  );

  // G29：运行中交互提交（REST 直达原生协议 —— 当前 run 自动续行，无续行消息）。
  const handleRuntimeInteractionSubmit = useCallback(
    (
      state: import('@/lib/types/runtime-interaction').RuntimeInteractionCardState,
      answer: { value?: string; confirmed?: boolean; cancelled?: boolean },
    ) => {
      const sid = sessionIdRef.current;
      if (!sid) return;
      setMessages((prev) =>
        setRuntimeInteractionStatus(prev, {
          interactionId: state.interactionId, status: 'submitting',
        }),
      );
      submitRuntimeInteractionAnswer(
        sid, state.interactionId, answer, sessionTokenRef.current || undefined,
      )
        .then((result) => {
          if (sessionIdRef.current !== sid) return;
          // accepted → answer_written（等待任务继续；后续 pi_interaction_update
          // 会把 resolved/终态推来）。already_answered/duplicate → 用服务端状态。
          const state2 = result.state === 'answer_written' ? 'answered' : result.state;
          const mapped = (['resolved', 'cancelled', 'timed_out', 'invalidated'] as const).includes(
            state2 as never,
          )
            ? (state2 as import('@/lib/types/runtime-interaction').RuntimeInteractionStatus)
            : 'answered';
          const display =
            answer.cancelled ? undefined
            : answer.value ?? (answer.confirmed === true
              ? msg('chat.interaction.confirmYes')
              : answer.confirmed === false ? msg('chat.interaction.confirmNo') : undefined);
          setMessages((prev) =>
            setRuntimeInteractionStatus(prev, {
              interactionId: state.interactionId,
              status: mapped,
              answerDisplay: display,
            }),
          );
        })
        .catch((err: unknown) => {
          if (sessionIdRef.current !== sid) return;
          const code = err instanceof ApiError
            ? String((err.body as { error?: unknown } | null)?.error ?? err.status)
            : '';
          setMessages((prev) =>
            setRuntimeInteractionStatus(prev, {
              interactionId: state.interactionId,
              status: 'error',
              errorCode: code,
            }),
          );
        });
    },
    [setMessages, sessionIdRef, sessionTokenRef],
  );

  // G29：运行中追加指令（adjust=steer / queue=follow_up）。与澄清续行不同：
  // 当前 run 不中断；disposition 由 pi_turn_message 事件披露。
  const handleTurnMessage = useCallback(
    async (text: string, mode: 'adjust' | 'queue'): Promise<boolean> => {
      const sid = sessionIdRef.current;
      const tid = activeTurnIdRef.current;
      if (!sid || !tid) return false;
      // G36（ADR-0291，V31）：运行中附图 —— 草稿随 steer/follow_up 原生
      // images 通道送达（服务端同一 bridge 裁决面）；无草稿 = 旧行为。
      const drafts = useVisualAttachStore.getState().sessionId === sid
        ? useVisualAttachStore.getState().consumeDrafts()
        : [];
      try {
        const result = await sendTurnMessage(
          sid, tid, text, mode, sessionTokenRef.current || undefined,
          drafts.length
            ? drafts.map((d) => ({ evidence_id: d.evidenceId }))
            : null,
        );
        const accepted = result.accepted === true;
        // F367（F05a#3）：REST 等待期间切换了会话 → A 的附件回执属于 A 的转录，
        // 不追加到 B（相邻路径同款会话守卫）。
        if (sessionIdRef.current !== sid) return accepted;
        // review P2#8：回执披露进转录（含拒绝原因），accepted !== true 同样
        // 回滚草稿（附件已保存、指令未送达 —— 用户可重试）。
        const resultRec = result as unknown as Record<string, unknown>;
        const receipts = Array.isArray(resultRec.attachments)
          ? (resultRec.attachments as Array<
              { evidence_id?: string; status?: string; reason?: string }
            >)
          : [];
        if (receipts.length) {
          const lines = receipts.map((r) => {
            const okPart = r.status === 'sent'
              ? msg('sidebar.chat.visualAttach.receiptSent')
              : `${msg('sidebar.chat.visualAttach.receiptRefused')}${r.reason ? ` (${r.reason})` : ''}`;
            return `${r.evidence_id ?? ''} ${okPart}`;
          }).join(' / ');
          setMessages((prev) => [
            ...prev,
            {
              id: `pi-attach-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
              role: 'assistant',
              content: `📎 ${lines}`,
              timestamp: Date.now(),
            } as import('@/lib/chat/message-reducer').ChatStreamMessage,
          ]);
        }
        if (!accepted && drafts.length
            && useVisualAttachStore.getState().sessionId === sid) {
          const still = useVisualAttachStore.getState().drafts;
          for (const d of drafts) {
            if (!still.some((x) => x.evidenceId === d.evidenceId)) {
              useVisualAttachStore.getState().addDraft(d);
            }
          }
        }
        return accepted;
      } catch {
        // 发送失败：草稿回滚（证据仍为服务端 draft 态）。
        if (drafts.length && useVisualAttachStore.getState().sessionId === sid) {
          const still = useVisualAttachStore.getState().drafts;
          for (const d of drafts) {
            if (!still.some((x) => x.evidenceId === d.evidenceId)) {
              useVisualAttachStore.getState().addDraft(d);
            }
          }
        }
        return false;
      }
    },
    [sessionIdRef, sessionTokenRef, setMessages],
  );

  // G29（WP10）：刷新/重连水合 —— GET pending 运行中交互，把仍可作答的
  // 卡片挂到一条稳定的助手消息上（页面刷新后活请求仍可回答；进程重启后
  // 服务端如实返回空/终态 —— 绝不伪造跨代际可作答）。
  useEffect(() => {
    const sid = sessionIdRef.current;
    if (!sid) return;
    let cancelled = false;
    fetchRuntimeInteractions(sid, sessionTokenRef.current || undefined)
      .then((view) => {
        if (cancelled || sessionIdRef.current !== sid) return;
        const cards = (view.pending ?? [])
          .map((p) => runtimeInteractionCard(p))
          .filter((c): c is NonNullable<typeof c> => c !== null);
        if (cards.length === 0) return;
        setMessages((prev) => {
          const hydrateId = `${sid}-runtime-interactions`;
          const existing = prev.find((m) => m.id === hydrateId);
          const baseMessage = existing ?? {
            id: hydrateId,
            role: 'assistant',
            content: '',
            timestamp: Date.now(),
          } as import('@/lib/chat/message-reducer').ChatStreamMessage;
          const merged = {
            ...baseMessage,
            runtimeInteractions: cards,
          };
          return existing
            ? prev.map((m) => (m.id === hydrateId ? merged : m))
            : [...prev, merged];
        });
      })
      .catch(() => {
        /* 水合失败静默 —— SSE 流/ring 仍是主通道 */
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, setMessages]);

  // #468: the ref carries handleSend's success signal (true = the turn
  // completed; false/rejection = failed) so plan approval can roll back.
  const handleSendRef = useRef<((text: string) => Promise<boolean>) | null>(null);
  loadingGuardRef.current = isLoading;
  // F-5: synchronous in-flight guard. ``isLoadingRef`` is only refreshed during
  // render, so two sends in the same tick (before re-render) both passed the
  // guard and produced duplicate user/thinking messages plus a phantom "完成。"
  // bubble. This ref is set synchronously at entry and cleared in finally.
  const handleSend = useCallback(
    async (userMsg: string): Promise<boolean> => {
      if (!userMsg || loadingGuardRef.current || sendingRef.current) return false;

      // 「地图随对话」：新对话轮次。本轮 agent 展示图层时，旧轮的可见
      // 分析图层让位（lib/chat/turn-focus）。
      nextTurn();

      // #466: pending tool-arg evidence is TURN-scoped. Args queued by an
      // interrupted previous turn (stream cut, task_cancelled without
      // step_cancelled, exhausted reconnects) must never be FIFO-consumed by
      // THIS turn's step_results as wrong input evidence.
      useHudStore.getState().resetPendingToolArgs();
      flushInteractionBus();
      const brush = getSelection();
      const brushIds = brush?.selected_ids?.slice(0, 50) ?? [];
      const selection = brush && (brushIds.length > 0 || brush.predicate)
        ? {
            layer_id: brush.layer_id,
            id_field: brush.id_field ?? null,
            selected_ids: brushIds,
            predicate: brush.predicate ?? null,
            matched_count: brush.matched_count ?? brushIds.length,
            approximate: (brush.matched_count ?? brushIds.length) > brushIds.length,
          }
        : null;

      const { viewport, baseLayer, is3D, layers: hudLayers, selectedFeature, focusLayerId } = useHudStore.getState();
      const liveSnapshot = getMapSnapshot();
      const mapState = {
        viewport: {
          center: liveSnapshot?.center ?? viewport.center,
          zoom: liveSnapshot?.zoom ?? viewport.zoom,
          bearing: liveSnapshot?.bearing ?? viewport.bearing ?? 0,
          pitch: liveSnapshot?.pitch ?? viewport.pitch ?? 0,
          bounds: liveSnapshot?.bounds ?? viewport.bounds ?? undefined,
        },
        base_layer: baseLayer,
        // 前端注册表受 env / 部署 profile 门控（CARTO key、天地图 token、
        // air_gapped），可能只是后端目录的一部分。上报可渲染清单，后端
        // switch_base_layer 才不会"记成功"一个前端只会 target_not_found 的底图。
        base_layer_catalog: TILE_PROVIDERS.map((provider) => provider.name),
        is_3d: is3D,
        layers: hudLayers.map((l: any) => ({
          id: l.id,
          name: l.name,
          type: l.type,
          visible: l.visible,
          opacity: l.opacity,
          group: l.group,
          _refId: l._refId,
          _tileUrl: l._tileUrl,
          _descriptor: l._descriptor,
          featureCount:
            l.source && typeof l.source === 'object' && 'features' in l.source
              ? (l.source as any).features?.length ?? 0
              : undefined,
          style: l.style,
          // Structured legend metadata is bounded and lets the backend compare
          // desired MapSpec semantics with the actual runtime observation.
          legend_spec: l.legend_spec,
        })),
        user_location: userLocation
          ? { lng: userLocation.lng, lat: userLocation.lat, accuracy: userLocation.accuracy }
          : null,
        // FE-4 (design §7)：选中要素快照必须是有界的 —— 父图层 id（非 __ 子图层）、
        // 稳定要素标识、≤5 个标量关键属性、可算时的 bbox。原始要素 payload /
        // geometry 永远不进 prompt 路径（后端 build_map_state_summary 只消费这些字段）。
        selected_feature: selectedFeature
          ? {
              ...buildSelectedFeatureSnapshot(selectedFeature, hudLayers.map((l) => l.id)),
              ...(brushIds.length ? { selected_ids: brushIds } : {}),
            }
          : (brushIds.length
              ? {
                  layer_id: brush?.layer_id ?? null,
                  feature_id: brushIds[0],
                  selected_ids: brushIds,
                  is_approximate: selection?.approximate || undefined,
                }
              : null),
        selection,
        // FE-4 (design §7)：用户聚焦图层（tool-call 卡片 / 图层面板聚焦）随 map_state
        // 上报，后端以"用户聚焦图层: Z"注入环境感知；无聚焦时省略。
        focus_layer_id: focusLayerId ?? null,
      };

      // G36（ADR-0291）：消费视觉附图草稿（ref-only；evidence bytes 已在
      // intake 上传）。乐观消息携带附件 chips；发送失败时草稿回滚（证据
      // 仍是服务端 draft 态，未绑定消息 —— 「附件已保存、turn 未开始」）。
      const attachDrafts = useVisualAttachStore.getState().sessionId === sessionIdRef.current
        ? useVisualAttachStore.getState().consumeDrafts()
        : [];
      const userMsgId = msgIdGen.current.next();
      setMessages((prev) => appendMessage(prev, {
        id: userMsgId,
        role: 'user',
        content: userMsg,
        timestamp: new Date(),
        ...(attachDrafts.length
          ? {
              attachments: attachDrafts.map((d) => ({
                evidence_id: d.evidenceId,
                source_type: d.sourceType,
                label: d.label,
                thumbUrl: d.thumbUrl,
                mapspec_revision: d.mapspecRevision ?? null,
                status: 'pending',
              })),
            }
          : {}),
      }));

      const thinkingMsgId = msgIdGen.current.next();
      thinkingMsgIdRef.current = thinkingMsgId;
      tokenBatcherRef.current?.reset();
      thinkParserRef.current?.reset();
      setMessages((prev) => appendMessage(prev, {
        id: thinkingMsgId,
        role: 'assistant',
        content: '',
        timestamp: new Date(),
        isThinking: true,
      }));

      const sendGeneration = ++sendGenerationRef.current;
      try {
        // F-5: set inside the try so a synchronous throw in the setup above
        // (which runs before this point, no awaits) cannot leave the guard
        // stuck. It is still set before the first await, so a same-tick second
        // send (which can only run once we yield at bridge.send) sees it.
        sendingRef.current = true;
        await bridge.send(
          userMsg,
          mapState,
          attachDrafts.length
            ? attachDrafts.map((d) => ({ evidence_id: d.evidenceId }))
            : null,
        );

        if (sendGeneration !== sendGenerationRef.current) return false;

        // Flush any tokens still pending in the current frame so the final
        // streamed text is applied before the thinking→done transition.
        tokenBatcherRef.current?.flush();

        setMessages((prev) => settleThinkingMessage(prev, { messageId: thinkingMsgId }));
        // #468: turn outcome for optimistic-UI callers (plan approval). The
        // bridge resolves even when the stream died — the store's terminal
        // aiStatus (synced by useMapBridge before the send promise settles)
        // is the truthful signal.
        const ok = useHudStore.getState().aiStatus !== 'error';
        // G36：turn 未成功起步（发送失败/未开始）→ 草稿回滚（服务端证据仍
        // 是 draft 态）；turn 已开始则证据随回执转 bound，不回滚。
        if (!ok && attachDrafts.length
            && useVisualAttachStore.getState().sessionId === sessionIdRef.current) {
          const stillPending = useVisualAttachStore.getState().drafts;
          for (const d of attachDrafts) {
            if (!stillPending.some((x) => x.evidenceId === d.evidenceId)) {
              useVisualAttachStore.getState().addDraft(d);
            }
          }
        }
        return ok;
      } finally {
        // A superseded stream must not unlock the next send.
        if (sendGeneration === sendGenerationRef.current) sendingRef.current = false;
      }
    },
    [bridge, getMapSnapshot, userLocation, setMessages, sessionIdRef]
  );


  // /goal 03：提案卡决策（approve = owner REST 同事务执行；reject 双写
  // 服务端状态）。applied 后：地图数据增量刷新（content_revision 缓存键）
  // + undo 栈登记（反向走同一 REST CAS 路径）。
  const handleFeatureEditDecision = useCallback(
    (proposal: import('@/lib/types/feature-edit').FeatureEditProposalState, action: 'approve' | 'reject') => {
      const sid = sessionIdRef.current;
      if (!sid) return;
      if (action === 'reject') {
        setMessages((prev) =>
          setFeatureEditProposalStatus(prev, { planId: proposal.plan_id, status: 'approving' }));
        void decideFeatureEditPlan(sid, proposal.plan_id, 'reject', sessionTokenRef.current || undefined)
          .then((result) => {
            // R1 P2-9：已 applied 的 plan 拒绝 → 服务端如实回 applied；
            // 不得谎报“已拒绝，数据未改动”。
            setMessages((prev) =>
              setFeatureEditProposalStatus(prev, {
                planId: proposal.plan_id,
                status: result.status === 'applied' ? 'applied' : 'rejected',
                receipt: result.receipt,
              }));
          })
          .catch(() => {
            // R2 P2-3：网络/503 失败 ≠ 已拒绝 —— 置 error（可重试），
            // 服务端真相仍是 pending。
            setMessages((prev) =>
              setFeatureEditProposalStatus(prev, { planId: proposal.plan_id, status: 'error' }));
          });
        return;
      }
      setMessages((prev) =>
        setFeatureEditProposalStatus(prev, { planId: proposal.plan_id, status: 'approving' }));
      decideFeatureEditPlan(sid, proposal.plan_id, 'approve', sessionTokenRef.current || undefined)
        .then((result) => {
          setMessages((prev) =>
            setFeatureEditProposalStatus(prev, {
              planId: proposal.plan_id, status: 'applied', receipt: result.receipt }));
          const revision = result.receipt?.content_revision_after;
          if (typeof revision === 'number' && revision > 0) {
            refreshDatasetLayer(sid, proposal.ref_id, revision);
          }
          featureEditCommand({
            label: t('chat.editProposal.undoLabel'),
            actor: 'user',
            refId: proposal.ref_id,
            // R1 P1-3：undo/redo 成功后同款数据刷新（与 approve 一条链路）
            undo: async () => {
              const r = await undoFeatureEdit(sid, proposal.ref_id, sessionTokenRef.current || undefined);
              if (r.receipt?.content_revision_after) {
                refreshDatasetLayer(sid, proposal.ref_id, r.receipt.content_revision_after);
              }
              return r;
            },
            redo: async () => {
              const r = await redoFeatureEdit(sid, proposal.ref_id, sessionTokenRef.current || undefined);
              if (r.receipt?.content_revision_after) {
                refreshDatasetLayer(sid, proposal.ref_id, r.receipt.content_revision_after);
              }
              return r;
            },
            onError: (phase, err) => {
              // R2 P3-9：409 = 数据已被并发修改（如 Agent 又提交了一笔）；
              // 其余为网络/服务端错误。toast 收敛，操作记录仍保留命令。
              const status = (err as { status?: number })?.status;
              useToastStore.getState().addToast(
                status === 409
                  ? t('chat.editProposal.undoConflict')
                  : t('chat.editProposal.undoFailed', { phase }),
                status === 409 ? 'warning' : 'error',
              );
            },
          });
        })
        .catch((err: unknown) => {
          const status = (err as { status?: number })?.status;
          const code = (err as { body?: { detail?: { code?: string }; code?: string } })?.body?.detail?.code
            ?? (err as { body?: { code?: string } })?.body?.code;
          setMessages((prev) =>
            setFeatureEditProposalStatus(prev, {
              planId: proposal.plan_id,
              status: status === 410 ? 'expired' : status === 409 ? (code === 'stale_revision' ? 'stale' : 'conflicted') : 'error',
              error: status ? undefined : String((err as Error)?.message ?? err),
            }));
        });
    },
    [setMessages, sessionIdRef, sessionTokenRef, refreshDatasetLayer],
  );


  useEffect(() => {
    handleSendRef.current = handleSend;
  }, [handleSend]);

  return {
    messages,
    setMessages,
    aiStatus: bridge.aiStatus,
    isLoading,
    handleSend,
    handlePlanAction,
    handleClarificationSubmit,
    handleRuntimeInteractionSubmit,
    handleTurnMessage,
    handleFeatureEditDecision,
    refreshPendingClarification,
    bridge,
    agentRuntime,
  };
}
