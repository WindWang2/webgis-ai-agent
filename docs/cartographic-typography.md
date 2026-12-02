# Cartographic typography and publication contract

This document describes the existing map-text authority and the measured
typography extensions built on top of it. It does not introduce a second
MapSpec, label solver, renderer, template library or acceptance engine.

## Authorities and data flow

```text
design spec / user or Agent authoring
  → MapSpec layout.components + layout.print_layout + layout.labels
  → print_layout_authoring service (UI REST and Pi tools share this service)
  → MapSpec mutation / expected_revision CAS / workbench locks / undo
  → mapspec_to_svg / PublicationIR / existing PDF and PNG renderers
  → export_acceptance artifact rows + existing acceptance/remediation
```

- `MapSpec` remains desired cartographic intent.
- `print_layout.v1` remains the paper-authoring model millimetres; font sizes,
  line height and letter spacing are points.
- `layout.labels` controls the existing deterministic export-label path.
- `label_typography.py` and `frontend/lib/label-geometry.ts` are the shared
  typography primitives. Legacy calls without a measured profile keep their
  previous estimate-based behavior and frozen goldens.
- `font_metrics.py` reads only the pinned bundled font. Callers cannot provide
  a path, URL or arbitrary font binary.

## Bundled font identity

- Asset: `app/lib/cartography/fonts/NotoSansSC-Regular-subset.ttf`
- Deployment copy: `frontend/public/fonts/NotoSansSC-Regular-subset.ttf`
- Size: 2,313,872 bytes
- SHA-256: `e663ffa46b7db86f2be8eb6a88f111c19307d6f4a72e71b64bf137fa4eb1fcc7`
- License: SIL OFL 1.1 (`OFL.txt`)
- UPEM: 1000; OS/2 weight class: 400; 7,777 glyphs; 7,547 cmap code points
- Coverage: ASCII, printable GB2312 and its 6,763 Han characters. CJK Extension
  A/B, compatibility ideographs and emoji are not covered.
- The binary name table still says `Noto Sans SC Thin`; runtime aliases are
  `Noto Sans SC Embedded` / `NotoSansSC`. This is a recorded identity anomaly,
  not a claim that the binary metadata was repaired.

Missing glyphs are disclosed, including emoji keycap sequences whose base
ASCII character exists but whose combining keycap requires fallback. Python
uses the bundled cmap and a bounded East-Asian-width estimate when a glyph is
absent; print layout can use a controlled system fallback and reports it.
Frontend PDF export parses the actual font cmap and refuses the vector-text
path when required glyphs are missing, rasterizing the title instead and
emitting `pdf_text_rasterized_cjk` with the missing characters.

## Measured layout

The opt-in measured APIs support:

- grapheme-safe iteration for combining marks, ZWJ sequences, variation
  selectors, regional indicators and emoji modifiers;
- CJK character wrapping and Latin word wrapping;
- number-plus-unit coherence and CJK punctuation edge rules;
- maximum lines, ellipsis, omitted-text disclosure and deterministic shrinking
  with a minimum-size floor;
- real advance widths, ascent/descent, line height, letter spacing, halo,
  alignment, baseline and rotated AABB metadata;
- bounded caches and hard text/font input budgets;
- linear-time token packing at the 16k code-point boundary and a 4,096-step
  deterministic shrink cap;
- typed `invalid_metrics` suppression for non-finite or otherwise unrenderable
  measured geometry.

`metrics-v1.json` is the reproducible advance manifest shared by the Python
font authority and the browser SVG label profile. It is generated and checked
with `scripts/generate_cartographic_font_metrics.py`; both sides use the same
pinned font hash and advances.

The current measurement is horizontal advance only. It does not implement
full OpenType shaping, kerning, locale-specific line breaking or a complete
UAX #29 grapheme segmentation algorithm.

## Publication formats

| Format | Text contract | Verification |
|---|---|---|
| Fixed preview / SVG | Real `<text>` with controlled family stack; standalone SVG does not embed font bytes | XML parse, text content, `data-g34-*` frames and font attributes |
| PDF | Existing renderer embeds/subsets the bundled font when registration and glyph coverage pass; otherwise title is rasterized and disclosed | `pypdf` page size/text extraction, artifact verification rows |
| PNG | Rasterized through the existing host renderer; text is not searchable | PNG signature, exact pixel dimensions, strict non-blank sampling through 32MP, DPI when present |
| Live MapLibre | Interactive glyph/collision behavior; not pixel-identical to fixed export | Existing live observation and semantic/geometric tolerance contracts |

Live MapLibre still defaults to the MapLibre demo glyph URL, overridable by
`NEXT_PUBLIC_MAP_GLYPHS_URL`. A bundled offline live-glyph server is not part
of the current implementation; offline determinism is currently guaranteed for
the supported fixed paper/SVG/PDF font path, not for arbitrary live glyph URLs.

## User and Agent workflow

Use the existing print-layout workbench or the existing Pi tools:

1. `webgis_print_layout_capabilities` — supported fonts, weights, papers and ops.
2. `webgis_print_layout_inspect` — plan, locks, revision, measured font/text
   diagnostics and legend completeness.
3. `webgis_print_layout_propose` — dry-run with zero writes.
4. `webgis_print_layout_apply` — one CAS commit with `expected_revision`.
5. `webgis_print_layout_preview` / `webgis_print_layout_export` — real fixed
   preview or SVG/PDF/PNG bytes.

`webgis_layout_set` also accepts additive `layout.labels` configuration
(`collision`, `maxLabels`, `obstaclePolicy`, `forbiddenZones`). User and Agent
writes use the same service, locks, CAS and undo stack. Locked components are
rejected, including page-level overrides; unlock explicitly before changing a
locked title or legend.

The existing print-template save/apply operations carry component typography,
legend defaults and paper profile atomically. The publication journey exercises
three saved templates (academic/report/presentation sizing) through real preview
and SVG/PDF/PNG export; this uses the existing template mechanism and does not
add a template library.

## Diagnostics and acceptance

`export_acceptance` now records SVG text/font evidence, PDF text presence and
PNG content/DPI evidence. G34 exports attach bounded typography rows with
component or layer identity, frame, measure source and suggested action:
missing glyphs, truncated text, incomplete legends and label glyph failures.
Warning rows disclose format limitations; error rows block the existing
acceptance path. `invalid_metrics` is an authoritative error diagnostic and
blocks paper preview/export rather than silently delivering suppressed labels.
User locks are never silently downgraded or overridden.

## Compatibility and rollback

- Old MapSpecs without `layout.print_layout` or `layout.labels` keep the legacy
  export path.
- Old calls without a measured font profile keep estimate-based label output.
- New fields are additive and validated at existing mutation/service boundaries.
- Do not delete the bundled font or its license when rolling back code; historical
  maps and templates may still reference them.
- Roll back the feature commits, not user-authored MapSpecs, locks or checkpoints.
