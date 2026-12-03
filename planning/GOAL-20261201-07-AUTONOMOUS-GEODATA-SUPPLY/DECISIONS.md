# DECISIONS

## D1 — Persist plan documents in SessionStore, not a new table

- Existing SessionStore is the session-scoped state authority and has Redis/memory adapters, aliases, revisions, and lifecycle integration.
- `AnalysisTask.parameters` is explicitly a redacted/truncated display summary (8 KiB), so it cannot faithfully hold a plan.
- Durable jobs remain the execution/cancellation authority; the supply plan is domain state bound to a session.
- Memory mode remains supported for local/tests but must be disclosed as non-durable; configured Redis failures must not silently claim cross-restart safety.

## D2 — Keep one supply planner and one execution service

- Extend `SupplyPlan`/`SupplyPlanner` and `execute_plan_steps`; do not add a second workflow engine.
- Execution claims use the existing distributed session lock with fail-closed behavior when Redis is configured.

## D3 — Additive versioned serialization

- Plan persistence uses `task-supply-plan-v1` with bounded requirement/step payloads.
- Unknown future versions fail typed rather than being partially interpreted.
- Historical in-memory plans are not recoverable and return not-found after restart.

## D4 — Evidence before ranking

- Match score, coverage, qualification, temporal fit, reliability, and cost remain separate fields.
- No single score may promote an unqualified or display-only candidate into numeric use.

## D5 — Substantive source changes require new consent

- Technical retry within the same authorized source/revision/query may be automatic within budget.
- Version/time/resolution/coverage/license/cost changes require a new plan revision and explicit choice.

## D6 — Pagination completeness is explicit; budget stops are partial

- Extend the existing QuerySpec/materialization path; do not add a second retrieval engine.
- SessionStore checkpoint refs hold resumable page progress; page refs are verified by count and SHA-256 before adoption.
- Cursor pages follow `next_cursor`; offset pages advance by the actual remote window. WFS 1.0 expanded `offset + limit` requests are preflighted against the row budget.
- Row, byte, vertex, page, and deadline stops return truthful partial materializations with `pagination_complete=False`; they never become full-coverage claims.
- Strong dataset-version identity changes fail closed. Missing strong versions are disclosed as unverified cross-page snapshot consistency.
- Cooperative cancellation, `asyncio.CancelledError`, and handled failures clean temporary checkpoint/page refs; hard crashes leave verified recovery state.

## D7 — Durable jobs execute; SessionStore plans remain authoritative

- `AnalysisTask`/`DurableJobStore` own claim, heartbeat, cancellation, retry attempt, and terminal fencing.
- Worker parameters carry identifiers only; the plan is reloaded from `TaskSupplyStore`.
- Authorization is revalidated against the current `Conversation` before resume.
- Cancelled plans are terminal; late receipts may remain visible but cannot replace cancelled state.

## D8 — Crash recovery adopts only independently verified refs

- GeoJSON materializations carry the task-supply dedup key in metadata and a best-effort alias.
- Recovery recomputes feature fingerprint and count from the stored SessionStore ref before adopting it.
- A mismatch is rejected and the normal execute path remains responsible for a new fetch.
- This is scoped idempotency, not a global exactly-once or full-coverage claim.

## D9 — Supply return preserves partial truth; repair is bounded

- Parent receipts are ordinary SessionStore refs, not a second receipt authority.
- `supply_ready`, `analysis_ready`, and `partial_ready` are separate projections; partial or unqualified refs never become analysis-ready.
- Typed gaps use closed reason codes for missing/dead refs, failed verification, failed/partial steps, accepted gaps, and numeric qualification.
- Ready roles may bind through the existing workflow runtime node CAS path; partial roles remain visible but unbound.
- Automatic repair is limited to one generation and four roles, links the parent plan/receipt, and reuses only live compatible refs.

## D10 — Pi consumes the existing registry/dispatcher; vendor source stays untouched

- Task-supply Agent tools remain registered in the canonical `ToolRegistry` and execute through the existing Pi extension → callback → `ToolDispatchService` path.
- The real-vendor journey uses a controlled OpenAI-compatible provider stub, real vendored Pi RPC host, real Python API/dispatcher, real SessionStore ref, and a persisted supply plan.
- For local evidence only, Pi was built in a temporary copy and selected with `PI_VENDOR_DIR`; `vendor/pi` source and gitlink were not modified.
- Browser/API fixture evidence and real-vendor evidence are reported separately; neither is described as live external-provider evidence.
