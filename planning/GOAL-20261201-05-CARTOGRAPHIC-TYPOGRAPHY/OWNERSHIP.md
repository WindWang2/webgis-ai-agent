# Ownership and shared-file whitelist

## This line owns

- Measured typography/font identity primitives in the existing cartography typography seam.
- Existing label layout/collision/obstacle integration where text metrics or publication semantics are incomplete.
- Existing text component styles, template typography profiles and their generated catalogs.
- Cross-format text/measurement adapters and local quality diagnostics.
- Typography-specific tests, synthetic fixtures, oracle evidence and documentation.

## Reused, not owned

- MapSpec schema/lifecycle/CAS/checkpoint store (minimal additive fields only after proof).
- ToolRegistry/ToolDispatchService/PiBridge (minimal existing-tool wiring only).
- PublicationIR, render worker, artifact ledger, file delivery.
- Acceptance/remediation engines (register new diagnostics through existing extension points).
- Print-layout direct-editing gestures and #2315 UI state.
- #2314 attribute table, algorithms, data readiness and map renderer internals.

## Shared-file policy

Before editing any shared/generated file: fetch/review current diff, inspect concurrent branches, keep the change minimal, regenerate with the repository script, and rerun its contract tests. No CI workflow edits to bypass gates. No vendor/pi edits.

## Subagents

Maximum three; no grandchildren. A: domain/contract research and later isolated implementation. B: real frontend/backend tests/performance and later isolated implementation. C: independent read-only reviewer after implementation and again at frozen HEAD. Main agent integrates shared wiring and owns PR/planning.
