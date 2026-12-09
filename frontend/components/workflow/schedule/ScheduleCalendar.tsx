'use client';

/**
 * 调度日历（ADR-0336 WP7）：下次 N 次运行时间预览 + 表达式人话解释。
 *
 * 数据面 = ``previewSchedule``（服务端 ``preview_next``：时区感知、n 钳
 * 1..20、纯读面）。渲染 = 列表式时间线（可达性主体，每行一个时刻）+
 * 原生 SVG 时间轴（装饰性，aria-hidden——真实内容由列表承载，不重复）。
 * cron/interval 的人话解释由 ``describeScheduleParts`` 的字段级片段 +
 * 组件层 i18n 词表组装（后端不出句子）。
 */
import { useEffect, useState } from 'react';
import { InlineNotice } from '@/components/shared/inline-notice';
import { useT } from '@/lib/i18n/useT';
import {
  describeScheduleParts,
  previewSchedule,
  type ScheduleView,
} from '@/lib/workflow/schedules';

const PREVIEW_N = 10;

/** 本地时刻展示（含时区偏移；解析失败回落原文）。 */
function formatLocal(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString(undefined, {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
  });
}

export function ScheduleCalendar({
  schedules,
  projectId,
  workflowId,
}: {
  schedules: ScheduleView[];
  projectId: string;
  workflowId: string;
}) {
  const t = useT('workflowSchedule');
  const [scheduleId, setScheduleId] = useState<string>('');
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof previewSchedule>> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  // review P2-4：首选拉取——select 展示第一条（effectiveId）时即发起预览，
  // 不等用户重复点选同值（onChange 对同值不触发会卡住首屏）。
  const effectiveId = scheduleId || schedules[0]?.id || '';

  useEffect(() => {
    if (!effectiveId) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError('');
    previewSchedule(projectId, workflowId, effectiveId, PREVIEW_N)
      .then((result) => {
        if (!cancelled) setPreview(result);
      })
      .catch(() => {
        if (!cancelled) setError(t('calendar.loadError'));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- t 稳定引用（translator 闭包）
  }, [projectId, workflowId, effectiveId]);
  if (schedules.length === 0) {
    return (
      <p className="text-[11px] text-[var(--theme-text-muted)]" data-testid="wf-calendar-empty">
        {t('calendar.empty')}
      </p>
    );
  }

  const parts = preview ? describeScheduleParts(preview.describe) : [];
  const axisWidth = 560;
  const axisPad = 24;
  const items = preview?.items ?? [];
  const step = items.length > 1
    ? (axisWidth - axisPad * 2) / (items.length - 1)
    : 0;

  return (
    <div className="space-y-2" data-testid="wf-schedule-calendar">
      <label className="flex items-center gap-2 text-[11px]">
        <span className="shrink-0 text-[var(--theme-text-muted)]">{t('calendar.pickSchedule')}</span>
        <select
          value={effectiveId}
          onChange={(e) => setScheduleId(e.target.value)}
          data-testid="wf-calendar-schedule-select"
          className="min-w-0 flex-1 rounded border px-2 py-1 font-mono text-[11px]"
          style={{
            backgroundColor: 'var(--theme-bg-input)',
            borderColor: 'var(--theme-border)',
            color: 'var(--theme-text-primary)',
          }}
        >
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.id} · {s.kind} · {s.expr}
            </option>
          ))}
        </select>
      </label>

      {error && <InlineNotice variant="error">{error}</InlineNotice>}
      {loading && (
        <p className="text-[11px] text-[var(--theme-text-muted)]" role="status">
          {t('calendar.loading')}
        </p>
      )}

      {preview && (
        <>
          <p className="text-[11px] text-[var(--theme-text-secondary)]" data-testid="wf-calendar-humanized">
            {t('calendar.exprPrefix', { expr: preview.expr })}
            {' · '}
            {preview.describe.kind === 'interval'
              ? t('calendar.everySeconds', { seconds: preview.describe.seconds ?? 0 })
              : t('calendar.cronFields', { fields: parts.join(' ') })}
            {' · '}
            {t('calendar.timezoneSuffix', { timezone: preview.timezone })}
          </p>

          <svg
            width="100%"
            viewBox={`0 0 ${axisWidth} 64`}
            role="presentation"
            aria-hidden="true"
            focusable="false"
            data-testid="wf-calendar-axis"
            className="max-w-full"
          >
            <line
              x1={axisPad}
              y1={32}
              x2={axisWidth - axisPad}
              y2={32}
              stroke="var(--theme-border)"
              strokeWidth={2}
            />
            {items.map((item, index) => {
              const x = items.length > 1 ? axisPad + index * step : axisWidth / 2;
              return (
                <g key={item.slot}>
                  <circle cx={x} cy={32} r={5} fill="var(--agent-accent, #16a34a)" />
                  <text x={x} y={52} textAnchor="middle" fontSize={9} fill="var(--theme-text-muted)">
                    {`#${index + 1}`}
                  </text>
                </g>
              );
            })}
          </svg>

          <ol className="max-h-44 space-y-0.5 overflow-y-auto" aria-label={t('calendar.listAria')} data-testid="wf-calendar-list">
            {items.map((item, index) => (
              <li
                key={item.slot}
                data-testid="wf-calendar-row"
                className="flex items-center justify-between gap-2 rounded border border-[var(--theme-border)] px-2 py-1 font-mono text-[10px]"
              >
                <span className="text-[var(--theme-text-secondary)]">#{index + 1}</span>
                <span className="text-[var(--theme-text-primary)]">{formatLocal(item.local)}</span>
                <span className="text-[var(--theme-text-muted)]">{item.slot}</span>
              </li>
            ))}
          </ol>
          <p className="text-[10px] text-[var(--theme-text-muted)]">{t('calendar.note')}</p>
        </>
      )}
    </div>
  );
}
