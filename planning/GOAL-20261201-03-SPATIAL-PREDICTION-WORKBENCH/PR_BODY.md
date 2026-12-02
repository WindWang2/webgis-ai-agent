# feat(gis-prediction): evidence-driven interpolation surface and uncertainty workbench

## User journey

1. Select a point layer and numeric field in the existing method-experiment workbench.
2. Compare bounded interpolation candidates on the shared spatial-block CV protocol; inspect RMSE/MAE/bias, fold evidence and missing-prediction counts.
3. Explicitly adopt a completed trial. Adoption remains a decision receipt and does not mutate the map.
4. Compile an immutable prediction plan binding source content SHA, actual trial parameters, protocol digest, method/tool versions, target CRS/grid and budget.
5. Submit the plan to the existing durable-job runtime; cancel or retry through the existing task center.
6. Receive atomically materialized, read-back-verified GeoTIFF prediction, uint8 valid-domain mask, ordinary-kriging variance when supported, and genuine out-of-fold residual refs. Validation metrics/basis/diagnostics and the independent-holdout limitation are carried into the product receipt.
7. Publish prediction, valid-domain and optional variance through the existing raster-authoring/MapSpec seam, sync the live map, and compare two same-grid predictions with an actual A-minus-B raster.
8. A real registered regression-kriging representative chain verifies covariates, full-pipeline LOOCV and nonnegative residual variance (target covariate rasters remain future work).

Agent tools `webgis_method_experiment_prediction_{plan,execute,status,cancel,compare}` and the ordinary-user panel call the same domain service. Agent calls require the server-owned dispatch origin and return bounded summaries/refs only.

## Baseline / final / Pi

- Baseline: `origin/master@bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`
- Final: reviewed code at `fc35d16eb`; branch HEAD includes review evidence and an upstream-master reconciliation (`5f04a7447`).
- Pi: `vendor/pi@fb0fe823539f6d04850f6e34748c01f01f212e1f` (`v1.7.0`), unchanged; protocol floor remains v1.5.1.
- Branch: `zcode/goal-spatial-prediction-workbench-20261201-20261202A`
- Worktree: `/home/kevin/projects/webgis/webgis-spatial-prediction-workbench-20261202A`

## Reuse / dedup / ownership

- Reuses ADR-0300 method cards, common CV splitter/orchestrator, experiment runner, adoption receipts, ToolRegistry/ToolDispatchService, durable jobs, artifact ledger, raster authoring/tile service and MapSpec lifecycle.
- Adds TIN/trend method-experiment candidates and adapters; does not add a second registry, CV engine, scheduler, model library or renderer.
- Does not depend on unmerged feature branches. Open PR overlaps are generated `docs/api-docs.md`/OpenAPI only (#2316/#2317); #2314 attribute-table files are untouched.
- ADR-0316: 0314 was used by merged generated-assets/readiness work and 0315 by semantic readiness, so this prediction ADR was renumbered again during the upstream-master reconciliation.

## Design / compatibility

- Additive modules, tools, routes and UI; old experiment state and MapSpec remain valid.
- Prediction refs explicitly link valid-domain/variance companions; comparison ANDs companion masks with finite predictions.
- No migration. Rollback removes the new routes/tools/task include; existing artifacts remain governed by existing lifecycle.
- Non-probabilistic methods never emit fabricated variance. OOF residuals are explicitly not independent holdout evidence.

## Verification

Passed:

- `pytest tests/unit/gis_harness/method_experiment --no-cov -q` → **108 passed**.
- Real registered regression-kriging representative chain → **1 passed**.
- Real five-method experiment→adoption→GeoTIFF matrix and durable-job→MapSpec→PNG tile journey: **6 passed**.
- Prediction jobs/routes/compare/core targeted suites: all passed after R1/R2 fixes.
- Upstream-master reconciliation: prediction + RK + API docs/compatibility + endpoint-scope gates → **135 passed**; only generated-file conflicts, regenerated from merged code.
- Scientific/raster regression lane: **482 passed / 1 failed**; the mixed-map export gradient failure reproduces identically on clean baseline.
- `pytest tests/test_api_docs_drift.py tests/quality/test_api_compatibility.py --no-cov -q` → **18 passed**.
- `pytest tests/benchmarks/test_prediction_surface_perf.py -m perf --no-cov -q -s` → **7 passed**.
- Frontend prediction + experiment panels → **12 passed**, including legacy receipt compatibility; changed-file ESLint and Python Ruff pass.
- `bash scripts/build-vendor-pi.sh` → passed.

Performance (single-threaded math, synthetic data): IDW 100/1000 samples at 128²/512²/1024²; final P50 186–1454 ms, peak traced memory ≤271.1 MiB. OK 100@128²: 317 ms. Default grid cap remains 1,000,000 cells; 1024² benchmark explicitly uses 1,100,000.

Baseline failures reproduced on clean `bdda4a03c` (not introduced):

- Repository Ruff: 25 existing errors; branch has the same 25.
- Frontend typecheck: 3 existing TS2339 errors in `e2e/journeys/j28-query-views.journey.ts`.
- Endpoint scope matrix: 10 existing missing `files/*` and `print-layout/author-context` rows; prediction rows were generated with the repository derivation function.
- Perf/contract tier: existing partition/Pi-epoch perf wiring and workflow-text failures; the new prediction perf file is explicitly nightly-only.
- Pi controlled-LLM journey: the opt-in driver now uses owner-token propagation, a fresh isolated DB, controlled-provider override and a local shim for the baseline `messages.attachments/context_receipt` migration drift. Real Pi dispatch reaches `webgis_method_experiment_inspect`; later tools are blocked by the existing dynamic surface returning `abstained/no_candidates`. This host/surface limitation is outside this line's ownership, so the full live prediction chain is not claimed as passed.

## Independent review

- R1: 4 P1 + 5 P2/P3, all fixed with regression tests.
- R2: all P1 verified fixed; remaining malformed-plan 422 and map-sync retry-budget findings fixed.
- R3: **SHIP** on frozen `a2804bf04`; no P0/P1/P2 remained. The only P3 (EOF blank line) was removed and `git diff --check` is clean.
- R4: one P2 legacy-receipt compatibility issue found and fixed in `fc35d16eb`; regression test added and frontend panels pass 12/12. Role C final verdict: **SHIP**, no P0/P1/P2/P3 findings remain.

## Risks / limitations

- Prediction product currently supports IDW, ordinary kriging, RBF, TIN and trend. Regression kriging has a real registered-tool representative chain, but its target-covariate same-grid product contract is not connected.
- Complex spatiotemporal/cokriging methods are not automatically claimed.
- Pi live controlled-LLM chain remains blocked by the existing dynamic tool surface returning `abstained/no_candidates` after the initial inspect tool; real backend/API/job/MapSpec/tile and component browser paths are verified. This host/surface limitation is outside this line's ownership, so the PR remains draft pending the objective-level live chain.
- Large-grid chunked prediction is not added; over-budget requests fail typed and must reduce resolution/extent.

CI: not_waited
