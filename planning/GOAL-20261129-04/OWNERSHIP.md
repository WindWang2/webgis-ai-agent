# OWNERSHIP — GOAL-20261129-04

## 本线独占（加性扩展 + 本线新文件）

按 goal 指定 + 实际文件布局核实（base 5c3d95a4f）：

| 文件 | 状态 | 本线权限 |
|---|---|---|
| `app/services/cartography_acceptance.py` | 已存在（#2295） | 加性扩展 |
| `app/lib/cartography/acceptance_projection.py` | 已存在（#2295） | 加性扩展 |
| `app/lib/cartography/export_acceptance.py` | 已存在（#2295） | 加性扩展 |
| `app/lib/cartography/render_diagnostics.py` | 已存在（#2295） | 加性扩展（新诊断码） |
| `app/tools/acceptance_tools.py` | 已存在（#2295） | 加性扩展（新 Pi 工具） |
| `app/api/routes/cartography_acceptance.py` | 已存在（#2295） | 加性扩展（新端点） |
| `frontend/components/sidebar/project/acceptance-panel.tsx` | 已存在（#2295） | 加性扩展 |
| `frontend/lib/api/cartography-acceptance.ts` | 已存在（#2295） | 加性扩展 |
| 修复计划 adapter / remediation 规划模块 | 不存在 | 本线新建 |
| repair 事务执行 adapter | 不存在 | 本线新建（消费既有 executor） |

注意：goal 中的 `mapspec/{visual_healer,mutation_registry,agent_undo}.py` 实际路径为
`app/services/mapspec/`；`gis_harness/*` 实际为 `app/services/gis_harness/`。

## 可调用（消费，不改权威语义）

- `app/services/mapspec/visual_healer.py`（AUTO_SAFE 修复）
- `app/services/mapspec/mutation_registry.py` / `mutation_contracts.py` / `mutation_handlers.py` / `mutation_primitives.py`（唯一 mutation 面）
- `app/services/mapspec/agent_undo.py`、`checkpoint.py`（撤销/快照）
- `app/services/mapspec/store.py` / `lifecycle_engine.py`（CAS/锁/revision）
- `app/services/gis_harness/goal_repair_execution/*`（有界修复执行）
- `app/services/gis_harness/{display_confirmation,map_completion,map_critique,render_observation,visual_evaluator,tool_map_design_select}.py`
- `app/services/export_lineage.py`、`mixed_map_export.py`、publication/export evidence
- MapSpec locks/CAS、durable jobs

## 共享接线（最小加性 diff，防跨线冲突）

- `app/main.py`（路由挂载——若 cartography_acceptance 路由已挂载则零改动）
- `app/tools/__init__.py`（工具注册）
- manifest/catalog、API generated docs（经既有生成器）
- i18n root（zh/en 加性 key）
- 前端导航/quality tab（已挂载则零改动）
- 测试 journey registry（e2e）
- ADR：新建前查 `docs/adr/` 最高编号

## 禁入（其他线 ownership）

- Pi host / turn-context / vendor 兼容（01 线）
- 持久空间查询视图（02 线）
- network 时变分析（03 线，PR #2300 在途）
- 多维栅格动态窗口（05 线）
- 不重做：模板库、验收投影核心、通用 visual healer、系列地图（#2278）、统计图符（#2287）、发布系统（#2294）

## 冲突检查承诺

PR 前 `git fetch origin` 重新对比 master 与 #2300 等在途 PR 的 file overlap；共享文件仅最小加性接线。
