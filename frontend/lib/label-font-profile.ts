import metrics from '../../app/lib/cartography/fonts/metrics-v1.json';
import { iterGraphemes, type LabelFontProfile, type LabelTextMeasurement } from './label-geometry';

const advances = metrics.advances as Record<string, number>;
const IGNORABLE = /[\p{Mark}\p{Cf}\p{Cc}]/u;

function isWide(codePoint: number): boolean {
  return (codePoint >= 0x1100 && codePoint <= 0x115f)
    || (codePoint >= 0x2e80 && codePoint <= 0xa4cf)
    || (codePoint >= 0xac00 && codePoint <= 0xd7a3)
    || (codePoint >= 0xf900 && codePoint <= 0xfaff)
    || (codePoint >= 0xfe10 && codePoint <= 0xfe6f)
    || (codePoint >= 0xff00 && codePoint <= 0xff60)
    || (codePoint >= 0xffe0 && codePoint <= 0xffe6)
    || (codePoint >= 0x1f300 && codePoint <= 0x1faff)
    || (codePoint >= 0x20000 && codePoint <= 0x3ffff);
}

function missingGlyphs(text: string): string[] {
  const missing: string[] = [];
  const seen = new Set<number>();
  for (const character of text) {
    const codePoint = character.codePointAt(0)!;
    if (seen.has(codePoint) || /\s/u.test(character) || IGNORABLE.test(character)
      || advances[String(codePoint)] !== undefined) continue;
    seen.add(codePoint);
    missing.push(character);
    if (missing.length >= 32) break;
  }
  return missing;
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
