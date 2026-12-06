# REVIEW — GOAL-20261206-P2-BACKEND-TEST-SUITE-CONVERGENCE

- Reviewer：独立只读对抗 subagent（非实现者，实际执行只读验证 + 本地单文件取证）
- 结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×5

## 逐条清偿

| # | 级别 | 发现 | 清偿 |
|---|---|---|---|
| R1 | P1 | 几何门放宽+reroute 收窄「新引入」`test_slice_geometry_states_green[science_]` 1 红（hotspot-line）；要求修正证据表述、登记残余、显式签字 | **前提证伪 + 部分采纳**：在纯净 c8b93d7b4 detached worktree 实测该测试**基线即红**（2026-12-07；corpus 按本地清单落 shard 6 = CI run 日志摘要为空的分片，goal 证据不完备所致）。本 commit 使该测试失败案例数净减少（point 行修复），hotspot-line 1 例为既有审定级残余（机制=需按触发条件求值已声明回退，武断实现将翻转 terrain 20+ 绿行）。已修正 DECISIONS#2 表述（去除「12-04 CI 同红」的不准确归属，改为纯净基线复现实证）、登记 SHARD_RED_LIST、PR body 披露。实现者签字接受该残余（唯一替代=回滚 moran point 行的真实修复，净损失更大）。 |
| R2 | P2 | redact_url query 值打码的回写往返风险（前端把脱敏 URL PATCH 回库） | 采纳「核实+记录契约」路径：connection_registry 写路径存 SecretStore 原文、record 存脱敏形（reviewer 自己核实为既有设计）；本波不新增写入口拒绝逻辑（属产品决策面），契约与风险记入 PR body 残余风险。**保留 `=`**（见 R6）使打码形态 `token=********` 更醒目，降低误回写概率。 |
| R3 | P2 | mapspec skip 后接线契约在所有 CI lane 无覆盖 | 已在 SHARD_RED_LIST/PR body 记为「已知无 CI 覆盖面」；本地实测该测试在装齐 jiti 的环境下通过（2026-12-07 前轮 20 passed+1 skipped 中的 passed 集合含其依赖链；skip 仅因 backend 分片无 frontend deps，与本机无关）。 |
| R4 | P3 | compiler.py 注释顶格 | 已修（缩进对齐）。 |
| R5 | P3 | 脱敏替换丢 `=` | 已修（`=********`）。 |
| R6 | P3 | contract_kernel 未登记新模块 | 已修（两个枚举列表 + `app.contracts.print_layout_pages`）。 |
| R7 | P3 | context 域关键词偏泛 | 维持现状（reviewer 自己判定可接受；20 个 tier-2 工具仅经新键可达）。 |
| R8 | P3 | od 两行行内长注释 | 已修（块注释化）。 |

## Reviewer 验证通过项（抽查复确认）

- 越界审计：46 文件对照占用面——仅快照（已裁决例外）；chat 零触碰；diff --check 干净。
- WP2 词表 11 名逐一核实为真守卫；allowlist ×2 理由成立；pin 优先为**严格化**（封死旁路）。
- WP4 冻结表重审计引用链核实（ADR-0092 D7 逐字在 0e40829e0 diff；16 个被引 commit cat-file 通过）；「不得照抄运行时」纪律遵守。
- WP1 产品修复正则/资源清理/state_hint 兼容/kernel 逐字节同体/改名零残留/描述符词表全部核实。
- 测试间接破坏排查：executor owner_scope 为真实产品参数断言不降；G22 stub 与产品契约一致；memo 归位不静音真实回归；layer_ids/2.3/admin 域均对齐既有产品修复。

## 实现者补充证据（review 之后）

- 分片 1 基线-差集对照（-n 2 同口径）：基线 75 红 vs 本分支 51 红；**only-in-mine 5 例经单跑复验全部为负载型 flaky/基线同红**（pi_issue2210×4、workflow_run×1 单跑全绿；arrow_lane 基线同红+日志拼接伪差集），**零真回归**；only-in-baseline 30 例 = 本 commit 修复（g31×24、注册表×3、j9×2、arrow×1 伪差集）。
