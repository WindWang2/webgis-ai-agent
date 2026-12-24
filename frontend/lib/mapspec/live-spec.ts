import type { MapSpec, MapSpecLayer, MapSpecLayerPaint } from '@/lib/mapspec-compiler/types';
import { hudStateToMapSpec, type HudToSpecInput } from '@/lib/mapspec-runtime/adapter';
import { thematicField } from '@/lib/mapspec-runtime/thematic-paint';
import { labelOverlayLayers } from '@/lib/mapspec/label-overlay';

export type PendingPresentation = Record<string, { visible?: boolean; opacity?: number }>;

function applyPending(layer: MapSpecLayer, pending: PendingPresentation): MapSpecLayer {
  const id = String(layer.id || '');
  const aliases = layerAliases(id);
  let patch: { visible?: boolean; opacity?: number } | undefined;
  for (const alias of aliases) {
    if (pending[alias]) {
      patch = pending[alias];
      break;
    }
  }
  if (!patch) return layer;
  const next: MapSpecLayer = {
    ...layer,
    layout: { ...layer.layout },
    paint: { ...layer.paint },
  };
  if (patch.visible !== undefined) {
    next.layout = {
      ...next.layout,
      visibility: patch.visible ? 'visible' : 'none',
    };
  }
  if (patch.opacity !== undefined) {
    const paint: MapSpecLayerPaint = { ...(next.paint || {}) };
    paint.opacity = patch.opacity;
    const key = (
      next.type === 'symbol'
        ? undefined
        : ({
            circle: 'circle-opacity',
            fill: 'fill-opacity',
            line: 'line-opacity',
            raster: 'raster-opacity',
            heatmap: 'heatmap-opacity',
            'fill-extrusion': 'fill-extrusion-opacity',
            // AC-06 (ADR-0155)：background 有原生 background-opacity；
            // hillshade 无原生 opacity —— 沿编译器/桥的 canonical 语义
            // （opacity → 渲染强度）落到 hillshade-exaggeration。
            background: 'background-opacity',
            hillshade: 'hillshade-exaggeration',
          } as const)[next.type]
    );
    if (key) paint[key] = patch.opacity;
    next.paint = paint;
  }
  return next;
}

/**
 * 面板镜像行且载荷仍为空占位：syncSpecLayersToStore 为 committed spec 层补的
 * 图层面板行（id === _mapspecLayerId），自身没有取数通道——不是数据宿主。
 * 它的数据只能由 ref-source-resolver 回填到 spec 层自己的源上。
 */
function isPlaceholderMirrorRow(
  row: NonNullable<HudToSpecInput['layers']>[number],
): boolean {
  const specId = row._mapspecLayerId;
  return Boolean(
    specId
    && String(row.id) === String(specId)
    && !hasUsableHudRefPayload(row),
  );
}

/** 图层别名族（id / `__` 前缀剥离 / `custom-` 剥离）。F13：apply-ack
 *  builder 消费同一别名真相做 pending 匹配 —— 不复制第二份别名逻辑。 */
export function layerAliases(id: string): string[] {
  const aliases = new Set<string>([id]);
  if (id.includes('__')) {
    aliases.add(id.split('__')[0]);
  }
  if (id.startsWith('custom-')) {
    const withoutCustom = id.slice(7);
    aliases.add(withoutCustom);
    if (withoutCustom.includes('__')) {
      aliases.add(withoutCustom.split('__')[0]);
    }
  }
  return Array.from(aliases);
}

function isPendingRemoved(layer: MapSpecLayer, removed: string[]): boolean {
  if (removed.length === 0) return false;
  return layerAliases(String(layer.id || '')).some((alias) => removed.includes(alias));
}

function exclusiveGeojsonPayload(
  base: MapSpec['sources'][string] | undefined,
  overlay: MapSpec['sources'][string],
): MapSpec['sources'][string] {
  const merged = { ...(base || {}), ...overlay } as Record<string, unknown>;
  if (overlay && typeof overlay === 'object') {
    if ('inlineData' in overlay && overlay.inlineData != null) {
      delete merged.url;
      delete merged.dataPath;
    } else if ('url' in overlay && overlay.url != null) {
      delete merged.inlineData;
      delete merged.dataPath;
    } else if ('dataPath' in overlay && overlay.dataPath != null) {
      delete merged.inlineData;
      delete merged.url;
    }
  }
  return merged as unknown as MapSpec['sources'][string];
}

function placeholderMirrorRowIds(hud: HudToSpecInput): Set<string> {
  const ids = new Set<string>();
  for (const row of hud.layers || []) {
    if (isPlaceholderMirrorRow(row)) ids.add(String(row.id));
  }
  return ids;
}

function mergeHudSources(
  committed: MapSpec,
  hud: HudToSpecInput,
  hudSpec: MapSpec,
): MapSpec['sources'] {
  const sources: MapSpec['sources'] = { ...(committed.sources || {}) };
  const mergeInto = (id: string | undefined, source: MapSpec['sources'][string]) => {
    if (!id) return;
    sources[id] = exclusiveGeojsonPayload(sources[id], source);
  };

  // 面板镜像行的空占位不并入任何源（含同名 committed 源）：并入后源带
  // inlineData，ref-source-resolver 判定"非 ref-only"而永不拉取，spec 层
  // 只得到一份空载荷。
  const placeholderMirrors = placeholderMirrorRowIds(hud);

  for (const [id, source] of Object.entries(hudSpec.sources || {})) {
    if (placeholderMirrors.has(id)) continue;
    mergeInto(id, source);
  }

  for (const layer of hud.layers || []) {
    const hudSource = hudSpec.sources?.[layer.id];
    if (!hudSource) continue;
    if (placeholderMirrors.has(String(layer.id))) continue;
    const specId = layer._mapspecLayerId;
    mergeInto(specId, hudSource);
    for (const specLayer of committed.layers || []) {
      const aliases = layerAliases(String(specLayer.id || ''));
      if (specId && aliases.includes(specId)) {
        mergeInto(String(specLayer.source || specId), hudSource);
      }
    }
  }

  // ref 数据身份合并：后端直写图层（webgis_map_product 等）的源只带
  // ref_id，其数据 ref 往往正是某个 HUD 图层已拉取的同一份（POI 查询
  // 结果）。按 ref 身份并入，product 图层无需二次下载即可挂载。
  // 只认已落地的 GeoJSON 载荷（inlineData 非空占位）——空占位（HUD
  // 尚未拉回）与 MVT 矢量源不参与。
  const hudRefPayloads = new Map<string, NonNullable<MapSpec['sources'][string]>>();
  for (const layer of hud.layers || []) {
    const refId = layer._refId;
    const data = (hudSpec.sources?.[layer.id] as unknown as Record<string, unknown> | undefined)?.inlineData as
      | { features?: unknown[] }
      | undefined;
    if (!refId || !data || !Array.isArray(data.features) || data.features.length === 0) continue;
    if (!hudRefPayloads.has(refId)) {
      hudRefPayloads.set(refId, hudSpec.sources![layer.id]);
    }
  }
  if (hudRefPayloads.size > 0) {
    for (const [sid, source] of Object.entries(sources)) {
      const s = source as unknown as Record<string, unknown> | undefined;
      if (!s || s.type !== 'geojson') continue;
      if (s.inlineData != null || s.url != null || s.dataPath != null) continue;
      const refId = typeof s.ref_id === 'string' ? s.ref_id : typeof s.ref === 'string' ? s.ref : null;
      const payload = refId ? hudRefPayloads.get(refId) : undefined;
      if (payload) {
        sources[sid] = exclusiveGeojsonPayload(source, payload);
      }
    }
  }
  return sources;
}

export function hasUsableHudRefPayload(layer: HudToSpecInput['layers'][number]): boolean {
  const source = layer.source as {
    features?: unknown[];
    tiles?: unknown[];
    inlineData?: { features?: unknown[] };
  } | undefined;
  return Boolean(
    (source?.features?.length ?? 0) > 0
    || (source?.tiles?.length ?? 0) > 0
    || (source?.inlineData?.features?.length ?? 0) > 0
    || (layer.type === 'tile' && layer._tileUrl),
  );
}

/** Live reconcile input: committed MapSpec + pending overlay. HUD is not Desired. */
/**
 * qa-classic-gis（Open-13）：committed spec 层的专题过滤烘焙。
 * HUD-origin 层在 hudStateToMapSpec 内烘焙（adapter buildLayerFilter），
 * committed 层绕开该通道——图例点击过滤（graduated 区间/categorical·
 * bivariate 键集）对 spec 提交层此前永不生效（r3 实证：矩阵独处态视觉
 * 正确但地图零过滤）。与 adapter 同一表达式构造语义；与既有 filter AND。
 */
export function bakeThematicFilterIntoLayer(
  layer: MapSpecLayer,
  filterField: string | null,
  ranges: number[][] | undefined,
  categoryKeys: (string | number | boolean)[] | undefined,
): MapSpecLayer {
  if (!filterField) return layer;
  if (!ranges?.length && !categoryKeys) return layer;
  const parts: unknown[] = [];
  if (ranges?.length) {
    const rangeFilters = ranges.map((range) => [
      'all', ['>=', ['get', filterField], range[0]], ['<', ['get', filterField], range[1]],
    ]);
    parts.push(['any', ...rangeFilters]);
  }
  if (categoryKeys) {
    parts.push(['in', ['get', filterField], ['literal', categoryKeys]]);
  }
  if (!parts.length) return layer;
  const incoming = parts.length === 1 ? parts[0] : ['all', ...parts];
  const existing = (layer as unknown as { filter?: unknown }).filter;
  const merged = existing ? ['all', existing, incoming] : incoming;
  return { ...layer, filter: merged } as MapSpecLayer;
}

export function composeLiveMapSpec(
  committed: MapSpec | null | undefined,
  hud: HudToSpecInput,
  pending: PendingPresentation = {},
  removed: string[] = [],
): MapSpec {
  // #1078(G-5): 输入身份 memo —— reconcile effect 一次事件典型重跑 2-3 次
  // 且多数输入未变；同输入返回同一对象让 runtime 的对象身份 no-op 门
  // （同步路径既有）在异步路径同样生效，等价重复 compose 不再触发
  // worker diff。hud.layers/processLayers/pending/removed 都是引用稳定
  // 输入（zustand 切片与 session-cursor 模块状态只在变更时换引用）。
  if (
    composeMemo.committed === committed
    && composeMemo.hudLayers === hud.layers
    && composeMemo.hudProcess === hud.processLayers
    && composeMemo.pending === pending
    && composeMemo.removed === removed
    && composeMemo.hudFilters === hud.activeFilters
    && composeMemo.hudCategoryFilters === hud.activeCategoryFilters
    && composeMemo.hudSelectionFilters === hud.selectionFilters
    && composeMemo.hud3D === hud.is3D
    && composeMemo.result != null
  ) {
    return composeMemo.result;
  }
  const hudSpec = hudStateToMapSpec(hud);
  if (!committed) {
    composeMemo.result = hudSpec;
    composeMemo.committed = null;
    composeMemo.hudLayers = hud.layers;
    composeMemo.hudProcess = hud.processLayers;
    composeMemo.pending = pending;
    composeMemo.removed = removed;
    composeMemo.hudFilters = hud.activeFilters;
    composeMemo.hudCategoryFilters = hud.activeCategoryFilters;
    // V4 review 修复：null-committed 分支漏存 selectionFilters —— A→B→A
    // 翻转可命中带 stale selection 的 memo（选择过滤恰是 V4 高频翻转面）。
    composeMemo.hudSelectionFilters = hud.selectionFilters;
    composeMemo.hud3D = hud.is3D;
    return hudSpec;
  }

  const mountRowBySpecId = new Map<string, string>();
  const mountRowByRef = new Map<string, string>();
  for (const row of hud.layers || []) {
    if (row.visible === false) continue;
    if (typeof row._refId === 'string' && row._refId) {
      mountRowByRef.set(row._refId, String(row.id));
    }
    if (typeof row._mapspecLayerId === 'string' && row._mapspecLayerId) {
      mountRowBySpecId.set(row._mapspecLayerId, String(row.id));
    }
  }
  const mountRowBySpecIdLookup = mountRowBySpecId;

  const committedLayers = (committed.layers || [])
    .filter((layer) => !isPendingRemoved(layer, removed))
    .map((layer) => applyPending(
      { ...layer, layout: { ...layer.layout }, paint: { ...layer.paint } },
      pending,
    ))
    // Open-13：committed 层的图例点击过滤烘焙——键集/区间按 spec 层 id
    // 或其挂载行 id 寻址（hud 行 _mapspecLayerId 绑定时过滤键落在行 id
    // 上的双通道兼容）。
    .map((layer) => {
      const specId = String(layer.id || '');
      const legend = (layer as unknown as { legend_spec?: unknown }).legend_spec;
      const field = thematicField(legend as never);
      if (!field) return layer;
      const rowId = mountRowBySpecIdLookup.get(specId);
      const keys = hud.activeCategoryFilters?.[specId]
        ?? (rowId ? hud.activeCategoryFilters?.[rowId] : undefined);
      const ranges = hud.activeFilters?.[specId]
        ?? (rowId ? hud.activeFilters?.[rowId] : undefined);
      if (!keys && !ranges?.length) return layer;
      return bakeThematicFilterIntoLayer(layer, field, ranges, keys);
    });

  // Agent 挂载路径下 spec 镜像层会被 pending 停靠，实际数据由绑定的 ref
  // 行承载。此前只保留镜像层（含全部样式/多尺度窗口）并额外追加 HUD 默认
  // 点层：可见的是默认原始点，point_cluster 簇层却随镜像一起隐藏。
  // 将镜像层的权威表达投影到可见挂载行，且不再追加其默认 HUD 克隆。

  const placeholderMirrors = placeholderMirrorRowIds(hud);
  const mountedGeometryLayers: MapSpecLayer[] = [];
  const mountedGeometryRowIds = new Set<string>();
  const mountedSpecIds = new Set<string>();
  const usedMountLayerIds = new Set<string>();
  for (const layer of committedLayers) {
    const specId = String(layer.id || '');
    const specSource = committed.sources?.[layer.source] as unknown as { ref_id?: string; ref?: string } | undefined;
    const provenanceRef = (layer as unknown as { provenance?: { result_ref?: string } }).provenance?.result_ref;
    const dataRef = specSource?.ref_id ?? specSource?.ref ?? provenanceRef;
    // 一个 ref 可背多个 spec 层（风险面/道路线/避难所点及各自标注）；
    // HUD 挂载行的单一 specLayerId 只是绑定锚，不限制同 ref 的其它层。
    const mountId = mountRowBySpecId.get(specId) ?? (dataRef ? mountRowByRef.get(dataRef) : undefined);
    if (!mountId) continue;
    // 空占位的面板镜像行不当挂载行：此前 spec 表达被投到它的空占位源上，
    // 整层不显示（视觉闭环 QA Case 9：流向弧线缺失）。spec 层改用自己的源
    // 渲染，ref-only 源由 ref-source-resolver 拉取；载荷回填后下一次 compose
    // 照常挂载。
    if (placeholderMirrors.has(mountId)) continue;
    // 绑定行不再走 HUD 默认几何；只有 spec 仍要求可见时才投权威表达。
    // expected_visible=false 是 finalize 的明确隐藏，不能因挂载行滞后
    // visible 而把缓冲区/原始点等中间结果复活（QA Case 6 街道残留）。
    mountedGeometryRowIds.add(mountId);
    const intent = (layer as unknown as { cartographic_intent?: { expected_visible?: boolean } }).cartographic_intent;
    if (intent?.expected_visible === false) {
      mountedSpecIds.add(specId);
      continue;
    }
    // 数据尚未由 ref resolver 拉回时不提前挂空层；下一次 compose 会补上。
    const mountSource = hudSpec.sources?.[mountId];
    if (!mountSource) continue;
    const { label: _label, ...geometryLayer } = layer as MapSpecLayer & { label?: unknown };
    const renderLayerId = usedMountLayerIds.has(mountId) ? `${mountId}__spec_${specId}` : mountId;
    usedMountLayerIds.add(renderLayerId);
    // qa-rep5 Case-25 实证缺口：chart→map 选择过滤（selectionFilters）此前
    // 只在 adapter 的 HUD 输入层路径消费 —— 挂载投影层（renderLayerId =
    // mountId/ref 行 id）与选择键空间（specId/别名行 id）永不正交，刷选
    // 发布进 selection-store 后地图纹丝不动（PCP 线束过滤、计数 7/258、
    // 顶栏已选全对，唯地图无响应）。在挂载投影点把 specId/mountId 两键
    // 空间的表达式直接烘焙进几何层 filter（与既有 filter AND 组合）——
    // 与 adapter 内 layer.filter 合并同一纪律。
    const selExpr = (hud.selectionFilters?.[specId]
      ?? hud.selectionFilters?.[mountId]) as unknown[] | undefined;
    const existingMountFilter = (geometryLayer as { filter?: unknown[] }).filter;
    const bakedMountFilter = selExpr
      ? (existingMountFilter ? ['all', existingMountFilter, selExpr] : selExpr)
      : existingMountFilter;
    mountedGeometryLayers.push({
      ...geometryLayer,
      id: renderLayerId,
      source: mountId,
      layout: { ...(layer.layout || {}), visibility: 'visible' },
      ...(bakedMountFilter ? { filter: bakedMountFilter } : {}),
    });
    mountedGeometryRowIds.add(mountId);
    mountedSpecIds.add(specId);
  }
  // 绑定可见挂载行时，无论 pending 是否已把镜像标成 none，都只让挂载
  // 投影渲染；否则镜像与挂载行会同画两份（QA Case 8 的填色漏挂边界）。
  for (const layer of committedLayers) {
    if (!mountedSpecIds.has(String(layer.id || ''))) continue;
    layer.layout = { ...(layer.layout || {}), visibility: 'none' };
  }

  // Build a set of layer IDs already covered in committed
  const committedIdSet = new Set<string>();
  for (const l of committedLayers) {
    if (l.id) {
      committedIdSet.add(l.id);
      for (const alias of layerAliases(l.id)) {
        committedIdSet.add(alias);
      }
    }
  }

  // Also include HUD-only layers (such as active spatial analysis results, POI queries,
  // heatmaps, and user layers) that are not shadowed by committed spec layers
  const hudOnlyLayers: MapSpecLayer[] = [];
  for (const hl of hudSpec.layers || []) {
    if (!hl.id || isPendingRemoved(hl, removed)) continue;
    if ([...mountedGeometryRowIds].some((id) => hl.id === id || String(hl.id).startsWith(`${id}__`))) continue;
    if (!layerAliases(hl.id).some((alias) => committedIdSet.has(alias))) {
      hudOnlyLayers.push(applyPending(hl, pending));
    }
  }

  const mergedSources = mergeHudSources(committed, hud, hudSpec);
  const result: MapSpec = {
    ...committed,
    sources: mergedSources,
    // 仅标注覆盖层追加在最末（标注压所有几何）：被停靠的镜像层有几何
    // 挂载行替它渲染时，其 label 不再随镜像隐藏而消失（QA Case 2 缺口 G）。
    layers: [
      ...committedLayers,
      ...mountedGeometryLayers,
      ...hudOnlyLayers,
      ...labelOverlayLayers(committedLayers, hud.layers, mergedSources),
    ],
  };
  composeMemo.result = result;
  composeMemo.committed = committed;
  composeMemo.hudLayers = hud.layers;
  composeMemo.hudProcess = hud.processLayers;
  composeMemo.pending = pending;
  composeMemo.removed = removed;
  composeMemo.hudFilters = hud.activeFilters;
  composeMemo.hudCategoryFilters = hud.activeCategoryFilters;
  composeMemo.hudSelectionFilters = hud.selectionFilters;
  composeMemo.hud3D = hud.is3D;
  return result;
}

const composeMemo: {
  committed: MapSpec | null | undefined;
  hudLayers: unknown;
  hudProcess: unknown;
  pending: PendingPresentation | undefined;
  removed: string[] | undefined;
  hudFilters: unknown;
  hudCategoryFilters: unknown;
  hudSelectionFilters: unknown;
  hud3D: unknown;
  result: MapSpec | null;
} = {
  committed: undefined, hudLayers: undefined, hudProcess: undefined,
  pending: undefined, removed: undefined, hudFilters: undefined,
  hudCategoryFilters: undefined, hudSelectionFilters: undefined, hud3D: undefined, result: null,
};
