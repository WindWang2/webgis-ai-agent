# DECISIONS — GOAL-20261203-P6-PI-RESILIENCE-SENTINEL

## D1. WP1 Cross-Process SessionStore Audit & Replay Architecture
- **Checkpoint Alias & Signature**:
  - Alias: `CHECKPOINT_ALIAS = "continuation-checkpoint:latest"` (`CHECKPOINT_PREFIX = "continuation"`, `CHECKPOINT_SCHEMA = "gis.continuation_checkpoint.v1"`), defined in `app/services/chat/continuation_checkpoint.py:36-39`.
  - Signature: `async def revalidate_continuation(session_id: str, *, store: Any = None) -> Dict[str, Any]` (`continuation_checkpoint.py:628-632`).
- **Store Backends Audited**:
  - `MemorySessionStore` (`app/services/session_data.py:226`): process-local `OrderedDict` dicts; cannot share across processes.
  - `RedisSessionDataManager` (`app/services/session_data_redis.py:96`, exported via `session_data_manager` when `USE_REDIS=true`): real cross-process backend using Redis hashes/strings/sorted-sets (`WATCH/MULTI/EXEC` pipelines) plus a 2s per-process L1 `map_state` cache (`L1_TTL_SECONDS = 2.0`) invalidated by `invalidate_local_cache(session_id)`.
  - `MapSpecStore` (`app/services/mapspec/store.py:174`): persists `mapspec.json` + `.fp`/`.rev` sidecars under `MAPSPEC_STORAGE_DIR` (or `DATA_DIR/.webgis-agent`) AND writes `session_data_manager` `map_state`.
  - Local environment has no live Redis server on `localhost:6379`, but `fakeredis[lua]>=2.41.0` (`fakeredis.TcpFakeServer`) is in `requirements-dev.txt` and already used by `tests/integration/test_pi_composition_journeys.py:368` and `test_pi_g29_runtime_interaction_journeys.py:320` for real multi-process RESP2 TCP sharing.
- **Two Real Gaps Found During Audit**:
  1. `continuation_checkpoint.py:543` called `session_data_manager.has(session_id, ref)`, which does NOT exist on `MemorySessionStore` or `RedisSessionDataManager` (their canonical method is `async def ref_exists(session_id, ref_id) -> bool`). Fix: prefer `has` if present (preserving existing unit-test monkeypatches), otherwise `await session_data_manager.ref_exists(session_id, ref)`.
  2. `revalidate_continuation` did not call `invalidate_local_cache(session_id)` before `_mapspec_facts(session_id)`, meaning a live second worker process with a warm 2s L1 cache could miss a cross-process MapSpec revision bump. Fix: call `invalidate_local_cache(session_id)` on `session_data_manager` (best-effort `getattr`) before `_mapspec_facts(session_id)` in `revalidate_continuation`.
- **Test Strategy**:
  - `tests/integration/test_continuation_cross_process.py`: connects to reachable real Redis (`REDIS_URL` / `TEST_REDIS_URL`) or starts `fakeredis.TcpFakeServer(("127.0.0.1", 0))` (explicit `pytest.skip` if neither Redis nor `fakeredis.TcpFakeServer` is available); spawns Process A and persistent Process B via `subprocess` (`sys.executable`) in the same worktree sharing the same Redis URL + `MAPSPEC_STORAGE_DIR`; verifies A writes checkpoint -> B `revalidate_continuation` returns `map_verdict == "unchanged"` -> A bumps MapSpec revision -> B immediately returns `map_verdict == "rebind_required"` without sleeping, with explicit timeouts and clean termination.
  - `tests/integration/test_continuation_real_provider.py`: gated on `PI_REAL_PROVIDER_JOURNEY=1` AND valid real `LLM_API_KEY` + `node` + built vendor entry; otherwise explicitly `pytest.skip` and recorded honestly as `not_run` in PR body.

## D2. WP2 Compaction Typed Fact Block (Closed Vocabulary, Backward-Compatible)
- **Current State Audited**:
  - `pi_event_mapper._handle_compaction_end` (`app/services/chat/pi_event_mapper.py:555`) delegates to `continuation_checkpoint.extract_compaction_facts`.
  - Existing unit test `tests/unit/test_pi_compaction_continuity.py:65-72` asserts `facts["tokens_before"] is None` and `facts["estimated_tokens_after"] is None` on failed compaction (`_COMPACT_END_FAILED`), and `test_pi_event_mapper.py:247` asserts `'"ok": false'` and `'"tokens_before": 9000'`.
- **Design**:
  - In `app/services/chat/pi_event_mapper.py`, define the canonical closed-vocabulary constants and pure builder `build_compaction_fact_block(event: Any) -> Optional[Dict[str, Any]]`:
    - `COMPACTION_UNKNOWN = "unknown"`
    - `COMPACTION_STATUSES = frozenset({"completed", "aborted", "failed", "unknown"})`
    - `COMPACTION_REASONS = frozenset({"threshold", "manual", "overflow", "unknown"})`
    - `COMPACTION_FACT_FIELDS = ("status", "reason", "tokens_before", "estimated_tokens_after", "first_kept_entry_id", "context_shape_changed")`
    - Extracts `result.tokensBefore` (non-bool int >= 0 else `"unknown"`), `result.estimatedTokensAfter` (non-bool int >= 0 else `"unknown"`), `result.firstKeptEntryId` (bounded string `[:64]` else `"unknown"`).
    - Never reads or includes `result.summary` (ADR-0288 W09).
    - `context_shape_changed = (status == "completed")`: `False` when failed or aborted.
  - `continuation_checkpoint.extract_compaction_facts(event)` calls `build_compaction_fact_block(event)` (single source of truth, zero duplicate parsing), keeps top-level `ok`, `tokens_before` (`int | None`), `estimated_tokens_after` (`int | None`), `first_kept_entry_id` (`str | None`), `aborted`, `will_retry`, optional `error` for full backward compatibility with `test_pi_compaction_continuity.py`, normalizes `reason` to closed vocabulary, and embeds `"typed_facts": fact_block`!
  - Because `extract_compaction_facts` feeds BOTH `pi_event_mapper._handle_compaction_end` (SSE `compaction` payload) AND `observe_compaction_event` -> `continuation_checkpoint["compaction"]` -> `inspect_continuation()` -> `GET /chat/sessions/{id}/runtime` `continuation["compaction"]`, the exact closed-vocabulary `typed_facts` block flows uniformly across all 3 surfaces.
  - `SessionRuntimeResponse.continuation` stays `Dict[str, Any]`, so `openapi.json` and `docs/api-docs.md` have zero schema change (no overlap with PR #2343).
  - `_drain_stale_events` and its existing tests are completely untouched.

## D3. WP3 ContinuationPanel Vitest Location & Coverage
- Component lives at `frontend/components/chat/continuation-panel.tsx` and its existing test file is `frontend/components/chat/continuation-panel.test.tsx` (none under `frontend/components/workbench/`).
- Extend `frontend/components/chat/continuation-panel.test.tsx` to cover:
  1. All 4 task-position states (`completed`, `pending`, `needs_revalidation`, `unrecoverable`) in both collapsed summary counts and expanded detail blocks (with non-zero counts for all 4 states, attention badge, >5 item truncation, windowUnknown notice, technical IDs confined to `title`).
  2. Click "Re-validate" (`?revalidate=1` with `ownerToken`) updating summary, `map_verdict`, `user_lock_verdict.lost_layers`, and read-only `plan` summary, plus error fallback retaining existing view (using `userEvent` cleanly with no `act(...)` warnings).
  3. Three-state honest degradation hiding the card completely: (a) absent (`available: false, reason: 'absent'` & `undefined`), (b) unavailable (`available: false, reason: 'store_unavailable'` & missing `sessionId`), (c) fetch failure (`apiFetch` rejection).

## D4. WP4 Upstream Sentinel Architecture
- `scripts/pi_upstream_sentinel.py --from <tag> --to <tag|rev> [--output <path>] [--skip-build]`:
  - Resolves `<from>` and `<to>` commits inside `vendor/pi` (read-only `git -C vendor/pi rev-parse`, never mutating gitlink or working tree).
  - Compares the 4 protocol docs (`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md`) byte-for-byte via `git show`, reporting exact byte equality, line counts, and unified diff summaries.
  - Summarizes commit count & `coding-agent` / `ai` / `agent` / `codemode` / `schema` / `apps/*` diff stats.
  - Checks out `<to>` in an isolated `TemporaryDirectory` (`git clone --shared` + `git checkout`), copies `scripts/build-vendor-pi.sh`, executes `build-vendor-pi.sh`, then runs `pi_doctor.py --json` and both contract test files (`test_pi_vendor_contract.py`, `test_pi_schema_coercion_golden.py`) with `PI_VENDOR_DIR=<iso>/vendor/pi` (never mutating `REPO_ROOT/vendor/pi`), recording exit codes and summaries even on failure ("失败不中断，记录").
  - Emits Markdown containing the 4-column verdict draft (`已消费协议` / `新能力` / `破坏性变化` / `项目策略`) and Matrix §3 6-step checkboxes.
- Self-test `--from v1.7.0 --to v1.7.0` must show 0-byte diff across all 4 protocol docs, 0 commits ahead, PASS build/doctor/contracts.
- Forward scan `--from v1.7.0 --to main` written to `planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/SENTINEL_REPORT.md` and distilled into `docs/PI_UPSTREAM_SENTINEL.md`. Does NOT modify `docs/PI_UPSTREAM_COMPAT_MATRIX.md`, `vendor/pi` gitlink, or `PI_MIN_VENDOR_TAG`.
