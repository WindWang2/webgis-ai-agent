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
import { Columns2 } from 'lucide-react';
import { useHudStore, type HudState } from '@/lib/store/useHudStore';
import type { Map as MaplibreMap, StyleSpecification } from 'maplibre-gl';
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
  intersectBboxes,
  readCamera,
  resolveSyncPairByDims,
  SWIPE_KEYBOARD_STEP,
} from './comparison-sync';
import {
  comparisonSyncDims,
  defaultPaneBinding,
  isReviewOnlySource,
  paneNeedsDetachedHost,
  type ComparisonSyncDims,
  type PaneBinding,
  type PaneTimeBinding,
} from '@/lib/map-comparison/binding';
import { resolvePaneSpec, emptyPaneSpec, type PaneResolution } from '@/lib/map-comparison/resolve-pane-spec';
import { resolveHostView, type HostViewState } from '@/lib/map-comparison/host-view';
import { evaluateComparability, type ComparabilityResult } from '@/lib/map-comparison/comparability';
import {
  ensureExternalPane,
  getExternalPane,
  resetExternalPaneCache,
  subscribeExternalPanes,
} from '@/lib/map-comparison/external-pane-source';
import {
  applySelectionExpressionToSpec,
  canProjectSelection,
  getPaneSelectionAttribution,
  publishPaneSelection,
  resetPaneSelectionAttribution,
  sourceIdentityOf,
  subscribePaneSelection,
} from '@/lib/map-comparison/pane-selection';
import {
  getSelection,
  getSelectionGeneration,
  getSelectionIdFilterExpression,
  subscribeSelection,
} from '@/lib/selection/selection-store';
import {
  getLiveTemporalFrame,
  subscribeLiveTemporal,
  getLiveTemporalGeneration,
} from '@/lib/temporal-map/live-frame';
import { readTemporalView } from '@/lib/temporal-map/contract';
import type { TemporalFrame } from '@/lib/mapspec-compiler/types';
import { mapInstanceRegistry } from '@/components/map/frames/frame-instance-registry';
import { devOnly } from '@/lib/utils/logger';
import { useLayoutMode } from '@/lib/hooks/use-layout-mode';
import { effectivePanelWidth, PANEL_GAP, RAIL_W } from '@/lib/utils/workspace-inset';
import { ComparisonControls, type ComparisonSceneOption } from './comparison-controls';
import {
  listNamedScenes,
  restoreNamedScene,
  saveNamedScene,
  closeScene,
  syncScene,
  type PaneRenderObservation,
  type PaneViewportObservation,
  type SceneSyncRequest,
} from '@/lib/api/map-comparison';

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
  if (code === 'data_version_unavailable') {
    return tNow('mapComparison.unavailable.data_version_unavailable');
  }
  const reason = String(params.reason ?? '');
  if (code === 'candidate_unavailable') return tNow('mapComparison.unavailable.candidate_unavailable', { reason });
  if (code === 'anchor_unavailable') return tNow('mapComparison.unavailable.anchor_unavailable', { reason });
  if (code === 'source_loading') return tNow('mapComparison.unavailable.source_loading');
  return tNow('mapComparison.pane.unavailable');
}

/** 候选状态本地化（字面键，守 i18n 静态引用闸）。 */
export function candidateStateLabel(state: string): string {
  if (state === 'draft') return tNow('mapComparison.pane.candidateState.draft');
  if (state === 'running') return tNow('mapComparison.pane.candidateState.running');
  if (state === 'comparable') return tNow('mapComparison.pane.candidateState.comparable');
  if (state === 'adopted') return tNow('mapComparison.pane.candidateState.adopted');
  if (state === 'stale') return tNow('mapComparison.pane.candidateState.stale');
  if (state === 'failed') return tNow('mapComparison.pane.candidateState.failed');
  if (state === 'cancelled') return tNow('mapComparison.pane.candidateState.cancelled');
  if (state === 'archived') return tNow('mapComparison.pane.candidateState.archived');
  return state;
}

/** 候选影响分级本地化（字面键）。 */
export function candidateImpactLabel(level: string): string {
  if (level === 'current') return tNow('mapComparison.pane.candidateImpact.current');
  if (level === 'recompute_required') return tNow('mapComparison.pane.candidateImpact.recompute_required');
  if (level === 'adopt_blocked') return tNow('mapComparison.pane.candidateImpact.adopt_blocked');
  if (level === 'unresolvable') return tNow('mapComparison.pane.candidateImpact.unresolvable');
  return level;
}

function externalUnavailableCode(
  source: PaneBinding['source'] | undefined,
  state: ReturnType<typeof getExternalPane>,
): Extract<PaneResolution, { status: 'unavailable' }>['code'] {
  if (state.code === 'data_version_unavailable') return 'data_version_unavailable';
  if (state.code === 'checkpoint_unavailable' || source?.kind === 'checkpoint') return 'checkpoint_unavailable';
  if (state.code === 'anchor_unavailable' || source?.kind === 'history_anchor') return 'anchor_unavailable';
  return 'candidate_unavailable';
}

function sceneRequestContentSignature(body: SceneSyncRequest): string {
  const pane = (value: SceneSyncRequest['left']) => value ? {
    family: value.family,
    role: value.binding.role,
    source: value.binding.source,
    time: value.binding.time,
  } : null;
  return JSON.stringify({
    kind: body.kind,
    left: pane(body.left),
    right: pane(body.right),
    sync: body.sync,
    active_pane: body.active_pane,
    selection: body.selection,
    viewport: body.viewport,
    renders: body.renders,
  });
}

interface ComparisonViewProps {
  /** 主地图的 react-map-gl ref（读相机 + 接收同步相机写入；主地图零改动）。 */
  primaryMapRef: React.MutableRefObject<MapRef | null>;
  /** 主图最后相机（map-panel 的 viewStateRef）：分离宿主挂载时主图已卸载，只能从这里续接。 */
  primaryViewRef?: React.MutableRefObject<HostViewState | null>;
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
  primaryViewRef,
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
  const leftBinding: PaneBinding | undefined = useHudStore(
    (s: HudState) => s.comparison?.panes?.left,
  );
  const updateComparison = useHudStore((s: HudState) => s.updateComparison);
  const exitComparison = useHudStore((s: HudState) => s.exitComparison);
  // 选择器禁止内联分配（`?? []` 每次 getSnapshot 造新数组 → useSyncExternalStore
  // 判定快照不稳定 → 无限重渲染）。缺省走模块级冻结空数组。
  const t = useT();
  const layersRef = useHudStore((s: HudState) => s.layers);
  const layers = layersRef ?? EMPTY_LAYERS;
  const layoutMode = useLayoutMode();
  const leftPanelOpen = useHudStore((s: HudState) => s.leftPanelOpen);
  const sidebarWidth = useHudStore((s: HudState) => s.sidebarWidth);
  const panelExpanded = useHudStore((s: HudState) => s.panelExpanded);
  const controlsOverlayInset = layoutMode === 'thin' && leftPanelOpen
    ? RAIL_W + effectivePanelWidth(sidebarWidth, panelExpanded) + PANEL_GAP
    : 0;
  // 主地图 onLoad 后才置 true —— 主图 MapLibre 实例的可用信号（同步监听挂载门）。
  const mapLoaded = useHudStore((s: HudState) => s.mapLoaded ?? false);
  // W6 parity：副图 terrain/3D 跟随主图同款状态（V4 恒 false 的 parity 缺口）。
  const is3D = useHudStore((s: HudState) => s.is3D ?? false);

  const secondaryMapRef = useRef<MapRef | null>(null);
  const leftMapRef = useRef<MapRef | null>(null);
  const runtimeRef = useRef<MapSpecRuntime | null>(null);
  const leftRuntimeRef = useRef<MapSpecRuntime | null>(null);
  const isSyncingRef = useRef(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef(false);
  const [secondaryReady, setSecondaryReady] = useState(false);
  const [leftReady, setLeftReady] = useState(false);
  const [sceneOptions, setSceneOptions] = useState<ComparisonSceneOption[]>([]);
  const [sceneBusy, setSceneBusy] = useState(false);
  const clientSeqRef = useRef(0);
  // 底图样式世代（basemap 切换 → setStyle 抹层 → 失效 runtime 缓存并重挂）。
  const [styleEpoch, setStyleEpoch] = useState(0);
  // WP08：真实 reconcile / moveend 观测。refs 供请求组装，state 驱动去抖同步。
  const viewportObservationsRef = useRef<Record<string, PaneViewportObservation>>({});
  const renderObservationsRef = useRef<Record<string, PaneRenderObservation>>({});
  const [viewportObservations, setViewportObservations] = useState<Record<string, PaneViewportObservation>>({});
  const [renderObservationRevision, setRenderObservationRevision] = useState(0);
  const observationSeqRef = useRef(0);
  const lastSyncedSignatureRef = useRef('');
  const syncInFlightRef = useRef(false);
  const sceneSyncDoneRef = useRef<Promise<void> | null>(null);
  const closingRef = useRef(false);
  const [syncRetryRevision, setSyncRetryRevision] = useState(0);

  const reportViewport = useCallback((binding: PaneBinding | undefined, map: MaplibreMap | null | undefined) => {
    if (!binding || !map) return;
    try {
      const bounds = map.getBounds();
      const observation: PaneViewportObservation = {
        bbox: [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()],
        zoom: map.getZoom(),
        seq: ++observationSeqRef.current,
      };
      const previous = viewportObservationsRef.current[binding.view_id];
      if (previous && previous.bbox.every((value, index) => value === observation.bbox[index])
        && previous.zoom === observation.zoom) return;
      viewportObservationsRef.current = { ...viewportObservationsRef.current, [binding.view_id]: observation };
      setViewportObservations(viewportObservationsRef.current);
    } catch {
      // 地图销毁/样式切换瞬间：不伪造 viewport 观测。
    }
  }, []);

  const reportRender = useCallback((
    binding: PaneBinding | undefined,
    resolution: PaneResolution | null,
    runtime: MapSpecRuntime | null,
    renderedOverride?: boolean,
  ) => {
    if (!binding || !resolution) return;
    const rendered = renderedOverride ?? (runtime ? runtime.getAppliedSpec() === resolution.spec : false);
    const observation: PaneRenderObservation = {
      view_id: binding.view_id,
      rendered,
      applied_fingerprint: rendered ? resolution.evidence?.mapspec_fingerprint ?? null : null,
      applied_frame: rendered ? resolution.evidence?.frame?.id ?? null : null,
      code: rendered ? null : (runtime?.getLastError() ?? (resolution.status === 'unavailable' ? resolution.code : 'render_unavailable')).slice(0, 48),
      seq: ++observationSeqRef.current,
    };
    const previous = renderObservationsRef.current[binding.view_id];
    if (previous && previous.rendered === observation.rendered
      && previous.applied_fingerprint === observation.applied_fingerprint
      && previous.applied_frame === observation.applied_frame
      && previous.code === observation.code) return;
    renderObservationsRef.current = { ...renderObservationsRef.current, [binding.view_id]: observation };
    setRenderObservationRevision((revision) => revision + 1);
  }, []);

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
  // ── 外部来源（候选/历史）异步解析：有界缓存 + 会话/迟到守卫 ──
  const leftExternalSource = leftBinding?.source;
  const rightExternalSource = rightBinding?.source;
  const leftExternal = !!leftExternalSource && leftExternalSource.kind !== 'current';
  const leftDetached = paneNeedsDetachedHost(leftBinding);
  const leftReviewOnly = isReviewOnlySource(leftBinding?.source ?? { kind: 'current' });
  const rightReviewOnly = isReviewOnlySource(rightBinding?.source ?? { kind: 'current' });
  // F424：读取缓存与触发 ensureExternalPane 使用同一凭证身份（含 sessionTokenRef
  // 迟到补上的 token），否则 ensure 写新键而 getSnapshot 仍读无 token 旧键。
  const externalOwnerToken = ownerToken ?? sessionTokenRef?.current ?? null;
  const leftExternalState = useSyncExternalStore(
    subscribeExternalPanes,
    () => getExternalPane(sessionId, leftExternalSource, externalOwnerToken),
    () => getExternalPane(sessionId, leftExternalSource, externalOwnerToken),
  );
  const externalSource = rightExternalSource;
  const externalState = useSyncExternalStore(
    subscribeExternalPanes,
    () => getExternalPane(sessionId, externalSource, externalOwnerToken),
    () => getExternalPane(sessionId, externalSource, externalOwnerToken),
  );
  const primaryHostRef = leftDetached ? leftMapRef : primaryMapRef;
  const primaryReady = leftDetached ? leftReady : mapLoaded;
  // 分离宿主的初始相机 = 主图最后相机（主图此刻已卸载，只能从 map-panel 的 ref
  // 续接）。initialViewState 只在挂载时读取，依赖宿主的挂载信号。
  const detachedInitialView = useMemo<HostViewState>(
    () => resolveHostView(primaryViewRef?.current, DEFAULT_VIEW_STATE),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [leftDetached, leftBinding, primaryViewRef],
  );
  const selectionGeneration = useSyncExternalStore(subscribeSelection, getSelectionGeneration);
  const paneSelection = useSyncExternalStore(subscribePaneSelection, getPaneSelectionAttribution);
  useEffect(() => {
    resetExternalPaneCache();
    resetPaneSelectionAttribution();
    viewportObservationsRef.current = {};
    renderObservationsRef.current = {};
    setViewportObservations({});
    setRenderObservationRevision((revision) => revision + 1);
    lastSyncedSignatureRef.current = '';
  }, [sessionId]);
  useEffect(() => {
    if (!active || !leftExternalSource || leftExternalSource.kind === 'current') return;
    ensureExternalPane(sessionId, leftExternalSource, externalOwnerToken);
  }, [active, sessionId, leftExternalSource, externalOwnerToken]);
  useEffect(() => {
    if (!active || !externalSource || externalSource.kind === 'current') return;
    ensureExternalPane(sessionId, externalSource, externalOwnerToken);
  }, [active, sessionId, externalSource, externalOwnerToken]);

  const rightResolution = useMemo<PaneResolution | null>((): PaneResolution | null => {
    if (!active) return null;
    // 旧 layer-only 对比：既无族也无绑定 = 无可对比对象（保持既有 no-op）。
    if (!secondaryLayerId && !rightBinding) return null;
    const isExternal = !!externalSource && externalSource.kind !== 'current';
    if (isExternal && externalState.status === 'loading') return null;
    if (isExternal && externalState.status !== 'ready') {
      return {
        status: 'unavailable',
        code: externalUnavailableCode(externalSource, externalState),
        params: { reason: externalState.code ?? 'source_unavailable' },
        spec: { version: '1.0', sources: {}, layers: [] } as never,
        evidence: null,
      };
    }
    const spec0 = isExternal && externalState.spec
      ? externalState.spec
      : composeLiveMapSpec(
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
      mapspecRevision: isExternal ? externalState.revision : cursor.revision,
      mapspecFingerprint: isExternal ? externalState.fingerprint : cursor.mapspecFingerprint,
    });
    if (resolution.status !== 'ready') return resolution;
    // 选择投影只在真实数据身份一致时跨窗格；异源同 id 不联动。
    let selectionExpression: unknown[] | null = null;
    if (rightBinding && paneSelection) {
      const selectedLayer = resolution.spec.layers?.find((candidate) => candidate.id === paneSelection.layer_id) as
        | { id?: string; source?: string; id_field?: string }
        | undefined;
      const identity = sourceIdentityOf(
        resolution.spec.sources as never,
        String(selectedLayer?.source ?? ''),
      );
      if (canProjectSelection(getSelection(), paneSelection, {
        view_id: rightBinding.view_id,
        source_identity: identity,
        layer_id: paneSelection.layer_id,
        id_field: selectedLayer?.id_field,
      })) {
        selectionExpression = getSelectionIdFilterExpression(paneSelection.layer_id);
      }
    }
    const withSelection = applySelectionExpressionToSpec(
      resolution.spec,
      selectionExpression,
      new Set(selectionExpression ? [paneSelection?.layer_id ?? ''] : []),
    );
    const selectedResolution = withSelection === resolution.spec ? resolution : { ...resolution, spec: withSelection };
    if (isExternal) return selectedResolution;
    // HUD 已挂靠的 ref 由 live-spec 合并；解析器只兜底无挂靠的（同一 refId
    // 全局缓存去重 —— 双图不重复拉取同一份数据）。外部来源的 ref 已由受约束
    // 候选通道解析，绝不能用父会话 ref 解析器重复拉取/扩大授权。
    const hudOwnedRefs = new Set(
      layers.filter((l) => typeof l._refId === 'string').map((l) => l._refId as string),
    );
    const resolved = injectResolvedRefSources(
      selectedResolution.spec,
      sessionId
        ? { sessionId, ownerToken: ownerToken ?? sessionTokenRef?.current ?? null }
        : null,
      hudOwnedRefs,
    );
    return resolved === selectedResolution.spec ? selectedResolution : { ...selectedResolution, spec: resolved };
    // styleEpoch 是 style 恢复后的刻意重算信号。
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refSourcesGeneration/liveGeneration 驱动重读
  }, [active, secondaryLayerId, rightBinding, externalSource, externalState, layers, liveGeneration, refSourcesGeneration, liveTemporalGeneration, styleEpoch, sessionId, ownerToken, activeFilters, selectionFilters, is3D, selectionGeneration, paneSelection]);

  const timeFrames = useMemo(
    () => rightResolution?.status === 'ready' ? readTemporalView(rightResolution.spec)?.frames ?? [] : [],
    [rightResolution],
  );

  // 左窗格解析：current 由主图宿主渲染；candidate/history/checkpoint 由本组件
  // 的左覆盖 Map 渲染（map-panel 同时卸载主图，活跃 WebGL context 恒为 2）。
  const leftResolution = useMemo<PaneResolution | null>(() => {
    if (!active) return null;
    if (!leftDetached) {
      const base = composeLiveMapSpec(
        getCommittedMapSpec(),
        { layers, processLayers: {}, activeFilters: activeFilters ?? {}, selectionFilters: selectionFilters ?? {}, is3D },
        getPendingPresentation(),
        getPendingRemoved(),
      );
      const mainFrame = getLiveTemporalFrame() ?? readTemporalView(getCommittedMapSpec())?.cursorFrame ?? null;
      const cursor = getMapSpecSessionCursor();
      return resolvePaneSpec({
        side: 'left', binding: leftBinding, family: primaryLayerId, base, mainFrame,
        mapspecRevision: cursor.revision, mapspecFingerprint: cursor.mapspecFingerprint,
      });
    }
    if (leftExternal && leftExternalState.status === 'loading') return null;
    if (leftExternal && (leftExternalState.status !== 'ready' || !leftExternalState.spec)) {
      return {
        status: 'unavailable',
        code: externalUnavailableCode(leftExternalSource, leftExternalState),
        params: { reason: leftExternalState.code ?? 'source_unavailable' },
        spec: { version: '1.0', sources: {}, layers: [] } as never,
        evidence: null,
      };
    }
    const base = leftExternal && leftExternalState.spec
      ? leftExternalState.spec
      : composeLiveMapSpec(
        getCommittedMapSpec(),
        { layers, processLayers: {}, activeFilters: activeFilters ?? {}, selectionFilters: selectionFilters ?? {}, is3D },
        getPendingPresentation(),
        getPendingRemoved(),
      );
    const mainFrame = getLiveTemporalFrame() ?? readTemporalView(getCommittedMapSpec())?.cursorFrame ?? null;
    const cursor = getMapSpecSessionCursor();
    const resolution = resolvePaneSpec({
      side: 'left',
      binding: leftBinding,
      family: primaryLayerId,
      base,
      mainFrame,
      mapspecRevision: leftExternal ? leftExternalState.revision : cursor.revision,
      mapspecFingerprint: leftExternal ? leftExternalState.fingerprint : cursor.mapspecFingerprint,
    });
    if (resolution.status !== 'ready') return resolution;
    let selectionExpression: unknown[] | null = null;
    if (leftBinding && paneSelection) {
      const selectedLayer = resolution.spec.layers?.find((candidate) => candidate.id === paneSelection.layer_id) as
        | { id?: string; source?: string; id_field?: string }
        | undefined;
      const identity = sourceIdentityOf(resolution.spec.sources as never, String(selectedLayer?.source ?? ''));
      if (canProjectSelection(getSelection(), paneSelection, {
        view_id: leftBinding.view_id,
        source_identity: identity,
        layer_id: paneSelection.layer_id,
        id_field: selectedLayer?.id_field,
      })) {
        selectionExpression = getSelectionIdFilterExpression(paneSelection.layer_id);
      }
    }
    const withSelection = applySelectionExpressionToSpec(
      resolution.spec,
      selectionExpression,
      new Set(selectionExpression ? [paneSelection?.layer_id ?? ''] : []),
    );
    const selectedResolution = withSelection === resolution.spec ? resolution : { ...resolution, spec: withSelection };
    if (leftExternal) return selectedResolution;
    const hudOwnedRefs = new Set(
      layers.filter((l) => typeof l._refId === 'string').map((l) => l._refId as string),
    );
    const resolved = injectResolvedRefSources(
      selectedResolution.spec,
      sessionId
        ? { sessionId, ownerToken: ownerToken ?? sessionTokenRef?.current ?? null }
        : null,
      hudOwnedRefs,
    );
    return resolved === selectedResolution.spec ? selectedResolution : { ...selectedResolution, spec: resolved };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, leftDetached, leftExternal, leftExternalState, leftExternalSource, leftBinding, primaryLayerId, layers, liveGeneration, refSourcesGeneration, liveTemporalGeneration, activeFilters, selectionFilters, is3D, selectionGeneration, paneSelection, sessionId, ownerToken, sessionTokenRef]);

  const comparability = useMemo<ComparabilityResult | null>(() => {
    if (!leftResolution || leftResolution.status !== 'ready' || !rightResolution || rightResolution.status !== 'ready') return null;
    const left = leftResolution.evidence;
    const right = rightResolution.evidence;
    const leftViewport = leftBinding ? viewportObservations[leftBinding.view_id] : undefined;
    const rightViewport = rightBinding ? viewportObservations[rightBinding.view_id] : undefined;
    const extentEvidence = leftViewport && rightViewport
      ? {
          left: { bbox: leftViewport.bbox, crs: 'EPSG:4326' },
          right: { bbox: rightViewport.bbox, crs: 'EPSG:4326' },
        }
      : undefined;
    return evaluateComparability({
      ...left,
      verified_status: 'verified',
      review_only: leftReviewOnly,
      candidate_stale: leftExternalState.candidate?.state === 'stale' || (leftExternalState.impact?.level !== undefined && leftExternalState.impact.level !== 'current'),
      classification_applicable: left.classification_digest !== null,
    }, {
      ...right,
      verified_status: 'verified',
      review_only: rightReviewOnly,
      candidate_stale: externalState.candidate?.state === 'stale' || (externalState.impact?.level !== undefined && externalState.impact.level !== 'current'),
      classification_applicable: right.classification_digest !== null,
    }, extentEvidence);
  }, [leftResolution, rightResolution, externalState, leftExternalState, leftBinding, rightBinding, leftReviewOnly, rightReviewOnly, viewportObservations]);

  useEffect(() => {
    if (!active || !secondaryReady) return;
    const secondary = secondaryMapRef.current?.getMap();
    if (!secondary) return;
    if (!runtimeRef.current) {
      runtimeRef.current = new MapSpecRuntime(secondary, {
        onStyleRecovery: () => setStyleEpoch((e) => e + 1),
      });
    }
    // 无可对比对象（旧 layer-only 且未选族）不 reconcile；外部来源 loading 时
    // 用空 spec 摘掉上一绑定残留层，避免旧候选画面冒充正在载入的新来源。
    if (!rightResolution) {
      if (externalState.status === 'loading') {
        void runtimeRef.current.reconcileAsync(emptyPaneSpec(getCommittedMapSpec()))
          .catch((e) => devOnly.warn('[comparison] secondary clear failed:', e));
      }
      return;
    }
    void runtimeRef.current
      .reconcileAsync(rightResolution.spec)
      .then(() => reportRender(rightBinding, rightResolution, runtimeRef.current, rightResolution.status !== 'ready' ? false : undefined))
      // #1746-10：生产环境不得直接打印 reconcile 错误对象（devOnly 卫生约定）。
      .catch((e) => {
        reportRender(rightBinding, rightResolution, runtimeRef.current, false);
        devOnly.warn('[comparison] secondary reconcile failed:', e);
      });
  }, [active, secondaryReady, rightResolution, styleEpoch, rightBinding, reportRender, externalState.status]);

  useEffect(() => {
    if (!active || !leftDetached || !leftReady) return;
    const left = leftMapRef.current?.getMap();
    if (!left) return;
    if (!leftRuntimeRef.current) {
      leftRuntimeRef.current = new MapSpecRuntime(left, {
        onStyleRecovery: () => setStyleEpoch((e) => e + 1),
      });
    }
    if (!leftResolution) {
      if (leftExternal && leftExternalState.status === 'loading') {
        void leftRuntimeRef.current.reconcileAsync(emptyPaneSpec(getCommittedMapSpec()))
          .catch((e) => devOnly.warn('[comparison] primary clear failed:', e));
      }
      return;
    }
    void leftRuntimeRef.current
      .reconcileAsync(leftResolution.spec)
      .then(() => reportRender(leftBinding, leftResolution, leftRuntimeRef.current, leftResolution.status !== 'ready' ? false : undefined))
      .catch((e) => {
        reportRender(leftBinding, leftResolution, leftRuntimeRef.current, false);
        devOnly.warn('[comparison] primary reconcile failed:', e);
      });
  }, [active, leftDetached, leftReady, leftResolution, styleEpoch, leftBinding, reportRender, leftExternal, leftExternalState.status]);

  useEffect(() => {
    if (!active || leftDetached || !primaryReady || !leftBinding || !leftResolution) return;
    const primary = primaryMapRef.current?.getMap();
    if (!primary) return;
    const observe = () => {
      if (leftResolution.status !== 'ready') {
        reportRender(leftBinding, leftResolution, null, false);
        return;
      }
      const rendered = leftResolution.spec.layers.every((layer) => {
        try { return !!primary.getLayer?.(String(layer.id ?? '')); } catch { return false; }
      });
      reportRender(leftBinding, leftResolution, null, rendered);
    };
    observe();
    primary.on('idle', observe);
    return () => { primary.off('idle', observe); };
  }, [active, leftDetached, primaryReady, leftBinding, leftResolution, primaryMapRef, reportRender]);

  // 底图样式身份变化 → 失效 runtime 样式缓存（对齐 map-panel 的 invalidateStyle 时机）。
  useEffect(() => {
    if (!active) return;
    runtimeRef.current?.invalidateStyle();
    leftRuntimeRef.current?.invalidateStyle();
    setStyleEpoch((e) => e + 1);
  }, [mapStyle, active]);

  // 关闭 / 卸载：副图 runtime 随覆盖层销毁（副图 Map 卸载后 runtime 不得再持引用）。
  useEffect(() => {
    if (active) return;
    runtimeRef.current?.dispose();
    runtimeRef.current = null;
    leftRuntimeRef.current?.dispose();
    leftRuntimeRef.current = null;
    setSecondaryReady(false);
    setLeftReady(false);
  }, [active]);
  // G25：副图登记活实例预算（占用关闭时释放 —— 画幅网格把对比副图计入
  // 总数，A09；关闭/卸载即出预算）。
  useEffect(() => {
    if (!active || !secondaryReady) return;
    const handle = mapInstanceRegistry.register('comparison', 'comparison');
    return () => handle.release();
  }, [active, secondaryReady]);
  useEffect(() => {
    if (!active || !leftDetached || !leftReady) return;
    const handle = mapInstanceRegistry.register('comparison', 'comparison-left');
    return () => handle.release();
  }, [active, leftDetached, leftReady]);
  useEffect(() => {
    return () => {
      runtimeRef.current?.dispose();
      runtimeRef.current = null;
      leftRuntimeRef.current?.dispose();
      leftRuntimeRef.current = null;
    };
  }, []);

  // ── 相机同步：副图 move → 主图（react-map-gl onMove 通道）。──
  function syncSecondaryToPrimary(
    evt: { viewState: { longitude: number; latitude: number; zoom: number; bearing?: number; pitch?: number } },
  ) {
    if (isSyncingRef.current) return; // 本次移动由同步写入引发 → 吞掉（防环）
    const primary = primaryHostRef.current?.getMap();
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
  }

  function syncPrimaryToSecondary() {
    if (isSyncingRef.current) return;
    const primary = primaryHostRef.current?.getMap();
    const secondary = secondaryMapRef.current?.getMap();
    if (!primary || !secondary) return;
    const patch = resolveSyncPairByDims(readCamera(primary), readCamera(secondary), syncDims);
    if (!patch) return;
    isSyncingRef.current = true;
    try {
      applyCameraPatch(secondary, patch);
    } finally {
      isSyncingRef.current = false;
    }
  }

  // ── 相机同步：主图 move → 副图（主图实例事件通道；overlay 激活期间挂载）。──
  useEffect(() => {
    if (!active || !primaryReady) return;
    const primary = primaryHostRef.current?.getMap();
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
    const onPrimaryMoveEnd = () => reportViewport(leftBinding, primary);
    primary.on('move', onPrimaryMove);
    if (!leftDetached) {
      primary.on('moveend', onPrimaryMoveEnd);
      reportViewport(leftBinding, primary);
    }
    return () => {
      primary.off('move', onPrimaryMove);
      if (!leftDetached) primary.off('moveend', onPrimaryMoveEnd);
    };
  }, [active, primaryReady, primaryHostRef, syncDims, secondaryReady, leftBinding, leftDetached, reportViewport]);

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
    const primary = primaryHostRef.current?.getMap();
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
    reportViewport(rightBinding, secondary);
  }, [primaryHostRef, syncDims, rightBinding, reportViewport]);

  const handleLeftLoad = useCallback(() => {
    setLeftReady(true);
    const left = leftMapRef.current?.getMap();
    const secondary = secondaryMapRef.current?.getMap();
    if (!left || !secondary) return;
    isSyncingRef.current = true;
    try {
      const patch = resolveSyncPairByDims(readCamera(secondary), readCamera(left), syncDims);
      if (patch) applyCameraPatch(left, patch);
    } finally {
      isSyncingRef.current = false;
    }
    reportViewport(leftBinding, left);
  }, [syncDims, leftBinding, reportViewport]);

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
      getPrimaryCanvas: () => primaryHostRef.current?.getMap()?.getCanvas() ?? null,
      kind,
      position,
      primary: {
        title: leftExternalState.candidate?.title ?? primaryName ?? t('map.compare.primaryFallback'),
        sourceKind: leftExternalSource?.kind ?? 'current',
        sourceRef: leftExternalSource?.kind === 'candidate' ? leftExternalSource.candidate_id : undefined,
        timeLabel: leftResolution?.status === 'ready' && leftResolution.evidence.frame
          ? t('mapComparison.pane.frameAt', { label: leftResolution.evidence.frame.label ?? leftResolution.evidence.frame.id })
          : undefined,
        revision: leftResolution?.status === 'ready' ? leftResolution.evidence.mapspec_revision : null,
        fingerprint: leftResolution?.status === 'ready' ? leftResolution.evidence.mapspec_fingerprint : null,
        reviewOnly: leftReviewOnly,
      },
      secondary: {
        title: externalState.candidate?.title ?? secondaryName ?? t('map.compare.secondaryFallback'),
        sourceKind: externalSource?.kind ?? 'current',
        sourceRef: externalSource?.kind === 'candidate' ? externalSource.candidate_id : undefined,
        timeLabel: rightResolution?.status === 'ready' && rightResolution.evidence.frame
          ? t('mapComparison.pane.frameAt', { label: rightResolution.evidence.frame.label ?? rightResolution.evidence.frame.id })
          : undefined,
        revision: rightResolution?.status === 'ready' ? rightResolution.evidence.mapspec_revision : null,
        fingerprint: rightResolution?.status === 'ready' ? rightResolution.evidence.mapspec_fingerprint : null,
        reviewOnly: rightReviewOnly,
      },
      reviewOnly: leftReviewOnly || rightReviewOnly,
      blockReason: leftExternalSource?.kind === 'candidate' || externalSource?.kind === 'candidate'
        ? '未采纳候选仅限审阅，不纳入正式导出'
        : undefined,
    });
    return () => {
      clearComparisonExport();
    };
  }, [active, secondaryReady, kind, position, primaryName, secondaryName, externalSource, externalState, rightResolution, leftExternalSource, leftExternalState, leftResolution, t, primaryHostRef, leftReviewOnly, rightReviewOnly]);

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

  // ── WP04：两侧点选 → 唯一 selection-store + pane 归属；hover 只改光标，不入 ledger ──
  const leftInteractiveIds = useMemo(
    () => (leftResolution?.status === 'ready' ? leftResolution.spec.layers ?? [] : [])
      .map((layer) => String(layer.id ?? ''))
      .filter(Boolean),
    [leftResolution],
  );
  const rightInteractiveIds = useMemo(
    () => (rightResolution?.status === 'ready' ? rightResolution.spec.layers ?? [] : [])
      .map((layer) => String(layer.id ?? ''))
      .filter(Boolean),
    [rightResolution],
  );
  const handlePrimaryClick = useCallback((event: { point: { x: number; y: number } }) => {
    const map = leftMapRef.current?.getMap();
    if (!map || !leftBinding || leftResolution?.status !== 'ready') return;
    let features: Array<{ id?: string | number; source?: string; layer?: { id?: string }; properties?: Record<string, unknown> | null }> = [];
    try {
      features = map.queryRenderedFeatures([event.point.x, event.point.y], { layers: leftInteractiveIds }) as typeof features;
    } catch {
      return;
    }
    const result = publishPaneSelection(features, {
      side: 'left',
      binding: leftBinding,
      sources: leftResolution.spec.sources as never,
    });
    if (result.published) useHudStore.getState().setComparisonActivePane('left');
  }, [leftBinding, leftResolution, leftInteractiveIds]);

  const handleSecondaryClick = useCallback((event: { point: { x: number; y: number } }) => {
    const map = secondaryMapRef.current?.getMap();
    if (!map || !rightBinding || rightResolution?.status !== 'ready') return;
    let features: Array<{ id?: string | number; source?: string; layer?: { id?: string }; properties?: Record<string, unknown> | null }> = [];
    try {
      features = map.queryRenderedFeatures([event.point.x, event.point.y], { layers: rightInteractiveIds }) as typeof features;
    } catch {
      return; // 图层切换/卸载瞬间查询失败：不发布空选择
    }
    const result = publishPaneSelection(features, {
      side: 'right',
      binding: rightBinding,
      sources: rightResolution.spec.sources as never,
    });
    if (result.published) {
      useHudStore.getState().setComparisonActivePane('right');
    }
  }, [rightBinding, rightResolution, rightInteractiveIds]);

  const leftHoverRafRef = useRef<number | null>(null);
  const handlePrimaryMouseMove = useCallback((event: { point: { x: number; y: number } }) => {
    if (leftHoverRafRef.current !== null) return;
    leftHoverRafRef.current = requestAnimationFrame(() => {
      leftHoverRafRef.current = null;
      const map = leftMapRef.current?.getMap();
      if (!map) return;
      try {
        const hit = map.queryRenderedFeatures([event.point.x, event.point.y], { layers: leftInteractiveIds });
        const canvas = map.getCanvas?.();
        if (canvas) canvas.style.cursor = hit.length > 0 ? 'pointer' : '';
      } catch {
        // 瞬时样式不可查询：保持默认光标
      }
    });
  }, [leftInteractiveIds]);

  const hoverRafRef = useRef<number | null>(null);
  const handleSecondaryMouseMove = useCallback((event: { point: { x: number; y: number } }) => {
    if (hoverRafRef.current !== null) return;
    hoverRafRef.current = requestAnimationFrame(() => {
      hoverRafRef.current = null;
      const map = secondaryMapRef.current?.getMap();
      if (!map) return;
      try {
        const hit = map.queryRenderedFeatures([event.point.x, event.point.y], { layers: rightInteractiveIds });
        const canvas = map.getCanvas?.();
        if (canvas) canvas.style.cursor = hit.length > 0 ? 'pointer' : '';
      } catch {
        // 瞬时样式不可查询：保持默认光标
      }
    });
  }, [rightInteractiveIds]);
  useEffect(() => () => {
    if (leftHoverRafRef.current !== null) cancelAnimationFrame(leftHoverRafRef.current);
    if (hoverRafRef.current !== null) cancelAnimationFrame(hoverRafRef.current);
  }, []);

  // ── WP09：普通用户控制动作（同一 ComparisonState；服务端场景同步复用同合同）──
  const loadSceneOptions = useCallback(async () => {
    if (!sessionId) return;
    try {
      const response = await listNamedScenes(sessionId, {
        ownerToken: ownerToken ?? sessionTokenRef?.current ?? null,
      });
      setSceneOptions(response.scenes.map((scene) => ({ scene_ref_id: scene.scene_ref_id, label: scene.label })));
    } catch (error) {
      devOnly.warn('[comparison] list named scenes failed:', error);
    }
  }, [sessionId, ownerToken, sessionTokenRef]);

  useEffect(() => {
    if (!active || !sessionId) return;
    void loadSceneOptions();
  }, [active, sessionId, loadSceneOptions]);

  const buildSceneRequest = useCallback((incrementSeq = true): SceneSyncRequest | null => {
    const comparison = useHudStore.getState().comparison;
    if (!comparison.active) return null;
    const left = comparison.panes?.left ?? defaultPaneBinding('baseline');
    const right = comparison.panes?.right ?? defaultPaneBinding('comparee');
    const knownViewIds = new Set([left.view_id, right.view_id]);
    const viewport = Object.fromEntries(
      Object.entries(viewportObservationsRef.current).filter(([viewId]) => knownViewIds.has(viewId)),
    );
    const renders = Object.fromEntries(
      Object.entries(renderObservationsRef.current).filter(([viewId]) => knownViewIds.has(viewId)),
    );
    return {
      schema_version: 'map_comparison.scene.v1',
      kind: comparison.kind,
      left: { binding: left, family: comparison.primaryLayerId },
      right: { binding: right, family: comparison.secondaryLayerId },
      sync: comparisonSyncDims(comparison),
      active_pane: comparison.activePane ?? null,
      selection: paneSelection ? {
        view_id: paneSelection.view_id,
        layer_id: paneSelection.layer_id,
        selection_revision: paneSelection.selection_revision,
      } : null,
      viewport,
      renders,
      base_version: comparison.sceneVersion ?? 0,
      client_seq: incrementSeq ? ++clientSeqRef.current : clientSeqRef.current,
    };
  }, [paneSelection]);

  const synchronizeScene = useCallback(async (expectedSignature: string): Promise<boolean> => {
    if (!sessionId || syncInFlightRef.current || closingRef.current) return false;
    const body = buildSceneRequest();
    if (!body) return false;
    const sentSignature = sceneRequestContentSignature(body);
    let markDone!: () => void;
    sceneSyncDoneRef.current = new Promise<void>((resolve) => { markDone = resolve; });
    syncInFlightRef.current = true;
    try {
      const response = await syncScene(sessionId, body, {
        ownerToken: ownerToken ?? sessionTokenRef?.current ?? null,
      });
      if (closingRef.current) return false;
      const latest = buildSceneRequest(false);
      if (!latest || sceneRequestContentSignature(latest) !== sentSignature
        || sentSignature !== expectedSignature) {
        // 用户在请求在途期间又改了场景：不能把旧响应覆盖回新状态。
        setSyncRetryRevision((revision) => revision + 1);
        return false;
      }
      const current = useHudStore.getState().comparison;
      if (current.active) {
        // 服务端铸/验证的 view_id 回写本地，避免下次同步重新生成身份。
        useHudStore.getState().applyComparisonScene({
          kind: response.scene.kind,
          primaryLayerId: response.scene.left?.family ?? null,
          secondaryLayerId: response.scene.right?.family ?? null,
          panes: {
            ...(response.scene.left ? { left: response.scene.left.binding } : {}),
            ...(response.scene.right ? { right: response.scene.right.binding } : {}),
          },
          sync: response.scene.sync,
          activePane: response.scene.active_pane,
          sceneId: response.scene.scene_id,
          sceneVersion: response.scene.version,
        }, response.scene.origin);
      }
      lastSyncedSignatureRef.current = sentSignature;
      return true;
    } catch (error) {
      devOnly.warn('[comparison] scene sync failed:', error);
      return false;
    } finally {
      syncInFlightRef.current = false;
      sceneSyncDoneRef.current = null;
      markDone();
    }
  }, [sessionId, ownerToken, sessionTokenRef, buildSceneRequest]);

  // 本地变更 → 服务端再验证（内容签名去重，保留最近版本供 CAS）。
  const sceneSyncSignature = useHudStore((s: HudState) => {
    const c = s.comparison;
    if (!c?.active) return '';
    return JSON.stringify({
      kind: c.kind, left: c.panes?.left ?? null, right: c.panes?.right ?? null,
      primary: c.primaryLayerId, secondary: c.secondaryLayerId,
      sync: comparisonSyncDims(c), active: c.activePane,
      selection: paneSelection?.selection_revision ?? null,
    });
  });
  const observationSignature = `${JSON.stringify(viewportObservations)}|${renderObservationRevision}`;
  useEffect(() => {
    if (!active || !sessionId || !sceneSyncSignature || syncInFlightRef.current) return;
    const request = buildSceneRequest(false);
    if (!request) return;
    const expectedSignature = sceneRequestContentSignature(request);
    if (expectedSignature === lastSyncedSignatureRef.current) return;
    const timer = setTimeout(() => { void synchronizeScene(expectedSignature); }, 400);
    return () => clearTimeout(timer);
  }, [active, sessionId, sceneSyncSignature, observationSignature, syncRetryRevision, synchronizeScene, buildSceneRequest]);

  function handleResetCamera() {
    const primary = primaryHostRef.current?.getMap();
    const secondary = secondaryMapRef.current?.getMap();
    if (!primary || !secondary) return;
    isSyncingRef.current = true;
    try {
      applyCameraPatch(secondary, readCamera(primary));
    } finally {
      isSyncingRef.current = false;
    }
  }

  function handleFitCommonExtent() {
    const primary = primaryHostRef.current?.getMap();
    const secondary = secondaryMapRef.current?.getMap();
    if (!primary || !secondary) return;
    try {
      const a = primary.getBounds();
      const b = secondary.getBounds();
      const common = intersectBboxes(
        [a.getWest(), a.getSouth(), a.getEast(), a.getNorth()],
        [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()],
      );
      if (!common) return;
      isSyncingRef.current = true;
      try {
        primary.fitBounds([[common[0], common[1]], [common[2], common[3]]] as never, { padding: 24 });
        secondary.fitBounds([[common[0], common[1]], [common[2], common[3]]] as never, { padding: 24 });
      } finally {
        isSyncingRef.current = false;
      }
    } catch (error) {
      devOnly.warn('[comparison] fit common extent failed:', error);
    }
  }

  const handleSaveScene = useCallback(async () => {
    if (!sessionId || sceneBusy) return;
    const label = window.prompt(tNow('mapComparison.actions.sceneName'), `Comparison ${new Date().toISOString().slice(0, 16)}`);
    if (!label?.trim()) return;
    setSceneBusy(true);
    try {
      const request = buildSceneRequest(false);
      if (!request) return;
      const synced = await synchronizeScene(sceneRequestContentSignature(request));
      if (!synced) return;
      await saveNamedScene(sessionId, label.trim(), {
        ownerToken: ownerToken ?? sessionTokenRef?.current ?? null,
      });
      await loadSceneOptions();
    } catch (error) {
      devOnly.warn('[comparison] save named scene failed:', error);
    } finally {
      setSceneBusy(false);
    }
  }, [sessionId, sceneBusy, synchronizeScene, buildSceneRequest, ownerToken, sessionTokenRef, loadSceneOptions]);

  const handleRestoreScene = useCallback(async (sceneRefId: string) => {
    if (!sessionId || sceneBusy) return;
    setSceneBusy(true);
    try {
      const response = await restoreNamedScene(sessionId, sceneRefId, {
        base_version: useHudStore.getState().comparison.sceneVersion ?? 0,
        client_seq: ++clientSeqRef.current,
      }, { ownerToken: ownerToken ?? sessionTokenRef?.current ?? null });
      const scene = response.scene;
      useHudStore.getState().applyComparisonScene({
        kind: scene.kind,
        primaryLayerId: scene.left?.family ?? null,
        secondaryLayerId: scene.right?.family ?? null,
        panes: {
          ...(scene.left ? { left: scene.left.binding } : {}),
          ...(scene.right ? { right: scene.right.binding } : {}),
        },
        sync: scene.sync,
        activePane: scene.active_pane,
        sceneId: scene.scene_id,
        sceneVersion: scene.version,
      }, 'restore');
      await loadSceneOptions();
    } catch (error) {
      devOnly.warn('[comparison] restore named scene failed:', error);
    } finally {
      setSceneBusy(false);
    }
  }, [sessionId, sceneBusy, ownerToken, sessionTokenRef, loadSceneOptions]);

  const handleClose = useCallback(() => {
    if (closingRef.current) return;
    closingRef.current = true;
    const pendingSync = sceneSyncDoneRef.current;
    exitComparison?.();
    if (sessionId) {
      void (async () => {
        try {
          // 先等在途 PUT 落定，再发 DELETE，避免旧请求在关闭后重新写回 active。
          if (pendingSync) await pendingSync;
          await closeScene(sessionId, { ownerToken: ownerToken ?? sessionTokenRef?.current ?? null });
        } catch (error) {
          devOnly.warn('[comparison] close scene failed:', error);
        } finally {
          closingRef.current = false;
          setSyncRetryRevision((revision) => revision + 1);
        }
      })();
    } else {
      closingRef.current = false;
    }
  }, [exitComparison, sessionId, ownerToken, sessionTokenRef]);

  if (!active) return null;

  // W6：side-by-side = 真双面板（主图画布收缩左半幅由 map-panel 承担，副图
  // 占右半幅、无裁剪）；swipe = position 驱动的覆盖层裁剪。
  const sideBySide = kind === 'side-by-side';
  const clipLeft = sideBySide ? 0.5 : position;

  // W6 legend parity：图层族中带 legend_spec 的可见层经同一 LegendStack 组件渲染
  //（与主图同一图例真相，不建第二实现）。
  const familyLegendEntries = (familyId: string | null): LegendStackEntry[] => !familyId
    ? []
    : layers
        .filter(
          (l) =>
            comparisonFamilyId(l) === familyId
            && l.visible
            && !!l.legend_spec
            && l.type !== 'heatmap',
        )
        .map((l) => ({ id: l.id, name: l.name, legendSpec: l.legend_spec! }));
  const secondaryLegendEntries: LegendStackEntry[] = sideBySide ? familyLegendEntries(secondaryLayerId) : [];
  // 左窗格绑定历史来源时主图被卸载，map-panel 的图例 / 制图 chrome 被本覆盖层整体
  // 盖住：两侧图层族的图例改由覆盖层补渲染（左下 = 左窗格族，右下 = 右窗格族）。
  const detachedLeftLegendEntries: LegendStackEntry[] = leftDetached ? familyLegendEntries(primaryLayerId) : [];
  const detachedRightLegendEntries: LegendStackEntry[] = leftDetached && !sideBySide
    ? familyLegendEntries(secondaryLayerId)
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
      className="pointer-events-none absolute inset-0 z-40"
    >
      {/* 左窗格外部来源宿主：map-panel 已卸载主图，避免 3 个活跃 WebGL context。 */}
      {leftDetached && (
        <div
          data-testid="comparison-primary-map"
          className="pointer-events-auto absolute inset-0"
          style={sideBySide ? { right: '50%' } : { clipPath: `inset(0 ${(1 - position) * 100}% 0 0)` }}
        >
          <Map
            ref={leftMapRef}
            id="comparison-primary-external"
            initialViewState={detachedInitialView}
            onMove={syncPrimaryToSecondary}
            onLoad={handleLeftLoad}
            onMoveEnd={() => reportViewport(leftBinding, leftMapRef.current?.getMap())}
            onClick={handlePrimaryClick}
            onMouseMove={handlePrimaryMouseMove}
            style={{ position: 'absolute', inset: 0 }}
            mapStyle={mapStyle}
            attributionControl={false}
            transformRequest={transformRequest}
          />
          <div
            data-testid="comparison-pane-status-left"
            data-status={leftResolution?.status ?? 'loading'}
            data-code={leftResolution?.status === 'unavailable' ? leftResolution.code : undefined}
            role={leftResolution?.status === 'unavailable' ? 'status' : undefined}
            className={
              leftResolution?.status === 'unavailable'
                ? 'pointer-events-none absolute left-2 top-2 z-[6] max-w-[70%] rounded-agent-sm border border-status-warning/80 bg-surface-raised/95 px-2 py-1 text-micro text-status-warning'
                : 'sr-only'
            }
          >
            {leftResolution?.status === 'unavailable'
              ? `${t('mapComparison.pane.unavailable')} · ${unavailableText(leftResolution)}`
              : t('mapComparison.pane.ready')}
          </div>
          <div
            aria-hidden
            data-testid="comparison-primary-attribution"
            className="pointer-events-none absolute bottom-0 left-0 z-[5] bg-black/40 px-1 py-0.5 text-[10px] leading-none text-white/85"
          >
            {basemapAttribution}
          </div>
        </div>
      )}
      {/* 副图覆盖层：swipe 模式 clip-path 裁剪渲染与命中测试（裁剪区外指针
          穿透到主地图）；side-by-side 模式占右半幅 pane（无裁剪）。 */}
      <div
        data-testid="comparison-secondary-map"
        className="pointer-events-auto absolute inset-0"
        style={sideBySide ? { left: '50%' } : { clipPath: `inset(0 0 0 ${clipLeft * 100}%)` }}
      >
        <Map
          ref={secondaryMapRef}
          id="comparison-secondary"
          initialViewState={leftDetached ? detachedInitialView : DEFAULT_VIEW_STATE}
          onMove={syncSecondaryToPrimary}
          onLoad={handleSecondaryLoad}
          onMoveEnd={() => reportViewport(rightBinding, secondaryMapRef.current?.getMap())}
          onClick={handleSecondaryClick}
          onMouseMove={handleSecondaryMouseMove}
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
        {externalState.candidate && (
          <div
            data-testid="comparison-candidate-status"
            data-candidate-state={externalState.candidate.state}
            data-impact={externalState.impact?.level ?? 'unknown'}
            className="pointer-events-none absolute right-2 top-2 z-[6] max-w-[55%] rounded-agent-sm border border-edge-subtle bg-surface-raised/95 px-2 py-1 text-micro text-ink"
          >
            <span className="font-medium">{t('mapComparison.pane.candidate')} · {externalState.candidate.title || externalState.candidate.candidate_id}</span>
            <span className="mx-1 text-ink-disabled">/</span>
            <span>{candidateStateLabel(externalState.candidate.state)}</span>
            {externalState.impact?.level && (
              <><span className="mx-1 text-ink-disabled">/</span><span>{candidateImpactLabel(externalState.impact.level)}</span></>
            )}
            {externalState.reviewOnly && (
              <div className="mt-0.5 text-status-warning">{t('mapComparison.pane.reviewOnly')}</div>
            )}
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

      {/* 分离宿主下的图例（覆盖层层级，不被副图裁剪）：与 map-panel 的 LegendStack
          同一落点（左 16px、贴底），底边抬高避开各窗格自带的署名行。 */}
      {detachedLeftLegendEntries.length > 0 && (
        <div
          data-testid="comparison-legend-left"
          className="pointer-events-none absolute bottom-7 left-0 top-0 z-[5] w-[min(42%,280px)]"
        >
          <LegendStack entries={detachedLeftLegendEntries} />
        </div>
      )}
      {detachedRightLegendEntries.length > 0 && (
        <div
          data-testid="comparison-legend-right"
          className="pointer-events-none absolute bottom-7 right-0 top-0 z-[5] w-[min(42%,280px)] [--map-chrome-left:0px]"
        >
          <LegendStack entries={detachedRightLegendEntries} />
        </div>
      )}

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

      {/* 窗格标签 + 对比控制条（普通用户无需对话即可操作同一比较现场） */}
      <div
        className="absolute left-1/2 top-14 z-20 w-max max-w-[calc(100%-1rem)] -translate-x-1/2"
        style={controlsOverlayInset > 0 ? {
          left: `calc(50% + ${controlsOverlayInset / 2}px)`,
          maxWidth: `calc(100vw - ${controlsOverlayInset}px - 1rem)`,
        } : undefined}
      >
        <ComparisonControls
          kind={kind}
          primaryName={leftExternalState.candidate?.title ?? primaryName ?? t('map.compare.primaryFallback')}
          secondaryName={externalState.candidate?.title ?? secondaryName ?? t('map.compare.secondaryFallback')}
          sync={syncDims}
          time={rightBinding?.time}
          timeFrames={timeFrames.map((frame) => ({ id: frame.id, label: frame.label }))}
          scenes={sceneOptions}
          comparability={comparability ?? undefined}
          busy={sceneBusy}
          onKind={(next) => updateComparison?.({ kind: next })}
          onSync={(dims) => useHudStore.getState().setComparisonSync(dims)}
          onSwap={() => useHudStore.getState().swapComparisonPanes()}
          onResetCamera={handleResetCamera}
          onFitCommonExtent={handleFitCommonExtent}
          onTime={(time: PaneTimeBinding) => {
            if (!rightBinding) {
              useHudStore.getState().bindComparisonPane('right', defaultPaneBinding('comparee'));
            }
            useHudStore.getState().setComparisonTime('right', time);
          }}
          onSaveScene={() => { void handleSaveScene(); }}
          onRestoreScene={(sceneRefId) => { void handleRestoreScene(sceneRefId); }}
          onClose={handleClose}
        />
      </div>
    </div>
  );
}
