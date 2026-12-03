# PLAN

## Objective

Close the real gap between task data requirements and legally usable, recoverable data supply without duplicating existing catalog, qualification, execution, job, artifact, or Pi authorities.

## Phases

1. **Baseline & red tests (WP01)**
   - Trace UI/REST/tool/service/materialization/ref chain.
   - Reproduce: plan loss across store instances/restart; missing plan serialization; cross-worker duplicate execution.
2. **Durable supply core (WP06, then WP05/WP07)**
   - Versioned plan document serialization.
   - SessionStore-backed plan repository with bounded aliases and honest memory-mode disclosure.
   - Existing session lock for cross-worker claim; per-step receipts and idempotency fingerprints.
   - Cancel/resume/status through existing REST/tools/UI.
3. **Requirement & discovery deepening (WP02/WP03/WP04)**
   - Additive revision/parent invalidation.
   - Stable candidate identity and evidence-separated ranking.
   - Capability/fetched evidence and real pagination/materialization contracts.
4. **Dynamic supply & surfaces (WP08/WP09/WP10)**
   - Bounded typed-gap repair.
   - Existing panel and tools consume the same durable service.
   - Real browser and Pi vendor/stub journeys.
5. **Hardening & delivery (WP11/WP12)**
   - Security/concurrency/performance/fault tests.
   - SUP-A–SUP-I evidence, docs, independent R1/Fix/R2/final review.
   - Final dedup, local gates, commit/push/PR without waiting for CI.

## Immediate next step

Complete WP12 with SUP-A–SUP-I acceptance evidence, generated contract/docs checks, independent R1→fix→R2→final review, local gates, and the owned-branch PR; do not wait for online CI or auto-merge.

## Completion rule

A WP is complete only with product behavior, focused regression, real-path evidence where required, and review findings resolved or explicitly disclosed. Documentation or token volume alone is not completion.
