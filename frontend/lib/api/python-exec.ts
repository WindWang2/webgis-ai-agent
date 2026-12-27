/**
 * Python 执行工作台 API 客户端（ADR-0345 WP1-WP6 + ADR-0348 WP1-WP6）。
 *
 * 对应后端：
 * - POST /api/v1/sessions/{session_id}/python/runs            运行（?mode=async 立即返回 run_id）
 * - GET  /api/v1/sessions/{session_id}/python/runs             会话级运行历史（status/since/until 过滤）
 * - GET  /api/v1/sessions/{session_id}/python/runs/{run_id}    运行详情（有界摘要）
 * - GET  /api/v1/sessions/{session_id}/python/runs/{run_id}/state    变量与依赖（无对象本体）
 * - GET  /api/v1/sessions/{session_id}/python/runs/{run_id}/outputs   产物清单
 * - POST /api/v1/sessions/{session_id}/python/runs/{run_id}/cancel    取消（真中断）
 * - POST /api/v1/sessions/{session_id}/python/notebook/import         .ipynb 导入
 * - POST /api/v1/sessions/{session_id}/python/notebook/export         .ipynb 导出
 * - POST /api/v1/sessions/{session_id}/python/workflow                整条流另存为工作流
 * - GET  /api/v1/sessions/{session_id}/python/workspace             只读工作区文件树
 *
 * 鉴权与 transport 纪律照 batch-runs.ts：ownerToken → X-Session-Token，
 * 登录态自动 Bearer；错误为类型化 ApiError。
 */
import { apiFetch } from './transport';

/** 运行状态闭词表（后端 CHECK 兜底；queued = ADR-0348 异步排队态）。 */
export type PythonRunStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'timeout';

/** 输入引用（会话数据 ref / 上传 ID；服务端解析，拒绝越界路径）。 */
export interface PythonRunCreateRequest {
  code?: string;
  script_path?: string;
  save_as?: string;
  args?: string[];
  input_refs?: string[];
  timeout_s?: number;
  /** 环境声明单元格收集的 pip 风格声明行（WP4；只检查不安装）。 */
  env_requirements?: string[];
  /** ADR-0358 WP2：按该运行的环境锁校验当前环境（只读，不安装）。 */
  verify_env_lock_run_id?: string;
  /** ADR-0358 WP4：本次运行来自哪次历史运行的回放草稿（来源标注）。 */
  replay_of?: string;
}

/** 环境声明检查的单条未满足项（WP4 结构化披露面）。 */
export interface PythonEnvMissingItem {
  name: string;
  declared: string;
  /** missing | version_mismatch */
  reason: string;
  installed?: string | null;
}

/** 环境声明检查结果（ok=true 时 missing 为空）。 */
export interface PythonEnvCheck {
  ok: boolean;
  missing: PythonEnvMissingItem[];
}

export interface PythonStagedInput {
  ref_id: string;
  relative_path: string;
  source_kind: string;
  format: string;
  bytes: number;
  summary: string;
}

/** 产物投影（ExportedArtifact；download_url 为带签名短时引用）。 */
export interface PythonRunArtifact {
  workspace_path: string;
  filename: string;
  ref_id: string;
  download_url: string;
  media_type: string;
  bytes: number;
  geojson_ref?: string | null;
}

export interface PythonRunResultResponse {
  run_id: string;
  session_id: string;
  status: PythonRunStatus;
  mode?: string;
  ok: boolean;
  exit_code?: number | null;
  timed_out: boolean;
  duration_ms?: number | null;
  script: string;
  stdout: string;
  stderr: string;
  stdout_truncated: boolean;
  stderr_truncated: boolean;
  result_data?: unknown;
  /** 环境声明检查结果（WP4；仅 PYTHON_ENV_UNSATISFIED 时非空）。 */
  env_check?: PythonEnvCheck | null;
  staged_inputs: PythonStagedInput[];
  created_files: string[];
  modified_files: string[];
  artifacts: PythonRunArtifact[];
  geojson_refs: string[];
  result_images?: Array<{ type: string; mimeType: string; data: string }>;
  error_code?: string | null;
  error_message?: string | null;
  correction_hint?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
}

export interface PythonRunDetail {
  run_id: string;
  session_id: string;
  status: PythonRunStatus;
  mode?: string;
  script_label: string;
  code_sha256: string;
  code_bytes: number;
  input_refs: string[];
  /** 输入与文件投影（WP1：异步轮询与同步同一口径）。 */
  staged_inputs?: PythonStagedInput[];
  created_files?: string[];
  modified_files?: string[];
  exit_code?: number | null;
  duration_ms?: number | null;
  stdout_summary?: string | null;
  stderr_summary?: string | null;
  stdout_truncated: boolean;
  stderr_truncated: boolean;
  error_code?: string | null;
  error_message?: string | null;
  correction_hint?: string | null;
  result_data?: unknown;
  result_images?: Array<{ type: string; mimeType: string; data: string }>;
  /** 环境锁（ADR-0358 WP2：实际导入包 + 固化版本；可查看 / 复制）。 */
  env_lock?: PythonEnvLock | null;
  /** 提交时的环境声明原文（ADR-0358 WP4 回放数据面）。 */
  env_requirements?: string[];
  /** 回放来源运行（ADR-0358 WP4：经回放草稿提交的运行回指来源）。 */
  replay_of_run_id?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
}

/** 环境锁（ADR-0358 WP2：可复现的「实际导入第三方包 + 版本」固化）。 */
export interface PythonEnvLock {
  generated_at: string;
  packages: Array<{ name: string; version?: string | null }>;
}

/** 环境锁生成响应（POST …/runs/{run_id}/env-lock）。 */
export interface PythonEnvLockResponse {
  run_id: string;
  session_id: string;
  env_lock: PythonEnvLock;
  package_count: number;
}

/** 运行对比响应（ADR-0358 WP3：added = 仅 target 有 / removed = 仅 source 有）。 */
export interface PythonRunCompareResponse {
  source_run_id: string;
  target_run_id: string;
  script: {
    same: boolean;
    source_sha256: string;
    target_sha256: string;
    source_bytes: number;
    target_bytes: number;
    source_label: string;
    target_label: string;
  };
  input_refs: { added: string[]; removed: string[] };
  artifacts: { added: string[]; removed: string[] };
  variables: {
    added: string[];
    removed: string[];
    type_changed: Array<{ name: string; source_type: string; target_type: string }>;
  };
  packages: {
    added: Array<{ name: string; version: string }>;
    removed: Array<{ name: string; version: string }>;
    version_changed: Array<{ name: string; source_version: string; target_version: string }>;
  };
  duration_ms: { source: number | null; target: number | null; delta: number | null };
  status: { source: string; target: string };
}

/** 回放草稿（ADR-0358 WP4：只读；inline 运行 code_available=false 诚实缺席）。 */
export interface PythonRunReplayDraft {
  source_run_id: string;
  session_id: string;
  code?: string | null;
  code_available: boolean;
  code_source: 'workspace_script' | 'workspace_script_drifted'
    | 'workspace_script_missing' | 'workspace_script_too_large'
    | 'workspace_script_hardlink' | 'workspace_script_unreadable'
    | 'inline_unretained';
  script_path?: string | null;
  input_refs: string[];
  env_requirements: string[];
  replay_of: string;
  source_status: string;
  source_script_label: string;
  source_sha256: string;
}

/** 依赖图预览（ADR-0358 WP5：另存工作流将生成的步骤与依赖边，只读）。 */
export interface PythonFlowGraphPreview {
  nodes: Array<{ step_id: string; label: string; bound_variables: string[]; dependencies: string[] }>;
  edges: Array<{ from_step: string; to_step: string; variables: string[] }>;
  warnings: Array<Record<string, string>>;
}

export interface PythonRunHistoryResponse {
  session_id: string;
  items: PythonRunDetail[];
  truncated: boolean;
}

export interface PythonRunOutputsResponse {
  run_id: string;
  session_id: string;
  status: PythonRunStatus;
  artifacts: PythonRunArtifact[];
  geojson_refs: string[];
  created_files: string[];
  modified_files: string[];
}

export interface PythonWorkspaceFile {
  path: string;
  bytes: number;
  modified_at: string;
}

export interface PythonWorkspaceResponse {
  session_id: string;
  files: PythonWorkspaceFile[];
  total_bytes: number;
  truncated: boolean;
}

export interface PythonRunCancelResponse {
  run_id: string;
  status: PythonRunStatus;
  cancelled: boolean;
  reason_code?: string | null;
  message: string;
}

/** 异步受理响应（ADR-0348 WP1：立即返回，轮询 detail 获知终态）。 */
export interface PythonRunAccepted {
  run_id: string;
  session_id: string;
  status: 'queued';
  mode: 'async';
  queue_position: number;
  created_at?: string | null;
}

/** 运行后变量清单条目（只有名称 / 类型 / 大小摘要 —— 无对象本体）。 */
export interface PythonStateVariable {
  name: string;
  type: string;
  bytes?: number | null;
  length?: number | null;
}

/** 运行中成功导入的第三方包（version 缺席 = 元数据不可得）。 */
export interface PythonStatePackage {
  name: string;
  version?: string | null;
}

/** GET …/runs/{run_id}/state 响应（WP4 变量与依赖面板数据面）。 */
export interface PythonRunStateResponse {
  run_id: string;
  session_id: string;
  status: PythonRunStatus;
  available: boolean;
  variables: PythonStateVariable[];
  packages: PythonStatePackage[];
  declared_imports: string[];
  missing_packages: string[];
}

/** Notebook 单元格草稿（kind ∈ code|note；note = 说明块，不执行）。 */
export interface PythonNotebookCell {
  kind: 'code' | 'note';
  code: string;
}

export interface PythonNotebookImportResponse {
  cells: PythonNotebookCell[];
  ignored_output_cells: number;
  note_cells: number;
  hints: string[];
}

export interface PythonNotebookExportResponse {
  notebook: Record<string, unknown>;
}

/** 整条流另存为工作流的响应（WP5：步骤 + 依赖边投影）。 */
export interface PythonFlowWorkflowResponse {
  workflow_id: string;
  project_id: string;
  name: string;
  fingerprint: string;
  steps: Array<{ step_id: string; dependencies: string[]; bound_variables: string[] }>;
  warnings: Array<Record<string, string>>;
}

/** 产物出版请求（WP5：转发既有出版链，显式 confirm）。 */
export interface PythonArtifactPublishRequest {
  ref_id: string;
  title?: string;
  confirm: boolean;
  license?: string;
  attribution?: string;
  purpose?: string;
}

/** 产物出版响应（既有出版链的受理投影；物化由 durable job 完成）。 */
export interface PythonArtifactPublishResponse {
  run_id: string;
  ref_id: string;
  publication_id: string;
  product_id: string;
  version: number;
  status: string;
  title: string;
  job: Record<string, unknown>;
}

type CommonOptions = { ownerToken?: string | null; signal?: AbortSignal };

/**
 * 运行一段 Python。mode=sync（默认）：等待终态（超时预算 150s ≥ 沙箱上限
 * 120s）；mode=async：立即返回受理（run_id + 排队位），由调用方轮询。
 */
export async function createPythonRun(
  sessionId: string,
  req: PythonRunCreateRequest,
  options: CommonOptions & { mode?: 'sync' | 'async' } = {},
): Promise<PythonRunResultResponse | PythonRunAccepted> {
  const qs = options.mode === 'async' ? '?mode=async' : '';
  return apiFetch<PythonRunResultResponse | PythonRunAccepted>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs${qs}`,
    {
      method: 'POST',
      body: req,
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      timeoutMs: options.mode === 'async' ? 30_000 : 150_000,
      label: 'Python run API error',
    },
  );
}

/** 异步运行是否已受理（区分同步终态与异步受理两种返回形状）。 */
export function isRunAccepted(
  res: PythonRunResultResponse | PythonRunAccepted,
): res is PythonRunAccepted {
  return (res as PythonRunAccepted).mode === 'async'
    && (res as PythonRunAccepted).status === 'queued';
}

/** 会话级运行历史（新→旧；200 条帽；ADR-0348 WP6 status/since/until 过滤）。 */
export async function listPythonRuns(
  sessionId: string,
  options: CommonOptions & {
    limit?: number;
    status?: string;
    since?: string;
    until?: string;
    /** 与 until 组成 (created_at, id) 严格开区间 keyset 游标（R4 F194）。 */
    until_id?: string;
  } = {},
): Promise<PythonRunHistoryResponse> {
  const params = new URLSearchParams();
  if (options.limit) params.set('limit', String(options.limit));
  if (options.status) params.set('status', options.status);
  if (options.since) params.set('since', options.since);
  if (options.until) params.set('until', options.until);
  if (options.until_id) params.set('until_id', options.until_id);
  const qs = params.toString();
  return apiFetch<PythonRunHistoryResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs${qs ? `?${qs}` : ''}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run history API error',
    },
  );
}

/** 运行详情（stdout/stderr 有界摘要 + 脱敏公开错误）。 */
export async function getPythonRun(
  sessionId: string,
  runId: string,
  options: CommonOptions = {},
): Promise<PythonRunDetail> {
  return apiFetch<PythonRunDetail>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run detail API error',
    },
  );
}

/** 运行产物清单（入库 / 上图接线）。 */
export async function getPythonRunOutputs(
  sessionId: string,
  runId: string,
  options: CommonOptions = {},
): Promise<PythonRunOutputsResponse> {
  return apiFetch<PythonRunOutputsResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}/outputs`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run outputs API error',
    },
  );
}

/** 取消一次运行（同步模型下尽力而为；终态 → 409）。 */
export async function cancelPythonRun(
  sessionId: string,
  runId: string,
  options: CommonOptions = {},
): Promise<PythonRunCancelResponse> {
  return apiFetch<PythonRunCancelResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}/cancel`,
    {
      method: 'POST',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run cancel API error',
    },
  );
}

/** 只读工作区文件树（200 条帽）。 */
export async function getPythonWorkspace(
  sessionId: string,
  options: CommonOptions & { subdir?: string } = {},
): Promise<PythonWorkspaceResponse> {
  const qs = options.subdir ? `?subdir=${encodeURIComponent(options.subdir)}` : '';
  return apiFetch<PythonWorkspaceResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/workspace${qs}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python workspace API error',
    },
  );
}

/** 运行后变量与依赖面板数据（WP4；只有摘要，无对象本体）。 */
export async function getPythonRunState(
  sessionId: string,
  runId: string,
  options: CommonOptions = {},
): Promise<PythonRunStateResponse> {
  return apiFetch<PythonRunStateResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}/state`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run state API error',
    },
  );
}

/** 导入 .ipynb（WP3：code 单元 → 单元格，markdown/raw → 说明块，输出忽略并提示）。 */
export async function importPythonNotebook(
  sessionId: string,
  notebook: Record<string, unknown>,
  options: CommonOptions = {},
): Promise<PythonNotebookImportResponse> {
  return apiFetch<PythonNotebookImportResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/notebook/import`,
    {
      method: 'POST',
      body: { notebook },
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python notebook import API error',
    },
  );
}

/** 导出 .ipynb（WP3：合法 nbformat 4.5，code 单元输出占位）。 */
export async function exportPythonNotebook(
  sessionId: string,
  cells: PythonNotebookCell[],
  options: CommonOptions & { title?: string } = {},
): Promise<PythonNotebookExportResponse> {
  return apiFetch<PythonNotebookExportResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/notebook/export`,
    {
      method: 'POST',
      body: { cells, title: options.title },
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python notebook export API error',
    },
  );
}

/** 整条单元格流另存为工作流（WP5；跨格内存变量依赖会被后端 typed 拒绝——R4 F162）。 */
export async function savePythonFlowWorkflow(
  sessionId: string,
  req: { project_id: string; name?: string; cells: PythonNotebookCell[] },
  options: CommonOptions = {},
): Promise<PythonFlowWorkflowResponse> {
  return apiFetch<PythonFlowWorkflowResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/workflow`,
    {
      method: 'POST',
      body: req,
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python flow workflow API error',
    },
  );
}

/** 产物直接出版（WP5：走既有出版链 —— draft + durable publish job + 血缘）。 */
export async function publishPythonRunArtifact(
  sessionId: string,
  runId: string,
  req: PythonArtifactPublishRequest,
  options: CommonOptions = {},
): Promise<PythonArtifactPublishResponse> {
  return apiFetch<PythonArtifactPublishResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}/publish`,
    {
      method: 'POST',
      body: req,
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python artifact publish API error',
    },
  );
}

/** 生成环境锁（ADR-0358 WP2：从本次运行实际导入的第三方包固化；不安装）。 */
export async function generatePythonRunEnvLock(
  sessionId: string,
  runId: string,
  options: CommonOptions = {},
): Promise<PythonEnvLockResponse> {
  return apiFetch<PythonEnvLockResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}/env-lock`,
    {
      method: 'POST',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python env lock API error',
    },
  );
}

/** 两次运行对比（ADR-0358 WP3：脚本指纹 / 输入 / 产物 / 变量 / 包 / 耗时）。 */
export async function comparePythonRuns(
  sessionId: string,
  sourceRunId: string,
  targetRunId: string,
  options: CommonOptions = {},
): Promise<PythonRunCompareResponse> {
  return apiFetch<PythonRunCompareResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(sourceRunId)}/compare/${encodeURIComponent(targetRunId)}`,
    {
      method: 'GET',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run compare API error',
    },
  );
}

/** 回放历史运行为只读草稿（ADR-0358 WP4：不建行、不执行）。 */
export async function replayPythonRun(
  sessionId: string,
  runId: string,
  options: CommonOptions = {},
): Promise<PythonRunReplayDraft> {
  return apiFetch<PythonRunReplayDraft>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs/${encodeURIComponent(runId)}/replay`,
    {
      method: 'POST',
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python run replay API error',
    },
  );
}

/** 单元格流依赖图预览（ADR-0358 WP5：与另存工作流同一推导，只读）。 */
export async function previewPythonFlowGraph(
  sessionId: string,
  cells: PythonNotebookCell[],
  options: CommonOptions = {},
): Promise<PythonFlowGraphPreview> {
  return apiFetch<PythonFlowGraphPreview>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/workflow/preview`,
    {
      method: 'POST',
      body: { cells },
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      label: 'Python flow preview API error',
    },
  );
}
