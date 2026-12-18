# ADR-0353：vendor Pi v1.8.0 → v1.10.0 正式升级、新能力消费评估、决策辅助缺省值与预算护栏残余收口

**Date:** 2026-12-19
**Status:** 已实现（升级完成并验证；PR 待合并）
**Branch:** `zcode/p6-pi-v1-10-upgrade-20261218-e0d31b89`
**Baselines:** origin/master `fe917e044`（任务书基线 `e0d31b89` 之后合入 #2471）· vendor pin v1.8.0（gitlink `867444aa6`）→ **v1.10.0（gitlink `23b38e60d`，本波变更）** · floor v1.5.1（不变）

## Context

仓库 pin 自 2026-12-05（ADR-0326）以来停在 v1.8.0；上游已正式发布
v1.9.0（2026-12-09）、v1.9.1（2026-12-10）、v1.10.0（2026-12-11），哨兵
各波均记录「不升 pin」并挂起 release-notes 甄别义务（SENTINEL §12）。
本波按兼容矩阵 §3 六步正式升级，并同波交付四类宿主面工作：新能力消费
评估（WP4）、决策辅助缺省值评估（WP5，12-03 接线以来一直手动启用）、
上一波预算护栏四项残余收口（WP6）、升级后哨兵复跑（WP7）。

升级前接口面由只读 subagent 梳理 + 主 agent 本机 diff 双向复核：
协议四文档（json/rpc/rpc-commands/rpc-extension-ui）与 `modes/rpc` 源码
在 867444aa..v1.9.0..v1.9.1..v1.10.0..main 全区间**逐字节零 diff**；
`constrained-sampling.ts`、`appendUsage`（types.ts:1830）、fork/get_tree
命令面、扩展事件词表全部零变化；扩展 API 纯新增（无删除/改签名）。

## Decision

1. **六步正式升级（WP2）**：gitlink `867444aa6` → `23b38e60d`（v1.10.0
   标签提交，mode 160000 保持；`git -C vendor/pi describe --tags` =
   `v1.10.0`），floor **不动**（pin/floor 解耦纪律）。构建 EXIT=0（
   aggregator 键 `843110b7616ae3bb` 缓存缺失 → 在线 1 次 + 缓存收割；
   lockfile 过期守卫触发 npm ci）；pi_doctor 无 FAIL（预算字段与升级前
   逐字节一致：tier2 headroom=1522 / surface headroom=1372）；契约
   23 passed 且 **coercion golden 零变化**（constrained-sampling 零 diff
   的旁证）；`PI_JOURNEY_E2E=1` 旅程 1 passed。唯一适配 = checkout
   gitlink 哨兵测试随 pin 推进（v1.8.0 → v1.10.0）。回退口径：撤销升级
   提交（66d752b6e）+ `build-vendor-pi.sh --reinstall` + doctor/契约复跑。

2. **新能力消费评估（WP1/WP4）**：`ToolInfo.outputSchema`（1.9.0）与
   `SystemPromptModel` 导出（1.9.1）no-consumer；1.10.0 codemode
   `reachesTools` 返回空的唯一 Breaking **不触及宿主**（宿主扩展 load()
   一次性注册、非晚期注册，`rg` 零命中）；`directCallError` 属 main 未
   发布面 → 禁止消费。`registerPendingNamespace`/`getPendingNamespaces`
   （记账 **C36**）做受控实验（fixture 扩展 eager vs pending 双模式活体
   对照）：时序契约（pending_declared → session_start〔rpc 模式由
   new_session 触发，C18 补充事实〕→ ready → registered）与 `<ns>__<tool>`
   命名契约成立，两模式首轮模型声明面逐名一致；**预算余量增加 = 0**
   （宿主预算由 ToolCatalog 投影治理，与 vendor 注册时机解耦）→ 判据
   「余量增加」不成立，**不保留生产开关，只保留评估结论**与回归用例
   （`tests/integration/test_pi_pending_namespace_budget_probe.py`）。
   未来真正的晚期注册消费入口在扩展侧（index.mjs），另行成 PR。
   能力快照不变（17 项，v1.10.0 下 17/17）—— 无生产消费即不进快照
   （v1.7.0 C27–C32 先例）。

3. **决策辅助缺省值评估（WP5）**：离线对照（真实语料 15 + 合成全平级 3 +
   失败注入 4，两臂各一遍）：规则回归 0、朴素一致率 1.0（≥ 关闭传输）、
   健康回落率 0.0 ≤ 0.20、注入回落率 1.0（诚实通道）、额外耗时 p95 =
   30.91 ms ≤ 200 ms，提交快照值 → **预设阈值全达标 → 缺省改为启用**。`PI_DECISION_ASSIST`
   未设 = 启用；`=0/false/off` 强制关闭（保留）；`=1` 显式启用；未识别
   取值保守按关闭；`PI_DECISION_ASSIST_TRANSPORT=none` kill-switch 不变；
   classifier 未配置仍 `no_provider` 诚实回落（不触网零成本）。已知事实
   随数据记录：当前规则表真实查询零采纳翻转（`apply_task_choice` 闸只在
   `(specificity, span)` 全平级采纳，规则表按设计特异分离）——缺省启用
   的真实收益待规则表出现全平级/澄清默认项联动兑现；数据与结论入
   `PI_RUNTIME_CONTRACT.md` §15.2.1。

4. **预算护栏残余收口（WP6）**：① 参数护栏递归嵌套对象内层字段描述
   （`param.inner` / `param[].inner` / `param.<additional>` 与
   anyOf/oneOf/allOf 分支；深度上限 6 + visited 环防御，沿用工具级分级
   上限；生产面 +8 行、零违例）；② 预算 CLI `--json` 恒
   单 JSON 文档（双模式合并 `{ok, violations, param_violations, report}`，
   不再两段）；③ fork-merge 整体读写失败按阶段原因码披露
   （`artifact_merge_io_failure` + `source_load/target_load/target_save/
   merge`），成功读到的空账本（事实 0）仍为干净空报告；④ 决策日志索引
   命中路径查询后同快照复核 `(size, mtime_ns)`，消除检查→查询之间的追加
   时间窗（失配落重建路径，当场扫描无窗）。四项各有用例；预算余量与
   升级前逐字节一致。

5. **哨兵复跑（WP7）**：`--from v1.10.0 --to main`（main =
   `1d5e811fe`，v1.10.0-2829，**无新正式 release tag**）：协议四文档零
   diff、隔离构建 PASS（缓存键 `843110b7616ae3bb` 播种）+ doctor 全 PASS
   + 契约 23 passed。pin 保持 v1.10.0、floor 不动；`coding_agent_core_ext`
   30 文件变更挂下一波 release-notes 甄别（SENTINEL §13.2）。

## Consequences

- pin 与上游最新正式 release 对齐（落后三个版本 → 0）；协议面零适配
  证明 v1.8.0 消费面模型（C1–C35）在 v1.10.0 全部成立。
- 决策辅助进入缺省启用态：部署未配 classifier 时行为 = 有界 no_provider
  披露（零网络）；部署已配 classifier 时出题查询获得一次有界 classify。
  强制关闭开关（`=0`）与传输 kill-switch（`=none`）双保险保留。
- C36 实验用例沉淀为 rpc 模式下 pending namespace 的长期回归资产
  （含 C18 补充事实：扩展 session_start 由 new_session 触发）。
- WP6 四项关闭 ADR-0351 PR_BODY 披露的全部残余；预算余量不动。

## Evidence

- 升级提交：`66d752b6e`（gitlink + 哨兵测试，单独提交承载）
- pi_doctor 升级前/后：`planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/
  pi_doctor.{baseline,v1100}.txt`；预算/gates 基线同目录
- 决策辅助对照数据：同目录 `decision_assist_eval.json`
- 哨兵复跑报告：同目录 `sentinel-v1.10.0-to-main-20261219.md`
- 实验用例：`tests/integration/test_pi_pending_namespace_budget_probe.py`
- 评估用例：`tests/unit/chat/test_pi_decision_assist_default_eval.py`
