# OWNERSHIP — 主权边界与共享文件白名单

## 1. 本线主权（可新建/修改）

- `frontend/lib/map-comparison/**`（新）：pane binding 合同、场景解析纯函数、同步维度、pane 观察、可比性投影、API client。
- `frontend/components/map/comparison/**`：ComparisonView 及其子组件/测试（comparison 领域 UI 与交互协议）。
- `frontend/lib/map/comparison-export-registry.ts`（+test）：导出注册状态扩展。
- `frontend/lib/map-commands/comparisonCommands.ts`（新）：`set_comparison` 命令执行体。
- `app/services/map_comparison/**`（新）、`app/api/routes/map_comparison.py`（新）、`app/tools/map_comparison_tools.py`（新）。
- `tests/unit/map_comparison/**`、`tests/unit/test_map_comparison_routes.py`、`tests/integration/test_pi_map_comparison_journey.py`（新）。
- `frontend/e2e/journeys/j61-map-comparison.journey.ts`（新）。
- `docs/adr/03xx-…md`（新，编号取用前查占用）、`docs/MAP_COMPARISON_CONTRACT.md`（新）。
- 本 planning 目录。

## 2. 共享文件（仅 append / 最小接线，提交前对比他线 diff）

| 文件 | 改动性质 |
|---|---|
| `frontend/lib/store/slices/workbenchSlice.ts`（+test） | `ComparisonState` 加性可选字段（panes/sync 维度/activePane/scene 版本）+ 加性动作 |
| `frontend/lib/map-commands/catalogue.ts` | 并入 `comparisonCommands` 切片（1 行） |
| `app/contracts/map_commands.py` + `frontend/lib/map-commands/manifest.generated.ts` | 登记 `set_comparison`（生成物经 `python -m app.contracts.map_commands`） |
| `frontend/components/map/frames/frame-viewport.tsx` | 加性可选 props（实例类别、点击/移动钩子、交互层 id），默认值保持既有行为 |
| `frontend/components/map/map-panel.tsx` | 仅向 `ComparisonView` 传参（必要时一处只读挂钩） |
| `frontend/lib/map-kit/exporter.ts` | 对比合成调用点接线（kind 分支 + 候选导出阻断 + 披露） |
| `frontend/lib/api/transport` 之外的新 client 文件 | 新文件，无共享改动 |
| `app/tools/__init__.py` / `app/tools/categories.py` / `app/lib/gis/capabilities/platform.py` | 注册/分类/能力各 append |
| `app/services/gis_situation/contract.py` / `compiler.py` | `analysis.comparison` 加性 `SitFact`（默认 unknown）+ 一处接线 |
| `app/main.py` | include_router 一行 |
| `docs/catalog/execution-catalog/*`、`docs/api-docs.md`、scope matrix | 仅经生成脚本再生成 |
| `frontend/messages/{zh-CN,en-US}/*.json` | 新命名空间 `mapComparison.json`；既有文件仅在本线键确需时 append |
| `.goal-loop-ledger.md` | 完结时 append 一行 `完结 | …` |

## 3. 不触碰（他线主权）

- 01 Pi native composition：Pi host / vendor / 原生工具发现 / codemode / 代际治理（`app/services/chat/pi_*`、`vendor/pi`、NATIVE_TOOL_NAMES）。
- 02 readiness：通用数据预检。
- 03 空间预测：预测算法 / 方法实验 UI / 模型工作台。
- 04 文件线：文件目录 / 下载票据 / 版本 / 生命周期（仅消费已合并 #2311）。
- 05 制图排版：排版引擎 / 纸面编辑（仅消费 #2315 已合并能力）。
- #2312 batch scheduler、#2304 栅格计算、#2303 查询视图内部权威。

## 4. #2314（open draft）文件清单 —— 全部回避

```
app/api/routes/upload.py
app/services/data_ingest/geojson_guard.py
frontend/components/data-delivery/delivery-dialog.tsx
frontend/components/map/map-components/table-panel.tsx
frontend/components/sidebar/data-sources-tab.tsx
frontend/components/table/attribute-column-menu.tsx
frontend/components/table/attribute-edit-dialog.test.tsx
frontend/components/table/attribute-edit-dialog.tsx
frontend/components/table/attribute-field-detail.test.tsx
frontend/components/table/attribute-field-detail.tsx
frontend/components/table/attribute-table-cells.ts
frontend/components/table/attribute-table-panel.test.tsx
frontend/components/table/attribute-table-panel.tsx
frontend/components/table/attribute-table-panel.v8.test.tsx
frontend/components/table/deep-review-attribute-virtual-scroll.test.tsx
frontend/e2e/helpers/attribute-stubs.ts
frontend/e2e/helpers/registry.ts
frontend/e2e/journeys/j28-query-views.journey.ts
frontend/e2e/journeys/j53-attribute-workbench.journey.ts
frontend/e2e/tools/llm-stub.mjs
frontend/lib/attribute-table/*
frontend/lib/hooks/use-result-descriptor.ts
frontend/lib/map-components/paged-table-data.test.tsx
frontend/lib/map-components/paged-table-data.ts
frontend/lib/map-components/table-data.ts
frontend/lib/results/types.ts
frontend/lib/temporal-map/linkage.ts
frontend/messages/en-US/dataDelivery.json
frontend/messages/en-US/table.json
frontend/messages/zh-CN/dataDelivery.json
frontend/messages/zh-CN/table.json
planning/GOAL-20261130-03-ATTRIBUTE-WORKBENCH/*
tests/test_upload_geojson_decimal_regression.py
```

后果与处置：e2e 旅程不登记进 `e2e/helpers/registry.ts`（该文件在其 diff 内；旅程文件由 `testMatch` 自动收集，`changed-lanes.mjs` 才是 registry 的唯一消费者且无 parity 测试）；Pi 旅程使用自带 stub 的独立集成测试模块，不改 `llm-stub.mjs`。PR 正文披露此集成注意事项。

## 5. 子代理预算（≤3，不再派生）

- 槽位 A（领域正确性与契约）：可实现独占子模块（候选只读预览 / 可比性证据），或只读调查。
- 槽位 B（真实前后端/测试与性能）：独占子模块的测试与真实浏览器/性能验证。
- 槽位 C（独立审查）：不参与实现，隔离上下文，对全 diff 做 R1 → R2 → 终审，自带伪造/反例 harness。

主 Agent 负责整合、架构裁决、共享文件接线、PR。主 Agent 自审不计为独立评审。
