# WP11 Security / Concurrency / Performance / Fault Matrix

| Dimension | Authority / guard | Evidence | Result |
|---|---|---|---|
| Session ownership | `authorize_session_write`, durable worker revalidation | `test_supply_routes.py`, `test_durable_jobs.py::test_worker_revalidates_session_authorization_before_resume` | pass |
| Tenant isolation | `_tenant_owns_source`, 404-style non-disclosure | `test_r1_fixes.py::TestFabricTenant` | pass |
| SSRF / egress | `DataFabricSecurity.validate_url`, offline policy, bounded GET | `test_data_fabric_contract.py::test_ssrf_security_boundary`, `test_data_fabric_offline_policy.py` | 6 passed |
| Replay / duplicate delivery | durable job claim + terminal reconciliation | `test_durable_jobs.py::test_duplicate_worker_delivery_does_not_reexecute` | pass |
| Cross-worker concurrency | distributed session lock + shared SQLite/RedisSessionStore | `test_durable_restart.py::test_two_real_worker_processes_share_one_materialization` | pass; fake Redis TCP disclosed |
| Hard crash / stale retry | verified ref recovery + attempt fencing | `test_durable_restart.py::test_hard_crash_stale_retry_restart_recovers_without_second_fetch` | pass |
| Cancellation | terminal plan cancel, watchdog, page cleanup | `test_durable_jobs.py`, `test_durable_recovery.py`, `test_pagination_materialization.py` | pass |
| Version drift | strong identity / total-count change fail-closed | `test_pagination_materialization.py::test_version_drift_fails_without_final_ref` | pass |
| Resource caps | rows/bytes/vertices/pages/deadline; WFS 1.0 expanded preflight | `test_pagination_materialization.py` | pass |
| Output bounds | ≤7 evaluations/role, <64 KiB serialized matrix | `test_supply_perf.py::test_output_bounded_regardless_of_scale` | 5,968–5,969 bytes at 1k/50k candidates |
| Partition scan perf | 1k/50k synthetic candidates, 5 reps | `test_supply_perf.py` | 1k P50 0.08 ms/P95 0.12 ms; 50k P50 3.05 ms/P95 3.77 ms; peak 0.5 KiB |
| Bounded eval perf | 24 candidates, 5 reps | `test_supply_perf.py` | bbox P50 16.14 ms/P95 20.51 ms/peak 108.5 KiB; footprint P50 271.0 ms/P95 294.23 ms/peak 96.9 KiB |
| Focused hardening lane | jobs/recovery/restart/pagination/tenant/routes | pytest combined lane | 66 passed, 2 warnings |
| Perf lane | `test_supply_perf.py -q -s` | pytest | 5 passed, 2 warnings |

## Disclosures

- Cross-process Redis evidence uses `fakeredis.TcpFakeServer`; no literal `redis-server` binary is installed.
- Performance numbers are deterministic synthetic, single-process measurements; they are not production SLA claims.
- Real-vendor Pi evidence uses a controlled local provider stub, not a live external LLM.
- No valid test was skipped, xfailed, or budget-widened to obtain these results.
