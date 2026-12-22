# DEDUP_MATRIX — GOAL-20261222-P5 与并行波占用面核对

| 面 | P1（质量运行器/红灯清单） | P2（前端测试+旅程/后端专项） | P3（故事地图 j96/注册表） | P4（通知投递/面板/迁移0129） | 本波 P5 | 冲突判定 |
|---|---|---|---|---|---|---|
| `vendor/pi` gitlink / `scripts/pi_*` / `scripts/build-vendor-pi.sh` | 否 | 否 | 否 | 否 | **唯一所有者** | 无冲突 |
| `docs/PI_UPSTREAM_*` / `docs/PI_RUNTIME_CONTRACT.md` / `docs/adr/0362-*` | 否 | 否 | 否 | 否 | **唯一所有者** | 无冲突 |
| `app/services/chat/pi_*` / `decision_log*` / `model_runtime/**` | 否 | 否 | 否 | 否 | **唯一所有者** | 无冲突 |
| `app/extensions/webgis-tools/**`（strict 清单重生成 + 最小消费改动） | 否 | 否 | 否 | 否 | 允许面内 | 无冲突 |
| `frontend/components/chat/pi-observability-panel.tsx` 及测试 | 否 | 否 | 否 | 否 | 允许面内 | 无冲突 |
| `CHANGELOG.md` | **P1 所有权** | 否 | 否 | 否 | 不改（草稿进 PR body） | 规避 |
| `.goal-loop-ledger.md` / 派生文件 | P1 所有权 | — | — | — | 不改 | 规避 |
| `requirements*.txt/lock` / `frontend/package.json` / `pnpm-lock.yaml` | — | — | — | — | **禁改**（7 个 dependabot 在飞，开局 gh 失败未能复核——恢复后补核） | 规避 |
| `.github/workflows/**` | — | — | — | — | **禁改** | 规避 |
| `tests/unit/pi_*` / `tests/contract/pi_*` / `tests/integration/test_pi_*` | 否 | 否 | 否 | 否 | 本波回归+新增落点 | 无冲突 |
| `tests/unit/test_session_fork_merge.py` | 否 | 否 | 否 | 否 | 本波回归对象 | 无冲突 |

- open PR 去重：开局时 `gh pr list` 因网络失败（GraphQL EOF）；按任务书快照为 7 个
  dependabot 依赖更新（均不触碰本波文件）。网络恢复后补核一次并记入 LEDGER。
- 同波分支：恰两个（P1、P2 已在 worktree 列表确认：`wt-20261222-p1`、`wt-20261222-p2`），
  收尾用 `simulate_merge.py` 逐一判定。
