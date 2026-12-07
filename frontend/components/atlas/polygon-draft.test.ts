/**
 * 多边形分幅范围草稿层纯函数测试（ADR-0333 WP1 前端）。
 *
 * 包络计算 / 闭合判定 / GeoJSON 构造 / 请求块附顶点 —— 全部纯函数零 React。
 */
import { describe, it, expect } from 'vitest';
import {
  buildCropDraftGeoJSON,
  isPolygonReady,
  polygonEnvelope,
  withPolygon,
} from './polygon-draft';

describe('polygon-draft 纯函数', () => {
  it('polygonEnvelope 取四极（W,S,E,N 顺序）', () => {
    expect(polygonEnvelope([[2, 1], [0, 3], [1, 0], [1, 2]]))
      .toEqual([0, 0, 2, 3]);
  });

  it('isPolygonReady：≥3 互异顶点；重复顶点不算数', () => {
    expect(isPolygonReady([[0, 0], [1, 0]])).toBe(false);
    expect(isPolygonReady([[0, 0], [1, 0], [1, 1]])).toBe(true);
    // 4 击含 1 重复 → 去重后 3 个互异角点仍是合法多边形
    expect(isPolygonReady([[0, 0], [1, 0], [1, 1], [1, 1]])).toBe(true);
    expect(isPolygonReady([[0, 0], [1, 0], [1, 0]])).toBe(false);
    expect(isPolygonReady([])).toBe(false);
  });

  it('buildCropDraftGeoJSON：≥3 顶点闭合环（首尾同点）；<3 空要素', () => {
    const fc = buildCropDraftGeoJSON([[0, 0], [1, 0], [1, 1]]);
    expect(fc.features).toHaveLength(1);
    const ring = fc.features[0].geometry.coordinates[0];
    expect(ring[0]).toEqual(ring[ring.length - 1]);
    expect(ring).toHaveLength(4);
    expect(buildCropDraftGeoJSON([[0, 0], [1, 0]]).features).toHaveLength(0);
  });

  it('withPolygon：请求块附顶点（bbox 由调用方回填为包络）', () => {
    const base = {
      bbox_wgs84: [0, 0, 1, 1] as [number, number, number, number],
      target_scale: 50000,
      page_width_mm: 297,
      page_height_mm: 210,
    };
    const req = withPolygon(base, [[0, 0], [1, 0], [1, 1]]);
    expect(req.polygon_wgs84).toEqual([[0, 0], [1, 0], [1, 1]]);
    expect(req.bbox_wgs84).toEqual([0, 0, 1, 1]);
  });
});
