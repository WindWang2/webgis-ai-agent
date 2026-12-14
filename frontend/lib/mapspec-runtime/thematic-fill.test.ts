import { describe, expect, it } from 'vitest';
import {
  PLAIN_POLYGON_FILL_FACTOR,
  polygonFillOpacity,
  relativeLuminance,
  thematicBoundaryColor,
} from './thematic-fill';

const YLORRD = {
  type: 'graduated',
  field: 'count',
  breaks: [20, 29.6, 41.6, 49.4, 74.6, 90],
  palette_colors: ['#ffffb2', '#fed976', '#feb24c', '#fd8d3c', '#bd0026'],
};
const BLUES = {
  ...YLORRD,
  palette_colors: ['#f7fbff', '#c6dbef', '#6baed6', '#2171b5', '#08306b'],
};

describe('polygonFillOpacity', () => {
  it('a spec-bound thematic fill uses the authored opacity as the final alpha', () => {
    expect(polygonFillOpacity({ thematic: true, specBound: true, opacity: 0.4 })).toBe(0.4);
    expect(polygonFillOpacity({ thematic: true, specBound: true, opacity: undefined })).toBe(1);
  });

  it('plain polygons keep the legacy overlay damp', () => {
    expect(polygonFillOpacity({ thematic: false, specBound: true, opacity: 0.4 }))
      .toBeCloseTo(0.4 * PLAIN_POLYGON_FILL_FACTOR, 10);
    expect(polygonFillOpacity({ thematic: false, specBound: false, opacity: 1 }))
      .toBeCloseTo(PLAIN_POLYGON_FILL_FACTOR, 10);
  });

  it('a HUD-only thematic layer (no spec binding) is unchanged', () => {
    expect(polygonFillOpacity({ thematic: true, specBound: false, opacity: 0.4 }))
      .toBeCloseTo(0.4 * PLAIN_POLYGON_FILL_FACTOR, 10);
  });
});

describe('relativeLuminance', () => {
  it('follows the WCAG formula on hex colours (3- and 6-digit)', () => {
    expect(relativeLuminance('#ffffff')).toBeCloseTo(1, 6);
    expect(relativeLuminance('#000000')).toBeCloseTo(0, 6);
    expect(relativeLuminance('#fff')).toBeCloseTo(1, 6);
    expect(relativeLuminance('#bd0026')).toBeCloseTo(0.1097, 3);
  });

  it('returns null for anything that is not a hex colour', () => {
    expect(relativeLuminance('rgba(0,0,0,0.5)')).toBeNull();
    expect(relativeLuminance(42)).toBeNull();
    expect(relativeLuminance('#12')).toBeNull();
  });
});

describe('thematicBoundaryColor', () => {
  it('a light ramp (YlOrRd) gets the dark boundary', () => {
    expect(thematicBoundaryColor(YLORRD as never)).toBe('rgba(38, 50, 66, 0.75)');
  });

  it('a dark ramp (Blues) gets the light boundary', () => {
    expect(thematicBoundaryColor(BLUES as never)).toBe('rgba(255, 255, 255, 0.85)');
  });

  it('categorical legends read their class colours', () => {
    expect(thematicBoundaryColor({
      type: 'categorical',
      field: 'kind',
      categories: [{ key: 'a', color: '#fff5eb' }, { key: 'b', color: '#fee6ce' }],
    } as never)).toBe('rgba(38, 50, 66, 0.75)');
  });

  it('no parsable class colour → null (caller keeps its legacy behaviour)', () => {
    expect(thematicBoundaryColor(null)).toBeNull();
    expect(thematicBoundaryColor({ type: 'graduated', field: 'x', breaks: [0, 1] } as never)).toBeNull();
    expect(thematicBoundaryColor({
      type: 'categorical', field: 'k', categories: [{ key: 'a', color: 'red' }],
    } as never)).toBeNull();
  });
});
