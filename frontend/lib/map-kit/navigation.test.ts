import { describe, it, expect, vi, beforeEach } from 'vitest';
import { flyTo, fitBounds, jumpTo, validateCoordinate, calculateBBox, calculateBBoxAsync, polygonAreaKm2, formatArea } from './navigation';
import type { ViewportParams } from './types';
import type { Map } from 'maplibre-gl';

describe('navigation', () => {
  let mockMap: Partial<Map>;

  beforeEach(() => {
    mockMap = {
      flyTo: vi.fn(),
      fitBounds: vi.fn(),
      jumpTo: vi.fn(),
    };
  });

  describe('validateCoordinate', () => {
    it('should return true for valid coordinates', () => {
      expect(validateCoordinate([0, 0])).toBe(true);
      expect(validateCoordinate([180, 90])).toBe(true);
      expect(validateCoordinate([-180, -90])).toBe(true);
    });

    it('should return false for invalid longitude', () => {
      expect(validateCoordinate([181, 0])).toBe(false);
      expect(validateCoordinate([-181, 0])).toBe(false);
    });

    it('should return false for invalid latitude', () => {
      expect(validateCoordinate([0, 91])).toBe(false);
      expect(validateCoordinate([0, -91])).toBe(false);
    });
  });

  describe('flyTo', () => {
    it('should call map.flyTo with correct parameters', () => {
      const params: ViewportParams = {
        center: [120, 30],
        zoom: 10,
        bearing: 45,
        pitch: 60,
      };
      flyTo(mockMap as Map, params);
      expect(mockMap.flyTo).toHaveBeenCalledWith({
        center: [120, 30],
        zoom: 10,
        bearing: 45,
        pitch: 60,
        duration: 1500,
      });
    });

    it('should throw error for invalid coordinates', () => {
      const params: ViewportParams = {
        center: [200, 30],
        zoom: 10,
      };
      expect(() => flyTo(mockMap as Map, params)).toThrow('Invalid coordinates');
    });
  });

  describe('fitBounds', () => {
    it('F-10: unwraps an antimeridian-crossing bbox (west > east) instead of collapsing it', () => {
      fitBounds(mockMap as Map, [177, -20, -178, -15]);
      const [[w, s, e, n]] = (mockMap.fitBounds as any).mock.calls.at(-1);
      expect([w, s, e, n]).toEqual([177, -20, 182, -15]);
    });

    it('should call map.fitBounds with correct parameters', () => {
      const bbox: [number, number, number, number] = [110, 20, 130, 40];
      fitBounds(mockMap as Map, bbox, 50);
      expect(mockMap.fitBounds).toHaveBeenCalledWith(bbox, {
        padding: 50,
        duration: 1500,
        maxZoom: 16,
      });
    });

    it('should throw error for invalid bbox', () => {
      const bbox: [number, number, number, number] = [200, 20, 130, 40];
      expect(() => fitBounds(mockMap as Map, bbox)).toThrow('Invalid coordinates in bbox');
    });

    it('should widen a degenerate single-point bbox instead of fitting to extreme zoom', () => {
      fitBounds(mockMap as Map, [104.08, 30.66, 104.08, 30.66]);
      const [box, opts] = (mockMap.fitBounds as ReturnType<typeof vi.fn>).mock.calls.at(-1)!;
      expect(box[2] - box[0]).toBeGreaterThanOrEqual(0.0029);
      expect(box[3] - box[1]).toBeGreaterThanOrEqual(0.0029);
      expect((box[0] + box[2]) / 2).toBeCloseTo(104.08, 5);
      expect(opts.maxZoom).toBe(16);
    });

    it('F-10.1: full-world bbox [180,s,-180,n] fits the globe instead of collapsing to a ~300m box', () => {
      // unwrap 后 span=0 曾命中 minSpan 退化 widening → 塌缩成 lng 180 旁
      // ~300m 盒，地图跳到极小范围而非全球。
      fitBounds(mockMap as Map, [180, -20, -180, 20]);
      const [box] = (mockMap.fitBounds as ReturnType<typeof vi.fn>).mock.calls.at(-1)!;
      expect(box[0]).toBe(-180);
      expect(box[2]).toBe(180);
      expect(box[2] - box[0]).toBe(360);
    });
  });

  describe('jumpTo', () => {
    it('should call map.jumpTo with correct parameters', () => {
      const params: ViewportParams = {
        center: [120, 30],
        zoom: 10,
      };
      jumpTo(mockMap as Map, params);
      expect(mockMap.jumpTo).toHaveBeenCalledWith({
        center: [120, 30],
        zoom: 10,
      });
    });
  });

  describe('calculateBBox', () => {
    it('should return null for empty or null inputs', () => {
      expect(calculateBBox(null)).toBeNull();
      expect(calculateBBox({})).toBeNull();
      expect(calculateBBox({ type: 'FeatureCollection', features: [] })).toBeNull();
    });

    it('should use precomputed bbox if valid', () => {
      const geojson = {
        type: 'FeatureCollection',
        bbox: [100, 10, 120, 30],
        features: []
      };
      expect(calculateBBox(geojson)).toEqual([100, 10, 120, 30]);
    });

    it('should correctly calculate bbox for FeatureCollection and filter NaN/Infinity', () => {
      const geojson = {
        type: 'FeatureCollection',
        features: [
          {
            type: 'Feature',
            geometry: {
              type: 'Point',
              coordinates: [116.4, 39.9]
            }
          },
          {
            type: 'Feature',
            geometry: {
              type: 'LineString',
              coordinates: [[116.2, 39.8], [NaN, 40.0], [116.8, Infinity], [117.0, 40.2]]
            }
          }
        ]
      };
      const bbox = calculateBBox(geojson);
      expect(bbox).toEqual([116.2, 39.8, 117.0, 40.2]);
    });

    it('should calculate bbox asynchronously using calculateBBoxAsync', async () => {
      const geojson = {
        type: 'Feature',
        geometry: {
          type: 'Polygon',
          coordinates: [[[10, 10], [20, 10], [20, 20], [10, 20], [10, 10]]]
        }
      };
      const bbox = await calculateBBoxAsync(geojson);
      expect(bbox).toEqual([10, 10, 20, 20]);
    });

    it('should traverse GeometryCollection (top level and as Feature.geometry)', () => {
      const top: GeoJSON.Geometry = {
        type: 'GeometryCollection',
        geometries: [
          { type: 'Point', coordinates: [10, 20] },
          { type: 'LineString', coordinates: [[30, 5], [40, 15]] },
        ],
      };
      expect(calculateBBox(top)).toEqual([10, 5, 40, 20]);

      const wrapped: GeoJSON.FeatureCollection = {
        type: 'FeatureCollection',
        features: [
          {
            type: 'Feature',
            properties: {},
            geometry: {
              type: 'GeometryCollection',
              geometries: [
                { type: 'Point', coordinates: [116, 39] },
                { type: 'Point', coordinates: [118, 41] },
              ],
            },
          },
        ],
      };
      expect(calculateBBox(wrapped)).toEqual([116, 39, 118, 41]);
    });

    it('recomputes after in-place mutation (no stale identity-keyed cache)', () => {
      // 旧实现以对象身份 WeakMap 缓存 bbox 且无失效机制 —— 同一对象原地
      // 变更 coordinates 后再次调用返回陈旧范围。
      const geojson: GeoJSON.Feature = {
        type: 'Feature',
        properties: {},
        geometry: { type: 'Point', coordinates: [10, 10] },
      };
      expect(calculateBBox(geojson)).toEqual([10, 10, 10, 10]);
      const pointGeometry = geojson.geometry as GeoJSON.Point;
      pointGeometry.coordinates[0] = 50;
      pointGeometry.coordinates[1] = 60;
      expect(calculateBBox(geojson)).toEqual([50, 60, 50, 60]);
    });
  });

  describe('polygonAreaKm2', () => {
    it('should return 0 for fewer than 3 coordinates', () => {
      expect(polygonAreaKm2([[0, 0], [1, 1]])).toBe(0);
    });

    it('should calculate equal area for closed and unclosed polygon coordinate arrays', () => {
      const unclosed: [number, number][] = [[116, 39], [117, 39], [117, 40], [116, 40]];
      const closed: [number, number][] = [[116, 39], [117, 39], [117, 40], [116, 40], [116, 39]];

      const areaUnclosed = polygonAreaKm2(unclosed);
      const areaClosed = polygonAreaKm2(closed);

      expect(areaUnclosed).toBeGreaterThan(0);
      expect(areaUnclosed).toBeCloseTo(areaClosed, 5);
    });
  });
});

describe('formatArea (#405)', () => {
  it('renders sub-km² areas in m² without the 1000× distance-formatter error', () => {
    // 0.5 km² is 500,000 m² — the distance formatter used to render "500m²".
    expect(formatArea(0.5)).toBe('500,000m²');
    expect(formatArea(0.0000005)).toBe('1m²');
  });

  it('renders >=1 km² areas in km²', () => {
    expect(formatArea(2.35)).toBe('2.35km²');
    expect(formatArea(1)).toBe('1.00km²');
  });
});
