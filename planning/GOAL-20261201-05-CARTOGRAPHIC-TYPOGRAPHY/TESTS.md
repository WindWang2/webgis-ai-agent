# Test evidence

No implementation tests run yet.

## Required gates

- `scripts/ci-local.sh --fast` (final).
- Necessary full lanes: `scripts/ci-local.sh`, `scripts/quality_gate_local.sh` with browser lane when feasible.
- Focused existing suites discovered from source inventory (typography, labels, compiler, PDF font, publication, direct authoring, acceptance).
- Real SVG/PDF/PNG parsing and fixed-preview reconciliation.
- Clean-base comparison for every pre-existing failure.

## Evidence format

Each entry records command, environment, exit code, passed/failed/skipped counts, baseline comparison, and artifact paths. Mock/API/browser/synthetic/real-provider lanes are labelled separately.

## Untouched baseline (`bdda4a03c`)

| Command | Exit | Observed result |
|---|---:|---|
| `uv pip install -c requirements.lock -r requirements-dev.txt coverage==7.17.1` | 1 | Unsatisfiable: source requires `pypdf>=7.2.0`, lock pins `7.1.1` |
| `pnpm install --frozen-lockfile` | 0 | Isolated frontend dependencies installed |
| `bash scripts/ci-local.sh --fast` | 1 | Ruff 0.16.8: 26 existing findings (5 E741, 19 F401, 2 F841), all unrelated to this line |
| `python -m mypy` | 1 | 1 existing error: `app/core/tenancy.py:149` missing annotation |
| `python scripts/debt_ratchet.py check` | 1 | Existing broad drift, including frontend explicit-any 446 > baseline 403 |
| `pnpm exec eslint . --max-warnings 0` | 1 | 1 existing error: `frontend/lib/cartographic-assets/rasterize.test.ts:45` |
| `pnpm run typecheck` | 2 | 3 existing errors in `e2e/journeys/j28-query-views.journey.ts:26,31,32` |
| `pytest -m cartography --collect-only -q --no-cov` | 0 | 3041/39268 tests collected (36227 deselected) in 139.17s; import/collection healthy |

No baseline failures are attributed to this line. Focused implementation gates will be compared against this snapshot.

## Slice 1 — design-spec → print-layout typography bridge

| Command | Exit | Result |
|---|---:|---|
| Three new targeted tests before fix | 1 | 3 failed: missing `component_ids`, no committed layout item, false `status_probe_failed` |
| Same three tests after fix | 0 | 3 passed |
| Real print-layout dry-run/CAS test after adding dry-run assertion | 0 | 1 passed; dry-run validated with zero mutation, apply committed font/size/paper |
| `pytest tests/unit/design_specs tests/cartography/test_g34_apply_chain.py --no-cov -q` | 0 | 114 passed |
| Changed-file Ruff + `git diff --check` | 0 | pass |
