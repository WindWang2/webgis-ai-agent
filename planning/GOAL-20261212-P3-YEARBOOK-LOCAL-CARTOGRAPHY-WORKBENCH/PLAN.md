# PLAN — GOAL-20261212-P3 年鉴与本地制图工作台（ADR-0340）

## 架构决策（概要，详见 DECISIONS.md）

- **D1 迁移**：新迁移 `0119_yearbook_local_cartography`（additive 幂等，`_table_exists` 守卫）——`yearbook_publications`（版本指针：product_id+version 唯一、status、snapshot 冻结、batch_job_id、rollback_of 血缘）+ `yearbook_publication_events`（append-only 审计，列形状照 AtlasApprovalEvent；不改 P4 的 atlas_approval 模型）。
- **D2 批量作业**：`JobKind.yearbook_batch` 纯加性枚举成员（lifecycle.py 有「新 kind 纯加性」成文惯例）+ Celery task `app.services.local_cartography.tasks.run_yearbook_batch`（薄壳，照 run_atlas_export）+ 提交走 `submit_durable_job`（幂等键）。
- **D3 制图模板**：`app/services/local_cartography/templates.py` 三构造器输出 MapSpec 草稿 dict（复用 `app/lib/cartography/mapspec_schema.py` 校验 + `app/services/mapspec_to_svg.py` 编译，零新渲染器）。
- **D4 QA**：`app/services/local_cartography/qa.py`——年鉴 QA 结构化报告 + 披露码闭词表（choropleth_zero_variance / choropleth_null_dominant / choropleth_outlier_dominant / label_collision / ramp_low_contrast）；另产出 result_summary.qa 的 8 门映射（打包审批用）。
- **D5 审批接入**：复用 atlas approvals 服务函数（submit/approve/reject/publish，job_id = yearbook batch job 行）；发布门禁 = qa_gates_ok（8 门 + passed）∧ 年鉴 QA 全通过（包装 publish 前置校验在路由层，事件 detail 记 qa_gates 与 yearbook_qa 双证据）。
- **D6 回滚**：revert-commit 语义（照 lakehouse rollback_branch）——rollback = 以上一发布版本快照建**新** version 行（append-only，历史不删），事件入 yearbook_publication_events；无上一发布版本 → typed 409 `yearbook_rollback_no_previous`。
- **D7 scope**：`generate_endpoint_scope_matrix.py` 域表加 `yearbook` 域规则（GET→gis:read，POST→gis:write）；两层契约快照经 refresh_derived_artifacts 再生成。
- **D8 前端**：`frontend/components/yearbook/**` 原生 SVG、零新依赖、data-testid 全覆盖；`frontend/lib/api/yearbook.ts` snake_case 契约；i18n ns=yearbook（zh/en 同键集）。

## 轮次规划

| 轮 | 内容 |
|---|---|
| R1 | 迁移 0119 + 模型（yearbook_publication.py）+ JobKind + alembic 验证 |
| R2 | WP2 templates.py 三构造器（确定性）+ 12 测试 |
| R3 | WP4 qa.py 披露码 + 6 测试 |
| R4 | WP1 路由（indicators/query/regions）+ response_model + 8 测试 |
| R5 | WP3 批量出图服务（executor/submit）+ POST/GET batch 端点 + 8 测试 |
| R6 | WP5 审批接入（打包图集计划 + publish 双门禁）+ 4 测试 |
| R7 | WP6 回滚服务 + 端点 + 事件 + 4 测试 |
| R8 | 后端回归：auth 测试 + ruff + refresh_derived_artifacts（scope 矩阵/契约快照） |
| R9 | WP7 前端 api client + 组件 + i18n |
| R10 | vitest ≥16 |
| R11 | j73/j74 + registry 2 行 + Playwright |
| R12 | WP10 文档 ADR-0340/用户指南/词表/CONTEXT.md/CHANGELOG 不改（P1 占） |
| R13-14 | 全量验收（两遍）+ build 终验 |
| R15 | review subagent + PR |

## 完成条件（Oracle，逐条）

见任务书验收清单 11 条；关键阈值：后端 ≥40 用例（tests/unit/local_cartography + tests/unit/yearbook）、前端 vitest ≥16、j73/j74 通过、auth 测试通过且 allowlist 零新增、refresh --check 退出码 0、ruff 0、lint/typecheck/test:ci×2/build 通过。
