'use client';
import { registerEscapeHandler } from '@/lib/utils/escape-stack';

/**
 * ComparisonView — Workbench V4 Wave 8 对比工作区 → V5/W6 真双面板 + parity。
 *
 * 实现边界（评审约定）：
 * - 副图本体：第二张 react-map-gl MaplibreMap，镜像主地图的底图样式（同
 *   mapStyle / transformRequest），业务图层来自同一份 committed MapSpec
 *   （session-cursor.getCommittedMapSpec）经 composeLiveMapSpec +
 *   MapSpecRuntime reconcile，**只保留副图层族**（`${family}__${sub}` 的
 *   family 过滤，与 map-panel 的子层 id 约定一致）。
 * - swipe：覆盖层用 CSS clip-path inset 按 comparison.position 裁剪
 *   （clip-path 同时裁剪命中测试——裁剪区外的指针事件穿透到主地图）；
 *   分割把手 role=slider + 方向键 ±0.02（键盘可达）。
 * - side-by-side（V5/W6 真双面板）：主地图画布收缩为左半幅（map-panel 的
 *   容器随 comparison 状态收窄 —— 主图视口真实变为半宽），副图占右半幅，
 *   双方相机同步 → 两窗格覆盖同一地理范围，构成有效对比。V4「主图零改动」
 *   约束下双半屏永不共地理的问题由此解除（ADR-0244 已知取舍的收敛）。
 * - parity（W6）：副图与主图共享同一 compose 通道 —— is3D/terrain、
 *   activeFilters、selectionFilters 全部透传主图同款状态；副图层族的
 *   legend_spec 经同一 LegendStack 组件渲染（pane 内缩放排版）。
 * - 相机同步：双向 move → resolveSyncPair（纯函数）→ jumpTo，isSyncing ref
 *   在写相机期间吞掉同步引发的事件（防反馈环），syncPan/syncZoom 由
 *   ComparisonState 决定补丁维度。
 *
 * 数据共享纪律（不复制载荷）：
 * - 源经**同一 ref id** 解析 —— 覆盖层复用 ref-source-resolver 的全局
 *   refId 缓存（LRU + in-flight 去重），HUD 已挂靠的 ref 走 live-spec 的
 *   ref_id 身份合并；ref GeoJSON 在内存中只有一份（双图共享同一 JS 对象）。
 * - MVT 矢量瓦片不走内存共享：每张 MapLibre 实例各自持有 HTTP 瓦片缓存
 *   （浏览器 HTTP cache 去重网络请求），除瓦片缓存外无额外载荷复制。
 *
 * z 纪律：容器 z-40 —— 盖过地图与其 chrome（z-20/z-30），压不过弹层（z-50）。
 */
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import Map, { type MapRef } from 'react-map-gl/maplibre';
import { Columns2, X } from 'lucide-react';
import { useHudStore, type HudState } from '@/lib/store/useHudStore';
import type { StyleSpecification } from 'maplibre-gl';
import type { Layer } from '@/lib/types/layer';
import { MapSpecRuntime } from '@/lib/mapspec-runtime';
import { composeLiveMapSpec } from '@/lib/mapspec/live-spec';
import { TILE_PROVIDERS } from '@/lib/providers';
import {
  injectResolvedRefSources,
  subscribeRefSources,
  getRefSourcesGeneration,
} from '@/lib/mapspec/ref-source-resolver';
import {
  getCommittedMapSpec,
  getMapSpecLiveGeneration,
  getMapSpecSessionCursor,
  getPendingPresentation,
  getPendingRemoved,
  subscribeMapSpecLive,
} from '@/lib/mapspec/session-cursor';
import { LegendStack, type LegendStackEntry } from '@/components/map/legend-stack';
import { useT } from '@/lib/i18n/useT';
import { t as tNow } from '@/lib/i18n/t';
import {
  clearComparisonExport,
  setComparisonExport,
} from '@/lib/map/comparison-export-registry';
import {
  applyCameraPatch,
  clampSwipePosition,
  comparisonFamilyId,
  readCamera,
  resolveSyncPairByDims,
  SWIPE_KEYBOARD_STEP,
} from './comparison-sync';
import {
  comparisonSyncDims,
  type ComparisonSyncDims,
  type PaneBinding,
} from '@/lib/map-comparison/binding';
import { resolvePaneSpec, type PaneResolution } from '@/lib/map-comparison/resolve-pane-spec';
import {
  getLiveTemporalFrame,
  subscribeLiveTemporal,
  getLiveTemporalGeneration,
} from '@/lib/temporal-map/live-frame';
import { readTemporalView } from '@/lib/temporal-map/contract';
import type { TemporalFrame } from '@/lib/mapspec-compiler/types';
import { mapInstanceRegistry } from '@/components/map/frames/frame-instance-registry';
import { devOnly } from '@/lib/utils/logger';

/** 与 map-panel 的 DEFAULT_VIEW_STATE 同值（覆盖层挂载先落默认相机，onLoad 立即对齐主图）。 */
const DEFAULT_VIEW_STATE = {
  longitude: 116.4074,
  latitude: 39.9042,
  zoom: 4,
};

/** HUD layers 缺席时的稳定空表（引用恒定 —— 见选择器纪律注释）。 */
const EMPTY_LAYERS: Layer[] = [];

/** 族 id → HUD 行显示名（无行时如实回退族 id，控制条不撒谎）。 */
function layerNameOf(layers: Layer[], familyId: string | null): string | null {
  if (!familyId) return null;
  return layers.find((l) => comparisonFamilyId(l) === familyId)?.name ?? familyId;
}

/** 对比模式切换按钮的激活态样式（封闭两态）。 */
function clsxPill(activePill: boolean): string {
  return activePill
    ? 'rounded-pill bg-status-accent-soft px-2 py-0.5 text-micro font-medium text-status-accent'
    : 'rounded-pill px-2 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink';
}

/**
 * 窗格 unavailable 的本地化原因（code + params → mapComparison.unavailable.* 字面键）。
 * 模块级 helper 用命令式 tNow（i18n 键引用须可静态判定；语言切换时组件经
 * useT 的 t 身份变化整体重渲染，此处随之重算）。
 */
export function unavailableText(
  resolution: Extract<PaneResolution, { status: 'unavailable' }>,
): string {
  const { code, params } = resolution;
  if (code === 'frame_unavailable') {
    const frameId = String(params.frame_id ?? '');
    return params.reason === 'no_temporal_config'
      ? tNow('mapComparison.unavailable.frame_no_temporal_config', { frame_id: frameId })
      : tNow('mapComparison.unavailable.frame_not_in_series', { frame_id: frameId });
  }
  if (code === 'layer_family_missing') {
    return tNow('mapComparison.unavailable.layer_family_missing', { family: String(params.family ?? '') });
  }
  if (code === 'checkpoint_unavailable') {
    return tNow('mapComparison.unavailable.checkpoint_unavailable', { rev: Number(params.rev ?? 0) });
  }
  const reason = String(params.reason ?? '');
  if (code === 'candidate_unavailable') return tNow('mapComparison.unavailable.candidate_unavailable', { reason });
  if (code === 'anchor_unavailable') return tNow('mapComparison.unavailable.anchor_unavailable', { reason });
  if (code === 'source_loading') return tNow('mapComparison.unavailable.source_loading');
  return tNow('mapComparison.pane.unavailable');
}

interface ComparisonViewProps {
  /** 主地图的 react-map-gl ref（读相机 + 接收同步相机写入；主地图零改动）。 */
  primaryMapRef: React.MutableRefObject<MapRef | null>;
  /** 与主地图同源的底图样式（map-panel 的 currentMapStyle 原样透传）。 */
  mapStyle: string | StyleSpecification;
  /** 与主地图同源的瓦片请求凭证注入（会话令牌只发第一方 URL）。 */
  transformRequest?: (url: string, resourceType?: string) => {
    url: string;
    headers?: Record<string, string>;
  };
  sessionId?: string | null;
  ownerToken?: string | null;
  /** SEC-08：owner_token 经 SSE 迟到，读取必须走稳定 ref 的当前值。 */
  sessionTokenRef?: React.MutableRefObject<string | null>;
  /** W6 parity：主图同款图例过滤（legend onFilterChange 的 compose 通道）。 */
  activeFilters?: Record<string, number[][]>;
  /** W6 parity：主图同款选择过滤（map→chart/table 联动通道）。 */
  selectionFilters?: Record<string, unknown[]>;
}

export function ComparisonView({
  primaryMapRef,
  mapStyle,
  transformRequest,
  sessionId,
  ownerToken,
  sessionTokenRef,
  activeFilters,
  selectionFilters,
}: ComparisonViewProps) {
  // ── ComparisonState（原子选择器；比较状态缺席时按未激活收敛 —— HUD mock
  //    的最小状态形状不得炸渲染）。──
  const active = useHudStore((s: HudState) => s.comparison?.active ?? false);
  const kind = useHudStore((s: HudState) => s.comparison?.kind ?? 'swipe');
  // Review R2（MINOR-5）：署名跟随当前底图（写死的 OSM/CARTO 对非同源
  // 底图是错误署名 —— 同类供应商红线）。
  const position = useHudStore((s: HudState) => s.comparison?.position ?? 0.5);
  const primaryLayerId = useHudStore((s: HudState) => s.comparison?.primaryLayerId ?? null);
  const secondaryLayerId = useHudStore((s: HudState) => s.comparison?.secondaryLayerId ?? null);
  const syncPan = useHudStore((s: HudState) => s.comparison?.syncPan ?? true);
  const syncZoom = useHudStore((s: HudState) => s.comparison?.syncZoom ?? true);
  // GOAL-20261201-06：加性同步维度与窗格绑定（缺席 = 旧 layer-only 对比）。
  const syncBearing = useHudStore((s: HudState) => s.comparison?.syncBearing);
  const syncPitch = useHudStore((s: HudState) => s.comparison?.syncPitch);
  const syncTime = useHudStore((s: HudState) => s.comparison?.syncTime);
  const rightBinding: PaneBinding | undefined = useHudStore(
    (s: HudState) => s.comparison?.panes?.right,
  );
  const updateComparison = useHudStore((s: HudState) => s.updateComparison);
  const exitComparison = useHudStore((s: HudState) => s.exitComparison);
  // 选择器禁止内联分配（`?? []` 每次 getSnapshot 造新数组 → useSyncExternalStore
  // 判定快照不稳定 → 无限重渲染）。缺省走模块级冻结空数组。
  const t = useT();
  const layersRef = useHudStore((s: HudState) => s.layers);
  const layers = layersRef ?? EMPTY_LAYERS;
  // 主地图 onLoad 后才置 true —— 主图 MapLibre 实例的可用信号（同步监听挂载门）。
  const mapLoaded = useHudStore((s: HudState) => s.mapLoaded ?? false);
  // W6 parity：副图 terrain/3D 跟随主图同款状态（V4 恒 false 的 parity 缺口）。
  const is3D = useHudStore((s: HudState) => s.is3D ?? false);

  const secondaryMapRef = useRef<MapRef | null>(null);
  const runtimeRef = useRef<MapSpecRuntime | null>(null);
  const isSyncingRef = useRef(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef(false);
  const [secondaryReady, setSecondaryReady] = useState(false);
  // 底图样式世代（basemap 切换 → setStyle 抹层 → 失效 runtime 缓存并重挂）。
  const [styleEpoch, setStyleEpoch] = useState(0);

  // 制图真相世代：committed spec 提交 / ref 数据解析完成 → 副图重 reconcile
  // （与 map-panel 的 reconcile effect 同款订阅对）。
  const liveGeneration = useSyncExternalStore(
    subscribeMapSpecLive,
    getMapSpecLiveGeneration,
    getMapSpecLiveGeneration,
  );
  const refSourcesGeneration = useSyncExternalStore(
    subscribeRefSources,
    getRefSourcesGeneration,
    getRefSourcesGeneration,
  );

  // Review R2（MINOR-5）：当前底图的署名文本（名称匹配 provider 目录；
  // 未知底图给通用署名，绝不展示错误供应商署名）。
  const baseLayerName = useHudStore((s: HudState) => s.baseLayer);
  const basemapAttribution = useMemo(() => {
    const provider = TILE_PROVIDERS.find((p) => p.name === baseLayerName);
    return provider?.attribution ?? t('map.compare.attributionFallback');
  }, [baseLayerName, t]);
  const primaryName = useMemo(() => layerNameOf(layers, primaryLayerId), [layers, primaryLayerId]);
  const secondaryName = useMemo(() => layerNameOf(layers, secondaryLayerId), [layers, secondaryLayerId]);

  // ── 右窗格解析（来源 spec + 绑定 + 族过滤 → 渲染 spec / typed unavailable）──
  // Review R1（perf MAJOR-5）：compose → 解析提升到 useMemo —— compose 的
  // 输入身份 memo 在 resolved 未变时返回同一对象，解析产物身份稳定 →
  // reconcileAsync 的 appliedSpec === nextSpec 门在无关变更时短路。
  // GOAL-20261201-06 WP05：时相过滤经 resolvePaneSpec 注入（linked 跟随主图
  // 有效帧 —— 修复副图无时间过滤的 parity 缺陷；independent 用窗格自己的帧）。
  const liveTemporalGeneration = useSyncExternalStore(
    subscribeLiveTemporal,
    getLiveTemporalGeneration,
    getLiveTemporalGeneration,
  );
  const syncDims = useMemo<ComparisonSyncDims>(
    () => comparisonSyncDims({ syncPan, syncZoom, syncBearing, syncPitch, syncTime }),
    [syncPan, syncZoom, syncBearing, syncPitch, syncTime],
  );
  const rightResolution = useMemo<PaneResolution | null>(() => {
    if (!active) return null;
    // 旧 layer-only 对比：既无族也无绑定 = 无可对比对象（保持既有 no-op）。
    if (!secondaryLayerId && !rightBinding) return null;
    const spec0 = composeLiveMapSpec(
      getCommittedMapSpec(),
      {
        layers,
        processLayers: {},
        activeFilters: activeFilters ?? {},
        selectionFilters: selectionFilters ?? {},
        is3D: is3D,
      },
      getPendingPresentation(),
      getPendingRemoved(),
    );
    const committed = getCommittedMapSpec();
    const mainFrame: TemporalFrame | null
      = getLiveTemporalFrame() ?? readTemporalView(committed)?.cursorFrame ?? null;
    const cursor = getMapSpecSessionCursor();
    const resolution = resolvePaneSpec({
      side: 'right',
      binding: rightBinding,
      family: secondaryLayerId,
      base: spec0,
      mainFrame,
      mapspecRevision: cursor.revision,
      mapspecFingerprint: cursor.mapspecFingerprint,
    });
    if (resolution.status !== 'ready') return resolution;
    // HUD 已挂靠的 ref 由 live-spec 合并；解析器只兜底无挂靠的（同一 refId
    // 全局缓存去重 —— 双图不重复拉取同一份数据）。
    const hudOwnedRefs = new Set(
      layers.filter((l) => typeof l._refId === 'string').map((l) => l._refId as string),
    );
    const resolved = injectResolvedRefSources(
      resolution.spec,
      sessionId
        ? { sessionId, ownerToken: ownerToken ?? sessionTokenRef?.current ?? null }
        : null,
      hudOwnedRefs,
    );
    return resolved === resolution.spec ? resolution : { ...resolution, spec: resolved };
    // styleEpoch 是 style 恢复后的刻意重算信号。
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refSourcesGeneration/liveGeneration 驱动重读
  }, [active, secondaryLayerId, rightBinding, layers, liveGeneration, refSourcesGeneration, liveTemporalGeneration, styleEpoch, sessionId, ownerToken, activeFilters, selectionFilters, is3D]);

  useEffect(() => {
    if (!active || !secondaryReady) return;
    const secondary = secondaryMapRef.current?.getMap();
    if (!secondary) return;
    if (!runtimeRef.current) {
      runtimeRef.current = new MapSpecRuntime(secondary, {
        onStyleRecovery: () => setStyleEpoch((e) => e + 1),
      });
    }
    // 无可对比对象（旧 layer-only 且未选族）不 reconcile；unavailable 用清空
    // spec 摘掉上一有效绑定残留的层（不留陈旧图层冒充当前绑定）。
    if (!rightResolution) return;
    void runtimeRef.current
      .reconcileAsync(rightResolution.spec)
      // #1746-10：生产环境不得直接打印 reconcile 错误对象（devOnly 卫生约定）。
      .catch((e) => devOnly.warn('[comparison] secondary reconcile failed:', e));
  }, [active, secondaryReady, rightResolution, styleEpoch]);

  // 底图样式身份变化 → 失效 runtime 样式缓存（对齐 map-panel 的 invalidateStyle 时机）。
  useEffect(() => {
    if (!active) return;
    runtimeRef.current?.invalidateStyle();
    setStyleEpoch((e) => e + 1);
  }, [mapStyle, active]);

  // 关闭 / 卸载：副图 runtime 随覆盖层销毁（副图 Map 卸载后 runtime 不得再持引用）。
  useEffect(() => {
    if (active) return;
    runtimeRef.current?.dispose();
    runtimeRef.current = null;
    setSecondaryReady(false);
  }, [active]);
  // G25：副图登记活实例预算（占用关闭时释放 —— 画幅网格把对比副图计入
  // 总数，A09；关闭/卸载即出预算）。
  useEffect(() => {
    if (!active || !secondaryReady) return;
    const handle = mapInstanceRegistry.register('comparison', 'comparison');
    return () => handle.release();
  }, [active, secondaryReady]);
  useEffect(() => {
    return () => {
      runtimeRef.current?.dispose();
      runtimeRef.current = null;
    };
  }, []);

  // ── 相机同步：副图 move → 主图（react-map-gl onMove 通道）。──
  const syncSecondaryToPrimary = useCallback(
    (evt: { viewState: { longitude: number; latitude: number; zoom: number; bearing?: number; pitch?: number } }) => {
      if (isSyncingRef.current) return; // 本次移动由同步写入引发 → 吞掉（防环）
      const primary = primaryMapRef.current?.getMap();
      const secondary = secondaryMapRef.current?.getMap();
      if (!primary || !secondary) return;
      const source = {
        center: [evt.viewState.longitude, evt.viewState.latitude] as [number, number],
        zoom: evt.viewState.zoom,
        bearing: evt.viewState.bearing ?? 0,
        pitch: evt.viewState.pitch ?? 0,
      };
      const patch = resolveSyncPairByDims(source, readCamera(primary), syncDims);
      if (!patch) return;
      isSyncingRef.current = true;
      try {
        applyCameraPatch(primary, patch);
      } finally {
        isSyncingRef.current = false;
      }
      void secondary;
    },
    [primaryMapRef, syncDims],
  );

  // ── 相机同步：主图 move → 副图（主图实例事件通道；overlay 激活期间挂载）。──
  useEffect(() => {
    if (!active || !mapLoaded) return;
    const primary = primaryMapRef.current?.getMap();
    const secondary = secondaryMapRef.current?.getMap();
    if (!primary || !secondary) return;
    const onPrimaryMove = () => {
      if (isSyncingRef.current) return; // 同步写入引发的 move → 吞掉（防环）
      const patch = resolveSyncPairByDims(readCamera(primary), readCamera(secondary), syncDims);
      if (!patch) return;
      isSyncingRef.current = true;
      try {
        applyCameraPatch(secondary, patch);
      } finally {
        isSyncingRef.current = false;
      }
    };
    primary.on('move', onPrimaryMove);
    return () => {
      primary.off('move', onPrimaryMove);
    };
  }, [active, mapLoaded, primaryMapRef, syncDims, secondaryReady]);

  // W12 a11y：Escape 退出对比（键盘路径与可见关闭按钮等价 —— WCAG 2.1.1）。
  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); exitComparison?.(); }
    };
    const unregisterEscape = registerEscapeHandler(10, (event) => { onKeyDown(event); return event.defaultPrevented; });
    return () => { unregisterEscape(); };
  }, [active, exitComparison]);

  // 副图就绪即对齐主图当前相机（进入对比 / 切层重挂不跳回默认视野）。
  const handleSecondaryLoad = useCallback(() => {
    setSecondaryReady(true);
    const primary = primaryMapRef.current?.getMap();
    const secondary = secondaryMapRef.current?.getMap();
    if (!primary || !secondary) return;
    isSyncingRef.current = true;
    try {
      // GOAL-20261201-06：只对齐已启用的维度 —— 维度锁在就绪/重挂时同样生效
      // （关闭联动的维度不得被初次对齐悄悄改写）。
      const patch = resolveSyncPairByDims(readCamera(primary), readCamera(secondary), syncDims);
      if (patch) applyCameraPatch(secondary, patch);
    } finally {
      isSyncingRef.current = false;
    }
  }, [primaryMapRef, syncDims]);

  // ── W8（ADR-0118）：对比态注册到导出组合 registry（module 级 get/set/clear，
  // 关闭/卸载即清 —— 只持 canvas 访问器闭包，不持 Map 实例，防泄漏）。
  // exporter 导出时据此组合副图视图（或显式披露副图未进导出件）。
  useEffect(() => {
    if (!active || !secondaryReady) {
      clearComparisonExport();
      return;
    }
    setComparisonExport({
      getSecondCanvas: () => secondaryMapRef.current?.getMap()?.getCanvas() ?? null,
      kind,
      position,
    });
    return () => {
      clearComparisonExport();
    };
  }, [active, secondaryReady, kind, position]);

  // ── swipe 分割把手：指针拖拽 + 键盘（role=slider 契约）。──
  const setPosition = useCallback(
    (value: number) => updateComparison?.({ position: clampSwipePosition(value) }),
    [updateComparison],
  );

  const handleDividerPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragRef.current = true;
    e.currentTarget.setPointerCapture?.(e.pointerId);
  }, []);
  const handleDividerPointerMove = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (!dragRef.current) return;
      const rect = containerRef.current?.getBoundingClientRect();
      if (!rect || rect.width === 0) return;
      setPosition((e.clientX - rect.left) / rect.width);
    },
    [setPosition],
  );
  const endDrag = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return;
    dragRef.current = false;
    e.currentTarget.releasePointerCapture?.(e.pointerId);
  }, []);

  const handleDividerKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        setPosition(position - SWIPE_KEYBOARD_STEP);
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        setPosition(position + SWIPE_KEYBOARD_STEP);
      } else if (e.key === 'Home') {
        e.preventDefault();
        setPosition(0);
      } else if (e.key === 'End') {
        e.preventDefault();
        setPosition(1);
      }
    },
    [position, setPosition],
  );

  if (!active) return null;

  // W6：side-by-side = 真双面板（主图画布收缩左半幅由 map-panel 承担，副图
  // 占右半幅、无裁剪）；swipe = position 驱动的覆盖层裁剪。
  const sideBySide = kind === 'side-by-side';
  const clipLeft = sideBySide ? 0.5 : position;

  // W6 legend parity：副图层族中带 legend_spec 的可见层经同一 LegendStack
  // 组件渲染（pane 内左下角缩放排版 —— 与主图同一图例真相，不建第二实现）。
  const secondaryLegendEntries: LegendStackEntry[] = sideBySide
    ? layers
        .filter(
          (l) =>
            comparisonFamilyId(l) === secondaryLayerId
            && l.visible
            && !!l.legend_spec
            && l.type !== 'heatmap',
        )
        .map((l) => ({ id: l.id, name: l.name, legendSpec: l.legend_spec! }))
    : [];

  return (
    <div
      ref={containerRef}
      data-testid="comparison-overlay"
      // Review R1（a11y MAJOR-4）：role=status —— 进入对比时向 AT 播报
      // 工作区变化（此前仅可浏览发现）。
      role="status"
      // Review R1（architecture MAJOR-5）：主视图是未改造的主地图（全部
      // 可见图层在場），「A 与 B 对比」的措辞会误导 —— 如实声明右侧仅显示
      // 副图层族。
      aria-label={
        sideBySide
          ? t('map.compare.sideBySideAria', { name: secondaryName ?? t('map.compare.secondaryFallback') })
          : t('map.compare.swipeAria', { name: secondaryName ?? t('map.compare.secondaryFallback') })
      }
      className={
        sideBySide
          ? 'absolute inset-y-0 right-0 left-1/2 z-40'
          : 'pointer-events-none absolute inset-0 z-40'
      }
    >
      {/* Review R1（GIS F5）：覆盖层 z-40 会盖住主图 attribution —— 副视图
          渲染的 basemap 瓦片必须在 pane 内自带署名（OSM/厂商红线）。
          副图自身的 attributionControl 仍是唯一署名源；这里只做主图被遮挡
          情况下的可发现性提示。 */}
      {/* 副图覆盖层：swipe 模式 clip-path 裁剪渲染与命中测试（裁剪区外指针
          穿透到主地图）；side-by-side 模式占满右半幅 pane（无裁剪）。
          swipe：容器 pointer-events-none + 地图容器 pointer-events-auto：只有
          可见区域接收手势。side-by-side：容器即 pane，整体可交互。 */}
      <div
        data-testid="comparison-secondary-map"
        className="pointer-events-auto absolute inset-0"
        style={sideBySide ? undefined : { clipPath: `inset(0 0 0 ${clipLeft * 100}%)` }}
      >
        <Map
          ref={secondaryMapRef}
          id="comparison-secondary"
          initialViewState={DEFAULT_VIEW_STATE}
          onMove={syncSecondaryToPrimary}
          onLoad={handleSecondaryLoad}
          style={{ position: 'absolute', inset: 0 }}
          mapStyle={mapStyle}
          attributionControl={false}
          transformRequest={transformRequest}
        />
        {/* GOAL-20261201-06：右窗格状态披露 —— typed unavailable 可见（含原因与
            修复线索）；ready 时收成 sr-only（数据属性供观测与测试）。空图不
            冒充有效对比：绑定缺失/帧不存在必须让用户看见。 */}
        {rightResolution && (
          <div
            data-testid="comparison-pane-status-right"
            data-status={rightResolution.status}
            data-code={rightResolution.status === 'unavailable' ? rightResolution.code : undefined}
            role={rightResolution.status === 'unavailable' ? 'status' : undefined}
            className={
              rightResolution.status === 'unavailable'
                ? 'pointer-events-none absolute left-2 top-2 z-[6] max-w-[70%] rounded-agent-sm border border-status-warning/80 bg-surface-raised/95 px-2 py-1 text-micro text-status-warning'
                : 'sr-only'
            }
          >
            {rightResolution.status === 'unavailable'
              ? `${t('mapComparison.pane.unavailable')} · ${unavailableText(rightResolution)}`
              : t('mapComparison.pane.ready')}
          </div>
        )}
        {/* W6 legend parity：副图层族图例（同一 LegendStack 组件，不建第二实现）。 */}
        {sideBySide && secondaryLegendEntries.length > 0 && (
          <div className="pointer-events-none absolute bottom-6 left-2 z-[5] max-h-[40%] max-w-[45%] overflow-hidden rounded-agent-sm border border-map-chrome-border bg-surface-raised/90 p-1 text-[11px]">
            <LegendStack entries={secondaryLegendEntries} />
          </div>
        )}
        {/* Review R1（GIS F5 MAJOR）：副视图瓦片署名 —— attributionControl
            关闭（避免 MapLibre 缺省控件与裁剪碰撞）不等于免署名；OSM/厂商
            条款要求可见 attribution。pane 内自带一行极简署名。 */}
        <div
          aria-hidden
          data-testid="comparison-attribution"
          className="pointer-events-none absolute bottom-0 right-0 z-[5] bg-black/40 px-1 py-0.5 text-[10px] leading-none text-white/85"
        >
          {basemapAttribution}
        </div>
      </div>

      {/* 分割线 / 分割缝 */}
      {kind === 'swipe' ? (
        <div
          data-testid="comparison-divider"
          role="slider"
          tabIndex={0}
          aria-label={t('map.compare.dividerAria')}
          aria-orientation="horizontal"
          aria-valuemin={0}
          aria-valuemax={1}
          aria-valuenow={Math.round(position * 100) / 100}
          aria-valuetext={t('map.compare.dividerValueText', { percent: Math.round(position * 100) })}
          onPointerDown={handleDividerPointerDown}
          onPointerMove={handleDividerPointerMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onKeyDown={handleDividerKeyDown}
          className="pointer-events-auto absolute inset-y-0 z-10 w-4 -translate-x-1/2 cursor-col-resize touch-none focus:outline-none"
          style={{ left: `${position * 100}%` }}
        >
          <div className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-white/90 shadow-agent-md" />
          <div className="absolute left-1/2 top-1/2 flex h-8 w-8 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-pill border border-edge-subtle bg-surface-raised text-ink shadow-agent-md">
            <Columns2 aria-hidden size={14} />
          </div>
        </div>
      ) : sideBySide ? (
        // W6：真双面板的窗格边界（pane 左缘 = 全图 50% 分界）
        <div
          aria-hidden
          className="absolute inset-y-0 left-0 z-10 w-0.5 bg-white/90 shadow-agent-md"
        />
      ) : null}

      {/* 窗格标签 + 对比控制条 */}
      <div className="absolute left-1/2 top-14 z-20 -translate-x-1/2">
        <div className="pointer-events-auto flex items-center gap-1 rounded-pill border border-edge-subtle bg-surface-raised/95 px-1.5 py-1 shadow-agent-md">
          <span className="max-w-40 truncate px-1.5 text-micro font-medium text-ink" title={primaryName ?? undefined}>
            {primaryName ?? t('map.compare.primaryFallback')}
          </span>
          <span aria-hidden className="text-micro text-ink-disabled">vs</span>
          <span className="max-w-40 truncate px-1.5 text-micro font-medium text-ink" title={secondaryName ?? undefined}>
            {secondaryName ?? t('map.compare.secondaryFallback')}
          </span>
          <span aria-hidden className="mx-0.5 h-4 w-px bg-edge-subtle" />
          {/* W6：双面板重新启用 —— kind 切换为真实 toggle（当前态 aria-current）。 */}
          <button
            type="button"
            data-testid="comparison-kind-swipe"
            aria-pressed={kind === 'swipe'}
            aria-current={kind === 'swipe' || undefined}
            title={t('map.compare.swipeTitle')}
            className={clsxPill(kind === 'swipe')}
            onClick={() => updateComparison?.({ kind: 'swipe' })}
          >
            {t('map.compare.swipe')}
          </button>
          <button
            type="button"
            data-testid="comparison-kind-side-by-side"
            aria-pressed={sideBySide}
            aria-current={sideBySide || undefined}
            title={t('map.compare.doubleTitle')}
            className={clsxPill(sideBySide)}
            onClick={() => updateComparison?.({ kind: 'side-by-side' })}
          >
            {t('map.compare.double')}
          </button>
          <button
            type="button"
            data-testid="comparison-exit"
            aria-label={t('map.compare.exitTitle')}
            title={t('map.compare.exitTitle')}
            className="flex h-control-sm w-control-sm items-center justify-center rounded-pill text-ink-secondary hover:bg-surface-hover hover:text-ink"
            onClick={() => exitComparison?.()}
          >
            <X aria-hidden size={13} />
          </button>
        </div>
      </div>
    </div>
  );
}
