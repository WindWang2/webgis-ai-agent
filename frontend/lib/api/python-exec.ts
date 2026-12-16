/**
 * Python 执行工作台 API 客户端（ADR-0345 WP1-WP6，python_exec_runs）。
 *
 * 对应后端：
 * - POST /api/v1/sessions/{session_id}/python/runs            运行（同步等待终态，沙箱 ≤120s）
 * - GET  /api/v1/sessions/{session_id}/python/runs             会话级运行历史
 * - GET  /api/v1/sessions/{session_id}/python/runs/{run_id}    运行详情（有界摘要）
 * - GET  /api/v1/sessions/{session_id}/python/runs/{run_id}/outputs   产物清单
 * - POST /api/v1/sessions/{session_id}/python/runs/{run_id}/cancel    取消（尽力而为）
 * - GET  /api/v1/sessions/{session_id}/python/workspace             只读工作区文件树
 *
 * 鉴权与 transport 纪律照 batch-runs.ts：ownerToken → X-Session-Token，
 * 登录态自动 Bearer；错误为类型化 ApiError。
 */
import { apiFetch } from './transport';

/** 运行状态闭词表（后端 CHECK 兜底）。 */
export type PythonRunStatus = 'running' | 'succeeded' | 'failed' | 'cancelled' | 'timeout';

/** 输入引用（会话数据 ref / 上传 ID；服务端解析，拒绝越界路径）。 */
export interface PythonRunCreateRequest {
  code?: string;
  script_path?: string;
  save_as?: string;
  args?: string[];
  input_refs?: string[];
  timeout_s?: number;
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
  script_label: string;
  code_sha256: string;
  code_bytes: number;
  input_refs: string[];
  exit_code?: number | null;
  duration_ms?: number | null;
  stdout_summary?: string | null;
  stderr_summary?: string | null;
  stdout_truncated: boolean;
  stderr_truncated: boolean;
  error_code?: string | null;
  error_message?: string | null;
  correction_hint?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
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
  message: string;
}

type CommonOptions = { ownerToken?: string | null; signal?: AbortSignal };

/** 运行一段 Python（同步等待终态；超时预算 150s ≥ 沙箱上限 120s）。 */
export async function createPythonRun(
  sessionId: string,
  req: PythonRunCreateRequest,
  options: CommonOptions = {},
): Promise<PythonRunResultResponse> {
  return apiFetch<PythonRunResultResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs`,
    {
      method: 'POST',
      body: req,
      ownerToken: options.ownerToken ?? undefined,
      signal: options.signal,
      timeoutMs: 150_000,
      label: 'Python run API error',
    },
  );
}

/** 会话级运行历史（新→旧；200 条帽）。 */
export async function listPythonRuns(
  sessionId: string,
  options: CommonOptions & { limit?: number } = {},
): Promise<PythonRunHistoryResponse> {
  const limit = options.limit ? `?limit=${options.limit}` : '';
  return apiFetch<PythonRunHistoryResponse>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/python/runs${limit}`,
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
