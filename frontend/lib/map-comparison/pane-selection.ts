/**
 * Pane-aware 选择观察（GOAL-20261201-06 WP04）。
 *
 * SelectionContext 仍是唯一选择真相（≤50 ids / predicate / handle）；本模块只存
 * 「这次选择属于哪个窗格」的有界归属观察，不复制 id 集、不写 ledger、不把 hover
 * 当正式选择。
 *
 * 跨源联动红线：只有**同一数据身份**（ref + content_revision + 同一稳定 id 字段）
 * 才能把选择投影到另一窗格。字符串 id 相同 / 名称相同 / 地理接近都不构成跨源
 * 实体同一性；未验证对应关系一律 `unverified`，不联动。
 */
import { resolveFeatureId, resolveFeatureIdField } from '@/lib/layers/feature-id';
import { getSelection, publishSelection, type SelectionContext } from '@/lib/selection/selection-store';
import type { PaneBinding, PaneSide } from './binding';

export interface PaneSelectionAttribution {
  view_id: string;
  side: PaneSide;
  layer_id: string;
  selection_revision: number;
  /** 选择来源的数据身份键（ref@revision）；未知 = null。 */
  source_identity: string | null;
  id_field: string | null;
  relation: 'same_source' | 'unverified';
}

let current: PaneSelectionAttribution | null = null;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

export function subscribePaneSelection(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function getPaneSelectionAttribution(): PaneSelectionAttribution | null {
  return current;
}

export function resetPaneSelectionAttribution(): void {
  current = null;
  emit();
}

/** 数据身份键：只由真实 ref + revision 构成；不接受名称/图层 id 代替。 */
export function sourceIdentityOf(
  sources: Record<string, { ref_id?: string; ref?: string; content_revision?: number }> | undefined,
  sourceId: string,
): string | null {
  const source = sources?.[sourceId];
  const ref = source?.ref_id ?? source?.ref;
  if (!ref) return null;
  const revision = source?.content_revision;
  return typeof revision === 'number' && Number.isFinite(revision) ? `${ref}@${revision}` : null;
}

export interface PaneFeatureLike {
  id?: string | number;
  source?: string;
  layer?: { id?: string };
  properties?: Record<string, unknown> | null;
}

export interface PaneSelectionResult {
  published: boolean;
  attribution: PaneSelectionAttribution | null;
  reason?: 'no_feature' | 'no_view_id' | 'no_stable_id';
}

function attributeSelection(
  feature: PaneFeatureLike,
  input: {
    side: PaneSide;
    binding: PaneBinding | undefined;
    sources: Record<string, { ref_id?: string; ref?: string; content_revision?: number }> | undefined;
  },
): PaneSelectionAttribution | null {
  const binding = input.binding;
  if (!feature || !binding) return null;
  const layerId = String(feature.layer?.id ?? '');
  const sourceId = String((feature as { source?: string }).source ?? '');
  const properties = feature.properties ?? undefined;
  const id = resolveFeatureId(properties, feature.id);
  const idField = resolveFeatureIdField(properties, feature.id);
  if (id == null || !idField) return null;
  const selection = getSelection();
  if (!selection) return null;
  const sourceIdentity = sourceIdentityOf(input.sources, sourceId);
  const attribution: PaneSelectionAttribution = {
    view_id: binding.view_id,
    side: input.side,
    layer_id: layerId,
    selection_revision: selection.revision,
    source_identity: sourceIdentity,
    id_field: idField,
    relation: sourceIdentity ? 'same_source' : 'unverified',
  };
  current = attribution;
  emit();
  return attribution;
}

/** 主图已有选择发布路径使用：只补窗格归属，不二次写 selection-store。 */
export function recordPaneSelectionAttribution(
  feature: PaneFeatureLike,
  input: {
    side: PaneSide;
    binding: PaneBinding | undefined;
    sources: Record<string, { ref_id?: string; ref?: string; content_revision?: number }> | undefined;
  },
): PaneSelectionAttribution | null {
  return attributeSelection(feature, input);
}

/**
 * 窗格点选 → 同一 selection-store + pane 归属观察。返回 false 时不发布（无稳定
 * id 的要素仍可作为 inspect，但不能伪造可联动身份）。
 */
export function publishPaneSelection(
  features: PaneFeatureLike[],
  input: {
    side: PaneSide;
    binding: PaneBinding | undefined;
    /** 该窗格实际渲染 spec 的 sources（用于真实 ref/revision 身份）。 */
    sources: Record<string, { ref_id?: string; ref?: string; content_revision?: number }> | undefined;
  },
): PaneSelectionResult {
  const feature = features[0];
  const binding = input.binding;
  if (!feature || !binding) return { published: false, attribution: null, reason: 'no_feature' };
  const layerId = String(feature.layer?.id ?? '');
  const properties = feature.properties ?? undefined;
  const id = resolveFeatureId(properties, feature.id);
  const idField = resolveFeatureIdField(properties, feature.id);
  if (id == null || !idField) {
    return { published: false, attribution: null, reason: 'no_stable_id' };
  }
  publishSelection('select', {
    source: 'map',
    layer_id: layerId,
    feature_id: id,
    selected_ids: [id],
    selected_categories: [],
    id_field: idField,
    properties,
  });
  const attribution = attributeSelection(feature, input);
  return { published: true, attribution };
}

/**
 * 判断选择能否投影到目标窗格。默认只允许同窗格；跨窗格要求 view_id 相同或
 * 两侧数据身份完全一致。候选/历史来源与当前来源默认 `unverified`。
 */
export function canProjectSelection(
  selection: SelectionContext | null,
  attribution: PaneSelectionAttribution | null,
  target: { view_id: string; source_identity: string | null; layer_id: string; id_field?: string | null },
): boolean {
  if (!selection || !attribution || selection.revision !== attribution.selection_revision) return false;
  if (attribution.view_id === target.view_id) return attribution.layer_id === target.layer_id;
  if (!attribution.source_identity || attribution.source_identity !== target.source_identity) return false;
  return attribution.layer_id === target.layer_id && attribution.id_field != null
    && attribution.id_field === target.id_field;
}

/** 选择失效（图层删除/会话切换/窗格关闭）时只清归属，不替选择权威做决定。 */
export function invalidatePaneSelection(viewId: string): void {
  if (current?.view_id === viewId) resetPaneSelectionAttribution();
}

/** 把已授权投影的选择表达式 AND 到指定层（纯函数；不改输入）。 */
export function applySelectionExpressionToSpec<
  T extends { layers?: Array<{ id?: string; source?: string; filter?: unknown }> },
>(spec: T, expression: unknown[] | null, layerIds: ReadonlySet<string>): T {
  if (!expression || layerIds.size === 0) return spec;
  let touched = false;
  const layers = spec.layers?.map((layer) => {
    if (!layer.id || !layerIds.has(layer.id)) return layer;
    touched = true;
    const prior = layer.filter as unknown[] | undefined;
    return { ...layer, filter: prior && prior.length ? ['all', prior, expression] : expression };
  });
  return touched ? { ...spec, layers } : spec;
}

/**
 * 主图过滤护栏：选择若来自右窗格，只有与主图**同一真实数据身份**才允许投影。
 * 防止候选/历史窗格与主图碰巧同 layer id 时，右图选择把主图过滤掉。
 */
export function selectionAllowedForPrimary(
  selection: SelectionContext | null,
  attribution: PaneSelectionAttribution | null,
  primarySources: Record<string, { ref_id?: string; ref?: string; content_revision?: number }> | undefined,
  primaryLayers: Array<{ id?: string; source?: string; id_field?: string }> | undefined,
): boolean {
  if (!selection || !attribution || selection.revision !== attribution.selection_revision) return true;
  const layer = primaryLayers?.find((candidate) => candidate.id === attribution.layer_id);
  const identity = sourceIdentityOf(primarySources, String(layer?.source ?? ''));
  return !!identity && identity === attribution.source_identity
    && attribution.id_field != null && attribution.id_field === layer?.id_field;
}
