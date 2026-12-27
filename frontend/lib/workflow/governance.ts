/**
 * 工作流治理 API 客户端（ADR-0341）：运行 SLA（WP4）+ 项目通知
 * （WP5）+ 模板订阅跟踪（WP1）+ 审批角色授权（WP3）。
 *
 * 对应后端：
 * - `GET/POST/PUT/DELETE /api/v1/projects/{p}/workflows/workflow-slas[/{id}]`
 *   —— SLA 声明 CRUD（project/workflow 目标维度 × 三项判据）；
 * - `GET /api/v1/projects/{p}/workflows/workflow-sla-compliance` —— 达成率；
 * - `GET/POST /api/v1/projects/{p}/workflow-notifications[/{id}/read]`
 *   —— 项目级 typed 通知（分页 / 类型过滤 / 已读幂等）；
 * - `GET/PUT /api/v1/projects/{p}/template-subscriptions[/{id}[/upgrade]]`
 *   —— 订阅跟踪（tracking latest/pinned × opt-in 自动升级）；
 * - `GET/PUT /api/v1/projects/{p}/approval-roles` —— 审批角色授权。
 */
import { apiFetch } from '@/lib/api/transport';

const LABEL = 'Workflow governance API error';

// ── SLA（WP4）────────────────────────────────────────────────────────

export interface SlaWire {
  id: string;
  scope: 'project' | 'workflow';
  project_id: string;
  workflow_id: string | null;
  max_duration_ms: number | null;
  min_success_rate: number | null;
  max_queue_minutes: number | null;
  enabled: boolean;
  last_state: 'ok' | 'breached' | null;
  last_evaluated_run_id: string | null;
  last_evaluated_at: string;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SlaListResponse {
  success: boolean;
  project_id: string;
  slas: SlaWire[];
}

export interface SlaMutationResponse {
  success: boolean;
  sla: SlaWire;
}

export interface SlaComplianceResponse {
  success: boolean;
  project_id: string;
  window_days: number;
  sla_count: number;
  evaluated_runs: number;
  compliant_runs: number;
  rate: number | null;
  breach_reasons: Record<string, number>;
}

/** 项目 SLA 清单（可选 workflow 过滤）。 */
export async function listWorkflowSlas(
  projectId: string,
  options: { workflowId?: string | null; signal?: AbortSignal } = {},
): Promise<SlaListResponse> {
  const qs = options.workflowId ? `workflow_id=${encodeURIComponent(options.workflowId)}` : '';
  return apiFetch<SlaListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/workflow-slas${qs ? `?${qs}` : ''}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 创建 SLA（至少一项判据；scope=workflow 需 workflow_id）。 */
export async function createWorkflowSla(
  projectId: string,
  req: {
    scope: string;
    workflow_id?: string | null;
    max_duration_ms?: number | null;
    min_success_rate?: number | null;
    max_queue_minutes?: number | null;
  },
  options: { signal?: AbortSignal } = {},
): Promise<SlaMutationResponse> {
  return apiFetch<SlaMutationResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/workflow-slas`,
    { method: 'POST', body: req, signal: options.signal, label: LABEL },
  );
}

/** 删除 SLA（通知账保留）。 */
export async function deleteWorkflowSla(
  projectId: string,
  slaId: string,
  options: { signal?: AbortSignal } = {},
): Promise<SlaListResponse> {
  return apiFetch<SlaListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/workflow-slas/${encodeURIComponent(slaId)}`,
    { method: 'DELETE', body: {}, signal: options.signal, label: LABEL },
  );
}

/** SLA 达成率（窗口内终态 run 判据重放；无样本 → rate=null）。 */
export async function getWorkflowSlaCompliance(
  projectId: string,
  options: { workflowId?: string | null; windowDays?: number; signal?: AbortSignal } = {},
): Promise<SlaComplianceResponse> {
  const qs = options.workflowId ? `workflow_id=${encodeURIComponent(options.workflowId)}` : '';
  return apiFetch<SlaComplianceResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflows/workflow-sla-compliance?${qs}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

// ── 通知（WP5）────────────────────────────────────────────────────────

export type NotificationType =
  | 'budget_threshold_exceeded'
  | 'sla_breached'
  | 'sla_recovered'
  | 'template_version_available';

export interface WorkflowNotificationWire {
  id: string;
  project_id: string;
  type: NotificationType;
  payload: Record<string, unknown>;
  read_at: string;
  read_by?: string | null;
  created_at: string;
}

export interface NotificationListResponse {
  success: boolean;
  project_id: string;
  items: WorkflowNotificationWire[];
  limit: number;
  offset: number;
}

/** 项目通知清单（分页 clamp + 类型过滤 + 未读过滤）。 */
export async function listWorkflowNotifications(
  projectId: string,
  options: { type?: NotificationType | null; unreadOnly?: boolean; limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<NotificationListResponse> {
  const params = new URLSearchParams();
  if (options.type) params.set('type', options.type);
  if (options.unreadOnly) params.set('unread_only', 'true');
  if (options.limit != null) params.set('limit', String(options.limit));
  if (options.offset != null) params.set('offset', String(options.offset));
  const qs = params.toString();
  return apiFetch<NotificationListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflow-notifications${qs ? `?${qs}` : ''}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 已读标记（幂等）。 */
export async function markWorkflowNotificationRead(
  projectId: string,
  notificationId: string,
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; notification: WorkflowNotificationWire }> {
  return apiFetch<{ success: boolean; notification: WorkflowNotificationWire }>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/workflow-notifications/${encodeURIComponent(notificationId)}/read`,
    { method: 'POST', body: {}, signal: options.signal, label: LABEL },
  );
}

// ── 订阅跟踪（WP1）────────────────────────────────────────────────────

export type SubscriptionDomain = 'workflow' | 'atlas';

export interface TemplateSubscriptionWire {
  id: string;
  domain: SubscriptionDomain;
  source_template_id: string;
  source_lineage_id: string;
  subscriber_project_id: string;
  subscriber_template_id: string;
  tracking: 'latest' | 'pinned';
  auto_upgrade: boolean;
  last_seen_version: number;
  upstream_version: number | null;
  version_available: boolean;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubscriptionListResponse {
  success: boolean;
  project_id: string;
  subscriptions: TemplateSubscriptionWire[];
}

/** 项目订阅清单（domain 可选；含上游版本快照与可用新版判定）。 */
export async function listTemplateSubscriptions(
  projectId: string,
  options: { domain?: SubscriptionDomain | null; signal?: AbortSignal } = {},
): Promise<SubscriptionListResponse> {
  const qs = options.domain ? `domain=${encodeURIComponent(options.domain)}` : '';
  return apiFetch<SubscriptionListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/template-subscriptions${qs ? `?${qs}` : ''}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 跟踪开关（tracking latest/pinned；auto_upgrade=on 隐含 latest）。 */
export async function updateTemplateSubscription(
  projectId: string,
  subscriptionId: string,
  req: { tracking?: string; auto_upgrade?: boolean },
  options: { signal?: AbortSignal } = {},
): Promise<TemplateSubscriptionWire> {
  return apiFetch<TemplateSubscriptionWire>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/template-subscriptions/${encodeURIComponent(subscriptionId)}`,
    { method: 'PUT', body: req, signal: options.signal, label: LABEL },
  );
}

export interface SubscriptionUpgradeResult {
  success: boolean;
  domain: string;
  status: string;
  version: number | null;
  copy_id: string | null;
}

/** 手动升级（不兼容 → typed 422 template_upgrade_incompatible）。 */
export async function upgradeTemplateSubscription(
  projectId: string,
  subscriptionId: string,
  options: { signal?: AbortSignal } = {},
): Promise<SubscriptionUpgradeResult> {
  return apiFetch<SubscriptionUpgradeResult>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/template-subscriptions/${encodeURIComponent(subscriptionId)}/upgrade`,
    { method: 'POST', body: {}, signal: options.signal, label: LABEL },
  );
}

// ── 审批角色（WP3）────────────────────────────────────────────────────

export type ApprovalRole = 'submitter' | 'reviewer' | 'publisher';

export interface ApprovalRoleGrantWire {
  id: string | null;
  project_id: string;
  user_id: string;
  roles: ApprovalRole[];
  granted_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApprovalRoleListResponse {
  success: boolean;
  project_id: string;
  grants: ApprovalRoleGrantWire[];
}

/** 授权清单（项目读权限即可见）。 */
export async function listApprovalRoles(
  projectId: string,
  options: { signal?: AbortSignal } = {},
): Promise<ApprovalRoleListResponse> {
  return apiFetch<ApprovalRoleListResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/approval-roles`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 授予/覆写/收回（roles=[] = 收回）。 */
export async function setApprovalRoles(
  projectId: string,
  req: { user_id: string; roles: ApprovalRole[] },
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; project_id: string; grant: ApprovalRoleGrantWire }> {
  return apiFetch<{ success: boolean; project_id: string; grant: ApprovalRoleGrantWire }>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/approval-roles`,
    { method: 'PUT', body: req, signal: options.signal, label: LABEL },
  );
}

// ── 通知订阅（ADR-0356 出站渠道）─────────────────────────────────────

export type SubscriptionChannel = 'webhook' | 'email_digest' | 'dingtalk' | 'feishu' | 'wecom';

/** 渠道配置掩码投影（ADR-0361 WP7：sign_key 只回显掩码，无明文）。 */
export interface ChannelConfigMaskedWire {
  recipients?: string[];
  cadence?: string | null;
  subject_prefix?: string;
  sign_key_masked?: string;
}
export type HandshakeState = 'pending' | 'verified' | 'failed';
export type Severity = 'info' | 'warning' | 'critical';
export type DeliveryStatus = 'pending' | 'delivering' | 'success' | 'retrying' | 'failed' | 'superseded';

export interface NotificationSubscriptionWire {
  id: string;
  project_id: string;
  workflow_id?: string | null;
  channel: SubscriptionChannel;
  channel_config_masked?: ChannelConfigMaskedWire | null;
  target_url: string;
  event_types: NotificationType[];
  severities: Severity[];
  enabled: boolean;
  handshake_state: HandshakeState;
  handshake_attempted_at: string;
  created_at: string;
  updated_at: string;
}

export interface NotificationDeliveryWire {
  id: string;
  subscription_id: string;
  notification_id: string;
  chain_seq: number;
  status: DeliveryStatus;
  attempt_count: number;
  last_reason_code?: string | null;
  last_http_status?: number | null;
  last_error?: string | null;
  delivered_at: string;
  next_attempt_at: string;
  created_at: string;
}

export interface SubscriptionMutationWire {
  success: boolean;
  subscription: NotificationSubscriptionWire;
  secret?: string | null;
}

export interface SubscriptionListWire {
  success: boolean;
  project_id: string;
  items: NotificationSubscriptionWire[];
}

export interface DeliveryListWire {
  success: boolean;
  items: NotificationDeliveryWire[];
}

function subscriptionsBase(projectId: string): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/notification-subscriptions`;
}

/** 创建订阅（握手门控；明文密钥仅此响应回吐一次）。 */
export async function createNotificationSubscription(
  projectId: string,
  body: {
    channel?: SubscriptionChannel;
    target_url?: string;
    workflow_id?: string | null;
    event_types?: NotificationType[];
    severities?: Severity[];
    channel_config?: Record<string, unknown>;
    secret?: string;
  },
  options: { signal?: AbortSignal } = {},
): Promise<SubscriptionMutationWire> {
  return apiFetch<SubscriptionMutationWire>(subscriptionsBase(projectId), {
    method: 'POST', body: { channel: 'webhook', ...body }, signal: options.signal, label: LABEL,
  });
}

/** 项目订阅清单（created_at 正序）。 */
export async function listNotificationSubscriptions(
  projectId: string,
  options: { signal?: AbortSignal } = {},
): Promise<SubscriptionListWire> {
  return apiFetch<SubscriptionListWire>(subscriptionsBase(projectId), {
    method: 'GET', signal: options.signal, label: LABEL,
  });
}

/** 部分更新（url/密钥变更→强制重握手；rotate_secret 回吐新明文一次）。 */
export async function updateNotificationSubscription(
  projectId: string,
  subscriptionId: string,
  body: {
    target_url?: string;
    workflow_id?: string | null;
    event_types?: NotificationType[];
    severities?: Severity[];
    channel_config?: Record<string, unknown>;
    enabled?: boolean;
    rotate_secret?: boolean;
  },
  options: { signal?: AbortSignal } = {},
): Promise<SubscriptionMutationWire> {
  return apiFetch<SubscriptionMutationWire>(
    `${subscriptionsBase(projectId)}/${encodeURIComponent(subscriptionId)}`,
    { method: 'PUT', body, signal: options.signal, label: LABEL },
  );
}

/** 删除订阅（投递行随灭——配置面同生命周期）。 */
export async function deleteNotificationSubscription(
  projectId: string,
  subscriptionId: string,
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; deleted_id: string }> {
  return apiFetch<{ success: boolean; deleted_id: string }>(
    `${subscriptionsBase(projectId)}/${encodeURIComponent(subscriptionId)}`,
    { method: 'DELETE', signal: options.signal, label: LABEL },
  );
}

/** 投递历史（倒序最近若干条）。 */
export async function listSubscriptionDeliveries(
  projectId: string,
  subscriptionId: string,
  options: { limit?: number; signal?: AbortSignal } = {},
): Promise<DeliveryListWire> {
  const qs = options.limit != null ? `?limit=${options.limit}` : '';
  return apiFetch<DeliveryListWire>(
    `${subscriptionsBase(projectId)}/${encodeURIComponent(subscriptionId)}/deliveries${qs}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}

/** 手动重投（写面守卫，append-only：新链行落账立即入队，前行历史保留）。 */
export async function redeliverNotificationDelivery(
  projectId: string,
  deliveryId: string,
  options: { signal?: AbortSignal } = {},
): Promise<{ success: boolean; delivery: NotificationDeliveryWire }> {
  return apiFetch<{ success: boolean; delivery: NotificationDeliveryWire }>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/notification-deliveries/${encodeURIComponent(deliveryId)}/redeliver`,
    { method: 'POST', body: {}, signal: options.signal, label: LABEL },
  );
}

// ── 投递健康（ADR-0359 WP4 只读面）───────────────────────────────────

export interface DeliveryHealthWire {
  subscription_id: string;
  target_url: string;
  channel?: string;
  enabled: boolean;
  handshake_state: string;
  window: number;
  success_count: number;
  success_rate?: number | null;
  last_failure_reason?: string | null;
  stuck_delivering: number;
  next_retry_at?: string | null;
}

export interface DeliveryHealthListWire {
  success: boolean;
  project_id: string;
  window: number;
  items: DeliveryHealthWire[];
}

/** 投递健康（每订阅成功率/最近失败原因码/滞留投递中/下次重试）。 */
export async function fetchDeliveryHealth(
  projectId: string,
  options: { window?: number; signal?: AbortSignal } = {},
): Promise<DeliveryHealthListWire> {
  const qs = options.window != null ? `?window=${options.window}` : '';
  return apiFetch<DeliveryHealthListWire>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/notification-deliveries/health${qs}`,
    { method: 'GET', signal: options.signal, label: LABEL },
  );
}
