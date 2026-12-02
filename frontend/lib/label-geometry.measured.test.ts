import { describe, expect, it, vi } from 'vitest';
import {
  estimateLabelBox,
  fitLabelTextLayout,
  iterGraphemes,
  MAX_LABEL_CODE_POINTS,
  measureLabelLayout,
  wrapLabelMultilingual,
  wrapLabelText,
  wrapLabelTextLayout,
  type LabelFontProfile,
} from './label-geometry';

const identity = {
  fontId: 'test-face', family: 'Test Face', weight: 'normal', style: 'normal',
  sha256: 'a'.repeat(64), upem: 1000, ascent: 800, descent: -200,
  embedded: false, coverage: 'complete' as const,
};

function profile(overrides: Partial<LabelFontProfile> = {}): LabelFontProfile {
  return {
    identity,
    measure: (text, { fontSize }) => ({
      width: [...text].reduce((sum, ch) => sum + (ch === '\u0301' || ch === '\u200d' || ch === '💻' ? 0 : 10), 0) * fontSize / 10,
    }),
    ...overrides,
  };
}

const CLOSE_START = /^[，。、；：？！）》」』】〕〉”’…,.!?;:%‰°℃℉]/;
const OPEN_END = /[（《「『【〔〈“‘([{]$/;

const measured = { fontProfile: profile(), maxWidth: 100, fontSize: 10 };

describe('measured label typography', () => {
  it('rejects non-finite geometry and tiny shrink steps', () => {
    expect(() => measureLabelLayout('A', { fontProfile: profile(), fontSize: 1e308 })).toThrow(/finite/);
    expect(() => measureLabelLayout('A', {
      fontProfile: profile(), fontSize: 10, lineHeight: 1e308, halo: 1e308,
    })).toThrow(/finite/);
    expect(() => wrapLabelTextLayout('unfittable', {
      fontProfile: profile(), maxWidth: 1, maxLines: 1, fontSize: 10,
      minFontSize: 1, shrinkStep: 1e-300,
    })).toThrow(/4096/);
  });

  it('normalizes CRLF metadata in direct measurement', () => {
    const result = measureLabelLayout('A\r\nB', { fontProfile: profile() });
    expect(result.lines).toEqual(['A', 'B']);
    expect(result.visibleText).toBe('A\nB');
    expect(result.sourceText).toBe('A\r\nB');
  });

  it('wraps the full code-unit budget with linear measurement calls', () => {
    const measure = vi.fn(profile().measure);
    const result = wrapLabelTextLayout('中'.repeat(MAX_LABEL_CODE_POINTS), {
      fontProfile: { ...profile(), measure }, maxWidth: 100000, maxLines: 2, fontSize: 10,
    });
    expect(result.truncated).toBe(false);
    expect(measure.mock.calls.length).toBeLessThan(MAX_LABEL_CODE_POINTS * 4);
  });

  it('bounds the rendered ascent and descent in the measured box', () => {
    const layout = measureLabelLayout('Ag', { fontProfile: profile(), fontSize: 12 });
    expect(layout.height).toBeGreaterThanOrEqual(layout.ascent - layout.descent);
    expect(layout.baselineOffset).toBeGreaterThanOrEqual(layout.ascent);
    expect(layout.lineExtent).toBeGreaterThanOrEqual(layout.ascent - layout.descent);
  });

  it('keeps Chinese number-plus-unit tokens coherent', () => {
    for (const [text, token] of [['面积12平方公里', '12平方公里'], ['温度25摄氏度', '25摄氏度']] as const) {
      const result = wrapLabelTextLayout(text, {
        fontProfile: profile(), maxWidth: 30, maxLines: 5, fontSize: 10,
      });
      expect(result.lines.join('')).toContain(token);
    }
  });

  it('matches Python token boundaries for slash, underscore, plus and dash runs', () => {
    for (const text of ['foo/bar', 'foo_bar', 'foo+bar', 'foo—bar']) {
      const result = wrapLabelTextLayout(text, {
        fontProfile: profile(), maxWidth: 30, maxLines: 5, fontSize: 10,
      });
      expect(result.lines).toEqual(['foo', text[3], 'bar']);
    }
  });

  it('rejects label text above the hard code-unit budget', () => {
    expect(() => iterGraphemes('中'.repeat(MAX_LABEL_CODE_POINTS + 1))).toThrow(/code units/);
    expect(() => measureLabelLayout('中'.repeat(MAX_LABEL_CODE_POINTS + 1), measured)).toThrow(/code units/);
  });

  it('segments combining marks and ZWJ sequences without splitting them', () => {
    expect(iterGraphemes('e\u0301👩\u200d💻')).toEqual(['e\u0301', '👩\u200d💻']);
    const measure = vi.fn(profile().measure);
    const result = measureLabelLayout('e\u0301👩\u200d💻', { fontProfile: { ...profile(), measure } });
    expect(result.lineWidths).toEqual([24]);
    expect(measure.mock.calls.map(call => call[0])).toEqual(['e\u0301👩\u200d💻']);
  });

  it('uses a deterministic fallback when Intl.Segmenter is unavailable', () => {
    const original = Intl.Segmenter;
    Object.defineProperty(Intl, 'Segmenter', { value: undefined, configurable: true });
    try {
      expect(iterGraphemes('e\u0301👩\u200d💻')).toEqual(['e\u0301', '👩\u200d💻']);
    } finally {
      Object.defineProperty(Intl, 'Segmenter', { value: original, configurable: true });
    }
  });

  it('keeps CJK closing punctuation off line starts and opening punctuation off line ends', () => {
    const result = wrapLabelTextLayout('甲（乙丙）丁', { ...measured, maxWidth: 30, maxLines: 3, wrapMode: 'cjk_char' });
    expect(result.lines.every(line => !CLOSE_START.test(line) && !OPEN_END.test(line))).toBe(true);
    expect(result.lines.join('')).toBe('甲（乙丙）丁');
    expect(result.truncated).toBe(false);
  });

  it('keeps Latin words and spaced number+unit runs coherent', () => {
    const words = wrapLabelTextLayout('alpha beta 12 km', { ...measured, maxWidth: 50, maxLines: 3, wrapMode: 'latin_word' });
    expect(words.lines).toEqual(['alpha', 'beta', '12 km']);
    const numbers = wrapLabelTextLayout('12 km', { ...measured, maxWidth: 35, maxLines: 1, wrapMode: 'latin_word' });
    expect(numbers.lines).toEqual(['12 km']);
    expect(numbers.overflow).toBe(true);
    expect(numbers.truncated).toBe(false);
  });

  it('splits an overwide Latin word at grapheme boundaries and ellipsizes the last line', () => {
    const result = wrapLabelTextLayout('abcdefgh ij', { ...measured, maxWidth: 30, maxLines: 1 });
    expect(result.lines).toEqual(['ab…']);
    expect(result.truncated).toBe(true);
    expect(result.overflow).toBe(true);
    expect(result.omittedText).toBe('cdefgh ij');
    expect(result.truncatedGraphemes).toBe(9);
  });

  it('reports missing glyphs and fallback without claiming measured fallback coverage', () => {
    const missing = profile({
      measure: text => ({ width: text.length * 10, missingGlyphs: ['🙂'], fallbackUsed: true }),
      missingGlyphs: () => ['🙂'],
    });
    const result = measureLabelLayout('A🙂', { fontProfile: missing, halo: 2, letterSpacing: 1 });
    expect(result.missingGlyphs).toEqual(['🙂']);
    expect(result.fallbackUsed).toBe(true);
    expect(result.fallbackReasons).toContain('MISSING_GLYPHS');
    expect(result.fontIdentity.coverage).toBe('partial');
    expect(result.lineWidths).toEqual([30]);
    expect(result.width).toBe(34);
  });

  it('returns real font metrics, style metadata, and rotated AABB including halo', () => {
    const result = measureLabelLayout('AB\nC', {
      fontProfile: profile(), fontSize: 10, lineHeight: 1.5, halo: 2,
      rotationDeg: 90, alignment: 'center', baseline: 'middle',
    });
    expect(result.fontSize).toBe(10);
    expect(result.appliedFontSize).toBe(10);
    expect(result.ascent).toBe(8);
    expect(result.descent).toBe(-2);
    expect(result.lineHeight).toBe(1.5);
    expect(result.width).toBe(24);
    expect(result.height).toBe(34);
    expect(result.alignment).toBe('center');
    expect(result.baseline).toBe('middle');
    expect(result.box[0]).toBeCloseTo(-17);
    expect(result.box[1]).toBeCloseTo(-12);
    expect(result.box[2]).toBeCloseTo(17);
    expect(result.box[3]).toBeCloseTo(12);
    expect(result.visibleText).toBe('AB\nC');
    expect(result.fontIdentity.sha256).toBe('a'.repeat(64));
  });

  it('shrinks deterministically but never below the minimum font size', () => {
    const text = 'abcd';
    const fit = fitLabelTextLayout(text, { ...measured, maxWidth: 40, fontSize: 10, minFontSize: 8, shrinkStep: 1 });
    expect(fit.appliedFontSize).toBe(10);
    expect(fit.lines).toEqual(['abcd']);
    const floor = fitLabelTextLayout(text, { ...measured, maxWidth: 30, fontSize: 10, minFontSize: 8, shrinkStep: 1 });
    expect(floor.appliedFontSize).toBe(8);
    expect(floor.lines).toEqual(['ab…']);
    expect(floor.truncated).toBe(true);
  });

  it('opts existing primitives into measured behavior without changing legacy outputs', () => {
    expect(estimateLabelBox('甲A', 10)).toEqual([16, 12]);
    expect(estimateLabelBox('甲A', 10, measured)).toEqual([20, 12]);
    expect(wrapLabelText('甲乙丙', 3, 2)).toEqual(['甲', '乙']);
    expect(wrapLabelText('甲乙丙', 3, 2, { ...measured, maxWidth: 20 })).toEqual(['甲乙', '丙']);
    expect(wrapLabelMultilingual('alpha beta', 20, 2)).toEqual(['alpha beta']);
    expect(wrapLabelMultilingual('alpha beta', 20, 2, { ...measured, maxWidth: 50, wrapMode: 'latin_word' })).toEqual(['alpha', 'beta']);
  });

  it.each([
    { maxWidth: 0 }, { maxWidth: Number.NaN }, { maxWidth: Number.POSITIVE_INFINITY },
    { fontSize: 0 }, { fontSize: -1 }, { minFontSize: 11 }, { minFontSize: 0 },
    { shrinkStep: 0 }, { lineHeight: 0 }, { halo: -1 }, { rotationDeg: Number.NaN },
    { letterSpacing: Number.POSITIVE_INFINITY }, { maxLines: 0 },
  ])('rejects invalid measured bounds/options: %j', invalid => {
    expect(() => wrapLabelTextLayout('A', { ...measured, fontSize: 10, ...invalid })).toThrow();
  });

  it('rejects unsupported alignment, baseline, wrap mode, and malformed font identity', () => {
    expect(() => measureLabelLayout('A', { fontProfile: profile(), alignment: 'justify' as never })).toThrow();
    expect(() => measureLabelLayout('A', { fontProfile: profile(), baseline: 'random' as never })).toThrow();
    expect(() => wrapLabelTextLayout('A', { ...measured, wrapMode: 'random' as never })).toThrow();
    expect(() => measureLabelLayout('A', { fontProfile: { ...profile(), identity: { ...identity, sha256: 'bad' } } })).toThrow();
  });
});
