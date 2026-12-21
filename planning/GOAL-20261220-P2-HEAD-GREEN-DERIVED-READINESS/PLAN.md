# PLAN — GOAL-20261220-P2-HEAD-GREEN-DERIVED-READINESS

## WP 顺序与依赖

1. **环境 + 开局三读**（done）：worktree `../wt-20261220-p2` @ `345d3c4aa`；master 日志/PR/issues/文档三读；两个只读 subagent（派生顺序梳理、债务基线与日期断言评估）。
2. **WP3 先于 WP1**（代码/基线改动先行，派生刷新一次收尾）：
   - 债务基线收紧 `min(基线,实测)`（scripts/debt_ratchet_baseline.json 只减不增）；
   - 日期断言验证（头部已含 346ee5136 修复，测试文件零改动）；
   - 定向 pytest 两文件通过（双遍）。
3. **WP1+WP2 主刷新**：`refresh_derived_artifacts.py`（无参，全量按依赖序）→ QUALITY_MANIFEST 再生（揭露 2 findings，见 DECISIONS D4）→ 级联 QUALITY_REPORT → 账本 `--update`；锁文件随 refresh 重编译（本地等价口径逐行核对在先）。
4. **WP4**：preflight 红项定位（migration_watermark）→ 水位 123→126 就地清偿 → `gen_release_readiness.py` 显式重生成 → 逐项结论入 DECISIONS D6。
5. **WP5**：MASTER_CI_STATUS 追加 12-20/21 波读取记录；SHARD_RED_LIST 残余两行终态。
6. **WP6**：CHANGELOG 0.1.19（区间 `d8cd41025..origin/master`，9=9 对账）。
7. **WP7**：共享台账补账（7+1 行纯追加）；四项静态检查 → BASELINE.md。
8. **收尾**：双遍验收 → 边界机检 → 独立对抗 review（只读 subagent）→ rebase + 再刷派生 check → push → PR（不合并、不等 CI）。

## 构建节流纪律执行
- 全程无前端构建、无后端全量测试；只跑单文件/单命令定向验证；
- 单条命令 10 分钟超时（pytest 定向 174s、refresh ~3min 内）；
- 并行度 ≤2（subagent ≤2 同时）；关键 Oracle 跑两遍（收尾批次）。
