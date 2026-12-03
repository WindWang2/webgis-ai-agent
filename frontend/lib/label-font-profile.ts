import metrics from './label-font-metrics.v1.json';
import { iterGraphemes, type LabelFontProfile, type LabelTextMeasurement } from './label-geometry';

const advances = metrics.advances as Record<string, number>;
const wideRanges = metrics.wide_ranges as Array<[number, number]>;
const IGNORABLE = /[\p{Mn}\p{Me}\p{Cf}\p{Cc}]/u;

function isWide(codePoint: number): boolean {
  let low = 0;
  let high = wideRanges.length - 1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    const [start, end] = wideRanges[middle];
    if (codePoint < start) high = middle - 1;
    else if (codePoint > end) low = middle + 1;
    else return true;
  }
  return false;
}

function requiresEmojiFallback(grapheme: string): boolean {
  return grapheme.includes('\u20e3');
}

function missingGlyphs(text: string): string[] {
  const missing: string[] = [];
  const seen = new Set<string>();
  for (const grapheme of iterGraphemes(text)) {
    if (requiresEmojiFallback(grapheme)) {
      if (!seen.has(grapheme)) {
        seen.add(grapheme);
        missing.push(grapheme);
      }
    } else {
      for (const character of grapheme) {
        const codePoint = character.codePointAt(0)!;
        if (seen.has(character) || /\s/u.test(character) || IGNORABLE.test(character)
          || advances[String(codePoint)] !== undefined) continue;
        seen.add(character);
        missing.push(character);
      }
    }
    if (missing.length >= 32) break;
  }
  return missing.slice(0, 32);
}

/** Synchronous measured profile backed by the same pinned font manifest as Python. */
export const bundledLabelFontProfile: LabelFontProfile = {
  identity: {
    fontId: metrics.font_id,
    family: metrics.family,
    weight: metrics.weight,
    style: metrics.style,
    sha256: metrics.sha256,
    upem: metrics.upem,
    ascent: metrics.ascent,
    descent: metrics.descent,
    embedded: true,
    coverage: 'partial',
  },
  missingGlyphs,
  measure(text, { fontSize, letterSpacing }): LabelTextMeasurement {
    const graphemes = iterGraphemes(text);
    let widthEm = 0;
    const missing = new Set<string>();
    for (const grapheme of graphemes) {
      if (requiresEmojiFallback(grapheme)) {
        widthEm += 1;
        missing.add(grapheme);
        continue;
      }
      let graphemeWidthEm = 0;
      let graphemeMissing = false;
      for (const character of grapheme) {
        if (IGNORABLE.test(character)) continue;
        const codePoint = character.codePointAt(0)!;
        const advance = advances[String(codePoint)];
        if (advance === undefined) {
          graphemeWidthEm += isWide(codePoint) ? 1 : 0.6;
          graphemeMissing = true;
          missing.add(character);
        } else {
          graphemeWidthEm += advance;
        }
      }
      // Match Python font_metrics: an unsupported multi-codepoint cluster is
      // one fallback glyph, not one fallback advance per component code point.
      widthEm += graphemeMissing && [...grapheme].length > 1 ? 1 : graphemeWidthEm;
    }
    const missingList = [...missing].slice(0, 32);
    return {
      width: Math.round((widthEm * fontSize + Math.max(0, graphemes.length - 1) * letterSpacing) * 1e6) / 1e6,
      missingGlyphs: missingList,
      fallbackUsed: missingList.length > 0,
      fallbackReasons: missingList.length ? ['MISSING_GLYPHS'] : [],
    };
  },
};
