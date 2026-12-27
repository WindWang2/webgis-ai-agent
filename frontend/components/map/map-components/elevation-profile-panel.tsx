'use client';
import React, { useCallback, useEffect } from 'react';
import type { ChartData, ChartDataPoint } from '@/lib/types';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { ChartCore } from '@/components/chat/chart-core';
import { getCachedChartArtifact } from '@/lib/map-components/chart-artifact';
import { useChartArtifactData } from '@/lib/map-components/use-chart-artifact';
import { useProfileCursorStore } from '@/lib/store/useProfileCursorStore';
import { registerComponentRenderer } from './registry';
import { resolveVariant } from './helpers';
import { FloatingChrome, usePlacementPatchedComponent } from './floating-chrome';
import type { RendererContext } from './types';

/**
 * elevation_profile 渲染器（G3D05 / ADR-0275 线路高程剖面面板）。
 *
 * - 数据通道（与 chart_panel 同协议）：
 *   - inline `options.points = [{distance_m, elevation_m}...]`（≥2 点可画；
 *     不足 → 「剖面数据不足」占位）—— x = 距离（≥1000m 转 km 标签，孪生
 *     _profile_to_chart 同口径），y = 高程，单位 options.unit ?? 'm'；
 *   - `options.profileRef`（ref:profile-*）→ chart-artifact 工件通道
 *     （与 ref:chart-* 同一 GET /chart-artifacts/{ref} 拉取 + 模块缓存）；
 *     只接受剖面族折线载荷（非 ref:profile-* 不发请求；chart.type !== 'line'
 *     不可用 —— R4 评审 F208）；
 *     拉取失败/载荷不可用 → 「剖面数据不可用（ref 未绑定）」诚实占位，
 *     绝不虚构剖面；
 * - 标题「高程剖面」+ options.verticalDatum 在场时追加（基准：EGM96）；
 * - variant default | compact（compact 高 160 + 紧凑内边距）；
 * - aria：role="img" aria-label="高程剖面"（目录 accessibility 契约）。
 */

// 文案常量：G3D05 词条暂未入 messages/map.json（messages 面不归本组件
// 批次）；模块级非文案键位（no-hardcoded-cjk 门禁与 no-raw-cjk 守卫的
// obj:* 文案键位均不含这些键名），后续 i18n 批次键化时迁 messages。
const COPY = {
  panelTitle: '高程剖面',
  datumSuffixPrefix: '（基准：',
  datumSuffixSuffix: '）',
  yLabelPrefix: '高程（',
  yLabelSuffix: '）',
  xLabel: '线路里程',
  insufficient: '剖面数据不足',
  loading: '剖面数据加载中…',
  unavailable: '剖面数据不可用（ref 未绑定）',
  statsMaxPrefix: '最高 ',
  statsAscentPrefix: '累计爬升 ',
  statsSeparator: ' · ',
  statsUnit: 'm',
};

interface ProfilePoint {
  distance_m: number;
  elevation_m: number;
  /** qa-openapi-b2（Open-6）：采样点地理坐标（hover 联动载体，可选）。 */
  lon?: number;
  lat?: number;
}

/** 防御式解析 inline points：有限数值对（坏条目剔除，诚实不硬转）。 */
function parseProfilePoints(raw: unknown): ProfilePoint[] {
  if (!Array.isArray(raw)) return [];
  const out: ProfilePoint[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const rec = item as Record<string, unknown>;
    const d = rec['distance_m'];
    const e = rec['elevation_m'];
    if (typeof d !== 'number' || !Number.isFinite(d)) continue;
    if (typeof e !== 'number' || !Number.isFinite(e)) continue;
    const point: ProfilePoint = { distance_m: d, elevation_m: e };
    // lon/lat 可选穿透：两者皆有限数值才携带（缺一/坏值 → 不投毒联动）。
    const lon = rec['lon'];
    const lat = rec['lat'];
    if (
      typeof lon === 'number' && Number.isFinite(lon) &&
      typeof lat === 'number' && Number.isFinite(lat)
    ) {
      point.lon = lon;
      point.lat = lat;
    }
    out.push(point);
  }
  return out;
}

/**
 * 剖面统计（Open-6 AC3）：最高海拔 + 累计爬升。只依赖高程序列本身
 * （value 列），inline/ref 双通道同口径；爬升只累计上升段差分。
 */
function profileStats(values: number[]): { maxElevation: number; totalAscent: number } | null {
  if (values.length < 2) return null;
  let maxElevation = -Infinity;
  let totalAscent = 0;
  for (let i = 0; i < values.length; i += 1) {
    const v = values[i];
    if (v > maxElevation) maxElevation = v;
    if (i > 0) {
      const delta = v - values[i - 1];
      if (delta > 0) totalAscent += delta;
    }
  }
  if (!Number.isFinite(maxElevation)) return null;
  return { maxElevation, totalAscent };
}

/** 距离轴标签：≥1000m → km（孪生 _profile_to_chart 同口径）。 */
function distanceLabel(distanceM: number): string {
  return distanceM >= 1000
    ? `${(distanceM / 1000).toFixed(2)}km`
    : `${distanceM.toFixed(0)}m`;
}

function profileTitle(verticalDatum: string | undefined): string {
  return verticalDatum
    ? `${COPY.panelTitle}${COPY.datumSuffixPrefix}${verticalDatum}${COPY.datumSuffixSuffix}`
    : COPY.panelTitle;
}

/** 内容高度：compact 160；有显式面板高度时填满（chart_panel 同款规则）。 */
function contentHeight(variant: string, panelHeight: number | undefined): number | `${number}%` {
  if (typeof panelHeight === 'number' && panelHeight > 48) return '100%';
  return variant === 'compact' ? 160 : 200;
}

type ProfileState =
  | { status: 'insufficient' }                  // 无/不足 points 且无 ref
  | { status: 'loading' }                       // ref 拉取中
  | { status: 'unavailable' }                   // ref 拉取失败 / 载荷不可用
  | { status: 'ready'; chart: ChartData };      // 可渲染

/** 剖面族工件引用前缀（服务端 dispatch 缝按 prefix=profile 铸造 ref:profile-*）。 */
const PROFILE_REF_PREFIX = 'ref:profile-';

/**
 * 载荷资格判定（R4 评审 F208）：面板只渲染剖面族折线。服务端对 profileRef
 * 只校验 `ref:` 前缀，`ref:chart-*` 也能进来 —— 修复前只看 data.length，
 * 饼图被当作剖面渲染并算出「最高海拔 / 累计爬升」。非折线或不足 2 点 → null。
 */
function asProfileChart(chart: ChartData | null | undefined): ChartData | null {
  if (!chart || chart.type !== 'line' || !Array.isArray(chart.data) || chart.data.length < 2) {
    return null;
  }
  return chart;
}

function ElevationProfilePanelView({ component, ctx }: { component: MapSpecComponent; ctx?: RendererContext }) {
  const patched = usePlacementPatchedComponent(component);
  const variant = resolveVariant(patched, 'default') === 'compact' ? 'compact' : 'default';
  const placement = patched.placement;
  const panelHeight = placement?.mode === 'floating' ? placement.height : undefined;

  const options = patched.options ?? {};
  const points = parseProfilePoints(options['points']);
  const unit = typeof options['unit'] === 'string' && options['unit']
    ? (options['unit'] as string)
    : 'm';
  const verticalDatum = typeof options['verticalDatum'] === 'string' && options['verticalDatum']
    ? (options['verticalDatum'] as string)
    : undefined;
  const profileRefRaw = typeof options['profileRef'] === 'string' && options['profileRef'].trim()
    ? (options['profileRef'] as string)
    : '';
  // R4 评审 F208：非剖面族引用不进工件通道（不发请求），直接落 unavailable。
  const profileRef = profileRefRaw.startsWith(PROFILE_REF_PREFIX) ? profileRefRaw : '';
  const profileRefRejected = profileRefRaw !== '' && profileRef === '';
  const title = profileTitle(verticalDatum);
  // D4（qa-openapi-b2）：拉取/重试/cursor 代次订阅收敛至 useChartArtifactData
  // —— 恢复流 cursor 迟到时 generation 推进驱动重试（修复前永驻 unavailable）。
  const fetched = useChartArtifactData(profileRef);

  // hover 联动（Open-6）：点位携带有限 lon/lat → 写光标 store；否则清除
  // （移出/越界/ref 通道无坐标点 —— 联动优雅降级，绝不错位）。面板自身
  // 不订阅 store，写入只驱动孤立 overlay 重渲染，无回路。
  const handleHoverPoint = useCallback((point: ChartDataPoint | null) => {
    const store = useProfileCursorStore.getState();
    if (
      point &&
      typeof point.lon === 'number' && Number.isFinite(point.lon) &&
      typeof point.lat === 'number' && Number.isFinite(point.lat)
    ) {
      store.setPosition({ lon: point.lon, lat: point.lat });
    } else {
      store.clear();
    }
  }, []);

  // 卸载清算：面板消失时光标不得残留（孤儿光标比无联动更误导）。
  useEffect(() => {
    return () => {
      useProfileCursorStore.getState().clear();
    };
  }, []);

  // 数据通道解析：points 优先（ABI 契约 points/profileRef 二选一）；
  // ref 载荷不足 2 点 / 非折线 = 不可用（诚实降级，不拿单点或饼图画"剖面"）。
  let state: ProfileState;
  if (points.length >= 2) {
    state = {
      status: 'ready',
      chart: {
        type: 'line',
        title,
        data: points.map((p) => ({
          name: distanceLabel(p.distance_m),
          value: p.elevation_m,
          ...(p.lon !== undefined && p.lat !== undefined ? { lon: p.lon, lat: p.lat } : {}),
        })),
        x_label: COPY.xLabel,
        y_label: `${COPY.yLabelPrefix}${unit}${COPY.yLabelSuffix}`,
      },
    };
  } else if (profileRefRejected) {
    state = { status: 'unavailable' };
  } else if (profileRef) {
    if (fetched !== undefined) {
      const chart = asProfileChart(fetched);
      state = chart ? { status: 'ready', chart } : { status: 'unavailable' };
    } else {
      const cached = getCachedChartArtifact(profileRef);
      if (cached === undefined) {
        state = { status: 'loading' };
      } else {
        const chart = asProfileChart(cached);
        state = chart ? { status: 'ready', chart } : { status: 'unavailable' };
      }
    }
  } else {
    state = { status: 'insufficient' };
  }

  const bodyClass = variant === 'compact' ? 'p-1.5' : 'p-2';

  return (
    <FloatingChrome
      component={patched}
      title={title}
      topSlotIndexes={ctx?.topSlotIndexes}
      topSlotOffsets={ctx?.topSlotOffsets}
      bottomSlotIndexes={ctx?.bottomSlotIndexes}
      bottomSlotOffsets={ctx?.bottomSlotOffsets}
      testId="spec-chrome-elevation-profile"
      dataVariant={variant}
      bodyClassName={bodyClass}
    >
      {state.status === 'ready' ? (
        <div
          role="img"
          aria-label={COPY.panelTitle}
          data-testid="elevation-profile-chart"
          data-datum={verticalDatum || undefined}
          data-unit={unit}
        >
          {(() => {
            const stats = profileStats(
              state.chart.data
                .map((p) => p.value)
                .filter((v): v is number => typeof v === 'number' && Number.isFinite(v)),
            );
            return stats ? (
              <div
                data-testid="elevation-profile-stats"
                className="px-1 pb-0.5 text-caption text-map-chrome-ink-muted"
              >
                {COPY.statsMaxPrefix}{Math.round(stats.maxElevation)}{COPY.statsUnit}
                {COPY.statsSeparator}
                {COPY.statsAscentPrefix}{Math.round(stats.totalAscent)}{COPY.statsUnit}
              </div>
            ) : null;
          })()}
          <ChartCore
            chart={state.chart}
            height={contentHeight(variant, panelHeight)}
            onHoverPoint={handleHoverPoint}
          />
        </div>
      ) : (
        <div
          className="flex h-full min-h-16 items-center justify-center px-2 py-3 text-caption text-map-chrome-ink-muted"
          data-state={state.status}
          role="status"
        >
          {state.status === 'loading'
            ? COPY.loading
            : state.status === 'unavailable'
              ? COPY.unavailable
              : COPY.insufficient}
        </div>
      )}
    </FloatingChrome>
  );
}

function ElevationProfileRenderer(component: MapSpecComponent, _ctx: RendererContext) {
  return <ElevationProfilePanelView component={component} ctx={_ctx} />;
}

registerComponentRenderer('elevation_profile', ElevationProfileRenderer);
