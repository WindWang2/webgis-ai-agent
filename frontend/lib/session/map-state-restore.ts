import { boundsFromCenterZoom } from '@/lib/map-components/geo-anchor';
/**
 * Session map-state restore — 会话恢复 / 分享页（/story）共用的图层还原逻辑。
 *
 * #552 之前该逻辑只存在于 use-workspace-session 的 selectSession 内部，/story
 * 分享页「地图永远空白」：页面只拉 messages，从不恢复 map-state。抽成单一事实
 * 来源后，两条路径（主应用会话切换 / 分享回放页）渲染同一份最终地图快照。
 *
 * 语义（与 selectSession 原实现逐字段一致）：
 *   - post-reconcile 观察态（_cartographic_observation）是指纹匹配时的最终
 *     快照，优先于 turn-start 的 `layers`；
 *   - 旧会话无运行态证据时回退持久化 `layers`；
 *   - ref 图层：MVT-capable 且超阈值 → 由瓦片端点显示（_tileUrl），否则整包
 *     GeoJSON 拉取回填（SEC-08：匿名会话带 ownerToken）。
 */
import { buildMvtTileUrl } from '@/lib/map-kit/tile-url';
import { buildLoadPlan } from '@/lib/data-plane/plan';
import { requestRefFC } from '@/lib/data-plane/ref-service';
import type { GeoJSONFeatureCollection, MapActionPayload } from '@/lib/types';
import type { Layer, RefDescriptor } from '@/lib/types/layer';
import type { LegendSpec } from '@/lib/map-kit/types';
import { getPendingRemoved } from '@/lib/mapspec/session-cursor';
import { useHudStore } from '@/lib/store/useHudStore';
import { hydrateWorkbenchFromSpec } from '@/lib/workbench/persistence';
import { useToastStore } from '@/components/ui/toast';
import { devOnly } from '@/lib/utils/logger';
import { t } from '@/lib/i18n/t';
import { commitMapSpecDocument } from '@/lib/mapspec/session-cursor';
import { ingestRenderWork } from '@/lib/render-protocol/render-work';

export function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException && err.name === 'AbortError')
    || (err instanceof Error && err.name === 'AbortError');
}

export function reportLayerFetchFailure(context: string, layerLabel: string, err: unknown): void {
  if (isAbortError(err)) return;
  devOnly.error(context, err);
  useToastStore.getState().addToast(
    t('map.layerDataFailed', { label: layerLabel }),
    'error',
  );
}

/**
 * 恢复面的运行时图层行：HUD `Layer` + runtime-evidence 采集的旁路证据字段
 * （观察态/持久化把行原样回放，完整证据词表见 mapspec-runtime/runtime-evidence.ts）。
 */
export type RestoredLayerRow = Layer & {
  /** 观测行对应的 HUD store 行 id（runtime-evidence 采集）。 */
  runtime_store_id?: string;
  /** heatmap 栅格通道证据：有 raster 即按 heatmap 渲染。 */
  raster_image?: string;
  raster_bbox?: [number, number, number, number];
  projection_fingerprint?: string;
  repair_action_id?: string;
  intent_generation?: number;
};

/**
 * 恢复面的 MapSpec 图层投影。committed/持久化 spec 图层除 generated schema
 * （mapspec-compiler/types.generated.ts）字段外还带后端直写盖章的旁路字段
 * （pipeline.py 落 name/provenance/_descriptor），旧会话更可能缺任何 schema
 * 必填键 —— 恢复链路全程防御式读取（`String(x?.id || '')`/`??` 兜底），因此
 * 这里只声明消费键且全部可选，不复用要求完整 schema 的 MapSpecLayer。
 */
export type RestoredSpecLayer = {
  id?: string;
  source?: string;
  type?: string;
  name?: string;
  title?: string;
  layout?: { visibility?: string };
  paint?: Record<string, unknown>;
  legend_spec?: LegendSpec & { title?: string };
  provenance?: { algorithm?: string };
  _descriptor?: RefDescriptor;
};

/** 恢复消费的 source 键：ref_id（data_fabric 契约）、content_revision
 *  （geojson 契约）与后端旁路 ref。 */
export type RestoredSpecSource = {
  type?: string;
  ref_id?: string;
  ref?: string;
  content_revision?: number;
};

/**
 * 持久化 map-state 的 MapSpec 恢复投影。用 type 别名（而非 interface）以保证
 * 可赋给 `Record<string, unknown>`（hydrateWorkbenchFromSpec 的入参形态）；
 * 旧会话可能缺 version/sources，故只声明恢复消费的键。
 */
export type RestoredMapSpec = {
  layers?: RestoredSpecLayer[];
  sources?: Record<string, RestoredSpecSource>;
  view?: {
    center?: number[];
    zoom?: number;
    bearing?: number;
    pitch?: number;
    framed?: boolean;
  };
};

/** 持久化 map-state 中 restore 消费的形状。 */
export interface SessionMapState {
  base_layer?: string | null;
  base_layer_mute?: number | null;
  viewport?: {
    center?: [number, number];
    zoom?: number;
    bearing?: number;
    pitch?: number;
  } | null;
  layers?: RestoredLayerRow[];
  mapspec?: RestoredMapSpec;
  _cartographic_mutation_revision?: number;
  _current_cartographic_fingerprint?: string;
  _cartographic_observation?: { mapspec_fingerprint?: string; layers?: RestoredLayerRow[] };
  /** ADR-0225：恢复面携带的执行信封（render_work.v1；防御式解析）。 */
  render_work?: unknown;
}

/** 观察态是否为当前代次（指纹匹配才算数，旧代次观察不得覆盖权威 layers）。 */
function observationIsCurrent(state: SessionMapState): boolean {
  const observation = state._cartographic_observation;
  return (
    typeof state._current_cartographic_fingerprint === 'string'
    && typeof observation?.mapspec_fingerprint === 'string'
    && observation.mapspec_fingerprint === state._current_cartographic_fingerprint
  );
}

/**
 * 挑选要恢复的图层：指纹匹配的观察态（最终快照）优先；否则回退持久化 layers。
 */
export function selectLayersToRestore(state: SessionMapState): RestoredLayerRow[] {
  const observation = state._cartographic_observation;
  const observedLayers = observationIsCurrent(state) && observation && Array.isArray(observation.layers)
    ? observation.layers
    : [];
  return observedLayers.length > 0 ? observedLayers : (state.layers || []);
}

/** Desired camera only when MapSpec.view was an explicit frame (ADR-0057). */
export function selectCameraToRestore(
  state: SessionMapState,
): {
  center: [number, number];
  zoom?: number;
  bearing?: number;
  pitch?: number;
} | null {
  const view = state.mapspec?.view;
  if (!view || view.framed !== true) return null;
  const center = view.center;
  if (!Array.isArray(center) || center.length < 2) return null;
  if (typeof center[0] !== 'number' || typeof center[1] !== 'number') return null;
  return {
    center: [center[0], center[1]],
    zoom: typeof view.zoom === 'number' ? view.zoom : undefined,
    bearing: typeof view.bearing === 'number' ? view.bearing : undefined,
    pitch: typeof view.pitch === 'number' ? view.pitch : undefined,
  };
}

export function presentationFromMapSpec(
  mapspec: RestoredMapSpec | null | undefined,
  layerId: string,
): { visible?: boolean; opacity?: number } {
  const layers = mapspec?.layers;
  if (!Array.isArray(layers) || !layerId) return {};
  const match = layers.find((layer) => {
    const id = String(layer?.id || '');
    return id === layerId || id.startsWith(`${layerId}__`);
  });
  if (!match) return {};
  const next: { visible?: boolean; opacity?: number } = {};
  const visibility = match.layout?.visibility;
  if (visibility === 'none') next.visible = false;
  if (visibility === 'visible') next.visible = true;
  const paint = match.paint && typeof match.paint === 'object' ? match.paint : {};
  const opacity = paint.opacity ?? paint['circle-opacity'] ?? paint['fill-opacity']
    ?? paint['line-opacity'] ?? paint['raster-opacity'] ?? paint['heatmap-opacity'];
  if (typeof opacity === 'number') next.opacity = opacity;
  return next;
}

export function buildLayerFromRestored(
  observed: RestoredLayerRow,
  sessionId: string,
  mapspecFingerprint?: string,
  mapspec?: RestoredMapSpec,
): RestoredLayerRow {
  const refId = observed._refId;
  const runtimeId = observed.runtime_store_id ?? refId ?? observed.id;
  const rasterSource = (
    typeof observed.raster_image === 'string'
    && Array.isArray(observed.raster_bbox)
    && observed.raster_bbox.length === 4
  ) ? {
      image: observed.raster_image,
      bbox: observed.raster_bbox,
    } : null;
  const base = {
    id: runtimeId,
    name: observed.name ?? `分析结果: ${observed.id}`,
    type: rasterSource
      ? 'heatmap'
      : ['vector', 'raster', 'tile', 'heatmap'].includes(observed.type)
        ? observed.type
        : 'vector',
    visible: observed.visible !== false,
    opacity: typeof observed.opacity === 'number' ? observed.opacity : 1,
    group: observed.group ?? 'analysis',
    source: rasterSource ?? ({
      type: 'FeatureCollection',
      features: [],
      metadata: { ref_id: refId },
    } as GeoJSONFeatureCollection),
    style: observed.style,
    legend_spec: observed.legend_spec,
    _refId: refId,
    _descriptor: observed._descriptor,
    _tileUrl: refId
      ? buildMvtTileUrl(refId, sessionId, observed._descriptor?.content_revision)
      : undefined,
    _mapspecFingerprint: mapspecFingerprint,
    _mapspecLayerId: observed.id,
    _mapspecProjectionFingerprint: observed.projection_fingerprint,
    _mapspecRepairActionId: observed.repair_action_id,
    _intentGeneration: typeof observed.intent_generation === 'number'
      ? observed.intent_generation
      : undefined,
  };
  return { ...base, ...presentationFromMapSpec(mapspec, String(observed.id ?? runtimeId)) };
}

export interface RestoreMapLayersOptions {
  sessionId: string;
  /** SEC-08：匿名会话的图层引用数据同样受 owner_token 保护。 */
  token?: string | null;
  signal?: AbortSignal;
}

/**
 * Live 会话的 committed MapSpec → HUD 行镜像（2026-08-25 会话回归）。
 * webgis_map_product / webgis_layer_upsert 等后端直写图层只落 MapSpec，
 * 不经 tool_result 的 addLayer 路径 → 图层面板看不到它们，ref 定向的
 * set_layer_status / finalize_display 也因 store 无行而漏网（POI 点隐藏
 * 失败即此因）。committed spec 提交时给缺行的图层补一行：行上带
 * `_mapspecLayerId`（开关/删除走 user-mutation 的 presentation/removed
 * 路径）与 `_refId`（数据由 ref-source-resolver 回填）。幂等——按 id
 * 与 `_mapspecLayerId` 双重去重，重复提交零副作用。
 *
 * V7（审计 §1-C）：再按 `_refId` 第三重去重 —— SSE 挂载的 HUD 行
 * （无 runtime_patch 时没有 `_mapspecLayerId`）与 committed spec 的
 * product-* 镜像行可指向同一份 ref 数据；此前只按 id 去重会产出两行，
 * 地图渲两份、任一眼睛开关只遮住一份（显隐失真的第二个来源）。命中
 * ref 且该行尚未绑定 spec 时，回填 `_mapspecLayerId` 到既有行（用户
 * 可辨识的名字保留），不再新增镜像行；已绑定 spec 的行不参与 ref
 * 去重，spec 内 `id__variant` 同 ref 变体层不受影响。
 */
export function syncSpecLayersToStore(
  mapspec: RestoredMapSpec | null | undefined,
  sessionId: string | undefined,
  options: { committedTurn?: number } = {},
): void {
  const specLayers = mapspec?.layers;
  if (!Array.isArray(specLayers)) return;
  // #1078(G-9): 空层集不再早退 —— 全部层被移除时镜像行同样需要修剪，
  // 只有 add 循环天然跳过。

  const storeLayers = useHudStore.getState().layers ?? [];
  const known = new Set<string>();
  // refId → 尚未绑定 spec 的 HUD 行（SSE addLayer 无 runtime_patch 的形态）。
  const unboundByRef = new Map<string, Layer>();
  for (const row of storeLayers) {
    known.add(String(row.id));
    if (row._mapspecLayerId) known.add(String(row._mapspecLayerId));
    else if (row._refId && !unboundByRef.has(String(row._refId))) {
      unboundByRef.set(String(row._refId), row);
    }
  }

  // P1（幽灵面板行修复）：用户删除图层触发 double-superseded 时 pendingRemoved
  // 保留压制 compose（地图不渲被删层），但 committed spec 仍含已删层；下一个
  // 带 mapspec 的 SSE 事件若把同一层 re-add 为 store 行，面板重现幽灵行而地图
  // 不渲（pendingRemoved 仍过滤 compose）。跳过所有刚被 pendingRemoved 压制的
  // id 上的镜像（包括 alias），直到 pending 随下次收敛被清。
  const pendingIds = new Set(getPendingRemoved().map((pid) => String(pid)));

  for (const raw of specLayers) {
    const layer = raw;
    const id = String(layer?.id || '');
    if (!id || known.has(id)) continue;
    if (pendingIds.has(id)) continue;
    const source: RestoredSpecSource = mapspec?.sources?.[String(layer.source || '')] ?? {};
    const refId = typeof source?.ref_id === 'string' ? source.ref_id
      : typeof source?.ref === 'string' ? source.ref : undefined;
    // V7：同一 ref 的未绑定 HUD 行 —— 回填绑定而非加第二行（两行/两份渲染
    // 分叉的根因）。服务端 presentation 一并落到该行（source:'server'，保留
    // 认证语义）。known 补记防同轮后续 spec 事件重复回填。
    const unbound = refId ? unboundByRef.get(refId) : undefined;
    if (unbound) {
      const presentation = presentationFromMapSpec(mapspec, id);
      useHudStore.getState().updateLayer(
        String(unbound.id),
        {
          _mapspecLayerId: id,
          _refId: unbound._refId ?? refId,
          ...(presentation.visible !== undefined ? { visible: presentation.visible } : {}),
          ...(presentation.opacity !== undefined ? { opacity: presentation.opacity } : {}),
          // 绑定行即当轮 spec 层的渲染载体——与新落镜像行同纪律携带轮次
          // 标记；否则它永远"第 0 轮"，同轮任一后续展示即被 turn-focus
          // 停驻（final20 open15 死锁：19 行全灭无一幸存渲染载体）。
          ...(options.committedTurn !== undefined ? { _specCommittedTurn: options.committedTurn } : {}),
        },
        { source: 'server' },
      );
      known.add(id);
      // 绑定后该行不再参与后续 ref 命中（一行只绑一个 spec 层）。
      // unbound 仅在 refId 为 string 时才可能命中（unboundByRef 按 refId 键）。
      unboundByRef.delete(refId as string);
      continue;
    }
    // 命名链：spec 自带 name/title → legend 标题 → 算法语义名 → id 兜底。
    // 之前 product-* 直写层只能得到 "分析结果: <uuid 后缀>"，用户在面板
    // 里根本认不出哪个是 POI 查询结果。
    const algorithm = layer?.provenance?.algorithm;
    const name = String(
      layer.name
      || layer.title
      || layer?.legend_spec?.title
      || (algorithm === 'webgis_map_product' ? '地图产品图层' : '')
      || (algorithm ? `分析结果: ${algorithm}` : '')
      || `分析结果: ${id}`,
    );
    const presentation = presentationFromMapSpec(mapspec, id);
    useHudStore.getState().addLayer({
      id,
      name,
      type: layer.type === 'heatmap' || layer.type === 'raster' ? layer.type : 'vector',
      visible: presentation.visible !== false,
      opacity: typeof presentation.opacity === 'number' ? presentation.opacity : 1,
      group: 'analysis',
      source: {
        type: 'FeatureCollection',
        features: [],
        metadata: { ref_id: refId },
      } as GeoJSONFeatureCollection,
      _refId: refId,
      legend_spec: layer?.legend_spec,
      _mapspecLayerId: id,
      // Agent 轮内经 step_result 新落 committed spec 的层（flow 产品、无
      // geojson_ref 的直写层）只走镜像行、不经 addLayer 的展示标记。记下它
      // 落图的轮次：turn-focus 据此不把它当旧轮层收起（视觉闭环 QA Case 9：
      // 流向边层在专题层挂载后整层消失）。会话恢复路径不传，保持“存量层
      // 视为第 0 轮”的让位语义。
      ...(options.committedTurn !== undefined ? { _specCommittedTurn: options.committedTurn } : {}),
      _tileUrl: refId && sessionId
        ? buildMvtTileUrl(refId, sessionId,
            // P3-1: spec-restore has no HUD descriptor — read the revision the
            // backend stamps onto the MapSpec source entry (pipeline.py).
            (typeof source?.content_revision === 'number'
              ? source.content_revision
              : layer?._descriptor?.content_revision))
        : undefined,
    });
    known.add(id);
  }

  // #1078(G-9): spec 已不存在的层镜像行修剪 —— 后端驱动的层集改写（模板
  // 应用/替换/其它客户端突变）后，compose 已不渲该层面板行残留；勾选它
  // 会对服务端未知层发 patch。会话重入本就自愈（restore 的 allowedIds
  // 过滤），live 路径此前只增不删。保留：pending 压制行 / 过程层行 /
  // 非 spec 镜像的自建行（无 _mapspecLayerId 且 id 不在 spec——用户命令层）。
  // B1（workbench-v4）：修剪必须基于**当前** store —— 上方 add 循环刚镜像的
  // 行不在 add 前快照里，用旧快照过滤会把同轮新增行一并抹掉（一个 spec
  // 事件既 add X 又 remove Y 时，X 被吞到下一个事件才自愈）。
  const currentLayers = useHudStore.getState().layers ?? [];
  const specIds = new Set(specLayers.map(
    (raw) => String(raw?.id || ''),
  ));
  const keepRows = currentLayers.filter((row) => {
    if (!row._mapspecLayerId) return true;
    if (pendingIds.has(String(row._mapspecLayerId))) return true;
    const mirrored = specIds.has(String(row._mapspecLayerId))
      || specIds.has(String(row.id));
    return mirrored;
  });
  if (keepRows.length !== currentLayers.length) {
    useHudStore.getState().setLayers(keepRows);
  }
}

/** 把会话 map-state 的图层部分应用到 HUD store（含 ref 数据回填）。 */
export async function restoreSessionMapLayers(
  state: SessionMapState,
  opts: RestoreMapLayersOptions,
): Promise<void> {
  commitMapSpecDocument(state.mapspec, state._cartographic_mutation_revision);
  // ADR-0225（Goal 03）：恢复面同带执行信封（render_work.v1）—— 重连后
  // 首份 ACK 即有 work 对账基线（store 内代次门拒旧代/跨会话）。
  ingestRenderWork(state.render_work, opts.sessionId);
  // Workbench V5（W3）：组织态（分组树/成员/锁/模式）随同一 spec 恢复并
  // 武装持久化基线 —— 旧会话无 workbench 分支时空基线起跑（用户此后编辑
  // 开始持久化）。
  hydrateWorkbenchFromSpec(state.mapspec);
  // 持久化 layers/observation 只记 HUD 行——product-* 等直写层只在
  // state.mapspec.layers 里，恢复时同样要镜像成行（与会话 live 路径
  // syncSpecLayersToStore 的调用点互补）。
  syncSpecLayersToStore(state.mapspec, opts.sessionId);
  const store = useHudStore.getState();
  const raw = selectLayersToRestore(state);
  const observation = state._cartographic_observation;
  const fromObservation =
    observationIsCurrent(state)
    && Array.isArray(observation?.layers)
    && raw.length > 0;
  // The live post-reconcile observation is the final-map snapshot. It outranks
  // the turn-start `layers` state, which may predate the GIS result. Legacy
  // sessions without runtime evidence keep the old path (raw persisted layers).
  const allowedIds = new Set(
    (state.mapspec?.layers || [])
      .map((layer) => String(layer?.id || ''))
      .flatMap((id) => (id.includes('__') ? [id, id.split('__')[0]] : [id]))
      .filter(Boolean),
  );

  const layersToRestore: RestoredLayerRow[] = fromObservation
    ? raw.map((observed) => buildLayerFromRestored(
      observed,
      opts.sessionId,
      observation?.mapspec_fingerprint,
      state.mapspec,
    ))
    : raw.map((layer) => ({
      ...layer,
      // 旧持久化层的 name 可为 null（后端 runtime 层注册表早期写入）——
      // 图层面板此前直接渲染出 "undefined"。
      name: layer.name || `分析结果: ${layer._mapspecLayerId ?? layer.id}`,
      ...presentationFromMapSpec(state.mapspec, String(layer._mapspecLayerId ?? layer.id)),
    }));

  const hasMapSpecLayers = Array.isArray(state.mapspec?.layers);
  const keepers = !hasMapSpecLayers
    ? layersToRestore
    : layersToRestore.filter((layer) => (
      allowedIds.has(String(layer.id))
      || allowedIds.has(String(layer._mapspecLayerId || ''))
    ));

  for (const layer of keepers) {
    store.addLayer(layer);
  }

  // extreme-scale v2：ref 回填不再逐层 fire-and-forget 全量并发 —— 恢复
  // 候选按 DataPlaneLoadPlan 排序（视口内可见层优先，隐藏/视口外让路），
  // 经统一调度器（并发 3、单飞、ETag、会话取消）拉取。bbox 未知的层保守
  // 视为视口内（planner 语义），恢复顺序永远覆盖全部候选。
  const vp = state.viewport;
  const zoom = typeof vp?.zoom === 'number' && vp.zoom >= 0 ? vp.zoom : 12;
  const viewportBounds = vp?.center ? boundsFromCenterZoom({ lng: vp.center[0], lat: vp.center[1] }, zoom,
    typeof window === 'undefined' ? 1200 : window.innerWidth, typeof window === 'undefined' ? 800 : window.innerHeight) : null;
  const bounds: [number, number, number, number] | undefined = viewportBounds
    ? [viewportBounds.west, viewportBounds.south, viewportBounds.east, viewportBounds.north] : undefined;

  const hydrateCandidates = keepers.filter((layer) =>
    layer._refId
    && String(layer._refId).startsWith('ref:')
    && !(
      layer._descriptor?.mvt_capable
      // 旧会话行可能缺 _descriptor —— 视为无 mvt 能力（与 undefined 短路同义）。
      && (layer._descriptor?.feature_count ?? 0) > 5000
    )
    && !(layer.source && typeof layer.source === 'object' && 'image' in layer.source)
  );
  const candidateById = new Map(hydrateCandidates.map((l) => [String(l.id), l]));
  const plan = buildLoadPlan(
    hydrateCandidates.map((layer) => {
      const srcFeatures = (layer.source as { features?: unknown[] } | undefined)?.features;
      return {
        layerId: String(layer.id),
        visible: layer.visible !== false,
        hydrated: !!(Array.isArray(srcFeatures) && srcFeatures.length > 0),
        refId: String(layer._refId),
        hasTileUrl: !!layer._tileUrl,
        descriptor: layer._descriptor ?? null,
      };
    }),
    { bounds, zoom },
  );
  for (const decision of plan.decisions) {
    const layer = candidateById.get(decision.layerId);
    if (!layer) continue;
    // deferred 分支当前不可达（未传 deferOffViewport，默认保持 master 的
    // 全量恢复语义 —— 见 review 结论③）。若未来启用 defer，必须配一条
    // 「可见性变化时补拉」的机制，否则视口外层将永不回填。
    if (decision.mode === 'deferred') continue;
    // HUD source 上可能与 descriptor 同源盖章 content_revision（F13 缓存键）；
    // Layer.source 的静态联合没有这个键 —— 经 unknown 视图读取。
    const sourceRevision = layer.source && typeof layer.source === 'object'
      ? (layer.source as unknown as { content_revision?: unknown }).content_revision
      : undefined;
    requestRefFC({
      sessionId: opts.sessionId,
      refId: String(layer._refId),
      // F13：数据身份 revision 进缓存键（HUD 行 source / descriptor 同源；
      // #1112 同 ref 覆盖不串数据）。
      dataRevision:
        typeof sourceRevision === 'number'
          ? sourceRevision
          : layer._descriptor?.content_revision,
      ownerToken: opts.token ?? null,
      priority: decision.priority,
      urgency: decision.urgency,
      reasonCode: `restore:${decision.reasonCode}`,
      signal: opts.signal,
    })
      .then((res) => {
        if (res.status === 'cancelled') return;
        if (res.status === 'failed' || !res.fc) {
          const label = typeof layer.name === 'string' && layer.name
            ? layer.name
            : String(layer.id ?? layer._refId ?? '图层');
          reportLayerFetchFailure('[LayerFetch]', label, res.error);
          return;
        }
        const geojson = res.fc;
        if (geojson && (geojson.type === 'FeatureCollection' || (geojson as { features?: unknown }).features)) {
          const current = useHudStore.getState().layers.find(
            (candidate) => candidate.id === layer.id
          );
          if (current?._refId === layer._refId) {
            useHudStore.getState().updateLayer(layer.id, { source: geojson as unknown as GeoJSONFeatureCollection });
          }
        }
      })
      .catch((err) => {
        // 调度器结算 promise 本不 reject；此 catch 是意外异常的兜底，
        // 防止 unhandled rejection（review P2）。
        const label = typeof layer.name === 'string' && layer.name
          ? layer.name
          : String(layer.id ?? layer._refId ?? '图层');
        reportLayerFetchFailure('[LayerFetch]', label, err);
      });
  }
}

/**
 * 完整应用一份会话 map-state（视口 + 底图 + 图层）。分享回放页（/story）用：
 * 只读页面无在飞节流写入，直接 fly_to 即可（无需主应用 selectSession 的
 * viewport-seq 合并）；图层部分与主应用共用 restoreSessionMapLayers。
 */
export async function applyStoryMapState(
  state: SessionMapState,
  sessionId: string,
  signal: AbortSignal,
  dispatchAction: (action: MapActionPayload) => void,
  ownerToken: string | null = null,
): Promise<void> {
  const store = useHudStore.getState();
  if (state.base_layer) store.setBaseLayer(state.base_layer);
  // 会话级底图压饱和（switch_base_layer(mute=…) 写入 map_state）：随会话恢复，
  // 不进 localStorage —— 它属于这张图，不属于这台设备。
  if (typeof state.base_layer_mute === "number" && Number.isFinite(state.base_layer_mute)) {
    store.setBaseLayerMute(state.base_layer_mute);
  }
  const framed = selectCameraToRestore(state);
  if (framed) {
    dispatchAction({
      command: 'fly_to',
      params: framed,
    });
  }
  // F-09: anonymous sessions need the owner token (handed over by the opener).
  await restoreSessionMapLayers(state, { sessionId, token: ownerToken, signal });
}
