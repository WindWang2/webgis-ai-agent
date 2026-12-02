# PROGRESS — GOAL-20261201-01-PI-NATIVE-COMPOSITION

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 1 | worktree `webgis-pi-native-composition-20261201T162524Z`（base bdda4a03c）；分支 `zcode/goal-pi-native-composition-20261201-20261201T162524Z`；submodule init；.venv(uv, py3.12)；pnpm install | `git rev-parse origin/master`=bdda4a03c 与任务书一致；venv import fastapi/pytest OK | PASS | explorer 报告→设计细化 |
| 1 | WP01 审计：上游 releases（v1.7.0 最新 stable）；`build-vendor-pi.sh`；`pi_doctor.py`（live） | doctor 全 PASS：pin ok、capabilities 16/16、rpc handshake/settled ok、surface 652 tools native 7/7 abi v3 | PASS | D1：pin 不升级 |
| 1 | 排重：#2314（open，属性表）全文件回避清单；#2313/#2315/#2312/#2311/#2301 已合并能力对账 | gh pr list/diff --name-only | PASS | DEDUP_MATRIX 细化 |
| 1 | planning 骨架提交（35b510abf） | git log | PASS | WP02-07 实现 |

## Explorer 证据索引

- A（bridge/host）：nested 扁平化确认（PiToolRequest 无父字段；cache/dedup/tracker/journal 无父子）；discovery grant 已服务 codemode nested 合法性；预算=turn 级；G29/epoch/continuation 成熟 → 不动。
- C（vendor v1.7.0）：nestedToolCallId=`<parent>/<n>`；nestedCalls bounded receipt（256/8KB/32KB/500c, lossy, 结果不持久化）；codemode QuickJS 硬帽（timeout/memory 256MiB/workers 2/output 10k tok/模型并发 4）；tool_search BM25 merge；上游无聚合预算/依赖图/结构化 receipts → 宿主补。
- B（dispatch/journal/harness）：待回。

## 第二轮（2026-12-02，续作）

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 2 | WP07 journal_projection + 失败重试测试；WP10 对抗矩阵 7 项；宿主开销基准 | pytest 44 通过；bench ceilings_ok | PASS | 提交 1ff4b679 |
| 2 | 关键修复：codemode 等 vendor 内置工具无 HTTP 回调 → 事件泵双源注册 + provisional 父 + 幂等注册；预算仅约束嵌套；summary 仅真实嵌套发射 | 82 通过（tracker/mapper/dispatch/adversarial） | PASS | 提交 3911950a6；通知旅程 agent 复跑 |
| 2 | WP08 前端（subagent B）：depth 透传 + 父行子调用徽标 + zh/en i18n；单实现 groupedChildCount；canonical hud-types.depth | vitest 39 通过；eslint 0；typecheck 仅既有 j28 错误（origin/master 复现一致） | PASS | 提交 a94068bb9 |
| 2 | 真实注册面分类抽查 | read 444 / mutating 171 / output 37 / blocked 12 / interactive 1 | 记录 | PR 文档引用 |

## 提交序列（本线）

- `35b510abf` docs(planning): baseline/ownership/skeleton
- `b7519f18` feat: composition tracker, nested admission, bounded evidence (WP02-06)
- `1ff4b679` feat: journal reconstruction, adversarial matrix, host bench, docs (WP07/WP10/WP11)
- `3911950a6` fix: register vendor-only parents from the event pump（关键安全修复）
- `a94068bb9` feat: composition badges in chat tool cards (WP08)
- `24f3bc327` feat: composition facts in continuation checkpoint (WP06/WP07)
- 待：journey tests（WP09）、review 修复、终验

## 第三轮（2026-12-02）

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 3 | WP08 前端完成（subagent B） | vitest 39 / eslint 0 / typecheck 仅既有 j28 | PASS | a94068bb9 |
| 3 | 续作检查点组合事实 + journal_projection 两趟鲁棒 | 95 通过 | PASS | 24f3bc327 |
| 3 | 拒绝双源幂等 + 空 id/未知完成语义 | 58 通过 | PASS | 1ab35f432 |
| 3 | WP09 六类旅程（subagent A，真实 vendor；J5 诚实模拟；negative control） | `PI_JOURNEY_E2E=1` 1 passed（43–65s） | PASS | 272ebba56 |
| 3 | J4 收紧为 ==1 锁定幂等 | journeys 1 passed（65s） | PASS | — |
| 3 | 前端全量 test:ci | 52 failed / 6661 passed（两轮一致；失败 12 文件均非本线文件） | 待 base 对照 | 后台 base 运行 |
| 3 | R1 独立审查启动 | 运行中 | — | 修复 findings → R2 |

## 第四轮（R1 修复）

| 轮 | 改动 | 验证 | 结果 |
|---|---|---|---|
| 4 | R1 独立审查（0 P0/P1；4 P2 + 6 P3 全部成立）| reviewer 短批 60 passed | 记录 REVIEW.md |
| 4 | 修复：代理身份解析、journal settled、顶层叶子零组合键、provisional 文档、删死代码、节点帽逐出、全量 key、blocked typed 原因、输入闸记账 | 97 passed；composition journeys 1 passed（41.6s）；邻接 stub/epoch/g29 3 passed（64s） | 9f25a0f98 |
| 4 | R2 复核（同一 reviewer 续用上下文）| 运行中 | — |

## 交付（2026-12-02）

- PR：#2319 https://github.com/WindWang2/webgis-ai-agent/pull/2319（base master，
  head `zcode/goal-pi-native-composition-20261201-20261201T162524Z`，非 draft）
- 冻结代码 HEAD：`d7dcd6fb1`；独立终审：FINAL CONFIRMATION（无未决 P0/P1/P2）
- worktree 保留：`/home/kevin/projects/webgis/webgis-pi-native-composition-20261201T162524Z`
