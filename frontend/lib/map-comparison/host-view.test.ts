import { describe, expect, it } from 'vitest';

import { resolveHostView } from './host-view';

const FALLBACK = { longitude: 116.4074, latitude: 39.9042, zoom: 4 };

describe('resolveHostView (comparison detached host initial camera)', () => {
  it('continues from the main map last camera instead of the default view', () => {
    expect(resolveHostView({ longitude: 10, latitude: 15, zoom: 1.7, bearing: 0, pitch: 0 }, FALLBACK))
      .toEqual({ longitude: 10, latitude: 15, zoom: 1.7, bearing: 0, pitch: 0 });
  });

  it('falls back to the default view when the main camera is absent or non-finite', () => {
    expect(resolveHostView(null, FALLBACK)).toEqual(FALLBACK);
    expect(resolveHostView(undefined, FALLBACK)).toEqual(FALLBACK);
    expect(resolveHostView({ longitude: NaN, latitude: 15, zoom: 1.7 }, FALLBACK)).toEqual(FALLBACK);
    expect(resolveHostView({ longitude: 10, latitude: 15, zoom: Number.POSITIVE_INFINITY }, FALLBACK))
      .toEqual(FALLBACK);
  });
});
