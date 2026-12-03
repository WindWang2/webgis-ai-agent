# OWNERSHIP

## This line may change

- `app/services/task_data_supply/**`
- `app/api/routes/task_data_supply.py`
- `app/tools/task_data_supply_tools.py`
- `frontend/components/sidebar/data-sources/task-supply-panel.tsx`
- `frontend/lib/api/task-data-supply.ts`
- dedicated tests under `tests/unit/task_data_supply/`, `tests/integration/task_data_supply/`, frontend data-sources tests
- dedicated docs/planning and minimal generated OpenAPI/i18n wiring if required

## Shared files: minimal additive wiring only

- `app/main.py` only if a new route is unavoidable (prefer extending existing router)
- `app/tools/__init__.py`, `app/tools/categories.py` only for minimal typed tool additions
- `frontend/components/sidebar/data-sources-tab.tsx` only if existing panel mounting requires it; coordinate with #2314 append-only conflict
- i18n namespaces and generated snapshots only through repository generators

## Avoid

- `vendor/pi/**`
- attribute table, field compute, data table, selection handles (#2314)
- Pi native host/codemode/registry internals (01)
- dataset semantics, measurement, analysis readiness algorithms (02)
- prediction/interpolation/method experiments (03)
- download tickets/catalog/artifact versioning (04)
- cartography/layout/publication typography (05)
- multi-view linkage (06)
- model authoring/skill induction (08)
- #2312 batch parent, #2315 print layout, #2304 raster cube, #2293 project exchange

## Migration policy

Prefer existing SessionStore/job fields. If a migration becomes unavoidable, allocate via `scripts/alloc_migration.py`, use a single head, and verify upgrade/downgrade plus old-record compatibility.
