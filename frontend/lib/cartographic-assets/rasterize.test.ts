import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SymbolAssetDocument, SymbolPrimitive, TextureParams } from './contracts';
import { rasterizeAreaTexture, swatchSvgString } from './rasterize';

const textureParams: TextureParams = {
  spacing_px: 12,
  angle_deg: 45,
  stroke_width_px: 1.5,
  pattern_scale: 1,
  fg_color: '#334155',
  bg_color: 'transparent',
};

function tileDoc(
  viewbox: [number, number],
  primitives: SymbolPrimitive[] = [],
): SymbolAssetDocument {
  return {
    schema_version: 1,
    kind: 'area_texture',
    content_digest: 'sha256:' + 'a'.repeat(64),
    pattern: { type: 'svg_tile', tile_viewbox: viewbox, tile_primitives: primitives },
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('rasterizeAreaTexture svg_tile', () => {
  it('uses one scale factor when the scaled tile exceeds the pixel cap', () => {
    let canvas: HTMLCanvasElement | undefined;
    const scale = vi.fn();
    const ctx = {
      scale,
      setTransform: vi.fn(),
      getImageData: vi.fn((_x: number, _y: number, w: number, h: number) => ({
        width: w,
        height: h,
        data: new Uint8ClampedArray(w * h * 4),
      })),
    };
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (this: HTMLCanvasElement) {
      // mock 需要捕获被测代码实际拿到的 canvas 实例（this 别名是该模式
      // 的唯一表达；存量 lint 门此前未覆盖到此文件，P2 2026-12-03 补录）。
      // eslint-disable-next-line @typescript-eslint/no-this-alias
      canvas = this;
      return ctx as unknown as CanvasRenderingContext2D;
    });

    const image = rasterizeAreaTexture(tileDoc([300, 12]), textureParams, 2);

    expect(image.width).toBe(256);
    expect(image.height).toBe(10);
    expect(canvas?.width).toBe(256);
    expect(canvas?.height).toBe(10);
    expect(scale).toHaveBeenCalledTimes(1);
    const [sx, sy] = scale.mock.calls[0];
    expect(sx).toBe(sy);
    expect(sx).toBeCloseTo(256 / 300);
  });
});

describe('swatchSvgString primitive attributes', () => {
  it('escapes primitive fill and stroke for both point and tile swatches', () => {
    const payload = '#fff"><script>alert(1)</script><rect fill="';
    const primitives: SymbolPrimitive[] = [
      { op: 'rect', x: 0, y: 0, w: 12, h: 12, fill: payload, stroke: payload },
      { op: 'line', x: 0, y: 0, w: 12, h: 12, stroke: payload },
    ];
    const pointDoc: SymbolAssetDocument = {
      schema_version: 1,
      kind: 'point_symbol',
      content_digest: 'sha256:' + 'b'.repeat(64),
      viewbox: [12, 12],
      primitives,
    };

    for (const svg of [
      swatchSvgString(pointDoc, {}, 24, 24),
      swatchSvgString(tileDoc([12, 12], primitives), {}, 24, 24),
    ]) {
      expect(svg).not.toContain(payload);
      expect(svg).not.toContain('<script>');
      expect(svg).toContain('fill="#fff&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;&lt;rect fill=&quot;"');
      expect(svg).toContain('stroke="#fff&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;&lt;rect fill=&quot;"');
    }
  });
});

// #2386（F-FE-R1）：path `d` / points / 数值几何属性未转义 —— 与
// mapspec-to-svg.primitives.test.ts 的恶意载荷同构。
describe('swatchSvgString geometry attribute escaping (#2386)', () => {
  const PATH_PAYLOAD = '1" /><script>alert(2)</script><path d="';
  const POINTS_PAYLOAD = '2" onload="alert(3)" x="';
  const NUM_PAYLOAD = '3"><image href="javascript:alert(4)"/><rect x="';

  function pointDoc(primitives: SymbolPrimitive[]): SymbolAssetDocument {
    return {
      schema_version: 1,
      kind: 'point_symbol',
      content_digest: 'sha256:' + 'c'.repeat(64),
      viewbox: [12, 12],
      primitives,
    };
  }

  const malicious: SymbolPrimitive[] = [
    {
      op: 'path',
      fill: '#000',
      d: [['M', 0, 0], ['L', PATH_PAYLOAD, 2]] as unknown as (string | number)[][],
    },
    {
      op: 'polygon',
      fill: '#000',
      points: [[0, 0], [POINTS_PAYLOAD, 1], [2, 2]] as unknown as [number, number][],
    },
    {
      op: 'polyline',
      stroke: '#000',
      points: [[0, 0], [POINTS_PAYLOAD, 1]] as unknown as [number, number][],
    },
    {
      op: 'circle',
      fill: '#000',
      cx: NUM_PAYLOAD as unknown as number,
      cy: NUM_PAYLOAD as unknown as number,
      r: NUM_PAYLOAD as unknown as number,
    },
    {
      op: 'rect',
      fill: '#000',
      x: NUM_PAYLOAD as unknown as number,
      y: 0,
      w: NUM_PAYLOAD as unknown as number,
      h: 1,
      opacity: NUM_PAYLOAD as unknown as number,
    },
    {
      op: 'line',
      stroke: '#000',
      x: 0,
      y: 0,
      w: NUM_PAYLOAD as unknown as number,
      h: 1,
      stroke_width: NUM_PAYLOAD as unknown as number,
    },
  ];

  it.each([
    ['point symbol', () => swatchSvgString(pointDoc(malicious), {}, 24, 24)],
    ['svg_tile', () => swatchSvgString(tileDoc([12, 12], malicious), {}, 24, 24)],
  ])('escapes path d, points and numeric geometry attrs (%s)', (_name, render) => {
    const svg = render();
    for (const payload of [PATH_PAYLOAD, POINTS_PAYLOAD, NUM_PAYLOAD]) {
      expect(svg).not.toContain(payload);
    }
    expect(svg).not.toContain('<script');
    expect(svg).not.toContain('<image');
    expect(svg).not.toContain('onload="');
    expect(svg).toContain('d="M 0 0 L 1&quot; /&gt;&lt;script&gt;alert(2)&lt;/script&gt;&lt;path d=&quot; 2"');
    expect(svg).toContain('points="0,0 2&quot; onload=&quot;alert(3)&quot; x=&quot;,1 2,2"');
    expect(svg).toContain('<polygon');
    expect(svg).toContain('<polyline');
    expect(svg).toContain('cx="3&quot;&gt;&lt;image href=&quot;javascript:alert(4)&quot;/&gt;&lt;rect x=&quot;"');

    // 解析后不得出现注入元素或事件属性
    const doc = new DOMParser().parseFromString(
      `<svg xmlns="http://www.w3.org/2000/svg">${svg}</svg>`, 'image/svg+xml');
    expect(doc.querySelector('parsererror')).toBeNull();
    expect(doc.querySelectorAll('script, image').length).toBe(0);
    for (const el of Array.from(doc.querySelectorAll('*'))) {
      for (const attr of Array.from(el.attributes)) {
        expect(attr.name.toLowerCase().startsWith('on')).toBe(false);
      }
    }
  });

  it('keeps benign geometry byte-identical', () => {
    const svg = swatchSvgString(pointDoc([
      { op: 'path', fill: '#123456', d: [['M', 0, 0], ['L', 12, 12]] },
      { op: 'circle', fill: '#123456', cx: 6, cy: 6, r: 3 },
      { op: 'polygon', fill: '#123456', points: [[0, 0], [1, 0], [1, 1]] },
    ]), {}, 12, 12);
    expect(svg).toContain('<path d="M 0 0 L 12 12" fill="#123456"/>');
    expect(svg).toContain('<circle cx="6" cy="6" r="3" fill="#123456"/>');
    expect(svg).toContain('<polygon points="0,0 1,0 1,1" fill="#123456"/>');
  });
});
