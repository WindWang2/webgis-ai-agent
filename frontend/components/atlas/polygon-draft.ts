/**
 * 多边形分幅范围草稿层（ADR-0333 WP1 前端）。
 *
 * 绘制中的顶点序列 / 已完成多边形经既有 `add_layer` 命令通道叠加
 * （fill+line 双通道，`custom-` 前缀自动获得底图切换重挂）；与本文件同目录
 * grid-preview-layer.ts 同款生命周期（remove_layer 对称清理）。
 * 纯函数无 React —— 与 grid-sheet-model.ts 同纪律（可单测、零依赖）。
 */
import type { AtlasGridSheetingRequest } from '@/lib/api/atlas-jobs';

export const CROP_PREVIEW_LAYER_ID = 'atlas-crop-preview';

export type LngLat = [number, number];

type CropFeatureCollection = {
  type: 'FeatureCollection';
  features: Array<{
    type: 'Feature';
    geometry: { type: 'Polygon'; coordinates: number[][][] };
    properties: { role: 'crop-draft' };
  }>;
};

/** 顶点序列（开放或闭合）→ 单 Polygon FC（开放环由后端 shapely 自动闭合）。 */
export function buildCropDraftGeoJSON(vertices: LngLat[]): CropFeatureCollection {
  const ring = [...vertices, vertices[0]] // 渲染面恒闭合（shapely 语义一致）
    .map(([lng, lat]) => [lng, lat]);
  return {
    type: 'FeatureCollection',
    features: vertices.length >= 3
      ? [{
          type: 'Feature',
          geometry: { type: 'Polygon', coordinates: [ring] },
          properties: { role: 'crop-draft' },
        }]
      : [],
  };
}

/** add_layer 命令载荷（fill+line 双通道；与网格叠加层同色系区分于紫）。 */
export function cropPreviewAddAction(geojson: CropFeatureCollection) {
  return [
    {
      command: 'add_layer' as const,
      params: {
        layerId: `${CROP_PREVIEW_LAYER_ID}-fill`,
        type: 'fill' as const,
        geojson,
        style: { 'fill-color': '#10b981', 'fill-opacity': 0.12 },
        flyTo: false,
      },
    },
    {
      command: 'add_layer' as const,
      params: {
        layerId: CROP_PREVIEW_LAYER_ID,
        type: 'line' as const,
        geojson,
        style: { 'line-color': '#10b981', 'line-width': 2 },
        flyTo: false,
      },
    },
  ];
}

/** remove_layer 命令载荷（fill+line 对称清理）。 */
export function cropPreviewRemoveAction() {
  return [
    {
      command: 'remove_layer' as const,
      params: { layerId: CROP_PREVIEW_LAYER_ID },
    },
    {
      command: 'remove_layer' as const,
      params: { layerId: `${CROP_PREVIEW_LAYER_ID}-fill` },
    },
  ];
}

/** 顶点序列 → WGS84 包络 (W, S, E, N)（bbox 必须等于多边形包络的契约）。 */
export function polygonEnvelope(vertices: LngLat[]): [
  number, number, number, number,
] {
  const lons = vertices.map((v) => v[0]);
  const lats = vertices.map((v) => v[1]);
  return [
    Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats),
  ];
}

/** 顶点序列是否构成可提交多边形（≥3 个互异顶点）。 */
export function isPolygonReady(vertices: LngLat[]): boolean {
  if (vertices.length < 3) return false;
  return new Set(vertices.map(([lng, lat]) => `${lng},${lat}`)).size >= 3;
}

/** round 6 位（与表单 bbox 输入同精度；包络回填 bbox 输入框）。 */
export function round6(v: number): number {
  return Math.round(v * 1e6) / 1e6;
}

/** 多边形在场时的请求块：bbox = 包络（回填语义），polygon 顶点随附。 */
export function withPolygon(
  base: AtlasGridSheetingRequest, vertices: LngLat[],
): AtlasGridSheetingRequest {
  return { ...base, polygon_wgs84: vertices.map(([lng, lat]) => [lng, lat]) };
}
