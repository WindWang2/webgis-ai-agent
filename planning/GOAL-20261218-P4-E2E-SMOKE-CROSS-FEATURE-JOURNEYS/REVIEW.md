# REVIEW — GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS

Reviewer：`ec1500d9`（独立只读对抗 review subagent，非实现者）。结论：**ACCEPT-AFTER-FIXES**。
计数：P0 ×0 / P1 ×0 / P2 ×3 / P3 ×4。

## 结论

无 P0/P1 阻断项。三条新旅程的关键断言锚定真实请求体/服务端 oracle（ACK、commit plan、run-now 计数、预算创建体、双评审者序列），未发现假绿、registry 超界、real 伪装通过或所有权越界。

## 逐条清偿 / 处置

| 严重级 | finding | 处置 | 验证 |
|---|---|---|---|
| P2-1 | j88 `/layers/data/ref:geojson-j88` 路由因编码冒号与通用兜底关系成为死路由 | **已修复**。在共享 `JourneyWorld.layerData` 增加按 ref 覆盖面，通用 `/layers/data` handler 解码 `ref%3A…` 后返回旅程 FC；j88 删除旅程级死路由，并断言真实编码路径 `/api/v1/layers/data/ref%3Ageojson-j88` 被 GET | 见 round 17 j88 复跑 |
| P2-2 | j80/j88 `class_table` 行使用不存在的 `min_value/max_value`，缺契约 `range` | **已修复**为 `{ index, label, color, range: [min,max] }` | 见 round 17 j80/j88 复跑 |
| P2-3 | j72/j89 budget wire 缺必填 `usage_scope` | **已修复**，两处预算夹具补 `usage_scope: 'workflow_runs'` | 见 round 17 j72/j89 复跑 |
| P3-1 | j87 非 workbench mutation 返 500 可能带来噪声 | **接受**。这是有意的防爆漏护栏；本旅程不触发合法非 workbench mutation，若未来触发应显式分诊而非静默 no-op | 风险披露 |
| P3-2 | j87 countersign approvals 行缺 `detail/created_at` | **已修复**，审批行补齐两字段 | 见 round 17 j87 复跑 |
| P3-3 | j87 `map_finalization.task_id` 写 session id | **已修复**为生产载荷语义的 `session_id` 字段（后端 finalization payload 本就不依赖 `task_id`） | 见 round 17 j87 复跑 |
| P3-4 | 三条重链路进 smoke 增加 PR 快门时长 | **接受**。这是任务书明确要求；实测三条合计约 16s，终态 smoke 总计 3.2m | 终态 smoke |

## Reviewer 核对过的生产契约面

atlas approvals/countersign/publish、python-exec async/runs/outputs/workspace/history、thematic authoring inspect/preview/commit、ramp editor catalog/classify/validate/preview/templates、workflow costs/budgets/SLA/notifications、eval-evidence 双只读端点、j84/j85/j81/j63 先例、bootstrap/helpers 与通用 api-stubs。
