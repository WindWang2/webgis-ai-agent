import * as renderer from '@/lib/map-kit/renderer';
import { getCommittedMapSpec } from '@/lib/mapspec/session-cursor';
import type { Map as MapLibreMap } from 'maplibre-gl';

/**
 * LayerIdentityResolver —— 图层身份解析的单一深接口（Goal D / #10.2）。
 *
 * 一个逻辑图层在不同层各有 id 形态：
 *   数据 ref（ref:geojson-*）↔ HUD store 行 id ↔ MapSpec spec 层 id ↔
 *   MapLibre 渲染子层（store 方案 `${id}__*` / 自定义方案 `custom-${id}*`）。
 * 此前每条命令各写一遍 prefix/fallback 匹配；现在 show/hide/opacity/
 * remove/reorder/finalize 全部经此模块解析，不再有第二套实现。
 *
 * 解析链（命中即止，一层→多层是显式 group 语义）：
 *   1. store 层 id 直接命中（在飞会话常态）；
 *   2. store 层 `_refId` 命中（挂载路径的 HUD 层）；
 *   3. committed MapSpec：ref → source（ref_id 字段）→ 引用该 source 的
 *      全部 spec 层 id（一个 ref 可背多层，如 product-heatmap + product-points）。
 */

export interface HudLayerLike {
  id: string;
  _refId?: string;
  _mapspecLayerId?: string;
  [key: string]: unknown;
}

export interface HudStateLike {
  layers?: HudLayerLike[];
  updateLayer?: (id: string, patch: Record<string, unknown>) => void;
  removeLayer?: (id: string) => void;
}

/** MapLibre 子层 id 方案匹配（store `${id}__*` 与 custom `custom-${id}[-suffix]`）。 */
export function isCustomSchemeMatch(target: string, id: string): boolean {
  const custom = `custom-${target}`;
  if (id === custom || id.startsWith(`${custom}__`)) return true;
  // H5/#2144：'-' 只作**已知子层后缀**分隔（与 renderer.SUBLAYER_RANK 同
  // 词表，见 isKnownSublayerSuffix）—— 否则 target 'poi' 会命中
  // 'custom-poi-2'（那是 id 'poi-2' 的覆盖层，dash 属于名字不属于子层
  // 分隔符）→ hide/remove/opacity 误伤同前缀图层。
  if (!id.startsWith(`${custom}-`)) return false;
  return renderer.isKnownSublayerSuffix(id.slice(custom.length + 1));
}

export function isStoreSchemeMatch(target: string, id: string): boolean {
  return id === target || id.startsWith(`${target}__`);
}

/** 命中目标的所有 MapLibre 图层 id（双方案；#462 registry 读，无 style 深拷贝）。 */
export function matchMapLayers(map: unknown, target: string): string[] {
  return renderer
    .getStyleLayerIds(map as MapLibreMap | null)
    .filter((id: string) => isCustomSchemeMatch(target, id) || isStoreSchemeMatch(target, id));
}

/**
 * 跨 id 体系的图层目标解析：ref / store id / spec id → 全部 spec 层目标。
 * 一个 ref 可背多层（同源 heatmap + points）——全部返回（group 语义）。
 */
export function resolveLayerTargetsByRef(
  layerId: string,
  getHudState: () => HudStateLike,
): string[] {
  const layers: HudLayerLike[] = getHudState().layers ?? [];
  const matched = new Set<string>();

  for (const l of layers) {
    if (l.id === layerId || l._refId === layerId) {
      matched.add(l.id);
    }
  }
  if (matched.size > 0) return Array.from(matched);

  const spec = getCommittedMapSpec();
  if (!spec?.sources || !spec?.layers) {
    return [];
  }

  const sourceIds = new Set(
    Object.entries(spec.sources as Record<string, { ref_id?: string; ref?: string }>)
      .filter(([, s]) => (s?.ref_id ?? s?.ref) === layerId)
      .map(([id]) => id),
  );

  if (sourceIds.size > 0) {
    const matchedSpecLayers = (spec.layers as { id: string; source?: string }[])
      .filter((l) => sourceIds.has(String(l.source || '')))
      .map((l) => String(l.id));

    if (matchedSpecLayers.length > 0) return matchedSpecLayers;
  }

  if ((spec.layers as { id: string }[]).some((l) => String(l.id) === layerId)) {
    return [layerId];
  }

  return [];
}

/** 目标对应的 MapSpec spec 层 id（store 行 `_mapspecLayerId` 优先，兜底自身 id）。 */
export function specLayerIdOf(layer: HudLayerLike | undefined, fallbackId: string): string {
  return String((layer as { _mapspecLayerId?: string } | undefined)?._mapspecLayerId ?? fallbackId);
}

/**
 * 展示目标的渲染落点。同一逻辑图层有两套 HUD 表示：spec 镜像行（id 即
 * spec 层 id）与经 `_mapspecLayerId` 绑定它的 ref 挂载行；挂载行被展示时
 * 轮次聚焦会把镜像行停靠（镜像行不可见、挂载行在渲染）。此时「展示该层」
 * 必须点名挂载行 —— 两行共享同一个 pending presentation 键（spec 层 id），
 * 先展示镜像行再隐藏挂载行会把同一键写回隐藏，终态两套表示都不显示
 * （视觉闭环 QA Case 1 实测：finalize_display 回执 shown=3 而地图全灭）。
 * 镜像行可见、或没有挂载行 → 目标自身。
 */
export function displayTargetsFor(layerId: string, layers: HudLayerLike[] | undefined): string[] {
  const row = layers?.find((l) => l.id === layerId);
  if (!row || row.visible !== false) return [layerId];
  const mounts = (layers ?? [])
    .filter((l) => l.id !== layerId && l._mapspecLayerId === layerId)
    .map((l) => l.id);
  return mounts.length > 0 ? mounts : [layerId];
}

/**
 * 样式落点的 HUD 表示族：目标自身 + 经 `_mapspecLayerId` 绑定它的 ref 挂载行
 *（目标本身是挂载行时，补上它绑定的 spec 镜像行）。两套表示各持一份独立的
 * `style`，谁在渲染取决于停靠状态 —— 样式命令只写被停靠的镜像行时，正在
 * 渲染的挂载行保持旧样式（视觉闭环 QA Case 3 实测：update_layer_appearance
 * 回执 store_updated=true，地图仍是默认蓝 2px 描边）。目标自身恒在首位。
 */
export function styleTargetsFor(layerId: string, layers: HudLayerLike[] | undefined): string[] {
  const rows = layers ?? [];
  const family = [layerId];
  const boundSpecId = rows.find((l) => l.id === layerId)?._mapspecLayerId;
  if (boundSpecId && !family.includes(boundSpecId)) family.push(boundSpecId);
  for (const l of rows) {
    if (l.id !== layerId && l._mapspecLayerId === layerId && !family.includes(l.id)) family.push(l.id);
  }
  return family;
}

export interface ResolvedLayerTargets {
  /** 逻辑目标（store id / spec id）——store 更新与 pending presentation 的键。 */
  targetIds: string[];
  /** 命中的 MapLibre 图层 id（可能为空：runtime 尚未 reconcile）。 */
  matchedMapIds: string[];
  /** targetIds 中属于 store 方案子层的 MapLibre id（异步 reconcile 所有）。 */
  storeMatchedMapIds: string[];
}
