'use client';

import { useState, useCallback, useRef, useEffect } from 'react';
import { useHudStore } from '@/lib/store/useHudStore';
import { useChatStore } from '@/lib/store/useChatStore';
import type { ChatMessage } from '@/lib/store/useChatStore';
import { apiFetch, isApiError } from '@/lib/api/transport';
import { getPendingClarification } from '@/lib/api/chat';
import { fetchVisualEvidenceThumb } from '@/lib/api/visual-context';
import { attachRestoredClarification } from '@/lib/chat/message-reducer';
import type { VisualAttachmentView } from '@/lib/chat/message-reducer';
import type { ChatSession, SessionMessageRecord } from '@/lib/types/chat';
import type { MapActionPayload } from '@/lib/types';
import {
  isAbortError,
  restoreSessionMapLayers,
  selectCameraToRestore,
  type SessionMapState,
} from '@/lib/session/map-state-restore';
import { setMapSpecOwnerToken, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { t, currentLocale } from '@/lib/i18n/t';


import { devOnly } from "@/lib/utils/logger";
import { resetViewportSeq } from "@/lib/utils/viewport-seq";
// ADR-0227 Interaction IR V1：会话切换前冲刷交互事件队列（事件入队时已
// 捕获旧会话 id/token，冲刷不会误投新会话）。
import { flushInteractionBus } from "@/lib/interaction/bus";
// ADR-0227 C7 / F359：client_seq 按 (session, tab) 分区铸造且切会话**不**重置 ——
// 服务端按 per-(session, instance) 水印判重，A→B→A 切回后若从 1 起算会被整批
// 判 stale_seq 静默丢弃。会话切换只冲刷队列，序号由 lib/interaction/outbox 维护。
import {
  flushWorkbenchDoc,
  markWorkbenchHydrated,
  notifyWorkbenchSessionChanged,
  startWorkbenchPersistence,
  workbenchPersistenceArmed,
} from '@/lib/workbench/persistence';
// V7（review MINOR-10）：静态 import —— 会话切换路径上 resetSketchStore 必须
// 同步落地，动态 import 的微任务延迟会让迟到 reset 清掉切换后的新草图。
import { resetSketchStore } from '@/lib/edit/sketch-store';
import { clearUndoHistory } from '@/lib/workbench/undo';
import {
  clearSessionAnchor,
  restorableSessionAnchor,
  writeSessionAnchor,
} from '@/lib/workbench/session-anchor';

const MAX_SESSION_OWNER_TOKENS = 128;
/** 缩略图恢复并发上限（附件多的会话不得一次打满浏览器连接池）。 */
const THUMB_RESTORE_CONCURRENCY = 4;

async function forEachLimited<T>(
  items: readonly T[],
  limit: number,
  task: (item: T) => Promise<void>,
): Promise<void> {
  let next = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) {
      const item = items[next];
      next += 1;
      await task(item);
    }
  });
  await Promise.all(workers);
}

/**
 * #392: 把会话恢复失败转成对用户可见的提示文案。优先 FastAPI detail，
 * 网络层 TypeError 给固定文案；"不静默"——失败必须在 UI 上有交代。
 */
function sessionLoadErrorNotice(err: unknown): string {
  let detail: string;
  if (isApiError(err)) {
    const body = err.body as { detail?: unknown } | null;
    detail =
      body && typeof body === 'object' && typeof body.detail === 'string' && body.detail
        ? body.detail
        : `HTTP ${err.status}`;
  } else if (err instanceof TypeError) {
    detail = t('common.networkError');
  } else if (err instanceof Error && err.message) {
    detail = err.message;
  } else {
    detail = t('common.unknownError');
  }
  return t('common.loadSessionFailed', { detail });
}

export function useWorkspaceSession(dispatchAction: (action: MapActionPayload) => void) {
  const [sessionId, setSessionId] = useState<string>();
  const sessionIdRef = useRef<string | undefined>(undefined);
  // SEC-08：匿名会话的 owner_token。服务端在新建匿名会话时签发，前端持有并在
  // 后续请求的 X-Session-Token 头里回传。认证会话 / 旧匿名会话该 ref 为 null。
  const sessionTokenRef = useRef<string | null>(null);
  // FE-P3-7: reactive mirror — page.tsx passed sessionTokenRef.current as a
  // prop, which lags one render whenever the token is (re)issued without a
  // sessionId change. Components needing the token re-render when it flips.
  const [activeToken, setActiveToken] = useState<string | null>(null);
  // Anonymous owner tokens are session capabilities, not workspace-global
  // credentials. Retain them by session so switching A → B cannot send A's
  // token with B's cartographic observation or map-action ACK.
  const sessionTokensRef = useRef<Map<string, string>>(new Map());
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const sessionLoadAbortRef = useRef<AbortController | null>(null);
  // P2：恢复附件缩略图时创建的 blob URL 从不 revoke —— 反复恢复/切会话会
  // 每次新分配并钉住 blob。按批次记录，transcript 被替换/新会话/卸载时回收。
  const attachmentThumbUrlsRef = useRef<string[]>([]);
  const revokeAttachmentThumbUrls = useCallback(() => {
    for (const url of attachmentThumbUrlsRef.current) URL.revokeObjectURL(url);
    attachmentThumbUrlsRef.current = [];
  }, []);

  // FE-07：用单字段 selector 订阅，避免订阅整个 store。
  // 这里订阅的都是 actions（Zustand 中为稳定引用），选择它们本身零开销。
  const clearLayers = useHudStore((s) => s.clearLayers);
  const clearOpsLog = useHudStore((s) => s.clearOpsLog);
  const clearCausalChain = useHudStore((s) => s.clearCausalChain);
  const clearAnnotations = useHudStore((s) => s.clearAnnotations);
  const setStoreSessions = useHudStore((s) => s.setSessions);
  const setSelectedFeature = useHudStore((s) => s.setSelectedFeature);
  const setAiStatus = useHudStore((s) => s.setAiStatus);
  const clearExplorerTasks = useHudStore((s) => s.clearExplorerTasks);
  const clearResults = useHudStore((s) => s.clearResults);
  const clearProcessLayers = useHudStore((s) => s.clearProcessLayers);
  const setCartographyTitle = useHudStore((s) => s.setCartographyTitle);
  const focusLayer = useHudStore((s) => s.focusLayer);
  // #392: History 抽屉开关信号 —— 打开时触发会话列表刷新（见下方 effect）。
  const historyOpen = useHudStore((s) => s.historyOpen);

  // Sync sessionId state to ref
  useEffect(() => {
    sessionIdRef.current = sessionId;
  }, [sessionId]);

  // Sync sessions list to store for HistoryDrawer
  useEffect(() => {
    setStoreSessions(
      sessions.map((s) => ({
        id: s.id,
        title: s.title || t('layout.topbar.unnamed'),
        // #1670：时间戳随应用语言格式化（同 #1628 的 currentLocale 模式），
        // 不硬编码 'zh-CN' —— 英文 UI 下也应是用户 locale 的日期时间。
        time: new Date(s.createdAt).toLocaleString(currentLocale(), { hour12: false }) || '',
        msgs: s.messages?.length || 0,
        tags: [],
      }))
    );
  }, [sessions, setStoreSessions]);

  // Fetch session list on mount (Fast Path: deduped + cached)
  const sessionsFetchAbortRef = useRef<AbortController | null>(null);

  const refreshSessions = useCallback(async () => {
    sessionsFetchAbortRef.current?.abort();
    const ctrl = new AbortController();
    sessionsFetchAbortRef.current = ctrl;
    try {
      const data = await apiFetch<{ sessions?: ChatSession[] }>('/api/v1/chat/sessions', {
        label: 'Session list error',
        signal: ctrl.signal,
      });
      if (ctrl.signal.aborted) return; // a newer fetch superseded this one
      if (data.sessions) setSessions(data.sessions);
    } catch (err) {
      if (err instanceof Error && err.name === 'AbortError') return;
      if (!isApiError(err)) devOnly.error('Fetch sessions failed:', err);
    }
  }, []);

  useEffect(() => {
    refreshSessions();
    // FE-P2-1: unmount abort — restore work previously kept mutating the
    // GLOBAL store (layers/results/messages) after the page was left; the
    // only abort sites were re-entry and startNewSession, never unmount.
    return () => {
      sessionsFetchAbortRef.current?.abort();
      sessionLoadAbortRef.current?.abort();
      revokeAttachmentThumbUrls();
    };
  }, [refreshSessions, revokeAttachmentThumbUrls]);

  // #392: 历史列表之前只在 mount 拉一次 —— 页面存活期内新建的会话
  // 永远不出现在 History 抽屉、顶栏一直显示"新会话"直到整页刷新。
  // History 抽屉打开（store 的 historyOpen 翻转为 true）时重新拉取。
  useEffect(() => {
    if (historyOpen) refreshSessions();
  }, [historyOpen, refreshSessions]);

  // Workbench V5（W3）：组织态持久化订阅（workspace 挂载一次；幂等）。
  useEffect(() => {
    startWorkbenchPersistence();
    // W11：页面卸载前尽力冲刷未落盘的 doc 变更（防抖窗口丢失防护）。
    const onPageHide = () => flushWorkbenchDoc();
    window.addEventListener('pagehide', onPageHide);
    return () => window.removeEventListener('pagehide', onPageHide);
  }, []);

  const selectSession = useCallback(
    async (sid: string, onRestoreMessages: (messages: ChatMessage[], notice?: string) => void) => {
      // Cancel previous session restoration requests to avoid stale layer insertions
      sessionLoadAbortRef.current?.abort();
      const ctrl = new AbortController();
      sessionLoadAbortRef.current = ctrl;
      const signal = ctrl.signal;

      // 审计 F20：切换会话必须清空跨会话残留状态，否则 session B 第一条消息
      // 会把 session A 的 selectedFeature 当作 map_state 发给 AI（产生 hallucinated
      // 推理），旧 task 卡片/annotation 也会残留在新会话 UI 上。
      clearLayers();
      clearAnnotations();
      clearOpsLog();
      clearCausalChain();
      clearProcessLayers();
      setCartographyTitle(null);
      focusLayer(null);
      setSelectedFeature(null);
      setAiStatus('idle');
      // V7（审计 §2-M）：样式钻入视图描述的是旧会话的图层行 —— 不清则
      // 切换后图层 tab 渲染 LayerStylePanel，找不到层 return null → 整页空白。
      useHudStore.getState().setEditingLayerId(null);
      // #1725：copilot 画布意图态是会话级的（工具/高亮/微 UI/staged 信封）
      // —— 不清则会话 A 的手势信封被会话 B 的下一轮 turn 捎带出去。
      useHudStore.getState().clearCopilotState();
      // V7（审计 §4-M）：工具激活态与脏标记跨会话残留（测量模式在新会话
      // 仍激活）；草图要素同理清空。
      useHudStore.getState().clearToolState();
      resetSketchStore();
      // Workspace V2：dock 归属描述的是旧会话的组件实例 —— 新会话的
      // MapSpec 没有这些 id，停靠区随之清空（避免空 dock/幽灵面板）。
      useHudStore.getState().resetDockState();
      // Workbench V5（W3/R1-m15）：**先**解除持久化武装再清 store ——
      // resetLayerGroups 触发的组织态订阅不得以旧会话身份提交空 doc
      // （顺序敏感：disarm 与清 store 之间不得插入 await）。
      notifyWorkbenchSessionChanged(sid);
      // Workbench V6：服务端协作通道随会话切换（认证矩阵/所有权由服务端强制）。
      void import('@/lib/collab/adopt').then((m) => m.startWorkbenchCollabV6(sid)).catch(() => {});
      // Workbench V4：分组树/多选引用旧会话图层 id —— 同 dock 语义，随会话清空。
      useHudStore.getState().resetLayerGroups();
      // V5/W4：undo 栈随会话清空（跨会话命令不可撤销 —— 图层 id 语义已变）。
      clearUndoHistory();
      // #548: explorer task cards are session-scoped — a session switch must not
      // leak the previous session's cards into the new session's task tab.
      clearExplorerTasks();
      // Result Workbench: results reference session-scoped ref: cursors that are
      // dead in the new session — clear the registry to avoid stale inspection.
      clearResults();
      // F4: the viewport seq tracker is per-session (server seqs are
      // session-scoped) — reset before the restore GET so the coalesce below
      // compares against a fresh counter, not the previous session's.
      resetViewportSeq();
      // ADR-0227：旧会话的事件在切换前尽力冲刷（pagehide 之外的最佳时机）。
      // F359：不再重置 client_seq —— 序号按会话分区续算，切回旧会话不得回卷。
      flushInteractionBus();
      // 审计 F38：之前 setSessionId(sid) 在 fetch 完成后才调，期间 sessionIdRef
      // 仍是旧值 -> 若用户在窗口内点 send，消息会发到旧 session。改为同步先 set。
      // The file panel reads links from the transcript. Retire it together
      // with the old session's credentials while the new history is in flight.
      if (sessionIdRef.current !== sid) useChatStore.getState().clearMessages();
      setSessionId(sid);
      sessionIdRef.current = sid;
      // #736: reset the MapSpec cursor SYNCHRONOUSLY on switch — previously
      // the only reset lived inside the map-state GET success branch, so a
      // thrown GET left session A's committed layers composing on the map
      // under session B's identity (and B's mutations carried A's revision).
      setMapSpecSessionCursor(sid, 0, sessionTokensRef.current.get(sid) ?? null);
      // SEC-08：切回某个会话时，前端通常仍持有该会话的 token（同一浏览器会话内）。
      // 旧会话 / 认证会话 token 为 null，头不发送，后端按 grandfather/认证放行。
      const token = sessionTokensRef.current.get(sid) ?? null;
      sessionTokenRef.current = token;
      setActiveToken(token);
      // #392: 消息恢复是否已成功写入。仅当"消息 GET 本身"失败时才用
      // 错误提示重置 transcript —— 若消息已恢复、只是后续 map-state /
      // 图层恢复失败，不能把刚恢复的 transcript 再清掉。
      let messagesRestored = false;
      try {
        // F-09：会话恢复必须校验 HTTP 状态。旧实现 res.json() 不检查 res.ok，
        // 404/500 的错误体被当作成功消费（JSON detail → 静默无消息；HTML 错误
        // 页 → SyntaxError 被外层 catch 吞掉）。改用统一 transport：非 2xx 抛
        // 类型化 ApiError（携带 FastAPI detail），并短路后续的 map-state / 图层
        // / 分析资产恢复——失败会话的状态不会写入 UI。
        const data = await apiFetch<{ messages?: SessionMessageRecord[]; title?: string }>(
          `/api/v1/chat/sessions/${encodeURIComponent(sid)}`,
          { signal, ownerToken: token }
        );
        if (signal.aborted) return;

        // #392: 无条件恢复 —— 之前只在 messages 非空时调 onRestoreMessages，
        // 空会话 / GET 失败时上一会话的完整聊天留在屏幕上而 sessionIdRef 已
        // 指向新会话，下一条消息会在新会话身份下延续旧 transcript。
        const restored = (data.messages ?? []).map((m: SessionMessageRecord): ChatMessage => ({
          id: m.id ?? '',
          // 防御窄化：服务端查询层已过滤只回 user/assistant
          // （app/api/routes/chat.py visible = role.in_(("user","assistant"))），
          // 域外/缺失值按 user 侧渲染（旧的 any 直通行为无从保证，此处
          // 显式收敛为确定行为）。
          role: m.role === 'assistant' ? 'assistant' : 'user',
          content: m.content ?? '',
          timestamp: m.timestamp != null ? new Date(m.timestamp) : new Date(),
          // G36（ADR-0291）：附件元数据恢复（V20 —— 刷新后仍有来源/版本/
          // 缩略图，不只剩文件名）。缩略图按需受权拉取（fail-open：拉取
          // 失败仅无图，不阻断消息恢复）。
          ...(Array.isArray(m.attachments) && m.attachments.length
            ? { attachments: m.attachments.map((a): VisualAttachmentView => ({
                evidence_id: String(a.evidence_id ?? ''),
                source_type: String(a.source_type ?? 'reference_upload'),
                label: typeof a.label === 'string' ? a.label : undefined,
                mapspec_revision: a.mapspec_revision ?? null,
                viewport_hash: typeof a.viewport_hash === 'string' ? a.viewport_hash : undefined,
                // P2#9：恢复持久化的真实送模状态（无回执 = 未裁决，不冒充 sent）。
                status: a.status === 'sent' || a.status === 'refused'
                  ? a.status
                  : undefined,
                reason: typeof a.reason === 'string' ? a.reason : undefined,
              })) }
            : {}),
          // G43（ADR-0295）：恢复持久化的本轮上下文回执摘要（有界；
          // 缺席 = 无回执 —— legacy/早期 turn 显示 coverage limited）。
          ...(m.context_receipt && typeof m.context_receipt === 'object'
            && typeof (m.context_receipt as Record<string, unknown>).turn_id === 'string'
            ? { turnContextReceipt: m.context_receipt as import('@/lib/api/turnContext').TurnContextReceiptSummary }
            : {}),
        }));
        // G36：受权缩略图异步补挂（恢复后的 objectURL 注入对应消息）。
        // 并发上限 THUMB_RESTORE_CONCURRENCY：附件多的会话不得一次并发发出 N 个请求。
        const attachMessages = restored.filter(
          (m) => Array.isArray(m.attachments) && m.attachments.length > 0,
        );
        const thumbTasks: Array<{ messageId: string; evidenceId: string }> = [];
        for (const m of attachMessages) {
          for (const a of m.attachments ?? []) {
            if (a.evidence_id) thumbTasks.push({ messageId: m.id, evidenceId: a.evidence_id });
          }
        }
        void forEachLimited(thumbTasks, THUMB_RESTORE_CONCURRENCY, async ({ messageId, evidenceId }) => {
          try {
            const blob = await fetchVisualEvidenceThumb(sid, evidenceId, token);
            if (signal.aborted) return;
            const url = URL.createObjectURL(blob);
            attachmentThumbUrlsRef.current.push(url);
            useChatStore.getState().setMessages((prev) => prev.map((msg) => {
              if (msg.id !== messageId || msg.role !== 'user') return msg;
              const atts = msg.attachments;
              if (!Array.isArray(atts)) return msg;
              return {
                ...msg,
                attachments: atts.map((x: import('@/lib/chat/message-reducer').VisualAttachmentView) =>
                  x.evidence_id === evidenceId ? { ...x, thumbUrl: url } : x),
              };
            }));
          } catch {
            /* 缩略图缺席 = 无图不阻断 */
          }
        });
        if (restored.length > 0) {
          restored.push({
            id: `session-switch-${Date.now()}`,
            role: 'assistant' as const,
            content: t('chat.sessionRestored', {
              title: data.title || t('layout.topbar.unnamed'),
              count: data.messages?.length ?? 0,
            }),
            timestamp: new Date(),
          });
        }
        // transcript 即将被替换：上一批附件缩略图 blob URL 不再被引用，回收。
        revokeAttachmentThumbUrls();
        onRestoreMessages(restored);
        messagesRestored = true;
        // W11：恢复成功 → 写会话锚（刷新自动恢复指针；仅指针不存内容）。
        writeSessionAnchor(sid);

        // 方向 3（ADR-0222）：历史 transcript 只有纯文本——若该会话仍有
        // pending blocking 澄清，重挂可交互卡片（envelope 从服务端
        // RequirementDocument 派生，卡片不落历史）。fail-open。
        try {
          const pendingClarification = await getPendingClarification(sid, token);
          if (pendingClarification && !signal.aborted) {
            useChatStore.getState().setMessages((prev) =>
              attachRestoredClarification(prev as never, {
                envelope: pendingClarification,
                now: Date.now(),
              }) as never,
            );
          }
        } catch {
          /* 恢复失败不阻断 transcript/map-state 恢复 */
        }

        // setSessionId 已在函数开头同步调用（审计 F38），这里不再重复

        const stateData = await apiFetch<{ map_state?: SessionMapState }>(
          `/api/v1/chat/sessions/${encodeURIComponent(sid)}/map-state`,
          { signal, ownerToken: token, label: 'Map state error' }
        );
        if (signal.aborted) return;
        const state = stateData?.map_state;
        if (state) {
          const store = useHudStore.getState();
          const framed = selectCameraToRestore(state);
          if (framed) {
            dispatchAction({
              command: 'fly_to',
              params: framed,
            });
          }
          if (state.base_layer) store.setBaseLayer(state.base_layer);
          setMapSpecSessionCursor(
            sid,
            Number(state._cartographic_mutation_revision) || 0,
            token ?? null,
          );
          // #552: 图层还原逻辑抽到 lib/session/map-state-restore（观察态优先 +
          // ref 数据回填），会话切换与 /story 分享页共用同一份实现。
          await restoreSessionMapLayers(state, { sessionId: sid, token, signal });
        } else {
          // 无 map_state（空会话）：武装空基线 —— 用户编辑从此开始持久化。
          markWorkbenchHydrated();
        }

        // 审计 F39：切换会话后必须刷新分析资产列表，否则 session A 的资产
        // 残留在 session B 的 AnalysisTab 里。store 内部的 fetchAnalysisAssets
        // 走统一 listUploads（Fast Path + 集中错误/超时处理）。
        try {
          if (signal.aborted) return;
          await useHudStore.getState().fetchAnalysisAssets(sid);
        } catch (e) {
          if (!isApiError(e)) devOnly.warn('[fetchAnalysisAssets] failed on session switch:', e);
        }
      } catch (err) {
        // Log the failure (typed or not) so debugging surface is uniform;
        // AbortError stays silent because it's the expected outcome of
        // session-switch cancellation.
        if (isAbortError(err)) return;
        devOnly.error('Load session failed:', err);
        // W3/R1-m8：恢复失败也武装空基线 —— 该会话此后的组织态编辑仍可
        // 持久化（不因一次恢复失败永久断供）。
        markWorkbenchHydrated();
        // #392: 消息 GET 失败 -> 无条件重置 transcript（否则上一会话的
        // 聊天残留屏幕、下一条消息延续旧 transcript），并附错误提示，
        // 不再静默吞掉失败。
        if (!messagesRestored) {
          revokeAttachmentThumbUrls();
          onRestoreMessages([], sessionLoadErrorNotice(err));
        } else {
          // #736: messages already swapped but map-state restore failed —
          // surface it; a silent ghost map is indistinguishable from success.
          const { useToastStore } = await import('@/components/ui/toast');
          useToastStore.getState().addToast(
            t('common.mapStateRestoreFailed', {
              detail: err instanceof Error ? err.message : t('common.networkError'),
            }),
            'error',
          );
        }
      }
    },
    [clearLayers, clearAnnotations, clearOpsLog, clearCausalChain, clearProcessLayers, setCartographyTitle, focusLayer, clearExplorerTasks, clearResults, setSelectedFeature, setAiStatus, dispatchAction, revokeAttachmentThumbUrls]
  );

  const startNewSession = useCallback(
    (onClearMessages: () => void) => {
      // F-1: abort any in-flight session restore. selectSession aborts its own
      // controller on re-entry, but startNewSession did not — so a slow restore
      // for session A could resolve AFTER the user started a new session and
      // mutate the fresh session (onRestoreMessages / addLayer / fetchAnalysisAssets).
      sessionLoadAbortRef.current?.abort();
      sessionLoadAbortRef.current = null;
      setSessionId(undefined);
      setMapSpecSessionCursor(undefined, 0, null);
      // FE-P3-1: selectSession syncs the ref synchronously (F38); this path
      // relied on the post-render effect — a programmatic send in the same
      // tick (plan approve/reject defers handleSend by one macrotask) read
      // the OLD session id and posted the message + map snapshot there.
      sessionIdRef.current = undefined;
      // SEC-08：新会话清掉旧 token；新匿名会话创建后由 SSE 响应重新填充。
      sessionTokenRef.current = null;
      setActiveToken(null);
      // 审计 F20：同 selectSession，新会话必须重置跨会话状态。
      clearLayers();
      clearAnnotations();
      clearOpsLog();
      clearCausalChain();
      clearProcessLayers();
      setCartographyTitle(null);
      focusLayer(null);
      setSelectedFeature(null);
      setAiStatus('idle');
      // V7（审计 §2-M）：同 selectSession —— 样式钻入视图随会话清空。
      useHudStore.getState().setEditingLayerId(null);
      // #1725：同 selectSession —— copilot 画布意图态随会话清空。
      useHudStore.getState().clearCopilotState();
      // V7：同 selectSession —— 工具/脏标记/草图随会话清空。
      useHudStore.getState().clearToolState();
      resetSketchStore();
      // Workspace V2：dock 归属描述的是旧会话的组件实例 —— 新会话的
      // MapSpec 没有这些 id，停靠区随之清空（避免空 dock/幽灵面板）。
      useHudStore.getState().resetDockState();
      // Workbench V4：分组树/多选引用旧会话图层 id —— 同 dock 语义，随会话清空。
      useHudStore.getState().resetLayerGroups();
      // Workbench V5（W3）：新会话（尚无 sid）——解除组织态持久化武装。
      notifyWorkbenchSessionChanged(null);
      // Workbench V6：新会话（无 sid）——停服务端协作通道。
      void import('@/lib/collab/adopt').then((m) => m.stopWorkbenchCollabV6()).catch(() => {});
      // V5/W4：undo 栈随会话清空。
      clearUndoHistory();
      // W11：新会话语义 → 清刷新恢复锚。
      clearSessionAnchor();
      // #548: new session = fresh explorer task tab (same session-scope rule as
      // selectSession, this path had no clear at all before).
      clearExplorerTasks();
      // F-4: the result registry references session-scoped ``ref:`` cursors that
      // are dead in the new session — clear it (selectSession does; this path
      // did not), so a stale Result Workbench does not persist into the new
      // session. Also resets pendingArgs (F-3 leak surface).
      clearResults();
      // F4: per-session viewport seq tracker — fresh session, fresh counter.
      resetViewportSeq();
      // ADR-0227：同上 —— 切换路径的事件冲刷（F359：seq 按会话续算，不重置）。
      flushInteractionBus();
      // FE-15：移除死代码 localStorage.removeItem('webgis_session_id')
      // (session ID 从未写入 localStorage，此 removeItem 是 no-op)
      revokeAttachmentThumbUrls();
      onClearMessages();
    },
    [clearLayers, clearAnnotations, clearOpsLog, clearCausalChain, clearProcessLayers, setCartographyTitle, focusLayer, setSelectedFeature, setAiStatus, clearExplorerTasks, clearResults, revokeAttachmentThumbUrls]
  );

  const rememberSessionToken = useCallback((sid: string, token: string) => {
    if (!sid || !token) return;
    // Workbench V5（W3）：新会话（首发消息后 SSE 签发 sid/token）没有
    // selectSession 恢复路径 —— 以空基线武装组织态持久化（已在恢复流程中
    // 武装时为 no-op，不打断正确基线）。
    if (!workbenchPersistenceArmed()) {
      notifyWorkbenchSessionChanged(sid);
      markWorkbenchHydrated();
    }

    // W11：新会话建立 → 写刷新恢复锚（认证会话可自动恢复）。
    writeSessionAnchor(sid);
    // Cap capability retention: long-lived tabs may visit many anonymous
    // sessions, but ACK routing only needs a bounded recent working set.
    if (!sessionTokensRef.current.has(sid)) {
      while (sessionTokensRef.current.size >= MAX_SESSION_OWNER_TOKENS) {
        const oldest = sessionTokensRef.current.keys().next().value;
        if (!oldest) break;
        sessionTokensRef.current.delete(oldest);
      }
    }
    sessionTokensRef.current.set(sid, token);
    if (!sessionIdRef.current || sessionIdRef.current === sid) {
      sessionTokenRef.current = token;
      setActiveToken(token);
    }
    // F-03: the MapSpec cursor is what user mutations / visibility / chart &
    // table artifacts / review / collab read for X-Session-Token. It was bound
    // (with a null token) before the owner_token arrived — propagate it.
    setMapSpecOwnerToken(sid, token);
    // Workbench V6：新会话拿到 sid → 启动服务端协作通道（在 cursor 拿到
    // owner_token 之后，F-07：否则无凭据连接直接 offline）。
    void import('@/lib/collab/adopt').then((m) => m.startWorkbenchCollabV6(sid)).catch(() => {});
  }, []);

  const getSessionTokenFor = useCallback((sid: string): string | null => {
    return sessionTokensRef.current.get(sid) ?? (
      sessionIdRef.current === sid ? sessionTokenRef.current : null
    );
  }, []);

  /**
   * W11：刷新自动恢复 —— mount 时若锚指向可恢复的认证会话且当前无会话，
   * 走既有 selectSession 管线（消息 + map-state + 图层 + workbench doc
   * 全量恢复；ghost 防御复用 restore 的 allowedIds/pendingRemoved 机制）。
   */
  const autoRestoreFromAnchor = useCallback(
    (onRestoreMessages: (messages: ChatMessage[], notice?: string) => void) => {
      if (sessionIdRef.current) return;
      const anchor = restorableSessionAnchor();
      if (!anchor) return;
      void selectSession(anchor.sessionId, onRestoreMessages);
    },
    [selectSession],
  );

  return {
    sessionId,
    setSessionId,
    sessionIdRef,
    // SEC-08：暴露 token ref + 设置器。useSSEStream 在收到新会话的 owner_token
    // 时写入；其它调用方只读（getSessionToken）。
    sessionTokenRef,
    /** FE-P3-7: render-fresh mirror of the active session's owner token. */
    activeSessionToken: activeToken,
    rememberSessionToken,
    getSessionTokenFor,
    getSessionToken: () => sessionTokenRef.current,
    sessions,
    setSessions,
    refreshSessions,
    selectSession,
    startNewSession,
    autoRestoreFromAnchor,
  };
}
