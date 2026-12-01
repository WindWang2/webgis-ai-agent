# BASELINE — GOAL-20261201-05

## Live repository state

- Verified: 2026-12-02 local / 2026-12-01 UTC.
- Remote: `https://github.com/WindWang2/webgis-ai-agent.git`; default branch `master`.
- `git fetch origin --prune` succeeded; `origin/master = bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`.
- Baseline commit: `bdda4a03c Merge pull request #2315 ...`.
- Branch: `zcode/goal-cartographic-typography-20261201-20261201T170702Z`.
- Worktree: `/home/kevin/projects/webgis/webgis-cartographic-typography-20261201T170702Z`.
- Vendor pin: `vendor/pi = fb0fe823539f6d04850f6e34748c01f01f212e1f` (`v0.0.2-8750-gfb0fe8235`); non-01 line will not modify vendor.
- GitHub auth: available as `WindWang2`.
- Open PR snapshot: #2314 only, draft, attribute-table workbench. Its files are forbidden to this line.
- Relevant merged snapshot includes #2302 (acceptance/remediation), #2315 (direct paper authoring), #2295 (evidence-bound acceptance), #2294 (publication), #2274 (multiscale), #2278 (design series). Detailed diff/review evidence is tracked in `DEDUP_MATRIX.md`.

## Constraints read

- `CLAUDE.md`: route matching skills; never wait for CI.
- `PROJECT.md`, `CONTEXT.md`: Next.js 16 / React 19 / MapLibre; MapSpec desired-state authority, mutation/CAS, ToolRegistry/ToolDispatchService, publication/artifact and acceptance boundaries.
- `frontend/AGENTS.md` → `frontend/CLAUDE.md`: read installed Next.js docs before frontend framework changes.
- `scripts/ci-local.sh`: `--fast` covers ruff, mypy, debt/dependency bounds, eslint, dual typecheck, Vitest, selected contracts/import/skills gates; full lane adds build, backend, perf and cartography smoke.
- `scripts/quality_gate_local.sh`: cartography coverage, browser golden (unless explicitly skipped), ratchet and trend.
- ADRs read: 0154, 0164, 0283, 0289; `docs/cartographic-closed-loop.md`.
- Existing `planning/` and `.goal-loop-ledger.md` inspected; the shared root ledger is not modified by this line. This directory is the task ledger.

## Architecture red lines

- Reuse MapSpec, existing mutation/CAS/locks, PublicationIR, renderer/compiler, ToolRegistry/dispatch, acceptance/remediation and artifact ledger.
- No new renderer, MapSpec, task scheduler, font registry authority, template library, acceptance engine or direct database/file mutation path.
- No attribute-table, direct-editing gesture, Pi-host, file-delivery, map-renderer or algorithm/data-readiness ownership.
- No production data/secrets/paid providers. Use synthetic fixtures and local controlled providers.
- Builds capped at four jobs; tests serial unless a lane explicitly supports bounded workers.

## Incident / deviation

- A submodule init command was initially issued without an explicit worktree path and initialized the pre-existing untracked `vendor/pi` directory in the primary worktree at its older checkout. No tracked files, branches or commits there were changed. No cleanup/reset was attempted. The correct new worktree was then initialized explicitly at the baseline pin. All later commands use absolute paths or `git -C`.

## Initial capability status (pending source/test confirmation)

| WP | Status | Evidence / next proof |
|---|---|---|
| WP01 | in progress | Runtime chain inventory and real baseline artifacts pending |
| WP02 | partial | Bundled Noto subset exists per task; identity/coverage/metrics still to verify |
| WP03 | partial/deepen | Shared `label_typography.py` exists; real Unicode wrapping/metrics tests pending |
| WP04 | partial/deepen | LabelPlan/engine/authoring/obstacles exist; measured placement and hidden-layer behavior pending |
| WP05 | partial/deepening | Existing component/template contracts; broken design-spec→print-layout typography bridge found and repaired with red/green tests; profiles/catalog still pending |
| WP06 | partial | SVG/PDF/PNG paths exist; independent output parity evidence pending |
| WP07 | partial/deepening | Existing authoring/CAS; design-spec dry-run/apply now reaches real print-layout CAS; UI/Agent inspect and conflict journey pending |
| WP08 | partial | Existing acceptance/remediation; measured text findings pending |
| WP09 | missing evidence | Seven real journeys pending |
| WP10 | missing evidence | Independent oracle, perf and adversarial suite pending |
| WP11 | pending | Contract/docs/assets/compatibility evidence pending |
| WP12 | pending | Final audit, independent review and PR pending |
