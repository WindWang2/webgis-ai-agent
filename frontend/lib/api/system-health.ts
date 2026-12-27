/**
 * 系统健康面 typed client（ADR-0142 D6）。
 *
 * 端点形状逐字对照 master（app/api/routes/health.py、version.py、metrics.py）：
 * - GET /api/v1/health          基础存活卡（匿名可用；带有效 JWT 时额外返回
 *                                pi_workers_alive / pi_vendor —— F379：worker 拓扑与
 *                                vendor 入口形态不对匿名调用方披露）
 * - GET /api/v1/health/live     存活探针
 * - GET /api/v1/ready           就绪（503 body 极简）
 * - GET /api/v1/status/detailed JWT 组件级（db/redis/llm/worker/object_store）
 * - GET /api/v1/version         构建/扩展 API 信息
 * - GET /api/v1/metrics/digest  require_admin 工具耗时指标（非错误分类）
 *
 * 注意：/healthz 不存在；/metrics 是根路径 Prometheus 文本（前端不消费——
 * 文本格式解析不属于控制台职责，组件状态走 /status/detailed）。
 */
import { apiFetch } from './transport';

export interface HealthBasic {
  status: string;
  timestamp: string;
  service: string;
  version: string;
  agent_runtime: 'pi' | 'chatengine' | string;
  pi_workers_alive: string | null;
  /** ADR-0282: 实际运行的 vendored Pi 版本/入口形态；null=未构建（与 agent_runtime 徽章可对账）。 */
  pi_vendor: string | null;
}

export interface LiveProbe {
  status: string;
}

export interface ComponentHealth {
  status: 'ok' | 'degraded' | 'down' | 'not_configured';
  latency_ms: number | null;
  detail: string | null;
}

export interface DetailedStatus {
  status: 'ok' | 'degraded' | 'down';
  components: Record<string, ComponentHealth>;
  stuck_jobs: number | null;
  refresh_age_s: number;
}

export interface VersionInfo {
  version: string;
  commit: string;
  python: string;
  extensions_api: string;
  timestamp: string;
}

export interface MetricsDigest {
  success: boolean;
  tool_metrics: Record<string, unknown>;
  spatial_cache: Record<string, unknown>;
  harness_enabled: boolean;
  harness_metrics: Record<string, unknown>;
  /** GOAL-20261130-01 WP5：能力代际段（admin；additive，后端缺席时为空） */
  pi_capability_epoch?: PiCapabilityEpochDigest;
}

/** 能力代际闭词表状态（与后端 pi_capability_epoch 同词表，只读投影） */
export type PiCapabilityEpochState =
  | 'up_to_date'
  | 'stale'
  | 'pending'
  | 'blocked'
  | 'unknown'
  | 'unavailable';

export interface PiCapabilityEpochWorker {
  worker: number;
  alive: boolean;
  turn_in_flight: boolean;
  surface: { spawned: string; current: string; state: PiCapabilityEpochState };
  config: { spawned: string; current: string; state: PiCapabilityEpochState };
}

export interface PiCapabilityEpochTransition {
  at_unix: number;
  reason: string;
  before_fp: string;
  after_fp: string;
  added: string[];
  removed: string[];
  changed: string[];
}

export interface PiCapabilityEpochDigest {
  pool: {
    workers: PiCapabilityEpochWorker[];
    /** 真实池规模（workers 面截断到 16 时与 workers.length 不同） */
    worker_count: number;
    truncated?: boolean;
    hot_recycle_enabled: boolean;
    anchored_refresh_enabled: boolean;
  };
  recent_transitions?: PiCapabilityEpochTransition[];
}

export async function getHealthBasic(opts: { signal?: AbortSignal } = {}): Promise<HealthBasic> {
  // F379：/health 仍是匿名公开端点（探针不带 token 照常 200），但运营面板在已登录时
  // 带上 JWT，才能拿到后端只对已认证调用方返回的 pi_workers_alive / pi_vendor。
  return apiFetch<HealthBasic>('/api/v1/health', { signal: opts.signal });
}

export async function getLiveProbe(opts: { signal?: AbortSignal } = {}): Promise<LiveProbe> {
  return apiFetch<LiveProbe>('/api/v1/health/live', { signal: opts.signal, skipAuth: true });
}

export async function getReadyProbe(opts: { signal?: AbortSignal } = {}): Promise<{ ready: boolean }> {
  return apiFetch<{ ready: boolean }>('/api/v1/ready', { signal: opts.signal, skipAuth: true });
}

export async function getDetailedStatus(
  opts: { signal?: AbortSignal } = {},
): Promise<DetailedStatus> {
  return apiFetch<DetailedStatus>('/api/v1/status/detailed', { signal: opts.signal });
}

export async function getVersionInfo(opts: { signal?: AbortSignal } = {}): Promise<VersionInfo> {
  return apiFetch<VersionInfo>('/api/v1/version', { signal: opts.signal, skipAuth: true });
}

export async function getMetricsDigest(opts: { signal?: AbortSignal } = {}): Promise<MetricsDigest> {
  return apiFetch<MetricsDigest>('/api/v1/metrics/digest', { signal: opts.signal });
}
