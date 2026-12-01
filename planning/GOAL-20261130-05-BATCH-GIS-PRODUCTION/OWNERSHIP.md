# OWNERSHIP — GOAL-20261130-05-BATCH-GIS-PRODUCTION

## 本线独占（05）

- 有界参数批次父层：`app/services/batch_production/`（新目录，typed 合同/计划/汇总投影/编排适配）
- 批次 API：`app/api/routes/batch_runs.py`（新文件，最小 REST 面）
- 批次 Pi 工具：`app/tools/batch_production.py`（新文件，注册进既有 registry，append-only 接线）
- 批次 UI：`frontend/components/batch/`（新目录）+ Model Builder 内"批量运行"入口（最小接线）+ Job Center 父批次视图（最小接线）
- 汇总投影：批次摘要表/图 ref（复用现有 artifact/data delivery/receipt 体系，不自建存储）

## 其他线独占（本线只读消费）

| 线 | 独占 | 本线用法 |
|---|---|---|
| 01 | Pi host、动态工具/skill 生效与权限代际、vendor pin | 既有 ToolRegistry/ToolDispatchService，不改 host |
| 02 | 文件目录/交付状态/下载传输/成果 UI（PR #2311） | 结果 ref 走既有 artifact receipts；不造 ZIP/signed URL |
| 03 | 属性表、feature pagination/selection、字段操作编排 | 汇总表可被其 UI 消费，不改其模块 |
| 04 | print-layout 纸面操作与作者 context | 不碰 print-layout；系列地图走既有 #2278 能力 |

## 共享文件（append-only / 最小接线，动态分配）

| 文件 | 本线变更 | 风险线 |
|---|---|---|
| `app/main.py` | 1 处 router include（若仓库约定集中注册） | 01/02/03/04 |
| `app/tools/__init__.py` | import + 注册新工具 | 01（registry） |
| `app/api/routes/__init__.py`（若存在） | include 新 router | 02 |
| `docs/api-docs.md` / OpenAPI snapshot / scope matrix | 追加本线端点 | 全部 |
| `migrations/versions/` | 仅新增本线迁移，head 动态检测后挂链 | 全部 |
| `docs/adr/` | 取当时空闲 ADR 号（写前重查） | 全部 |
| frontend i18n zh-CN/en-US | 追加 key | 全部 |
| frontend workbench/model-builder 挂载点 | 最小入口接线 | 03/04 |

## 写入纪律

- 单文件唯一写者：主 Agent 负责共享文件接线与合并；子 Agent 仅在被分配的写范围内改代码。
- 其他四线分支变更面已核对（见 BASELINE.md），与本线新文件零重叠；共享文件冲突在 PR 前重查。
- 不 cherry-pick 未合并他人工作；不修改 #2311 等他线 PR。
