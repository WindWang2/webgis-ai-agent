# BASELINE — GOAL-20261201-07

## Runtime baseline

- Verified remote: `origin` = `https://github.com/WindWang2/webgis-ai-agent.git`
- Default branch: `master` (`gh repo view` and `origin/HEAD` agree)
- `origin/master` at start: `bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`
- Branch: `zcode/goal-autonomous-geodata-supply-20261201-20261201T161220Z`
- Worktree: `C:/Users/wangj.KEVIN/projects/webgis-worktrees/goal-autonomous-geodata-supply-20261201-20261201T161220Z`
- Pi gitlink: `fb0fe823539f6d04850f6e34748c01f01f212e1f` (`v1.7.0`), submodule initialized in this worktree only
- Initial host worktree was dirty with unrelated changes; it was not modified, stashed, reset, or cleaned.

## PR / dedup evidence

- Open PRs at start: only #2314 (attribute workbench, draft). Its file list overlaps `frontend/components/sidebar/data-sources-tab.tsx`; this line will not touch attribute-table/field-operation ownership.
- Relevant merged PRs read: #2286 (task data coverage/supply baseline), #2301 (Pi continuity), #2303 (query views), #2304 (raster cube), #2311 (generated files), #2312 (batch production), #2313 (Pi capability epoch), #2315 (cartography direct authoring).
- #2286 already delivers TDR-v1, four-layer coverage, bounded candidate discovery, supply planning, REST/tools/UI, local/fabric materialization, tenant checks, and in-process idempotency. It must be deepened, not reimplemented.

## Existing capability map (first-hand source)

| Area | Evidence | Assessment |
|---|---|---|
| Requirement contract | `app/services/task_data_supply/requirement.py:TaskDataRequirement/RoleDemand/TaskScope` | existing; revision is `requirement_id`, but no parent/revision invalidation projection |
| Coverage | `coverage.py:evaluate_task_coverage` | existing; declared/metadata/actual/feature completeness separated |
| Discovery | `discovery.py:discover_task_candidates/entry_to_candidate` | partial; DataCatalog projection exists, stable identity/evidence ranking and bounded query variants missing |
| Plan | `supply_plan.py:build_supply_plan/SupplyPlanner` | existing; alternatives/confirmation/budget/step fingerprints exist; durable plan state missing |
| Execution | `execution.py:execute_plan_steps/_execute_step` | partial; real materialization bridge exists; only object-local `in_flight`, no restart/cross-worker lease or durable receipt |
| Store | `discovery.py:TaskSupplyStore` | missing durability; per-session in-process LRU only |
| REST/tools/UI | `app/api/routes/task_data_supply.py`, `app/tools/task_data_supply_tools.py`, `frontend/components/sidebar/data-sources/task-supply-panel.tsx` | existing shared service entry; cancellation/resume and durable status missing |
| Durable authority | `app/services/jobs/store.py`, `app/services/session_data_protocol.py`, `app/services/distributed_lock.py` | reusable; no second scheduler needed |

## Baseline validation

- `python -m pytest tests/unit/task_data_supply --no-cov -q` → **107 passed**, 2 warnings, exit 0.
- No code changes before this baseline.

## Initial risks

- Existing plan IDs are deterministic but historical in-memory plans cannot be recovered after restart; new durable records must fail honestly when absent.
- `AnalysisTask.parameters` is redacted/truncated to 8 KiB and is not a faithful plan serialization channel.
- SessionStore already provides session-scoped refs/aliases with Redis or memory adapters; it is the smallest compatible persistence authority for plan documents, while durable jobs remain execution authority.
- Cross-worker safety requires the existing Redis session lock with fail-closed behavior when Redis is configured; object-local flags are insufficient.
