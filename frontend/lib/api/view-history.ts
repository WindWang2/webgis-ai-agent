/**
 * 视图历史客户端（GOAL-20261128-04）。
 *
 * 全部走 require_owned_session 端点（与 map-operations 同族）；服务端对
 * 跨会话/未认证 fail-closed，客户端如实呈现错误，不做本地兜底成功。
 * 投影面有界（epochs ≤8 / anchors ≤12）—— 列表直接渲染，无分页。
 */
import { apiFetch } from './transport';

export interface ViewCameraView {
  center: [number, number];
  zoom: number;
  bearing?: number;
  pitch?: number;
}

export interface ViewEpochView {
  epoch_seq: number;
  origin: 'user' | 'agent' | 'restore' | string;
  camera: ViewCameraView;
  bounds: [number, number, number, number] | null;
  crosses_antimeridian: boolean;
  map_revision: number | null;
  selection_epoch_seq: number | null;
  camera_quality: 'ok' | 'degraded' | string;
}

export interface ViewAnchorView {
  anchor_id: string;
  label: string;
  note: string;
  epoch_seq: number;
  origin: string;
  camera: ViewCameraView;
  bounds: [number, number, number, number] | null;
  crosses_antimeridian: boolean;
  map_revision: number | null;
  camera_quality: string;
  created_at_seq: number;
}

export interface ViewHistoryView {
  schema_version: string;
  session_id: string;
  epochs: ViewEpochView[];
  anchors: ViewAnchorView[];
  cursor: { epoch_seq: number; base_seq: number } | null;
  disclosures: {
    evicted: number;
    skipped_malformed: number;
    restore_settlements: number;
    corrupt_anchor_entries: string[];
    max_epochs: number;
    max_anchors: number;
  };
}

export interface RestorePreviewView {
  schema_version: string;
  epoch_seq: number;
  mode: 'view' | 'content' | string;
  zero_mutation: boolean;
  command?: {
    command: string;
    params: Record<string, unknown>;
    view_origin: 'restore' | string;
  };
  checkpoint?: {
    available: boolean;
    code: string;
    message: string;
    checkpoint_id?: string;
  };
  diff?: {
    readable: boolean;
    checkpoint_layer_count: number;
    current_layer_count: number;
    layers_removed_by_restore: string[];
    layers_added_by_restore: string[];
    note?: string;
  };
  alternatives?: string[];
  note?: string;
}

export interface RestoreResultView {
  schema_version: string;
  epoch_seq: number;
  mode: string;
  command?: {
    command: string;
    params: Record<string, unknown>;
    view_origin: string;
  };
  cursor_epoch_seq?: number;
  checkpoint_id?: string;
  applied?: boolean;
  note?: string;
}

export interface AnchorSaveResultView {
  schema_version: string;
  saved: boolean;
  anchor: {
    anchor_id: string;
    label: string;
    note: string;
    epoch_seq: number;
    map_revision: number | null;
  };
}

function _base(sessionId: string): string {
  return `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`;
}

export async function fetchViewHistory(
  sessionId: string,
  ownerToken?: string | null,
): Promise<ViewHistoryView> {
  return apiFetch<ViewHistoryView>(
    `${_base(sessionId)}/view-history`,
    { ownerToken, label: 'View history error' },
  );
}

export async function saveViewAnchor(
  sessionId: string,
  body: { label: string; note?: string; view_ref?: string },
  ownerToken?: string | null,
): Promise<AnchorSaveResultView> {
  return apiFetch<AnchorSaveResultView>(
    `${_base(sessionId)}/view-history/anchors`,
    {
      method: 'POST',
      body,
      ownerToken,
      label: 'View anchor save error',
    },
  );
}

export async function deleteViewAnchor(
  sessionId: string,
  anchorId: string,
  ownerToken?: string | null,
): Promise<{ deleted: boolean; anchor_id: string }> {
  return apiFetch<{ deleted: boolean; anchor_id: string }>(
    `${_base(sessionId)}/view-history/anchors/${encodeURIComponent(anchorId)}`,
    { method: 'DELETE', ownerToken, label: 'View anchor delete error' },
  );
}

export async function previewViewRestore(
  sessionId: string,
  body: { view_ref: string; mode: 'view' | 'content' },
  ownerToken?: string | null,
): Promise<RestorePreviewView> {
  return apiFetch<RestorePreviewView>(
    `${_base(sessionId)}/view-history/restore/preview`,
    { method: 'POST', body, ownerToken, label: 'View restore preview error' },
  );
}

export async function restoreView(
  sessionId: string,
  body: { view_ref: string; mode: 'view' | 'content'; confirmed?: boolean },
  ownerToken?: string | null,
): Promise<RestoreResultView> {
  return apiFetch<RestoreResultView>(
    `${_base(sessionId)}/view-history/restore`,
    { method: 'POST', body, ownerToken, label: 'View restore error' },
  );
}
