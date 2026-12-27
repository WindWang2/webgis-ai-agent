/**
 * 批量生产工作台 API 客户端（GOAL-20261130-05 WP4b，batch_production）。
 *
 * 对应后端 `POST /api/v1/batch-runs/plan|submit`、`GET /api/v1/batch-runs/{job_id}*
 * 与 `POST /api/v1/batch-runs/{job_id}/children/{child_key}/retry`。
 *
 * 两段式语义：plan 是**零写入预检**（zero_write=true，仅规划不落任何运行
 * 副作用），submit 才创建 durable job；提交后的轮询/取消走统一任务中心
 *（lib/api/jobs，/tasks/jobs），本客户端只负责 batch 专属的计划 / 详情 /
 * child 分页 / child 重试。
 */
import { apiFetch } from './transport';
import type { JobView } from './jobs';

/** 显式清单模式：单个 child 的参数与输入绑定。 */
export interface BatchChildInput {
  key: string;
  param_values: Record<string, string | number | boolean>;
  input_bindings: Record<string, string>;
  labels?: Record<string, string>;
}

/** 轴模式：一个命名参数及其取值列表（cartesian / zip 展开）。 */
export interface BatchAxis {
  name: string;
  values: Array<string | number>;
}

/** 汇总字段声明（child 结果中要参与跨 child 汇总的数值字段）。 */
export interface BatchSummaryField {
  node_id: string;
  field: string;
  unit?: string;
}

export type BatchExpandMode = 'cartesian' | 'zip';
export type BatchFailurePolicy = 'continue_independent' | 'stop_on_fatal';

/** plan / submit 共用的请求体。 */
export interface BatchRunRequest {
  model_slug: string;
  project_id: string;
  source_session_id: string;
  version?: string;
  children?: BatchChildInput[];
  axes?: BatchAxis[];
  /** 共享输入绑定：axes 展开的每个 child 继承；显式 child 自身绑定优先。 */
  input_bindings?: Record<string, string>;
  expand_mode: BatchExpandMode;
  failure_policy: BatchFailurePolicy;
  /** 1–8；后端缺省 2。 */
  max_concurrency: number;
  /** 单 child 截止（秒，≤300）。 */
  deadline_per_child_s: number;
  summary_fields?: BatchSummaryField[];
  /** 区域互斥声明：true 才允许跨 child 求和。 */
  region_disjoint: boolean;
  /**
   * 预览确认绑定（F358，仅 submit 携带）：plan 响应的 fingerprint 与解析出的
   * package.version。服务端重算的计划与二者不一致即 409
   * （PLAN_FINGERPRINT_MISMATCH / PACKAGE_VERSION_CHANGED），要求重新预览确认。
   */
  plan_fingerprint?: string;
  package_version?: string;
}

export interface BatchPlanPackage {
  package_id: string;
  version: string;
  fingerprint: string;
  published: boolean;
}

export interface BatchPlanCounts {
  children: number;
  preview_truncated: boolean;
}

export interface BatchPlanBudget {
  max_concurrency: number;
  deadline_per_child_s: number;
  failure_policy: BatchFailurePolicy;
}

/** 数据需求行（state 是后端判定的封闭词表）。 */
export interface BatchDataDemand {
  role: string;
  node_id: string;
  state: 'satisfied' | 'not_searched' | 'not_available' | 'display_only' | 'unknown' | string;
  satisfied_children: number;
  not_available_children: number;
  not_searched_children: number;
  children_total: number;
}

export interface BatchChildPreview {
  key: string;
  param_values: Record<string, string | number | boolean>;
  labels: Record<string, string>;
  input_bindings: Record<string, string>;
  param_errors: string[];
  status: 'planned' | 'invalid' | string;
}

export interface BatchSummaryPlan {
  fields: Array<{ node_id: string; field: string; unit?: string }>;
  region_disjoint: boolean;
  cross_child_sum_allowed: boolean;
}

/** plan 响应（zero_write=true 恒成立：纯规划）。 */
export interface BatchPlanResponse {
  fingerprint: string;
  package: BatchPlanPackage;
  counts: BatchPlanCounts;
  budget: BatchPlanBudget;
  data_demand: BatchDataDemand[];
  children_preview: BatchChildPreview[];
  warnings: string[];
  summary_plan: BatchSummaryPlan;
  zero_write: boolean;
}

export interface BatchSubmitResponse {
  success: boolean;
  job_id: string;
  status: string;
  idempotent_reuse: boolean;
  plan_fingerprint: string;
  children_total: number;
  message: string;
  poll_url: string;
  cancel_url: string;
}

/** child 级状态行（≤50 条，安全摘要）。 */
export interface BatchChildStatusView {
  child_key: string;
  attempt: number;
  status: string;
  error_code: string | null;
  labels: Record<string, string>;
  instance_id: string | null;
  child_session: string | null;
  output_refs: string[];
  duration_ms: number | null;
}

export interface BatchRunCounts {
  succeeded: number;
  failed: number;
  cancelled: number;
  skipped: number;
  unknown: number;
}

export interface BatchSummaryTotalsEntry {
  sum: number | null;
  unit: string;
  children_counted: number;
  by_child: Record<string, number | null>;
}

/** 跨 child 汇总（null = 后端无法给出，见 totals_reason）。 */
export interface BatchRunSummary {
  rows: Array<{
    child_key: string;
    labels: Record<string, string>;
    status: string;
    metrics: Record<string, { value: number | null; unit: string; reason: string }>;
    error_code: string | null;
    instance_id: string | null;
    output_refs: string[];
  }>;
  counts: BatchRunCounts;
  totals: Record<string, BatchSummaryTotalsEntry>;
  /** "" | region_disjoint_false | children_not_all_measured */
  totals_reason: string;
  denominator_note: string;
}

/** GET /api/v1/batch-runs/{job_id}：运行详情（监控轮询目标）。 */
export interface BatchRunDetailResponse {
  /** 与任务中心同形的 JobView（kind=batch_production）。 */
  job: JobView;
  child_status: BatchChildStatusView[];
  children_total: number;
  counts: BatchRunCounts;
  batch_meta: Record<string, unknown>;
  /** child 重试后 rows/totals 可能仍是 attempt-1 证据（诚实 stale 标记）。 */
  summary_stale?: boolean;
  summary: BatchRunSummary | null;
  summary_ref: string | null;
  poll_url: string;
  cancel_url: string;
}

/** GET /api/v1/batch-runs/{job_id}/children 分页行。 */
export interface BatchChildRecord {
  instance_id: string;
  batch_child_key: string;
  status: string;
  error_code: string | null;
  session_id: string | null;
  package_id: string;
  package_version: string;
  created_at: string | null;
  terminal_at: string | null;
}

export interface BatchChildrenPageResponse {
  job_id: string;
  total_returned: number;
  /** 批次 child 实例行总数（含 attempt 链）。 */
  total?: number;
  page: number;
  limit: number;
  children: BatchChildRecord[];
}

export interface BatchChildRetryResponse {
  success: boolean;
  job_id: string;
  child_key: string;
  status: string;
  message: string;
  poll_url: string;
}

export async function planBatchRun(
  req: BatchRunRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<BatchPlanResponse> {
  return apiFetch<BatchPlanResponse>('/api/v1/batch-runs/plan', {
    method: 'POST',
    body: req,
    ownerToken: options.ownerToken ?? undefined,
    signal: options.signal,
    label: 'Batch plan API error',
  });
}

export async function submitBatchRun(
  req: BatchRunRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<BatchSubmitResponse> {
  return apiFetch<BatchSubmitResponse>('/api/v1/batch-runs/submit', {
    method: 'POST',
    body: req,
    ownerToken: options.ownerToken ?? undefined,
    signal: options.signal,
    label: 'Batch submit API error',
  });
}

export async function getBatchRun(
  jobId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<BatchRunDetailResponse> {
  return apiFetch<BatchRunDetailResponse>(
    `/api/v1/batch-runs/${encodeURIComponent(jobId)}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Batch run detail API error',
    },
  );
}

export async function listBatchRunChildren(
  jobId: string,
  options: {
    page?: number;
    limit?: number;
    childKey?: string;
    ownerToken?: string | null;
    signal?: AbortSignal;
  } = {},
): Promise<BatchChildrenPageResponse> {
  const params = new URLSearchParams();
  if (options.page) params.set('page', String(options.page));
  if (options.limit) params.set('limit', String(options.limit));
  if (options.childKey) params.set('child_key', options.childKey);
  const qs = params.toString();
  return apiFetch<BatchChildrenPageResponse>(
    `/api/v1/batch-runs/${encodeURIComponent(jobId)}/children${qs ? `?${qs}` : ''}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Batch children API error',
    },
  );
}

/**
 * 重试单个失败 child。父 job 仍活跃时后端 409（batch_still_active）——
 * UI 应只在父 job 终态后展示重试入口，仍需处理并发活跃的竞态回执。
 */
export async function retryBatchChild(
  jobId: string,
  childKey: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<BatchChildRetryResponse> {
  return apiFetch<BatchChildRetryResponse>(
    `/api/v1/batch-runs/${encodeURIComponent(jobId)}/children/${encodeURIComponent(childKey)}/retry`,
    {
      method: 'POST',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Batch child retry API error',
    },
  );
}
