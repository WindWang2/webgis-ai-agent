import { toMapLibrePaint } from './paint-bridge';
import { heatmapOnlyPaint } from '@/lib/mapspec-compiler/heatmap-paint';
import { resolveLayerVisibility } from '@/lib/carto-ir/visibility';
import { resolveRepresentationPlan, rawWindowsOf, MAPLIBRE_ZOOM_MAX } from '@/lib/carto-ir/representation';
import type { Layer } from "@/lib/types/layer";
import type { MapSpec, MapSpecLayer } from "@/lib/mapspec-compiler/types";
import { SUBLAYER_SEP } from "./adapter";

function expectedNativeLayer(layer: MapSpecLayer, spec: MapSpec): MapSpecLayer {
  const source = spec.sources[layer.source] as { type?: string; inlineData?: { features?: unknown[] }; ref_id?: string; ref?: string };
  const featureCount = source?.inlineData?.features?.length;
  const vis = resolveLayerVisibility(layer);
  const plan = layer.representation ? resolveRepresentationPlan(layer) : null;
  const rawWindow = plan?.nonTrivial ? rawWindowsOf(plan)[0] : undefined;
  const mode = plan?.nonTrivial ? (rawWindow ?? plan.windows[0]).mode : null;
  const paint = toMapLibrePaint(layer, { featureCount });
  const heatmap = mode === 'visual_heatmap' && layer.type === 'circle';
  const layout = { ...layer.layout, visibility: vis.visibility };
  for (const key of Object.keys(layout)) if (key.startsWith('label')) delete (layout as Record<string, unknown>)[key];
  const minzoom = Math.max(vis.gate.minzoom ?? -Infinity, plan?.nonTrivial ? rawWindow?.minZoom ?? MAPLIBRE_ZOOM_MAX : -Infinity);
  const maxzoom = Math.min(vis.gate.maxzoom ?? Infinity, rawWindow?.maxZoom ?? Infinity);
  const clustered = plan?.nonTrivial && plan.hasCluster && layer.type === 'circle' && source?.type === 'geojson'
    && spec.layers.filter((candidate) => candidate.source === layer.source).length === 1;
  return { ...layer, type: heatmap ? 'heatmap' : layer.type,
    paint: heatmap ? heatmapOnlyPaint(paint, featureCount) : paint, layout,
    ...(minzoom > -Infinity ? { minzoom: minzoom < maxzoom ? minzoom : MAPLIBRE_ZOOM_MAX } : {}),
    ...(maxzoom < Infinity && minzoom < maxzoom ? { maxzoom } : {}),
    ...(clustered && !layer.filter ? { filter: ['!', ['has', 'point_count']] } : {}),
    ...(source?.type === 'vector' ? { 'source-layer': layer.sourceLayer ?? 'data' } : {}),
  } as MapSpecLayer;
}

function equalStructured(left: unknown, right: unknown): boolean {
  if (typeof left === "number" && typeof right === "number") {
    return Number.isFinite(left) && Number.isFinite(right) && Math.abs(left - right) <= 1e-9;
  }
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) {
    return Array.isArray(left) && Array.isArray(right)
      && left.length === right.length
      && left.every((value, index) => equalStructured(value, right[index]));
  }
  if (left && right && typeof left === "object" && typeof right === "object") {
    const leftRecord = left as Record<string, unknown>;
    const rightRecord = right as Record<string, unknown>;
    const leftKeys = Object.keys(leftRecord).sort();
    const rightKeys = Object.keys(rightRecord).sort();
    return equalStructured(leftKeys, rightKeys)
      && leftKeys.every((key) => equalStructured(leftRecord[key], rightRecord[key]));
  }
  return false;
}

function liveProperty(
  map: any,
  layer: any,
  layerId: string,
  group: "paint" | "layout",
  key: string,
): unknown {
  const getter = group === "paint" ? map.getPaintProperty : map.getLayoutProperty;
  if (typeof getter === "function") {
    try {
      return getter.call(map, layerId, key);
    } catch {
      return undefined;
    }
  }
  return layer?.[group]?.[key];
}

function layerConverged(map: any, expected: MapSpecLayer): boolean {
  const actual = map.getLayer?.(expected.id);
  if (
    !actual
    || String(actual.source ?? "") !== String(expected.source ?? "")
    || String(actual.type ?? "") !== String(expected.type ?? "")
  ) {
    return false;
  }
  const expectedRecord = expected as unknown as Record<string, unknown>;
  const actualRecord = actual as Record<string, unknown>;
  for (const key of ["filter", "source-layer", "minzoom", "maxzoom"] as const) {
    if (
      expectedRecord[key] !== undefined
      && !equalStructured(actualRecord[key], expectedRecord[key])
    ) {
      return false;
    }
  }
  for (const [key, value] of Object.entries(expected.paint ?? {})) {
    if (!equalStructured(liveProperty(map, actual, expected.id, "paint", key), value)) {
      return false;
    }
  }
  for (const [key, value] of Object.entries(expected.layout ?? {})) {
    if (!equalStructured(liveProperty(map, actual, expected.id, "layout", key), value)) {
      return false;
    }
  }
  return true;
}

function liveConstantOpacity(
  map: any,
  expectedLayers: Array<{ candidate: MapSpecLayer; actual: any }>,
): number | undefined {
  const values: number[] = [];
  for (const { candidate, actual } of expectedLayers) {
    if (!actual) return undefined;
    const opacityKeys = Object.keys(candidate.paint ?? {}).filter(
      (key) => key.endsWith("-opacity"),
    );
    const primaryOpacityKey = `${candidate.type}-opacity`;
    if (
      ["fill", "fill-extrusion", "line", "circle", "heatmap", "raster"].includes(candidate.type)
      && !opacityKeys.includes(primaryOpacityKey)
    ) {
      opacityKeys.push(primaryOpacityKey);
    }
    for (const key of opacityKeys) {
      const liveValue = liveProperty(map, actual, candidate.id, "paint", key);
      const value = liveValue === undefined && actual?.paint?.[key] === undefined
        ? 1
        : liveValue;
      if (typeof value !== "number" || !Number.isFinite(value)) return undefined;
      values.push(value);
    }
  }
  if (values.length === 0) return undefined;
  return values.every((value) => Math.abs(value - values[0]) <= 1e-9)
    ? values[0]
    : undefined;
}

function viewportOf(map: any): Record<string, unknown> {
  const center = map.getCenter?.();
  const bounds = map.getBounds?.();
  return {
    center: center && Number.isFinite(center.lng) && Number.isFinite(center.lat)
      ? [center.lng, center.lat]
      : undefined,
    zoom: map.getZoom?.(),
    bearing: map.getBearing?.(),
    pitch: map.getPitch?.(),
    bounds: bounds && typeof bounds.getWest === "function"
      ? [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()]
      : undefined,
  };
}

/**
 * Compare the locally derived desired runtime spec with the live MapLibre map.
 * The result contains bounded metadata only: no source bodies or features.
 */
export function collectCartographicRuntimeObservation(
  map: any,
  desired: MapSpec,
  hudLayers: Layer[],
  mapspecFingerprint: string,
  reconcileError = "",
  applied: MapSpec | null = null,
): Record<string, unknown> {
  const styleLoaded = typeof map?.style?._loaded === "boolean" ? map.style._loaded : !!map?.isStyleLoaded?.();
  // #462: hoisted OUT of the per-candidate convergence check — the old
  // `map.getStyle()` inside `expected.every` deep-cloned the whole style once
  // per candidate layer (worst site: layers × sublayers clones per round).
  // One clone per observation round is the accepted budget.
  const liveStyleSources = map.getStyle?.()?.sources;
  const layers = hudLayers.map((hud) => {
    const attested = hud._mapspecFingerprint === mapspecFingerprint;
    // v2(audit FE4)：期望子层族按**家族键联合**匹配 —— desired 的层 id
    // 有两种形态：HUD 行经 hudStateToMapSpec 展开为 `${hud.id}__*` 子层；
    // committed spec 层保持平铺 id（spec 层 id 或 _mapspecLayerId）。
    // 旧过滤只认 `hud.id+'__'`：ref-mounted 行（hud.id=geojson ref，
    // spec 层 id=product-*）与恢复行（hud.id=spec id 但 desired 是平铺
    // id）都得到空集 → 观察证据恒 visible:false（与真实地图无关），
    // 持续饿死感知/修复环。与 layer-identity 的别名规则保持一致。
    const familyKeys = (
      [hud.id, hud._mapspecLayerId].filter(Boolean) as string[]
    );
    const seen = new Set<string>();
    const expected = desired.layers.filter((candidate) => {
      if (seen.has(candidate.id)) return false;
      const matched = familyKeys.some(
        (key) => candidate.id === key
          || candidate.id.startsWith(`${key}${SUBLAYER_SEP}`),
      );
      if (matched) seen.add(candidate.id);
      return matched;
    }).map((candidate) => expectedNativeLayer(candidate, desired));
    const liveByExpected = expected.map(
      (candidate) => ({ candidate, actual: map.getLayer?.(candidate.id) }),
    );
    const live = liveByExpected.filter(({ actual }) => !!actual);
    const visibility = liveByExpected.map(({ candidate, actual }) => (
      !!actual
      && liveProperty(map, actual, candidate.id, "layout", "visibility") !== "none"
    ));
    const sourceConverged = expected.length > 0 && expected.every((candidate) => {
      const desiredSource = desired.sources[candidate.source];
      const appliedSource = applied?.sources[candidate.source];
      const liveSource = map.getSource?.(candidate.source);
      const liveType = liveStyleSources?.[candidate.source]?.type ?? liveSource?.type;
      const expectedLiveType = desiredSource?.type === "raster"
        ? "image"
        : desiredSource?.type;
      return (
        !!desiredSource
        && appliedSource === desiredSource
        && !!liveSource
        && liveType === expectedLiveType
      );
    });
    // 两级收敛共享同一逐层判定：只算一次 every（每候选 getLayer + 逐键
    // getPaintProperty 都是热路径开销）。
    const layersConverged = (
      styleLoaded
      && !reconcileError
      && sourceConverged
      && expected.length === live.length
      && expected.every((candidate) => layerConverged(map, candidate))
    );
    const styleConverged = attested && layersConverged;
    // B2（workbench-v4）：attestation 只证明「观测代次与 store 盖章代次同一」，
    // 不是 runtime 收敛本身。用户 presentation 编辑清空 _mapspecFingerprint 后
    // attested 永假，但地图与 desired 可能完全一致 —— 状态派生若读
    // style_converged 会把这种行永久标成「待同步」。presentation_converged
    // 是**不含鉴权条款**的同一判定（additive 字段，服务端忽略未知键），
    // 供前端状态词表与假 stale 修复使用；修复域仍以 style_converged 为准。
    const presentationConverged = layersConverged;
    const rasterSource = (
      hud.source
      && typeof hud.source === "object"
      && "image" in hud.source
      && "bbox" in hud.source
    ) ? hud.source as { image: string; bbox: [number, number, number, number] } : null;
    return {
      id: hud._mapspecLayerId ?? hud.id,
      runtime_store_id: hud.id,
      name: hud.name,
      type: hud.type,
      group: hud.group,
      _refId: hud._refId,
      _descriptor: hud._descriptor,
      visible: visibility.length > 0 && visibility.every(Boolean),
      // Runtime quality evidence must come from MapLibre, not the potentially
      // stale HUD projection. Divergent/expression opacities remain unevaluated.
      opacity: liveConstantOpacity(map, liveByExpected),
      style: hud.style,
      legend_spec: hud.legend_spec,
      // A user presentation edit clears the server generation attestation in
      // the store. Never reuse the old projection digest for that new state.
      projection_fingerprint: attested ? hud._mapspecProjectionFingerprint : undefined,
      repair_action_id: hud._mapspecRepairActionId,
      intent_generation: hud._intentGeneration,
      raster_image: rasterSource?.image,
      raster_bbox: rasterSource?.bbox,
      source_converged: sourceConverged,
      style_converged: styleConverged,
      presentation_converged: presentationConverged,
      generation_attested: attested,
      runtime_layer_count: live.length,
      runtime_layer_ids: expected.map((candidate) => candidate.id).slice(0, 16),
      // V5 W5 rendered-state telemetry（optional，服务端逐层核对用）：
      // render_complete = 样式收敛 ∧ 全部源已加载完（无 pending 瓦片请求）；
      // source_status 三态 —— 'error' 仅当期望源在 live style 里整体缺席
      // （真实源失败；review R1 #3：spec 未收敛只是 pending，不是 error，
      // 否则与 source_converged warning 双报且互相矛盾）；
      // feature_count 仅对 geojson/vector 源发布（review R1 #4：栅格/
      // 图片源 querySourceFeatures 恒空，零值不是证据）。
      render_complete: styleConverged
        && expected.every((candidate) => map.isSourceLoaded?.(candidate.source) !== false),
      source_status: (() => {
        const missingSource = expected.some(
          (candidate) => !map.getSource?.(candidate.source));
        if (missingSource && expected.length > 0) {
          const unresolvedRef = expected.some((candidate) => {
            const source = desired.sources[candidate.source] as { type?: string; inlineData?: { features?: unknown[] }; ref_id?: string; ref?: string };
            return !map.getSource?.(candidate.source) && source?.ref_id && !source.inlineData;
          });
          return unresolvedRef ? 'pending' : 'error';
        }
        const allLoaded = expected.every(
          (candidate) => map.isSourceLoaded?.(candidate.source) !== false);
        return allLoaded ? 'loaded' : 'pending';
      })(),
      feature_count: (() => {
        // review R2 #5：仅对 queryable（geojson/vector）源求和 —— 栅格/
        // 图片源无要素语义；混合族不因一个栅格源丢掉整个计数。
        const sourceTypes = new Map<string, string>();
        for (const candidate of expected) {
          const sid = String(candidate.source ?? '');
          if (sid && !sourceTypes.has(sid)) {
            sourceTypes.set(
              sid, String(desired.sources[candidate.source]?.type ?? ''));
          }
        }
        const queryable = [...sourceTypes.entries()]
          .filter(([, t]) => t !== 'raster' && t !== 'image' && t !== 'vector')
          .map(([sid]) => sid);
        if (!queryable.length) return undefined;
        let total = 0;
        for (const sourceId of queryable) {
          try {
            const feats = map.querySourceFeatures?.(sourceId);
            if (Array.isArray(feats)) total += feats.length;
          } catch { /* 源缺席/类型不支持 → 按未计数处理 */ }
        }
        return total;
      })(),
    };
  });
  return {
    mapspec_fingerprint: mapspecFingerprint,
    layers,
    // #qa25（C1）：committed spec → maplibre style 逐层物化对账（期望层 vs
    // map.getLayer 实际物化；typed 缺层原因）。QA-25 case12/case17 双案
    // 实证「committed spec 层 paint/visibility 全正确但 style 全缺」此前
    // 只有布尔 layersConverged，不披露缺了哪些层、为何缺。bounded ≤32。
    materialization: (() => {
      const desiredIds = (desired.layers ?? [])
        .map((l) => String((l as { id?: unknown }).id ?? ''))
        .filter(Boolean);
      const missingLayers: Array<{ id: string; reason: string; source?: string }> = [];
      for (const id of desiredIds) {
        if (map.getLayer?.(id)) continue;
        // 原因分级（typed，零 unknown 兜底才诚实）：
        // - add_failed：runtime addLayer 抛错（reconcile lastError 链）；
        // - style_not_ready：样式未加载，层不可判；
        // - source_missing：源不在地图上；
        // - not_in_style：样式已加载、源在、无 reconcile 错误，但层不在
        //   真实地图上 —— MapLibre Style.addLayer 对校验失败的层（如未知
        //   type）fire ErrorEvent 后**静默 return 不抛错**，runtime 不进
        //   catch、lastError 为空，是此档的构造性特征。
        let reason: 'add_failed' | 'style_not_ready' | 'source_missing' | 'not_in_style' | 'unknown' = 'unknown';
        if (reconcileError.includes(`add_layer_failed:${id}`)) reason = 'add_failed';
        else if (!styleLoaded) reason = 'style_not_ready';
        else {
          const layerDef = (desired.layers ?? []).find(
            (l) => String((l as { id?: unknown }).id ?? '') === id) as { source?: unknown } | undefined;
          const sid = String(layerDef?.source ?? '');
          if (sid && !map.getSource?.(sid)) reason = 'source_missing';
          else reason = 'not_in_style';
        }
        missingLayers.push({
          id, reason,
          ...(reason === 'source_missing'
            ? { source: String(((desired.layers ?? []).find(
                (l) => String((l as { id?: unknown }).id ?? '') === id,
              ) as { source?: unknown } | undefined)?.source ?? '') }
            : {}),
        });
        if (missingLayers.length >= 32) break;
      }
      return {
        expected_count: desiredIds.length,
        complete: desiredIds.length > 0 && missingLayers.length === 0,
        missing_layers: missingLayers,
        reconcile_error: reconcileError.slice(0, 200),
      };
    })(),
    viewport: viewportOf(map),
    style_loaded: styleLoaded,
    reconcile_error: reconcileError.slice(0, 500),
  };
}
