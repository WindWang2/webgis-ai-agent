import { t as tNow } from '@/lib/i18n/t';
import { noteLayerPresentationRevision } from '@/lib/collab/presentation-revision';
import { ApiError, apiFetch } from '@/lib/api/transport';
import { useHudStore } from '@/lib/store/useHudStore';
import { presentationFromMapSpec, syncSpecLayersToStore, type RestoredMapSpec } from '@/lib/session/map-state-restore';
import {
  clearPendingPresentation,
  clearPendingRemoved,
  commitMapSpecDocument,
  getCommittedMapSpec,
  getMapSpecSessionCursor,
  getPendingPresentation,
  getPendingMutationMeta,
  markPendingRemoved,
  mergePendingPresentation,
  setMapSpecRevision,
} from '@/lib/mapspec/session-cursor';
import { useToastStore } from '@/components/ui/toast';
import { currentTurn, tagUserDisplayed, untagUserPinned } from '@/lib/chat/turn-focus';
import { journalOnly, presentationCommand, reorderCommand } from '@/lib/workbench/undo';
import { devOnly } from '@/lib/utils/logger';
// ADR-0227 Interaction IR V1：用户 mutation 意图 + 结局入事件总线（事件在
// mutation 落定后发射，client_mutation_id 与服务端 c:<id> 交叉校验）。
import { emitMutationLinked } from '@/lib/interaction/bus';

export interface LayerPresentationPatch {
  layerId: string;
  visible?: boolean;
  opacity?: number;
}

interface MutationResponse {
  success?: boolean;
  status?: string;
  mutation_revision?: number;
  mapspec?: RestoredMapSpec;
  correction_hint?: string;
}

function supersededFromError(err: unknown): MutationResponse | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const body = err.body as { detail?: MutationResponse } | MutationResponse | null;
  if (!body || typeof body !== 'object') return null;
  if ('detail' in body && body.detail && typeof body.detail === 'object') {
    return body.detail;
  }
  if ('status' in body && (body as MutationResponse).status === 'superseded') {
    return body as MutationResponse;
  }
  return null;
}

function applyCommittedPresentationToHud(mapspec: RestoredMapSpec | null | undefined): void {
  for (const layer of useHudStore.getState().layers) {
    // 逐层自读（不再线性 find store）：每次 mutation 响应的回灌是 O(n)。
    const specLayerId = String(layer._mapspecLayerId || layer.id);
    // 在途乐观态保护（ST-P1-2 放大器）：响应 mapspec 的 presentation 是
    // 服务端该时刻的真相，但其它层可能还有未落定的本地 pending——
    // 全层无差别回灌会把在途乐观 toggle/opacity 改回旧值。仍有 pending
    // 的层跳过（compose 会以 pending 表达其期望），由它们自己
    // 的提交响应或 superseded 收敛。
    if (getPendingPresentation()[specLayerId] != null) continue;
    const pres = presentationFromMapSpec(mapspec ?? undefined, specLayerId);
    if (pres.visible !== undefined || pres.opacity !== undefined) {
      // #739: skip no-op updates — rewriting every layer per response (even
      // when values are equal) churned the layers identity and re-triggered
      // the focus-layer effect (self-sustaining camera refits + set_view
      // POSTs while updates land).
      if (
        (pres.visible === undefined || pres.visible === layer.visible) &&
        (pres.opacity === undefined || pres.opacity === layer.opacity)
      ) {
        continue;
      }
      // B3（workbench-v4）：这是服务端回灌，不是本地编辑 —— 保留认证标签，
      // 否则该行永久失去 generation 认证（假「待同步」来源之二）。
      useHudStore.getState().updateLayer(layer.id, pres, { source: 'server' });
    }
  }
}

function applyCommittedMapSpec(
  mapspec: RestoredMapSpec | undefined,
  revision?: number,
): boolean {
  if (!commitMapSpecDocument(mapspec, revision)) {
    // V7（审计 §1-M）：权威文档缺席/畸形/旧代次 —— 地图只能继续以当前
    // committed 真相渲染。此前直接 return false，HUD 行停在乐观新值而
    // compose 回落旧 committed 值（「面板已切换、地图没变」分叉面）。
    // 现按 committed presentation 强制回灌 HUD（pending 层跳过 —— compose
    // 以 pending 表达其期望，两处一致）；下一个权威文档（SSE 镜像/下一笔
    // 响应）到达时自然收敛到新真相。
    // 显式投影 cast：getCommittedMapSpec() 返回完整 MapSpec，此处只消费
    // restore 投影键；commitMapSpecDocument 内部有运行时校验兜底。
    applyCommittedPresentationToHud((getCommittedMapSpec() ?? undefined) as RestoredMapSpec | undefined);
    return false;
  }

  if (!mapspec) return true;
  applyCommittedPresentationToHud(mapspec);
  return true;
}

function mapspecLayerId(layerId: string): string {
  const layer = useHudStore.getState().layers.find((item) => item.id === layerId);
  return String(layer?._mapspecLayerId || layerId);
}

/**
 * C-1（review-fix-rereview-20261108）：REST 通道带外突变权威 MapSpec 后的
 * 会话内刷新（当前调用方：map-product-versions 的 style-only 版本恢复）。
 *
 * 恢复走 REST 不经聊天 turn——RestoreStyleIntent 未注册 collab_event，
 * SSE/协作总线只落 op journal，前端不会有任何事件。此前恢复成功后地图与
 * 图层面板停留在恢复前样式，用户下一次 presentation 提交还携带过期
 * revision，必然 409 superseded 被回滚一次。
 *
 * 纪律与既有路径一致（use-sse-stream 的 mapspec 落地序）：
 * 1. 先以 mutation 响应的 revision 推进游标（setMapSpecRevision 单调）——
 *    即使下面的 map-state 拉取失败，下一次用户 mutation 也不会 spurious 409；
 * 2. 新鲜读 map-state → setMapSpecRevision → commitMapSpecDocument +
 *    applyCommittedPresentationToHud（复用 applyCommittedMapSpec：pending 层
 *    跳过语义保留）→ syncSpecLayersToStore（spec 镜像行补增/修剪）。
 * 会话切换守卫：await 之后游标 session 复核，旧会话的刷新不得写入新会话
 * 状态。刷新失败诚实保态（devOnly.warn），不伪造成功、不抛出。
 */
export async function refreshMapSpecAfterExternalMutation(
  sessionId: string,
  revision?: number,
): Promise<void> {
  if (!sessionId) return;
  if (getMapSpecSessionCursor().sessionId !== sessionId) return;
  if (typeof revision === 'number' && Number.isFinite(revision)) {
    setMapSpecRevision(revision);
  }
  const { ownerToken } = getMapSpecSessionCursor();
  let stateData: {
    map_state?: { mapspec?: RestoredMapSpec; _cartographic_mutation_revision?: unknown };
  };
  try {
    stateData = await apiFetch(
      `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-state`,
      { ownerToken, label: 'Map state refresh after external mutation' },
    );
  } catch (err) {
    devOnly.warn('[user-mutation] map-state refresh after external mutation failed:', err);
    return;
  }
  if (getMapSpecSessionCursor().sessionId !== sessionId) return;
  const state = stateData?.map_state;
  const mapspec = state?.mapspec;
  if (!mapspec || typeof mapspec !== 'object') return;
  // R2-N2：restore 响应与 fetch 之间可能又有 mutation 落地 —— 游标取两者
  // 较高值，否则下一笔用户 mutation 一次 spurious 409。
  const stateRevision = state?._cartographic_mutation_revision;
  // Number(null/''/[]) 会静默变成 0 成为候选，把本次 fetch 的 spec 当旧代次
  // 拒收并跳过 sync —— 只接受真实数值（或非空数字字符串）。
  const parsedStateRevision =
    typeof stateRevision === 'number'
      ? stateRevision
      : typeof stateRevision === 'string' && stateRevision.trim() !== ''
        ? Number(stateRevision)
        : undefined;
  const candidates = [revision, parsedStateRevision]
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const nextRevision = candidates.length ? Math.max(...candidates) : undefined;
  if (nextRevision !== undefined) setMapSpecRevision(nextRevision);
  const accepted = applyCommittedMapSpec(mapspec, nextRevision);
  // R2-N1：fetch 到的 map-state 已被游标超越（commit 因旧代次拒绝）时，
  // 不得以其层集镜像/修剪 HUD —— stale spec 会剪掉新 mutation 刚添加的
  // 镜像行 / 复活已删层（面板漂移直到下一 spec 事件自愈）。
  if (accepted) {
    // live 刷新路径同样按当轮提交标记（与 use-sse-stream 的 SSE 路径同纪律）——
    // 否则经此路径落图的镜像行/绑定行永远"第 0 轮"，同轮停驻瀑布全灭
    // （final20 open01_polish 单层场景同态死锁）。
    syncSpecLayersToStore(mapspec as never, sessionId, { committedTurn: currentTurn() });
  }
}

// 用户 mutation 串行链（ST-P1-2）：所有前端发起的 MapSpec CAS 写（用户
// presentation/视图/删除/排序 + agent 可见性 durability + 组件 patch）走
// 同一条 promise 链逐笔执行——每笔在轮到自己时才读游标 revision，拿到前
// 一笔推进后的值。此前用户路径 fire-and-forget：两个并发 toggle 携带同一
// expected_revision，后到者必然 409 被回滚（“按钮看起来坏了”）。
let userMutationChain: Promise<unknown> = Promise.resolve();

/* ── 方向 8（ADR-0257 / U4）：mutation 身份 + 队列观测 ────────────────────
 *
 * - newMutationId：每笔乐观 mutation 的客户端幂等键（服务端以 c:<id> 做
 *   锁内去重 —— 弱网重试返回已提交世代而非二次执行）。
 * - 队列观测：串行链深度/峰值/端到端时延（有界 32 样本环）。诊断面，
 *   不写持久状态，绝不影响提交语义。
 */

export function newMutationId(): string {
  const c = typeof crypto !== 'undefined' ? crypto : undefined;
  if (c && typeof c.randomUUID === 'function') return c.randomUUID();
  // 退化：非安全上下文（http）无 crypto.randomUUID —— 拼装 v4 形随机串。
  const bytes = new Uint8Array(16);
  if (c && typeof c.getRandomValues === 'function') {
    c.getRandomValues(bytes);
  } else {
    for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export interface MutationQueueSample {
  /** 入队 → 落定（提交或回滚）的端到端毫秒数。 */
  settleMs: number;
  /** 落定时刻的串行链深度（含本笔）。 */
  depth: number;
}

const QUEUE_SAMPLE_LIMIT = 32;
let queueSamples: MutationQueueSample[] = [];
let queueDepth = 0;
let queueDepthPeak = 0;

export function getMutationQueueStats(): {
  depth: number;
  depthPeak: number;
  samples: MutationQueueSample[];
} {
  return { depth: queueDepth, depthPeak: queueDepthPeak, samples: queueSamples };
}

export function enqueueUserMutation<T>(operation: () => Promise<T>): Promise<T> {
  const enqueuedAt = Date.now();
  queueDepth += 1;
  queueDepthPeak = Math.max(queueDepthPeak, queueDepth);
  const run = userMutationChain.then(operation, operation);
  // 链自身绝不因单笔失败断裂（失败语义由各操作自己的 catch 决定）；
  // 落定后回收深度并记样本（观测面，回滚同样记录）。
  userMutationChain = run.catch(() => undefined).then(() => {
    queueDepth = Math.max(0, queueDepth - 1);
    queueSamples = [
      ...queueSamples.slice(-(QUEUE_SAMPLE_LIMIT - 1)),
      { settleMs: Date.now() - enqueuedAt, depth: queueDepth + 1 },
    ];
  });
  return run;
}

export async function commitLayerPresentation(patch: LayerPresentationPatch): Promise<void> {
  if (patch.visible === undefined && patch.opacity === undefined) return;
  // V7（review MAJOR-1）：无 `_mapspecLayerId` 的 HUD-only 行（草图层、SSE
  // 预挂载行）对服务端是未知 layer —— patch_layer_presentation 会 400
  // "Layer not found"（lifecycle_engine 对未知 id 拒绝）。本地乐观态即最终
  // 态，跳过服务端提交；行随后被 spec 绑定（syncSpecLayersToStore 回填）时
  // 会经 server 回灌对齐。
  const row = useHudStore.getState().layers.find((item) => item.id === patch.layerId);
  if (row && !row._mapspecLayerId) return;
  const specLayerId = mapspecLayerId(patch.layerId);
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  // 方向 8：客户端幂等键 —— 弱网重试（同 id 重发）由服务端返回已提交世代。
  const mutationId = newMutationId();
  // 本笔实际发出的 CAS revision（轮到本笔时的游标值）——落定后游标已被
  // setMapSpecRevision 推进，不能在此后重读游标（否则 expected 恒等于 mutationRevision）。
  let attemptedRevision: number | undefined;
  const interactionRevision = () => attemptedRevision ?? getMapSpecSessionCursor().revision;
  const emitPresentationEvent = (
    field: 'visible' | 'opacity',
    outcome: 'committed' | 'superseded' | 'failed',
    revision?: number,
  ): void => {
    // Review P1-5：失败/superseded 的 emit 也必须过会话复核 —— 旧会话的
    // 落定尝试不得作为事件进入新会话 ledger。
    if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
    try {
      emitMutationLinked(
        field === 'visible' ? 'layer_visibility_changed' : 'layer_opacity_changed',
        { layer_id: specLayerId, ...(field === 'visible' ? { visible: patch.visible } : { opacity: patch.opacity }) },
        {
          clientMutationId: mutationId,
          expectedRevision: interactionRevision(),
          outcome,
          ...(revision !== undefined ? { mutationRevision: revision } : {}),
        },
      );
    } catch { /* 观察层绝不影响 mutation 主链路 */ }
  };
  // 乐观 pending 立即落（不等排队）——compose 在链等待期间即表达本地期望。
  mergePendingPresentation(specLayerId, { visible: patch.visible, opacity: patch.opacity }, mutationId);
  if (specLayerId !== patch.layerId) {
    mergePendingPresentation(patch.layerId, { visible: patch.visible, opacity: patch.opacity }, mutationId);
  }
  // 串行链内执行：revision 在轮到本笔时才读（ST-P1-2）。
  await enqueueUserMutation(async () => {
    const { sessionId, revision, ownerToken } = getMapSpecSessionCursor();
    attemptedRevision = revision;
    if (!sessionId) {
      // 无绑定会话：乐观 pending 已在上方合并 —— 直接 return 会让这笔操作
      // 永不清理 pending、不发 failed、调用方也无从回滚（地图停在未持久化
      // 的乐观态）。清理本笔 pending 后抛出，调用方按失败语义回滚 HUD。
      if (patch.visible !== undefined) emitPresentationEvent('visible', 'failed');
      if (patch.opacity !== undefined) emitPresentationEvent('opacity', 'failed');
      clearPendingPresentation(specLayerId, mutationId);
      clearPendingPresentation(patch.layerId, mutationId);
      throw new Error('当前没有已绑定会话，改动未保存');
    }
    if (sessionId !== enqueuedSessionId) return; // 会话已切换：作废排队操作

    try {
      const data = await apiFetch<MutationResponse>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
        {
          method: 'POST',
          body: {
            intent: 'patch_layer_presentation',
            expected_revision: revision,
            layer_id: specLayerId,
            visible: patch.visible,
            opacity: patch.opacity,
            client_mutation_id: mutationId,
          },
          ownerToken,
          timeoutMs: 60_000,
          label: 'MapSpec presentation mutation',
        },
      );
      // Review R1（state/concurrency MAJOR-1）：await 之后的会话复核 ——
      // 60s 超时窗内切会话时，旧响应不得把旧会话的 spec/revision/回灌
      // 写进新会话游标（stale 守卫只拒低 revision，同/高 revision 会穿透）。
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof data.mutation_revision === 'number') {
        setMapSpecRevision(data.mutation_revision);
        noteLayerPresentationRevision(specLayerId, data.mutation_revision);
        if (patch.layerId !== specLayerId) {
          noteLayerPresentationRevision(patch.layerId, data.mutation_revision);
        }
      }
      // ADR-0227：mutation 落定 → 交互事件（committed 带权威 revision）。
      if (patch.visible !== undefined) emitPresentationEvent('visible', 'committed', data.mutation_revision);
      if (patch.opacity !== undefined) emitPresentationEvent('opacity', 'committed', data.mutation_revision);
      // 先清本次收敛目标自己的 pending，再回灌 —— 响应文档对目标层有
      // 裁决权（含并发 doc 带来的其它 presentation 字段）；applyCommittedMapSpec
      // 跳过其它仍有 pending 的层（它们的旧真相不得覆盖在途乐观态）。
      // 文档提交失败（缺席/畸形）时 applyCommittedMapSpec 内部会把 HUD
      // 强制对齐 committed presentation，杜绝「面板新值/地图旧值」分叉。
      clearPendingPresentation(specLayerId, mutationId);
      clearPendingPresentation(patch.layerId, mutationId);
      applyCommittedMapSpec(data.mapspec, data.mutation_revision);
    } catch (err) {
      const superseded = supersededFromError(err);
      if (!superseded) {
        // 非 superseded 失败：服务端未接受本笔 mutation —— compose 回落
        // committed 真相（清 pending），调用方回滚 HUD 行，两处一致。
        if (patch.visible !== undefined) emitPresentationEvent('visible', 'failed');
        if (patch.opacity !== undefined) emitPresentationEvent('opacity', 'failed');
        clearPendingPresentation(specLayerId, mutationId);
        clearPendingPresentation(patch.layerId, mutationId);
        throw err;
      }
      if (patch.visible !== undefined) emitPresentationEvent('visible', 'superseded', superseded.mutation_revision);
      if (patch.opacity !== undefined) emitPresentationEvent('opacity', 'superseded', superseded.mutation_revision);
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof superseded.mutation_revision === 'number') {
        setMapSpecRevision(superseded.mutation_revision);
        noteLayerPresentationRevision(specLayerId, superseded.mutation_revision);
        if (patch.layerId !== specLayerId) {
          noteLayerPresentationRevision(patch.layerId, superseded.mutation_revision);
        }
      }
      // superseded：服务端真相对目标层有裁决权（#692 回滚语义）——
      // 目标 pending 先清再回灌（与成功路径同序）；文档缺席时 apply 内部
      // 把 HUD 对齐 committed，调用方随后回滚 HUD，两处一致。
      clearPendingPresentation(specLayerId, mutationId);
      clearPendingPresentation(patch.layerId, mutationId);
      if (superseded.mapspec) {
        applyCommittedMapSpec(superseded.mapspec, superseded.mutation_revision);
      }
      // #692 真实性：409 superseded 此前静默回滚用户操作（面板/地图突然变回
      // 服务端真相零解释）——用已解析的 correction_hint 出提示（缺省兜底文案）
      try {
        useToastStore.getState().addToast(
          superseded.correction_hint || '本操作已被更新的地图状态取代，已恢复为最新状态',
          'warning',
        );
      } catch { /* toast 不可用不得影响状态收敛 */ }
      if (!superseded.mapspec) throw err;
    }
  });
}

/**
 * #1077（v2 Phase 5）：spec 承载层的持久样式提交。
 *
 * 样式面板此前对 specBacked 层完全禁用样式控件（诚实但不可用）；命令路径
 * 返回 durable:false（运行时 paint，recompile 即回滚）。本通道把样式
 * patch 经 patch_layer_style 意图写入权威 MapSpec（CAS + 串行链，与
 * presentation 提交同款纪律），成功后 applyCommittedMapSpec 让 reconcile
 * 以 spec 为源应用 —— 不再有「UI 已改色但随后回滚」。
 * HUD-only 层仍走本地 style（runtime patch），不进本通道。
 */
export async function commitLayerStyleAndCommit(
  layerId: string,
  paint: Record<string, unknown>,
): Promise<void> {
  const specLayerId = mapspecLayerId(layerId);
  if (!specLayerId || Object.keys(paint).length === 0) return;
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  const mutationId = newMutationId();
  const attributeNames = Object.keys(paint).sort().slice(0, 8);
  // 同 presentation：落定后游标已推进，expectedRevision 必须是本笔发出的 CAS 值。
  let attemptedRevision: number | undefined;
  const emitStyleEvent = (
    outcome: 'committed' | 'superseded' | 'failed',
    revision?: number,
  ): void => {
    // Review P1-5：同 presentation —— 全部结局的 emit 过会话复核。
    if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
    try {
      emitMutationLinked(
        'layer_style_changed',
        { layer_id: specLayerId, attribute_names: attributeNames },
        {
          clientMutationId: mutationId,
          expectedRevision: attemptedRevision ?? getMapSpecSessionCursor().revision,
          outcome,
          ...(revision !== undefined ? { mutationRevision: revision } : {}),
        },
      );
    } catch { /* 观察层不影响主链路 */ }
  };
  await enqueueUserMutation(async () => {
    const { sessionId, revision, ownerToken } = getMapSpecSessionCursor();
    attemptedRevision = revision;
    if (!sessionId) return;
    if (sessionId !== enqueuedSessionId) return;
    try {
      const data = await apiFetch<MutationResponse>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
        {
          method: 'POST',
          body: {
            intent: 'patch_layer_style',
            expected_revision: revision,
            layer_id: specLayerId,
            paint,
            client_mutation_id: mutationId,
          },
          ownerToken,
          timeoutMs: 60_000,
          label: 'MapSpec layer style mutation',
        },
      );
      // Review R1 MAJOR-1：await 后会话复核（同 presentation 通道）。
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof data.mutation_revision === 'number') {
        setMapSpecRevision(data.mutation_revision);
      }
      emitStyleEvent('committed', data.mutation_revision);
      applyCommittedMapSpec(data.mapspec, data.mutation_revision);
    } catch (err) {
      const superseded = supersededFromError(err);
      if (superseded) {
        if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
        if (typeof superseded.mutation_revision === 'number') {
          setMapSpecRevision(superseded.mutation_revision);
        }
        emitStyleEvent('superseded', superseded.mutation_revision);
        applyCommittedMapSpec(superseded.mapspec, superseded.mutation_revision);
        if (!superseded.mapspec) throw err;
        return;
      }
      emitStyleEvent('failed');
      throw err;
    }
  });
}

/**
 * G16（v2.1）：要素级标注 authoring 提交（UI 手势通道）。
 *
 * 与 Pi 工具（webgis_label_author）同一意图/CAS/撤销栈；原子 —— 服务端
 * 任一 op 拒绝整笔 400（错误消息含 per-op findings）。成功后以权威 spec
 * reconcile（pinned/hidden/text 子层由 runtime 重挂）。
 */
export async function commitLabelAuthoring(
  layerId: string,
  ops: Array<Record<string, unknown>>,
  labelsConfig?: Record<string, unknown>,
): Promise<void> {
  const specLayerId = mapspecLayerId(layerId);
  if (!specLayerId) return;
  if (ops.length === 0 && !labelsConfig) return;
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  const mutationId = newMutationId();
  await enqueueUserMutation(async () => {
    const { sessionId, revision, ownerToken } = getMapSpecSessionCursor();
    if (!sessionId || sessionId !== enqueuedSessionId) return;
    try {
      const data = await apiFetch<MutationResponse>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
        {
          method: 'POST',
          body: {
            intent: 'patch_layer_label_authoring',
            expected_revision: revision,
            layer_id: specLayerId,
            ops,
            ...(labelsConfig ? { labels_config: labelsConfig } : {}),
            client_mutation_id: mutationId,
          },
          ownerToken,
          timeoutMs: 60_000,
          label: 'MapSpec label authoring mutation',
        },
      );
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof data.mutation_revision === 'number') {
        setMapSpecRevision(data.mutation_revision);
      }
      applyCommittedMapSpec(data.mapspec, data.mutation_revision);
    } catch (err) {
      // 原子拒绝/网络失败：toast 说明（复用 rollback 通道），状态不
      // 乐观更新 —— 权威 spec 未动，无需回滚。
      toastRollback(intentsLabel(ops), err);
      throw err;
    }
  });
}

function intentsLabel(ops: Array<Record<string, unknown>>): string {
  const first = ops[0];
  if (first && first.op === 'reset') return '标注恢复';
  return '标注调整';
}

// U-3（#885）：非 409 失败（网络断开/5xx/会话过期）此前静默回滚——用户点
// 删除图层消失一秒后又弹回，全程无解释，弱网下看起来像按钮坏了。复用
// superseded 路径的 toast 模式，按操作语义给文案。
function toastRollback(actionLabel: string, err: unknown): void {
  try {
    // 延迟 import 防循环依赖（transport ↔ store 无环，保守起见与文件内
    // 其它延迟用法一致）。
    import('@/lib/api/transport').then(({ describeApiError }) => {
      useToastStore.getState().addToast(
        `${actionLabel}未生效（已恢复）：${describeApiError(err, '网络错误')}`,
        'error',
      );
    }).catch(() => { /* toast 不可用不得影响状态收敛 */ });
  } catch { /* noop */ }
}

export async function toggleLayerAndCommit(layerId: string): Promise<void> {
  if (useHudStore.getState().lockedLayerIds.includes(layerId)) return;
  const layer = useHudStore.getState().layers.find((item) => item.id === layerId);
  // B10（workbench-v4）：不存在的行此前仍会以缺省 previous=true 提交
  // visible:false mutation —— 对服务端未知层发写、且乐观翻转无目标。
  if (!layer) return;
  const previous = layer.visible !== false;
  // V5/W4：undo 命令载荷在变更前捕获（forward=after，inverse=before）。
  presentationCommand(
    previous ? `隐藏 ${layer.name || layerId}` : `显示 ${layer.name || layerId}`,
    layerId,
    'user',
    { visible: previous },
    { visible: !previous },
  );
  useHudStore.getState().toggleLayer(layerId);
  // 「地图随对话」：用户手动点开的层标记为当前轮 —— 后续同轮 agent 展示
  // 不会把它当旧轮收起（不与用户对抗）。只处理"点开"方向（previous 为
  // hidden）；隐藏方向解除 pin（此后 Agent 收口语义恢复常态）。
  if (previous === false) {
    // wasHidden=true：toggleLayer 已同步翻转 visible，tagUserDisplayed 不能
    // 再以 store 的 visible 判断来源（否则 pin 永远不落——review P1）。
    tagUserDisplayed(layerId, true);
  } else {
    untagUserPinned(layerId);
  }
  try {
    await commitLayerPresentation({ layerId, visible: !previous });
  } catch (err) {
    if (getPendingMutationMeta(layerId)) return;
    useHudStore.getState().updateLayer(layerId, { visible: previous });
    toastRollback('显隐切换', err);
  }
}

export async function commitExplicitView(view: {
  center: [number, number];
  zoom?: number;
  bearing?: number;
  pitch?: number;
}): Promise<void> {
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  const mutationId = newMutationId();
  await enqueueUserMutation(async () => {
    const { sessionId, revision, ownerToken } = getMapSpecSessionCursor();
    if (!sessionId || sessionId !== enqueuedSessionId) return;
    try {
      const data = await apiFetch<MutationResponse>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
        {
          method: 'POST',
          body: {
            intent: 'set_view',
            expected_revision: revision,
            center: view.center,
            zoom: view.zoom,
            pitch: view.pitch,
            bearing: view.bearing,
            client_mutation_id: mutationId,
          },
          ownerToken,
          label: 'MapSpec set_view mutation',
        },
      );
      // Review R1 MAJOR-1：await 后会话复核。
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof data.mutation_revision === 'number') {
        setMapSpecRevision(data.mutation_revision);
      }
      applyCommittedMapSpec(data.mapspec, data.mutation_revision);
    } catch (err) {
      // audit #842: 与姊妹 mutation 同款 409 收敛 —— superseded 时回灌服务端
      // 真相（此前 fire-and-forget 调用点没有 catch：unhandled rejection +
      // 本地视图真相丢失）；其它错误吞掉并保持调用方无感。
      const superseded = supersededFromError(err);
      if (!superseded) {
        // U-3（#885）：视口真相提交失败不再静默（此前注释自述"其它错误吞掉
        // 并保持调用方无感"——断网时每次 focusLayer 后视口悄悄丢失）。
        toastRollback('视图保存', err);
        return;
      }
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof superseded.mutation_revision === 'number') {
        setMapSpecRevision(superseded.mutation_revision);
      }
      applyCommittedMapSpec(superseded.mapspec, superseded.mutation_revision);
    }
  });
}

export async function commitMapSpecMutation(
  body: Record<string, unknown>,
): Promise<MutationResponse | void> {
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  const mutationId = newMutationId();
  return enqueueUserMutation(async (): Promise<MutationResponse | void> => {
    const { sessionId, revision, ownerToken } = getMapSpecSessionCursor();
    if (!sessionId || sessionId !== enqueuedSessionId) return;
    try {
      const data = await apiFetch<MutationResponse>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
        {
          method: 'POST',
          body: {
            ...body,
            // G21 flow preview CAS：调用方（如 apply_flow_product）可显式携带
            // 预览时刻的 expected_revision —— 缺省仍是轮到本笔时的当前游标
            // revision（ST-P1-2 串行链语义不变）。
            expected_revision:
              (body.expected_revision as number | undefined) ?? revision,
            // 方向 8：调用方自带 id 时尊重，否则铸造（每笔必有幂等身份）。
            client_mutation_id:
              (body.client_mutation_id as string | undefined) ?? mutationId,
          },
          ownerToken,
          label: 'MapSpec mutation',
        },
      );
      // Review R1 MAJOR-1：await 后会话复核。
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof data.mutation_revision === 'number') {
        setMapSpecRevision(data.mutation_revision);
      }
      applyCommittedMapSpec(data.mapspec, data.mutation_revision);
      return data;
    } catch (err) {
      const superseded = supersededFromError(err);
      if (!superseded) throw err;
      if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
      if (typeof superseded.mutation_revision === 'number') {
        setMapSpecRevision(superseded.mutation_revision);
      }
      if (!superseded.mapspec) throw err;
      applyCommittedMapSpec(superseded.mapspec, superseded.mutation_revision);
      // #692 真实性：同上——superseded 收敛不静默
      try {
        useToastStore.getState().addToast(
          superseded.correction_hint || '本操作已被更新的地图状态取代，已恢复为最新状态',
          'warning',
        );
      } catch { /* toast 不可用不得影响状态收敛 */ }
      return superseded;
    }
  });
}

/**
 * 单笔 remove_layer 持久化（ST-P1-1）。superseded 时收敛 revision + 服务端
 * 真相后检查该层是否仍在服务端 spec：仍在 → 'retry'（调用方带新 revision
 * 重试一次）；已不在（并发同删）→ 'reflected'。非 409 错误原样抛出。
 */
interface RemoveAttemptReport {
  outcome: 'committed' | 'reflected' | 'retry';
  /** 本笔尝试铸造的 client_mutation_id（superseded 尝试不留服务端存证）。 */
  mutationId: string;
  revision?: number;
}

async function removeLayerFromSpecOnce(
  specLayerId: string,
  enqueuedSessionId: string | undefined,
): Promise<RemoveAttemptReport> {
  const { sessionId, revision, ownerToken } = getMapSpecSessionCursor();
  if (!sessionId) return { outcome: 'reflected', mutationId: newMutationId() };
  // Review R2（MINOR-4）：重试前的预检 —— 首笔 409 与重试之间切会话时，
  // remove_layer 不得落在新会话的端点（破坏性写 + 新会话 revision）。
  // #1200 加固：区分「未传参」与「会话切换」—— 未传参按当前会话继续
  // （旧行为把 undefined 折叠成 reflected，durability POST 被静默吞掉）。
  // Review A RA-10：入口绑定 bound（undefined 时锚定当前会话），下方
  // 两条 await 后复核统一对 bound —— 防御路径不再旁路会话守卫。
  const bound = enqueuedSessionId ?? sessionId;
  if (enqueuedSessionId === undefined) {
    devOnly.warn('[removeLayerFromSpec] no enqueuedSessionId supplied; using current session');
  } else if (sessionId !== bound) {
    return { outcome: 'reflected', mutationId: newMutationId() };
  }
  // 方向 8：每次尝试独立幂等键 —— committed 那笔进服务端去重索引
  //（superseded 尝试不留存证）；ADR-0227 事件关联同一笔真实 id。
  const attemptMutationId = newMutationId();
  try {
    const data = await apiFetch<MutationResponse>(
      `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
      {
        method: 'POST',
        body: {
          intent: 'remove_layer',
          expected_revision: revision,
          layer_id: specLayerId,
          client_mutation_id: attemptMutationId,
        },
        ownerToken,
        label: 'MapSpec remove_layer mutation',
      },
    );
    // Review R1 MAJOR-1 + Review A RA-10：await 后统一对 bound 复核
    //（未传参路径同样受守卫保护）。
    if (getMapSpecSessionCursor().sessionId !== bound) {
      return { outcome: 'reflected', mutationId: attemptMutationId };
    }
    if (typeof data.mutation_revision === 'number') {
      setMapSpecRevision(data.mutation_revision);
    }
    // 注意：只 commit 文档、不走 applyCommittedMapSpec 的 HUD 回灌 —— 被删
    // 层的 store 行已移除，回灌只可能把 presentation 应用到无关层。
    if (data.mapspec) commitMapSpecDocument(data.mapspec, data.mutation_revision);
    return {
      outcome: 'committed',
      mutationId: attemptMutationId,
      revision: typeof data.mutation_revision === 'number' ? data.mutation_revision : undefined,
    };
  } catch (err) {
    const superseded = supersededFromError(err);
    if (!superseded) throw err;
    if (getMapSpecSessionCursor().sessionId !== bound) {
      return { outcome: 'reflected', mutationId: attemptMutationId };
    }
    if (typeof superseded.mutation_revision === 'number') {
      setMapSpecRevision(superseded.mutation_revision);
    }
    if (superseded.mapspec) commitMapSpecDocument(superseded.mapspec, superseded.mutation_revision);
    const stillPresent = (superseded.mapspec?.layers ?? [])
      .some((layer) => String(layer?.id) === specLayerId);
    return stillPresent
      ? { outcome: 'retry', mutationId: attemptMutationId }
      : { outcome: 'reflected', mutationId: attemptMutationId };
  }
}

export type RemoveLayerOutcome = 'committed' | 'reflected' | 'unsynced';

/** ADR-0227：删除落定回报（outcome + 真实铸造的 client_mutation_id）。 */
export interface RemoveLayerReport {
  outcome: RemoveLayerOutcome;
  mutationId?: string;
  revision?: number;
}

/** ADR-0227 防御：mutationId 回报缺失时的非存证 fallback（服务端将按
 * unverified 呈现 —— 不伪造可校验链接）。 */
function removeEventIdFallback(specLayerId: string): string {
  const safe = specLayerId.replace(/[^A-Za-z0-9._:-]/g, '_').slice(0, 100);
  return `rmfb-${safe}-${Date.now().toString(36)}`.slice(0, 128);
}

/**
 * remove_layer 持久化（一次 superseded 重试）。双 superseded → 'unsynced'：
 * 服务端被并发 mutation 持续推进，本轮无法落账——调用方应保留本地删除
 * 决策（pendingRemoved 压制 compose），由下一次 mutation 收敛，绝不把
 * 已删层复活回地图。
 */
export async function removeLayerFromSpec(
  specLayerId: string,
  enqueuedSessionId?: string | undefined,
): Promise<RemoveLayerReport> {
  const first = await removeLayerFromSpecOnce(specLayerId, enqueuedSessionId);
  if (first.outcome !== 'retry') {
    return { outcome: first.outcome, mutationId: first.mutationId, revision: first.revision };
  }
  const second = await removeLayerFromSpecOnce(specLayerId, enqueuedSessionId);
  return second.outcome === 'retry'
    ? { outcome: 'unsynced', mutationId: second.mutationId }
    : { outcome: second.outcome, mutationId: second.mutationId, revision: second.revision };
}

export async function removeLayerAndCommit(layerId: string): Promise<void> {
  const previous = useHudStore.getState().layers;
  // V7（review MAJOR-1）：无 spec 绑定的 HUD-only 行（草图层等）对服务端
  // 未知 —— remove_layer 会 400。本地删除 + journal 即完整语义。
  const removedRow = previous.find((l) => l.id === layerId);
  if (removedRow && !removedRow._mapspecLayerId) {
    journalOnly({
      type: 'remove',
      label: tNow('map.export.removeLayer', { id: layerId }),
      actor: 'user',
    });
    useHudStore.getState().removeLayer(layerId);
    return;
  }
  const specLayerId = mapspecLayerId(layerId);
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  // V5/W4：remove 落账不可逆（服务端 spec 已删、重挂需 source 数据重取）
  // —— 仅入 journal，不进 undo 栈（诚实可逆性元数据）。
  journalOnly({
    type: 'remove',
    label: tNow('map.export.removeLayer', { id: layerId }),
    actor: 'user',
  });
  markPendingRemoved(specLayerId);
  if (specLayerId !== layerId) markPendingRemoved(layerId);
  useHudStore.getState().removeLayer(layerId);
  let outcome: RemoveLayerReport | 'session-switched';
  try {
    outcome = await enqueueUserMutation(
      async (): Promise<RemoveLayerReport | 'session-switched'> => {
        const { sessionId } = getMapSpecSessionCursor();
        if (!sessionId || sessionId !== enqueuedSessionId) {
          // 会话已切换：resetLiveState 已清 store 行与 pending，无需 POST。
          return 'session-switched';
        }
        return removeLayerFromSpec(specLayerId, enqueuedSessionId);
      },
    );
    // 会话在 await 窗口内切换：removeLayerFromSpecOnce 的守卫把在途尝试
    // 折叠为 'reflected'（未发 POST / 响应已作废）—— 服务端并未落账，
    // 不得把 reflected 投影为 committed，旧会话结局也不得进新会话 ledger。
    if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
    // ADR-0227：删除结局如实入事件（reflected = 并发已删，服务端真相一致；
    // unsynced = 双 superseded 未落账 —— 绝不投影为成功）。关联真实铸造的
    // client_mutation_id（committed 那笔在服务端留有 c:<id> 存证）。
    if (outcome !== 'session-switched' && (outcome.outcome === 'committed' || outcome.outcome === 'reflected')) {
      try {
        emitMutationLinked('layer_removed', { layer_id: specLayerId }, {
          clientMutationId: outcome.mutationId ?? removeEventIdFallback(specLayerId),
          outcome: 'committed',
          ...(outcome.revision !== undefined ? { mutationRevision: outcome.revision } : {}),
        });
      } catch { /* 观察层不影响主链路 */ }
    } else if (outcome !== 'session-switched' && outcome.outcome === 'unsynced') {
      try {
        emitMutationLinked('layer_removed', { layer_id: specLayerId }, {
          clientMutationId: outcome.mutationId ?? removeEventIdFallback(specLayerId),
          outcome: 'superseded',
        });
      } catch { /* 观察层不影响主链路 */ }
    }
  } catch (err) {
    // 网络/服务端错误：回滚本地删除（U-3 语义——不静默弹回，给出解释）。
    // #1078(G-7): 外科式回滚 —— 只把被删的行按原位置放回，不用 await 窗口
    // 前的整表快照覆盖（快照会抹掉窗口内 SSE 并发挂载的新行，直到下一个
    // mapspec 事件才重新镜像）。
    // V7（审计 §4-M）：await 之后的会话复核 —— 网络失败恰逢切会话时，
    // 旧会话的行不得回插进新会话的空表（resetLiveState 已清行）。
    if (getMapSpecSessionCursor().sessionId === enqueuedSessionId) {
      const removedIdx = previous.findIndex((l) => l.id === layerId);
      const current = useHudStore.getState().layers;
      if (removedIdx >= 0 && !current.some((l) => l.id === layerId)) {
        const restored = [...current];
        restored.splice(Math.min(removedIdx, restored.length), 0, previous[removedIdx]);
        useHudStore.getState().setLayers(restored);
      }
      toastRollback('删除图层', err);
    }
    clearPendingRemoved(specLayerId);
    clearPendingRemoved(layerId);
    return;
  }
  if (outcome === 'session-switched') return;
  if (outcome.outcome === 'unsynced') {
    // ST-P1-1：双 superseded 时此前无条件清 pendingRemoved → committed
    // spec（仍含被删层）被 compose 重新编入 → MapSpecRuntime 把图层复活回
    // 地图，而 HUD 行已删（地图有层、面板无行的分叉）。保留 pending 让
    // compose 继续压制该层（用户删除优先），下一次 mutation 收敛。
    devOnly.warn('[user-mutation] remove_layer unsynced (double superseded); keeping pendingRemoved:', specLayerId);
    try {
      useToastStore.getState().addToast(
        '图层已在地图上移除；同步暂时被并发操作占用，将在下次操作时自动收敛',
        'warning',
      );
    } catch { /* toast 不可用不得影响状态收敛 */ }
    return;
  }
  clearPendingRemoved(specLayerId);
  clearPendingRemoved(layerId);
}

export async function reorderLayersAndCommit(layers: { id: string; _mapspecLayerId?: string }[]): Promise<void> {
  const previous = useHudStore.getState().layers;
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  // V5/W4：z 序可逆命令（inverse=先前序重放同通道）。
  reorderCommand(
    '调整图层顺序',
    'user',
    previous.map((layer) => ({ id: layer.id, _mapspecLayerId: layer._mapspecLayerId })),
    layers.map((layer) => ({ ...layer })),
  );
  useHudStore.getState().reorderLayers(layers as any);
  // ADR-0227：排序事件关联本笔真实 mutation id（commitMapSpecMutation 尊重
  // 调用方自带 id）；首个位移层作为 from/to 摘要。
  const reorderMutationId = newMutationId();
  let movedLayer: { id: string; from: number; to: number } | null = null;
  for (let i = 0; i < layers.length && !movedLayer; i += 1) {
    if (String(previous[i]?.id ?? '') !== String(layers[i]?.id ?? '')) {
      const movedId = String(layers[i]?.id ?? '');
      const from = previous.findIndex((row) => String(row.id) === movedId);
      if (from >= 0 && from !== i) movedLayer = { id: movedId, from, to: i };
    }
  }
  // 本笔发出的 CAS revision：commitMapSpecMutation 落定后游标已推进，emit 时
  // 重读会让 expectedRevision 恒等于 mutationRevision（调用时先捕获）。
  let attemptedRevision: number | undefined;
  const emitReorderEvent = (
    outcome: 'committed' | 'superseded' | 'failed',
    revision?: number,
  ): void => {
    // Review P1-5：全部结局的 emit 过会话复核。
    if (getMapSpecSessionCursor().sessionId !== enqueuedSessionId) return;
    try {
      emitMutationLinked('layer_order_changed', movedLayer ? {
        layer_id: movedLayer.id,
        from_index: movedLayer.from,
        to_index: movedLayer.to,
      } : {}, {
        clientMutationId: reorderMutationId,
        expectedRevision: attemptedRevision ?? getMapSpecSessionCursor().revision,
        outcome,
        ...(revision !== undefined ? { mutationRevision: revision } : {}),
      });
    } catch { /* 观察层不影响主链路 */ }
  };
  try {
    attemptedRevision = getMapSpecSessionCursor().revision;
    const data = await commitMapSpecMutation({
      intent: 'reorder_layers',
      layer_ids: layers.map((layer) => String(layer._mapspecLayerId || layer.id)),
      client_mutation_id: reorderMutationId,
    });
    // Review P1-3：data === undefined = mutation 从未发生（会话切换/无会话
    // 时 enqueue 内直接 return）—— 不得申报 committed。
    if (data === undefined) return;
    emitReorderEvent(
      data.status === 'superseded' ? 'superseded' : 'committed',
      typeof data.mutation_revision === 'number' ? data.mutation_revision : undefined,
    );
  } catch (err) {
    emitReorderEvent('failed');
    // #1078(G-7): 外科式回滚 —— 在**当前**数组上恢复提交前的相对顺序，
    // await 窗口内并发挂载的新行保留在末尾；整表 setLayers(previous) 会
    // 把这些新行一并抹掉（直到下一个 mapspec 事件才重新镜像）。
    // V7（审计 §4-M）：回滚前会话复核 —— 失败恰逢切会话时旧会话的顺序
    // 不得覆盖新会话的图层表。
    if (getMapSpecSessionCursor().sessionId === enqueuedSessionId) {
      const current = useHudStore.getState().layers;
      const prevIds = new Set(previous.map((row) => String(row.id)));
      const byId = new Map(current.map((row) => [String(row.id), row]));
      const ordered = previous
        .map((row) => byId.get(String(row.id)))
        .filter((row): row is NonNullable<typeof row> => row != null);
      const additions = current.filter((row) => !prevIds.has(String(row.id)));
      useHudStore.getState().setLayers([...ordered, ...additions]);
      toastRollback('图层排序', err);
    }
  }
}

export async function setLayerOpacityAndCommit(layerId: string, opacity: number): Promise<void> {
  if (useHudStore.getState().lockedLayerIds.includes(layerId)) return;
  const layer = useHudStore.getState().layers.find((item) => item.id === layerId);
  const previous = layer?.opacity ?? 1;
  if (previous === opacity) return;
  // V5/W4：不透明度可逆命令（inverse=先前值，同通道反向提交）。
  presentationCommand(
    `调整不透明度 ${layer?.name || layerId}`,
    layerId,
    'user',
    { opacity: previous },
    { opacity },
  );
  useHudStore.getState().updateLayer(layerId, { opacity });
  try {
    await commitLayerPresentation({ layerId, opacity });
  } catch (err) {
    if (getPendingMutationMeta(layerId)) return;
    useHudStore.getState().updateLayer(layerId, { opacity: previous });
    toastRollback('不透明度调整', err);
  }
}
