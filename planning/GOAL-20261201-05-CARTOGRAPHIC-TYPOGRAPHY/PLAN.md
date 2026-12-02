# PLAN — measured multilingual typography and publication harness

## Goal / Oracle

Deliver usable, verified map typography across labels, chrome, templates and SVG/PDF/PNG publication, using the existing cartography authorities. Completion requires WP01–WP12 evidence, real artifacts and independent parsing, critical gates green, independent review of frozen HEAD, and an actual PR (or explicitly blocked draft/local branch).

## Phases

### P0 — Baseline and dedup (complete)

1. Verify live refs/worktrees/PRs/reviews and repository constraints.
2. Trace the real text chain and inventory fonts, metrics, output formats and tests.
3. Record existing/partial/missing capability per WP; select the smallest real gaps.
4. Capture clean-base failures before changing behavior.

Exit: baseline SHA/pin, dedup evidence, source:symbol inventory, red reproductions and WP matrix.

### P1 — Typography core (WP02–WP04) (complete)

1. Establish traceable bundled-font identity, coverage and bounded metrics.
2. Deepen Unicode-safe wrapping/measurement in existing Python/TS primitives.
3. Feed measured boxes into existing label planning/collision/export twins.
4. Add independent font/geometry oracles and compatibility tests.

Exit: measured font coverage, typed missing-glyph behavior, deterministic Unicode-safe layout and real label placement tests.

### P2 — Profiles, publication and shared interaction (WP05–WP08) (complete)

1. Add composable typography profiles through existing component/template contracts.
2. Reuse resolved layout/placement in existing SVG/PDF/PNG paths; disclose renderer differences.
3. Wire shared user/Agent inspect/preview/apply/undo through existing CAS/authoring seams.
4. Register measured text diagnostics in existing acceptance/remediation.

Exit: real three-format artifacts, screen/fixed-preview reconciliation, shared CAS journey and actionable diagnostics.

### P3 — Real journeys, perf and adversarial regression (WP09–WP10) (complete)

1. Seven required journeys with synthetic/local data and controlled provider where applicable.
2. 100/1k/10k bounded workload measurements and cache behavior.
3. Missing font/space, injection, extreme DPI/frame, stale revision and ownership tests.

Exit: independently parsed artifacts, performance report with hard bounds, deterministic adversarial regressions.

### P4 — Compatibility, final review and PR (WP11–WP12) (in progress)

1. Regenerate catalogs/contracts; document font licenses and cross-format limits.
2. Run fast gate plus necessary full/cartography/real lanes; reproduce any baseline failures unchanged.
3. Independent R1 → fix → R2 → frozen-HEAD review.
4. Re-dedup/sync safely, push own branch, create/update PR with honest evidence.

Exit: frozen reviewed HEAD, actual PR URL, final WP matrix and rollback/integration notes.

## Current next step

Run the final full cartography lane, freeze the consolidated R2 commit, obtain
the independent frozen-HEAD verdict, update the acceptance matrix and create the
PR without merging or waiting for CI.
