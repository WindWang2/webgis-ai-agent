# LEDGER — GOAL-20261215-P5-PI-BUDGET-GOVERNANCE-FORK-MERGE

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `wt-20261215-p5` @ `314a441fa`；vendor 构建 OK；`.venv` locked 安装；开局三读 | `pi_doctor` 基线 8 域 PASS（surface 675 tools，strict 638/675） | 通过 | 审计 agent |
| 1 | PLAN/DEDUP/BASELINE 骨架；哨兵后台启动（--from v1.8.0 --to main） | 哨兵 exit 0：main=`43445a305` 四文档零 diff、构建+doctor+契约全 PASS | 通过 | SENTINEL §11 |
| 2 | 分叉审计回传 → fork-merge 服务+schema+端点+15 测试 | 测试首跑 11/16 → 修 turn 前置/断言 → 32/32 全绿；auth 42 过 | 通过 | 预算审计 |
| 3 | 预算审计回传 → 亲验两道预算（字符数口径）+ structural gate 红 473 复现；测量单一来源 `pi_surface_budget_report`（spy 两面） | 与审计逐位一致（158/142/18/75/121） | 通过 | WP2 压缩 |
| 4 | WP2 第一轮压缩（webgis_component_update 1307→615、spawn_subagent、vector_change）：护栏违例清零，但门面数字未动 | 实证「贪心回填钳制」：余量 < min(未装候选)，纯压缩不可达 1KB | 通过（结论） | D2 裁决 |
| 5 | **装入保留带**落地（tier-2/动态面各 1KB，双回滚开关）；两测试适配 | 全 canonical/边缘面余量 ≥1024；structural gate 回绿（39336≤39467）基线零改动；multi count 55 不涨 | 通过 | 护栏+报告 |
| 6 | 护栏测试+CLI 脚本（--check/--report/--json）；WP4 稳定性测试（rank 全序+双实例+显式标识符）；doctor surface budget facts；pi-observability `tool_budget` 块+面板预算区+i18n；fork-tree-panel 合并动作+i18n | 护栏 0 违例；vitest 全量 809 文件 7498 passed | 通过 | WP8 |
| 7 | WP8 文档（ADR-0347、矩阵 C20+§4.13、SENTINEL §11、CONTRACT §23）+ planning 终稿 | 矩阵 diff 只落 C20 行+§4；文档数字互洽 | 通过 | 收尾 |
| 8 | 收尾检查：refresh 再生成（OpenAPI 显式闸两轮、field-contract、api-docs、scope-matrix、quality 链）；ruff（钉版 0.16.8）；pnpm lint/typecheck；契约 23 passed；doctor 终验含预算字段 | 3 项基线既有漂移如实记录（lockfile 解析漂移 / frontend-behavior 800 上限截断 811>800 / RELEASE_READINESS 证据链）——归 P1 派生文件基线域，本波零接触 | 通过（记录） | 独立 review |
| 9 | **独立 review FIX-FIRST 清偿**：P0-1 lock 已还原 ✓；P1-2 两阶段校验（不丢决策）✓；P1-3 派生 id 掺 target ✓；P1-4 gitignore 白名单 ✓；P2-5 测量锁+to_thread ✓；P2-6 深族根 ✓；P2-7 mg 行不传播 ✓；P2-8 二级判重键 ✓；P2-9 格式事故 ✓；P2-10 索引锁 ✓；P3-11/13/14/15/16/19 清偿，P3-12/17/18/20 记录归属 | 回归测试 5 件新增全绿；核心子集两遍绿（147→167 passed）；契约 23 passed | 通过（复审面全绿） | PR |
