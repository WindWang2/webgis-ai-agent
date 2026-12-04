# Baseline — GOAL-20261201-03

- Repository: `WindWang2/webgis-ai-agent`
- Baseline: `origin/master@bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`
- Branch: `zcode/goal-spatial-prediction-workbench-20261201-20261202A`
- Worktree: `/home/kevin/projects/webgis/webgis-spatial-prediction-workbench-20261202A`
- Pi: `vendor/pi@fb0fe823539f6d04850f6e34748c01f01f212e1f` (`v1.7.0`, lightweight tag); protocol floor remains `PI_MIN_VENDOR_TAG=v1.5.1`; vendor unchanged by this line.
- Baseline worktree was clean before creation. No other worktree or branch was modified.
- Open PRs at final dedup: #2314 (attribute workbench, zero owned-file overlap), #2316 (contextual map comparison; only generated `docs/api-docs.md` overlaps, no prediction-domain overlap), #2317 (generated assets delivery; only generated `docs/api-docs.md` and OpenAPI snapshot overlap, no prediction-domain overlap). ADR number moved to 0315 because #2316/#2317 both drafted 0314.
- Related merged evidence read: #2272 (method experiment engine), #2277 (model/workflow authoring), #2259 (raster atomic output), #2119 (raster sampling product), #2296 (exact partition), #2298 (Pi v1.7.0), #2302 (cartography acceptance), #2304 (raster cube), #2312 (parameterized batch).

## Existing authoritative capabilities (runtime source of truth)

- `app/lib/geo_analysis/interpolation_compare.py`: IDW/TIN/trend/RBF/ordinary-kriging comparison and bounded cost.
- `app/services/gis_harness/method_experiment/`: method cards, common evaluation protocol, deterministic plan, real ToolDispatchService runner, comparability/adoption receipts, ≤24 trials.
- `app/tools/science_eval_primitives.py`: `interpolation_block_cv` and other real evaluation primitives.
- `app/lib/geo_analysis/cv.py`: existing spatial CV vocabulary/splitter; this line must reuse it.
- `app/lib/geo_analysis/`: kriging, regression kriging, RBF, TIN and related scientific implementations.
- Existing GIS ToolRegistry/ToolDispatchService, session refs/authorization, durable jobs, artifact ledger, model/workflow packages, raster store/tile service, MapSpec lifecycle/cartography acceptance are the only execution/product seams.

## Initial gap hypotheses (to be confirmed against runtime/tests)

1. Method adoption currently records a decision, not a complete executable prediction plan bound to source revision, actual fitted parameters, target grid and output artifact.
2. Existing interpolation CV paths do not yet form a complete user-facing prediction raster + diagnostic + map product journey.
3. Non-probabilistic methods need explicit unavailable uncertainty semantics; probabilistic methods need validated variance/calibration semantics.
4. Ordinary-user UI must deepen the existing method-experiment entry rather than create a parallel experiment engine.

## Acceptance anchors

- At least IDW, ordinary kriging, RBF or TIN, trend surface and a usable regression-kriging path are audited by actual execution.
- Same source revision, fold protocol, grid and valid domain are bound into adopted prediction plans.
- Real georeferenced raster bytes, residual/valid-domain artifacts and MapSpec layer visibility are verified with independent readers/oracles.
- User and Agent use the same domain service and authorization path.
- Scientific, permission, cancellation, budget, browser, performance and independent-review evidence is recorded under this directory.
