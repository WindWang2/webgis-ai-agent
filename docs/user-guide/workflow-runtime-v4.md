# 工作流运行时 v4（从此节点续跑 / 调度日历 / 工作流包）用户指南

> 状态：与代码同步（2026-12-10）。决策依据见
> [ADR-0336](../adr/0336-atlas-workbench-v4-workflow-runtime-v4-frontend-guards.md)；
> 调度 / Webhook / 指标基础见 CONTEXT.md「Workflow & WorkflowRun」与
> [ADR-0331](../adr/)、[ADR-0334](../adr/)。

## 从此节点续跑（失败节点续跑）

一次失败的工作流运行不必从头重放：上游已完成步骤按指纹复用，只重跑
「失败节点及其后代」。

- **入口**：运行检视器（run inspector）的恢复区——既有「尝试续跑」按钮
  （无锚点恢复，语义不变）旁边，新增「从此节点续跑」：
  1. 在「选择失败节点」下拉中选中失败步骤（候选来自运行清单的失败落账；
     没有失败步骤时该入口不出现）；
  2. 点击「从此节点续跑」→ 二次确认（确认文案包含所选节点）；
  3. 新运行创建后自动跳转：子运行记录血缘（`parent_run_id` +
     `resume_from_node`），可在运行详情中看到来源。
- **复用语义**：上游已完成步骤按引擎既有指纹门复用（输入数据集指纹漂移
  会被拒绝、能力解析变化会失效、产物不可重建会被拒绝）——续跑没有第二
  条复用路径，与手工重放同一口径。
- 幂等：同一（父运行，续跑节点）的非失败子运行已存在时，直接返回该子
  运行（不会双跑）。
- REST：`POST /api/v1/projects/{p}/runs/{run_id}/resume`，body 可选
  `from_node`；仅 `failed` 运行可续跑（否则 409 `RUN_NOT_RESUMABLE`）；
  节点不存在 422 `NODE_NOT_FOUND`、全图成环 422 `CYCLE_DETECTED`。

## 调度日历（下次运行时间预览）

调度面板新增「日历」子标签：选中一条调度，预览**下次 N 次运行时刻**
（列表时间线 + 时间轴示意）。

- 时区感知：列表同时给出调度时区的本地时刻（含偏移）与 UTC slot
  （与执行历史台账同一时刻语义）；
- 表达式人话行：cron 显示「分 时 日 月 周」字段压缩（如
  `30 9 * * 1-5`），interval 显示「每 N 秒」；
- 预览是**纯读**操作——不会推进 `next_run_at`，不会触发运行；
- 上限：界面每次预览 10 次（服务端钳制 1..20）。
- REST：`GET /api/v1/projects/{p}/workflows/{w}/schedules/{id}/preview?n=10`。

## 工作流包（导出 / 导入）

把一个项目里的工作流面（定义 + 模板 + 调度 + Webhook 钩子元数据）打包成
一个 JSON 文件，导入到另一个项目。

- **导出**：`GET /api/v1/projects/{p}/workflows/export?ids=a,b`（省略
  `ids` 导出全部非模板工作流；模板行随包携带）。包内含每个工作流的
  canonical 图指纹——导入后逐字节一致，保证「导出 → 导入」往返不失真。
- **导入**：`POST /api/v1/projects/{p}/workflows/import`，body =
  `{"bundle": …, "conflict_policy": "skip"|"rename"|"overwrite"}`。
  冲突按「目标项目内同名工作流」判定：
  - `skip`：跳过同名工作流（其包内调度/钩子一并跳过）；
  - `rename`：以 `原名 (imported)` 落地为新工作流；
  - `overwrite`：**原位改写**同名工作流的定义（保留其 id、版本号与已有
    调度/钩子——附着在该工作流上的东西不受影响）。
- **凭证红线**：Webhook 的 token/secret 只存摘要、摘要即凭证——**摘要
  永不出包**。导入会在目标项目重建全新钩子凭证，明文 token/secret 仅在
  本次导入响应中一次性返回（与创建钩子语义相同），请走安全通道分发。
- 调度随包迁移：表达式/时区/misfire 策略与启停状态保留；首次到期时刻按
  导入时刻重算（不迁移运行时状态）；非法表达式会在回执中逐条披露。
- 回执：`imported[]`（created/renamed/overwritten/skipped 逐条）、
  调度段（created/skipped）、钩子段（created + 一次性凭证）、指纹核对表
  （exported vs imported，逐条 match）。

## 常见问题

- **续跑报 409 `RUN_NOT_RESUMABLE`**：只有失败运行可续跑；在途/已完成
  运行不需要（已完成可直接用产物）。
- **导入报 422 `BUNDLE_VERSION`**：包来自更旧/更新的版本——重新导出。
- **日历预览报 422**：表达式或时区非法（服务端与创建调度同一校验面）。
