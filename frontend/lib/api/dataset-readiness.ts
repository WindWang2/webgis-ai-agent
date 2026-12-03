/**
 * Dataset Readiness API —— 会话级统一就绪投影 client（GOAL-20261201-02）。
 *
 * 与后端 POST /api/v1/dataset-readiness/preflight 一一对应；该端点与 Agent
 * 工具 `inspect_dataset_readiness` 共用同一投影函数 —— UI 与 Agent 的裁决
 * 同源同口径（reason codes / typed alternatives / evidence tiers 完全一致）。
 */

import { API_BASE } from './config';
import { apiFetch } from './transport';

export interface ReadinessRefFact {
  ref: string;
  alias?: string | null;
  read_status: 'ok' | 'missing' | 'corrupt' | 'unsupported' | 'not_in_session';
  reason_code?: string | null;
  descriptor_fingerprint?: string;
  crs?: string | null;
  geometry_types?: string[];
  bbox?: number[];
  feature_count?: number;
  field_count?: number;
  has_time_field?: boolean;
  coverage?: Record<string, string>;
  license?: string | null;
  quality?: {
    gate: 'ready' | 'degraded' | 'blocked' | 'unknown';
    issues_total: number;
    profile_digest: string;
    evidence_tier: string;
  };
}

export interface ReadinessGap {
  code: string;
  detail?: string;
  refs?: string[];
  alternatives?: Array<{ action: string; needs?: string }>;
}

export interface ReadinessProjection {
  success: boolean;
  version: string;
  session_id: string;
  verdict: 'ready' | 'gaps' | 'unknown' | 'blocked';
  refs: ReadinessRefFact[];
  preflight: {
    verdict: 'compatible' | 'gaps' | 'unknown';
    checks?: Array<Record<string, unknown>>;
    gaps?: ReadinessGap[];
    truncated_datasets?: number;
  } | null;
  roles?: Array<Record<string, unknown>> | null;
  reason_codes: string[];
  evidence_tiers: Record<string, string>;
  truncated_refs: number;
  sampling_skipped_refs: number;
  error?: string | null;
  note?: string;
}

export interface ReadinessRequest {
  session_id: string;
  refs?: string[];
  expected_roles?: string[];
  analysis_kind?: string;
  task_scope?: Record<string, unknown> | null;
  include_sampling?: boolean;
}

export interface ReadinessFetchOptions {
  ownerToken?: string | null;
  signal?: AbortSignal;
}

export async function fetchDatasetReadiness(
  body: ReadinessRequest,
  options: ReadinessFetchOptions = {},
): Promise<ReadinessProjection> {
  const headers: Record<string, string> = {};
  if (options.ownerToken) headers['X-Session-Token'] = options.ownerToken;
  return apiFetch<ReadinessProjection>('/dataset-readiness/preflight', {
    method: 'POST',
    body,
    headers,
    signal: options.signal,
    timeoutMs: 15000,
  });
}

export { API_BASE };
