# PLAN — GOAL-20261203-P6-PI-RESILIENCE-SENTINEL

1. **Baseline & Environment** (done): `wt-p6` created at `origin/master` `bf00e4a10`, `vendor/pi` built at `v1.7.0`, `pi_doctor.py` 6/6 PASS, `.venv` + `frontend/node_modules` installed, baseline tests/ruff/typecheck measured.
2. **WP1 — Cross-Process Continuation Replay**:
   - Update `app/services/chat/continuation_checkpoint.py` (`_revalidate_ref_full` `has`/`ref_exists` fallback; `revalidate_continuation` `invalidate_local_cache` call before `_mapspec_facts`).
   - Add `tests/integration/test_continuation_cross_process.py` (real `RedisSessionDataManager` + `MapSpecStore` across spawned `sys.executable` processes over `fakeredis.TcpFakeServer` or live Redis).
   - Add `tests/integration/test_continuation_real_provider.py` (strictly credential-gated via `PI_REAL_PROVIDER_JOURNEY=1`).
3. **WP2 — Compaction Typed Facts**:
   - Add closed-vocabulary `build_compaction_fact_block` in `app/services/chat/pi_event_mapper.py` and integrate with `continuation_checkpoint.extract_compaction_facts` & `_handle_compaction_end`.
   - Add `tests/unit/chat/test_pi_compaction_facts.py` covering all 4 required test cases and re-verify existing `_drain_stale_events` and compaction continuity tests untouched.
4. **WP3 — ContinuationPanel Vitest**:
   - Extend `frontend/components/chat/continuation-panel.test.tsx` for 4-state rendering, re-validation update, and 3-state honest degradation (`absent`, `store_unavailable`, `error`).
5. **WP4 — Upstream Sentinel**:
   - Implement `scripts/pi_upstream_sentinel.py`.
   - Run `--from v1.7.0 --to v1.7.0` (0-diff self-check) and `--from v1.7.0 --to main` -> `SENTINEL_REPORT.md` & `docs/PI_UPSTREAM_SENTINEL.md`.
6. **WP5 & Ship**:
   - Write `docs/adr/0319-pi-continuation-compaction-resilience-and-sentinel.md` (`Status: 已实现`).
   - Run 2x consecutive pytest verification on new/modified suite, vitest, ruff, typecheck, `git diff` boundary checks, independent adversarial review, `PR_BODY.md`, and push/PR creation.
