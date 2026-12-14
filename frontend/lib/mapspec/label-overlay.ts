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

/** 各层类型自己的几何 alpha 键（MapLibre 逐类型词表）。
 *  视觉闭环 QA Case 2 r4 实测：superset 清零把 `fill-extrusion-opacity`
 *  写进 fill 层 → `unknown property` 校验错误、层被拒（label 一并消失）。
 *  必须只写该类型支持的键。 */
const GEOMETRY_ALPHA_BY_TYPE: Record<string, string[]> = {
  fill: ['fill-opacity'],
  line: ['line-opacity'],
  circle: ['circle-opacity'],
  heatmap: ['heatmap-opacity'],
  'fill-extrusion': ['fill-extrusion-opacity'],
  raster: ['raster-opacity'],
};

export const LABEL_OVERLAY_SUFFIX = '__label_overlay';

function labelsOnlyClone(layer: MapSpecLayer): (MapSpecLayer & { opacity?: number }) | null {
  const alphaKeys = GEOMETRY_ALPHA_BY_TYPE[String(layer.type)];
  // symbol（文字/图标本身就是标注）与未知类型不克隆 —— 不产生非法层。
  if (!alphaKeys) return null;
  const paint: MapSpecLayerPaint = { ...(layer.paint || {}) };
  for (const key of alphaKeys) {
    (paint as Record<string, unknown>)[key] = 0;
  }
  const clone: MapSpecLayer & { opacity?: number } = {
    ...layer,
    id: `${layer.id}${LABEL_OVERLAY_SUFFIX}`,
    layout: { ...(layer.layout || {}), visibility: 'visible' },
    // layer.opacity 是 paint 之外的第二 alpha 通道（runtime_patch 授权的
    // 0.4 会被渲染方言换算回 fill-opacity）—— 必须一并清零，否则克隆层
    // 以 0.4 重新铺一遍分级色（QA Case 2 r4 实测）。标注子层的 paint 只有
    // text-color/halo，不受 layer.opacity 影响，文字照常显示。
    opacity: 0,
    paint,
  };
  return clone;
}

export interface LabelOverlayHudRow {
  id: string;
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
  const mountSourceBySpecId = new Map<string, string>();
  for (const row of hudLayers ?? []) {
    if (row.visible === false) continue;
    if (typeof row._mapspecLayerId === 'string' && row._mapspecLayerId) {
      mountSourceBySpecId.set(row._mapspecLayerId, row.id);
    }
  }
  if (mountSourceBySpecId.size === 0) return [];
  const out: MapSpecLayer[] = [];
  for (const layer of committedLayers) {
    const id = String(layer.id || '');
    const mountSource = mountSourceBySpecId.get(id);
    if (!mountSource) continue;
    if ((layer.layout as { visibility?: string } | undefined)?.visibility !== 'none') continue;
    const label = (layer as unknown as { label?: { field?: string } }).label;
    if (!label || typeof label !== 'object' || !label.field) continue;
    // 覆盖层的源必须是**挂载行的源**（committed spec 源在 Agent 挂载路径下
    // 是空壳 —— QA Case 2 r4 实测 featureCount=0，文本自然一个字也没有）。
    // 源不在合成源表、或数据未到位（ref-only）时不克隆。
    const mountSpec = specSources?.[mountSource];
    if (!mountSpec || isRefOnlySource(mountSpec)) continue;
    const clone = labelsOnlyClone(layer);
    if (clone) {
      clone.source = mountSource;
      out.push(clone);
    }
  }
  return out;
}
