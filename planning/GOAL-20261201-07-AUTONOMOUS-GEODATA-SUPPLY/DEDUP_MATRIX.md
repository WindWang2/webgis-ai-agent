# DEDUP_MATRIX

Legend: `existing` = do not rebuild; `partial` = deepen; `missing` = add smallest authoritative extension; `blocked` = external constraint.

| WP | Status | Reuse / gap | Acceptance direction |
|---|---|---|---|
| WP01 | completed | #2286 chain and 107-test baseline exist | clean baseline + ≥3 reproduced gaps |
| WP02 | completed | TDR-v1/DATA_ROLES/task scope exist | additive requirement revision/parent and method projection; no new role vocabulary |
| WP03 | completed | DataCatalog + data_fabric retrieval exist | stable candidate identity, bounded variants, evidence-separated ranking |
| WP04 | completed | source registry/adapters/qualification + QueryEvidence exist | additive capability/fetch evidence; WFS/STAC real materialization chains with independent count/SHA-256 verification |
| WP05 | completed | SupplyPlanner/coverage/confirmation exist | typed plan diff, overlap-aware completeness, substantive switch confirmation |
| WP06 | completed | durable jobs/session store/locks exist; SessionStore plan authority retained | durable job binding + heartbeat/reconcile/crash-window + real two-process/restart evidence (fake Redis TCP disclosed) |
| WP07 | completed | QuerySpec/materialization/streaming exist | bounded cursor/offset pagination, CAS checkpoints, orphan-page recovery, version drift/disclosure, row/byte/vertex/page/deadline budgets, cancellation cleanup |
| WP08 | completed | refs/provenance/analysis chain exist | typed gaps, verified parent receipts, readiness projections, ready-only workflow binding, bounded one-generation/four-role repair |
| WP09 | completed | task-supply-panel and data-sources components exist | scope preview, candidate evidence, plan diff, repair/analysis-return state, Chromium mock-mode browser journey |
| WP10 | completed | task_data_supply_tools/registry/dispatcher/Pi ABI exist | real vendored Pi + controlled provider stub + real dispatcher/service journey; vendor source untouched |
| WP11 | completed | auth/egress/governor/locks exist | threat matrix + deterministic security/concurrency/fault/perf evidence with P50/P95/bytes/memory |
| WP12 | pending | all prior evidence | SUP-A–SUP-I, docs, independent review, PR |

## Non-goals / ownership

- No new ToolRegistry, DataCatalog, retrieval engine, qualification engine, scheduler, artifact ledger, MapSpec, or renderer.
- No attribute-table/field-operation changes (#2314).
- No Pi vendor/gitlink changes (01 line).
- No generic analysis semantics, fusion, prediction, file-delivery, cartography, multi-view, or model-authoring changes.
