# PR body draft

## Title

feat(gis-data): autonomous task-driven discovery and durable adaptive geodata supply harness

## Summary

- Add revisioned task requirements, evidence-first candidate discovery, stable identity, typed coverage gaps, and budgeted supply plans.
- Persist plans and receipts in SessionStore and execute through the existing durable job runtime with cancellation, retry, crash recovery, and cross-worker fencing.
- Add bounded cursor/offset pagination, CAS checkpoints, orphan-page recovery, version-drift detection/disclosure, row/byte/vertex/page/deadline budgets, and temporary-ref cleanup.
- Return real refs and evidence into the existing analysis/workflow chain with typed gaps, parent receipts, readiness projections, and bounded repair.
- Extend the existing UI panel and Agent/Pi tool surface; add Chromium and real-vendor controlled-provider journeys.

## Validation

- Focused backend regression: 238 passed, 2 warnings.
- Post-R1 focused recovery/CAS/cancel/workflow/pagination lane: 64 passed, 2 warnings.
- WP11 hardening: 66 passed; SSRF/egress: 6 passed; perf: 5 passed with P50/P95/bytes/memory recorded.
- Frontend panel: 13 Vitest tests passed; Chromium mock-mode journey: 1 passed.
- Real vendored Pi v1.7.0 + controlled provider stub + real dispatcher/service journey: 1 passed.
- Scoped Ruff, frontend ESLint, mypy, API docs drift, and `git diff --check`: passed.

## Disclosures

- Cross-process Redis evidence uses `fakeredis.TcpFakeServer`; no literal `redis-server` binary was available.
- Adapter/browser/Pi provider evidence uses controlled local fixtures/stubs, not live external providers.
- Repo-wide `ci-local --fast` is blocked by pre-existing unrelated Ruff findings; frontend production build type-checking is blocked only by three pre-existing `e2e/journeys/j28-query-views.journey.ts` errors.
- Broad generated-artifact, skills-lock, dependency-bound, and import-boundary gates have pre-existing baseline failures; unrelated generated churn was excluded.
- No global exactly-once fetch or full-coverage claim is made.
- `vendor/pi` and #2314 attribute-table ownership were not modified.

CI: not_waited
