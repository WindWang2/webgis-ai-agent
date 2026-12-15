'use client';
import React from 'react';
import type { MapSpecComponent, StyleMethod } from '@/lib/mapspec-compiler/types';
import { sizeForValue } from '@/lib/thematic-authoring/contracts';
import { registerComponentRenderer } from './registry';
import { positionClass, resolveVariant, stackedBottomStyle } from './helpers';
import type { RendererContext } from './types';
import type { LegendSpec } from '@/lib/map-kit/types';
import { deriveLegendModel } from '@/lib/map-kit/legend-model';
import { isLayerEffectivelyVisible } from '@/lib/map-components/layer-presentation';
import { t as tNow } from '@/lib/i18n/t';
import {
  legendClassCount,
  legendMethodLabel,
  legendNodataLabel,
  legendOutOfRangeLabel,
  legendUnitSuffix,
} from '@/lib/layout/legend-labels';

/** AC-07（P7）：v2 消费面 —— nodata 标签覆写 / 单位尾注 / method /
 * out_of_range 条目 / k 类目数。单一实现在此处，两个渲染器共用。 */
function v2NodataSwapped(legend: LegendSpec, entries: { color: string; label: string }[]) {
  const nodata = (legend as unknown as { nodata?: { color?: string; label?: string } }).nodata;
  if (!nodata) return entries;
  const label = legendNodataLabel(legend);
  const swapped = [...entries];
  if (swapped.length) {
    // legend-model 的 nodata 条目（color 在场时）恒在末尾 —— 覆写其标签，
    // 并消费 v2 的 nodata 颜色（若声明）
    const last = swapped[swapped.length - 1];
    swapped[swapped.length - 1] = {
      color: nodata.color || last.color,
      label,
    };
  } else {
    // label-only nodata（无 color）：以无填充条目呈现（渲染为虚线框）
    swapped.push({ color: nodata.color ?? '', label });
  }
  return swapped;
}

function legendForComponent(component: MapSpecComponent, ctx: RendererContext): LegendSpec | undefined {
  const spec = ctx.spec;
  const visible = (l: unknown) => isLayerEffectivelyVisible(
    l as never, ctx.pendingPresentation, ctx.pendingRemoved, ctx.visibleMountSpecIds,
  );
  const layerId = (component as unknown as { options?: Record<string, unknown> }).options?.['layerId'];
  if (typeof layerId === 'string' && layerId && spec) {
    const layer = spec.layers.find((l) => l.id === layerId) as unknown as { legend_spec?: LegendSpec } | undefined;
    // 绑定层已被收起（轮次聚焦/用户隐藏）→ 图例自弃，不做幽灵图例。
    if (layer && !visible(layer)) return undefined;
    if (layer?.legend_spec) return layer.legend_spec;
  }
  // V4：legend 类型自动发现扩展 —— bivariate/continuous 色阵与连续色带
  // 也参与兜底发现（显式 layerId 绑定仍优先）。
  // 注：'continuous' 不进发现词表 —— legendEntries 无 continuous 分支
  //（连续色带由 colorbar 组件承接，图例卡兜底会渲染空卡）
  const wanted: Record<string, string[]> = {
    // G41：canonical 可靠性双通道图例也参与兜底发现（专用渲染器分支消费）。
    legend: ['graduated', 'bivariate', 'reliability_dual_channel'],
    categorical_legend: ['categorical'],
  };
  const types = wanted[component.type] ?? [];
  const found = spec?.layers.find((l) => {
    if (!visible(l)) return false;
    const ls = (l as unknown as { legend_spec?: { type?: string } }).legend_spec;
    return ls != null && (types.length === 0 || types.includes(String(ls.type ?? '')));
  }) as unknown as { legend_spec?: LegendSpec } | undefined;
  return found?.legend_spec;
}

// W5（ADR-0120）：条目推导收敛至 legend-model 单源 —— 本函数保持签名作为
// live 呈现层薄壳（slice(0,8) 呈现语义仍在调用点）。行为 delta（收敛表）：
// categorical 无色条目由"丢弃"改为 #888 兜底（不静默丢数据）；
// graduated cap 由 min() 改为 min(max(,0),) 防负数。
// 注：continuous/bivariate 无通用条目分支（专用组件承接，模型 kind 分派）。
export function legendEntries(legend: LegendSpec | undefined): { color: string; label: string }[] {
  const model = deriveLegendModel(legend);
  if (!model) return [];
  if (legend?.type === 'bivariate' || legend?.type === 'continuous' || legend?.type === 'divergent') {
    // 专用渲染器语义：通用条目卡不消费这些 kind（保留原 [] 行为）
    return [];
  }
  return model.entries.map((e) => ({ color: e.color, label: e.label }));
}

// D7：legend 族 variant —— compact（紧凑内边距/行距）| academic（缺省现状）
// | report（卡片 + 标题强调条）| presentation（大字演示）。未知 variant 确定性
// 回退 academic。
// presentation（视觉闭环 QA Case 8：面向老年 / 低视力观众）：与 title 的
// presentation 同一变体名 —— 文字升到工作台最大字号档、条目用全对比墨色、
// 色样同比放大；仍是同一份 legend_spec，只是整饰变大。
function legendVariantClasses(variant: string): { root: string; title: string; text: string; ink: string; swatch: string } {
  if (variant === 'presentation') {
    return {
      root: 'px-3 py-2',
      title: 'text-heading font-semibold',
      text: 'text-body font-medium',
      ink: 'text-map-chrome-ink',
      swatch: 'h-4 w-7',
    };
  }
  if (variant === 'compact') {
    return { root: 'px-1.5 py-1', title: 'text-micro font-medium', text: 'text-micro', ink: 'text-map-chrome-ink-muted', swatch: 'h-2.5 w-4' };
  }
  if (variant === 'report') {
    return { root: 'px-3 py-2', title: 'border-b border-map-chrome-border pb-1 text-caption font-semibold', text: 'text-micro', ink: 'text-map-chrome-ink-muted', swatch: 'h-2.5 w-4' };
  }
  return { root: 'px-2 py-1.5', title: 'text-micro font-medium', text: 'text-micro', ink: 'text-map-chrome-ink-muted', swatch: 'h-2.5 w-4' };
}

/** G41 canonical 格子（屏幕序）与旧 legend.colors 行主序兼容读取。 */
interface G41Cell {
  class_index: number;
  color: string;
  count: number;
  empty?: boolean;
  row_interval?: { label: string } | null;
  col_interval?: { label: string } | null;
}

function BivariateMatrix({ legend, title }: { legend: LegendSpec; title?: string }) {
  // V4：3×3 双变量色阵（行=变量 B，列=变量 A；颜色与 paint match 逐格同源）
  const raw = legend as unknown as {
    colors?: string[];
    n?: number;
    label_a?: string;
    label_b?: string;
    cells?: G41Cell[];
    axes?: { row?: { arrow?: string; unit?: string | null }; col?: { unit?: string | null } };
    counts?: { valid_pairs?: number };
    missing?: { label?: string; count?: number };
    boundary_rule?: string;
  };
  const colors = raw.colors ?? [];
  const nRaw = Number(raw.n ?? 3);
  const n = Number.isFinite(nRaw) ? Math.min(4, Math.max(2, Math.trunc(nRaw))) : 3;
  const labelA = String(raw.label_a ?? '');
  const labelB = String(raw.label_b ?? '');
  if (colors.length < n * n) return null;
  // canonical 在场时用屏幕序 cells（其颜色/计数/区间来自服务端同一份合同），
  // 旧 bivariate 图仍按 legend.colors 行主序显示，**逐字节兼容**（B04）：
  // 缺 cells 时不输出任何 data-g41-* 属性，也不显示虚构的 n=-1（复审 P2）。
  const hasCells = Array.isArray(raw.cells) && raw.cells.length === n * n;
  const cells: G41Cell[] = hasCells
    ? (raw.cells as G41Cell[])
    : Array.from({ length: n * n }, (_, i) => ({
        class_index: i, color: colors[i], count: -1,
        row_interval: null, col_interval: null,
      }));
  const rowArrow = raw.axes?.row?.arrow === 'down' ? '↓' : '↑';
  return (
    <div data-testid="spec-chrome-bivariate-legend" className="map-chrome absolute z-30 rounded-chrome px-2 py-1.5 bottom-8 left-2" data-component-anchor>
      {title && <div className="text-micro font-medium text-map-chrome-ink">{title}</div>}
      <div className="mt-1 flex flex-col gap-0.5">
        <div className="flex items-center gap-1">
          <span className="w-4 text-right text-micro text-map-chrome-ink-muted" aria-hidden>{rowArrow}{labelB.slice(0, 4)}</span>
          <div className="grid gap-px" style={{ gridTemplateColumns: `repeat(${n}, 14px)` }}>
            {cells.map((c, i) => (
              hasCells ? (
                <span key={i} aria-hidden className="h-3.5 w-3.5"
                  data-g41-cell={c.class_index}
                  data-g41-count={c.count}
                  data-g41-empty={c.empty ? 'true' : undefined}
                  title={`#${c.class_index} · ${c.col_interval?.label ?? ''} / ${c.row_interval?.label ?? ''} · n=${c.count}`}
                  style={{ background: c.color }} />
              ) : (
                <span key={i} aria-hidden className="h-3.5 w-3.5"
                  style={{ background: c.color }} />
              )
            ))}
          </div>
        </div>
        <div className="flex items-center gap-1 text-micro text-map-chrome-ink-muted">
          <span className="w-4" aria-hidden />
          <span>→{labelA.slice(0, 10)}</span>
        </div>
      </div>
      {raw.counts && (
        <div className="mt-1 max-w-[160px] break-words text-micro text-map-chrome-ink-muted"
             data-testid="spec-chrome-bivariate-caption">
          {tNow('map.legends.bivariatePairs', { count: raw.counts.valid_pairs ?? 0 })}
          {raw.missing ? ` · ${raw.missing.label}: ${raw.missing.count ?? 0}` : ''}
          {raw.axes?.col?.unit || raw.axes?.row?.unit
            ? ` · ${tNow('map.legends.bivariateUnits', {
                a: raw.axes?.col?.unit || '—', b: raw.axes?.row?.unit || '—',
              })}`
            : ''}
        </div>
      )}
    </div>
  );
}

/** G41 可靠性双通道图例：估计色阶 + 具体误差量名/单位/level/方向/缺失。 */
function ReliabilityLegend({ legend, title }: { legend: LegendSpec; title?: string }) {
  const raw = legend as unknown as {
    estimate?: { label?: string; unit?: string | null; palette_colors?: string[] };
    measure?: { kind?: string; level?: number; unit_note?: string; visual_meaning?: string; source?: string };
    channel?: { kind?: string; clip?: string };
    buckets?: Array<{ key: string; label: string; output: number; count: number }>;
    missing?: { label?: string; count?: number; policy?: string };
  };
  return (
    <div data-testid="spec-chrome-reliability-legend"
         className="map-chrome absolute z-30 rounded-chrome px-2 py-1.5 bottom-8 left-2"
         data-component-anchor>
      {title && <div className="text-micro font-medium text-map-chrome-ink">{title}</div>}
      <div className="mt-1 flex gap-px">
        {(raw.estimate?.palette_colors ?? []).slice(0, 7).map((c, i) => (
          <span key={i} aria-hidden className="h-3.5 w-3.5" style={{ background: c }} />
        ))}
      </div>
      <div className="mt-1 max-w-[190px] break-words text-micro text-map-chrome-ink-muted">
        {raw.estimate?.label} · {tNow('map.legends.reliabilityUnit', {
          unit: raw.estimate?.unit || '—',
        })}
      </div>
      <div className="mt-0.5 max-w-[190px] break-words text-micro text-map-chrome-ink-muted"
           data-testid="spec-chrome-reliability-measure">
        {tNow('map.legends.reliabilityMeasure', {
          kind: raw.measure?.kind ?? '—', level: raw.measure?.level ?? '—',
        })}
      </div>
      <div className="mt-0.5 max-w-[190px] break-words text-micro text-map-chrome-ink-muted">
        {raw.measure?.unit_note}
      </div>
      <div className="mt-1 flex gap-px">
        {(raw.buckets ?? []).slice(0, 10).map((b) => (
          <span key={b.key} aria-hidden className="h-2.5 w-2.5"
            data-g41-bucket={b.key} data-g41-bucket-count={b.count}
            title={`${b.label} · n=${b.count}`}
            style={{ background: '#64748b', opacity: b.output <= 1 ? b.output : 1 }} />
        ))}
      </div>
      <div className="mt-0.5 max-w-[190px] break-words text-micro text-map-chrome-ink-muted">
        {raw.measure?.visual_meaning}
      </div>
      <div className="mt-0.5 max-w-[190px] break-words text-micro text-map-chrome-ink-muted">
        {raw.missing?.label}: {raw.missing?.count ?? 0} · {raw.missing?.policy}
      </div>
    </div>
  );
}

/** 比例符号 / 线宽图例的数值样本（视觉闭环 QA Case 6 / 10）。
 *
 *  直接读绑定层的 `paint.radius` / `paint.width` StyleMethod —— 与地图上的
 * 表达式同源；min / mid / max 三档经同一尺寸函数求值（面积线性走 sqrt
 * 变换），所以图例圆和地图圆逐点一致。此前尺寸图例是写死的三个定值圆、
 * 没有任何数值，读者无从知道「多大代表多少」。非数据驱动的定值 → null
 * （维持定值圆）。 */
function sizeLegendSamples(
  component: MapSpecComponent,
  ctx: RendererContext,
  channel: 'radius' | 'width',
): { field: string; maxSize: number; items: { value: number; size: number }[] } | null {
  const spec = ctx.spec;
  const layerId = (component as unknown as { options?: Record<string, unknown> }).options?.['layerId'];
  if (typeof layerId !== 'string' || !layerId || !spec) return null;
  const layer = spec.layers.find((l) => l.id === layerId) as unknown as {
    paint?: { radius?: StyleMethod; width?: StyleMethod };
  } | undefined;
  // 尺寸图例：优先圆半径，其次是线宽（同一「按字段定大小」契约）
  const method = channel === 'radius' ? (layer?.paint?.radius ?? layer?.paint?.width) : layer?.paint?.width;
  if (!method || typeof method !== 'object' || method.method !== 'interpolate') return null;
  const stops = method.stops.filter(
    (s): s is [number, number] => Array.isArray(s) && Number.isFinite(s[0]) && Number.isFinite(s[1]),
  );
  if (stops.length < 2) return null;
  const first = stops[0];
  const last = stops[stops.length - 1];
  const areaSqrt = method.output_transform === 'sqrt';
  const ch = {
    min_value: first[0],
    max_value: last[0],
    min_size: areaSqrt ? Math.sqrt(first[1]) : first[1],
    max_size: areaSqrt ? Math.sqrt(last[1]) : last[1],
    scaling: areaSqrt ? 'area_sqrt' : 'linear',
  };
  if (!(ch.max_size > 0) || ch.max_value === ch.min_value) return null;
  const mid = (ch.min_value + ch.max_value) / 2;
  const items = [ch.min_value, mid, ch.max_value]
    .map((value) => ({ value, size: sizeForValue(value, ch) }))
    .filter((i): i is { value: number; size: number } => i.size !== null && i.size > 0);
  return items.length ? { field: method.field, maxSize: ch.max_size, items } : null;
}

/** 千分位；非整数保留 3 位有效数字。 */
function formatLegendValue(v: number): string {
  if (!Number.isFinite(v)) return '';
  return Number.isInteger(v)
    ? v.toLocaleString('en-US')
    : v.toLocaleString('en-US', { maximumSignificantDigits: 3 });
}

function LegendRenderer(component: MapSpecComponent, ctx: RendererContext) {
  const legend = legendForComponent(component, ctx);
  if (!legend) return null;
  const variant = resolveVariant(component, 'academic');
  // V4：composite 变体显式要求多图层复合（优先于单图层类型分派）
  if (variant === 'composite') {
    return renderComposite(component, ctx, variant);
  }
  // V4：双变量色阵图例 —— legend.type === 'bivariate'（bivariate_choropleth
  // / bivariate_raster 的 legend_spec 同源投影）
  if (legend.type === 'bivariate') {
    return <BivariateMatrix legend={legend} title={(legend as unknown as { title?: string }).title} />;
  }
  // G41：可靠性双通道图例必须有具体误差量名/单位/level/方向/缺失，
  // 不能只输出一条没有量名的透明梯度（专用渲染器，不落通用条目卡）。
  if (legend.type === 'reliability_dual_channel') {
    return <ReliabilityLegend legend={legend} title={(legend as unknown as { title?: string }).title} />;
  }
  const entries = legendEntries(legend);
  if (!entries.length) return null;
  const classes = legendVariantClasses(variant);
  // V4：size 变体 —— 比例符号尺寸图例（半径 ∝ sqrt(value) 契约的可视化）
  if (variant === 'size') {
    const samples = sizeLegendSamples(component, ctx, 'radius');
    const title = `${tNow('map.legends.sizeTitle')}${samples?.field ? ` · ${samples.field}` : ''}`;
    return (
      <div data-testid="spec-chrome-legend" data-variant={variant} style={stackedBottomStyle(component, ctx.bottomSlotIndexes, ctx.bottomSlotOffsets)} className={`map-chrome absolute z-30 rounded-chrome ${classes.root} ${positionClass(component)}`} aria-label={tNow('map.legends.sizeAria')}>
        <div className={`${classes.title} text-map-chrome-ink`}>{title}</div>
        {samples ? (
          // 数值样本：小 → 大自上而下（最大的在最下），每个圆旁标它代表的数值
          <div data-testid="spec-chrome-legend-size-samples" className="mt-1 flex flex-col gap-1">
            {samples.items.map((s, i) => (
              <div key={i} className="flex items-center gap-2">
                <span aria-hidden className="flex shrink-0 items-center justify-center" style={{ width: samples.maxSize * 2 + 4 }}>
                  <span className="rounded-full border border-map-chrome-border bg-map-chrome-ink/20" style={{ width: s.size * 2, height: s.size * 2 }} />
                </span>
                <span className={`${classes.text} tabular-nums ${classes.ink}`}>{formatLegendValue(s.value)}</span>
              </div>
            ))}
          </div>
        ) : (
          <div className="mt-1 flex items-end gap-2">
            {[6, 10, 15].map((r, i) => (
              <span key={i} aria-hidden className="rounded-full border border-map-chrome-border bg-map-chrome-ink/20" style={{ width: r * 2, height: r * 2 }} />
            ))}
          </div>
        )}
      </div>
    );
  }
  // V4：line 变体 —— 线宽分级图例（graduated_line/network_flow 同契约）
  if (variant === 'line') {
    // 线宽数值样本：绑定层 paint.width 是数据驱动时，用真实线宽 + 数值
    const widthSamples = sizeLegendSamples(component, ctx, 'width');
    return (
      <div data-testid="spec-chrome-legend" data-variant={variant} style={stackedBottomStyle(component, ctx.bottomSlotIndexes, ctx.bottomSlotOffsets)} className={`map-chrome absolute z-30 rounded-chrome ${classes.root} ${positionClass(component)}`} aria-label={tNow('map.legends.widthAria')}>
        <div className={`${classes.title} text-map-chrome-ink`}>{tNow('map.legends.widthTitle')}{widthSamples?.field ? ` · ${widthSamples.field}` : ''}</div>
        <div className="mt-1 flex flex-col gap-1">
          {(widthSamples?.items.map((s) => ({ width: s.size, label: formatLegendValue(s.value) })) ?? [1, 2.5, 4.5].map((w, i) => ({ width: w, label: entries[i]?.label ?? '' }))).map((row, i) => (
            <div key={i} className="flex items-center gap-1.5">
              <span aria-hidden className="inline-block w-5 shrink-0 rounded-sm bg-map-chrome-ink" style={{ height: Math.max(1, row.width) }} />
              <span className={`${classes.text} tabular-nums ${classes.ink}`}>{row.label}</span>
            </div>
          ))}
        </div>
      </div>
    );
  }
  const compact = variant === 'compact';
  // V3（ADR-0238 D3）：horizontal —— 图例项横向排布换行（窄图幅横向空间
  // 充裕时），其余变体保持纵向。
  const layoutClass = variant === 'horizontal'
    ? `flex flex-row flex-wrap ${compact ? 'mt-0.5 gap-x-2 gap-y-0.5' : 'mt-1 gap-x-3 gap-y-1'}`
    : `flex flex-col ${compact ? 'mt-0.5 gap-0.5' : 'mt-1 gap-1'}`;
  // V4：uncertainty 变体 —— 分级条目按透明度递减渲染（与
  // UNCERTAINTY_OPACITY 的 fill-opacity 反向插值契约一致：越透明越不确定）
  const opacityFor = (idx: number) => variant === 'uncertainty' ? 0.25 + (0.6 * idx) / Math.max(1, entries.length - 1) : 1;
  // AC-07（P7）：v2 字段族
  const v2Entries = v2NodataSwapped(legend, entries);
  const unitSuffix = legendUnitSuffix(legend);
  const methodLabel = legendMethodLabel(legend);
  const outOfRange = legendOutOfRangeLabel(legend);
  const classCount = legendClassCount(legend);
  return (
    <div data-testid="spec-chrome-legend" data-variant={variant} style={stackedBottomStyle(component, ctx.bottomSlotIndexes, ctx.bottomSlotOffsets)} className={`map-chrome absolute z-30 rounded-chrome ${classes.root} ${positionClass(component)}`} aria-label={`${tNow('map.legends.graduatedAria')}${variant === 'horizontal' ? tNow('map.legends.horizontalSuffix') : ''}${variant === 'uncertainty' ? tNow('map.legends.uncertaintySuffix') : ''}`}>
      {(legend as unknown as { title?: string }).title && (
        <div className={`text-map-chrome-ink ${classes.title}`}>
          {(legend as unknown as { title: string }).title}
        </div>
      )}
      {methodLabel && (
        <div data-testid="spec-chrome-legend-method" className={`${classes.text} ${classes.ink}`}>{methodLabel}</div>
      )}
      <div className={layoutClass}>
        {v2Entries.slice(0, 8).map((e, j) => (
          <div key={j} className="flex items-center gap-1.5">
            <span aria-hidden className={`${classes.swatch} rounded-sm ${e.color ? '' : 'border border-dashed border-map-chrome-border'}`} style={{ background: e.color || undefined, opacity: opacityFor(j) }} />
            <span className={`${classes.text} tabular-nums ${classes.ink}`}>{e.label}</span>
          </div>
        ))}
        {outOfRange && (
          <div data-testid="spec-chrome-legend-out-of-range" className="flex items-center gap-1.5">
            <span aria-hidden className={`${classes.swatch} rounded-sm border border-dashed border-map-chrome-border`} />
            <span className={`${classes.text} ${classes.ink}`}>{outOfRange}</span>
          </div>
        )}
        {v2Entries.length > 8 && (
          // W7：溢出指示（导出件为全集 —— 差异由导出侧 legend_entries_truncated
          // 诊断披露，live 侧如实告知还有 N 条未示）。
          <div className={`${classes.text} ${classes.ink}`} aria-label={tNow('map.legends.moreHidden', { count: v2Entries.length - 8 })}>…+{v2Entries.length - 8}</div>
        )}
      </div>
      {(unitSuffix || classCount > 0) && (
        <div data-testid="spec-chrome-legend-unit" className={`mt-0.5 ${classes.text} ${classes.ink}`}>
          {unitSuffix}
          {unitSuffix && classCount > 0 ? ' · ' : ''}
          {classCount > 0 ? tNow('map.legends.classCount', { count: classCount }) : ''}
        </div>
      )}
      {variant === 'uncertainty' && (
        <div className={`mt-1 border-t border-map-chrome-border pt-0.5 ${classes.text} ${classes.ink}`}>{tNow('map.legends.opacityHint')}</div>
      )}
    </div>
  );
}

// V4：composite 变体 —— 多层复合图例（所有携带 legend_spec 的图层分组）
function renderComposite(component: MapSpecComponent, ctx: RendererContext, variant: string) {
  const allGroups = (ctx.spec?.layers ?? [])
    .map((l) => l as unknown as { id: string; legend_spec?: LegendSpec & { title?: string } })
    .filter((l) => l.legend_spec != null
      && isLayerEffectivelyVisible(l as never, ctx.pendingPresentation, ctx.pendingRemoved, ctx.visibleMountSpecIds));
  const groups = allGroups.slice(0, 3);
  return (
    <div data-testid="spec-chrome-legend" data-variant={variant} style={stackedBottomStyle(component, ctx.bottomSlotIndexes, ctx.bottomSlotOffsets)} className={`map-chrome absolute z-30 rounded-chrome px-2 py-1.5 ${positionClass(component)}`} aria-label={tNow('map.legends.compositeAria')}>
      {groups.map((g) => {
        const gEntries = legendEntries(g.legend_spec).slice(0, 6);
        if (!gEntries.length) return null;
        return (
          <div key={g.id} className="mb-1 last:mb-0">
            <div className="text-micro font-medium text-map-chrome-ink">{g.legend_spec?.title || g.id}</div>
            <div className="mt-0.5 flex flex-col gap-0.5">
              {gEntries.map((e, j) => (
                <div key={j} className="flex items-center gap-1.5">
                  <span aria-hidden className="h-2.5 w-4 rounded-sm" style={{ background: e.color }} />
                  <span className="text-micro tabular-nums text-map-chrome-ink-muted">{e.label}</span>
                </div>
              ))}
            </div>
          </div>
        );
      })}
      {allGroups.length > groups.length && (
        <div className="text-micro text-map-chrome-ink-muted" aria-label={tNow('map.legends.moreHidden', { count: allGroups.length - groups.length })}>…+{allGroups.length - groups.length}</div>
      )}
    </div>
  );
}

function CategoricalLegendRenderer(component: MapSpecComponent, ctx: RendererContext) {
  const legend = legendForComponent(component, ctx);
  if (!legend || legend.type !== 'categorical') return null;
  const entries = legendEntries(legend);
  if (!entries.length) return null;
  const variant = resolveVariant(component, 'academic');
  const classes = legendVariantClasses(variant);
  const compact = variant === 'compact';
  const layoutClass = variant === 'horizontal'
    ? `flex flex-row flex-wrap ${compact ? 'mt-0.5 gap-x-2 gap-y-0.5' : 'mt-1 gap-x-3 gap-y-1'}`
    : `flex flex-col ${compact ? 'mt-0.5 gap-0.5' : 'mt-1 gap-1'}`;
  // AC-07（P7）：v2 字段族（与分级图例同一消费面）
  const v2Entries = v2NodataSwapped(legend, entries);
  const unitSuffix = legendUnitSuffix(legend);
  const classCount = legendClassCount(legend);
  return (
    <div data-testid="spec-chrome-categorical-legend" data-variant={variant} style={stackedBottomStyle(component, ctx.bottomSlotIndexes, ctx.bottomSlotOffsets)} className={`map-chrome absolute z-30 rounded-chrome ${classes.root} ${positionClass(component)}`} aria-label={`${tNow('map.legends.categoricalAria')}${variant === 'horizontal' ? tNow('map.legends.horizontalSuffix') : ''}`}>
      {(legend as unknown as { title?: string }).title && <div className={`text-map-chrome-ink ${classes.title}`}>{(legend as unknown as { title: string }).title}</div>}
      <div className={layoutClass}>
        {v2Entries.slice(0, 8).map((e, j) => (
          <div key={j} className="flex items-center gap-1.5">
            <span aria-hidden className={`${classes.swatch} rounded-sm ${e.color ? '' : 'border border-dashed border-map-chrome-border'}`} style={{ background: e.color || undefined }} />
            <span className={`${classes.text} ${classes.ink}`}>{e.label}</span>
          </div>
        ))}
      </div>
      {(unitSuffix || classCount > 0) && (
        <div data-testid="spec-chrome-categorical-legend-unit" className={`mt-0.5 ${classes.text} ${classes.ink}`}>
          {unitSuffix}
          {unitSuffix && classCount > 0 ? ' · ' : ''}
          {classCount > 0 ? tNow('map.legends.classCount', { count: classCount }) : ''}
        </div>
      )}
    </div>
  );
}

registerComponentRenderer('legend', LegendRenderer);
registerComponentRenderer('categorical_legend', CategoricalLegendRenderer);
