# ADR-0349：视觉闭环收尾——宿主取景、收尾窗口豁免与表达约束

- 状态：已实现
- 日期：2026-12-18
- 基线：origin/master `b828b3f90`（PR #2461，qa 视觉闭环 V2）
- 关联：ADR-0299（Frame Product Contract）、ADR-0308（续作检查点）、#2461「已知未达成」1–3

## Context

#2461 十大制图场景真机验收中 8 个通过（带残留），Case 9（OD 流向）与
Case 10（供需）未完全达成：

1. Case 9 产品远小于可见参照层时，结果只给 `viewport_hint` / `next_action`
   建议；同一提示词 7 轮里仅 2 轮被模型照做，`viewport_status: repairable`
   也不修复。
2. 回合耗时过预算 75% 且产品已定稿后，后续工具调用被拒；Case 10 比例圆
   两次在剩 70 秒时被拦，Case 9 有一轮连拒 8 次。
3. Case 10 模型连续把「供需」做成比值或在在校生数填色，比例圆未完成。

## Decision

### D1 宿主自动取景（WP1）

`webgis_map_product` 检测到产品层跨度在两个方向均不超过可见参照层 50%
时，保留 `viewport_hint` / `next_action` 作为说明文本，同时在产品结果下发
`command="zoom_to_bbox"`、`params={bbox:[w,s,e,n], padding:60, auto_framing:true}`。
复用既有地图命令桥：派发铸 `action_id` → SSE `step_result` → 前端
`fitBounds` → ACK POST → harness issued/acked 证据。命令坐标是 WGS84。

执行失败、范围缺失或用户关闭自动取景均不阻断产品落层，并以
`auto_framing={issued:false, executed:false, reason}` 披露，原因码为
`auto_framing_disabled` / `auto_framing_error` / `bbox_unavailable`。
用户偏好可存会话 map_state `_map_auto_framing={enabled:false}`；
`PI_MAP_AUTO_FRAMING=0` 是宿主 kill switch。前端本地偏好
`webgis.map.autoFraming=0` 会拒绝宿主标记的相机命令，回执
`auto_framing_disabled`；普通落层命令不受影响。

### D2 收尾窗口阈值与最后一步豁免（WP2）

软阈值默认从 0.75 调到 **0.85**（`PI_TURN_CLOSING_WINDOW_SOFT` 仍可配，
(0,1]，非法回落默认）。产品已组装后，`webgis_map_product` 每回合至多豁免
**1 次**（`PI_TURN_CLOSING_WINDOW_EXEMPT_MAX`，非负整数，0 关闭）。豁免只
覆盖落层工具，不扩展到其他调用；使用次数写入收口标记
`closing_exempt_used`。原 `PI_TURN_CLOSING_WINDOW=0` kill switch 保留。
三项配置登记 `.env.example`。

### D3 数量对比表达约束（WP3）

用户意图命中「供需 / 数量对比」且产品数据有数值字段时，产品规格声明
`expression="proportional_symbol"`（`declared_by=host_constraint`，字段与
真实值域随声明）。显式填色 / 热力表达不声明、不改写；显式比例圆声明记为
`declared_by=user`。声明进入会话 map_state `_map_expression_declaration`
并随产品结果披露。

完成度校验对「声明比例圆但主结果层为 fill」产出
`expression_proportional_declared_fill`（error，repair
`restore_proportional_symbol`）。有界终验循环复用 `PatchLayerStyleIntent`：
fill→circle、保留颜色映射、按数值字段真实 min/max 生成半径插值。同层修复
one-shot；用户后续改回填色不被同轮反复对抗。

### D4 十大场景离线夹具（WP4）

`tests/integration/visual_scenarios/fixtures/*.json` 固定每个场景的输入与
期望结构（产品类型、图层引用、关键披露码、自动取景 / 表达修复预期）。
Scripted LLM stub 驱动与 Pi 回合相同的生产接缝（产品结果记录、完成度校验、
修复、收口事实）。**只断言结构，不做像素断言**；不声称替代真机视觉验收。

### D5 收口事实与可观测（WP5）

`_cartographic_turn_closing` 新增/汇总：

- `auto_framing` + `auto_framing_executed`：是否下发、action_id、bbox、
  前端 ACK 终态（无回执不冒充执行）；
- `closing_exempt_used`：本回合最后一步落层豁免次数；
- `expression_repair_triggered` / `expression_repair`：表达修复是否触发及明细。

`GET /chat/sessions/{id}/runtime` 以 `continuation.turn_closing` 加性键投影，
无 schema 漂移、无第二事实源。

### D6 旅程（WP6）

新增 j84（mock）：产品落层 → `zoom_to_bbox` 执行 → ACK → 运行时收口事实
可见。`registry.ts` 末尾只追加 1 行。

## Consequences / 边界

- 不做像素级断言；不取消人工取景；不改写用户明确指定的表达。
- 收尾豁免不扩展到落层以外的调用；默认每回合一次且可配置。
- 自动取景是相机动作，不改 MapSpec desired view；用户手势仲裁与手动取景保留。
- 新增 pytest 覆盖宿主取景、窗口豁免、表达约束、十大场景与收口事实；前端
  vitest 覆盖偏好与命令识别；不新增 HTTP 端点，`PUBLIC_MUTATING_ALLOWLIST` 零新增。
