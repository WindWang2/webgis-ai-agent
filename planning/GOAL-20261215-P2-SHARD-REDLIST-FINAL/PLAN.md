# PLAN — GOAL-20261215-P2-SHARD-REDLIST-FINAL

目标：在 `314a441fa` 上清偿六分片跨波残余红灯并产出实测红灯清单。八个工作包：

| WP | 内容 | 状态 | 产出 |
|---|---|---|---|
| WP1 | 52 项红灯逐项对账（subagent git 对账 + 本机定向复跑） | 完成 | BASELINE.md §一 |
| WP2 | 跨波残余 4 项终态 | 完成 | BASELINE.md §二（debt_ratchet→P1 记录；live_registry 已由 #2443 清偿；structural_perf +473 逐字节归属 #2446、基线不动；golden_surface 根因定位+隔离修复） |
| WP3 | #2442/#2445/#2446 测试面定向复核（22 文件） | 完成 | DECISIONS.md D6（批A 119+1skip、批B 287 全绿） |
| WP4 | 依赖波兼容（pypdf/osmium/pandas/dateutil/xdist） | 完成 | DECISIONS.md D4/D5（两确定性失败契约重钉；osmium/pypdf 抽样绿；pandas/xdist 破坏面为零） |
| WP5 | harness 加固（泄漏机制清单排查） | 完成 | DECISIONS.md D2/D3（可用性快照缓存 = 第 6 类泄漏机制；受害文件 autouse 失效夹具，同 12-12 D7 先例） |
| WP6 | 收尾前六分片各一遍（`-n 2` loadfile，单分片 40 分钟帽） | 进行中 | PR body 六分片结果表 |
| WP7 | SHARD_RED_LIST.md 重写为 314a441fa 实测版 | 待分片读数 | docs/quality/SHARD_RED_LIST.md |
| WP8 | 本波修改测试文件两遍一致 | 待分片后 | LEDGER.md |

## 执行序（实际发生）

1. worktree + uv venv（Python 3.12 + lock）+ frontend pnpm install。
2. 开局三读（0 open PR / 0 issue；CI 命令确认 `-n auto`，本地按任务书 `-n 2`）。
3. subagent ×2（只读）：52 项 git 对账；依赖波影响面梳理。review subagent 收尾时第 3 个。
4. WP2 四项定向复跑 → live_registry 绿；structural_perf 39,940>39,467（临时 worktree @60cdbfe14 环境等效证明 + 逐工具字节归因）；debt_ratchet 4 类违规 git 归属；golden_surface 取回 CI 原始日志 → 代码级根因链 → 探针两例确定性复现 → 夹具修复 + 回归守卫。
5. WP4 两确定性失败修复 + osmium/pypdf 抽样。
6. WP3 三 PR 测试面批量定向复跑。
7. WP1 剩余 ~30 文件分 4 批定向复跑；期间发现并修复派生链缺陷（frontend-behavior 扫描上限弱化产物）+ ruff 存量 5 处清偿。
8. 提交单一改动集（84cc20bd0）→ 六分片串行链（后台）。
9. 分片读数 → WP7 重写 → WP8 两遍 → 验收块 → review → PR。

## 纪律执行

- 构建节流：完整构建 0 次；全量测试仅收尾六分片各 1 遍；其余全部单文件/定向（≤10 分钟帽）。
- 不等线上 CI（仅取回**历史** run 日志作证据，不 watch）。
- P1/P3/P4/P5 占用面零接触（requirements.lock、CHANGELOG、app/main.py、前端、debt 基线、Pi 产品文件、python_exec、色带/审批段）；diff 自检见 DEDUP_MATRIX。
- 不新增 ADR；不删弱断言（golden 隔离为纯增量守卫；依赖两闸为契约随波重钉，各自保留等强断言并附退役依据）。
