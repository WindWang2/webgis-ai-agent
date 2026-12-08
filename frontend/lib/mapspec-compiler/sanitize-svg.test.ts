import { afterEach, describe, expect, it, vi } from 'vitest';

import { sanitizeSvgForInnerHTML } from './sanitize-svg';

const NS = 'xmlns="http://www.w3.org/2000/svg"';
const EMPTY = '<svg xmlns="http://www.w3.org/2000/svg"></svg>';

describe('sanitizeSvgForInnerHTML', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('keeps a well-formed compiled SVG', () => {
    const markup = `<svg ${NS}><g id="ok"><rect fill="#fff" width="1" height="1"/></g></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).toContain('<svg');
    expect(out).toContain('fill="#fff"');
    expect(out).toContain('id="ok"');
  });

  it('keeps compiler structures: clipPath/defs/use fragments/patterns/text/title/desc', () => {
    const markup = [
      `<svg ${NS} viewBox="0 0 10 10">`,
      '<title>Map</title><desc>desc</desc>',
      '<defs><clipPath id="c1"><rect x="0" y="0" width="5" height="5"/></clipPath>',
      '<pattern id="p1" patternUnits="userSpaceOnUse" width="2" height="2"><circle cx="1" cy="1" r="0.5"/></pattern></defs>',
      '<g class="mapspec-vector-layers" clip-path="url(#c1)" fill="url(#p1)">',
      '<use href="#p1"/><text x="1" y="2" font-size="3" text-anchor="middle">标签<tspan dx="1">b</tspan></text>',
      '<path d="M0 0 L1 1" stroke="#000" data-g34-id="x"/>',
      '</g></svg>',
    ].join('');
    const out = sanitizeSvgForInnerHTML(markup);
    for (const needle of ['<clipPath id="c1"', '<pattern id="p1"', 'clip-path="url(#c1)"', 'fill="url(#p1)"',
      '<use href="#p1"', '<title>Map</title>', '<tspan dx="1">b</tspan>', '标签', 'data-g34-id="x"', 'viewBox="0 0 10 10"']) {
      expect(out).toContain(needle);
    }
  });

  it('strips script tags and event-handler attributes', () => {
    const markup = `<svg ${NS}><script>alert(1)</script><rect fill="#fff" onclick="alert(2)" width="1" height="1"/></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toContain('<script');
    expect(out).not.toContain('alert(1)');
    expect(out).not.toContain('onclick');
    expect(out).toContain('fill="#fff"');
  });

  it('drops javascript: hrefs but keeps fragment and png data URLs', () => {
    const markup = [
      `<svg ${NS}>`,
      '<use href="#cartoasset-ab"/>',
      '<image href="data:image/png;base64,AAAA"/>',
      '<a href="javascript:alert(1)"></a>',
      '</svg>',
    ].join('');
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).toContain('href="#cartoasset-ab"');
    expect(out).toContain('data:image/png;base64,AAAA');
    expect(out).not.toContain('javascript:');
  });

  it('#2389 R2: removes <style> elements and style attributes', () => {
    const markup = `<svg ${NS} style="background:url(javascript:alert(1))"><style>@import url(https://evil.example/x.css);</style><rect style="fill:url(https://evil.example/p)" width="1" height="1"/></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toContain('style');
    expect(out).not.toContain('evil.example');
    expect(out).toContain('<rect');
  });

  it('#2389 R2: removes SMIL animation and <set>/<handler> elements', () => {
    const markup = [
      `<svg ${NS}>`,
      '<a><animate attributeName="href" values="javascript:alert(1)"/></a>',
      '<rect width="1" height="1"><set attributeName="onload" to="alert(2)"/></rect>',
      '<animateTransform attributeName="transform" type="rotate"/>',
      '<handler xmlns:ev="http://www.w3.org/2001/xml-events" ev:event="load">alert(3)</handler>',
      '</svg>',
    ].join('');
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out.toLowerCase()).not.toContain('animate');
    expect(out.toLowerCase()).not.toContain('<set');
    expect(out.toLowerCase()).not.toContain('handler');
    expect(out).not.toContain('javascript:');
    expect(out).not.toContain('alert(');
    expect(out).toContain('<rect');
  });

  it('#2389 R2: strips external/phishing hrefs from <a> but keeps fragment <use>', () => {
    const markup = `<svg ${NS} xmlns:xlink="http://www.w3.org/1999/xlink"><a href="https://phish.example/login" target="_blank"><text>click</text></a><a xlink:href="//phish.example"/><a href="#local"/><use xlink:href="#sym"/></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toContain('phish.example');
    expect(out).not.toContain('target=');
    expect(out).toContain('href="#local"');
    expect(out).toContain('xlink:href="#sym"');
  });

  it('#2389 R2: removes foreignObject/iframe subtrees and non-SVG namespaces', () => {
    const markup = `<svg ${NS}><foreignObject><body xmlns="http://www.w3.org/1999/xhtml"><img src="x"/></body></foreignObject><iframe src="https://evil.example"/></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toMatch(/foreignObject|iframe|<img|evil\.example/i);
  });

  it('#2389 R2: <image> keeps http(s)/root-relative/raster data URLs, drops svg data URLs and script schemes', () => {
    const markup = [
      `<svg ${NS}>`,
      '<image id="a" href="https://tiles.example/1/2/3.png"/>',
      '<image id="b" href="/api/v1/tiles/1/2/3.png"/>',
      '<image id="c" href="java\tscript:alert(1)"/>',
      '<image id="d" href="data:image/svg+xml;base64,PHN2Zz48c2NyaXB0PmFsZXJ0KDEpPC9zY3JpcHQ+PC9zdmc+"/>',
      '<image id="e" href="//evil.example/x.png"/>',
      '<use id="f" href="https://evil.example/x.svg#s"/>',
      '</svg>',
    ].join('');
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).toContain('https://tiles.example/1/2/3.png');
    expect(out).toContain('/api/v1/tiles/1/2/3.png');
    expect(out).not.toContain('script:alert');
    expect(out).not.toContain('svg+xml;base64');
    expect(out).not.toContain('//evil.example/x.png');
    expect(out).not.toContain('evil.example/x.svg');
  });

  it('#2389 R2: paint/clip references must be local fragments', () => {
    const markup = `<svg ${NS}><rect fill="url(https://evil.example/f.svg#p)" stroke="url(#ok)" clip-path="url('#c')"/></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toContain('evil.example');
    expect(out).toContain('stroke="url(#ok)"');
    expect(out).toContain("clip-path=\"url('#c')\"");
  });

  it('#2389 R2: strips comments and processing instructions', () => {
    const markup = `<?xml-stylesheet href="https://evil.example/x.css"?><svg ${NS}><!-- c --><rect width="1" height="1"/></svg>`;
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toContain('xml-stylesheet');
    expect(out).not.toContain('<!--');
  });

  it('#2389 R2: fails closed when DOMParser is unavailable (no regex passthrough)', () => {
    vi.stubGlobal('DOMParser', undefined);
    const markup = `<svg ${NS} onload="alert(1)"><a href="javascript:alert(2)"/></svg>`;
    expect(sanitizeSvgForInnerHTML(markup)).toBe(EMPTY);
  });

  it('fails closed on malformed or non-SVG roots', () => {
    expect(sanitizeSvgForInnerHTML('<svg><rect></svg>')).toBe(EMPTY);
    expect(sanitizeSvgForInnerHTML('<html xmlns="http://www.w3.org/1999/xhtml"><body/></html>')).toBe(EMPTY);
    expect(sanitizeSvgForInnerHTML('<script>alert(1)</script>')).toBe(EMPTY);
    expect(sanitizeSvgForInnerHTML('')).toBe(EMPTY);
  });

  it('keeps an allowed SVG fragment root (<g> swatch) and sanitizes it', () => {
    const out = sanitizeSvgForInnerHTML('<g class="cartoasset-swatch"><script>alert(1)</script><path d="M 0 0 L 1 1" fill="#000" onload="alert(2)"/></g>');
    expect(out).toContain('<g class="cartoasset-swatch"');
    expect(out).toContain('<path d="M 0 0 L 1 1" fill="#000"/>');
    expect(out).not.toMatch(/script|onload|alert/);
  });
});
