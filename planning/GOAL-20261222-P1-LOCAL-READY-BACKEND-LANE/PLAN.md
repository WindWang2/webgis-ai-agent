# PLAN — GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE

> 基线：origin/master `5b4e8b45b`（2026-12-22 实测一致，无漂移）。
> 模式：goal-loop；不使用 CI（硬规则）；并行度 ≤2；后端全量仅 WP3 一遍。

## 工作包与顺序

| WP | 内容 | 关键产出 | 验证 |
|---|---|---|---|
| WP1 | 取证与口径核对 | BASELINE.md 口径表；分片穷尽核对（模块数/用例数两组数字） | `backend_test_shards.py` 六清单 × `pytest --collect-only` 对账 |
| WP2 | backend 车道分片模式 | quality_runner.py 分片开关（默认行为不变）；超时 120→180；头注 quality-v1→v2 更正；纯函数聚合 + ≥12 例单测 | 新单测 + `tests/unit/test_quality_runner_lane_mapping.py` 原样通过 |
| WP3 | 六分片全量实测（唯一一次） | 六分片结果表（通过/失败/跳过/用时/覆盖率）入 BASELINE.md | 逐片运行，单片帽 90 分钟，超时如实记 timeout |
| WP4 | 失败归因与清偿 | 五类归因表；本面失败修复；占用面只标注归属 | 单文件/单例定向复跑 3 次 + 纯净基线对照（后端全量不跑第二遍） |
| WP5 | 顺序独立性 | 正反顺序对照结论入 BASELINE.md | 正向复用 WP3 JUnit + `check_shard_order_independence.py` 反向口径与 `compare` 裁决 |
| WP6 | runner 报告 + 本地就绪度判定 | `quick,backend` → runner-report.json → `gen_release_readiness.py --runner-report`；evidence/ 副本；判定后 `git checkout` 还原入库快照 | verdict 与 sha256 入 BASELINE.md |
| WP7 | 红灯清单 + 文档 + 收尾 | SHARD_RED_LIST.md 重写（基线 5b4e8b45b）；README 本地完整验证流程；CHANGELOG；共享台账 +5 行；派生文件重生成（lock 若被动则还原） | `refresh_derived_artifacts.py --check`（至多 lockfile-freshness 一项）等 |

## 收尾序列（按任务书）

1. `git fetch origin && git rebase origin/master`
2. `python scripts/check_integration_preflight.py`
3. `python scripts/refresh_derived_artifacts.py --check`
4. `python scripts/simulate_merge.py --branches <本分支>,origin/<B> --stdout`（对每个已开放同波分支；2026-12-23 实测为 P2–P5 四个，任务书「恰两个」为过时快照）
5. ruff + `ci-local.sh --fast`
6. 独立 review（只读 subagent）→ 清偿 P0/P1
7. push + `gh pr create`（PR body 按模板，写明「未使用 CI，验收全部来自本地命令」）；不合并

## 占用面（只标注不改）

- P2：tests/quality、tests/benchmarks、tests/cartography、tests/perf、frontend/**、quality_runner.py 中 backend 之外六个车道条目、docs/quality/README.md「旅程车道」节
- P3：app/lib/storymap/**、app/api/routes/storymap.py、app/tools/storymap_tools.py、frontend/app/story/**、frontend/components/story/**、frontend/lib/api/storymap.ts
- P4：app/services/workflow_runtime/notification*.py、app/models/workflow_notification_outbound.py、通知路由与面板、迁移 0129
- P5：vendor/pi、scripts/pi_*、scripts/build-vendor-pi.sh、docs/PI_*、app/services/chat/pi_*、app/services/model_runtime/**、app/extensions/webgis-tools/**

## 文件所有权（本波可写）

scripts/quality_runner.py（仅 backend 车道条目与运行器核心）、tests/unit/test_quality_runner_backend_shards.py、scripts/backend_test_shards.py、scripts/combine_backend_coverage.py、app/services/python_exec/{replay,run_compare,to_workflow}.py 与 tests/unit/python_exec/test_runs_queued_lease_renewer.py（仅 WP4 未占用债务清偿）、tests/data/test_project_data_refresh_review_fixes.py（仅 WP5 未占用 fixture teardown 顺序污染修复）、docs/quality/SHARD_RED_LIST.md、docs/quality/README.md（「CI 队列分诊」标题之前各节）、派生文件及其生成脚本、CHANGELOG.md、.goal-loop-ledger.md（只追加）、planning/GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE/**。
