/**
 * G25 编辑范围路由（P2/P5）—— 活动画幅在场时，把「允许 override」的
 * 图层操作路由到该帧 layerOverrides（layout.frames[].layerOverrides），
 * 不修改全部 frames 或根图层默认值。
 *
 * 边界（诚实披露）：
 * - Frame 契约允许的 override 词表 = {visible, opacity}（LayerOverride）；
 *   其它属性（paint 颜色等）是产品根级 —— 不路由、不静默扩权；
 * - 写入走既有 set_layout intent（frames 整表携带 + expected_revision CAS
 *   + 409 superseded 回灌 —— G15 同门），不新建 intent；
 * - 「只把第二幅 X 改掉，不动其余」由 stable frame_id 定位：目标帧的
 *   layerOverrides 目标层合并写入，其余帧逐字携带。
 */
import { apiFetch, ApiError } from '@/lib/api/transport';
import {
  commitMapSpecDocument,
  getCommittedMapSpec,
  getMapSpecSessionCursor,
  setMapSpecRevision,
} from '@/lib/mapspec/session-cursor';
import { enqueueUserMutation } from '@/lib/mapspec/user-mutation';
import type { MapSpec } from '@/lib/mapspec-compiler/types';

export type FrameEditScope = 'frame_only' | 'product';

export interface FrameOverridePatch {
  layerId: string;
  override: { opacity?: number; visible?: boolean };
}

interface MutationResponse {
  success?: boolean;
  status?: string;
  mutation_revision?: number;
  mapspec?: Record<string, unknown>;
}

/** scope 判定（UI 徽标与路由共用同一纯函数 —— 不出现两套真相）。 */
export function resolveEditScope(gridOpen: boolean, activeFrameId: string | null): FrameEditScope {
  return gridOpen && activeFrameId ? 'frame_only' : 'product';
}

/** scope 用户面命名（P5：操作名称明确「仅本幅/同组/整个产品」）。 */
export function frameEditScopeLabel(scope: FrameEditScope): string {
  return scope === 'frame_only' ? '仅本幅' : '整个产品';
}

/**
 * 把 override 写入目标帧 layerOverrides（frames 整表携带，目标帧外的槽
 * 逐字保留 —— A03「仅改第二幅」的构造性保证）。
 * 返回 'routed' = 已写入目标帧；'no_active_frame' = 会话、spec 或目标帧
 * 已失效而未写入；'superseded' = CAS 冲突。
 */
export async function commitLayerOverrideForFrame(
  frameId: string,
  patch: FrameOverridePatch,
): Promise<'routed' | 'no_active_frame' | 'superseded'> {
  const enqueuedSessionId = getMapSpecSessionCursor().sessionId;
  let outcome: 'routed' | 'no_active_frame' | 'superseded' = 'no_active_frame';
  await enqueueUserMutation(async () => {
    const { sessionId, ownerToken } = getMapSpecSessionCursor();
    if (!sessionId || sessionId !== enqueuedSessionId) return;
    const spec = (await readCurrentSpec(sessionId, ownerToken)) as MapSpec | null;
    if (!spec) return;
    // readCurrentSpec 的 GET map-state 回退会经 setMapSpecRevision 推进游标
    // —— revision 必须在读取之后取：此前在读取前解构，回退路径的 mutation
    // 仍携带陈旧 expected_revision → 409 superseded，画幅 override 静默丢弃。
    const { sessionId: activeSessionId, revision } = getMapSpecSessionCursor();
    if (activeSessionId !== sessionId) return; // 读取期间切会话 → 作废
    const frames = Array.isArray(spec.layout?.frames) ? [...spec.layout!.frames!] : [];
    if (!frames.some((f) => f && f.id === frameId)) return; // 帧缺席 → 不写
    const nextFrames = frames.map((f) => {
      if (!f || f.id !== frameId) return f; // 其余帧逐字携带（不动其余）
      const overrides = { ...(f.layerOverrides ?? {}) };
      const prev = overrides[patch.layerId] ?? {};
      overrides[patch.layerId] = { ...prev, ...patch.override };
      return { ...f, layerOverrides: overrides };
    });
    try {
      const data = await apiFetch<MutationResponse>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/mapspec/mutations`,
        {
          method: 'POST',
          body: {
            intent: 'set_layout',
            expected_revision: revision,
            frames: nextFrames,
          },
          ownerToken,
          timeoutMs: 60_000,
          label: 'G25 frame layer override',
        },
      );
      outcome = 'routed';
      // F367（F06a#1）：await 后会话复核（与 component-mutation 同款）——
      // 用户已切到另一会话时，A 的 spec/revision 不得写进 B 的游标（否则
      // 后续基于污染 spec 的编辑可能把 A 的 frames 整表写入 B）。
      if (getMapSpecSessionCursor().sessionId !== sessionId) return;
      if (typeof data.mutation_revision === 'number') {
        setMapSpecRevision(data.mutation_revision);
      }
      if (data.mapspec) {
        commitMapSpecDocument(data.mapspec as never, data.mutation_revision ?? revision);
      }
    } catch (err) {
      const superseded = supersededBody(err);
      if (superseded) {
        outcome = 'superseded';
        // F367（F06a#1）：409 回灌同样只写回发起时的会话。
        if (getMapSpecSessionCursor().sessionId !== sessionId) return; // 静默收敛（G15 语义）
        if (typeof superseded.mutation_revision === 'number') {
          setMapSpecRevision(superseded.mutation_revision);
        }
        if (superseded.mapspec) {
          commitMapSpecDocument(superseded.mapspec as never, superseded.mutation_revision ?? revision);
        }
        return; // 静默收敛（G15 语义）
      }
      throw err;
    }
  });
  return outcome;
}

function supersededBody(err: unknown): MutationResponse | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const body = err.body as { detail?: MutationResponse } | MutationResponse | null;
  if (body && typeof body === 'object' && 'detail' in body && body.detail) return body.detail;
  return (body as MutationResponse) ?? null;
}

async function readCurrentSpec(sessionId: string, ownerToken: string | null): Promise<Record<string, unknown> | null> {
  // 优先本地 committed（session-cursor 已回灌的最新真相）；缺失才读服务端。
  const local = getCommittedMapSpec();
  if (local) return local as unknown as Record<string, unknown>;
  // 后端只有 GET/POST .../map-state 与 POST .../mapspec/mutations ——
  // 无 GET .../mapspec（#2183：此前回退到不存在的端点恒 404）。
  const data = await apiFetch<{
    map_state?: { mapspec?: Record<string, unknown>; _cartographic_mutation_revision?: unknown };
  }>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-state`,
    { ownerToken, timeoutMs: 30_000, label: 'G25 read map state' },
  );
  const revision = Number(data.map_state?._cartographic_mutation_revision);
  if (Number.isFinite(revision)) setMapSpecRevision(revision);
  return data.map_state?.mapspec ?? null;
}
