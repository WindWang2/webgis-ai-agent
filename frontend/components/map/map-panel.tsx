"use client"
import { useT } from '@/lib/i18n/useT';
import { focusCommitsUserView } from '@/lib/map/focus-origin';
// G20：像元检视的地图点击广播（局部接线，不改既有交互）
import { publishMapClick } from '@/lib/raster-authoring/map-click';
import { rankClickFeatures } from '@/lib/map/click-ranking';
import { useState, useRef, useCallback, useEffect, useMemo, useSyncExternalStore } from "react"
import { AlertTriangle, RefreshCw } from "lucide-react"
import { MAP_STYLES, MapStyleOption } from "@/lib/constants"

const EMPTY_SELECTION_FILTERS: Record<string, unknown[]> = {}
import Map, { MapRef, ViewStateChangeEvent } from "react-map-gl/maplibre"
import type { StyleSpecification } from "maplibre-gl"
// #1597 — set the maplibre-gl worker URL before any Map is created.
import "@/lib/maplibre-worker"
import type { Layer } from "@/lib/types/layer"
import { GOAL_REPAIR_REOBSERVE_EVENT } from "@/lib/types/goal-repair"

/**
 * #689 图例-过滤对账的纯判定：图例 onFilterChange 载荷 → activeFilters 状态。
 * 恰好覆盖全部类（全可见/规格重置）→ 移除该层过滤键；其余一律保留——含
 * 用户全隐藏的空 ranges（adapter 的 ["any"] 空表达式在 MapLibre 求值为
 * false，正确渲染"该层全部隐藏"）。把空 ranges 当重置删键会让地图全显
 * 而图例全隐（评审修正的反向不一致）。
 */
export function resolveFilterState(
  prev: Record<string, number[][]>,
  layerId: string,
  ranges: number[][],
  layers: Layer[],
): Record<string, number[][]> {
  const spec = layers.find((l) => l.id === layerId)?.legend_spec;
  const breaks = spec && spec.type === "graduated" ? spec.breaks : null;
  const expected = Array.isArray(breaks) ? breaks.length - 1 : null;
  const isFullVisible = expected !== null && ranges.length === expected;
  if (isFullVisible) {
    if (!prev[layerId]) return prev;
    const next = { ...prev };
    delete next[layerId];
    return next;
  }
  return { ...prev, [layerId]: ranges };
}

/**
 * qa-openapi-b2（Open-7/8）：categorical 图例点击过滤的对账纯判定 ——
 * 与 resolveFilterState 同纪律：键集恰好覆盖 spec 全部类别（全可见/
 * 规格重置）→ 移除该层过滤键；其余一律保留（含全关闭的空键集 ——
 * adapter 的 in/literal 空数组求值 false，正确渲染"全部隐藏"）。
 */
export function resolveCategoryFilterState(
  prev: Record<string, (string | number | boolean)[]>,
  layerId: string,
  visibleKeys: (string | number | boolean)[],
  layers: Layer[],
): Record<string, (string | number | boolean)[]> {
  const spec = layers.find((l) => l.id === layerId)?.legend_spec;
  const categories = spec && spec.type === "categorical" ? spec.categories : null;
  // qa-classic-gis（Open-13）：bivariate 独处复位上行的全量键集 = n² 类别
  // 索引 —— 与 categorical 同一"全量=无过滤"清除语义（不留冗余表达式）。
  const bivariateCount = spec && spec.type === "bivariate" ? (spec.n ?? 0) ** 2 : null;
  const expected = Array.isArray(categories) ? categories.length : bivariateCount;
  const isFullVisible = expected !== null && visibleKeys.length === expected;
  if (isFullVisible) {
    if (!prev[layerId]) return prev;
    const next = { ...prev };
    delete next[layerId];
    return next;
  }
  return { ...prev, [layerId]: visibleKeys };
}

/** Identity of spec-driven 3D camera (mode + explicit pitch/bearing/transition).
 *  Layer toggles bump liveGeneration but must not easeTo north-up (#1385 F01).
 *  G3D05：terrain 身份（source/exaggeration）并入 —— 仅改夸张系数也必须
 *  重放地形效果（enable3DTerrain 的 setTerrain 参数随身份变化）。 */
export function sceneCameraIdentity(committed: unknown): string {
  const scene = (committed as {
    scene?: {
      mode?: string
      camera?: { pitch?: number; bearing?: number; transition_ms?: number }
      terrain?: { source?: string; exaggeration?: number }
    }
  } | null)?.scene
  if (!scene || typeof scene !== "object") return "2d"
  const mode = typeof scene.mode === "string" && scene.mode ? scene.mode : "2d"
  const camera = scene.camera
  const pitch = camera && typeof camera.pitch === "number" ? camera.pitch : ""
  const bearing = camera && typeof camera.bearing === "number" ? camera.bearing : ""
  const transition = camera && typeof camera.transition_ms === "number" ? camera.transition_ms : ""
  const terrain = scene.terrain
  const exag = terrain && typeof terrain.exaggeration === "number" ? terrain.exaggeration : ""
  const terrainSrc = terrain && typeof terrain.source === "string" ? terrain.source : ""
  return `${mode}:${pitch}:${bearing}:${transition}:${exag}:${terrainSrc}`
}

/** qa-rep5 Case-23：spec scene.projection 身份派生（type+center 稳定串）。
 *  缺失 = "mercator"（既有语义；spec 是投影状态的唯一属主）。 */
export function sceneProjectionIdentity(committed: unknown): string {
  const scene = (committed as {
    scene?: { projection?: { type?: string; center?: unknown } }
  } | null)?.scene
  const proj = scene && typeof scene === "object" ? scene.projection : undefined
  if (!proj || typeof proj !== "object" || typeof proj.type !== "string") return "mercator"
  const center = Array.isArray(proj.center) ? proj.center.join(",") : ""
  return `${proj.type}:${center}`
}

/** Identity of spec-driven 3D scene assets（v1.7 G3D02）：mode + 资产
 *  （id/source/visible/placement/lod 的稳定串）。图层开关等 presentation
 *  变更不触发 3D 同步效应（资产挂载是 scene 域事实）。 */
/** dev-only 3D 拾取观察窗（__mapErrors 同款纪律：生产零暴露、有界；
 * 旅程/诊断消费）。 */
function noteScene3dPickDebug(
  point: { x: number; y: number },
  canvas: { clientWidth?: number; clientHeight?: number } | undefined,
  hit: { assetId: string } | null,
  debugAssets?: unknown,
  camera?: { center?: unknown; zoom?: unknown; pitch?: unknown; bearing?: unknown },
): void {
  if (process.env.NODE_ENV !== 'development') return
  try {
    ;(window as unknown as { __scene3dPick?: unknown }).__scene3dPick = {
      at: `${Math.round(point.x)},${Math.round(point.y)}`,
      canvas: `${canvas?.clientWidth ?? 0}x${canvas?.clientHeight ?? 0}`,
      hit: hit ? hit.assetId : null,
      ...(debugAssets ? { assets: debugAssets } : {}),
      ...(camera ? {
        center: camera.center ? `${(camera.center as { lng?: number }).lng?.toFixed(4)},${(camera.center as { lat?: number }).lat?.toFixed(4)}` : null,
        zoom: camera.zoom, pitch: camera.pitch, bearing: camera.bearing,
      } : {}),
    }
  } catch { /* 环境异常不影响主链 */ }
}

export function sceneAssetsIdentity(committed: unknown): string {
  const scene = (committed as {
    scene?: {
      mode?: string
      assets?: Array<{
        id?: string; source?: string; visible?: boolean
        placement?: unknown; lod?: unknown
      }>
    }
  } | null)?.scene
  if (!scene || typeof scene !== "object") return "none"
  const mode = typeof scene.mode === "string" && scene.mode ? scene.mode : "2d"
  const assets = scene.assets ?? []
  const digest = assets
    .map((a) => `${a.id ?? ''}@${a.source ?? ''}:${a.visible === false ? '0' : '1'}:${JSON.stringify(a.placement ?? null)}:${JSON.stringify(a.lod ?? null)}`)
    .join('|')
  return `${mode}#${digest}`
}
import { MapActionHandler } from "./map-action-handler"
import { makeMapCapture, registerMapCapture } from "@/lib/visual-context/map-capture"
import { SceneController } from "./scene-controller"
import { SketchEditor } from "./sketch-editor"
import { LabelEditor } from "./label-editor"
import { FeatureLayerEditor } from "./feature-layer-editor"
import { SpatialSketchTool } from "@/components/copilot/spatial-sketch-tool"
import { WidgetHost } from "@/components/copilot/generative-widgets/widget-host"
import { LegendStack } from "./legend-stack"
import { categoricalKeyIdentity } from "./legends/categorical-legend"
import { MapDecorations } from "./map-decorations"
import { CHROME_RENDERABLE_TYPES, specHasDecorationComponent } from '@/lib/map-components/chrome-types'
import { MapToolbarHUD, type MeasureMode } from "./map-toolbar-hud"
import { VisualRepairCard } from "./visual-repair-card"
import { MapHarnessCards } from "./map-harness-cards"
import { useHudStore, type HudState } from "@/lib/store/useHudStore"
import * as renderer from "@/lib/map-kit/renderer"
import { applyBasemapMute, noteBasemapStyleLoaded } from "@/lib/map-kit/basemap-mute"
import { remountCustomOverlays } from "@/lib/map-kit/custom-overlay-registry"
import { installQaMapProbe } from "@/lib/map-kit/qa-map-probe"
import {
  fitBounds as navFitBounds,
  calculateBBox,
  calculateBBoxAsync,
  isPrecomputedBboxSafe,
  haversineDistance,
  polygonAreaKm2,
  formatDistance,
  formatArea,
} from "@/lib/map-kit/navigation"
import { MapSpecRuntime } from "@/lib/mapspec-runtime"
// G3D01：地形挂载治理入口（air_gapped 降级 + 证据披露；见 terrain-governance.ts）。
import { applySpecTerrain3D } from "@/lib/map-kit/terrain-governance"
import { composeLiveMapSpec, hasUsableHudRefPayload } from "@/lib/mapspec/live-spec"
import {
  injectResolvedRefSources,
  subscribeRefSources,
  getRefSourcesGeneration,
  getRefSourceBudget,
} from "@/lib/mapspec/ref-source-resolver"
import {
  getCommittedMapSpec,
  getMapSpecLiveGeneration,
  getMapSpecSessionCursor,
  getPendingPresentation,
  getPendingRemoved,
  subscribeMapSpecLive,
} from "@/lib/mapspec/session-cursor"
import { scenarioModeToComparisonKind } from "@/lib/mapspec/scenario-mode"
import { computeInteractiveIds } from "@/lib/map-kit/interactive-ids"
import { MapSpecChrome } from "@/components/map/map-spec-chrome"
import { PoiInfoPanel } from "@/components/map/poi-info-panel"
// ADR-0227 Interaction IR V1：用户地图交互事件（观察层，只记录事实）。
import {
  emitViewportSettled,
  emitFeatureDeselected,
  emitFeatureSelected,
  emitMeasurementCreated,
} from "@/lib/interaction/bus"
import type { Scene3dPickHit } from "@/lib/map-kit/scene3d"
import { resolveSceneCameraEase } from "@/lib/map-kit/scene3d/scene-camera-bridge"
import { ComparisonView } from "@/components/map/comparison"
import { FrameProductGrid } from "@/components/map/frames/frame-grid"
import { mapInstanceRegistry } from "@/components/map/frames/frame-instance-registry"
import { TemporalTimeController } from "@/components/map/temporal-time-controller"
import { applyTemporalToSpec } from "@/lib/temporal-map/filter"
import type { MapSpecTemporalConfig } from "@/lib/mapspec-compiler/types"
import {
  getLiveTemporalFrame,
  getLiveTemporalGeneration,
  getLiveTemporalRequest,
  markLiveApplied,
  subscribeLiveTemporal,
} from "@/lib/temporal-map/live-frame"
import { raiseAnnotationLayers } from "@/lib/map-commands/annotationHelpers"
import { notifyUserGestureStart, notifyUserGestureEnd } from "@/lib/map-commands/camera-arbitration"
import { devOnly } from "@/lib/utils/logger"
import { nextViewportSeq, viewportSeqTracker } from "@/lib/utils/viewport-seq"
import { buildTileTransformRequest, recoverFirstPartyTileAuth } from "@/lib/map-kit/tile-auth"
import {
  getSelection,
  getSelectionEpoch,
  getSelectionFilterExpression,
  getSelectionIdFilterExpression,
  publishSelection,
  registerSelectionHandleReleaser,
  subscribeSelection,
  getSelectionGeneration,
} from "@/lib/selection/selection-store"
import { flowNodeSelectionPayload, getFlowSelectionFilters } from "@/lib/selection/flow-selection"
import {
  getPaneSelectionAttribution,
  recordPaneSelectionAttribution,
  selectionAllowedForPrimary,
} from "@/lib/map-comparison/pane-selection"
import { paneNeedsDetachedHost } from "@/lib/map-comparison/binding"
import { committedLayerBbox, flowFamilyLayerIds } from "@/lib/flow/flow-product"
// G46：联合探索活动过滤（作者条件，与 selection 分立的投影通道）
import {
  getExploration,
  getExplorationFilterExpression,
  getExplorationGeneration,
  subscribeExploration,
} from "@/lib/linked-exploration/condition-store"
import { releaseSelectionHandle } from "@/lib/api/selection-handles"
import { augmentBrushSelectionWithHandle } from "@/lib/selection/brush-handle"
import { getSessionIdentity } from "@/lib/store/session-identity"
import { publishViewportContext } from "@/lib/selection/viewport-context"
import {
  normalizeScreenRect,
  isBrushRectViable,
  projectBrushHits,
} from "@/lib/selection/brush-select"
import { commitExplicitView } from "@/lib/mapspec/user-mutation"
import {
  deriveFilterEvidence,
  recordFilterEvidence,
  type LayerFilterEvidence,
} from "@/lib/layers/filter-evidence"
import { useCartographicObservation } from "@/lib/hooks/use-cartographic-observation"
import { HoverTooltipOverlay } from "./hover-tooltip-overlay"
import { ProfileCursorOverlay } from "./profile-cursor-overlay"
import { useFeatureSelection } from "@/lib/hooks/use-feature-selection"
// F13（ADR-0261 D4）：可见层 pin 生命周期随地图在场激活 —— 模块级
// HUD store 订阅（与 tab 显隐无关），会话切换自动 sweep 旧会话 pin。
import "@/lib/data-plane/visibility-pin"

interface MapPanelProps {
  layers: Layer[]
  onRemoveLayer: (id: string) => void
  onToggleLayer: (id: string) => void
  onViewportChange?: (center: [number, number], zoom: number, bearing: number, pitch: number) => void
  sessionId?: string | null
  ownerToken?: string | null
  /**
   * SEC-08 anonymous owner_token source (stable ref, read LIVE per request).
   * The token arrives via SSE after the map is constructed and @vis.gl/
   * react-maplibre never re-applies transformRequest on prop change, so the
   * transformRequest closure must read the ref's current value instead of
   * capturing a snapshot.
   */
  sessionTokenRef?: React.MutableRefObject<string | null>
}

import { useMapAction } from "@/lib/contexts/map-action-context"

export function getMapStyle(option: MapStyleOption | undefined, index: number): string | StyleSpecification {
  if (!option) return { version: 8, sources: {}, layers: [{ id: "offline-background", type: "background", paint: { "background-color": "#17212b" } }] };
  if (option.type === "raster") {
    const sourceId = `raster-tiles-${index}`;
    const layerId = `raster-tiles-layer-${index}`;
    return {
      version: 8,
      sources: {
        [sourceId]: {
          type: "raster",
          tiles: [option.url],
          tileSize: 256,
          // G3D01 D7：per-provider 署名（providers.ts 治理目录携带）。
          // 此前对所有 raster provider 硬编码 OSM 署名 —— 对 Carto/ESRI/
          // OpenTopoMap/高德等是错误的署名（许可红线），且丢失 OSM 链接外的
          // 其他数据来源信息。空串 = 无署名数据（契约测试保证不为空）。
          attribution: option.attribution || "",
        },
      },
      layers: [
        {
          id: layerId,
          type: "raster",
          source: sourceId,
          minzoom: 0,
          maxzoom: 22,
        },
      ],
    }
  }
  return option.url
}

interface MapViewState {
  longitude: number;
  latitude: number;
  zoom: number;
  bearing?: number;
  pitch?: number;
}

const DEFAULT_VIEW_STATE: MapViewState = {
  longitude: 116.4074,
  latitude: 39.9042,
  zoom: 4,
  bearing: 0,
  pitch: 0,
}

export function MapPanel({
  layers,
  onRemoveLayer: _onRemoveLayer,
  onToggleLayer: _onToggleLayer,
  onViewportChange,
  sessionId,
  ownerToken,
  sessionTokenRef,
}: MapPanelProps) {
  const t = useT();
  // G3DV2-B M5：拾取卡文案走 map 命名空间限定键 —— 全键字面量会被
  // maplibre-mock-surface 静态扫描误判为 MapLibre 成员访问（前缀点链）。
  const tMap = useT('map');
  const refBudgetNotice = useRef<string | null>(null);
  void _onRemoveLayer;
  void _onToggleLayer;

  const { selectedBaseLayer, registerSnapshotFn, dispatchAction } = useMapAction()
  // P-9（#882）：非受控相机 —— MapLibre 实例自持真相，onMove 只写
  // viewStateRef（0 re-render 成本）；程序化移动走 mapRef/命令通道。
  // 旧受控回灌（setViewState → {...viewState}）是恒等反馈环，移动期间
  // 每帧触发 MapPanel 整组件重渲染。
  const viewStateRef = useRef(DEFAULT_VIEW_STATE)
  const [decorState, setDecorState] = useState({
    zoom: DEFAULT_VIEW_STATE.zoom,
    centerLat: DEFAULT_VIEW_STATE.latitude,
    bearing: 0,
    // 真实俯仰（move 结算时更新；HUD 俯仰指示消费 —— 此前硬编码 60/0 与
    // spec 相机脱钩）。
    pitch: 0,
    // P3：graticule 真实地理 bounds（move 结算时更新；缺席=渲染器自弃）。
    bounds: undefined as { west: number; south: number; east: number; north: number } | undefined,
  })
  const [mapReady, setMapReady] = useState(false)
  const [runtimeRecoveryGeneration, setRuntimeRecoveryGeneration] = useState(0)
  // is3D 来自 store，与设置面板 setIs3D 联动。原先 useState 死锁在 false。
  const is3D = useHudStore((s: HudState) => s.is3D)
  // W6 真双面板：side-by-side 激活时主图画布收缩为左半幅 —— 主图视口真实
  // 变为半宽，与右侧副图 pane 相机同步后覆盖同一地理范围（有效对比）。
  const comparisonSideBySide = useHudStore(
    (s: HudState) => s.comparison?.active === true && s.comparison?.kind === "side-by-side",
  )
  // GOAL-20261201-06：左窗格使用候选/历史只读来源时，主图 Map 卸载，由
  // ComparisonView 的左覆盖宿主接管，避免 3 个活跃 WebGL context。
  const comparisonLeftExternal = useHudStore(
    (s: HudState) => s.comparison?.active === true
      && paneNeedsDetachedHost(s.comparison?.panes?.left),
  )
  const comparisonSessionRef = useRef(sessionId)
  // transformRequest 的会话身份活读（与 sessionTokenRef 同一纪律）：
  // react-maplibre 不会在 prop 变化时重挂 transformRequest，构造期捕获的
  // sessionId 在跨会话切换后永久陈旧——ref:raster 重写会钉死首发会话。
  const liveSessionIdRef = useRef(sessionId)
  useEffect(() => {
    liveSessionIdRef.current = sessionId ?? null
  }, [sessionId])
  useEffect(() => {
    if (comparisonSessionRef.current === sessionId) return
    comparisonSessionRef.current = sessionId
    // pane/source 身份是会话域状态：切会话必须摘掉旧绑定，不能把 A 会话的
    // candidate/anchor 指代带到 B 会话（服务端也会拒绝，但 UI 不应先冒充）。
    useHudStore.getState().exitComparison?.('spec')
  }, [sessionId])
  const [activeFilters, setActiveFilters] = useState<Record<string, number[][]>>({})
  // qa-openapi-b2（Open-7/8）：categorical 图例点击过滤的可见键集（与
  // graduated 的 ranges 平行通道 —— 类别语义不挤 number[][]）。
  const [activeCategoryFilters, setActiveCategoryFilters] = useState<Record<string, (string | number | boolean)[]>>({})
  // Workspace V2（Goal D3）：chart→map 类别选择 → per-layer MapLibre 过滤
  // 表达式（与图例 activeFilters 同一 compose/reconcile 通道）。成本语义：
  // source 引用不变（零重拉/零数据重建），但 filter 变化会触发该层的
  // recompile（remove+add —— 与图例过滤同款既有路径，可能有一帧闪烁）。
  // 空选择用冻结空表（稳定身份 → 无 reconcile 扰动）。
  // id 空间桥接：chart 绑定的是 spec 层 id，HUD 路径按行 id 过滤 ——
  // 两个键都发（_mapspecLayerId 别名解析），别名缺席时如实只发原生键。
  const selectionGeneration = useSyncExternalStore(subscribeSelection, getSelectionGeneration)
  // G46：联合探索条件世代（活动过滤投影的变更信号）
  const explorationGeneration = useSyncExternalStore(subscribeExploration, getExplorationGeneration)
  const selectionFilters = useMemo(() => {
    const selection = getSelection()
    // G46：联合探索活动过滤（作者条件，与 hover/焦点/选中分立）——
    // 组合 where 的 MapLibre 精确表达式（typed identity），AND 进同层
    // 投影面（一次 setFilter 快路径；不写 MapSpec、不重拉 source）。
    const exploration = getExploration()
    const explorationExpression = exploration
      ? getExplorationFilterExpression(exploration.layerId)
      : null
    const out: Record<string, unknown[]> = {}
    if (explorationExpression && exploration) {
      const keys = new Set<string>([exploration.layerId])
      for (const row of useHudStore.getState().layers) {
        if (row._mapspecLayerId === exploration.layerId) keys.add(row.id)
      }
      for (const key of keys) out[key] = explorationExpression
    }
    // G21：OD flow 焦点过滤（共享 SelectionContext 的 flow 局部适配）——
    // 与探索过滤同层叠加，键含 HUD 镜像行 id。
    const flowFilters = getFlowSelectionFilters(selection)
    if (flowFilters) {
      for (const [layerId, expression] of Object.entries(flowFilters)) {
        out[layerId] = expression
        for (const row of useHudStore.getState().layers) {
          if (row._mapspecLayerId === layerId) out[row.id] = expression
        }
      }
    }
    // 无 transient 选择时：探索/flow 过滤（若有）即为全部投影面。
    if (!selection) return Object.keys(out).length ? out : EMPTY_SELECTION_FILTERS
    // GOAL-20261201-06 WP04：右窗格选择只有与主图同一真实 ref+revision 才
    // 允许投影；候选/历史窗格与主图碰巧同 layer id 时不得污染主图过滤。
    const primarySpec = getCommittedMapSpec()
    if (!selectionAllowedForPrimary(
      selection,
      getPaneSelectionAttribution(),
      primarySpec?.sources as never,
      primarySpec?.layers as never,
    )) {
      return Object.keys(out).length ? out : EMPTY_SELECTION_FILTERS
    }
    // 两条投影通道（ADR-0091）：
    // - chart 类别选择 → filter_field/类别表达式（既有 D3 路径）；
    // - map 框选 / 表格点选的要素 id 选择 → id_field/ids 表达式（V4）。
    // 二者互斥（id 投影在类别投影在场时让位）。
    const expression = selection.source === 'chart'
      ? getSelectionFilterExpression(selection.layer_id)
      : getSelectionIdFilterExpression(selection.layer_id)
    if (expression) {
      const keys = new Set<string>([selection.layer_id])
      for (const row of useHudStore.getState().layers) {
        if (row._mapspecLayerId === selection.layer_id) keys.add(row.id)
      }
      for (const key of keys) {
        // 作者条件与 transient 选择 AND 组合（E17：点击不替换作者条件）
        const existing = out[key]
        out[key] = existing ? ['all', existing, expression] : expression
      }
    }
    return Object.keys(out).length ? out : EMPTY_SELECTION_FILTERS
    // eslint-disable-next-line react-hooks/exhaustive-deps -- generation is the change signal
  }, [selectionGeneration, explorationGeneration])

  // Runtime V4（§11）：矩形框选模式 —— 拖拽画矩形，queryRenderedFeatures
  // 命中投影为有界选择载荷（ids ≤50 超限走 bbox 谓词 + 计数披露）。
  // 矩形覆盖层走**命令式 ref 更新**（review：60Hz setState 会整组件重渲染
  // 一整个 MapPanel —— 只有 transform 变化的矩形不需要 React 渲染）。
  // V7：激活态迁 toolSlice（全局工具唯一真相，与测量/绘制互斥）。
  const brushSelectActive = useHudStore((s) => s.activeMapTool === 'brush_select')
  const brushRectRef = useRef<HTMLDivElement | null>(null)
  const brushStartRef = useRef<{ x: number; y: number } | null>(null)

  /* G24/P3：注册选择句柄释放器 —— 清空/替换/会话切换时 fire-and-forget
   * DELETE（失败静默：服务端 TTL/revision 失效兜底，不阻塞 UI）。 */
  useEffect(() => {
    registerSelectionHandleReleaser((handle, refId) => {
      const { sessionId, ownerToken } = getSessionIdentity()
      if (!sessionId || !refId) return
      void releaseSelectionHandle({ sessionId, refId, handle, ownerToken })
    })
    return () => { registerSelectionHandleReleaser(null) }
  }, [])

  const [webglError, setWebglError] = useState<string | null>(null)
  const [mapKey, setMapKey] = useState(0)

  const handleMapError = useCallback((e: any) => {
    const errorObj = e?.error || e
    const msg = errorObj?.message || (typeof errorObj === 'string' ? errorObj : '')
    const status = errorObj?.status
    const type = errorObj?.type || e?.type

    if (status === 401) {
      recoverFirstPartyTileAuth(status, () => {
        const map = mapRef.current?.getMap?.()
        if (!map?.getStyle) return
        const sources = map.getStyle()?.sources ?? {}
        for (const id of Object.keys(sources)) {
          const src = map.getSource?.(id) as { reload?: () => void } | undefined
          try { src?.reload?.() } catch { /* source already removed */ }
        }
      })
    }

    // Non-fatal network / tile / sprite / glyph errors should NOT trigger full WebGL fallback UI
    const isTileOrNetwork =
      status === 404 ||
      status === 500 ||
      status === 403 ||
      /ajaxerror|fetch|tile|sprite|glyph|pbf|failed to load/i.test(msg)

    // Only fatal WebGL context failure should trigger the full WebGL fallback modal
    const isFatalWebGLError =
      /webgl|context lost|contextloss|context creation|failed to initialize webgl/i.test(msg) ||
      type === 'webglcontextcreationerror' ||
      type === 'webglcontextlost'

    if (isFatalWebGLError && !isTileOrNetwork) {
      devOnly.warn('[MapPanel] Fatal WebGL context error:', e)
      setWebglError(msg || 'WebGL context creation failed')
    } else {
      devOnly.warn('[MapPanel] Non-fatal map resource/render error:', {
        message: msg,
        status,
        type,
        sourceId: errorObj?.sourceId ?? e?.sourceId ?? e?.source?.id,
        url: errorObj?.url ?? e?.url,
      })
    }
  }, [])

  const handleRetryWebGL = useCallback(() => {
    setWebglError(null)
    setMapReady(false)
    setMapKey((k) => k + 1)
    // #1627：mapKey 重建会连旧主图实例带其上所有监听一起销毁，但
    // ComparisonView 是 <Map> 的兄弟节点（模态/地图三元之外），不随 key
    // 重挂 —— store mapLoaded 停在新 true 会让其相机同步 effect 的 deps
    // 全部不变而永不重跑，主→副同步监听静默停留在已销毁的旧实例上。
    // 新主图 onLoad 时 :1474 自然置回 true。
    useHudStore.getState().setMapLoaded(false)
  }, [])

  const mapRef = useRef<MapRef>(null)
  // G36：仅释放本 MapPanel 登记的采集函数，避免分屏时先卸载者清掉仍存活的地图。
  const mapCaptureReleaseRef = useRef<(() => void) | null>(null)
  // G25：主图活实例登记句柄（onLoad 注册 / mapKey 重建与卸载时释放 ——
  // 画幅网格预算仲裁把主图计入总数，A09）。
  const mainInstanceHandleRef = useRef<{ release: () => void } | null>(null)
  useEffect(() => {
    return () => {
      mainInstanceHandleRef.current?.release()
      mainInstanceHandleRef.current = null
      // G36：卸载时释放聊天附图采集登记（迟到的采集不得命中已销毁实例）。
      mapCaptureReleaseRef.current?.()
      mapCaptureReleaseRef.current = null
    }
  }, [])
  useEffect(() => {
    if (!comparisonLeftExternal) return
    mainInstanceHandleRef.current?.release()
    mainInstanceHandleRef.current = null
    mapCaptureReleaseRef.current?.()
    mapCaptureReleaseRef.current = null
    setMapReady(false)
    useHudStore.getState().setMapLoaded(false)
  }, [comparisonLeftExternal])
  const processLayers = useHudStore((s: HudState) => s.processLayers)
  const cartographyTitle = useHudStore((s: HudState) => s.cartographyTitle)
  const focusLayerId = useHudStore((s: HudState) => s.focusLayerId)
  const focusLayerOrigin = useHudStore((s: HudState) => s.focusLayerOrigin)
  const focusLayerSetter = useHudStore((s: HudState) => s.focusLayer)

  const currentMapStyle = useMemo(
    () => getMapStyle(MAP_STYLES[selectedBaseLayer], selectedBaseLayer),
    [selectedBaseLayer]
  )

  // 底图压饱和（switch_base_layer(mute=…)）：style 加载完成时快照底图带并重放
  // 薄纱（setStyle 会把它连同底图一起抹掉）；薄纱随 mute 数值即时应用，层序
  // 恢复在 reconcile 落定钩子里做（raiseCustomOverlayLayers 之后）。
  const baseLayerMute = useHudStore((s: HudState) => s.baseLayerMute)
  useEffect(() => {
    if (!mapReady) return
    const map = mapRef.current?.getMap()
    if (!map) return
    const onStyleLoad = () => {
      noteBasemapStyleLoaded(map)
      applyBasemapMute(map, useHudStore.getState().baseLayerMute)
    }
    map.on('style.load', onStyleLoad)
    noteBasemapStyleLoaded(map)
    applyBasemapMute(map, useHudStore.getState().baseLayerMute)
    return () => {
      map.off('style.load', onStyleLoad)
    }
  }, [mapReady])
  useEffect(() => {
    if (!mapReady) return
    applyBasemapMute(mapRef.current?.getMap(), baseLayerMute)
  }, [baseLayerMute, mapReady])

  // #514: MapLibre tile/image fetches are browser-native and cannot carry
  // headers on their own — inject the same credentials apiFetch sends
  // (Bearer for logged-in, X-Session-Token for anonymous owner_token).
  // The owner_token is read LIVE per request from the stable sessionTokenRef
  // (SSE owner_token arrival + session switch must take effect without a
  // MapLibre transformRequest re-apply).
  const transformRequest = useCallback(
    (url: string, resourceType?: string) =>
      buildTileTransformRequest(
        () => ownerToken ?? sessionTokenRef?.current ?? null,
        () => liveSessionIdRef.current ?? sessionId ?? null,
      )(url, resourceType),
    [ownerToken, sessionTokenRef, sessionId],
  )

  const handleFilterChange = useCallback((layerId: string, ranges: number[][]) => {
    setActiveFilters((prev) => resolveFilterState(prev, layerId, ranges, useHudStore.getState().layers))
  }, [])

  const handleCategoryFilterChange = useCallback((layerId: string, visibleKeys: (string | number | boolean)[]) => {
    setActiveCategoryFilters((prev) => resolveCategoryFilterState(prev, layerId, visibleKeys, useHudStore.getState().layers))
  }, [])

  // When a layer is removed or its spec fingerprint changes, any
  // activeFilters entry built from the old spec is stale and must be cleared.
  const prevSpecKeysRef = useRef<Record<string, string>>({})
  useEffect(() => {
    const nextKeys: Record<string, string> = {}
    for (const l of layers) {
      const ls = l.legend_spec
      // qa-openapi-b2：categorical 的类别键集并入身份 —— 同字段重分类
      // （键集变化）必须失效陈旧可见键过滤，否则新数据被旧键集错杀。
      // R4 评审 F207：键集身份用带类型的 JSON（逗号拼接让 ["a,b","c"] 与
      // ["a","b,c"] 同键）；外层同样改为 JSON 数组，各段含 ":"/"," 时不再歧义。
      const catKeys = ls?.type === 'categorical' ? categoricalKeyIdentity(ls.field, ls.categories) : ''
      const breaks = ls && 'breaks' in ls && Array.isArray(ls.breaks) ? ls.breaks.join(',') : ''
      const field = ls && 'field' in ls && typeof ls.field === 'string' ? ls.field : ''
      nextKeys[l.id] = ls ? JSON.stringify([l._mapspecFingerprint ?? '', breaks, field, catKeys]) : ''
    }
    const prevKeys = prevSpecKeysRef.current
    let changed = false
    const toDelete: string[] = []
    for (const id of Object.keys(prevKeys)) {
      if (!(id in nextKeys)) {
        // Layer removed
        toDelete.push(id)
        changed = true
      } else if (prevKeys[id] !== nextKeys[id]) {
        // Spec / fingerprint changed -> stale filter
        toDelete.push(id)
        changed = true
      }
    }
    if (changed) {
      setActiveFilters((prev) => {
        let next: Record<string, number[][]> | null = null
        for (const id of toDelete) {
          if (prev[id]) {
            if (!next) next = { ...prev }
            delete next[id]
          }
        }
        return next ?? prev
      })
      setActiveCategoryFilters((prev) => {
        let next: Record<string, (string | number | boolean)[]> | null = null
        for (const id of toDelete) {
          if (prev[id]) {
            if (!next) next = { ...prev }
            delete next[id]
          }
        }
        return next ?? prev
      })
    }
    prevSpecKeysRef.current = nextKeys
  }, [layers])

  // Focus Layer Effect — fit map to layer bbox when focusLayerId is set,
  // then clear it back to null so the same layer can be re-focused later.
  const lastFittedFocusRef = useRef<string | null>(null)
  useEffect(() => {
    if (!focusLayerId) {
      // #801: 复位时清掉 fitted 标记 —— 同一图层可被再次聚焦（zustand 同值
      // set 不触发订阅，重聚焦依赖这里的清理）。
      lastFittedFocusRef.current = null
      return
    }
    // #739: one fit per focus request — layers identity changes (e.g. a
    // set_view response rewriting layers) used to re-run this effect and
    // refit + re-POST set_view in a self-sustaining cycle.
    if (lastFittedFocusRef.current === focusLayerId) return
    const map = mapRef.current?.getMap()
    // #801: 标记仅在 ready 检查**之后**写入 —— 此前 map 未就绪时先写标记再
    // 早退，pre-ready 的聚焦请求永久丢失。
    if (!map || !mapReady) return
    lastFittedFocusRef.current = focusLayerId
    const target = layers.find((l) => l.id === focusLayerId)
    if (!target) {
      focusLayerSetter(null)
      return
    }
    const src = target.source as any
    let cancelled = false

    const computeAndFit = async () => {
      let bbox: [number, number, number, number] | null = null
      // F419 + V3 Performance：预计算 bbox（descriptor / 已提交 MapSpec / 内联
      // geojson.bbox）只有在不是「跨度 > 180° 的非跨线宽框」时才直接使用 —— 宽框
      // 可能是 min/max 把 ±180° 两侧的聚簇算出来的（[179, -179] → 358°），必须回退
      // 到按坐标最小经度弧判定；其余情况保持 O(1)，不为自动聚焦做 O(n) 坐标扫描。
      const inlineGeo = src && (
        src.type === 'FeatureCollection' || src.type === 'Feature' ||
        src.type === 'GeometryCollection' || Array.isArray(src.features)
      )
      const precomputed =
        target._descriptor?.bbox ??
        committedLayerBbox(getCommittedMapSpec(), target._mapspecLayerId) ??
        (src && Array.isArray(src.bbox) && src.bbox.length === 4 ? src.bbox : undefined)
      if (isPrecomputedBboxSafe(precomputed)) {
        bbox = precomputed
      } else if (inlineGeo) {
        bbox = await calculateBBoxAsync(src)
      }
      // V3 Performance: use pre-computed descriptor.bbox for MVT-backed large layers.
      // Avoids O(n) coordinate scan over 100k features just to fitBounds.
      if (!bbox) {
        if (target._descriptor?.bbox) {
          bbox = target._descriptor.bbox as [number, number, number, number]
        } else if (committedLayerBbox(getCommittedMapSpec(), target._mapspecLayerId)) {
          bbox = committedLayerBbox(getCommittedMapSpec(), target._mapspecLayerId)
        } else if (src && Array.isArray(src.bbox) && src.bbox.length === 4) {
          bbox = src.bbox as [number, number, number, number]
        } else if (src && (src.type === "FeatureCollection" || src.type === "Feature")) {
          bbox = await calculateBBoxAsync(src)
        } else if (src) {
          bbox = calculateBBox(src)
        }
      }

      // audit #843/#852: `cancelled` 只守卫 fit 本身，绝不提前 return 整个
      // continuation —— 复位定时器必须在每条退出路径上调度，否则 bbox await
      // 窗口内的 layers 身份变化会让重跑在 #739 标记处早退、focusLayerId
      // 永久滞留（常亮高亮环 + 每轮携带过期 focus_layer_id）。
      if (!cancelled && bbox) {
        try {
          navFitBounds(map, bbox, 80)
          // 用户点击聚焦 → 视口作为用户意图提交（user-wins）；Agent 图层挂载后的
          // 自动取景只动相机（服务端 desired view 已由同一批 step 结果携带，
          // 浏览器侧的 set_view 只会与 layer_upsert 做 CAS 竞争 —— 见
          // focus-origin）。
          if (focusCommitsUserView(focusLayerOrigin)) {
            const center = map.getCenter?.()
            const zoom = map.getZoom?.()
            if (center && typeof zoom === 'number') {
              void commitExplicitView({
                center: [center.lng, center.lat],
                zoom,
                bearing: map.getBearing?.(),
                pitch: map.getPitch?.(),
              })
            }
          }
        } catch (err) {
          devOnly.warn("[map-panel] focusLayer fitBounds failed:", err)
        }
      } else if (!cancelled) {
        // U-8（#890）：无 bbox/无几何的图层聚焦此前完全无反馈（按钮可点但
        // 点击无反应，用户会反复点击认定功能坏了）——诚实告知原因。
        try {
          const { useToastStore } = await import('@/components/ui/toast')
          useToastStore.getState().addToast(
            t('map.toast.focusNoExtent', { name: target.name || focusLayerId }),
            'info',
          )
        } catch { /* toast 不可用不影响复位 */ }
      }
      window.setTimeout(() => {
        if (lastFittedFocusRef.current === focusLayerId) {
          focusLayerSetter(null)
        }
      }, 800)
    }

    computeAndFit()

    return () => {
      cancelled = true
      // 不清 lastFittedFocusRef：#739 的去重标记必须跨重跑存活 ——
      // cleanup 每次重跑都清它，会让 layers/t 身份在 800ms 复位窗口内的
      // 变化重复 fitBounds + commitExplicitView 回 POST（自持循环）。
      // 标记的清理归 focusLayerId→null 路径（effect 顶部）与 800ms 复位
      // 定时器；取消的 continuation 仍会调度复位定时器（#843/#852）。
    }
  }, [focusLayerId, focusLayerOrigin, mapReady, layers, focusLayerSetter, t])

  // 3D Terrain Toggle Effect — 走 map-kit/renderer 的 enable3DTerrain helper。
  // ADR-0199：spec 驱动 —— committed spec 声明了 scene.terrain 时用其
  // exaggeration 与 raster-dem 源（会话内 DEM 证据，terrarium 瓦片端点）；
  // 未声明（旧 spec / 无 scene）回退既有默认（AWS terrarium 兜底 =
  // MapLibre fallback 始终可用）。相机档取 scene.camera.pitch/bearing
  //（缺省维持既有 60/20 预设）。
  // review P1-1/P2-1 修复：options 构建抽成稳定回调，toggle effect 与
  // reconcile 重挂点共用同一来源；effect 本体在 liveGeneration 声明之后
  // （依赖 spec 提交代数 —— set_map_scene 提交后立即重放）。
  const buildSceneTerrainOptions = useCallback((): {
    url?: string
    encoding?: 'terrarium' | 'mapbox'
    exaggeration?: number
    sourceId?: string
    maxzoom?: number
  } => {
    const committed = getCommittedMapSpec() as any
    const scene = committed?.scene
    const sceneActive = Boolean(scene && typeof scene === "object" && scene.mode && scene.mode !== "2d")
    const terrainCfg = sceneActive ? scene.terrain : null
    if (!terrainCfg || typeof terrainCfg !== "object") return {}
    const options: {
      url?: string
      encoding?: 'terrarium' | 'mapbox'
      exaggeration?: number
      sourceId?: string
      maxzoom?: number
    } = {
      exaggeration: typeof terrainCfg.exaggeration === "number" ? terrainCfg.exaggeration : 1.0,
    }
    const demSrc = terrainCfg.source ? committed?.sources?.[terrainCfg.source] : null
    if (demSrc?.type === "raster-dem" && typeof demSrc.url === "string" && demSrc.url) {
      options.url = demSrc.url
      options.sourceId = String(terrainCfg.source)
      if (demSrc.encoding === "terrarium" || demSrc.encoding === "mapbox") {
        options.encoding = demSrc.encoding
      }
    }
    return options
    // getCommittedMapSpec 是模块级导入（外部 store 读取器）——调用时现读，
    // 空依赖数组即正确语义（ESLint：外层作用域值不是合法依赖）。
  }, [])

  // ADR-0036: layer rendering is delegated to the MapSpecRuntime, which
  // reconciles a derived MapSpec against the live map via minimal diff/patch.
  // This replaces the previous ~225-line render loop + 6 stale-closure refs
  // (renderTimeoutRef/isUpdatingRef/renderLayersRef) + the styledata re-listen
  // machinery. The runtime owns the style-loaded retry internally.
  const runtimeRef = useRef<MapSpecRuntime | null>(null)
  // P9：runtime error 观察用的 MapLibre 实例访问器 —— useCallback 固定身份，
  // 否则内联箭头每帧换引用、observation 签发函数（及其依赖的 reconcile
  // effect）随之失效重跑。
  const getMapInstance = useCallback(() => mapRef.current?.getMap() ?? null, [])
  // 制图观测→修复回路整体下沉到 useCartographicObservation（#1009 分解）：
  // generation 门 / AbortController / 修复去重环 / 卸载中止都在 hook 内，
  // 这里只取回 reconcile 落定后要调用的签发函数。
  const issueCartographicObservation = useCartographicObservation({
    runtimeRef,
    sessionId,
    ownerToken,
    dispatchAction,
    // P9：runtime error 观察需要真实 MapLibre 实例（监听生命周期归 hook）。
    getMap: getMapInstance,
  })

  // FE-3 (design §7): derive interactiveLayerIds from the runtime's APPLIED
  // spec — the authoritative registry of what the map currently reflects
  // (sublayer ids `${layerId}__${sub}`, plus `process-${stepId}__${sub}`).
  // Fall back to scanning the live style only while the runtime is missing or
  // a patch is in flight (the map may be partially patched during that window,
  // so appliedSpec can't describe it). Recompute happens when a reconcile
  // completes — the styledata listener is gone (findings E3).
  const [interactiveIds, setInteractiveIds] = useState<string[]>([])
  const interactiveIdsRef = useRef<string[]>([])
  const handleRuntimeStyleRecovery = useCallback(() => {
    setRuntimeRecoveryGeneration((generation) => generation + 1)
  }, [])
  // G42（有界目标补全）：补全面请求受控重观察 —— bump recovery generation
  // 触发既有 reconcile 效应（→ 观察采集 POST 同修订新序号）。加性监听，
  // 零新全局状态；事件名单一来源 lib/types/goal-repair。
  useEffect(() => {
    const handler = () => setRuntimeRecoveryGeneration((generation) => generation + 1)
    window.addEventListener(GOAL_REPAIR_REOBSERVE_EVENT, handler)
    return () => window.removeEventListener(GOAL_REPAIR_REOBSERVE_EVENT, handler)
  }, [])
  // 审计 F32：缓存上次计算的 IDs joined 字符串，相同则跳过 setInteractiveIds
  // -> 防止频繁 recompute 时产生 re-render 风暴。
  const lastInteractiveIdsKeyRef = useRef<string>('')

  const syncInteractiveIds = useCallback(() => {
    const rt = runtimeRef.current
    const applied = rt?.getAppliedSpec() ?? null
    const map = mapRef.current?.getMap()
    const styleLayers = ((map?.getStyle()?.layers as Array<{ id: string }>) || [])
    // applied spec 是权威登记表；runtime 缺席或首个补丁在飞时退回 live style 扫描
    const authoritative = rt && applied && !rt.isPatchInFlight() ? applied : null
    // 扁平挂载的业务层（id 不带子层后缀）按 HUD 图层登记表补入：从 store 读
    // 最新层表（props 在同一提交里可能还没落到 ref）。
    const projectLayerIds = useHudStore
      .getState()
      .layers.map((l: { id: unknown }) => String(l.id))
    const ids = computeInteractiveIds(authoritative, styleLayers, projectLayerIds)
    const key = ids.join(',')
    if (key !== lastInteractiveIdsKeyRef.current) {
      lastInteractiveIdsKeyRef.current = key
      interactiveIdsRef.current = ids
      setInteractiveIds(ids)
    }
  }, [])

  // DEBUG(底图消失排查 #2): map error / 全局错误 → window.__mapErrors。
  // #692 生产卫生：dev-only 门（生产零暴露零泄漏）+ 有界 ring（对齐上方
  // appliedRepairIds 的有界惯例；瓦片错误风暴不再无界增长）+ cleanup 卸载
  // window 监听（此前 effect 无 return，监听随组件生命周期泄漏）。
  useEffect(() => {
    if (typeof window === "undefined" || process.env.NODE_ENV !== "development") return;
    const w = window as unknown as { __mapErrors?: unknown[] };
    const RING_LIMIT = 200;
    if (!w.__mapErrors) {
      w.__mapErrors = [];
      const push = (e: unknown) => {
        const err = typeof e === "object" && e !== null && "error" in (e as Record<string, unknown>)
          ? (e as { error?: unknown }).error
          : e;
        const ring = w.__mapErrors!;
        ring.push({ t: Date.now(), msg: String((err as Error)?.message ?? err) });
        if (ring.length > RING_LIMIT) ring.splice(0, ring.length - RING_LIMIT);
      };
      (window as unknown as { __dbgPush?: (e: unknown) => void }).__dbgPush = push;
      window.addEventListener("error", push);
      window.addEventListener("unhandledrejection", push);
      return () => {
        window.removeEventListener("error", push);
        window.removeEventListener("unhandledrejection", push);
        delete (window as unknown as { __dbgPush?: (e: unknown) => void }).__dbgPush;
      };
    }
  }, []);
  useEffect(() => {
    if (process.env.NODE_ENV !== "development") return;
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    const push = (window as unknown as { __dbgPush?: (e: unknown) => void }).__dbgPush
    if (!push) return
    const onErr = (e: { error?: Error }) => push(e)
    map.on("error", onErr as never)
    return () => { map.off("error", onErr as never) }
  }, [mapReady])
  // QA 视觉闭环：dev-only 只读地图探针（经纬度投影 + 样式/HUD 快照）。
  // `__mapErrors` 同款纪律：生产零暴露；只读无 setter，测试仍走真实 UI。
  useEffect(() => {
    if (process.env.NODE_ENV !== "development") return
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    return installQaMapProbe(
      map,
      () => useHudStore.getState().layers,
      () => runtimeRef.current,
    )
  }, [mapReady])

  // Lazily create the runtime once the map instance is available.
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    if (!runtimeRef.current) {
      runtimeRef.current = new MapSpecRuntime(map, {
        onStyleRecovery: handleRuntimeStyleRecovery,
      })
      syncInteractiveIds()
    }
    return () => {
      // G3D02 v1.7：map 重建（WebGL retry / unmount）时释放 3D 资产
      // （THREE renderer/geometry/texture 随 map 实例退役）。
      renderer.disposeSceneAssets(map)
      runtimeRef.current?.dispose()
      runtimeRef.current = null
    }
  }, [mapReady, syncInteractiveIds, handleRuntimeStyleRecovery])

  useEffect(() => {
    runtimeRef.current?.setSessionScope?.(sessionId ?? null)
  }, [sessionId, mapReady])

  // FE-AUDIT-01: Invalidate runtime style cache when basemap style changes so custom layers re-apply
  useEffect(() => {
    runtimeRef.current?.invalidateStyle()
    // appliedSpec is now null → the fallback style scan is authoritative until
    // the re-apply completes (when syncInteractiveIds runs again).
    syncInteractiveIds()
  }, [currentMapStyle, syncInteractiveIds])

  // G3DV2-B M4：canvas 级 WebGL context lost/restored。MapLibre 的 error
  // 事件路径只覆盖 fatal 面（弹模态、用户手动重试重建整图）；canvas 事件
  // 面让 scene3d 在 lost 瞬间停止加载并释放 GPU 侧资源（死 context 上的
  // 在途解析/上传不再继续），restored 时走有限重建（幂等差分重挂，预算/
  // 退避语义复用）。MapLibre 自身死亡的场合仍由上方模态承担。
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    const canvas = (map as unknown as { getCanvas?: () => HTMLCanvasElement }).getCanvas?.()
    if (!canvas || typeof canvas.addEventListener !== 'function') return
    const onLost = (e: Event) => {
      // review R1-P3-7：preventDefault 会让浏览器/MapLibre 的自动恢复路径
      // 变为可达 —— 仅在确有 scene3d 资产挂载时接管（2D 会话保持既有
      // 行为：无 preventDefault → fatal 模态人工重试，零行为差）。
      if (renderer.describeScene3dAssets(map).length === 0) return
      e.preventDefault() // 声明自处理 → 浏览器允许 restored 事件
      renderer.scene3dContextLost(map)
    }
    const onRestored = () => {
      renderer.scene3dContextRestored(map, getCommittedMapSpec())
    }
    canvas.addEventListener('webglcontextlost', onLost)
    canvas.addEventListener('webglcontextrestored', onRestored)
    return () => {
      canvas.removeEventListener('webglcontextlost', onLost)
      canvas.removeEventListener('webglcontextrestored', onRestored)
    }
  }, [mapReady])

  const liveGeneration = useSyncExternalStore(
    subscribeMapSpecLive,
    getMapSpecLiveGeneration,
    getMapSpecLiveGeneration,
  )
  // ref 源解析完成（ref-source-resolver 拉回数据）→ 重跑 reconcile，
  // diff 以 source:update + layer:recompile 补挂载 product 等直写图层。
  const refSourcesGeneration = useSyncExternalStore(
    subscribeRefSources,
    getRefSourcesGeneration,
    getRefSourcesGeneration,
  )

  // GOAL 03：时序播放 live 帧信号（播放/拖动中帧切换驱动 reconcile；
  // 静止时无 live 帧 —— spec cursor 即真相，不触发本信号）。
  const temporalLiveGeneration = useSyncExternalStore(
    subscribeLiveTemporal,
    getLiveTemporalGeneration,
    getLiveTemporalGeneration,
  )

  // ADR-0199 3D Terrain spec 驱动重放：只依赖 is3D / scene.mode / 显式
  // scene.camera（#1385 F01）。liveGeneration 会在图层开关等 pending 写
  // 时跳动，2D 路径的 easeTo({pitch:0,bearing:0}) 会把用户旋转拽回北朝上。
  const sceneCameraKey = useSyncExternalStore(
    subscribeMapSpecLive,
    () => sceneCameraIdentity(getCommittedMapSpec()),
    () => sceneCameraIdentity(getCommittedMapSpec()),
  )
  const previous3D = useRef(is3D)
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    const was3D = previous3D.current
    previous3D.current = is3D

    const committed = getCommittedMapSpec() as any
    const scene = committed?.scene
    const sceneActive = Boolean(scene && typeof scene === "object" && scene.mode && scene.mode !== "2d")

    if (is3D) {
      // G3D01 D6：地形挂载统一走治理入口（air_gapped 无会话 DEM 时显式
      // 禁用并披露证据，绝不静默回退外网兜底 —— review R1 P1-1 后两个
      // 挂载点共用同一守卫）。WP5：spec scene 未声明 terrain 时显式禁用
      // （不偷挂外网兜底 DEM —— 离线/mock 下 DEM 空转会劫持 custom layer
      // 的 mainMatrix，j9 相机进地下根因）。
      applySpecTerrain3D(map, scene, sceneActive, buildSceneTerrainOptions)
      // 相机重放走单一决策面（scene-camera-bridge.ts）：HUD toggle（无
      // spec scene）保持默认 60/20；spec 显式 scene.camera 按 cfg；
      // spec scene 无 camera 声明时不劫持相机（fly_to 的相机意图优先，
      // 此前默认 easeTo 会在 fly_to 收敛后覆盖 bearing/pitch —— j9 根因）。
      const ease = resolveSceneCameraEase(scene)
      if (ease) map.easeTo({ pitch: ease.pitch, bearing: ease.bearing, duration: ease.durationMs })
    } else {
      renderer.disable3DTerrain(map)
      if (was3D) map.easeTo({ pitch: 0, bearing: 0, duration: 1000 })
    }
  }, [is3D, mapReady, sceneCameraKey, buildSceneTerrainOptions])

  // G3D02 v1.7：3D 场景资产同步效应（terrain 同款模式）。scene 域事实
  // （mode/assets）变化或底图切换（custom layer 被 setStyle 抹除后重放）
  // 时驱动 scene3d 管理器幂等差分；2d 模式 = 全部卸载（诚实降级）。
  const sceneAssetsKey = useSyncExternalStore(
    subscribeMapSpecLive,
    () => sceneAssetsIdentity(getCommittedMapSpec()),
    () => sceneAssetsIdentity(getCommittedMapSpec()),
  )
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    renderer.syncSceneAssets(map, getCommittedMapSpec(), sessionId)
  }, [mapReady, sceneAssetsKey, currentMapStyle, sessionId])

  // qa-rep5 Case-23：spec 驱动投影应用（terrain 同款幂等模式）。scene.projection
  // 缺失时回落 mercator 默认——spec 是投影态唯一属主，无第二写方，无条件应用安全。
  const sceneProjectionKey = useSyncExternalStore(
    subscribeMapSpecLive,
    () => sceneProjectionIdentity(getCommittedMapSpec()),
    () => sceneProjectionIdentity(getCommittedMapSpec()),
  )
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    const scene = (getCommittedMapSpec() as {
      scene?: { projection?: { type?: string; center?: [number, number] } }
    } | null)?.scene
    const proj = scene && typeof scene === "object" ? scene.projection : undefined
    try {
      if (proj && typeof proj.type === "string" && proj.type !== "mercator") {
        // vertical-perspective 的视点 = 相机中心（maplibre 无 projection.center
        // 原生参数）——center 声明转 jumpTo 相机驱动，视角与投影同事务生效。
        map.setProjection({ type: proj.type as never } as never)
        if (Array.isArray(proj.center) && proj.center.length === 2) {
          map.jumpTo({ center: proj.center as [number, number] })
        }
      } else {
        map.setProjection(undefined as never)
      }
    } catch {
      // 旧底图样式已声明 projection 或样式未就绪时 setProjection 可抛——
      // 幂等重放（key 不变则 effect 不重复跑）保证下帧重试路径在场。
    }
  }, [mapReady, sceneProjectionKey, currentMapStyle])

  // G3D05（ADR-0275）：Agent 场景写入 → is3D 单向桥。此前 set_map_scene
  // 只写 spec，is3D 闸门留在 false，Agent 的 3D 场景从不激活（语义动作
  // 人机分叉）。单向：scene.mode∈{3d,2.5d} 时拉起 is3D；scene 缺席/2d
  // **不强制关闭** —— 用户本地 3D 开关（无会话/遗留路径）不被服务端
  // 状态回拽，用户控制优先。
  useEffect(() => {
    const sceneMode = (getCommittedMapSpec() as any)?.scene?.mode
    if ((sceneMode === "3d" || sceneMode === "2.5d") && !useHudStore.getState().is3D) {
      useHudStore.getState().setIs3D(true)
    }
  }, [sceneCameraKey, sceneAssetsKey])

  // Reconcile the committed MapSpec plus a pending overlay. HUD is a cache
  // and source payload host, not the Desired author (ADR-0054 / #643).
  useEffect(() => {
    if (!runtimeRef.current) return
    const spec0 = composeLiveMapSpec(
      getCommittedMapSpec(),
      { layers, processLayers, activeFilters, activeCategoryFilters, selectionFilters, is3D },
      getPendingPresentation(),
      getPendingRemoved(),
    )
    // GOAL 03 M4：时序帧过滤注入（live 帧 > spec cursor；绑定层 layer.filter
    // 与 runtime V4 setFilter 快路径 —— 帧切换零结构 churn、零数据重拉）。
    const temporalCfg = (getCommittedMapSpec() as { temporal?: MapSpecTemporalConfig } | null)?.temporal;
    // P2 修正：捕获**本次合成实际消费**的 live 请求（帧+seq）—— reconcile
    // 期间到达的更新请求由其自己的 effect 回执，displayed 不领先画布。
    const temporalAppliedReq = temporalCfg?.enabled ? getLiveTemporalRequest() : null;
    const specWithTemporal = temporalCfg?.enabled
      ? applyTemporalToSpec(spec0, temporalCfg, getLiveTemporalFrame())
      : spec0;
    // HUD 已挂靠的 ref 由 live-spec 的 ref_id 合并解析；解析器只兜底
    // 无 HUD 挂靠的（避免对同一份 ref 双下载）。
    const hudOwnedRefs = new Set(
      layers.filter((l) => typeof l._refId === 'string' && hasUsableHudRefPayload(l)).map((l) => l._refId as string),
    )
    const spec = injectResolvedRefSources(
      specWithTemporal,
      sessionId
        ? { sessionId, ownerToken: ownerToken ?? sessionTokenRef?.current ?? null }
        : null,
      hudOwnedRefs,
    )
    // FE-3: recompute interactive ids once this patch has actually applied
    // (reconcileAsync resolves when its last op ran → appliedSpec advanced).
    const refBudget = getRefSourceBudget();
    const noticeKey = refBudget.omitted ? `${sessionId}:${refBudget.omitted}` : null;
    if (noticeKey && refBudgetNotice.current !== noticeKey) {
      void import('@/components/ui/toast').then(({ useToastStore }) => {
        if (refBudgetNotice.current !== noticeKey) return;
        useToastStore.getState().addToast(tMap('refSourceBudget', refBudget), 'warning', 8000);
      });
    }
    refBudgetNotice.current = noticeKey;
    // 代次守卫：mapKey 重建（WebGL 重试）会 dispose 旧 runtime 并新建，
    // 在途的旧 reconcile 落定时不得把旧 spec/is3D 应用到新地图实例 ——
    // 若晚于新 reconcile，地形与 3D 资产会停留在陈旧状态。effect 重跑
    // （含 mapReady 重建链）即作废在途 continuation 的收尾。
    let alive = true
    void runtimeRef.current.reconcileAsync(spec)
      .then(() => {
        if (!alive) return
        syncInteractiveIds()
        // GOAL 03 M4：displayed_at 门控 —— reconcile 落定（applied spec
        // 已前进）后才回执**本次应用**的 live 帧；stale/乱序由控制器拒绝。
        if (temporalAppliedReq) markLiveApplied(temporalAppliedReq.seq, temporalAppliedReq.frame);
        const map = mapRef.current?.getMap()
        // #461 (sibling of #401): the imperative `custom-*` overlays
        // (add_layer / heatmap / thematic-map commands) are buried by every
        // layer-changing reconcile — syncLayerZOrder stacks all spec sublayers
        // on top and nothing re-raises the custom band. Restore it FIRST so
        // the ephemeral UX stacks below stay topmost.
        if (map) {
          // v2(#1078 FE1)：basemap setStyle 会抹掉全部命令式 custom-* 覆盖层
          // （旧实现只 z-raise 不重挂 —— 切换即永久丢失）。挂载注册表按
          // 插入序重放后，再由 raise 恢复 custom 带置顶序。reconcile 仅在
          // 新 style 加载完成后 resolve（#605 同款时序约束），此处安全。
          const remounted = remountCustomOverlays(map, {
            onLayerAdded: renderer.noteStyleLayerAdded,
          });
          if (remounted > 0) {
            devOnly.warn('[map] remounted custom overlays after style reload:', remounted);
          }
          // QA Case 2：仅标注覆盖层先于临时 UX 栈置顶 —— 挂载行几何不得
          // 盖住注记（半透明专题面 + 不透明原始点层会把文字压灰）。
          renderer.raiseLabelOverlayLayers(map);
          renderer.raiseCustomOverlayLayers(map);
          // 底图压饱和薄纱：专题层重挂后校验它仍在「底图带之上、第一个非底层之下」。
          applyBasemapMute(map, useHudStore.getState().baseLayerMute);
        }
        // FIX-3-9 (#401): the imperative annotation stack (markers /
        // measurements / labels) suffers the same burying — syncLayerZOrder
        // stacks every spec sublayer above it on any layer-changing patch.
        // Re-raise the annotation stack (no-op when the
        // stack isn't mounted, so reconcile-only patches stay cheap).
        if (map && typeof map.getLayer === 'function') {
          try {
            raiseAnnotationLayers(map);
          } catch {
            // Guard against style lifecycle/destruction race
          }
        }
        // #605: a basemap switch (setStyle) sweeps the raster-dem source +
        // setTerrain along with every other imperative layer, but the 3D
        // effect (deps [is3D, mapReady]) never re-runs — mapReady stays true
        // after onLoad. Re-mount terrain at this same style-settled point
        // where the sibling stacks are restored: the reconcile only resolves
        // once the new style is loaded (setTerrain throws mid-load via
        // Style._checkLoaded, so this cannot run earlier). Idempotent — plain
        // reconciles re-assert the same source/terrain.
        // ADR-0199（review P1-1）：与 toggle effect 共用 buildSceneTerrainOptions
        // —— 此前这里硬编码 { exaggeration: 1.5 }，每次 reconcile 都会把
        // spec 声明的诚实 exaggeration/DEM 源悄悄改回默认（伪垂直比例）。
        // G3D01（review R1 P1-1）：走治理入口 applyTerrain3D —— 此前底图
        // 切换后这里无条件 enable，air_gapped 部署会静默重新挂上外网兜底。
        if (map) {
          if (is3D) {
            const spec = getCommittedMapSpec() as any
            const sceneNow = spec?.scene
            const sceneActiveNow = Boolean(sceneNow && typeof sceneNow === "object" && sceneNow.mode && sceneNow.mode !== "2d")
            applySpecTerrain3D(map, sceneNow, sceneActiveNow, buildSceneTerrainOptions)
          } else {
            renderer.disable3DTerrain(map)
          }
        }
        // G3D02 v1.7：reconcile 落定后重放 3D 资产同步（basemap setStyle
        // 抹除 custom layer 后的恢复点 —— 与 terrain 重挂同时机；幂等）。
        if (map) {
          renderer.syncSceneAssets(map, spec, sessionId)
        }
        issueCartographicObservation({ map, spec, layers })
      })
      // #1008：reconcile 失败的裸 console.error 泄漏内部细节 → devOnly。
      .catch((e) => devOnly.error("[map] reconcile failed", e))
    return () => { alive = false }
  }, [layers, processLayers, activeFilters, activeCategoryFilters, selectionFilters, is3D, liveGeneration, refSourcesGeneration, temporalLiveGeneration, mapReady, currentMapStyle, runtimeRecoveryGeneration, syncInteractiveIds, sessionId, ownerToken, sessionTokenRef, issueCartographicObservation, buildSceneTerrainOptions, tMap])

  // Runtime V4（§14）：过滤命中证据 —— settle 后对「有过滤的内联层」做有界
  // 单遍计数（≤20k 要素；MVT/超限层如实 unknown），latest-wins 记录进
  // filter-evidence store（Layers 徽标消费）。删除已无过滤层的旧证据
  // （review：不清 delta 会让「过滤后 0 要素」徽标在过滤取消后残留）。
  // debounce 400ms：选择/图例过滤连续翻转时只结算最终态；结算回调核对
  // 会话 id（迟到的旧会话结算不得写入新会话的证据面）。
  const filterEvidenceSessionRef = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    const settledSession = sessionId ?? null
    filterEvidenceSessionRef.current = settledSession
    const t = setTimeout(() => {
      if (filterEvidenceSessionRef.current !== settledSession) return // 会话已切换
      const spec = composeLiveMapSpec(
        getCommittedMapSpec(),
        { layers, processLayers, activeFilters, activeCategoryFilters, selectionFilters, is3D },
        getPendingPresentation(),
        getPendingRemoved(),
      )
      if (!spec || !Array.isArray(spec.layers)) return
      const filtersByFamily = new globalThis.Map<string, unknown[][]>()
      for (const sl of spec.layers) {
        const family = String(sl.id ?? '').split('__')[0]
        if (!family) continue
        const filter = (sl as any).filter
        if (Array.isArray(filter) && filter.length > 0) {
          const list = filtersByFamily.get(family) ?? []
          list.push(filter)
          filtersByFamily.set(family, list)
        }
      }
      const entries: Array<{ layerId: string; evidence: LayerFilterEvidence }> = []
      for (const layer of layers) {
        const sublayerFilters = filtersByFamily.get(layer.id)
        if (!sublayerFilters) continue
        const src: any = layer.source
        const features = src && typeof src === 'object' && Array.isArray(src.features)
          ? src.features
          : undefined
        entries.push({
          layerId: layer.id,
          evidence: deriveFilterEvidence({ layerId: layer.id, sublayerFilters, features }),
        })
      }
      recordFilterEvidence(entries, { pruneTo: new Set(layers.map((l) => l.id).filter((id) => filtersByFamily.has(id))) })
    }, 400)
    return () => clearTimeout(t)
  }, [layers, processLayers, activeFilters, activeCategoryFilters, selectionFilters, is3D, liveGeneration, sessionId])


  const setViewport = useHudStore((s: HudState) => s.setViewport)
  const aiStatus = useHudStore((s: HudState) => s.aiStatus)
  // FE-10：handleMove 在每次地图移动时触发（~60fps）。直接 setViewport 会每帧
  // 写 store，导致订阅 viewport 的 SpatialCrosshair 每帧重渲染。
  // 用 100ms debounce 合并连续写入，平移期间不刷 store，停止后写一次最终值。
  const viewportWriteTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // FE-AUDIT-02: Add unmount cleanup for viewportWriteTimerRef
  useEffect(() => {
    return () => {
      if (viewportWriteTimerRef.current) {
        clearTimeout(viewportWriteTimerRef.current)
        viewportWriteTimerRef.current = null
      }
    }
  }, [])

  const setSelectedFeature = useHudStore((s: HudState) => s.setSelectedFeature)
  const selectedFeature = useHudStore((s: HudState) => s.selectedFeature)

  // 底图自愈看门狗：点击选中要素后检查一次样式健康度。若样式里已无任何
  // 瓦片源（vector/raster 全消失 = 「弹窗还在、画布全空」症状），直接
  // setStyle 重建 + invalidateStyle 让 MapSpecRuntime 重挂业务图层——
  // 与手动切换底图的恢复路径等价，只是自动化。
  useEffect(() => {
    if (!mapReady || !selectedFeature) return
    const timer = setTimeout(() => {
      const map = mapRef.current?.getMap()
      if (!map) return
      try {
        const style = (map as unknown as { getStyle?: () => { sources?: Record<string, unknown>; layers?: unknown[] } }).getStyle?.()
        const sources = Object.values(style?.sources ?? {}) as Array<{ type?: string }>
        const layers = style?.layers ?? []
        const hasTileSource = sources.some((s) => s?.type === "vector" || s?.type === "raster")
        // 只有「配置的底图本身声明了瓦片源」才把瓦片源缺失视为丢失。
        // 离线兜底 / 纯 GeoJSON 底图（object style 且无 vector/raster source）
        // 本就没有瓦片源，不得每次选中要素都全量 setStyle 重建（撕裂业务层）。
        const configuredSources = typeof currentMapStyle === 'string'
          ? null
          : Object.values((currentMapStyle as unknown as { sources?: Record<string, { type?: string }> }).sources ?? {})
        const configuredHasTileSource = configuredSources === null
          || configuredSources.some((s) => s?.type === "vector" || s?.type === "raster")
        if (layers.length > 0 && !hasTileSource && configuredHasTileSource) {
          devOnly.warn("[map] 底图瓦片源丢失，自动重建样式")
          map.setStyle(currentMapStyle)
          runtimeRef.current?.invalidateStyle()
          setRuntimeRecoveryGeneration((g) => g + 1)
        }
      } catch { /* 观测/自愈代码不得反向破坏交互 */ }
    }, 2500)
    return () => clearTimeout(timer)
  }, [selectedFeature, mapReady, currentMapStyle])
  const layersRef = useRef(layers)
  const layersMapRef = useRef<Record<string, Layer>>({})
  const layerIdsSetRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    layersRef.current = layers
    const mapRecord: Record<string, Layer> = {}
    for (const l of layers) mapRecord[l.id] = l
    layersMapRef.current = mapRecord
    layerIdsSetRef.current = new Set(layers.map((l) => l.id))
  }, [layers])

  // 选中入库 + MVT 权威回填（含竞态守卫）下沉到 useFeatureSelection
  // （#1009 分解）；上面的 layers 注册表 ref 仍由本组件维护并传入。
  const { commitSelection } = useFeatureSelection({
    layerIdsSetRef,
    layersMapRef,
    setSelectedFeature,
  })

  // 悬浮窗状态：屏幕坐标 + 命中要素列表（≤5）。纯组件本地状态。
  const [poiPanel, setPoiPanel] = useState<{
    x: number
    y: number
    lngLat: [number, number]
    features: any[]
  } | null>(null)

  // G3D02 v1.7（M5）：3D 拾取检视卡（asset/tile/node 元数据 + 命中坐标）。
  // ref 镜像：清卡路径（点空白/要素命中/地图移动）需读当前卡以补发配对的
  // feature_deselected —— setState 函数式更新器里发事件会违反纯度约定。
  const [scene3dPick, setScene3dPickState] = useState<(Scene3dPickHit & { x: number; y: number }) | null>(null)
  const scene3dPickRef = useRef<(Scene3dPickHit & { x: number; y: number }) | null>(null)
  const setScene3dPick = useCallback((p: (Scene3dPickHit & { x: number; y: number }) | null) => {
    scene3dPickRef.current = p
    setScene3dPickState(p)
  }, [])
  const clearScene3dPick = useCallback(() => {
    const prev = scene3dPickRef.current
    scene3dPickRef.current = null
    setScene3dPickState(null)
    // 评审 C11：纯 3D 选择发过 feature_selected，关闭必须配对 deselect
    //（关闭按钮此前已单独发；点空白/要素命中原先漏发）。
    if (prev) emitFeatureDeselected({ layerId: `scene3d:${prev.assetId}` })
    // emitFeatureDeselected 是模块级导入（稳定标识），不进依赖数组。
  }, [])

  // 交互测量工具状态（HUD 联动）。V7：模式真相迁 toolSlice（与框选/绘制
  // 互斥，会话切换自动复位）；在途测量点是瞬时草稿，保留本地 state。
  const activeMapTool = useHudStore((s) => s.activeMapTool)
  const measureMode: MeasureMode = activeMapTool === 'measure_distance'
    ? 'distance'
    : activeMapTool === 'measure_area'
      ? 'area'
      : 'none'
  const [measurePoints, setMeasurePoints] = useState<[number, number][]>([])
  // 工具切换/退出时清掉在途测量点（跨工具残留的点会让下一次测量凭空多一段）。
  useEffect(() => {
    if (measureMode === 'none') setMeasurePoints((prev) => (prev.length ? [] : prev))
  }, [measureMode])

  const handleCompleteMeasurement = useCallback(() => {
    if (measurePoints.length < 2) return
    const store = useHudStore.getState()
    if (measureMode === 'distance') {
      let totalKm = 0
      for (let i = 0; i < measurePoints.length - 1; i++) {
        totalKm += haversineDistance(measurePoints[i], measurePoints[i + 1])
      }
      const formatted = formatDistance(totalKm)
      store.addAnnotation({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: measurePoints.slice() },
        properties: { label: t('map.toolbar.measureLineLabel', { value: formatted }), kind: 'measure_line' },
      })
      const end = measurePoints[measurePoints.length - 1]
      store.addAnnotation({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: end.slice() },
        properties: { label: formatted, color: 'transparent', kind: 'measure_label' },
      })
      emitMeasurementCreated({
        measureKind: 'distance',
        value: totalKm,
        unit: 'km',
        segmentCount: measurePoints.length - 1,
      })
    } else if (measureMode === 'area' && measurePoints.length >= 3) {
      const ring = measurePoints.slice()
      if (ring[0][0] !== ring[ring.length - 1][0] || ring[0][1] !== ring[ring.length - 1][1]) {
        ring.push([ring[0][0], ring[0][1]])
      }
      const areaKm2 = polygonAreaKm2(ring)
      const formatted = formatArea(areaKm2)
      store.addAnnotation({
        type: 'Feature',
        geometry: { type: 'Polygon', coordinates: [ring] },
        properties: { label: t('map.toolbar.measureAreaLabel', { value: formatted }), kind: 'measure_polygon' },
      })
      const cx = ring.slice(0, -1).reduce((s, p) => s + p[0], 0) / (ring.length - 1)
      const cy = ring.slice(0, -1).reduce((s, p) => s + p[1], 0) / (ring.length - 1)
      store.addAnnotation({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [cx, cy] },
        properties: { label: formatted, color: 'transparent', kind: 'measure_label' },
      })
      emitMeasurementCreated({
        measureKind: 'area',
        value: areaKm2,
        unit: 'km2',
        segmentCount: ring.length - 1,
      })
    }
    setMeasurePoints([])
    useHudStore.getState().setActiveMapTool(null)
  }, [measureMode, measurePoints, t])

  const handleZoomToFeature = useCallback((target: [number, number] | [number, number, number, number]) => {
    const map = mapRef.current?.getMap()
    if (!map) return
    if (Array.isArray(target) && target.length === 4) {
      navFitBounds(map, target as [number, number, number, number], 40)
    } else if (Array.isArray(target) && target.length === 2) {
      if (typeof map.flyTo === 'function') {
        map.flyTo({ center: target as [number, number], zoom: Math.max(typeof map.getZoom === 'function' ? map.getZoom() : 14, 15), duration: 1000 })
      } else if (typeof map.easeTo === 'function') {
        map.easeTo({ center: target as [number, number], zoom: 15, duration: 1000 })
      }
    }
  }, [])

  const handleMapClick = useCallback((evt: any) => {
    const map = mapRef.current?.getMap()
    if (!map) return

    // G20：像元检视订阅（只广播坐标，不改变下面的选择/测距/草图语义）。
    if (Number.isFinite(evt?.lngLat?.lng) && Number.isFinite(evt?.lngLat?.lat)) {
      publishMapClick([evt.lngLat.lng, evt.lngLat.lat])
    }

    // V7：草图工具激活时点选语义归 SketchEditor（它通过 map.on('click')
    // 自行接管），这里不得再触发 POI/要素选择。
    const sketchTool = useHudStore.getState().activeMapTool
    if (sketchTool === 'draw_point' || sketchTool === 'draw_line' || sketchTool === 'draw_polygon'
      || sketchTool === 'delete_feature' || sketchTool === 'edit_vertices'
      || sketchTool === 'edit_labels' || sketchTool === 'georef_pick_map'
      || sketchTool === 'draw_atlas_polygon') {
      // G16：标注编辑模式点选语义归 LabelEditor；G48：控制点拾取仅广播坐标。
      return
    }

    // 测距/测面模式优先：捕获坐标并追加到测量路径，不触发要素选择
    if (measureMode !== 'none') {
      const pt: [number, number] = [evt.lngLat.lng, evt.lngLat.lat]
      setMeasurePoints((prev) => [...prev, pt])
      return
    }

    // 只查询我们自己添加的 __ 子图层；底图瓦片层不应吃 click。
    // G21：flow 产品层是后端直写的平铺 id（无 __ 子层展开），按
    // metadata.flow_family_id 显式并入点击查询面——节点/边焦点需要真实命中。
    // 只并入当前 live style 中确实存在的 id（补丁在飞时不查幽灵层）。
    const ids = interactiveIdsRef.current
    const flowIds = flowFamilyLayerIds(getCommittedMapSpec()).filter((id) => {
      try {
        return typeof map.getLayer === 'function' && !!map.getLayer(id)
      } catch {
        return false
      }
    })
    const queryIds = flowIds.length > 0
      ? [...ids, ...flowIds.filter((id) => !ids.includes(id))]
      : ids
    if (queryIds.length === 0) {
      // G3D02：无交互式二维层时仍尝试 3D 拾取（资产可以是唯一图层）。
      const canvas = map.getCanvas?.()
      const hit3d = renderer.pickScene3d(
        map,
        evt.point.x,
        evt.point.y,
        canvas?.clientWidth ?? 800,
        canvas?.clientHeight ?? 600,
      )
      noteScene3dPickDebug(evt.point, canvas, hit3d, renderer.describeScene3dAssets(map), {
        center: map.getCenter?.(), zoom: map.getZoom?.(), pitch: map.getPitch?.(), bearing: map.getBearing?.(),
      })
      if (hit3d) {
        // 评审 C10：与下方「二维未命中 → 3D」分支同载荷 —— extras（tile/node
        // 自定义元数据）展开进 properties，两条路径的 IR 属性集一致。
        const extrasProps = hit3d.extras && typeof hit3d.extras === 'object'
          ? hit3d.extras as Record<string, unknown>
          : {}
        setScene3dPick({ ...hit3d, x: evt.point.x, y: evt.point.y })
        emitFeatureSelected({
          layerId: `scene3d:${hit3d.assetId}`,
          featureId: hit3d.tileId ?? hit3d.nodeName ?? undefined,
          properties: {
            scene3d_asset: hit3d.assetId,
            source_id: hit3d.sourceId,
            ...(hit3d.tileId ? { tile_id: hit3d.tileId } : {}),
            ...(hit3d.nodeName ? { node_name: hit3d.nodeName } : {}),
            distance_m: Math.round(hit3d.distanceM),
            lng: Number(hit3d.lngLat.lng.toFixed(6)),
            lat: Number(hit3d.lngLat.lat.toFixed(6)),
            altitude_m: Math.round(hit3d.lngLat.altitudeM),
            ...extrasProps,
          },
          datasetRef: hit3d.sourceId,
        })
        return
      }
      if (useHudStore.getState().selectedFeature) emitFeatureDeselected()
      clearScene3dPick()
      setSelectedFeature(null)
      setPoiPanel(null)
      return
    }
    let features: any[] = []
    try {
      features = map.queryRenderedFeatures(evt.point, { layers: queryIds })
    } catch {
      // 会话切换/图层重挂瞬间个别 layer id 可能已失效——查询失败静默收敛，
      // 绝不让异常进入 MapLibre 的事件分发链。
      features = []
    }
    if (!features || features.length === 0) {
      // G3D02 v1.7（M5）：二维未命中 → 3D raycast 拾取（模型/tile 元数据
      // 经 Interaction IR feature_selected 上行 —— 词表复用，语义同要素选中）。
      const canvas = map.getCanvas?.()
      const hit3d = renderer.pickScene3d(
        map,
        evt.point.x,
        evt.point.y,
        canvas?.clientWidth ?? 800,
        canvas?.clientHeight ?? 600,
      )
      noteScene3dPickDebug(evt.point, canvas, hit3d)
      if (hit3d) {
        const extrasProps = hit3d.extras && typeof hit3d.extras === 'object'
          ? hit3d.extras as Record<string, unknown>
          : {}
        setScene3dPick({ ...hit3d, x: evt.point.x, y: evt.point.y })
        emitFeatureSelected({
          layerId: `scene3d:${hit3d.assetId}`,
          featureId: hit3d.tileId ?? hit3d.nodeName ?? undefined,
          properties: {
            scene3d_asset: hit3d.assetId,
            source_id: hit3d.sourceId,
            ...(hit3d.tileId ? { tile_id: hit3d.tileId } : {}),
            ...(hit3d.nodeName ? { node_name: hit3d.nodeName } : {}),
            distance_m: Math.round(hit3d.distanceM),
            lng: Number(hit3d.lngLat.lng.toFixed(6)),
            lat: Number(hit3d.lngLat.lat.toFixed(6)),
            altitude_m: Math.round(hit3d.lngLat.altitudeM),
            ...extrasProps,
          },
          datasetRef: hit3d.sourceId,
        })
        return
      }
      if (useHudStore.getState().selectedFeature) emitFeatureDeselected()
      clearScene3dPick()
      setSelectedFeature(null)
      setPoiPanel(null)
      return
    }
    clearScene3dPick()
    const point: [number, number] = [evt.lngLat.lng, evt.lngLat.lat]
    // v2 重设计：单/多要素统一进纯 DOM 悬浮窗（候选列表内置），只写快照，
    // 不触发高亮图层、不触发自动聚焦。Runtime V4：shift 点选在同层追加
    // （多选），普通点击替换。
    const additive = !!(evt as any).originalEvent?.shiftKey
    if (features.some((feature) => feature.properties?.product_ref)) {
      features = [...features].sort((a, b) => {
        const pa = a.properties ?? {}
        const pb = b.properties ?? {}
        if (Boolean(pa.product_ref) !== Boolean(pb.product_ref)) return pa.product_ref ? -1 : 1
        // G21：节点焦点优先于穿越同一点的流边——「点选节点看流入/流出」
        // 不能被更重的边抢走（节点圆与边线在同一点命中）。
        const aNode = pa.flow_focus === 'node' ? 0 : 1
        const bNode = pb.flow_focus === 'node' ? 0 : 1
        if (aNode !== bNode) return aNode - bNode
        const byWeight = Number(pb.weight ?? 0) - Number(pa.weight ?? 0)
        return byWeight || String(a.id ?? pa.id ?? '').localeCompare(String(b.id ?? pb.id ?? ''))
      })
    } else {
      // QA Case 4：点击落在缓冲区/分析面与原始 POI 点的重叠区时，面（顶层）
      // 会抢走主选中 —— 学校名称与所属区县被拦截。点状几何是更具体的指向
      // 目标：点 > 线 > 面，同优先级保持 MapLibre 原返回序。
      features = rankClickFeatures(features)
    }
    commitSelection(features[0], point, { additive })
    const comparison = useHudStore.getState().comparison
    if (comparison?.active && comparison.panes?.left && !comparisonLeftExternal) {
      recordPaneSelectionAttribution(features[0], {
        side: 'left',
        binding: comparison.panes.left,
        sources: getCommittedMapSpec()?.sources as never,
      })
    }
    const flowHit = features[0]
    const flowProps = flowHit.properties ?? {}
    const flowLayerId = String(flowHit.layer?.id ?? '')
    // G21：节点要素没有 GeoJSON `id`（MapLibre 会给索引号），必须取
    // properties.node_id / properties.id 作为稳定对象身份——索引号会让
    // /flow-product/query 永远找不到对象。
    const flowFeatureId = String(
      (flowProps.flow_focus === 'node' ? flowProps.node_id : undefined)
      ?? flowProps.id
      ?? flowHit.id
      ?? '',
    )
    if (flowProps.product_ref && flowProps.flow_focus === 'node') {
      publishSelection('select', flowNodeSelectionPayload({
        id: flowFeatureId,
        product_ref: String(flowProps.product_ref),
        name: flowProps.name,
        inbound: flowProps.inbound,
        outbound: flowProps.outbound,
        net: flowProps.net,
      }, flowLayerId))
    } else if (flowProps.product_ref && flowProps.flow_focus === 'edge') {
      publishSelection('select', {
        source: 'map', layer_id: flowLayerId, feature_id: flowFeatureId,
        selected_ids: [flowFeatureId], selected_categories: [], id_field: '$id',
        artifact_ref: String(flowProps.product_ref),
        properties: { flow_focus: 'edge', weight: flowProps.weight ?? null },
      })
    }
    setPoiPanel({
      x: evt.point.x,
      y: evt.point.y,
      lngLat: point,
      features: features.slice(0, 5),
    })
  }, [measureMode, setSelectedFeature, commitSelection, clearScene3dPick, setScene3dPick, comparisonLeftExternal])

  // FRONT-04: 悬浮提示（rAF 节流 hover 查询 + mouseout/卸载清理）下沉至
  // <HoverTooltipOverlay /> 孤立渲染，防止 60fps 指针移动引发 MapPanel 全量重渲染。

  // FIX-3-4: clear the selection (store + highlight + popup) when the layer it
  // belongs to is removed from the HUD layers — otherwise a stale highlight and
  // popup point at a sublayer the map no longer has. `process-*` overlay
  // selections are skipped: they never live in the project `layers` list (no
  // removable panel entry), so "not in layers" is their steady state, not a
  // removal.
  useEffect(() => {
    if (!selectedFeature) return
    const layerId = selectedFeature.layerId
    if (layerId.startsWith('process-')) return
    const stillPresent =
      layers.some((l) => l.id === layerId) ||
      layers.some((l) => layerId.startsWith(l.id + '__'))
    if (stillPresent) return
    setPoiPanel(null)
    setSelectedFeature(null)
    // Workspace V2（Goal D）：选中层消失 → 清共享选择（既有清理缝的
    // 连带行为；transient 状态不进 MapSpec）。
    publishSelection('clear_selection', { source: 'map', layer_id: layerId })
  }, [layers, selectedFeature, setSelectedFeature])

  // FE-3: user gesture arbitration — report to camera-arbitration ONLY when the
  // event carries an originalEvent (programmatic camera moves have none).
  // FIX-3-1: ENDS are gated on originalEvent too. An unguarded end let a
  // programmatic zoomend/pitchend (flyTo completion, map.stop) decrement the
  // counter mid-gesture, so arbitration released early and the next AI camera
  // command fought the user. Ends must only decrement gestures that started.
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    const gestureStart = (evt: { originalEvent?: unknown }) => {
      if (evt?.originalEvent) notifyUserGestureStart()
    }
    const gestureEnd = (evt: { originalEvent?: unknown }) => {
      if (evt?.originalEvent) notifyUserGestureEnd()
    }
    map.on('dragstart', gestureStart)
    map.on('zoomstart', gestureStart)
    map.on('rotatestart', gestureStart)
    map.on('pitchstart', gestureStart)
    map.on('dragend', gestureEnd)
    map.on('zoomend', gestureEnd)
    map.on('rotateend', gestureEnd)
    map.on('pitchend', gestureEnd)
    return () => {
      map.off('dragstart', gestureStart)
      map.off('zoomstart', gestureStart)
      map.off('rotatestart', gestureStart)
      map.off('pitchstart', gestureStart)
      map.off('dragend', gestureEnd)
      map.off('zoomend', gestureEnd)
      map.off('rotateend', gestureEnd)
      map.off('pitchend', gestureEnd)
    }
  }, [mapReady])

  // Runtime V4（§11）：框选模式接管画布拖拽（dragPan/boxZoom 让位），
  // 松手时 queryRenderedFeatures → 有界选择发布。矩形未达最小尺寸视为
  // 普通点击（清空选择）。review 修复：
  // - 清理路径恢复 dragPan/boxZoom（卸载/依赖翻转时不再永久锁死平移）；
  // - 命中限定多数图层族（跨层混合 id 不进同一选择）且剔除 label 子层
  //   （fill+outline+label 同要素多重命中只计一次）；
  // - epoch 守卫：mousedown 捕获会话世代，mouseup 核对（中途切会话的
  //   迟到发布丢弃）；
  // - bbox 用两角 min/max 归一（bearing≠0 时角点顺序可倒置）。
  const [brushFeedback, setBrushFeedback] = useState<string | null>(null)
  useEffect(() => {
    const map = mapRef.current?.getMap()
    if (!map || !mapReady) return
    if (!brushSelectActive) {
      // 恢复默认交互（幂等：MapLibre 对已启用项重复 enable 无害）。
      if (typeof map.dragPan?.enable === 'function') map.dragPan.enable()
      if (typeof map.boxZoom?.enable === 'function') map.boxZoom.enable()
      return
    }
    if (typeof map.dragPan?.disable === 'function') map.dragPan.disable()
    if (typeof map.boxZoom?.disable === 'function') map.boxZoom.disable()
    const canvas = map.getCanvas()
    const handlersDisabled = true
    let epochAtDown = 0
    const rectOf = (e: MouseEvent) => {
      const bounds = canvas.getBoundingClientRect()
      return { x: e.clientX - bounds.left, y: e.clientY - bounds.top }
    }
    const paintRect = (rect: { x: number; y: number; w: number; h: number } | null) => {
      const el = brushRectRef.current
      if (!el) return
      if (!rect || rect.w <= 0 || rect.h <= 0) {
        el.style.display = 'none'
        return
      }
      el.style.display = 'block'
      el.style.transform = `translate(${rect.x}px, ${rect.y}px)`
      el.style.width = `${rect.w}px`
      el.style.height = `${rect.h}px`
    }
    const onDown = (e: MouseEvent) => {
      if (e.button !== 0) return
      brushStartRef.current = rectOf(e)
      epochAtDown = getSelectionEpoch()
    }
    const onMove = (e: MouseEvent) => {
      if (!brushStartRef.current) return
      const p = rectOf(e)
      paintRect(normalizeScreenRect(brushStartRef.current, p))
    }
    const onUp = (e: MouseEvent) => {
      const start = brushStartRef.current
      brushStartRef.current = null
      paintRect(null)
      if (!start) return
      if (epochAtDown !== getSelectionEpoch()) return // 会话已切换
      const rect = normalizeScreenRect(start, rectOf(e))
      if (!isBrushRectViable(rect)) {
        publishSelection('clear_selection', { source: 'map', layer_id: '' })
        return
      }
      // label 子层（`${family}__${sub}-label`）不参与框选命中。
      const queryLayers = interactiveIdsRef.current.filter((id) => !id.endsWith('-label'))
      let hits: any[] = []
      try {
        hits = queryLayers.length
          ? map.queryRenderedFeatures(
              [[rect.x, rect.y], [rect.x + rect.w, rect.y + rect.h]] as any,
              { layers: queryLayers },
            )
          : []
      } catch {
        hits = [] // 会话切换/重挂瞬间 layer id 失效 —— 静默收敛
      }
      if (!hits.length) {
        setBrushFeedback(t('map.brush.noFeatures'))
        return
      }
      // 目标图层族取命中多数（跨层重叠时比「最顶层」更可预期）；命中集
      // 限定在该族（跨族 id 不混入同一选择 —— id 空间不同）。
      const familyCounts = new globalThis.Map<string, number>()
      for (const hit of hits) {
        const fam = String(hit?.layer?.id ?? '').split('__')[0]
        if (fam) familyCounts.set(fam, (familyCounts.get(fam) ?? 0) + 1)
      }
      let family = ''
      let best = -1
      for (const [fam, count] of familyCounts) {
        if (count > best) { family = fam; best = count }
      }
      const familyHits = family
        ? hits.filter((hit) => String(hit?.layer?.id ?? '').split('__')[0] === family)
        : hits
      const projection = projectBrushHits(familyHits)
      const sw = map.unproject([rect.x, rect.y + rect.h])
      const ne = map.unproject([rect.x + rect.w, rect.y])
      const lngs = [sw?.lng, ne?.lng].filter((v) => Number.isFinite(v))
      const lats = [sw?.lat, ne?.lat].filter((v) => Number.isFinite(v))
      const bbox: [number, number, number, number] | undefined =
        lngs.length === 2 && lats.length === 2
          ? [Math.min(lngs[0], lngs[1]), Math.min(lats[0], lats[1]), Math.max(lngs[0], lngs[1]), Math.max(lats[0], lats[1])]
          : undefined
      publishSelection('brush', {
        source: 'map',
        layer_id: family,
        selected_ids: projection.selected_ids,
        id_field: projection.id_field ?? undefined,
        predicate: projection.truncated && bbox ? { kind: 'bbox', bbox } : undefined,
        matched_count: projection.matched_count,
        bbox,
      })
      // /goal 03：框选多要素对 Agent 可见（ADR-0227 feature_selected 的
      // selected_ids additive 扩展）。SW-02（#2004）：matched_count 与 UI
      // 反馈同源上行 —— Agent 看到的范围与用户框选范围一致；无稳定 id
      // 字段的图层不再零上行（count-only 事件，模型对框选不再失明）。
      const brushRef = useHudStore.getState().layers.find(
        (l) => l.id === family && typeof l._refId === 'string',
      )?._refId as string | undefined
      if (projection.id_field && projection.selected_ids.length > 0) {
        emitFeatureSelected({
          layerId: family,
          featureId: projection.selected_ids[0],
          datasetRef: brushRef?.startsWith('ref:') ? brushRef : undefined,
          selectedIds: projection.selected_ids,
          matchedCount: projection.matched_count,
          bbox,
        })
      } else if (projection.matched_count > 0) {
        emitFeatureSelected({
          layerId: family,
          datasetRef: brushRef?.startsWith('ref:') ? brushRef : undefined,
          matchedCount: projection.matched_count,
          bbox,
        })
      }
      if (!projection.id_field) {
        setBrushFeedback(t('map.brush.matchedNoStableId', { count: projection.matched_count }))
      } else {
        setBrushFeedback(
          projection.truncated
            ? t('map.brush.matchedTruncated', {
                count: projection.matched_count,
                limit: projection.selected_ids.length,
              })
            : t('map.brush.matched', { count: projection.matched_count }),
        )
      }
      /* G24/P3：截断框选 → 服务端权威句柄（A11/A12 —— 渲染命中不是全集；
       * handle 承载 scope+revision+权威计数；补发 IR selection_handle 给
       * Agent）。迟到守卫/补发布/IR 补发在 brush-handle 模块（可测）。 */
      const familyLayer = brushRef
        ? (useHudStore.getState().layers as Array<{
            id: string; _refId?: string; _descriptor?: { content_revision?: number } | unknown;
          }>).find((l) => l.id === family)
        : undefined
      const familyRevRaw = familyLayer?._descriptor as { content_revision?: number } | undefined
      const familyRev = typeof familyRevRaw?.content_revision === 'number' ? familyRevRaw.content_revision : null
      if (projection.truncated && brushRef && bbox && familyRev != null) {
        const publishedRev = getSelection()?.revision ?? 0
        const epochAtPublish = getSelectionEpoch()
        void augmentBrushSelectionWithHandle({
          sessionId: getSessionIdentity().sessionId ?? '',
          refId: brushRef,
          layerId: family,
          bbox,
          revision: familyRev,
          selectedIds: projection.selected_ids,
          idField: projection.id_field,
          matchedCountRendered: projection.matched_count,
          publishedRevision: publishedRev,
          epochAtPublish,
        }).then((outcome) => {
          if (outcome.status === 'failed') {
            // 建柄失败：保留有界谓词选择 + 诚实反馈（不伪造全集）
            setBrushFeedback(t('map.brush.authoritativeFailed'))
            return
          }
          if (outcome.status === 'discarded') return // 迟到：已被新交互取代，静默
          if (outcome.countExact && typeof outcome.count === 'number') {
            setBrushFeedback(t('map.brush.matchedAuthoritative', { count: outcome.count }))
          }
        }).catch(() => {
          // 模块自身异常兜底（同 failed 语义）
          setBrushFeedback(t('map.brush.authoritativeFailed'))
        })
      }
    }
    canvas.addEventListener('mousedown', onDown)
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      canvas.removeEventListener('mousedown', onDown)
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      brushStartRef.current = null
      paintRect(null)
      // review 修复：非激活分支的 enable 不会在本 cleanup 执行时跑 ——
      // 卸载/依赖翻转时在此恢复（handlersDisabled 标记曾禁用过）。
      if (handlersDisabled) {
        if (typeof map.dragPan?.enable === 'function') map.dragPan.enable()
        if (typeof map.boxZoom?.enable === 'function') map.boxZoom.enable()
      }
    }
  }, [brushSelectActive, mapReady, t])

  // 框选反馈自动消隐（无需用户动作）。
  useEffect(() => {
    if (!brushFeedback) return
    const t = setTimeout(() => setBrushFeedback(null), 2500)
    return () => clearTimeout(t)
  }, [brushFeedback])

  const handleMove = useCallback((evt: ViewStateChangeEvent) => {
    viewStateRef.current = evt.viewState
    // 悬浮窗锚定在点击时的屏幕像素：地图一动位置就失真，直接关闭。
    setPoiPanel((p) => (p ? null : p))
    // 评审 C1：3D 拾取卡同样按点击像素绝对定位 —— 平移/旋转/俯仰后与被拾
    // 取资产脱钩，必须一并关闭（含配对 deselect）。
    if (scene3dPickRef.current) clearScene3dPick()
    const map = mapRef.current?.getMap()
    const b = map?.getBounds()
    const bounds: [number, number, number, number] | undefined = b
      ? [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
      : undefined
    // FE-10：平移/缩放期间本地使用 viewStateRef 跟踪（0 React re-render 成本）；
    // store 与 decorState 写入 debounce 100ms，在手势停止后只触发一次结算更新。
    if (viewportWriteTimerRef.current) clearTimeout(viewportWriteTimerRef.current)
    viewportWriteTimerRef.current = setTimeout(() => {
      setDecorState({
        zoom: evt.viewState.zoom,
        centerLat: evt.viewState.latitude,
        bearing: evt.viewState.bearing ?? 0,
        pitch: evt.viewState.pitch ?? 0,
        // P3：graticule live 渲染的真实地理 bounds（同一 debounce 结算，
        // 不新增任何逐帧状态）。
        bounds: bounds
          ? { west: bounds[0], south: bounds[1], east: bounds[2], north: bounds[3] }
          : undefined,
      })
      setViewport(
        [evt.viewState.longitude, evt.viewState.latitude],
        evt.viewState.zoom,
        evt.viewState.bearing,
        evt.viewState.pitch,
        bounds
      )
      // ADR-0227：视口落定（100ms debounce 终态）→ 交互事件（outbox 内
      // replace_pending 合并，pan/zoom 风暴只发最后 settled 态）。FE-3 同款
      // 判别：程序性相机移动（agent flyTo/set_view）无 originalEvent ——
      // 不是用户手势，不得伪造用户 viewport 事实（review P1-4）。
      // F4 方序对账：viewportSeq 与 turn-start 快照（useMapBridge send）
      // 同源同 tracker —— 事件携带落定方序，后端投影才能把 settled 事件
      // 与同轮 map_state.viewport_seq 对账。
      if ((evt as { originalEvent?: unknown }).originalEvent) {
        emitViewportSettled({
          center: [evt.viewState.longitude, evt.viewState.latitude],
          zoom: evt.viewState.zoom,
          bearing: evt.viewState.bearing,
          pitch: evt.viewState.pitch,
          bounds,
          viewportSeq: nextViewportSeq(viewportSeqTracker),
          // GOAL-20261128-04：用户手势 provenance + 落定时 MapSpec revision
          // （视图史代的身份上下文；服务端有界复核，越域丢键）。
          origin: 'user',
          mapRevision: (() => {
            try {
              return getMapSpecSessionCursor().revision ?? undefined;
            } catch {
              return undefined;
            }
          })(),
        })
      }
      // Phase 8: 视口稳定后（100ms debounce）对大型内联 GeoJSON source
      // 重新按视口过滤 + setData —— 只解析屏幕内要素，平移/缩放不掉帧。
      // 小 source 原样穿透（引用缓存跳过），无原始数据的 tile 源跳过。
      if (bounds && map) {
        renderer.refreshGeoJsonSourcesByViewport(map, bounds)
      }
      // Runtime V4（§12）：相机落定 → 有界空间上下文（300ms 二道 debounce +
      // 指纹去重 + 会话 epoch 取消，见 viewport-context）。只有 cheap 消费方
      // 订阅（表格视口过滤等）；expensive GIS 分析不属于交互运行时。
      if (bounds) {
        publishViewportContext(bounds, evt.viewState.zoom)
      }
    }, 100)
    onViewportChange?.(
      [evt.viewState.longitude, evt.viewState.latitude],
      evt.viewState.zoom,
      evt.viewState.bearing,
      evt.viewState.pitch,
    )
  }, [setViewport, onViewportChange, clearScene3dPick])

  // Register snapshot function — reads directly from MapLibre instance (always fresh)
  useEffect(() => {
    registerSnapshotFn(() => {
      const map = mapRef.current?.getMap()
      if (!map) {
        const cur = viewStateRef.current
        return {
          center: [cur.longitude, cur.latitude],
          zoom: cur.zoom,
          bearing: cur.bearing ?? 0,
          pitch: cur.pitch ?? 0,
          bounds: undefined,
        }
      }
      const center = map.getCenter()
      const zoom = map.getZoom()
      const bearing = map.getBearing()
      const pitch = map.getPitch()
      const b = map.getBounds()
      const bounds: [number, number, number, number] | undefined = b
        ? [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
        : undefined
      return {
        center: [center.lng, center.lat] as [number, number],
        zoom,
        bearing,
        pitch,
        bounds,
      }
    })
  }, [registerSnapshotFn])

  // FE-3 (design §7): memoize the thematic legend derivation + MapDecorations
  // derived props. decorState 在 move 期间稳定（100ms debounce），结算时更新一次 ——
  // memoized MapDecorations / ThematicLegend 不会每帧重渲染（findings E1）。
  // #679 单图例：热力层由 FloatingLegend 专职渲染（其色带同源自
  // legend_spec.palette_colors），不再进 ThematicLegend 列表 —— 修复同屏
  // 两个互相矛盾的热力图例。
  const thematicLayers = useMemo(
    () => layers.filter((l) => l.visible && l.legend_spec && l.type !== "heatmap"),
    [layers],
  )
  const legendFilterHandlersRef = useRef<Record<string, (ranges: number[][]) => void>>({})
  const legendFilterHandlers = useMemo(() => {
    const handlers: Record<string, (ranges: number[][]) => void> = {}
    // audit #843: 图层 id 每轮分析都换新（哈希后缀）—— 缓存只增不减会让
    // handler 闭包在长会话中无界累积。先按当前图层集修剪，再补新条目
    // （保持 handler 身份稳定的目的不变）。
    const liveIds = new Set(layers.map((l) => l.id))
    for (const id of Object.keys(legendFilterHandlersRef.current)) {
      if (!liveIds.has(id)) delete legendFilterHandlersRef.current[id]
    }
    for (const l of layers) {
      if (!legendFilterHandlersRef.current[l.id]) {
        legendFilterHandlersRef.current[l.id] = (ranges) => handleFilterChange(l.id, ranges)
      }
      handlers[l.id] = legendFilterHandlersRef.current[l.id]
    }
    return handlers
  }, [layers, handleFilterChange])

  // qa-openapi-b2（Open-7/8）：categorical 图例的 per-layer 键集处理器 ——
  // 与 graduated 同款的身份稳定 memo（闭包修剪纪律一致）。
  const legendKeysHandlersRef = useRef<Record<string, (keys: (string | number | boolean)[]) => void>>({})
  const legendKeysHandlers = useMemo(() => {
    const handlers: Record<string, (keys: (string | number | boolean)[]) => void> = {}
    const liveIds = new Set(layers.map((l) => l.id))
    for (const id of Object.keys(legendKeysHandlersRef.current)) {
      if (!liveIds.has(id)) delete legendKeysHandlersRef.current[id]
    }
    for (const l of layers) {
      if (!legendKeysHandlersRef.current[l.id]) {
        legendKeysHandlersRef.current[l.id] = (keys) => handleCategoryFilterChange(l.id, keys)
      }
      handlers[l.id] = legendKeysHandlersRef.current[l.id]
    }
    return handlers
  }, [layers, handleCategoryFilterChange])

  // qa-classic-gis（Open-13 AC4）：chrome 双变量矩阵点击独处 —— spec 层
  // id → hud 层（_mapspecLayerId 绑定）→ 类别索引键集上行，与浮动图例
  // 同一过滤通道（keys = 行主序 class 索引；null = 全量复位）。
  const handleBivariateSolo = useCallback((specLayerId: string, classIndex: number | null) => {
    const all = useHudStore.getState().layers
    const hud = all.find((l) => l._mapspecLayerId === specLayerId) ?? all.find((l) => l.id === specLayerId)
    if (!hud) return
    const n = (hud.legend_spec as { n?: number } | undefined)?.n ?? 3
    const keys = classIndex === null
      ? Array.from({ length: n * n }, (_, i) => i)
      : [classIndex]
    handleCategoryFilterChange(hud.id, keys)
  }, [handleCategoryFilterChange])

  const decorProps = useMemo(() => ({
    zoom: decorState.zoom,
    centerLat: decorState.centerLat,
    bearing: decorState.bearing,
    pitch: decorState.pitch,
    bounds: decorState.bounds,
  }), [decorState])

  // GIS Harness 组件面：committed MapSpec 的 layout.components（Cartography-
  // Component 契约）。有可渲染组件时由 MapSpecChrome 专职渲染 chrome
  // （title/指北针/比例尺/署名/色条/图例），旧 MapDecorations 让位避免双
  // 份；无组件的旧 spec 行为完全不变（HUD chrome 照旧）。
  const committedSpec = useMemo(
    () => getCommittedMapSpec(),
    // liveGeneration 是刻意依赖：spec 提交代数变化时重读 committed doc
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [liveGeneration],
  )
  const specComponents = committedSpec?.layout?.components ?? []
  const enabledSpecComponents = specComponents.filter((c) => c.enabled !== false)

  // ADR-0193：scenario_mode 协议 → 既有 ComparisonView 形态映射。
  // spec 携带推演视图协议时进入对应对比形态；仅当 spec **从推演模式退出**
  // 时才 exitComparison —— 不覆盖用户在图层面板手动开启的对比视图。
  const scenarioMode = committedSpec?.scenario_mode ?? null
  const prevScenarioModeRef = useRef<typeof scenarioMode>(null)
  const enterComparison = useHudStore(
    (s: HudState) => s.enterComparison,
  )
  const exitComparison = useHudStore((s: HudState) => s.exitComparison)
  useEffect(() => {
    const prevMode = prevScenarioModeRef.current
    prevScenarioModeRef.current = scenarioMode
    const kind = scenarioModeToComparisonKind(scenarioMode)
    if (kind) {
      enterComparison({ kind }, 'spec')
    } else if (prevMode !== null) {
      exitComparison('spec')
    }
  }, [scenarioMode, enterComparison, exitComparison])

  const chromeEnabledTypes = new Set(
    enabledSpecComponents.map((c) => c.type),
  )
  // 终审 F4：map_border 有 live 渲染器（P6）—— map_border-only spec
  // 此前不挂 MapSpecChrome，边框导出得出来、live 画不出来。
  // P3：graticule live 渲染器落地（#1089 deferred 补齐）—— graticule-only
  // spec 同理必须挂 chrome（导出画经纬网、live 也画）。
  // Wave 9 / Review R1：词表提升到 lib/map-components/chrome-types（live 与
  // export 单一来源；parity 测试锁 VISUAL_TYPES ⊆ CHROME_RENDERABLE_TYPES）。
  const hasSpecChrome = enabledSpecComponents.some(
    (c) => CHROME_RENDERABLE_TYPES.has(c.type),
  )
  // Review R1（MAJOR-2）：MapDecorations 的让位门改为**装饰族**子集 ——
  // 披露/表格等分析组件在場不得静默 live 标题（MapSpecChrome 只回填
  // 罗盘/比例尺，不回填标题；此前 disclosure-only spec 导出有 title、
  // live 没有 —— 正是本波要消除的反向 parity）。
  const hasSpecDecoration = specHasDecorationComponent(chromeEnabledTypes)
  // spec 图例族组件在场时，HUD 主题图例栈让位（否则同屏两份图例）。
  // 过滤交互仍可用（图层列表/属性面板）；见 PR Known Limitations。
  const hasSpecLegend = enabledSpecComponents.some((c) =>
    c.type === 'continuous_colorbar' || c.type === 'legend' || c.type === 'categorical_legend',
  )

  const showPerceptionRings = aiStatus === 'thinking' || aiStatus === 'acting'

  return (
    /* bg-surface-canvas 作为地图底衬：瓦片未到位（首帧、离线、瓦片报错）时
       暗色主题下会露出一整屏白色画布 —— 地图是主视觉，这里不该闪白。 */
    <div className="absolute inset-0 bg-surface-canvas">
      {/* WebGL Error Fallback UI */}
      {webglError ? (
        <div className="absolute inset-0 flex flex-col items-center justify-center p-6 bg-surface-canvas/95 backdrop-blur-md z-30 text-ink">
          <div className="max-w-md w-full rounded-2xl border border-edge-subtle bg-surface-panel p-6 shadow-2xl space-y-4 text-center">
            <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-amber-500/10 text-amber-500 ring-1 ring-amber-500/20">
              <AlertTriangle className="h-7 w-7" />
            </div>
            <div>
              <h3 className="text-base font-semibold tracking-tight text-ink">{t('map.webgl.title')}</h3>
              <p className="mt-1 text-xs text-ink-muted leading-relaxed">
                {t('map.webgl.desc')}
              </p>
            </div>
            <div className="rounded-lg bg-surface-sunken/80 p-3 text-left border border-edge-subtle text-[11px] text-ink-muted space-y-1">
              <div className="font-medium text-ink-secondary">{t('map.webgl.solutions')}</div>
              <ul className="list-disc list-inside space-y-0.5 text-ink-muted">
                <li>{t('map.webgl.s1')}</li>
                <li>{t('map.webgl.s2')}</li>
                <li>{t('map.webgl.s3')}</li>
              </ul>
            </div>
            <div className="flex items-center gap-3 pt-2">
              <button
                type="button"
                onClick={handleRetryWebGL}
                className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-status-accent px-3.5 py-2 text-xs font-medium text-white shadow-sm hover:bg-status-accent-vivid transition-colors"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                {t('map.webgl.retry')}
              </button>
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="inline-flex items-center justify-center rounded-lg border border-edge-subtle bg-surface-sunken px-3.5 py-2 text-xs font-medium text-ink hover:bg-surface-subtle transition-colors"
              >
                {t('map.webgl.reload')}
              </button>
            </div>
          </div>
        </div>
      ) : (
        /* Map Canvas — Full Viewport */
        /* VNext §18：地图画布可访问名 —— MapLibre 自带键盘导航（方向键
           平移、+/- 缩放），role=application 告知辅助技术这是自定义键盘
           交互区（键盘语义由 MapLibre canvas 承载）。 */
        <div
          className={comparisonSideBySide ? "absolute inset-y-0 left-0 right-1/2" : "absolute inset-0"}
          role="application"
          aria-label={t('map.webgl.canvasAria')}
        >
        {comparisonLeftExternal ? (
          <div
            data-testid="comparison-primary-host-placeholder"
            className="absolute inset-0"
            role="application"
            aria-label={t('map.webgl.canvasAria')}
          />
        ) : (
        <Map
          key={`maplibre-instance-${mapKey}`}
          id="default"
          ref={mapRef}
          initialViewState={DEFAULT_VIEW_STATE}
          onMove={handleMove}
          onClick={handleMapClick}
          interactiveLayerIds={interactiveIds}
          onLoad={() => {
            setMapReady(true);
            useHudStore.getState().setMapLoaded(true);
            // G25：主图登记活实例预算（A09 —— 画幅网格调度把主图计入总数）。
            mainInstanceHandleRef.current = mapInstanceRegistry.register("main", "main");
            // G36（ADR-0291）：登记聊天附图采集函数（活实例；mapKey 重建时
            // 重新 onLoad → 重注册，卸载时释放）。
            mapCaptureReleaseRef.current?.()
            mapCaptureReleaseRef.current = registerMapCapture(
              makeMapCapture(mapRef.current?.getMap() ?? null),
            )
          }}
          onError={handleMapError}
          style={{ position: "absolute", inset: 0 }}
          mapStyle={currentMapStyle}
          attributionControl={false}
          transformRequest={transformRequest}
        >
        <SketchEditor mapRef={mapRef} />
        <LabelEditor mapRef={mapRef} />
        {/* G14：真实图层编辑手势面（editTarget 在场时激活；与草图工具互斥）。 */}
        <FeatureLayerEditor mapRef={mapRef} />
        {/* ADR-0194：画布 copilot 手势覆层 + 生成式微 UI 挂载点（默认无工具/无卡片时不渲染）。 */}
        <SpatialSketchTool mapRef={mapRef} />
        <WidgetHost />
        {poiPanel && (
          <PoiInfoPanel
            key={`${poiPanel.x},${poiPanel.y}`}
            x={poiPanel.x}
            y={poiPanel.y}
            coordinates={poiPanel.lngLat}
            features={poiPanel.features}
            layerIds={layerIdsSetRef.current}
            layersMap={layersMapRef.current}
            onClose={() => {
              // V7（review MINOR-12）：仅在当前共享选择确属本弹窗图层族时清除
              // —— clear_selection 是全局清，不得连带抹掉属性表在其它层的
              // 高亮。
              const selLayerId = useHudStore.getState().selectedFeature?.layerId as string | undefined
              const sel = getSelection()
              const belongsToPanel = !sel || !selLayerId
                || sel.layer_id === selLayerId
                || sel.layer_id.startsWith(`${selLayerId}__`)
                || selLayerId.startsWith(`${sel.layer_id}__`)
              setPoiPanel(null)
              setSelectedFeature(null)
              emitFeatureDeselected(selLayerId ? { layerId: selLayerId } : undefined)
              if (belongsToPanel) {
                publishSelection('clear_selection', { source: 'map', layer_id: '' })
              }
            }}
            onZoomToFeature={handleZoomToFeature}
          />
        )}
        {/* G3D02 v1.7（M5）：3D 拾取检视卡 —— asset/tile/node 元数据 +
            命中地理坐标（简洁卡片；与 POI 面板互斥展示）。 */}
        {scene3dPick && (
          <div
            className="absolute z-30 w-64 rounded-lg border border-slate-200 bg-white/95 p-3 text-xs shadow-lg backdrop-blur dark:border-slate-700 dark:bg-slate-900/95 dark:text-slate-200"
            style={(() => {
              // 评审 C2：按画布尺寸双侧钳制（卡宽 w-64=256/高 ~170）—— 右/底
              // 缘点击不再溢出画布（占位 Math.min(x, 9999) 从未生效）。
              const el = mapRef.current?.getContainer?.()
              const maxW = el?.clientWidth ?? (typeof window !== 'undefined' ? window.innerWidth : 1920)
              const maxH = el?.clientHeight ?? (typeof window !== 'undefined' ? window.innerHeight : 1080)
              return {
                left: Math.max(8, Math.min(scene3dPick.x + 12, maxW - 264)),
                top: Math.max(8, Math.min(scene3dPick.y + 12, maxH - 178)),
              }
            })()}
            role="status"
            aria-label={tMap('scene3dPick.title')}
          >
            <div className="mb-1 flex items-center justify-between">
              <span className="font-semibold">3D {scene3dPick.assetId}</span>
              <button
                type="button"
                className="rounded px-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
                aria-label={tMap('scene3dPick.close')}
                onClick={() => clearScene3dPick()}
              >
                ×
              </button>
            </div>
            <dl className="space-y-0.5 font-mono text-[11px] leading-relaxed">
              <div className="flex justify-between gap-2"><dt className="text-slate-500">{tMap('scene3dPick.source')}</dt><dd className="truncate">{scene3dPick.sourceId}</dd></div>
              {scene3dPick.tileId && (
                <div className="flex justify-between gap-2"><dt className="text-slate-500">{tMap('scene3dPick.tile')}</dt><dd className="truncate">{scene3dPick.tileId}</dd></div>
              )}
              {scene3dPick.nodeName && (
                <div className="flex justify-between gap-2"><dt className="text-slate-500">{tMap('scene3dPick.node')}</dt><dd className="truncate">{scene3dPick.nodeName}</dd></div>
              )}
              <div className="flex justify-between gap-2"><dt className="text-slate-500">{tMap('scene3dPick.lngLat')}</dt><dd>{scene3dPick.lngLat.lng.toFixed(5)}, {scene3dPick.lngLat.lat.toFixed(5)}</dd></div>
              <div className="flex justify-between gap-2"><dt className="text-slate-500">{tMap('scene3dPick.altDist')}</dt><dd>{Math.round(scene3dPick.lngLat.altitudeM)}m / {Math.round(scene3dPick.distanceM)}m</dd></div>
            </dl>
          </div>
        )}
        <HoverTooltipOverlay
          mapRef={mapRef}
          interactiveIdsRef={interactiveIdsRef}
          layerIdsSetRef={layerIdsSetRef}
          layersMapRef={layersMapRef}
          visible={!poiPanel && !selectedFeature && !scene3dPick}
        />
        {/* 剖面 hover 联动光标（qa-openapi-b2 / Open-6）：孤立订阅 store，
            60fps 悬停只重渲染本 Marker —— 与 HoverTooltipOverlay 同纪律。 */}
        <ProfileCursorOverlay />
      </Map>
        )}
        {/* 指令处理器留在主图之外：对比左窗格绑定历史来源时主图被卸载，队列
            （含把左窗格绑回 current 的 set_comparison 自身）仍须有人消费 ——
            处理器在分离宿主在场时回退到它。 */}
        <MapActionHandler />
      </div>
      )}

      {/* Wave 8 对比工作区覆盖层（before/after swipe + side-by-side）：盖在主
          地图之上、弹层之下（z-40 < z-50）。第二张 MaplibreMap 挂在覆盖层里
          镜像 committed MapSpec 的副图层族 —— 主地图本体零改动。 */}
      {/* GOAL 03 M4：时序时间轴（committed temporal 启用时渲染；组件内部
          自行判断 disabled → null，不伪造时间轴）。 */}
      <TemporalTimeController />

      <ComparisonView
        primaryMapRef={mapRef}
        primaryViewRef={viewStateRef}
        mapStyle={currentMapStyle}
        transformRequest={transformRequest}
        sessionId={sessionId}
        ownerToken={ownerToken}
        sessionTokenRef={sessionTokenRef}
        activeFilters={activeFilters}
        selectionFilters={selectionFilters}
      />

      {/* G25 多画幅真实交互运行时网格（兄弟覆盖层 —— 与 ComparisonView 同款
          挂载法；主图零布局改动，主图已计入活实例预算）。 */}
      <FrameProductGrid
        primaryMapRef={mapRef}
        mapStyle={currentMapStyle}
        transformRequest={transformRequest}
        sessionId={sessionId}
        ownerToken={ownerToken}
        sessionTokenRef={sessionTokenRef}
      />

      {/* Live cartography overlays — driven by layer.legend_spec */}
      {thematicLayers.length > 0 && !hasSpecLegend && (
        /* 栈的纵向预算由 LegendStack 自持：top 钉在地图标题之下，多层时
           默认只展开最新一层、其余收折成窄条（2026-08-25 用户反馈图例栈
           整列遮盖地图内容），可滚动。 */
        <LegendStack
          entries={thematicLayers.map((l) => ({
            id: l.id,
            name: l.name,
            legendSpec: l.legend_spec!,
            onFilterChange: legendFilterHandlers[l.id],
            onFilterKeysChange: legendKeysHandlers[l.id],
            // R4 评审 F206：把当前过滤态交给图例（收折重挂后仍显示被关掉的类别）。
            activeFilterKeys: activeCategoryFilters[l.id],
            flashing: focusLayerId === l.id,
            symbolAsset: (l as { symbol_asset?: Record<string, unknown> })
              .symbol_asset ?? null,
          }))}
        />
      )}

      {/* #804: 装饰件（指北针/比例尺/标题）不再嵌在「有主题图例」条件内 ——
          纯点/热力会话此前永远没有比例尺；spec chrome 在场时让位
          （MapSpecChrome 自带 north_arrow/scale_bar 缺省回退，与 exporter
          一致），无组件 spec/旧会话行为不变。 */}
      {/* Review R1（MAJOR-2）：让位门用装饰族 —— 披露/表格等分析组件在場
          不得静默 live 标题（MapSpecChrome 只回填罗盘/比例尺，不回填标题）。 */}
      <MapDecorations
        show={!hasSpecDecoration}
        title={cartographyTitle ?? thematicLayers[0]?.name ?? null}
        zoom={decorProps.zoom}
        centerLat={decorProps.centerLat}
        bearing={decorProps.bearing}
      />

      {/* GIS Harness 制图组件（MapSpec layout.components 契约渲染面） */}
      {hasSpecChrome && (
        <MapSpecChrome
          components={specComponents}
          zoom={decorProps.zoom}
          centerLat={decorProps.centerLat}
          bearing={decorProps.bearing}
          bounds={decorProps.bounds}
          spec={committedSpec}
          onBivariateSolo={handleBivariateSolo}
        />
      )}

      {/* C13：视觉修复审批/预览/diff 卡片（自包含；拒绝记忆在后端）。
          挂在工具 HUD 同侧 —— 观察/截图闭环的生产入口。 */}
      <VisualRepairCard sessionId={sessionId} ownerToken={ownerToken} />

      {/* ADR-0278：地图操作回执卡 + 最终显示确认卡（receipt-bus 驱动；
          显示确认自水合，auto 模式永不显示 —— 历史行为零变化）。 */}
      <MapHarnessCards sessionId={sessionId} ownerToken={ownerToken} />

      {/* Interactive Floating GIS Toolbar HUD */}
      <MapToolbarHUD
        mapRef={mapRef}
        bearing={decorProps.bearing}
        pitch={decorProps.pitch}
        activeMeasureTool={measureMode}
        onMeasureToolChange={(mode) => useHudStore.getState().setActiveMapTool(
          mode === 'distance' ? 'measure_distance' : mode === 'area' ? 'measure_area' : null,
        )}
        measurePoints={measurePoints}
        onClearMeasurePoints={() => setMeasurePoints([])}
        onCompleteMeasurement={handleCompleteMeasurement}
        brushSelectActive={brushSelectActive}
        onToggleBrushSelect={() => useHudStore.getState().setActiveMapTool(brushSelectActive ? null : 'brush_select')}
      />

      {/* G3D05（ADR-0275）：场景控制器 —— 2D/2.5D/3D 人机同语义操作面
          （读写均走 committed MapSpec.scene；Agent set_map_scene 与用户
          操作汇合同一事务管线）。 */}
      {/* M5：getMap 缝供本地表象控制（资产显隐/透明度/光照/视角书签）。 */}
      <SceneController sessionId={sessionId} getMap={() => (mapRef.current?.getMap() ?? null) as never} />

      {/* Runtime V4：框选矩形覆盖层 —— 命令式更新（mousedown/mousemove 直接
          写 style，60Hz 拖拽零 React 渲染；display 由 paintRect 管理）。 */}
      {brushSelectActive && (
        <div
          ref={brushRectRef}
          data-testid="brush-select-rect"
          className="pointer-events-none absolute left-0 top-0 z-40 border border-status-accent bg-status-accent/10"
          style={{ display: 'none', willChange: 'transform' }}
        />
      )}
      {brushFeedback && (
        <div
          role="status"
          data-testid="brush-select-feedback"
          className="pointer-events-none absolute bottom-16 left-1/2 z-40 -translate-x-1/2 rounded-md border border-edge-subtle bg-surface-raised/95 px-3 py-1.5 text-micro font-medium text-ink shadow-agent-md"
        >
          {brushFeedback}
        </div>
      )}

      {/* Perception Rings — AI activity indicator at map center */}
      {showPerceptionRings && (
        <div className="absolute inset-0 flex items-center justify-center pointer-events-none z-20">
          <svg width="120" height="120" viewBox="0 0 120 120" className="opacity-60">
            {/* stroke 走 --agent-accent（页面已把 store 的 accentColor 同步到
                该变量），此前硬编码 #16a34a：用户换主题色后感知环还是默认绿。 */}
            <circle cx="60" cy="60" r="20" fill="none" stroke="var(--agent-accent)" strokeWidth="1.5" className="animate-ring-pulse" />
            <circle cx="60" cy="60" r="35" fill="none" stroke="var(--agent-accent)" strokeWidth="1" className="animate-ring-pulse-delay" />
            <circle cx="60" cy="60" r="50" fill="none" stroke="var(--agent-accent)" strokeWidth="0.75" className="animate-ring-pulse-delay2" />
          </svg>
        </div>
      )}
    </div>
  )
}
