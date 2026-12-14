import type { MapSpec, MapSpecLayer, MapSpecLayerPaint } from '@/lib/mapspec-compiler/types';
import { isRefOnlySource } from '@/lib/mapspec/ref-source-resolver';

/**
 * 「仅标注覆盖层」（视觉闭环 QA Case 2 能力缺口 G 的前端半部分）。
 *
 * 双表示现实：Agent 挂载路径下，spec 镜像层被 pending 停靠（layout
 * visibility=none），几何由绑定它的 ref 挂载行渲染。镜像层的 `${id}-label`
 * 标注子层随之一并隐藏 —— 即使 spec 层声明了 label（如 label_template
 * 派生的 label_text），地图上一个字都不出。
 *
 * 机制：对「被停靠 + 有可见挂载行 + 声明 label」的 spec 层，合成一个
 * 仅标注的克隆层（几何 paint 全透明、label 原样保留），追加到图层栈
 * 最上方（标注压所有几何，制图惯例）。主层自己可见时不克隆（主层自己
 * 出标注）；挂载行也被隐藏（轮次聚焦/用户真正隐藏）时不克隆 —— 与
 * 图例的有效可见性语义完全同源。
 */

/** 面/线/点/热力等几何通道的 alpha 全部清零，标注通道不受影响。 */
const GEOMETRY_ALPHA_KEYS = [
  'fill-opacity',
  'line-opacity',
  'circle-opacity',
  'heatmap-opacity',
  'fill-extrusion-opacity',
  'raster-opacity',
  'icon-opacity',
] as const;

export const LABEL_OVERLAY_SUFFIX = '__label_overlay';

function labelsOnlyClone(layer: MapSpecLayer): MapSpecLayer {
  const paint: MapSpecLayerPaint = { ...(layer.paint || {}) };
  for (const key of GEOMETRY_ALPHA_KEYS) {
    (paint as Record<string, unknown>)[key] = 0;
  }
  return {
    ...layer,
    id: `${layer.id}${LABEL_OVERLAY_SUFFIX}`,
    layout: { ...(layer.layout || {}), visibility: 'visible' },
    paint,
  };
}

export interface LabelOverlayHudRow {
  visible?: boolean;
  _mapspecLayerId?: string;
}

/**
 * 输入：已应用 pending 的 committed 层 + HUD 行（raw，含 visible 与
 * _mapspecLayerId）。输出追加在图层栈末尾的仅标注覆盖层（可为空数组）。
 */
export function labelOverlayLayers(
  committedLayers: ReadonlyArray<MapSpecLayer>,
  hudLayers: ReadonlyArray<LabelOverlayHudRow> | undefined,
  specSources?: MapSpec['sources'],
): MapSpecLayer[] {
  const visibleMounts = new Set<string>();
  for (const row of hudLayers ?? []) {
    if (row.visible === false) continue;
    if (typeof row._mapspecLayerId === 'string' && row._mapspecLayerId) {
      visibleMounts.add(row._mapspecLayerId);
    }
  }
  if (visibleMounts.size === 0) return [];
  const out: MapSpecLayer[] = [];
  for (const layer of committedLayers) {
    const id = String(layer.id || '');
    if (!visibleMounts.has(id)) continue;
    if ((layer.layout as { visibility?: string } | undefined)?.visibility !== 'none') continue;
    const label = (layer as unknown as { label?: { field?: string } }).label;
    if (!label || typeof label !== 'object' || !label.field) continue;
    // 数据未到位的 ref-only 源：覆盖层也画不出标注，不克隆（数据到达后
    // 下一次 compose 自然补上）。
    if (layer.source && specSources && isRefOnlySource(specSources[layer.source])) continue;
    out.push(labelsOnlyClone(layer));
  }
  return out;
}
