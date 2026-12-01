# Progress ledger

| Round | Change | Verification | Result | Next |
|---|---|---|---|---|
| 1 | Verified remote/default/worktrees/auth; fetched master; created isolated branch/worktree; read constraints and ADRs; initialized correct Pi pin; created planning evidence | `git fetch origin --prune` exit 0; master `bdda4a03c`; branch/worktree status clean; Pi `fb0fe8235`; #2314 only open draft | pass | Complete source/test and PR dedup inventory |
| 1e | Submodule init initially ran in primary worktree due non-persistent cwd | Primary tracked state untouched; correct worktree explicitly initialized afterward; recorded in BASELINE | corrected | Always use absolute paths / `git -C` |
| 2 | Installed isolated Python 3.12/frontend dependencies; attempted untouched-base `ci-local.sh --fast` | CI-constrained install blocked by stale pypdf lock; unlocked dev install succeeded. Fast gate reaches Ruff 0.16.8 and exits 1 on 26 pre-existing findings in unrelated lakehouse/test files (5 E741, 19 F401, 2 F841) | baseline red recorded | Run remaining gates separately; do not modify unrelated files |
| 3 | Continued untouched-base gates individually | mypy exits 1: existing `app/core/tenancy.py:149` missing annotation; debt ratchet exits 1 with existing broad drift (frontend any 446>403 plus unrelated categories); eslint exits 1 at `frontend/lib/cartographic-assets/rasterize.test.ts:45` no-this-alias | baseline red recorded | Complete typecheck/Vitest baseline and focused cartography baseline |
| 4 | Completed read-only PR/font/export inventories; verified font hashes; selected non-duplicative design-spec→print-layout bridge | Two independent inventories converged on invalid font probe signature, invalid `set_typography` payload and dropped `layout_ops`; #2314 forbidden list recorded | pass | Red tests → implementation |
| 5 | Repaired design-spec preview and real print-layout dry-run/apply/CAS bridge; added explicit component ids and `font_id`/`size_pt` mapping | Red: 3 targeted failures reproduced. Green: 3 targeted tests; 114 design-spec/G34 regression tests; changed-file Ruff and `git diff --check` pass | pass | Commit slice, then font-aware map-label metrics |

## Errors / blockers

- CI-equivalent Python install failed on the untouched baseline: `requirements-dev.txt` requires `pypdf>=7.2.0`, while `requirements.lock` pins `pypdf==7.1.1`; uv exits 1 with “No solution found”. This is a pre-existing lock inconsistency, not caused by this line. For local development only, installed `requirements-dev.txt` without the stale constraint; final reporting must disclose this and re-check whether upstream fixes it.
- Frontend `pnpm install --frozen-lockfile` completed exit 0 in this worktree.
- Independent PR and font/export inventories are running read-only.
- No implementation tests or builds have been run yet; no capability is claimed complete.
