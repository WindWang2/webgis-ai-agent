# REVIEW — GOAL-20261218-P6-PI-V1-10-UPGRADE

独立对抗 review（只读 subagent，2026-12-19，33 文件全 diff + 八维度 A-H）：**无 P0**。

## P1（5 条，全部清偿）

- **P1-1** 装配点注释旧语义 → 已修（pi_decision_wiring.py 注释更新）
- **P1-2** 快照被覆写 + 文档数字失配（31.7 vs 30.91）→ 已修（write-once + 五处统一 30.91 提交快照值）
- **P1-3** CHANGELOG 缺条目 → 口径说明（P1 波所有权，PR body 草稿）
- **P1-4** LEDGER 未提交 + union 回填时序 → 已清（15fc1c85b 在库 + 本轮测试/口径/LEDGER 入库；reviewer 读到运行中快照）
- **P1-5** 通用异常冒用 IO 原因码 → 已修（新码 `artifact_merge_failed` + 坏锁用例）

## P2（7 条，处置）

- P2-1 union 分支缺口 → 已修（15fc1c85b + 用例；patternProperties/prefixItems 生产面不出现，如实记录）
- P2-2 环引用 → 已修（`_visited` 身份集 + 自引用活体验证）
- P2-3 「消除时间窗」表述 → 已修（校准 + 残余窗披露）
- P2-4 merged 少记（非本波回归）→ 记录；P2-5 实验理论假红 → 记录；P2-6 `.build-manifest.json` 子模块内残留 → ADR-0301 设计，记录；P2-7 组合 flag 混排 → 记录

## review 维度「无发现」面

消费面/kill-switch 时序披露、append-only 假设与 rebuild 失败分型、--json 主路径 rc 传播、文档数字抽查（预算/sha16/时长/指标）、越界核查（index.mjs/前端/工作流/CHANGELOG/python_exec/数据访问契约 零触碰）。

## 清偿后验证

新增/修改测试子集 149 passed（含 2 个清偿用例：union 分支护栏、通用异常分码）；本波改动文件 ruff 全清（全树仅剩 master 既有 DTZ001，P2 文件）。
