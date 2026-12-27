/**
 * scene3d/asset-manager — 每地图一份的 3D 资产生命周期管理器（G3D02 M4/M6）。
 *
 * 职责（唯一事实：MapSpec scene.assets；本管理器只做投影与执行）：
 * - `sync(spec)`：id + source revision 键控的幂等差分挂载（增/删/改/显隐）；
 *   scene.mode === '2d' 时资产卸载（诚实降级；footprint 表达归矢量层）。
 * - glTF/GLB：解析 → build → 单层挂载；3D Tiles：tileset → SSE 调度
 *   （事件驱动：move/rotate/pitch + 加载完成再触发；无自建 rAF 循环）→
 *   tile 缓存 LRU（身份 = tile id + 资产 revision；退出 render 集只摘挂
 *   不销毁，跨 tick 回归零重取；容量/预算逐出负责释放）+ 并发上限 +
 *   AbortController。
 * - dispose：geometry/material/texture 全释放；tileset abort；状态环留痕。
 * - pick：逆 MVP 造 ray（mercator 世界）→ 各资产局部（米）Raycaster →
 *   PickEvent（世界域 = mainMatrix 输入域 mercator [0,1]³，与 lastMvp 同帧）。
 */

import * as THREE from 'three';
import type { MapSpec, Model3dMapSpecSource, SceneAssetSpec } from '@/lib/mapspec-compiler/types.generated';

import {
  buildPlacementMatrix,
  circumferenceAtLatitude,
  frustumPlanesFromMat4,
  gltfToEnuFix,
  invertMat4,
  multiplyMat4,
  planeToLocalSpace,
  worldToLngLatAlt,
  type Mat4,
  type WorldCoord,
} from './geo';
import { buildModel, type BuiltModel } from './gltf/build';
import { GltfParseError, parseGltf } from './gltf/gltf-parser';
import { forceDisposeCarrier, makeScene3dCustomLayer, releaseLayerOwnership } from './custom-layer';
import {
  amountsOfStats,
  budgetDimensionReason,
  SceneResourceBudgetLedger,
  type ResourceBudgetAmounts,
  type ResourceBudgetLimits,
  type SceneResourceUsage,
} from './resource-budget';
import { fetchBinary, fetchExternalGltfBuffer, fetchJson, resolveUri, Scene3dResourceFailure } from './resource';
import { recordSceneAssetStatus } from './status';
import { parseTileset, TilesetParseError, type ParsedTileset, type TileNode } from './tiles3d/tileset';
import { scheduleTiles } from './tiles3d/scheduler';

export interface Scene3dSyncOptions {
  /** 机器档位硬顶（spec lod 只能收紧不能放宽）。 */
  machineMaxVisibleTiles?: number;
  /** 弱机 SSE 下限（越大越粗）。 */
  machineMinSse?: number;
  /** 调度节流（ms；默认 200）。 */
  scheduleThrottleMs?: number;
  /** tile 并发加载上限（默认 4；G3DV2-B 起为跨资产共享信号量）。 */
  maxConcurrentTileLoads?: number;
  /** tile 缓存上限（默认 96）。 */
  tileCacheSize?: number;
  /**
   * 跨资产累计预算维度覆盖（review R1-P3-10：直接覆写默认值 —— 收紧或
   * 放宽由调用方负责；生产调用方不传，spec 侧 lod 策略的"只能收紧"
   * 语义在 policyOf 维持不变）。
   */
  budgetLimits?: Partial<ResourceBudgetLimits>;
}

interface TileEntry {
  tile: TileNode;
  model: BuiltModel | null;
  /** 模型是否挂载在渲染 group 上（false = 缓存态：保留模型不渲染）。 */
  attached: boolean;
  loading: boolean;
  lastUsed: number;
  /** 失败退避：上次失败时间戳（review P1 —— 200ms tick 不重打同一 404）。 */
  failedAt: number | null;
  /** 预算退避：载入被预算推迟的时间戳（短退避 —— 压力解除即可恢复）。 */
  budgetDeferredAt: number | null;
}

/** 预算退避（远短于失败退避：预算压力是暂态，404 是持久态）。 */
const TILE_BUDGET_BACKOFF_MS = 5_000;

interface LodPolicyView {
  maxSse: number;
  maxVisibleTiles: number;
}

interface MountedAsset {
  assetId: string;
  sourceId: string;
  format: 'gltf' | 'glb' | '3dtiles';
  revision: string;
  visible: boolean;
  lodPolicy: LodPolicyView;
  /** 模型局部（米）→ mercator 世界（含 glTF 轴系校正）。 */
  placement: Mat4;
  group: THREE.Group;
  singleModel: BuiltModel | null;
  tileset: ParsedTileset | null;
  tiles: Map<string, TileEntry> | null;
  prevRender: Set<string>;
  controller: AbortController;
  tickTimer: ReturnType<typeof setTimeout> | null;
  /** 预算退避 tile 的重试定时器（无相机事件/其它加载完成时补驱动）。 */
  retryTimer: ReturnType<typeof setTimeout> | null;
  lastTickAt: number;
  /** 最近帧 MVP（拾取/眼位/视锥消费；mercator [0,1]³ 世界域）。 */
  lastMvp: Mat4 | null;
  /** 挂载世代（sync 差分时旧代在途回调作废）。 */
  generation: number;
  /** 加载是否仍在途（终态 mounted/load_failed 落定前为 true —— 取消判定）。 */
  loadPending: boolean;
  /**
   * custom layer 是否已成功挂上 map（addLayer 未抛错）。addLayer 抛错时层
   * 从未挂上、onAdd 也从未 acquireRenderer —— 卸载不得走"层缺失"分支做
   * 归属释放（那会让共享 carrier refCount 被无偿 -1）。
   */
  layerAttached: boolean;
  /**
   * 本地表象覆盖（G3DV2-B M5，user-wins 表象层）：
   * visible=false 隐藏 / opacity∈[0.05,1] —— 不进 MapSpec（非持久
   * desired-state），同会话重挂保留；资产移除/会话切换后清空。
   */
  presentation: { visible: boolean | null; opacity: number | null };
}

export interface Scene3dPickHit {
  assetId: string;
  sourceId: string;
  tileId: string | null;
  nodeName: string | null;
  extras: unknown;
  lngLat: { lng: number; lat: number; altitudeM: number };
  /** 相机到命中点距离（米）。 */
  distanceM: number;
}

type MapLike = {
  addLayer?: (layer: unknown, beforeId?: string) => void;
  removeLayer?: (id: string) => void;
  getLayer?: (id: string) => unknown;
  on?: (event: string, handler: () => void) => void;
  off?: (event: string, handler: () => void) => void;
  triggerRepaint?: () => void;
  getCanvasContainer?: () => { clientHeight: number };
  getContainer?: () => { clientHeight: number };
  queryTerrainElevation?: (lngLat: { lng: number; lat: number }) => number | null;
  getZoom?: () => number;
} & object;

const managers = new WeakMap<object, Scene3DManager>();

export function getScene3dManager(map: object): Scene3DManager {
  let m = managers.get(map);
  if (!m) {
    m = new Scene3DManager(map as MapLike);
    managers.set(map, m);
    // dev-only 诊断柄（__scene3dAssets/__scene3dPick/__mapErrors 同款纪律：
    // 生产零暴露、journey/诊断消费）。只读面 —— describe/pick/lastMvp/
    // budgetUsage 都是观察操作，无任何写入口；journey 据此断言 pick() 射线
    // 与 lastMvp 相机一致性（GOAL-20261205-P2 WP5 修复单第 1 步）。
    if (process.env.NODE_ENV !== 'production' && typeof window !== 'undefined') {
      (window as unknown as { __scene3dManager?: unknown }).__scene3dManager = {
        describe: () => m!.describe(),
        pick: (px: number, py: number, w: number, h: number) => m!.pick(px, py, w, h),
        get lastMvp() { return m!.latestMvpSnapshot(); },
        get eye() { return m!.eyeSnapshot(); },
        frameStats: () => m!.frameStatsSnapshot(),
        budgetUsage: () => m!.budgetUsage(),
      };
    }
  }
  return m;
}

function assetRevisionKey(source: Model3dMapSpecSource): string {
  const rev = source.content_revision;
  return typeof rev === 'number' && Number.isFinite(rev)
    ? `r${rev}`
    : source.data_fingerprint ?? source.descriptor_fingerprint ?? 'r0';
}

function policyOf(asset: SceneAssetSpec, options: Scene3dSyncOptions): LodPolicyView {
  const specSse = typeof asset.lod?.max_sse === 'number' && asset.lod.max_sse > 0 ? asset.lod.max_sse : 16;
  const specTiles = typeof asset.lod?.max_visible_tiles === 'number' && asset.lod.max_visible_tiles > 0
    ? Math.floor(asset.lod.max_visible_tiles)
    : 128;
  // 机器档位：SSE 取下限（弱机更粗）、tile 上限取 min —— spec 只能收紧。
  return {
    maxSse: Math.max(specSse, options.machineMinSse ?? 0),
    maxVisibleTiles: Math.min(specTiles, options.machineMaxVisibleTiles ?? 128),
  };
}

export class Scene3DManager {
  private mounted = new Map<string, MountedAsset>();
  /** 本地图当前会话的用户表象；模型重挂时由执行端同步回灌。 */
  private presentations = new Map<string, MountedAsset['presentation']>();
  private sessionId: string | null | undefined;
  private moveHandler: (() => void) | null = null;
  /** 相机动画收敛（moveend/rotateend/pitchend）后补帧的 handler。 */
  private settleHandler: (() => void) | null = null;
  private disposed = false;
  /** 跨资产累计资源预算（G3DV2-B M3）。 */
  private readonly ledger: SceneResourceBudgetLedger;
  /** 跨资产共享下载信号量（per-asset ×4 的乘积放大收口）。 */
  private globalInFlight = 0;
  /** WebGL context lost 中（M4）：停调度，等待 restored / map 重建。 */
  private contextLost = false;
  /** 诊断柄读面：custom layer onFrame 计数与首/末帧时间（dev 观察）。 */
  private frameStats: {
    count: number; firstAt: number; lastAt: number;
    lastCamera: { lng: number; lat: number; zoom: number; pitch: number; bearing: number } | null;
  } = { count: 0, firstAt: 0, lastAt: 0, lastCamera: null };
  /** 诊断柄读面：settle 事件与补帧请求计数（dev 观察）。 */
  private settleStats = { settleEvents: 0, repaintRequests: 0 };

  constructor(
    private readonly map: MapLike,
    private readonly options: Scene3dSyncOptions = {},
  ) {
    this.ledger = new SceneResourceBudgetLedger(options.budgetLimits ?? {});
  }

  /** 幂等差分同步（MapSpec → 挂载集）。返回本次变更摘要（观察面）。 */
  sync(spec: MapSpec | null | undefined, sessionId = this.sessionId): { mounted: number; removed: number; updated: number } {
    if (this.disposed) return { mounted: 0, removed: 0, updated: 0 };
    let removedCount = 0;
    if (sessionId !== this.sessionId) {
      for (const assetId of [...this.mounted.keys()]) {
        this.unmountAsset(assetId);
        removedCount += 1;
      }
      this.presentations.clear();
      this.sessionId = sessionId;
    }
    if (this.contextLost) return { mounted: 0, removed: removedCount, updated: 0 };
    const assets = spec?.scene?.assets ?? [];
    const declaredIds = new Set(assets.map((asset) => asset?.id));
    for (const assetId of this.presentations.keys()) {
      if (!declaredIds.has(assetId)) this.presentations.delete(assetId);
    }
    const sources = spec?.sources ?? {};
    const sceneActive = !!spec?.scene && spec.scene.mode !== '2d';

    const wanted = new Map<string, SceneAssetSpec>();
    if (sceneActive) {
      for (const asset of assets) {
        if (asset && typeof asset.id === 'string' && asset.id) wanted.set(asset.id, asset);
      }
    }

    let mountedCount = 0;
    let updatedCount = 0;

    for (const assetId of [...this.mounted.keys()]) {
      if (!wanted.has(assetId)) {
        this.unmountAsset(assetId);
        removedCount += 1;
      }
    }

    for (const [assetId, asset] of wanted) {
      const sourceEntry = sources[asset.source] as Model3dMapSpecSource | undefined;
      if (!sourceEntry || sourceEntry.type !== 'model3d') {
        // coordinator 在写路径阻塞；运行到这里的只可能是恢复面旧档 → typed 降级。
        recordSceneAssetStatus(assetId, 'unavailable', 'source_missing_or_not_model3d');
        if (this.mounted.has(assetId)) {
          this.unmountAsset(assetId);
          removedCount += 1;
        }
        continue;
      }
      const revision = assetRevisionKey(sourceEntry);
      const existing = this.mounted.get(assetId);
      if (existing) {
        // review P1：basemap setStyle（非 diff 回退路径）会抹掉 custom layer
        // 且不触发 onRemove —— manager 状态与 map 实际层可能脱节。层缺失
        // 即强制重挂（幂等恢复点；getLayer 缺席 = 地图上没有 scene3d-<id>）。
        const layerAlive = (() => {
          try { return !!this.map.getLayer?.(`scene3d-${assetId}`); } catch { return false; }
        })();
        if (existing.sourceId !== asset.source || existing.revision !== revision || !layerAlive) {
          this.unmountAsset(assetId);
          removedCount += 1;
        } else {
          const visible = asset.visible !== false;
          if (existing.visible !== visible) {
            existing.visible = visible;
            this.applyPresentation(existing);
            updatedCount += 1;
          }
          const nextPlacement = this.placementOf(asset, existing.format);
          if (!matEquals(nextPlacement, existing.placement)) {
            existing.placement = nextPlacement;
            this.applyPlacement(existing);
            updatedCount += 1;
          }
          existing.lodPolicy = policyOf(asset, this.options);
          continue;
        }
      }
      void this.mountAsset(assetId, asset, sourceEntry);
      mountedCount += 1;
    }

    if (this.mounted.size > 0 && !this.moveHandler) {
      this.moveHandler = () => this.scheduleAll();
      this.map.on?.('move', this.moveHandler);
      this.map.on?.('rotate', this.moveHandler);
      this.map.on?.('pitch', this.moveHandler);
      // 相机动画收敛后补一帧（WP5 根因修复）：慢渲染环境（软件 GL / CI，
      // 实测 ~570ms/帧）下动画期间 custom layer 的帧停在中间相机 —— 地图
      // 空闲后不再重绘，lastMvp 永久滞后（拾取射线与可见几何同指过期
      // 相机：j9「hit:null + 模型不可见」）。moveend/rotateend/pitchend
      // 各请求一次重绘，保证最后一帧按最终相机渲染（幂等，快机无害）。
      this.settleHandler = () => {
        this.settleStats.settleEvents += 1;
        this.map.triggerRepaint?.();
        this.settleStats.repaintRequests += 1;
      };
      this.map.on?.('moveend', this.settleHandler);
      this.map.on?.('rotateend', this.settleHandler);
      this.map.on?.('pitchend', this.settleHandler);
    } else if (this.mounted.size === 0 && this.moveHandler) {
      this.detachMoveHandler();
    }

    return { mounted: mountedCount, removed: removedCount, updated: updatedCount };
  }

  /** 拾取：屏幕像素（CSS 像素，相对 canvas）→ 3D 命中；无命中 null。 */
  pick(px: number, py: number, canvasWidth: number, canvasHeight: number): Scene3dPickHit | null {
    const ray = this.rayFromPixel(px, py, canvasWidth, canvasHeight);
    if (!ray) return null;
    // 世界域射线（mercator [0,1]³，与 mainMatrix 同域）—— Raycaster 按各
    // mesh 的 matrixWorld（含 group 的 placement，渲染期更新）自行换算；
    // **不得**预变换到局部（Mesh.raycast 会再乘 inverse(matrixWorld) ——
    // 双重变换会让包围球早退，永远 0 命中）。
    const raycaster = new THREE.Raycaster();
    raycaster.ray.origin.set(ray.origin.x, ray.origin.y, ray.origin.z);
    raycaster.ray.direction.set(ray.direction.x, ray.direction.y, ray.direction.z);

    let best: { hit: THREE.Intersection; asset: MountedAsset } | null = null;
    for (const asset of this.mounted.values()) {
      // 表象隐藏的资产不可拾取（review R1-P2-1：three intersect 不看
      // group.visible —— 本地隐藏必须显式跳过，否则隐形资产仍开检视卡）。
      if (!asset.visible || asset.presentation.visible === false) continue;
      const targets: THREE.Object3D[] = [];
      if (asset.singleModel) {
        asset.singleModel.root.traverse((o) => { if ((o as THREE.Mesh).isMesh) targets.push(o); });
      }
      if (asset.tiles) {
        // 只检视挂载中的 tile（attached）：缓存态模型不在屏上，命中即幻影。
        for (const entry of asset.tiles.values()) {
          if (entry.model && entry.attached) {
            entry.model.root.traverse((o) => { if ((o as THREE.Mesh).isMesh) targets.push(o); });
          }
        }
      }
      const hits = raycaster.intersectObjects(targets, false);
      if (hits.length > 0 && (!best || hits[0].distance < best.hit.distance)) {
        best = { hit: hits[0], asset };
      }
    }
    if (!best) return null;
    const mesh = best.hit.object as THREE.Mesh;
    const meta = (mesh.userData?.scene3d ?? {}) as { nodeName?: string | null; extras?: unknown };
    // 命中点已在 mercator 世界（matrixWorld 域）—— 直解地理（z × 纬度周长
    // = 米，worldToLngLatAlt 内完成）。
    const worldPoint = { x: best.hit.point.x, y: best.hit.point.y, z: best.hit.point.z };
    const ll = worldToLngLatAlt(worldPoint);
    // mercator 单位 → 米：局部各向同性，×锚点纬度周长。
    const anchor = this.anchorOf(best.asset);
    const metersPerMercUnit = circumferenceAtLatitude(anchor.lat);
    return {
      assetId: best.asset.assetId,
      sourceId: best.asset.sourceId,
      tileId: typeof mesh.userData?.scene3dTileId === 'string' ? mesh.userData.scene3dTileId : null,
      nodeName: meta.nodeName ?? null,
      extras: best.hit.object.userData?.scene3dTileExtras ?? meta.extras ?? undefined,
      lngLat: ll,
      distanceM: best.hit.distance * metersPerMercUnit,
    };
  }

  /** 释放全部（map unmount / WebGL 重建路径调用）。 */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    for (const assetId of [...this.mounted.keys()]) {
      this.unmountAsset(assetId);
    }
    this.detachMoveHandler();
    this.ledger.releaseAll();
    this.presentations.clear();
  }

  /** 观察面：跨资产累计预算用量（telemetry/测试消费；零分配快照）。 */
  budgetUsage(): SceneResourceUsage {
    return this.ledger.usage();
  }

  /**
   * 本地表象覆盖（M5）：visible/opacity —— user-wins 表象层，不写 spec、
   * 不持久；spec 可见性之上收窄（spec 隐藏的资产不可经本地开关复活）。
   * 返回 false = 资产未挂载（调用方可提示）。
   */
  setAssetPresentation(
    assetId: string,
    patch: { visible?: boolean; opacity?: number },
  ): boolean {
    const asset = this.mounted.get(assetId);
    if (!asset) return false;
    if (typeof patch.visible === 'boolean') asset.presentation.visible = patch.visible;
    if (typeof patch.opacity === 'number' && Number.isFinite(patch.opacity)) {
      asset.presentation.opacity = Math.min(1, Math.max(0.05, patch.opacity));
    }
    this.presentations.set(assetId, asset.presentation);
    this.applyPresentation(asset);
    this.map.triggerRepaint?.();
    return true;
  }

  /** 表象应用到 group 与全部已挂模型（新模型挂载点同样调用）。 */
  private applyPresentation(asset: MountedAsset): void {
    asset.group.visible = asset.visible && asset.presentation.visible !== false;
    const opacity = asset.presentation.opacity;
    if (opacity !== null) {
      applyOpacityToModel(asset.singleModel, opacity);
      for (const entry of asset.tiles?.values() ?? []) applyOpacityToModel(entry.model, opacity);
    }
  }

  /** 观察面：当前挂载摘要。 */
  describe(): { assetId: string; format: string; visible: boolean; visibleEffective: boolean; tilesReady: number | null; state: string; hasRenderFrame: boolean }[] {
    return [...this.mounted.values()].map((a) => ({
      assetId: a.assetId,
      format: a.format,
      visible: a.visible,
      visibleEffective: a.visible && a.presentation.visible !== false,
      tilesReady: a.tiles ? [...a.tiles.values()].filter((t) => t.model).length : null,
      state: a.singleModel || (a.tiles && a.tileset) ? 'mounted' : 'loading',
      hasRenderFrame: !!a.lastMvp,
    }));
  }

  // ── 内部 ───────────────────────────────────────────────────────────────

  private detachMoveHandler(): void {
    if (!this.moveHandler) return;
    this.map.off?.('move', this.moveHandler);
    this.map.off?.('rotate', this.moveHandler);
    this.map.off?.('pitch', this.moveHandler);
    this.moveHandler = null;
    if (this.settleHandler) {
      this.map.off?.('moveend', this.settleHandler);
      this.map.off?.('rotateend', this.settleHandler);
      this.map.off?.('pitchend', this.settleHandler);
      this.settleHandler = null;
    }
  }

  private unmountAsset(assetId: string): void {
    const asset = this.mounted.get(assetId);
    if (!asset) return;
    asset.generation += 1; // 作废在途回调
    asset.controller.abort();
    if (asset.tickTimer) clearTimeout(asset.tickTimer);
    if (asset.retryTimer) {
      clearTimeout(asset.retryTimer);
      asset.retryTimer = null;
    }
    for (const entry of asset.tiles?.values() ?? []) {
      entry.model?.dispose();
      this.ledger.release(tileOwnerKey(assetId, entry.tile.id));
    }
    asset.singleModel?.dispose();
    // 记账释放无条件：acquire 与 build 赋值之间存在窗口，按 owner 键释放幂等。
    this.ledger.release(singleOwnerKey(assetId));
    asset.group.clear();
    // G5 泄漏修复：setStyle 清扫的 layer 不会回调 onRemove —— removeLayer
    // 会抛错且 refCount 永不归零。层已不在 map 上时显式补齐归属释放。
    const layerId = `scene3d-${assetId}`;
    let layerPresent = false;
    try { layerPresent = !!this.map.getLayer?.(layerId); } catch { layerPresent = false; }
    if (layerPresent) {
      // 正常路径：MapLibre removeLayer 同步回调 onRemove → releaseRenderer。
      try { this.map.removeLayer?.(layerId); } catch { /* 实现层异常：onRemove 语义归属 MapLibre */ }
    } else if (asset.layerAttached) {
      // 清扫路径：层已不在 map 上（setStyle 抹除且无 onRemove）—— 补齐
      // group 摘除 + refCount 归还，否则每次 setStyle 循环泄漏一份归属。
      // layerAttached=false（addLayer 抛错）时层从未挂上、onAdd 从未
      // acquireRenderer —— 无归属可释放（否则共享 carrier 被无偿 -1，
      // 同图首资产随之失去 WebGLRenderer）。
      releaseLayerOwnership(this.map, asset.group);
    }
    this.mounted.delete(assetId);
    // 终态区分（M4）：在途加载被打断 = cancelled（用户取消/revision 换代/
    // 任务中断），已落定后的移除 = unmounted。
    recordSceneAssetStatus(assetId, asset.loadPending ? 'cancelled' : 'unmounted');
  }

  /**
   * WebGL context lost（M4）：停调度、作废在途回调、释放 GPU 侧资源、
   * 资产标 context_lost。不卸载层注册（MapLibre 若存活，restored 走有限
   * 重建；MapLibre 死亡 → map-panel mapKey bump 全量重建，本方法先行
   * 释放可避免依赖 MapLibre 销毁回调）。
   */
  handleContextLost(): void {
    if (this.disposed || this.contextLost) return;
    this.contextLost = true;
    for (const asset of this.mounted.values()) {
      asset.generation += 1;
      asset.controller.abort();
      if (asset.tickTimer) clearTimeout(asset.tickTimer);
      if (asset.retryTimer) {
        clearTimeout(asset.retryTimer);
        asset.retryTimer = null;
      }
      for (const entry of asset.tiles?.values() ?? []) {
        entry.model?.dispose();
        if (entry.model) this.ledger.release(tileOwnerKey(asset.assetId, entry.tile.id));
        entry.model = null;
        entry.attached = false;
        entry.loading = false;
      }
      if (asset.singleModel) {
        asset.singleModel.dispose();
        asset.singleModel = null;
        this.ledger.release(singleOwnerKey(asset.assetId));
      }
      asset.group.clear();
      recordSceneAssetStatus(asset.assetId, 'context_lost', 'webgl_context_lost');
    }
    forceDisposeCarrier(this.map);
  }

  /**
   * WebGL context restored（M4）：有限重建 —— 复位标记后按当前 spec 幂等
   * 重挂（与 setStyle 恢复同一条差分路径；预算/退避语义复用）。
   */
  handleContextRestored(spec: MapSpec | null | undefined): void {
    if (!this.contextLost) return;
    this.contextLost = false;
    // 层注册在 lost 阶段未动，但模型已释放 —— 走完整卸载+重挂保证一致性
    //（unmountAsset 会记录 unmounted；随后 sync 记录 loading→mounted）。
    for (const assetId of [...this.mounted.keys()]) {
      this.unmountAsset(assetId);
    }
    forceDisposeCarrier(this.map); // 死 context 上的 carrier 已在 lost 退役；幂等
    this.sync(spec);
  }

  private async mountAsset(assetId: string, asset: SceneAssetSpec, source: Model3dMapSpecSource): Promise<void> {
    const format = source.format;
    recordSceneAssetStatus(assetId, 'loading', format);
    const mounted: MountedAsset = {
      assetId,
      sourceId: asset.source,
      format,
      revision: assetRevisionKey(source),
      visible: asset.visible !== false,
      lodPolicy: policyOf(asset, this.options),
      placement: this.placementOf(asset, format),
      group: new THREE.Group(),
      singleModel: null,
      tileset: null,
      tiles: null,
      prevRender: new Set<string>(),
      controller: new AbortController(),
      tickTimer: null,
      retryTimer: null,
      lastTickAt: 0,
      lastMvp: null,
      generation: 0,
      loadPending: true,
      layerAttached: false,
      presentation: this.presentations.get(assetId) ?? { visible: null, opacity: null },
    };
    this.mounted.set(assetId, mounted);
    const generation = mounted.generation;

    const customLayer = makeScene3dCustomLayer({
      assetId,
      map: this.map,
      group: mounted.group,
      placement: () => mounted.placement,
      hooks: {
        onFrame: (mvp) => {
          if (mounted.generation !== generation) return;
          mounted.lastMvp = Array.from(mvp as ArrayLike<number>) as Mat4;
          this.frameStats.count += 1;
          this.frameStats.lastAt = Date.now();
          if (this.frameStats.firstAt === 0) this.frameStats.firstAt = this.frameStats.lastAt;
          this.frameStats.lastCamera = this.cameraSnapshot();
        },
      },
      onRenderError: () => {
        if (mounted.generation === generation) {
          recordSceneAssetStatus(assetId, 'degraded', 'render_error');
        }
      },
    });
    try {
      this.map.addLayer?.(customLayer as never);
    } catch {
      mounted.loadPending = false;
      recordSceneAssetStatus(assetId, 'unavailable', 'custom_layer_rejected');
      this.unmountAsset(assetId);
      return;
    }
    mounted.layerAttached = true;
    mounted.group.visible = mounted.visible;
    this.applyPlacement(mounted);
    this.applyPresentation(mounted);

    try {
      const baseUrl = typeof source.url === 'string' && source.url ? source.url : null;
      if (!baseUrl) {
        // ref_id 水合链未供给 —— capability 声明 partial 的诚实边界。
        throw new Scene3dResourceFailure(
          'url_rejected',
          String(source.ref_id ?? ''),
          'data fabric hydration for model3d refs not yet available',
        );
      }
      // review P1（数据诚信）：datum 非椭球时披露 —— EGM96 正高与椭球高
      // 差（大地水准面差距 ±100m 量级）不换算（无格网模型），按椭球高渲染
      // 是显式降级而非静默假定。
      const datum = (asset.vertical as { datum?: string } | undefined)?.datum;
      if (datum && datum !== 'ellipsoid') {
        recordSceneAssetStatus(
          assetId, 'degraded',
          `vertical_datum_${datum}_rendered_as_ellipsoid_height`,
        );
      }
      if (format === '3dtiles') {
        await this.loadTileset(mounted, asset, baseUrl, mounted.controller.signal);
      } else {
        const buffer = await fetchBinary(baseUrl, { signal: mounted.controller.signal });
        if (mounted.generation !== generation) return;
        const parsed = await parseGltf(buffer, {
          // F417：外部 buffer 相对 glTF 地址 resolve 并过白名单后带预算下载。
          externalBufferLoader: (uri) =>
            fetchExternalGltfBuffer(baseUrl, uri, { signal: mounted.controller.signal }),
        });
        if (mounted.generation !== generation) return;
        // 跨资产累计预算（M3）：先尝试逐出不可见 tile 腾挪，仍超限则
        // typed degraded（不静默装下超预算内容）。
        const amounts = amountsOfStats(parsed.stats);
        const overDim = this.acquireWithinBudget(amounts, { assetId });
        if (overDim) {
          mounted.loadPending = false;
          recordSceneAssetStatus(assetId, 'degraded', budgetDimensionReason(overDim));
          this.unmountAsset(assetId);
          return;
        }
        const built = buildModel(parsed);
        mounted.singleModel = built;
        mounted.group.add(built.root);
        this.applyPlacement(mounted);
        this.applyPresentation(mounted);
        for (const w of parsed.warnings) recordSceneAssetStatus(assetId, 'degraded', w);
        mounted.loadPending = false;
        recordSceneAssetStatus(assetId, 'mounted', `${parsed.stats.triangles}tri`);
      }
      this.map.triggerRepaint?.();
      this.scheduleAll();
    } catch (err) {
      if (mounted.generation !== generation || mounted.controller.signal.aborted) return;
      const reason = err instanceof GltfParseError || err instanceof TilesetParseError || err instanceof Scene3dResourceFailure
        ? `${err.name}:${err.message}`.slice(0, 120)
        : String(err).slice(0, 120);
      mounted.loadPending = false;
      recordSceneAssetStatus(assetId, 'load_failed', reason);
      this.unmountAsset(assetId);
    }
  }

  private async loadTileset(
    mounted: MountedAsset,
    asset: SceneAssetSpec,
    tilesetUrl: string,
    signal: AbortSignal,
  ): Promise<void> {
    const doc = await fetchJson<unknown>(tilesetUrl, { signal });
    if (mounted.controller.signal !== signal || mounted.controller.signal.aborted) return;
    const anchor = asset.placement?.anchor ?? [0, 0];
    const parsed = parseTileset(doc, {
      tilesetUrl,
      anchor: { lng: anchor[0], lat: anchor[1] },
      // B3（评审）：复用 resource.resolveUri 的 URL 白名单（协议相对 `//`、
      // 反斜杠形态一律拒绝）—— 本地副本只查协议，绕过了 SSRF 纪律。
      resolveUri,
    });
    mounted.tileset = parsed;
    mounted.tiles = new Map<string, TileEntry>();
    collectTiles(parsed.root, mounted.tiles);
    mounted.loadPending = false;
    recordSceneAssetStatus(mounted.assetId, 'mounted', `${parsed.tileCount}tiles`);
    this.scheduleAsset(mounted, true);
  }

  private placementOf(asset: SceneAssetSpec, format: 'gltf' | 'glb' | '3dtiles'): Mat4 {
    const anchor = asset.placement?.anchor ?? [0, 0];
    let altitudeM = asset.placement?.altitude_m ?? 0;
    if (asset.placement?.ground_clamp) {
      const elev = this.map.queryTerrainElevation?.({ lng: anchor[0], lat: anchor[1] }) ?? null;
      if (typeof elev === 'number') {
        altitudeM += elev;
      } else {
        recordSceneAssetStatus(asset.id, 'degraded', 'ground_clamp_without_terrain');
      }
    }
    return buildPlacementMatrix(
      {
        anchor: [anchor[0], anchor[1]],
        altitudeM,
        headingDeg: asset.placement?.heading_deg ?? undefined,
        pitchDeg: asset.placement?.pitch_deg ?? undefined,
        rollDeg: asset.placement?.roll_deg ?? undefined,
        scale: asset.placement?.scale ?? undefined,
      },
      { format },
    );
  }

  /** placement 变更记录（渲染矩阵由 custom layer 每帧按 worldScale 应用）。 */
  private applyPlacement(mounted: MountedAsset): void {
    if (mounted.singleModel) {
      mounted.singleModel.root.matrix.identity();
      mounted.singleModel.root.matrixAutoUpdate = false;
      mounted.singleModel.root.matrixWorldNeedsUpdate = true;
    }
    this.map.triggerRepaint?.();
  }

  private scheduleAll(): void {
    for (const asset of this.mounted.values()) this.scheduleAsset(asset, false);
  }

  private scheduleAsset(mounted: MountedAsset, immediate: boolean): void {
    if (!mounted.tileset || !mounted.tiles || this.disposed || this.contextLost) return;
    const throttleMs = this.options.scheduleThrottleMs ?? 200;
    const now = Date.now();
    const run = () => {
      mounted.tickTimer = null;
      this.runSchedule(mounted);
    };
    if (immediate) {
      if (mounted.tickTimer) clearTimeout(mounted.tickTimer);
      run();
      return;
    }
    if (now - mounted.lastTickAt < throttleMs) {
      if (!mounted.tickTimer) {
        mounted.tickTimer = setTimeout(run, throttleMs - (now - mounted.lastTickAt));
      }
      return;
    }
    run();
  }

  private runSchedule(mounted: MountedAsset): void {
    const tileset = mounted.tileset;
    const tiles = mounted.tiles;
    if (!tileset || !tiles) return;
    mounted.lastTickAt = Date.now();
    const canvasH = this.canvasHeight();

    const eye = this.eyeFromMvp(mounted.lastMvp);
    if (!eye) return; // 首帧未渲染：等 onFrame 提供矩阵
    // 世界域 = mercator [0,1]³（与 lastMvp/mainMatrix 同域）—— placement
    // 直用，不再 ×worldScale 进像素域。
    const eyeEnu = worldToEnu(mounted.placement, eye);

    const worldPlanes = mounted.lastMvp ? frustumPlanesFromMat4(mounted.lastMvp) : null;
    const enuPlanes = worldPlanes
      ? worldPlanes.map((p) => planeToLocalSpace(p, mounted.placement))
      : null;

    const loadedSet = new Set<string>();
    for (const [id, entry] of tiles) if (entry.model) loadedSet.add(id);

    const decision = scheduleTiles(
      tileset.root,
      {
        eyeEnu,
        frustumPlanes: enuPlanes,
        viewportHeightPx: canvasH,
        fovRad: 0.6435, // MapLibre 缺省 fov（36.87°）
      },
      mounted.lodPolicy,
      loadedSet,
      mounted.prevRender,
    );
    mounted.prevRender = decision.render;

    // 卸载 = 摘挂但**保留模型**（tile 缓存 LRU 语义：相机在 SSE 阈值附近
    // 抖动时零网络重取；释放交给 evictTileLru/evictForBudget）。entry 始终
    // 保留（review P0：删 entry 会让调度器后续选中该 tile 时静默跳过）。
    const now = Date.now();
    for (const id of decision.unload) {
      const entry = tiles.get(id);
      if (!entry || !entry.model || !entry.attached) continue;
      mounted.group.remove(entry.model.root);
      entry.attached = false;
      entry.lastUsed = now;
    }
    // 回归重挂：render 集内已有缓存模型的 tile 直接复挂（缓存命中）。
    for (const id of decision.render) {
      const entry = tiles.get(id);
      if (!entry || !entry.model) continue;
      if (!entry.attached) {
        entry.attached = true;
        mounted.group.add(entry.model.root);
      }
      entry.lastUsed = now;
    }
    this.evictTileLru(mounted);

    const maxLoads = this.options.maxConcurrentTileLoads ?? 4;
    for (const id of decision.load) {
      // 跨资产共享信号量：N 资产 × per-asset 上限的乘积放大在此收口。
      if (this.globalInFlight >= maxLoads) break;
      const entry = tiles.get(id);
      if (!entry || entry.loading) continue;
      // 失败退避：30s TTL 内不重试同一失败 tile（相机静止时不空转）。
      if (entry.failedAt !== null && now - entry.failedAt < 30_000) continue;
      // 预算退避（短）：压力解除后即可恢复，不需要相机事件。
      if (entry.budgetDeferredAt !== null && now - entry.budgetDeferredAt < TILE_BUDGET_BACKOFF_MS) continue;
      void this.loadTile(mounted, entry);
    }
    this.map.triggerRepaint?.();
  }

  private async loadTile(mounted: MountedAsset, entry: TileEntry): Promise<void> {
    if (!entry.tile.contentUri || entry.loading) return;
    entry.loading = true;
    this.globalInFlight += 1;
    const generation = mounted.generation;
    try {
      const buffer = await fetchBinary(entry.tile.contentUri, {
        signal: mounted.controller.signal,
      });
      if (mounted.generation !== generation) return;
      const parsed = await parseGltf(buffer);
      if (mounted.generation !== generation) return;
      // review P1：加载完成时核对仍在 render 集 —— 相机已移走的 tile
      // 不入 group（否则 REPLACE 父子同屏 z-fighting，且永不被 unload 差集
      // 清除）。entry 保留（可在需要时重载）。
      if (!mounted.prevRender.has(entry.tile.id)) {
        recordSceneAssetStatus(mounted.assetId, 'degraded', `tile_expired:${entry.tile.id}`);
        return;
      }
      // 累计预算（M3）：超限先逐出不可见 tile；仍超限则本 tile 延后
      //（budgetDeferred 短退避）—— 单 tile 不击穿全局预算也不标失败。
      const amounts = amountsOfStats(parsed.stats);
      const overDim = this.acquireWithinBudget(amounts, {
        assetId: mounted.assetId,
        tileId: entry.tile.id,
      });
      if (overDim) {
        entry.budgetDeferredAt = Date.now();
        // 退避后若无相机事件、也无其它 tile 加载完成来再触发调度（末位
        // 延后的 tile 正是这种情形），deferred tile 永不重试、画面留洞 ——
        // 补一个退避窗口后的重试定时器。
        if (!mounted.retryTimer && !this.disposed && !this.contextLost) {
          mounted.retryTimer = setTimeout(() => {
            mounted.retryTimer = null;
            this.scheduleAsset(mounted, true);
          }, TILE_BUDGET_BACKOFF_MS);
        }
        recordSceneAssetStatus(
          mounted.assetId, 'degraded',
          `${budgetDimensionReason(overDim)}:${entry.tile.id}`,
        );
        return;
      }
      let built: BuiltModel;
      try {
        built = buildModel(parsed);
      } catch (err) {
        // 记账归还（review R1-P3-4：acquire→build 抛错窗口不归还会在 30s
        // 退避重试下叠加幻影占用；release 按 owner 键幂等）。
        this.ledger.release(tileOwnerKey(mounted.assetId, entry.tile.id));
        throw err;
      }
      entry.model = built;
      entry.attached = true;
      // OGC 3D Tiles 1.1：tile 的 glTF 内容依规范是 y-up —— 运行时施加
      // y-up→z-up（tile 帧是 z-up ENU；等价 CesiumJS Y_UP_TO_Z_UP）。
      built.root.matrix.fromArray(
        multiplyMat4(entry.tile.localToEnu, gltfToEnuFix()) as Mat4,
      );
      built.root.matrixAutoUpdate = false;
      built.root.matrixWorldNeedsUpdate = true;
      built.root.traverse((o) => {
        if ((o as THREE.Mesh).isMesh) {
          (o.userData as Record<string, unknown>).scene3dTileId = entry.tile.id;
          (o.userData as Record<string, unknown>).scene3dTileExtras = entry.tile.extras;
        }
      });
      mounted.group.add(built.root);
      entry.lastUsed = Date.now();
      this.applyPresentation(mounted); // 表象（透明度）覆盖新挂 tile
      this.map.triggerRepaint?.();
      this.scheduleAsset(mounted, true); // 渐进细化再调度
    } catch {
      if (mounted.generation === generation && !mounted.controller.signal.aborted) {
        entry.failedAt = Date.now();
        recordSceneAssetStatus(mounted.assetId, 'degraded', `tile_load_failed:${entry.tile.id}`);
      }
    } finally {
      entry.loading = false;
      this.globalInFlight = Math.max(0, this.globalInFlight - 1);
    }
  }

  private evictTileLru(mounted: MountedAsset): void {
    const cap = this.options.tileCacheSize ?? 96;
    const tiles = mounted.tiles;
    if (!tiles) return;
    // 缓存 = 全部已解析模型（挂载 + 摘挂）；挂载中（attached）受保护。
    const cached = [...tiles.values()]
      .filter((t) => t.model)
      .sort((a, b) => a.lastUsed - b.lastUsed);
    let excess = cached.length - cap;
    for (const entry of cached) {
      if (excess <= 0) break;
      if (entry.attached) continue;
      entry.model?.dispose();
      if (entry.model) mounted.group.remove(entry.model.root);
      // LRU 语义：驱逐模型、保留 entry —— tile 可按 SSE 重新加载。
      entry.model = null;
      entry.attached = false;
      this.ledger.release(tileOwnerKey(mounted.assetId, entry.tile.id));
      excess -= 1;
    }
  }

  /**
   * 预算执行（M3）：计入 `pending` 前先逐出不可见 tile（跨资产 LRU）腾挪；
   * 腾挪后在预算内 → 记账到 owner 并返回 null；仍超限 → 不记账，返回超限
   * 维度（调用方 typed degraded / 延后）。
   */
  private acquireWithinBudget(
    pending: ResourceBudgetAmounts,
    owner: { assetId: string; tileId?: string },
  ): ReturnType<SceneResourceBudgetLedger['wouldExceed']> {
    this.evictForBudget(pending);
    const overDim = this.ledger.wouldExceed(pending);
    if (overDim) return overDim;
    this.ledger.acquire(
      owner.tileId ? tileOwnerKey(owner.assetId, owner.tileId) : singleOwnerKey(owner.assetId),
      pending,
    );
    return null;
  }

  /**
   * 跨资产逐出不可见 tile 直到 `pending` 可计入或无可逐出。
   * 已知窗口（review R1-P3-6）：prevRender 以 200ms 节流刷新 —— 相机刚
   * 移入的新可见 tile 在窗口内可能被按旧 render 集逐出（下一 tick 自愈
   * 重载；自限瞬态，非不变量违约的常态路径）。
   */
  private evictForBudget(pending: ResourceBudgetAmounts): void {
    for (;;) {
      const overDim = this.ledger.wouldExceed(pending);
      if (!overDim) return;
      // 候选：已缓存模型 + 未挂载（可见内容受保护；attached 即在屏）。
      const candidates: { asset: MountedAsset; entry: TileEntry }[] = [];
      for (const asset of this.mounted.values()) {
        if (!asset.tiles) continue;
        for (const entry of asset.tiles.values()) {
          if (entry.model && !entry.attached) {
            candidates.push({ asset, entry });
          }
        }
      }
      if (candidates.length === 0) return;
      candidates.sort((a, b) => a.entry.lastUsed - b.entry.lastUsed);
      const { asset, entry } = candidates[0];
      asset.group.remove(entry.model!.root);
      entry.model!.dispose();
      entry.model = null;
      entry.attached = false;
      this.ledger.release(tileOwnerKey(asset.assetId, entry.tile.id));
    }
  }

  /** 锚点地理位（placement 平移分量反解；[0,1] mercator 域）。 */
  private anchorOf(mounted: MountedAsset): { lng: number; lat: number } {
    const w: WorldCoord = { x: mounted.placement[12], y: mounted.placement[13], z: mounted.placement[14] };
    const ll = worldToLngLatAlt(w);
    return { lng: ll.lng, lat: ll.lat };
  }

  private canvasHeight(): number {
    const el = this.map.getCanvasContainer?.() ?? this.map.getContainer?.();
    return el?.clientHeight ?? 800;
  }

  /**
   * 眼位反解：取两条 NDC 像素射线（中心 + 边缘）的最近点 —— 透视射线
   * 共源於眼，最近点即眼位（maplibre 相机模型：透视投影）。
   */
  private eyeFromMvp(mvp: Mat4 | null): WorldCoord | null {
    if (!mvp) return null;
    const inv = invertMat4(mvp);
    if (!inv) return null;
    const rayA = rayThroughNdc(inv, 0, 0);
    const rayB = rayThroughNdc(inv, 1, 0.5);
    if (!rayA || !rayB) return null;
    const p = closestPointBetweenLines(rayA, rayB);
    return p ?? rayA.origin;
  }

  private rayFromPixel(
    px: number,
    py: number,
    canvasW: number,
    canvasH: number,
  ): { origin: WorldCoord; direction: WorldCoord } | null {
    const mvp = this.latestMvp();
    if (!mvp) return null;
    const inv = invertMat4(mvp);
    if (!inv) return null;
    const ndcX = (px / Math.max(canvasW, 1)) * 2 - 1;
    const ndcY = 1 - (py / Math.max(canvasH, 1)) * 2;
    return rayThroughNdc(inv, ndcX, ndcY);
  }

  private latestMvp(): Mat4 | null {
    for (const asset of this.mounted.values()) {
      if (asset.lastMvp) return asset.lastMvp;
    }
    return null;
  }

  /** 诊断柄读面：rayFromPixel 实际使用的 lastMvp 快照（只读）。 */
  latestMvpSnapshot(): Mat4 | null {
    return this.latestMvp();
  }

  /** 诊断柄读面：从 lastMvp 反解的眼位（与 pick/rayFromPixel 同一套数学）。 */
  eyeSnapshot(): WorldCoord | null {
    return this.eyeFromMvp(this.latestMvp());
  }

  /** 诊断柄读面：custom layer 帧统计快照（只读）。 */
  frameStatsSnapshot(): {
    count: number; firstAt: number; lastAt: number;
    lastCamera: { lng: number; lat: number; zoom: number; pitch: number; bearing: number } | null;
    settleEvents: number; repaintRequests: number;
  } {
    return { ...this.frameStats, lastCamera: this.frameStats.lastCamera ? { ...this.frameStats.lastCamera } : null, ...this.settleStats };
  }

  /** 诊断辅助：读当前 map 相机快照（无写面）。 */
  private cameraSnapshot(): { lng: number; lat: number; zoom: number; pitch: number; bearing: number } | null {
    const m = this.map as unknown as {
      getCenter?: () => { lng: number; lat: number } | null;
      getZoom?: () => number;
      getPitch?: () => number;
      getBearing?: () => number;
    };
    try {
      const c = m.getCenter?.();
      if (!c) return null;
      return {
        lng: c.lng, lat: c.lat,
        zoom: m.getZoom?.() ?? -1,
        pitch: m.getPitch?.() ?? -1,
        bearing: m.getBearing?.() ?? -1,
      };
    } catch {
      return null;
    }
  }
}

// ── 纯工具 ───────────────────────────────────────────────────────────────

function rayThroughNdc(inv: Mat4, ndcX: number, ndcY: number): { origin: WorldCoord; direction: WorldCoord } | null {
  const unproject = (z: number): WorldCoord | null => {
    const e = applyMat4Point(inv, ndcX, ndcY, z);
    if (!Number.isFinite(e[3]) || e[3] === 0) return null;
    return { x: e[0] / e[3], y: e[1] / e[3], z: e[2] / e[3] };
  };
  const near = unproject(-1);
  const far = unproject(1);
  if (!near || !far) return null;
  const dx = far.x - near.x;
  const dy = far.y - near.y;
  const dz = far.z - near.z;
  const len = Math.hypot(dx, dy, dz);
  if (len === 0 || !Number.isFinite(len)) return null;
  return { origin: near, direction: { x: dx / len, y: dy / len, z: dz / len } };
}

/** 两直线最近点（a 为结果点；两射线同源时最近点 = 眼）。 */
function closestPointBetweenLines(
  a: { origin: WorldCoord; direction: WorldCoord },
  b: { origin: WorldCoord; direction: WorldCoord },
): WorldCoord | null {
  const w0 = {
    x: a.origin.x - b.origin.x,
    y: a.origin.y - b.origin.y,
    z: a.origin.z - b.origin.z,
  };
  const u = a.direction;
  const v = b.direction;
  const a01 = u.x * v.x + u.y * v.y + u.z * v.z;
  const b00 = v.x * v.x + v.y * v.y + v.z * v.z;
  const c00 = w0.x * v.x + w0.y * v.y + w0.z * v.z;
  const denom = 1 - a01 * a01 / (b00 || 1);
  if (Math.abs(denom) < 1e-9) return null;
  const s = (a01 * c00 / (b00 || 1) - (w0.x * u.x + w0.y * u.y + w0.z * u.z)) / denom;
  return {
    x: a.origin.x + u.x * s,
    y: a.origin.y + u.y * s,
    z: a.origin.z + u.z * s,
  };
}

function applyMat4Point(m: Mat4, x: number, y: number, z: number): [number, number, number, number] {
  return [
    m[0] * x + m[4] * y + m[8] * z + m[12],
    m[1] * x + m[5] * y + m[9] * z + m[13],
    m[2] * x + m[6] * y + m[10] * z + m[14],
    m[3] * x + m[7] * y + m[11] * z + m[15],
  ];
}

function transformPoint(m: Mat4, p: { x: number; y: number; z: number }): WorldCoord {
  const e = applyMat4Point(m, p.x, p.y, p.z);
  const w = e[3] || 1;
  return { x: e[0] / w, y: e[1] / w, z: e[2] / w };
}

function worldToEnu(placement: Mat4, world: WorldCoord): WorldCoord {
  const inv = invertMat4(placement);
  if (!inv) return { x: 0, y: 0, z: 0 };
  return transformPoint(inv, world);
}

function collectTiles(tile: TileNode, into: Map<string, TileEntry>): void {
  if (tile.contentUri) {
    into.set(tile.id, { tile, model: null, attached: false, loading: false, lastUsed: 0, failedAt: null, budgetDeferredAt: null });
  }
  for (const c of tile.children) collectTiles(c, into);
}

/** 预算记账 owner 键：单模型 / tile（与释放路径一一对应）。 */
function singleOwnerKey(assetId: string): string {
  return `${assetId}\u0000single`;
}

function tileOwnerKey(assetId: string, tileId: string): string {
  return `${assetId}\u0000${tileId}`;
}

/** 表象透明度：遍历挂模型材质（transparent 开关随 1.0 边界）。 */
function applyOpacityToModel(model: BuiltModel | null, opacity: number): void {
  if (!model) return;
  model.root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const mat = mesh.material as THREE.MeshStandardMaterial | undefined;
    if (mat && typeof mat.opacity === 'number') {
      mat.transparent = opacity < 1;
      mat.opacity = opacity;
      mat.needsUpdate = true;
    }
  });
}

function matEquals(a: Mat4, b: Mat4): boolean {
  for (let i = 0; i < 16; i++) if (a[i] !== b[i]) return false;
  return true;
}
