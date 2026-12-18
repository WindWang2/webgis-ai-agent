# DECISIONS — #2461 三项待决项处置

基线 `b828b3f90`；ADR：0349。2026-12-18 全部按任务书方向落地。

| #2461 待决项 | 处置 | 实现 / 证据 |
|---|---|---|
| 1. Case 9 取景是否改宿主执行 | **是**。保留 `viewport_hint` 说明文本，同时由宿主随产品结果下发 `zoom_to_bbox`；前端 fitBounds 执行并 ACK；失败/关闭不阻断产品，披露原因码 | `tool_map_product.py`、`pi_turn_closing.py`、`frontend/lib/map-commands/auto-framing.ts`、`map-action-handler.tsx`；20 个 viewport/host framing 用例 |
| 2. 收尾窗口软阈值 | **0.85 + 最后一步落层豁免**，不是关闭窗口。`webgis_map_product` 每回合至多 1 次，记 `closing_exempt_used`；阈值与次数均可配 | `pi_turn_closing_window.py`、`.env.example`；窗口文件 28 passed |
| 3. Case 10 表达选择 | **声明比例圆 + 可校验修复一次**。供需/数量对比且有数值字段时声明；声明比例圆却落 fill → `expression_proportional_declared_fill` + `restore_proportional_symbol`；显式填色/热力不改写 | `expression_constraint.py`、`completion/{pipeline,repairs,contracts}.py`；表达 8 passed；Case 10 夹具修复后 circle |

补充：运行时视图 `continuation.turn_closing` 暴露自动取景执行、豁免使用、
表达修复三事实；十大场景由固定 JSON + Scripted LLM stub 离线重放。
