# DECISIONS

- D1: Work only in the new sibling worktree branched from fetched `origin/master`; preserve the dirty host worktree.
- D2: Reuse ModelDocument, SkillContract, PackageRegistry, WorkflowRuntimeService, ToolDispatchService, and refs/provenance. No parallel runtime or asset format.
- D3: A successful trace is evidence, not a plan. Execution order alone never creates a data edge.
- D4: Preview is read-only and returns typed findings. Saving creates only a CAS draft; it never executes or publishes.
- D5: Draft validation must use the existing runtime through a minimal isolated adapter if published-only resolution blocks it.
- D6: Verification is leveled: static, original-input replay, transfer. Missing same-version data is `unavailable`, never a pass.
- D7: Evidence is bound to exact scientific/document fingerprints. Layout-only edits preserve evidence; scientific edits invalidate affected evidence.
- D8: Existing strict skill induction remains unchanged. Model promotion cannot relax its satisfaction/completeness gate.
- D9: Unknown/unsupported/digest-only evidence fails closed with diagnostics; stable subgraphs require explicit narrowed scope and revalidation.
- D10: No real user data, secrets, paid provider, or production service is required; use synthetic fixtures and controlled provider stubs.
- D11: The user explicitly approved the two-line CRLF tolerance fix in the project-owned WebGIS Pi adapter. It does not modify vendor/pi, host, codemode, or capability-epoch internals.
- D12: Private source/validation bindings live in nullable `ModelDraft.evidence_json` (migration 0113). Portable `ModelDocument.evidence` contains only bounded audit anchors and is stripped on export.
- D13: The current ModelDocument contract has one input port per executable node. Promotion fails closed with `FAN_IN_UNSUPPORTED` rather than pretending multi-ref flattening is typed fan-in.
- D14: Only authoritative dispatch status `ok` is admissible. `repeated`, `issued`, cancelled/failed/unknown statuses, truncation, degradation, incomplete chains, and artifact-count mismatch fail closed.
- D15: Publication and discovery re-check source trace/artifact/registry anchors and validation input/output anchors. Missing or changed evidence is stale/unverifiable, never a pass.
- D16: Validation package privacy requires both the reserved prefix and an explicit marker; generated IDs hash slug plus document fingerprint. Failed validation instances are terminal tombstones.
- D17: Package registry identity is project-scoped. Instantiation without an explicit version resolves the draft's exact publication pointer, never another project's newer package.
- D18: Every trace-create path requires the reviewed `trace_digest:model_fingerprint`; frontend stale responses cannot restore a invalidated confirmation.
