# LEDGER — GOAL-20261130-01-PI-CAPABILITY-EPOCH

实际 token 用量：unknown（ZCode 未向本 Agent 暴露计数；不编造）。
预算口径：任务书 310M 为计划容量，以真实可验证验收为终止条件。

## 提交序列（分支 zcode/goal-pi-capability-epoch-20261130-20261130T154817Z）

| commit | 内容 | WP |
|---|---|---|
| 14076144b | planning 基线/勘察/排重/ownership/plan | WP0/WP1 |
| 716488823 | anchored manifest refresh + load_skills 接线 + kill switch（red→green 实证：修复前 generation 逐位相同） | WP2-D1 |
| 4d5f77027 | descriptor_fingerprint 入投影 + MANIFEST_VERSION 4→5（red→green：v4 投影对同名 schema/权限变化盲） | WP2-D2 |
| c5abe6753 | pi_capability_epoch 模块（闭词表/有界 ring/池投影）+ refresh_skill_surface 诚实分层报告 | WP2-D3/D4 |
| de54fda26 | digest/runtime/config 可见性 + OpenAPI/api-docs/fields 快照再生成 | WP5-D5 |
| c15f3fcdf | 多 worker A/B/C 回收语义 + 撤权/旧 receipt 负例 | WP3 |
| d90ea7654 | PackageRegistry.deprecate + resolve(require_published) 显式版本修正（red→green：弃用版本此前可解析）+ deprecate 服务/工具 | WP4-D6 |
| 7fef55b01 | 真实进程 capability epoch journey（真实 rpc-entry/扩展/HTTP 鉴权/ToolDispatchService 全链） | WP4 |
| 8db419821 | 扩展生命周期 epoch 证据 + 投影钩子 best-effort 加固 | WP4 |
| 16c9edadd | 前端 Pi 能力代际卡 + i18n + vitest | WP5-D5 |
| 264a2e613 | 1k descriptors 性能预算 + 读路径无锁快照（编译不再阻塞 turn 准入读） | WP6 |
| 4f37a9a07 | 上游复核注 + 能力代际 runbook | WP6 |
| 8b11e6ad9 | ruff 边际清零（3 个未用 import） | 终验 |

## 事故记录（如实）

- 2026-11-30 一次 `git stash pop` 在干净树上弹出了 2026-11-06 的古老
  codex stash（本线的临时 stash 已在此前 pop 中消耗），导致数百文件冲突
  标记。恢复：`git reset --hard HEAD`（12 个 commit 完好）；古老 stash
  内容未损（pop 冲突时保留）。教训：多线共享仓库禁止裸 `git stash pop`，
  后续一律 stash push/pop 带引用并核对 `stash list`。
- 早前一次 `compile→init_tools→load_skills→refresh` 自死锁（threading.Lock
  不可重入）在回归批跑中暴露并修复（非阻塞取锁）。

## 已知阻塞/未完成

无核心验收阻塞。见 TESTS.md 的 baseline 失败清单（非本线回归，均有
master 同环境复现证据）。
