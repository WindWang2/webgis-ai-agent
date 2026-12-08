# DEDUP_MATRIX — GOAL-20261207-P1

## 并行波次占用面（本 PR 全程零触碰）

| 波次 | 占用面 | 本 PR 实测触碰 |
|---|---|---|
| P2 | 六个分片残余失败测试及产品修复、`app/services/data_fabric/**`、`docs/quality/SHARD_RED_LIST.md` | 0（唯一例外：session_redis_shared.py 1 行修复，该文件不属 P2 面且 12-06 P1 已完结，见 DECISIONS D5） |
| P3 | atlas、`frontend/**`、`.github/workflows/quality-e2e.yml` | 0 |
| P4 | `app/services/workflow_runtime/**`、`app/api/routes/workflow_*`、`migrations/**` 的行为 | 仅注解/类型/except 收窄（任务书明文允许）：workflow_hooks.py ×5 注解、workflow_schedules.py ×9 注解、schedules.py L65 注解 + L580 except 收窄+日志、webhooks.py L73 注解 |
| P5 | `app/services/chat/model_runtime/**`、`pi_*`、`app/tools/**` 的行为 | 仅注解/类型：usage_ledger.py ×5 |

## 与已合并工作的重叠核查

- 12-06 五波（#2365–#2369）已全部合入基线 `4a73b6787`；本 PR 的债务收敛以其重锚基线为起点
  （只减不增），hotspot 残余以其审定级设计笔记（GOAL-20261206-P2 DECISIONS #2 + SHARD_RED_LIST
  §二.C）为实现依据——无重复劳动、无口径冲突。
- dependabot #2374–#2377 的 requirements.txt 扩窗是本波 WP4 lock 重编译的直接输入。
- 热修 #2378 恢复的 pnpm overrides 属前端面，本 PR 不触碰。

## 本 PR 唯一所有者面

`.github/workflows/production.yml`、`tests/quality/**`（除 SHARD_RED_LIST.md）、
`tests/quality/snapshots/**`、`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv`、
`scripts/debt_ratchet_baseline.json`、`requirements.lock`、
`app/lib/gis/runtime_manifest.py`、`CHANGELOG.md`、`.goal-loop-ledger.md`（WP9）、
`app/api/routes/**`（非 workflow_*、非 atlas_jobs）、`app/services/**`（非禁区树）、
`tests/unit/**`（非 P2 残余失败测试）、`docs/{architecture,PI_UPSTREAM_COMPAT_MATRIX,gis-harness}.md`、
`docs/adr/0079`（GIS_MANIFEST_STRICT 文案移除）、`docs/dev/capability-abi-v2-design.md`。

## 合并顺序

**本 PR 必须先于其余 4 条并行 PR 合并**（P2/P3/P4/P5）。其余波次的债务收敛与派生文件
需以本 PR 的新基线（debt_ratchet_baseline.json）与刷新后的快照为起点。
