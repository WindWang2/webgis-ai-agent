# DEDUP_MATRIX — 与并行波次的文件占用隔离（2026-12-17）

| 面 | P1 | P2 | P3 本目标 | P4 | P5 | P6 |
|---|---|---|---|---|---|---|
| 分诊脚本 / MASTER_CI_STATUS / app.main CORS / 派生文件 / CHANGELOG | **占** | | 不触碰 | | | |
| 六分片残余测试与 harness | | **占** | 不触碰 | | | |
| `app/services/python_exec/**`、`app/api/routes/python_exec.py`、`app/schemas/python_exec_schema.py`、`app/models/python_exec_run.py`、`migrations/0123*` | | | **独占** | | | |
| `frontend/components/python-workbench/**`、`frontend/lib/api/python-exec.ts`、`frontend/messages/*/pythonWorkbench.json`、`frontend/e2e/journeys/j82* j83*`、registry.ts（末尾 2 行） | | | **独占** | | | |
| `pi_turn_closing*` / `pi_post_dispatch` / `gis_harness/tool_map_product.py` / 地图桥接 / `frontend/components/map/**` | | | 不触碰 | **占** | | |
| Pi 评估文件 | | | 不触碰 | | **占** | |
| Pi 预算与分叉文件 | | | 不触碰 | | | **占** |
| `workflow_compiler/**` / `workflow_runtime/**` / `frontend/components/workflow/editor/**` | | | 只读消费 | | | |
| `app/services/task_queue.py` / `app/services/jobs/**` | | | 不触碰（D1 弃 Celery 后零改动） | | | |
| `app/services/project_service.py` / `workflow_engine.py` | | | 只读调用（save_workflow / validate_dag） | | | |
| ADR 编号 | | | **0348** | 0349 | 0350 | 0351 |
| 迁移号 | | | **0123**（已领，segments 已登记） | | | |

冲突检查：当前 open PR #2462（feat/qa-open-api-scenes）触达 qa-openapi 场景面，与本目标文件集零交集。

## 官方派生刷新例外（本波实测）

本波 API/schema 变更触发官方 `refresh_derived_artifacts.py` 更新：OpenAPI/field-contract 快照、api-docs、endpoint-scope-matrix、RELEASE_READINESS、frontend-behavior、generated-artifacts、requirements.lock freshness；`docs/integration/ownership.json` migration watermark 122→123。均为生成器输出/闸门状态，不手工编辑 P1 的质量结论文件（MASTER_CI_STATUS / CHANGELOG / app.main CORS 未触碰）。ADR-0345 先例同样包含官方派生产物。
