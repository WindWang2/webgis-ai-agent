# DEDUP_MATRIX — GOAL-20261204-P5-PI-V180-UPGRADE-USAGE

## 文件所有权对照（基线 origin/master d73b0d47d，2026-12-05 实测）

| 本目标触碰面 | 并行波次占用 | 冲突 | 处置 |
|---|---|---|---|
| `vendor/pi` gitlink（867444aa6） | 无（P1–P4 不动 pin） | 无 | 本目标唯一所有者 |
| `scripts/build-vendor-pi.sh` | 无 | 无 | 本目标唯一所有者 |
| `tests/test_build_vendor_pi_script.py`（新） | 无 | 无 | 本目标唯一所有者 |
| `app/extensions/webgis-tools/usage_recorder.mjs`（新） | 无 | 无 | 本目标唯一所有者 |
| `app/extensions/webgis-tools/index.mjs`（import/注册区 +3 行） | P4 改 `registerTool` 投影区 | 不同区域 | P4 后合并者 rebase 时两侧改动不重叠（import 区 vs registerTool 区）；谁后合并谁重跑 golden/契约/doctor |
| `app/services/chat/pi_usage_ledger.py`（新） | 无 | 无 | 本目标唯一所有者 |
| `app/services/chat/pi_event_mapper.py`（usage 事实块 + entry_appended 路由） | 无（P4 不触 mapper） | 无 | 本目标唯一所有者 |
| `app/services/chat/continuation_checkpoint.py`（usage 块） | 无 | 无 | 本目标唯一所有者 |
| `app/agent_pi_bridge.py`（entry_appended 挂点 ×2） | 无 | 无 | 本目标唯一所有者 |
| `app/api/routes/session_model_views.py`（last_usage 加性字段） | #2354 不含此文件（39 文件清单核对） | 无 | 本目标唯一所有者 |
| `app/services/chat/pi_compat.py`（+1 能力位） | 无（P4 只改 `pi_strict_hygiene.py`，不动 pi_compat） | 无 | 本目标唯一所有者 |
| `tests/integration/test_pi_vendor_contract.py`（WP4 + 新契约条目） | 无 | 无 | 本目标唯一所有者 |
| `tests/unit/chat/test_pi_usage_ledger.py`（新）、`tests/unit/test_pi_vendor_capability_snapshot.py` | 无 | 无 | 本目标唯一所有者 |
| `docs/PI_UPSTREAM_SENTINEL.md`（新节）、`docs/PI_UPSTREAM_COMPAT_MATRIX.md`（头/§3/§5） | P4 改矩阵 C20 行 | 不同区域 | 本目标不触 C20 行（diff 核对在收尾门） |
| `docs/PI_RUNTIME_CONTRACT.md`（§16）、`docs/adr/0326-*.md`（新） | P1 占既有 adr 重编号 0320–0322 | 无 | 新文件 0326 不触既有 ADR |
| `planning/GOAL-20261204-P5-PI-V180-UPGRADE-USAGE/**`（新） | 无 | 无 | 本目标唯一所有者 |

## 明确不触碰（边界声明）

- #2354 的 39 文件（`app/main.py`、`app/tools/**`、`docs/api-docs.md`、`tests/quality/snapshots/*`、`frontend/**` 等）—— 本目标不新增路由、契约快照零漂移（D6），rebase 后无需重刷。
- P4：`index.mjs` registerTool 投影区、`app/tools/**`、`scripts/pi_doctor.py`、矩阵 C20 行。
- P3：`workflow_runtime/**`、`frontend/**`；P2：`atlas_batch/**`。
- `_drain_stale_events` 守卫、compaction 语义、turn 外 compact 接缝：未改（既有测试 `test_drain_stale_events_guard_discards_outside_turn_compaction` 全绿佐证）。
- `CHANGELOG.md`、`README.md`、`docs/adr/` 既有文件：未改。

## ADR 编号

0320–0322 = P1（重编号）、0323 = P2、0324 = P3、0325 = P4、**0326 = 本目标**（写入时 master 尚无 032x 文件，无冲突；各 PR 合并顺序以 GitHub 为准，编号由各波次 planning 记录共识）。

## 收尾门核对（git diff --name-only origin/master...HEAD）

见 LEDGER 收尾轮执行结果；禁改文件零命中为通过条件。
