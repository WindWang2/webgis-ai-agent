# SUP-A–SUP-I Acceptance Matrix

| ID | Acceptance | Evidence | Status |
|---|---|---|---|
| SUP-A | Task requirements discover legal local/reusable/configured candidates with qualification and actual fetched extent | requirement revision tests; candidate evidence tests; WFS/STAC fetch contracts; manager materialization chain | pass |
| SUP-B | Existing #2286 supply behavior is durable across workers, restarts, retries, cancellation, and substantive source change without false exactly-once/full-coverage claims | durable jobs/recovery/restart suites; plan diff/version tests; fake-Redis disclosure | pass with disclosed fake-Redis limit |
| SUP-C | At least two real materialization chains pass independent count/checksum verification | controlled WFS and STAC adapter → MaterializationService → SessionStore readback; tampered-readback fail-closed test | pass |
| SUP-D | Agent and ordinary UI consume consistent domain state; real vendor+dispatcher and real browser journeys pass; analysis/map chains consume real refs | REST/tool parity tests; Chromium mock-mode journey; real vendored Pi + provider stub + dispatcher journey; analysis-return real-ref tests | pass with controlled provider/API fixtures disclosed |
| SUP-E | Pagination completeness, checkpoints, version drift, budgets, cancellation, and temporary cleanup are explicit | WP07 pagination suite; WFS 1.0/1.1+/2.0 and STAC multi-page tests; orphan-page recovery | pass |
| SUP-F | Typed gaps, bounded repair, parent receipts, and partial-result preservation flow into existing analysis/workflow authorities | WP08 analysis-return/repair tests; workflow role CAS binding test | pass |
| SUP-G | Existing UI workbench exposes candidate evidence, scope preview, plan diff, confirm/execute/cancel/restore, repair, and analysis return | panel Vitest 13 tests; Playwright Chromium journey 1 test | pass |
| SUP-H | Security, concurrency, performance, and fault claims are measured and disclosed | WP11 security matrix; 66 hardening + 6 SSRF + 5 perf tests; P50/P95/bytes/memory | pass with synthetic/fake-Redis disclosures |
| SUP-I | Delivery is reviewed, documented, locally gated, and submitted on the owned branch without waiting for CI or auto-merging | REVIEW.md R1→R2→R3; TESTS.md; API docs regeneration; scoped Ruff/pytest/frontend gates; commit `49cf1356d`; PR #2343 | pass — https://github.com/WindWang2/webgis-ai-agent/pull/2343 |

## Explicit non-claims

- No live external WFS/STAC/LLM provider was used.
- No literal real-Redis server was available; cross-process evidence uses `fakeredis.TcpFakeServer`.
- No global exactly-once fetch or full-coverage claim is made.
- No `vendor/pi` source or gitlink change was made.
- No attribute-table/#2314 ownership was touched.

## Gate notes

- `scripts/ci-local.sh --fast` is blocked at repo-wide Ruff by pre-existing unrelated files (`app/services/lakehouse/rs_cube.py`, several existing tests).
- `check_import_boundaries.py` is blocked by a pre-existing `app/lib/cartography/print_layout_schema.py` → `app/services/print_layout_authoring` import.
- `verify_skills_lock.py` is blocked by the known Windows skill-checkout materialization issue.
- `check_dependency_bounds.py` reports pre-existing pandas/SQLAlchemy/pypdf bound drift.
- Broad generated-artifact staleness includes large pre-existing baseline drift; only the directly relevant `docs/api-docs.md` generated change is retained to avoid unrelated churn.
- Scoped Ruff, focused pytest, frontend Vitest/ESLint, Playwright, real-vendor Pi, and `git diff --check` results are recorded in `TESTS.md`.
