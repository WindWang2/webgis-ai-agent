/**
 * Task Data Supply frontend client（GOAL-20261126-02 WP4）.
 *
 * 与 agent 工具面共用后端 service（/api/v1/task-data-supply）。响应全部有界
 * （覆盖矩阵 ≤7 行/角色、候选 ≤12 条）；错误走共享 transport 的类型化通道。
 */

import { apiFetch } from './transport';

const LABEL = 'TaskDataSupply API error';

export interface TaskDataSupplyRequestOptions {
  ownerToken?: string | null;
  signal?: AbortSignal;
}

export interface CoverageGap {
  dimension: string;
  detail: string;
  code?: string;
  field?: string;
}

export interface CoverageEvaluation {
  role: string;
  candidate_id: string;
  verdict: 'full' | 'partial' | 'declared_only' | 'none' | 'unknown' | string;
  spatial_ratio: number | null;
  temporal_verdict: string;
  gaps: CoverageGap[];
  disclosures: string[];
  completeness: string;
  fit_for_methods: Record<string, boolean>;
  numeric_stats_qualified: boolean;
  license_disclosed: boolean;
  candidate_key?: string;
  ranking_factors?: Record<string, unknown>;
}

export interface RoleCoverage {
  role: string;
  evaluations: CoverageEvaluation[];
  unknown_reasons: string[];
  combined_coverage_ratio: number | null;
  combined_coverage_note: string;
}

export interface CoverageMatrix {
  roles: RoleCoverage[];
  method_notes: string[];
}

export interface SupplyAlternative {
  kind: string;
  note: string;
}

export interface FetchEvidence {
  query_fingerprint?: string;
  response_bytes?: number;
  fetched_bbox?: number[];
  content_sha256?: string;
  rows_fetched?: number;
  rows_returned?: number;
  capability_snapshot?: Record<string, unknown>;
  pages_read?: number;
  bytes_read?: number;
  pagination_strategy?: string;
  pagination_complete?: boolean;
  pagination_stop_reason?: string;
  version_drift_detected?: boolean;
  version_note?: string;
  verification?: Record<string, unknown>;
}

export interface SupplyStep {
  role: string;
  action: string;
  candidate_id: string;
  channel: string;
  ads_request: Record<string, unknown>;
  cost_estimate: Record<string, number | null>;
  alternatives: SupplyAlternative[];
  disclosures: string[];
  numeric_stats_qualified: boolean;
  outcome: string;
  receipt_ref: string;
  rows_written: number | null;
  user_choice: string;
  coverage_ratio: number | null;
  coverage_verdict: string;
  accepted_gap: boolean;
  dedup_key: string;
  step_fp: string;
  fetch_evidence: FetchEvidence;
}

export interface SupplyPlan {
  plan_id: string;
  state: string;
  budget_status: string;
  budget_max_bytes: number | null;
  estimated_total_bytes: number | null;
  budget_acknowledged: boolean;
  requirement_id: string;
  job_id: string;
  job_attempt: number;
  job_status: string;
  last_error: string;
  parent_plan_id: string;
  parent_receipt_ref: string;
  repair_depth: number;
  repair_roles: string[];
  steps: SupplyStep[];
}

export interface ScopeRequest {
  session_id: string;
  place?: string;
  bbox?: number[] | null;
  time_range?: string[] | null;
  roles: string[];
  keyword?: string;
  budget_max_bytes?: number | null;
  choices?: Record<string, string>;
  previous_plan_id?: string | null;
  repair_of_plan_id?: string | null;
}

export interface CoverageResponse {
  success: boolean;
  requirement_id: string;
  missing_obligations: Array<Record<string, unknown>>;
  coverage: CoverageMatrix;
  discovery_meta: Record<string, unknown>;
}

export interface PlanDiff {
  requirement_changed: boolean;
  budget_changed: boolean;
  reusable_roles: string[];
  invalidated_roles: string[];
  added_roles: string[];
  removed_roles: string[];
}

export interface PlanResponse {
  success: boolean;
  plan: SupplyPlan;
  plan_diff?: PlanDiff | null;
  storage_mode: string;
  discovery_meta: Record<string, unknown>;
}

export interface ListPlansResponse {
  success: boolean;
  plan_ids: string[];
  storage_mode: string;
}

export interface GetPlanResponse {
  success: boolean;
  plan: SupplyPlan;
  storage_mode: string;
}

export interface CancelPlanResponse {
  success: boolean;
  plan: SupplyPlan | null;
}

export interface ExecuteResult {
  role: string;
  outcome: string;
  receipt_ref?: string;
  rows?: number | null;
  code?: string;
  error?: string;
  persistence_error?: string;
  late_receipt_ref?: string;
  fetch_evidence?: FetchEvidence;
}

export interface ExecuteResponse {
  success: boolean;
  plan_id: string;
  plan_state: string;
  job_id?: string | null;
  job_status?: string;
  job_attempt?: number;
  results: ExecuteResult[];
  skipped?: Array<{
    role: string;
    outcome: string;
    receipt_ref?: string;
    fetch_evidence?: FetchEvidence;
  }>;
  plan: SupplyPlan;
}

export interface AnalysisReturn {
  schema: string;
  plan_id: string;
  requirement_id: string;
  parent_receipt_ref: string;
  supply_ready: boolean;
  analysis_ready: boolean;
  partial_ready: boolean;
  roles: Array<{
    role: string;
    status: 'ready' | 'partial' | 'missing';
    outcome: string;
    receipt_ref: string;
    rows_written: number | null;
    coverage_verdict: string;
    accepted_gap: boolean;
    numeric_stats_qualified: boolean;
    fetch_evidence: FetchEvidence;
    gaps: Array<{ role: string; code: string }>;
  }>;
  typed_gaps: Array<{ role: string; code: string }>;
  workflow_bindings: Array<{ role: string; result: Record<string, unknown> }>;
}

export interface AnalysisReturnResponse {
  success: boolean;
  return: AnalysisReturn;
}

/** 任务覆盖评估（需求 × 候选 → 覆盖矩阵）。 */
export async function compareTaskCoverage(
  req: ScopeRequest,
  opts: TaskDataSupplyRequestOptions = {},
): Promise<CoverageResponse> {
  return apiFetch<CoverageResponse>('/api/v1/task-data-supply/coverage', {
    method: 'POST',
    body: JSON.stringify(req),
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : {}),
    },
    signal: opts.signal,
    label: LABEL,
  });
}

/** 构建受预算供给计划（存会话 store）。 */
export async function createSupplyPlan(
  req: ScopeRequest,
  opts: TaskDataSupplyRequestOptions = {},
): Promise<PlanResponse> {
  return apiFetch<PlanResponse>('/api/v1/task-data-supply/plans', {
    method: 'POST',
    body: JSON.stringify(req),
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : {}),
    },
    signal: opts.signal,
    label: LABEL,
  });
}

/** 执行已批准计划步骤（显式 approved）。 */
export async function executeSupplyPlan(
  planId: string,
  sessionId: string,
  approved: boolean,
  roles: string[] = [],
  opts: TaskDataSupplyRequestOptions = {},
): Promise<ExecuteResponse> {
  return apiFetch<ExecuteResponse>(
    `/api/v1/task-data-supply/plans/${encodeURIComponent(planId)}/execute?session_id=${encodeURIComponent(sessionId)}`,
    {
      method: 'POST',
      body: JSON.stringify({ approved, roles }),
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        ...(opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : {}),
      },
      signal: opts.signal,
      label: LABEL,
    },
  );
}

/** 计划状态查询。 */
export async function getSupplyPlan(
  planId: string,
  sessionId: string,
  opts: TaskDataSupplyRequestOptions = {},
): Promise<GetPlanResponse> {
  return apiFetch<GetPlanResponse>(
    `/api/v1/task-data-supply/plans/${encodeURIComponent(planId)}?session_id=${encodeURIComponent(sessionId)}`,
    {
      credentials: 'include',
      headers: opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : undefined,
      signal: opts.signal,
      label: LABEL,
    },
  );
}

/** 将真实供给 refs/证据回流分析链；部分结果保持显式。 */
export async function returnSupplyToAnalysis(
  planId: string,
  sessionId: string,
  bindWorkflow = false,
  opts: TaskDataSupplyRequestOptions = {},
): Promise<AnalysisReturnResponse> {
  return apiFetch<AnalysisReturnResponse>(
    `/api/v1/task-data-supply/plans/${encodeURIComponent(planId)}/analysis-return?session_id=${encodeURIComponent(sessionId)}`,
    {
      method: 'POST',
      body: JSON.stringify({ bind_workflow: bindWorkflow }),
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        ...(opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : {}),
      },
      signal: opts.signal,
      label: LABEL,
    },
  );
}

/** 列出当前会话可恢复的计划（按存储顺序，最后一个为最近计划）。 */
export async function listSupplyPlans(
  sessionId: string,
  opts: TaskDataSupplyRequestOptions = {},
): Promise<ListPlansResponse> {
  return apiFetch<ListPlansResponse>(
    `/api/v1/task-data-supply/plans?session_id=${encodeURIComponent(sessionId)}`,
    {
      credentials: 'include',
      headers: opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : undefined,
      signal: opts.signal,
      label: LABEL,
    },
  );
}

/** 取消计划；已完成/部分完成步骤的回执保留。 */
export async function cancelSupplyPlan(
  planId: string,
  sessionId: string,
  opts: TaskDataSupplyRequestOptions = {},
): Promise<CancelPlanResponse> {
  return apiFetch<CancelPlanResponse>(
    `/api/v1/task-data-supply/plans/${encodeURIComponent(planId)}/cancel?session_id=${encodeURIComponent(sessionId)}`,
    {
      method: 'POST',
      credentials: 'include',
      headers: opts.ownerToken ? { 'X-Session-Token': opts.ownerToken } : undefined,
      signal: opts.signal,
      label: LABEL,
    },
  );
}
