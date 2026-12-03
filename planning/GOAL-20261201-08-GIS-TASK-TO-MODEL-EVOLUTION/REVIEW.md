# REVIEW

## R1 — independent read-only review

Reviewer: slot C (`review` subagent, no child agents). Review covered the full uncommitted diff, real dispatcher/Pi paths, migrations, auth boundaries, publication, discovery, and test blind spots.

Findings: 2 P0, 7 P1, 8 P2. All were fixed with regression evidence:

- P0 publication bypass: immutable trace source, private document anchors, receipt/model/package fingerprint binding.
- P0 Pi session override: only bridge-verified `ToolExecutionContext.session_id` is accepted; mismatches fail closed.
- P1 validation package isolation: private `umodel_validation_*` registry namespace, generic publish/resolve/list/run denial, org quota admission.
- P1 registry digest authority: recorder and promotion now bind capability and tool registry digests separately.
- P1 artifact counter: removed non-production count gate; per-call ref/lineage validation remains.
- P1 no-ID result ambiguity: production emits call IDs; repeated same-name no-ID results remain issued/ambiguous.
- P1 replay labels: original replay requires exact source parameter/content identity; transfer must differ.
- P1 discovery pointer: exact published version resolution and compiled fingerprint match; deprecated/unpublished edits are rejected.
- P1 shape-only evidence: exact content/profile-digest identity plus revision required.
- P2 downgrade data loss: 0113 preflights trace rows before dropping evidence.
- P2 field finding crash: bounded `param` field added to `PromotionFinding`.
- P2 CAS/binding errors: mapped to typed 409/422 responses.
- P2 import provenance: trace imports downgrade to manual/import and clear evidence.
- P2 diff semantics: canonical fingerprint, provenance, metadata, and layout-only classification aligned.
- P2 frontend confirmation: input changes invalidate preview/confirmation; save carries reviewed preview digest.
- P2 recorder proof: added real `collect_turn` journey with `work.artifacts=0`.

R1 commands and limitations are retained in the reviewer transcript. No Postgres instance was available; migration execution was SQLite-only.

## R2 — independent re-read and remediation

Reviewer: slot C (`review` subagent, no child agents), follow-up on the same independent reviewer lane.

Findings: no remaining P0; 2 P1 and 9 P2/P3. All were fixed with regression evidence:

- P1 multi-call evidence loss: dispatch now emits `TOOL_RESULTS` per call with authoritative `call_id` and `geojson_ref`; Pi post-dispatch avoids duplicate result records.
- P1 incomplete-chain admission: mandatory intent/call/result/verdict stages and per-call result coverage are required; positive-only numeric coverage is insufficient.
- P2 validation namespace collision: privacy requires both the reserved prefix and explicit `__validation__` marker; generated IDs use a fixed-length SHA-256 digest.
- P2 validation lifecycle: org-wide execution lock removed; failed validation instances are terminally tombstoned; private deterministic packages remain non-publishable.
- P2 immutable-source REST contract: `SOURCE_IMMUTABLE` maps to typed HTTP 409.
- P2 shape-only preview: exact content/profile identity plus revision is required before confirmation.
- P2 prior-turn artifacts: current outputs come only from this trace's result refs; prior-turn artifacts become external inputs.
- P2 preview confirmation: every REST/Pi create path requires the reviewed `trace_digest:model_fingerprint`.
- P2 cross-project instantiation: draft publication pointer is resolved exactly; package registry identity is project-scoped via migration 0114.
- P2 receipt relabelling: validation level, model fingerprint, package ID and package fingerprint are bound to the private receipt.
- P2 long-slug collision: validation package IDs hash slug plus full document fingerprint.
- P2 frontend race: stale preview responses cannot restore confirmation after input changes.
- P2 diff semantics: node order, metadata, provenance and canonical fingerprint changes invalidate evidence; only layout is layout-only.
- P2 legacy result identity: repeated same-name results without call IDs remain issued/ambiguous and fail closed.

R2 commands and limitations are retained in the reviewer transcript. The final frozen diff was re-verified by the author after R2; a fourth independent agent was not spawned because the user capped subagents at three.

## Final verification

- Broad backend/workflow/extension regression: 744 passed, 63 warnings.
- Trace promotion unit suite: 39 passed, 15 warnings.
- Real dispatcher + production recorder journeys: 2 passed, 21 warnings.
- Real Pi deferred discovery/reuse journey: 1 passed, 18 warnings.
- Fresh-head Model Builder journey: 1 passed, 15 warnings.
- Frontend selected suites: 94 passed; targeted ESLint clean.
- Migration upgrade/downgrade/upgrade through head 0114: PASS (SQLite; no Postgres instance available).
- `git diff --check` and targeted Ruff: PASS.
