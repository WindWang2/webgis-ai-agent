/**
 * 批量图册任务 API 客户端（atlas_job.v1）。
 *
 * 对应后端 `POST/GET /api/v1/atlas/jobs*`。提交是**异步 durable job**：
 * 与同步 vector-pdf 不同，不等待渲染 —— 轮询走统一任务中心
 *（lib/api/jobs，/tasks/jobs），本客户端只提供提交与图册详情（页级状态 +
 * 产物下载 URL）。普通交互与 Agent（export_atlas 工具）消费同一任务 API。
 */
import { apiFetch } from './transport';

/** atlas 分页策略（与同步 vector-pdf 的 AtlasRequestPolicy 同形，camelCase）。 */
export interface AtlasPolicyRequest {
  driver: 'frames' | 'category' | 'feature';
  layerId?: string;
  categoryProperty?: string;
  featuresPerPage?: number;
  pageBudget?: number;
  includeCover?: boolean;
  atlasTitle?: string;
  /** 网格分幅请求块（ADR-0327；snake_case 与后端 GridSheetingRequest 同形）。 */
  grid_sheeting?: AtlasGridSheetingRequest;
}

/** 网格分幅请求（键名与后端 GridSheetingRequest 一致；REST 契约 snake_case）。 */
export interface AtlasGridSheetingRequest {
  /** 请求范围 (W, S, E, N)，度；W≥E 视为跨 180° 经线（typed 400）。 */
  bbox_wgs84: [number, number, number, number];
  /** 目标比例尺分母（如 50000 = 1:50,000）。 */
  target_scale: number;
  page_width_mm: number;
  page_height_mm: number;
  /** 印刷边距（单侧毫米；缺省 10）。 */
  margin_mm?: number;
  /** 相邻图幅重叠率（0–0.2；缺省 0.05）。 */
  overlap_ratio?: number;
}

/** 提交响应回显的生效 grid 计划摘要（仅 grid 提交非 null）。 */
export interface AtlasGridSummary {
  rows: number;
  cols: number;
  sheet_count: number;
  projection: string;
  scale: number;
}

/** 单幅预览（几何 + 邻接；sheet_id/row/col/bounds/neighbors）。 */
export interface AtlasGridSheet {
  sheet_id: string;
  row: number;
  col: number;
  scale: number;
  bounds_wgs84: [number, number, number, number];
  neighbors: { n: string | null; s: string | null; e: string | null; w: string | null };
}

/** 网格分幅只读预览（POST /atlas/jobs/preview-grid；纯几何规划）。 */
export interface AtlasGridPreviewResponse {
  rows: number;
  cols: number;
  sheet_count: number;
  projection: string;
  scale: number;
  coverage_ok: boolean;
  disclosures: string[];
  sheets: AtlasGridSheet[];
}

export interface AtlasJobSubmitRequest {
  session_id: string;
  atlas: AtlasPolicyRequest;
  classification_scope?: 'shared' | 'local';
  target_dpi?: number;
  title?: string;
  simulated_data?: boolean;
}

/** 提交期 dry-run 预检摘要（纯规划，无渲染）。 */
export interface AtlasPlanSummary {
  page_count: number;
  cover: boolean;
  first_page_id: string;
  last_page_id: string;
  degradations: Array<{ code: string; detail: string }>;
}

export interface AtlasJobSubmitResponse {
  success: boolean;
  job_id: string;
  status: string;
  idempotent_reuse: boolean;
  message: string;
  plan: AtlasPlanSummary | null;
  poll_url: string;
  /** 生效 grid 计划摘要（ADR-0327；非网格提交为 null）。 */
  grid_summary: AtlasGridSummary | null;
}

/** 页级状态（JobView.page_status 与详情页同形）。 */
export interface AtlasPageStatus {
  page_id: string;
  title: string;
  page_number: number;
  status: 'rendered' | 'failed' | string;
  error: string | null;
}

export interface AtlasJobArtifacts {
  pdf: string | null;
  manifest: string | null;
  pdf_url: string | null;
  manifest_url: string | null;
  lineage_recorded?: boolean;
}

export interface AtlasJobDetailResponse {
  job: Record<string, unknown>;
  pages: AtlasPageStatus[];
  artifacts: AtlasJobArtifacts;
}

export async function submitAtlasJob(
  req: AtlasJobSubmitRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasJobSubmitResponse> {
  return apiFetch<AtlasJobSubmitResponse>('/api/v1/atlas/jobs', {
    method: 'POST',
    body: req,
    ownerToken: options.ownerToken ?? undefined,
    signal: options.signal,
    label: 'Atlas job submit API error',
  });
}

/** 网格分幅只读预览（纯几何规划，无 durable job；typed 400 同提交词表）。 */
export async function previewAtlasGrid(
  gridSheeting: AtlasGridSheetingRequest,
  options: { signal?: AbortSignal } = {},
): Promise<AtlasGridPreviewResponse> {
  return apiFetch<AtlasGridPreviewResponse>('/api/v1/atlas/jobs/preview-grid', {
    method: 'POST',
    body: { grid_sheeting: gridSheeting },
    signal: options.signal,
    label: 'Atlas grid preview API error',
  });
}

export async function getAtlasJob(
  jobId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasJobDetailResponse> {
  return apiFetch<AtlasJobDetailResponse>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Atlas job detail API error',
    },
  );
}
