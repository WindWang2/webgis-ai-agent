import { describe, expect, it } from 'vitest';

import { sanitizeSvgForInnerHTML } from './sanitize-svg';

describe('sanitizeSvgForInnerHTML', () => {
  it('keeps a well-formed compiled SVG', () => {
    const markup = '<svg xmlns="http://www.w3.org/2000/svg"><g id="ok"><rect fill="#fff" width="1" height="1"/></g></svg>';
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).toContain('<svg');
    expect(out).toContain('fill="#fff"');
    expect(out).toContain('id="ok"');
  });

  it('strips script tags and event-handler attributes', () => {
    const markup = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect fill="#fff" onclick="alert(2)" width="1" height="1"/></svg>';
    const out = sanitizeSvgForInnerHTML(markup);
    expect(out).not.toContain('<script');
    expect(out).not.toContain('alert(1)');
    expect(out).not.toContain('onclick');
    expect(out).toContain('fill="#fff"');
  });

  it('drops javascript: hrefs but keeps fragment and png data URLs', () => {
    const markup = [
      '<svg xmlns="http://www.w3.org/2000/svg">',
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
});
