/**
 * 年鉴与本地制图工作台 API 客户端（ADR-0340）。
 *
 * 对应后端 `/api/v1/yearbook/*`（目录 / 批量查询 / 地区 / 批量出图 /
 * 发布版本指针 / 回滚）。批量出图是**异步 durable job**：提交后轮询走
 * GET /yearbook/batch/{id}（结果内嵌每图产物引用 + QA 结果 + 审批态投影）。
 * 审批流四动作不在此重复 —— 复用 lib/api/atlas-jobs 的 approvals 客户端
 * （job_id 即 yearbook batch job 行 id，ADR-0338 审批流直接消费）。
 */
import { apiFetch } from './transport';

const LABEL = 'yearbook';

/** 指标目录条目（名称即查询 key）。 */
export interface YearbookIndicator {
  name: string;
  unit: string;
  dataset: 'township' | 'county_panel';
}

export interface YearbookIndicatorsResponse {
  available: boolean;
  datasets: Array<{
    dataset: 'township' | 'county_panel';
    label: string;
    years: number[];
    rows?: number | null;
    indicators: YearbookIndicator[];
  }>;
  total: number;
  q: string;
  note: string;
  error: string;
  correction_hint: string;
}

/** 批量查询行（township / county_panel 双形状，indicators 动态键）。 */
export interface YearbookRow {
  [key: string]: unknown;
  indicators?: Record<string, unknown>;
}

export interface YearbookQueryResponse {
  dataset: string;
  count: number;
  rows: YearbookRow[];
  truncated: boolean;
  note: string;
}

export interface YearbookRegion {
  adcode: string;
  province: string;
  city: string;
  name: string;
}

export interface YearbookRegionsResponse {
  available: boolean;
  dataset: string;
  count: number;
  regions: YearbookRegion[];
  truncated: boolean;
  error: string;
}

/** 批量出图提交（regions × indicators × 模板；帽在服务层）。 */
export interface YearbookBatchRequest {
  regions: string[];
  indicators: string[];
  template: 'choropleth' | 'share' | 'ranked';
  year?: number | null;
  region_level?: 'province' | 'city';
  title?: string;
}

export interface YearbookBatchSubmitResponse {
  success: boolean;
  job_id: string;
  status: string;
  idempotent_reuse: boolean;
  plan: { map_count: number; template: string; regions: number; indicators: number; year?: number | null; region_level: string };
  message: string;
  poll_url: string;
}

/** 逐图 QA 问题（code ∈ 后端 DISCLOSURE_CODES 闭词表）。 */
export interface YearbookQaIssue {
  code: string;
  severity: 'failure' | 'warning';
  detail: string;
  map_id: string;
}

export interface YearbookMapRecord {
  map_id: string;
  region: string;
  indicator: string;
  template: string;
  status: 'ok' | 'failed';
  artifact: string | null;
  download_url?: string;
  qa?: { map_id: string; template: string; passed: boolean; issues: YearbookQaIssue[] } | null;
  error_code?: string;
  error_detail?: string;
  shared_breaks?: boolean;
}

/** 年鉴 QA 报告（yearbook_qa_report.v1；与后端 qa_batch 同形）。 */
export interface YearbookQaReport {
  report_version: string;
  passed: boolean;
  maps: Array<{ map_id: string; template: string; passed: boolean; issues: YearbookQaIssue[] }>;
  summary: { total_maps: number; passed_maps: number; failure_issues: number; warning_issues: number };
}

/** 发布版本行（快照冻结；rollback_of = 血缘）。 */
export interface YearbookPublication {
  id: string;
  product_id: string;
  version: number;
  is_current: boolean;
  batch_job_id: number | null;
  title: string;
  status: string;
  snapshot: Record<string, unknown>;
  rollback_of: string | null;
  published_by: string | null;
  published_at: string;
  events: Array<Record<string, unknown>>;
}

export interface YearbookPublicationResponse {
  publication: YearbookPublication;
}

export interface YearbookApprovalEvent {
  action: string;
  actor: string | null;
  from_status: string | null;
  to_status: string | null;
  detail: string;
  created_at: string;
}

export interface YearbookBatchStatusResponse {
  job: {
    job_id: string;
    status: string;
    task_type: string;
    display_name: string | null;
    progress: number | null;
    created_at: string;
    completed_at: string;
  };
  result: {
    status: string;
    template: string;
    maps: YearbookMapRecord[];
    qa: Record<string, unknown> & { passed?: boolean };
    yearbook_qa: YearbookQaReport;
    index: { artifact: string | null; download_url: string | null; written: boolean };
  } | null;
  approval: { approval_status: string; events: YearbookApprovalEvent[] };
  publications: Array<{
    id: string;
    version: number;
    is_current: boolean;
    title: string;
    status: string;
    rollback_of: string | null;
    published_at: string;
  }>;
  poll_url: string;
  cancel_url: string;
}

export async function getYearbookIndicators(
  q = '',
  options: { signal?: AbortSignal } = {},
): Promise<YearbookIndicatorsResponse> {
  const qs = q ? `?q=${encodeURIComponent(q)}` : '';
  return apiFetch<YearbookIndicatorsResponse>(
    `/api/v1/yearbook/indicators${qs}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

export async function queryYearbook(
  params: { dataset?: string; region?: string; name?: string; year?: number | null; indicators?: string[]; limit?: number },
  options: { signal?: AbortSignal } = {},
): Promise<YearbookQueryResponse> {
  const search = new URLSearchParams();
  if (params.dataset) search.set('dataset', params.dataset);
  if (params.region) search.set('region', params.region);
  if (params.name) search.set('name', params.name);
  if (params.year != null) search.set('year', String(params.year));
  if (params.indicators?.length) search.set('indicators', params.indicators.join(','));
  if (params.limit) search.set('limit', String(params.limit));
  return apiFetch<YearbookQueryResponse>(
    `/api/v1/yearbook/query?${search.toString()}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

export async function searchYearbookRegions(
  q = '',
  dataset = 'county_panel',
  options: { signal?: AbortSignal } = {},
): Promise<YearbookRegionsResponse> {
  const search = new URLSearchParams({ dataset });
  if (q) search.set('q', q);
  return apiFetch<YearbookRegionsResponse>(
    `/api/v1/yearbook/regions?${search.toString()}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

export async function submitYearbookBatch(
  body: YearbookBatchRequest,
  options: { signal?: AbortSignal } = {},
): Promise<YearbookBatchSubmitResponse> {
  return apiFetch<YearbookBatchSubmitResponse>(
    '/api/v1/yearbook/batch',
    { method: 'POST', body, signal: options.signal, label: LABEL },
  );
}

export async function getYearbookBatch(
  jobId: string,
  options: { signal?: AbortSignal } = {},
): Promise<YearbookBatchStatusResponse> {
  return apiFetch<YearbookBatchStatusResponse>(
    `/api/v1/yearbook/batch/${encodeURIComponent(jobId)}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

export async function publishYearbookBatch(
  jobId: string,
  body: { title?: string; detail?: string } = {},
  options: { signal?: AbortSignal } = {},
): Promise<YearbookPublicationResponse> {
  return apiFetch<YearbookPublicationResponse>(
    `/api/v1/yearbook/batch/${encodeURIComponent(jobId)}/publish`,
    { method: 'POST', body, signal: options.signal, label: LABEL },
  );
}

export async function getYearbookPublication(
  publicationId: string,
  options: { signal?: AbortSignal } = {},
): Promise<YearbookPublicationResponse> {
  return apiFetch<YearbookPublicationResponse>(
    `/api/v1/yearbook/publications/${encodeURIComponent(publicationId)}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

export async function rollbackYearbookPublication(
  publicationId: string,
  body: { detail?: string } = {},
  options: { signal?: AbortSignal } = {},
): Promise<YearbookPublicationResponse> {
  return apiFetch<YearbookPublicationResponse>(
    `/api/v1/yearbook/publications/${encodeURIComponent(publicationId)}/rollback`,
    { method: 'POST', body, signal: options.signal, label: LABEL },
  );
}
