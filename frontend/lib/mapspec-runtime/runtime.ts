import type { Map as MaplibreMap } from "maplibre-gl";
import {
  diffSpecs,
  isDeepEqual,
  type SpecPatch,
} from "@/lib/mapspec-compiler/reconciler";
import { diffSpecsAsync, disposeWorker, consumeDiffLastFailed } from "@/lib/mapspec-compiler/worker-bridge";
import { compileStyleMethod, isStyleMethodObject } from "@/lib/mapspec-compiler/compiler";
// #1747：heatmapOnlyPaint 与 headless 编译器共用单一实现（导出 paint 与
// live 逐键一致 —— 原生 heatmap-color 色带不再在导出里掉落）。
import { heatmapOnlyPaint } from "@/lib/mapspec-compiler/heatmap-paint";
import type {
  LabelAuthoringOverride,
  MapSpec,
  MapSpecSource,
  MapSpecLayer,
} from "@/lib/mapspec-compiler/types";
import {
  buildAutoFilter,
  buildPinnedFilter,
  buildTextFieldExpr,
  buildTextOffsetExpr,
  projectAuthoring,
  resolveFeatureIdentity,
  type AuthoringProjection,
} from "./label-authoring";
import { toMapLibrePaint } from "@/lib/mapspec-runtime/paint-bridge";
import type { SymbolAssetDocument } from "@/lib/cartographic-assets/contracts";
import { projectSymbolAssetLayer } from "@/lib/cartographic-assets/live-project";
import { releaseMap } from "@/lib/cartographic-assets/register";
import { resolveLayerDocs } from "@/lib/cartographic-assets/api";
import { isRefOnlySource } from "@/lib/mapspec/ref-source-resolver";
import { RenderDebouncer, type RenderOperation } from "@/lib/map-kit/render-debouncer";
import * as renderer from "@/lib/map-kit/renderer";
import {
  recordDebounceFrame,
  recordFilterPatch,
  recordLayerAdd,
  recordLayerRemove,
  recordLayoutPatch,
  recordPaintPatch,
  recordRecompileFallback,
} from "@/lib/utils/perf-counters";
import { recordSymbolLawEvidence } from "@/lib/map-kit/symbol-law";
// GOAL-20261126-04：地理锚定统计图符 live 渲染（custom layer 接线全在 integration）
import {
  attachDiagramSymbolLayer,
  detachDiagramSymbolLayer,
} from "@/lib/mapkit-diagram-symbols/integration";
import { recordSceneEvidence, recordTileMiss, resetTileMiss } from "@/lib/mapspec-runtime/adapter";
import { checkMapSpecVersion } from "@/lib/carto-ir/version";
import { resolveLayerVisibility } from "@/lib/carto-ir/visibility";
import {
  expansionWindowsOf,
  rawWindowsOf,
  resolveRepresentationPlan,
  representationSublayerId,
  MAPLIBRE_ZOOM_MAX as REP_ZOOM_MAX,
  type RepresentationPlan,
} from "@/lib/carto-ir/representation";
import { devOnly } from "@/lib/utils/logger";
// G20：compiler/runtime 共用同一瓦片 URL 构造面（会话边界 + 同源双层隔离）
import {
  buildNumericRasterTileUrl,
  numericRasterSourceId,
  resolveNumericRasterTileUrl,
} from "@/lib/raster-authoring/tile-url";

import {
  activeBandIndex,
  averageLabelChars,
  basemapLuminance,
  buildSortKeyExpr,
  buildTextSizeExpr,
  estimateInkRatio,
  hasCJKSample,
  labelOnlyLayerChange,
  normalizeLabelStrategy,
  resolveDegrade,
  resolveLabelStyle,
  selectTopLabels,
  type LabelRuntimeEvent,
  type LabelStrategySpec,
  type TopLabelSelection,
} from "@/lib/mapspec-runtime/label-layout";
import { polygonLabelAnchors } from "@/lib/mapspec-runtime/label-anchor";

/**
 * MapSpecRuntime — the deep module that reconciles a declarative MapSpec
 * against a live MapLibre map instance (ADR-0036).
 *
 *   const rt = new MapSpecRuntime(map)
 *   rt.reconcile(spec)        // diff vs last-applied → minimal patch
 *   rt.getAppliedSpec()       // what the map currently reflects
 *   rt.dispose()              // tear down timers + refs
 *
 * Responsibilities:
 *  - Owns the style-loaded retry loop (was 3 refs in map-panel.tsx).
 *  - Applies the SpecPatch: add/remove/update sources & layers.
 *  - Reuses renderer.addGeoJsonSource/addImageSource/addRasterTileSource so the
 *    F28 (image cache-buster) and F31 (geojson ref-cache) optimizations survive.
 *  - Re-syncs z-order via renderer.syncLayerZOrder after every apply.
 *
 * Deliberately does NOT:
 *  - Apply view changes (Q3 — view stays imperative via flyTo/easeTo in callers).
 *  - Manage interactiveLayerIds / click handling (those stay in map-panel.tsx).
 */

const STYLE_RETRY_MS = 100;
export const MAX_STYLE_RETRY_ATTEMPTS = 50;

interface MapSpecRuntimeOptions {
  onStyleRecovery?: () => void;
}

export class MapSpecRuntime {
  /**
   * #1009 类型边界：runtime 持有真实 MapLibre Map 类型（此前 any——字段
   * 契约变更只能在运行时暴露）。测试的结构化 mock 经构造函数边界收敛
   * （调用侧 ``as unknown as MaplibreMap``），核心逻辑不再依赖 any。
   */
  private map: MaplibreMap;
  private appliedSpec: MapSpec | null = null;
  private pendingTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private debouncer: RenderDebouncer | null;
  // Serialize async reconciles: each request is chained after the previous
  // one COMPLETES (i.e. after its ops have actually executed on the map).
  // This keeps the diff basis (`appliedSpec`) equal to the map's real state —
  // see the appliedSpec note in applyPatchDebounced.
  private reconcileTail: Promise<void> = Promise.resolve();
  // #1078(G-5): 入队合并 —— 尚未开始 diff 的排队请求被更新的 spec 直接
  // 替换（被超越的中间 spec 永远不需要 diff：应用它再应用后续等价于直接
  // 应用后续）。一次 step_result 典型触发 2-3 次 reconcile effect，旧实现
  // 链式逐个全量 worker diff。
  private queuedSpec: MapSpec | null = null;
  private queuedPromise: Promise<void> | null = null;
  private applySeq = 0;
  private currentApplyResolve: (() => void) | null = null;
  private lastError: string | null = null;
  /**
   * FIX-3-9 (#375): the last layer ORDER (ids joined) that syncLayerZOrder was
   * invoked for. diffSpecs compares layers by id and never notices a pure
   * reordering (empty layer patch), so `patch.layers.length > 0` alone cannot
   * gate the z-order re-sync — a reorder must too. Comparing this cheap joined
   * key against the next spec's order costs one string build per apply and
   * stays silent for the common no-op/unchanged-order reconciles (fa108d3's
   * work-count contract: no extra MapLibre work when nothing reordered).
   */
  private lastLayerOrderKey: string | null = null;
  private styleRecoveryHandler: (() => void) | null = null;
  // ADR-0199：场景地形源瓦片错误 → scene_terrain_unavailable 证据（P1-3）。
  private terrainErrorHandler: ((e: unknown) => void) | null = null;
  private pendingRecoverySpec: MapSpec | null = null;
  private readonly onStyleRecovery?: () => void;
  /**
   * #459: style generation token. Bumped by invalidateStyle() (basemap
   * setStyle). A debounced patch captures the token at ENQUEUE time and its
   * z-order completion marker may only advance `appliedSpec` when the token is
   * unchanged — a patch that started before the wipe must never claim the map
   * reflects its spec, or the recovery reconcile diffs against a resurrected
   * stale basis and emits an empty (heal-nothing) patch.
   */
  private styleEpoch = 0;
  /**
   * #462: layerId → sourceId for every layer this runtime added. MapLibre
   * offers no "layers of source" query without cloning the whole style via
   * getStyle(); the index answers removeSourceSafe's straggler scrub with
   * plain Map lookups instead. Maintained by addLayerSafe/removeLayerSafe and
   * cleared alongside appliedSpec on a style wipe.
   */
  private layerSourceIndex = new Map<string, string>();
  /**
   * AC-06 P1/P3：sourceId → inline 要素数（applySource 时记录）。addLayerSafe
   * 据此把符号律兜底喂给 paint-bridge（显式 paint 键永远优先，缺省键才兜底）。
   */
  private sourceFeatureCounts = new Map<string, number>();
  /**
   * AC-06 review R2：paint/layout patch 走 fallback re-add（层不在图上）时
   * 属于结构变化 —— addLayerSafe 把层追加到栈顶，必须强制 z-order 重同步，
   * 否则 lastLayerOrderKey 停留旧值 → 持久 z 漂移到下一个结构 patch。
   */
  private zSyncForcedByFallback = false;

  // ── G16：受控 callout 引线层注册（`${id}-label-callout` + 合成源；
  // em 偏移是屏幕语义 → 引线地理几何随 zoom/rotate 变，moveend 刷新）──
  private labelCalloutRegs = new Map<string, {
    mainLayerId: string;
    sourceId: string;
    field: string;
    baseFontPx: number;
    offsets: Array<{ featureId: string; idKey: string | null; dx: number; dy: number }>;
  }>();
  private calloutMoveHooked = false;
  /** moveend 处理器引用 —— dispose 时对称 off（与 zoomEndHandler 同款）。 */
  private calloutMoveHandler: (() => void) | null = null;

  // ── 标注运行时状态（ac-05，ADR-0154；只服务 `${id}-label` 子层）──────
  /** 标注决策/降级 evidence 环形日志（cap 200；getLabelEvents() 消费）。 */
  private labelEvents: LabelRuntimeEvent[] = [];
  private labelEventSeq = 0;
  /** v1.6：sourceId → 表达簇窗终点（clusterMaxZoom；spec 刷新期重算）。 */
  private repClusterBySource = new Map<string, number>();
  // G40：符号资产规范形（digest 寻址；processOne 预热填充 —— addLayerSafe
  // 同步消费）。缺席 → 绑定层跳过 + evidence 披露（不默认圆伪装，S23）。
  private symbolAssetDocs = new Map<string, SymbolAssetDocument>();
  private symbolAssetWarmToken = 0;
  /** v1.6：本 runtime 已应用的源级聚合配置（sourceId → 已应用 clusterMaxZoom
   * —— 值比对：簇窗终点中途变更（representation 键变 → recompile，无
   * source patch）也要重建源，否则 [旧终点, 新终点) 段簇 filter 恒空）。 */
  private appliedClusterMaxZoom = new Map<string, number>();
  // #qa25（C2）：addLayer **抛错**的逐层账本（id → 摘要）——错误级 style-spec
  // 失败不再只留字符串 lastError（会被下一个成功层抹掉）。成功挂载即除名。
  // 经 getLayerAddFailures() 读取（公共 API，单测锁定）。口径边界：MapLibre
  // 对校验失败的层（如未知 type）静默 return 不抛错，**不进此账本**——那
  // 条路径的物化真值由 runtime-evidence 的 materialization 块以
  // map.getLayer(id) 实测捕获（not_in_style），帧侧由 frame-viewport 的
  // 期望层差集门捕获。
  private layerAddFailures = new Map<string, string>();
  /** v1.6：主层 id → 表达子层 id 列表（removeLayerSafe 级联清理）。 */
  private repSublayersByLayer = new Map<string, string[]>();

  /** labelId → zoom 分级再抽稀注册（bands 声明才注册；removeLayerSafe 清理）。 */
  private labelRegistrations = new Map<string, {
    mainLayerId: string;
    strategy: LabelStrategySpec;
    sourceId: string;
    lastBand: number;
    thinFilter: unknown[] | null;
  }>();
  private zoomHooked = false;
  /** zoomend 处理器引用 —— dispose 时对称 off（#1309）。 */
  private zoomEndHandler: (() => void) | null = null;
  /** #1645（#1597 依赖）：style._loaded 缺席兜底路径只披露一次（每实例）。 */
  private styleLoadedFallbackWarned = false;

  private tileMissSession: string | null = null;
  /** G20：当前会话 id（用于替换 compiler 输出的会话占位符；绝不持久化）。 */
  private sessionScope: string | null = null;
  /** G20：已挂载的派生数值栅格源 → 已解析瓦片 URL（样式变化据此重建）。 */
  private numericRasterApplied = new Map<string, string>();

  setSessionScope(sessionId: string | null): void {
    if (sessionId !== this.tileMissSession) {
      resetTileMiss(this.map);
      this.tileMissSession = sessionId;
      this.sessionScope = sessionId;
      // 账本记录「哪个派生源挂着哪个 URL」，**不随切会话清空**：清空会让
      // 下次 sync 既发现不了 URL 变化（旧会话瓦片继续上屏），也让不再需要
      // 的派生源失去卸载线索。旧 URL 不会被复用 —— sync 每遍都按当前
      // sessionScope 重新解析 wanted，账本从不参与挂载。
    }
  }

  /**
   * G20：把每个数值栅格层编译成**独立**的 MapLibre raster 源。
   *
   * - 同源双层携带不同 style_id → 不同 URL / 不同缓存身份，改一层不串色；
   * - style_id 变化（含撤销/重做/会话恢复）→ 先删旧源再挂新源，绝不保留
   *   「提交成功但地图仍旧」的旧 URL 快路径；
   * - 会话未绑定时拒绝挂载并记 lastError，不画假地图。
   */
  private hasNumericRasterLayers(spec: MapSpec): boolean {
    return (spec.layers ?? []).some((layer) =>
      spec.sources?.[layer.source]?.type === "numeric_raster"
      && !!layer.raster_style?.style_id,
    );
  }

  private syncNumericRasterSources(spec: MapSpec): void {
    if (!this.hasNumericRasterLayers(spec)) {
      // 没有数值栅格层时零操作（no-op reconcile 的 perf 计数必须保持平坦）。
      if (this.numericRasterApplied.size > 0) {
        for (const id of Array.from(this.numericRasterApplied.keys())) {
          this.removeSourceSafe(id);
        }
        this.numericRasterApplied.clear();
      }
      return;
    }
    const wanted = new Map<string, string>();
    for (const layer of spec.layers ?? []) {
      const src = spec.sources?.[layer.source];
      if (!src || src.type !== "numeric_raster" || layer.type !== "raster") continue;
      const styleId = layer.raster_style?.style_id;
      if (!styleId) continue;
      const resolved = resolveNumericRasterTileUrl(
        buildNumericRasterTileUrl(src.refId, layer.id, styleId),
        this.sessionScope,
      );
      if (!resolved) {
        this.lastError = "raster_session_unresolved";
        continue;
      }
      wanted.set(numericRasterSourceId(layer.source, layer.id), resolved);
    }
    for (const id of Array.from(this.numericRasterApplied.keys())) {
      // 只卸「本次不再需要」的派生源（依赖层的 remove op 已先入队，源此时
      // 可卸）。URL 变化（切会话 / style_id 变更）走下方向量换 tiles ——
      // 层还引用着源，MapLibre 会拒绝 removeSource。
      if (!wanted.has(id)) {
        this.removeSourceSafe(id);
        this.numericRasterApplied.delete(id);
      }
    }
    for (const [id, url] of wanted.entries()) {
      if (this.numericRasterApplied.get(id) === url && this.map.getSource(id)) continue;
      // 已在图上但 URL 不符（切会话 / style_id 变更）：addRasterTileSource
      // 的同 id 快路径会空转 —— 旧 URL 瓦片继续上屏。原地换 tiles 才会
      // 真正重载（MapLibre RasterTileSource.setTiles → load(force)）。
      const mounted = this.map.getSource(id) as
        { setTiles?: (tiles: string[]) => unknown } | undefined;
      if (mounted && typeof mounted.setTiles === "function") {
        mounted.setTiles([url]);
      } else {
        renderer.addRasterTileSource(this.map, id, url);
      }
      this.numericRasterApplied.set(id, url);
    }
  }

  constructor(map: MaplibreMap, options: MapSpecRuntimeOptions = {}) {
    this.map = map;
    resetTileMiss(map);
    this.onStyleRecovery = options.onStyleRecovery;
    // FE-3: wire the debouncer's FrameStats instrument to the dev/test counter
    // sink (was constructed with no options — findings E5).
    this.debouncer = new RenderDebouncer(map, {
      onFrameStats: (stats) => recordDebounceFrame(stats),
    });
    // ADR-0199（review P1-3）：场景地形降级披露 —— spec 声明了 scene.terrain
    // 时，其 raster-dem 源的瓦片加载失败（网络/端点 4xx/5xx）在这里捕获并
    // 登记为 `scene_terrain_unavailable` 证据（exporter 汇入导出披露）。
    // 没有 handler，地形失效只是 MapLibre 控制台错误 = 静默降级，违背
    // "绝不静默降级" 红线。每遍 reconcile 由 adapter 重建证据环，本源在
    // applyPatchDebounced 落定前后的错误都归属当时的 spec。
    // G3D01 D8：同一通道扩展到底图 raster 源（map-panel getMapStyle 合成
    // 的 `raster-tiles-{index}`）—— 断网/瓦片 401/403/429 时底图失效
    // 不再只是控制台错误，`scene_basemap_unavailable` 证据进入 observation/
    // 导出披露面（行动依据：切换可用 provider 或配置本地底图）。
    this.terrainErrorHandler = (e: unknown) => {
      if (this.disposed) return;
      const srcId = (e as { sourceId?: unknown } | null)?.sourceId;
      if (typeof srcId !== "string") return;
      const terrain = (this.appliedSpec as { scene?: { terrain?: { source?: unknown } } } | null)
        ?.scene?.terrain;
      if (terrain && terrain.source === srcId) {
        recordSceneEvidence("scene_terrain_unavailable", srcId);
        return;
      }
      if (/^raster-tiles-\d+$/.test(srcId)) {
        recordSceneEvidence("scene_basemap_unavailable", srcId);
        // MapLibre Tile errors carry tile.tileID.canonical, not a string id.
        // Keep the string fallback for older adapters; absent coordinates only count.
        const source = this.map.getSource?.(srcId);
        if (!source) return; // Ignore late errors from retired source generations.
        const tile = (e as { tile?: { id?: unknown; tileID?: { canonical?: { z?: unknown; x?: unknown; y?: unknown } } } } | null)?.tile;
        const canonical = tile?.tileID?.canonical;
        const coord = canonical && [canonical.z, canonical.x, canonical.y].every(
          (value) => typeof value === "number" && Number.isInteger(value) && value >= 0,
        ) ? `${canonical.z}/${canonical.x}/${canonical.y}` : typeof tile?.id === "string" ? tile.id : "";
        recordTileMiss(srcId, coord, this.map, source);
      }
    };
    // 最小 map 桩（测试/半销毁 map）可能没有事件面 —— 防御性挂载。
    try {
      (this.map as any)?.on?.("error", this.terrainErrorHandler);
    } catch { /* 事件面不可用 = 无披露通道（record-only 降级） */ }
    // 后至抹除的异步哨兵（idle 事件，非 styledata —— idle 在渲染批次结束后
    // 异步派发，addLayer 不会同步派 idle，因此没有重入递归面；r3 的 styledata
    // 监听崩溃即因同步重入）。reconcile 入口的哨兵只在有 React 触发时有效，
    // 而「apply 先于抹除完成」之后往往再没有触发 —— idle 是兜底自愈点：
    // 我以为挂着的业务层一个都不在 = 后至抹除 → 失效基准重挂一次。
    // 数据未到位的 ref-only 层不算抹除证据；自身 apply/排队/错误时不动作。
    this.idleWipeHandler = () => {
      if (this.disposed || this.currentApplyResolve || this.queuedPromise || this.pendingTimer) return;
      if (this.lastError) return;
      const spec = this.appliedSpec;
      if (!spec || !Array.isArray(spec.layers) || spec.layers.length === 0) return;
      if (!this.styleSpecReady()) return;
      if (this.anyAppliedLayerPresent(spec)) return;
      this.invalidateStyle();
      this.reconcile(spec);
    };
    try {
      (this.map as any)?.on?.("idle", this.idleWipeHandler);
    } catch { /* 事件面不可用时无兜底（reconcile 入口哨兵仍在） */ }
  }

  /**
   * 后至抹除探测（视觉闭环 QA Case 3 链式回放实测）：业务图层的 apply 若先于
   * 底图 setStyle 抹除完成，appliedSpec 与 memoized nextSpec 同对象，恒等早退
   * 会让被抹掉的图层永久丢失（appliedSpec 14 层 / 实际样式 0 层）。
   * 在**调用方发起 reconcile 时**探测哨兵层（而非监听 styledata —— 监听会
   * 在 addLayer 同步派事件时重入递归，r3 实测 Target crashed）。
   */
  /** appliedSpec 里至少一个层（或其子层）仍存在于当前样式 —— O(1) 早退。
   *  ref-only（数据未到位）的层不作抹除证据；全部不可判定时按「未抹除」
   *  处理（不猜、不自旋）。 */
  private anyAppliedLayerPresent(spec: MapSpec): boolean {
    if (typeof this.map?.getLayer !== "function") return true; // 无查询面不猜抹除
    let checkable = false;
    for (const layer of spec.layers) {
      const id = String(layer.id || "");
      if (!id) continue;
      if (layer.source && isRefOnlySource(spec.sources?.[layer.source])) continue;
      checkable = true;
      const candidates = [id, `${id}__fill`, `${id}__outline`, `${id}__point`, `${id}__line`, `${id}__circle`, `${id}-label`];
      for (const candidate of candidates) {
        try {
          if (this.map.getLayer(candidate)) return true;
        } catch { /* 半销毁 map：按不可判定处理，继续探测 */ }
      }
    }
    return !checkable;
  }

  /**
   * Invalidate the last-applied spec state (e.g. when base style changes).
   * Next reconcile will treat all sources/layers as new and re-apply them.
   */
  invalidateStyle(): void {
    resetTileMiss(this.map);
    // #459: invalidate any patch whose ops are still queued/running — its
    // completion marker checks this token before advancing appliedSpec.
    this.styleEpoch++;
    this.appliedSpec = null;
    // #462: setStyle dropped every layer without passing through any removal
    // site — drop the runtime's layer→source index and the renderer's
    // layer-id order registry for this map (next read re-seeds cold).
    this.layerSourceIndex.clear();
    this.sourceFeatureCounts.clear();
    // ac-05：label 子层同样被 setStyle 无截获清掉 —— 注册表一并作废。
    this.labelRegistrations.clear();
    // v1.6：表达面注册表同清（style wipe 后陈旧子层/簇配置记录会引发
    // 一次多余源重建 —— 与既有索引清理同款纪律）。
    this.repSublayersByLayer.clear();
    this.appliedClusterMaxZoom.clear();
    // #qa25（C2）：style wipe 后旧失败账本作废（下一次 reconcile 重记）。
    this.layerAddFailures.clear();
    renderer.clearStyleLayerIds(this.map);
    // FE-P3-5: a base-style change wipes every source WITHOUT going through
    // removeSourceSafe — prune the inline-GeoJSON registry so the viewport
    // refresher stops probing ids that no longer exist (never converged).
    renderer.unregisterAllGeoJsonSources();
  }

  /**
   * Renderer ABI 版本协商门（C11）：词表外版本 → 拒绝渲染（fail-safe ——
   * 静默渲染未知语义就是契约谎言），保留 last-good spec 并记录证据。
   * 已知版本/缺失 version 的存量 spec 零拷贝透传 —— 行为与此前逐位一致。
   * 判定与 headless compileMapSpec 同源（checkMapSpecVersion，S3 review
   * P2-1：两路径不得各说各话）。返回 null = 拒绝。
   */
  private gateSpecVersion(nextSpec: MapSpec): MapSpec | null {
    const verdict = checkMapSpecVersion(nextSpec);
    if (verdict.ok) return nextSpec;
    recordSceneEvidence(
      verdict.reason === "invalid_shape" ? "mapspec_version_invalid" : "mapspec_version_unsupported",
      verdict.version || "unknown",
    );
    this.lastError = `mapspec_${verdict.reason}`;
    return null;
  }

  /**
   * #1597 — "is the base style safe to mutate (addSource/addLayer)?"
   *
   * MapLibre v6 redefined `isStyleLoaded()`: it now delegates to
   * `Style.loaded()`, which additionally requires EVERY source tile-manager
   * and the image manager to be fully loaded (all in-view tiles `loaded`/
   * `errored`). In v5 it meant only "the style spec finished parsing".
   *
   * The app adds empty inline GeoJSON sources (`claude-annotations`,
   * `wb-sketch-src`) whose tile-managers never report loaded in v6, so
   * `isStyleLoaded()` stays false forever and every spec — including the
   * MVT vector-tile source the journey asserts on — is deferred until the
   * retry budget exhausts (`style_load_timeout`) and never applied.
   *
   * The gate we actually need is "the style spec loaded and is stable"
   * (v5 semantics), which is the style-load flag: true after the
   * `style.load` event, reset to false during a `setStyle` transition. We
   * read it directly (`style._loaded`) rather than `isStyleLoaded()`.
   * Slim test doubles that only implement the public `isStyleLoaded()` fall
   * back to it, preserving the existing stub contract.
   */
  private styleSpecReady(): boolean {
    const style = (this.map as { style?: { _loaded?: unknown } } | null)?.style;
    if (style && typeof style._loaded === "boolean") return style._loaded;
    // #1645：私有字段 style._loaded 缺席（MapLibre 大版移除/改名；或测试
    // 替身只实现公开 API）→ 兜底 isStyleLoaded()（v6 语义偏保守，见
    // #1597）。生产环境真 MapLibre 恒有 _loaded —— 一旦走到本路径即说明
    // 私有依赖漂移，spec 可能被无限推迟到 style_load_timeout 的旧缺陷。
    // 记一条 evidence + dev 告警（每实例一次），私有字段消失即可观测。
    if (!this.styleLoadedFallbackWarned) {
      this.styleLoadedFallbackWarned = true;
      recordSymbolLawEvidence("style-spec-ready-fallback", {
        has_style: !!style,
        fallback: "isStyleLoaded",
      });
      devOnly.warn(
        "[MapSpecRuntime] style._loaded 缺失，回退 isStyleLoaded()（MapLibre 私有字段漂移？）",
      );
    }
    return !!this.map.isStyleLoaded?.();
  }

  /**
   * Diff `nextSpec` against the last-applied spec and apply the minimal patch.
   * If the map style isn't loaded yet, schedules a retry (owning the loop that
   * was previously 3 React refs in map-panel.tsx).
   */
  reconcile(nextSpec: MapSpec, retryAttempt = 0): void {
    if (this.disposed || !this.map) return;
    if (this.appliedSpec === nextSpec) {
      if (this.anyAppliedLayerPresent(nextSpec)) return;
      // 同一 spec 对象但样式里一个业务层都不在了 = 后至 setStyle 抹除。
      // 失效基准后按全新 diff 重挂（而非恒等早退）。
      this.invalidateStyle();
    }
    const gated = this.gateSpecVersion(nextSpec);
    if (gated === null) return; // 版本协商失败：保 last-good，等新 spec

    // Defer until the base style is loaded. This mirrors map-panel.tsx:167-170
    // but the retry state lives here, not in React refs.
    if (!this.styleSpecReady()) {
      if (retryAttempt >= MAX_STYLE_RETRY_ATTEMPTS) {
        this.lastError = "style_load_timeout";
        this.armStyleRecovery(nextSpec);
        return;
      }
      if (this.pendingTimer) clearTimeout(this.pendingTimer);
      this.pendingTimer = setTimeout(() => {
        this.pendingTimer = null;
        this.reconcile(nextSpec, retryAttempt + 1);
      }, STYLE_RETRY_MS);
      return;
    }

    this.clearStyleRecovery();
    this.lastError = null;
    const patch = diffSpecs(this.appliedSpec, nextSpec);
    this.applyPatchDirect(patch, nextSpec);
  }

  /**
   * Async reconcile — worker-offloaded diff + frame-budgeted application.
   *
   * Same contract as `reconcile` (diff against last-applied → minimal patch),
   * but: the diff runs in a Web Worker when available (falling back to the
   * main thread), and the patch is applied through a RenderDebouncer so
   * MapLibre mutations are coalesced and time-sliced per rAF frame instead of
   * blocking the UI thread (ADR-0036 / issue #227).
   *
   * Requests are SERIALIZED (each chained after the previous one's ops have
   * actually executed). This is what makes the diff basis always equal the
   * map's real state: a rapid specB arriving before specA's ops ran must not
   * diff against a specA that the map never reflected (see applyPatchDebounced).
   *
   * Fire-and-forget from callers: `void rt.reconcileAsync(spec)`.
   * `flush()` drains pending operations synchronously (tests / screenshots).
   * The returned promise resolves once THIS request's ops have executed.
   */
  reconcileAsync(nextSpec: MapSpec): Promise<void> {
    if (this.disposed || !this.map) return Promise.resolve();
    // #1078(G-5): 等价门 —— composeLiveMapSpec 对输入未变的重复 compose
    // 返回同一对象（调用方 memo），对象身份即可判等（与同步路径同款），
    // 主线程不付内容哈希。但「同对象 + 样式里业务层全没」是后至抹除，
    // 必须失效基准重挂，不能按等价门早退（与同步 reconcile 同语义）。
    if (this.appliedSpec === nextSpec) {
      if (this.anyAppliedLayerPresent(nextSpec)) return Promise.resolve();
      this.invalidateStyle();
    }
    // C11：渲染 ABI 版本协商门与同步 reconcile 同款（fail-safe，
    // 保 last-good；证据环 + lastError 落定后直接返回）。
    if (this.gateSpecVersion(nextSpec) === null) return Promise.resolve();
    // 入队合并：尚未开始 diff 的排队请求被更新的 spec 直接替换（被超越的
    // 中间 spec 不需要 diff —— 应用它再应用后续等价于直接应用后续）。
    // 所有等待者共享同一 promise。
    if (this.queuedPromise) {
      this.queuedSpec = nextSpec;
      return this.queuedPromise;
    }
    const promise = this.reconcileTail
      .then(() => {
        const spec = this.queuedSpec ?? nextSpec;
        this.queuedSpec = null;
        this.queuedPromise = null;
        return this.processOne(spec, 0);
      })
      .catch((err) => {
        // #692：链内兜底 catch 仅供断链保护——生产静默（此前裸 console.warn
        // 是生产噪声），dev 下保留可诊断性。map-panel 侧挂在该链尾部的
        // .catch 因此可达性不变（本 catch 吞掉后链恢复 resolved）。
        // #1008：手工 NODE_ENV 门禁统一收敛到 devOnly（同文件一致）。
        devOnly.warn("[MapSpecRuntime] reconcileAsync error:", err);
      });
    this.queuedSpec = nextSpec;
    this.queuedPromise = promise;
    this.reconcileTail = promise;
    return promise;
  }

  /** G40：绑定资产预热（digest 寻址缓存；幂等，仅新 digest 触发拉取）。 */
  private async warmSymbolAssets(spec: MapSpec | null | undefined): Promise<void> {
    const layers = (spec?.layers ?? []) as Array<{ symbol_asset?: unknown }>;
    if (!layers.some((l) => l && typeof l.symbol_asset === "object" && l.symbol_asset)) {
      return;
    }
    const token = ++this.symbolAssetWarmToken;
    try {
      const { docs, missing } = await resolveLayerDocs(layers);
      if (token !== this.symbolAssetWarmToken || this.disposed) return; // S17 迟到防护
      for (const [digest, doc] of docs) this.symbolAssetDocs.set(digest, doc);
      for (const miss of missing) {
        recordSymbolLawEvidence("symbol-asset-unavailable", {
          reason: "doc_resolve_failed",
          detail: `${miss.digest.slice(0, 19)}: ${miss.reason}`,
        });
      }
    } catch (err) {
      devOnly.warn("[MapSpecRuntime] symbol asset warm failed:", err);
    }
  }

  private async processOne(nextSpec: MapSpec, retryAttempt: number): Promise<void> {
    if (this.disposed || !this.map) return;

    // Defer until the base style is loaded (mirrors the sync retry loop).
    if (!this.styleSpecReady()) {
      if (retryAttempt >= MAX_STYLE_RETRY_ATTEMPTS) {
        this.lastError = "style_load_timeout";
        this.armStyleRecovery(nextSpec);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, STYLE_RETRY_MS));
      if (this.disposed || !this.map) return;
      return this.processOne(nextSpec, retryAttempt + 1);
    }

    this.clearStyleRecovery();
    this.lastError = null;
    await this.warmSymbolAssets(nextSpec);
    const patch = await diffSpecsAsync(this.appliedSpec, nextSpec);
    if (this.disposed || !this.map) return;
    // Resolves when the patch's ops have actually run (last op = z-order).
    await this.applyPatchDebounced(patch, nextSpec);
  }

  /**
   * Synchronously drain all pending debounced operations (e.g. before unmount
   * or taking a screenshot). No-op when nothing is queued.
   */
  flush(): void {
    this.debouncer?.flush();
  }

  /**
   * Apply a SpecPatch immediately (synchronous path). Kept as the
   * correctness-preserving reference used by `reconcile()` and the sync
   * test suite; the debounced path enqueues the same operations in the same
   * strict order.
   */
  /**
   * v1.6（方向 5）：从 spec 重算「表达簇窗源表」—— 单消费者纪律与
   * compiler 预扫描同款（共享源不注入源级聚合，防兄弟层数据视图被改写）。
   * 两个 patch 入口（同步/异步）都在 diff 应用前刷新。
   */
  private refreshRepresentationClusterMap(spec: MapSpec | undefined | null): void {
    this.repClusterBySource.clear();
    if (!spec?.layers) return;
    const consumers = new Map<string, number>();
    for (const l of spec.layers) {
      // 仅标注覆盖层是几何层的投影，不是独立数据消费者；计入共享源会把
      // ref 挂载层的 point_cluster 误判成 shared-source 而降级。
      if (l.id.endsWith("__label_overlay")) continue;
      consumers.set(l.source, (consumers.get(l.source) ?? 0) + 1);
    }
    for (const l of spec.layers) {
      if (l.id.endsWith("__label_overlay")) continue;
      if (l.type !== "circle") continue;
      const src = spec.sources?.[l.source];
      if (src?.type !== "geojson") continue;
      if ((consumers.get(l.source) ?? 0) !== 1) continue;
      const plan = resolveRepresentationPlan(l);
      if (!plan?.nonTrivial || !plan.hasCluster) continue;
      const win = plan.windows.find((w) => w.mode === "point_cluster");
      if (win) {
        this.repClusterBySource.set(
          l.source, Math.max(this.repClusterBySource.get(l.source) ?? 0, win.maxZoom),
        );
      }
    }
  }

  private applyPatchDirect(patch: SpecPatch, nextSpec: MapSpec): void {
    this.refreshRepresentationClusterMap(nextSpec);
    // #459（#1220 C-9）：与 applyPatchDebounced 同款 ref-only 源跳过 ——
    // 同步 reconcile（style 恢复窗口）此前对 {ref_id} 占位源直接
    // addLayerSafe，MapLibre 报 "source not found" → lastError 污染、
    // appliedSpec 停留在旧世代。数据到达后的下一次 diff 补挂载。
    const pendingRefSources = new Set<string>();
    for (const layer of nextSpec.layers) {
      if (layer.source && isRefOnlySource(nextSpec.sources?.[layer.source])) {
        pendingRefSources.add(layer.source);
      }
    }

    // --- layers (remove + recompile may free sources) ---
    // ac-05（ADR-0154）：label-only recompile（换标注字段/策略）走快路径
    // —— 只替换 `${id}-label` 子层，主层不 remove/add（运行时事件计数
    // 契约：局部突变不重建图层）。
    const labelOnlyIds = new Set<string>();
    const prevLayers = this.appliedSpec?.layers;
    for (const change of patch.layers) {
      if (change.kind === "remove") {
        this.removeLayerSafe(change.id);
      } else if (change.kind === "recompile") {
        const prev = prevLayers?.find((l) => l.id === change.id);
        if (prev && change.next && labelOnlyLayerChange(prev, change.next)) {
          labelOnlyIds.add(change.id);
          this.applyLabelOnlySafe(change.next, nextSpec);
          continue;
        }
        // Q3 fallback: remove + re-add rather than diffing individual paint props.
        this.removeLayerSafe(change.id);
      }
      // `add` is handled below, after sources are ready.
      // `filter` (Runtime V4 fast path) is applied below via setFilter — no
      // remove/add churn, source untouched, z-order untouched.
    }

    // --- sources ---
    for (const change of patch.sources) {
      if (change.kind === "remove") {
        this.removeSourceSafe(change.id);
      } else if ((change.kind === "add" || change.kind === "update") && change.next) {
        if (pendingRefSources.has(change.id)) continue;
        // add/update both route through the idempotent renderer helpers (they
        // carry the F28/F31 cache logic). Tile-URL sources carry no cache state
        // and addRasterTileSource is itself idempotent.
        this.applySource(change.id, change.next, change.kind === "update");
      }
    }

    // G20：在层挂载前同步派生数值栅格源（删除/替换同源旧 URL）。
    this.syncNumericRasterSources(nextSpec);

    // --- layers (add + recompile re-add) ---
    for (const change of patch.layers) {
      if ((change.kind === "add" || change.kind === "recompile") && change.next) {
        if (pendingRefSources.has(change.next.source)) continue;
        // label-only 快路径已在上面的循环处理（主层不动）。
        if (labelOnlyIds.has(change.id)) continue;
        this.addLayerSafe(change.next, nextSpec);
      }
    }

    // --- AC-06 P3 property patches: paint/layout via setters, zero churn ---
    // review round-2：pending ref 源同样跳过 —— 层未挂载时 paint/layout patch
    // 会走 layer-absent fallback 的 addLayerSafe，对 {ref_id} 占位源报错并
    // 每次 reconcile 白烧 fallback 计数（数据到达后的 source:update +
    // recompile diff 已负责补挂载）。
    for (const change of patch.layers) {
      if (change.kind === "paint" && change.next) {
        if (pendingRefSources.has(change.next.source)) continue;
        this.applyPaintPatchSafe(change.next);
      }
    }
    for (const change of patch.layers) {
      if (change.kind === "layout" && change.next) {
        if (pendingRefSources.has(change.next.source)) continue;
        this.applyLayoutPatchSafe(change.next);
      }
    }

    // --- filters (V4 fast path): setFilter only, after layers exist ---
    for (const change of patch.layers) {
      if (change.kind === "filter" && change.next) {
        // review 复核：透传完整 change.next —— 同 patch 内 paint/layout 先行
        // 回落已用新定义重建，此处再从 appliedSpec（尚未前进）合成会回退
        // paint/layout 且造成 diff 基准与地图永久分歧。
        this.applyFilterSafe(change.id, change.next.filter, change.next);
      }
    }

    // --- z-order: re-sync when layers were modified OR the order changed ---
    // The order half is #375: diffSpecs never reports a pure reordering (empty
    // layer patch), so without this gate the drag-reorder in the Layers tab was
    // a silent visual no-op. The joined-key comparison is cheap and skips
    // unchanged orders, preserving fa108d3's no-op work-count contract.
    const orderedIds = nextSpec.layers.map((l) => l.id);
    const orderKey = orderedIds.join("\u0000");
    // V4 review：filter-only 变化不改结构/顺序 —— 不重跑全量 z 同步
    // （选择翻转是最高频路径；z-order 幂等但白费）。
    // AC-06 P3：paint/layout 属性 patch 同样零结构变化 —— 不触发 z 同步；
    // 但 fallback re-add 是结构变化（review R2），强制重同步。
    const forceZSync = this.zSyncForcedByFallback;
    this.zSyncForcedByFallback = false;
    if (this.hasStructuralLayerChange(patch) || forceZSync || orderKey !== this.lastLayerOrderKey) {
      renderer.syncLayerZOrder(this.map, "", orderedIds);
      this.lastLayerOrderKey = orderKey;
    }

    if (!this.lastError) this.appliedSpec = nextSpec;
  }

  /** 结构性层变化 = add/remove/recompile（paint/layout/filter 是零churn patch）。
   * ac-05：label-only recompile 不算结构 —— 主层不动，z-order 免重跑。 */
  private hasStructuralLayerChange(patch: SpecPatch): boolean {
    const prevLayers = this.appliedSpec?.layers;
    return patch.layers.some((c) => {
      if (c.kind === "filter" || c.kind === "paint" || c.kind === "layout") return false;
      if (c.kind === "recompile" && prevLayers && c.next) {
        const prev = prevLayers.find((l) => l.id === c.id);
        if (prev && labelOnlyLayerChange(prev, c.next)) return false;
      }
      return true;
    });
  }

  /**
   * AC-06 P3: apply a paint-only layer change via map.setPaintProperty.
   *
   * The native paint dicts of prev/next are diffed (via the dialect bridge, so
   * canonical and native producer dialects behave identically) and only the
   * changed targets are pushed — a color tweak costs N setPaintProperty calls
   * and ZERO remove/add (改色零闪烁). Failures fall back to the recompile
   * safety net (§0.5: 回落 recompile + 降级计数 + evidence) so convergence is
   * never lost: a structurally rejected expression re-adds the layer with the
   * exact spec paint instead of leaving a half-patched surface.
   */
  private applyPaintPatchSafe(next: MapSpecLayer): void {
    const id = next.id;
    // v1.6（方向 5，Subagent B #4）：表达计划的层 paint/layout 走增量
    // setPaintProperty 会让克隆子层（__rep*）与主层漂移 —— 计划层一律
    // 回落整层 recompile（子层随 addLayerSafe 重建；§0.5 回落纪律）。
    if (resolveRepresentationPlan(next)?.nonTrivial) {
      this.removeLayerSafe(id);
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", { channel: "paint", reason: "representation-plan" }, id);
      return;
    }
    if (!this.map.getLayer(id)) {
      // 层不在图上（pending ref 源或 style 被换）→ 直接走 add 收敛。
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", { channel: "paint", reason: "layer-absent" }, id);
      return;
    }
    const nextPaint = toMapLibrePaint(next, {
      featureCount: this.sourceFeatureCounts.get(next.source),
    });
    const prevLayer = this.appliedSpec?.layers.find((l) => l.id === id);
    const prevPaint = prevLayer
      ? toMapLibrePaint(prevLayer, {
          featureCount: this.sourceFeatureCounts.get(prevLayer.source),
        })
      : {};
    const targets = new Set([...Object.keys(prevPaint), ...Object.keys(nextPaint)]);
    try {
      let applied = 0;
      for (const key of targets) {
        const nextVal = nextPaint[key];
        const prevVal = prevPaint[key];
        if (isDeepEqual(prevVal, nextVal)) continue;
        this.map.setPaintProperty(id, key as never, (nextVal ?? null) as never);
        applied += 1;
      }
      if (applied > 0) recordPaintPatch();
    } catch (err) {
      devOnly.warn(`[MapSpecRuntime] paint patch failed for ${id}, falling back to recompile:`, err);
      this.removeLayerSafe(id);
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", {
        channel: "paint",
        reason: "setPaintProperty-rejected",
      }, id);
    }
  }

  /**
   * AC-06 P3: apply a layout-only layer change via map.setLayoutProperty.
   * Same fallback discipline as {@link applyPaintPatchSafe}.
   */
  private applyLayoutPatchSafe(next: MapSpecLayer): void {
    const id = next.id;
    // v1.6：同 applyPaintPatchSafe —— 计划层的 layout 增量（含用户显隐）
    // 回落整层 recompile，主层与表达子层的 visibility 联动由重建保证
    // （hidden-by-user 不被 scale 子层复活）。
    if (resolveRepresentationPlan(next)?.nonTrivial) {
      this.removeLayerSafe(id);
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", { channel: "layout", reason: "representation-plan" }, id);
      return;
    }
    if (!this.map.getLayer(id)) {
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", { channel: "layout", reason: "layer-absent" }, id);
      return;
    }
    const nextLayout = (next.layout ?? {}) as Record<string, unknown>;
    const prevLayer = this.appliedSpec?.layers.find((l) => l.id === id);
    const prevLayout = (prevLayer?.layout ?? {}) as Record<string, unknown>;
    const targets = new Set([...Object.keys(prevLayout), ...Object.keys(nextLayout)]);
    try {
      let applied = 0;
      for (const key of targets) {
        const nextVal = nextLayout[key];
        const prevVal = prevLayout[key];
        if (isDeepEqual(prevVal, nextVal)) continue;
        this.map.setLayoutProperty(id, key as never, (nextVal ?? null) as never);
        applied += 1;
      }
      if (applied > 0) recordLayoutPatch();
    } catch (err) {
      devOnly.warn(`[MapSpecRuntime] layout patch failed for ${id}, falling back to recompile:`, err);
      this.removeLayerSafe(id);
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", {
        channel: "layout",
        reason: "setLayoutProperty-rejected",
      }, id);
    }
  }

  /**
   * Enqueue a SpecPatch as coalesced, frame-budgeted render operations.
   * Ordering mirrors applyPatchDirect exactly (layers-remove → sources →
   * layers-add → z-order), all high priority so the sequence within a frame
   * is preserved — MapLibre requires a layer's source to exist first.
   *
   * `appliedSpec` is updated only when the LAST op of this patch has actually
   * executed (the z-order op, always enqueued last with a UNIQUE id so the
   * debouncer never coalesces two patches' completion markers). Updating it at
   * enqueue time was a correctness bug: the debouncer coalesces ops by id, so
   * a rapid second reconcile could merge `source:apply:S` and drop the first
   * patch's layer add — while appliedSpec already claimed the map reflected
   * the second spec. The diff basis then permanently diverged from the map.
   *
   * Resolves once the patch's ops have run (or immediately if disposed).
   */
  private applyPatchDebounced(patch: SpecPatch, nextSpec: MapSpec): Promise<void> {
    this.refreshRepresentationClusterMap(nextSpec);
    // FIX-3-6: a worker error/timeout resolves as the EMPTY patch, which is
    // content-identical to a genuine no-op diff — but a failed diff is NOT a
    // proof of equality, so the map never received `nextSpec`'s layers.
    // Advancing appliedSpec here would make interactive ids claim layers that
    // don't exist (the runtime's id registry derives from appliedSpec). When
    // the worker-bridge flags a failure, skip advancement, clear the flag and
    // resolve so the serialized reconcile chain keeps flowing (the caller's
    // style-scan fallback then yields correct ids from the live map).
    if (
      patch.sources.length === 0 &&
      patch.layers.length === 0 &&
      consumeDiffLastFailed(patch)
    ) {
      return Promise.resolve();
    }

    const ops: RenderOperation[] = [];

    // 数据 ref 尚未解析的源（后端直写 MapSpec 的 {ref_id} 源，payload 由
    // ref-source-resolver / HUD 异步补齐）此刻无法上地图：跳过其源应用与
    // 依赖图层的 add/recompile，不触发 MapLibre 的 "source not found" 报错，
    // 也不污染 lastError（#459：lastError 会阻断 appliedSpec 前进）。数据
    // 到达后的下一次 diff 会以 source:update + layer:recompile 补挂载。
    const pendingRefSources = new Set<string>();
    for (const layer of nextSpec.layers) {
      if (layer.source && isRefOnlySource(nextSpec.sources?.[layer.source])) {
        pendingRefSources.add(layer.source);
      }
    }

    // ac-05（ADR-0154）：label-only recompile 的入队版快路径 —— 与同步
    // 路径同判据；只入队一个 label 子层替换 op，主层 remove/add 不入队。
    const prevLayers = this.appliedSpec?.layers;
    const labelOnlyIds = new Set<string>();
    for (const change of patch.layers) {
      if (change.kind === "recompile" && change.next) {
        const prev = prevLayers?.find((l) => l.id === change.id);
        if (prev && labelOnlyLayerChange(prev, change.next)) labelOnlyIds.add(change.id);
      }
    }

    for (const change of patch.layers) {
      if (change.kind === "remove" || (change.kind === "recompile" && !labelOnlyIds.has(change.id))) {
        ops.push({
          id: `layer:remove:${change.id}`,
          type: "REMOVE_LAYER",
          priority: "high",
          execute: () => this.removeLayerSafe(change.id),
        });
      }
    }

    for (const change of patch.sources) {
      if (change.kind === "remove") {
        ops.push({
          id: `source:remove:${change.id}`,
          type: "REMOVE_LAYER",
          priority: "high",
          execute: () => this.removeSourceSafe(change.id),
        });
      } else if ((change.kind === "add" || change.kind === "update") && change.next) {
        if (pendingRefSources.has(change.id)) continue;
        const next = change.next;
        ops.push({
          id: `source:apply:${change.id}`,
          type: "UPDATE_GEOJSON",
          priority: "high",
          execute: () => this.applySource(change.id, next, change.kind === "update"),
        });
      }
    }

    // G20：派生源同步必须排在层 add 之前（严格保序的 debouncer 队列）。
    // 只有真实存在数值栅格层时才入队 —— 否则会给每个 no-op reconcile
    // 凭空加一个 render op，破坏既有 perf 计数契约。
    if (this.hasNumericRasterLayers(nextSpec) || this.numericRasterApplied.size > 0) {
      ops.push({
        id: "raster:numeric:sync",
        type: "UPDATE_GEOJSON",
        priority: "high",
        execute: () => this.syncNumericRasterSources(nextSpec),
      });
    }

    for (const change of patch.layers) {
      if ((change.kind === "add" || change.kind === "recompile") && change.next) {
        if (pendingRefSources.has(change.next.source)) continue;
        const next = change.next;
        if (change.kind === "recompile" && labelOnlyIds.has(change.id)) {
          ops.push({
            id: `layer:label:${change.id}`,
            type: "ADD_LAYER",
            priority: "high",
            execute: () => this.applyLabelOnlySafe(next, nextSpec),
          });
          continue;
        }
        ops.push({
          id: `layer:add:${change.id}`,
          type: "ADD_LAYER",
          priority: "high",
          execute: () => this.addLayerSafe(next, nextSpec),
        });
      }
    }

    // V4 filter fast path: setFilter after add/recompile ops are enqueued
    // (same-frame ordering preserved — all high priority, FIFO within frame).
    // Op id reuses `layer:add:${id}` discipline but with its own prefix so a
    // rapid selection flip coalesces by layer (only the latest filter runs).
    // AC-06 P3: paint/layout property patches ride the same pattern — a rapid
    // color tweak coalesces by layer, only the latest patch runs, and no
    // remove/add op is ever enqueued for a paint/layout-only change.
    for (const change of patch.layers) {
      if (change.kind === "paint" && change.next) {
        // review round-2：pending ref 源跳过（与 add/recompile 同款 guard）——
        // 层未挂载时 paint patch 的 layer-absent fallback 会对 {ref_id}
        // 占位源 addLayerSafe 报错并每次 reconcile 白烧 fallback 计数。
        if (pendingRefSources.has(change.next.source)) continue;
        const next = change.next;
        ops.push({
          id: `layer:paint:${change.id}`,
          type: "UPDATE_GEOJSON",
          priority: "high",
          execute: () => this.applyPaintPatchSafe(next),
        });
      }
    }
    for (const change of patch.layers) {
      if (change.kind === "layout" && change.next) {
        if (pendingRefSources.has(change.next.source)) continue;
        const next = change.next;
        ops.push({
          id: `layer:layout:${change.id}`,
          type: "UPDATE_GEOJSON",
          priority: "high",
          execute: () => this.applyLayoutPatchSafe(next),
        });
      }
    }
    for (const change of patch.layers) {
      if (change.kind === "filter" && change.next) {
        const nextFilter = change.next.filter;
        const nextLayer = change.next;
        ops.push({
          id: `layer:filter:${change.id}`,
          type: "UPDATE_GEOJSON",
          priority: "high",
          execute: () => this.applyFilterSafe(change.id, nextFilter, nextLayer),
        });
      }
    }

    const orderedIds = nextSpec.layers.map((l) => l.id);
    // #375: same order-key gate as applyPatchDirect — computed at enqueue time,
    // compared against the last EXECUTED order at op-run time (queued patches
    // run sequentially, so each comparison sees the previous patch's outcome).
    const orderKey = orderedIds.join("\u0000");
    // #459: generation token captured at enqueue. setStyle → invalidateStyle()
    // bumps it; a patch whose ops execute after a wipe must not be recorded as
    // applied (the map no longer reflects whatever subset of it had run).
    const epochAtEnqueue = this.styleEpoch;
    const zorderId = `zorder:sync:${++this.applySeq}`; // unique per patch — never coalesced
    ops.push({
      id: zorderId,
      type: "SET_STYLE",
      priority: "high",
      execute: () => {
        // fallback re-add（review R2）与结构变化同权：强制 z 重同步。
        const forceZSync = this.zSyncForcedByFallback;
        this.zSyncForcedByFallback = false;
        if (this.hasStructuralLayerChange(patch) || forceZSync || orderKey !== this.lastLayerOrderKey) {
          renderer.syncLayerZOrder(this.map, "", orderedIds);
          this.lastLayerOrderKey = orderKey;
        }
        // All ops of this patch have now run (z-order is enqueued last in the
        // high-priority FIFO). appliedSpec may now legitimately equal the map —
        // UNLESS the style was invalidated since enqueue (#459): the patch ran
        // across a setStyle wipe, so claiming it applied would resurrect a
        // pre-wipe basis and the recovery reconcile would diff to an empty
        // patch, leaving wiped layers gone forever.
        if (!this.lastError && epochAtEnqueue === this.styleEpoch) {
          this.appliedSpec = nextSpec;
        }
        const resolve = this.currentApplyResolve;
        this.currentApplyResolve = null;
        if (resolve) resolve();
      },
    });

    return new Promise<void>((resolve) => {
      this.currentApplyResolve = resolve;
      for (const op of ops) {
        this.debouncer?.enqueue(op);
      }
      // No debouncer (already disposed) → ops never run; release immediately.
      if (!this.debouncer) {
        this.currentApplyResolve = null;
        resolve();
      }
    });
  }

  getAppliedSpec(): MapSpec | null {
    return this.appliedSpec;
  }

  /**
   * #qa25（C2/C1）：addLayer 逐层失败账本（有界快照；id → 错误摘要）。
   * 观察层（runtime-evidence 物化对账）与宿主据此获得 typed 缺层原因，
   * 不再静默无渲染。成功重挂载即除名；dispose 后为空。
   */
  getLayerAddFailures(): Record<string, string> {
    const out: Record<string, string> = {};
    let n = 0;
    for (const [id, detail] of this.layerAddFailures) {
      if (n++ >= 32) break; // 有界：观察面上限 32 条
      out[id] = detail;
    }
    return out;
  }

  /** Last bounded reconciliation failure, for structured runtime evidence. */
  getLastError(): string | null {
    return this.lastError;
  }

  /**
   * ADR-0225（Goal 03）：basemap style 代次（invalidateStyle/setStyle 递增；
   * #459 generation token）。ACK work echo 携带 apply 时刻的 epoch ——
   * basemap wipe 后复活旧 appliedSpec 的风险变成可审计证据（两份 ACK 的
   * epoch 不同 = 中间发生过 style 重建）。
   */
  getStyleEpoch(): number {
    return this.styleEpoch;
  }

  /**
   * True while a debounced patch's ops are enqueued but not all executed yet.
   * During that window the map may be in a partially-patched state that
   * `appliedSpec` cannot describe (appliedSpec advances only on the final
   * z-order op). Interactive-id derivation (FE-3) falls back to scanning the
   * live style while this is true.
   */
  isPatchInFlight(): boolean {
    return this.currentApplyResolve !== null;
  }

  /** idle 事件的后至抹除哨兵（异步派发，无重入面）。 */
  private idleWipeHandler: (() => void) | null = null;

  dispose(): void {
    // G40：释放本实例的资产图像引用（末位引用才 removeImage，S16）。
    if (this.map) { try { releaseMap(this.map); } catch { /* map 可能已销毁 */ } }
    resetTileMiss(this.map);
    this.disposed = true;
    if (this.pendingTimer) {
      clearTimeout(this.pendingTimer);
      this.pendingTimer = null;
    }
    this.clearStyleRecovery();
    if (this.idleWipeHandler) {
      try {
        (this.map as any)?.off?.("idle", this.idleWipeHandler);
      } catch { /* map 已半销毁时忽略 */ }
      this.idleWipeHandler = null;
    }
    // #1309：对称解绑 zoomend，避免同 map 重建 runtime 时滞留已 dispose 实例
    if (this.zoomEndHandler) {
      try {
        (this.map as any)?.off?.("zoomend", this.zoomEndHandler);
      } catch { /* map 已半销毁时忽略 */ }
      this.zoomEndHandler = null;
      this.zoomHooked = false;
    }
    if (this.calloutMoveHandler) {
      try {
        (this.map as any)?.off?.("moveend", this.calloutMoveHandler);
      } catch { /* map 已半销毁时忽略 */ }
      this.calloutMoveHandler = null;
    }
    this.calloutMoveHooked = false;
    this.labelRegistrations.clear();
    // ADR-0199：对称解绑场景地形错误监听（同 #1309 语义 —— 防滞留 handler）。
    if (this.terrainErrorHandler) {
      try {
        (this.map as any)?.off?.("error", this.terrainErrorHandler);
      } catch { /* map 已半销毁时忽略 */ }
      this.terrainErrorHandler = null;
    }
    this.debouncer?.dispose();
    this.debouncer = null;
    // FE-01: the worker-bridge keeps its module worker warm for
    // DIFF_WORKER_IDLE_MS after the last diff. When the runtime (and thus the
    // map) is being torn down, tear the warm worker down immediately rather
    // than letting it idle until the timeout.
    disposeWorker();
    // Release any in-flight apply: its ops were just dropped from the queue,
    // so the z-order completion marker will never run.
    const resolve = this.currentApplyResolve;
    this.currentApplyResolve = null;
    if (resolve) resolve();
    // dispose 后 runtime 不可再用（disposed 标志守卫全部入口）；置空断开
    // Map 强引用防泄漏——类型边界处显式断言（#1009）。
    this.map = null as unknown as MaplibreMap;
    this.appliedSpec = null;
  }

  // ---- source/layer application helpers ----

  private armStyleRecovery(nextSpec: MapSpec): void {
    this.pendingRecoverySpec = nextSpec;
    if (
      this.styleRecoveryHandler
      || typeof this.map?.on !== "function"
      || typeof this.map?.off !== "function"
    ) return;
    this.styleRecoveryHandler = () => {
      if (this.disposed || !this.styleSpecReady()) return;
      const pending = this.pendingRecoverySpec;
      this.clearStyleRecovery();
      if (!pending) return;
      this.reconcile(pending);
      this.onStyleRecovery?.();
    };
    this.map.on("styledata", this.styleRecoveryHandler);
  }

  private clearStyleRecovery(): void {
    if (this.styleRecoveryHandler && typeof this.map?.off === "function") {
      this.map.off("styledata", this.styleRecoveryHandler);
    }
    this.styleRecoveryHandler = null;
    this.pendingRecoverySpec = null;
  }

  /**
   * Current map viewport as [west, south, east, north], or undefined when the
   * map has no bounds yet (style not loaded / stub map without getBounds).
   */
  private currentViewport(): import("@/lib/map-kit/renderer").ViewportBBox | undefined {
    const b = this.map?.getBounds?.();
    if (!b || typeof b.getWest !== "function") return undefined;
    return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
  }

  /**
   * Translate a MapSpecSource into the MapLibre call. Reuses the existing
   * renderer helpers so F28 (image cache-buster) and F31 (geojson ref-cache)
   * optimizations are preserved exactly.
   */
  private applySource(id: string, source: MapSpecSource, replaceExisting = false): void {
    // G20：原始 numeric_raster 源不是 MapLibre 源；派生 tile 源由
    // syncNumericRasterSources 统一挂载（每层独立 style_id）。
    if (source.type === "numeric_raster") return;
    // AC-06 P1：记录 inline 要素数 —— 符号律兜底（paint-bridge）与密度
    // 观测都从这里取数。
    const features = (source as { inlineData?: { features?: unknown[] } }).inlineData?.features;
    if (Array.isArray(features)) {
      this.sourceFeatureCounts.set(id, features.length);
    } else {
      this.sourceFeatureCounts.delete(id);
    }
    const existingSource = this.map.getSource(id) as { type?: string } | undefined;
    if (source.type === 'model3d') {
      // v1.7（G3D02）：model3d 不是 MapLibre style source —— 挂载/调度/
      // dispose 由 map-kit/scene3d 管理器全权负责（map-panel scene effect
      // 与 reconcile.then 同步驱动）。此处仅登记数据面存在（applied spec
      // 的 sources 供 ACK per-source 对账消费），绝不 addSource。
      return;
    }
    if (existingSource && (replaceExisting || existingSource.type !== source.type)) {
      // The reconciler has already scheduled every dependent layer for
      // recompile. Replace the definition instead of relying on renderer
      // helpers whose same-type fast paths deliberately no-op tile/image URL
      // changes.
      this.removeSourceSafe(id);
      if (this.map.getSource(id)) {
        this.lastError = `replace_source_failed:${id}`;
        return;
      }
    }
    if (source.type === "raster") {
      // Raster image source (HeatmapRasterSource path).
      renderer.addImageSource(
        this.map,
        id,
        source.imageRef,
        boundsToImageCorners(source.bounds),
      );
    } else if (source.type === "vector") {
      // Data Plane: MVT 矢量瓦片源（大 POI 图层显示路径）。
      renderer.addVectorTileSource(this.map, id, source.tiles, source.minzoom, source.maxzoom);
    } else if (source.type === "raster-dem") {
      // AC-06 P4 (ADR-0155)：hillshade 的数据面。无缓存态（不构成热点），
      // 幂等直挂。
      if (!this.map.getSource(id)) {
        this.map.addSource(id, {
          type: "raster-dem",
          url: source.url,
          ...(source.tileSize !== undefined ? { tileSize: source.tileSize } : {}),
          ...(source.encoding !== undefined ? { encoding: source.encoding } : {}),
        } as never);
      }
    } else if (source.inlineData) {
      // Phase 8: pass the current viewport so large inline FeatureCollections
      // are trimmed to the visible area at apply time (further re-filtering
      // happens on move via map-panel's refreshGeoJsonSourcesByViewport).
      // v1.6（方向 5）：表达簇窗源带 cluster 配置创建；已存在但缺配的源
      // 必须重建（MapLibre 不支持原地改 cluster —— 上方的 replaceExisting
      // 分支已先 removeSourceSafe，此处直接带配重建）。
      const repClusterMax = this.repClusterBySource.get(id);
      if (repClusterMax !== undefined) {
        const existing = this.map.getSource(id);
        if (existing && !this.appliedClusterMaxZoom.has(id)) {
          this.removeSourceSafe(id);
          if (this.map.getSource(id)) {
            this.lastError = `replace_source_failed:${id}`;
            return;
          }
        }
        this.appliedClusterMaxZoom.set(id, Math.round(repClusterMax));
        renderer.addGeoJsonSource(this.map, id, source.inlineData, {
          viewport: this.currentViewport(),
          cluster: { maxZoom: Math.round(repClusterMax) },
        });
      } else {
        this.appliedClusterMaxZoom.delete(id);
        renderer.addGeoJsonSource(this.map, id, source.inlineData, {
          viewport: this.currentViewport(),
        });
      }
    } else {
      const tileUrl = source.url || source.dataPath;
      if (tileUrl) {
        // Tile URL source (raster/tile layer). The adapter emits this shape for
        // string-sourced layers. addRasterTileSource is idempotent (no-op if exists).
        renderer.addRasterTileSource(this.map, id, tileUrl);
      }
    }
    // else: nothing to apply (empty fallback source already added? skip).
  }

  private addLayerSafe(layer: MapSpecLayer, spec?: MapSpec): void {
    // MapSpecLayer is already shaped close to a MapLibre layer spec. We pass it
    // through with only the fields MapLibre expects. Paint goes through the
    // dialect bridge: backend-authored layers carry canonical short keys
    // (`color`/`radius`/…) while the adapter emits MapLibre-native keys —
    // MapLibre rejects the former as unknown properties.
    // AC-06 P4: background 层无数据面 —— 省略 source 键（MapLibre 契约）。
    // AC-06 P1: 要素数已知时 paint-bridge 对缺失的符号键做符号律兜底。
    // C11 v1.5: 显隐/zoom 走 carto-ir 单一裁决面 —— authored `visible:false`
    // （此前无渲染消费的契约漂移）折算为 layout.visibility 初值；
    // visibility.min_zoom/max_zoom + 门控 hint 编译为层级 minzoom/maxzoom。
    const vis = resolveLayerVisibility(layer);
    if (vis.invalidLayoutVisibility !== undefined) {
      // S3 review P2-4b：词表外 layout.visibility 旧路径 MapLibre 响亮失败，
      // 现折算为裁决值 —— 折算必须留痕（fail-loud 纪律）。
      recordSymbolLawEvidence("layout-visibility-invalid", {
        got: String(vis.invalidLayoutVisibility),
        resolved: vis.visibility,
      }, layer.id);
    }
    // v1.6（方向 5）：显式表达窗口计划 —— 首窗决定主层型/门；簇窗激活
    // 源级聚合 + 簇三子层（addRepresentationSublayersSafe）；无 raw 窗的
    // 计划主层退化为身份锚（恒空门 minzoom=24 —— HUD/z-order/显隐级联
    // 的 id 锚点，evidence 披露）。
    const repPlan = layer.representation ? resolveRepresentationPlan(layer) : null;
    const planEffective = !!repPlan?.nonTrivial;
    // v1.6 源级聚合配置对齐（review P1-1/P1-2 对称修复）：源定义本身不变、
    // 只有表达计划的簇窗出现/移除时（representation 键变化 → layer
    // recompile，不产生 source patch —— applySource 永不被触发），在
    // addLayerSafe 内显式对齐源配置：
    // - 计划需要聚簇而源未带配 → removeSource+addSource 重建带配（加配向；
    //   缺失时簇窗 zoom 段整层空白 —— 簇 filter 在未聚簇源上恒空）；
    // - 计划移除而源带配 → 拆配重建（ghost config —— 无 filter 层会把聚簇
    //   伪要素当普通点渲染）。
    // 同源兄弟层在源重建后逐一重挂（与 diff 驱动的重挂同款）。
    if (spec && this.map.getSource(layer.source)) {
      const srcDef = spec.sources?.[layer.source];
      const wantMaxZoom = this.repClusterBySource.get(layer.source);
      const wantsCluster = planEffective
        && repPlan!.hasCluster
        && wantMaxZoom !== undefined;
      const appliedMaxZoom = this.appliedClusterMaxZoom.get(layer.source);
      // 对齐谓词含**值**比对（review 复核）：终点变更（如 11→14）同样
      // 触发重建 —— 只比布尔会留 [11,14) 段簇 filter 恒空的空白带。
      const clusterConfigAligned = wantsCluster
        ? appliedMaxZoom !== undefined && appliedMaxZoom === Math.round(wantMaxZoom!)
        : appliedMaxZoom === undefined;
      if (srcDef && srcDef.type === "geojson" && !clusterConfigAligned) {
        this.applySource(layer.source, srcDef, true);
        for (const l of spec.layers ?? []) {
          if (l.source === layer.source && l.id !== layer.id && !this.map.getLayer(l.id)) {
            this.addLayerSafe(l, spec);
          }
        }
      }
    }
    // #1726 项 1：主层「型」与「门」同源 —— 型改写按承载主门的 raw 首窗
    // mode 判定（与下方 planGate 的 rawWindowsOf(repPlan!)[0] 同一窗口），
    // 而非 normalized 首窗。否则首窗 visual_heatmap + 后续 raw 窗时，raw
    // 窗被上屏成 heatmap（型/门来源不同窗）。无 raw 窗时主层退化为身份
    // 锚，按 normalized 首窗改写（恒空门内型不改变渲染结果）。
    const planMainMode = planEffective
      ? (rawWindowsOf(repPlan!)[0] ?? repPlan!.windows[0]).mode
      : null;
    const featureCount = this.sourceFeatureCounts.get(layer.source);
    const rewriteCircleAsHeatmap = planEffective
      && planMainMode === "visual_heatmap"
      && layer.type === "circle";
    const nativePaint = toMapLibrePaint(layer, {
      featureCount,
      // circle 主层默认不能带 heatmap-*；仅在确定改写为 heatmap 时透出，
      // 与 headless compiler 的 heatmapNativePaint 收纳口径一致。
      includeHeatmapKeys: rewriteCircleAsHeatmap,
    });
    let baseType: string = layer.type;
    let basePaint: Record<string, unknown> = nativePaint;
    if (rewriteCircleAsHeatmap) {
      baseType = "heatmap";
      basePaint = heatmapOnlyPaint(nativePaint, featureCount);
    }
    // G40：符号资产绑定投影（点符号 → symbol/icon-*；面纹理 →
    // fill-pattern）。资产缺席/注册失败 → 跳层 + evidence（不画默认圆）。
    const g40Binding = (layer as any).symbol_asset;
    let g40TypeOverride: string | null = null;
    let g40LayoutExtra: Record<string, unknown> | null = null;
    let g40PaintExtra: Record<string, unknown> | null = null;
    let g40PaintRemove: string[] = [];
    let g40MainFilterExtra: unknown = undefined;
    let g40Sublayers: Array<{ suffix: string; filter: unknown; imageId: string }> | null = null;
    if (g40Binding && typeof g40Binding === "object" && this.map) {
      const proj = projectSymbolAssetLayer(this.map, g40Binding, this.symbolAssetDocs);
      if ("failure" in proj) {
        recordSymbolLawEvidence("symbol-asset-unavailable", {
          reason: proj.failure.code,
          detail: proj.failure.message.slice(0, 160),
        }, layer.id);
        this.lastError = `symbol_asset_unavailable:${layer.id}`;
        return;
      }
      if (proj.patch.type) g40TypeOverride = proj.patch.type;
      g40LayoutExtra = proj.patch.layout;
      g40PaintExtra = proj.patch.paintOps.set;
      g40PaintRemove = proj.patch.paintOps.remove;
      g40MainFilterExtra = proj.patch.mainFilterExtra;
      g40Sublayers = proj.patch.categorySublayers ?? null;
      for (const miss of proj.failures) {
        recordSymbolLawEvidence("symbol-asset-category-degraded", {
          reason: miss.code, detail: miss.message.slice(0, 160),
        }, layer.id);
      }
      for (const note of proj.patch.disclosures) {
        recordSymbolLawEvidence("symbol-asset-disclosure", { detail: note.slice(0, 160) }, layer.id);
      }
    }
    if (g40TypeOverride) baseType = g40TypeOverride;
    if (g40PaintExtra) Object.assign(basePaint, g40PaintExtra);
    for (const key of g40PaintRemove) delete basePaint[key];
    // Agent 常把 symbol 的 halo paint 键误放进 layout；MapLibre 会因
    // unknown layout property 拒绝整层。按契约归位并保留证据，不让一个
    // 错位键吞掉全部名称标注（QA Case 7 r4）。
    const normalizedLayout: Record<string, unknown> = { ...(layer.layout || {}) };
    for (const key of ["text-halo-color", "text-halo-width", "icon-halo-color", "icon-halo-width"]) {
      if (!(key in normalizedLayout)) continue;
      if (basePaint[key] === undefined) basePaint[key] = normalizedLayout[key];
      delete normalizedLayout[key];
      recordSymbolLawEvidence("misplaced-layout-paint-key", { key, movedTo: "paint" }, layer.id);
    }
    // D1（qa-openapi-b2 Open-8）：symbol 专属 layout 键（text-*/icon-*/symbol-*）
    // 落在非 symbol 层时，MapLibre addLayer 校验以 unknown layout property 拒收
    // —— 整层静默不渲染（四类灾害事件点层全灭实锤）。headless 编译器只在
    // symbol 分支透传这些键（其他层型天然丢弃），live runtime 此前原样直传，
    // 两路径行为分歧。此处对齐：按最终层型剥除并 fail-loud 留痕；剥离发生在
    // g40 投影定型之后，symbol 升级层不受影响。
    if (baseType !== "symbol") {
      for (const key of Object.keys(normalizedLayout)) {
        if (!/^(text|icon|symbol)-/.test(key)) continue;
        delete normalizedLayout[key];
        recordSymbolLawEvidence("layout-key-type-invalid", { key, layerType: baseType, dropped: true }, layer.id);
      }
    }
    const def: any = {
      id: layer.id,
      type: baseType,
      ...(layer.type === "background" ? {} : { source: layer.source }),
      paint: basePaint,
      layout: { ...normalizedLayout, ...(g40LayoutExtra ?? {}), visibility: vis.visibility },
    };
    // G20：数值栅格层引用派生 tile 源；透明度在服务端瓦片应用一次，
    // 不叠加 MapLibre raster-opacity（避免双重衰减）。
    if (spec?.sources?.[layer.source]?.type === "numeric_raster" && layer.raster_style?.style_id) {
      def.source = numericRasterSourceId(layer.source, layer.id);
      delete def.paint["raster-opacity"];
    }
    for (const key of Object.keys(def.layout)) if (key.startsWith("label")) delete def.layout[key];
    const planGate = (() => {
      if (!planEffective) return {} as { minzoom?: number; maxzoom?: number };
      const raws = rawWindowsOf(repPlan!);
      if (raws.length === 0) return { minzoom: REP_ZOOM_MAX };
      return { minzoom: raws[0].minZoom, maxzoom: raws[0].maxZoom };
    })();
    const gateMin = Math.max(vis.gate.minzoom ?? -Infinity, planGate.minzoom ?? -Infinity);
    const gateMax = Math.min(vis.gate.maxzoom ?? Infinity, planGate.maxzoom ?? Infinity);
    if (gateMin < gateMax) {
      if (gateMin > -Infinity) def.minzoom = gateMin;
      if (gateMax < Infinity) def.maxzoom = gateMax;
    } else {
      def.minzoom = REP_ZOOM_MAX;
      // 与 compiler 同款退化门披露（双路径 evidence 对称）。
      recordSymbolLawEvidence("representation-gate-degenerate", {
        visGate: vis.gate, planGate,
      }, layer.id);
    }
    // F231: compose the live filter in the same order as the headless compiler
    // (authored → cluster ¬point_count → G40 symbol-asset filter) instead of
    // assigning each one separately. Previously `layer.filter` overwrote the
    // G40 composition, and a cluster filter was dropped whenever an authored
    // filter existed.
    let composedFilter: unknown = layer.filter;
    // 簇计划：主层 = 未聚类点（与 headless compiler 同款 filter；按 spec
    // 层型判定 —— 首窗 heatmap 改写 baseType 不影响数据面语义）。仅在源级
    // 聚合真实注入时挂 filter（共享源降级计划无 point_count 语义）。
    if (
      planEffective && repPlan!.hasCluster && layer.type === "circle"
      && this.repClusterBySource.has(layer.source)
    ) {
      const unclustered = ["!", ["has", "point_count"]];
      composedFilter = composedFilter ? ["all", composedFilter, unclustered] : unclustered;
    }
    if (g40MainFilterExtra !== undefined) {
      composedFilter = composedFilter
        ? ["all", composedFilter, g40MainFilterExtra]
        : g40MainFilterExtra;
    }
    if (composedFilter !== undefined) def.filter = composedFilter;
    // Data Plane: 矢量瓦片源要求 source-layer 字段（服务端编码器固定用
    // "data"；外部声明式瓦片源——如 Macrostrat units/lines——经 layer.sourceLayer
    // 直通，与 compiler.ts 同一合同）。
    const src = this.map.getSource(layer.source);
    if (src && (src as any).type === "vector") {
      def["source-layer"] = layer.sourceLayer ?? "data";
    }
    // Some layer types carry maxzoom (native heatmap). MapSpecLayer doesn't
    // model that today; if needed, extend the type. For now omit.
    try {
      // #459: idempotent add. A stale in-flight patch can re-add this very
      // layer onto the freshly-wiped style moments before the recovery patch's
      // full re-apply reaches it — MapLibre throws on a duplicate id, which
      // used to poison `lastError` and block the recovery's appliedSpec
      // advancement. Drop any survivor first so the final definition is
      // exactly the spec's.
      if (this.map.getLayer(layer.id)) {
        this.removeLayerSafe(layer.id);
      }
      this.map.addLayer(def);
      // #qa25（C2）：成功挂载即除名（重试恢复路径的失败记录不残留）。
      this.layerAddFailures.delete(layer.id);
      // #462: keep the layer→source index + renderer id-order registry exact.
      this.layerSourceIndex.set(layer.id, layer.source);
      renderer.noteStyleLayerAdded(this.map, layer.id);
      recordLayerAdd();
      // G40：类别面纹理过滤子层（fill-pattern 恒定值语义 → 每类别一子层；
      // 有界 ≤16，超帽已在投影披露）。子层 id 注册进 repSublayersByLayer
      // —— removeLayerSafe 显式级联删除（F6：注册表驱动，非前缀扫描）。
      if (g40Sublayers && g40Sublayers.length > 0) {
        for (const sub of g40Sublayers) {
          try {
            const subDef: any = {
              id: `${layer.id}${sub.suffix}`,
              type: "fill",
              source: layer.source,
              filter: sub.filter,
              paint: { "fill-pattern": sub.imageId },
              layout: { visibility: vis.visibility },
            };
            if (def.minzoom !== undefined) subDef.minzoom = def.minzoom;
            if (def.maxzoom !== undefined) subDef.maxzoom = def.maxzoom;
            this.map.addLayer(subDef, this.map.getLayer(layer.id)
              ? layer.id : undefined);
            renderer.noteStyleLayerAdded(this.map, subDef.id);
            // F6（评审）：注册进级联表 —— 删层/解绑/重编译时同生命周期
            // （与 rep 子层同纪律，杜绝幽灵纹理面）。
            const reg = this.repSublayersByLayer.get(layer.id) ?? [];
            reg.push(subDef.id);
            this.repSublayersByLayer.set(layer.id, reg);
          } catch (err) {
            recordSymbolLawEvidence("symbol-asset-category-degraded", {
              reason: "add_layer_rejected", detail: String(err),
            }, layer.id);
          }
        }
      }
      if (planEffective) {
        this.addRepresentationSublayersSafe(layer, repPlan!, vis, def);
      }
      // v2(audit FE2)：spec 层 label 上活地图 —— headless compiler 一直为
      // layer.label 生成 `${id}-label` symbol 子层，活路径从未挂载（导出
      // 与屏幕内容漂移）。方言与编译器对齐：label 是 MapSpecLayerLabel
      // 对象（field/size/color/halo*）或 layout.labelField 标量回退。
      const labelSpecRaw = (layer as any).label;
      const labelSpec = (
        (labelSpecRaw && typeof labelSpecRaw === "object" && labelSpecRaw.field)
          ? labelSpecRaw
          : (layer.layout?.labelField ? { field: layer.layout.labelField } : undefined)
      );
      // AC-06 P4：无数据面层型（background/hillshade）不挂 label 子层。
      if (
        labelSpec?.field &&
        layer.type !== "raster" &&
        layer.type !== "heatmap" &&
        layer.type !== "background" &&
        layer.type !== "hillshade"
      ) {
        this.addLabelSublayerSafe(layer, labelSpec, spec);
      }
    } catch (err) {
      // Defensive: a recompile that races with a style swap may find the layer
      // already re-added by the styledata path. Log and continue rather than
      // throwing the whole reconcile.

      // #1008：addLayer 失败的裸 console.warn（泄漏内部层 id）→ devOnly，
      // 与同文件 reconcileAsync 的门禁一致。
      devOnly.warn(`[MapSpecRuntime] addLayer failed for ${layer.id}:`, err);
      // #qa25（C2）：吞错治理——失败入逐层账本（typed 物化对账消费），
      // 不再只是一个会被下一次成功抹掉的字符串 lastError。
      this.layerAddFailures.set(layer.id, String(err).slice(0, 200));
      this.lastError = `add_layer_failed:${layer.id}`;
    }

    // GOAL-20261126-04：地理锚定统计图符（diagram_symbol 2.2 additive）。
    // 块缺席 → 确保无残留 glyph 层；块存在 → base 层落定后 best-effort 挂
    // custom layer；oracle/源要素失败只披露（recordSymbolLawEvidence），
    // 永不抑制 base 层（图符是叠加表达，不是 base 的替代）。
    this.attachDiagramSymbolIfBound(layer, spec);
  }

  /** GOAL-20261126-04：diagram_symbol 块 → 图符 custom layer（attach/detach）。 */
  private attachDiagramSymbolIfBound(layer: MapSpecLayer, spec?: MapSpec): void {
    const block = (layer as { diagram_symbol?: unknown }).diagram_symbol;
    if (!block || typeof block !== "object") {
      detachDiagramSymbolLayer(this.map, layer.id);
      return;
    }
    try {
      const sources = (spec?.sources ?? {}) as Record<string, { inlineData?: unknown }>;
      const rawSource = sources[layer.source];
      const sourceData = rawSource && typeof rawSource.inlineData === "object" && rawSource.inlineData !== null
        ? (rawSource.inlineData as { features?: unknown[] })
        : null;
      const result = attachDiagramSymbolLayer(this.map, layer as never, sourceData);
      if (result.ok) {
        recordSymbolLawEvidence("diagram-symbol-attached", {
          count: result.count,
          placed: (result.evidence as { placed?: number }).placed,
          omitted_collision: (result.evidence as { omitted_collision?: number }).omitted_collision,
          omitted_budget: (result.evidence as { omitted_budget?: number }).omitted_budget,
          blocked: (result.evidence as { blocked?: number }).blocked,
        }, layer.id);
      } else {
        recordSymbolLawEvidence("diagram-symbol-unavailable", {
          reason: result.code,
          detail: result.message.slice(0, 160),
        }, layer.id);
      }
    } catch (err) {
      // oracle typed 拒绝（负值/非有限/零总量/极端跨度）→ 整层披露（与后端
      // SVG twin 同语义），base 层照常已应用。
      recordSymbolLawEvidence("diagram-symbol-unavailable", {
        reason: "oracle_error",
        detail: String(err instanceof Error ? err.message : err).slice(0, 160),
      }, layer.id);
    }
  }

  /**
   * v1.6（方向 5）：表达窗口子层展开（与 headless compiler 同一裁决器）。
   *
   * - 簇窗 → MapLibre 官方三子层（簇圆/计数 + 主层未聚类点 filter 在
   *   addLayerSafe 设置）；门 = 簇窗 ∩ 结构门；
   * - heatmap 窗 → heatmap 型子层（heatmapOnlyPaint 安全 paint）；
   * - raw/artifact 窗 → 克隆主层定义 + 窗门；
   * - hidden 窗 → 不产出层（evidence 披露）。
   * 子层 id `${id}__rep*`/`__clusters*`：`__` 前缀进用户显隐级联与
   * z-order 子层分组（syncLayerZOrder）；注册表驱动删除。
   */
  private addRepresentationSublayersSafe(
    layer: MapSpecLayer,
    plan: RepresentationPlan,
    vis: ReturnType<typeof resolveLayerVisibility>,
    baseDef: Record<string, unknown>,
  ): void {
    const subIds: string[] = [];
    const visibilityNone = vis.visibility === "none";
    const featureCount = this.sourceFeatureCounts.get(layer.source);
    const clusterEligible =
      plan.hasCluster && layer.type === "circle" && this.repClusterBySource.has(layer.source)
      && !layer.id.endsWith("__label_overlay");
    if (clusterEligible) {
      const win = plan.windows.find((w) => w.mode === "point_cluster")!;
      const cMin = Math.max(win.minZoom, vis.gate.minzoom ?? -Infinity);
      const cMax = Math.min(win.maxZoom, vis.gate.maxzoom ?? Infinity);
      if (cMin < cMax) {
        const gates = { minzoom: cMin, maxzoom: cMax };
        const src = layer.source;
        try {
          this.map.addLayer({
            id: `${layer.id}__clusters`,
            type: "circle",
            source: src,
            ...gates,
            filter: ["has", "point_count"],
            layout: visibilityNone ? { visibility: "none" } : {},
            paint: {
              "circle-color": [
                "step", ["get", "point_count"],
                "#9ecae1", 10, "#6baed6", 50, "#3182bd", 200, "#08519c",
              ],
              "circle-radius": [
                "step", ["get", "point_count"], 14, 10, 20, 50, 26, 200, 34,
              ],
              "circle-stroke-width": 1.5,
              "circle-stroke-color": "#ffffff",
              "circle-opacity": 0.9,
            },
          } as never);
          subIds.push(`${layer.id}__clusters`);
          this.map.addLayer({
            id: `${layer.id}__cluster-count`,
            type: "symbol",
            source: src,
            ...gates,
            filter: ["has", "point_count"],
            layout: {
              "text-field": ["get", "point_count_abbreviated"] as never,
              "text-size": 12,
              "text-allow-overlap": false,
              ...(visibilityNone ? { visibility: "none" as const } : {}),
            },
            paint: {
              "text-color": "#ffffff",
              "text-halo-color": "rgba(0,0,0,0.35)",
              "text-halo-width": 0.8,
            },
          } as never);
          subIds.push(`${layer.id}__cluster-count`);
        } catch (err) {
          recordSymbolLawEvidence("representation-cluster-degraded", {
            reason: "add_layer_rejected", detail: String(err),
          }, layer.id);
        }
      }
    } else if (plan.hasCluster) {
      recordSymbolLawEvidence("representation-cluster-degraded", {
        reason: layer.type === "circle" ? "shared_or_non_geojson_source" : "non_circle_layer",
      }, layer.id);
    }

    for (const w of expansionWindowsOf(plan)) {
      // hidden 证据先于门交（与 compiler/导出路径披露口径一致）。
      if (w.mode === "hidden") {
        recordSymbolLawEvidence("representation-window-hidden", {
          minZoom: w.minZoom, maxZoom: w.maxZoom, reasons: w.reasonCodes,
        }, layer.id);
      }
      const wMin = Math.max(w.minZoom, vis.gate.minzoom ?? -Infinity);
      const wMax = Math.min(w.maxZoom, vis.gate.maxzoom ?? Infinity);
      if (!(wMin < wMax)) continue;
      if (w.mode === "hidden") continue;
      // 簇窗由三子层承载；三子层未发射（clusterEligible=false 的降级场景）
      // 时回落 raw 克隆（窗区间不空转 —— 与 compiler 同款修复）。
      if (w.mode === "point_cluster" && clusterEligible) continue;
      const subId = representationSublayerId(layer.id, w.index);
      try {
        if (w.mode === "visual_heatmap" && (layer.type === "circle" || layer.type === "heatmap")) {
          this.map.addLayer({
            id: subId,
            type: "heatmap",
            source: layer.source,
            minzoom: wMin,
            maxzoom: wMax,
            layout: visibilityNone ? { visibility: "none" } : {},
            paint: heatmapOnlyPaint(
              toMapLibrePaint(layer, { featureCount, includeHeatmapKeys: true }),
              featureCount,
            ),
          } as never);
        } else {
          if (w.mode === "visual_heatmap") {
            recordSymbolLawEvidence("representation-heatmap-degraded", {
              reason: "non_point_layer_type", layerType: layer.type,
            }, layer.id);
          }
          // GOAL 04（v1.9）：artifact 窗携带源覆盖时换用工件源（与
          // compiler/导出孪生同语义 —— multiscale window.source 读取链）。
          this.map.addLayer({
            ...baseDef,
            id: subId,
            minzoom: wMin,
            maxzoom: wMax,
            ...(w.source ? { source: w.source } : {}),
            ...(visibilityNone
              ? { layout: { ...(baseDef.layout as object), visibility: "none" } }
              : {}),
          } as never);
        }
        subIds.push(subId);
        recordSymbolLawEvidence("representation-window-layer", {
          mode: w.mode, minZoom: wMin, maxZoom: wMax, sublayerId: subId,
        }, layer.id);
      } catch (err) {
        devOnly.warn(`[MapSpecRuntime] representation sublayer failed for ${layer.id}:`, err);
      }
    }

    for (const w of expansionWindowsOf(plan)) {
      if (w.source && subIds.includes(representationSublayerId(layer.id, w.index))) {
        // v1.8 artifact 子层挂在工件源上（索引随实际挂载源走）。
        this.layerSourceIndex.set(representationSublayerId(layer.id, w.index), w.source);
      }
    }
    for (const id of subIds) {
      if (!this.layerSourceIndex.has(id)) this.layerSourceIndex.set(id, layer.source);
      renderer.noteStyleLayerAdded(this.map, id);
    }
    // 幂等重挂：先清残留（recompile 路径上方已 remove，防御式兜底）。
    // N8（评审）：合并而非整组替换 —— 同层可能已有 G40 纹理类别子层
      //（texcat 注册先于此），`.set` 会把它们的级联登记抹掉 → 幽灵层。
      const priorSubs = this.repSublayersByLayer.get(layer.id) ?? []
      this.repSublayersByLayer.set(layer.id, [...priorSubs, ...subIds]);
  }

  private removeLayerSafe(id: string): void {
    recordLayerRemove();
    // GOAL-20261126-04：图符 custom layer 与主层同生命周期。
    try { detachDiagramSymbolLayer(this.map, id); } catch { /* defensive */ }
    if (this.map.getLayer(id)) {
      try { this.map.removeLayer(id); } catch { /* already gone */ }
    }
    this.layerSourceIndex.delete(id);
    renderer.noteStyleLayerRemoved(this.map, id);
    // FE2：label 子层（`${id}-label`）与主层同生命周期 —— 删主层必须
    // 一并删除，否则留下无 source 消费者的 ghost 文本层。
    const labelId = `${id}-label`;
    this.labelRegistrations.delete(labelId);
    this.removeLabelAnchorSource(labelId);
    if (this.map.getLayer(labelId)) {
      try { this.map.removeLayer(labelId); } catch { /* already gone */ }
      renderer.noteStyleLayerRemoved(this.map, labelId);
    }
    // G16：authoring 子层与 label 子层同生命周期。
    this.removeLabelAuthoringSublayers(id);
    // v1.6（方向 5）：表达子层（rep 窗口层 + 簇三子层）与主层同生命
    // 周期 —— 删主层必须一并删除（注册表驱动，不扫全 style）。
    const repSubs = this.repSublayersByLayer.get(id) ?? [];
    this.repSublayersByLayer.delete(id);
    for (const subId of repSubs) {
      if (this.map.getLayer(subId)) {
        try { this.map.removeLayer(subId); } catch { /* already gone */ }
      }
      this.layerSourceIndex.delete(subId);
      renderer.noteStyleLayerRemoved(this.map, subId);
    }
  }

  /**
   * V4 filter fast path: apply a filter-only layer change via map.setFilter.
   *
   * Semantics: absence of the layer on the map is a NO-OP (not lastError) —
   * a spec layer whose source is still a pending `{ref_id}` placeholder was
   * deliberately never mounted; when its data lands the diff re-detects the
   * layer as add/recompile with the final filter. Genuine runtime divergence
   * (layer lost) belongs to the render-observation/repair domain.
   */
  private applyFilterSafe(
    id: string,
    filter: unknown[] | undefined,
    patchLayer?: MapSpecLayer,
  ): void {
    recordFilterPatch();
    // v1.6（review P1-2）：表达计划的层 filter 增量不级联克隆子层
    // （__rep* 承载非首窗 —— 只 setFilter 主层会让未过滤要素在非首窗
    // zoom 段照常渲染）。与 paint/layout 同款回落整层 recompile
    //（authored filter 与簇 !point_count 的 AND 合成由重建保证）。
    // patchLayer = 本 patch 的完整层定义（同 patch 组合 paint/layout+filter
    // 时不得从尚未前进的 appliedSpec 合成 —— 会回退先行 patch 的效果）。
    const rebuildTarget = patchLayer
      ?? (this.appliedSpec
        ? this.appliedSpec.layers.find((l) => l.id === id)
        : undefined);
    if (this.repSublayersByLayer.has(id) && rebuildTarget) {
      const next: MapSpecLayer = rebuildTarget === patchLayer
        ? patchLayer!
        : { ...rebuildTarget, filter: filter as never };
      this.removeLayerSafe(id);
      this.addLayerSafe(next);
      this.zSyncForcedByFallback = true;
      recordRecompileFallback();
      recordSymbolLawEvidence("incremental-fallback", { channel: "filter", reason: "representation-plan" }, id);
      return;
    }
    if (!this.map.getLayer(id)) {
      devOnly.warn(`[MapSpecRuntime] setFilter skipped, layer absent: ${id}`);
      return;
    }
    try {
      this.map.setFilter(id, (filter ?? null) as any);
      // V4 review：label 子层（`${id}-label`）与主层同生命周期 —— 主层
      // 过滤翻转时同步应用，否则被滤要素的注记残留在画布上。
      // ac-05：label 子层若带抽稀 filter，则与主层 filter 取 AND 合成
      // —— 直接覆盖会清掉优先级抽稀（重挂 label 子层时恢复）。
      const labelId = `${id}-label`;
      if (this.map.getLayer(labelId)) {
        const thin = this.currentThinFilter(labelId);
        if (thin && filter) {
          this.map.setFilter(labelId, ["all", filter, thin] as any);
        } else if (thin) {
          this.map.setFilter(labelId, thin as any);
        } else {
          this.map.setFilter(labelId, (filter ?? null) as any);
        }
      }
    } catch (err) {
      // A structurally invalid expression (style-spec rejection) must surface
      // as bounded runtime evidence, not silently swallow the change.
      devOnly.warn(`[MapSpecRuntime] setFilter failed for ${id}:`, err);
      this.lastError = `set_filter_failed:${id}`;
    }
  }

  // ── 标注子层（ac-05，ADR-0154：避让抽稀 / zoom 分级 / 样式自适应）────

  /** 标注决策 evidence（环形 cap 200；测试与 HUD 消费）。 */
  getLabelEvents(): readonly LabelRuntimeEvent[] {
    return this.labelEvents;
  }

  private pushLabelEvent(ev: Omit<LabelRuntimeEvent, "seq">): void {
    this.labelEventSeq += 1;
    this.labelEvents.push({ ...ev, seq: this.labelEventSeq });
    if (this.labelEvents.length > 200) this.labelEvents.splice(0, this.labelEvents.length - 200);
  }

  private currentThinFilter(labelId: string): unknown[] | null {
    const reg = this.labelRegistrations.get(labelId);
    return reg?.thinFilter ?? null;
  }

  /** label 子层的数据源要素（GeoJSON inlineData；取不到 → null=不抽稀）。 */
  private resolveSourceFeatures(sourceId: string, spec?: MapSpec): Array<Record<string, unknown>> | null {
    const source = (spec?.sources?.[sourceId] ?? this.appliedSpec?.sources?.[sourceId]) as
      { inlineData?: { features?: Array<Record<string, unknown>> } } | undefined;
    const features = source?.inlineData?.features;
    return Array.isArray(features) ? features : null;
  }

  private labelSpecOf(layer: MapSpecLayer): { field: string; size?: unknown; color?: unknown; haloColor?: string; haloWidth?: number } | null {
    const raw = (layer as any).label;
    if (raw && typeof raw === "object" && raw.field) return raw;
    if (layer.layout?.labelField) return { field: layer.layout.labelField as string };
    return null;
  }

  /**
   * label-only 快路径（换标注字段/策略）：主层不动，仅幂等替换
   * `${id}-label` 子层。主层意外丢失时回退全量 addLayerSafe。
   */
  private applyLabelOnlySafe(layer: MapSpecLayer, spec?: MapSpec): void {
    if (!this.map.getLayer(layer.id)) {
      this.addLayerSafe(layer, spec);
      return;
    }
    this.layerSourceIndex.set(layer.id, layer.source);
    const labelSpec = this.labelSpecOf(layer);
    if (labelSpec && !["raster", "heatmap", "background", "hillshade"].includes(layer.type)) {
      this.addLabelSublayerSafe(layer, labelSpec, spec);
      this.pushLabelEvent({
        layerId: layer.id, kind: "refield",
        detail: { field: labelSpec.field, mode: normalizeLabelStrategy(labelSpec as any).mode },
      });
    } else {
      // 标注被移除：只删子层。
      const labelId = `${layer.id}-label`;
      this.labelRegistrations.delete(labelId);
      this.removeLabelAnchorSource(labelId);
      // G16（R1-P2）：authoring 子层（pinned/callout）同卸载 —— 否则
      // 移除 label.field 后留下 allow-overlap ghost 文本层。
      this.removeLabelAuthoringSublayers(layer.id);
      if (this.map.getLayer(labelId)) {
        try { this.map.removeLayer(labelId); } catch { /* already gone */ }
        renderer.noteStyleLayerRemoved(this.map, labelId);
      }
    }
  }

  /** FE2 + ac-05：spec 层的 label symbol 子层（编译器同款方言 + 策略编排）。 */
  private addLabelSublayerSafe(
    layer: MapSpecLayer,
    labelSpec: { field: string; size?: unknown; color?: unknown; haloColor?: string; haloWidth?: number },
    spec?: MapSpec,
  ): void {
    const labelId = `${layer.id}-label`;
    const layout = (layer.layout as any) ?? {};
    let strategy = normalizeLabelStrategy(labelSpec as any);
    const features = this.resolveSourceFeatures(layer.source, spec);
    // G16：要素级 authoring 投影（orphan 不投影 + 事件披露）。
    const authoringRaw = (labelSpec as any).authoring as
      { overrides?: LabelAuthoringOverride[] } | undefined;
    const proj = projectAuthoring(authoringRaw?.overrides, features as never);
    // 字号绝对基准（06 线符号律落地后由其给出；本线只乘比例系数）。
    const baseSize = Number(
      typeof labelSpec.size === "number"
        ? labelSpec.size
        : (layout.labelSize as number) ?? (layout["text-size"] as number) ?? 12,
    );
    const effFeatures: Array<{ properties: Record<string, unknown> | null }> = (features ?? []).map((f) => ({
      properties: (f.properties ?? null) as Record<string, unknown> | null,
    }));

    // 策略编排（P3/P4）：抽稀 + 降级 + zoom 档。hover_only → 不挂常驻子层。
    let selection: TopLabelSelection | null = null;
    let thinFilter: unknown[] | null = null;
    let degrade: ReturnType<typeof resolveDegrade> | null = null;
    let zoom = 0;
    try {
      zoom = typeof (this.map as any).getZoom === "function" ? (this.map as any).getZoom() : 0;
    } catch { /* mock without getZoom → 0 */ }

    if (strategy.mode === "hover_only") {
      if (this.map.getLayer(labelId)) {
        try { this.map.removeLayer(labelId); } catch { /* already gone */ }
        renderer.noteStyleLayerRemoved(this.map, labelId);
      }
      this.labelRegistrations.delete(labelId);
      this.removeLabelAnchorSource(labelId);
      this.removeLabelAuthoringSublayers(layer.id);
      this.pushLabelEvent({
        layerId: layer.id, kind: "disabled",
        detail: { reason: "hover_only", field: labelSpec.field },
      });
      return;
    }
    if (features) {
      const avgChars = averageLabelChars(effFeatures, labelSpec.field);
      const estCount = strategy.mode === "top_n" && strategy.topN
        ? Math.min(effFeatures.length, strategy.topN)
        : effFeatures.length;
      const ink = estimateInkRatio(effFeatures.length, avgChars, baseSize, estCount);
      degrade = resolveDegrade(ink);
      if (degrade.level > 0) {
        this.pushLabelEvent({
          layerId: layer.id, kind: "degrade", level: degrade.level,
          detail: { actions: degrade.actions, inkRatio: Number(ink.toFixed(4)), fontPx: baseSize },
        });
      }
      if (degrade.disable) {
        if (this.map.getLayer(labelId)) {
        try { this.map.removeLayer(labelId); } catch { /* already gone */ }
        renderer.noteStyleLayerRemoved(this.map, labelId);
      }
      this.labelRegistrations.delete(labelId);
      this.removeLabelAnchorSource(labelId);
      this.removeLabelAuthoringSublayers(layer.id);
        this.pushLabelEvent({
          layerId: layer.id, kind: "disabled",
          detail: { reason: "ink_ratio_extreme", inkRatio: Number(ink.toFixed(4)) },
        });
        return;
      }
      const degradedTopN = strategy.topN !== null && degrade.thinFactor < 1
        ? Math.max(Math.round(strategy.topN * degrade.thinFactor), 1)
        : strategy.topN;
      // #1307：生效策略（含降级 topN）写入注册表，供 zoom 跨档重抽稀复用
      strategy = { ...strategy, topN: degradedTopN };
      selection = selectTopLabels(effFeatures, strategy, zoom);
      thinFilter = selection.filter;
      if (selection.method !== "skipped") {
        this.pushLabelEvent({
          layerId: layer.id, kind: "thin",
          detail: { method: selection.method, kept: selection.kept, limit: selection.limit, reason: selection.reason },
        });
      }
    }

    // 样式自适应（P5）：底图亮度 / CJK / 降级系数。字号只乘比例系数
    //（strategy.sizeRatio × degrade.sizeFactor × band 系数）。
    const luminance = basemapLuminance((this.map as any).getStyle?.());
    const style = resolveLabelStyle(labelSpec as any, strategy, {
      luminance,
      cjk: features ? hasCJKSample(effFeatures, labelSpec.field) : false,
      degrade: degrade ?? resolveDegrade(0),
    });
    const scaledBase = baseSize * strategy.sizeRatio * (degrade ? degrade.sizeFactor : 1);
    let sizeExpr: unknown = buildTextSizeExpr(scaledBase, strategy.zoomBands);
    // P3 review fix：label.size / label.color 可为 StyleMethod 对象
    // （compiler.ts compileStyleMethod 同款方言：constant/field/interpolate/
    // step/match）。此前此处把两者收窄成 scalar typeof 检查，方法表达式被
    // 静默丢弃 —— headless 编译器仍照常编译（屏幕与导出漂移）。经同一
    // method bridge 回传：显式方法声明恒胜（色胜过自适应缺省，字号胜过
    // zoom 档表达式；降级系数只作用 halo/抽稀，不作用于数据驱动表达式）。
    if (isStyleMethodObject(labelSpec.size)) {
      sizeExpr = compileStyleMethod(labelSpec.size as never);
    }
    const colorMethod = isStyleMethodObject(labelSpec.color)
      ? compileStyleMethod(labelSpec.color as never)
      : null;

    // C11（S3 review P1）：标注子层与主层同一裁决面 —— authored
    // visible:false 与 v1.5 visibility zoom 门同样约束子层（headless
    // compiler.ts label 子层同语义，双路径不漂移）。
    const labelVis = resolveLayerVisibility(layer);
    const def: any = {
      id: labelId,
      type: "symbol",
      source: layer.source,
      ...(labelVis.gate.minzoom !== undefined ? { minzoom: labelVis.gate.minzoom } : {}),
      ...(labelVis.gate.maxzoom !== undefined ? { maxzoom: labelVis.gate.maxzoom } : {}),
      paint: {
        // 与 compiler.ts 的默认一致：黑字 + 白晕（#1007）；haloMode=auto
        // 时按底图亮度反转配色（显式声明恒胜）。
        "text-color": colorMethod ?? style.textColor,
        "text-halo-color": style.haloColor,
        "text-halo-width": style.haloWidth,
      },
      layout: {
        "text-field": ["get", String(labelSpec.field)],
        "text-size": sizeExpr,
        "text-allow-overlap": false,
        "text-max-width": style.textMaxWidth,
        "text-letter-spacing": style.letterSpacing,
        visibility: labelVis.visibility,
      },
    };
    if (strategy.priorityField) {
      def.layout["symbol-sort-key"] = buildSortKeyExpr(strategy.priorityField);
    }
    if (thinFilter) def.filter = thinFilter;
    // G16：文字覆写 / 隐藏+pinned 排除 / 手工偏移（auto 子层 —— pinned
    // 单独子层恒显示）。orphan 覆写不投影（事件披露，绝不漂移到别要素）。
    if (proj.overrides.length > 0) {
      const tfExpr = buildTextFieldExpr(proj, String(labelSpec.field));
      if (tfExpr) def.layout["text-field"] = tfExpr;
      const autoFilter = buildAutoFilter(proj);
      if (autoFilter) {
        def.filter = thinFilter ? ["all", autoFilter, thinFilter] : autoFilter;
      }
      const offsetExpr = buildTextOffsetExpr(proj, false);
      if (offsetExpr) def.layout["text-offset"] = offsetExpr;
    }
    const src = this.map.getSource(layer.source);
    if (src && (src as any).type === "vector") def["source-layer"] = layer.sourceLayer ?? "data";
    try {
      if (this.map.getLayer(labelId)) this.removeLayerSafe(labelId);
      // 面层标注挂「一要素一锚点」的点源（label-anchor.ts）：面源直出时
      // MapLibre 按瓦片裁剪片段逐个求锚点，跨瓦片的大面每个片段各出一条
      // 同名注记、且落在片段中心而非面中心（QA Case 2：新都区 / 双流区各
      // 两条注记，双流区第二条落在区界之外）。矢量瓦片源 / 取不到要素 /
      // 非面层维持原源。须在卸旧子层之后 —— 卸载会连同锚点源一并回收。
      if (!(src && (src as any).type === "vector") && layer.type === "fill" && features) {
        const anchorSrc = this.ensureLabelAnchorSource(labelId, features);
        if (anchorSrc) def.source = anchorSrc;
      }
      this.map.addLayer(def);
      this.layerSourceIndex.set(labelId, layer.source);
      renderer.noteStyleLayerAdded(this.map, labelId);
      // ac-05：产出过抽稀 filter 或声明了 bands 的都要注册 —— 前者保证
      // 主层 filter 变化时合成（applyFilterSafe），后者驱动跨档再抽稀。
      if (features && (strategy.zoomBands.length > 0 || thinFilter)) {
        this.labelRegistrations.set(labelId, {
          mainLayerId: layer.id, strategy, sourceId: layer.source,
          lastBand: strategy.zoomBands.length > 0 ? activeBandIndex(zoom, strategy.zoomBands) : -1,
          thinFilter,
        });
        this.hookZoomHandler();
      } else {
        this.labelRegistrations.delete(labelId);
      }
    } catch (err) {
      devOnly.warn(`[MapSpecRuntime] label sublayer failed for ${layer.id}:`, err);
    }

    // G16：pinned 子层（恒显示 —— text-allow-overlap；与 auto 子层同一
    // paint/字号/文字覆写；offset 为 pinned-only match）。插在 auto 子层
    // 之下 → MapLibre 碰撞序先放置 pinned（auto 绕行，绝不移动 pinned）。
    this.applyLabelAuthoringSublayers(layer, labelId, proj, {
      labelVis, style, sizeExpr, field: String(labelSpec.field),
      mainFilter: (this.map.getLayer(layer.id) as any)?.filter ?? null,
    }, scaledBase);
    if (proj.orphan.length > 0) {
      this.pushLabelEvent({
        layerId: layer.id, kind: "authoring",
        detail: {
          dropped_orphan: proj.orphan.slice(0, 16).map((o) => o.featureId),
          orphan_count: proj.orphan.length,
        },
      });
    }
    // R2-P2：表达式不可达覆写（>3 解析键 / 危险 match 字面量）—— 点名
    // 披露，绝不静默丢（含同组连坐的兄弟覆写）。
    if (proj.unprojectable.length > 0) {
      this.pushLabelEvent({
        layerId: layer.id, kind: "authoring",
        detail: {
          unprojectable: proj.unprojectable.slice(0, 16),
          unprojectable_count: proj.unprojectable.length,
          hint: "identity keys exceeded 3 groups or unsafe match literal",
        },
      });
    }
  }

  /**
   * 面层标注的锚点源（`${labelId}-anchor-src`，与 label 子层同生命周期）：
   * 一要素一个不可入极点（label-anchor.ts）。合成不出点集 → 回收旧源并
   * 返回 null（调用方维持面源直出）。
   */
  private ensureLabelAnchorSource(
    labelId: string,
    features: ReadonlyArray<Record<string, unknown>>,
  ): string | null {
    const srcId = `${labelId}-anchor-src`;
    const data = polygonLabelAnchors(features);
    if (!data) {
      this.removeLabelAnchorSource(labelId);
      return null;
    }
    try {
      const existing = this.map.getSource(srcId) as { setData?: (d: unknown) => void } | undefined;
      if (existing && typeof existing.setData === "function") {
        existing.setData(data);
      } else {
        if (existing) this.removeLabelAnchorSource(labelId);
        (this.map as any).addSource(srcId, { type: "geojson", data });
      }
      return srcId;
    } catch (err) {
      devOnly.warn(`[MapSpecRuntime] label anchor source failed for ${labelId}:`, err);
      return null;
    }
  }

  private removeLabelAnchorSource(labelId: string): void {
    const srcId = `${labelId}-anchor-src`;
    if (this.map.getSource(srcId)) {
      try { this.map.removeSource(srcId); } catch { /* already gone */ }
    }
  }

  /** G16：pinned 标注子层（${id}-label-pinned）挂/卸。 */
  private applyLabelAuthoringSublayers(
    layer: MapSpecLayer,
    labelId: string,
    proj: AuthoringProjection,
    opts: {
      labelVis: ReturnType<typeof resolveLayerVisibility>;
      style: ReturnType<typeof resolveLabelStyle>;
      sizeExpr: unknown;
      field: string;
      mainFilter: unknown[] | null;
    },
    sizePx: number,
  ): void {
    const pinnedId = `${labelId}-pinned`;
    if (proj.pinned.length === 0 || !buildPinnedFilter(proj)) {
      this.removeLabelAuthoringSublayers(layer.id);
      // callout 层独立于 pinned 存在/清空（非 pin 的 callout 也合法 ——
      // R1-P2：字号用真实基准，0 会把引线算成长度 0 的退化线）。
      this.applyLabelCalloutLayer(layer, labelId, proj, sizePx);
      return;
    }
    const pinnedFilter = buildPinnedFilter(proj);
    const textExpr = buildTextFieldExpr(proj, opts.field)
      ?? ["get", opts.field];
    const offsetExpr = buildTextOffsetExpr(proj, true);
    const def: any = {
      id: pinnedId,
      type: "symbol",
      source: layer.source,
      ...(opts.labelVis.gate.minzoom !== undefined ? { minzoom: opts.labelVis.gate.minzoom } : {}),
      ...(opts.labelVis.gate.maxzoom !== undefined ? { maxzoom: opts.labelVis.gate.maxzoom } : {}),
      paint: {
        "text-color": opts.style.textColor,
        "text-halo-color": opts.style.haloColor,
        "text-halo-width": opts.style.haloWidth,
      },
      layout: {
        "text-field": textExpr,
        "text-size": opts.sizeExpr,
        "text-allow-overlap": true,
        "text-anchor": "center",
        "text-max-width": opts.style.textMaxWidth,
        "text-letter-spacing": opts.style.letterSpacing,
        ...(offsetExpr ? { "text-offset": offsetExpr } : {}),
        visibility: opts.labelVis.visibility,
      },
      // 主层 filter 同步（与主层同生命周期语义 —— 被滤要素的 pinned
      // 标注同样不显示）。
      filter: opts.mainFilter
        ? ["all", opts.mainFilter, pinnedFilter]
        : pinnedFilter,
    };
    const src = this.map.getSource(layer.source);
    if (src && (src as any).type === "vector") def["source-layer"] = layer.sourceLayer ?? "data";
    try {
      if (this.map.getLayer(pinnedId)) this.removeLayerSafe(pinnedId);
      // 插在 auto label 子层之下（beforeId=labelId；不存在则置顶 null）。
      this.map.addLayer(def, this.map.getLayer(labelId) ? labelId : undefined);
      this.layerSourceIndex.set(pinnedId, layer.source);
      renderer.noteStyleLayerAdded(this.map, pinnedId);
      this.pushLabelEvent({
        layerId: layer.id, kind: "authoring",
        detail: { pinned_count: proj.pinned.length },
      });
    } catch (err) {
      devOnly.warn(`[MapSpecRuntime] pinned label sublayer failed for ${layer.id}:`, err);
    }
    this.applyLabelCalloutLayer(layer, labelId, proj, sizePx);
  }

  /** G16：callout 引线层（锚点 → 偏移标签的合成 GeoJSON 线源）。 */
  private applyLabelCalloutLayer(
    layer: MapSpecLayer,
    labelId: string,
    proj: AuthoringProjection,
    sizePx: number,
  ): void {
    const calloutId = `${labelId}-callout`;
    const srcId = `${labelId}-callout-src`;
    const callouts = proj.active.filter(
      (o) => o.callout === true && o.offset
      && typeof o.offset.dx === "number" && typeof o.offset.dy === "number",
    );
    if (callouts.length === 0) {
      this.labelCalloutRegs.delete(labelId);
      if (this.map.getLayer(calloutId)) {
        try { this.map.removeLayer(calloutId); } catch { /* gone */ }
        renderer.noteStyleLayerRemoved(this.map, calloutId);
      }
      if (this.map.getSource(srcId)) {
        try { this.map.removeSource(srcId); } catch { /* gone */ }
      }
      this.layerSourceIndex.delete(calloutId);
      return;
    }
    const reg = {
      mainLayerId: layer.id,
      sourceId: layer.source,
      field: "",
      baseFontPx: sizePx,
      offsets: callouts.map((o) => ({
        featureId: o.featureId, idKey: o.idKey ?? null,
        dx: o.offset!.dx, dy: o.offset!.dy,
      })),
    };
    this.labelCalloutRegs.set(labelId, reg);
    try {
      if (!this.map.getSource(srcId)) {
        (this.map as any).addSource(srcId, {
          type: "geojson",
          data: { type: "FeatureCollection", features: [] },
        });
      }
      if (this.map.getLayer(calloutId)) {
        try { this.map.removeLayer(calloutId); } catch { /* gone */ }
      }
      this.map.addLayer({
        id: calloutId,
        type: "line",
        source: srcId,
        paint: { "line-color": "#64748b", "line-width": 1, "line-opacity": 0.9 },
        layout: { visibility: "visible" },
      } as any, this.map.getLayer(`${labelId}-pinned`) ? `${labelId}-pinned` : undefined);
      this.layerSourceIndex.set(calloutId, srcId);
      this.refreshCalloutLayer(labelId);
      this.hookCalloutMove();
    } catch (err) {
      devOnly.warn(`[MapSpecRuntime] callout layer failed for ${layer.id}:`, err);
    }
  }

  /** 重算一条 callout 线源（em 偏移 → 屏幕位移 → unproject 端点）。 */
  private refreshCalloutLayer(labelId: string): void {
    const reg = this.labelCalloutRegs.get(labelId);
    const srcId = `${labelId}-callout-src`;
    if (!reg || !this.map.getSource(srcId)) return;
    const feats = this.resolveSourceFeatures(reg.sourceId);
    if (!feats) return;
    const idIndex = new Map<string, { lng: number; lat: number } | null>();
    for (const f of feats) {
      const rec = f as { id?: unknown; properties?: Record<string, unknown> | null; geometry?: { type?: string; coordinates?: unknown } };
      const { featureId } = resolveFeatureIdentity(rec);
      if (featureId === null || idIndex.has(featureId)) continue;
      const geom = rec.geometry;
      let anchor: { lng: number; lat: number } | null = null;
      if (geom?.type === "Point" && Array.isArray(geom.coordinates)) {
        anchor = { lng: Number(geom.coordinates[0]), lat: Number(geom.coordinates[1]) };
      }
      idIndex.set(featureId, anchor);
    }
    const featuresOut: unknown[] = [];
    for (const off of reg.offsets) {
      const anchor = idIndex.get(off.featureId);
      if (!anchor) continue; // orphan：不画引线（不漂移）
      try {
        const p = (this.map as any).project([anchor.lng, anchor.lat]);
        const labelPx = {
          x: p.x + off.dx * reg.baseFontPx,
          y: p.y + off.dy * reg.baseFontPx,
        };
        // 端点留 0.6em 间隙（不压符号/文字）。
        const gap = 0.6 * reg.baseFontPx;
        const len = Math.hypot(labelPx.x - p.x, labelPx.y - p.y) || 1;
        const ux = (labelPx.x - p.x) / len, uy = (labelPx.y - p.y) / len;
        const start = { x: p.x + ux * gap, y: p.y + uy * gap };
        const end = { x: labelPx.x - ux * gap, y: labelPx.y - uy * gap };
        const a = (this.map as any).unproject(start);
        const b = (this.map as any).unproject(end);
        featuresOut.push({
          type: "Feature",
          properties: { featureId: off.featureId },
          geometry: { type: "LineString", coordinates: [[a.lng, a.lat], [b.lng, b.lat]] },
        });
      } catch { /* project/unproject 不可用（mock 环境）→ 跳过该线 */ }
    }
    try {
      ((this.map.getSource(srcId) as any)?.setData)?.({
        type: "FeatureCollection", features: featuresOut,
      });
    } catch { /* setData 不可用 → 保留空源 */ }
  }

  /** move（zoom/rotate/pan 后）统一刷新 callout 线（有界注册一次）。 */
  private hookCalloutMove(): void {
    if (this.calloutMoveHooked) return;
    const mapAny = this.map as any;
    if (typeof mapAny.on !== "function") return;
    this.calloutMoveHooked = true;
    this.calloutMoveHandler = () => {
      if (this.disposed) return;
      for (const labelId of Array.from(this.labelCalloutRegs.keys())) {
        this.refreshCalloutLayer(labelId);
      }
    };
    mapAny.on("moveend", this.calloutMoveHandler);
  }

  /** G16：卸载本层的 authoring 子层（label 移除/覆写清空时）—— pinned
   * 与 callout（层+合成源+注册表）一并，不留 ghost。 */
  private removeLabelAuthoringSublayers(layerId: string): void {
    const pinnedId = `${layerId}-label-pinned`;
    if (this.map.getLayer(pinnedId)) {
      try { this.map.removeLayer(pinnedId); } catch { /* already gone */ }
      renderer.noteStyleLayerRemoved(this.map, pinnedId);
    }
    this.layerSourceIndex.delete(pinnedId);
    const calloutId = `${layerId}-label-callout`;
    if (this.map.getLayer(calloutId)) {
      try { this.map.removeLayer(calloutId); } catch { /* already gone */ }
      renderer.noteStyleLayerRemoved(this.map, calloutId);
    }
    this.layerSourceIndex.delete(calloutId);
    const calloutSrc = `${layerId}-label-callout-src`;
    if (this.map.getSource(calloutSrc)) {
      try { this.map.removeSource(calloutSrc); } catch { /* already gone */ }
    }
    this.labelCalloutRegs.delete(`${layerId}-label`);
  }

  /** 全局 zoom 钩子（懒注册一次；跨档才重算 setFilter —— 有界工作集）。 */
  private hookZoomHandler(): void {
    if (this.zoomHooked) return;
    const mapAny = this.map as any;
    if (typeof mapAny.on !== "function" || typeof mapAny.getZoom !== "function") return;
    this.zoomHooked = true;
    this.zoomEndHandler = () => {
      if (this.disposed) return;
      let zoom = 0;
      try { zoom = mapAny.getZoom(); } catch { return; }
      // G27：observed camera 只读广播（分档去抖在 UI 侧）—— 不写 desired
      // spec、不触发任何 mutation；广播失败不影响既有渲染链。
      try {
        if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
          window.dispatchEvent(new CustomEvent("webgis:zoom", { detail: { zoom } }));
        }
      } catch { /* 只读广播，失败不影响渲染 */ }
      for (const [labelId, reg] of Array.from(this.labelRegistrations)) {
        if (reg.strategy.zoomBands.length === 0) continue; // 无 bands：无跨档语义
        const band = activeBandIndex(zoom, reg.strategy.zoomBands);
        if (band === reg.lastBand) continue;
        reg.lastBand = band;
        if (!this.map.getLayer(labelId)) continue;
        const features = this.resolveSourceFeatures(reg.sourceId);
        if (!features) continue;
        const effFeatures = features.map((f) => ({ properties: (f.properties ?? null) as Record<string, unknown> | null }));
        const sel = selectTopLabels(effFeatures, reg.strategy, zoom);
        const thin = sel.filter;
        reg.thinFilter = thin;
        // 主层 filter 是主层的（不是 label 层自身 —— 那是上一轮抽稀 filter）
        const mainFilter = (this.map.getLayer(reg.mainLayerId) as any)?.filter ?? null;
        try {
          const combined = thin && mainFilter ? ["all", mainFilter, thin] : (thin ?? mainFilter ?? null);
          this.map.setFilter(labelId, (combined ?? null) as any);
          this.pushLabelEvent({
            layerId: reg.mainLayerId, kind: "band",
            detail: { labelId, band, kept: sel.kept, limit: sel.limit, method: sel.method },
          });
        } catch (err) {
          devOnly.warn(`[MapSpecRuntime] label band re-thin failed for ${labelId}:`, err);
        }
      }
    };
    mapAny.on("zoomend", this.zoomEndHandler);
  }

  private removeSourceSafe(id: string): void {
    resetTileMiss(this.map, id);
    // Must remove all layers referencing this source first. diffSpecs already
    // reported dependent layer removes, but defensive: scrub any stragglers.
    // #462: the runtime's own layer→source index replaces the per-removal
    // getStyle() deep clone (a patch removing N sources cloned the style N
    // times); the index covers every layer this runtime added, which is
    // exactly the population that can reference a spec source.
    for (const [layerId, sourceId] of Array.from(this.layerSourceIndex)) {
      if (sourceId === id) {
        this.removeLayerSafe(layerId);
      }
    }
    if (this.map.getSource(id)) {
      try { this.map.removeSource(id); } catch { /* silent */ }
      renderer.unregisterGeoJsonSource(id);
    }
  }
}

/** WGS84 bounds [w, s, e, n] → MapLibre image corners [TL, TR, BR, BL]. */
function boundsToImageCorners(bounds: [number, number, number, number]): [[number, number], [number, number], [number, number], [number, number]] {
  const [w, s, e, n] = bounds;
  return [
    [w, n],
    [e, n],
    [e, s],
    [w, s],
  ];
}
