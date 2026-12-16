import type { MapSpec } from "@/lib/mapspec-compiler/types";
import { SUBLAYER_SEP } from "@/lib/mapspec-runtime/adapter";

/**
 * Interactive layer id helpers (Harness–Map Interaction V3, FE-3).
 *
 * The MapSpecRuntime owns the MapLibre id scheme: every project layer fans out
 * into sublayers keyed `${layerId}${SUBLAYER_SEP}${sub}`. Interactive affordances
 * (pointer cursor, click queries, hover tooltip) must enumerate those sublayer
 * ids. The runtime's applied spec is the authoritative registry of what the map
 * currently reflects (it only advances after a patch's ops have executed), so
 * we derive ids from it and only fall back to scanning the live style while the
 * runtime is missing or its first patch is still in flight.
 */

/**
 * Derive interactive sublayer ids from the runtime's applied spec, falling back
 * to a live style scan when `appliedSpec` is null (runtime not created yet, or
 * the first patch has not finished applying).
 *
 * `projectLayerIds`（HUD 图层登记表）补入**扁平挂载**：带后端 paint 的样式化
 * 层在 live style 里是 id 不带子层后缀的单层（如 apply_layer_style 之后、
 * finalize_display 收口展示的 ref 挂载行），上面的 `__` 过滤永远不含它们。
 * 视觉闭环 QA Case 4：收口后图上只剩这类层，点学校没有任何弹窗。登记表
 * 里只会有业务层（底图不入表），按 id 精确对上 live style 即可点选。
 */
export function computeInteractiveIds(
  appliedSpec: MapSpec | null,
  styleLayers: ReadonlyArray<{ id: string }>,
  projectLayerIds: ReadonlyArray<string> = [],
): string[] {
  const ids = (
    appliedSpec
      ? appliedSpec.layers.map((l) => l.id)
      : styleLayers.map((l) => l.id)
  ).filter((id) => id.includes(SUBLAYER_SEP))
  if (projectLayerIds.length === 0) return ids
  const live = new Set(styleLayers.map((l) => l.id))
  const seen = new Set<string>(ids)
  for (const id of projectLayerIds) {
    if (!id.includes(SUBLAYER_SEP) && live.has(id) && !seen.has(id)) {
      seen.add(id)
      ids.push(id)
    }
  }
  return ids
}

/**
 * Resolve a sublayer id (`${layerId}__${sub}`) back to its PARENT project layer
 * id via LONGEST-prefix match against the known project layer ids.
 *
 * Why longest-prefix: layers `poi` and `poi_schools` both prefix-match the
 * sublayer `poi_schools__point`; a naive first-match attributes the click to
 * whichever layer comes first in the array (mis-attribution when `poi` sorts
 * ahead of `poi_schools`). Matching on `id + SUBLAYER_SEP` and picking the
 * longest candidate always lands on the true parent.
 *
 * Returns undefined when no project layer owns the sublayer (e.g. `process-*`
 * overlay layers) — callers fall back to the raw sublayer id.
 */
export function resolveParentLayerId(
  sublayerId: string,
  layerIds: ReadonlyArray<string> | ReadonlySet<string>,
): string | undefined {
  const sepIdx = sublayerId.lastIndexOf(SUBLAYER_SEP);
  const isSet = typeof (layerIds as any).has === 'function';
  const hasId = isSet
    ? (id: string) => (layerIds as ReadonlySet<string>).has(id)
    : (id: string) => (layerIds as ReadonlyArray<string>).indexOf(id) !== -1;

  if (sepIdx > 0) {
    const candidate = sublayerId.slice(0, sepIdx);
    if (hasId(candidate)) return candidate;
  }

  let best: string | undefined;
  const check = (id: string) => {
    if (sublayerId.startsWith(id + SUBLAYER_SEP)) {
      if (best === undefined || id.length > best.length) best = id;
    }
  };

  if (isSet) {
    (layerIds as ReadonlySet<string>).forEach(check);
  } else {
    const arr = layerIds as ReadonlyArray<string>;
    for (let i = 0; i < arr.length; i++) check(arr[i]);
  }
  return best;
}
