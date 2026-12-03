import { describe, expect, it } from "vitest";

import type { SymbolAssetDocument, SymbolPrimitive } from "@/lib/cartographic-assets/contracts";
import { compileMapSpecToSvg } from "./mapspec-to-svg";

const XSS_PAYLOAD = '#fff"><script>alert(1)</script><rect fill="';
const ESCAPED = 'fill="#fff&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;&lt;rect fill=&quot;"';
const STROKE_ESCAPED = 'stroke="#fff&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;&lt;rect fill=&quot;"';

function pointSpec(binding: Record<string, unknown>) {
  return {
    version: "2.1",
    view: { center: [116.4, 39.9], zoom: 10 },
    sources: {
      pts: {
        type: "geojson",
        inlineData: {
          type: "FeatureCollection",
          features: [{
            type: "Feature",
            properties: {},
            geometry: { type: "Point", coordinates: [116.4, 39.9] },
          }],
        },
      },
    },
    layers: [{ id: "pts", source: "pts", type: "circle", paint: {}, symbol_asset: binding }],
  };
}

function areaSpec(binding: Record<string, unknown>) {
  return {
    version: "2.1",
    view: { center: [116.4, 39.9], zoom: 10 },
    sources: {
      zones: {
        type: "geojson",
        inlineData: {
          type: "FeatureCollection",
          features: [{
            type: "Feature",
            properties: {},
            geometry: {
              type: "Polygon",
              coordinates: [[[116.38, 39.88], [116.42, 39.88], [116.42, 39.92], [116.38, 39.92], [116.38, 39.88]]],
            },
          }],
        },
      },
    },
    layers: [{ id: "zones", source: "zones", type: "fill", paint: {}, symbol_asset: binding }],
  };
}

function pointDoc(primitives: SymbolPrimitive[]): SymbolAssetDocument {
  return {
    schema_version: 1,
    kind: "point_symbol",
    content_digest: "sha256:" + "c".repeat(64),
    viewbox: [12, 12],
    primitives,
  };
}

function tileDoc(primitives: SymbolPrimitive[]): SymbolAssetDocument {
  return {
    schema_version: 1,
    kind: "area_texture",
    content_digest: "sha256:" + "d".repeat(64),
    pattern: { type: "svg_tile", tile_viewbox: [12, 12], tile_primitives: primitives },
  };
}

const primitives: SymbolPrimitive[] = [
  { op: "rect", x: 0, y: 0, w: 12, h: 12, fill: XSS_PAYLOAD, stroke: XSS_PAYLOAD },
  { op: "line", x: 0, y: 0, w: 12, h: 12, stroke: XSS_PAYLOAD },
  { op: "path", fill: XSS_PAYLOAD, stroke: XSS_PAYLOAD, d: [["M", 0, 0], ["L", '1" /><script>alert(2)</script><path d="', 2]] },
];

describe("g40PrimitiveSvg attribute escaping (F-FE-01)", () => {
  it("escapes primitive fill, stroke, and path d for point symbols", () => {
    const doc = pointDoc(primitives);
    const docs = new Map([[doc.content_digest, doc]]);
    const svg = compileMapSpecToSvg(
      pointSpec({
        asset_id: "x",
        revision: 1,
        content_digest: doc.content_digest,
        kind: "point_symbol",
        params: {},
      }),
      { targetDpi: 72, symbolAssets: docs },
    );
    expect(svg).not.toContain(XSS_PAYLOAD);
    expect(svg).not.toContain("<script>");
    expect(svg).not.toContain('1" /><script>alert(2)</script><path d="');
    expect(svg).toContain(ESCAPED);
    expect(svg).toContain(STROKE_ESCAPED);
    expect(svg).toContain("&quot; /&gt;&lt;script&gt;alert(2)&lt;/script&gt;&lt;path d=&quot;");
  });

  it("escapes colorOverride before writing fill attributes", () => {
    const doc = pointDoc([
      { op: "rect", x: 0, y: 0, w: 12, h: 12, fill: "#00ff00" },
    ]);
    const docs = new Map([[doc.content_digest, doc]]);
    const svg = compileMapSpecToSvg(
      pointSpec({
        asset_id: "x",
        revision: 1,
        content_digest: doc.content_digest,
        kind: "point_symbol",
        params: { color: XSS_PAYLOAD },
      }),
      { targetDpi: 72, symbolAssets: docs },
    );
    expect(svg).not.toContain(XSS_PAYLOAD);
    expect(svg).not.toContain("<script>");
    expect(svg).toContain(ESCAPED);
    expect(svg).not.toContain('fill="#00ff00"');
  });

  it("escapes tile primitive fill and stroke the same way", () => {
    const doc = tileDoc(primitives);
    const docs = new Map([[doc.content_digest, doc]]);
    const svg = compileMapSpecToSvg(
      areaSpec({
        asset_id: "x",
        revision: 1,
        content_digest: doc.content_digest,
        kind: "area_texture",
        params: {},
      }),
      { targetDpi: 72, symbolAssets: docs },
    );
    expect(svg).not.toContain(XSS_PAYLOAD);
    expect(svg).not.toContain("<script>");
    expect(svg).toContain(ESCAPED);
    expect(svg).toContain(STROKE_ESCAPED);
  });
});
