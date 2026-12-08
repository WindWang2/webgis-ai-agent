import { render } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';

import { CategoricalLegend } from './categorical-legend';

const swatch = vi.hoisted(() => ({ html: null as string | null }));

vi.mock('@/lib/cartographic-assets/legend-swatch', () => ({
  resolveBindingSwatch: () => swatch.html,
}));

const spec = {
  type: 'categorical' as const,
  field: 'pop',
  categories: [
    { key: 'HH', color: '#ff0000', label: 'High-High' },
  ],
};

const symbolAsset = { asset_id: 'a', revision: 1, content_digest: 'sha256:' + 'e'.repeat(64) };

describe('CategoricalLegend asset swatch injection (#2386)', () => {
  beforeEach(() => {
    swatch.html = null;
  });

  it('keeps a benign swatch fragment and the white backdrop', () => {
    swatch.html = '<g class="cartoasset-swatch"><path d="M 0 0 L 1 1" fill="#000"/></g>';
    const { container } = render(
      <CategoricalLegend spec={spec} symbolAsset={symbolAsset} />,
    );
    const svg = container.querySelector('[data-testid="cat-swatch-asset"]');
    expect(svg).not.toBeNull();
    expect(svg!.querySelector('rect[fill="#ffffff"]')).not.toBeNull();
    expect(svg!.querySelector('g.cartoasset-swatch path')).not.toBeNull();
  });

  it('strips executable markup that reaches the legend injection sink', () => {
    swatch.html =
      '<g class="cartoasset-swatch"><script>alert(1)</script>' +
      '<path d="M 0 0" fill="#000" onload="alert(2)"/>' +
      '<a href="javascript:alert(3)"><rect width="1" height="1"/></a></g>';
    const { container } = render(
      <CategoricalLegend spec={spec} symbolAsset={symbolAsset} />,
    );
    const svg = container.querySelector('[data-testid="cat-swatch-asset"]')!;
    expect(svg.querySelector('script')).toBeNull();
    expect(svg.querySelector('path')).not.toBeNull();
    expect(svg.querySelector('path')!.hasAttribute('onload')).toBe(false);
    expect(svg.querySelector('a')!.hasAttribute('href')).toBe(false);
  });
});
