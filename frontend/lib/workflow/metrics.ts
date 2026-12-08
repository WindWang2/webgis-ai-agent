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

/** ADR-0334 WP6：单个时间桶（服务端已按窗口口径分桶聚合）。 */
export interface MetricSeriesPointWire {
  bucket_start: string;
  run_count: number;
  success_rate: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  reuse_hit_rate: number | null;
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
  /** ADR-0334 WP6（additive）：请求 bucket=hour|day 时非空。 */
  bucket?: 'hour' | 'day' | null;
  series?: MetricSeriesPointWire[];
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

/* ── 时间序列（ADR-0334 WP6，纯函数）────────────────────────────────── */

export interface SeriesPoint {
  /** 桶起点 ISO（UTC）。 */
  bucketStart: string;
  /** 桶标签（MM-DD HH:00 或 MM-DD）。 */
  label: string;
  runCount: number;
}

const pad2 = (n: number): string => String(n).padStart(2, '0');

/** wire 桶 → 展示点（空桶保留——折线如实呈现零运行段）。 */
export function seriesPoints(
  wire: MetricSeriesPointWire[] | undefined,
  bucket: 'hour' | 'day' | null | undefined,
): SeriesPoint[] {
  if (!wire || !bucket || wire.length === 0) return [];
  return wire.map((p) => {
    const d = new Date(`${p.bucket_start}Z`);
    const label = Number.isNaN(d.getTime())
      ? p.bucket_start
      : bucket === 'hour'
        ? `${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())} ${pad2(d.getUTCHours())}:00`
        : `${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
    return { bucketStart: p.bucket_start, label, runCount: p.run_count };
  });
}

/**
 * run_count 折线的 polyline 点串（viewBox 坐标系；单点/零样本 → 空串，
 * 由调用方回退到空态文案，不编造形状）。
 */
export function runCountPolylinePoints(
  points: SeriesPoint[],
  width: number,
  height: number,
): string {
  if (points.length < 2) return '';
  const max = points.reduce((m, p) => Math.max(m, p.runCount), 0);
  if (max <= 0) {
    // 全零窗口：仍画基线（诚实呈现「无运行」，而非空白画布）。
    const y = Math.round(height / 2);
    return `0,${y} ${width},${y}`;
  }
  const stepX = width / (points.length - 1);
  const scaleY = (v: number): number =>
    Math.round(height - (v / max) * (height - 2) - 1);
  return points
    .map((p, i) => `${Math.round(i * stepX)},${scaleY(p.runCount)}`)
    .join(' ');
}

/** 折线 aria 摘要（role="img" 文本替代；首尾桶 + 峰值）。 */
export function summarizeSeries(
  points: SeriesPoint[],
  format: (key: string, params?: Record<string, string | number>) => string,
): string {
  if (points.length === 0) {
    return format('workflowSchedule.metrics.seriesEmpty');
  }
  const peak = points.reduce((m, p) => (p.runCount > m.runCount ? p : m), points[0]);
  return format('workflowSchedule.metrics.seriesSummary', {
    buckets: points.length,
    peakBucket: peak.label,
    peakCount: peak.runCount,
  });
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
  opts?: { signal?: AbortSignal; windowDays?: number; bucket?: 'hour' | 'day' },
): Promise<RunMetrics> {
  const params = new URLSearchParams();
  if (opts?.windowDays) params.set('window_days', String(opts.windowDays));
  if (opts?.bucket) params.set('bucket', opts.bucket);
  const suffix = params.size > 0 ? `?${params.toString()}` : '';
  return apiFetch<RunMetrics>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}/metrics${suffix}`,
    { signal: opts?.signal, label: 'Workflow run metrics error' },
  );
}
