# DECISIONS — GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS

| 决策 | 理由 | 影响 |
|---|---|---|
| 以实测 `origin/master fe917e044` 为基线 | 任务书要求启动时以实际头部为准；fetch 后 master 已越过 e0d31b89 | 分支名保留任务书口令，但 PR body 如实记录实际 baseline |
| `registry.ts` 只末尾追加 3 行 | 共享注册表边界，避免与并行目标冲突 | j87–j89 各 1 行，不重排既有内容 |


## D5. full 本地取证 workers=1

任务书明确要求本地单 worker。CI `quality-e2e.yml` 仍为控制 runner-minute 在主套件用
`--workers=2`、j61 单独 `--workers=1`；本目标不改 CI 并发契约，只把本地取证/验收命令统一为两段
都 `--workers=1`。这样 full 结果表的顺序、测试间隔离与失败归属可复现；文档同时写明 CI 与本地差异，
避免把 CI 的时长优化误认为判定口径差异。
