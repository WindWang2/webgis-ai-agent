import { describe, expect, it } from 'vitest';
import { bundledLabelFontProfile } from './label-font-profile';

describe('bundled label font profile', () => {
  it('uses the pinned font advances rather than em estimates', () => {
    expect(bundledLabelFontProfile.measure('iii', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(9.9, 6);
    expect(bundledLabelFontProfile.measure('WWW', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(31.608, 6);
    expect(bundledLabelFontProfile.measure('学校', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(24, 6);
  });

  it('uses the shared Unicode wide-range table for single missing glyphs', () => {
    for (const text of ['✅', '☔', '〈', '◽']) {
      expect(bundledLabelFontProfile.measure(text, { fontSize: 12, letterSpacing: 0 }).width).toBe(12);
    }
  });

  it('keeps spacing combining marks required but cluster fallback coherent', () => {
    expect(bundledLabelFontProfile.missingGlyphs?.('\u093e')).toEqual(['\u093e']);
    expect(bundledLabelFontProfile.measure('\u093e', { fontSize: 12, letterSpacing: 0 }).width).toBeCloseTo(7.2, 6);
    expect(bundledLabelFontProfile.measure('क\u093e', { fontSize: 12, letterSpacing: 0 }).width).toBe(12);
  });

  it('collapses unsupported multi-codepoint emoji clusters to one fallback em', () => {
    for (const text of ['👩‍💻', '🇨🇳', '👍🏽']) {
      expect(bundledLabelFontProfile.measure(text, { fontSize: 12, letterSpacing: 0 }).width).toBe(12);
    }
  });

  it('requires fallback for emoji keycap presentation sequences', () => {
    for (const text of ['1\ufe0f\u20e3', '#\ufe0f\u20e3']) {
      expect(bundledLabelFontProfile.missingGlyphs?.(text)).toEqual([text]);
      const result = bundledLabelFontProfile.measure(text, { fontSize: 12, letterSpacing: 0 });
      expect(result.width).toBe(12);
      expect(result.fallbackUsed).toBe(true);
    }
  });

  it('reports unsupported glyphs and applies grapheme letter spacing', () => {
    const result = bundledLabelFontProfile.measure('e\u0301😀', { fontSize: 12, letterSpacing: 1 });
    expect(result.missingGlyphs).toEqual(['😀']);
    expect(result.fallbackUsed).toBe(true);
    expect(result.width).toBeGreaterThan(12);
  });
});
