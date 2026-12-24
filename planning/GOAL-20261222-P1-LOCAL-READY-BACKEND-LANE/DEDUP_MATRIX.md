# DEDUP MATRIX — GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE

基线：origin/master `5b4e8b45b`（2026-12-22）。

| 重叠面 | 开放 PR | 已合并工作 | 本目标处置 |
|---|---|---|---|
| dependabot 依赖更新 ×7（#2492–#2498） | pip/npm/docker 依赖 | — | 不碰 requirements*.txt/lock、frontend/package.json、pnpm-lock.yaml；refresh 若动 lock 则还原 |
| GOAL-20261219-P2 六分片实测（#2485，已合并） | — | 旧基线 d8cd41025 的实测与方法论 | 复用其取数/归因方法；在新基线 5b4e8b45b 重做实测并重写红灯清单 |
| GOAL-20261220-P2 发布就绪度（#2499 列车，已合并） | — | --runner-report 判定入口、入库快照恒 NOT-READY 设计 | 沿用其口径；本波首次给 quick/backend 两条车道供真实本地证据 |
| backend 车道分片执行 | 无 open PR 触及 quality_runner.py backend 条目 | #2499/#2500 均未跑全量后端 | 本波唯一 owner；默认行为不变，新增开关 |
| SHARD_RED_LIST.md | 无 open PR 触及 | 现版本基线 d8cd41025 已过期 | 本波按 5b4e8b45b 重写 |
| P2/P3/P4/P5 同波并行 prompt | P2 #2502、P3 #2501、P4 #2504、P5 #2503（同 baseline 分支已推送） | — | 只标注归属不改占用文件；simulate_merge 对四个同波分支逐对判定 |
| python_exec debt_ratchet 残余 | 历史 P4 工作台已合并；当前 P4 占用面仅 notification*.py | #2490 引入 replay/run_compare/to_workflow 与 lease-renewer 测试 | 当前任务书未占用这些 python_exec 路径，按「其余失败在本分支修掉」补注解/精确类型/显式断言；notification_delivery 仍归 P4 |
