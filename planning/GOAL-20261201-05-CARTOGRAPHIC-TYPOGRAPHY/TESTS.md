# Test evidence

Evidence is grouped by untouched baseline, implementation slice and independent-review fix. Mock/API/browser/synthetic/real-provider lanes are labelled separately.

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
| `python scripts/check_dependency_bounds.py` | 1 | Same 5 baseline findings on clean origin/master: pandas/sqlalchemy upper bounds (requirements + pyproject), stale pypdf lock; no fonttools finding |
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

## Slice 2 — default print-layout portability

| Command | Exit | Result |
|---|---:|---|
| New portrait/default-weight tests before fix | 1 | A4 portrait invalid (map/scale outside paper); default embedded title requested unavailable bold |
| Same backend tests after fix | 0 | 3 passed (A4/A3 portrait + default weight) |
| Frontend contracts test before fix | 1 | 1 failed / 23 passed (`bold` vs `normal`) |
| Frontend contracts test after fix | 0 | 24 passed |
| Full `test_g34_print_layout_authoring.py` | 0 | 42 passed, including legacy byte stability and real SVG/PDF/PNG oracles |
| Owned-file Ruff/ESLint + diff check | 0 | pass |

## Slice 3 — measured authored legend labels

| Command | Exit | Result |
|---|---:|---|
| Two new legend tests before fix | 1 | 2 failed: no measured lines; silent over-budget label accepted |
| Same tests after fix | 0 | 2 passed; long CJK label wrapped in real SVG; 5000-char label blocked with `PRINT_LEGEND_TEXT_TRUNCATED` |
| Full `test_g34_print_layout_authoring.py` | 0 | 44 passed |
| Owned-file Ruff + diff check | 0 | pass |

## Slice 4 — PDF font registration truthfulness

| Command | Exit | Result |
|---|---:|---|
| Focused PDF/frame-composer Vitest after integration | 0 | 5 files / 45 tests passed, using the real bundled font for the success path |
| Owned-file ESLint + diff check | 0 | pass |
| Real jsPDF metadata probe | 0 | Valid font exposes `metadata.Unicode` as an object; invalid font leaves it absent |

## Slice 5 — measured Python/TS label typography

| Command | Exit | Result |
|---|---:|---|
| Python font/measured-layout/label-engine + legacy label suites | 0 | 83 passed |
| TS measured geometry + label solver/runtime regressions | 0 | 82 passed |
| Owned-file Ruff/ESLint + diff check | 0 | pass |

## Slice 6 — real cross-format publication journey

| Command | Exit | Result |
|---|---:|---|
| A4 landscape / A4 portrait / A3 landscape fixed-preview + SVG/PDF/PNG | 0 | 3 passed; XML/pypdf/Pillow independent oracles |
| Export acceptance + acceptance journeys + frame artifacts + G34 paper + journey | 0 | 72 passed, 1 skipped |
| Layout-label mutation + measured collision + journey + G34 + schema | 0 | 82 passed |
| TS measured collision + legacy solver | 0 | 30 passed |

## Slice 7 — Agent inspect / artifact evidence / CAS

| Command | Exit | Result |
|---|---:|---|
| Print-layout inspect + G34 authoring/apply | 0 | 54 passed |
| Journey + export acceptance + acceptance journeys | 0 | 48 passed |
| Typography lock/CAS/undo-redo/Atlas override | 0 | 1 passed |

## Slice 8 — performance and adversarial

| Command | Exit | Result |
|---|---:|---|
| `pytest tests/benchmarks/test_typography_perf.py -m perf --no-cov -q` | 0 | 3 passed (100/1k/10k) |
| Measured manual baseline | 0 | 100: p50 14.19ms/p95 104.25ms; 1k: 163.54/197.80ms; 10k: 2165.53/2219.28ms; 10k JSON 1,220,093 bytes; font cache 256/256 measurements |
| SVG injection + oversized font input | 0 | 2 passed |

## Real Pi lane

- Vendor build: passed (`fb0fe8235`, bundle entry built).
- First PI run: 404 reproduced; removed pre-created anonymous Conversation and added owner-token forwarding for turn two.
- Second PI run: timed out because driver and outer pytest held the same heavy lock; rerun without outer lock passed.
- `PI_JOURNEY_E2E=1` real vendor + controlled LLM + HTTP + real SVG/PDF/PNG: 1 passed in 33.27s.
- Browser lane: `j54-print-layout-direct.journey.ts` passed 2/2 (mock API browser, light/dark), including typography diagnostics DOM.
- Frontend typecheck after changes: same 3 baseline errors in forbidden #2314-owned `j28-query-views.journey.ts`; no new errors.

## Full cartography lane and clean-base comparison

- `pytest -m cartography --no-cov --timeout=120 --timeout-method=thread -q`:
  **5 failed, 3053 passed, 33 skipped, 2 xfailed, 1 xpassed** in 173.91s.
- The same five tests were run from a clean `git archive origin/master` with the
  same venv/environment: **5 failed** with identical assertions:
  acceptance corpus pin drift, `scale_portrayal_cases` missing `spec`, component
  variant v3/default template, v4 count 24 vs 23, v4 bidirectional template.
- No new cartography failure was introduced by this line.

## R2 fix verification

- CRLF P3 fix (`0cfe313c0`): Python measured typography **20 passed**; TS measured geometry **30 passed**; Ruff/ESLint clean; independent re-review **P3=0 / SHIP**.
- Frozen HEAD `fdf96ac99`: backend focused verification **314 passed** twice (14.28s / 14.17s); frontend focused verification **161 passed** twice (10.17s / 9.76s).
- Backend focused typography/acceptance/G34/diagnostic-vocabulary suite: **311 passed** (exit 0).
- Frontend focused geometry/profile/solver/SVG/PDF/print-layout/vector-export suite: **122 passed** (exit 0).
- `NEXT_TELEMETRY_DISABLED=1 pnpm build`: webpack production compilation succeeded in 27.9s, then exit 1 at the same 3 baseline `j28-query-views.journey.ts` type errors; no new build/type errors.
- Real Pi + controlled LLM + HTTP + real SVG/PDF/PNG after final R2 fixes: **1 passed in 24.23s**.
- Playwright `j54-print-layout-direct.journey.ts --workers=1`: **2 passed** (light/dark mock-API browser lane).
- Full frontend `pnpm exec vitest run --maxWorkers=1`: **53 failed, 6709 passed, 1 expected fail** across 727 files. One failure was branch-specific: the overlay test still expected the old default legend y=186 after the intentional frame enlargement to y=150. Updated that expectation to y=155 and reran the file: **18 passed**. The remaining 52 failures match the recorded untouched-baseline set (12 files / 52 tests).
- Frontend diagnostic parity + vector export + measured solver: **36 passed** (exit 0).
- Changed-file Ruff and ESLint: passed; `git diff --check`: passed.
- `pnpm run typecheck`: exit 2 with the same 3 baseline errors in `e2e/journeys/j28-query-views.journey.ts:26,31,32`; no new errors.
- `python -m mypy`: exit 1 with the same baseline error at `app/core/tenancy.py:149`; no new errors.
- `bash scripts/ci-local.sh --fast`: exit 1 at the same 26 baseline Ruff findings in unrelated lakehouse/test files.
- `python scripts/generate_cartographic_font_metrics.py --check`: exit 0; both manifests verified at 92,433 bytes.
- Component catalog regeneration was inspected; only task-owned `glyph_or_sprite_missing` and `invalid_metrics` entries were retained, avoiding unrelated baseline catalog drift. Frontend registry-parity tests pass.
- Full `pytest tests/cartography -o addopts= -q` after the preflight fix: **5 failed, 4373 passed, 6 skipped, 2 xfailed, 1 xpassed** in 151.26s. All five failures were reproduced unchanged from a clean `origin/master` archive: `scale_portrayal_cases` missing `spec`, component variant v3/default, v4 count 24 vs 23, v4 bidirectional coverage, and label-authoring effective version 2.3 vs expected 2.1.
- API compatibility: initial run found the expected additive `SetLayoutIntent.labels` snapshot drift (0 breaking changes); refreshed only that 13-line snapshot section, then **15 passed** (exit 0).
- Design-spec + direct-authoring regression: **110 passed** (exit 0).
- Three-template existing save/apply typography journey: **3 passed**; each template produced real preview plus SVG/PDF/PNG with verified artifacts.
- R2 regressions cover linear-time 16k wrapping, non-finite metrics, zero-width labels, missing-glyph stats beyond the diagnostic cap, merged label budgets, negative `maxLabels`, keycap fallback, strict PNG/PDF content gates, PDF font table/cache truthfulness, and preview/export blocking on error diagnostics.

## R1 fix verification

- Backend focused typography/acceptance/G34 suite: **117 passed**.
- Frontend focused geometry/profile/solver/SVG/PDF/print-layout suite: **128 passed**.
- Direct-authoring integration after strict overflow validation: **3 passed**.
- Real Pi + controlled LLM + SVG/PDF/PNG after R1 fixes: **1 passed in 29.64s**.
- Changed-file Ruff/ESLint and `git diff --check`: passed.
