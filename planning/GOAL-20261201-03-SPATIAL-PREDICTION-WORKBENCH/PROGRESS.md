# Progress

## Round 1 — baseline and isolation

- Verified remote `origin=https://github.com/WindWang2/webgis-ai-agent.git`.
- Fetched `origin/master`; baseline `bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`.
- Created isolated branch/worktree from baseline; initialized pinned Pi v1.7.0 submodule.
- Audited open/merged PR evidence and #2314 overlap.
- Started isolated Python 3.13 and frontend dependency setup.
- Launched read-only Role A domain audit and Role B UI/test audit.

Status: in progress.

## Round 2 — domain and product core

- Confirmed adoption was decision-only and existing tools emitted H3 vectors, not prediction rasters.
- Implemented immutable prediction plans binding source SHA, actual trial params, protocol digest, grid and versions.
- Implemented real IDW/OK/RBF/TIN/trend GeoTIFF products, valid-domain mask, OK variance, OOF residual refs and summaries.
- Added TIN/trend method cards and block-CV adapters; fixed missing-prediction accounting and trend approximation metadata.
- Implemented durable job submission/cancellation/idempotency, atomic publication, MapSpec commit rollback and shared color stretch.
- Added same-grid A-B comparison with real difference GeoTIFF.
- Added prediction REST/Agent tools and ordinary-user panel with job polling, map sync, comparison and zh/en copy.

## Round 3 — proof and hardening

- Five-method experiment→adoption→raster matrix and real durable-job→MapSpec→PNG tile journey pass.
- Scientific/raster regression: 482 passed, 1 baseline-identical failure.
- Performance: IDW 100/1000 samples at 128²/512²/1024² and OK 100@128² recorded.
- API docs/OpenAPI refreshed; prediction scope rows generated with repository derivation.
- Independent Role C review started.

## Round 4 — R1 fix → R2

- Fixed Agent origin binding, TIN OOF parameter mapping, companion valid-domain comparison, late-cancel rollback, retry budget, malformed-body typing, NaN difference NoData, map-sync retry and path redaction.
- Added regression oracles for each finding; full method-experiment suite now 107 passed.
- API docs/OpenAPI refreshed; new code adds no unannotated-function debt; perf file registered nightly-only.
- Role C R2 re-review in progress.

## Round 5 — completion-audit deepening

- Added validation metrics/basis/diagnostics and explicit independent-holdout unavailability to prediction plans and product receipts.
- Published the valid-domain raster as a real MapSpec layer alongside prediction and optional variance.
- Added a real registered regression-kriging representative chain with covariates, LOOCV and residual-variance assertions.
- Improved the opt-in Pi driver isolation and provider/token setup; diagnosed the remaining blocker as the existing Pi dynamic-surface abstention rather than a prediction-domain failure.
