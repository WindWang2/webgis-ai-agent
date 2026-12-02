import { describe, expect, it } from 'vitest';
import { solveExportLabels, type CollisionLabel } from './label-solver';
import type { LabelFontProfile, MeasuredLabelOptions } from '@/lib/label-geometry';

const profile: LabelFontProfile = {
  identity: {
    fontId: 'test-face', family: 'Test Face', weight: 'normal', style: 'normal',
    sha256: 'a'.repeat(64), upem: 1000, ascent: 800, descent: -200,
    embedded: true, coverage: 'partial',
  },
  measure: (text, { fontSize }) => ({
    width: [...text].reduce((sum, character) => sum + (character === 'W' ? 30 : character === '😀' ? 10 : 2), 0)
      * fontSize / 10,
  }),
  missingGlyphs: (text) => text.includes('😀') ? ['😀'] : [],
};

const measured: MeasuredLabelOptions = { fontProfile: profile, maxWidth: 100, fontSize: 12 };

function label(text: string): CollisionLabel {
  return { id: 'label', text, kind: 'point', x: 10, y: 50, angle: 0, fontSize: 12, priority: 0 };
}

describe('measured export label collision', () => {
  it('keeps legacy placement when no measured profile is supplied', () => {
    const result = solveExportLabels([label('WWW')], [0, 0, 25, 100]);
    expect(result.placements[0].status).toBe('placed');
    expect(result.diagnostics).toBeUndefined();
    expect(result.stats.missing_glyph_labels).toBeUndefined();
  });

  it('uses real advances for viewport rejection', () => {
    const wide = solveExportLabels([label('WWW')], [0, 0, 25, 100], 400, undefined, measured);
    const narrow = solveExportLabels([label('iii')], [0, 0, 25, 100], 400, undefined, measured);
    expect(wide.placements[0].status).toBe('suppressed');
    expect(narrow.placements[0].status).toBe('placed');
    expect(wide.stats.missing_glyph_labels).toBe(0);
  });

  it('includes halo clearance in the collision box', () => {
    const haloLabel = { ...label('A'), halo: 20 };
    const result = solveExportLabels([haloLabel], [0, 0, 25, 100], 400, undefined, measured);
    expect(result.placements[0].status).toBe('suppressed');
  });

  it('emits typed missing glyph diagnostics', () => {
    const result = solveExportLabels([label('学校😀')], [0, 0, 100, 100], 400, undefined, measured);
    expect(result.diagnostics?.[0]).toMatchObject({
      code: 'missing_glyphs', labelId: 'label', glyphs: ['😀'], fallbackUsed: true,
    });
    expect(result.stats.missing_glyph_labels).toBe(1);
  });
});
