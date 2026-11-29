# LEDGER — GOAL-20261129-03（goal-loop 迭代台账）

迭代纪律：每轮 = 读账本 → 评估差距 → 单一改动 → 真实验证 → 记账 → 判定。验收未满足不结束。
完成条件（Oracle）：goal 第 7 节三条 + 公共门禁全绿（真实命令+退出码）+ 独立 review PASS + PR 创建。

## 轮次记录

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | 启动审计 + worktree `...20261129T140122Z` @ `5c3d95a4f` + venv 冻结安装 + Explore 勘察 | git/gh 实查；network 基线 96 passed/1 skipped (25.57s)；strict 启动 OK；SSE 词表红(共享)；staleness 漂移(共享) | 通过 | WP1 |
| 1 | （进行中）WP1 时间网络契约 + GTFS 最小导入 | 待跑 | – | – |

## WP1 裁决记录（轮 1 完成后回填）

- 实际结果：temporal 子包（models 冻结契约 / typed 资格错误 / GTFS 最小导入）+ 契约单测 **52 passed**（6.49s），ruff clean，实现 commit `7a927c564`
- pydantic v2 会把 validator 内抛的 ScientificError 包装为 ValidationError（原始实例保留在 `ctx.error`）→ 测试用 `expects_scientific` 解包断言；dispatch 边界两者都是 ValueError
- `close_s <= open_s` 的设施区间 = 合法跨午夜语义，不存在"倒置"表达（测试改为正例）
- 教训：`datetime.now(timezone)` 传类不传实例（DTZ011 修复时引入，测试当场抓住）

## 检查点恢复指引

1. 读本文件 + `git -C <worktree> log --oneline -n 20` + `git status`
2. 读 PLAN.md 看当前 WP；跑 TESTS.md 中"最近一轮命令"确认环境完好
3. 从最后一个绿色 commit 继续；不重做已完成 WP

## 环境

- worktree: /home/kevin/projects/webgis/webgis-temporal-network-20261129T140122Z
- venv: .venv（python 3.12.15，pytest 9.2.0，requirements.lock 冻结）
- Pi pin: fb0fe823（vendor/pi 子模块，只读）
- 实际 token 消耗: subagent A ≈ 4.54M tokens（勘察报告）；主 agent 累计 unknown（无计量接口）
