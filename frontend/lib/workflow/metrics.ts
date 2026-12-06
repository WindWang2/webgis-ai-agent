'use client';
/**
 * Workflow Run Metrics — 运行指标 API 边界 + 展示纯函数（ADR-0331）。
 *
 * Backend contract: `app/api/routes/workflow_schedules.py` 的
 * `GET /projects/{p}/workflows/{w}/metrics`（窗口聚合；数据不足的维度
 * 后端已诚实降级为 null，本层不补零、不编造）。
 */
import { apiFetch } from '@/lib/api/transport';

const API = '/api/v1/projects';

/* ── wire shapes ──────────────────────────────────────────────────────── */

export interface FailureReasonWire {
  reason: string;
  count: number;
}

export interface RunMetricsWire {
  workflow_id: string;
  run_count: number;
  success_rate: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  reuse_hit_rate: number | null;
  failure_reasons: FailureReasonWire[];
  window_days: number;
}

export type RunMetrics = RunMetricsWire;

/* ── 展示纯函数（SVG 条形的可测形状）────────────────────────────────── */

/** 成功率 0..1 → 0..100（null 透传；展示层不补 100）。 */
export function successRatePercent(rate: number | null): number | null {
  if (rate === null || rate === undefined) return null;
  return Math.round(rate * 1000) / 10;
}

/**
 * 条形组数据：把失败原因分布归一为 (label, value, pct) 行（value=count，
 * pct 相对最大计数，0..1；空分布 → 空数组）。
 */
export function failureBars(
  reasons: FailureReasonWire[],
): Array<{ label: string; value: number; pct: number }> {
  const max = reasons.reduce((m, r) => Math.max(m, r.count), 0);
  if (max <= 0) return [];
  return reasons.map((r) => ({
    label: r.reason,
    value: r.count,
    pct: r.count / max,
  }));
}

/**
 * 耗时条形：p50/p95 → (label, valueMs, pct)（pct 相对 max；
 * 样本不足 → 空数组）。
 */
export function latencyBars(
  p50Ms: number | null,
  p95Ms: number | null,
): Array<{ label: 'p50' | 'p95'; valueMs: number; pct: number }> {
  const values: Array<{ label: 'p50' | 'p95'; valueMs: number }> = [];
  if (p50Ms !== null && p50Ms !== undefined) values.push({ label: 'p50', valueMs: p50Ms });
  if (p95Ms !== null && p95Ms !== undefined) values.push({ label: 'p95', valueMs: p95Ms });
  const max = values.reduce((m, v) => Math.max(m, v.valueMs), 0);
  if (max <= 0) return [];
  return values.map((v) => ({ ...v, pct: v.valueMs / max }));
}

/** 复用命中 0..1 → 0..100（null 透传）。 */
export function reuseHitPercent(rate: number | null): number | null {
  if (rate === null || rate === undefined) return null;
  return Math.round(rate * 1000) / 10;
}

/** 指标面板的文字摘要（SVG role="img" 的可读替代文本来源）。 */
export function summarizeMetrics(
  metrics: RunMetrics,
  format: (key: string, params?: Record<string, string | number>) => string,
): string {
  const rate = successRatePercent(metrics.success_rate);
  const parts: string[] = [
    format('workflowSchedule.metrics.summaryRuns', { count: metrics.run_count }),
  ];
  parts.push(
    rate === null
      ? format('workflowSchedule.metrics.summaryRateUnknown')
      : format('workflowSchedule.metrics.summaryRate', { rate }),
  );
  if (metrics.p50_ms !== null && metrics.p50_ms !== undefined) {
    parts.push(format('workflowSchedule.metrics.summaryP50', { ms: metrics.p50_ms }));
  }
  if (metrics.p95_ms !== null && metrics.p95_ms !== undefined) {
    parts.push(format('workflowSchedule.metrics.summaryP95', { ms: metrics.p95_ms }));
  }
  const reuse = reuseHitPercent(metrics.reuse_hit_rate);
  if (reuse !== null) {
    parts.push(format('workflowSchedule.metrics.summaryReuse', { rate: reuse }));
  }
  return parts.join('；');
}

/* ── API boundary ─────────────────────────────────────────────────────── */

export async function fetchRunMetrics(
  projectId: string,
  workflowId: string,
  opts?: { signal?: AbortSignal; windowDays?: number },
): Promise<RunMetrics> {
  const window = opts?.windowDays ? `?window_days=${opts.windowDays}` : '';
  return apiFetch<RunMetrics>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}/metrics${window}`,
    { signal: opts?.signal, label: 'Workflow run metrics error' },
  );
}
