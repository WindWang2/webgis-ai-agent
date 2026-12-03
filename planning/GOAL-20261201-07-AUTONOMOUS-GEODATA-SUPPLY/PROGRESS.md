# PROGRESS

## 2026-12-01 — Baseline

- Verified remote/default branch and fetched `origin/master` = `bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`.
- Confirmed host worktree has unrelated changes; left untouched.
- Created isolated branch/worktree and initialized Pi submodule at `fb0fe823539f6d04850f6e34748c01f01f212e1f` (`v1.7.0`).
- Read #2286 baseline, #2314 ownership, core supply modules, durable job/session/lock contracts.
- Ran baseline `python -m pytest tests/unit/task_data_supply --no-cov -q`: **107 passed**, exit 0.
- Confirmed primary gap: `TaskSupplyStore` is process-local LRU and `execute_plan_steps` uses object-local `in_flight`; no durable plan/receipt/cancel/resume path.

## Errors / constraints

- `app/services/jobs/models.py` does not exist; durable job model is `app/models/db_model.py:AnalysisTask`.
- No blocker requiring user credentials or production data. Use synthetic/local fixtures.

## WP06 implementation checkpoint

- Added versioned `task-supply-plan-v1` serialization for scope/demands/requirement/steps/receipts.
- Added SessionStore-backed CAS document store (`task-supply-store-v1`), per-session 10-plan cap, deterministic rebuild receipt preservation, durable cancel, list/get.
- Routed REST/tools through async store; added REST list/cancel and Agent `cancel_supply_plan`.
- Execution now claims the existing distributed session lock, reloads durable truth, persists after each step, rejects cancelled/late completion, validates roles, surfaces aggregate failure, probes local refs, rejects unbounded dateline fallback, and marks truncated materialization partial.
- Updated old fixtures to materialize real SessionStore refs instead of pretending candidate ids were live data.
- `python -m pytest tests/unit/task_data_supply --no-cov -q` → **112 passed**, exit 0.

## WP02 / WP03 completion

- WP02: requirement revision/parent lineage, stale fail-closed planning, persistent round-trip, and method-aware role projection are implemented and tested.
- WP03: stable candidate identity, ambiguous-id rejection, authoritative qualification, evidence-first/hard-gap-first ranking, local-before-remote ordering, bounded query variants, stable deduplication, and partial query-failure disclosure are implemented and tested.

## WP05 completion

- Added real `keep_gap` execution semantics: no acquisition, no fabricated receipt, outcome remains `partial`.
- Added two-stage substantive source switching: `switch:<id>` selects a target with gaps but requires `confirm_switch:<id>` before execution.
- Known partial coverage and accepted gaps remain `partial` after successful local acquisition.
- Unknown cost under a budget cap is `unknown` and requires explicit `accept_exceed`; it is never treated as zero.
- Added semantic `step_fp`, typed role-level plan diff, and compatible receipt reuse through REST and Agent `plan_task_supply(previous_plan_id=...)`.
- Receipt reuse is blocked when the requirement revision changes; reused steps keep the current plan's dedup key.
- Coverage matrices now expose a bounded visible-candidate footprint union ratio with explicit “not acquired / not auto-merged” disclosure.
- Full task-data-supply regression: **135 passed, 2 warnings**, exit 0.
- Ruff, frontend ESLint, panel Vitest (**10 passed**), and `git diff --check` passed. Full frontend TypeScript still reports only the pre-existing `e2e/journeys/j28-query-views.journey.ts` errors.

## WP04 completion

- Extended the existing `QueryEvidence` contract additively with observed capability snapshot, response bytes, actual returned-feature bbox, and canonical content SHA-256.
- WFS and STAC real adapters now populate those facts from actual responses; no parallel evidence store or fetch engine was added.
- Default GeoJSON materialization reads back the created SessionStore ref and independently verifies feature count and content SHA-256 when fetch evidence supplies a checksum. Mismatch fails closed and deletes the unverified ref.
- `DataFabricManager` and task-supply execution persist/expose fetch evidence and verification in plan steps, receipts, skipped results, and compatible receipt reuse.
- Added two controlled local HTTP end-to-end chains (WFS and STAC) through real adapters and real materialization, plus a tampered-readback failure test.
- Validation: **165 passed, 2 warnings**, exit 0 across task-supply, fixture, materialization integrity, and service suites; Ruff, frontend ESLint, and `git diff --check` passed.

## WP06 completion

- Bound task-supply execution to the existing `AnalysisTask`/`DurableJobStore` runtime through `app/services/task_data_supply/tasks.py` and the thin `jobs.py` bridge; SessionStore remains the sole plan authority.
- Added durable job mapping/reconcile, current session-owner revalidation, watchdog heartbeat coverage, fail-closed lease faults, terminal delivery reconciliation, and explicit stale-retry attempt fencing.
- Added dedup-key metadata/aliases on real GeoJSON materializations and verified crash recovery that adopts an existing SessionStore ref only after independent feature-count and SHA-256 readback.
- Added deterministic crash-window tests for `before_request`, `after_response_before_commit`, `after_materialization_before_receipt`, and `after_settlement_replay`; cancelled plans cannot adopt late refs or resurrect.
- Added real two-process evidence with shared SQLite `AnalysisTask` rows and `RedisSessionStore`: concurrent duplicate delivery produces one materialization; a hard `os._exit` after materialization becomes stale, retries as attempt 2, and recovers the existing ref without a second paid fetch.
- The cross-process Redis protocol server is `fakeredis.TcpFakeServer` because no `redis-server` binary is installed. This is real process/SQLite/RedisSessionStore/lock/materialization evidence, but it is not literal real-Redis evidence.
- Frontend now displays durable job status/attempt/error and polls active jobs through the same plan GET/reconcile endpoint.
- Validation: **168 passed, 2 warnings**, exit 0 across task-supply, fetch-contract, and materialization-integrity suites; focused WP06 lane **19 passed**; Ruff and frontend ESLint passed; panel Vitest **11 passed**; `git diff --check` passed. Frontend TypeScript still reports only the three pre-existing `e2e/journeys/j28-query-views.journey.ts` errors.

## WP07 completion

- Extended the existing `QuerySpecV2` fingerprint with page/row/byte/vertex/deadline budgets and added explicit pagination/version evidence to `QueryEvidence`.
- `MaterializationService.materialize_dataset(...)` now follows cursor and offset pages, adapts page size to remaining row budget, enforces cumulative source-fetched rows, response bytes, payload bytes, vertices, pages, and deadline, and returns budget-limited results as truthful partial materializations.
- Added SessionStore CAS checkpoints plus independently verified page refs. Recovery resumes after a hard crash both after checkpoint persistence and after page-store-before-checkpoint; the latter adopts the verified orphan page without refetching it.
- WFS 1.1+/2.0 uses `STARTINDEX`; WFS 1.0 expanded `offset + limit` requests are preflighted so they cannot bypass the row budget; STAC follows `links.next` cursor pages. WFS/STAC expose weak or strong dataset-version evidence without fabricating immutable revisions.
- Strong dataset-version identity changes and changing `total_matching` fail closed. Missing strong versions disclose that cross-page snapshot consistency is unverified.
- Cooperative cancellation, direct `asyncio.CancelledError`, version drift, and handled failures clean temporary checkpoint/page refs. Successful materialization also cleans them.
- Task-supply execution now uses 10,000-row pages under the existing 50,000-row/200-page execution budget and persists pagination/version evidence in durable plan steps.
- Added controlled real-adapter chains for three-page WFS offset fetching, WFS 1.0 expanded-request budget stop, three-page STAC cursor fetching, and the full `DataFabricManager.materialize_catalog_item(...)` audit/ref chain.
- Validation: full WP07 lane **214 passed, 2 warnings**, exit 0; focused pagination suite **14 passed**; fetch-contract suite **6 passed**; Ruff, frontend ESLint, panel Vitest (**11 passed**), and `git diff --check` passed. Frontend TypeScript still reports only the three pre-existing `e2e/journeys/j28-query-views.journey.ts` errors.
- Evidence limits remain explicit: adapter chains use `FakeSourceServer`, not live external providers; literal real-Redis evidence is still unavailable because `redis-server` is not installed.

## WP08 completion

- Added `analysis_return.py` as a projection over existing supply plans, SessionStore refs, artifact probing, and workflow runtime; no second planner, analysis engine, or receipt store was introduced.
- Parent receipts are bounded `task-supply-return-v1` SessionStore refs, read back independently, idempotent for unchanged plan snapshots, and refreshed when plan state/role evidence changes.
- Analysis return separates `supply_ready`, `analysis_ready`, and `partial_ready`; dead/missing refs, failed verification, failed/partial steps, accepted gaps, and numeric qualification produce closed typed-gap codes.
- Ready roles can bind to active workflow `data_input` nodes through a new `WorkflowRuntimeService.record_role_result(...)` method that reuses the existing `_chat_complete_node` CAS path; partial roles remain visible but unbound.
- Added one-generation/four-role bounded repair with parent plan/receipt linkage, live-ref re-probing before receipt reuse, pending-state refresh, and typed rejection for depth/scope overflow.
- REST gained `POST /plans/{plan_id}/analysis-return`; plan creation accepts `repair_of_plan_id`; Agent gained `return_supply_to_analysis` and repair parameters on `plan_task_supply`.
- Frontend API types now expose repair lineage, typed gaps, readiness projections, and the analysis-return call.
- Validation: full WP08 lane **224 passed, 2 warnings**, exit 0; focused analysis-return/route/tool lane **29 passed**; Ruff, frontend ESLint, panel Vitest (**11 passed**), and `git diff --check` passed. Frontend TypeScript still reports only the three pre-existing `e2e/journeys/j28-query-views.journey.ts` errors.

## WP09 completion

- Extended the existing task-supply panel with a read-only SVG bbox scope preview, candidate spatial/temporal/completeness/revision evidence, typed plan diff, parent plan/receipt lineage, bounded repair, and analysis-return readiness/typed-gap views.
- Plan rebuild now sends `previous_plan_id` for compatible receipt reuse; repair uses `repair_of_plan_id`; analysis return can optionally bind ready roles to workflow.
- Added frontend API types for pagination evidence, repair lineage, plan diff, and analysis return; added matching English/Chinese strings.
- Added a real Chromium Playwright mock-mode journey covering shell → data-supply tab → scope preview → coverage evidence → plan → execute → analysis return. The journey passed **1 test**; product APIs were deterministic browser-route fixtures, not a live backend.
- Validation: panel Vitest **13 passed**; Playwright journey **1 passed**; frontend ESLint passed; `git diff --check` passed. Frontend TypeScript still reports only the three pre-existing `e2e/journeys/j28-query-views.journey.ts` errors. `pnpm-lock.yaml` was restored after Playwright's `pnpm exec` install check.

## WP10 completion

- Added an opt-in real-vendor journey at `tests/integration/test_pi_task_supply_journey.py`: controlled OpenAI-compatible stub → real vendored Pi RPC host → real webgis extension/callback → real `ToolRegistry`/`ToolDispatchService` → task-supply service chain.
- The journey exercises native discovery/coverage/plan/analysis-return tools, a real SessionStore ref, a persisted completed supply plan, zero `step_error` events, vendor settlement, real ref return, `analysis_ready=true`, and a parent receipt.
- Built Pi v1.7.0 in a temporary worktree copy and ran through `PI_VENDOR_DIR`; `vendor/pi` source and gitlink remained unchanged. `pi_doctor` reported native runtime with RPC PASS; the temporary copy had no build manifest and its inherited git metadata produced a disclosed pin WARN.
- Validation: `PI_VENDOR_DIR=<temp> PI_JOURNEY_E2E=1 python -m pytest tests/integration/test_pi_task_supply_journey.py --no-cov -q` → **1 passed, 2 warnings**, exit 0; Ruff passed. Temporary build/debug artifacts were removed afterward.
- Evidence limit: provider responses are deterministic local stubs; this is real vendor/dispatcher/service evidence, not live external LLM or provider evidence.

## WP11 completion

- Added `SECURITY_MATRIX.md` mapping ownership, tenant isolation, SSRF/egress, replay, cross-worker concurrency, crash/retry, cancellation, version drift, resource caps, output bounds, and performance to concrete tests.
- Focused hardening lane (durable jobs/recovery/restart/pagination/tenant/routes): **66 passed, 2 warnings**, exit 0.
- SSRF/egress lane: **6 passed, 2 warnings**, exit 0.
- Performance lane: **5 passed, 2 warnings**, exit 0. Recorded P50/P95/peak memory: 50k partition scan P50 3.05 ms/P95 3.77 ms; 24-candidate bbox eval P50 16.14 ms/P95 20.51 ms; footprint eval P50 271.0 ms/P95 294.23 ms; bounded output 5,968–5,969 bytes.
- Ruff and `git diff --check` passed. No test was skipped, xfailed, or budget-widened.
- Disclosures: cross-process Redis uses `fakeredis.TcpFakeServer`; performance is synthetic single-process evidence, not production SLA; Pi provider is a controlled local stub.

## WP12 complete

- Added `ACCEPTANCE.md` with SUP-A–SUP-I evidence and explicit non-claims.
- Regenerated `docs/api-docs.md` and the additive OpenAPI snapshot; API docs drift and compatibility lanes pass.
- R1 independent review completed; all valid P0/P1 findings were fixed with regressions.
- R2 found no P0/P1; its valid P2 receipt-reuse liveness issue was fixed with verified ref probing and regression coverage.
- R3 final independent review completed with no P0/P1/P2 remaining.
- Final full task-supply/data-fabric regression: **238 passed, 2 warnings**; frontend panel: **13 passed**; scoped Ruff and staged diff checks pass.
- Committed `49cf1356d` on `zcode/goal-autonomous-geodata-supply-20261201-20261201T161220Z`, pushed the owned branch, and created PR #2343: https://github.com/WindWang2/webgis-ai-agent/pull/2343
- Online CI was not awaited and the PR was not auto-merged.

## Next

- None. Delivery is complete.
