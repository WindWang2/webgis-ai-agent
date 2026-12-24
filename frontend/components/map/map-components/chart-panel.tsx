'use client';
import { bboxIntersects, geometryBBox } from '@/lib/utils/geo';
import React, { useEffect, useSyncExternalStore } from 'react';
import type { ChartData } from '@/lib/types';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { useHudStore } from '@/lib/store/useHudStore';
import { adaptChartData } from '@/lib/chart-adapter';
import { ChartCore } from '@/components/chat/chart-core';
import { getCachedChartArtifact } from '@/lib/map-components/chart-artifact';
import { useChartArtifactData } from '@/lib/map-components/use-chart-artifact';
import { registerComponentRenderer } from './registry';
import { resolveVariant } from './helpers';
import { FloatingChrome, usePlacementPatchedComponent } from './floating-chrome';
import type { RendererContext } from './types';
import {
  clearSelection,
  getSelection,
  getSelectionGeneration,
  publishSelection,
  subscribeSelection,
} from '@/lib/selection/selection-store';
import { emitChartSelectionChanged } from '@/lib/interaction/bus';
import {
  getViewportContext,
  getViewportGeneration,
  subscribeViewportContext,
} from '@/lib/selection/viewport-context';
import { registerChartRenderState, unregisterChartRenderState } from '@/lib/map-components/chart-render-registry';
import { commitComponentPatch } from '@/lib/mapspec/component-mutation';
import { isMvtLayer } from '@/lib/store/layer-data';
import { useViewportAggregate } from '@/lib/map-components/viewport-aggregate';
import { useT } from '@/lib/i18n/useT';

/**
 * chart_panel 渲染器（D2）：MapSpec 图表面板。
 * - 数据通道：options.chart inline（adaptChartData 校验）或 options.chartRef
 *   （ref:chart-* → chart-artifact 模块按会话拉取，模块缓存 + 去重）；
 * - variant：default | compact（高 160 + 紧凑内边距）| transparent（去卡片
 *   底）| report（标题强调）；未知 variant 确定性回退 default；
 * - 失败/空数据渲染降级卡片（图表数据不可用 / 暂无图表数据），绝不崩 chrome。
 */

const CHART_PANEL_VARIANTS = new Set(['default', 'compact', 'transparent', 'report']);

// V4：kind 变体词表（chart_kinds native 子集；与 descriptor.variants 同表）。
// kind 变体是目录的 preset 句柄：variant 即图表类型预设（chart_switch_type
// Agent 命令也走 variant 通道）。
const CHART_KIND_VARIANTS = new Set([
  'bar', 'horizontal_bar', 'grouped_bar', 'stacked_bar',
  'line', 'area', 'scatter', 'histogram', 'box_plot',
  'pie', 'donut', 'radar', 'rose', 'timeseries', 'cumulative',
  'heat_matrix', 'kpi_card', 'ranking_list',
]);

/** kind 变体归属同 data-shape 家族才允许类型改写（防止 xy/矩阵数据被
 * 强转成 bar —— 形状不兼容时保持 payload 自带类型，诚实不硬转）。 */
const SERIES_SHAPE_KINDS = new Set([
  'bar', 'horizontal_bar', 'line', 'area', 'histogram',
  'pie', 'donut', 'timeseries', 'cumulative', 'rose',
]);

function resolvePanelVariant(component: MapSpecComponent): string {
  const variant = resolveVariant(component, 'default');
  return CHART_PANEL_VARIANTS.has(variant) ? variant : 'default';
}

function resolveKindPreset(component: MapSpecComponent): string | null {
  const variant = resolveVariant(component, 'default');
  return CHART_KIND_VARIANTS.has(variant) ? variant : null;
}

/** kind 预设应用：series-shape 家族内改写 type；其余形状保持原 type。 */
function applyKindPreset(chart: ChartData, kind: string | null): ChartData {
  if (!kind || chart.type === kind) return chart;
  if (!SERIES_SHAPE_KINDS.has(kind)) return chart;
  const seriesLike = chart.data.every(
    (p) => typeof p.name === 'string' && typeof p.value === 'number',
  );
  return seriesLike ? { ...chart, type: kind as ChartData['type'] } : chart;
}

/** 内容高度：compact 160；有显式面板高度时填满，否则与 chat 内嵌一致 200。 */
function contentHeight(variant: string, panelHeight: number | undefined): number | `${number}%` {
  if (typeof panelHeight === 'number' && panelHeight > 48) return '100%';
  return variant === 'compact' ? 160 : 200;
}

/* ── Workbench V4（Wave 5）：linked extent（视野联动过滤）──────────────────
 * options.extentLinked === true（显式 opt-in）时，图表数据点按绑定图层在
 * 当前视口内命中的要素属性（selectionField 值集）过滤展示。
 *
 * 无环设计：视口 → 图表是单向只读投影（viewport-context 是 transient
 * store，图表过滤不发布 selection、不改 MapSpec、不动视口）；图表自身的
 * 点击发布 selection（另一维度），selection 不驱动视口 —— 两个方向互不
 * 构成环。数据点没有绑定图层可过滤时如实展示全量（降级不伪装）。 */

/** 要素几何是否与 bbox 相交（有界采样：坐标序列取前 64 点近似）。导出仅供测试。 */
export function geometryIntersectsBbox(geometry: unknown, bbox: [number, number, number, number]): boolean {
  const geom = geometry as { type: string; coordinates: unknown } | null;
  const bounds = geometryBBox(geom);
  return bounds !== null && bboxIntersects(bounds, bbox);
}

/** 视口内命中要素的 selectionField 值集（有界 ≤ 512）。导出仅供测试。 */
export function visibleCategoryValues(
  source: unknown,
  field: string,
  bbox: [number, number, number, number],
): Set<string> | null {
  const fc = source as { features?: Array<{ geometry?: unknown; properties?: Record<string, unknown> }> } | null;
  if (!fc || !Array.isArray(fc.features) || fc.features.length === 0) return null;
  const out = new Set<string>();
  const cap = Math.min(fc.features.length, 5000);
  for (let i = 0; i < cap; i += 1) {
    const f = fc.features[i];
    const value = f?.properties?.[field];
    if (value == null) continue;
    if (geometryIntersectsBbox(f?.geometry, bbox)) {
      out.add(String(value));
      if (out.size >= 512) break;
    }
  }
  return out;
}

type ChartState =
  | { status: 'empty' }                    // 无 chart/chartRef
  | { status: 'loading' }                  // ref 拉取中
  | { status: 'unavailable' }              // 载荷非法 / 拉取失败
  | { status: 'ready'; chart: ChartData }; // 可渲染

/** inline 路径状态解析（chart 非法 → 不可用；两者皆无 → 空）。 */
function inlineChartState(component: MapSpecComponent): ChartState {
  const options = component.options ?? {};
  const inline = adaptChartData(options['chart']);
  if (inline) return { status: 'ready', chart: inline };
  if (options['chart'] === undefined) return { status: 'empty' };
  return { status: 'unavailable' };
}

/** ref 路径状态解析：本地 fetched 优先，其次模块缓存，未拉取 → loading。 */
function refChartState(chartRef: string, fetched: ChartData | null | undefined): ChartState {
  if (fetched !== undefined) {
    return fetched ? { status: 'ready', chart: fetched } : { status: 'unavailable' };
  }
  const cached = getCachedChartArtifact(chartRef);
  if (cached === undefined) return { status: 'loading' };
  return cached ? { status: 'ready', chart: cached } : { status: 'unavailable' };
}

function ChartPanelView({ component, ctx }: { component: MapSpecComponent; ctx?: RendererContext }) {
  const t = useT();
  const patched = usePlacementPatchedComponent(component);
  const variant = resolvePanelVariant(patched);
  const kindPreset = resolveKindPreset(patched);
  const placement = patched.placement;
  const panelHeight = placement?.mode === 'floating' ? placement.height : undefined;

  const options = patched.options ?? {};
  const chartRef = typeof options['chartRef'] === 'string' && options['chartRef'].trim()
    ? (options['chartRef'] as string)
    : '';
  // D4（qa-openapi-b2）：与 elevation_profile 同一 cursor 竞态缺陷 ——
  // 拉取/重试/代次订阅收敛至 useChartArtifactData（恢复流 cursor 迟到可重试）。
  const fetched = useChartArtifactData(chartRef);

  const state: ChartState = React.useMemo(() => chartRef ? refChartState(chartRef, fetched) : inlineChartState(patched), [chartRef, fetched, patched]);

  // Workspace V2（Goal D）：map ↔ chart 共享选择。
  // - chart→map（D3）：类别点击发布 select（layer_id + filter_field 协议），
  //   地图侧编译为要素过滤（仅过滤，不重查/不重建 —— live-spec 复用通道）；
  //   filter_field 缺席（组件未声明 selectionField）→ 仅状态高亮（D4 降级）；
  // - map→chart（D4）：selection.source=map 且 layer 匹配时，按本面板的
  //   selectionField 从有界属性快照推导高亮类别；
  // - 选择是 transient UI 状态：不写 MapSpec、不产生 mutation（见
  //   selection-store 契约）。
  useSyncExternalStore(subscribeSelection, getSelectionGeneration);
  const selection = getSelection();
  const selectionField = typeof options['selectionField'] === 'string'
    ? (options['selectionField'] as string)
    : '';
  const boundLayerId = typeof options['layerId'] === 'string' ? (options['layerId'] as string) : '';

  // Workbench V4（Wave 5）：视野联动（显式 opt-in：options.extentLinked）。
  const viewportGeneration = useSyncExternalStore(subscribeViewportContext, getViewportGeneration);
  const extentLinked = options['extentLinked'] === true;
  const extentFilterField = selectionField;

  // 面板卸载（隐藏 enabled:false / spec 移除 / dock 换页）时，清掉本面板
  // 发布的 chart 选择 —— 否则一张不可见图表面板的过滤会持续作用于地图
  // （无主的 stale filter）。只清自己 layer 上的 chart 选择（map/table
  // 来源的选择不受影响）。
  useEffect(() => {
    return () => {
      const sel = getSelection()
      if (sel && sel.source === 'chart' && sel.layer_id === boundLayerId) {
        clearSelection()
      }
    }
  }, [boundLayerId])
  // id 空间桥接（GIS review F18）：chart 绑定 spec 层 id，map 选择发布
  // HUD 行 id —— 两空间可能不同（_mapspecLayerId 别名）。命中任一即视为
  // 同一图层（别名缺席时如实只比原生键）。
  const selectionMatchesLayer =
    !!selection
    && !!boundLayerId
    && (selection.layer_id === boundLayerId
      || useHudStore
        .getState()
        .layers.some((row: { _mapspecLayerId?: string; id: string }) =>
          row._mapspecLayerId === boundLayerId && row.id === selection?.layer_id));
  const highlightedCategories =
    selection
    && selection.source === 'map'
    && selectionMatchesLayer
      && selectionField
      && selection.properties
      && selection.properties[selectionField] != null
        ? [String(selection.properties[selectionField])]
        : undefined;
  const handleSelectCategory =
    boundLayerId && state.status === 'ready'
      ? (name: string) => {
          const currentCategories = getSelection()?.selected_categories ?? [];
          const toggleOff =
            getSelection()?.source === 'chart' && currentCategories.length === 1
            && currentCategories[0] === name;
          if (toggleOff) {
            publishSelection('clear_selection', { source: 'chart', layer_id: boundLayerId });
            emitChartSelectionChanged({
              layerId: boundLayerId,
              field: selectionField || undefined,
              action: 'clear',
            });
            return;
          }
          publishSelection('select', {
            source: 'chart',
            layer_id: boundLayerId,
            selected_categories: [name],
            filter_field: selectionField || undefined,
            artifact_ref: chartRef || undefined,
          });
          // ADR-0285 D2：图表类别选择上行 IR（Agent 可见「图表里选了哪类」）。
          emitChartSelectionChanged({
            layerId: boundLayerId,
            field: selectionField || undefined,
            categories: [name],
          });
        }
      : null;

  // qa-rep5（Case-25）：平行坐标刷选批量上行 —— 命中行名集经同一
  // publishSelection 通道（categories 数组语义本就支持多值）；null = 清除。
  const handleBrushSelection =
    boundLayerId && state.status === 'ready'
      ? (names: string[] | null) => {
          if (!names || names.length === 0) {
            publishSelection('clear_selection', { source: 'chart', layer_id: boundLayerId });
            emitChartSelectionChanged({
              layerId: boundLayerId,
              field: selectionField || undefined,
              action: 'clear',
            });
            return;
          }
          publishSelection('select', {
            source: 'chart',
            layer_id: boundLayerId,
            selected_categories: names,
            filter_field: selectionField || undefined,
            artifact_ref: chartRef || undefined,
          });
          emitChartSelectionChanged({
            layerId: boundLayerId,
            field: selectionField || undefined,
            categories: names.slice(0, 20),
          });
        }
      : null;

  const title = typeof options['title'] === 'string' && options['title'].trim()
    ? (options['title'] as string)
    : state.status === 'ready'
      ? state.chart.title
      : t('map.chartPanel.defaultTitle');

  // 视口过滤投影（Wave 5）：绑定图层已落地 GeoJSON 且视口 bbox 在场时，
  // 按 selectionField 值集过滤数据点；无法判定时展示全量（诚实降级）。
  // useMemo 键在视口代数上 —— 视口未变时重渲不重扫（有界扫描预算）。
  const boundRow = useHudStore((s) =>
    boundLayerId ? s.layers.find((row: { _mapspecLayerId?: string; id: string }) =>
      row.id === boundLayerId || row._mapspecLayerId === boundLayerId) : undefined);
  const extentFilteredChart = React.useMemo(() => {
    void viewportGeneration; // External viewport store changes invalidate this projection.
    if (state.status !== 'ready' || !extentLinked || !extentFilterField || !boundRow) {
      return state.status === 'ready' ? state.chart : null;
    }
    const viewport = getViewportContext();
    if (!viewport?.bbox) return state.chart;
    const values = visibleCategoryValues(boundRow.source, extentFilterField, viewport.bbox);
    if (!values || values.size === 0) return state.chart;
    const filtered = state.chart.data.filter((p) => values.has(p.name));
    // 全不命中 = 视野内无该图层要素 —— 保留全量并降级（避免清空面板抖动）。
    return filtered.length > 0 ? { ...state.chart, data: filtered } : state.chart;
  }, [state, extentLinked, extentFilterField, boundRow, viewportGeneration]);

  // ── Track B（M7/M8）：MVT 层的视口统计走服务端聚合 ───────────────────
  // inline 层保留 Wave 5 本地过滤（≤5000 有界采样，上方 extentFilteredChart）；
  // MVT 大图层无内联要素 —— extentLinked 时以 /aggregate（bbox+group_by，
  // 全扫口径）为窗口真值，图表数据点替换为聚合计数，证据行随行披露。
  const viewport = getViewportContext();
  const mvtAggregateMode = !!(
    extentLinked && extentFilterField && boundRow && isMvtLayer(boundRow)
    && !(boundRow.source as { features?: unknown[] } | undefined)?.features?.length
  );
  const viewportAgg = useViewportAggregate({
    enabled: mvtAggregateMode,
    layer: boundRow,
    groupBy: extentFilterField,
    bbox: viewport?.bbox ?? null,
    generation: viewport?.generation ?? 0,
  });
  const mc = useT('mapChart');
  const mvtAggregateChart = React.useMemo(() => {
    if (!mvtAggregateMode || state.status !== 'ready' || viewportAgg.status !== 'ready') return null;
    const data = viewportAgg.rows
      .filter((r) => r.key !== null)
      // 溢出合并行（__other__ 哨兵/递进变体）本地化展示 —— 原始键不进轴标签
      .map((r) => ({
        name: typeof r.key === 'string' && r.key.startsWith('__other__')
          ? mc('agg.otherCategory')
          : String(r.key),
        value: r.count,
      }));
    if (!data.length) return null;
    // 组溢出行（__other__）保留 —— truncated 证据行披露其语义。
    return { ...state.chart, data };
  }, [mvtAggregateMode, state, viewportAgg, mc]);

  const displayChart = mvtAggregateChart ?? extentFilteredChart;

  const toggleExtentLinked = () => {
    void commitComponentPatch(patched.id, {
      options: { ...(options ?? {}), extentLinked: !extentLinked },
    }).catch(() => { /* 提交失败静默 —— 乐观面在 spec 回流时收敛 */ });
  };

  // V5 W5 rendered-state telemetry：把「面板是否真实渲染出带数据的
  // series」发布进观测注册表（RenderObservation.charts 消费，服务端
  // chart_required 数据级核验）。发布在渲染提交后一拍，零轮询。
  React.useEffect(() => {
    // review R2 #3：loading/取数中 = pending（非终态）—— 服务端对全 pending
    // 的观察按 warning 披露，绝不把取数竞速误判为「渲染了但无数据」error。
    const pending = state.status === 'loading'
      || (mvtAggregateMode && viewportAgg.status === 'loading');
    const ready = state.status === 'ready' && !!displayChart
      && Array.isArray(displayChart.data) && displayChart.data.length > 0;
    registerChartRenderState(String(patched.id ?? ''), {
      rendered: ready,
      data_points: ready ? displayChart.data.length : 0,
      pending,
    });
    return () => unregisterChartRenderState(String(patched.id ?? ''));
  }, [state.status, displayChart, patched.id, mvtAggregateMode, viewportAgg.status]);

  const bodyClass = variant === 'compact' ? 'p-1.5' : variant === 'report' ? 'p-3' : 'p-2';

  return (
    <FloatingChrome
      component={patched}
      title={title}
      topSlotIndexes={ctx?.topSlotIndexes}
      topSlotOffsets={ctx?.topSlotOffsets}
      testId="spec-chrome-chart-panel"
      dataVariant={variant}
      transparent={variant === 'transparent'}
      bodyClassName={bodyClass}
    >
      {state.status === 'ready' && displayChart ? (
        <>
          <ChartCore
            chart={applyKindPreset(displayChart, kindPreset)}
            height={contentHeight(variant, panelHeight)}
            highlightedCategories={highlightedCategories}
            onSelectCategory={handleSelectCategory}
            onBrushSelection={handleBrushSelection}
          />
          {/* SW-08：键盘可达的类别选择 —— recharts SVG 无键盘路径，原生
              select 提供 Tab/方向键/Enter 全等价入口；与点击同链
              （publishSelection + IR 上行），空值项 = 清除选择。 */}
          {handleSelectCategory && (displayChart.data?.length ?? 0) > 0 ? (() => {
            // 复审 P3-7：高亮类别可能不在当前 options（extent 过滤后类别被
            // 滤掉）——受控 select 的 value 必须存在于 options，否则浏览器
            // 显示空白且与"未选择"不可区分；回退 ''。
            const options = displayChart.data.map((d) => String(d.name));
            const current = highlightedCategories?.[0]
              ?? (selection?.source === 'chart' && selectionMatchesLayer
                ? selection.selected_categories[0] ?? ''
                : '');
            const safeValue = options.includes(current) ? current : '';
            return (
            <label
              className="mt-1 flex items-center gap-1.5 text-micro text-map-chrome-ink-muted"
              data-testid="chart-category-keyboard-row"
            >
              <span className="shrink-0">{mc('keyboardSelect')}</span>
              <select
                data-testid="chart-category-keyboard-select"
                className="min-w-0 flex-1 rounded-xs border border-map-chrome-edge bg-map-chrome-surface px-1 py-0.5 text-micro text-map-chrome-ink"
                value={safeValue}
                onChange={(e) => {
                  const value = e.target.value;
                  if (!value) {
                    if (boundLayerId) {
                      publishSelection('clear_selection', { source: 'chart', layer_id: boundLayerId });
                      emitChartSelectionChanged({
                        layerId: boundLayerId,
                        field: selectionField || undefined,
                        action: 'clear',
                      });
                    }
                    return;
                  }
                  handleSelectCategory(value);
                }}
              >
                <option value="">{mc('keyboardSelectNone')}</option>
                {displayChart.data.map((d) => (
                  <option key={String(d.name)} value={String(d.name)}>{String(d.name)}</option>
                ))}
              </select>
            </label>
            );
          })() : null}
          {mvtAggregateMode && viewportAgg.status === 'ready' && (
            <div
              data-testid="chart-agg-evidence"
              className="mt-1 flex flex-wrap items-center gap-x-2 text-micro text-map-chrome-ink-muted"
            >
              <span>
                {mc('agg.evidence', {
                  scanned: viewportAgg.meta.scanned,
                  matched: viewportAgg.meta.totalMatching ?? '?',
                  groups: viewportAgg.meta.groupCount,
                  revision: viewportAgg.meta.revision ?? '?',
                })}
              </span>
              {viewportAgg.meta.truncated && (
                <span className="rounded-xs bg-status-accent-soft px-1" data-testid="chart-agg-truncated">
                  {mc('agg.truncated')}
                </span>
              )}
              {viewportAgg.meta.nullKeyCount > 0 && (
                <span>{mc('agg.nullKeys', { count: viewportAgg.meta.nullKeyCount })}</span>
              )}
            </div>
          )}
          {mvtAggregateMode && viewportAgg.status === 'loading' && (
            <div className="mt-1 text-micro text-map-chrome-ink-muted" role="status">{mc('agg.loading')}</div>
          )}
          {mvtAggregateMode && viewportAgg.status === 'overlimit' && (
            <div className="mt-1 text-micro text-map-chrome-ink-muted" role="status">{mc('agg.overLimit')}</div>
          )}
          {mvtAggregateMode && viewportAgg.status === 'error' && (
            <div className="mt-1 text-micro text-map-chrome-ink-muted" role="status">{mc('agg.error')}</div>
          )}
          {boundLayerId && (
            <button
              type="button"
              aria-pressed={extentLinked}
              data-testid="chart-extent-linked"
              title={t('map.chartPanel.viewportLinked')}
              onClick={toggleExtentLinked}
              className="mt-1 rounded-xs px-1 py-0.5 text-micro text-map-chrome-ink-muted transition-colors hover:bg-surface-hover hover:text-map-chrome-ink"
            >
              {extentLinked ? t('map.chartPanel.extentLinkedOn') : t('map.chartPanel.extentLinkedOff')}
            </button>
          )}
        </>
      ) : (
        <div
          className="flex h-full min-h-16 items-center justify-center px-2 py-3 text-caption text-map-chrome-ink-muted"
          data-state={state.status}
          role="status"
        >
          {state.status === 'loading'
            ? t('map.chartPanel.loading')
            : state.status === 'unavailable'
              ? t('map.chartPanel.unavailable')
              : t('map.chartPanel.noData')}
        </div>
      )}
    </FloatingChrome>
  );
}

function ChartPanelRenderer(component: MapSpecComponent, _ctx: RendererContext) {
  return <ChartPanelView component={component} ctx={_ctx} />;
}

registerComponentRenderer('chart_panel', ChartPanelRenderer);
