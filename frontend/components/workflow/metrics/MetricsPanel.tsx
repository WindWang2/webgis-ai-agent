'use client';
/**
 * MetricsPanel — 运行指标面板（ADR-0331 WP4）。
 *
 * 原生 SVG 条形（零依赖）：耗时分布 / 失败原因 / 复用命中率；每张图
 * `role="img"` + 文字摘要（summarizeMetrics 生成，屏幕阅读器可读），
 * 数据缺失维度诚实展示「数据不足」，不编造数值。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';

import { InlineNotice } from '@/components/shared/inline-notice';
import { CostPanel } from '@/components/workflow/cost/CostPanel';
import { NotificationList } from '@/components/workflow/notifications/NotificationList';
import { SubscriptionPanel } from '@/components/workflow/notifications/SubscriptionPanel';
import { SlaPanel } from '@/components/workflow/sla/SlaPanel';
import { ApiError } from '@/lib/api/transport';
import {
  failureBars,
  fetchRunMetrics,
  latencyBars,
  reuseHitPercent,
  runCountPolylinePoints,
  seriesPoints,
  successRatePercent,
  summarizeMetrics,
  summarizeSeries,
  type RunMetrics,
  type SeriesPoint,
} from '@/lib/workflow/metrics';
import { useT } from '@/lib/i18n/useT';

export interface MetricsPanelProps {
  projectId: string;
  workflowId: string;
  windowDays?: number;
  /** 测试与宿主可注入 API（默认真实边界）。 */
  fetchMetrics?: typeof fetchRunMetrics;
}

const BAR_HEIGHT = 12;
const BAR_GAP = 6;
const BAR_MAX_WIDTH = 180;
const SVG_PAD = 2;

/* ── 时间序列折线（ADR-0334 WP6；原生 SVG，零依赖）───────────────────── */

const LINE_WIDTH = 220;
const LINE_HEIGHT = 40;

function RunCountLine({ points }: { points: SeriesPoint[] }) {
  const t = useT();
  const pts = runCountPolylinePoints(points, LINE_WIDTH, LINE_HEIGHT);
  const summary = summarizeSeries(points, (key, params) => t(key, params));
  if (!pts) return null;
  return (
    <figure className="space-y-1" data-testid="wf-metrics-series">
      <figcaption className="text-[10px] font-medium text-[var(--theme-text-secondary)]">
        {t('workflowSchedule.metrics.seriesTitle')}
      </figcaption>
      <svg
        role="img"
        aria-label={summary}
        viewBox={`0 0 ${LINE_WIDTH} ${LINE_HEIGHT}`}
        width="100%"
        height={LINE_HEIGHT}
        className="max-w-[240px]"
      >
        <title>{summary}</title>
        <polyline
          points={pts}
          fill="none"
          strokeWidth="1.5"
          strokeLinejoin="round"
          strokeLinecap="round"
          style={{ stroke: 'var(--agent-accent, #16a34a)' }}
          data-testid="wf-metrics-series-line"
        />
      </svg>
      <figcaption className="text-[10px] text-[var(--theme-text-muted)]">{summary}</figcaption>
    </figure>
  );
}

function BarChart({
  label,
  rows,
  testId,
}: {
  label: string;
  rows: Array<{ label: string; pct: number; valueText: string }>;
  testId?: string;
}) {
  const t = useT();
  const width = BAR_MAX_WIDTH + SVG_PAD * 2;
  const height = Math.max(rows.length, 1) * (BAR_HEIGHT + BAR_GAP) + SVG_PAD * 2;
  const summary = rows.length === 0
    ? label
    : `${label}: ${rows.map((r) => `${r.label} ${r.valueText}`).join(', ')}`;
  return (
    <figure className="space-y-1" data-testid={testId}>
      <figcaption className="text-[10px] font-medium text-[var(--theme-text-secondary)]">{label}</figcaption>
      <svg
        role="img"
        aria-label={summary}
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        height={height}
        className="max-w-[240px]"
      >
        <title>{summary}</title>
        {rows.map((row, i) => {
          const y = SVG_PAD + i * (BAR_HEIGHT + BAR_GAP);
          const w = Math.max(Math.round(row.pct * BAR_MAX_WIDTH), row.pct > 0 ? 2 : 0);
          return (
            <g key={row.label}>
              <rect
                x={SVG_PAD}
                y={y}
                width={BAR_MAX_WIDTH}
                height={BAR_HEIGHT}
                rx={2}
                className="fill-[var(--theme-bg-subtle)]"
                data-testid={testId ? `${testId}-track` : undefined}
              />
              {w > 0 && (
                <rect
                  x={SVG_PAD}
                  y={y}
                  width={w}
                  height={BAR_HEIGHT}
                  rx={2}
                  style={{ fill: 'var(--agent-accent, #16a34a)' }}
                  data-testid={testId ? `${testId}-bar` : undefined}
                />
              )}
              <text
                x={SVG_PAD + BAR_MAX_WIDTH + 4}
                y={y + BAR_HEIGHT - 3}
                fontSize="9"
                className="fill-[var(--theme-text-muted)]"
              >
                {row.valueText}
              </text>
            </g>
          );
        })}
        {rows.length === 0 && (
          <text x={SVG_PAD} y={SVG_PAD + BAR_HEIGHT - 3} fontSize="9" className="fill-[var(--theme-text-muted)]">
            {t('workflowSchedule.metrics.empty')}
          </text>
        )}
      </svg>
    </figure>
  );
}

export function MetricsPanel({
  projectId,
  workflowId,
  windowDays = 30,
  fetchMetrics,
}: MetricsPanelProps) {
  const t = useT();
  // review P2-11：默认实现稳定引用——宿主传内联箭头函数时避免每次渲染重拉。
  const load = useMemo(() => fetchMetrics ?? fetchRunMetrics, [fetchMetrics]);
  const [metrics, setMetrics] = useState<RunMetrics | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      // ADR-0334 WP6：附 bucket=day 请求时间序列（响应 additive；旧 mock
      // 桩无 series 字段时折线静默缺省）。
      const data = await load(projectId, workflowId, { signal, windowDays, bucket: 'day' });
      setMetrics(data);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setError(err instanceof ApiError ? String(err.status) : 'error');
    } finally {
      setLoading(false);
    }
  }, [load, projectId, workflowId, windowDays]);

  useEffect(() => {
    const ac = new AbortController();
    void reload(ac.signal);
    return () => ac.abort();
  }, [reload]);

  const rate = metrics ? successRatePercent(metrics.success_rate) : null;
  const reuse = metrics ? reuseHitPercent(metrics.reuse_hit_rate) : null;
  const latency = useMemo(
    () => latencyBars(metrics?.p50_ms ?? null, metrics?.p95_ms ?? null).map((r) => ({
      label: r.label,
      pct: r.pct,
      valueText: t('workflowSchedule.metrics.msValue', { ms: r.valueMs }),
    })),
    [metrics?.p50_ms, metrics?.p95_ms, t],
  );
  const failures = useMemo(
    () => failureBars(metrics?.failure_reasons ?? []).map((r) => ({
      label: r.label,
      pct: r.pct,
      valueText: String(r.value),
    })),
    [metrics?.failure_reasons],
  );
  const reuseRows = useMemo(() => (
    reuse === null ? [] : [{ label: t('workflowSchedule.metrics.reuseTitle'), pct: reuse / 100, valueText: `${reuse}%` }]
  ), [reuse, t]);
  const seriesLine = useMemo(
    () => seriesPoints(metrics?.series, metrics?.bucket ?? null),
    [metrics?.series, metrics?.bucket],
  );

  const summary = metrics ? summarizeMetrics(metrics, (key, params) => t(key, params)) : '';

  return (
    <section aria-labelledby="wf-metrics-heading" className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 id="wf-metrics-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('workflowSchedule.metrics.title')}
        </h3>
        <span className="text-[10px] text-[var(--theme-text-muted)]">
          {t('workflowSchedule.metrics.window')} · {t('workflowSchedule.metrics.windowDays', { days: metrics?.window_days ?? windowDays })}
        </span>
      </div>

      {error && <InlineNotice variant="error">{error}</InlineNotice>}
      {loading && !metrics && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">{t('workflowSchedule.metrics.loading')}</p>
      )}

      {metrics && metrics.run_count === 0 && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">{t('workflowSchedule.metrics.empty')}</p>
      )}

      {metrics && metrics.run_count > 0 && (
        <div className="space-y-2" data-testid="wf-metrics-body">
          <div className="grid grid-cols-3 gap-1.5 text-center" aria-label={summary}>
            <div className="rounded border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] px-1 py-1">
              <div className="text-[10px] text-[var(--theme-text-muted)]">{t('workflowSchedule.metrics.runCount')}</div>
              <div className="text-[13px] font-semibold text-[var(--theme-text-primary)]" data-testid="wf-metric-runs">
                {metrics.run_count}
              </div>
            </div>
            <div className="rounded border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] px-1 py-1">
              <div className="text-[10px] text-[var(--theme-text-muted)]">{t('workflowSchedule.metrics.successRate')}</div>
              <div className="text-[13px] font-semibold text-[var(--theme-text-primary)]" data-testid="wf-metric-rate">
                {rate === null ? t('workflowSchedule.metrics.rateUnknown') : t('workflowSchedule.metrics.rateValue', { rate })}
              </div>
            </div>
            <div className="rounded border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] px-1 py-1">
              <div className="text-[10px] text-[var(--theme-text-muted)]">{t('workflowSchedule.metrics.reuseHitRate')}</div>
              <div className="text-[13px] font-semibold text-[var(--theme-text-primary)]" data-testid="wf-metric-reuse">
                {reuse === null ? t('workflowSchedule.metrics.rateUnknown') : t('workflowSchedule.metrics.rateValue', { rate: reuse })}
              </div>
            </div>
          </div>

          <BarChart
            label={t('workflowSchedule.metrics.latencyTitle')}
            rows={latency}
            testId="wf-metrics-latency"
          />
          <BarChart
            label={t('workflowSchedule.metrics.failureTitle')}
            rows={failures}
            testId="wf-metrics-failures"
          />
          {metrics.failure_reasons.length === 0 && (
            <p className="text-[10px] text-[var(--theme-text-muted)]">{t('workflowSchedule.metrics.noFailures')}</p>
          )}
          {reuseRows.length > 0 && (
            <BarChart
              label={t('workflowSchedule.metrics.reuseTitle')}
              rows={reuseRows}
              testId="wf-metrics-reuse"
            />
          )}
          {seriesLine.length > 0 && <RunCountLine points={seriesLine} />}
          <p className="sr-only">{summary}</p>
        </div>
      )}

      {/* v5（ADR-0338 WP5/WP6）：运行成本与预算阈值面板（additive）。 */}
      <CostPanel projectId={projectId} workflowId={workflowId} />
      {/* v6（ADR-0341 WP4/WP5）：SLA 面板 + 项目通知清单（additive）。 */}
      <SlaPanel projectId={projectId} workflowId={workflowId} />
      <NotificationList projectId={projectId} />
      {/* ADR-0356 WP5：通知出站订阅管理（additive）。 */}
      <SubscriptionPanel projectId={projectId} />
    </section>
  );
}

export default MetricsPanel;
