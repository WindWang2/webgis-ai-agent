# PLAN — GOAL-20261209-P4-ATLAS-V4-WORKFLOW-V4-FRONTEND-GUARDS

迭代上限 45 轮；token 预算 810,000,000。每轮单一改动 → 亲自验证 → 记 LEDGER。

## 轮次规划（按依赖序，实际执行以 LEDGER 为准）

### 批次 A：图集 v4 后端（轮 1–5）
1. **WP1 模板**：`app/services/atlas_batch/atlas_templates.py`（save/list/get/apply；参数 schema 校验复用 workflow templates 的 schema 词表风格）；迁移 `xxxx_add_atlas_templates.py`（单 head）；REST 端点挂 `atlas_jobs.py` router（POST/GET/GET-by-id/POST apply，response_model 齐全 + scope）；测试 ≥6（tests/unit/atlas_batch/test_atlas_templates.py）。
2. **WP2 版本对比**：`atlas_batch/plan_diff.py`（图幅集合增删/覆写变化/页码变化/QA 结果变化；diff 结果模型仿 workflow compare.py 风格）；计划快照存储复用 atlas job spec store（版本 = job 提交历史）；端点 `GET .../atlas/jobs/{id}/diff?peer_id=`；测试 ≥6。
3. **WP3 QA 报告**：`atlas_batch/qa_report.py`——`export_qa_report(atlas_id, fmt∈{json,pdf})`：8 门 QA + 预检 + 元数据；PDF 用 WeasyPrint（逐帧串行）；产物注册 `generated_files` 血缘（既有注册函数）；端点 POST `.../atlas/jobs/{id}/qa-report {fmt}`；测试 ≥4（json 往返 + pdf 产物存在 + 血缘行 + 内容字段）。

### 批次 B：工作流 v4 后端（轮 6–10）
4. **WP6 misfire 历史**：`schedules.py` misfire 判定点写 `workflow_schedule_runs`（status=skipped、error_code=misfire_skipped、run_id=None、slot=到期时刻）；历史查询端点不变（skipped 行自然出现）；测试 ≥4。
5. **WP7 调度日历**：`schedules.py::preview_next(schedule, n≤20)`（cron 用既有解析器、interval 用 next-fire 推进；时区感知；返回 naive UTC ISO 列表 + 人话解释字段 `humanized`）；端点 `GET .../schedules/{schedule_id}/preview?n=`；测试 ≥6（cron/interval/时区/n 钳制/非法 n/禁用调度）。
6. **WP8 导入导出**：`workflow_runtime/portable.py`——`export_bundle(project_id, workflow_ids)` / `import_bundle(project_id, bundle, conflict_policy∈{skip,rename,overwrite})`；bundle schema `{spec_version, exported_at, project_id, workflows[], templates[], schedules[], webhooks[]}`（webhook 元数据含 url/events/secret 摘要算法名但**不含 secret 原文**；调度含表达式/时区/misfire 策略/enabled）；指纹经既有 `fingerprints.py` 计算保证往返一致（不改其语义）；端点 `GET .../workflows/export?ids=`、`POST .../workflows/import`；测试 ≥8（往返指纹一致、冲突三策略、secret 不导出、非法 bundle 422、跨项目、模板/调度/钩子随包）。

### 批次 C：前端图集 + 工作流（轮 11–18）
7. **WP4 交互式索引图**：`frontend/components/atlas/index-map-interactive.tsx`（原生 SVG：网格/走廊布局、图幅 id、状态色、禁用格灰显；点击跳成员页产物；方向键选格 + Enter 打开，roving tabindex + aria）；vitest 用例。
8. **WP5 续跑 UI**：run inspector「从此节点续跑」（失败节点选择 → 确认对话框 → `POST .../runs/{id}/resume {from_node}` → 跳新 run）；编辑器节点菜单同入口；既有无锚点「续跑」按钮不动；`frontend/lib/api/workflow-runtime.ts` client 扩展。
9. **图集模板 / 对比 / 报告前端**：atlasGrid.json 新键（两语种同步）；「从模板新建」表单（参数 schema 驱动字段渲染）；版本对比并排两列视图；QA 结果面板「导出报告」按钮（json/pdf）。
10. **调度日历前端**：workflowSchedule 面板新增「日历」子标签（preview API + 列表式时间线 + cron 人话解释，原生 SVG 时间轴）。

### 批次 D：质量守卫（轮 19–24）
11. **WP9 a11y 全路由**：`smoke.axe.ts` 改为从 `frontend/app` 目录枚举 page 路由（构建期派生；动态 `/p/[code]` 用既有 stub）；新增守卫：枚举集合必须全部被扫描覆盖（未来新路由未纳管即红）；显式断言 color-contrast=0 并写入基线结构；vitest 单测覆盖路由枚举器。
12. **WP10 i18n 动态键**：清 `RunCompareView.tsx` 的 1 处拼接点（own 目录）；`key-completeness.test.ts` 的 DYNAMIC_QUOTA / QUOTA 每条目补理由（逐文件注释）；新增断言：`components/atlas/**`、`components/workflow/**`、`lib/workflow/**` 拼接点 = 0（配额外新增即红已由棘轮保证，显式化 own 目录清零）。

### 批次 E：旅程 + 文档 + 契约（轮 25–32）
13. **WP11**：`j69-atlas-template-diff-report.journey.ts`（保存模板 → 从模板新建 → 版本对比 → 导出 QA 报告）；`j70-workflow-resume-calendar-export.journey.ts`（失败 → from_node 续跑 → 调度日历 → 导出 JSON）；registry.ts 末尾追加 2 行。
14. **WP12**：ADR-0336；`docs/user-guide/` 图集页与工作流页；`UBIQUITOUS_LANGUAGE.md` 5 词；CONTEXT.md Workflow 条目。
15. **契约**：新端点 response_model + scope + `docs/dev/endpoint-scope-matrix.csv` 登记行；字段契约快照与 OpenAPI 快照刷新（API_CONTRACT_FIELDS_UPDATE=1 或等价命令）；alembic upgrade head + heads=1；迁移 wiring / sqlite fk noop 测试通过。

### 批次 F：全量验收（轮 33–40）
16. 后端：atlas_batch ≥66、workflow_runtime ≥95 各两遍；ruff=0。
17. 前端：vitest 新增 ≥20 两遍；test:ci --maxWorkers=2 两遍；lint/typecheck=0；build 终验一次；`rg ": any"` 3 目录 0；`git diff --name-only origin/master...HEAD` 不含禁改文件。
18. Playwright：j69/j70 + test:a11y。

### 批次 G：review + PR（轮 41–45）
19. 第 3 个只读 subagent 对抗 review → REVIEW.md；P0/P1 全处理。
20. rebase origin/master（处理 scope-matrix.csv / openapi.json 潜在冲突）；push；`gh pr create`（不合并、不等 CI）。

## 风险与预案

- **快照刷新工具不在 master**（P1 分支独占）→ 手动运行既有快照生成命令（api_contract 测试的 UPDATE env）。
- **`/p/[code]` 之外若新增静态路由不存在** → WP9 守卫按 4 路由全量收口，枚举器保证未来扩展自动纳管。
- **导入导出指纹一致**：指纹若含 project_id/时间戳类字段，导出端必须剥离非语义字段；以 `fingerprints.py` 实测逻辑为准（审计 subagent 结果）。
- **en-US 不含 CJK** 测试（key-completeness F-13）→ 新键两语种都要真翻译。
- **alembic 单 head**：P1 在 `migrations/env.py` 有改动（其分支）→ 本波不动 env.py；新迁移基于 master head。
