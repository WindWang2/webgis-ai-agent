import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';

import SymbolAssetPanel from './symbol-asset-panel';
import type { SymbolPrimitive } from '@/lib/cartographic-assets/contracts';

const swatch = vi.hoisted(() => ({ html: null as string | null }));

vi.mock('@/lib/cartographic-assets/rasterize', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/cartographic-assets/rasterize')>();
  return {
    ...actual,
    swatchSvgString: (...args: Parameters<typeof actual.swatchSvgString>) =>
      swatch.html ?? actual.swatchSvgString(...args),
  };
});

vi.mock('@/lib/mapspec/session-cursor', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/mapspec/session-cursor')>();
  return {
    ...actual,
    getMapSpecSessionCursor: () => ({
      sessionId: 'sess-1', revision: 1, ownerToken: null, mapspecFingerprint: undefined,
    }),
  };
});

const primitives: SymbolPrimitive[] = [
  { op: 'path', fill: '#000', d: [['M', 0, 0], ['L', 12, 12]] },
];

vi.mock('@/lib/cartographic-assets/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/cartographic-assets/api')>();
  return {
    ...actual,
    inspectLayerBinding: vi.fn(async () => ({
      revision: 1,
      eligibility: {
        layer_type: 'circle', supports_point_symbol: true, supports_area_texture: false,
      },
      current_binding: null,
    })),
    listAssets: vi.fn(async () => [{
      asset_id: 'builtin:dot', kind: 'point_symbol', name: 'dot', builtin: true,
      revision: 1, current_revision: 1, latest_revision: 1,
      content_digest: 'sha256:' + 'f'.repeat(64),
      document: {
        schema_version: 1, kind: 'point_symbol', viewbox: [12, 12], primitives,
        content_digest: 'sha256:' + 'f'.repeat(64),
      },
    }]),
  };
});

async function renderAndSelect() {
  const utils = render(<SymbolAssetPanel layerId="layer-1" />);
  const select = await screen.findByTestId('symbol-asset-select');
  await waitFor(() => expect(select.querySelectorAll('option').length).toBe(2));
  fireEvent.change(select, { target: { value: 'builtin:dot' } });
  const box = await screen.findByTestId('symbol-asset-swatch');
  return { ...utils, box };
}

describe('SymbolAssetPanel swatch injection (#2386)', () => {
  beforeEach(() => {
    swatch.html = null;
  });

  it('renders a benign swatch fragment', async () => {
    const { box } = await renderAndSelect();
    expect(box.querySelector('g.cartoasset-swatch path')).not.toBeNull();
  });

  it('strips executable markup that reaches the panel injection sink', async () => {
    swatch.html =
      '<g class="cartoasset-swatch"><script>alert(1)</script>' +
      '<path d="M 0 0" fill="#000" onload="alert(2)"/></g>';
    const { box } = await renderAndSelect();
    expect(box.querySelector('script')).toBeNull();
    expect(box.querySelector('path')).not.toBeNull();
    expect(box.querySelector('path')!.hasAttribute('onload')).toBe(false);
  });
});
