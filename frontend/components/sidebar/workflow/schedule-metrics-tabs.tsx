'use client';
/**
 * ScheduleMetricsTabs — 工作流详情视图的「调度 / 指标」标签组
 * （ADR-0331 WP4 前端入口）。
 *
 * 键盘可达：tablist 内 Left/Right 切换、Tab 进入面板（WAI-ARIA tabs
 * 惯例）；两个面板懒挂载（首次激活才拉数据）。
 */
import { useRef, useState } from 'react';

import { MetricsPanel } from '@/components/workflow/metrics/MetricsPanel';
import { SchedulePanel } from '@/components/workflow/schedule/SchedulePanel';
import { useT } from '@/lib/i18n/useT';

type TabKey = 'schedule' | 'metrics';

const TAB_ORDER: TabKey[] = ['schedule', 'metrics'];

export interface ScheduleMetricsTabsProps {
  projectId: string;
  workflowId: string;
}

export function ScheduleMetricsTabs({ projectId, workflowId }: ScheduleMetricsTabsProps) {
  const t = useT();
  const [active, setActive] = useState<TabKey>('schedule');
  const tabRefs = useRef<Partial<Record<TabKey, HTMLButtonElement | null>>>({});

  const onTabKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    const index = TAB_ORDER.indexOf(active);
    let next: TabKey | null = null;
    if (event.key === 'ArrowRight') {
      next = TAB_ORDER[(index + 1) % TAB_ORDER.length];
    } else if (event.key === 'ArrowLeft') {
      next = TAB_ORDER[(index - 1 + TAB_ORDER.length) % TAB_ORDER.length];
    }
    if (next !== null) {
      event.preventDefault();
      setActive(next);
      // WAI-ARIA tabs：roving tabindex 移动后焦点随行（review P2-12）。
      tabRefs.current[next]?.focus();
    }
  };

  return (
    <section aria-labelledby="wf-schedule-metrics-heading" className="space-y-2">
      <h3 id="wf-schedule-metrics-heading" className="text-micro font-semibold uppercase tracking-wide text-ink-muted">
        {t('workflowSchedule.tabs.schedule')} · {t('workflowSchedule.tabs.metrics')}
      </h3>
      <div role="tablist" aria-label={t('workflowSchedule.tabs.schedule')} className="flex gap-1">
        {TAB_ORDER.map((key) => (
          <button
            key={key}
            ref={(el) => { tabRefs.current[key] = el; }}
            type="button"
            role="tab"
            id={`wf-sm-tab-${key}`}
            aria-selected={active === key}
            aria-controls={`wf-sm-panel-${key}`}
            tabIndex={active === key ? 0 : -1}
            onKeyDown={onTabKeyDown}
            onClick={() => setActive(key)}
            data-testid={`wf-sm-tab-${key}`}
            className={`rounded border px-2 py-1 text-[11px] ${
              active === key
                ? 'border-transparent bg-[var(--agent-accent,#16a34a)] text-white'
                : 'border-edge-subtle text-ink-secondary hover:bg-surface-sunken'
            }`}
          >
            {t(key === 'schedule'
              ? 'workflowSchedule.tabs.schedule'
              : 'workflowSchedule.tabs.metrics')}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`wf-sm-panel-${active}`}
        aria-labelledby={`wf-sm-tab-${active}`}
      >
        {active === 'schedule' ? (
          <SchedulePanel projectId={projectId} workflowId={workflowId} />
        ) : (
          <MetricsPanel projectId={projectId} workflowId={workflowId} />
        )}
      </div>
    </section>
  );
}

export default ScheduleMetricsTabs;
