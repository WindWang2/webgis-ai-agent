'use client';
import React from 'react';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { registerComponentRenderer } from './registry';
import { resolveVariant } from './helpers';
import { FloatingChrome, usePlacementPatchedComponent } from './floating-chrome';
import type { RendererContext } from './types';
import { useT } from '@/lib/i18n/useT';

/**
 * statistics_panel 渲染器（D2）：统计摘要面板。
 * options.stats = {title?, items:[{label, value, unit?, emphasis?}]}；
 * 防御式校验（坏载荷 → 空态卡片，不崩 chrome）；variant default | compact | kpi。
 */

interface StatItem {
  label: string;
  value: string | number;
  unit?: string;
  emphasis?: boolean;
}

interface StatsPayload {
  title?: string;
  items: StatItem[];
}

/** 防御式解析：坏条目剔除，整体坏 → null（空态）。 */
function parseStats(raw: unknown): StatsPayload | null {
  if (!raw || typeof raw !== 'object') return null;
  const stats = raw as Record<string, unknown>;
  const itemsRaw = stats['items'];
  if (!Array.isArray(itemsRaw) || itemsRaw.length === 0) return null;
  const items: StatItem[] = [];
  for (const item of itemsRaw) {
    if (!item || typeof item !== 'object') continue;
    const rec = item as Record<string, unknown>;
    const label = rec['label'];
    const value = rec['value'];
    if (typeof label !== 'string' || !label.trim()) continue;
    if (typeof value !== 'number' && typeof value !== 'string') continue;
    const unit = typeof rec['unit'] === 'string' ? (rec['unit'] as string) : undefined;
    const emphasis = rec['emphasis'] === true;
    items.push({ label, value, unit, emphasis });
  }
  if (items.length === 0) return null;
  const title = typeof stats['title'] === 'string' ? (stats['title'] as string) : undefined;
  return { title, items };
}

function StatisticsPanelView({ component, ctx }: { component: MapSpecComponent; ctx?: RendererContext }) {
const t = useT();
  const patched = usePlacementPatchedComponent(component);
  // V3（ADR-0238 D3）：kpi —— 大数字指标卡（执行摘要/汇报场景）；
  // 未知变体回退 default（与 legend 族约定一致）。
  const rawVariant = resolveVariant(patched, 'default');
  const variant = rawVariant === 'compact' || rawVariant === 'kpi' ? rawVariant : 'default';
  const stats = parseStats(patched.options?.['stats']);
  const title = stats?.title || (variant === 'kpi' ? t('map.statsPanel.kpiTitle') : t('map.statsPanel.defaultTitle'));

  return (
    <FloatingChrome
      component={patched}
      title={title}
      topSlotIndexes={ctx?.topSlotIndexes}
      topSlotOffsets={ctx?.topSlotOffsets}
      testId="spec-chrome-statistics-panel"
      dataVariant={variant}
      bodyClassName={variant === 'compact' ? 'p-1.5' : variant === 'kpi' ? 'p-2' : 'p-2'}
    >
      {stats ? (
        <dl className={variant === 'kpi' ? 'grid grid-cols-2 gap-1.5' : `flex flex-col ${variant === 'compact' ? 'gap-0.5' : 'gap-1'}`}>
          {stats.items.map((item, i) => (
            <div
              key={`${item.label}#${i}`}
              data-emphasis={item.emphasis ? 'true' : undefined}
              className={
                variant === 'kpi'
                  ? `flex flex-col rounded-sm border-l-2 border-map-chrome-ink px-1.5 py-1 ${item.emphasis ? 'bg-[color:var(--surface-sunken)]' : ''}`
                  : `flex items-baseline justify-between gap-3 ${variant === 'compact' ? 'px-1 py-0.5' : 'px-1 py-1'} ${
                      item.emphasis
                        ? 'rounded-sm border-l-2 border-map-chrome-ink bg-[color:var(--surface-sunken)] font-semibold text-map-chrome-ink'
                        : 'text-map-chrome-ink-muted'
                    }`
              }
            >
              <dt className={variant === 'kpi' ? 'text-micro text-map-chrome-ink-muted' : 'min-w-0 truncate text-caption'}>{item.label}</dt>
              <dd className="flex shrink-0 items-baseline gap-1 tabular-nums">
                <span className={
                  variant === 'kpi'
                    ? 'text-title font-bold leading-tight text-map-chrome-ink'
                    : variant === 'compact'
                      ? 'text-caption font-medium text-map-chrome-ink'
                      : 'text-body font-medium text-map-chrome-ink'
                }>
                  {item.value}
                </span>
                {item.unit ? (
                  <span className="text-micro text-map-chrome-ink-muted">{item.unit}</span>
                ) : null}
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <div
          className="flex min-h-12 items-center justify-center px-2 py-3 text-caption text-map-chrome-ink-muted"
          data-state="empty"
          role="status"
        >
          {t('map.statsPanel.empty')}
        </div>
      )}
    </FloatingChrome>
  );
}

function StatisticsPanelRenderer(component: MapSpecComponent, _ctx: RendererContext) {
  return <StatisticsPanelView component={component} ctx={_ctx} />;
}

registerComponentRenderer('statistics_panel', StatisticsPanelRenderer);
