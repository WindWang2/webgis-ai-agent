# REVIEW

## Status

R1 independent review completed and all valid P0/P1 findings were fixed with regressions. Post-fix full regression is 236 passed, 2 warnings. R2 independent re-review found no P0/P1 and three P2 items: receipt reuse liveness was fixed with `reuse_verified_compatible_steps`; WFS 1.0 expanded-request accounting was retained as an intentional hard transfer budget; same-plan recovery remains scoped by deterministic dedup key plus the existing session lock. Final independent R3 review completed: no P0/P1/P2 remains and the staged diff is ready to commit. R3 verified receipt-reuse liveness, pagination crash/orphan recovery, checksum verification, tenant isolation, plan diff semantics, cancellation propagation, and durable-job revalidation.

## R1 findings and disposition

| Severity | Finding | Disposition |
|---|---|---|
| P0 | Alias mismatch prevented verified dedup-ref fallback scan | Fixed; alias payload is validated before fallback, scan is limited to `ref:data-fabric-*`; regression added |
| P0 | Alleged partial-downgrade crash window | Reviewer retracted after control-flow recheck; duplicate downgrade block removed |
| P1 | CAS exhaustion surfaced as 500 | REST now returns 409; Agent returns `TASK_SUPPLY_STORE_CONTENDED`; retry/exhaustion tests added |
| P1 | WFS 2.x could fall back to single-page | Source-type/class fallback now selects offset pagination; regression added |
| P1 | Cleanup sweep could delete concurrent same-key refs | Broad sweep removed; checkpoint deletion is run-id guarded; concurrency regression added |
| P2 | Duplicate partial-outcome block | Removed |
| P2 | Unbounded recovery scan shape | Fallback restricted to materialized `ref:data-fabric-*` refs; SessionStore remains the bounded authority |
| P2 | Missing cancel route/tool tests | Added terminal/idempotent route and tool tests |
| P2 | Missing `bind_workflow=True` route/tool tests | Parametrized route/tool tests added |
| P2 | WFS 2.0 offset pagination coverage | Existing real-adapter multi-page test retained; no-plan fallback regression added |
| P2 | Capability probe failure fallback | Known WFS/OGC source types now fall back to offset before capability probing |
| P2 | Parent receipt idempotency concern | Full bounded role snapshot equality is intentional: unchanged plans reuse the receipt, changed evidence creates a new one; existing idempotency test retained |
| P2 | Receipt ref truncation on reuse | Fixed to 96 characters; regression added |
| P2 | CAS retry path untested | Retry-then-success and exhaustion tests added |
| P2 | Keyword prefilter cost | Deliberate empty recall query documented; keyword variants retain `CatalogFilter.keyword` pushdown |

R1 independent review completed. No P0/P1 remains open. R2 re-review is required after the final regression lane.

## Local gate notes

- Scoped Ruff: pass.
- Focused backend regression: 224 passed, 2 warnings.
- Frontend panel Vitest: 13 passed; Playwright mock-mode journey: 1 passed.
- Real vendored Pi + controlled provider stub + dispatcher journey: 1 passed.
- Mypy: success, no issues in 38 source files.
- API docs regenerated and drift test: 3 passed.
- `ci-local --fast` remains blocked by pre-existing repo-wide Ruff findings outside this change.
- Frontend production build compiled successfully but type-checking is blocked only by the three pre-existing `e2e/journeys/j28-query-views.journey.ts` errors.
- Broad generated-artifact/skills/dependency/import-boundary gates have pre-existing baseline failures; unrelated generated churn was restored.

## Required review gates

- **R1**: independent read-only review of latest diff and user journeys; logic, concurrency, permissions, scientific completeness, compatibility, and test blind spots.
- **Fix**: every P0/P1/P2 gets a reproducing regression and verification; P3 may remain only with explicit rationale.
- **R2**: re-review fixes and new diff, emphasizing counterexamples, failure injection, real chains, and performance.
- **Final**: frozen HEAD review against acceptance matrix and evidence list. Any later code change reopens the affected review scope.

## Current self-check focus

- No second scheduler/catalog/qualification/artifact authority.
- No false full coverage or exactly-once claims.
- No cross-tenant plan/ref leakage.
- No durable success when only memory-backed state exists.
- No cancelled plan resurrection.
