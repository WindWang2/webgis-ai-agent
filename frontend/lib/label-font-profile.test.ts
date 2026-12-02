import { describe, expect, it } from 'vitest';
import { bundledLabelFontProfile } from './label-font-profile';

describe('bundled label font profile', () => {
  it('uses the pinned font advances rather than em estimates', () => {
    expect(bundledLabelFontProfile.measure('iii', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(9.9, 6);
    expect(bundledLabelFontProfile.measure('WWW', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(31.608, 6);
    expect(bundledLabelFontProfile.measure('学校', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(24, 6);
  });

  it('collapses unsupported multi-codepoint emoji clusters to one fallback em', () => {
    for (const text of ['👩‍💻', '🇨🇳', '👍🏽']) {
      expect(bundledLabelFontProfile.measure(text, { fontSize: 12, letterSpacing: 0 }).width).toBe(12);
    }
  });

  it('reports unsupported glyphs and applies grapheme letter spacing', () => {
    const result = bundledLabelFontProfile.measure('e\u0301😀', { fontSize: 12, letterSpacing: 1 });
    expect(result.missingGlyphs).toEqual(['😀']);
    expect(result.fallbackUsed).toBe(true);
    expect(result.width).toBeGreaterThan(12);
  });
});
