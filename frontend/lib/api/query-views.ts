/**
 * 空间查询视图客户端（GOAL-20261129-02）。
 *
 * 全部走 require_owned_session 端点（与 view-history 同族）；typed 错误
 * 如实呈现（stale/conflict/bad_definition/…），不做本地兜底成功。
 * 响应面有界（预览分页 ≤200 + 字段投影建议；物化只回 receipt + ref）。
 */
import { apiFetch } from './transport';

export interface QueryViewRow {
  view_id: string;
  title: string;
  status: 'draft' | 'archived' | string;
  revision: number;
  definition_digest: string;
  fingerprint: string;
  source_ref: string;
  source_revision: number;
  snapshot?: {
    ref_id?: string;
    feature_count?: number;
    source_revision?: number | null;
  } | null;
  preview?: {
    added_count?: number;
    removed_count?: number;
    changed_count?: number;
    stale?: boolean;
  } | null;
  created_at?: string | null;
  updated_at?: string | null;
  definition?: Record<string, unknown>;
}

export interface QueryViewDiff {
  success: boolean;
  stale: boolean;
  mutation: 'none' | string;
  fingerprint?: string;
  source_revision?: number | null;
  anchor_revision?: number | null;
  compile?: {
    field_eligibility: 'eligible' | 'rejected' | 'deferred' | string;
    issues?: { code: string; field: string; detail?: string }[];
  };
  evidence?: {
    matched?: number;
    scanned?: number;
    invalid_geometry?: number;
  };
  diff?: {
    added_count: number;
    removed_count: number;
    changed_count: number;
    unchanged_count: number;
  };
}

export interface QueryViewMaterializeResult {
  success: boolean;
  view_id?: string;
  snapshot_ref?: string;
  feature_count?: number;
  content_digest?: string;
  idempotent_reuse?: boolean;
  source_revision?: number | null;
  evidence?: Record<string, unknown>;
  warnings?: string[];
}

export interface QueryViewApplyResult {
  success: boolean;
  layer_id?: string;
  condition_note?: string;
  feature_count?: number;
  snapshot_ref?: string;
  mapspec_revision?: number | null;
}

export interface QueryPreviewPage {
  success: boolean;
  source_ref?: string;
  source_revision?: number | null;
  fingerprint?: string;
  features?: Record<string, unknown>[];
  pagination?: { next_cursor: string | null; returned: number; limit: number };
  evidence?: Record<string, unknown>;
  total_matching?: number | null;
  total_exact?: boolean;
}

function _base(sessionId: string): string {
  return `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`;
}

export async function previewQuery(
  sessionId: string,
  body: { definition: string; param_values?: Record<string, unknown>; limit?: number; cursor?: string },
  ownerToken?: string | null,
): Promise<QueryPreviewPage> {
  return apiFetch<QueryPreviewPage>(
    `${_base(sessionId)}/query-views/preview`,
    { method: 'POST', body, ownerToken, label: 'Query preview error' },
  );
}

export async function listQueryViews(
  sessionId: string,
  ownerToken?: string | null,
): Promise<{ views: QueryViewRow[]; count: number }> {
  return apiFetch<{ views: QueryViewRow[]; count: number }>(
    `${_base(sessionId)}/query-views`,
    { ownerToken, label: 'Query views list error' },
  );
}

export async function saveQueryView(
  sessionId: string,
  body: { definition: string; title?: string; param_values?: Record<string, unknown> },
  ownerToken?: string | null,
): Promise<QueryViewRow & { success: boolean }> {
  return apiFetch<QueryViewRow & { success: boolean }>(
    `${_base(sessionId)}/query-views`,
    { method: 'POST', body, ownerToken, label: 'Query view save error' },
  );
}

export async function updateQueryView(
  sessionId: string,
  viewId: string,
  body: { expected_revision: number; definition?: string; title?: string },
  ownerToken?: string | null,
): Promise<QueryViewRow & { success: boolean }> {
  return apiFetch<QueryViewRow & { success: boolean }>(
    `${_base(sessionId)}/query-views/${encodeURIComponent(viewId)}`,
    { method: 'PUT', body, ownerToken, label: 'Query view update error' },
  );
}

export async function deleteQueryView(
  sessionId: string,
  viewId: string,
  body: { expected_revision: number },
  ownerToken?: string | null,
): Promise<{ deleted: boolean; view_id: string }> {
  // CAS 令牌走 query param（REST 契约：required int query parameter）。
  return apiFetch<{ deleted: boolean; view_id: string }>(
    `${_base(sessionId)}/query-views/${encodeURIComponent(viewId)}`
      + `?expected_revision=${encodeURIComponent(String(body.expected_revision))}`,
    { method: 'DELETE', ownerToken, label: 'Query view delete error' },
  );
}

export async function previewQueryViewDiff(
  sessionId: string,
  viewId: string,
  ownerToken?: string | null,
): Promise<QueryViewDiff> {
  return apiFetch<QueryViewDiff>(
    `${_base(sessionId)}/query-views/${encodeURIComponent(viewId)}/preview-diff`,
    { method: 'POST', body: {}, ownerToken, label: 'Query view diff error' },
  );
}

export async function materializeQueryView(
  sessionId: string,
  viewId: string,
  body: { confirm_stale?: boolean },
  ownerToken?: string | null,
): Promise<QueryViewMaterializeResult> {
  return apiFetch<QueryViewMaterializeResult>(
    `${_base(sessionId)}/query-views/${encodeURIComponent(viewId)}/materialize`,
    { method: 'POST', body, ownerToken, label: 'Query view materialize error' },
  );
}

export async function applyQueryViewLayer(
  sessionId: string,
  viewId: string,
  body: { expected_mapspec_revision: number; legend_field?: string },
  ownerToken?: string | null,
): Promise<QueryViewApplyResult> {
  return apiFetch<QueryViewApplyResult>(
    `${_base(sessionId)}/query-views/${encodeURIComponent(viewId)}/apply-layer`,
    { method: 'POST', body, ownerToken, label: 'Query view apply error' },
  );
}
