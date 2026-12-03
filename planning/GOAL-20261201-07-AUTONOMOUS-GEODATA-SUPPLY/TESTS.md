# TESTS

## Baseline

| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/unit/task_data_supply --no-cov -q` | 107 passed, 2 warnings | 0 |

## WP02 / WP03 / WP05 results

| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/unit/task_data_supply --no-cov -q` | 135 passed, 2 warnings | 0 |
| `python -m pytest tests/unit/task_data_supply/test_supply_routes.py tests/unit/task_data_supply/test_supply_tools.py tests/unit/task_data_supply/test_candidate_evidence.py tests/unit/task_data_supply/test_plan_diff.py --no-cov -q` | 28 passed, 2 warnings | 0 |
| `python -m ruff check app/services/task_data_supply app/api/routes/task_data_supply.py app/tools/task_data_supply_tools.py tests/unit/task_data_supply` | All checks passed | 0 |
| `node node_modules/vitest/vitest.mjs run components/sidebar/data-sources/task-supply-panel.test.tsx --coverage.enabled=false` | 1 file, 10 tests passed | 0 |
| Frontend ESLint on changed panel/API/test files | passed | 0 |
| `node node_modules/typescript/bin/tsc --noEmit` | failed only on pre-existing `e2e/journeys/j28-query-views.journey.ts` MapSpec fields | 2 |
| `git diff --check` | passed | 0 |

## WP04 results

| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/data/test_supply_fetch_contracts.py tests/data/test_ads_fixture_infra.py tests/unit/test_data_fabric_materialization_integrity.py tests/unit/test_data_fabric_services.py tests/unit/task_data_supply --no-cov -q` | 165 passed, 2 warnings | 0 |
| Ruff on changed data-fabric/task-supply files and tests | All checks passed | 0 |
| Frontend ESLint on changed API/panel/test files | passed | 0 |
| `git diff --check` | passed | 0 |

Evidence includes WFS and STAC controlled HTTP → real adapter → real materialization → SessionStore ref readback chains with independent count/SHA-256 oracles, and a tampered-readback fail-closed case.

## WP06 results

| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/unit/task_data_supply tests/data/test_supply_fetch_contracts.py tests/unit/test_data_fabric_materialization_integrity.py --no-cov -q` | 168 passed, 2 warnings | 0 |
| `python -m pytest tests/unit/task_data_supply/test_durable_recovery.py tests/unit/task_data_supply/test_durable_jobs.py tests/unit/task_data_supply/test_durable_restart.py --no-cov -q` | 19 passed, 2 warnings | 0 |
| Ruff on changed data-fabric/task-supply files and tests | All checks passed | 0 |
| `node node_modules/vitest/vitest.mjs run components/sidebar/data-sources/task-supply-panel.test.tsx --coverage.enabled=false` | 1 file, 11 tests passed | 0 |
| Frontend ESLint on changed API/panel/test files | passed | 0 |
| `node node_modules/typescript/bin/tsc --noEmit` | failed only on pre-existing `e2e/journeys/j28-query-views.journey.ts` MapSpec fields | 2 |
| `git diff --check` | passed | 0 |

WP06 evidence includes durable job binding/reconcile, authorization revalidation, heartbeat refresh during a long step, stale sweep → attempt 2, all four crash windows, checksum/count mismatch rejection, cancelled-plan no-resurrection, two real worker processes with one materialization, and hard-crash/restart recovery without a duplicate fetch. The Redis protocol server is `fakeredis.TcpFakeServer`; literal real-Redis evidence remains unavailable because `redis-server` is not installed.

## WP06 implemented coverage

1. Two `TaskSupplyStore` instances sharing one SessionStore save/read the same versioned plan document.
2. Plan round-trip preserves requirement fingerprint, choices, step fingerprints, outcomes, receipts, fetch evidence, budget state, and durable-job mapping.
3. Distributed session locking plus durable reload produces one materialization commit across callers/processes.
4. Durable cancellation is terminal; late worker/replay saves and recovery cannot resurrect it.
5. Unknown plan schema versions fail typed and do not execute.
6. Crash recovery adopts only refs whose dedup key, feature count, and SHA-256 all verify.
7. Worker heartbeat/lease failures and stale retry are explicitly tested.

## WP07 results

| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/unit/task_data_supply/test_pagination_materialization.py --no-cov -q` | 14 passed, 2 warnings | 0 |
| `python -m pytest tests/data/test_supply_fetch_contracts.py --no-cov -q` | 6 passed, 2 warnings | 0 |
| `python -m pytest tests/unit/task_data_supply tests/data/test_supply_fetch_contracts.py tests/unit/test_data_fabric_materialization_integrity.py tests/unit/test_data_fabric_services.py tests/unit/test_data_fabric_review_1714_1715.py --no-cov -q` | 214 passed, 2 warnings | 0 |
| Ruff on changed data-fabric/task-supply files and tests | All checks passed | 0 |
| `node node_modules/vitest/vitest.mjs run components/sidebar/data-sources/task-supply-panel.test.tsx --coverage.enabled=false` | 1 file, 11 tests passed | 0 |
| Frontend ESLint on changed API/panel/test files | passed | 0 |
| `node node_modules/typescript/bin/tsc --noEmit` | failed only on pre-existing `e2e/journeys/j28-query-views.journey.ts` MapSpec fields | 2 |
| `git diff --check` | passed | 0 |

WP07 evidence includes multi-page cursor/offset completeness, WFS 1.1+/2.0 `STARTINDEX`, WFS 1.0 expanded-request row-budget preflight, STAC `links.next`, the full `DataFabricManager.materialize_catalog_item(...)` audit/ref chain, row/byte/vertex/page/deadline partial stops, strong-version drift fail-closed, weak-version disclosure, checkpoint crash resume, orphan-page adoption without refetch, cooperative/direct asyncio cancellation cleanup, and task-supply evidence projection. Adapter chains use controlled `FakeSourceServer` responses, not live external providers.

## WP08 results

| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/unit/task_data_supply/test_analysis_return.py tests/unit/task_data_supply/test_supply_routes.py tests/unit/task_data_supply/test_supply_tools.py --no-cov -q` | 29 passed, 2 warnings | 0 |
| `python -m pytest tests/unit/task_data_supply tests/data/test_supply_fetch_contracts.py tests/unit/test_data_fabric_materialization_integrity.py tests/unit/test_data_fabric_services.py tests/unit/test_data_fabric_review_1714_1715.py --no-cov -q` | 224 passed, 2 warnings | 0 |
| Ruff on changed task-supply/workflow/route/tool files and tests | All checks passed | 0 |
| `node node_modules/vitest/vitest.mjs run components/sidebar/data-sources/task-supply-panel.test.tsx --coverage.enabled=false` | 1 file, 11 tests passed | 0 |
| Frontend ESLint on changed API/panel/test files | passed | 0 |
| `node node_modules/typescript/bin/tsc --noEmit` | failed only on pre-existing `e2e/journeys/j28-query-views.journey.ts` MapSpec fields | 2 |
| `git diff --check` | passed | 0 |

WP08 evidence includes verified parent receipts, separate supply/analysis/partial readiness, typed missing/dead/unverified/failed/partial/accepted/unqualified gaps, ready-only workflow role binding through the existing node CAS path, bounded one-generation/four-role repair, parent lineage, live-ref reuse checks, REST/Agent/API wiring, and partial-result preservation.

## WP09 results

| Command | Result | Exit |
|---|---|---|
| `node node_modules/vitest/vitest.mjs run components/sidebar/data-sources/task-supply-panel.test.tsx --coverage.enabled=false` | 1 file, 13 tests passed | 0 |
| `node node_modules/playwright/cli.js test e2e/journeys/j30-task-supply.journey.ts --reporter=list` | 1 Chromium mock-mode journey passed | 0 |
| Frontend ESLint on changed API/panel/test/journey files | passed | 0 |
| `node node_modules/typescript/bin/tsc --noEmit` | failed only on pre-existing `e2e/journeys/j28-query-views.journey.ts` MapSpec fields | 2 |
| `git diff --check` | passed | 0 |

WP09 browser evidence uses the real Next.js shell and real panel interactions with deterministic Playwright API routes; it is not live-backend evidence. The accidental `frontend/pnpm-lock.yaml` change from `pnpm exec` was restored.

## WP10 results

| Command | Result | Exit |
|---|---|---|
| `PI_VENDOR_DIR=<temporary built copy> PI_JOURNEY_E2E=1 python -m pytest tests/integration/test_pi_task_supply_journey.py --no-cov -q` | 1 passed, 2 warnings | 0 |
| `PI_VENDOR_DIR=<temporary built copy> python scripts/pi_doctor.py --json` | native runtime; RPC PASS; WARN only for absent manifest/inherited git pin metadata | 0 |
| Ruff on `tests/integration/test_pi_task_supply_journey.py` | All checks passed | 0 |

WP10 evidence uses the real vendored Pi v1.7.0 RPC host and real Python dispatcher/service chain with a deterministic local OpenAI-compatible provider stub. It is not live external LLM/provider evidence. Pi was built in a temporary copy selected by `PI_VENDOR_DIR`; `vendor/pi` was not modified, and temporary artifacts were removed.

## WP11 results

| Command | Result | Exit |
|---|---|---|
| Focused jobs/recovery/restart/pagination/tenant/routes lane | 66 passed, 2 warnings | 0 |
| `test_data_fabric_contract.py::test_ssrf_security_boundary` + `test_data_fabric_offline_policy.py` | 6 passed, 2 warnings | 0 |
| `test_supply_perf.py -q -s` | 5 passed, 2 warnings | 0 |
| Ruff on changed perf test | All checks passed | 0 |
| `git diff --check` | passed | 0 |

Recorded metrics: 50k partition scan P50 3.05 ms/P95 3.77 ms/peak 0.5 KiB; 24-candidate bbox eval P50 16.14 ms/P95 20.51 ms/peak 108.5 KiB; footprint eval P50 271.0 ms/P95 294.23 ms/peak 96.9 KiB; bounded output 5,968–5,969 bytes. See `SECURITY_MATRIX.md` for the threat/fault evidence map and disclosures.

## WP12 results

| Command | Result | Exit |
|---|---|---|
| Post-R1 focused recovery/store/routes/tools/plan-diff/pagination lane | 64 passed, 2 warnings | 0 |
| Post-R2 verified-receipt reuse lane | 40 passed, 2 warnings | 0 |
| Full task-supply/data-fabric regression after R1 fixes | 238 passed, 2 warnings | 0 |
| API compatibility + API docs drift | 18 passed, 45 warnings | 0 |
| Scoped Ruff on all changed Python files/tests | All checks passed | 0 |
| `git diff --check` | passed | 0 |

R1 findings were fixed with regressions for alias-mismatch recovery, CAS retry/exhaustion, WFS 2.x offset fallback, concurrent cleanup isolation, cancel routes/tools, workflow binding, and bounded receipt reuse. R2 independent re-review is running.

## Required later lanes

- Existing Data Fabric adapter/retrieval/streaming/materialization/auth tests.
- Real local HTTP OGC/WFS/STAC fixtures with independent row/checksum oracles.
- PostGIS materialization if local service is available; otherwise record exact blocker and use supported local carrier.
- Frontend panel vitest + real Playwright journey against actual API/service.
- Pi vendor + controlled provider stub + real dispatcher/local GIS chain.
- `scripts/ci-local.sh --fast` if supported, plus focused full lanes.

## Rules

- Never count mocked component text as real end-to-end evidence.
- Record command, environment, exit code, pass/fail/skip counts, and baseline reproduction for every failure.
- Do not lower thresholds or skip valid tests to make a lane green.
