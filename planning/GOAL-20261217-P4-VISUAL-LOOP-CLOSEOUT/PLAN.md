# PLAN — GOAL-20261217-P4-VISUAL-LOOP-CLOSEOUT

目标：#2461 三项未达成收尾 + 十大场景回归夹具化（ADR-0349）。迭代上限 45 轮，token 预算 810M。

## 工作包顺序（每轮单一改动 → 亲自验证 → 记账 LEDGER.md）

- **WP1 Case 9 取景宿主执行**：产品结果下发时后端直接附带可执行 `zoom_to_bbox` 地图命令（复用 `app/contracts/map_commands.py:75` 注册与前端 `frontend/lib/map-commands/**` 桥接执行），执行并回执；取景建议文本保留；执行失败 / 用户关闭自动取景 → 不阻断落层 + 披露原因码。下发点在 `pi_post_dispatch.py`（post-dispatch 钩子）+ `tool_map_product.py`（产品结果产出 bbox）。测试 ≥8。
- **WP2 收尾窗口**：`DEFAULT_SOFT_FRACTION` 0.75→0.85；「产品已组装后的最后一次落层调用」豁免（每回合 ≤1 次，记入收口事实）；阈值与豁免次数可配置（env）并登记 `.env.example`。测试 ≥8。
- **WP3 Case 10 表达约束**：意图命中「供需/数量对比」且数据有数值字段 → 产品规格声明表达方式；收口校验对「声明比例圆但落层为填色」给可修复披露码并触发一次修复；用户明确指定表达不改写。测试 ≥6。
- **WP4 十大场景夹具**：`tests/integration/visual_scenarios/**` 新建；每场景固定输入 + 期望结构（产品类型、图层引用、关键披露码）；LLM stub 驱动回合管线（参照 `test_pi_stub_llm_journeys.py`）；断言结构不断言像素；Case 9/10 夹具在 WP1-3 修复后必须过。
- **WP5 收口事实三字段**：`auto_framing_executed`、`closing_exempt_used`、`expression_repair_triggered` 进回合收口事实与会话运行时视图。测试 ≥3。
- **WP6 j84 旅程**：`frontend/e2e/journeys/j84-auto-framing-receipt.journey.ts`；`registry.ts` 末尾 1 行。
- **WP7 测试**：后端 ≥30（宿主取景 ≥8、收尾窗口 ≥8、表达约束 ≥6、场景夹具 10、收口事实 ≥3）；前端 vitest ≥6。
- **WP8 文档**：ADR-0349 + #2461 三项待决项处置说明（本目录 DECISIONS.md）+ 用户指南 + `UBIQUITOUS_LANGUAGE.md`（自动取景 / 收尾豁免 / 表达修复）。

## 构建节流

中间过程单文件定向命令；单命令 10min 超时；Pi 子进程旅程串行 ≤4 条；全量前端检查仅收尾 1 次；并行度 ≤2。

## 完成判定（Oracle 摘要）

见目标验收清单 13 条。全部通过后：rebase、pi_doctor、refresh_derived_artifacts --check、typecheck、push、gh pr create（不合并不等 CI）。
