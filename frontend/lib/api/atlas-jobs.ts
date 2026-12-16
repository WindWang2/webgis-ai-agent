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
  /** 索引页放行（ADR-0330；成员页 ≥3 才生成，与 agent 工具同一判据）。 */
  includeIndex?: boolean;
  atlasTitle?: string;
  /** 网格分幅请求块（ADR-0327；snake_case 与后端 GridSheetingRequest 同形）。 */
  grid_sheeting?: AtlasGridSheetingRequest;
  /** 网格计划编辑操作序列（ADR-0330；与 grid_sheeting 成对，规划期依序重放）。 */
  grid_edits?: AtlasGridEditOp[];
  /** 走廊分幅请求块（ADR-0330；与 grid_sheeting 互斥，typed 400）。 */
  corridor_sheeting?: AtlasCorridorSheetingRequest;
  /** frame 级标注覆写（ADR-0333；键 = 图幅 id，值 {title?, subtitle?, note?}）。 */
  label_overrides?: Record<string, { title?: string; subtitle?: string; note?: string }>;
}

/** 网格计划编辑操作（闭合词表；与后端 GridPlanEditOp 同形）。 */
export interface AtlasGridEditOp {
  kind: 'merge_cells' | 'split_cell' | 'rename_sheet' | 'disable_cell';
  /** merge_cells：参与合并的图幅 id（≥2）。 */
  ids?: string[];
  /** split_cell / rename_sheet / disable_cell 的目标图幅 id。 */
  id?: string;
  /** split_cell：二分轴向（x = 东西分、y = 南北分）。 */
  direction?: 'x' | 'y';
  /** rename_sheet：新图幅 id（2–16 字符）。 */
  new_id?: string;
}

/** 走廊分幅请求（键名与后端 CorridorSheetingRequest 一致；REST 契约 snake_case）。 */
export interface AtlasCorridorSheetingRequest {
  /** 中心线折点 (lon, lat)，度（WGS84）；2–200 点（与后端词表同界）。 */
  centerline: Array<[number, number]>;
  /** 走廊宽度（米）。 */
  width_m: number;
  target_scale: number;
  page_width_mm: number;
  page_height_mm: number;
  /** 印刷边距（单侧毫米；缺省 10）。 */
  margin_mm?: number;
  /** 相邻图幅重叠率（0–0.2；缺省 0.05）。 */
  overlap_ratio?: number;
  /** 分幅范围多边形（ADR-0333；WGS84 顶点 3..200，bbox 必须等于其包络）。 */
  polygon_wgs84?: Array<[number, number]>;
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
  /** 分幅范围多边形（ADR-0333；WGS84 顶点 3..200，bbox 必须等于其包络）。 */
  polygon_wgs84?: Array<[number, number]>;
}

/** 提交响应回显的生效 grid 计划摘要（仅 grid 提交非 null；走廊附 total_length_m）。 */
export interface AtlasGridSummary {
  /** 分幅模式（ADR-0330；缺省 grid —— 旧响应无该键时按 grid 解释）。 */
  mode?: 'grid' | 'corridor';
  rows: number;
  cols: number;
  sheet_count: number;
  projection: string;
  scale: number;
  /** 走廊中心线测地总长（米；仅 corridor）。 */
  total_length_m?: number;
}

/** 单幅预览（几何 + 邻接；sheet_id/row/col/bounds/neighbors）。 */
export interface AtlasGridSheet {
  sheet_id: string;
  row: number;
  col: number;
  scale: number;
  bounds_wgs84: [number, number, number, number];
  neighbors: { n: string | null; s: string | null; e: string | null; w: string | null };
  /** 禁用格（ADR-0330；编辑后计划示意 —— true = 不出成员页）。 */
  disabled?: boolean;
  /** 轴线方位角（度，北顺时针；仅走廊图幅）。 */
  bearing_deg?: number | null;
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
  /** 分幅计划快照（WP4 交互式索引图；非分幅提交/旧 job 为 null）。 */
  index_map_source: AtlasIndexMapSourceWire | null;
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

/** 出版预检单项（id 闭合词表见 PREFLIGHT_CHECK_IDS；status 三态）。 */
export type AtlasPreflightCheckId =
  | 'fonts_available'
  | 'page_budget_ok'
  | 'dem_available'
  | 'index_page_request_valid'
  | 'sheeting_mutual_exclusion'
  | 'sheet_count_within_cap';

export interface AtlasPreflightCheck {
  id: AtlasPreflightCheckId;
  status: 'ok' | 'failed' | 'not_applicable';
  detail: string;
}

/** 出版预检响应（POST /atlas/jobs/preflight；200 恒 —— 失败在 checks 里）。 */
export interface AtlasPreflightResponse {
  success: boolean;
  ok: boolean;
  checks: AtlasPreflightCheck[];
}

/** 出版预检（ADR-0333 WP4；与提交同请求形状、同策略校验面）。 */
export async function runAtlasPreflight(
  req: AtlasJobSubmitRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasPreflightResponse> {
  return apiFetch<AtlasPreflightResponse>('/api/v1/atlas/jobs/preflight', {
    method: 'POST',
    body: req,
    ownerToken: options.ownerToken ?? undefined,
    signal: options.signal,
    label: 'Atlas preflight API error',
  });
}

/** 走廊分幅只读预览（ADR-0330；响应形状与网格预览同构，逐幅含 bearing_deg）。 */
export async function previewAtlasCorridor(
  corridorSheeting: AtlasCorridorSheetingRequest,
  options: { signal?: AbortSignal } = {},
): Promise<AtlasGridPreviewResponse> {
  return apiFetch<AtlasGridPreviewResponse>(
    '/api/v1/atlas/jobs/preview-corridor',
    {
      method: 'POST',
      body: { grid_sheeting: corridorSheeting },
      signal: options.signal,
      label: 'Atlas corridor preview API error',
    },
  );
}

/** 索引图独立导出格式（ADR-0330 WP4）。 */
export type AtlasIndexMapFmt = 'png' | 'svg' | 'pdf';

export interface AtlasIndexMapResponse {
  success: boolean;
  job_id: string;
  fmt: AtlasIndexMapFmt;
  filename: string;
  url: string;
  lineage_recorded: boolean;
}

/** 索引图独立导出（job 完成后；渲染自 result_summary 计划快照）。 */
export async function exportAtlasIndexMap(
  jobId: string,
  fmt: AtlasIndexMapFmt,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasIndexMapResponse> {
  return apiFetch<AtlasIndexMapResponse>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/index-map`,
    {
      method: 'POST',
      body: { fmt },
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Atlas index map export API error',
    },
  );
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

// ── ADR-0336 WP4：交互式索引图数据面 ─────────────────────────────────

/** result_summary.index_map_source 计划快照 wire 形状（WP4 组件消费）。 */
export interface AtlasIndexMapSourceWire {
  mode: 'grid' | 'corridor';
  rows: number;
  cols: number;
  scale: number;
  sheets: Array<{
    sheet_id: string;
    row: number;
    col: number;
    bounds: [number, number, number, number];
    disabled: boolean;
    bearing_deg?: number | null;
    page_number?: number | null;
  }>;
}

// ── ADR-0336 WP2：计划版本对比 ───────────────────────────────────────

export interface AtlasPlanDiffResponse {
  success: boolean;
  diff: Record<string, unknown>;
}

/** 两版计划差异（compare.diff_runs 同风格 typed 投影；属主 404 / 自比 422 / 未完成 409）。 */
export async function diffAtlasJobPlans(
  jobId: string,
  peerJobId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasPlanDiffResponse> {
  return apiFetch<AtlasPlanDiffResponse>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/plan-diff?peer_job_id=${encodeURIComponent(peerJobId)}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Atlas plan diff API error',
    },
  );
}

// ── ADR-0336 WP3：QA 报告产品 ────────────────────────────────────────

export type AtlasQaReportFmt = 'json' | 'pdf';

export interface AtlasQaReportExportResponse {
  success: boolean;
  job_id: string;
  fmt: AtlasQaReportFmt;
  filename: string;
  url: string;
  qa_passed?: boolean | null;
  preflight_ok?: boolean | null;
  lineage_recorded: boolean;
}

/** 导出 QA 报告（8 门 + 预检 → JSON/PDF；产物进 generated_files 血缘）。 */
export async function exportAtlasQaReport(
  jobId: string,
  fmt: AtlasQaReportFmt,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasQaReportExportResponse> {
  return apiFetch<AtlasQaReportExportResponse>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/qa-report`,
    {
      method: 'POST',
      body: { fmt },
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Atlas QA report export API error',
    },
  );
}

// ── ADR-0336 WP1：图集模板 ───────────────────────────────────────────

export interface AtlasTemplateWire {
  id: string;
  name: string;
  description: string;
  policy: Record<string, unknown>;
  param_schema: Record<string, unknown> | null;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AtlasTemplateMutationResponse {
  success: boolean;
  template: AtlasTemplateWire;
}

export interface AtlasTemplateListResponse {
  success: boolean;
  templates: AtlasTemplateWire[];
}

export interface AtlasTemplateCreateRequest {
  name: string;
  description?: string;
  policy: Record<string, unknown>;
  param_schema?: Record<string, unknown> | null;
}

export interface AtlasTemplateApplyRequest {
  session_id: string;
  param_values?: Record<string, unknown>;
}

export interface AtlasTemplateApplyResponse {
  success: boolean;
  template_id: string;
  policy_resolved: Record<string, unknown>;
  plan: { page_count?: number } | null;
  grid_summary: AtlasGridSummary | null;
}

const TEMPLATES_LABEL = 'Atlas templates API error';

export async function saveAtlasTemplate(
  req: AtlasTemplateCreateRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateMutationResponse> {
  return apiFetch<AtlasTemplateMutationResponse>('/api/v1/atlas/templates', {
    method: 'POST',
    body: req,
    ownerToken: options.ownerToken ?? undefined,
    signal: options.signal,
    label: TEMPLATES_LABEL,
  });
}

export async function listAtlasTemplates(
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateListResponse> {
  return apiFetch<AtlasTemplateListResponse>('/api/v1/atlas/templates', {
    method: 'GET',
    ownerToken: options.ownerToken ?? undefined,
    signal: options.signal,
    label: TEMPLATES_LABEL,
  });
}

export async function getAtlasTemplate(
  templateId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateMutationResponse> {
  return apiFetch<AtlasTemplateMutationResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: TEMPLATES_LABEL,
    },
  );
}

export async function deleteAtlasTemplate(
  templateId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateMutationResponse> {
  return apiFetch<AtlasTemplateMutationResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}`,
    {
      method: 'DELETE',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: TEMPLATES_LABEL,
    },
  );
}

/** 从模板生成计划草稿（服务端 dry-run 纯规划；不建 job）。 */
export async function applyAtlasTemplate(
  templateId: string,
  req: AtlasTemplateApplyRequest,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateApplyResponse> {
  return apiFetch<AtlasTemplateApplyResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}/apply`,
    {
      method: 'POST',
      body: req,
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: TEMPLATES_LABEL,
    },
  );
}


// ── v5（ADR-0338 WP1/WP2/WP3/WP4）：版本化 / 市场 / 审批 / QA 对比 ──────


export interface AtlasTemplateV5Wire extends AtlasTemplateWire {
  lineage_id?: string | null;
  version?: number | null;
  is_latest?: boolean | null;
  change_note?: string;
  visibility?: string;
  status?: string;
  project_id?: string | null;
}

export interface AtlasTemplateVersionsResponse {
  success: boolean;
  lineage_id: string;
  templates?: never;
  versions: AtlasTemplateV5Wire[];
}

export interface AtlasTemplateMarketListResponse {
  success: boolean;
  project_id: string;
  templates: AtlasTemplateV5Wire[];
}

export interface AtlasApprovalEventWire {
  action: string;
  actor: string | null;
  from_status: string | null;
  to_status: string | null;
  detail: string;
  created_at: string;
}

export interface AtlasApprovalWire {
  job_id: string;
  approval_status: string;
  submitted_by?: string | null;
  submitted_at?: string;
  reviewed_by?: string | null;
  reviewed_at?: string;
  published_by?: string | null;
  published_at?: string;
  rejected_by?: string | null;
  rejected_at?: string;
  reject_reason?: string;
  events: AtlasApprovalEventWire[];
}

export interface AtlasApprovalResponse {
  success: boolean;
  approval: AtlasApprovalWire;
}

export interface AtlasQaGateChangeWire {
  field: string;
  label: string;
  value_old: boolean | null;
  value_new: boolean | null;
  applicable_old: boolean;
  applicable_new: boolean;
}

export interface AtlasQaDiffWire {
  report_version_old: string;
  report_version_new: string;
  passed_old: boolean | null;
  passed_new: boolean | null;
  violations_added: string[];
  violations_removed: string[];
  gates_changed: AtlasQaGateChangeWire[];
  preflight_ok_old: boolean | null;
  preflight_ok_new: boolean | null;
  preflight_status_changed: Array<{
    check_id: string;
    status_old: string | null;
    status_new: string | null;
  }>;
  pages_added: Array<{ page_id: string; page_number_new: number | null }>;
  pages_removed: Array<{ page_id: string; page_number_old: number | null }>;
  page_number_changed: Array<{
    page_id: string;
    page_number_old: number | null;
    page_number_new: number | null;
  }>;
}

const MARKET_LABEL = 'Atlas template market API error';

/** 版本族列表（ADR-0338 WP1；version 升序）。 */
export async function listAtlasTemplateVersions(
  templateId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateVersionsResponse> {
  return apiFetch<AtlasTemplateVersionsResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}/versions`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 新版本（族内 version=max+1；旧版只读保留）。 */
export async function createAtlasTemplateVersion(
  templateId: string,
  req: { policy: Record<string, unknown>; change_note?: string },
  options: { signal?: AbortSignal } = {},
): Promise<AtlasTemplateMutationResponse> {
  return apiFetch<AtlasTemplateMutationResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}/versions`,
    {
      method: 'POST',
      body: req,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 市场列表（订阅方项目视角；published；project/org 两域并集）。 */
export async function listAtlasMarketplace(
  projectId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasTemplateMarketListResponse> {
  const qs = `project_id=${encodeURIComponent(projectId)}`;
  return apiFetch<AtlasTemplateMarketListResponse>(
    `/api/v1/atlas/templates/marketplace?${qs}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 发布模板（draft→published；visibility ∈ project|org）。 */
export async function publishAtlasTemplate(
  templateId: string,
  req: { visibility: string; project_id?: string },
  options: { signal?: AbortSignal } = {},
): Promise<AtlasTemplateMutationResponse> {
  return apiFetch<AtlasTemplateMutationResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}/publish`,
    {
      method: 'POST',
      body: req,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 弃用模板（published→deprecated；整族）。 */
export async function deprecateAtlasTemplate(
  templateId: string,
  options: { signal?: AbortSignal } = {},
): Promise<AtlasTemplateListResponse> {
  return apiFetch<AtlasTemplateListResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}/deprecate`,
    {
      method: 'POST',
      body: {},
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 订阅（跨项目复制为私有新族 v1；可指定版本）。 */
export async function subscribeAtlasTemplate(
  templateId: string,
  req: { target_project_id: string; version?: number; name?: string },
  options: { signal?: AbortSignal } = {},
): Promise<AtlasTemplateMutationResponse> {
  return apiFetch<AtlasTemplateMutationResponse>(
    `/api/v1/atlas/templates/${encodeURIComponent(templateId)}/subscribe`,
    {
      method: 'POST',
      body: req,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 审批动作（submit/approve/reject/publish；非法转移 409 / 门禁 422）。 */
export async function actAtlasApproval(
  jobId: string,
  action: 'submit' | 'approve' | 'reject' | 'publish',
  req: { reason?: string; detail?: string; countersign_required?: number } = {},
  options: { signal?: AbortSignal } = {},
): Promise<AtlasApprovalResponse> {
  return apiFetch<AtlasApprovalResponse>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/approvals/${action}`,
    {
      method: 'POST',
      body: req,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 会签进度（ADR-0346 WP6：批准明细 + 委派台账 + 缺口）。 */
export interface AtlasCountersignWire {
  countersign_mode: boolean;
  domain: string;
  target_id: string;
  required_approvals: number;
  approval_count: number;
  outstanding: number;
  threshold_reached: boolean;
  approvals: Array<{
    reviewer: string;
    delegated_by: string | null;
    detail: string;
    created_at: string;
  }>;
  delegations: Array<{
    id: string;
    delegator: string;
    delegatee: string;
    reason: string;
    status: string;
    created_at: string;
    withdrawn_at: string;
    withdrawn_by: string | null;
  }>;
}

/** 会签进度（review 态轮询/加载面；单审批模式 countersign_mode=false）。 */
export async function getAtlasCountersign(
  jobId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<{ success: boolean; progress: AtlasCountersignWire }> {
  return apiFetch<{ success: boolean; progress: AtlasCountersignWire }>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/approvals/countersign`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 委派评审（ADR-0346 WP7：被委派方需 reviewer 资格；理由必填）。 */
export async function delegateAtlasApproval(
  jobId: string,
  req: { delegatee: string; reason: string },
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<{ success: boolean; delegation: AtlasCountersignWire['delegations'][number] }> {
  return apiFetch(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/approvals/delegations`,
    {
      method: 'POST',
      body: req,
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 撤回委派（active→withdrawn 行留账）。 */
export async function withdrawAtlasDelegation(
  jobId: string,
  delegationId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<{ success: boolean; delegation: AtlasCountersignWire['delegations'][number] }> {
  return apiFetch(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/approvals/delegations/${encodeURIComponent(delegationId)}`,
    {
      method: 'DELETE',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** 审批时间线（无审批行 = draft 空时间线）。 */
export async function getAtlasApproval(
  jobId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<AtlasApprovalResponse> {
  return apiFetch<AtlasApprovalResponse>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/approvals`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}

/** QA 报告对比（门结果 / 预检 / 图幅集合三维）。 */
export async function diffAtlasQaReports(
  jobId: string,
  peerJobId: string,
  options: { ownerToken?: string | null; signal?: AbortSignal } = {},
): Promise<{ success: boolean; diff: AtlasQaDiffWire }> {
  const qs = `peer_job_id=${encodeURIComponent(peerJobId)}`;
  return apiFetch<{ success: boolean; diff: AtlasQaDiffWire }>(
    `/api/v1/atlas/jobs/${encodeURIComponent(jobId)}/qa-report-diff?${qs}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: MARKET_LABEL,
    },
  );
}
