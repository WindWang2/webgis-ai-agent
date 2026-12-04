# BASELINE — GOAL-20261201-08

- Track: `08-GIS-TASK-TO-MODEL-EVOLUTION`
- Branch: `zcode/goal-gis-task-to-model-evolution-20261201-20261201T162334Z`
- Worktree: `C:/Users/wangj.KEVIN/projects/webgis-worktrees/goal-gis-task-to-model-evolution-20261201-20261201T162334Z`
- Remote/default branch verified: `WindWang2/webgis-ai-agent`, `master`
- BASE: `origin/master = bdda4a03cf8b36a0ab260bb83ac9573dc59d0096` (after `git fetch origin --prune`)
- Pi pin: `vendor/pi = fb0fe823539f6d04850f6e34748c01f01f212e1f` (`v1.7.0`); initialized locally, pin unchanged.
- Initial host worktree `master` was behind origin by 626 commits and had extensive unrelated staged/unstaged changes. It was not modified, stash/reset/clean were not used.

## PR / branch reconnaissance

- Open PRs: only #2314 (attribute workbench). Its file list has no model-authoring, skill-induction, workflow-runtime, Model Builder, or turn-journal ownership. Attribute-table paths are avoided.
- Merged relevant PRs read: #2312 (batch parent/child runtime), #2313 (PackageRegistry deprecate + capability epoch), #2301 (Pi continuation evidence), #2315 (cartography direct authoring). #2277 metadata read hit one TLS timeout and must be retried before final reconciliation.
- Other active local lines at baseline: autonomous geodata supply had no commits yet; contextual map comparison had planning-only commits. Neither owns this line's core files.
- No duplicate open task-to-model promotion PR found. Existing #2277 model authoring and ADR-0191 induction are reused, not reimplemented.

## Existing capability anchors

- ReplayTrace: `app/lib/harness/replay/schema.py:ReplayTrace`, `_tool_calls_from_chain`.
- Strict induction gate: `app/services/gis_skills/induction/trace_analyzer.py:analyze_trace`.
- ModelDocument/CAS/compile/publish: `app/schemas/model_authoring_schema.py`, `app/services/model_authoring/{store,service,compile,validate,imports}.py`.
- Runtime/package authority: `app/services/workflow_runtime/**`, `app/services/gis_harness/workflow_v4/package.py`.
- Existing tests: `tests/unit/model_authoring/**`, `tests/unit/test_skill_induction.py`, workflow runtime/package/deprecation suites.

## Initial gap hypothesis (to verify)

The current induction path derives procedural order from trace order. Model imports accept project workflows, SessionPlan rows, and templates, but not an authorized successful trace with proof-backed producer/consumer ref edges. The minimum product slice is an evidence-bound preview/draft adapter over existing ModelDocument and runtime, not a new model format or executor.
