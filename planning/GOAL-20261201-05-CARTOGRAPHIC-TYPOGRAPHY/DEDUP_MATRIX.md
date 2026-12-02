# DEDUP / PR overlap matrix

Live snapshot: 2026-12-02 local; baseline `bdda4a03c`.

| Source | Delivered / owned | This line decision |
|---|---|---|
| #2302 | Executable cartographic acceptance, diagnostics, bounded remediation | Reuse acceptance and repair authority; add only measured typography diagnostics |
| #2315 | Paper selection/drag/zoom/snap/locks/CAS/draft preview/Atlas override/export | Reuse direct-authoring and CAS; do not alter gestures |
| #2311 | Generated-file lifecycle/download | No file-delivery changes |
| #2314 (open draft) | Attribute table/field operations/spatial linkage | All attribute-table files are forbidden; consume only existing public MapSpec field metadata if needed |
| #2295 | Evidence-bound live/export acceptance | Reuse evidence ladder; no second gate |
| #2294 | Interactive read-only publication and accessible reader workbench | Reuse publication output; no publication app rewrite |
| #2274 | Multiscale cartographic generalization | Reuse scale/geometry authority; no algorithm changes |
| #2278 | Reusable design specifications/map series | Reuse component/template design contracts; deepen typography profiles only |
| ADR-0154 / #1265 line | LabelPlan field choice, density bands, runtime label sublayers | Deepen measured layout, not a new LabelPlan |
| ADR-0164 | Shared typography primitives, multilingual wrapping, polygon point; experimental grid not production | Verify real runtime use; do not claim prototype grid as production |
| ADR-0283 | Publication constraints, wrap-not-clip, label/obstacle diagnostics | Reuse PublicationIR/layout constraints |
| ADR-0289 | Feature-level authoring, locks, typed suppression, geometry obstacles | Reuse identity/lock/obstacle semantics |

Detailed PR diffs, review threads and test failures are appended after the read-only PR audit returns. Any newly merged overlap triggers re-baseline before shared-file edits.

## Live PR/review audit result

GitHub reviews/comments/reviewThreads were empty for #2302, #2315, #2295, #2294, #2274, #2278 and sampled foundational PRs; review evidence therefore comes from committed planning/review files, cross-checked against current source.

| PR | Relevant delivered capability | Remaining boundary |
|---|---|---|
| #2096 | G34 controlled fonts, real fontTools `cmap`/`hmtx`, fallback, wrapping, legends, templates, Atlas, SVG/PDF/PNG | Legend continuation geometry, frame bounds and some validation limits remain disclosed |
| #2077 | Feature label authoring, pin/hide/text/offset/callout, geometry obstacles, user-wins | Live vs offline placement is intentionally not pixel-identical |
| #1975 | Publication constraints, wrap-not-clip, label-field guard, export obstacles, PDF disclosure | Structural goldens are not visual approval |
| #1267 | Bundled Noto subset, jsPDF CJK text layer, high-DPI export | Legacy map-label measurement remains approximate |
| #1265 | LabelPlan field choice, density/zoom bands, runtime label sublayers | No font-aware label metrics |
| #1875 | Export-label priority, line repeat, CJK wrapping twins | Same approximate em model |
| #2015 | Constraint layout/export, legend units, locks, parity | No shared typography profile |
| #2091 | Mixed publication and real PDF Chinese extraction | Host/font identity still needs explicit receipts |
| #2315 | Direct print-layout interaction, locks/CAS, page overrides, export reuse | Does not add typography measurement |
| #2302/#2295 | Acceptance/remediation and artifact evidence | New measured findings must register here, not in a parallel gate |

### Verified current gaps selected for this line

1. **Design-spec → print-layout typography bridge is broken**: `design_specs/preview.py:75` calls `font_resource_status(font_id)` although the function takes no argument and returns a list; `design_specs/apply.py` emits invalid `set_typography` keys and no `component_ids`; `layout_ops` is never executed. Existing tests omit `layout.print_layout`.
2. **Map labels still use estimated widths**: `label_typography.py` and `frontend/lib/label-geometry.ts` use CJK 1em/other 0.6em and code-point wrapping; production collision/export paths consume these estimates.
3. **Frontend PDF registration truthfulness**: `exporter.ts` sets `pdfFontEmbedded` from downloaded bytes before actual jsPDF registration; integrated failure can falsely claim embedding.
4. **Glyph coverage is not gated in frontend/legacy export**: bundled font lacks emoji and CJK Extension B; only G34 has `check_glyphs`.
5. **G34 legend entry labels are not measured/wrapped**; long labels can overlap or escape while completeness remains true.
6. **Default embedded title requests unavailable bold**; fallback is disclosed but default UX is needlessly degraded.
7. **Standalone SVG/PNG lack actual resolved-font identity receipts**.
8. **Acceptance blind spots**: blank PDF can pass, PNG checks signature/dimensions only, SVG checks structure/safety but not text/font semantics.

### Font asset facts independently rechecked

- Both Noto subset copies: 2,313,872 bytes, SHA-256 `e663ffa46b7db86f2be8eb6a88f111c19307d6f4a72e71b64bf137fa4eb1fcc7`.
- OFL SHA-256 `1c05c68c34f9708415aada51f17e1b0092d2cea709bf4a94cd38114f9e73d7d9`.
- Internal family/PostScript names say `Noto Sans SC Thin` while OS/2 weight class is 400 and documentation says Regular; record as identity anomaly, do not silently relabel the binary.
- Printable GB2312 coverage is complete; CJK Extension A/B, compatibility ideographs and emoji are absent.

### #2314 forbidden files (snapshot)

All `frontend/components/table/*`, `frontend/lib/attribute-table/*`, table panel/data plumbing, `j53-attribute-workbench.journey.ts`, attribute stubs, table messages and `j28-query-views.journey.ts` are outside this line. No edits are permitted there.

## Final pre-PR audit (2026-12-02)

`git fetch origin --prune` left `origin/master` at `bdda4a03c`. Open PRs were
#2314, #2316, #2317, #2318, #2319 and #2320; no existing PR owns this line's branch or
title.

| PR | Overlap with this line | Disposition |
|---|---|---|
| #2314 | Forbidden attribute files; `j28-query-views.journey.ts` is also the source of the 3 baseline typecheck errors | No edits; errors disclosed, not repaired |
| #2316 | `render_diagnostics.py`, generated component catalog, `export-chrome.ts`, `exporter.ts`, parity test | Additive-only on both sides: comparison codes vs typography `invalid_metrics`/glyph codes; exporter hunks are in different functions. Mechanical union required if merged first |
| #2317 | Generated-asset delivery and OpenAPI snapshots | Additive-only snapshot overlap: this line adds `SetLayoutIntent.labels`; #2317 adds generated-file paths. Mechanical union required if merged first; no file-delivery changes |
| #2318 | Spatial prediction workbench draft | No owned-file overlap |
| #2319 | Pi composition runtime and chat surfaces | No production-file overlap; this line only reuses the pinned vendor in an integration test |
| #2320 | Semantic readiness/measurement authority and OpenAPI snapshot | Additive-only snapshot overlap with this line's `SetLayoutIntent.labels`; no typography/readiness production-file overlap |

No other PR was modified, closed, rebased or merged.
