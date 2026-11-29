/**
 * G25 逐画幅真实观察生产者（P6）。
 *
 * 契约（与后端 frame_products/verification.py 的 OBSERVATION_MODES 对齐）：
 * - 每帧行：{frame_id, mode, mapspec_revision, content_revision?, fingerprint?,
 *   camera?, source_error?, observed_at} —— mode ∈ live_observed / snapshot /
 *   not_observed / stale_observation（export_verified 是后端导出面独有，
 *   浏览器运行时不冒充）；
 * - **不撒谎**：未挂载帧 = not_observed；快照帧 = snapshot + 指纹（显式
 *   非 live）；旧 revision 快照/实例 = stale_observation（不宣称 verified）；
 *   frameA 完成不得补 frameB（每行独立采集）；
 * - **指纹不借债（GOAL-20261129-04 WP2）**：live 帧只有在其 resolved
 *   revision 等于当前 specRevision 且会话有**已认证**指纹（会话游标 /
 *   render-work 信封，与主观察同一回退链）时才携带该指纹；旧代帧或无
 *   认证来源一律 null（后端帧门 fail-closed → unknown，不虚构）；
 * - 修订对照：mapspec_revision 用**渲染落定**的 resolved（非 desired）；
 * - 页面挂点：window.__g25FrameObservation() → rows（e2e / G28 评估只读
 *   通道）；上报桥接：collectFrameObservationRows() 供既有
 *   cartographic-observation 请求体携带 frames 字段（加性）。
 */
import type { FrameRuntimeSlotView } from '@/lib/cartography/frame-runtime';
import { getMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { getLatestRenderWork } from '@/lib/render-protocol/render-work';

export type FrameObservationMode =
  | 'live_observed'
  | 'snapshot'
  | 'not_observed'
  | 'stale_observation';

export interface FrameObservationRow {
  frame_id: string;
  mode: FrameObservationMode;
  /** 渲染落定的 spec revision（resolved；desired 不冒充）。 */
  mapspec_revision: number;
  content_revision: number | null;
  /** 快照指纹（snapshot 模式必带）。 */
  fingerprint: string | null;
  camera: { center: [number, number]; zoom: number } | null;
  source_error: string | null;
  observed_at: number;
}

export interface FrameObservationInput {
  sessionId: string;
  specRevision: number;
  slots: FrameRuntimeSlotView[];
  snapshotStats: { count: number; bytes: number };
  liveCount: number;
  budget: number;
}

/**
 * 当前会话在指定 revision 的**已认证** spec 指纹（WP2：帧级证据的
 * 真实可校验来源）。回退链与主观察（use-cartographic-observation）
 * 同源：会话游标 attested 指纹 → render-work 信封 mapspec_fingerprint。
 * 任一来源 revision 与目标代次不符即返回 null —— 不用旧代指纹冒充。
 */
export function attestedSpecFingerprint(
  sessionId: string,
  specRevision: number,
): string | null {
  const cursor = getMapSpecSessionCursor();
  if (
    cursor.sessionId === sessionId
    && cursor.revision === specRevision
    && typeof cursor.mapspecFingerprint === 'string'
    && cursor.mapspecFingerprint
  ) {
    return cursor.mapspecFingerprint;
  }
  const envelope = getLatestRenderWork(sessionId);
  if (
    envelope
    && envelope.mapspec_revision === specRevision
    && typeof envelope.mapspec_fingerprint === 'string'
    && envelope.mapspec_fingerprint
  ) {
    return envelope.mapspec_fingerprint;
  }
  return null;
}

/** 每帧独立映射（绝不互借证据）。 */
export function collectFrameObservationRows(input: FrameObservationInput): FrameObservationRow[] {
  const specFingerprint = attestedSpecFingerprint(input.sessionId, input.specRevision);
  return input.slots.map((slot) => {
    let mode: FrameObservationMode;
    if (slot.mountState === 'live') mode = 'live_observed';
    else if (slot.mountState === 'snapshot') mode = 'snapshot';
    else if (slot.mountState === 'stale' || slot.mountState === 'error') mode = 'stale_observation';
    else mode = 'not_observed'; // unmounted / loading（未落定 = 未观察，不猜）
    const resolved = slot.resolvedSpecRevision;
    // WP2 指纹不借债：只有「live + 当前代 + 有认证指纹」三者齐备才携带。
    const liveFingerprint
      = mode === 'live_observed'
        && resolved !== null
        && resolved === input.specRevision
        ? specFingerprint
        : null;
    return {
      frame_id: slot.frameId,
      mode,
      mapspec_revision: resolved !== null && resolved >= 0 ? resolved : input.specRevision,
      content_revision: slot.resolvedDataRevision,
      fingerprint: mode === 'snapshot' ? slot.snapshotFingerprint : liveFingerprint,
      camera: slot.cameraDraft
        ? { center: slot.cameraDraft.center, zoom: slot.cameraDraft.zoom }
        : null,
      source_error: slot.error ? `${slot.error.code}:${slot.error.message}`.slice(0, 160) : null,
      observed_at: Date.now(),
    };
  });
}

declare global {
  interface Window {
    __g25FrameObservation?: () => {
      sessionId: string;
      rows: FrameObservationRow[];
      snapshotStats: { count: number; bytes: number };
      liveCount: number;
      budget: number;
      publishedAt: number;
    };
  }
}

/** 模块级最新行（cartographic-observation POST 的 frames 增维数据源）。 */
let latestRows: FrameObservationRow[] | null = null;

/** 供 collectRenderObservation 并入观察体（无发布过 = null → 缺席语义）。 */
export function latestFrameObservationRows(): FrameObservationRow[] | null {
  return latestRows;
}

/**
 * 观察行失效（评审 M2）：网格关闭/会话切换时必须清空 —— 否则后续所有
 * cartographic-observation POST 永久回放旧声明（帧视窗早已卸载却仍报
 * live_observed/snapshot），污染服务端终验。「曾观察」≠「正在观察」。
 */
export function clearFrameObservations(): void {
  latestRows = null;
}

/** 页面挂点（grid 每次投影刷新时发布；e2e/评估只读）。 */
export function publishFrameObservations(input: FrameObservationInput): FrameObservationRow[] {
  const rows = collectFrameObservationRows(input);
  latestRows = rows;
  const payload = {
    sessionId: input.sessionId,
    rows,
    snapshotStats: input.snapshotStats,
    liveCount: input.liveCount,
    budget: input.budget,
    publishedAt: Date.now(),
  };
  try {
    if (typeof window !== 'undefined') {
      window.__g25FrameObservation = () => payload;
    }
  } catch { /* 挂点失败不影响主链路 */ }
  return rows;
}
