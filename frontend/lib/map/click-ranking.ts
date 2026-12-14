/**
 * 点选命中排序（视觉闭环 QA Case 4 实测）。
 *
 * 一次点击落在「缓冲区/分析面 + 原始 POI 点」的重叠区时，MapLibre 的
 * queryRenderedFeatures 按样式层叠放序返回，顶层是面 —— 弹窗主选中于是
 * 变成没有名称/区县的分析面，学校名称与所属区县被拦截。
 *
 * 通用规则（不含业务特判）：**点状几何比面状几何是更具体的指向目标**。
 * 命中混合几何时，点（circle/symbol）优先于线，线优先于面（fill/
 * fill-extrusion/heatmap/raster）；同优先级保持 MapLibre 原返回序
 * （稳定排序），原有 product_ref 流产品专用排序在调用方先行处理。
 */

export interface ClickFeatureLike {
  layer?: { type?: string };
}

function geometryRank(feature: ClickFeatureLike): number {
  const type = feature.layer?.type;
  if (type === 'circle' || type === 'symbol') return 0;
  if (type === 'line') return 1;
  if (type === 'fill' || type === 'fill-extrusion' || type === 'heatmap' || type === 'raster') return 2;
  return 3;
}

/** 返回按点→线→面排序的新数组（输入不被修改，同 rank 稳定）。 */
export function rankClickFeatures<T extends ClickFeatureLike>(features: readonly T[]): T[] {
  return features
    .map((feature, index) => ({ feature, index }))
    .sort((a, b) => geometryRank(a.feature) - geometryRank(b.feature) || a.index - b.index)
    .map((entry) => entry.feature);
}
