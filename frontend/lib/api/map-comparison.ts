/**
 * Map Comparison API client（GOAL-20261201-06）。
 *
 * 与后端 /api/v1/chat/sessions/{sid}/map-comparison 端点族一一对应；与 Pi 工具
 * （webgis_comparison_*）完全同链。诚实纪律：状态来自服务端 typed 结论
 * （available / code / impact），客户端不做本地兜底成功。
 */
import { apiFetch } from './transport';
import type { MapSpec } from '@/lib/mapspec-compiler/types';
import type {
  PaneBinding,
  PaneSide,
  ComparisonSyncDims,
} from '@/lib/map-comparison/binding';

export interface CandidatePreviewDeltaRow {
  seq: number;
  kind: string;
  group: string;
  target_id: string;
  field_paths: string[];
  summary: string;
}

export interface CandidatePreviewCandidate {
  candidate_id: string;
  title: string;
  hypothesis: string;
  state: string;
  baseline_id: string;
  fork_revision: number;
  branch_session_id: string;
  delta: CandidatePreviewDeltaRow[];
  applied_seqs: number[];
  blocked_seqs: number[];
  created_by: 'agent' | 'user';
  adoption_id: string;
  stale_reasons: string[];
  compare_digest: string;
}

export type CandidateRefResolution = 'inline' | 'tiles' | 'url' | 'parent' | 'branch' | 'missing' | 'none';

export interface CandidatePreviewSourceRow {
  source_id: string;
  ref_id: string | null;
  resolution: CandidateRefResolution;
}

export interface CandidatePreviewView {
  schema_version: string;
  session_id: string;
  candidate: CandidatePreviewCandidate;
  zero_mutation: boolean;
  publishable: boolean;
  export_allowed: boolean;
  review_only: boolean;
  available: boolean;
  /** ok | candidate_preview_too_large | candidate_state_unavailable */
  code: string;
  detail?: string;
  spec: MapSpec | null;
  branch?: { revision: number; fingerprint: string; spec_bytes: number };
  sources?: CandidatePreviewSourceRow[];
  sources_truncated?: boolean;
  layer_ids?: string[];
  layer_count?: number;
  baseline_move?: {
    baseline_id: string;
    moved: boolean;
    revision_from: number;
    revision_to: number;
    fingerprint_changed: boolean;
    dataset_changes: Array<Record<string, string>>;
    goal_changed: boolean;
    observed_at: string;
  } | null;
  impact?: { level: string; reasons: string[] };
  stale_reasons?: string[];
}

/** 候选只读预览（父会话授权；零突变）。HTTP 错误原样抛 ApiError（调用方按 status 分型）。 */
export function fetchCandidatePreview(
  sessionId: string,
  candidateId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<CandidatePreviewView> {
  return apiFetch<CandidatePreviewView>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/candidates/${encodeURIComponent(candidateId)}/preview`,
    {
      ownerToken: options.ownerToken ?? null,
      signal: options.signal,
      timeoutMs: 30_000,
      label: 'Candidate preview error',
      cache: 'no-store',
    },
  );
}

/** 受约束候选 ref 的读取 URL（仅被候选当前分支 MapSpec 引用的 ref 可读）。 */
export function candidateRefUrl(sessionId: string, candidateId: string, refId: string): string {
  return `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/candidates/${encodeURIComponent(candidateId)}/refs/${encodeURIComponent(refId)}`;
}

/** 历史版本只读 spec（仅当该 revision 的 checkpoint 可读）。 */
export function fetchCheckpointSpec(
  sessionId: string,
  mapRevision: number,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<{ schema_version: string; available: boolean; code: string; spec: MapSpec | null; revision: number } > {
  return apiFetch(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/checkpoints/${mapRevision}/spec`,
    {
      ownerToken: options.ownerToken ?? null,
      signal: options.signal,
      timeoutMs: 30_000,
      label: 'Checkpoint spec error',
      cache: 'no-store',
    },
  );
}

/** 视图锚点只读投影（相机 + 版本重验 + checkpoint 可用性）。 */
export function fetchAnchorBinding(
  sessionId: string,
  anchorId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AnchorBindingView> {
  return apiFetch<AnchorBindingView>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/anchors/${encodeURIComponent(anchorId)}`,
    {
      ownerToken: options.ownerToken ?? null,
      signal: options.signal,
      timeoutMs: 30_000,
      label: 'Anchor binding error',
      cache: 'no-store',
    },
  );
}

export interface AnchorBindingView {
  schema_version: string;
  available: boolean;
  code: string;
  anchor: {
    anchor_id: string;
    label: string;
    epoch_seq: number;
    camera: { center: [number, number]; zoom: number; bearing?: number; pitch?: number };
    bounds: [number, number, number, number] | null;
    map_revision: number | null;
    camera_quality: string;
    data_revisions: Record<string, number>;
  } | null;
  /** 锚点保存时刻的 MapSpec 版本是否仍有可读 checkpoint。 */
  checkpoint: { available: boolean; code: string } | null;
  spec: MapSpec | null;
  revision: { anchor: number | null; current: number; drifted: boolean };
  data_versions: { pinned: boolean; drifted: string[]; missing: string[] };
}

/* ─── 场景同步（服务端已验证绑定的权威记录）─── */

export interface PaneScenePayload {
  binding: PaneBinding;
  family: string | null;
}

export interface PaneViewportObservation {
  bbox: [number, number, number, number];
  zoom: number;
  seq: number;
}

export interface PaneRenderObservation {
  view_id: string;
  rendered: boolean;
  applied_fingerprint?: string | null;
  applied_frame?: string | null;
  code?: string | null;
  seq: number;
}

export interface SceneSyncRequest {
  schema_version: 'map_comparison.scene.v1';
  kind: 'side-by-side' | 'swipe';
  left: PaneScenePayload | null;
  right: PaneScenePayload | null;
  sync: ComparisonSyncDims;
  active_pane: PaneSide | null;
  selection?: { view_id: string; layer_id: string; selection_revision: number; artifact_ref?: string | null } | null;
  viewport?: Record<string, PaneViewportObservation>;
  renders?: Record<string, PaneRenderObservation>;
  base_version: number;
  client_seq: number;
}

export interface PaneVerificationView {
  view_id: string;
  status: 'verified' | 'unavailable' | 'unverified';
  code: string | null;
  mapspec_revision: number | null;
  mapspec_fingerprint: string | null;
  candidate_state: string | null;
  candidate_impact: string | null;
  stale_reasons: string[];
  frame: Record<string, string> | null;
  data_revisions: Record<string, number>;
  data_refs_truncated?: boolean;
  review_only: boolean;
  note: string;
}

export interface SceneSyncResponse {
  schema_version: 'map_comparison.scene.v1';
  scene: {
    scene_id: string;
    version: number;
    kind: 'side-by-side' | 'swipe';
    left: PaneScenePayload | null;
    right: PaneScenePayload | null;
    sync: ComparisonSyncDims;
    active_pane: PaneSide | null;
    origin: 'user' | 'agent' | 'restore';
  };
  verifications: PaneVerificationView[];
}

/** UI 变更 → 服务端再验证（CAS：base_version 不符 → 409 comparison_scene_changed）。 */
export function syncScene(
  sessionId: string,
  body: SceneSyncRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<SceneSyncResponse> {
  return apiFetch<SceneSyncResponse>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/scene`,
    {
      method: 'PUT',
      body,
      ownerToken: options.ownerToken ?? null,
      signal: options.signal,
      timeoutMs: 30_000,
      label: 'Comparison scene sync error',
    },
  );
}

export function closeScene(
  sessionId: string,
  options: { ownerToken?: string | null } = {},
): Promise<{ schema_version: string; closed: boolean }> {
  return apiFetch(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/scene`,
    {
      method: 'DELETE',
      ownerToken: options.ownerToken ?? null,
      timeoutMs: 15_000,
      label: 'Comparison scene close error',
    },
  );
}

export interface NamedSceneView {
  scene_ref_id: string;
  label: string;
  session_id: string;
  kind: 'side-by-side' | 'swipe';
  left: PaneScenePayload | null;
  right: PaneScenePayload | null;
  sync: ComparisonSyncDims;
  active_pane: PaneSide | null;
  data_revisions: Record<string, number>;
  mapspec_revision: number;
  saved_at: string;
}

export function listNamedScenes(
  sessionId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<{ schema_version: string; scenes: NamedSceneView[] }> {
  return apiFetch(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/scenes`,
    { ownerToken: options.ownerToken ?? null, signal: options.signal, timeoutMs: 15_000, label: 'Named comparison scenes error' },
  );
}

export function saveNamedScene(
  sessionId: string,
  label: string,
  options: { ownerToken?: string | null } = {},
): Promise<{ schema_version: string; scene: NamedSceneView }> {
  return apiFetch(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/scenes`,
    {
      method: 'POST',
      body: { label },
      ownerToken: options.ownerToken ?? null,
      timeoutMs: 15_000,
      label: 'Save comparison scene error',
    },
  );
}

export function restoreNamedScene(
  sessionId: string,
  sceneRefId: string,
  body: { base_version: number; client_seq: number },
  options: { ownerToken?: string | null } = {},
): Promise<SceneSyncResponse> {
  return apiFetch(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-comparison/scenes/${encodeURIComponent(sceneRefId)}/restore`,
    {
      method: 'POST',
      body,
      ownerToken: options.ownerToken ?? null,
      timeoutMs: 30_000,
      label: 'Restore comparison scene error',
    },
  );
}
