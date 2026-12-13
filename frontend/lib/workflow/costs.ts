/**
 * 工作流运行成本与预算 API 客户端（ADR-0338 WP5/WP6）。
 *
 * 对应后端：
 * - `GET /api/v1/projects/{p}/workflows/{w}/costs` —— 运行成本面
 *   （窗口合计 + 成本时间序列 + 预算进度 + 阈值事件）；
 * - `POST/GET/PUT/DELETE /api/v1/projects/{p}/workflows/budgets[/{id}]`
 *   —— 预算 CRUD（project/workflow 作用域 + opt-in 调度暂停位）；
 * - `GET /api/v1/projects/{p}/workflows/budget-events` —— typed
 *   `budget_threshold_exceeded` 事件账本。
 *
 * 金额口径：micro-USD 整数（ADR-0329）；`cost_source` 四态
 * provider / estimated / mixed / unknown；无物化样本 → null 诚实降级。
 */
import { apiFetch } from '@/lib/api/transport';

export interface BudgetWire {
  id: string;
  scope: 'project' | 'workflow';
  project_id: string;
  workflow_id: string | null;
  threshold_micro_usd: number;
  /** 统一预算口径（ADR-0341 WP2）：workflow_runs（默认）/chat_sessions/all。 */
  usage_scope: string;
  pause_scheduling: boolean;
  enabled: boolean;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface BudgetEventWire {
  id: number;
  budget_id: string;
  event: string;
  run_id: string | null;
  cost_micro_usd: number | null;
  threshold_micro_usd: number | null;
  cost_source: string | null;
  scope: string | null;
  created_at: string;
}

export interface CostSeriesPoint {
  at: string;
  cost_total_micro_usd: number | null;
  cost_source: string | null;
  cost_scope: string | null;
  tokens_total: number | null;
}

export interface WorkflowCostsWire {
  success: boolean;
  workflow_id: string;
  window_days: number;
  cost_total_micro_usd: number | null;
  cost_source: string | null;
  runs_materialized: number;
  series: CostSeriesPoint[];
  budgets: BudgetWire[];
  threshold_events: BudgetEventWire[];
}

export interface BudgetMutationResponse {
  success: boolean;
  budget: BudgetWire;
}

export interface BudgetListResponse {
  success: boolean;
  project_id: string;
  budgets: BudgetWire[];
}

export interface BudgetEventListResponse {
  success: boolean;
  project_id: string;
  events: BudgetEventWire[];
}

const LABEL = 'Workflow costs API error';

/** 运行成本面（读路径幂等物化；无样本 → null）。 */
export async function getWorkflowCosts(
  projectId: string,
  workflowId: string,
  options: { windowDays?: number; signal?: AbortSignal } = {},
): Promise<WorkflowCostsWire> {
  const qs = `window_days=${options.windowDays ?? 30}`;
  return apiFetch<WorkflowCostsWire>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}/costs?${qs}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 创建预算（scope ∈ project|workflow；阈值 micro-USD 正整数）。 */
export async function createWorkflowBudget(
  projectId: string,
  req: {
    scope: string;
    threshold_micro_usd: number;
    workflow_id?: string | null;
    pause_scheduling?: boolean;
    usage_scope?: string;
  },
  options: { signal?: AbortSignal } = {},
): Promise<BudgetMutationResponse> {
  return apiFetch<BudgetMutationResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/budgets`,
    { method: 'POST', body: req, signal: options.signal, label: LABEL },
  );
}

/** 项目预算列表（可选 workflow 过滤）。 */
export async function listWorkflowBudgets(
  projectId: string,
  options: { workflowId?: string | null; signal?: AbortSignal } = {},
): Promise<BudgetListResponse> {
  const qs = options.workflowId ? `workflow_id=${encodeURIComponent(options.workflowId)}` : '';
  return apiFetch<BudgetListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/budgets${qs ? `?${qs}` : ''}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 更新预算（阈值/暂停位/停用；停用即实时解除调度暂停）。 */
export async function updateWorkflowBudget(
  projectId: string,
  budgetId: string,
  req: {
    threshold_micro_usd?: number;
    pause_scheduling?: boolean;
    enabled?: boolean;
    usage_scope?: string;
  },
  options: { signal?: AbortSignal } = {},
): Promise<BudgetMutationResponse> {
  return apiFetch<BudgetMutationResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/budgets/${encodeURIComponent(budgetId)}`,
    { method: 'PUT', body: req, signal: options.signal, label: LABEL },
  );
}

/** 删除预算（事件账保留——append-only 证据）。 */
export async function deleteWorkflowBudget(
  projectId: string,
  budgetId: string,
  options: { signal?: AbortSignal } = {},
): Promise<BudgetListResponse> {
  return apiFetch<BudgetListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/budgets/${encodeURIComponent(budgetId)}`,
    { method: 'DELETE', body: {}, signal: options.signal, label: LABEL },
  );
}

/** 阈值事件列表（typed `budget_threshold_exceeded`）。 */
export async function listBudgetEvents(
  projectId: string,
  options: { budgetId?: string | null; signal?: AbortSignal } = {},
): Promise<BudgetEventListResponse> {
  const qs = options.budgetId ? `budget_id=${encodeURIComponent(options.budgetId)}` : '';
  return apiFetch<BudgetEventListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/budget-events${qs ? `?${qs}` : ''}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 工作流模板市场列表（ADR-0338 WP8；published；project/org 两域）。 */
export interface WorkflowTemplateMarketRow {
  id: string;
  name: string;
  project_id: string;
  template_visibility?: string;
  template_status?: string;
  template_source_id?: string | null;
}

export async function listWorkflowTemplateMarket(
  projectId: string,
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; project_id: string; templates: WorkflowTemplateMarketRow[] }> {
  return apiFetch<{ success: boolean; project_id: string; templates: WorkflowTemplateMarketRow[] }>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflow-template-market`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 订阅工作流模板（跨项目复制为订阅项目私有模板行）。 */
export async function subscribeWorkflowTemplate(
  projectId: string,
  templateId: string,
  req: { target_project_id: string; name?: string },
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; template: WorkflowTemplateMarketRow }> {
  return apiFetch<{ success: boolean; template: WorkflowTemplateMarketRow }>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflow-templates/${encodeURIComponent(templateId)}/subscribe`,
    { method: 'POST', body: req, signal: options.signal, label: LABEL },
  );
}

/** 发布工作流模板（draft→published；visibility ∈ project|org）。 */
export async function publishWorkflowTemplate(
  projectId: string,
  templateId: string,
  req: { visibility: string },
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; template: WorkflowTemplateMarketRow }> {
  return apiFetch<{ success: boolean; template: WorkflowTemplateMarketRow }>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflow-templates/${encodeURIComponent(templateId)}/publish`,
    { method: 'POST', body: req, signal: options.signal, label: LABEL },
  );
}

/** micro-USD → 人类可读美元（$1.2345；保守 4 位小数）。 */
export function formatMicroUsd(micro: number | null): string {
  if (micro == null) return '—';
  const usd = micro / 1_000_000;
  return `$${usd.toFixed(4)}`;
}
