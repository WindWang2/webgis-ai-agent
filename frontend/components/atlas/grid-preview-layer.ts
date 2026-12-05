/**
 * 网格分幅预览叠加层（ADR-0327）。
 *
 * 把预览计划的图幅 WGS84 边界构造成 GeoJSON Polygon FeatureCollection，
 * 经既有 `add_layer` 命令通道叠加为线图层（map-kit renderer 入口 + custom
 * overlay 台账由命令层负责 —— basemap 切换后重挂、与 agent 图层同一生命周期）。
 * 图层 id 固定前缀，卸载/关闭用 `remove_layer` 对称清理。
 */
import type { AtlasGridSheet } from '@/lib/api/atlas-jobs';

export const GRID_OVERLAY_LAYER_ID = 'atlas-grid-preview';

type GridFeatureCollection = {
  type: 'FeatureCollection';
  features: Array<{
    type: 'Feature';
    geometry: { type: 'Polygon'; coordinates: number[][][] };
    properties: { sheet_id: string; row: number; col: number };
  }>;
};

/** 预览图幅 → 矩形 Polygon FC（每幅带 sheet_id 属性，线图层描边即可辨读）。 */
export function buildGridPreviewGeoJSON(sheets: AtlasGridSheet[]): GridFeatureCollection {
  return {
    type: 'FeatureCollection',
    features: sheets.map((sheet) => {
      const [w, s, e, n] = sheet.bounds_wgs84;
      return {
        type: 'Feature',
        geometry: {
          type: 'Polygon',
          coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]],
        },
        properties: { sheet_id: sheet.sheet_id, row: sheet.row, col: sheet.col },
      };
    }),
  };
}

/** add_layer 命令载荷（dispatchAction 消费；line 通道 + 主题色描边）。 */
export function gridOverlayAddAction(geojson: GridFeatureCollection) {
  return {
    command: 'add_layer' as const,
    params: {
      layerId: GRID_OVERLAY_LAYER_ID,
      type: 'line' as const,
      geojson,
      style: { 'line-color': '#8b5cf6', 'line-width': 2 },
      flyTo: false,
    },
  };
}

/** remove_layer 命令载荷（与 add 对称清理）。 */
export function gridOverlayRemoveAction() {
  return {
    command: 'remove_layer' as const,
    params: { layerId: GRID_OVERLAY_LAYER_ID },
  };
}
