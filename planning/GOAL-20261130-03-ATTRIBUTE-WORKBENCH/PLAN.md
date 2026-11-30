# PLAN — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

任务：让用户像专业 GIS 一样在地图、属性表和自然语言对话之间连续操作**同一真实数据层**。
优先基础功能真实可用，不新增平行算法引擎；所有真实计算/修改复用既有权威服务。

## 架构方向（待 RECON 验证后细化）

### A. 后端薄编排层（新，不下放权威）

```
app/services/attribute_table/
  source.py        # AttributeTableSource：源描述 + 字段 schema + 行数(精确/估计/未知)
  view.py          # 分页/排序/筛选/投影的权威读取编排（委托 feature_pages/query views）
  selection.py     # 有界 selection query（非当前页选中行取值，上限保护）
  edit.py          # 编辑编排：单值/批量→G14/G32；字段计算→G19（复用，不重写）
app/api/routes/attribute_table.py
app/schemas/attribute_table_schema.py
```

契约要点：
- 身份 = canonical feature id + source_ref + source_version/generation；不拿 tile index/行号当 ID。
- 字段 schema：name/type/unit/nullability/semantic role/alias/domain/editable（来源：field contracts G44 + data profile + 源自省）。
- 类型化排序/筛选：integer/decimal/text/date-time/boolean/JSON/nulls ordering/稳定 tie-breaker(canonical id)/collation 显式化。
- cursor 与 (source_version, sort, filter_digest) 绑定；stale typed 拒绝。
- page cap / column projection / selection bounds / query budgets；NaN/Inf 不序列化为假零。

### B. 前端属性表改造（保留现有面板与虚拟化）

```
frontend/lib/attribute-table/
  types.ts             # 列 schema、分页状态、typed filter/sort 客户端契约
  use-attribute-table.ts  # 数据获取 hook：分页/缓存/预取/epoch+AbortController/stale 响应丢弃
  type-format.ts       # 类型化单元格渲染与排序键（不再 Number(cellText)）
  edit-controller.ts   # 表内编辑编排（G14/G32/G19 调用 + 确认/冲突/回滚 UI 状态）
frontend/components/table/
  attribute-table-panel.tsx      # 主面板（重构：接 adapter，保留停靠/键盘/a11y）
  attribute-table-column-menu.tsx # 列菜单（排序/筛选/隐藏/详情）
  attribute-table-field-detail.tsx # 字段详情/统计/质量（WP4）
  attribute-table-edit-*.tsx      # 编辑/批量/计算对话框（WP3）
```

- inline 小层保持同步读路径兼容；ref/MVT 大层走远程分页。
- selection-store 扩展（加性）：携带 source_version/generation；表↔地图↔图表单真相不变。
- 保存筛选→#2303 query views；物化上图→既有 CAS；取消不改 MapSpec。

### C. Pi 薄 facade

- 新工具：读取属性表（bounded page）、选择摘要（bounded ids）、字段统计（引用既有 profile）、编辑提案入口（走 G14/G32/G19 既有工具的编排，不复制能力）。
- 只传有界 typed 数据；不暴露路径/SQL/全表。

## WP 执行序

| WP | 交付 | 关键验收 |
|---|---|---|
| WP1 | 后端 AttributeTableSource + 类型契约 + 测试 | inline/ref parity；cursor stale 拒绝；类型化排序 |
| WP2 | 前端远程分页 + 类型化操作 + 联动 + selection 版本 | 跨页选择不丢；地图↔表单真相；stale 响应不覆盖 |
| WP3 | 编辑编排（G14/G32/G19 复用）+ UI 确认流 | preview→确认→commit/undo；无权限时显式派生/提案路径 |
| WP4 | 字段详情统计/质量 + 制图消费入口 | 统计口径标注（实际/采样）；selected/filtered/all 区分 |
| WP5 | J1-J4 真旅程（Playwright + 真服务） | 手算 oracle；对抗故障；100k 行真实浏览器 |
| WP6 | 性能梯度 + 兼容回归 + 门禁 | 10/10k/100k 行有界；既有 suite 不回归 |
| 终验 | R1/R2 review、overlap 复核、PR | 全部核心验收 + CI: not_waited |

## 测试策略

- 每行为修复至少一个 red→green；WP 内小 commit。
- 后端：pytest（attribute_table 单元 + API 契约 + 与 feature_pages/field_compute 集成）。
- 前端：vitest（adapter/hook/编辑编排）+ Playwright journey（J1-J4）。
- 性能：合成 10/10k/100k（1M 可选分时）行；字节量/DOM 节点/heap 有界断言。
