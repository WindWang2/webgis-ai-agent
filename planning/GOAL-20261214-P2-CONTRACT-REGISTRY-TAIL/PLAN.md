# PLAN — P2 契约与注册表收口

## 工作包处置（按开局扫描修正）

- **WP1**（7 文件复核）：6 个已被 #2438 修复、本 worktree 复核通过，记入 LEDGER；残余 `test_live_registry_completeness_ratchet` binding_unbacked 256>254 → 定位计数来源，消除 2 个 unbacked 绑定（禁止上调上限）。
- **WP2**（findings 棘轮）：#2438 提交 `412f62cbf` 已全清（27/11/4/1→0），复测通过；仅记账，不改基线。
- **WP3**（结构基线）：multi_domain_turn 39467>39459。先量超出 8 字符来源：若为 #2421 新增 execute_python/python_workspace 结构性增长→按测试提示 `STRUCTURAL_UPDATE_BASELINES=1` 刷新一次并写明前后数值与来源；若为可瘦身长描述→瘦身。tier-2 schema 预算已由 #2438 修复（audit4 15✅），只复核。
- **WP4**（绑定分类+目录指纹）：均已修复，只记账。
- **WP5**（Pi 表面可达性）：已修复，只记账。
- **WP6**（portable_session 类型化）：11 处 `dict[str, Any]`/`Dict[str, Any]` → TypedDict/dataclass 类型化，对外 JSON 形状不变；配套三测试文件定向验证。

## 轮次计划（goal-loop）

1. ✅ R1：worktree+venv、三读、全部目标测试基线扫描、planning 落盘
2. R2：WP6 类型化 + 定向三测试
3. R3：WP3 组成测量 → 按规则二选一 → 定向验证
4. R4：WP1 残余 binding_unbacked 根因 → 修复 → 定向验证
5. R5：收尾终验（唯一一次全量类检查）+ 派生物新鲜度 + 验收证据收集
6. R6：独立对抗 review（subagent #2）→ 处理 P0/P1 → PR 创建

## 纪律

- 单命令超时 10 分钟；同一代码状态不重复跑同一命令；完整构建 0 次；全量测试仅收尾 1 次。
- 基线/预算/上限文件禁止上调（WP3 若刷新基线属测试明示的规则内动作，需 PR body 写明来源）。
- 不碰 P1/P3/P4/P5 占用文件；不新增 ADR/迁移；requirements.lock 不动。
