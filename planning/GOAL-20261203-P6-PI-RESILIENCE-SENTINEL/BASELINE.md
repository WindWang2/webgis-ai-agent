# BASELINE — GOAL-20261203-P6-PI-RESILIENCE-SENTINEL

- **Captured At**: 2026-12-03T23:45+08:00
- **Worktree**: `/home/kevin/projects/webgis/wt-p6`
- **Branch**: `zcode/p6-pi-resilience-sentinel-20261203-bf00e4a1`
- **Baseline Commit (`origin/master`)**: `bf00e4a10827bf404018dafbb5df29253c6d5b5b` (`bf00e4a10`, Merge PR #2342 from `WindWang2/fix/review-20261202-security-api`)
- **Snapshot Drift vs Prompt**: None (`origin/master` is still `bf00e4a10`).
- **Vendor Submodule Pin**: `v1.7.0` (`fb0fe823539f6d04850f6e34748c01f01f212e1f`, mode `160000`)
- **Protocol Floor**: `PI_MIN_VENDOR_TAG = "v1.5.1"` (`app/services/chat/pi_compat.py`)
- **Upstream `vendor/pi` `main`**: `5b9dd6c955b9b2d49e2884aa6cdebc44a42b16e2`, **1426 commits ahead** of `v1.7.0` (`git -C vendor/pi rev-list --count v1.7.0..main`, live measured; prompt estimated ~1038).

## `scripts/build-vendor-pi.sh` & `scripts/pi_doctor.py` Baseline

- `bash scripts/build-vendor-pi.sh`: exit `0`, bundle at `vendor/pi/packages/coding-agent/dist/bundle/rpc-entry.js` (89 files, 9.7 MiB), manifest pin `fb0fe8235`, entry sha16 `7f774daadbacff8f`.
- `.venv/bin/python scripts/pi_doctor.py`: exit `0`, 6/6 domains `PASS`, `runtime mode: native`:
  - `vendor`: `PASS` (`pin ok (v1.7.0-0-gfb0fe8235); floor v1.5.1; version 1.7.0 (entry_probe); manifest consistent; capabilities 16/16`)
  - `build`: `PASS` (`rpc entry ready (bundle); node v24.21.0; manifest consistent`)
  - `extension`: `PASS` (`loads clean; registers 2 tools`)
  - `surface`: `PASS` (`653 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=653; exposure direct=7 deferred=646`)
  - `rpc`: `PASS` (`handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled`; `modelsJsonWarning: true`)
  - `env`: `PASS` (`bridge secret resolvable; entry self-contained`)

## Baseline Tooling & Known Pre-Existing Failures on `origin/master`

1. **`gh` CLI**: `gh auth status` returns HTTP 401 (bad/expired credentials in default keyring/hosts). Open PRs #2343, #2344, #2345 were inspected via `git fetch origin refs/pull/{2343,2344,2345}/head`.
2. **Local Redis**: `localhost:6379` refuses connections (`ConnectionRefusedError [Errno 111]`); `fakeredis==2.41.0` (`TcpFakeServer` + `FakeServer`) is installed in `.venv` via `requirements-dev.txt`.
3. **Requirements Lock vs `requirements.txt`**: `requirements.txt:137` and `requirements-dev.txt:33` require `pypdf>=7.2.0` while `requirements.lock:339` locks `pypdf==7.1.1` (PR #2345 owns `requirements*`). `.venv` was installed from `requirements-dev.txt`.
4. **Ruff (`ruff check app/ tests/ main.py manage.py`)**: 28 pre-existing lint errors, **100% inside PR #2345's files**:
   - `app/core/scopes.py` (F401, F841)
   - `app/services/lakehouse/rs_cube.py` (5x E741)
   - `tests/test_r1_tools_regressions_2146_2156.py` (4x F401, F841)
   - `tests/test_r2_tools_runtime_regressions.py` (F401)
   - `tests/test_tools_residual_2152_2204_2156.py` (F841)
   - `tests/unit/lib/test_linear_unmixing.py` (F401)
   - `tests/unit/lib/test_medoid_composite.py` (F401)
   - `tests/unit/lib/test_sar_filters_v2.py` (F401)
   - `tests/unit/lib/test_sar_science_fixes_v3.py` (F401)
   - `tests/unit/lib/test_sar_v3.py` (F401)
   - `tests/unit/test_flow_product_mapspec.py` (F401)
   - `tests/unit/test_issue_2233_fabric_data_20261118.py` (4x F401)
   - `tests/unit/test_issues_2141_2143_2201_2208_20261119.py` (F401)
   - `tests/unit/test_pi_issue2215.py` (F401)
   - `tests/unit/test_signing_owner_binding.py` (F401)
   - `tests/unit/tools/test_scientific_result_size_contracts.py` (F401)
5. **Frontend ContinuationPanel path & typecheck**:
   - Actual component & test location: `frontend/components/chat/continuation-panel.tsx` and `frontend/components/chat/continuation-panel.test.tsx` (none under `frontend/components/workbench/`).
   - Baseline vitest: 3/3 passed (`continuation-panel.test.tsx`).
   - Baseline `pnpm run typecheck`:
     - `tsc --noEmit`: 3 pre-existing errors in `e2e/journeys/j28-query-views.journey.ts:26,31,32` (`mapspec`, `_cartographic_mutation_revision` missing on `world.mapState.map_state` type).
     - `tsc -p tsconfig.test.json --noEmit`: 10 pre-existing errors in 6 unrelated test files (`components/chat/generated-files-panel.test.tsx:40`, `components/workbench/print-layout-panel.test.tsx:90`, `lib/api/generated-files.test.ts:42,59,60`, `lib/cartography/frame-observation.test.ts:68`, `lib/interaction/outbox.test.ts:159`, `lib/print-layout/api.test.ts:57,69`).
     - Zero errors in `components/chat/continuation-panel*`.
6. **Backend Continuation/Compaction/API Drift Baseline**:
   - 87 passed across `test_pi_continuation_checkpoint.py`, `test_pi_continuation_revalidation.py`, `test_pi_compaction_continuity.py`, `test_pi_continuation_tools.py`, `test_pi_event_mapper.py`, `test_session_runtime_view.py`, `test_api_docs_drift.py`.
   - `test_api_compatibility.py::test_snapshot_matches_and_no_breaking_changes` had 0 semantic `diff_openapi` changes, differing only on `"format": "binary"` emitted by `fastapi==0.165.1` (vs locked `0.162.0`).
