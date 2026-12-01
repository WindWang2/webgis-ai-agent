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
