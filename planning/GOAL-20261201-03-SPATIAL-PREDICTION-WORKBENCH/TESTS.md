# Tests and verification evidence

## Passed on this branch

| Command | Result |
|---|---|
| `.venv/bin/python -m pytest tests/unit/gis_harness/method_experiment --no-cov -q` | 108 passed after R1/R2 fixes and validation/valid-domain additions |
| `.venv/bin/python -m pytest tests/unit/lib/test_regression_kriging_representative_chain.py --no-cov -q` | 1 passed: real registered RK tool, covariates, LOOCV, nonnegative residual variance |
| `.venv/bin/python -m pytest tests/unit/gis_harness/method_experiment/test_prediction_e2e.py --no-cov -q` | 6 passed: real durable job→GeoTIFF→MapSpec→PNG tile; IDW/OK/RBF/TIN/trend experiment→adoption→raster; same-grid IDW-RBF comparison |
| `.venv/bin/python -m pytest tests/unit/gis_harness/method_experiment/test_prediction_jobs.py --no-cov -q` | 8 passed: idempotent real durable job, retry budget, cross-owner, cancel, worker failure, commit ordering/rollback, late cancellation, shared stretch |
| `.venv/bin/python -m pytest tests/unit/gis_harness/method_experiment/test_prediction_routes.py --no-cov -q` | 7 passed: plan binding, adoption required, tampered-plan rejection, session scope, malformed grid/plan 422, Agent tool parity/origin guard |
| `.venv/bin/python -m pytest tests/unit/gis_harness/method_experiment/test_prediction_compare.py --no-cov -q` | 8 passed, including companion valid-domain and old-sentinel oracles |
| `.venv/bin/python -m pytest tests/unit/gis_harness/method_experiment/test_prediction_product.py --no-cov -q` | 16 passed |
| `.venv/bin/python -m pytest tests/benchmarks/test_prediction_surface_perf.py -m perf --no-cov -q -s` | 7 passed; real IDW/OK kernels |
| `.venv/bin/python -m pytest tests/unit/lib/test_idw_interpolation.py tests/unit/lib/test_interpolation_science_vnext.py tests/unit/lib/test_kriging_interpolation.py tests/unit/lib/test_interpolation_compare.py tests/unit/lib/test_tin_interpolation.py tests/unit/lib/test_trend_surface.py tests/unit/lib/test_regression_kriging.py tests/unit/gis_harness/test_kriging_vertical_slice.py tests/science_oracles/test_geostat_oracles.py tests/unit/raster_authoring tests/unit/test_raster_grid_alignment.py --no-cov -q` | 482 passed / 1 failed; failure reproduced on clean baseline |
| `pnpm exec vitest run components/method-experiment/prediction-panel.test.tsx components/method-experiment/experiment-panel.test.tsx --maxWorkers=1` | 12 passed, including legacy receipt without validation evidence |
| `pnpm exec eslint <changed prediction files> --max-warnings 0` | passed |
| `.venv/bin/ruff check <changed Python files>` | passed |
| `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py::test_snapshot_matches_and_no_breaking_changes` | snapshot refreshed (test intentionally skipped after write) |
| `pytest tests/test_api_docs_drift.py tests/quality/test_api_compatibility.py` | passed within combined gate |
| `bash scripts/build-vendor-pi.sh` | passed; pin `fb0fe8235` v1.7.0 |
| Upstream-master reconciliation: method-experiment + RK + API docs/compatibility + endpoint-scope suites | 135 passed; generated API docs/scope matrix/OpenAPI conflicts regenerated from merged code |

## Performance (this machine, synthetic data, single-threaded math)

| Method | Samples | Grid | P50 ms | P95 ms | Peak traced memory |
|---|---:|---:|---:|---:|---:|
| IDW | 100 | 128² | 186.473 | 258.076 | 4.389 MiB |
| IDW | 100 | 512² | 316.279 | 323.106 | 67.776 MiB |
| IDW | 100 | 1024² | 768.669 | 779.978 | 271.026 MiB |
| IDW | 1000 | 128² | 743.229 | 747.336 | 4.354 MiB |
| IDW | 1000 | 512² | 928.245 | 944.869 | 67.824 MiB |
| IDW | 1000 | 1024² | 1454.177 | 1467.849 | 271.074 MiB |
| Ordinary kriging | 100 | 128² | 317.376 (1 run) | n/a | not traced |

The 1024² benchmark explicitly sets `max_cells=1_100_000`; the product default remains 1,000,000.

## Baseline failures reproduced on clean `bdda4a03c`

1. Frontend `pnpm run typecheck`: 3 existing TS2339 errors in `e2e/journeys/j28-query-views.journey.ts` (`mapspec`, `_cartographic_mutation_revision`). Branch output is identical.
2. `tests/unit/raster_authoring/test_mixed_map_export_service.py::TestExportMixedMap::test_png_real_rasterization`: gradient channel delta 9 < 40, identical on clean baseline.
3. `tests/test_endpoint_scope_matrix.py::test_every_route_is_in_matrix`: same 10 pre-existing missing `files/*` and `print-layout/author-context` rows. Prediction rows were added using the repository derivation function; full generator remains blocked by those baseline rows.
4. Pi controlled-LLM journey: after fixing anonymous owner-token propagation, fresh DB isolation, controlled-provider override and the baseline `messages.attachments/context_receipt` migration drift in the opt-in driver, real Pi dispatch reaches `webgis_method_experiment_inspect`. Subsequent method/prediction tools are blocked by the existing dynamic surface returning `abstained/no_candidates`; direct tools are not searchable by `tool_search`. This is a Pi surface/host limitation outside this line's ownership, so the full live chain is not claimed as passed.

## Not yet claimed

- Full `scripts/ci-local.sh --fast` is blocked at the first step by the 25 baseline Ruff errors documented above.
- Full frontend Vitest coverage run was attempted with `--maxWorkers=1` but did not complete after >10 minutes (map/WebGL-heavy suite); it was stopped without a summary and is not claimed as passed. Targeted prediction/experiment panels pass 12/12.
- Final independent review result: SHIP, no P0/P1/P2/P3 on final HEAD.
