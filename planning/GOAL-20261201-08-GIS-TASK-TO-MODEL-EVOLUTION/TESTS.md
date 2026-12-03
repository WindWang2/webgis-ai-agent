# TESTS

## Baseline

- `pytest tests/unit/model_authoring/ tests/unit/test_skill_induction.py --no-cov -q`
  - PASS: 242 passed, 60 warnings in 285.42s.

## Feature gates

- `pytest tests/unit/model_authoring/test_trace_promotion.py --no-cov -q`
  - PASS: 39 passed, 15 warnings in 19.49s.
  - Covers typed DAG/params, layout/evidence fingerprint stability, authorization, digest/registry drift, missing lineage, unknown tools/params, sensitive/free-text exclusion, fan-out/fan-in, multi-output, nested/duplicate calls, cycles, completion/intent/goal-verification/freshness negatives, truncation/degradation, export privacy, artifact revision anchors, linear skill association, validation namespace, and failed-instance tombstoning.
- `pytest tests/unit/model_authoring/ tests/unit/test_skill_induction.py tests/harness_replay/test_replay_schema.py tests/unit/test_pi_extension_control_boundary.py tests/unit/test_pi_extension_turn_token.py tests/unit/test_pi_extension_hardening.py tests/unit/workflow_runtime/ --no-cov -q`
  - PASS: 744 passed, 63 warnings in 361.40s.
- `pytest tests/integration/test_trace_promotion_journey.py --no-cov -q`
  - PASS: 2 passed, 21 warnings in 148.47s.
  - Real dispatcher → trace → draft → runtime replay/transfer → publish → reuse; independent Shapely/pyproj oracle; concurrent idempotency; cross-session rejection; source/validation stale negatives; production `collect_turn` recorder contract with `work.artifacts=0`.
- `PI_JOURNEY_E2E=1 PYTHONUTF8=1 pytest tests/integration/test_pi_trace_promotion_journey.py --no-cov -q`
  - PASS: 1 passed, 18 warnings in 86.19s.
  - Real vendored Pi RPC, normal deferred surface, `tool_search` discovery, declaration merge, bridge callback, dispatcher, and instantiation.
- `pytest tests/unit/test_pi_extension_control_boundary.py tests/unit/test_pi_extension_turn_token.py tests/unit/test_pi_extension_hardening.py --no-cov -q`
  - PASS: 25 passed, 15 warnings in 46.11s.
- Migration upgrade/downgrade/upgrade through head 0114: PASS.
- `alembic heads`: PASS, `0114_workflow_package_project_scope (head)`.
- `git diff --check`: PASS except the known lockfile CRLF warning.
- Python compile check: PASS.
- Targeted Ruff over every changed Python file: PASS.
- Synthetic 3-node preview benchmark (100 samples after warmup): median 19.526 ms, p95 23.248 ms, max 26.522 ms.
- Private `evidence_json` is excluded from draft API/list/update responses; internal validation/publish/discovery fetch it explicitly. Regression assertion added to the real journey.

## Frontend gates

- `pnpm exec vitest run components/model-builder/trace-promotion-panel.test.tsx components/model-builder/model-builder-tab.test.tsx lib/api/model-authoring.test.ts lib/workflow/model-graph.test.ts test/i18n --maxWorkers=1`
  - PASS: 13 files, 94 tests in 24.00s.
- `pnpm exec eslint components/model-builder/trace-promotion-panel.tsx components/model-builder/model-builder-tab.tsx components/model-builder/findings-panel.tsx lib/api/model-authoring.ts lib/workflow/model-graph.ts --max-warnings 0`
  - PASS, no diagnostics.
- `CI=1 pnpm exec playwright test -g "journey-55" --workers=1 --reporter=line`
  - PASS: 1 passed in 14.0s (mock API browser journey).
- `pnpm exec tsc --noEmit` with the optional Playwright package temporarily installed:
  - FAIL only on pre-existing `e2e/journeys/j28-query-views.journey.ts` `mapspec` / `_cartographic_mutation_revision` errors.
  - The new journey 55 has no type errors when `@playwright/test` is present.
- `tests/integration/test_pi_model_builder_journey.py` on a fresh DB migrated to head 0114:
  - PASS: 1 passed, 15 warnings in 12.09s.
  - Default test bootstrap stops at managed watermark 0103, so the same test without explicit head migration hits the pre-existing missing `workflow_instances.batch_job_id` column from migration 0111.

## Repository-local gate attempt

- `scripts/ci-local.sh --fast` with the shared venv on PATH:
  - FAIL at repo-wide Ruff on unrelated existing files (`app/services/lakehouse/rs_cube.py`, multiple existing tests). Targeted changed-file Ruff is clean.
- `python -m mypy`:
  - UNAVAILABLE: the shared venv has no `mypy` module.
- `python scripts/debt_ratchet.py check`:
  - FAIL on large pre-existing baseline drift; this branch also adds annotated-debt counts in touched route/tool/schema files. No unrelated ratchet cleanup attempted.
- `python scripts/check_dependency_bounds.py`:
  - FAIL on pre-existing pandas/SQLAlchemy/pypdf bound drift.
- `python scripts/check_import_boundaries.py`:
  - FAIL on pre-existing `app/lib/cartography/print_layout_schema.py` → service imports.
- `python scripts/verify_skills_lock.py`:
  - FAIL because Windows materializes `.claude/skills/*` differently from the lock; no skill files changed.

## Known baseline limitations

- Full frontend typecheck has unrelated pre-existing errors in `e2e/journeys/j28-query-views.journey.ts` and test tsconfig files.
- `pnpm install --frozen-lockfile` is blocked by pnpm 12 override handling (`ERR_PNPM_LOCKFILE_CONFIG_MISMATCH`); package/lock content was restored.
- Redis is unavailable locally; tests fall back with warnings.
