# DEDUP MATRIX — GOAL-20261203-P6-PI-RESILIENCE-SENTINEL

Verified on `origin/master` (`bf00e4a10`) by fetching `refs/pull/{2343,2344,2345}/head`.

| Target / Open PR | Owner Files (Must Avoid) | P6 Touchpoints | Overlap Risk |
|---|---|---|---|
| **PR #2343** (`GOAL-20261201-07`) | `docs/api-docs.md`, `tests/quality/snapshots/openapi.json`, `app/services/task_data_supply/*`, `app/services/data_fabric/*` | None (`SessionRuntimeResponse.continuation` remains `Dict[str, Any]`, so OpenAPI schema is unchanged) | Zero |
| **PR #2344** (`GOAL-20261201-08`) | `app/services/chat/pi_post_dispatch.py`, `app/extensions/webgis-tools/index.mjs`, `app/lib/harness/replay/*`, `frontend/e2e/helpers/registry.ts`, `.goal-loop-ledger.md` | None | Zero |
| **PR #2345** | `requirements*`, `pyproject.toml`, `app/core/scopes.py`, `app/services/lakehouse/rs_cube.py`, `frontend/e2e/helpers/registry.ts`, 15 test files | None (all 28 baseline ruff errors belong to #2345 files) | Zero |
| **P5 (parallel)** | `docs/PI_UPSTREAM_COMPAT_MATRIX.md`, `app/services/chat/pi_decision*.py`, `tests/unit/test_pi_native_surface.py`, `scripts/pi_doctor.py` | Read-only reference only | Zero |
| **P1 (parallel)** | `CHANGELOG.md`, 3 journey test env lines (`test_pi_g37_*`, `test_pi_composition_*`, `test_pi_cube_window_*`) | None (P6 writes CHANGELOG draft in `PR_BODY.md` only) | Zero |
| **P4 (parallel)** | `frontend/e2e/helpers/registry.ts` | None | Zero |

## P6 Exclusive Ownership
- `app/services/chat/continuation_checkpoint.py` (additive `typed_facts`, `has`/`ref_exists` liveness fix, distributed `invalidate_local_cache` in `revalidate_continuation`)
- `app/services/chat/pi_event_mapper.py` (closed-vocabulary `build_compaction_fact_block` + `_handle_compaction_end` projection)
- `frontend/components/chat/continuation-panel.test.tsx` (extended vitest for 4 states, revalidation updates, and 3-state honest degradation)
- `tests/integration/test_continuation_cross_process.py` (new)
- `tests/integration/test_continuation_real_provider.py` (new)
- `tests/unit/chat/test_pi_compaction_facts.py` (new)
- `scripts/pi_upstream_sentinel.py` (new)
- `docs/PI_UPSTREAM_SENTINEL.md` (new)
- `docs/adr/0319-pi-continuation-compaction-resilience-and-sentinel.md` (new)
- `planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/*` (new)
