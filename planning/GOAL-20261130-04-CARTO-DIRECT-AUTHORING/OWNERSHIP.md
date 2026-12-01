# OWNERSHIP — GOAL-20261130-04-CARTO-DIRECT-AUTHORING

## 本线独占（可写）

- `frontend/components/workbench/print-layout-panel.tsx`（+ 同目录新子组件）
- `frontend/lib/print-layout/*`（contracts/units/api + 新增 paper-geometry/gesture 模块）
- `app/services/print_layout_authoring/*`（service/operations 已有面 + 新增 author_context.py）
- `tests/cartography/test_g34_direct_authoring.py`（新增）、`tests/unit/...` print-layout 相关（新增）
- `frontend/components/workbench/print-layout-panel.test.tsx`、`frontend/lib/print-layout/*.test.ts`
- `frontend/e2e/` print-layout journey（新增文件）
- `planning/GOAL-20261130-04-CARTO-DIRECT-AUTHORING/*`

## 共享文件（append-only / 最小接线，PR 前与 01/02 线对账）

- `frontend/messages/zh-CN/workbench.json`、`en-US/workbench.json`：只新增 `printLayout.*` 键
- `app/services/gis_situation/compiler.py`：_cartographic 章节 additive 一小段（print-layout 作者状态投影）
- `app/api/routes/print_layout.py`：preview 可选 draft plan 入参 + author-context 小路由（additive）
- `app/schemas/print_layout_schema.py`：对应 additive 请求/回执字段
- `app/tools/print_layout_tools.py`：inspect 回执 author_context 段 + preview 可选 plan（bounded）
- `docs/api-docs.md` / OpenAPI 快照：按仓库生成器更新
- ADR：需要时新增 ADR-0313+（动态查最大号，避免与 01/02 线撞号）

## 明确不碰（他线主责）

- Pi host / vendor pin（01）、file 目录/下载传输（02）、属性表/feature pagination（03）、批次父层（05）
- `app/tools/__init__.py`（若必须加行，先查 01 线分支 diff）
- visual_repairs / visual_healer（#2302 修复 authority，只消费）
- migration chain（预计无 schema 变更 → 零迁移；若必须，动态查 head 且不撞号）

## 单文件唯一写者

主 Agent 负责所有合并/终验；subagent 只做只读调研与独立 review，写代码仅限主 Agent 分配范围的独立文件（R 阶段 reviewers 零写权限）。

## 最终并发对账（2026-12-01）

- origin/master 仍为 `316d8d159`；01/02/03/05 分支已出现。
- 02 PR #2311、05 PR #2312 已开；03 分支追加 e2e `j53`，本线旅程已避让为 `j54`。
- 共享文件重叠仅 e2e registry（append-only，条目身份唯一）；其余本线共享文件与已见分支无重叠。
